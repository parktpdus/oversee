"""수집·robots·문장 분할·집계 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta

import aggregate
import collect
import common
import gen_allowed_domains
import publish
import robots
from common import KST


# --- 문장 분할: 결정적이어야 sentence_labels가 의미를 가진다 -------------------------
def test_split_sentences_basic():
    t = '정부는 예산안을 의결했다. 김 장관은 "문제가 없다."라고 말했다. U.S. 당국은 말을 아꼈다.\n사진=연합뉴스'
    assert common.split_sentences(t) == ["정부는 예산안을 의결했다.", '김 장관은 "문제가 없다."라고 말했다.', "U.S. 당국은 말을 아꼈다.", "사진=연합뉴스"]


def test_split_sentences_deterministic():
    t = "가. 나! 다? 라…  마.\n\n바"
    assert common.split_sentences(t) == common.split_sentences(t)
    assert len(common.split_sentences(t)) == 6


def test_normalize_ws_only_whitespace():
    assert common.normalize_ws(" 가 나\n\t다 ") == "가 나 다"
    assert common.normalize_ws("가나") != common.normalize_ws("가 나")


def test_forbidden_quote_exemption():
    errs, _ = common.find_forbidden("검찰은 '주가조작' 혐의로 기소했다.")
    assert errs == []
    errs, _ = common.find_forbidden("이 기사는 사실을 조작했다.")
    assert errs == ["조작"]


def test_canonical_url_strips_tracking():
    a = common.canonical_url("http://www.Khan.co.kr/article/1/?utm_source=khan_rss&utm_medium=rss")
    b = common.canonical_url("https://www.khan.co.kr/article/1/")
    assert a == b
    assert common.article_id("khan", a) == common.article_id("khan", b)
    assert "idxno=5" in common.canonical_url("https://x.kr/news/articleView.html?idxno=5&utm_source=a")


# --- robots.txt: RFC 9309 가장 긴 규칙 우선 ------------------------------------------
ROBOTS = """
User-agent: *
Disallow: /
Allow: /sitemap/

User-agent: GPTBot
Disallow: /

User-agent: Claude-User
User-agent: Claude-Code
Disallow: /arti/
"""


def test_robots_longest_match():
    g = robots.parse_robots(ROBOTS)
    assert robots.is_allowed(g, "OverseeBot", "/sitemap/latest") is True  # 더 긴 Allow가 이긴다
    assert robots.is_allowed(g, "OverseeBot", "/news/1") is False
    assert robots.is_allowed(g, "Claude-User", "/arti/1.html") is False
    assert robots.is_allowed(g, "Claude-User", "/news/1") is True  # 자기 그룹이 있으면 * 그룹은 무시


def test_robots_empty_disallow_allows_all():
    g = robots.parse_robots("User-agent: *\nDisallow:\n")
    assert robots.is_allowed(g, "OverseeBot", "/anything") is True


def test_robots_wildcards():
    g = robots.parse_robots("User-agent: *\nDisallow: /*?*cp=\nDisallow: /print$\n")
    assert robots.is_allowed(g, "OverseeBot", "/view/1?cp=3") is False
    assert robots.is_allowed(g, "OverseeBot", "/print") is False
    assert robots.is_allowed(g, "OverseeBot", "/printer") is True


# --- 수집 파서 -------------------------------------------------------------------
def test_clean_title_broken_entities():
    assert collect.clean_title("조국 quot;국민들hellip;quot;") == '조국 "국민들…"'
    assert collect.clean_title("금연middot;절주") == "금연·절주"
    assert collect.clean_title("The result; AT&amp;T") == "The result; AT&T"
    assert collect.clean_title("&lt;![CDATA['100일의 거짓말' 송지효]]&gt;") == "'100일의 거짓말' 송지효"


def test_parse_any_date_variants():
    assert collect.parse_any_date("Sun,29 Nov 2026 19:31:25 +0900").hour == 19
    assert collect.parse_any_date("2026-11-29T20:56:00+09:00").minute == 56
    assert collect.parse_any_date("<![CDATA[2026-11-29T20:56:00+09:00]]>").day == 29
    assert collect.parse_any_date("2026-11-29").tzinfo is not None
    assert collect.parse_any_date("garbage") is None


def test_fix_time_kst_mislabeled():
    from datetime import timezone

    now = datetime(2026, 11, 29, 21, 0, tzinfo=KST)
    utc_label = datetime(2026, 11, 29, 20, 51, tzinfo=timezone.utc)  # 프레시안: 실제로는 KST 20:51
    fixed, mark = collect.fix_time(utc_label, True, now)
    assert mark == "kst_relabel" and fixed.utcoffset() == timedelta(hours=9) and fixed.hour == 20
    # 플래그 없는 언론사의 정상 UTC 시각은 그대로(국민일보 11:16 GMT = 20:16 KST)
    ok = datetime(2026, 11, 29, 11, 16, tzinfo=timezone.utc)
    assert collect.fix_time(ok, False, now) == (ok, None)
    # 미래 시각(다음 날 지면 기사)은 수집 시각으로 고정하고 표시
    future = datetime(2026, 11, 30, 11, 3, tzinfo=timezone.utc)
    fixed3, mark3 = collect.fix_time(future, False, now)
    assert fixed3 == now and mark3 == "future_clamped"


def test_page_published_time():
    import fetch

    html = '<meta property="article:published_time" content="2026-11-29T20:51:54+09:00">'
    assert fetch.page_published_time(html) == "2026-11-29T20:51:54+09:00"
    assert fetch.page_published_time('{"datePublished": "2026-11-29T20:21:24.5100000"}') == "2026-11-29T20:21:24+09:00"


def test_parse_news_sitemap_jtbc_style():
    xml = b"""<urlset><url><loc>https://news.jtbc.co.kr/article/NB1</loc><news:news><title>&lt;![CDATA[\xec\xa0\x9c\xeb\xaa\xa9]]&gt;</title><publication_date>2026-11-29T20:23:21+09:00</publication_date></news:news></url></urlset>"""
    items = collect.parse_news_sitemap(xml)
    assert items[0]["title"] == "제목" and items[0]["published"].hour == 20


def test_skip_nonnews_titles():
    assert collect.SKIP_TITLE.search("[포토] 가을 풍경")
    assert collect.SKIP_TITLE.search("[인사] 기획재정부")
    assert not collect.SKIP_TITLE.search("[단독] 검찰, 압수수색")


# --- 집계 -----------------------------------------------------------------------
def test_alignment_verdict():
    assert aggregate.alignment_verdict(1, -2) == "deviates"
    assert aggregate.alignment_verdict(-1, 2) == "deviates"
    assert aggregate.alignment_verdict(-1, -2) == "aligned"
    assert aggregate.alignment_verdict(0, 2) == "neutral"
    assert aggregate.alignment_verdict(1, 0) == "off_center"
    assert aggregate.alignment_verdict(1, None) == "no_reputation"


def test_period_contains():
    assert aggregate.period_contains("2025-06~", "2026-11-29T10:00:00+09:00")
    assert not aggregate.period_contains("2022-05~2025-04", "2026-11-29")
    assert aggregate.period_contains("2022-05~2025-04", "2024-01-01")


def test_derive_event_blindspot_and_matrix(event):
    outlets = {"chosun": {"reputation": {"axes": {"politics": {"value": 2}}, "government_relation": []}}, "yna": {"reputation": {"axes": {"politics": {"value": 0}}, "government_relation": []}}}
    cfg = {"yna": {"id": "yna", "active": True}, "chosun": {"id": "chosun", "active": True}, "hani": {"id": "hani", "active": True}, "khan": {"id": "khan", "active": True}, "bbc": {"id": "bbc", "active": True, "international_only": True}}
    d = aggregate.derive_event(event, outlets, cfg, {"khan": {"consecutive_collect_failures": 0}})
    assert d["blindspot"]["not_covered"] == ["khan"]  # bbc(국제)는 국내 사건에서 제외
    assert d["coverage_by_outlet"]["F3"]["chosun"]["status"] == "omitted"
    assert d["headlines"][0]["outlet_id"] == "yna"  # 성향 순 정렬(0 → 2 → 미상)
    assert d["articles"]["chosun-00000000b2"]["source_balance"]["anonymous_ratio"] == round(2 / 3, 3)


# --- 허용 목록·푸시 ---------------------------------------------------------------
def test_registrable_domain():
    assert gen_allowed_domains.registrable("news.kbs.co.kr") == "kbs.co.kr"
    assert gen_allowed_domains.registrable("www3.nhk.or.jp") == "nhk.or.jp"
    assert gen_allowed_domains.registrable("rss.donga.com") == "donga.com"


def test_allowlist_file_in_sync():
    expected = "\n".join(gen_allowed_domains.build()) + "\n"
    assert gen_allowed_domains.OUT.read_text(encoding="utf-8") == expected, "python scripts/gen_allowed_domains.py 실행 필요"


def test_merge_queue_prefers_progressed_status():
    ours = {"requests": [{"url": "https://a", "status": "done", "event_id": "e"}]}
    theirs = {"requests": [{"url": "https://a", "status": "queued"}, {"url": "https://b"}]}
    m = publish.merge_queue(ours, theirs)
    assert [r["url"] for r in m["requests"]] == ["https://a", "https://b"]
    assert m["requests"][0]["status"] == "done"
