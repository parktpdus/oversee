"""환경·네트워크·소스 점검. 매 실행 시작 때 돌린다.

  python scripts/doctor.py [--quick] [--write-allowlist] [--json]

점검 항목
  1. Python 버전·의존성
  2. git 저장소·원격(origin) 접근
  3. 언론사별: 첫 수집 경로 응답, robots.txt(OverseeBot) 허용, 샘플 기사 본문 접근(OverseeBot·Claude-User·Claude-Code)
  4. 1차 자료 도메인 접속
결과: .cache/doctor.json, data/state/source-health.json(text_access 실측값)
종료 코드: 0 정상(일부 차단 포함) · 1 의존성 누락 · 3 언론사 접속 0곳(네트워크 허용 목록 미설정 의심)
"""
from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, CONFIG, ROOT, STATE_DIR, USER_AGENT, dump_json, iso, load_json, load_outlet_config, load_yaml, now_kst  # noqa: E402

REQUIRED = ["feedparser", "trafilatura", "sklearn", "jsonschema", "httpx", "yaml", "pypdf"]


def check_python() -> dict:
    ok = sys.version_info >= (3, 11)
    missing = []
    for m in REQUIRED:
        try:
            importlib.import_module(m)
        except Exception:  # noqa: BLE001
            missing.append(m)
    return {"python": sys.version.split()[0], "python_ok": ok, "missing_modules": missing}


def check_git() -> dict:
    def run(*cmd, timeout=25):
        try:
            p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
            return p.returncode, (p.stdout + p.stderr).strip()
        except Exception as e:  # noqa: BLE001
            return 99, str(e)

    rc, branch = run("git", "rev-parse", "--abbrev-ref", "HEAD")
    rc2, remote = run("git", "remote", "get-url", "origin")
    reach = None
    if rc2 == 0:
        rc3, out = run("git", "ls-remote", "--heads", "origin", timeout=30)
        reach = rc3 == 0
    return {"branch": branch if rc == 0 else None, "remote": remote if rc2 == 0 else None, "remote_reachable": reach}


def first_url(o: dict) -> str | None:
    from collect import feed_urls

    for c in o.get("collection", []):
        return feed_urls(c, now_kst())[0]
    return None


def check_outlet(o: dict, quick: bool) -> dict:
    import httpx

    from collect import parse_news_sitemap, parse_rss
    from robots import POLICY_TOKENS, RobotsCache

    res = {"id": o["id"], "active": bool(o.get("active")), "configured_text_access": o.get("text_access")}
    url = first_url(o)
    if not o.get("active") or not url:
        res["status"] = "inactive"
        res["note"] = o.get("inactive_reason")
        return res
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=15)
    rc = RobotsCache(client=client)
    ok, why = rc.check(url, ("OverseeBot",))
    res["feed_robots"] = "allow" if ok else why
    try:
        r = client.get(url)
        res["feed_http"] = r.status_code
        items = (parse_rss(r.content) if o["collection"][0]["type"] == "rss" else parse_news_sitemap(r.content)) if r.status_code == 200 else []
        res["feed_items"] = len(items)
    except Exception as e:  # noqa: BLE001
        res["feed_http"] = None
        res["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        items = []
    res["status"] = "ok" if res.get("feed_items") else "blocked"
    if items and not quick:
        sample = items[0]["url"]
        ok2, why2 = rc.check(sample, POLICY_TOKENS)
        res["sample_url"] = sample
        if not ok2:
            res["text_access"], res["text_access_reason"] = "metadata_only", why2
        else:
            # robots.txt가 허용해도 봇 차단(403 등)이 있을 수 있어 실제로 한 번 받아 본다. 차단되면 우회하지 않는다.
            try:
                ra = client.get(sample)
                if ra.status_code == 200:
                    res["text_access"], res["text_access_reason"] = "full", "robots 허용, 샘플 기사 200"
                else:
                    res["text_access"], res["text_access_reason"] = "metadata_only", f"robots는 허용하나 샘플 기사 HTTP {ra.status_code}(봇 차단 추정, 우회하지 않음)"
            except Exception as e:  # noqa: BLE001
                res["text_access"], res["text_access_reason"] = "metadata_only", f"샘플 기사 접속 실패: {type(e).__name__}"
    return res


def check_primary() -> list[dict]:
    import httpx

    cfg = load_yaml(CONFIG / "primary-sources.yaml")["sources"]
    targets = []
    for s in cfg:
        d = next((d for d in s["domains"] if not d.startswith("*.")), None)
        if d:
            targets.append((s["id"], d))

    def one(t):
        sid, d = t
        try:
            r = httpx.get(f"https://{d}/", headers={"User-Agent": USER_AGENT}, timeout=12, follow_redirects=True)
            return {"source": sid, "domain": d, "http": r.status_code, "ok": r.status_code < 500}
        except Exception as e:  # noqa: BLE001
            return {"source": sid, "domain": d, "http": None, "ok": False, "error": type(e).__name__}

    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(one, targets))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="샘플 기사 robots 판정 생략")
    ap.add_argument("--no-primary", action="store_true")
    ap.add_argument("--write-allowlist", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.write_allowlist:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_allowed_domains.py")], check=False)

    py = check_python()
    if py["missing_modules"]:
        print(f"✗ 의존성 누락: {py['missing_modules']} → pip install -r requirements.txt")
        sys.exit(1)
    git = check_git()
    outlets = load_outlet_config()
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda o: check_outlet(o, args.quick), outlets))
    primary = [] if args.no_primary else check_primary()

    now = iso(now_kst())
    health = load_json(STATE_DIR / "source-health.json", {"outlets": {}})
    for r in results:
        h = health["outlets"].setdefault(r["id"], {})
        h["doctor_at"] = now
        h["doctor_status"] = r["status"]
        if "text_access" in r:
            h["text_access"] = r["text_access"]
            h["text_access_reason"] = r.get("text_access_reason")
    health["primary_sources"] = {p["source"]: {"ok": p["ok"], "http": p.get("http"), "checked_at": now} for p in primary}
    dump_json(STATE_DIR / "source-health.json", health)

    reachable = [r for r in results if r["status"] == "ok"]
    blocked = [r for r in results if r["status"] == "blocked"]
    report = {"checked_at": now, "python": py, "git": git, "outlets": results, "primary": primary, "reachable_outlets": len(reachable), "blocked": [{"target": r["id"], "error": r.get("error") or f"HTTP {r.get('feed_http')} / robots {r.get('feed_robots')}"} for r in blocked] + [{"target": p["domain"], "error": p.get("error") or f"HTTP {p.get('http')}"} for p in primary if not p["ok"]]}
    dump_json(CACHE / "doctor.json", report)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"Python {py['python']} {'✓' if py['python_ok'] else '✗ (3.11 이상 필요)'} · 의존성 ✓")
        print(f"git: 브랜치 {git['branch']} · origin {git['remote'] or '(없음)'} · 원격 접근 {git['remote_reachable']}")
        print(f"언론사: 접속 {len(reachable)} / 활성 {sum(r['active'] for r in results)} (비활성 {sum(not r['active'] for r in results)})")
        for r in results:
            if r["status"] == "inactive":
                continue
            mark = "✓" if r["status"] == "ok" else "✗"
            ta = r.get("text_access", "?")
            extra = "" if r["status"] == "ok" else f"  ← {r.get('error') or r.get('feed_http')} {r.get('feed_robots') if r.get('feed_robots') != 'allow' else ''}"
            print(f"  {mark} {r['id']:12} 피드 {r.get('feed_items', 0):>4}건  본문 {ta:13}{extra}")
        if primary:
            bad = [p for p in primary if not p["ok"]]
            print(f"1차 자료 도메인: 접속 {len(primary) - len(bad)} / {len(primary)}" + (f"  ✗ {', '.join(p['domain'] for p in bad)}" if bad else ""))
    if not reachable:
        print("\n✗ 접속되는 언론사가 없다 → 클라우드 환경 Network access 설정(SETUP.md 1번)을 확인하라. 이번 실행은 수집을 건너뛴다.")
        sys.exit(3)


if __name__ == "__main__":
    main()
