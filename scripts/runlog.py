"""실행 기록.

  python scripts/runlog.py start [--trigger schedule|manual|local|rehearsal]
  python scripts/runlog.py finish --notes .cache/run-notes.json

run-notes.json 형식(에이전트가 쓴다):
{
  "processed":   [{"kind": "new_event|update_event|request|retry|symmetry", "event_id": "...", "url": "...",
                   "result": "published|needs_review|updated|rejected|done", "notes": "..."}],
  "skipped":     [{"what": "후보 c12 '...'", "reason": "공공성 낮음 / 상한 도달 / 본문 접근 불가 ..."}],
  "pending":     [{"kind": "retry|new_event|update_event|request", "ref": "사건 ID 또는 후보 설명",
                   "reason": "...", "attempts": 1}],
  "review":      {"mode": "subagent|self|none", "blockers_found": 0, "blockers_resolved": 0},
  "notes":       ["자유 메모(막힌 1차 자료 도메인 등)"],
  "agent":       {"model": "claude-…", "environment": "cloud|local"}
}
pending은 data/state/pending.json을 통째로 대체한다(다음 실행이 이어받을 목록).
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, KST, RUNS_DIR, STATE_DIR, dump_json, iso, load_json, now_kst, run_id_for, schema_errors  # noqa: E402

RUN_STATE = CACHE / "run.json"


def cmd_start(args) -> None:
    now = now_kst()
    trigger = args.trigger or os.environ.get("OVERSEE_TRIGGER") or ("schedule" if os.environ.get("CLAUDE_CODE_REMOTE") else "local")
    mode = "weekly_symmetry" if (now.weekday() == 6 and now.hour >= 21) or args.symmetry else "normal"
    st = {"run_id": run_id_for(now), "started_at": iso(now), "trigger": trigger, "mode": mode}
    dump_json(RUN_STATE, st)
    print(f"run {st['run_id']} 시작 · trigger={trigger} · mode={mode}")
    if mode == "weekly_symmetry":
        print("→ 이번 실행은 주간 대칭성 테스트 실행이다(PLAYBOOK 8절).")


def cmd_finish(args) -> None:
    st = load_json(RUN_STATE)
    if not st:
        raise SystemExit("runlog.py start를 먼저 실행하지 않았다")
    notes = load_json(Path(args.notes), {}) if args.notes else {}
    doctor = load_json(CACHE / "doctor.json", {})
    collect = load_json(CACHE / "last_collect.json", {})
    val = load_json(CACHE / "validate.json", {})
    log = {
        "schema_version": 1,
        "run_id": st["run_id"],
        "started_at": st["started_at"],
        "finished_at": iso(now_kst()),
        "trigger": st["trigger"],
        "mode": st["mode"],
        "agent": notes.get("agent", {}),
        "doctor": {
            "ok": bool(doctor.get("reachable_outlets")),
            "reachable_outlets": int(doctor.get("reachable_outlets") or 0),
            "blocked": [{"target": b["target"][:200], "error": str(b["error"])[:300]} for b in doctor.get("blocked", [])],
        },
        "collected": {"new_articles": int(collect.get("new_articles") or 0), "by_outlet": collect.get("by_outlet", {})},
        "processed": notes.get("processed", []),
        "skipped": notes.get("skipped", []),
        "pending_next": [f"{p.get('kind')}: {p.get('ref')} — {p.get('reason')}"[:400] for p in notes.get("pending", [])],
        "validation": {"passed": int(val.get("passed", 0)), "failed": int(val.get("failed", 0)), "failed_events": val.get("failed_events", [])},
        "review": notes.get("review", {"mode": "none"}),
        "push": {"branch": "main", "ok": True, "note": "publish.py가 실제 푸시 경로로 갱신한다"},
        "notes": notes.get("notes", []),
    }
    errs = schema_errors("run-log", log)
    if errs:
        raise SystemExit("실행 기록 스키마 오류:\n" + "\n".join(errs[:10]))
    path = RUNS_DIR / f"{st['run_id']}.json"
    dump_json(path, log)
    pending = {"updated_at": iso(now_kst()), "run_id": st["run_id"], "items": notes.get("pending", [])}
    dump_json(STATE_DIR / "pending.json", pending)
    n_new = sum(1 for p in log["processed"] if p["kind"] == "new_event" and p["result"] == "published")
    n_upd = sum(1 for p in log["processed"] if p["kind"] in ("update_event", "retry") and p["result"] in ("published", "updated"))
    dump_json(RUN_STATE, st | {"log_path": str(path), "new": n_new, "updated": n_upd})
    print(f"기록: {path.name} · 신규 {n_new} · 업데이트 {n_upd} · 대기 {len(pending['items'])}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--trigger", choices=["schedule", "manual", "local", "rehearsal"])
    s.add_argument("--symmetry", action="store_true", help="요일과 무관하게 대칭성 테스트 모드로")
    f = sub.add_parser("finish")
    f.add_argument("--notes")
    args = ap.parse_args()
    {"start": cmd_start, "finish": cmd_finish}[args.cmd](args)


if __name__ == "__main__":
    main()
