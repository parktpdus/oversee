"""Oversee 파이프라인 공통 유틸리티.

모든 스크립트가 같은 규칙(경로, ID, 문장 분할, 정규화, 금지 표현)을 쓰도록 한곳에 모은다.
문장 분할과 정규화는 '결정적'이어야 한다: 같은 원문이면 언제 어디서 돌려도 같은 결과가 나와야
sentence_labels 길이 검사와 인용 대조가 의미를 가진다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
SCHEMAS = ROOT / "schemas"
CACHE = ROOT / ".cache"
EVENTS_DIR = DATA / "events"
OUTLETS_DIR = DATA / "outlets"
INDEX_DIR = DATA / "index"
ARTICLE_INDEX_DIR = INDEX_DIR / "articles"
STATE_DIR = DATA / "state"
RUNS_DIR = DATA / "runs"
CACHE_ARTICLES = CACHE / "articles"
CACHE_SOURCES = CACHE / "sources"
CACHE_META = CACHE / "meta"

KST = timezone(timedelta(hours=9), name="KST")
USER_AGENT = "OverseeBot/0.1 (+non-commercial media-literacy research; respects robots.txt)"

VALIDATOR_VERSION = "2.2.0"


# ---------------------------------------------------------------------------
# 시각
# ---------------------------------------------------------------------------
def now_kst() -> datetime:
    return datetime.now(tz=KST)


def iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def run_id_for(dt: datetime | None = None) -> str:
    dt = (dt or now_kst()).astimezone(KST)
    return dt.strftime("%Y%m%d-%H%M")


def parse_dt(value: str) -> datetime:
    """ISO 문자열을 aware datetime으로. 타임존이 없으면 KST로 간주."""
    v = value.strip().replace("Z", "+00:00")
    if len(v) == 10:
        dt = datetime.fromisoformat(v + "T00:00:00")
    else:
        dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


# ---------------------------------------------------------------------------
# 파일 입출력
# ---------------------------------------------------------------------------
def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def dump_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


VOLATILE_KEYS = ("computed_at", "generated_at")


def _strip_volatile(obj: Any, depth: int = 0) -> Any:
    """비교용 사본: 최상위와 한 단계 아래(예: observed·derived)의 계산 시각을 뺀다."""
    if isinstance(obj, dict):
        return {k: (_strip_volatile(v, depth + 1) if depth < 1 else v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    return obj


def dump_json_if_changed(path: Path, obj: Any) -> bool:
    """계산 시각 말고 바뀐 것이 있을 때만 쓴다. 집계를 다시 돌려도 내용이 같으면 파일(과 커밋)이 그대로다."""
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            old = None
        if old is not None and _strip_volatile(old) == _strip_volatile(json.loads(json.dumps(obj, ensure_ascii=False))):
            return False
    dump_json(path, obj)
    return True


def load_yaml(path: Path) -> Any:
    import yaml  # 지연 import: CI 최소 설치에서도 다른 기능은 동작하게

    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_outlet_config() -> list[dict]:
    cfg = load_yaml(CONFIG / "outlets.yaml")
    return cfg["outlets"]


def outlet_config_map() -> dict[str, dict]:
    return {o["id"]: o for o in load_outlet_config()}


def iter_event_files() -> Iterator[Path]:
    if EVENTS_DIR.exists():
        yield from sorted(EVENTS_DIR.glob("*.json"))


def iter_outlet_files() -> Iterator[Path]:
    if OUTLETS_DIR.exists():
        yield from sorted(OUTLETS_DIR.glob("*.json"))


# ---------------------------------------------------------------------------
# URL과 ID
# ---------------------------------------------------------------------------
_TRACKING_PARAMS = re.compile(
    r"^(utm_[a-z]+|fbclid|gclid|ref|refer|from|cmpid|ocid|rss|rssfeed|feed|sid1?|"
    r"mobile|dable|tracking|share|wt\.mc_id|_ga|spm|fromrss|in_cid|ito)$",
    re.I,
)


def canonical_url(url: str) -> str:
    """추적 파라미터와 프래그먼트를 지운 정규 URL. 기사 식별에 필요한 쿼리(idxno 등)는 남긴다."""
    url = url.strip()
    parts = urlsplit(url)
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"
    host = parts.netloc.lower()
    if host.endswith(":443") or host.endswith(":80"):
        host = host.rsplit(":", 1)[0]
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not _TRACKING_PARAMS.match(k)]
    query.sort()
    path = parts.path or "/"
    return urlunsplit((scheme, host, path, urlencode(query), ""))


def article_id(outlet_id: str, url: str) -> str:
    digest = hashlib.sha1(canonical_url(url).encode("utf-8")).hexdigest()[:10]
    return f"{outlet_id}-{digest}"


def domain_of(url: str) -> str:
    return urlsplit(url).netloc.lower().split(":")[0]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 텍스트 정규화와 문장 분할 (결정적)
# ---------------------------------------------------------------------------
_WS = re.compile(r"[ \t  -​  　﻿]+")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def normalize_ws(text: str) -> str:
    """인용 대조용 정규화: NFC + 모든 공백류를 한 칸으로, 앞뒤 공백 제거. (공백 정규화만 허용)"""
    text = nfc(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\s+", " ", _WS.sub(" ", text))
    return text.strip()


def clean_article_text(text: str) -> str:
    """캐시 저장 전 정리: 줄 단위 공백 정리, 빈 줄 하나로."""
    text = nfc(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WS.sub(" ", ln).strip() for ln in text.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln:
            out.append(ln)
    return "\n".join(out)


_ABBREV = re.compile(r"(?:\b[A-Z]|Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|etc|No|Inc|Co|Corp|Ltd|U\.S|U\.K|e\.g|i\.e)\.$")
# 종결부호(.?!…) 뒤에 닫는 따옴표·괄호가 0개 이상, 그 뒤 공백이 오면 문장 경계 후보
_BOUNDARY = re.compile(r"([.?!…。]+[\"'”’」』)\]]*)\s+")
_OPEN_Q = "“「『"
_CLOSE_Q = "”」』"


def _inside_quote(seg: str) -> bool:
    """seg 끝에서 아직 닫히지 않은 큰따옴표·낫표가 있으면 True. 직선 큰따옴표(\")는 홀짝으로 판단."""
    depth = 0
    for ch in seg:
        if ch in _OPEN_Q:
            depth += 1
        elif ch in _CLOSE_Q and depth > 0:
            depth -= 1
    return depth > 0 or seg.count('"') % 2 == 1


def split_sentences(text: str) -> list[str]:
    """한국어 기사용 결정적 문장 분할.

    - 줄바꿈은 항상 경계(문단·사진설명·소제목이 각각 문장 하나가 된다)
    - 줄 안에서는 종결부호 + (닫는 따옴표) + 공백에서 자른다
    - 큰따옴표·낫표 안에서는 자르지 않는다("투쟁! 쟁취!"처럼 인용 속 문장부호). 단 그 줄에서 따옴표가
      끝내 닫히지 않으면(원문 오류) 따옴표를 무시하고 자른다
    - "괜찮다."라고 처럼 종결부호 뒤에 공백 없이 이어지면 자르지 않는다
    - U.S. / Mr. 같은 영문 약어와 숫자 목록 "1. " 뒤에서는 자르지 않는다
    """
    sentences: list[str] = []
    for line in clean_article_text(text).split("\n"):
        quotes_balanced = not _inside_quote(line)
        start = 0
        for m in _BOUNDARY.finditer(line):
            end = m.end(1)
            candidate = line[start:end].strip()
            if not candidate:
                continue
            if _ABBREV.search(candidate) or re.fullmatch(r"\d{1,2}\.", candidate.split(" ")[-1] or ""):
                continue
            if quotes_balanced and _inside_quote(candidate):
                continue
            sentences.append(candidate)
            start = m.end()
        tail = line[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


# ---------------------------------------------------------------------------
# 금지 표현 (명예훼손 방지, CLAUDE.md 2절)
# ---------------------------------------------------------------------------
# 의도를 단정하는 표현: 분석 본문에서 '귀속 표지 없는' 곳에 나오면 검증 실패.
FORBIDDEN_ERROR = [
    r"거짓말", r"거짓", r"조작", r"선동", r"날조", r"왜곡", r"가짜\s?뉴스", r"허위", r"음모", r"세뇌",
    r"프로파간다", r"여론\s?몰이", r"물타기", r"언론\s?플레이", r"악의적", r"의도적", r"고의(?:적|로|성)",
    r"노린\s?(?:것|보도|기사)", r"노렸", r"노리고", r"기레기", r"속이(?:려|기|는)", r"속였", r"호도", r"기만",
    r"은폐", r"짜깁기", r"오도(?:하|했|한|된|해)", r"사기(?:극|꾼|행각|성)", r"꼼수", r"의도를\s?(?:갖고|가지고|숨기)",
    r"눈속임", r"흠집\s?내기", r"마녀\s?사냥", r"(?:정치|여론|언론)\s?공작", r"노림수", r"의도된", r"숨겼", r"감췄", r"덮으려",
    r"(?i:(?<![a-z])mislead[a-z]*)", r"(?i:(?<![a-z])smear[a-z]*)", r"(?i:(?<![a-z])hoax(?:es)?(?![a-z]))",
    # 영어: 한글이 \w라서 \b 대신 '앞뒤가 영문자가 아님'으로 경계를 잡는다(예: 'propaganda였다')
    r"(?i:(?<![a-z])fabricat[a-z]*)", r"(?i:(?<![a-z])propaganda(?![a-z]))", r"(?i:(?<![a-z])lie[sd]?(?![a-z]))", r"(?i:(?<![a-z])lying(?![a-z]))",
    r"(?i:(?<![a-z])manipulat[a-z]*)", r"(?i:(?<![a-z])disinformation(?![a-z]))", r"(?i:(?<![a-z])fake\s+news(?![a-z]))",
    r"(?i:(?<![a-z])deliberately(?![a-z]))", r"(?i:(?<![a-z])deceiv[a-z]*)",
]
# 의도 추정 섹션(ai_view.intent_speculation)에서는 '의도'에 관한 말만 허용한다(그래도 추정임을 밝혀야 한다).
INTENT_ALLOWED = {r"의도적", r"고의(?:적|로|성)", r"노린\s?(?:것|보도|기사)", r"노렸", r"노리고", r"의도를\s?(?:갖고|가지고|숨기)", r"(?i:(?<![a-z])deliberately(?![a-z]))"}
# 평가가 강한 표현: 경고(가능하면 관찰 가능한 표현으로 바꾼다).
FORBIDDEN_WARN = [r"편파", r"선정적", r"막말", r"궤변", r"억지", r"망언", r"충격적", r"황당"]

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060-\u2064\ufeff\u00ad]")
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|'[^']*'|‘[^’]*’|「[^」]*」|『[^』]*』|《[^》]*》|〈[^〉]*〉")
# 따옴표 묶음 뒤에 이런 말이 오면 '누군가의 말·명칭을 옮긴 것'으로 본다(귀속 표지).
_SPEECH_VERB = r"(?:주장|말|밝히|밝혔|비판|지적|규정|표현했|평가했|비난|언급|썼|적었|보도|발표|공격|반발|반박|호소|촉구|항의|설명|강조|묘사|부르|불렀|칭했|일컬|꼬집|성토|규탄|지칭|명명|질타|반문|되물|외쳤|요구)"
_ATTRIBUTION_AFTER = re.compile(
    r"^\s*(?:\)|\]|혐의|"
    r"(?:이?라고|이?라며|고)\s?" + _SPEECH_VERB + "|"
    r"(?:이?라는|이?란|등의|같은)\s?(?:주장|말|표현|비판|지적|규정|비난|공격|구호|용어|단어|혐의|명목|프레임|발언|논평|문구)(?:을|를|이|가|은|는|으로|로)?\s?"
    r"(?:했|썼|내놓|폈|펼|제기|사용|담|꺼냈|붙였|하며|하고|해|내세|들어|들고|반복|이어|되풀이|나왔|나온|받|퍼부|쏟아)|"
    r"[^.!?\"“”'‘’]{0,8}?(?:라고|라며|고)\s?" + _SPEECH_VERB + ")"
)
# 따옴표 뒤가 '필자 자신의 판단'이면(예: '왜곡'이라고 본다, '날조'라는 평가가 맞다) 귀속으로 보지 않는다
_OWN_JUDGMENT_AFTER = re.compile(r"^[^.!?]{0,20}?(?:본다|봐야|보인다|볼\s?수밖에|생각한다|판단한다|판단된다|맞다|정확하다|옳다|타당하다|틀림없|분명하다|할\s?수\s?있다|해야\s?한다|평가가\s?맞|표현이\s?정확)")


def normalize_for_check(text: str) -> str:
    """금지 표현·유출 검사용 정규화: NFKC(전각·호환 문자 통일) + 보이지 않는 문자 제거."""
    return _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text))


def strip_quoted(text: str) -> str:
    """귀속 표지가 붙은 따옴표 묶음(누군가의 말·혐의명)만 검사에서 뺀다. 표지 없는 따옴표는 그대로 검사한다."""
    out, pos = [], 0
    for m in _QUOTED.finditer(text):
        after = text[m.end() : m.end() + 24]
        out.append(text[pos : m.start()])
        attributed = _ATTRIBUTION_AFTER.search(after) and not _OWN_JUDGMENT_AFTER.search(after)
        out.append(" " if attributed else m.group(0))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def _spaced(pattern: str) -> str | None:
    """글자 사이에 공백을 끼운 변형(예: '거 짓 말', '조 작했다')도 잡는다.
    2글자 단어는 '강조 작업'처럼 앞 단어 끝 글자와 우연히 이어지는 오탐을 피하려고, 첫 음절 앞에 한글이 없을 때만 본다."""
    if re.fullmatch(r"[가-힣]{3,}", pattern):
        return r"\s?".join(pattern)
    if re.fullmatch(r"[가-힣]{2}", pattern):
        return r"(?<![가-힣])" + pattern[0] + r"\s+" + pattern[1]
    return None


def find_forbidden(text: str, allow: set[str] | None = None) -> tuple[list[str], list[str]]:
    bare = strip_quoted(normalize_for_check(text))
    errors: set[str] = set()
    for p in FORBIDDEN_ERROR:
        if allow and p in allow:
            continue
        for m in re.finditer(p, bare):
            errors.add(m.group(0))
        sp = _spaced(p)
        if sp:
            for m in re.finditer(sp, bare):
                errors.add(m.group(0))
    warns = sorted({m.group(0) for p in FORBIDDEN_WARN for m in re.finditer(p, bare)})
    return sorted(errors), warns


# ---------------------------------------------------------------------------
# JSON Schema
# ---------------------------------------------------------------------------
_SCHEMA_BASE = "https://oversee.schemas/"


def schema_validator(name: str):
    """schemas/{name}.schema.json의 Draft 2020-12 검증기. 상대 $ref는 같은 폴더의 다른 스키마로 풀린다."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    resources = []
    for p in sorted(SCHEMAS.glob("*.schema.json")):
        schema = load_json(p)
        resources.append((schema.get("$id", _SCHEMA_BASE + p.name), Resource.from_contents(schema)))
    registry = Registry().with_resources(resources)
    root = load_json(SCHEMAS / f"{name}.schema.json")
    return Draft202012Validator(root, registry=registry)


def schema_errors(name: str, obj: Any) -> list[str]:
    v = schema_validator(name)
    out = []
    for e in sorted(v.iter_errors(obj), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(x) for x in e.absolute_path) or "(root)"
        out.append(f"schema[{path}]: {e.message[:300]}")
    return out


# ---------------------------------------------------------------------------
# 캐시
# ---------------------------------------------------------------------------
def cached_article_path(aid: str) -> Path:
    return CACHE_ARTICLES / f"{aid}.json"


def load_cached_article(aid: str) -> dict | None:
    """{"id","url","title","text","fetched_at","outlet_id"} 또는 None"""
    return load_json(cached_article_path(aid))


def cached_sentences(aid: str) -> list[str] | None:
    c = load_cached_article(aid)
    if not c:
        return None
    return split_sentences(c["text"])


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def chunks(seq: list, n: int) -> Iterable[list]:
    for i in range(0, len(seq), n):
        yield seq[i : i + n]
