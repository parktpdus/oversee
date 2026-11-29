"""RFC 9309 robots.txt 판정기.

수집 정책(DECISIONS.md D-007):
  기사 본문은 아래 토큰 '모두'가 허용될 때만 가져온다.
    - OverseeBot   : 이 수집기의 실제 이름(대부분 '*' 그룹이 적용됨)
    - Claude-User  : 분석 주체가 Claude 에이전트이므로, 언론사가 Claude의 사용자 요청형 접근을 거부했다면 따른다
    - Claude-Code  : 같은 이유
  어느 하나라도 막히면 그 언론사는 '메타데이터 전용'(제목·URL·시각)으로만 쓴다.
  우회(다른 이름으로 위장 등)는 하지 않는다.

파이썬 표준 urllib.robotparser는 '먼저 나온 규칙 우선'이라 RFC 9309의 '가장 긴 규칙 우선'과 결과가 다르다.
그래서 직접 구현한다.
"""
from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import USER_AGENT  # noqa: E402

POLICY_TOKENS = ("OverseeBot", "Claude-User", "Claude-Code")


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, pattern)


def parse_robots(text: str) -> list[Group]:
    groups: list[Group] = []
    current: Group | None = None
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if current is None or not last_was_agent:
                current = Group()
                groups.append(current)
            current.agents.append(value.lower())
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if current is None:
                continue
            if key == "disallow" and value == "":
                continue  # 빈 Disallow = 전부 허용
            current.rules.append((key == "allow", value))
        else:
            # sitemap, crawl-delay 등은 그룹을 끊지 않는다
            last_was_agent = False if key not in ("sitemap",) else last_was_agent
    return groups


def _pattern_to_regex(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    out = "".join(".*" if ch == "*" else re.escape(ch) for ch in pattern)
    return re.compile("^" + out + ("$" if anchored else ""))


def _select_groups(groups: list[Group], token: str) -> list[Group]:
    t = token.lower()
    exact = [g for g in groups if any(a == t for a in g.agents)]
    if exact:
        return exact
    star = [g for g in groups if "*" in g.agents]
    return star


def is_allowed(groups: list[Group], token: str, path: str) -> bool:
    """RFC 9309: 가장 긴(구체적인) 규칙이 이긴다. 길이가 같으면 allow가 이긴다. 규칙이 없으면 허용."""
    if path == "/robots.txt":
        return True
    selected = _select_groups(groups, token)
    best_len = -1
    best_allow = True
    for g in selected:
        for allow, pattern in g.rules:
            if _pattern_to_regex(pattern).match(path):
                ln = len(pattern)
                if ln > best_len or (ln == best_len and allow and not best_allow):
                    best_len, best_allow = ln, allow
    return best_allow


class RobotsCache:
    """호스트별 robots.txt를 한 번만 내려받는다. 내려받기 실패 시 RFC 9309에 따라:
    4xx(없음) → 전부 허용, 5xx·네트워크 오류 → 전부 금지(보수적)."""

    def __init__(self, client=None, timeout: float = 15.0):
        self._cache: dict[str, tuple[list[Group] | None, str]] = {}
        self._client = client
        self._timeout = timeout

    def _get(self, scheme_host: str) -> tuple[list[Group] | None, str]:
        if scheme_host in self._cache:
            return self._cache[scheme_host]
        import httpx

        url = scheme_host + "/robots.txt"
        try:
            client = self._client or httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True)
            r = client.get(url, timeout=self._timeout)
            if r.status_code >= 500:
                res = (None, f"robots.txt {r.status_code} → 보수적으로 금지")
            elif r.status_code >= 400:
                res = ([], f"robots.txt {r.status_code} → 규칙 없음(허용)")
            else:
                res = (parse_robots(r.text), "ok")
        except Exception as e:  # noqa: BLE001
            res = (None, f"robots.txt 가져오기 실패({type(e).__name__}) → 보수적으로 금지")
        self._cache[scheme_host] = res
        time.sleep(0.2)
        return res

    def check(self, url: str, tokens: tuple[str, ...] = POLICY_TOKENS) -> tuple[bool, str]:
        parts = urlsplit(url)
        scheme_host = f"{parts.scheme}://{parts.netloc}"
        groups, note = self._get(scheme_host)
        if groups is None:
            return False, note
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        blocked = [t for t in tokens if not is_allowed(groups, t, path)]
        if blocked:
            return False, "robots.txt가 다음 토큰을 거부: " + ", ".join(blocked)
        return True, "허용"


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="URL별 robots.txt 판정")
    ap.add_argument("urls", nargs="+")
    args = ap.parse_args()
    rc = RobotsCache()
    for u in args.urls:
        ok, why = rc.check(u)
        print(("ALLOW " if ok else "BLOCK ") + u + "  — " + why)
