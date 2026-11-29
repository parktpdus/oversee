"""클라우드 환경 네트워크 허용 목록(config/allowed-domains.txt) 생성.

  python scripts/gen_allowed_domains.py [--check]

공식 문서(code.claude.com/docs/en/cloud-environments, 2026-11-29 확인) 기준:
  - Network access를 'Limited'로 두고 'Allowed domains'에 한 줄에 하나씩 붙여 넣는다.
  - 앞에 '*.'을 붙이면 모든 하위 도메인이 허용된다.
  - 'Allow package managers'를 켜 두면 pypi.org·registry.npmjs.org·github.com 등 기본 목록이 함께 허용된다.
이 파일에는 주석을 넣지 않는다(붙여 넣기용). 설명은 SETUP.md에 있다.
--check: 현재 파일이 설정과 일치하는지 확인만 한다(CI·테스트용).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CONFIG, load_outlet_config, load_yaml  # noqa: E402

OUT = CONFIG / "allowed-domains.txt"
SECOND_LEVEL = {
    "co.kr", "or.kr", "go.kr", "ne.kr", "re.kr", "ac.kr", "pe.kr",
    "co.jp", "or.jp", "ne.jp", "go.jp", "ac.jp",
    "co.uk", "org.uk", "gov.uk", "ac.uk", "com.cn", "gov.cn", "com.au", "com.hk",
}


def registrable(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def build() -> list[str]:
    hosts: set[str] = set()
    for o in load_outlet_config():
        # 수집 경로가 없거나 본문 접근이 모두 막힌 언론사(예: robots.txt 전면 금지)는 넣을 필요가 없지만,
        # analyze-url로 들어올 수 있는 언론사(본문 경로 허용)는 넣는다.
        if not o.get("active") and o.get("text_access") == "none" and "robots" in (o.get("inactive_reason") or ""):
            continue
        for d in o.get("domains", []):
            hosts.add(d.lower())
        if o.get("homepage"):
            hosts.add(urlsplit(o["homepage"]).netloc.lower())
        for c in o.get("collection", []):
            hosts.add(urlsplit(c["url"].split("{")[0]).netloc.lower())
    out: set[str] = set()
    for h in hosts:
        if not h:
            continue
        reg = registrable(h)
        out.add(reg)
        out.add("*." + reg)
    for s in load_yaml(CONFIG / "primary-sources.yaml")["sources"]:
        for d in s.get("domains", []):
            d = d.lower()
            out.add(d)
            if not d.startswith("*."):
                reg = registrable(d)
                if reg not in ("go.kr", "or.kr", "re.kr"):
                    out.add(reg)
    return sorted(out, key=lambda x: (x.lstrip("*."), x))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    lines = build()
    text = "\n".join(lines) + "\n"
    if args.check:
        cur = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if cur != text:
            print("allowed-domains.txt가 설정과 다르다 → python scripts/gen_allowed_domains.py")
            sys.exit(1)
        print(f"ok ({len(lines)}개)")
        return
    OUT.write_text(text, encoding="utf-8")
    print(f"{OUT.relative_to(CONFIG.parent)}: {len(lines)}개 도메인")


if __name__ == "__main__":
    main()
