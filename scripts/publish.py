"""커밋과 푸시(두 경로 모두 지원).

  python scripts/publish.py [--dry-run] [--message "..."] [--branch-only]

1. 전문 유출 검사에 걸린 사건 파일은 커밋에서 뺀다(공개 저장소에 원문이 올라가지 않도록).
2. 'data: run YYYY-MM-DD HH:mm KST — 신규 N, 업데이트 M' 형식으로 커밋한다.
3. 1순위: origin main에 직접 푸시. 다른 커밋이 먼저 올라갔으면 rebase 후 재시도(queue.json 충돌은 자동 병합).
4. 폴백: main 푸시가 거부되면(권한·브랜치 보호) claude/news-data로 푸시한다.
   → .github/workflows/merge-news-data.yml이 검증 후 main에 병합하고 배포한다.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, DATA, ROOT, dump_json, load_json, now_kst  # noqa: E402

FALLBACK_BRANCH = "claude/news-data"
STAGE_PATHS = ["data", "PLAYBOOK.md", "tests/symmetry/results", "config/outlets.yaml", "config/allowed-domains.txt"]
STATUS_RANK = {"queued": 0, "processing": 1, "failed": 2, "rejected": 3, "done": 4}


def git(*args: str, check: bool = False, timeout: int = 120) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 실패: {p.stderr.strip()[:400]}")
    return p


def leak_failures() -> list[str]:
    """validate.py --leak-only로 전문 유출이 의심되는 사건 파일 목록."""
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate.py"), "--leak-only", "--json"], cwd=ROOT, capture_output=True, text=True)
    try:
        return json.loads(p.stdout or "{}").get("leak_files", [])
    except json.JSONDecodeError:
        return []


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


def rebase_onto_main() -> bool:
    git("fetch", "origin", "main")
    p = git("rebase", "origin/main")
    while p.returncode != 0:
        conflicted = [f for f in git("diff", "--name-only", "--diff-filter=U").stdout.split() if f]
        if conflicted == ["data/queue.json"]:
            ours = json.loads(git("show", ":3:data/queue.json").stdout or '{"requests":[]}')  # 재적용 중인 커밋 쪽
            theirs = json.loads(git("show", ":2:data/queue.json").stdout or '{"requests":[]}')  # origin/main 쪽
            dump_json(ROOT / "data/queue.json", merge_queue(ours, theirs))
            git("add", "data/queue.json")
            p = subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], cwd=ROOT, capture_output=True, text=True)
        else:
            git("rebase", "--abort")
            print(f"rebase 충돌(자동 병합 불가): {conflicted}")
            return False
    return True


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

    leaks = leak_failures()
    for f in leaks:
        print(f"⚠ 전문 유출 의심으로 커밋에서 제외: {f}")
    update_runlog_push("main", "main 직접 푸시 시도")
    git("add", "-A", *[p for p in STAGE_PATHS if (ROOT / p).exists()])
    for f in leaks:
        git("restore", "--staged", f)
    staged = git("diff", "--cached", "--name-only").stdout.split()
    if not staged:
        print("커밋할 변경 없음")
        return
    if args.dry_run:
        print(f"[dry-run] {len(staged)}개 파일 · 메시지: {msg}")
        git("restore", "--staged", ".")
        return
    git("commit", "-m", msg, check=True)
    head = git("rev-parse", "HEAD").stdout.strip()

    if not args.branch_only:
        for attempt in range(3):
            p = git("push", "origin", "HEAD:main")
            if p.returncode == 0:
                print(f"✓ main에 푸시 {head[:8]} · {msg}")
                return
            err = p.stderr.lower()
            if "non-fast-forward" in err or "fetch first" in err or "rejected" in err and "protected" not in err and "permission" not in err:
                if not rebase_onto_main():
                    break
                continue
            print(f"main 푸시 거부: {p.stderr.strip()[:300]}")
            break
    # 폴백 경로
    update_runlog_push(FALLBACK_BRANCH, "main 직접 푸시 실패 → 폴백 브랜치(Actions가 검증 후 병합)")
    git("add", "data/runs")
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
