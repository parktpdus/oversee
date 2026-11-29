---
name: analyze-url
description: 기사 URL 하나를 받아 Oversee 방식으로 분석한다(같은 사건의 다른 보도를 찾아 사건 단위로 묶는다). 사용자가 대화형 세션에서 URL을 주거나, data/queue.json 요청을 처리할 때 쓴다.
---

# analyze-url — 단건 URL 분석

규칙은 `CLAUDE.md`, 방법론은 `PLAYBOOK.md`를 따른다. Oversee의 분석 단위는 **사건**이라, URL 하나를 받아도 같은 사건의 다른 언론사 보도를 함께 본다.

## 1. URL 확인

```bash
python scripts/fetch.py get "URL"
```

결과의 `status`를 보고 다음처럼 처리한다.

| status | 처리 |
|---|---|
| `ok` | 다음 단계로 간다 |
| `robots_blocked` | robots.txt가 이 언론사 본문 접근을 거부한 경우다. 우회하지 않는다. 다음 중 하나로 처리한다. |
| `unknown domain` | `config/outlets.yaml`에 없는 언론사다. 분석 대상(국내 언론사, 국제 비교용)이 맞는지 판단한다. 맞으면 outlets.yaml에 `active: false`로 언론사를 추가하고, `data/outlets/`에 평판 성향 프로필을 근거와 함께 만든 뒤 진행한다. 개인 블로그·커뮤니티·포털 페이지는 거절한다. |

`robots_blocked`일 때의 선택지:

- **대화형 세션이고 사용자가 기사 본문을 직접 제공했다면** 그 본문을 쓴다. 사용자가 읽어 붙여 넣은 텍스트다.
  ```bash
  python scripts/fetch.py import "URL" --file 본문.txt
  ```
  분석할 때 `text_source: user_supplied`로 표시한다.
- **그렇지 않으면** 이 기사는 제목·시각만 쓴다. 같은 사건의 다른 언론사 보도로 사건을 분석하고, 이 기사는 `related_articles`(`text_access_blocked`)에 넣는다. 요청자에게 이 사정을 `message`로 알린다.

## 2. 같은 사건의 다른 보도 찾기

```bash
python scripts/collect.py                              # 최신 메타데이터
python scripts/cluster.py --similar ARTICLE_ID --hours 96
python scripts/cluster.py --search "핵심 키워드" --days 5
```

- 기존 사건(`data/events/`)과 같은 사건이면 그 사건을 갱신한다.
- 새 사건이면 `new_event.py`로 만든다. 다른 성향의 언론사 보도를 3.2 기준으로 골라 함께 분석한다.
- 같은 사건을 다룬 다른 언론사 보도가 하나도 없으면 이 기사만으로 사건 파일을 만든다. `controversy`, `coverage_scope_note`에 비교 대상이 없다고 밝히고, AI 견해의 확신도를 그에 맞게 낮춘다.

## 3. 분석 → 비평가 검토 → 검증

`news-cycle` 5단계와 같다(PLAYBOOK 3절, 6.4).

```bash
python scripts/validate.py --event EVENT_ID
python scripts/aggregate.py
python scripts/validate.py --write
```

## 4. 큐 갱신(요청에서 왔을 때)

`data/queue.json`의 해당 요청을 다음처럼 갱신한다.

- `status`: `done` / `rejected` / `failed`
- `event_id`
- `processed_at`(ISO, KST)
- `message`: 한 줄 설명. 예: "사건 20261129-… 에 반영", "robots.txt가 본문 접근을 거부해 제목만 반영"

## 5. 대화형 세션이면

결과 요약과 사건 파일 경로를 사용자에게 알린다. 커밋·푸시는 사용자가 원할 때만 한다(`python scripts/publish.py`).
