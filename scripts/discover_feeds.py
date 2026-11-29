"""RSS/사이트맵 후보를 실제로 내려받아 작동 여부를 확인하고, 홈페이지에서 피드 링크를 찾는다.

사용:
  python scripts/discover_feeds.py --candidates FILE.json   # {"outlet_id": {"home": url, "feeds": [url,...]}}
  python scripts/discover_feeds.py --outlet hani            # outlets.yaml의 홈페이지에서 탐색

결과: 각 URL의 HTTP 상태, 항목 수, 최신 항목 시각, 제목 예시. 피드가 깨졌을 때 대체 경로를 찾는 데 쓴다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import USER_AGENT, load_json, outlet_config_map  # noqa: E402

HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.8, */*;q=0.5"}
LINK_RE = re.compile(r"<link[^>]+type=[\"']application/(?:rss|atom)\+xml[\"'][^>]*>", re.I)
HREF_RE = re.compile(r"href=[\"']([^\"']+)[\"']", re.I)
A_RSS_RE = re.compile(r"href=[\"']([^\"']*(?:rss|RSS|feed)[^\"']*)[\"']")


async def fetch(client, url: str):
    try:
        r = await client.get(url, follow_redirects=True, timeout=20)
        return r.status_code, r.content, str(r.url), None
    except Exception as e:  # noqa: BLE001
        return None, b"", url, f"{type(e).__name__}: {e}"[:200]


def parse_feed(content: bytes) -> dict:
    import feedparser

    d = feedparser.parse(content)
    items = d.entries or []
    latest = None
    for e in items:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if t:
            dt = datetime(*t[:6], tzinfo=timezone.utc)
            latest = max(latest, dt) if latest else dt
    # 사이트맵(urlset) 감지
    is_sitemap = b"<urlset" in content[:2000] or b"<sitemapindex" in content[:2000]
    return {
        "items": len(items),
        "latest": latest.isoformat() if latest else None,
        "sample": [e.get("title", "")[:60] for e in items[:3]],
        "bozo": bool(d.bozo) and not items,
        "sitemap": is_sitemap,
    }


async def probe(outlet_id: str, home: str | None, feeds: list[str], discover: bool) -> dict:
    import httpx

    out = {"outlet": outlet_id, "results": [], "discovered": []}
    async with httpx.AsyncClient(headers=HEADERS, http2=False) as client:
        urls = list(dict.fromkeys(feeds))
        if discover and home:
            status, content, final, err = await fetch(client, home)
            if content:
                html = content.decode("utf-8", errors="ignore")
                found = []
                for tag in LINK_RE.findall(html):
                    m = HREF_RE.search(tag)
                    if m:
                        found.append(urljoin(final, m.group(1)))
                for m in A_RSS_RE.findall(html)[:15]:
                    if m.startswith("javascript"):
                        continue
                    found.append(urljoin(final, m))
                out["discovered"] = list(dict.fromkeys(found))[:20]
                urls += [u for u in out["discovered"] if u not in urls]
            else:
                out["home_error"] = err or status
        for url in urls[:25]:
            status, content, final, err = await fetch(client, url)
            res = {"url": url, "status": status, "final": final if final != url else None, "error": err}
            if status == 200 and content:
                head = content[:300].lstrip().lower()
                if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
                    res["kind"] = "html"
                else:
                    res.update(parse_feed(content))
            out["results"].append(res)
    return out


async def main_async(targets: dict, discover: bool) -> list[dict]:
    sem = asyncio.Semaphore(8)

    async def one(oid, spec):
        async with sem:
            return await probe(oid, spec.get("home"), spec.get("feeds", []), discover)

    return await asyncio.gather(*(one(o, s) for o, s in targets.items()))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", type=Path)
    ap.add_argument("--outlet", action="append", default=[])
    ap.add_argument("--no-discover", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    targets: dict = {}
    if args.candidates:
        targets.update(load_json(args.candidates))
    if args.outlet:
        cfg = outlet_config_map()
        for oid in args.outlet:
            o = cfg[oid]
            targets[oid] = {"home": o.get("homepage"), "feeds": [f["url"] for f in o.get("feeds", [])]}
    results = asyncio.run(main_async(targets, not args.no_discover))
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return
    for r in results:
        print(f"== {r['outlet']}  discovered={len(r['discovered'])} {r.get('home_error') or ''}")
        for x in r["results"]:
            if x.get("items"):
                print(f"   OK  {x['items']:>3} items latest={x['latest']} {x['url']}" + (f" -> {x['final']}" if x.get("final") else ""))
                print(f"       e.g. {x['sample'][:2]}")
            elif x.get("sitemap"):
                print(f"   SM  sitemap {x['url']}")
            else:
                print(f"   --  {x['status']} {x.get('kind') or ''} {x.get('error') or ''} {x['url']}")


if __name__ == "__main__":
    main()
