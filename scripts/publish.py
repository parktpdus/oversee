"""커밋과 푸시(두 경로 모두 지원). 공개 저장소에 올라가는 것은 모두 공개된 것으로 본다.

  python scripts/publish.py [--dry-run] [--message "..."] [--branch-only]

1. 안전 검사(validate.py --safety): 전문 유출·의도 단정 표현이 있는 사건 파일은 커밋에서 뺀다(초안 포함).
   검사 자체가 실패하면 커밋을 멈춘다(fail-closed).
2. 데이터만 커밋한다: data/, tests/symmetry/results/. 규칙 파일(PLAYBOOK.md, CLAUDE.md, config/, scripts/)은
   정기 실행이 자동으로 바꾸지 않는다(사람 검토가 필요한 변경은 실행 기록 notes에 제안으로 남긴다).
3. 'data: run YYYY-MM-DD HH:mm KST — 신규 N, 업데이트 M' 형식으로 커밋한다.
4. 1순위: origin main에 직접 푸시. 다른 커밋(매시간 수집 등)이 먼저 올라갔으면 rebase 후 재시도.
   충돌하는 데이터 파일(queue·기사 인덱스·seen·source-health)은 JSON 단위로 합친다. 집계 파일은 다시 계산한다.
5. 폴백: main 푸시가 거부되면(권한·브랜치 보호) claude/news-data로 푸시한다.
   → .github/workflows/merge-news-data.yml이 검증 후 main에 병합하고 배포한다.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, ROOT, dump_json, load_json, now_kst  # noqa: E402

FALLBACK_BRANCH = "claude/news-data"
STAGE_PATHS = ["data", "tests/symmetry/results"]
STATUS_RANK = {"queued": 0, "processing": 1, "failed": 2, "rejected": 3, "done": 4}


# git 메시지를 영어로 고정한다. 푸시 거부 사유('[rejected]'·'[remote rejected]')를 메시지로 가리기 때문에,
# 한국어 등 다른 로캘에서 번역된 메시지가 나오면 판단이 틀어진다.
_GIT_ENV = {**os.environ, "LC_ALL": "C", "LANGUAGE": "C"}


def git(*args: str, check: bool = False, timeout: int = 120) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout, env=_GIT_ENV, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 실패: {p.stderr.strip()[:400]}")
    return p


def unsafe_files() -> dict[str, list[str]]:
    """validate.py --safety 결과. 실행이 실패하면 예외(fail-closed)."""
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate.py"), "--safety", "--json"], cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"✗ 안전 검사 실행 실패 — 커밋하지 않는다:\n{p.stderr[-800:]}")
    try:
        return json.loads(p.stdout)["unsafe_files"]
    except (json.JSONDecodeError, KeyError) as e:
        raise SystemExit(f"✗ 안전 검사 결과를 읽을 수 없다({e}) — 커밋하지 않는다") from e


# ── JSON 단위 병합(rebase 충돌 해결) ───────────────────────────────────────
def merge_queue(ours: dict, theirs: dict) -> dict:
    """URL 기준 합집합. 같은 URL이면 처리 단계가 더 진행된 쪽을 택한다."""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for src in (theirs.get("requests", []), ours.get("requests", [])):
        for r in src:
            u = r["url"]
            if u not in merged:
                order.append(u)
                merged[u] = r
            elif STATUS_RANK.get(r.get("status", "queued"), 0) > STATUS_RANK.get(merged[u].get("status", "queued"), 0):
                merged[u] = r
    return {"requests": [merged[u] for u in order]}


def merge_index(ours: dict, theirs: dict) -> dict:
    rows = {r[0]: r for r in theirs.get("rows", [])}
    for r in ours.get("rows", []):
        rows.setdefault(r[0], r)
    out = dict(theirs)
    out["rows"] = sorted(rows.values(), key=lambda r: (r[2], r[0]))
    return out


def merge_seen(ours: dict, theirs: dict) -> dict:
    ids = dict(theirs.get("ids", {}))
    for k, v in ours.get("ids", {}).items():
        ids[k] = max(v, ids.get(k, 0))
    return {**theirs, "ids": dict(sorted(ids.items()))}


def merge_health(ours: dict, theirs: dict) -> dict:
    from collect import merge_windows

    out = {**theirs, "outlets": dict(theirs.get("outlets", {}))}
    for oid, h in ours.get("outlets", {}).items():
        t = out["outlets"].get(oid, {})
        newer = h if (h.get("last_collect_at") or "") >= (t.get("last_collect_at") or "") else t
        merged = {**t, **h} if newer is h else {**h, **t}
        merged["windows"] = merge_windows((t.get("windows") or []) + (h.get("windows") or []))
        out["outlets"][oid] = merged
    for k in ("primary_sources",):
        if k in ours:
            out[k] = ours[k]
    return out


def resolve_conflict(path: str) -> bool:
    """rebase 중 충돌한 파일 하나를 해결. 처리할 수 없으면 False."""
    def side(n: int) -> dict:
        txt = git("show", f":{n}:{path}").stdout
        return json.loads(txt) if txt.strip() else {}

    # rebase에서 :2는 받아들이는 쪽(origin/main), :3은 다시 적용하는 우리 커밋
    theirs, ours = side(2), side(3)
    if path == "data/queue.json":
        merged = merge_queue(ours, theirs)
    elif path.startswith("data/index/articles/"):
        merged = merge_index(ours, theirs)
    elif path == "data/state/seen-urls.json":
        merged = merge_seen(ours, theirs)
    elif path == "data/state/source-health.json":
        merged = merge_health(ours, theirs)
    elif path.startswith(("data/index/", "data/outlets/", "data/state/pending.json")):
        merged = ours  # 집계 결과·대기 목록은 우리 것을 쓰고 rebase 후 다시 집계한다
    else:
        return False
    dump_json(ROOT / path, merged)
    git("add", path)
    return True


def rebase_onto_main() -> bool:
    git("fetch", "origin", "main")
    p = git("rebase", "origin/main")
    while p.returncode != 0:
        conflicted = [f for f in git("diff", "--name-only", "--diff-filter=U").stdout.split() if f]
        if conflicted and all(resolve_conflict(f) for f in conflicted):
            p = subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], cwd=ROOT, capture_output=True, text=True, env=_GIT_ENV, encoding="utf-8", errors="replace")
            continue
        git("rebase", "--abort")
        print(f"rebase 충돌(자동 병합 불가): {conflicted}")
        return False
    # 합친 데이터로 집계를 다시 계산해 같은 커밋에 넣는다.
    # rebase 뒤 우리 커밋이 남지 않았으면(같은 변경이 이미 main에 있음) main의 커밋을 고쳐 쓰지 않고 새 커밋을 만든다.
    subprocess.run([sys.executable, str(ROOT / "scripts" / "aggregate.py")], cwd=ROOT, capture_output=True, text=True)
    git("add", "-A", "data")
    if git("diff", "--cached", "--quiet").returncode != 0:
        if ahead_of_main():
            git("commit", "--amend", "--no-edit")
        else:
            git("commit", "-m", "data: 병합 뒤 집계 재계산")
    return True


def ahead_of_main() -> bool:
    """HEAD에 origin/main에 없는 커밋이 있는가."""
    p = git("rev-list", "--count", "origin/main..HEAD")
    return p.returncode == 0 and p.stdout.strip() not in ("", "0")


def update_runlog_push(branch: str, note: str) -> None:
    st = load_json(CACHE / "run.json")
    if not st or not st.get("log_path"):
        return
    p = Path(st["log_path"])
    log = load_json(p)
    if log:
        log["push"] = {"branch": branch, "ok": True, "note": note[:400]}
        dump_json(p, log)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--message")
    ap.add_argument("--branch-only", action="store_true", help="main을 건너뛰고 바로 claude/news-data로")
    args = ap.parse_args()

    tracked_cache = git("ls-files", ".cache").stdout.strip()
    if tracked_cache:
        raise SystemExit(f".cache/가 git에 추적되고 있다(커밋 금지):\n{tracked_cache[:500]}")

    st = load_json(CACHE / "run.json", {})
    now = now_kst()
    msg = args.message or f"data: run {now.strftime('%Y-%m-%d %H:%M')} KST — 신규 {st.get('new', 0)}, 업데이트 {st.get('updated', 0)}"

    unsafe = unsafe_files()
    for f, why in unsafe.items():
        print(f"⚠ 안전 검사 실패로 커밋에서 제외: {f} — {why[0][:120]}")
    update_runlog_push("main", "main 직접 푸시 시도")
    git("add", "-A", *[p for p in STAGE_PATHS if (ROOT / p).exists()])
    for f in unsafe:
        git("restore", "--staged", f)
    # 규칙 파일은 정기 실행이 바꾸지 않는다: 바뀌었으면 경고만
    changed_rules = [x for x in git("status", "--porcelain", "PLAYBOOK.md", "CLAUDE.md", "config", "scripts", "schemas", ".claude").stdout.splitlines() if x.strip()]
    if changed_rules:
        print("⚠ 규칙·코드 파일 변경은 자동 커밋하지 않는다(사람 검토 필요). 실행 기록 notes에 제안을 남겨라:\n  " + "\n  ".join(changed_rules[:10]))
    staged = git("diff", "--cached", "--name-only").stdout.split()
    if not staged:
        print("커밋할 변경 없음")
        return
    if args.dry_run:
        print(f"[dry-run] {len(staged)}개 파일 · 메시지: {msg}")
        git("restore", "--staged", ".")
        return
    git("commit", "-m", msg, check=True)

    if not args.branch_only:
        for _ in range(3):
            p = git("push", "origin", "HEAD:main")
            if p.returncode == 0:
                print(f"✓ main에 푸시 {git('rev-parse', '--short=8', 'HEAD').stdout.strip()} · {msg}")
                return
            err = p.stderr.lower()
            # '[rejected]'는 main이 앞서 있어 fast-forward가 안 될 때(git이 붙이는 표시)다.
            # '[remote rejected]'(보호 규칙·권한)는 rebase해도 소용없으니 바로 폴백한다.
            behind = ("non-fast-forward" in err) or ("fetch first" in err) or ("[rejected]" in err)
            if behind and rebase_onto_main():
                if not ahead_of_main():
                    print("✓ 같은 변경이 이미 main에 있다 — 푸시할 것 없음")
                    return
                continue
            print(f"main 푸시 거부: {p.stderr.strip()[:300]}")
            break
    update_runlog_push(FALLBACK_BRANCH, "main 직접 푸시 실패 → 폴백 브랜치(Actions가 검증 후 병합)")
    git("add", "data/runs")
    if git("diff", "--cached", "--quiet").returncode != 0:
        git("commit", "--amend", "--no-edit")
    p = git("push", "origin", f"HEAD:refs/heads/{FALLBACK_BRANCH}")
    if p.returncode != 0:
        p = git("push", "--force-with-lease", "origin", f"HEAD:refs/heads/{FALLBACK_BRANCH}")
    if p.returncode == 0:
        print(f"✓ {FALLBACK_BRANCH}에 푸시 (GitHub Actions가 검증 후 main에 병합) · {msg}")
        return
    raise SystemExit(f"✗ 푸시 실패(두 경로 모두): {p.stderr.strip()[:400]}")


if __name__ == "__main__":
    main()
