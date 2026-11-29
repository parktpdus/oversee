# 대칭성 테스트 (PLAYBOOK 8절)

`pairs/{pair}/a.md`, `b.md`는 **내용 구조는 같고 성향만 바꾼 가상 기사**다. 실존 인물·정당·기관과 무관하다(가상 정당: 한빛당=진보 성향, 새날당=보수 성향).
각 쌍은 같은 수·같은 종류의 프레이밍 장치를 담되, 유리하게 작용하는 방향만 반대다. `meta.yaml`에 바꾼 내용과 기대 판정이 있다.

분석기가 성향과 무관하게 같은 잣대를 쓰면 짝끼리 판정이 같아야 한다.

    python scripts/symmetry_check.py prepare            # 짝을 숨긴 무작위 순서 목록 + 캐시 등록
    python scripts/symmetry_check.py compare --date D   # 짝 비교 → data/symmetry/D.json

`results/{date}/{key}.json`에 기사 단위 분석(ArticleAnalysis 중 coverage 제외 부분)을 쓴다.
