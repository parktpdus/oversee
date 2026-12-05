# Oversee 운영 설정

이 저장소를 GitHub에 올리고, Claude 예약 작업이 하루 몇 번 뉴스를 분석해 사이트에 자동으로 올리게 하는 방법이다. 처음 한 번만 하면 된다.

구조는 이렇다.

- **분석(지능이 필요한 일):** Claude Code 클라우드 예약 작업이 `PLAYBOOK.md`를 따라 한다. 코드에는 LLM API 호출이 없고 API 키도 없다.
- **수집·검증·배포(결정적인 일):** GitHub Actions가 한다(`.github/workflows/`, DECISIONS D-014).
- **데이터베이스:** 이 Git 저장소다. 기사 전문은 커밋하지 않는다(`.cache/`, CLAUDE.md 2).

예상 소요 시간: 20~30분.

---

## 1. GitHub 저장소와 Pages

1. GitHub CLI로 로그인한다.
   ```bash
   gh auth login
   ```
2. 저장소를 만들고 올린다. GitHub Pages를 무료로 쓰려면 공개 저장소여야 한다(공개 데이터만 들어 있다).
   ```bash
   gh repo create oversee --public --source=. --push
   ```
3. **Pages를 켠다.** 저장소 Settings → Pages → Build and deployment → Source를 **GitHub Actions**로 고른다.
4. **Actions 쓰기 권한을 준다.** Settings → Actions → General → Workflow permissions를 **Read and write permissions**로 바꾼다. 매시간 수집·분석 요청 큐·폴백 병합 워크플로가 `data/`에 커밋하기 때문이다.
5. 첫 배포: Actions 탭 → **deploy** → Run workflow. 끝나면 사이트가 `https://<계정>.github.io/oversee/`에 열린다.

| 워크플로 | 언제 | 하는 일 |
|---|---|---|
| deploy | main의 데이터·코드가 바뀔 때, 수동 | 테스트 → 집계 → 검증(기사 원문을 robots.txt 정책대로 다시 받아 대조) → 사이트 빌드 → Pages 배포. 재검증을 통과한 기록은 `ci-ledger` 브랜치에 남긴다 |
| collect (metadata) | 매시간 37분 | 기사 제목·URL·언론사·시각만 수집(본문은 받지 않음) |
| merge news data | `claude/news-data-…`에 푸시될 때, 매시간 52분 | 남은 폴백 브랜치를 오래된 것부터 합친 결과로 검증한 뒤 main에 올리고 배포(병합한 브랜치는 삭제) |
| issue to queue | '분석 요청' 이슈가 열릴 때 | 사이트의 요청 양식이 연 이슈를 `data/queue.json`에 넣고 답글 |

검증을 통과하지 못한 사건은 사이트에 실리지 않는다. 데이터에 기사 전문이나 의도 단정 표현이 있으면 커밋과 병합이 멈춘다.

`ci-ledger` 브랜치는 지우지 않는다. 배포 워크플로가 '이 사건은 원문 재검증을 통과했다'는 기록을 두는 곳이라, 지우면 다음 배포가 지난 사건을 전부 다시 받는다. 그 사이 기사가 삭제된 사건은 사이트에서 빠진다.

---

## 2. Claude 클라우드 환경

예약 작업이 쓸 클라우드 환경을 만든다(공식 문서 2026-12-05 확인: code.claude.com/docs/en/cloud-environments).

1. **GitHub 연결:** claude.ai/code에 들어가 GitHub 승인을 한다. Claude GitHub 앱 설치 안내가 나오면 따르고, 접근할 저장소는 `<계정>/oversee` 하나만 고른다.
2. **환경 만들기:** claude.ai/code의 메시지 입력창 아래 줄 **첫 번째 버튼(환경 선택)** → 메뉴 맨 아래 **New environment**.
3. **네트워크 접근:** **Limited**를 고른다.
   - **Allow package managers**는 체크된 채로 둔다(PyPI·npm 등 설정 스크립트가 쓰는 저장소가 기본 허용 목록에 들어 있다).
   - **Allowed domains** 칸에 `config/allowed-domains.txt`의 내용을 그대로 붙여 넣는다(165줄, 한 줄에 도메인 하나, 언론사·1차 자료 도메인). `*.go.kr`처럼 `*.`로 시작하면 하위 도메인 전체다.
   - 공개 저장소의 원본 주소: `https://raw.githubusercontent.com/<계정>/oversee/main/config/allowed-domains.txt`
   - 언론사를 더하면 `python scripts/gen_allowed_domains.py`로 목록을 다시 만들고 환경에도 붙여 넣는다.
   - (예전 화면의 '사용자 지정(Custom)'은 지금 Limited + Allowed domains다.)
4. **Setup script:**
   ```bash
   pip install -r requirements.txt && cd site && npm ci
   ```
   환경에서 세션을 처음 열 때 한 번 돌고 결과가 약 7일 캐시된다. 약 5분 안에 끝나야 캐시된다.
5. **Environment variables·Network secrets:** 비워 둔다. 분석에 API 키가 필요 없다.
6. **Add environment**로 저장한다.
7. **확인(선택):** 이 환경으로 세션을 하나 열고 `python scripts/doctor.py`를 실행한다. '언론사 접속 0곳'이면 허용 도메인 목록이 빠진 것이다.

---

## 3. 예약 작업(정기 실행)

claude.ai/code/routines → **New task**(메뉴가 나오면 **Set up manually**)에서 만든다. Claude Code에서 `/schedule`로도 만들 수 있다.

- **이름:** 예) Oversee 정기 분석
- **Repository:** `<계정>/oversee` / **Cloud environment:** 2단계에서 만든 환경
- **모델:** 입력창의 모델 선택에서 구독에 포함된 모델을 고른다. 추가 사용량(usage credits)이 필요한 모델이면 실행을 건너뛰고 작업이 꺼질 수 있다.
- **저장소·환경:** 1·2단계에서 만든 것
- **일정(Trigger → Schedule):** 하루 두 번(한국 시각 03:07, 08:07). 정각은 몇 분 늦게 시작될 수 있어 7분에 돈다. 프리셋(매일 등)은 지역 시간대로 돌고, 직접 쓰는 cron은 편집 창의 **Custom**에 넣는다(직접 쓴 cron은 UTC로 읽고, `CRON_TZ=` 접두어를 따른다).
  ```
  CRON_TZ=Asia/Seoul 7 3,8 * * *
  ```
  `CRON_TZ`를 쓸 수 없는 화면이면 UTC로 `7 18,23 * * *`을 넣는다(전날 18:07·23:07 UTC = KST 03:07·08:07).
  - 새벽 3시 실행은 전날 저녁까지의 보도를, 아침 8시 실행은 아침 보도를 다룬다.
  - 사용량에 여유가 있으면 횟수를 늘린다(예: `CRON_TZ=Asia/Seoul 7 3,8,18 * * *`). 실행당 처리 상한은 PLAYBOOK 7.3에 있다.
- **프롬프트(Instructions):**
  ```
  이 저장소의 news-cycle 스킬(PLAYBOOK.md 7절)을 1회 수행하라. 규칙은 CLAUDE.md를 따른다. 결과는 scripts/publish.py로 main 브랜치에 푸시하고, 실패하면 publish.py가 claude/news-data-로 시작하는 브랜치에 푸시한다.
  ```

**푸시 브랜치에 대해.** 공식 문서(2026-11-29 확인)에 따르면 예약 작업은 프롬프트가 다른 브랜치를 지정하지 않으면 `claude/`로 시작하는 브랜치에만 푸시한다. 그래서 프롬프트에 main을 적었다.

- main 푸시가 거부되면(권한·브랜치 보호) `scripts/publish.py`가 자동으로 실행마다 새 브랜치 `claude/news-data-<실행 ID>`에 푸시한다(강제 푸시 없음). 그러면 merge news data 워크플로가 검증한 뒤 main에 합치고 그 브랜치를 지운다.
- main에 보호 규칙(ruleset)을 걸면 수집·분석 요청 큐·폴백 병합 워크플로(GitHub Actions)의 main 푸시도 막힐 수 있다. 처음에는 걸지 않기를 권한다. 건다면 이 워크플로들이 계속 main에 쓸 수 있는지 Actions 로그로 확인한다.

**처음 한 번 돌려 보기.** 작업 상세 화면에서 **Run now**를 누른다. 30분~1시간쯤 걸린다. 끝나면 다음을 확인한다.

- `data/runs/`에 새 실행 기록이 생겼는지(처리한 것, 건너뛴 것, 막힌 소스)
- Actions의 deploy가 성공했는지
- 사이트 '오늘의 사건'에 새 사건이 보이는지

---

## 4. 요금제와 사용량

- 정기 실행 1회는 수집, 기사 본문 판독, 사건 분석, 비평가 서브에이전트 검토까지 해서 **사용량을 많이 쓴다.** 리허설에서 비평가 검토 한 번에 수십만 토큰이 들었다.
- 공식 문서에는 시간당 사용 한도만 있고 요금제별 일일 상한은 적혀 있지 않다(2026-11-29 확인). 실행 도중 한도에 걸리면 그 실행은 멈추고, 다음 실행이 `data/state/pending.json`에서 이어받는다. 반쯤 된 사건은 검증을 통과하지 못하므로 사이트에 실리지 않는다.
- 기본값은 Pro 요금제 기준으로 잡았다(하루 2번, 실행당 신규 2·업데이트 2). 첫 실행 뒤 claude.ai/settings/usage에서 1회 사용량을 보고 조절한다.
  - 빠듯하면 하루 한 번으로 줄이거나(`CRON_TZ=Asia/Seoul 7 3 * * *`) 실행당 상한을 1로 낮춘다(PLAYBOOK 7.3).
  - 아침 8시 실행은 오전에 직접 쓰는 Claude 사용량과 같은 한도 구간에 걸릴 수 있다.
  - 추가 사용량(usage credits)을 꺼 두면 한도를 넘어도 요금이 나가지 않는다. 그 실행만 멈추고 다음 실행이 이어받는다.
- GitHub Actions는 공개 저장소면 무료다.

---

## 5. 본문을 가져오지 못하는 언론사

robots.txt가 Claude 계열 자동 접근을 거부하는 언론사(2026-12-05 확인: 한겨레·한국일보·MBN·BBC·뉴욕타임스·가디언)는 **제목·시각만** 쓴다. 우회하지 않는다(CLAUDE.md 5). 사이트는 이 한계를 사건마다 공개한다.

정당한 방법으로 범위를 넓힐 수 있다.

1. **라이선스 데이터:** 한국언론진흥재단 빅카인즈(BIG KINDS) 같은 뉴스 데이터베이스는 이용 약관과 API 조건을 확인해야 한다(기관·유료 조건이 있을 수 있다).
2. **언론사에 요청:** 비상업 미디어 리터러시 연구라는 목적을 밝히고, robots.txt에서 `OverseeBot`·`Claude-User`·`Claude-Code` 접근을 허용해 달라고 요청한다.
3. **사람이 읽은 본문:** 대화형 세션에서 사람이 직접 읽고 붙여 넣는 `python scripts/fetch.py import URL --file 본문.txt`가 있다. 출처는 `user_supplied`로 공개 표시된다. 정기 실행에서는 쓰지 않는다.

---

## 6. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| `doctor.py`가 언론사 접속 0곳 | 클라우드 환경의 네트워크가 사용자 지정이고 허용 목록이 붙어 있는지 |
| deploy는 성공했는데 새 사건이 없다 | Actions 로그의 `manifest: 게시 가능 N개, 제외 M개`와 제외 사유. 원문 재검증 실패(언론사가 Actions IP를 막는 경우 등)면 그 사건은 게시되지 않는다 |
| `claude/news-data-…` 브랜치가 남아 있다 | merge news data 워크플로가 합친 결과의 검증(안전 검사 포함)이나 자동 병합에 실패한 것이다. 로그를 보고 데이터를 고친다. 매시간 다시 시도하고, 다음 실행은 새 브랜치를 쓰므로 남은 브랜치를 덮어쓰지 않는다 |
| 언론사 수집이 계속 실패 | `data/state/source-health.json`, `python scripts/doctor.py`. 피드 주소가 바뀌었으면 `config/outlets.yaml`을 고친다 |
| 분석 요청 이슈에 답글이 없다 | 이슈 제목이 '분석 요청'으로 시작하는지, Actions 쓰기 권한이 있는지 |
| collect·issue to queue가 '--no-fallback'으로 실패 | main 푸시가 거부됐다(보호 규칙 등). 봇은 폴백 브랜치를 만들지 않는다. 보호 규칙을 확인한다 |
| 기사 카드에 '분석 뒤 다시 받은 본문이 달라졌습니다'가 뜬다 | 정상이다. 기사가 게시 뒤 고쳐졌거나 페이지 구성이 바뀐 경우로, 인용한 문장은 그대로임을 문장 단위로 확인했다(DECISIONS D-017). 다음 정기 실행이 그 사건을 업데이트할 때 바뀐 부분이 판정에 닿는지 다시 본다 |
| '분석 때와 본문 추출 결과가 다릅니다'가 여러 기사에 뜬다 | 본문 추출 도구 버전이 분석 때와 다르다. `requirements.txt`의 고정 버전을 확인한다. deploy 로그에 경고가 남는다 |
| deploy 로그에 '인용한 문장이 분석 뒤 바뀌었거나 빠졌다'로 제외된 사건 | 언론사가 인용한 문장을 고치거나 지웠다. 다음 정기 실행이 사건을 다시 분석해야 게시된다 |

## 7. 사람이 하는 일

정기 실행은 `PLAYBOOK.md`·`CLAUDE.md`·`config/`·`scripts/`를 자동으로 바꾸지 않는다. 방법론 개선 제안은 실행 기록(`data/runs/`)의 notes와 `data/calibration-notes.md`에 남는다. 사람이 검토해 반영하고, 설계 결정을 바꾸면 `DECISIONS.md`에 이유를 적는다. 이미 공개한 판정을 바꾸면 `data/corrections.json`에 남는다.
