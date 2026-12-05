"""집계 — 사건 derived, 언론사 observed, 사이트 인덱스.

  python scripts/aggregate.py [--keep-days 45]

사건마다(derived, 검증 해시에서 제외됨):
  coverage_by_outlet   사실 × 언론사(같은 언론사 기사 중 하나라도 보도하면 '보도함')
  blindspot            활성 국내 언론사 중 이 사건을 다루지 않은 곳(수집 실패 언론사는 따로), 성향 쏠림
  lean_distribution    보도한 언론사의 평판 성향(정치 축) 분포
  headlines            모든 헤드라인을 평판 성향 순으로(진보 → 보수, 미상은 뒤)
  alignment            기사별 lean_signals와 언론사 평판의 일치/이탈 (PLAYBOOK 3.14)
  sentence_stats, source_balance
언론사마다(observed): 축별 관측 평균(n, 30건 미만 표본 부족), 지표, 이탈 기사, 최근 분석 기사.
인덱스: data/index/events.json, data/index/framing.json, data/index/outlets.json
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    parse_dt,
    ARTICLE_INDEX_DIR,
    INDEX_DIR,
    OUTLETS_DIR,
    STATE_DIR,
    dump_json_if_changed,
    iso,
    iter_event_files,
    iter_outlet_files,
    load_json,
    load_outlet_config,
    now_kst,
)

AXES = ["politics", "economy", "north_korea", "labor", "government"]
STRONG_HEADLINE = {"stronger", "different", "quote_shield"}
SAMPLE_MIN = 30
COV_RANK = {"reported": 3, "different": 2, "not_yet": 1, "omitted": 0}


def lean_group(v) -> str:
    if v is None:
        return "unknown"
    return "progressive" if v <= -1 else "conservative" if v >= 1 else "center"


def period_contains(period: str, when: str) -> bool:
    """'2025-06~' 또는 '2022-05~2025-04' 형식."""
    m = re.match(r"^(\d{4}-\d{2})\s*~\s*(\d{4}-\d{2})?", period)
    if not m:
        return False
    ym = when[:7]
    return m.group(1) <= ym and (m.group(2) is None or ym <= m.group(2))


def reputation_value(outlet: dict | None, axis: str, when: str):
    if not outlet:
        return None
    rep = outlet.get("reputation", {})
    if axis == "government":
        for g in rep.get("government_relation", []):
            if period_contains(g["period"], when):
                return g["assessment"].get("value")
        return None
    return (rep.get("axes", {}).get(axis) or {}).get("value")


def alignment_verdict(art: int, rep) -> str:
    if rep is None:
        return "no_reputation"
    if (rep <= -1 and art >= 1) or (rep >= 1 and art <= -1):
        return "deviates"
    if art == 0:
        return "neutral"
    if rep == 0:
        return "off_center"
    return "aligned"


def window_covers(windows: list[list[str]], t0, t1) -> bool:
    """수집 창 목록이 [t0, t1] 구간을 빈틈없이 덮는가."""
    for a, b in windows:
        if parse_dt(a) <= t0 and parse_dt(b) >= t1:
            return True
    return False


def derive_event(ev: dict, outlets: dict, cfg: dict, health: dict) -> dict:
    facts = {f["id"]: f for f in ev["facts"]}
    arts = ev["articles"]
    rel = ev["related_articles"]
    covering = sorted({a["outlet_id"] for a in arts} | {a["outlet_id"] for a in rel})
    # 보도 매트릭스(언론사 단위)
    cov: dict[str, dict[str, dict]] = defaultdict(dict)
    for a in arts:
        for c in a["coverage"]:
            cur = cov[c["fact_id"]].get(a["outlet_id"])
            if cur is None or COV_RANK[c["status"]] > COV_RANK[cur["status"]]:
                cov[c["fact_id"]][a["outlet_id"]] = {"status": c["status"], "article_id": a["id"], "note": c.get("note"), "significance": c.get("significance")}
    # 블라인드스팟
    scope_intl = ev.get("scope") == "international"
    active = [o for o in cfg.values() if o.get("active") and (scope_intl or not o.get("international_only"))]
    not_covered, unavailable, gaps = [], [], []
    times = sorted([a["published_at"] for a in arts] + [a["published_at"] for a in rel])
    t0 = parse_dt(times[0]) if times else parse_dt(ev["created_at"])
    t1 = min(t0 + timedelta(hours=24), parse_dt(ev["created_at"]))
    for o in active:
        if o["id"] in covering:
            continue
        h = health.get(o["id"], {})
        if h.get("consecutive_collect_failures", 0) > 0:
            unavailable.append(o["id"])
        elif not window_covers(h.get("windows", []), t0, t1):
            gaps.append(o["id"])  # 수집 창이 사건 시기를 다 덮지 못함 → 보도 여부를 알 수 없다
        else:
            not_covered.append(o["id"])
    dist = Counter(lean_group(reputation_value(outlets.get(o), "politics", ev["created_at"])) for o in covering)
    known = {k: v for k, v in dist.items() if k != "unknown"}
    skew = None
    total_known = sum(known.values())
    if total_known >= 3:
        for side, other in (("progressive", "conservative"), ("conservative", "progressive")):
            share = known.get(side, 0) / total_known
            others_active = [o["id"] for o in active if lean_group(reputation_value(outlets.get(o["id"]), "politics", ev["created_at"])) == other]
            others_cov = [o for o in covering if lean_group(reputation_value(outlets.get(o), "politics", ev["created_at"])) == other]
            if share >= 0.8 and len(others_active) >= 3 and len(others_cov) <= 1:
                skew = {"side": side, "share": round(share, 2), "other_side_active": len(others_active), "other_side_covering": len(others_cov)}
    # 헤드라인 비교
    def sort_key(h):
        v = reputation_value(outlets.get(h["outlet_id"]), "politics", ev["created_at"])
        return (v is None, v if v is not None else 0, h["published_at"])

    heads = [{"article_id": a["id"], "outlet_id": a["outlet_id"], "title": a["title"], "published_at": a["published_at"], "analyzed": True, "verdict": a["headline"]["verdict"]} for a in arts]
    heads += [{"article_id": a["id"], "outlet_id": a["outlet_id"], "title": a["title"], "published_at": a["published_at"], "analyzed": False, "reason": a["reason_not_analyzed"]} for a in rel]
    for h in heads:
        v = reputation_value(outlets.get(h["outlet_id"]), "politics", ev["created_at"])
        h["lean_value"], h["lean_group"] = v, lean_group(v)
    heads.sort(key=sort_key)
    # 기사별 파생값
    per_article = {}
    for a in arts:
        labels = a["sentence_labels"]
        stats = {k: labels.count(c) for k, c in (("fact", "F"), ("claim", "C"), ("interpretation", "I"), ("opinion", "O"), ("other", "-"))}
        body = sum(v for k, v in stats.items() if k != "other")
        stats["body"] = body
        total_src = sum(s["sentences"] for s in a["sources_cited"]) or 0
        by_stance = Counter()
        anon = 0
        for s in a["sources_cited"]:
            by_stance[s["stance"]] += s["sentences"]
            if not s["named"]:
                anon += s["sentences"]
        align = []
        for ls in a["lean_signals"]:
            rep = reputation_value(outlets.get(a["outlet_id"]), ls["axis"], a["published_at"])
            align.append({"axis": ls["axis"], "article": ls["value"], "reputation": rep, "verdict": alignment_verdict(ls["value"], rep)})
        per_article[a["id"]] = {
            "sentence_stats": stats,
            "source_balance": {"total_sentences": total_src, "by_stance": dict(by_stance), "anonymous_sentences": anon, "anonymous_ratio": round(anon / total_src, 3) if total_src else None},
            "alignment": align,
            "deviates": any(x["verdict"] == "deviates" for x in align),
            "quality_total": sum(a["quality"][k]["score"] for k in ("factual_accuracy", "context", "source_balance", "headline_honesty")),
        }
    return {
        "computed_at": iso(now_kst()),
        "outlets_covering": covering,
        "coverage_by_outlet": cov,
        "blindspot": {"not_covered": not_covered, "collection_unavailable": unavailable, "collection_gap": gaps, "window": [iso(t0), iso(t1)], "skew": skew, "scope_note": "이 앱이 수집한 범위(RSS·사이트맵)에서 찾지 못한 언론사다. 보도하지 않았다는 단정이 아니다. 수집 공백이 있었던 언론사는 따로 표시한다."},
        "lean_distribution": dict(dist),
        "headlines": heads,
        "articles": per_article,
        "fact_status_counts": dict(Counter(f["status"] for f in ev["facts"])),
    }


def observe_outlets(events: list[dict], outlets: dict) -> dict[str, dict]:
    acc: dict[str, dict] = defaultdict(lambda: {"axes": defaultdict(list), "articles": [], "src_total": 0, "src_anon": 0, "head_strong": 0, "core_omitted": 0, "core_applicable": 0, "corrections": 0, "deviations": [], "quality": defaultdict(list), "events": set()})
    for ev in events:
        facts = {f["id"]: f for f in ev["facts"]}
        for a in ev["articles"]:
            if a.get("genre") == "wire_rewrite":
                continue  # 통신 기사를 그대로 실은 것은 실은 언론사의 관측 지표에 넣지 않는다
            o = acc[a["outlet_id"]]
            o["events"].add(ev["id"])
            o["articles"].append({"event_id": ev["id"], "event_title": ev["title"], "article_id": a["id"], "title": a["title"], "published_at": a["published_at"], "headline": a["headline"]["verdict"], "framing": [t["technique"] for t in a["framing"]]})
            for ls in a["lean_signals"]:
                o["axes"][ls["axis"]].append(ls["value"])
            for s in a["sources_cited"]:
                o["src_total"] += s["sentences"]
                o["src_anon"] += 0 if s["named"] else s["sentences"]
            o["head_strong"] += a["headline"]["verdict"] in STRONG_HEADLINE
            for c in a["coverage"]:
                f = facts.get(c["fact_id"])
                if f and f["materiality"] == "core" and c["status"] != "not_yet":
                    o["core_applicable"] += 1
                    o["core_omitted"] += c["status"] == "omitted"
            for k in ("factual_accuracy", "context", "source_balance", "headline_honesty"):
                o["quality"][k].append(a["quality"][k]["score"])
            d = (ev.get("derived") or {}).get("articles", {}).get(a["id"], {})
            for al in d.get("alignment", []):
                if al["verdict"] == "deviates":
                    o["deviations"].append({"event_id": ev["id"], "article_id": a["id"], "title": a["title"], "axis": al["axis"], "article": al["article"], "reputation": al["reputation"], "note": a.get("alignment_note")})
        for t in ev["timeline"]:
            if t["track"] == "correction" and t.get("outlet_id"):
                acc[t["outlet_id"]]["corrections"] += 1
    out = {}
    for oid, o in acc.items():
        n = len(o["articles"])
        axes = {}
        for ax in AXES:
            vals = o["axes"].get(ax, [])
            axes[ax] = {"mean": round(sum(vals) / len(vals), 2) if vals else None, "n": len(vals), "insufficient": len(vals) < SAMPLE_MIN}
        out[oid] = {
            "computed_at": iso(now_kst()),
            "n_articles": n,
            "n_events": len(o["events"]),
            "sample_min": SAMPLE_MIN,
            "axes": axes,
            "metrics_n": {"articles": n, "source_sentences": o["src_total"], "core_facts": o["core_applicable"]},
            "metrics_insufficient": n < SAMPLE_MIN,
            "metrics": {
                "anonymous_source_ratio": round(o["src_anon"] / o["src_total"], 3) if o["src_total"] else None,
                "headline_exaggeration_rate": round(o["head_strong"] / n, 3) if n else None,
                "omission_rate": round(o["core_omitted"] / o["core_applicable"], 3) if o["core_applicable"] else None,
                "corrections": o["corrections"],
                "deviation_count": len(o["deviations"]),
                "quality_mean": {k: round(sum(v) / len(v), 2) for k, v in o["quality"].items() if v},
            },
            "deviations": o["deviations"][-30:],
            "recent_articles": sorted(o["articles"], key=lambda x: x["published_at"], reverse=True)[:30],
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep-days", type=int, default=45, help="기사 메타 인덱스를 작업 트리에 남길 일수(이전 것은 git 이력에 남는다)")
    ap.add_argument("--no-prune", action="store_true", help="기사 메타 인덱스를 지우지 않는다(사이트 빌드·CI: 검증이 제목 대조에 쓴다)")
    args = ap.parse_args()
    cfg = {o["id"]: o for o in load_outlet_config()}
    outlets = {p.stem: load_json(p) for p in iter_outlet_files()}
    health = load_json(STATE_DIR / "source-health.json", {"outlets": {}})["outlets"]

    events, index, framing_idx = [], [], defaultdict(set)
    for p in iter_event_files():
        ev = load_json(p)
        valid_shape = isinstance(ev.get("facts"), list) and isinstance(ev.get("articles"), list) and all("coverage" in a for a in ev.get("articles", []))
        if not valid_shape or not ev.get("articles") or not ev.get("facts"):
            continue
        try:
            ev["derived"] = derive_event(ev, outlets, cfg, health)
        except (KeyError, TypeError) as e:
            print(f"· {p.name}: 아직 집계할 수 없다(초안 구조 미완성: {e})")
            continue
        dump_json_if_changed(p, ev)
        public = ev.get("status") == "published" and bool((ev.get("validation") or {}).get("passed")) and not ev.get("synthetic")
        if not public:
            continue  # 초안·검토 대기·가상 사건은 공개 인덱스에 넣지 않는다
        events.append(ev)
        for a in ev["articles"]:
            for t in a["framing"]:
                framing_idx[t["technique"]].add(ev["id"])
        d = ev["derived"]
        index.append(
            {
                "id": ev["id"],
                "title": ev["title"],
                "status": ev["status"],
                "synthetic": bool(ev.get("synthetic")),
                "topic": ev["topic"],
                "tags": ev.get("tags", []),
                "scope": ev["scope"],
                "created_at": ev["created_at"],
                "updated_at": ev["updated_at"],
                "ten_sec": ev["summary"]["ten_sec"],
                "controversy": ev["controversy"]["score"],
                "n_outlets": len(d["outlets_covering"]),
                "n_analyzed": len(ev["articles"]),
                "lean_distribution": d["lean_distribution"],
                "blindspot_count": len(d["blindspot"]["not_covered"]),
                "skew": d["blindspot"]["skew"],
                "outlets": d["outlets_covering"],
                "framing": sorted({t["technique"] for a in ev["articles"] for t in a["framing"]}),
                "validation_passed": bool((ev.get("validation") or {}).get("passed")),
            }
        )
    observed = observe_outlets(events, outlets)
    for oid, o in outlets.items():
        o["observed"] = observed.get(oid, {"computed_at": iso(now_kst()), "n_articles": 0, "n_events": 0, "sample_min": SAMPLE_MIN, "axes": {ax: {"mean": None, "n": 0, "insufficient": True} for ax in AXES}, "metrics": {}, "deviations": [], "recent_articles": []})
        dump_json_if_changed(OUTLETS_DIR / f"{oid}.json", o)
    index.sort(key=lambda x: x["updated_at"], reverse=True)
    dump_json_if_changed(INDEX_DIR / "events.json", {"generated_at": iso(now_kst()), "events": index})
    dump_json_if_changed(INDEX_DIR / "framing.json", {k: sorted(v) for k, v in sorted(framing_idx.items())})
    dump_json_if_changed(
        INDEX_DIR / "outlets.json",
        {
            "generated_at": iso(now_kst()),
            "outlets": [
                {
                    "id": oid,
                    "name": c["name"],
                    "category": c.get("category"),
                    "active": bool(c.get("active")),
                    "international_only": bool(c.get("international_only")),
                    "text_access": health.get(oid, {}).get("text_access") or c.get("text_access"),
                    "text_access_reason": health.get(oid, {}).get("text_access_reason"),
                    "inactive_reason": c.get("inactive_reason"),
                    "verified": c.get("verified"),
                    "collection": [x["type"] for x in c.get("collection", [])],
                    "last_collect_ok_at": health.get(oid, {}).get("last_collect_ok_at"),
                    "has_profile": oid in outlets,
                }
                for oid, c in cfg.items()
            ],
        },
    )
    # 오래된 기사 메타 인덱스 정리(작업 트리에서만; 이력에는 남는다)
    cutoff = (now_kst() - timedelta(days=args.keep_days)).strftime("%Y-%m-%d")
    removed = 0
    for f in ([] if args.no_prune else ARTICLE_INDEX_DIR.glob("*.json")):
        if f.stem < cutoff:
            f.unlink()
            removed += 1
    print(f"사건 {len(index)}개 집계 · 언론사 관측 {len(observed)}곳 · 인덱스 정리 {removed}개")


if __name__ == "__main__":
    main()
