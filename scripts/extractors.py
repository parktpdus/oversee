"""기사 본문 추출기 모음.

trafilatura가 실패하는(본문이 HTML이 아니라 페이지 안 JSON에 들어 있는) 사이트를 위한 보조 추출기.
모두 '페이지가 이미 내려준 데이터'만 읽는다(추가 요청·우회 없음).

  A. JSON-LD articleBody
  B. Arc XP  Fusion.globalContent.content_elements (조선일보 등)
  C. Next.js __NEXT_DATA__ 의 {"type":"text","content":...} 블록 (뉴스1 등)
  D. 스크립트 안 JSON 문자열 중 한국어 산문 점수가 가장 높은 것 (JTBC react-query 등)

pick_best()가 후보 중 가장 그럴듯한 본문을 고른다.
"""
from __future__ import annotations

import html as htmlmod
import json
import re

_SENT_END = re.compile(r"(다|요|죠|음|함|임|니다|까)[.?!][\"'”’)]?(\s|$)")
_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<\s*br\s*/?\s*>|</p\s*>|<p[^>]*>", re.I)
_JSON_STR = re.compile(r'"((?:[^"\\]|\\.){200,})"')


def html_to_text(s: str) -> str:
    s = _BR.sub("\n", s)
    s = _TAG.sub("", s)
    s = htmlmod.unescape(s)
    return "\n".join(ln.strip() for ln in s.split("\n") if ln.strip())


def prose_score(text: str) -> int:
    return len(_SENT_END.findall(text))


def from_jsonld(page: str) -> str | None:
    best = None
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except Exception:  # noqa: BLE001
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                body = cur.get("articleBody")
                if isinstance(body, str) and (best is None or len(body) > len(best)):
                    best = body
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)
    return html_to_text(best) if best else None


def _balanced_json_after(page: str, marker: str) -> dict | None:
    i = page.find(marker)
    if i < 0:
        return None
    start = page.find("{", i)
    if start < 0:
        return None
    depth, in_str, esc = 0, False, False
    for j in range(start, min(len(page), start + 3_000_000)):
        ch = page[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(page[start : j + 1])
                except Exception:  # noqa: BLE001
                    return None
    return None


def from_arc_fusion(page: str) -> str | None:
    data = _balanced_json_after(page, "Fusion.globalContent")
    if not data:
        return None
    parts = []
    for el in data.get("content_elements", []):
        if el.get("type") in ("text", "header") and isinstance(el.get("content"), str):
            parts.append(html_to_text(el["content"]))
    return "\n".join(p for p in parts if p) or None


def _walk_text_blocks(obj, out: list[str]) -> None:
    if isinstance(obj, dict):
        if obj.get("type") in ("text", "paragraph") and isinstance(obj.get("content"), str):
            out.append(html_to_text(obj["content"]))
            return
        for v in obj.values():
            _walk_text_blocks(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_text_blocks(v, out)


def from_next_data(page: str) -> str | None:
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except Exception:  # noqa: BLE001
        return None
    out: list[str] = []
    _walk_text_blocks(data, out)
    text = "\n".join(t for t in out if t)
    return text or None


_CODEY = re.compile(r"static/chunks|function\s*\(|\bvar\s|=>|\$L|\n[0-9a-f]{1,3}:")


def _all_strings(obj, out: list[str]) -> None:
    if isinstance(obj, str):
        if len(obj) >= 150:
            out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _all_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _all_strings(v, out)


def _string_candidates(script: str) -> list[str]:
    out: list[str] = []
    # 1) push({...}) / = {...} 형태의 JSON 객체를 통째로 파싱해 내부 문자열을 모은다(react-query 등)
    for marker in (".push(", "= ", "=("):
        pos = 0
        while True:
            i = script.find(marker, pos)
            if i < 0 or len(out) > 400:
                break
            obj = _balanced_json_after(script[i : i + 3_000_000], marker)
            if obj is not None:
                _all_strings(obj, out)
            pos = i + len(marker)
    # 2) 그래도 없으면 JSON 문자열 리터럴을 직접 디코드
    if not out:
        for raw in _JSON_STR.findall(script):
            try:
                out.append(json.loads('"' + raw + '"'))
            except Exception:  # noqa: BLE001
                continue
    return out


def from_script_strings(page: str) -> str | None:
    best, best_key = None, (0, 0.0)
    for script in re.findall(r"<script[^>]*>(.*?)</script>", page, re.S):
        if len(script) < 1000:
            continue
        for s in _string_candidates(script):
            if _CODEY.search(s):
                continue
            text = html_to_text(s)
            sc = prose_score(text)
            if sc < 3:
                continue
            hangul = len(re.findall(r"[가-힣]", text))
            density = hangul / max(1, len(text))
            key = (sc, density)
            if density >= 0.35 and key > best_key:
                best, best_key = text, key
    return best


_BLOCK_TAGS = ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "blockquote", "figcaption", "tr")


def _element_text(el) -> str:
    for e in el.iter(*_BLOCK_TAGS):
        e.tail = "\n" + (e.tail or "")
    return "\n".join(ln.strip() for ln in el.text_content().split("\n") if ln.strip())


def from_microdata(page: str) -> str | None:
    """schema.org 마이크로데이터 itemprop="articleBody"(언론사가 표시한 본문 정본). 광고·스크립트 블록은 뺀다."""
    if "articleBody" not in page:
        return None
    try:
        from lxml import html as LH

        doc = LH.fromstring(page)
    except Exception:  # noqa: BLE001
        return None
    els = doc.xpath('//*[@itemprop="articleBody"]')
    if not els:
        return None
    el = max(els, key=lambda e: len(e.text_content()))
    for bad in el.xpath('.//script|.//style|.//iframe|.//noscript|.//figure|.//figcaption|.//*[contains(@id,"Ad") or contains(@id,"ad_") or contains(@class,"ad_") or contains(@class,"_ad") or contains(@class,"adsbygoogle") or contains(@class,"photo") or contains(@class,"caption")]'):
        bad.drop_tree()
    text = _element_text(el)
    text = "\n".join(ln for ln in text.split("\n") if ln.strip() not in ("AD", "광고"))
    return text or None


def from_dense_block(page: str) -> str | None:
    """HTML에서 한국어 산문 점수가 가장 높은 블록(본문 컨테이너 추정)의 텍스트.
    JSON-LD 정본이 없는 사이트에서 '추출기가 빠뜨린 문단'을 찾는 기준으로 쓴다."""
    try:
        from lxml import html as LH

        doc = LH.fromstring(page)
    except Exception:  # noqa: BLE001
        return None
    for bad in doc.xpath("//script|//style|//nav|//header|//footer|//aside|//form|//noscript|//iframe"):
        bad.drop_tree()
    scored = []
    for el in doc.iter("div", "article", "section", "main", "td"):
        try:
            sc = prose_score(el.text_content())
        except Exception:  # noqa: BLE001
            continue
        if sc >= 3:
            scored.append((sc, el))
    if not scored:
        return None
    top = max(sc for sc, _ in scored)
    # 최고 점수의 90% 이상을 담은 블록 중 가장 작은 것(본문만 감싼 컨테이너)
    cands = [(len(el.text_content()), el) for sc, el in scored if sc >= 0.9 * top]
    el = min(cands, key=lambda x: x[0])[1]
    for e in el.iter(*_BLOCK_TAGS):
        e.tail = "\n" + (e.tail or "")
    text = "\n".join(ln.strip() for ln in el.text_content().split("\n") if ln.strip())
    return text or None


def candidates(page: str) -> list[tuple[str, str]]:
    out = []
    for name, fn in (("jsonld", from_jsonld), ("microdata", from_microdata), ("arc_fusion", from_arc_fusion), ("next_data", from_next_data), ("script_json", from_script_strings)):
        try:
            t = fn(page)
        except Exception:  # noqa: BLE001
            t = None
        if t and len(t) >= 150:
            out.append((name, t))
    return out


_OG_DESC = re.compile(r'<meta[^>]+(?:property|name)=["\'](?:og:description|description)["\'][^>]+content=["\']([^"\']+)', re.I)
_OG_DESC2 = re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:description|description)["\']', re.I)


def _norm(t: str) -> str:
    """비교용: 한글·영숫자만 남긴다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", htmlmod.unescape(t or ""))


def og_description(page: str) -> str | None:
    m = _OG_DESC.search(page) or _OG_DESC2.search(page)
    return htmlmod.unescape(m.group(1)).strip() if m else None


def coverage(reference: str | None, text: str) -> float | None:
    """reference(예: JSON-LD articleBody)의 문장 중 text에 들어 있는 비율."""
    if not reference:
        return None
    from common import split_sentences

    ref = [_norm(x) for x in split_sentences(reference) if _SENT_END.search(x + " ")]  # 산문 문장만(목록·제목 줄 제외)
    ref = [x for x in ref if len(x) >= 12]
    if not ref:
        return None
    body = _norm(text)
    return sum(1 for x in ref if x[:40] in body) / len(ref)


def lead_present(lead: str | None, text: str) -> bool | None:
    """리드(og:description 앞부분)가 text에 있는지. 날짜 괄호 등 사소한 차이를 견디도록 8글자 조각 일치율로 본다."""
    if not lead:
        return None
    key = _norm(lead)[:60]
    if len(key) < 20:
        return None
    body = _norm(text)
    grams = [key[i : i + 8] for i in range(0, len(key) - 7, 4)]
    return sum(1 for g in grams if g in body) / len(grams) >= 0.5


PREFERENCE = ["trafilatura", "jsonld", "microdata", "arc_fusion", "next_data", "script_json", "amp", "trafilatura_recall"]
_CAPTION = re.compile(r"^\s*[<▲△◇■]|사진\s?=|사진\s?제공|\(사진|제공\)|기자\s?=\s?.{0,80}(?:있다|모습이다|모습\.?)\s*$|^[^.]{0,40}[가-힣]\s(?:이재명|대통령)[^.]{0,80}(?:있다|모습이다)\.?$")


def span_gaps(dense: str | None, chosen: str) -> tuple[list[str], str | None]:
    """밀집 블록에서 '추출 본문의 첫 문장~끝 문장' 구간을 찾아, 그 사이에 있는데 추출에서 빠진 산문 문장을 돌려준다.
    반환: (빠진 문장들, 구간 텍스트[복구용])."""
    if not dense:
        return [], None
    from common import split_sentences

    dl = [x for x in split_sentences(dense)]
    body = _norm(chosen)
    hit = [i for i, x in enumerate(dl) if len(_norm(x)) >= 12 and _norm(x)[:40] in body]
    if len(hit) < 2:
        return [], None
    i0, i1 = hit[0], hit[-1]
    span = dl[i0 : i1 + 1]
    def near_dup(x: str) -> bool:
        """요약 상자처럼 본문 문장을 거의 그대로 되풀이한 줄인가(5글자 조각의 70% 이상이 본문에 있음)."""
        n = _norm(x)
        grams = [n[i : i + 5] for i in range(0, max(1, len(n) - 4), 2)]
        return bool(grams) and sum(1 for g in grams if g in body) / len(grams) >= 0.7

    missing = [x for x in span if _SENT_END.search(x + " ") and len(_norm(x)) >= 15 and _norm(x)[:40] not in body and not _CAPTION.search(x) and not near_dup(x)]
    return missing, "\n".join(span)


def choose(page: str, base: list[tuple[str, str]]) -> tuple[str, str, list[str]]:
    """후보(trafilatura 정밀·재현, 구조화 데이터, AMP) 중 본문을 고른다.

    1) 한국어 산문이 있는 후보만 남긴다.
    2) og:description 리드와 맞는 후보가 하나라도 있으면 그런 후보만 남긴다(리드 누락 방지).
       og:description은 언론사 요약(예: AI 요약)일 때가 많아 '의심' 판정 근거로는 쓰지 않는다.
    3) JSON-LD articleBody(언론사 정본)가 있으면 그 문장을 가장 많이 담은 후보만 남긴다.
    4) 남은 것 중 정밀한 추출기를 우선한다.
    5) HTML 산문 밀집 블록과 비교해, 추출 본문의 첫 문장~끝 문장 사이에서 빠진 문단이 있으면 그 구간으로 복구한다
       (예: 광고 표지 'AD' 뒤 문단을 추출기가 버리는 경우). 복구할 수 없으면 의심으로 표시한다.
    반환: (추출기 이름, 본문, 의심 사유). 의심 사유가 있으면 누락·헤드라인 판정을 할 수 없다(validate.py).
    """
    cands = [(n, t) for n, t in base if t and len(t) >= 80] + candidates(page)
    cands = [c for c in cands if prose_score(c[1]) >= 2] or cands
    if not cands:
        return "none", "", ["본문 추출 실패"]
    lead = og_description(page)
    with_lead = [c for c in cands if lead_present(lead, c[1])]
    if with_lead:
        cands = with_lead
    ref = from_jsonld(page) or from_microdata(page)
    covs = {id(c): coverage(ref, c[1]) for c in cands}
    if ref and any(v is not None for v in covs.values()):
        top = max(v for v in covs.values() if v is not None)
        cands = [c for c in cands if covs[id(c)] is not None and covs[id(c)] >= top - 0.05]
    rank = {n: i for i, n in enumerate(PREFERENCE)}
    name, text = min(cands, key=lambda c: rank.get(c[0], 99))
    reasons = []
    cov = coverage(ref, text)
    if cov is not None and cov < 0.85:
        reasons.append(f"언론사 정본(articleBody)의 문장 중 {cov:.0%}만 추출됨")
    # 정본이 없으면 HTML 산문 밀집 블록과 비교해 '첫 문장~끝 문장' 사이 빠진 산문(사진설명 제외)이 있으면 의심으로만 표시
    if ref is None:
        missing, _ = span_gaps(from_dense_block(page), text)
        if missing and sum(len(x) for x in missing) >= 60:
            reasons.append(f"본문 중간 문장 {len(missing)}개가 추출에서 빠졌을 수 있음(예: «{missing[0][:30]}…») — 원문 확인 필요")
    if len(text) < 200:
        reasons.append("본문 200자 미만")
    return name, text, reasons


def pick_best(primary: str, page: str) -> tuple[str, str]:
    """하위 호환: trafilatura 결과와 구조화 데이터 중 고른다."""
    name, text, _ = choose(page, [("trafilatura", primary)])
    return name, text
