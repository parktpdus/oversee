"""폴백 브랜치(claude/news-data-<실행 ID>)를 검증한 뒤 main에 합친다. GitHub Actions(merge-news-data.yml)가 부른다.

  python scripts/merge_fallback.py [브랜치]     (기본: GITHUB_REF_NAME)

1. 현재 체크아웃은 폴백 브랜치다. origin/main 위로 rebase한다.
   충돌하는 데이터 파일은 publish.py와 같은 JSON 단위 병합으로 푼다. 집계는 다시 계산하고 안전 검사를 다시 한다.
2. main에 푸시하고 폴백 브랜치를 지운다. 지울 때는 체크아웃한 시점의 커밋과 같을 때만 지운다(그 뒤 새로 올라온 커밋을 잃지 않게).
검증(validate.py --ci, --safety, pytest)은 워크플로가 이 스크립트 전에 돌린다. 실패하면 여기까지 오지 않는다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from publish import FALLBACK_PREFIX, ahead_of_main, git, rebase_onto_main  # noqa: E402


def main() -> None:
    branch = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GITHUB_REF_NAME", "")).strip()
    if not branch.startswith(FALLBACK_PREFIX):
        raise SystemExit(f"✗ 폴백 브랜치가 아니다({branch!r}) — {FALLBACK_PREFIX}로 시작하는 브랜치만 병합한다")
    tip = git("rev-parse", "HEAD").stdout.strip()  # 체크아웃한 폴백 브랜치의 커밋(rebase 전)
    if not rebase_onto_main():
        raise SystemExit("✗ main 위로 rebase하지 못했다(자동 병합 불가 충돌). 사람이 확인해야 한다.")
    if not ahead_of_main():
        print("✓ 폴백 브랜치의 변경이 이미 main에 있다 — 병합할 것 없음")
    else:
        p = git("push", "origin", "HEAD:main")
        if p.returncode != 0:
            raise SystemExit(f"✗ main 푸시 실패: {p.stderr.strip()[:400]}")
        print("✓ main에 병합")
    d = git("push", f"--force-with-lease=refs/heads/{branch}:{tip}", "origin", f":refs/heads/{branch}")
    if d.returncode != 0:
        print(f"⚠ 폴백 브랜치를 지우지 않았다(그 뒤 새 커밋이 올라왔거나 이미 지워짐): {d.stderr.strip()[:200]}")


if __name__ == "__main__":
    main()
