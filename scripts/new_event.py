"""사건 파일 뼈대 만들기(초안).

  python scripts/new_event.py --id 20261129-slug --title "중립 제목" --topic politics \
      [--scope domestic] [--from-cluster c201] [--analyze ID1,ID2,...] [--related ID3,...]

- --from-cluster: .cache/clusters.json의 그 묶음 기사를 related_articles로 넣는다(기본 사유 cap_reached).
- --analyze: 심층 분석할 기사. ArticleAnalysis 뼈대(메타데이터만 채움)를 만든다. related에서 빠진다.
- 본문 접근이 막힌 언론사(source-health text_access=metadata_only) 기사는 related에 text_access_blocked로 넣는다.
뼈대는 일부러 스키마를 통과하지 못한다(빈 분석). PLAYBOOK 7.4 순서대로 채운다.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, EVENTS_DIR, STATE_DIR, dump_json, iso, load_json, now_kst  # noqa: E402
from fetch import index_lookup  # noqa: E402


def article_stub(meta: dict) -> dict:
    return {
        "id": meta["id"],
        "outlet_id": meta["outlet_id"],
        "url": meta["url"],
        "title": meta["title"],
        "published_at": meta["published_at"],
        "genre": "straight",
        "text_source": "fetched",
        "quotes": [],
        "sentence_labels": "",
        "headline": {"verdict": "consistent", "explanation": "", "evidence": []},
        "framing": [],
        "sources_cited": [],
        "coverage": [],
        "lean_signals": [],
        "quality": {
            "factual_accuracy": {"score": 3, "reason": ""},
            "context": {"score": 3, "reason": ""},
            "source_balance": {"score": 3, "reason": ""},
            "headline_honesty": {"score": 3, "reason": ""},
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--topic", required=True)
    ap.add_argument("--scope", default="domestic", choices=["domestic", "international"])
    ap.add_argument("--from-cluster")
    ap.add_argument("--analyze", default="")
    ap.add_argument("--related", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    path = EVENTS_DIR / f"{args.id}.json"
    if path.exists() and not args.force:
        raise SystemExit(f"이미 있다: {path} (업데이트라면 그 파일을 직접 고친다)")
    health = load_json(STATE_DIR / "source-health.json", {"outlets": {}})["outlets"]
    analyze = [a for a in args.analyze.split(",") if a]
    related_ids = [a for a in args.related.split(",") if a]
    if args.from_cluster:
        cl = load_json(CACHE / "clusters.json")
        if not cl:
            raise SystemExit(".cache/clusters.json이 없다 — cluster.py를 먼저 실행")
        num = int(args.from_cluster.lstrip("c"))
        match = [c for c in cl["clusters"] if c["cluster"] == num]
        if not match:
            raise SystemExit(f"묶음 {args.from_cluster} 없음")
        related_ids += [m["id"] for m in match[0]["members"]]
    now = iso(now_kst())
    articles, related, seen = [], [], set()
    for aid in analyze:
        meta = index_lookup(aid)
        if not meta:
            raise SystemExit(f"인덱스에 없음: {aid}")
        articles.append(article_stub(meta))
        seen.add(aid)
    for aid in related_ids:
        if aid in seen:
            continue
        seen.add(aid)
        meta = index_lookup(aid)
        if not meta:
            continue
        blocked = health.get(meta["outlet_id"], {}).get("text_access") == "metadata_only"
        related.append({k: meta[k] for k in ("id", "outlet_id", "url", "title", "published_at")} | {"reason_not_analyzed": "text_access_blocked" if blocked else "cap_reached"})
    event = {
        "schema_version": 1,
        "id": args.id,
        "status": "draft",
        "title": args.title,
        "topic": args.topic,
        "tags": [],
        "scope": args.scope,
        "created_at": now,
        "updated_at": now,
        "event_period": {"start": now[:10]},
        "summary": {"ten_sec": "", "two_min": "", "deep": ""},
        "controversy": {"score": 0.0, "reason": ""},
        "facts": [],
        "articles": articles,
        "related_articles": related,
        "coverage_scope_note": "",
        "primary_sources": [],
        "perspectives": [],
        "timeline": [],
        "ai_view": {},
        "review": {},
        "changelog": [{"at": now, "summary": "사건 초안 생성"}],
    }
    dump_json(path, event)
    print(f"생성: {path.relative_to(EVENTS_DIR.parent.parent)}  심층 {len(articles)} · 관련 {len(related)}")
    blocked = [r["outlet_id"] for r in related if r["reason_not_analyzed"] == "text_access_blocked"]
    if blocked:
        print(f"본문 접근 불가(메타데이터만): {', '.join(sorted(set(blocked)))}")
    by_outlet: dict[str, list[str]] = {}
    for r in related:
        by_outlet.setdefault(r["outlet_id"], []).append(r["id"])
    print("관련 기사(언론사별):")
    for o, ids in sorted(by_outlet.items()):
        print(f"  {o:12} {' '.join(ids)}")


if __name__ == "__main__":
    main()
