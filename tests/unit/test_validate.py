"""validate.py가 PLAYBOOK 6.1 규칙 위반을 실제로 잡아내는지: 정상 픽스처는 통과, 위반 하나씩 넣으면 실패."""
from __future__ import annotations

import copy

import validate


def errors_of(res):
    return "\n".join(res.errors)


def test_fixture_passes(check, event):
    res = check(event)
    assert res.passed, errors_of(res)
    assert set(res.quote_checks) == {"yna-00000000a1", "chosun-00000000b2"}


def test_forbidden_word_outside_quotes_fails(check, event):
    event["articles"][1]["framing"][0]["explanation"] = "제목이 사실을 왜곡했다고 볼 수 있다."
    assert "금지 표현" in errors_of(check(event))


def test_forbidden_word_inside_quotes_allowed(check, event):
    event["facts"][2]["text"] = "가상교통연대는 시가 적자를 '조작'했다고 주장했다."
    assert check(event).passed


def test_intent_speculation_exempt_but_must_say_estimate(check, event):
    event["ai_view"]["intent_speculation"] = [{"text": "제목은 조회수를 노렸을 가능성이 있다고 추정된다.", "basis": ["chosun-00000000b2#h"], "alternative": "편집 관행상 강한 단어를 쓰는 경향일 수 있다."}]
    assert check(event).passed
    event["ai_view"]["intent_speculation"][0]["text"] = "제목은 조회수를 노린 것이다 확실하다."
    assert "추정임을" in errors_of(check(event))


def test_quote_must_match_original(check, event):
    event["articles"][0]["quotes"][0]["text"] = "시는 연료비 상승으로 버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    assert "원문과 일치하지 않는다" in errors_of(check(event))


def test_quote_whitespace_normalization_allowed(check, event):
    event["articles"][0]["quotes"][0]["text"] = "시는  연료비와 인건비 상승으로\n버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    assert check(event).passed


def test_sentence_labels_length(check, event):
    event["articles"][0]["sentence_labels"] = "FCCC"
    assert "sentence_labels 길이" in errors_of(check(event))


def test_framing_needs_quote_or_headline(check, event):
    event["articles"][1]["framing"][1]["evidence"] = ["chosun-00000000b2@s3"]
    assert "인용(#q) 또는 헤드라인(#h)" in errors_of(check(event))


def test_mirror_would_differ_blocks(check, event):
    event["articles"][1]["framing"][0]["mirror_check"]["answer"] = "would_differ"
    assert "이중 잣대" in errors_of(check(event))


def test_low_quality_needs_mirror(check, event):
    del event["articles"][1]["quality"]["mirror_check"]
    assert "2점 이하에는 mirror_check" in errors_of(check(event))


def test_strong_headline_needs_body_evidence_and_mirror(check, event):
    h = event["articles"][1]["headline"]
    h["evidence"] = ["chosun-00000000b2#h"]
    assert "본문 근거" in errors_of(check(event))
    h["evidence"] = ["chosun-00000000b2@s1"]
    del h["mirror_check"]
    assert "mirror_check가 필요" in errors_of(check(event))


def test_omission_needs_alternatives(check, event):
    del event["articles"][1]["coverage"][2]["alternative_explanations"]
    assert "alternative_explanations" in errors_of(check(event))


def test_coverage_matrix_complete(check, event):
    event["articles"][1]["coverage"].pop()
    assert "보도 여부가 없다" in errors_of(check(event))


def test_not_yet_requires_later_fact(check, event):
    event["articles"][1]["coverage"][2] = {"fact_id": "F3", "status": "not_yet"}
    assert "first_known_at" in errors_of(check(event))
    event["facts"][2]["first_known_at"] = "2026-11-01T10:30:00+09:00"  # 기사(11:00)보다 이르다
    assert "omitted 검토" in errors_of(check(event))
    event["facts"][2]["first_known_at"] = "2026-11-01T13:00:00+09:00"
    assert check(event).passed


def test_confirmed_needs_primary_or_two_independent(check, event):
    f = event["facts"][0]
    f["evidence"] = ["yna-00000000a1@s0", "chosun-00000000b2@s1"]
    f["independent_sources"] = 1
    assert "confirmed는" in errors_of(check(event))
    f["independent_sources"] = 2
    assert check(event).passed


def test_number_fact_needs_trace(check, event):
    del event["facts"][1]["number_trace"]
    assert "number_trace" in errors_of(check(event))


def test_disputed_needs_conflicts(check, event):
    event["facts"][2]["status"] = "disputed"
    assert "conflicts" in errors_of(check(event))


def test_dangling_reference(check, event):
    event["ai_view"]["reasoning"][0]["evidence"] = ["F9"]
    assert "존재하지 않는 참조 F9" in errors_of(check(event))
    event["ai_view"]["reasoning"][0]["evidence"] = ["yna-00000000a1@s99"]
    assert "존재하지 않는 참조" in errors_of(check(event))


def test_primary_excerpt_must_match(check, event):
    event["primary_sources"][0]["excerpts"][1]["text"] = "연간 운송적자는 약 1000억 원으로 추산된다."
    assert "1차 자료 원문과 일치하지 않는다" in errors_of(check(event))


def test_full_text_leak_detected(check, event):
    # 원문 두 문장을 통째로 사건 요약에 붙여 넣으면 전문 유출로 잡혀야 한다
    event["summary"]["deep"] += " 가상시가 다음 달부터 시내버스 기본요금을 1천500원에서 1천800원으로 300원 올린다. 가상시는 1일 물가대책위원회를 열어 이 같은 요금 인상안을 의결했다고 밝혔다."
    res = check(event)
    assert "전문 유출" in errors_of(res)
    assert res.leak


def test_unresolved_blocker_blocks(check, event):
    event["review"]["findings"].append({"severity": "blocker", "target": "F1", "issue": "독립 출처를 이중으로 셌다", "resolution": "", "resolved": False})
    assert "blocker" in errors_of(check(event))


def test_reading_path_must_be_analyzed(check, event):
    event["ai_view"]["reading_path"][1]["article_id"] = "hani-00000000c3"
    assert "reading_path" in errors_of(check(event))


def test_ci_requires_matching_stamp(check, event):
    ev = copy.deepcopy(event)
    res = check(ev)  # 캐시 있는 모드로 quote_check 생성
    for a in ev["articles"]:
        a["quote_check"] = res.quote_checks[a["id"]]
    ev["validation"] = {"passed": True, "at": "2026-11-01T12:00:00+09:00", "validator_version": "x", "content_sha256": validate.content_hash(ev), "errors": [], "warnings": []}
    assert check(ev, ci=True).passed
    ev["summary"]["ten_sec"] = "검증 뒤에 몰래 바꾼 요약입니다(해시가 달라져야 한다)."
    assert "해시 불일치" in errors_of(check(ev, ci=True))


def test_ci_detects_changed_quotes_without_cache(check, event):
    ev = copy.deepcopy(event)
    res = check(ev)
    for a in ev["articles"]:
        a["quote_check"] = res.quote_checks[a["id"]]
    ev["articles"][0]["quotes"][0]["text"] = "시는 버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    assert "인용 검증 기록" in errors_of(check(ev, ci=True))


def test_content_hash_ignores_derived_and_validation(event):
    h1 = validate.content_hash(event)
    e2 = copy.deepcopy(event)
    e2["derived"] = {"x": 1}
    e2["validation"] = {"passed": True}
    e2["articles"][0]["quote_check"] = {"verified_at": "x"}
    assert validate.content_hash(e2) == h1
