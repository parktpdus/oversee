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
    assert common.find_forbidden("시민단체는 시가 '조작'했다고 주장했다.")[0] == []
    assert common.find_forbidden("국민의힘은 '조작 제명'이라고 주장했다.")[0] == []


def test_forbidden_bypass_variants_caught():
    # 비평가가 찾은 우회(따옴표로 감싼 AI 자신의 단정, 띄어쓰기·보이지 않는 문자·전각, 영어·동의어)
    for t in ["'이 신문은 의도적으로 수치를 조작해 여론몰이를 했다'", "이 '날조'는 심하다", "거 짓 말", "조\u200b작", "ｆａｂｒｉｃａｔｅｄ", "propaganda였다", "기만적 보도", "사실을 은폐했다", "짜깁기 편집"]:
        assert common.find_forbidden(t)[0], t
    for t in ["강조 작업이다", "노동조합 작업장", "believe it", "earlier report"]:
        assert common.find_forbidden(t)[0] == [], t


def test_split_sentences_keeps_quotes_together():
    t = '“교육재정 사수하고 차별 해소 예산 쟁취하자! 투쟁!” 참가자들이 외쳤다. 그는 "위험한 폭탄 돌리기다. 당장 멈춰야 한다"고 말했다.'
    assert common.split_sentences(t) == ["“교육재정 사수하고 차별 해소 예산 쟁취하자! 투쟁!”", "참가자들이 외쳤다.", '그는 "위험한 폭탄 돌리기다. 당장 멈춰야 한다"고 말했다.']
    # 닫히지 않은 따옴표(원문 오류)는 무시하고 자른다
    assert len(common.split_sentences('그는 "오류다. 다음 문장이다. 또 있다.')) == 3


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
    health = {"khan": {"consecutive_collect_failures": 0, "windows": [["2026-10-30T00:00:00+09:00", "2026-11-03T00:00:00+09:00"]]}}
    d = aggregate.derive_event(event, outlets, cfg, health)
    assert d["blindspot"]["not_covered"] == ["khan"]  # bbc(국제)는 국내 사건에서 제외
    assert d["blindspot"]["collection_gap"] == ["hani"] or "hani" in [r["outlet_id"] for r in event["related_articles"]]
    # 수집 창이 사건 시기를 덮지 못하면 '보도 안 함'이 아니라 '수집 공백'
    d2 = aggregate.derive_event(event, outlets, cfg, {"khan": {"windows": [["2026-11-01T11:30:00+09:00", "2026-11-03T00:00:00+09:00"]]}})
    assert d2["blindspot"]["not_covered"] == [] and d2["blindspot"]["collection_gap"] == ["khan"]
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


def test_page_time_prefers_arc_first_publish_over_created():
    import fetch
    html = ('<meta property="article:published_time" content="2026-11-30T04:42:21.344Z"/>'
            '<script>Fusion.globalContent={"created_date":"2026-11-30T04:42:21.344Z","first_publish_date":"2026-11-30T06:24:54.147Z"}</script>')
    assert fetch.page_published_time(html) == "2026-11-30T15:24:54+09:00"


def test_page_time_ignores_far_first_publish_and_plain_pages():
    import fetch
    far = ('<meta property="article:published_time" content="2026-11-30T04:42:21Z"/>'
           '<script>{"first_publish_date":"2026-12-09T06:24:54Z"}</script>')
    assert fetch.page_published_time(far) == "2026-11-30T13:42:21+09:00"
    plain = '<meta property="article:published_time" content="2026-11-30T15:21:00+09:00"/>'
    assert fetch.page_published_time(plain) == "2026-11-30T15:21:00+09:00"


def test_mask_text_latin_names_need_word_boundaries():
    import fetch
    assert fetch.mask_text("트럼프 대통령은 APEC 정상회의에서") == "트럼프 대통령은 APEC 정상회의에서"
    assert "[언론사]" in fetch.mask_text("AP통신에 따르면")
    assert fetch.mask_text("BBC는 보도했다").startswith("[언론사]")


def test_mask_text_removes_name_before_outlet_byline():
    import fetch
    out = fetch.mask_text("김형규/뉴스1 기자")
    assert "김형규" not in out
    assert "김형규" not in fetch.mask_text("[김형규/기자] 보도")
    assert fetch.mask_text("KBS 뉴스") == "[언론사] 뉴스"


def test_issue_to_queue_parses_form_body_and_rejects_portals():
    import issue_to_queue as iq
    body = "분석을 요청할 기사 URL:\nhttps://www.hani.co.kr/arti/politics/1.html\n\n메모(선택):\n제목이 과장 같다\n\n---\n안내"
    url, note, why = iq.parse_issue("분석 요청: www.hani.co.kr", body)
    assert url == "https://www.hani.co.kr/arti/politics/1.html" and note == "제목이 과장 같다" and why == ""
    url, _, why = iq.parse_issue("분석 요청", "분석을 요청할 기사 URL:\nhttps://n.news.naver.com/article/001/1\n")
    assert url is None and "포털" in why
    assert iq.parse_issue("x", "URL 없음")[0] is None


def test_issue_to_queue_dedupes_and_ignores_shell_like_text():
    import issue_to_queue as iq
    q = {"requests": []}
    body = "분석을 요청할 기사 URL:\nhttps://www.khan.co.kr/a?utm_source=x $(rm -rf /)\n"
    q, res, _ = iq.enqueue(7, "분석 요청", body, q)
    assert res == "queued" and q["requests"][0]["url"].startswith("https://www.khan.co.kr/a") and "$(" not in q["requests"][0]["url"]
    q, res, _ = iq.enqueue(8, "분석 요청", "https://www.khan.co.kr/a", q)
    assert res == "duplicate"


def test_dump_json_if_changed_ignores_computed_at(tmp_path):
    from common import dump_json_if_changed

    p = tmp_path / "o.json"
    assert dump_json_if_changed(p, {"id": "x", "observed": {"computed_at": "2026-12-05T10:00:00+09:00", "n": 1}})
    before = p.read_text(encoding="utf-8")
    # 계산 시각만 다르면 쓰지 않는다(기존 시각 유지)
    assert not dump_json_if_changed(p, {"id": "x", "observed": {"computed_at": "2026-12-05T11:00:00+09:00", "n": 1}})
    assert p.read_text(encoding="utf-8") == before
    # 내용이 바뀌면 쓴다
    assert dump_json_if_changed(p, {"id": "x", "observed": {"computed_at": "2026-12-05T12:00:00+09:00", "n": 2}})
    assert '"n": 2' in p.read_text(encoding="utf-8")
