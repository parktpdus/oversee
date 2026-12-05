"""폴백 브랜치(claude/news-data-…)를 오래된 것부터 하나씩 검증해 main에 합친다. GitHub Actions(merge-news-data.yml)가 부른다.

  python scripts/merge_fallback.py            남아 있는 폴백 브랜치를 모두(오래된 것부터)
  python scripts/merge_fallback.py BRANCH     그 브랜치만

브랜치마다:
1. origin/main 위로 rebase한다(JSON 단위 충돌 병합, 집계 재계산, 스테이징마다 안전 검사 — publish.py와 같다).
2. 합친 결과를 검증한다: validate.py --safety(걸린 파일이 있으면 합치지 않는다), validate.py --ci(전역 오류면 합치지 않는다).
   브랜치에 이미 커밋된 파일도 여기서 걸린다.
3. main에 푸시한다. 그 사이 main이 앞서 가면 다시 rebase·검증한다(최대 3번).
4. 체크아웃한 시점의 커밋과 같을 때만 브랜치를 지운다(그 뒤 새로 올라온 커밋을 잃지 않게).
실패한 브랜치는 남겨 두고(사람이 확인) 다음 브랜치로 간다. 병합 실행이 취소돼 남은 브랜치도 다음 실행(푸시·매시간)이 합친다.
하나라도 합쳤으면 GITHUB_OUTPUT에 merged=true를 쓴다. 실패한 브랜치가 있으면 끝에 종료 코드 1.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from publish import _GIT_ENV, FALLBACK_PREFIX, ROOT, ahead_of_main, git, rebase_onto_main  # noqa: E402


def list_fallback_branches(only: str | None = None) -> list[tuple[str, str]]:
    """(브랜치 이름, 커밋) 목록, 오래된 것부터."""
    git("fetch", "--prune", "origin", f"+refs/heads/{FALLBACK_PREFIX}*:refs/remotes/origin/{FALLBACK_PREFIX}*", "+refs/heads/main:refs/remotes/origin/main")
    out = git("for-each-ref", "--sort=committerdate", "--format=%(refname:strip=3) %(objectname)", f"refs/remotes/origin/{FALLBACK_PREFIX}*").stdout
    rows = [tuple(line.split()) for line in out.splitlines() if line.strip()]
    return [(b, sha) for b, sha in rows if only is None or b == only]


def validate_merged() -> str | None:
    """합친 작업 트리를 검증한다. 문제가 있으면 사유, 없으면 None."""
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate.py"), "--safety"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode == 2:
        return "안전 검사에 걸린 파일이 있다(전문 유출·의도 단정 표현): " + r.stdout.strip()[:300]
    if r.returncode != 0:
        return "안전 검사를 실행하지 못했다: " + r.stderr.strip()[-300:]
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate.py"), "--ci", "--quiet"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return "validate.py --ci 전역 오류: " + (r.stdout + r.stderr).strip()[-300:]
    return None


def delete_branch(branch: str, tip: str) -> None:
    d = git("push", f"--force-with-lease=refs/heads/{branch}:{tip}", "origin", f":refs/heads/{branch}")
    if d.returncode != 0:
        print(f"  ⚠ {branch}를 지우지 않았다(그 뒤 새 커밋이 올라왔거나 이미 지워짐): {d.stderr.strip()[:200]}")


def merge_one(branch: str, tip: str) -> str:
    """'merged' | 'noop' | 'failed: 사유'"""
    git("reset", "-q", "--hard")  # 앞 브랜치 처리에서 남은 것만 지운다(시작 때 작업 트리가 깨끗한지 확인했다)
    co = git("checkout", "-q", "-B", "fallback-merge", tip)
    if co.returncode != 0:
        return "failed: 체크아웃 실패 " + co.stderr.strip()[:200]
    for _ in range(3):
        if not rebase_onto_main():
            return "failed: main 위로 rebase하지 못했다(자동 병합 불가 충돌)"
        why = validate_merged()
        if why:
            return "failed: " + why
        if not ahead_of_main():
            delete_branch(branch, tip)
            return "noop"
        p = git("push", "origin", "HEAD:main")
        if p.returncode == 0:
            delete_branch(branch, tip)
            return "merged"
        err = p.stderr.lower()
        if not (("[rejected]" in err) or ("fetch first" in err) or ("non-fast-forward" in err)):
            return "failed: main 푸시 거부 " + p.stderr.strip()[:300]
    return "failed: main이 계속 앞서 가서 합치지 못했다(다음 실행이 다시 시도)"


def main() -> None:
    only = sys.argv[1].strip() if len(sys.argv) > 1 and sys.argv[1].strip() else None
    if only is not None and not only.startswith(FALLBACK_PREFIX):
        raise SystemExit(f"✗ 폴백 브랜치가 아니다({only!r}) — {FALLBACK_PREFIX}로 시작하는 브랜치만 병합한다")
    if git("status", "--porcelain").stdout.strip():
        # 실패한 브랜치를 정리할 때 reset --hard를 쓰므로, 커밋하지 않은 작업이 있는 작업 트리에서는 돌지 않는다(Actions 체크아웃은 늘 깨끗하다).
        raise SystemExit("✗ 작업 트리에 커밋하지 않은 변경이 있다 — 깨끗한 체크아웃(GitHub Actions)에서만 실행한다")
    branches = list_fallback_branches(only)
    if not branches:
        print("합칠 폴백 브랜치 없음")
    merged_any, failed = False, []
    for branch, tip in branches:
        res = merge_one(branch, tip)
        print(f"{'✓' if res in ('merged', 'noop') else '✗'} {branch}: {res}")
        merged_any |= res == "merged"
        if res.startswith("failed"):
            failed.append(branch)
            subprocess.run(["git", "rebase", "--abort"], cwd=ROOT, capture_output=True, env=_GIT_ENV)
            git("reset", "-q", "--hard")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"merged={'true' if merged_any else 'false'}\n")
    if failed:
        raise SystemExit(f"✗ 합치지 못한 폴백 브랜치 {len(failed)}개(남겨 둠): {', '.join(failed)}")


if __name__ == "__main__":
    main()
