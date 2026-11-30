"""새 기사 메타데이터 수집.

  python scripts/collect.py [--hours 72] [--outlet ID ...] [--dry-run]

- config/outlets.yaml의 활성 언론사에서 RSS / 뉴스 사이트맵 / 일별 사이트맵을 읽는다.
- robots.txt가 OverseeBot을 허용하는 피드만 읽는다(scripts/robots.py).
- 공개 데이터(data/index/articles/YYYY-MM-DD.json)에는 메타데이터만 쓴다: id, 언론사, URL, 제목, 시각.
- RSS 요약문(description)은 공개하지 않고 .cache/meta/에만 둔다(군집 계산용).
- 이미 본 기사(data/state/seen-urls.json, 최근 72시간)는 건너뛴다.
- 언론사별 성공/실패는 data/state/source-health.json에 남긴다.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ARTICLE_INDEX_DIR,
    CACHE_META,
    KST,
    STATE_DIR,
    USER_AGENT,
    article_id,
    canonical_url,
    dump_json,
    eprint,
    iso,
    load_json,
    load_outlet_config,
    now_kst,
)
from robots import RobotsCache  # noqa: E402

SEEN_PATH = STATE_DIR / "seen-urls.json"
HEALTH_PATH = STATE_DIR / "source-health.json"
INDEX_COLS = ["id", "outlet_id", "published_at", "title", "url"]

# 비뉴스 항목(공개 인덱스에서 제외). 보수적으로 명백한 것만.
SKIP_TITLE = re.compile(
    r"^\s*[\[［(〈<【]?\s*(포토|사진|화보|인사|부고|부음|알림|게시판|오늘의\s?운세|운세|날씨\s?정보|표|그래픽|TV하이라이트|방송\s?편성|오늘의\s?띠별|단독\s?화보|영상)\s*[\]］)〉>】]",
)
SKIP_URL = re.compile(r"/(sports?|entertain(ment)?s?|star|photo|gallery|enter|game|fortune|horoscope|celeb|broadcast/drama)/|//star\.|//sports\.|//enter\.|//stoo\.|isplus", re.I)
# 일부 피드(프레시안)는 '&'가 빠진 엔티티를 낸다(예: 'quot;', '눈길rsquo;'). 긴 이름은 앞 글자와 무관하게,
# 짧은 이름(amp/lt/gt)은 영단어 일부(예: 'result;')와 헷갈리지 않게 앞이 영문자가 아닐 때만 복원한다.
_BROKEN_ENTITY = re.compile(
    r"(?<![&#])(quot|apos|hellip|middot|lsquo|rsquo|ldquo|rdquo|nbsp|ndash|mdash|bull|lsaquo|rsaquo);"
    r"|(?<![&#A-Za-z])(amp|lt|gt);"
)


def clean_title(title: str) -> str:
    t = _BROKEN_ENTITY.sub(lambda m: "&" + (m.group(1) or m.group(2)) + ";", title or "")
    t = html.unescape(html.unescape(t))
    t = re.sub(r"<!\[CDATA\[|\]\]>", "", t)  # 이스케이프된 CDATA(JTBC)도 풀린 뒤 제거
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", t).strip()


def clean_desc(desc: str) -> str:
    return clean_title(desc)[:600]


def parse_any_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = re.sub(r"<!\[CDATA\[|\]\]>", "", raw).strip()
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}", s):
            s2 = s.replace("Z", "+00:00")
            if len(s2) == 10:
                return datetime.fromisoformat(s2 + "T00:00:00").replace(tzinfo=KST)
            s2 = re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1T", s2)
            dt = datetime.fromisoformat(s2)
            return dt if dt.tzinfo else dt.replace(tzinfo=KST)
        s = re.sub(r"^([A-Za-z]{3}),(\S)", r"\1, \2", s)  # 'Sun,29 Nov' → 'Sun, 29 Nov'
        dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=KST)
    except Exception:  # noqa: BLE001
        return None


def fix_time(dt: datetime | None, mislabeled: bool, now: datetime) -> tuple[datetime | None, str | None]:
    """피드 시각 보정. 돌려주는 두 번째 값은 보정 표시(None이면 보정 없음).

    - mislabeled: 실측으로 'KST 값을 +00:00으로 표기'한다고 확인된 언론사(outlets.yaml kst_mislabeled_utc)만 KST로 다시 읽는다.
    - 그래도(또는 원래) 미래 시각이면 발행 시각으로 믿을 수 없다(예: 국민일보 다음 날 지면 기사).
      수집 시각으로 고정하고 표시한다. 심층 분석할 기사는 fetch.py가 기사 페이지의 발행 시각을 따로 읽는다.
    """
    if dt is None:
        return None, None
    mark = None
    if mislabeled and dt.utcoffset() == timedelta(0):
        dt = dt.replace(tzinfo=KST)
        mark = "kst_relabel"
    if dt > now + timedelta(minutes=30):
        return now, "future_clamped"
    return dt, mark


def parse_rss(content: bytes) -> list[dict]:
    import feedparser

    d = feedparser.parse(content)
    items = []
    for e in d.entries:
        link = e.get("link") or e.get("id")
        if not link or not str(link).startswith("http"):
            continue
        raw_date = e.get("published") or e.get("updated") or e.get("dc_date")
        dt = None
        t = e.get("published_parsed") or e.get("updated_parsed")
        if t:
            from datetime import timezone

            dt = datetime(*t[:6], tzinfo=timezone.utc)
        if dt is None:
            dt = parse_any_date(raw_date)
        items.append(
            {
                "url": link,
                "title": clean_title(e.get("title", "")),
                "desc": clean_desc(e.get("summary", "") or e.get("description", "")),
                "published": dt,
                "section": (e.get("tags") or [{}])[0].get("term") if e.get("tags") else None,
            }
        )
    return items


_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)


def _tag(block: str, name: str) -> str | None:
    m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", block, re.S)
    if not m:
        return None
    return re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip()


def parse_news_sitemap(content: bytes) -> list[dict]:
    text = content.decode("utf-8", errors="ignore")
    items = []
    for block in _URL_BLOCK.findall(text):
        loc = _tag(block, "loc")
        if not loc:
            continue
        title = _tag(block, "news:title") or _tag(block, "title") or ""
        date = _tag(block, "news:publication_date") or _tag(block, "publication_date") or _tag(block, "lastmod")
        items.append({"url": html.unescape(loc), "title": clean_title(title), "desc": "", "published": parse_any_date(date), "section": None})
    return items


def feed_urls(spec: dict, now: datetime) -> list[str]:
    if spec["type"] == "sitemap_daily":
        out = []
        for delta in (0, 1):
            d = now - timedelta(days=delta)
            out.append(spec["url"].format(yyyy=d.strftime("%Y"), yyyymmdd=d.strftime("%Y%m%d")))
        return out
    return [spec["url"]]


def merge_windows(wins: list[list[str]]) -> list[list[str]]:
    """겹치거나 맞닿은 수집 창을 합친다(ISO 문자열, 같은 타임존 표기라 사전순 비교가 시간순과 같다고 가정하지 않고 파싱)."""
    from common import parse_dt

    iv = sorted((parse_dt(a), parse_dt(b)) for a, b in wins)
    out: list[list] = []
    for a, b in iv:
        if out and a <= out[-1][1] + timedelta(minutes=5):
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[iso(a), iso(b)] for a, b in out]


def load_seen(now: datetime, hours: int) -> dict[str, int]:
    data = load_json(SEEN_PATH, {"window_hours": hours, "ids": {}})
    cutoff = int((now - timedelta(hours=hours)).timestamp() // 60)
    return {k: v for k, v in data.get("ids", {}).items() if v >= cutoff}


def load_day_index(day: str) -> dict:
    return load_json(ARTICLE_INDEX_DIR / f"{day}.json", {"date": day, "cols": INDEX_COLS, "rows": []})


def collect(outlet_filter: list[str] | None, hours: int, dry_run: bool, max_age_hours: int) -> dict:
    import httpx

    now = now_kst()
    seen = load_seen(now, hours)
    health = load_json(HEALTH_PATH, {"outlets": {}})
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=25)
    robots = RobotsCache(client=client)
    new_rows: dict[str, list[list]] = defaultdict(list)
    stats = Counter()
    report = {"by_outlet": {}, "errors": {}, "skipped_nonnews": 0, "time_fixed": 0}
    CACHE_META.mkdir(parents=True, exist_ok=True)

    for o in load_outlet_config():
        if not o.get("active") or (outlet_filter and o["id"] not in outlet_filter):
            continue
        oid = o["id"]
        h = health["outlets"].setdefault(oid, {})
        got, errs = 0, []
        exclude = [re.compile(p) for p in o.get("exclude_url_patterns", [])]
        feed_oldest: list[datetime] = []
        titles_today = {}
        # 시각이 있는 사이트맵을 먼저 읽는다(한겨레처럼 RSS에 시각이 없는 경우 사이트맵 시각을 쓰기 위해)
        specs = sorted(o.get("collection", []), key=lambda sp: 0 if sp["type"] != "rss" else 1)
        for spec in specs:
            for url in feed_urls(spec, now):
                ok, why = robots.check(url, tokens=("OverseeBot",))
                if not ok:
                    errs.append(f"{url}: {why}")
                    continue
                try:
                    r = client.get(url)
                    if r.status_code != 200:
                        errs.append(f"{url}: HTTP {r.status_code}")
                        continue
                    items = parse_rss(r.content) if spec["type"] == "rss" else parse_news_sitemap(r.content)
                except Exception as e:  # noqa: BLE001
                    errs.append(f"{url}: {type(e).__name__}: {str(e)[:120]}")
                    continue
                time.sleep(0.3)
                dated = [it["published"] for it in items if it["published"] and it["published"] <= now + timedelta(minutes=30)]
                if len(dated) >= 5:
                    feed_oldest.append(min(dated))
                for it in items:
                    if not it["title"] or any(p.search(it["url"]) for p in exclude):
                        continue
                    aid = article_id(oid, it["url"])
                    if aid in seen:
                        continue
                    pub, fixed = fix_time(it["published"], bool(o.get("kst_mislabeled_utc")), now)
                    report["time_fixed"] += int(bool(fixed))
                    if fixed == "future_clamped":
                        it["section"] = (it.get("section") or "") + "|time=future_clamped"
                    if pub is None:
                        pub = now  # 발행 시각이 없는 피드(예: 한겨레 RSS): 수집 시각으로 대체하고 표시
                        it["section"] = (it.get("section") or "") + "|time=collected"
                    if pub < now - timedelta(hours=max_age_hours):
                        seen[aid] = int(now.timestamp() // 60)
                        continue
                    seen[aid] = int(now.timestamp() // 60)
                    if SKIP_TITLE.search(it["title"]) or SKIP_URL.search(it["url"]):
                        report["skipped_nonnews"] += 1
                        continue
                    tkey = re.sub(r"\W+", "", it["title"])[:60]
                    if tkey in titles_today:  # 같은 언론사의 같은 제목(섹션 중복 게시)
                        report.setdefault("dup_titles", 0)
                        report["dup_titles"] += 1
                        continue
                    titles_today[tkey] = aid
                    day = pub.astimezone(KST).strftime("%Y-%m-%d")
                    new_rows[day].append([aid, oid, iso(pub), it["title"][:200], canonical_url(it["url"])])
                    dump_json(CACHE_META / f"{aid}.json", {"id": aid, "outlet_id": oid, "url": it["url"], "title": it["title"], "desc": it["desc"], "published_at": iso(pub), "section": it.get("section")})
                    got += 1
        stats[oid] = got
        report["by_outlet"][oid] = got
        # 수집 창: 이번 수집이 덮는 시간 범위 [피드의 가장 오래된 항목, 지금]. 이전 실행과 틈이 있으면 '수집 공백'.
        # 피드마다 '가장 오래된 항목'이 다르다. 모든 피드가 함께 덮는 구간만 인정하려고 가장 늦은 값을 쓴다(보수적).
        oldest_seen = max(feed_oldest) if feed_oldest else None
        if oldest_seen:
            wins = h.setdefault("windows", [])
            wins.append([iso(oldest_seen), iso(now)])
            cutoff = iso(now - timedelta(days=10))
            h["windows"] = merge_windows([w for w in wins if w[1] >= cutoff])
        if errs:
            report["errors"][oid] = errs
        h["last_collect_at"] = iso(now)
        h["last_collect_new"] = got
        h["last_collect_errors"] = errs[:5]
        if got or not errs:
            h["last_collect_ok_at"] = iso(now)
            h["consecutive_collect_failures"] = 0
        else:
            h["consecutive_collect_failures"] = h.get("consecutive_collect_failures", 0) + 1

    report["new_articles"] = sum(stats.values())
    if dry_run:
        return report
    for day, rows in new_rows.items():
        idx = load_day_index(day)
        have = {r[0] for r in idx["rows"]}
        idx["rows"].extend(r for r in rows if r[0] not in have)
        idx["rows"].sort(key=lambda r: (r[2], r[0]))
        idx["cols"] = INDEX_COLS
        dump_json(ARTICLE_INDEX_DIR / f"{day}.json", idx)
    dump_json(SEEN_PATH, {"window_hours": hours, "updated_at": iso(now), "ids": dict(sorted(seen.items()))})
    dump_json(HEALTH_PATH, health)
    dump_json(CACHE_META.parent / "last_collect.json", report)
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--outlet", action="append", help="이 언론사만(여러 번 지정 가능)")
    ap.add_argument("--hours", type=int, default=72, help="seen-urls 유지 창(시간)")
    ap.add_argument("--max-age-hours", type=int, default=72, help="이보다 오래된 항목은 인덱스에 넣지 않음")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    rep = collect(args.outlet, args.hours, args.dry_run, args.max_age_hours)
    print(f"신규 기사 {rep['new_articles']}건 (비뉴스 제외 {rep['skipped_nonnews']}건, 시각 보정 {rep['time_fixed']}건)")
    for oid, n in sorted(rep["by_outlet"].items(), key=lambda x: -x[1]):
        err = rep["errors"].get(oid)
        print(f"  {oid:12} {n:>4}" + (f"   ⚠ {len(err)}개 경로 실패: {err[0][:110]}" if err else ""))
    if rep["errors"]:
        eprint(f"경로 실패가 있는 언론사 {len(rep['errors'])}곳 — 실행 로그에 기록할 것")


if __name__ == "__main__":
    main()
