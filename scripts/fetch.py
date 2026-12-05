"""기사 본문을 내려받아 실행 중 임시 캐시(.cache/articles/)에 둔다. 본문은 절대 커밋하지 않는다.

  python scripts/fetch.py get ID_OR_URL [...]      본문 가져오기(robots.txt 정책 준수)
  python scripts/fetch.py blind ID [ID ...]          블라인드 판독용 무작위 별칭 발급(언론사·ID를 숨김)
  python scripts/fetch.py show ID|별칭 [--blind]     번호 붙은 문장 출력(분석·라벨링용). --blind: 바이라인·언론사명 가림
  python scripts/fetch.py unblind                   별칭 ↔ 기사 ID 공개(블라인드 판정을 마친 뒤에만)
  python scripts/fetch.py find ID "찾을 말"          그 말을 포함한 문장 번호와 문장
  python scripts/fetch.py meta ID                   인덱스/캐시 메타데이터
  python scripts/fetch.py import URL --file F.txt   사람이 직접 읽고 제공한 본문을 캐시에 넣기(대화형 세션 전용)

import는 robots.txt가 자동 수집을 거부한 언론사 기사라도 '사람이' 읽어 붙여 넣은 본문으로 분석하는 경로다.
robots.txt는 자동 수집기 규칙이므로 사람이 읽은 글에는 적용되지 않는다. 출처는 text_source='user_supplied'로
공개 표시되고, 공개 데이터에는 여전히 120자 이내 인용 5개까지만 남는다. 스케줄 에이전트는 이 명령을 쓰지 않는다.

--blind: 언론사 이름·URL·바이라인을 가린다. PLAYBOOK 3.0 '블라인드 1차 판독'에 쓴다(내용으로 먼저 판단).
가림은 문장 안의 글자만 바꾸므로 문장 번호는 그대로다.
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
from datetime import timedelta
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
from extractors import choose  # noqa: E402
from robots import POLICY_TOKENS, RobotsCache, is_transient_robots_note, robots_get  # noqa: E402

# 본문 추출 규칙 버전. choose()·strip_boilerplate()·후보 구성을 바꾸면 올린다.
# 스탬프에 남아, CI 재검증이 '언론사가 고친 것'과 '추출 방식이 바뀐 것'을 가리는 데 쓴다(validate.extractor_changed).
EXTRACT_VERSION = "1"
_EXTRACT_LIBS = ("trafilatura", "lxml", "htmldate", "courlan", "charset-normalizer")


def extract_libs() -> dict[str, str]:
    """본문 추출에 영향을 주는 라이브러리 버전 묶음. 스탬프에 남아, 버전이 바뀌면 CI가 '추출 차이'로 가린다."""
    from importlib.metadata import PackageNotFoundError, version

    out = {}
    for name in _EXTRACT_LIBS:
        try:
            out[name] = version(name)
        except PackageNotFoundError:
            out[name] = "?"
    return out

BOILERPLATE = re.compile(
    r"(무단\s?전재|재배포\s?금지|재배포금지|Copyright|ⓒ|©|저작권자|All rights reserved|기사제보|제보하기|카카오톡\s?(채널|제보)|"
    r"^\s*[▶☞►]|관련\s?기사\s?[\]】]|^\s*\[관련기사\]|구독\s?신청|^\s*[\w.+-]+@[\w-]+\.[\w.]+\s*$|^\s*https?://\S+\s*$|"
    r"AI\s?학습\s?(및\s?)?활용\s?금지|이 기사를 추천합니다|좋아요|공유하기|^\s*AD\s*$|^\s*광고\s*$|당신의 제보가 뉴스가 됩니다|^\s*\[?\s*제보\s?(하기|는)?\b)",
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


_ARC_FIRST_PUBLISH = re.compile(r'"first_publish_date"\s*:\s*"([^"]+)"')


def page_published_time(html: str) -> str | None:
    """기사 페이지가 밝힌 발행 시각(ISO, KST). 피드 시각보다 우선한다. 타임존이 없으면 KST로 본다.

    Arc CMS(조선일보 등)는 article:published_time·datePublished에 '작성 시작 시각(created_date)'을 넣는다.
    선고 전에 미리 써 둔 기사는 이 값이 실제 공개보다 몇 시간 이르다. 그래서 first_publish_date가 있고
    그 값이 작성 시각 이후 48시간 안이면 그것을 쓴다(페이지의 다른 기사 값을 잘못 집지 않도록 범위를 둔다)."""
    from collect import parse_any_date

    def parse(raw: str):
        return parse_any_date(re.sub(r"\.\d+", "", raw.strip()))

    created = None
    for rx in _PUB_PATTERNS:
        m = rx.search(html)
        if m:
            created = parse(m.group(1))
            if created:
                break
    m = _ARC_FIRST_PUBLISH.search(html)
    if m:
        first = parse(m.group(1))
        if first and (created is None or created <= first <= created + timedelta(hours=48)):
            return iso(first)
    if created:
        return iso(created)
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
    try:
        r, why, final = robots_get(client, robots, url, POLICY_TOKENS)
    except Exception as e:  # noqa: BLE001
        return {"id": aid, "status": "network_error", "reason": f"{type(e).__name__}: {str(e)[:160]}"}
    if r is None:
        # robots.txt를 일시적으로 받지 못한 경우(5xx·429·네트워크)는 차단이 아니라 네트워크 오류로 알린다(재시도 대상).
        return {"id": aid, "status": "network_error" if is_transient_robots_note(why) else "robots_blocked", "reason": why}
    if r.status_code != 200:
        return {"id": aid, "status": "http_error", "reason": f"HTTP {r.status_code}"}
    import trafilatura

    html = r.text
    t_prec = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True, deduplicate=True) or ""
    t_rec = trafilatura.extract(html, include_comments=False, include_tables=False, favor_recall=True, deduplicate=True) or ""
    meta = trafilatura.extract_metadata(html)
    cands = [("trafilatura", t_prec), ("trafilatura_recall", t_rec)]
    amp = re.search(r'<link[^>]+rel=["\']amphtml["\'][^>]+href=["\']([^"\']+)', html) or re.search(r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']amphtml', html)
    if amp and len(t_prec) < 400:
        amp_url = amp.group(1)
        if robots.check(amp_url, POLICY_TOKENS)[0]:
            try:
                ra, _, _ = robots_get(client, robots, amp_url, POLICY_TOKENS)
                if ra is not None and ra.status_code == 200:
                    cands.append(("amp", trafilatura.extract(ra.text, include_comments=False, favor_precision=True) or ""))
            except Exception:  # noqa: BLE001
                pass
    extractor_name, text, suspect = choose(html, cands)
    text = strip_boilerplate(text)
    if len(text) < 200 and "본문 200자 미만" not in suspect:
        suspect.append("본문 200자 미만")
    rec = {
        "id": aid,
        "outlet_id": oid,
        "url": url,
        "final_url": final,
        "title": (meta.title if meta and meta.title else "") or (index_lookup(aid) or {}).get("title", ""),
        "page_title": (meta.title if meta and meta.title else ""),  # 페이지에서 읽은 제목 그대로(없으면 빈 문자열, 인덱스로 채우지 않는다)
        "published_meta": meta.date if meta else None,
        "published_page": page_published_time(html),
        "text": text,
        "html_sha256": hashlib.sha256(r.content).hexdigest(),
        "fetched_at": iso(now_kst()),
        "extractor": f"{extractor_name} (trafilatura {trafilatura.__version__})",
        "extract_version": EXTRACT_VERSION,
        "extract_libs": extract_libs(),
        "extraction_ok": len(text) >= 200,
        "extraction_suspect": suspect,
    }
    dump_json(cached_article_path(aid), rec)
    time.sleep(1.0)
    return {"id": aid, "status": "ok" if rec["extraction_ok"] else "too_short", "chars": len(text), "sentences": len(split_sentences(text)), "extractor": extractor_name, "suspect": suspect}


def cmd_get(args) -> int:
    import httpx

    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=False, timeout=25)
    robots = RobotsCache(client=httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=15))
    CACHE_ARTICLES.mkdir(parents=True, exist_ok=True)
    bad = 0
    for t in args.targets:
        res = fetch_one(t, robots, client, force=args.force)
        print(json.dumps(res, ensure_ascii=False))
        bad += res["status"] not in ("ok", "cached")
    return 1 if bad and bad == len(args.targets) else 0


BLIND_MAP = CACHE_ARTICLES.parent / "blind-map.json"


def outlet_name_patterns() -> re.Pattern:
    names = set()
    for o in load_outlet_config():
        for n in (o.get("name"), o.get("name_en")):
            if n and len(n) >= 2:
                names.add(re.escape(n))
    names |= {re.escape(x) for x in ("연합뉴스TV", "조선닷컴", "한경닷컴", "매경닷컴", "뉴시스", "뉴스1", "CBS", "노컷", "오마이", "디지털타임스", "헤럴드경제", "머니투데이", "이데일리", "아시아경제", "TV조선", "채널A", "MBC", "KBS", "YTN", "SBS", "JTBC", "MBN")}
    # 로마자만으로 된 이름(AP, BBC, NYT …)은 단어 경계를 둔다. 'APEC' 속 'AP'를 가리지 않게.
    alts = []
    for n in sorted(names, key=len, reverse=True):
        plain = n.replace("\\", "")
        alts.append(rf"(?<![A-Za-z]){n}(?![A-Za-z])" if re.fullmatch(r"[A-Za-z .&'-]+", plain) else n)
    return re.compile("|".join(alts))


def mask_text(text: str) -> str:
    """바이라인·통신사 표지·언론사명·기자 이메일을 가린다(줄 수·문장부호는 유지)."""
    pat = outlet_name_patterns()
    t = re.sub(r"\(([가-힣]{1,6})=[^)]{1,12}\)", r"(\1=[언론사])", text)
    t = re.sub(r"[가-힣]{2,4}\s?(?:기자|특파원|논설위원|선임기자|객원기자|인턴기자)(?=\s?[=,)]|\s|$)", "[기자]", t)
    t = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[이메일]", t)
    t = re.sub(r"◎\s?\S+", "◎[언론사]", t)
    t = re.sub(r"\(?0\d{1,2}\)?[-.\s]?\d{3,4}[-.\s]\d{4}", "[전화번호]", t)
    t = re.sub(r"[가-힣]{2,4}\s?/\s?(?=\[기자\]|기자)", "", t)
    t = pat.sub("[언론사]", t)
    # '홍길동/뉴스1 기자'처럼 이름 뒤에 언론사명이 오는 바이라인: 언론사명을 가린 뒤 남은 이름을 지운다
    t = re.sub(r"[가-힣]{2,4}\s?/\s?(?=\[언론사\]|\[기자\])", "[기자]/", t)
    t = re.sub(r"\[기자\]/\[기자\]", "[기자]", t)
    t = re.sub(r"\[언론사\]\s?(?!뉴스|통신|방송|신문|보도|기자)[가-힣]{2,4}(?=입니다|\s*$|\s?기자)", "[언론사] [기자]", t, flags=re.M)
    return re.sub(r"(?m)([가-힣]{2,4})입니다\.?\s*$", "[기자]입니다.", t) if "[언론사]" in t else t


def resolve_alias(token: str) -> tuple[str, bool]:
    m = load_json(BLIND_MAP, {})
    if token in m:
        return m[token], True
    return token, False


def cmd_blind(args) -> int:
    import secrets

    m = load_json(BLIND_MAP, {})
    rev = {v: k for k, v in m.items()}
    out = []
    for aid in args.ids:
        if not cached_article_path(aid).exists():
            print(f"캐시에 없음: {aid} — 먼저 fetch.py get")
            continue
        alias = rev.get(aid) or f"기사-{secrets.token_hex(3)}"
        m[alias] = aid
        out.append(alias)
    dump_json(BLIND_MAP, m)
    import random

    random.shuffle(out)
    print("블라인드 판독 별칭(순서는 무작위). 판정을 마친 뒤에 'fetch.py unblind'로 확인한다:")
    for a in out:
        c = load_cached_article(m[a])
        print(f"  {a}  문장 {len(split_sentences(c['text']))}개  제목: {mask_text(c['title'])}")
    return 0


def cmd_unblind(args) -> int:
    for alias, aid in sorted(load_json(BLIND_MAP, {}).items()):
        print(f"{alias} → {aid}")
    return 0


def cmd_show(args) -> int:
    aid, via_alias = resolve_alias(args.id)
    c = load_cached_article(aid)
    if not c:
        raise SystemExit(f"캐시에 없음: {args.id} — 먼저 fetch.py get {args.id}")
    sents = split_sentences(mask_text(c["text"]) if args.blind else c["text"])
    if args.blind:
        if not via_alias:
            print("※ 기사 ID를 직접 넣었다 — ID에 언론사가 드러나므로 블라인드가 아니다. 'fetch.py blind'로 별칭을 받아라.")
        print(f"[블라인드 판독] {args.id}  제목: {mask_text(c['title'])}")
        if c.get("extraction_suspect"):
            print(f"⚠ 본문 추출 의심: {c['extraction_suspect']} — 누락·헤드라인 판정을 하지 않는다(PLAYBOOK 3.2)")
    else:
        print(f"[{c['outlet_id']}] {c['title']}\n{c['url']}\n수집 {c['fetched_at']}  페이지 발행 시각 {c.get('published_page') or '(없음)'}  ← analysis의 published_at은 이 값을 쓴다(없으면 인덱스 값)")
    if not args.blind and c.get("extraction_suspect"):
        print(f"⚠ 본문 추출 의심: {c['extraction_suspect']} — 누락·헤드라인 판정을 하지 않는다(PLAYBOOK 3.2)")
    print(f"문장 {len(sents)}개 (sentence_labels 길이가 이 수와 같아야 한다)\n")
    for i, s in enumerate(sents):
        print(f"s{i:<3} {s}")
    return 0


def cmd_find(args) -> int:
    args.id, _ = resolve_alias(args.id)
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
    bl = sub.add_parser("blind")
    bl.add_argument("ids", nargs="+")
    sub.add_parser("unblind")
    im = sub.add_parser("import")
    im.add_argument("url")
    im.add_argument("--file", required=True)
    im.add_argument("--title")
    args = ap.parse_args()
    sys.exit({"get": cmd_get, "show": cmd_show, "find": cmd_find, "meta": cmd_meta, "import": cmd_import, "blind": cmd_blind, "unblind": cmd_unblind}[args.cmd](args))


if __name__ == "__main__":
    main()
