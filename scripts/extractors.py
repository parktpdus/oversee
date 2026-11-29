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


def candidates(page: str) -> list[tuple[str, str]]:
    out = []
    for name, fn in (("jsonld", from_jsonld), ("arc_fusion", from_arc_fusion), ("next_data", from_next_data), ("script_json", from_script_strings)):
        try:
            t = fn(page)
        except Exception:  # noqa: BLE001
            t = None
        if t and len(t) >= 150:
            out.append((name, t))
    return out


def pick_best(primary: str, page: str) -> tuple[str, str]:
    """trafilatura 결과(primary)와 보조 추출 결과 중 한국어 산문 점수가 가장 높은 것을 고른다."""
    best_name, best_text = "trafilatura", primary or ""
    best_score = prose_score(best_text)
    for name, text in candidates(page):
        sc = prose_score(text)
        if sc > best_score * 1.2 + 1:
            best_name, best_text, best_score = name, text, sc
    return best_name, best_text
