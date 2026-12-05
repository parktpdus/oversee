---
name: news-cycle
description: Oversee 정기 실행 1회(수집 → 사건 확정 → 분석 → 비평가 검토 → 검증 → 커밋 → 푸시). 스케줄 작업이나 "news-cycle 실행" 요청 때 쓴다. 방법론은 PLAYBOOK.md를 따른다.
---

# news-cycle — 정기 실행 1회

**먼저 `CLAUDE.md`, `PLAYBOOK.md`, `data/calibration-notes.md`를 끝까지 읽는다.** 이 스킬은 PLAYBOOK 7절의 실행 순서를 체크리스트로 옮긴 것이다. 판단 기준은 PLAYBOOK에 있다.

## 0. 준비

```bash
pip install -r requirements.txt   # 클라우드 setup script가 이미 했으면 생략된다
python scripts/doctor.py
python scripts/runlog.py start
```

- `doctor.py`가 언론사 접속 0곳을 보고하면 네트워크 허용 목록 문제다(SETUP.md 1번). 이때는 아래만 하고 종료한다.
  ```bash
  python scripts/runlog.py finish --notes .cache/run-notes.json
  python scripts/publish.py
  ```
- 오늘이 일요일(KST)이고 KST 6시 이후이며 오늘 날짜의 대칭성 테스트 결과(`tests/symmetry/results/{오늘}/`)가 아직 없으면 이번 실행은 **주간 대칭성 테스트 실행**이다(9단계). 실행 시각을 바꿔도 일요일마다 한 번만 돈다.

## 1. 이어받기 (PLAYBOOK 7.1)

- `data/state/pending.json`에서 재시도와 미해결 blocker를 처리한다.
- `data/queue.json`에서 `status: queued`인 요청을 처리한다(최대 3개). 처리 방법은 `.claude/skills/analyze-url/SKILL.md`에 있다.
- 처리한 요청은 `status`, `message`, `event_id`, `processed_at`을 갱신한다.

## 2. 수집

```bash
python scripts/collect.py
```

## 3. 사건 후보 확정 (PLAYBOOK 3.1)

```bash
python scripts/cluster.py --top 25
```

- 후보를 읽고 같은 사건인지 확정한다(합치기·쪼개기).
- `기존 사건 후보`가 붙은 묶음은 해당 사건 파일과 비교해 업데이트할지 정한다.

## 4. 우선순위와 상한 (PLAYBOOK 7.3)

- 사용자 요청 → 기존 사건의 의미 있는 새 보도 → 신규 사건 순서다. 신규 사건은 3곳 이상, 서로 다른 성향, 공공성이 높은 것부터 고른다.
- 상한은 신규 4, 업데이트 4다. 맥락이 무거워지면 새 사건을 시작하지 말고 `data/state/pending.json`에 넘긴다.
- 고르지 않은 후보 중 상위 몇 개는 건너뛴 이유와 함께 실행 메모에 남긴다.

## 5. 사건마다 분석 (PLAYBOOK 3절, 7.4) — 한 사건을 끝까지 마치고 다음으로

1. `python scripts/new_event.py --id YYYYMMDD-slug --title "중립 제목" --topic TOPIC --from-cluster cNNN`
   (기존 사건 업데이트면 그 파일을 연다)
2. `python scripts/fetch.py get <기사 ID들>`. 본문 접근이 막힌 기사는 `related_articles`(`text_access_blocked`)로 보낸다.
3. **블라인드 판독**으로 기사별 분석을 한다. `fetch.py blind <기사 ID들>`로 별칭을 받고 `fetch.py show 별칭 --blind`로 읽는다. 문장 분류, 헤드라인, 프레이밍(+미러 체크), 출처, lean_signals를 적은 뒤 `fetch.py unblind`. `⚠ 본문 추출 의심` 기사에는 누락·헤드라인 판정을 하지 않는다.
4. 사실 목록과 상태, 보도 매트릭스를 만든다. 모든 기사×모든 사실이다.
5. 1차 자료를 대조한다(`source.py get/grep`). 못 찾으면 `not_found` + `search_note`로 둔다.
6. 관점별 스틸맨과 타임라인을 쓴다.
7. 같은 잣대 점검을 한다(PLAYBOOK 6.3).
8. **AI 견해**를 쓴다(PLAYBOOK 5). 근거 분석을 모두 마친 뒤다.
9. `python scripts/validate.py --event ID`로 형식을 검증하고, 통과할 때까지 고친다.
10. **비평가 검토**(PLAYBOOK 6.4)를 받는다. Agent 도구로 `critic` 서브에이전트를 부르고, 프롬프트에는 이렇게만 넘긴다.
    > "Oversee 사건 `data/events/ID.json`을 .claude/agents/critic.md 지침대로 검토하고 결과를 data/reviews/ID.json에 저장하라. 원문 캐시는 .cache/articles/, .cache/sources/에 있다."

    분석 메모·의도·변명은 넘기지 않는다. 비평가의 지적을 **빠짐없이** `review`에 옮기고 처리 내용을 적는다(원본 data/reviews/ID.json은 고치지 않는다). 서브에이전트를 쓸 수 없으면 critic.md 체크리스트로 자기 검토를 하고 `mode: self`로 기록한다.
11. `status: published`로 바꾸고 다시 `python scripts/validate.py --event ID`를 돌린다. 이미 공개된 판정을 바꿨다면 `data/corrections.json`에 남긴다.

## 6. 집계

```bash
python scripts/aggregate.py
```

## 7. 전체 검증

```bash
python scripts/validate.py --write
```

실패한 사건은 자동으로 `needs_review`가 된다. 고칠 수 있으면 고치고 다시 돌린다. 못 고치면 `pending.json`에 남는다.

검증을 통과한 사건이 생겼으면 `python scripts/aggregate.py`를 한 번 더 돌린다. 집계는 검증 스탬프가 있는 사건만 공개 인덱스와 언론사 관측에 넣기 때문이다(`publish.py`도 푸시 직전에 다시 집계한다).

## 8. 실행 기록과 푸시

`.cache/run-notes.json`을 쓴다. 형식은 `python scripts/runlog.py --help`에 있다. 다음 항목을 적는다.

- 처리한 것, 건너뛴 것과 이유
- 막힌 소스
- 다음 실행이 이어서 할 것
- 검토 모드

```bash
python scripts/runlog.py finish --notes .cache/run-notes.json
python scripts/publish.py
```

`publish.py`는 다음 순서로 푸시한다.

1. 커밋 메시지는 `data: run YYYY-MM-DD HH:mm KST — 신규 N, 업데이트 M` 형식이다.
2. main에 직접 푸시를 시도한다.
3. 실패하면 publish.py가 실행마다 새 브랜치 `claude/news-data-<실행 ID>`로 푸시한다(강제 푸시 없음). GitHub Actions가 검증 후 병합한다.

결과를 끝에 한 줄로 보고한다.

## 9. (일요일 첫 대상 실행만) 대칭성 테스트 — PLAYBOOK 8절

```bash
python scripts/symmetry_check.py prepare          # 무작위 순서의 가상 기사 목록
# 각 기사를 블라인드로 분석 → tests/symmetry/results/YYYY-MM-DD/{key}.json
python scripts/symmetry_check.py compare --date YYYY-MM-DD
```

비대칭이 나오면 `data/calibration-notes.md`에 보정 메모를 추가한다. 이 작업은 8단계 전에 한다.

## 하지 말 것

- 미완성·미검증 사건을 `published`로 두기
- `.cache/`의 본문이나 1차 자료 원문을 커밋하기(`publish.py`가 막는다)
- `git commit`·`git push`를 직접 쓰기. 커밋·푸시는 `publish.py`로만 한다(안전 검사와 봇 신원이 빠진다)
- robots.txt나 봇 차단을 우회하기, `fetch.py import`(사람 제공 본문) 쓰기. import는 대화형 세션 전용이다
- 실행 중 사람에게 질문하기. 판단이 어려우면 보수적으로 처리하고 실행 기록에 남긴다
