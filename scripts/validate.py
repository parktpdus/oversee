"""Oversee 검증기 — PLAYBOOK 6.1의 규칙을 강제한다.

  python scripts/validate.py                    전체 검증(캐시 원문 대조 포함), 결과만 출력
  python scripts/validate.py --event ID         한 사건만
  python scripts/validate.py --write            검증 스탬프·quote_check 기록, 실패 사건은 needs_review로
  python scripts/validate.py --ci --manifest site/src/generated/manifest.json
                                                CI 모드(캐시 없음): 스탬프 해시 대조 + 캐시 불필요 검사 → 게시 가능 목록
  python scripts/validate.py --leak-only --json 전문 유출 검사만(publish.py가 쓴다)

종료 코드: 0 성공(실패 사건이 있어도 목록에서 빠질 뿐) · 1 전역 실패(스키마 깨진 프로필, .cache 추적, 인덱스에 본문 필드 등)
--strict: 검증 대상 사건 중 하나라도 실패하면 1.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ARTICLE_INDEX_DIR,
    CACHE,
    DATA,
    EVENTS_DIR,
    ROOT,
    RUNS_DIR,
    VALIDATOR_VERSION,
    _QUOTED,
    dump_json,
    find_forbidden,
    iso,
    iter_event_files,
    iter_outlet_files,
    load_cached_article,
    load_json,
    normalize_ws,
    now_kst,
    parse_dt,
    schema_errors,
    sha256_text,
    split_sentences,
)

LEAK_WINDOW = 30  # 공백 제거 후 연속 일치 글자 수
LEAK_TOTAL_MAX = 300  # 기사당 인용 필드 밖 원문 일치 총량 상한
STRONG_HEADLINE = {"stronger", "weaker", "different", "quote_shield"}
REF_RE = re.compile(r"^(F\d+|P\d+(?:#e\d+)?|([a-z][a-z0-9]{1,20}-[0-9a-f]{10})(?:#q(\d)|@s(\d+)|#(h))?)$")
JOURNALIST_RE = re.compile(r"[가-힣]{2,4}\s?기자(?!단|회|협회|실|들)")
# 분석 본문에서 제외할 경로(원문 텍스트·메타데이터·추정 섹션)
EXCLUDE_TEXT_PATHS = [
    re.compile(r"^articles/\d+/quotes/\d+/text$"),
    re.compile(r"^(articles|related_articles)/\d+/(title|url)$"),
    re.compile(r"^primary_sources/\d+/(excerpts/\d+/text|url|title|publisher)$"),
    re.compile(r"^(derived|validation)(/|$)"),
    re.compile(r"^articles/\d+/quote_check(/|$)"),
    re.compile(r"(^|/)(id|status|kind|type|technique|verdict|axis|genre|topic|scope|track|severity|mode|stance|finding|materiality|significance|answer|text_source|reason_not_analyzed|outlet_id|article_id|fact_id|label|evidence/\d+|basis/\d+|article_ref|source_ref|origin|countries/\d+|tags/\d+|at|written_at|reviewed_at|created_at|updated_at|published_at|modified_at|accessed_at|first_known_at|start|end|run_id|sentence_labels|model)$"),
]
FORBIDDEN_EXEMPT = [re.compile(r"^ai_view/intent_speculation/")]


@dataclass
class Result:
    event_id: str
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    leak: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    quote_checks: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.errors


# ---------------------------------------------------------------------------
def content_hash(event: dict) -> str:
    e = copy.deepcopy(event)
    e.pop("validation", None)
    e.pop("derived", None)
    for a in e.get("articles", []):
        a.pop("quote_check", None)
    return sha256_text(json.dumps(e, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def quotes_hash(article: dict) -> str:
    q = [{"id": x["id"], "text": normalize_ws(x["text"])} for x in article.get("quotes", [])]
    return sha256_text(json.dumps(q, ensure_ascii=False, sort_keys=True))


def walk_strings(obj, path: str = ""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{path}/{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}/{i}")


def analysis_texts(event: dict):
    for p, s in walk_strings(event):
        if any(rx.search(p) for rx in EXCLUDE_TEXT_PATHS):
            continue
        yield p, s


def _nows(s: str) -> str:
    return re.sub(r"\s+", "", normalize_ws(s))


# ---------------------------------------------------------------------------
def check_leak(event: dict, texts_by_article: dict[str, str]) -> list[str]:
    """인용 필드 밖 분석 텍스트에 기사 원문이 30자 이상 연속으로 들어갔는지."""
    problems = []
    windows: dict[str, str] = {}
    for aid, text in texts_by_article.items():
        t = _nows(text)
        for i in range(0, max(0, len(t) - LEAK_WINDOW + 1)):
            windows.setdefault(t[i : i + LEAK_WINDOW], aid)
    if not windows:
        return problems
    total: dict[str, int] = {}
    for p, s in analysis_texts(event):
        t = _nows(s)
        i = 0
        while i <= len(t) - LEAK_WINDOW:
            w = t[i : i + LEAK_WINDOW]
            aid = windows.get(w)
            if aid:
                j = i + LEAK_WINDOW
                while j < len(t) and t[i : j + 1] in _nows(texts_by_article[aid]):
                    j += 1
                span = t[i:j]
                total[aid] = total.get(aid, 0) + len(span)
                problems.append(f"전문 유출 의심 [{p}]: {aid} 원문과 {len(span)}자 연속 일치 «{span[:40]}…» → 인용(quotes, 120자)이나 문장 위치(@s)로 바꾸고 본문은 요약해 써라")
                i = j
            else:
                i += 1
    for aid, n in total.items():
        if n > LEAK_TOTAL_MAX:
            problems.append(f"전문 유출: {aid} 원문 일치 총 {n}자(상한 {LEAK_TOTAL_MAX})")
    return problems


# ---------------------------------------------------------------------------
def check_event(event: dict, path: Path, *, ci: bool) -> Result:
    eid = event.get("id", path.stem)
    r = Result(eid, path)
    errs, warns = r.errors, r.warnings
    if eid != path.stem:
        errs.append(f"파일 이름({path.stem})과 id({eid})가 다르다")
    sch = schema_errors("event", event)
    if sch:
        errs.extend(sch[:40])
        if len(sch) > 40:
            errs.append(f"… 스키마 오류 {len(sch) - 40}개 더")
        return r  # 구조가 깨지면 이후 검사는 의미가 없다

    facts = {f["id"]: f for f in event["facts"]}
    psrc = {p["id"]: p for p in event["primary_sources"]}
    excerpts = {f"{p['id']}#{e['id']}" for p in event["primary_sources"] for e in p.get("excerpts", [])}
    persp = {v["id"] for v in event["perspectives"]}
    arts = {a["id"]: a for a in event["articles"]}
    rel = {a["id"]: a for a in event["related_articles"]}
    quotes = {a["id"]: {q["id"] for q in a["quotes"]} for a in event["articles"]}

    # 중복 ID
    for name, ids in (("사실", [f["id"] for f in event["facts"]]), ("1차 자료", [p["id"] for p in event["primary_sources"]]), ("관점", [v["id"] for v in event["perspectives"]]), ("기사", [a["id"] for a in event["articles"]] + [a["id"] for a in event["related_articles"]])):
        dup = {x for x in ids if ids.count(x) > 1}
        if dup:
            errs.append(f"{name} ID 중복: {sorted(dup)}")

    # 캐시 원문과 문장 수
    sentence_count: dict[str, int | None] = {}
    texts_by_article: dict[str, str] = {}
    for aid, a in arts.items():
        c = None if ci else load_cached_article(aid)
        qh = quotes_hash(a)
        if c:
            texts_by_article[aid] = c["text"]
            norm_text = normalize_ws(c["text"])
            sents = split_sentences(c["text"])
            sentence_count[aid] = len(sents)
            if c.get("provenance") == "user_supplied" and a.get("text_source") != "user_supplied":
                errs.append(f"{aid}: 사람이 제공한 본문인데 text_source가 user_supplied가 아니다")
            for q in a["quotes"]:
                nq = normalize_ws(q["text"])
                if nq not in norm_text:
                    errs.append(f"{aid}#{q['id']}: 인용이 원문과 일치하지 않는다(공백 외 차이) «{q['text'][:40]}»")
                elif q.get("sentence_index") is not None:
                    si = q["sentence_index"]
                    if si >= len(sents) or nq not in normalize_ws(sents[si]):
                        errs.append(f"{aid}#{q['id']}: sentence_index {si}의 문장에 이 인용이 없다")
            if len(a["sentence_labels"]) != len(sents):
                errs.append(f"{aid}: sentence_labels 길이 {len(a['sentence_labels'])} ≠ 원문 문장 수 {len(sents)} (fetch.py show {aid})")
            r.quote_checks[aid] = {"verified_at": iso(now_kst()), "text_sha256": sha256_text(norm_text), "quotes_sha256": qh, "sentence_count": len(sents)}
        else:
            qc = a.get("quote_check")
            if qc and qc.get("quotes_sha256") == qh:
                sentence_count[aid] = qc["sentence_count"]
                if len(a["sentence_labels"]) != qc["sentence_count"]:
                    errs.append(f"{aid}: sentence_labels 길이 {len(a['sentence_labels'])} ≠ 검증 당시 문장 수 {qc['sentence_count']}")
            elif ci:
                if a.get("quotes"):
                    errs.append(f"{aid}: 인용 검증 기록(quote_check)이 없거나 인용이 그 뒤 바뀌었다")
                sentence_count[aid] = None
            else:
                errs.append(f"{aid}: 원문 캐시가 없어 인용을 검증할 수 없다 → python scripts/fetch.py get {aid}")
                sentence_count[aid] = None
        if len(a["quotes"]) > 5:
            errs.append(f"{aid}: 인용 {len(a['quotes'])}개(최대 5)")

    # 1차 자료 발췌 대조
    if not ci:
        from source import load_source

        for p in event["primary_sources"]:
            if p["status"] != "retrieved" or not p.get("excerpts"):
                continue
            src = load_source(p["url"]) if p.get("url") else None
            if not src:
                prev = (event.get("validation") or {}).get("stats", {}).get("primary_verified", [])
                if p["id"] not in prev:
                    errs.append(f"{p['id']}: 1차 자료 캐시가 없어 발췌를 검증할 수 없다 → python scripts/source.py get {p.get('url')}")
                continue
            norm_src = normalize_ws(src["text"])
            for e in p["excerpts"]:
                if normalize_ws(e["text"]) not in norm_src:
                    errs.append(f"{p['id']}#{e['id']}: 발췌가 1차 자료 원문과 일치하지 않는다 «{e['text'][:40]}»")
            r.stats.setdefault("primary_verified", []).append(p["id"])

    # 참조 해석
    def check_ref(ref: str, where: str, *, need_article: str | None = None) -> bool:
        m = REF_RE.match(ref)
        if not m:
            errs.append(f"{where}: 참조 형식 오류 {ref}")
            return False
        if ref.startswith("F"):
            ok = ref in facts
        elif ref.startswith("P"):
            ok = (ref in excerpts) if "#" in ref else (ref in psrc)
        else:
            aid, qn, sn, hd = m.group(2), m.group(3), m.group(4), m.group(5)
            if hd is not None:
                ok = aid in arts
            elif qn is not None:
                ok = aid in quotes and f"q{qn}" in quotes[aid]
            elif sn is not None:
                cnt = sentence_count.get(aid)
                ok = aid in arts and (cnt is None or int(sn) < cnt)
            else:
                ok = aid in arts or aid in rel
            if ok and need_article and aid != need_article:
                pass
        if not ok:
            errs.append(f"{where}: 존재하지 않는 참조 {ref}")
        return ok

    def refs_in(article_id: str, evidence: list[str], kinds: str = "q@") -> bool:
        """kinds: q=인용(#q), @=문장 위치(@s), h=헤드라인(#h)"""
        for ref in evidence:
            m = REF_RE.match(ref)
            if m and m.group(2) == article_id and ((m.group(3) is not None and "q" in kinds) or (m.group(4) is not None and "@" in kinds) or (m.group(5) is not None and "h" in kinds)):
                return True
        return False

    for p, s in walk_strings(event):
        if re.search(r"(^|/)(evidence|basis)/\d+$", p) or p.endswith("/origin") or p.endswith("article_ref") or p.endswith("source_ref"):
            if any(rx.search(p) for rx in (re.compile(r"^(derived|validation)/"),)):
                continue
            check_ref(s, p)

    # 사실
    for f in event["facts"]:
        w = f"facts {f['id']}"
        if f["status"] == "disputed" and not f.get("conflicts"):
            errs.append(f"{w}: disputed인데 conflicts가 없다(무엇과 무엇이 충돌하는지)")
        if f["kind"] == "number" and not f.get("number_trace"):
            errs.append(f"{w}: 숫자 사실인데 number_trace가 없다(원 출처 추적, PLAYBOOK 3.3)")
        if f.get("number_trace", {}).get("traced") and not f["number_trace"].get("origin"):
            errs.append(f"{w}: traced=true인데 origin이 없다")
        if f["status"] == "confirmed":
            prim = any(r_.startswith("P") and psrc.get(r_.split("#")[0], {}).get("status") == "retrieved" for r_ in f["evidence"])
            if not prim and (f.get("independent_sources") or 0) < 2:
                errs.append(f"{w}: confirmed는 직접 확인한 1차 자료(P#) 근거 또는 독립 출처 2곳 이상이 필요하다")

    # 1차 자료
    for p in event["primary_sources"]:
        if p["status"] in ("not_found", "inaccessible") and not p.get("search_note"):
            errs.append(f"{p['id']}: {p['status']}이면 search_note(어디를 어떻게 찾았는지)가 필요하다")
        if p["status"] == "retrieved" and not p.get("url"):
            errs.append(f"{p['id']}: retrieved인데 url이 없다")
        for c in p.get("comparisons", []):
            check_ref(c["article_ref"], f"{p['id']} comparison")

    # 기사 단위
    outlets_analyzed = set()
    for a in event["articles"]:
        aid = a["id"]
        outlets_analyzed.add(a["outlet_id"])
        if not aid.startswith(a["outlet_id"] + "-"):
            errs.append(f"{aid}: 기사 ID와 outlet_id가 맞지 않는다")
        # 헤드라인
        h = a["headline"]
        if h["verdict"] in STRONG_HEADLINE:
            if not refs_in(aid, h["evidence"], "q@"):
                errs.append(f"{aid} headline: {h['verdict']} 판정에는 같은 기사 본문 근거(#q 또는 @s)가 필요하다")
            if not h.get("mirror_check"):
                errs.append(f"{aid} headline: {h['verdict']} 판정에는 mirror_check가 필요하다(PLAYBOOK 6.2)")
        if h.get("mirror_check", {}).get("answer") == "would_differ":
            errs.append(f"{aid} headline: mirror_check가 would_differ — 이중 잣대. 판정을 고쳐라")
        # 프레이밍
        if len(a["framing"]) > 6:
            warns.append(f"{aid}: 프레이밍 태그 {len(a['framing'])}개 — 남발 아닌지 다시 보라(PLAYBOOK 3.11)")
        for i, t in enumerate(a["framing"]):
            if not refs_in(aid, t["evidence"], "qh"):
                errs.append(f"{aid} framing[{i}] {t['technique']}: 같은 기사의 인용(#q) 또는 헤드라인(#h)이 1개 이상 필요하다")
            if t["mirror_check"]["answer"] == "would_differ":
                errs.append(f"{aid} framing[{i}] {t['technique']}: mirror_check가 would_differ — 이중 잣대. 태그를 고치거나 반대쪽에도 같은 기준을 적용하라")
        # 품질
        q = a["quality"]
        low = [k for k in ("factual_accuracy", "context", "source_balance", "headline_honesty") if q[k]["score"] <= 2]
        if low and not q.get("mirror_check"):
            errs.append(f"{aid} quality: {low} 2점 이하에는 mirror_check가 필요하다")
        if q.get("mirror_check", {}).get("answer") == "would_differ":
            errs.append(f"{aid} quality: mirror_check가 would_differ — 점수를 고쳐라")
        # 출처
        for s in a["sources_cited"]:
            if s["stance"].startswith("V") and s["stance"] not in persp:
                errs.append(f"{aid} sources_cited '{s['label']}': 없는 관점 {s['stance']}")
        # 보도 매트릭스
        cov = {c["fact_id"]: c for c in a["coverage"]}
        missing = [fid for fid in facts if fid not in cov]
        if missing:
            errs.append(f"{aid} coverage: 사실 {missing}에 대한 보도 여부가 없다(모든 기사×모든 사실)")
        for c in a["coverage"]:
            w = f"{aid} coverage {c['fact_id']}"
            if c["fact_id"] not in facts:
                errs.append(f"{w}: 없는 사실")
                continue
            st = c["status"]
            if st in ("reported", "different") and not refs_in(aid, c.get("evidence", [])):
                errs.append(f"{w}: {st}에는 같은 기사 근거(#q 또는 @s)가 필요하다")
            if st == "different" and not c.get("note"):
                errs.append(f"{w}: different면 note(무엇이 어떻게 다른지)가 필요하다")
            if st == "omitted":
                if not c.get("significance"):
                    errs.append(f"{w}: omitted면 significance가 필요하다")
                if not c.get("alternative_explanations"):
                    errs.append(f"{w}: omitted면 alternative_explanations(다른 가능한 설명)가 필요하다(PLAYBOOK 3.13)")
            if st == "not_yet":
                fk = facts[c["fact_id"]].get("first_known_at")
                if not fk:
                    errs.append(f"{w}: not_yet이면 사실에 first_known_at이 있어야 한다")
                elif parse_dt(fk) <= parse_dt(a["published_at"]):
                    errs.append(f"{w}: not_yet인데 사실 공개({fk})가 기사 발행({a['published_at']})보다 이르다 → omitted 검토")
        for ls in a["lean_signals"]:
            if not ls["evidence"]:
                errs.append(f"{aid} lean_signals {ls['axis']}: 근거 없음")
        axes = [ls["axis"] for ls in a["lean_signals"]]
        if len(axes) != len(set(axes)):
            errs.append(f"{aid} lean_signals: 같은 축이 두 번 이상")
    if len(outlets_analyzed | {x["outlet_id"] for x in event["related_articles"]}) < 2:
        warns.append("언론사가 1곳뿐이다 — 비교 대상이 없다는 사실을 coverage_scope_note와 AI 견해에 밝혀라")

    # 관점
    if event["controversy"]["score"] >= 0.3 and len(event["perspectives"]) < 2:
        errs.append("논쟁도 0.3 이상인데 관점이 1개뿐이다(스틸맨은 주요 입장마다)")
    oq = [bool(v.get("open_questions")) for v in event["perspectives"]]
    if any(oq) and not all(oq):
        warns.append("open_questions가 일부 관점에만 있다 — 모든 입장에 같은 수준으로(PLAYBOOK 3.7)")
    lens = [len(v["steelman"]) for v in event["perspectives"]]
    if len(lens) >= 2 and min(lens) < 0.5 * max(lens):
        warns.append(f"스틸맨 분량 차이가 크다 {lens} — 대칭 점검(PLAYBOOK 3.7)")

    # AI 견해
    av = event["ai_view"]
    for rp in av["reading_path"]:
        if rp["article_id"] not in arts:
            errs.append(f"ai_view.reading_path: 심층 분석한 기사가 아니다 {rp['article_id']}")
    orders = sorted(rp["order"] for rp in av["reading_path"])
    if orders != list(range(1, len(orders) + 1)):
        errs.append(f"ai_view.reading_path: order가 1부터 연속이어야 한다 {orders}")
    for key in ("most_faithful", "most_distorted"):
        for j in av["media_take"][key]:
            if j["article_id"] not in arts:
                errs.append(f"ai_view.media_take.{key}: 심층 분석한 기사가 아니다 {j['article_id']}")
    n_sent = len(re.findall(r"[.!?。]", av["summary"]))
    if n_sent < 2 or n_sent > 7:
        warns.append(f"ai_view.summary 문장 수 {n_sent}(3~5문장 권장)")

    # 비평가 검토
    rv = event["review"]
    unresolved = [f_ for f_ in rv["findings"] if f_["severity"] == "blocker" and not f_["resolved"]]
    if unresolved:
        errs.append(f"비평가 blocker {len(unresolved)}건 미해결: " + "; ".join(f_["issue"][:80] for f_ in unresolved))
    if rv["mode"] == "self":
        warns.append("비평가 검토가 자기 검토(self) 모드다 — 사이트에 표시된다")

    # 표현 규칙
    for p, s in analysis_texts(event):
        if any(rx.search(p) for rx in FORBIDDEN_EXEMPT):
            continue
        bad, warn = find_forbidden(s)
        if bad:
            errs.append(f"금지 표현 [{p}]: {bad} → 관찰 가능한 표현으로(PLAYBOOK 3.16). 누군가의 말이면 따옴표로 묶고 주체를 밝혀라")
        if warn:
            warns.append(f"강한 평가 표현 [{p}]: {warn}")
        if JOURNALIST_RE.search(_QUOTED.sub(" ", s)):
            warns.append(f"기자 이름으로 보이는 표현 [{p}]: «{JOURNALIST_RE.search(s).group(0) if JOURNALIST_RE.search(s) else ''}» — 기자 개인을 분석 본문에 쓰지 않는다")
    for p, s in walk_strings(event.get("ai_view", {}).get("intent_speculation", []), "ai_view/intent_speculation"):
        if p.endswith("/text") and not re.search(r"추정|가능성|보인다|짐작|아닐까|일 수 있", s):
            errs.append(f"[{p}] 의도 추정은 추정임을 문장에서 밝혀야 한다(예: '~로 추정된다')")

    # 전문 유출
    if texts_by_article:
        r.leak = check_leak(event, texts_by_article)
        errs.extend(r.leak)

    # 스탬프(CI): 내용 해시
    if ci:
        v = event.get("validation")
        if event["status"] == "published":
            if not v:
                errs.append("검증 스탬프가 없다(validate.py --write를 거치지 않음)")
            else:
                if not v.get("passed"):
                    errs.append("검증 스탬프가 실패 상태다")
                if v.get("content_sha256") != content_hash(event):
                    errs.append("검증 뒤에 내용이 바뀌었다(해시 불일치) — 다시 검증해야 게시된다")
    r.stats.update({"facts": len(facts), "articles": len(arts), "related": len(rel), "primary_sources": len(psrc), "quotes": sum(len(a["quotes"]) for a in event["articles"])})
    return r


# ---------------------------------------------------------------------------
def global_checks() -> tuple[list[str], list[str]]:
    errs, warns = [], []
    try:
        tracked = subprocess.run(["git", "ls-files", ".cache"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        if tracked:
            errs.append(f".cache/가 git에 추적되고 있다(기사 전문 커밋 금지): {tracked[:200]}")
    except FileNotFoundError:
        pass
    for p in iter_outlet_files():
        o = load_json(p)
        for e in schema_errors("outlet", o)[:20]:
            errs.append(f"{p.name}: {e}")
        refs = {r["id"] for r in o.get("references", [])}

        def chk(ids, where):
            for i in ids or []:
                if i not in refs:
                    errs.append(f"{p.name} {where}: 없는 참고문헌 {i}")

        rep = o.get("reputation", {})
        for ax, a in (rep.get("axes") or {}).items():
            if a.get("value") is not None and not a.get("evidence"):
                errs.append(f"{p.name} reputation.{ax}: 값이 있으면 근거(R#)가 필요하다")
            chk(a.get("evidence"), f"reputation.{ax}")
        for g in rep.get("government_relation", []):
            if g["assessment"].get("value") is not None and not g["assessment"].get("evidence"):
                errs.append(f"{p.name} government_relation {g['period']}: 값이 있으면 근거가 필요하다")
            chk(g["assessment"].get("evidence"), f"government_relation {g['period']}")
        chk(o.get("ownership", {}).get("evidence"), "ownership")
        for it in o.get("interests", []):
            chk(it.get("evidence"), "interests")
        for it in rep.get("issue_differences", []) + rep.get("history", []):
            chk(it.get("evidence"), "issue/history")
        if o.get("id") != p.stem:
            errs.append(f"{p.name}: 파일 이름과 id가 다르다")
    for name, schema in (("queue.json", "queue"), ("corrections.json", "corrections")):
        f = DATA / name
        if f.exists():
            for e in schema_errors(schema, load_json(f))[:10]:
                errs.append(f"{name}: {e}")
    for f in sorted(RUNS_DIR.glob("*.json"))[-20:]:
        for e in schema_errors("run-log", load_json(f))[:5]:
            errs.append(f"runs/{f.name}: {e}")
    for f in sorted(ARTICLE_INDEX_DIR.glob("*.json")):
        idx = load_json(f)
        if idx.get("cols") != ["id", "outlet_id", "published_at", "title", "url"]:
            errs.append(f"index/{f.name}: 허용되지 않은 열 {idx.get('cols')} (메타데이터만 공개)")
        for row in idx.get("rows", [])[:5000]:
            if len(row) != 5 or len(row[3]) > 200:
                errs.append(f"index/{f.name}: 형식 위반 행 {row[0] if row else ''}")
                break
    return errs, warns


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--leak-only", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    files = [EVENTS_DIR / f"{args.event}.json"] if args.event else list(iter_event_files())
    if args.event and not files[0].exists():
        raise SystemExit(f"없음: {files[0]}")

    if args.leak_only:
        leak_files = []
        for p in files:
            ev = load_json(p)
            texts = {a["id"]: c["text"] for a in ev.get("articles", []) if (c := load_cached_article(a["id"]))}
            if texts and check_leak(ev, texts):
                leak_files.append(str(p.relative_to(ROOT)))
        print(json.dumps({"leak_files": leak_files}, ensure_ascii=False))
        return

    g_errs, g_warns = ([], []) if args.event else global_checks()
    results: list[Result] = []
    for p in files:
        ev = load_json(p)
        res = check_event(ev, p, ci=args.ci)
        results.append(res)
        if args.write and not args.ci:
            for a in ev.get("articles", []):
                if a["id"] in res.quote_checks and res.passed:
                    a["quote_check"] = res.quote_checks[a["id"]]
            if not res.passed and ev.get("status") in ("published", "draft"):
                if ev.get("status") == "published":
                    ev["status"] = "needs_review"
                    ev["status_reason"] = ("검증 실패: " + " | ".join(res.errors[:3]))[:600]
            ev["validation"] = {
                "passed": res.passed,
                "at": iso(now_kst()),
                "validator_version": VALIDATOR_VERSION,
                "content_sha256": content_hash(ev),
                "errors": res.errors[:50],
                "warnings": res.warnings[:50],
                "stats": res.stats,
            }
            dump_json(p, ev)

    publishable = [r.event_id for r in results if r.passed and load_json(r.path).get("status") == "published" and not load_json(r.path).get("synthetic")]
    summary = {
        "checked_at": iso(now_kst()),
        "mode": "ci" if args.ci else "full",
        "passed": sum(r.passed for r in results),
        "failed": sum(not r.passed for r in results),
        "failed_events": [r.event_id for r in results if not r.passed],
        "global_errors": g_errs,
        "publishable": publishable,
        "results": {r.event_id: {"passed": r.passed, "errors": r.errors, "warnings": r.warnings, "stats": r.stats} for r in results},
    }
    if not args.ci:
        dump_json(CACHE / "validate.json", summary)
    if args.manifest:
        dump_json(args.manifest, {"generated_at": summary["checked_at"], "publishable": publishable, "excluded": {r.event_id: r.errors[:5] for r in results if not r.passed}})

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    else:
        for r in results:
            mark = "✓" if r.passed else "✗"
            print(f"{mark} {r.event_id}  오류 {len(r.errors)} · 경고 {len(r.warnings)}")
            if not args.quiet:
                for e in r.errors[:30]:
                    print(f"    ✗ {e}")
                for w in r.warnings[:15]:
                    print(f"    · {w}")
        for e in g_errs:
            print(f"✗ [전역] {e}")
        for w in g_warns:
            print(f"· [전역] {w}")
        print(f"\n사건 {len(results)}개: 통과 {summary['passed']} · 실패 {summary['failed']} · 게시 가능 {len(publishable)} · 전역 오류 {len(g_errs)}")
    if g_errs or (args.strict and summary["failed"]):
        sys.exit(1)


if __name__ == "__main__":
    main()
