"""폴백 브랜치(claude/news-data)를 검증한 뒤 main에 합친다. GitHub Actions(merge-news-data.yml)가 부른다.

  python scripts/merge_fallback.py

1. 현재 체크아웃은 claude/news-data다. origin/main 위로 rebase한다.
   충돌하는 데이터 파일은 publish.py와 같은 JSON 단위 병합으로 푼다. 집계는 다시 계산한다.
2. main에 푸시하고 폴백 브랜치를 지운다.
검증(validate.py --ci, --safety, pytest)은 워크플로가 이 스크립트 전에 돌린다. 실패하면 여기까지 오지 않는다.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from publish import FALLBACK_BRANCH, ahead_of_main, git, rebase_onto_main  # noqa: E402


def main() -> None:
    if not rebase_onto_main():
        raise SystemExit("✗ main 위로 rebase하지 못했다(자동 병합 불가 충돌). 사람이 확인해야 한다.")
    if not ahead_of_main():
        print("✓ 폴백 브랜치의 변경이 이미 main에 있다 — 병합할 것 없음")
    else:
        p = git("push", "origin", "HEAD:main")
        if p.returncode != 0:
            raise SystemExit(f"✗ main 푸시 실패: {p.stderr.strip()[:400]}")
        print("✓ main에 병합")
    d = git("push", "origin", "--delete", FALLBACK_BRANCH)
    if d.returncode != 0:
        print(f"⚠ 폴백 브랜치 삭제 실패(다음 실행에 영향 없음): {d.stderr.strip()[:200]}")


if __name__ == "__main__":
    main()
