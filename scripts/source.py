"""1차 자료(보도자료·판결문·회의록·공시·통계 등)를 내려받아 .cache/sources/에 두고 대조를 돕는다.

  python scripts/source.py get URL            원문 가져오기(HTML·PDF. HWP는 미지원 → 'inaccessible'로 기록)
  python scripts/source.py show URL [--from N --to M]   번호 붙은 줄 출력
  python scripts/source.py grep URL "말"       그 말이 들어간 줄과 앞뒤 1줄
  python scripts/source.py list               캐시된 1차 자료 목록

발췌(excerpts)는 원문과 정확히 일치해야 한다(공백 정규화만 허용, validate.py가 대조). 300자·5개 이내.
원문 전체는 커밋하지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE_SOURCES, USER_AGENT, clean_article_text, dump_json, iso, load_json, now_kst  # noqa: E402
from robots import POLICY_TOKENS, RobotsCache, robots_get  # noqa: E402


def is_news_domain(url: str) -> bool:
    """config/outlets.yaml에 등록된 언론사 도메인이면 True(1차 자료로 쓸 수 없다)."""
    from common import domain_of, load_outlet_config

    host = domain_of(url)
    for o in load_outlet_config():
        for d in o.get("domains", []):
            d = d.lower()
            base = d[4:] if d.startswith("www.") else d
            if host == d or host == base or host.endswith("." + base):
                return True
    return False


def key_for(url: str) -> str:
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:16]


def path_for(url: str) -> Path:
    return CACHE_SOURCES / f"{key_for(url)}.json"


def load_source(url: str) -> dict | None:
    return load_json(path_for(url))


def extract_pdf(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    pages = []
    for i, page in enumerate(reader.pages):
        pages.append(f"[p.{i + 1}]\n" + (page.extract_text() or ""))
    return "\n".join(pages)


def cmd_get(args) -> int:
    import httpx

    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=False, timeout=40)
    robots = RobotsCache(client=httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=15))
    url = args.url
    if is_news_domain(url):
        print("REJECTED 언론사 기사는 1차 자료가 아니다(보도자료·판결문·회의록·공시·통계 등 원 출처를 찾는다)")
        return 2
    try:
        r, why, final = robots_get(client, robots, url, POLICY_TOKENS)
    except Exception as e:  # noqa: BLE001
        print(f"NETWORK_ERROR {type(e).__name__}: {e} → 네트워크 허용 목록(config/allowed-domains.txt)에 도메인이 있는지 확인")
        return 2
    if r is None:
        print(f"BLOCKED {why} → primary_sources[].status='inaccessible', search_note에 이유를 적는다")
        return 2
    if r.status_code != 200:
        print(f"HTTP {r.status_code}")
        return 2
    ctype = r.headers.get("content-type", "").lower()
    if "pdf" in ctype or url.lower().endswith(".pdf") or r.content[:4] == b"%PDF":
        text = extract_pdf(r.content)
        kind = "pdf"
    elif "hwp" in ctype or url.lower().endswith((".hwp", ".hwpx")):
        print("HWP 형식은 추출하지 못한다 → 같은 자료의 PDF·HTML 판을 찾거나 status='inaccessible'")
        return 2
    else:
        import trafilatura

        text = trafilatura.extract(r.text, include_comments=False, include_tables=True, favor_recall=True) or ""
        kind = "html"
    text = clean_article_text(text)
    rec = {"url": url, "final_url": final, "kind": kind, "text": text, "fetched_at": iso(now_kst()), "sha256": hashlib.sha256(r.content).hexdigest()}
    dump_json(path_for(url), rec)
    lines = text.split("\n")
    print(f"OK {kind} {len(text)}자 {len(lines)}줄 → {path_for(url).name}")
    for i, ln in enumerate(lines[:15]):
        print(f"{i:>4} {ln[:160]}")
    return 0


def _need(url: str) -> dict:
    rec = load_source(url)
    if not rec:
        raise SystemExit(f"캐시에 없음 — 먼저 source.py get {url}")
    return rec


def cmd_show(args) -> int:
    lines = _need(args.url)["text"].split("\n")
    end = args.to if args.to is not None else len(lines)
    for i in range(max(0, args.frm), min(len(lines), end)):
        print(f"{i:>4} {lines[i]}")
    return 0


def cmd_grep(args) -> int:
    lines = _need(args.url)["text"].split("\n")
    needle = re.sub(r"\s+", " ", args.text)
    hits = 0
    for i, ln in enumerate(lines):
        if needle in re.sub(r"\s+", " ", ln):
            for j in range(max(0, i - 1), min(len(lines), i + 2)):
                print(f"{'>' if j == i else ' '}{j:>4} {lines[j][:300]}")
            print()
            hits += 1
    print(f"{hits}곳 일치")
    return 0 if hits else 1


def cmd_list(args) -> int:
    for p in sorted(CACHE_SOURCES.glob("*.json")):
        rec = load_json(p)
        print(f"{p.stem} {rec['kind']:4} {len(rec['text']):>7}자 {rec['url']}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("url")
    s = sub.add_parser("show")
    s.add_argument("url")
    s.add_argument("--from", dest="frm", type=int, default=0)
    s.add_argument("--to", type=int)
    gr = sub.add_parser("grep")
    gr.add_argument("url")
    gr.add_argument("text")
    sub.add_parser("list")
    args = ap.parse_args()
    sys.exit({"get": cmd_get, "show": cmd_show, "grep": cmd_grep, "list": cmd_list}[args.cmd](args))


if __name__ == "__main__":
    main()
