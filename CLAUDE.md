# CLAUDE.md — 이 저장소에서 일하는 모든 Claude가 지킬 규칙

Oversee는 같은 사건을 여러 언론사가 어떻게 다르게 보도했는지 해부하는 정적 사이트다. Git 저장소가 데이터베이스이고, 분석은 Claude Code 정기 실행이 `PLAYBOOK.md`를 따라 한다.
방법론의 전체 내용은 **PLAYBOOK.md**에 있다. 이 파일은 어겨서는 안 되는 규칙만 모았다.

## 절대 제약

1. **LLM API를 호출하지 않는다.** Anthropic API를 포함해 어떤 LLM API도 코드에서 부르지 않는다. API 키도 두지 않는다. 분석하는 지능은 실행 중인 Claude 자신이다.
2. **기사 전문을 커밋하지 않는다.**
   - 전문은 `.cache/`(gitignore)에만 둔다.
   - 공개 데이터에 남기는 것은 세 가지뿐이다.
     - 메타데이터: 제목, URL, 언론사, 시각
     - 짧은 인용: 1개당 120자 이내, 기사당 5개 이내
     - 분석 결과
   - 문장을 가리킬 때는 텍스트 대신 위치 참조(`{article_id}@s14`)를 쓴다.
   - 1차 자료 발췌는 300자·5개 이내다.
3. **의도를 단정하지 않는다.**
   - 분석 본문에 "거짓말·조작·선동·날조·왜곡" 같은 말을 따옴표 밖에 쓰지 않는다. 전체 목록은 PLAYBOOK 3.16에 있다.
   - 대신 "원문과 다름", "맥락 누락", "헤드라인이 본문보다 강함"처럼 관찰 가능한 말을 쓴다.
   - 의도에 대한 추정은 `ai_view.intent_speculation`에서만 쓰고, 추정이라고 밝히고 다른 설명을 함께 적는다.
4. **사람을 보호한다.** 기자 개인은 프로파일링하지 않는다. 분석 본문에 기자 이름을 쓰지 않는다. 일반인 실명은 쓰지 않는다.
5. **수집 정책을 지킨다.**
   - robots.txt를 따른다(`scripts/robots.py`). 기사 본문은 `OverseeBot`·`Claude-User`·`Claude-Code`가 모두 허용될 때만 가져온다.
   - 정체를 위장하거나 차단(robots.txt, 봇 차단 403/401)을 우회하지 않는다.
   - 포털(네이버·다음) 뉴스 페이지는 수집하지 않는다.
   - 막힌 언론사는 메타데이터로만 쓰고, 그 한계를 공개한다.
6. **추측으로 빈칸을 채우지 않는다.** 확인할 수 없으면 "확인 불가"로 쓰거나 null로 두고 이유를 적는다. 숫자는 원 출처까지 추적하고, 못 찾으면 그렇게 표시한다.

## 설계 원칙

- **근거가 먼저, 견해는 그다음.** 모든 판정은 기사 원문 문장이나 1차 자료로 연결된다(증거 참조 문법: PLAYBOOK 2.2).
- **같은 잣대.** 어떤 성향의 언론이든 같은 기준으로 분석한다. 강한 판정마다 미러 체크(PLAYBOOK 6.2)를 하고, `would_differ`면 판정을 고친다.
- **AI 견해는 숨기지 않되 분리한다.** 확신도, 가장 강한 반론, AI 자신의 편향 가능성을 함께 적는다(PLAYBOOK 5).
- **언론사 성향은 맥락이지 판정 근거가 아니다.** 기사 내용으로 먼저 판정한다(블라인드 판독, PLAYBOOK 3.0). 평소 성향과의 일치·이탈은 aggregate.py가 따로 계산한다.

## 품질 규칙 (validate.py가 강제 — 실패하면 게시되지 않음)

1. 모든 판정·태그·누락 지적에 증거 ID가 있다.
2. 인용은 캐시된 원문과 정확히 일치한다(공백 정규화만 허용).
3. 강한 판정(프레이밍 태그, 품질 2점 이하, consistent가 아닌 헤드라인 판정)에는 `mirror_check`가 있다.
4. 누락 지적에는 다른 가능한 설명이 함께 있다.
5. 금지 표현이 분석 본문의 따옴표 밖에 없다.
6. 기사 원문과 30자 이상 연속 일치하는 텍스트가 인용 필드 밖에 없다(전문 유출 검사).
7. 비평가 검토에 해결되지 않은 blocker가 없다.
8. 검증을 통과하지 못한 사건은 `status: needs_review`로 공개 목록에서 빠지고, 다음 실행이 재시도한다.
9. 검증 스탬프의 내용 해시가 현재 내용과 다르면(검증 뒤 수정) 게시되지 않는다.

## 작업 방식

- 정기 실행은 `.claude/skills/news-cycle/SKILL.md`를 따른다. 단건 URL 분석은 `.claude/skills/analyze-url/SKILL.md`를 따른다.
- 게시 전에는 반드시 비평가 서브에이전트(`.claude/agents/critic.md`)의 검토를 받는다. 서브에이전트를 쓸 수 없으면 같은 체크리스트로 자기 검토를 하고 `review.mode: self`로 기록한다.
- 이미 공개한 판정을 바꾸면 `data/corrections.json`에 남긴다.
- 설계 결정을 바꾸면 `DECISIONS.md`에 이유를 기록한다.
- `derived`·`validation`·`observed` 블록과 `quote_check`는 스크립트가 쓴다. 손으로 고치지 않는다.
- 데이터 커밋·푸시는 `scripts/publish.py`로만 한다. `git commit`·`git push`를 직접 쓰지 않는다. 직접 쓰면 안전 검사(전문 유출·금지 표현)를 건너뛰고, 실행 환경의 개인 이름·이메일이 공개 커밋 기록에 남을 수 있다(publish.py는 봇 신원 `Oversee Bot`으로 커밋한다).
- 실행해서 확인한 것만 "된다"고 보고한다.

## 명령 요약

```bash
python scripts/doctor.py                     # 점검
python scripts/collect.py                    # 수집
python scripts/cluster.py [--search "말"]     # 사건 후보 / 검색
python scripts/fetch.py get|show|find ID     # 본문(.cache)
python scripts/source.py get|grep URL        # 1차 자료(.cache)
python scripts/new_event.py ...              # 사건 뼈대
python scripts/aggregate.py                  # 집계
python scripts/validate.py [--event ID] [--write] [--ci]
python scripts/runlog.py start|finish
python scripts/publish.py                    # 커밋·푸시(main → 실패 시 claude/news-data-<실행 ID>)
pytest -q                                    # 테스트
cd site && npm run build                     # 사이트 빌드
```
