"""validate.py가 PLAYBOOK 6.1 규칙 위반을 실제로 잡아내는지: 정상 픽스처는 통과, 위반 하나씩 넣으면 실패."""
from __future__ import annotations

import copy
import json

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
    event["facts"][2]["first_known_evidence"] = ["yna-00000000a1@s3"]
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
    ev["validation"] = {"passed": True, "at": "2026-11-01T12:00:00+09:00", "validator_version": validate.VALIDATOR_VERSION, "content_sha256": validate.content_hash(ev), "errors": [], "warnings": []}
    assert check(ev, ci=True).passed
    old = copy.deepcopy(ev)
    old["validation"]["validator_version"] = "0.0.1"
    assert "검증기 버전" in errors_of(check(old, ci=True))
    forged = copy.deepcopy(ev)
    forged["articles"][0]["quote_check"]["sentence_count"] = 99  # 스탬프 뒤 quote_check 조작 → 해시 불일치
    assert "해시 불일치" in errors_of(check(forged, ci=True))
    ev["summary"]["ten_sec"] = "검증 뒤에 몰래 바꾼 요약입니다(해시가 달라져야 한다)."
    assert "해시 불일치" in errors_of(check(ev, ci=True))


def test_ci_detects_changed_quotes_without_cache(check, event):
    ev = copy.deepcopy(event)
    res = check(ev)
    for a in ev["articles"]:
        a["quote_check"] = res.quote_checks[a["id"]]
    ev["articles"][0]["quotes"][0]["text"] = "시는 버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    assert "인용 검증 기록" in errors_of(check(ev, ci=True))


def test_content_hash_ignores_derived_and_validation_but_covers_quote_check(event):
    h1 = validate.content_hash(event)
    e2 = copy.deepcopy(event)
    e2["derived"] = {"x": 1}
    e2["validation"] = {"passed": True}
    assert validate.content_hash(e2) == h1
    e2["articles"][0]["quote_check"] = {"verified_at": "x"}
    assert validate.content_hash(e2) != h1


# ── 비평가(M1–M3)가 찾은 우회 경로 회귀 테스트 ─────────────────────────────
def test_leak_fragments_joined_with_punctuation(check, event):
    text = "가상시가 다음 달부터 시내버스 기본요금을 1천500원에서 1천800원으로 300원 올린다. 가상시는 1일 물가대책위원회를 열어 이 같은 요금 인상안을 의결했다고 밝혔다. 시는 연료비와 인건비 상승으로 버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    frag = "·".join(text[i : i + 25] for i in range(0, len(text), 25))
    event["summary"]["deep"] += " " + frag
    assert "전문 유출" in errors_of(check(event))


def test_leak_from_non_analyzed_cached_article(check, event, tmp_cache):
    import json as _j

    other = "다른 언론사 기사 본문이다 이 문장은 분석하지 않은 관련 기사에서 가져온 아주 긴 원문 문장으로 유출 검사에 걸려야 한다고 본다."
    (tmp_cache / "articles" / "hani-00000000c3.json").write_text(_j.dumps({"id": "hani-00000000c3", "title": "x", "text": other}, ensure_ascii=False), encoding="utf-8")
    event["perspectives"][0]["steelman"] += " " + other
    assert "전문 유출" in errors_of(check(event))


def test_title_field_must_match_metadata(check, event):
    event["articles"][1]["title"] = "버스요금 20% 기습 인상… 본문 문장을 제목 칸에 몰래 싣는다"
    assert "제목이 수집 메타데이터의 제목과 다르다" in errors_of(check(event))


def test_news_article_is_not_primary_source(check, event):
    event["primary_sources"][0]["url"] = "https://www.chosun.com/national/2026/11/01/ABC/"
    assert "1차 자료가 아니다" in errors_of(check(event))


def test_quote_label_must_match_sentence_label(check, event):
    event["articles"][1]["quotes"][0]["label"] = "fact"  # 문장 기호는 C
    assert "sentence_labels[3]='C'" in errors_of(check(event))


def test_quote_requires_sentence_index(check, event):
    del event["articles"][0]["quotes"][0]["sentence_index"]
    assert "sentence_index가 없다" in errors_of(check(event))


def test_extraction_suspect_blocks_omission_and_headline(check, event, tmp_cache):
    import json as _j

    p = tmp_cache / "articles" / "chosun-00000000b2.json"
    rec = _j.loads(p.read_text(encoding="utf-8"))
    rec["extraction_suspect"] = ["리드 문장 누락"]
    p.write_text(_j.dumps(rec, ensure_ascii=False), encoding="utf-8")
    errs = errors_of(check(event))
    assert "누락 판정을 할 수 없다" in errs and "헤드라인 판정을 할 수 없다" in errs


def test_mirror_check_needs_counterpart(check, event):
    del event["articles"][1]["framing"][0]["mirror_check"]["counterpart"]
    assert "counterpart" in errors_of(check(event))


def test_reading_path_duplicates_and_one_side(check, event):
    event["ai_view"]["reading_path"][1]["article_id"] = "yna-00000000a1"
    errs = errors_of(check(event))
    assert "두 번 나온다" in errs and "서로 다른 언론사" in errs


def test_intent_speculation_certainty_rejected(check, event):
    event["ai_view"]["intent_speculation"] = [{"text": "의도적으로 날조했다. 다른 가능성은 없다.", "basis": ["chosun-00000000b2#h"], "alternative": "편집 관행일 수 있다는 설명도 있다."}]
    errs = errors_of(check(event))
    assert "단정 표현" in errs and "금지 표현" in errs  # '날조'는 추정 섹션에서도 금지


def test_number_trace_origin_must_be_primary(check, event):
    event["facts"][1]["number_trace"]["origin"] = "yna-00000000a1#q1"
    assert "origin은 직접 확인한 1차 자료" in errors_of(check(event))


def test_confirmed_single_article_two_claimed_sources(check, event):
    f = event["facts"][0]
    f["evidence"] = ["yna-00000000a1@s0"]
    f["independent_sources"] = 2
    assert "confirmed는" in errors_of(check(event))


def test_first_known_needs_evidence(check, event):
    event["facts"][2]["first_known_at"] = "2026-11-01T13:00:00+09:00"
    assert "first_known_evidence" in errors_of(check(event))


def test_resolution_required_when_resolved(check, event):
    event["review"]["findings"][0]["resolution"] = ""
    assert "resolution" in errors_of(check(event))


def test_subagent_review_must_match_raw(check, event, tmp_path, monkeypatch):
    import json as _j

    monkeypatch.setattr(validate, "DATA", tmp_path)
    (tmp_path / "reviews").mkdir()
    event["review"]["mode"] = "subagent"
    assert "원본 출력" in errors_of(check(event))
    raw = {"summary": "s", "findings": [{"severity": "major", "target": "F1", "issue": "독립 출처 계산이 틀렸다는 지적입니다.", "suggestion": "고쳐라"}]}
    (tmp_path / "reviews" / f"{event['id']}.json").write_text(_j.dumps(raw, ensure_ascii=False), encoding="utf-8")
    assert "그대로 옮겨지지 않았다" in errors_of(check(event))
    event["review"]["findings"].append({"severity": "major", "target": "F1", "issue": "독립 출처 계산이 틀렸다는 지적입니다.", "resolution": "독립 출처를 다시 세어 1로 고쳤다.", "resolved": True})
    assert "raw_sha256" in errors_of(check(event))
    event["review"]["raw_sha256"] = validate.sha256_text((tmp_path / "reviews" / f"{event['id']}.json").read_text(encoding="utf-8"))
    assert check(event).passed


def test_forbidden_in_labels_and_tags(check, event):
    event["tags"].append("조작보도")
    event["perspectives"][0]["label"] = "왜곡 언론 비판론"
    errs = errors_of(check(event))
    assert "tags" in errs and "perspectives/0/label" in errs


def test_safety_check_never_crashes():
    assert validate.safety_check({"id": 3, "articles": "x"}, None) == [] or True
    assert isinstance(validate.safety_check("not a dict", None), list)


# ── 비평가 2차 검증에서 남은 우회 경로 회귀 테스트 ─────────────────────────────
def test_attribution_disguise_rejected(check, event):
    for t in ["'날조'라는 평가가 맞다", "'왜곡'이라고 본다", "'조작'이라고 볼 수밖에 없다", "“여론몰이”라는 표현이 정확하다", "조 작했다", "흠집내기 보도다", "misleading"]:
        e = copy.deepcopy(event)
        e["ai_view"]["media_take"]["overall"] += " " + t
        assert "금지 표현" in errors_of(check(e)), t


def test_status_reason_is_checked(check, event):
    event["status_reason"] = "이 기사는 수치를 조작해 여론몰이를 했다"
    assert "status_reason" in errors_of(check(event))


def test_primary_source_domain_must_be_listed(check, event):
    event["primary_sources"][0]["url"] = "https://www.edaily.co.kr/news/read?newsId=1"
    assert "목록에 없다" in errors_of(check(event))


def test_leak_with_inserted_characters(check, event):
    src = "가상시가 다음 달부터 시내버스 기본요금을 1천500원에서 1천800원으로 300원 올린다. 가상시는 1일 물가대책위원회를 열어 이 같은 요금 인상안을 의결했다고 밝혔다. 시는 연료비와 인건비 상승으로 버스회사 적자가 연간 900억 원에 이른다고 설명했다."
    noisy = "".join(ch + ("ㆍ" if i % 15 == 14 else "") for i, ch in enumerate(src))  # 15자마다 한 글자 끼우기
    event["summary"]["deep"] += " " + noisy
    assert "전문 유출" in errors_of(check(event))


def test_extraction_check_allows_reviewed_suspect(check, event, tmp_cache):
    import json as _j

    p = tmp_cache / "articles" / "chosun-00000000b2.json"
    rec = _j.loads(p.read_text(encoding="utf-8"))
    rec["extraction_suspect"] = ["본문 중간 문장 2개가 추출에서 빠졌을 수 있음"]
    p.write_text(_j.dumps(rec, ensure_ascii=False), encoding="utf-8")
    assert "누락 판정을 할 수 없다" in errors_of(check(event))
    event["articles"][1]["extraction_check"] = "원문 페이지와 대조함: 빠졌다는 2문장은 상단 AI 요약 상자이고 본문은 빠짐없다."
    assert check(event).passed


def test_safety_scan_covers_reviews(tmp_path, monkeypatch):
    import json as _j

    monkeypatch.setattr(validate, "DATA", tmp_path)
    monkeypatch.setattr(validate, "ROOT", tmp_path)
    (tmp_path / "reviews").mkdir()
    (tmp_path / "reviews" / "x.json").write_text(_j.dumps({"summary": "이 신문은 의도적으로 조작했다", "findings": []}, ensure_ascii=False), encoding="utf-8")
    out = validate.safety_scan_data()
    assert any("reviews" in k for k in out)


def _wire_rewrite_setup(event):
    """F1을 1차 자료 없이 두 언론사 기사만으로 confirmed로 두고, 조선을 연합 받아쓰기로 표시한다."""
    f = event["facts"][0]
    f["evidence"] = ["yna-00000000a1@s0", "chosun-00000000b2@s1"]
    f["independent_sources"] = 2
    ch = event["articles"][1]
    ch["genre"] = "wire_rewrite"
    ch["wire_basis"] = "yna-00000000a1 — 문장 절반 이상이 같다"
    return f, ch


def test_wire_rewrite_not_independent_for_facts_the_wire_reported(check, event):
    _wire_rewrite_setup(event)
    assert "confirmed는" in errors_of(check(event))


def test_wire_rewrite_counts_for_facts_absent_from_wire(check, event):
    _wire_rewrite_setup(event)
    yna_cov = next(c for c in event["articles"][0]["coverage"] if c["fact_id"] == "F1")
    yna_cov.clear()
    yna_cov.update({"fact_id": "F1", "status": "omitted", "significance": "low", "alternative_explanations": ["통신 기사가 다루지 않은 내용"]})
    assert "confirmed는" not in errors_of(check(event))


def test_wire_rewrite_without_identifiable_basis_never_counts(check, event):
    _, ch = _wire_rewrite_setup(event)
    ch["wire_basis"] = "어느 통신 기사인지 모름"
    yna_cov = next(c for c in event["articles"][0]["coverage"] if c["fact_id"] == "F1")
    yna_cov.clear()
    yna_cov.update({"fact_id": "F1", "status": "omitted", "significance": "low", "alternative_explanations": ["통신 기사가 다루지 않은 내용"]})
    assert "confirmed는" in errors_of(check(event))


def test_wire_rewrite_requires_basis(check, event):
    _, ch = _wire_rewrite_setup(event)
    del ch["wire_basis"]
    assert "wire_basis" in errors_of(check(event))


def test_journalist_name_heuristic_skips_common_noun_uses():
    import validate
    for s in ["기사 핵심은 기자 해석이다.", "노컷뉴스의 '~로 보인다'는 기자 자신의 해석이다.", "이 문장들과 기자 해석에 기댄다.", "근거와 함께 기자 판단으로 썼다.", "현장 기자들이 전했다."]:
        assert validate.journalist_name_hit(s) is None, s
    for s in ["홍길동 기자는 이렇게 썼다.", "이 기사는 기자 홍길동.", "김지은 기자의 기사"]:
        assert validate.journalist_name_hit(s), s


# ── 실시간 재검증: 분석 뒤 원문이 바뀐 경우(D-017) ─────────────────────────
def _stamped_refs(check, event):
    res = check(event)
    assert res.passed, errors_of(res)
    return {aid: dict(qc) for aid, qc in res.quote_checks.items()}


def _rewrite_cached(tmp_cache, aid, fn, key="text"):
    p = tmp_cache / "articles" / f"{aid}.json"
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec[key] = fn(rec.get(key))
    p.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


def _live(tmp_cache, event, refs):
    titles = {a["id"]: a["title"] for a in event["related_articles"]}
    return validate.check_event(copy.deepcopy(event), tmp_cache / f"{event['id']}.json", ci=False, titles=titles, live_ref=refs)


YNA = "yna-00000000a1"
QUOTED = "시는 연료비와 인건비 상승으로 버스회사 적자가 연간 900억 원에 이른다고 설명했다."


def test_stamp_records_sentence_hashes_and_versions(check, event):
    qc = _stamped_refs(check, event)[YNA]
    assert len(qc["sentence_hashes"]) == qc["sentence_count"] == 5
    assert all(len(h) == 12 for h in qc["sentence_hashes"]) and qc["text_fetched_at"] == "2026-11-01T12:00:00+09:00"
    assert len(qc["page_title_sha256"]) == 64


def test_live_drift_inserted_sentences_pass_with_disclosure(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    # 속보 보강: 인용 문장 앞에 두 문장이 끼어들어 문장 번호가 밀린다
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace("시는 연료비와", "시의회는 2일 추가 논의했다. 노조도 입장을 냈다.\n시는 연료비와", 1))
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    d = res.drift[YNA]
    assert (d["analyzed_sentences"], d["rechecked_sentences"], d["added"], d["removed"]) == (5, 7, 2, 0)
    assert d["quoted_sentences_unchanged"] and not d["extractor_changed"]
    assert d["analyzed_text_fetched_at"] == "2026-11-01T12:00:00+09:00"
    assert "chosun-00000000b2" not in res.drift  # 바뀌지 않은 기사는 엄격하게 본다


def test_live_drift_quoted_sentence_edited_blocks(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace("버스회사 적자가 연간 900억 원에 이른다고", "적자가 늘었다고", 1))
    assert "인용한 문장이 분석 뒤 바뀌었거나 빠졌다" in errors_of(_live(tmp_cache, event, refs))


def test_live_drift_quote_surviving_only_in_correction_notice_blocks(check, event, tmp_cache):
    # 비평가 E3: 원래 문장은 지워지고, 인용 문구는 '바로잡습니다' 안내 안에만 남았다 → 문자열은 있어도 게시하면 안 된다
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace(QUOTED + "\n", "", 1) + f"\n[바로잡습니다] 앞서 '{QUOTED}'라는 문장은 사실이 아니어서 삭제했습니다.")
    res = _live(tmp_cache, event, refs)
    assert "인용한 문장이 분석 뒤 바뀌었거나 빠졌다" in errors_of(res)


def test_live_drift_rebuttal_appended_to_quoted_sentence_blocks(check, event, tmp_cache):
    # 비평가 E2b: 인용 문장 끝에 반박이 붙어 뜻이 달라졌다
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace("이른다고 설명했다.", "이른다고 설명했지만, 감사원은 이 수치가 부풀려졌다고 지적했다.", 1))
    assert "인용한 문장이 분석 뒤 바뀌었거나 빠졌다" in errors_of(_live(tmp_cache, event, refs))


def test_live_drift_different_document_blocks(check, event, tmp_cache):
    # 주소가 다른 문서로 바뀜: 인용 문장 하나만 같고 나머지가 다르다
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: "\n".join(["전혀 다른 기사의 첫 문장이다.", "두 번째 문장도 다르다.", "세 번째 문장도 다르다.", QUOTED, "다섯 번째 문장도 다르다."]))
    assert "절반도 남아 있지 않다" in errors_of(_live(tmp_cache, event, refs))


def test_live_newline_inside_sentence_handled_as_drift(check, event, tmp_cache):
    # 비평가 m1: 내용은 같고 문장 중간에 줄바꿈만 생김 → 전체 해시는 같아도 문장 분할이 달라진다
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace("물가대책위원회를 열어 이 같은", "물가대책위원회를 열어\n이 같은", 1))
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    assert res.drift[YNA]["added"] == 2 and res.drift[YNA]["removed"] == 1


def test_live_title_edit_disclosed_not_blocked(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: "가상시 버스요금 300원 인상…시민단체 반발(종합)", key="title")
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    assert res.drift[YNA]["title_changed"] and res.drift[YNA]["current_title"].endswith("(종합)")
    assert "added" not in res.drift[YNA]  # 본문은 그대로


def test_live_title_field_still_checked_without_index(check, event, tmp_cache):
    # 비평가 N4/N5: 인덱스에 없는 심층 분석 기사도 제목 필드를 무언가와 대조해야 한다(페이지 제목은 그대로인데 제목 필드만 다름 → 오류)
    refs = _stamped_refs(check, event)
    ev = copy.deepcopy(event)
    ev["articles"][0]["title"] = "제목 필드에 다른 문장을 넣었다"
    assert "제목이 수집 메타데이터·페이지 제목과 다르다" in errors_of(_live(tmp_cache, ev, refs))


def test_live_moved_quoted_sentence_passes(check, event, tmp_cache):
    # 비평가 N1: 바뀌지 않은 인용 문장이 다른 자리로 옮겨졌다(순서 정렬만으로는 못 잡는다)
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda t: t.replace(QUOTED + "\n", "", 1).rstrip("\n") + "\n" + QUOTED + "\n")
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    assert res.drift[YNA]["quoted_sentences_unchanged"]


def test_live_missing_page_title_does_not_claim_title_change(check, event, tmp_cache):
    # 비평가 5: 페이지에서 제목을 못 읽으면 fetch가 title을 인덱스 제목으로 채운다 → 제목 수정으로 잘못 알리면 안 된다
    refs = _stamped_refs(check, event)
    _rewrite_cached(tmp_cache, YNA, lambda _: "", key="page_title")
    _rewrite_cached(tmp_cache, YNA, lambda _: "가상시 버스 기본요금 300원 인상(RSS 제목)", key="title")
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    assert YNA not in res.drift


def test_live_extractor_change_flagged(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    refs[YNA]["extractor"] = "trafilatura (trafilatura 2.3.0)"
    _rewrite_cached(tmp_cache, YNA, lambda t: t + "\n많이 본 뉴스")
    _rewrite_cached(tmp_cache, YNA, lambda _: "trafilatura (trafilatura 2.4.0)", key="extractor")
    res = _live(tmp_cache, event, refs)
    assert res.passed, errors_of(res)
    assert res.drift[YNA]["extractor_changed"]


def test_live_stamp_without_sentence_hashes_rejected(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    refs[YNA].pop("sentence_hashes")
    assert "문장 해시" in errors_of(_live(tmp_cache, event, refs))


def test_live_unchanged_text_stays_strict(check, event, tmp_cache):
    refs = _stamped_refs(check, event)
    ev = copy.deepcopy(event)
    ev["articles"][0]["quotes"][0]["sentence_index"] = 3  # 원문은 그대로인데 위치가 틀림 → 드리프트로 넘기지 않는다
    res = _live(tmp_cache, ev, refs)
    assert "sentence_index 3의 문장에 이 인용이 없다" in errors_of(res)
    assert not res.drift


def test_listing_page_primary_source_rejected(check, event):
    event["primary_sources"][0]["url"] = "https://www.reb.or.kr/reb/na/ntt/selectNttList.do?mi=9565&bbsId=1154"
    assert "게시판 목록 페이지" in errors_of(check(event))
    listing = [
        "https://www.example.go.kr/board/list.do?page=2",
        "https://www.reb.or.kr/reb/na/ntt/selectNttList.do?mi=9565&bbsId=1154",
        "https://www.example.go.kr/board.es?mid=a10201000000&bid=0049&act=list",
        "https://www.example.go.kr/news/press?page=3",
        "https://www.example.go.kr/board/list.do?id=7&page=2",
    ]
    documents = [
        "https://www.reb.or.kr/reb/na/ntt/selectNttInfo.do?mi=9565&bbsId=1154&nttSn=1",
        "https://www.reb.or.kr/reb/na/ntt/selectNttInfo.do?mi=9565&bbsId=1154&nttSn=118395&currPage=1",
        "https://www.mfds.go.kr/brd/m_99/view.do?seq=12345&page=1",
        "https://www.korea.kr/briefing/pressReleaseView.do?newsId=156700000&pageIndex=1",
        "https://www.example.go.kr/board.es?mid=a10201000000&bid=0049&act=view&list_no=12345",
        "https://www.president.go.kr/briefings/dqX1mJE3",
        "https://www.example.go.kr/press/1",
    ]
    assert all(validate.is_listing_url(u) for u in listing), [u for u in listing if not validate.is_listing_url(u)]
    assert not any(validate.is_listing_url(u) for u in documents), [u for u in documents if validate.is_listing_url(u)]


def test_live_fetch_retries_only_transient_failures():
    calls = []

    def flaky():
        calls.append(1)
        return {"status": "network_error", "reason": "ConnectTimeout"} if len(calls) < 3 else {"status": "ok"}

    assert validate.with_retry(flaky, validate.transient, waits=(0, 0))["status"] == "ok" and len(calls) == 3
    calls.clear()

    def blocked():
        calls.append(1)
        return {"status": "robots_blocked", "reason": "robots.txt"}

    assert validate.with_retry(blocked, validate.transient, waits=(0, 0))["status"] == "robots_blocked" and len(calls) == 1
    assert validate.transient({"status": "http_error", "reason": "HTTP 503"})
    assert validate.transient({"status": "http_error", "reason": "HTTP 429"})
    assert not validate.transient({"status": "http_error", "reason": "HTTP 404"})


def test_robots_transient_failure_not_cached_for_long():
    import robots

    class R:
        def __init__(self, code, text=""):
            self.status_code, self.text = code, text

    class Client:
        def __init__(self):
            self.n = 0

        def get(self, url, timeout=None):
            self.n += 1
            return R(503) if self.n == 1 else R(200, "User-agent: *\nAllow: /\n")

    rc = robots.RobotsCache(client=Client(), transient_ttl=0)
    ok, note = rc.check("https://news.example.com/a/1")
    assert not ok and robots.is_transient_robots_note(note)
    assert rc.check("https://news.example.com/a/1")[0]  # 일시 오류는 기억하지 않아 다시 받는다


def test_safety_exit_code_2_when_unsafe(tmp_path, monkeypatch, event):
    ev = copy.deepcopy(event)
    ev["summary"]["ten_sec"] = "시는 적자를 조작했다."
    (tmp_path / f"{ev['id']}.json").write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(validate, "EVENTS_DIR", tmp_path)
    monkeypatch.setattr(validate, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["validate.py", "--safety", "--event", ev["id"]])
    try:
        validate.main()
        code = 0
    except SystemExit as e:
        code = e.code
    assert code == 2

    ev["summary"]["ten_sec"] = "시는 요금을 300원 올린다."
    (tmp_path / f"{ev['id']}.json").write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    try:
        validate.main()
        code = 0
    except SystemExit as e:
        code = e.code
    assert code == 0


def test_extractor_libs_compared_when_both_present():
    base = {"extractor": "trafilatura (trafilatura 2.4.0)", "extract_version": "1"}
    assert not validate.extractor_changed({**base, "extract_libs": {"lxml": "6.2.1"}}, {**base, "extract_libs": {"lxml": "6.2.1"}})
    assert validate.extractor_changed({**base, "extract_libs": {"lxml": "6.2.0"}}, {**base, "extract_libs": {"lxml": "6.2.1"}})
    assert not validate.extractor_changed(base, {**base, "extract_libs": {"lxml": "6.2.1"}})  # 옛 스탬프엔 묶음이 없다
