"""Oversee 검증기 — PLAYBOOK 6.1의 규칙을 강제한다.

  python scripts/validate.py                    전체 검증(캐시 원문 대조 포함), 결과만 출력
  python scripts/validate.py --event ID         한 사건만
  python scripts/validate.py --write            검증 스탬프·quote_check 기록, 실패 사건은 needs_review로
  python scripts/validate.py --ci --manifest site/src/generated/manifest.json [--live --ledger PATH]
        CI 모드: 스탬프(해시·검증기 버전) 대조 + 캐시 없이 가능한 모든 검사 → 게시 가능 목록.
        --live: 에이전트가 쓴 quote_check·stats를 믿지 않는다. 장부(--ledger, CI 전용 캐시)에 없는 내용 해시의
        사건은 기사 원문과 1차 자료를 robots.txt 정책대로 직접 다시 받아 전체 검증을 하고, 통과해야만 장부에 올려 게시한다.
        다시 받지 못하면(차단·오류) 게시하지 않는다(fail-closed).
  python scripts/validate.py --safety --json    공개 저장소 커밋 전 안전 검사(전문 유출·의도 단정·형식)만. publish.py가 쓴다.

종료 코드: 0 성공(실패 사건은 목록에서 빠질 뿐) · 1 전역 실패 · --strict면 실패 사건이 하나라도 있으면 1.
--safety: 0 이상 없음 · 2 걸린 파일 있음(목록은 출력) · 1 검사 실패.
"""
from __future__ import annotations

import argparse
import copy
import glob
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ARTICLE_INDEX_DIR,
    CACHE,
    DATA,
    EVENTS_DIR,
    INTENT_ALLOWED,
    ROOT,
    RUNS_DIR,
    VALIDATOR_VERSION,
    _QUOTED,
    dump_json,
    find_forbidden,
    iso,
    iter_event_files,
    iter_outlet_files,
    load_cached_article,
    load_json,
    normalize_for_check,
    normalize_ws,
    now_kst,
    parse_dt,
    schema_errors,
    sha256_text,
    split_sentences,
)

LEAK_WINDOW = 20  # 정규화(한글·영숫자만) 후 연속 일치 글자 수: 이 길이 조각이 원문과 같으면 '일치'로 센다
LEAK_RUN_MAX = 30  # 한 번에 이어지는 일치가 이보다 길면 실패
LEAK_TOTAL_MAX = 150  # 기사 하나와 일치한 글자 총량 상한(조각 나눠 붙이기 방지)
STRONG_HEADLINE = {"stronger", "weaker", "different", "quote_shield"}
LETTER = {"fact": "F", "claim": "C", "interpretation": "I", "opinion": "O"}
REF_RE = re.compile(r"^(F\d+|P\d+(?:#e\d+)?|([a-z][a-z0-9]{1,20}-[0-9a-f]{10})(?:#q(\d)|@s(\d+)|#(h))?)$")
JOURNALIST_RE = re.compile(r"[가-힣]{2,4}\s?기자(?!단|회|협회|실|들|간|층|석|직)|기자\s[가-힣]{2,4}(?=\s|$|[.,])")
# '기자'라는 일반 명사를 쓴 문장(기자 해석, 현장 기자, 문장들과 기자)을 이름으로 보지 않기 위한 예외
_NOT_NAME_BEFORE = {"언론사", "현장", "취재", "출입", "사진", "영상", "담당", "해당", "소속", "여러", "외신", "방송", "신문", "통신사", "전문", "경제", "정치", "사회",
                    "함께", "자신", "모든", "다른", "일부", "현직", "전직", "같은", "이번", "당시", "국내", "해외", "기사"}
_NOT_NAME_AFTER = re.compile(r"^(자신|개인|본인|해석|판단|이름|실명|평가|견해|의견|전망|추정|문장|스스로|입장|시각|관점|표현|설명|서술)")
_PARTICLE_END = re.compile(r"(과|와|의|을|를|에|로|는|며|면|도|서|께)$")


_NAME_BEFORE_RE = re.compile(r"([가-힣]{2,4})\s?기자(?!단|회|협회|실|들|간|층|석|직)")
_NAME_AFTER_RE = re.compile(r"기자\s([가-힣]{2,4})(?=\s|$|[.,])")


def journalist_name_hit(text: str) -> str | None:
    """분석 본문에서 기자 이름으로 보이는 첫 표현('홍길동 기자', '기자 홍길동').
    '기자 해석', '현장 기자', '문장들과 기자'처럼 일반 명사로 쓴 것은 건너뛴다. 두 형태를 따로 찾아 겹친 경우도 놓치지 않는다."""
    for m in _NAME_BEFORE_RE.finditer(text):
        before, after = m.group(1), text[m.end():].lstrip()
        if before in _NOT_NAME_BEFORE or _PARTICLE_END.search(before) or _NOT_NAME_AFTER.match(after):
            continue
        return m.group(0)
    for m in _NAME_AFTER_RE.finditer(text):
        if not _NOT_NAME_AFTER.match(m.group(1)):
            return m.group(0)
    return None
HEDGE_RE = re.compile(r"추정|추측|가능성이\s?있|가능성도\s?있|가능성을|보인다|보일\s?수|짐작|아닐까|일\s?수\s?있|수도\s?있|것으로\s?보")
CERTAIN_RE = re.compile(r"확실|분명히|틀림없|다른\s?가능성(?:은|이)\s?없|명백|단정할\s?수\s?있|의심의\s?여지")

# 분석 본문에서 뺄 경로: 원문 텍스트(인용·발췌)·메타데이터·스크립트가 쓰는 블록·열거값
EXCLUDE_TEXT_PATHS = [
    re.compile(r"^articles/\d+/quotes/\d+/text$"),
    re.compile(r"^(articles|related_articles)/\d+/(title|url)$"),
    re.compile(r"^primary_sources/\d+/(excerpts/\d+/text|url|title|publisher)$"),
    re.compile(r"^(derived|validation)(/|$)"),
    re.compile(r"^articles/\d+/quote_check(/|$)"),
    re.compile(r"(^|/)(id|status|kind|type|technique|verdict|axis|genre|topic|scope|track|severity|mode|stance|finding|materiality|significance|answer|text_source|reason_not_analyzed|outlet_id|article_id|fact_id|evidence/\d+|basis/\d+|first_known_evidence/\d+|article_ref|source_ref|origin|countries/\d+|at|written_at|reviewed_at|created_at|updated_at|published_at|modified_at|accessed_at|first_known_at|start|end|run_id|sentence_labels|model)$"),
]
INTENT_PATH = re.compile(r"^ai_view/intent_speculation/")


@dataclass
class Result:
    event_id: str
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    leak: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    quote_checks: dict = field(default_factory=dict)
    drift: dict = field(default_factory=dict)  # 실시간 재검증: 분석 뒤 원문이 바뀐 기사

    @property
    def passed(self) -> bool:
        return not self.errors


# ---------------------------------------------------------------------------
def content_hash(event: dict) -> str:
    """검증 스탬프 해시: validation·derived(스크립트가 다시 계산)만 빼고 quote_check·review를 포함한 전체."""
    e = copy.deepcopy(event)
    e.pop("validation", None)
    e.pop("derived", None)
    return sha256_text(json.dumps(e, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def quotes_hash(article: dict) -> str:
    q = [{"id": x["id"], "text": normalize_ws(x["text"]), "si": x.get("sentence_index")} for x in article.get("quotes", [])]
    return sha256_text(json.dumps(q, ensure_ascii=False, sort_keys=True))


def walk_strings(obj, path: str = ""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{path}/{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}/{i}")


def analysis_texts(event: dict):
    for p, s in walk_strings(event):
        if any(rx.search(p) for rx in EXCLUDE_TEXT_PATHS):
            continue
        yield p, s


def _leaknorm(s: str) -> str:
    """유출 검사용: NFKC 후 한글·영숫자만 남긴다(구두점·공백·기호를 끼워 넣는 우회 방지)."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", normalize_for_check(s))


def all_cached_texts() -> dict[str, str]:
    """실행 중 캐시에 있는 모든 기사 본문(심층 분석 여부와 무관)."""
    out = {}
    for p in glob.glob(str(CACHE / "articles" / "*.json")):
        rec = load_json(Path(p), {})
        if rec.get("text") and rec.get("provenance") != "synthetic":
            out[rec.get("id", Path(p).stem)] = rec["text"]
    import common  # monkeypatch된 캐시 경로도 반영(테스트)

    for p in glob.glob(str(common.CACHE_ARTICLES / "*.json")):
        rec = load_json(Path(p), {})
        if rec.get("text"):
            out.setdefault(rec.get("id", Path(p).stem), rec["text"])
    return out


def check_leak(event: dict, texts_by_article: dict[str, str]) -> list[str]:
    """인용·발췌·제목 밖 분석 텍스트에 기사 원문이 들어갔는지. 긴 연속 일치와 조각 누적을 모두 본다."""
    problems: list[str] = []
    windows: dict[str, str] = {}
    norm_texts = {aid: _leaknorm(t) for aid, t in texts_by_article.items()}
    for aid, t in norm_texts.items():
        for i in range(0, max(0, len(t) - LEAK_WINDOW + 1)):
            windows.setdefault(t[i : i + LEAK_WINDOW], aid)
    if not windows:
        return problems
    total: dict[str, int] = {}
    for p, s in analysis_texts(event):
        t = _leaknorm(s)
        i = 0
        while i <= len(t) - LEAK_WINDOW:
            aid = windows.get(t[i : i + LEAK_WINDOW])
            if not aid:
                i += 1
                continue
            j = i + LEAK_WINDOW
            src = norm_texts[aid]
            while j < len(t) and t[i : j + 1] in src:
                j += 1
            run = j - i
            total[aid] = total.get(aid, 0) + run
            if run > LEAK_RUN_MAX:
                problems.append(f"전문 유출 의심 [{p}]: {aid} 원문과 {run}자 연속 일치(구두점·공백 제외) «{t[i:i+30]}…» → 인용(quotes)이나 문장 위치(@s)로 바꾸고 본문은 요약해 써라")
            i = j
    for aid, n in total.items():
        if n > LEAK_TOTAL_MAX:
            problems.append(f"전문 유출: {aid} 원문과 일치한 조각 총 {n}자(상한 {LEAK_TOTAL_MAX}) — 조각을 이어 붙여도 원문 복사다")
    # 글자 몇 개를 끼우거나 조사·어미만 바꾼 복사: 8글자 조각 단위 포함률과 공유 조각 수로 본다
    grams = {aid: {t[i : i + 8] for i in range(0, max(0, len(t) - 7))} for aid, t in norm_texts.items()}
    shared: dict[str, set] = {aid: set() for aid in grams}
    for p, s in analysis_texts(event):
        t = _leaknorm(s)
        if len(t) < 40:
            continue
        sg = {t[i : i + 8] for i in range(0, len(t) - 7)}
        for aid, g in grams.items():
            inter = sg & g
            shared[aid] |= inter
            if len(sg) and len(inter) / len(sg) >= 0.5 and len(inter) >= 25:
                problems.append(f"전문 유출 의심 [{p}]: {aid} 원문과 8글자 조각 {len(inter) / len(sg):.0%}가 겹친다(글자 바꿔 넣기·어미 바꾸기도 복사다)")
    for aid, g in shared.items():
        if len(g) > 160:
            problems.append(f"전문 유출: {aid} 원문과 겹치는 8글자 조각이 분석 전체에 {len(g)}개(상한 160)")
    return problems


def index_titles() -> dict[str, str]:
    out = {}
    for f in sorted(ARTICLE_INDEX_DIR.glob("*.json")):
        idx = load_json(f, {})
        for row in idx.get("rows", []):
            out[row[0]] = row[3]
    return out


def index_times() -> dict[str, str]:
    """기사 ID → 수집 인덱스(피드)의 발행 시각"""
    out = {}
    for f in sorted(ARTICLE_INDEX_DIR.glob("*.json")):
        idx = load_json(f, {})
        cols = idx.get("cols") or []
        if "published_at" not in cols:
            continue
        k = cols.index("published_at")
        for row in idx.get("rows", []):
            out[row[0]] = row[k]
    return out


def is_news_url(url: str) -> bool:
    from source import is_news_domain

    return is_news_domain(url)


def is_primary_domain(url: str) -> bool:
    """config/primary-sources.yaml의 도메인(와일드카드 포함)에 속하는가. 클라우드 네트워크 허용 목록과 같은 기준."""
    from common import CONFIG, domain_of, load_yaml

    host = domain_of(url)
    for src in load_yaml(CONFIG / "primary-sources.yaml")["sources"]:
        for d in src.get("domains", []):
            d = d.lower()
            if d.startswith("*."):
                if host.endswith(d[1:]) or host == d[2:]:
                    return True
            elif host == d or host == "www." + d or "www." + host == d:
                return True
    return False


# ---------------------------------------------------------------------------
# ── 실시간 재검증: 분석 뒤 바뀐 원문(DECISIONS D-017) ──────────────────────
SENT_HASH_LEN = 12  # 문장별 해시 앞 12자리(본문을 싣지 않고 문장 단위로 대조)
DRIFT_MIN_OVERLAP = 0.5  # 분석한 문장의 절반 이상이 그대로 있어야 같은 기사로 본다
LIVE_CHECK_VERSION = "3"  # 실시간 재검증 규칙이 바뀌면 올린다(장부의 옛 통과 기록은 다시 검증)


def sentence_hashes(sents: list[str]) -> list[str]:
    return [sha256_text(normalize_ws(x))[:SENT_HASH_LEN] for x in sents]


def _lib_version(extractor: str | None) -> str | None:
    m = re.search(r"trafilatura ([0-9][0-9.]*)", extractor or "")
    return m.group(1) if m else None


def extractor_changed(ref: dict, cur: dict) -> bool:
    """분석 때와 지금 본문 추출 도구가 다른가(trafilatura 버전·추출 규칙 버전, 둘 다 있으면 lxml 등 추출 라이브러리 버전 묶음까지).
    다르면 원문 변경과 추출 차이를 가릴 수 없다."""
    if _lib_version(ref.get("extractor")) != _lib_version(cur.get("extractor")):
        return True
    if str(ref.get("extract_version") or "1") != str(cur.get("extract_version") or "1"):
        return True
    a, b = ref.get("extract_libs"), cur.get("extract_libs")
    return bool(a and b and a != b)


def page_title_of(c: dict | None) -> str:
    """캐시 기록의 페이지 자체 제목. 새 기록은 page_title(페이지에서 읽은 그대로, 없으면 빈 문자열)을 쓰고,
    옛 기록은 title을 쓴다(옛 기록의 title은 페이지 제목이 없을 때 수집 인덱스 제목으로 채워졌을 수 있다)."""
    if not c:
        return ""
    return (c.get("page_title") if "page_title" in c else c.get("title")) or ""


# 게시판 목록 주소(새 글이 올라오면 내용이 밀린다). 개별 문서 주소는 목록 쪽 매개변수(page=1 등)가 붙어 있어도 문서로 본다.
_DOC_PATH = re.compile(r"(?i)(view|info|detail|read|show)[^/]*$")
_DOC_PARAM = re.compile(r"(?i)[?&](nttSn|nttId|nttNo|seq|idx|no|num|id|articleId|newsId|docId|bbsSn|sn|boardSeq|dataSid|list_no|postId|artclSn)=\w")
_LIST_PATH = re.compile(r"(?i)(?:ntt|bbs|board)?list(?:\.(?:do|jsp|php|aspx?|html?))?$")
_LIST_PARAM = re.compile(r"(?i)[?&](?:act|mode|cmd)=list\b|[?&](?:page|pageIndex|pageNo|currPage|cpage)=\d")


def is_listing_url(url: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    last = parts.path.rstrip("/").rsplit("/", 1)[-1]
    q = "?" + parts.query if parts.query else ""
    if _DOC_PATH.search(last):
        return False
    if _LIST_PATH.search(last):
        return True  # 경로 자체가 목록(list.do?id=7&page=2의 id는 게시판 번호일 수 있다)
    if _DOC_PARAM.search(q):
        return False
    return bool(_LIST_PARAM.search(q))


def check_event(event: dict, path: Path, *, ci: bool, titles: dict[str, str] | None = None, live_ref: dict[str, dict] | None = None) -> Result:
    """live_ref: 실시간 재검증(--live)에서 스탬프된 quote_check(기사 ID → 기록). 다시 받은 원문의 해시가 기록과 다르면
    분석 뒤 원문이 바뀐 것으로 보고, 인용이 현재 원문에 있는지만 확인한다(문장 위치는 분석 당시 판본 기준이라 대조하지 않는다)."""
    eid = event.get("id", path.stem)
    r = Result(eid, path)
    errs, warns = r.errors, r.warnings
    if eid != path.stem:
        errs.append(f"파일 이름({path.stem})과 id({eid})가 다르다")
    sch = schema_errors("event", event)
    if sch:
        errs.extend(sch[:40])
        if len(sch) > 40:
            errs.append(f"… 스키마 오류 {len(sch) - 40}개 더")
        return r

    facts = {f["id"]: f for f in event["facts"]}
    psrc = {p["id"]: p for p in event["primary_sources"]}
    excerpts = {f"{p['id']}#{e['id']}" for p in event["primary_sources"] for e in p.get("excerpts", [])}
    persp = {v["id"] for v in event["perspectives"]}
    arts = {a["id"]: a for a in event["articles"]}
    rel = {a["id"]: a for a in event["related_articles"]}
    quotes = {a["id"]: {q["id"] for q in a["quotes"]} for a in event["articles"]}

    for name, ids in (("사실", [f["id"] for f in event["facts"]]), ("1차 자료", [p["id"] for p in event["primary_sources"]]), ("관점", [v["id"] for v in event["perspectives"]]), ("기사", [a["id"] for a in event["articles"]] + [a["id"] for a in event["related_articles"]])):
        dup = {x for x in ids if ids.count(x) > 1}
        if dup:
            errs.append(f"{name} ID 중복: {sorted(dup)}")

    # 제목은 공개 메타데이터와 같아야 한다(제목 필드로 본문을 싣는 우회 방지)
    titles = titles if titles is not None else index_titles()
    title_changed: dict[str, str] = {}
    for a in list(event["articles"]) + list(event["related_articles"]):
        t_idx = titles.get(a["id"])
        c = None if ci else load_cached_article(a["id"])
        ok_titles = {normalize_ws(x) for x in (t_idx, (c or {}).get("title")) if x}
        ref_t = ((live_ref or {}).get(a["id"]) or {}).get("page_title_sha256")
        cur_page = page_title_of(c) if c else ""
        cur_t = normalize_ws(cur_page)
        if live_ref is not None and a["id"] in arts and c and ref_t:
            # 제목 필드는 수집 인덱스 제목, 지금 페이지 제목, 분석 당시 페이지 제목(해시) 가운데 하나와 같아야 한다.
            # 페이지 제목이 분석 당시와 다르면 '분석 뒤 페이지 제목이 달라짐'으로 공개한다(오류 아님).
            known = {normalize_ws(t_idx)} if t_idx else set()
            if cur_t:
                known.add(cur_t)
            if normalize_ws(a["title"]) not in known and sha256_text(normalize_ws(a["title"])) != ref_t:
                errs.append(f"{a['id']}: 제목이 수집 메타데이터·페이지 제목과 다르다(제목 필드에는 언론사 제목만 그대로)")
            if cur_t and sha256_text(cur_t) != ref_t:
                title_changed[a["id"]] = cur_page
            continue
        if ok_titles and normalize_ws(a["title"]) not in ok_titles:
            errs.append(f"{a['id']}: 제목이 수집 메타데이터의 제목과 다르다(제목 필드에는 언론사 제목만 그대로)")
        elif not ok_titles and not ci:
            recent = parse_dt(event["created_at"]) >= now_kst() - timedelta(days=40)
            (errs if recent else warns).append(f"{a['id']}: 제목을 대조할 수집 메타데이터(인덱스·캐시)가 없다 — 수집한 기사만 넣는다")

    # 발행 시각: 페이지 시각이 피드 시각보다 30분 넘게 이르면 작성 시작 시각(Arc CMS created_date 등)을 읽었을 수 있다.
    # 이 값이 틀리면 not_yet·타임라인 판정이 기사에 유리하게 틀어진다.
    itimes = index_times()
    for a in event["articles"]:
        t = itimes.get(a["id"])
        if t and parse_dt(a["published_at"]) < parse_dt(t) - timedelta(minutes=30):
            warns.append(f"{a['id']}: published_at({a['published_at']})이 피드 시각({t})보다 30분 넘게 이르다 — 페이지의 작성 시작 시각을 읽었을 수 있다. 기사 내용이 다루는 사건 시각과 대조하라")

    # 기사 원문(캐시)과 인용·문장 수
    sentence_count: dict[str, int | None] = {}
    sentence_text: dict[str, list[str]] = {}
    suspect: dict[str, list[str]] = {}
    for aid, a in arts.items():
        c = None if ci else load_cached_article(aid)
        qh = quotes_hash(a)
        for q in a["quotes"]:
            if q.get("sentence_index") is None:
                errs.append(f"{aid}#{q['id']}: sentence_index가 없다(인용이 몇 번째 문장인지 밝혀야 문장 분류와 대조할 수 있다)")
        ref = (live_ref or {}).get(aid) or {}
        if c:
            norm_text = normalize_ws(c["text"])
            sents = split_sentences(c["text"])
            cur_hashes = sentence_hashes(sents)
        if c and live_ref is not None and not ref.get("sentence_hashes"):
            errs.append(f"{aid}: 스탬프에 문장 해시(sentence_hashes)가 없어 분석한 판본과 대조할 수 없다 — validate.py --write로 다시 검증해야 게시된다")
        drifted = bool(c and live_ref is not None and ref.get("sentence_hashes") and ref["sentence_hashes"] != cur_hashes)
        if c and drifted:
            # 분석 뒤 다시 받은 본문의 문장이 분석한 판본과 다르다(속보 보강·정정, 또는 추출 도구 차이).
            # 문장 해시 목록을 정렬해, 인용한 문장이 바뀌지 않고 그대로 있는지 본다. 문장 수·번호·분류는 분석 당시 기록을 따른다.
            from difflib import SequenceMatcher

            old = ref["sentence_hashes"]
            old2new: dict[int, int] = {}
            for blk in SequenceMatcher(None, old, cur_hashes, autojunk=False).get_matching_blocks():
                for k in range(blk.size):
                    old2new[blk.a + k] = blk.b + k
            matched = len(old2new)
            sentence_count[aid] = ref.get("sentence_count")
            suspect[aid] = list(ref.get("extraction_suspect") or [])
            before = len(errs)
            if matched < DRIFT_MIN_OVERLAP * len(old):
                errs.append(f"{aid}: 다시 받은 원문에 분석한 문장이 절반도 남아 있지 않다({matched}/{len(old)}) — 같은 기사인지 확인할 수 없어 게시하지 않는다(주소가 다른 문서로 바뀌었거나 크게 고쳐짐)")
            for q in a["quotes"]:
                si = q.get("sentence_index")
                j = old2new.get(si) if si is not None else None
                if j is None and si is not None and si < len(old) and old.count(old[si]) == 1 and cur_hashes.count(old[si]) == 1:
                    j = cur_hashes.index(old[si])  # 바뀌지 않은 문장이 다른 자리로 옮겨졌다(순서 정렬은 이동을 못 잡는다)
                if j is None:
                    errs.append(f"{aid}#{q['id']}: 인용한 문장이 분석 뒤 바뀌었거나 빠졌다 «{q['text'][:40]}» — 사건을 다시 분석해야 게시된다(PLAYBOOK 7.3)")
                elif normalize_ws(q["text"]) not in normalize_ws(sents[j]):
                    errs.append(f"{aid}#{q['id']}: 인용이 대응하는 문장에 없다 «{q['text'][:40]}»")
            if ref.get("sentence_count") is not None and len(a["sentence_labels"]) != ref["sentence_count"]:
                errs.append(f"{aid}: sentence_labels 길이 {len(a['sentence_labels'])} ≠ 검증 당시 문장 수 {ref['sentence_count']}")
            ext = extractor_changed(ref, c)
            r.drift[aid] = {
                "analyzed_text_fetched_at": ref.get("text_fetched_at"),
                "analyzed_sentences": len(old),
                "rechecked_sentences": len(sents),
                "added": len(sents) - matched,
                "removed": len(old) - matched,
                "rechecked_at": iso(now_kst()),
                "extractor_changed": ext,
                "quoted_sentences_unchanged": len(errs) == before,
            }
            why = "본문 추출 도구가 분석 때와 달라 원문 변경과 구분할 수 없다" if ext else "분석 뒤 원문이 바뀌었다"
            warns.append(f"{aid}: {why}(문장 {len(old)}→{len(sents)}개, 새로 보임 {len(sents) - matched}·안 보임 {len(old) - matched}) — 인용한 문장은 그대로인지 문장 해시로 확인")
        elif c:
            sentence_count[aid] = len(sents)
            sentence_text[aid] = sents
            suspect[aid] = list(c.get("extraction_suspect") or [])
            if c.get("provenance") == "user_supplied" and a.get("text_source") != "user_supplied":
                errs.append(f"{aid}: 사람이 제공한 본문인데 text_source가 user_supplied가 아니다")
            for q in a["quotes"]:
                nq = normalize_ws(q["text"])
                if nq not in norm_text:
                    errs.append(f"{aid}#{q['id']}: 인용이 원문과 일치하지 않는다(공백 외 차이) «{q['text'][:40]}»")
                    continue
                si = q.get("sentence_index")
                if si is not None:
                    if si >= len(sents) or nq not in normalize_ws(sents[si]):
                        errs.append(f"{aid}#{q['id']}: sentence_index {si}의 문장에 이 인용이 없다")
                    elif len(nq) < 0.5 * len(normalize_ws(sents[si])):
                        warns.append(f"{aid}#{q['id']}: 문장의 절반도 안 되는 부분 인용 — 잘라 낸 부분이 뜻을 바꾸지 않는지 확인")
            if len(a["sentence_labels"]) != len(sents):
                errs.append(f"{aid}: sentence_labels 길이 {len(a['sentence_labels'])} ≠ 원문 문장 수 {len(sents)} (fetch.py show {aid})")
            r.quote_checks[aid] = {"verified_at": iso(now_kst()), "text_sha256": sha256_text(norm_text), "quotes_sha256": qh, "sentence_count": len(sents), "extraction_suspect": suspect[aid], "sentence_hashes": cur_hashes}
            if c.get("fetched_at"):
                r.quote_checks[aid]["text_fetched_at"] = c["fetched_at"]
            if c.get("extractor"):
                r.quote_checks[aid]["extractor"] = c["extractor"]
                r.quote_checks[aid]["extract_version"] = str(c.get("extract_version") or "1")
            if c.get("extract_libs"):
                r.quote_checks[aid]["extract_libs"] = c["extract_libs"]
            if page_title_of(c):
                r.quote_checks[aid]["page_title_sha256"] = sha256_text(normalize_ws(page_title_of(c)))
        else:
            qc = a.get("quote_check")
            if qc and qc.get("quotes_sha256") == qh:
                sentence_count[aid] = qc["sentence_count"]
                suspect[aid] = list(qc.get("extraction_suspect") or [])
                if len(a["sentence_labels"]) != qc["sentence_count"]:
                    errs.append(f"{aid}: sentence_labels 길이 {len(a['sentence_labels'])} ≠ 검증 당시 문장 수 {qc['sentence_count']}")
            elif ci:
                errs.append(f"{aid}: 인용 검증 기록(quote_check)이 없거나 인용이 그 뒤 바뀌었다")
                sentence_count[aid] = None
            else:
                errs.append(f"{aid}: 원문 캐시가 없어 검증할 수 없다 → python scripts/fetch.py get {aid}")
                sentence_count[aid] = None
        # 인용 분류는 그 문장의 sentence_labels 기호와 같아야 한다
        for q in a["quotes"]:
            si = q.get("sentence_index")
            if si is not None and si < len(a["sentence_labels"]):
                letter = a["sentence_labels"][si]
                if letter != LETTER[q["label"]]:
                    errs.append(f"{aid}#{q['id']}: 인용 분류({q['label']})와 sentence_labels[{si}]='{letter}'가 다르다")
        if len(a["quotes"]) > 5:
            errs.append(f"{aid}: 인용 {len(a['quotes'])}개(최대 5)")

    for aid, cur in title_changed.items():
        d = r.drift.setdefault(aid, {"analyzed_text_fetched_at": ((live_ref or {}).get(aid) or {}).get("text_fetched_at"), "rechecked_at": iso(now_kst())})
        d.update({"title_changed": True, "current_title": cur})
        warns.append(f"{aid}: 분석 뒤 언론사가 제목을 고쳤다 — 지금 제목 «{(cur or '')[:60]}»")

    # 1차 자료
    for p in event["primary_sources"]:
        if p.get("url") and is_news_url(p["url"]):
            errs.append(f"{p['id']}: 언론사 기사는 1차 자료가 아니다({p['url'][:60]}) — 기사가 근거로 삼은 원문을 찾는다")
        elif p.get("url") and not is_primary_domain(p["url"]):
            errs.append(f"{p['id']}: 1차 자료 도메인이 config/primary-sources.yaml 목록에 없다({p['url'][:60]}) — 목록 추가를 실행 기록에 제안하고(사람 검토), 그동안은 쓰지 않는다")
        if p.get("url") and is_listing_url(p["url"]):
            errs.append(f"{p['id']}: 게시판 목록 페이지는 새 글이 올라오면 내용이 바뀐다({p['url'][:70]}) — 개별 문서 주소를 쓴다(CI 재검증에서 발췌를 찾지 못해 게시가 막힌다)")
        if p["status"] in ("not_found", "inaccessible") and not p.get("search_note"):
            errs.append(f"{p['id']}: {p['status']}이면 search_note(어디를 어떻게 찾았는지)가 필요하다")
        if p["status"] == "retrieved" and not p.get("url"):
            errs.append(f"{p['id']}: retrieved인데 url이 없다")
        if p["status"] == "retrieved" and not p.get("excerpts"):
            warns.append(f"{p['id']}: 직접 확인했다면 근거 발췌(excerpts)를 1개 이상 남긴다")
    if not ci:
        from source import load_source

        prev = (event.get("validation") or {}).get("stats", {}).get("primary_verified", {})
        if isinstance(prev, list):
            prev = {}
        for p in event["primary_sources"]:
            if p["status"] != "retrieved" or not p.get("excerpts"):
                continue
            ex_hash = sha256_text(json.dumps([e["text"] for e in p["excerpts"]], ensure_ascii=False))
            src = load_source(p["url"]) if p.get("url") else None
            if not src:
                if prev.get(p["id"]) != ex_hash:
                    errs.append(f"{p['id']}: 1차 자료 캐시가 없어 발췌를 검증할 수 없다 → python scripts/source.py get {p.get('url')}")
                else:
                    r.stats.setdefault("primary_verified", {})[p["id"]] = ex_hash
                continue
            norm_src = normalize_ws(src["text"])
            if find_forbidden(p["title"])[0] and normalize_ws(p["title"]) not in norm_src:
                errs.append(f"{p['id']}: 제목에 강한 표현이 있는데 원문에서 그 제목을 찾을 수 없다 — 원문의 공식 제목을 그대로 쓴다")
            bad = [e for e in p["excerpts"] if normalize_ws(e["text"]) not in norm_src]
            for e in bad:
                errs.append(f"{p['id']}#{e['id']}: 발췌가 1차 자료 원문과 일치하지 않는다 «{e['text'][:40]}»")
            if not bad:
                r.stats.setdefault("primary_verified", {})[p["id"]] = ex_hash

    # 참조 해석
    def check_ref(ref: str, where: str) -> bool:
        m = REF_RE.match(ref)
        if not m:
            errs.append(f"{where}: 참조 형식 오류 {ref}")
            return False
        if ref.startswith("F"):
            ok = ref in facts
        elif ref.startswith("P"):
            ok = (ref in excerpts) if "#" in ref else (ref in psrc)
        else:
            aid, qn, sn, hd = m.group(2), m.group(3), m.group(4), m.group(5)
            if hd is not None:
                ok = aid in arts or aid in rel
            elif qn is not None:
                ok = aid in quotes and f"q{qn}" in quotes[aid]
            elif sn is not None:
                cnt = sentence_count.get(aid)
                ok = aid in arts and (cnt is None or int(sn) < cnt)
            else:
                ok = aid in arts or aid in rel
        if not ok:
            errs.append(f"{where}: 존재하지 않는 참조 {ref}")
        return ok

    def ref_articles(evidence: list[str]) -> set[str]:
        out = set()
        for ref in evidence:
            m = REF_RE.match(ref)
            if m and m.group(2):
                out.add(m.group(2))
        return out

    def refs_in(article_id: str, evidence: list[str], kinds: str = "q@") -> bool:
        for ref in evidence:
            m = REF_RE.match(ref)
            if m and m.group(2) == article_id and ((m.group(3) is not None and "q" in kinds) or (m.group(4) is not None and "@" in kinds) or (m.group(5) is not None and "h" in kinds)):
                return True
        return False

    for p, s in walk_strings(event):
        if re.match(r"^(derived|validation)/", p):
            continue
        if re.search(r"(^|/)(evidence|basis|first_known_evidence)/\d+$", p) or p.endswith("/origin") or p.endswith("article_ref") or p.endswith("source_ref"):
            check_ref(s, p)

    # 통신 받아쓰기(wire_rewrite)는 받아쓴 통신 기사가 다룬 사실에서는 독립 출처가 아니다.
    # 그 통신 기사에 없는 사실(자체 취재분)에서만 센다. 근거 통신 기사를 특정할 수 없으면 세지 않는다.
    def wire_bases(a: dict) -> set[str]:
        return set(re.findall(r"[a-z][a-z0-9]{1,20}-[0-9a-f]{10}", a.get("wire_basis") or "")) - {a["id"]}

    for a in event["articles"]:
        if a.get("genre") == "wire_rewrite":
            if not a.get("wire_basis"):
                errs.append(f"{a['id']}: wire_rewrite면 wire_basis(받아쓴 통신 기사 ID와 근거)가 필요하다(PLAYBOOK 3.2)")
            elif not (wire_bases(a) & set(arts)):
                warns.append(f"{a['id']}: wire_basis에 심층 분석한 통신 기사 ID가 없다 — 이 기사는 어떤 사실에서도 독립 출처로 세지 않는다")

    def counts_independent(a: dict, fid: str) -> bool:
        if a.get("genre") != "wire_rewrite":
            return True
        bases = wire_bases(a) & set(arts)
        if not bases:
            return False
        for b in bases:
            st = next((c["status"] for c in arts[b]["coverage"] if c["fact_id"] == fid), None)
            if st in ("reported", "different"):
                return False
        return True

    # 사실
    retrieved_with_excerpt = {pid for pid, p in psrc.items() if p["status"] == "retrieved" and p.get("excerpts")}
    for f in event["facts"]:
        w = f"facts {f['id']}"
        if f["status"] == "disputed" and not f.get("conflicts"):
            errs.append(f"{w}: disputed인데 conflicts가 없다(무엇과 무엇이 충돌하는지)")
        if f["kind"] == "number" and not f.get("number_trace"):
            errs.append(f"{w}: 숫자 사실인데 number_trace가 없다(원 출처 추적, PLAYBOOK 3.3)")
        nt = f.get("number_trace")
        if nt and nt.get("traced"):
            org = nt.get("origin", "")
            if not org.startswith("P") or org.split("#")[0] not in retrieved_with_excerpt:
                errs.append(f"{w}: traced=true면 origin은 직접 확인한 1차 자료(P#, 발췌 포함)여야 한다(기사는 원 출처가 아니다)")
        if f["status"] == "confirmed":
            prim = any(rf.startswith("P") and rf.split("#")[0] in retrieved_with_excerpt for rf in f["evidence"])
            outlets_ok = {arts[a]["outlet_id"] for a in ref_articles(f["evidence"]) if a in arts and counts_independent(arts[a], f["id"])}
            if not prim and (len(outlets_ok) < 2 or (f.get("independent_sources") or 0) < 2):
                errs.append(f"{w}: confirmed는 직접 확인한 1차 자료(P#, 발췌 포함) 근거, 또는 서로 다른 언론사(통신 전재 제외) 기사 2곳 이상의 근거와 independent_sources≥2가 필요하다")
        if f.get("first_known_at") and not f.get("first_known_evidence"):
            errs.append(f"{w}: first_known_at에는 그 시각의 근거(first_known_evidence)가 필요하다")

    # 기사 단위
    outlets_analyzed = set()
    for a in event["articles"]:
        aid = a["id"]
        outlets_analyzed.add(a["outlet_id"])
        if not aid.startswith(a["outlet_id"] + "-"):
            errs.append(f"{aid}: 기사 ID와 outlet_id가 맞지 않는다")
        sus = suspect.get(aid) or []
        if sus and a.get("extraction_check"):
            warns.append(f"{aid}: 본문 추출 의심({sus[0][:40]})을 분석자가 원문과 대조했다고 기록함 — 비평가 확인 대상: {a['extraction_check'][:80]}")
            sus = []
        h = a["headline"]
        if h["verdict"] in STRONG_HEADLINE:
            if sus:
                errs.append(f"{aid} headline: 본문 추출 의심({sus[0]}) 기사에는 헤드라인 판정을 할 수 없다(본문이 덜 추출됐으면 '본문보다 강함'이 기계적으로 나온다) → consistent로 두고 explanation에 사정을 적거나 원문을 다시 확인")
            if not refs_in(aid, h["evidence"], "q@"):
                errs.append(f"{aid} headline: {h['verdict']} 판정에는 같은 기사 본문 근거(#q 또는 @s)가 필요하다")
            mc = h.get("mirror_check")
            if not mc:
                errs.append(f"{aid} headline: {h['verdict']} 판정에는 mirror_check가 필요하다(PLAYBOOK 6.2)")
            elif mc["answer"] == "same" and not mc.get("counterpart"):
                errs.append(f"{aid} headline: mirror_check에 반대 방향 대응 표현(counterpart)을 실제로 써야 한다")
        if h.get("mirror_check", {}).get("answer") == "would_differ":
            errs.append(f"{aid} headline: mirror_check가 would_differ — 이중 잣대. 판정을 고쳐라")
        if len(a["framing"]) > 6:
            warns.append(f"{aid}: 프레이밍 태그 {len(a['framing'])}개 — 남발 아닌지 다시 보라(PLAYBOOK 3.11)")
        for i, t in enumerate(a["framing"]):
            if not refs_in(aid, t["evidence"], "qh"):
                errs.append(f"{aid} framing[{i}] {t['technique']}: 같은 기사의 인용(#q) 또는 헤드라인(#h)이 1개 이상 필요하다")
            mc = t["mirror_check"]
            if mc["answer"] == "would_differ":
                errs.append(f"{aid} framing[{i}] {t['technique']}: mirror_check가 would_differ — 이중 잣대. 태그를 고치거나 반대쪽에도 같은 기준을 적용하라")
            elif mc["answer"] == "same" and not mc.get("counterpart"):
                errs.append(f"{aid} framing[{i}] {t['technique']}: mirror_check에 반대 방향 대응 표현(counterpart)을 실제로 써야 한다")
            if len(mc["reasoning"]) < 30:
                warns.append(f"{aid} framing[{i}]: mirror_check 이유가 짧다 — 형식적이지 않은지")
        q = a["quality"]
        low = [k for k in ("factual_accuracy", "context", "source_balance", "headline_honesty") if q[k]["score"] <= 2]
        if low and not q.get("mirror_check"):
            errs.append(f"{aid} quality: {low} 2점 이하에는 mirror_check가 필요하다")
        if q.get("mirror_check", {}).get("answer") == "would_differ":
            errs.append(f"{aid} quality: mirror_check가 would_differ — 점수를 고쳐라")
        for s in a["sources_cited"]:
            if s["stance"].startswith("V") and s["stance"] not in persp:
                errs.append(f"{aid} sources_cited '{s['label']}': 없는 관점 {s['stance']}")
        cov = {c["fact_id"]: c for c in a["coverage"]}
        missing = [fid for fid in facts if fid not in cov]
        if missing:
            errs.append(f"{aid} coverage: 사실 {missing}에 대한 보도 여부가 없다(모든 기사×모든 사실)")
        for c in a["coverage"]:
            w = f"{aid} coverage {c['fact_id']}"
            if c["fact_id"] not in facts:
                errs.append(f"{w}: 없는 사실")
                continue
            st = c["status"]
            if st in ("reported", "different") and not refs_in(aid, c.get("evidence", [])):
                errs.append(f"{w}: {st}에는 같은 기사 근거(#q 또는 @s)가 필요하다")
            if st == "different" and not c.get("note"):
                errs.append(f"{w}: different면 note(무엇이 어떻게 다른지)가 필요하다")
            if st == "omitted":
                if sus:
                    errs.append(f"{w}: 본문 추출 의심({sus[0]}) 기사에는 누락 판정을 할 수 없다 → 원문을 다시 확인하거나 이 기사를 심층 분석에서 빼라")
                if not c.get("significance"):
                    errs.append(f"{w}: omitted면 significance가 필요하다")
                if not c.get("alternative_explanations"):
                    errs.append(f"{w}: omitted면 alternative_explanations(다른 가능한 설명)가 필요하다(PLAYBOOK 3.13)")
            if st == "not_yet":
                fk = facts[c["fact_id"]].get("first_known_at")
                if not fk:
                    errs.append(f"{w}: not_yet이면 사실에 first_known_at(+근거)이 있어야 한다")
                elif parse_dt(fk) <= parse_dt(a["published_at"]):
                    errs.append(f"{w}: not_yet인데 사실 공개({fk})가 기사 발행({a['published_at']})보다 이르다 → omitted 검토")
        axes = [ls["axis"] for ls in a["lean_signals"]]
        if len(axes) != len(set(axes)):
            errs.append(f"{aid} lean_signals: 같은 축이 두 번 이상")
    if len(outlets_analyzed | {x["outlet_id"] for x in event["related_articles"]}) < 2:
        warns.append("언론사가 1곳뿐이다 — 비교 대상이 없다는 사실을 coverage_scope_note와 AI 견해에 밝혀라")

    if event["controversy"]["score"] >= 0.3 and len(event["perspectives"]) < 2:
        errs.append("논쟁도 0.3 이상인데 관점이 1개뿐이다(스틸맨은 주요 입장마다)")
    oq = [bool(v.get("open_questions")) for v in event["perspectives"]]
    if any(oq) and not all(oq):
        warns.append("open_questions가 일부 관점에만 있다 — 모든 입장에 같은 수준으로(PLAYBOOK 3.7)")
    lens = [len(v["steelman"]) for v in event["perspectives"]]
    if len(lens) >= 2 and min(lens) < 0.5 * max(lens):
        warns.append(f"스틸맨 분량 차이가 크다 {lens} — 대칭 점검(PLAYBOOK 3.7)")

    av = event["ai_view"]
    rp_ids = [rp["article_id"] for rp in av["reading_path"]]
    if len(rp_ids) != len(set(rp_ids)):
        errs.append("ai_view.reading_path: 같은 기사가 두 번 나온다")
    for aid in rp_ids:
        if aid not in arts:
            errs.append(f"ai_view.reading_path: 심층 분석한 기사가 아니다 {aid}")
    if len({arts[a]["outlet_id"] for a in rp_ids if a in arts}) < min(2, len(outlets_analyzed)):
        errs.append("ai_view.reading_path: 서로 다른 언론사 기사로 구성해야 한다")
    orders = sorted(rp["order"] for rp in av["reading_path"])
    if orders != list(range(1, len(orders) + 1)):
        errs.append(f"ai_view.reading_path: order가 1부터 연속이어야 한다 {orders}")
    for key in ("most_faithful", "most_distorted"):
        for j in av["media_take"][key]:
            if j["article_id"] not in arts:
                errs.append(f"ai_view.media_take.{key}: 심층 분석한 기사가 아니다 {j['article_id']}")
    n_sent = len(re.findall(r"(?<!\d)[.!?。](?!\d)", av["summary"]))
    if n_sent < 2 or n_sent > 7:
        warns.append(f"ai_view.summary 문장 수 {n_sent}(3~5문장 권장)")
    for i, sp in enumerate(av.get("intent_speculation") or []):
        if not HEDGE_RE.search(sp["text"]):
            errs.append(f"[ai_view/intent_speculation/{i}] 의도 추정은 추정임을 문장에서 밝혀야 한다(예: '~로 추정된다', '~일 가능성이 있다')")
        if CERTAIN_RE.search(sp["text"]):
            errs.append(f"[ai_view/intent_speculation/{i}] 추정에 단정 표현(확실·분명·다른 가능성은 없다 등)을 쓸 수 없다")

    # 비평가 검토
    rv = event["review"]
    unresolved = [f_ for f_ in rv["findings"] if f_["severity"] == "blocker" and not f_["resolved"]]
    if unresolved:
        errs.append(f"비평가 blocker {len(unresolved)}건 미해결: " + "; ".join(f_["issue"][:80] for f_ in unresolved))
    for f_ in rv["findings"]:
        if f_["resolved"] and len(f_.get("resolution", "")) < 10:
            errs.append(f"review [{f_['target']}]: 해결했다면 무엇을 어떻게 고쳤는지 resolution에 적어야 한다")
    if rv["mode"] == "self":
        warns.append("비평가 검토가 자기 검토(self) 모드다 — 사이트에 표시된다")
    if rv["mode"] == "subagent":
        raw_path = DATA / "reviews" / f"{eid}.json"
        raw = load_json(raw_path)
        if not raw:
            errs.append(f"비평가 원본 출력(data/reviews/{eid}.json)이 없다 — subagent 검토라면 원본을 남겨야 한다")
        else:
            raw_hash = sha256_text(raw_path.read_text(encoding="utf-8"))
            if rv.get("raw_sha256") != raw_hash:
                errs.append("review.raw_sha256이 비평가 원본 파일과 다르다(원본을 바꿨거나 해시를 적지 않음)")
            mine = [(f_["severity"], normalize_ws(f_["issue"])) for f_ in rv["findings"]]
            for rf in raw.get("findings", []):
                key = (rf.get("severity"), normalize_ws(rf.get("issue", "")))
                if key not in mine:
                    errs.append(f"비평가 지적이 review에 그대로 옮겨지지 않았다: [{rf.get('severity')}] {rf.get('issue', '')[:70]}")

    # 표현 규칙
    for p, s in analysis_texts(event):
        intent = bool(INTENT_PATH.search(p))
        bad, warn = find_forbidden(s, allow=INTENT_ALLOWED if intent else None)
        if bad:
            errs.append(f"금지 표현 [{p}]: {bad} → 관찰 가능한 표현으로(PLAYBOOK 3.16). 누군가의 말이면 따옴표로 묶고 '~라고 주장' 처럼 주체를 밝혀라")
        if warn:
            warns.append(f"강한 평가 표현 [{p}]: {warn}")
        m = journalist_name_hit(_QUOTED.sub(" ", s))
        if m:
            warns.append(f"기자 이름으로 보이는 표현 [{p}]: «{m}» — 기자 개인을 분석 본문에 쓰지 않는다")

    # 전문 유출: 실행 중 캐시의 모든 기사 원문과 대조
    texts = {} if ci else all_cached_texts()
    if texts:
        r.leak = check_leak(event, texts)
        errs.extend(r.leak)

    if ci:
        v = event.get("validation")
        if event["status"] == "published":
            if not v:
                errs.append("검증 스탬프가 없다(validate.py --write를 거치지 않음)")
            else:
                if not v.get("passed"):
                    errs.append("검증 스탬프가 실패 상태다")
                if v.get("validator_version") != VALIDATOR_VERSION:
                    errs.append(f"검증기 버전이 다르다(스탬프 {v.get('validator_version')}, 현재 {VALIDATOR_VERSION}) — 다시 검증해야 게시된다")
                if v.get("content_sha256") != content_hash(event):
                    errs.append("검증 뒤에 내용이 바뀌었다(해시 불일치) — 다시 검증해야 게시된다")
    r.stats.update({"facts": len(facts), "articles": len(arts), "related": len(rel), "primary_sources": len(psrc), "quotes": sum(len(a["quotes"]) for a in event["articles"])})
    return r


# ---------------------------------------------------------------------------
def safety_check(event: dict, path: Path) -> list[str]:
    """공개 저장소에 올려도 되는가(초안 포함): 형식이 깨져도 돌아가야 한다. 실패 사유 목록."""
    problems = []
    if not isinstance(event, dict):
        return ["JSON 객체가 아니다"]
    try:
        texts = all_cached_texts()
        if texts:
            problems += check_leak(event, texts)
        for p, s in analysis_texts(event):
            bad, _ = find_forbidden(s, allow=INTENT_ALLOWED if INTENT_PATH.search(p) else None)
            if bad:
                problems.append(f"금지 표현 [{p}]: {bad}")
        for a in event.get("articles", []) or []:
            for q in a.get("quotes", []) or []:
                if len(q.get("text", "")) > 120:
                    problems.append(f"{a.get('id')}: 120자 넘는 인용")
            if len(a.get("quotes", []) or []) > 5:
                problems.append(f"{a.get('id')}: 인용 5개 초과")
    except Exception as e:  # noqa: BLE001
        problems.append(f"안전 검사 실행 실패({type(e).__name__}: {e}) — 확인할 수 없으면 커밋하지 않는다")
    return problems


def safety_scan_data() -> dict[str, list[str]]:
    """data/의 사건 외 파일(비평가 원본·실행 기록·보정 메모·정정 기록·큐 등)도 공개된다. 원문 유출·의도 단정 표현을 본다."""
    out: dict[str, list[str]] = {}
    texts = all_cached_texts()
    norm_texts = {aid: _leaknorm(t) for aid, t in texts.items()}
    files = [p for p in DATA.rglob("*") if p.is_file() and p.suffix in (".json", ".md") and "events" not in p.parts and "index" not in p.parts]
    for f in files:
        probs = []
        try:
            if f.suffix == ".json":
                obj = json.loads(f.read_text(encoding="utf-8"))
                strings = [s for _, s in walk_strings(obj)]
            else:
                strings = f.read_text(encoding="utf-8").splitlines()
        except Exception as e:  # noqa: BLE001
            out[str(f.relative_to(ROOT))] = [f"읽기 실패: {type(e).__name__}"]
            continue
        for s in strings:
            if len(s) < 4:
                continue
            bad, _ = find_forbidden(s)
            if bad and "outlets" not in f.parts:
                probs.append(f"금지 표현 {bad}: «{s[:40]}»")
            t = _leaknorm(s)
            for aid, src in norm_texts.items():
                for i in range(0, max(0, len(t) - LEAK_RUN_MAX)):
                    if t[i : i + LEAK_RUN_MAX + 1] in src:
                        probs.append(f"{aid} 원문과 {LEAK_RUN_MAX}자 넘게 일치: «{t[i:i+20]}…»")
                        break
        if probs:
            out[str(f.relative_to(ROOT))] = probs[:5]
    return out


def global_checks() -> tuple[list[str], list[str]]:
    errs, warns = [], []
    try:
        tracked = subprocess.run(["git", "ls-files", ".cache"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        if tracked:
            errs.append(f".cache/가 git에 추적되고 있다(기사 전문 커밋 금지): {tracked[:200]}")
    except FileNotFoundError:
        pass
    for p in iter_outlet_files():
        o = load_json(p)
        for e in schema_errors("outlet", o)[:20]:
            errs.append(f"{p.name}: {e}")
        refs = {r["id"] for r in o.get("references", [])}

        def chk(ids, where):
            for i in ids or []:
                if i not in refs:
                    errs.append(f"{p.name} {where}: 없는 참고문헌 {i}")

        rep = o.get("reputation", {})
        for ax, a in (rep.get("axes") or {}).items():
            if a.get("value") is not None and not a.get("evidence"):
                errs.append(f"{p.name} reputation.{ax}: 값이 있으면 근거(R#)가 필요하다")
            chk(a.get("evidence"), f"reputation.{ax}")
        for g in rep.get("government_relation", []):
            if g["assessment"].get("value") is not None and not g["assessment"].get("evidence"):
                errs.append(f"{p.name} government_relation {g['period']}: 값이 있으면 근거가 필요하다")
            chk(g["assessment"].get("evidence"), f"government_relation {g['period']}")
        chk(o.get("ownership", {}).get("evidence"), "ownership")
        for it in o.get("interests", []):
            chk(it.get("evidence"), "interests")
        for it in rep.get("issue_differences", []) + rep.get("history", []):
            chk(it.get("evidence"), "issue/history")
        if o.get("id") != p.stem:
            errs.append(f"{p.name}: 파일 이름과 id가 다르다")
        for path_, s in walk_strings({k: v for k, v in o.items() if k not in ("references", "observed")}):
            bad, _ = find_forbidden(s)
            if bad:
                errs.append(f"{p.name} [{path_}]: 금지 표현 {bad}")
    for name, schema in (("queue.json", "queue"), ("corrections.json", "corrections")):
        f = DATA / name
        if f.exists():
            for e in schema_errors(schema, load_json(f))[:10]:
                errs.append(f"{name}: {e}")
    for f in sorted(RUNS_DIR.glob("*.json"))[-20:]:
        for e in schema_errors("run-log", load_json(f))[:5]:
            errs.append(f"runs/{f.name}: {e}")
    for f in sorted(ARTICLE_INDEX_DIR.glob("*.json")):
        idx = load_json(f)
        if idx.get("cols") != ["id", "outlet_id", "published_at", "title", "url"]:
            errs.append(f"index/{f.name}: 허용되지 않은 열 {idx.get('cols')} (메타데이터만 공개)")
        for row in idx.get("rows", []):
            if len(row) != 5 or len(row[3]) > 200:
                errs.append(f"index/{f.name}: 형식 위반 행 {row[0] if row else ''}")
                break
    return errs, warns


RETRY_WAITS = (10, 30)  # 일시적 실패(시간 초과·5xx·429) 재시도 간격(초). 테스트는 0으로 바꾼다.


def transient(res: dict) -> bool:
    """다시 시도할 만한 실패인가. robots 거부·404 같은 확정 실패는 바로 실패로 본다."""
    if res.get("status") == "network_error":
        return True
    return res.get("status") == "http_error" and bool(re.search(r"HTTP (5\d\d|429)", res.get("reason", "")))


def with_retry(fn, is_transient, waits=None):
    """fn()을 부르고, 일시적 실패면 간격을 두고 다시 부른다(최대 1 + len(waits)번)."""
    import time

    waits = RETRY_WAITS if waits is None else waits
    res = fn()
    for w in waits:
        if not is_transient(res):
            break
        time.sleep(w)
        res = fn()
    return res


def live_fetch(event: dict) -> list[str]:
    """CI 재검증용: 심층 분석 기사 원문을 robots.txt 정책대로 다시 받아 .cache에 둔다. 실패 사유 목록.
    한 번의 시간 초과로 사건이 빠지지 않게 일시적 실패는 두 번 더 시도한다(매번 robots.txt 확인)."""
    import httpx

    from common import USER_AGENT
    from fetch import fetch_one
    from robots import RobotsCache

    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=False, timeout=25)
    robots = RobotsCache(client=httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=15))
    problems = []
    for a in event.get("articles", []):
        if a.get("text_source") == "user_supplied":
            problems.append(f"{a['id']}: 사람이 제공한 본문이라 CI가 다시 받을 수 없다(스탬프를 믿는다)")
            continue

        def get_article(a=a):
            try:
                return fetch_one(a["url"] if a["url"].startswith("http") else a["id"], robots, client, force=True)
            except SystemExit as e:
                return {"status": "error", "reason": str(e)}

        res = with_retry(get_article, transient)
        if res["status"] not in ("ok", "cached"):
            problems.append(f"{a['id']}: 재수집 실패 {res['status']} {res.get('reason', '')}")
    for p in event.get("primary_sources", []):
        if p.get("status") == "retrieved" and p.get("excerpts") and p.get("url"):

            def get_source(p=p):
                return subprocess.run([sys.executable, str(ROOT / "scripts" / "source.py"), "get", p["url"]], cwd=ROOT, capture_output=True, text=True, timeout=180)

            r = with_retry(get_source, lambda r: r.returncode != 0)
            if r.returncode != 0:
                problems.append(f"{p['id']}: 1차 자료 재수집 실패 {r.stdout.strip()[:120]}")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--ledger", type=Path)
    ap.add_argument("--safety", action="store_true")
    ap.add_argument("--leak-only", action="store_true", help="--safety의 옛 이름")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    files = [EVENTS_DIR / f"{args.event}.json"] if args.event else list(iter_event_files())
    if args.event and not files[0].exists():
        raise SystemExit(f"없음: {files[0]}")

    if args.safety or args.leak_only:
        out = {}
        for p in files:
            try:
                ev = json.loads(p.read_text(encoding="utf-8"))
                probs = safety_check(ev, p)
            except Exception as e:  # noqa: BLE001
                probs = [f"읽기 실패: {type(e).__name__}"]
            if probs:
                out[str(p.relative_to(ROOT))] = probs[:10]
        if not args.event:
            out.update(safety_scan_data())
        print(json.dumps({"unsafe_files": out, "leak_files": list(out)}, ensure_ascii=False))
        # 걸린 파일이 있으면 2로 끝낸다. 병합 워크플로가 이 종료 코드로 main 병합을 막는다(publish.py는 0·2를 정상으로 읽고 해당 파일만 뺀다).
        sys.exit(2 if out else 0)

    g_errs, g_warns = ([], []) if args.event else global_checks()
    titles = index_titles()
    ledger = load_json(args.ledger, {}) if args.ledger else {}
    results: list[Result] = []
    now = now_kst()
    live_stats = {"articles": 0, "drifted": 0, "extractor_changed": 0}
    for p in files:
        ev = load_json(p)
        res = check_event(ev, p, ci=args.ci, titles=titles)
        if args.ci and args.live and ev.get("status") == "published" and not ev.get("synthetic") and res.passed:
            h = content_hash(ev)
            entry = ledger.get(h) if isinstance(ledger.get(h), dict) else None
            if entry and entry.get("live_check_version") == LIVE_CHECK_VERSION:
                # 같은 내용 해시가 같은 재검증 규칙으로 이미 통과했다. 원문을 다시 받지 않는다(바뀐 원문 표시는 그때 기록 그대로).
                res.stats["ci_verified_at"] = entry.get("verified_at")
                if entry.get("drift"):
                    res.drift = entry["drift"]
            else:
                probs = live_fetch(ev)
                if probs:
                    res.errors.extend(["[CI 재검증 불가 — 게시 보류] " + x for x in probs])
                else:
                    ev_live = copy.deepcopy(ev)
                    # 에이전트 기록(quote_check)으로 통과시키지 않고 다시 받은 원문으로만 본다.
                    # 스탬프된 기록(문장 해시·추출기·페이지 제목 해시)은 '분석 뒤 무엇이 바뀌었는가'를 가리는 데만 쓴다.
                    live_ref = {a["id"]: a.pop("quote_check", None) or {} for a in ev_live.get("articles", [])}
                    if isinstance(ev_live.get("validation"), dict):
                        ev_live["validation"]["stats"] = {}
                    full = check_event(ev_live, p, ci=False, titles=titles, live_ref=live_ref)
                    live_stats["articles"] += len(ev_live.get("articles", []))
                    live_stats["drifted"] += sum(1 for d in full.drift.values() if "added" in d)
                    live_stats["extractor_changed"] += sum(1 for d in full.drift.values() if d.get("extractor_changed"))
                    if full.errors:
                        res.errors.extend(["[CI 재검증] " + e for e in full.errors])
                    else:
                        ledger[h] = {"verified_at": iso(now_kst()), "drift": full.drift, "live_check_version": LIVE_CHECK_VERSION}
                        res.stats["ci_verified_at"] = ledger[h]["verified_at"]
                        res.drift = full.drift
                        res.warnings.extend("[CI 재검증] " + w for w in full.warnings if "바뀌었다" in w or "고쳤다" in w or "추출 도구" in w)
        results.append(res)
        if args.write and not args.ci:
            for a in ev.get("articles", []):
                if a["id"] in res.quote_checks and res.passed:
                    a["quote_check"] = res.quote_checks[a["id"]]
            if not res.passed and ev.get("status") == "published":
                ev["status"] = "needs_review"
                ev["status_reason"] = f"검증 실패 {len(res.errors)}건 — 자세한 내용은 validation.errors"
            stats = dict(res.stats)
            ev["validation"] = {"passed": res.passed, "at": iso(now_kst()), "validator_version": VALIDATOR_VERSION, "content_sha256": "", "errors": res.errors[:50], "warnings": res.warnings[:50], "stats": stats}
            ev["validation"]["content_sha256"] = content_hash(ev)
            dump_json(p, ev)

    def published(r):
        e = load_json(r.path)
        return e.get("status") == "published" and not e.get("synthetic")

    publishable = [r.event_id for r in results if r.passed and published(r)]
    summary = {
        "checked_at": iso(now_kst()),
        "mode": "ci" if args.ci else "full",
        "validator_version": VALIDATOR_VERSION,
        "passed": sum(r.passed for r in results),
        "failed": sum(not r.passed for r in results),
        "failed_events": [r.event_id for r in results if not r.passed],
        "global_errors": g_errs,
        "publishable": publishable,
        "results": {r.event_id: {"passed": r.passed, "errors": r.errors, "warnings": r.warnings, "stats": r.stats} for r in results},
    }
    if not args.ci:
        dump_json(CACHE / "validate.json", summary)
    # 한 번에 대부분의 기사가 '바뀐 원문'으로 나오면 원문보다 추출 쪽(도구 버전·추출 규칙) 문제일 가능성이 크다. 크게 알린다.
    if live_stats["articles"]:
        gh = os.environ.get("GITHUB_ACTIONS") == "true"
        msg = None
        if live_stats["extractor_changed"]:
            msg = f"재검증한 기사 {live_stats['articles']}건 중 {live_stats['extractor_changed']}건은 본문 추출 도구가 분석 때와 다르다 — requirements.txt의 trafilatura 고정 버전과 fetch.EXTRACT_VERSION을 확인하라"
        elif live_stats["articles"] >= 4 and live_stats["drifted"] * 2 >= live_stats["articles"]:
            msg = f"재검증한 기사 {live_stats['articles']}건 중 {live_stats['drifted']}건이 '분석 뒤 원문이 바뀜'으로 나왔다 — 언론사 수정보다 추출 차이일 수 있다. fetch.py 추출 규칙 변경 여부를 확인하라"
        if msg:
            print(("::warning::" if gh else "⚠ ") + msg, file=sys.stderr)
    if args.ledger:
        if not args.event:
            # 현재 사건의 내용 해시와 최근 30일 안의 통과 기록만 남긴다. 장부가 끝없이 커지지 않게 하되,
            # 옛 커밋으로 배포를 다시 돌려도 새 사건의 통과 기록이 바로 지워지지 않게.
            current = {content_hash(load_json(r.path)) for r in results}
            keep_after = now - timedelta(days=30)

            def recent(v) -> bool:
                try:
                    return isinstance(v, dict) and parse_dt(v.get("verified_at")) >= keep_after
                except (TypeError, ValueError):
                    return False

            ledger = {h: v for h, v in ledger.items() if h in current or recent(v)}
        dump_json(args.ledger, ledger)
    if args.manifest:
        dump_json(
            args.manifest,
            {
                "generated_at": summary["checked_at"],
                "validator_version": VALIDATOR_VERSION,
                "publishable": publishable,
                "excluded": {r.event_id: r.errors[:5] for r in results if not r.passed},
                # 분석 뒤 원문이 바뀐 기사(사이트가 사건 페이지에 알린다)
                "drift": {r.event_id: r.drift for r in results if r.passed and r.drift and r.event_id in publishable},
                "ci_verified_at": {r.event_id: r.stats["ci_verified_at"] for r in results if r.passed and r.stats.get("ci_verified_at")},
            },
        )

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    else:
        for r in results:
            mark = "✓" if r.passed else "✗"
            print(f"{mark} {r.event_id}  오류 {len(r.errors)} · 경고 {len(r.warnings)}")
            if not args.quiet:
                for e in r.errors[:30]:
                    print(f"    ✗ {e}")
                for w in r.warnings[:15]:
                    print(f"    · {w}")
        for e in g_errs:
            print(f"✗ [전역] {e}")
        for w in g_warns:
            print(f"· [전역] {w}")
        print(f"\n사건 {len(results)}개: 통과 {summary['passed']} · 실패 {summary['failed']} · 게시 가능 {len(publishable)} · 전역 오류 {len(g_errs)}")
    if g_errs or (args.strict and summary["failed"]):
        sys.exit(1)


if __name__ == "__main__":
    main()
