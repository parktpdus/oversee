"""사건 후보 묶음 제안 — 문자 n-gram TF-IDF 코사인 유사도 + 평균 연결 군집.

  python scripts/cluster.py                      최근 36시간 국내 기사로 후보 사건 목록
  python scripts/cluster.py --hours 48 --min-outlets 3 --top 30
  python scripts/cluster.py --international      국제 비교용 언론사 포함
  python scripts/cluster.py --search "조희대 탄핵" [--days 4] [--any]   제목 키워드 검색(블라인드스팟·관련 기사 확인)
  python scripts/cluster.py --similar ARTICLE_ID [--hours 96]          한 기사와 비슷한 기사

이 도구는 '제안'만 한다. 같은 사건인지, 합치거나 쪼갤지는 에이전트가 기사 내용을 읽고 확정한다(PLAYBOOK 3.1).
언론사 평판 성향은 '어떤 성향의 언론이 다뤘는지' 우선순위 표시에만 쓴다(판정 근거 아님).
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ARTICLE_INDEX_DIR,
    CACHE,
    CACHE_META,
    KST,
    dump_json,
    iter_event_files,
    iter_outlet_files,
    load_json,
    load_outlet_config,
    now_kst,
    parse_dt,
)

_PREFIX = re.compile(r"[\[［【(〈<]\s*(단독|속보|종합|1보|2보|3보|종합\d?보?|사설|칼럼|시론|포토|영상|르포|인터뷰|분석|팩트체크|이슈|뉴스\s?\w+|\w+\s?칼럼)\s*[\]］】)〉>]")
_PUNCT = re.compile(r"[\"'“”‘’…·,.!?:;()\[\]{}<>《》「」『』~\-_=+|/\\]")


def norm_title(t: str) -> str:
    t = _PREFIX.sub(" ", t)
    t = _PUNCT.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def load_articles(hours: float, include_international: bool) -> list[dict]:
    cfg = {o["id"]: o for o in load_outlet_config()}
    cutoff = now_kst() - timedelta(hours=hours)
    days = {(now_kst() - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(int(hours // 24) + 2)}
    out = []
    for f in sorted(glob.glob(str(ARTICLE_INDEX_DIR / "*.json"))):
        if Path(f).stem not in days:
            continue
        idx = load_json(Path(f))
        for row in idx["rows"]:
            a = dict(zip(idx["cols"], row))
            o = cfg.get(a["outlet_id"], {})
            if o.get("international_only") and not include_international:
                continue
            if parse_dt(a["published_at"]) < cutoff:
                continue
            meta = load_json(CACHE_META / f"{a['id']}.json") or {}
            a["desc"] = meta.get("desc", "")
            out.append(a)
    return out


def lean_labels() -> dict[str, str]:
    """평판 성향(정치 축)을 표시용 라벨로. 프로필이 없으면 '미상'."""
    labels = {}
    for p in iter_outlet_files():
        o = load_json(p)
        v = ((o.get("reputation") or {}).get("axes") or {}).get("politics", {}).get("value")
        labels[o["id"]] = "미상" if v is None else ("진보" if v <= -1 else "보수" if v >= 1 else "중도")
    return labels


def vectorize(texts: list[str]):
    from sklearn.feature_extraction.text import TfidfVectorizer

    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=1, sublinear_tf=True)
    return vec, vec.fit_transform(texts)


def doc_text(a: dict) -> str:
    return norm_title(a["title"]) + " " + norm_title(a.get("desc", ""))[:200]


def existing_events() -> list[dict]:
    evs = []
    for p in iter_event_files():
        e = load_json(p)
        if e.get("synthetic"):
            continue
        titles = [e["title"]] + [a["title"] for a in e.get("articles", [])] + [a["title"] for a in e.get("related_articles", [])]
        evs.append({"id": e["id"], "title": e["title"], "status": e["status"], "text": " ".join(norm_title(t) for t in titles)})
    return evs


def cmd_cluster(args) -> None:
    import numpy as np
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics.pairwise import cosine_similarity

    arts = load_articles(args.hours, args.international)
    if len(arts) < 2:
        print("기사가 부족하다. 먼저 collect.py를 실행하라.")
        return
    texts = [doc_text(a) for a in arts]
    vec, X = vectorize(texts)
    # 희소 TF-IDF는 L2 정규화돼 있으므로 코사인 유사도 = X·Xᵀ. 거리 행렬을 미리 계산해 넘긴다(밀집 변환 금지: 메모리 폭증).
    sim = cosine_similarity(X, dense_output=True)
    dist = np.clip(1.0 - sim, 0.0, 2.0)
    np.fill_diagonal(dist, 0.0)
    model = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average", distance_threshold=1 - args.threshold)
    labels = model.fit_predict(dist)
    leans = lean_labels()
    cfg = {o["id"]: o for o in load_outlet_config()}
    groups: dict[int, list[int]] = {}
    for i, lb in enumerate(labels):
        groups.setdefault(int(lb), []).append(i)
    evs = existing_events()
    ev_X = vec.transform([e["text"] for e in evs]) if evs else None
    clusters = []
    for lb, idxs in groups.items():
        outlets = sorted({arts[i]["outlet_id"] for i in idxs})
        if len(outlets) < args.min_outlets:
            continue
        members = sorted((arts[i] for i in idxs), key=lambda a: a["published_at"])
        lean_count = Counter(leans.get(o, "미상") for o in outlets)
        sides = len({k for k in lean_count if k in ("진보", "보수", "중도")})
        centroid = np.asarray(X[idxs].mean(axis=0))
        followup = None
        if ev_X is not None:
            sims = cosine_similarity(centroid, ev_X)[0]
            j = int(sims.argmax())
            if sims[j] >= args.followup_threshold:
                followup = {"event_id": evs[j]["id"], "title": evs[j]["title"], "similarity": round(float(sims[j]), 3)}
        # 대표 제목: 중심에 가장 가까운 기사
        sims_c = cosine_similarity(centroid, X[idxs])[0]
        rep = arts[idxs[int(sims_c.argmax())]]
        editorials = sum(1 for a in members if re.search(r"사설|칼럼|시론|논단|기고", a["title"]))
        cats = Counter(cfg.get(o, {}).get("category", "?") for o in outlets)
        clusters.append(
            {
                "cluster": lb,
                "representative_title": rep["title"],
                "n_articles": len(members),
                "n_outlets": len(outlets),
                "outlets": outlets,
                "lean_count": dict(lean_count),
                "lean_sides": sides,
                "categories": dict(cats),
                "editorials": editorials,
                "first_at": members[0]["published_at"],
                "last_at": members[-1]["published_at"],
                "followup_of": followup,
                "priority": len(outlets) + 2 * sides + (3 if followup else 0),
                "members": [{k: a[k] for k in ("id", "outlet_id", "published_at", "title", "url")} for a in members],
            }
        )
    clusters.sort(key=lambda c: (-c["priority"], -c["n_outlets"], c["first_at"]))
    dump_json(CACHE / "clusters.json", {"generated_at": now_kst().isoformat(), "hours": args.hours, "threshold": args.threshold, "clusters": clusters})
    if args.json:
        print(json.dumps(clusters[: args.top], ensure_ascii=False, indent=1))
        return
    print(f"기사 {len(arts)}건 → 후보 사건 {len(clusters)}개(언론사 {args.min_outlets}곳 이상). 상위 {min(args.top, len(clusters))}개:\n")
    for k, c in enumerate(clusters[: args.top], 1):
        lc = " ".join(f"{a}{b}" for a, b in sorted(c["lean_count"].items()))
        fu = f"  ↳ 기존 사건 후보: {c['followup_of']['event_id']} (유사도 {c['followup_of']['similarity']})" if c["followup_of"] else ""
        print(f"#{k} [c{c['cluster']}] 언론사 {c['n_outlets']}곳·기사 {c['n_articles']}건 | 평판성향 {lc} | 사설·칼럼 {c['editorials']} | {c['first_at'][5:16]}~{c['last_at'][5:16]}")
        print(f"    대표: {c['representative_title']}")
        for m in c["members"][: args.show]:
            print(f"      - {m['outlet_id']:11} {m['published_at'][5:16]} {m['id']} {m['title'][:70]}")
        if len(c["members"]) > args.show:
            print(f"      … 외 {len(c['members']) - args.show}건 (.cache/clusters.json)")
        if fu:
            print(fu)
        print()


def cmd_search(args) -> None:
    arts = load_articles(args.days * 24, True)
    words = [w for w in args.search.split() if w]
    hits = []
    for a in arts:
        t = a["title"]
        ok = any(w in t for w in words) if args.any else all(w in t for w in words)
        if ok:
            hits.append(a)
    hits.sort(key=lambda a: a["published_at"])
    by_outlet = Counter(a["outlet_id"] for a in hits)
    print(f"'{args.search}' 제목 검색: {len(hits)}건, 언론사 {len(by_outlet)}곳 (최근 {args.days}일, 수집 범위 한정)")
    for a in hits:
        print(f"  {a['outlet_id']:11} {a['published_at'][5:16]} {a['id']} {a['title'][:80]}")
    active = [o["id"] for o in load_outlet_config() if o.get("active") and not o.get("international_only")]
    missing = [o for o in active if o not in by_outlet]
    print(f"\n수집 중인 국내 언론사 중 제목에서 찾지 못한 곳({len(missing)}): {', '.join(missing)}")
    print("※ 제목 키워드 검색은 표현 차이로 놓칠 수 있다. 블라인드스팟으로 쓰기 전에 다른 표현으로도 검색하라.")


def cmd_similar(args) -> None:
    from sklearn.metrics.pairwise import cosine_similarity

    arts = load_articles(args.hours, True)
    ids = [a["id"] for a in arts]
    if args.similar not in ids:
        raise SystemExit("창 안에 그 기사가 없다(--hours를 늘려라)")
    _, X = vectorize([doc_text(a) for a in arts])
    i = ids.index(args.similar)
    sims = cosine_similarity(X[i], X)[0]
    order = sims.argsort()[::-1][1 : args.top + 1]
    print(f"기준: {arts[i]['outlet_id']} {arts[i]['title']}")
    for j in order:
        a = arts[j]
        print(f"  {sims[j]:.2f} {a['outlet_id']:11} {a['published_at'][5:16]} {a['id']} {a['title'][:80]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=36)
    ap.add_argument("--threshold", type=float, default=0.32, help="코사인 유사도 기준(높을수록 엄격)")
    ap.add_argument("--followup-threshold", type=float, default=0.30)
    ap.add_argument("--min-outlets", type=int, default=3)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--show", type=int, default=8)
    ap.add_argument("--international", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--search")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--any", action="store_true")
    ap.add_argument("--similar")
    args = ap.parse_args()
    if args.search:
        cmd_search(args)
    elif args.similar:
        cmd_similar(args)
    else:
        cmd_cluster(args)


if __name__ == "__main__":
    main()
