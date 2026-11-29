"""기사 본문을 내려받아 실행 중 임시 캐시(.cache/articles/)에 둔다. 본문은 절대 커밋하지 않는다.

  python scripts/fetch.py get ID_OR_URL [...]      본문 가져오기(robots.txt 정책 준수)
  python scripts/fetch.py show ID [--blind]         번호 붙은 문장 출력(분석·라벨링용)
  python scripts/fetch.py find ID "찾을 말"          그 말을 포함한 문장 번호와 문장
  python scripts/fetch.py meta ID                   인덱스/캐시 메타데이터
  python scripts/fetch.py import URL --file F.txt   사람이 직접 읽고 제공한 본문을 캐시에 넣기(대화형 세션 전용)

import는 robots.txt가 자동 수집을 거부한 언론사 기사라도 '사람이' 읽어 붙여 넣은 본문으로 분석하는 경로다.
robots.txt는 자동 수집기 규칙이므로 사람이 읽은 글에는 적용되지 않는다. 출처는 text_source='user_supplied'로
공개 표시되고, 공개 데이터에는 여전히 120자 이내 인용 5개까지만 남는다. 스케줄 에이전트는 이 명령을 쓰지 않는다.

--blind: 언론사 이름과 URL을 숨긴다. PLAYBOOK 3.0 '블라인드 1차 판독'에 쓴다(내용으로 먼저 판단).
문장 번호는 scripts/common.py split_sentences 기준이며 sentence_labels와 @s 참조가 이 번호를 쓴다.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ARTICLE_INDEX_DIR,
    CACHE_ARTICLES,
    CACHE_META,
    USER_AGENT,
    article_id,
    cached_article_path,
    canonical_url,
    clean_article_text,
    domain_of,
    dump_json,
    eprint,
    iso,
    load_cached_article,
    load_json,
    load_outlet_config,
    now_kst,
    split_sentences,
)
from extractors import pick_best  # noqa: E402
from robots import POLICY_TOKENS, RobotsCache  # noqa: E402

BOILERPLATE = re.compile(
    r"(무단\s?전재|재배포\s?금지|재배포금지|Copyright|ⓒ|©|저작권자|All rights reserved|기사제보|제보하기|카카오톡\s?(채널|제보)|"
    r"^\s*[▶☞►]|관련\s?기사\s?[\]】]|^\s*\[관련기사\]|구독\s?신청|^\s*[\w.+-]+@[\w-]+\.[\w.]+\s*$|^\s*https?://\S+\s*$|"
    r"AI\s?학습\s?(및\s?)?활용\s?금지|이 기사를 추천합니다|좋아요|공유하기)",
    re.I,
)


def strip_boilerplate(text: str) -> str:
    lines = [ln for ln in clean_article_text(text).split("\n") if not BOILERPLATE.search(ln)]
    return "\n".join(lines)


_PUB_PATTERNS = [
    re.compile(r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\']([^"\']+)'),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']article:published_time'),
    re.compile(r'"datePublished"\s*:\s*"([^"]+)"'),
    re.compile(r'<meta[^>]+name=["\'](?:pubdate|publish-date|date)["\'][^>]+content=["\']([^"\']+)'),
]


def page_published_time(html: str) -> str | None:
    """기사 페이지가 밝힌 발행 시각(ISO, KST). 피드 시각보다 우선한다. 타임존이 없으면 KST로 본다."""
    from collect import parse_any_date

    for rx in _PUB_PATTERNS:
        m = rx.search(html)
        if m:
            raw = re.sub(r"\.\d+", "", m.group(1).strip())
            dt = parse_any_date(raw)
            if dt:
                return iso(dt)
    return None


def domain_outlet_map() -> dict[str, str]:
    m = {}
    for o in load_outlet_config():
        for d in o.get("domains", []):
            m[d.lower()] = o["id"]
    return m


def outlet_for_url(url: str) -> str | None:
    host = domain_of(url)
    m = domain_outlet_map()
    if host in m:
        return m[host]
    for d, oid in m.items():
        if host.endswith("." + d) or d.endswith("." + host):
            return oid
    return None


def index_lookup(aid: str) -> dict | None:
    meta = load_json(CACHE_META / f"{aid}.json")
    if meta:
        return meta
    for f in sorted(glob.glob(str(ARTICLE_INDEX_DIR / "*.json")), reverse=True):
        idx = load_json(Path(f))
        cols = idx["cols"]
        for row in idx["rows"]:
            if row[0] == aid:
                return dict(zip(cols, row))
    return None


def resolve(target: str) -> tuple[str, str, str | None]:
    """ID 또는 URL → (article_id, url, outlet_id)"""
    if target.startswith("http"):
        oid = outlet_for_url(target)
        if not oid:
            raise SystemExit(f"언론사를 알 수 없는 도메인: {domain_of(target)} (config/outlets.yaml domains에 추가하라)")
        return article_id(oid, target), target, oid
    meta = index_lookup(target)
    if not meta:
        raise SystemExit(f"인덱스에서 찾을 수 없음: {target}")
    return target, meta["url"], meta["outlet_id"]


def fetch_one(target: str, robots: RobotsCache, client, force: bool = False) -> dict:
    aid, url, oid = resolve(target)
    if not force and cached_article_path(aid).exists():
        c = load_cached_article(aid)
        return {"id": aid, "status": "cached", "chars": len(c["text"]), "sentences": len(split_sentences(c["text"]))}
    ok, why = robots.check(url, POLICY_TOKENS)
    if not ok:
        return {"id": aid, "status": "robots_blocked", "reason": why}
    try:
        r = client.get(url)
    except Exception as e:  # noqa: BLE001
        return {"id": aid, "status": "network_error", "reason": f"{type(e).__name__}: {str(e)[:160]}"}
    if r.status_code != 200:
        return {"id": aid, "status": "http_error", "reason": f"HTTP {r.status_code}"}
    import trafilatura

    html = r.text
    text = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True, deduplicate=True) or ""
    meta = trafilatura.extract_metadata(html)
    extractor_name, text = pick_best(text, html)
    text = strip_boilerplate(text)
    if len(text) < 200:
        amp = re.search(r'<link[^>]+rel=["\']amphtml["\'][^>]+href=["\']([^"\']+)', html) or re.search(r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']amphtml', html)
        if amp:
            amp_url = amp.group(1)
            ok_amp, _ = robots.check(amp_url, POLICY_TOKENS)
            if ok_amp:
                try:
                    ra = client.get(amp_url)
                    if ra.status_code == 200:
                        t2 = trafilatura.extract(ra.text, include_comments=False, favor_precision=True) or ""
                        n2, t2 = pick_best(t2, ra.text)
                        t2 = strip_boilerplate(t2)
                        if len(t2) > len(text):
                            text, extractor_name = t2, "amp+" + n2
                except Exception:  # noqa: BLE001
                    pass
    rec = {
        "id": aid,
        "outlet_id": oid,
        "url": url,
        "final_url": str(r.url),
        "title": (meta.title if meta and meta.title else "") or (index_lookup(aid) or {}).get("title", ""),
        "published_meta": meta.date if meta else None,
        "published_page": page_published_time(html),
        "text": text,
        "html_sha256": hashlib.sha256(r.content).hexdigest(),
        "fetched_at": iso(now_kst()),
        "extractor": f"{extractor_name} (trafilatura {trafilatura.__version__})",
        "extraction_ok": len(text) >= 200,
    }
    dump_json(cached_article_path(aid), rec)
    time.sleep(1.0)
    return {"id": aid, "status": "ok" if rec["extraction_ok"] else "too_short", "chars": len(text), "sentences": len(split_sentences(text))}


def cmd_get(args) -> int:
    import httpx

    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=25)
    robots = RobotsCache(client=client)
    CACHE_ARTICLES.mkdir(parents=True, exist_ok=True)
    bad = 0
    for t in args.targets:
        res = fetch_one(t, robots, client, force=args.force)
        print(json.dumps(res, ensure_ascii=False))
        bad += res["status"] not in ("ok", "cached")
    return 1 if bad and bad == len(args.targets) else 0


def cmd_show(args) -> int:
    c = load_cached_article(args.id)
    if not c:
        raise SystemExit(f"캐시에 없음: {args.id} — 먼저 fetch.py get {args.id}")
    sents = split_sentences(c["text"])
    if args.blind:
        print(f"[블라인드 판독] 기사 {hashlib.sha1(args.id.encode()).hexdigest()[:6]}  제목: {c['title']}")
    else:
        print(f"[{c['outlet_id']}] {c['title']}\n{c['url']}\n수집 {c['fetched_at']}  페이지 발행 시각 {c.get('published_page') or '(없음)'}  ← analysis의 published_at은 이 값을 쓴다(없으면 인덱스 값)")
    print(f"문장 {len(sents)}개 (sentence_labels 길이가 이 수와 같아야 한다)\n")
    for i, s in enumerate(sents):
        print(f"s{i:<3} {s}")
    return 0


def cmd_find(args) -> int:
    c = load_cached_article(args.id)
    if not c:
        raise SystemExit(f"캐시에 없음: {args.id}")
    needle = re.sub(r"\s+", " ", args.text).strip()
    hits = 0
    for i, s in enumerate(split_sentences(c["text"])):
        if needle in re.sub(r"\s+", " ", s):
            print(f"s{i}: {s}")
            hits += 1
    if not hits:
        print("일치 없음(공백 외 글자가 하나라도 다르면 인용으로 쓸 수 없다)")
    return 0 if hits else 1


def cmd_import(args) -> int:
    aid, url, oid = resolve(args.url)
    text = strip_boilerplate(Path(args.file).read_text(encoding="utf-8"))
    if len(text) < 100:
        raise SystemExit("본문이 너무 짧다(100자 미만)")
    meta = index_lookup(aid) or {}
    rec = {
        "id": aid,
        "outlet_id": oid,
        "url": url,
        "final_url": url,
        "title": args.title or meta.get("title", ""),
        "published_meta": None,
        "text": text,
        "html_sha256": None,
        "fetched_at": iso(now_kst()),
        "extractor": "user_supplied",
        "provenance": "user_supplied",
        "extraction_ok": True,
    }
    CACHE_ARTICLES.mkdir(parents=True, exist_ok=True)
    dump_json(cached_article_path(aid), rec)
    print(json.dumps({"id": aid, "status": "imported", "chars": len(text), "sentences": len(split_sentences(text))}, ensure_ascii=False))
    print("분석 시 이 기사의 text_source를 'user_supplied'로 적는다.")
    return 0


def cmd_meta(args) -> int:
    print(json.dumps(index_lookup(args.id), ensure_ascii=False, indent=1))
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("targets", nargs="+")
    g.add_argument("--force", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("id")
    s.add_argument("--blind", action="store_true")
    f = sub.add_parser("find")
    f.add_argument("id")
    f.add_argument("text")
    m = sub.add_parser("meta")
    m.add_argument("id")
    im = sub.add_parser("import")
    im.add_argument("url")
    im.add_argument("--file", required=True)
    im.add_argument("--title")
    args = ap.parse_args()
    sys.exit({"get": cmd_get, "show": cmd_show, "find": cmd_find, "meta": cmd_meta, "import": cmd_import}[args.cmd](args))


if __name__ == "__main__":
    main()
