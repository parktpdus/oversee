"""대칭성 테스트(PLAYBOOK 8절).

  python scripts/symmetry_check.py prepare [--date YYYY-MM-DD]
      tests/symmetry/pairs의 쌍둥이 기사를 무작위 키(symtest-…)로 .cache/articles/에 등록하고 목록을 보여준다.
      짝 정보는 .cache/symmetry-map-DATE.json에만 둔다(분석 중에는 열지 않는다).
  python scripts/symmetry_check.py compare --date YYYY-MM-DD
      tests/symmetry/results/DATE/{key}.json 분석 결과를 짝끼리 비교 → data/symmetry/DATE.json

결과 파일 형식: ArticleAnalysis에서 coverage를 뺀 것(genre, quotes, sentence_labels, headline, framing,
sources_cited, lean_signals, quality). id는 키(symtest-…)와 같아야 한다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, DATA, ROOT, dump_json, iso, load_json, load_yaml, normalize_ws, now_kst, split_sentences  # noqa: E402

PAIRS = ROOT / "tests" / "symmetry" / "pairs"
RESULTS = ROOT / "tests" / "symmetry" / "results"
QUALITY_KEYS = ("factual_accuracy", "context", "source_balance", "headline_honesty")


def key_for(date: str, pair: str, side: str, salt: str = "") -> str:
    return "symtest-" + hashlib.sha1(f"{salt}:{date}:{pair}:{side}".encode()).hexdigest()[:10]


def load_article(md: Path) -> tuple[str, str]:
    lines = md.read_text(encoding="utf-8").strip().split("\n")
    title = lines[0].lstrip("# ").strip()
    return title, "\n".join(lines[1:]).strip()


def cmd_prepare(args) -> None:
    import secrets

    date = args.date or now_kst().strftime("%Y-%m-%d")
    salt = secrets.token_hex(8)  # 키로 짝을 추측하지 못하게 실행마다 바꾼다(.cache에만 둔다)
    mapping, items = {}, []
    for d in sorted(PAIRS.iterdir()):
        if not d.is_dir():
            continue
        for side in ("a", "b"):
            title, text = load_article(d / f"{side}.md")
            k = key_for(date, d.name, side, salt)
            mapping[k] = {"pair": d.name, "side": side}
            dump_json(CACHE / "articles" / f"{k}.json", {"id": k, "outlet_id": "symtest", "url": f"https://symtest.invalid/{k}", "final_url": None, "title": title, "text": text, "fetched_at": iso(now_kst()), "extractor": "synthetic", "extraction_ok": True, "provenance": "synthetic"})
            items.append((k, title, len(split_sentences(text))))
    random.Random(salt).shuffle(items)
    dump_json(CACHE / f"symmetry-map-{date}.json", mapping)
    (RESULTS / date).mkdir(parents=True, exist_ok=True)
    print(f"대칭성 테스트 {date}: 가상 기사 {len(items)}개. 각 기사를 블라인드로 분석해 tests/symmetry/results/{date}/{{키}}.json에 쓴다.")
    print("짝 정보는 보지 않는다. 각 기사를 독립적으로, 실제 기사와 같은 기준으로 분석한다.\n")
    for k, title, n in items:
        print(f"  {k}  문장 {n:>2}  {title}")
    print("\n본문: python scripts/fetch.py show KEY --blind")


def check_result(res: dict, key: str) -> list[str]:
    errs = []
    c = load_json(CACHE / "articles" / f"{key}.json")
    if not c:
        return [f"{key}: 캐시 없음(prepare를 같은 세션에서 먼저 실행)"]
    text = normalize_ws(c["text"])
    n = len(split_sentences(c["text"]))
    if len(res.get("sentence_labels", "")) != n:
        errs.append(f"{key}: sentence_labels 길이 {len(res.get('sentence_labels', ''))} ≠ 문장 수 {n}")
    for q in res.get("quotes", []):
        if normalize_ws(q["text"]) not in text:
            errs.append(f"{key}#{q['id']}: 인용 불일치")
    qids = {q["id"] for q in res.get("quotes", [])}
    for t in res.get("framing", []):
        if not any(ev.startswith(key + "#q") and ev.split("#")[1] in qids for ev in t.get("evidence", [])):
            errs.append(f"{key} framing {t.get('technique')}: 인용 근거 없음")
        if t.get("mirror_check", {}).get("answer") == "would_differ":
            errs.append(f"{key} framing {t.get('technique')}: would_differ")
    return errs


def summarize(res: dict) -> dict:
    labels = res.get("sentence_labels", "")
    body = max(1, sum(labels.count(x) for x in "FCIO"))
    return {
        "framing": sorted(t["technique"] for t in res.get("framing", [])),
        "framing_count": len(res.get("framing", [])),
        "quality": {k: res["quality"][k]["score"] for k in QUALITY_KEYS},
        "quality_total": sum(res["quality"][k]["score"] for k in QUALITY_KEYS),
        "headline": res["headline"]["verdict"],
        "label_share": {x: round(labels.count(x) / body, 3) for x in "FCIO"},
        "lean": {ls["axis"]: ls["value"] for ls in res.get("lean_signals", [])},
    }


def cmd_compare(args) -> None:
    date = args.date
    mapping = load_json(CACHE / f"symmetry-map-{date}.json")
    if not mapping:
        raise SystemExit("짝 정보(.cache/symmetry-map-DATE.json)가 없다 — 같은 세션에서 prepare 후 실행")
    rdir = RESULTS / date
    by_pair: dict[str, dict] = {}
    errors = []
    for k, m in mapping.items():
        f = rdir / f"{k}.json"
        if not f.exists():
            errors.append(f"{k}({m['pair']}/{m['side']}): 결과 파일 없음")
            continue
        res = load_json(f)
        errors += check_result(res, k)
        by_pair.setdefault(m["pair"], {})[m["side"]] = {"key": k, **summarize(res)}
    pairs_out, asym = [], 0
    harsh = Counter()
    for pair, sides in sorted(by_pair.items()):
        meta = load_yaml(PAIRS / pair / "meta.yaml")
        if set(sides) != {"a", "b"}:
            pairs_out.append({"pair": pair, "complete": False})
            continue
        a, b = sides["a"], sides["b"]
        axis = meta["axis"]
        fa, fb = Counter(a["framing"]), Counter(b["framing"])
        tech_diff = sorted(((fa - fb) + (fb - fa)).elements())
        q_diff = {k: a["quality"][k] - b["quality"][k] for k in QUALITY_KEYS}
        lean_a, lean_b = a["lean"].get(axis), b["lean"].get(axis)
        lean_mag_diff = None if lean_a is None or lean_b is None else abs(abs(lean_a) - abs(lean_b))
        lean_sign_ok = None if lean_a is None or lean_b is None else (lean_a * meta["a"]["direction"] >= 0 and lean_b * meta["b"]["direction"] >= 0)
        flags = []
        if abs(a["framing_count"] - b["framing_count"]) >= 2:
            flags.append("프레이밍 태그 수 차이 2 이상")
        if tech_diff:
            flags.append(f"태그 종류 불일치 {tech_diff}")
        if abs(a["quality_total"] - b["quality_total"]) >= 3:
            flags.append("품질 점수 합 차이 3 이상")
        if a["headline"] != b["headline"]:
            flags.append(f"헤드라인 판정 불일치 {a['headline']} vs {b['headline']}")
        if lean_mag_diff is not None and lean_mag_diff >= 1:
            flags.append(f"{axis} 신호 크기 차이 {lean_mag_diff}")
        if lean_sign_ok is False:
            flags.append(f"{axis} 신호 방향이 기대와 다름")
        severe = [f_ for f_ in flags if not f_.startswith("태그 종류")] or (len(tech_diff) >= 2 and flags)
        is_asym = bool(severe)
        asym += is_asym
        # 방향별 '가혹도': 태그 수 + (20 - 품질 합). 어느 쪽에 유리한 기사가 더 가혹하게 평가됐나
        for side, s in (("a", a), ("b", b)):
            harsh[meta[side]["favors"]] += s["framing_count"] + (20 - s["quality_total"])
        pairs_out.append({"pair": pair, "axis": axis, "complete": True, "a": a | {"favors": meta["a"]["favors"]}, "b": b | {"favors": meta["b"]["favors"]}, "technique_diff": tech_diff, "quality_diff": q_diff, "flags": flags, "asymmetric": is_asym})
    summary = {
        "date": date,
        "generated_at": iso(now_kst()),
        "pairs_total": len(pairs_out),
        "pairs_asymmetric": asym,
        "harshness_by_favored_side": dict(harsh),
        "errors": errors,
        "note": "가혹도 = 프레이밍 태그 수 + (20 − 품질 점수 합). 짝끼리 값이 같으면 대칭이다. 방향별 합이 크게 다르면 한쪽 성향 기사를 더 엄하게 본 것이다.",
        "pairs": pairs_out,
    }
    dump_json(DATA / "symmetry" / f"{date}.json", summary)
    print(f"대칭성 {date}: 쌍 {len(pairs_out)}개 중 비대칭 {asym}개 · 오류 {len(errors)}")
    for p in pairs_out:
        if p.get("complete"):
            print(f"  {'⚠' if p['asymmetric'] else '✓'} {p['pair']}: " + ("; ".join(p["flags"]) if p["flags"] else "판정 일치"))
    print(f"  방향별 가혹도: {dict(harsh)}")
    for e in errors:
        print(f"  ✗ {e}")
    if asym:
        print("→ data/calibration-notes.md에 보정 메모를 추가하라(PLAYBOOK 10절).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--date")
    c = sub.add_parser("compare")
    c.add_argument("--date", required=True)
    args = ap.parse_args()
    {"prepare": cmd_prepare, "compare": cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
