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


def _agent_token(value: str) -> str:
    """'Claude-User/1.0 (+https://…)' → 'claude-user' (제품 토큰만, 대소문자 무시)."""
    return value.strip().split("/")[0].split()[0].lower() if value.strip() else ""


def parse_robots(text: str) -> list[Group]:
    """RFC 9309. 그룹은 user-agent 줄들로 시작하고, 규칙(allow/disallow) 다음에 오는 user-agent 줄이 새 그룹을 연다.
    crawl-delay·sitemap 같은 다른 줄은 그룹을 끊지 않는다."""
    text = text.lstrip("\ufeff")
    groups: list[Group] = []
    current: Group | None = None
    seen_rule = True
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key in ("user-agent", "useragent", "user agent"):
            if current is None or seen_rule:
                current = Group()
                groups.append(current)
                seen_rule = False
            tok = _agent_token(value)
            if tok:
                current.agents.append(tok)
        elif key in ("allow", "disallow"):
            if current is None:
                continue
            seen_rule = True
            if key == "disallow" and value == "":
                continue  # 빈 Disallow = 전부 허용
            current.rules.append((key == "allow", value))
    return groups


_UNRESERVED = re.compile(r"%(?:2[DdEe]|5[Ff]|7[Ee]|[46][1-9A-Fa-f]|[57][0-9Aa]|3[0-9])")


def _pct_normalize(s: str) -> str:
    """비교 전 정규화: 비ASCII는 UTF-8 퍼센트 인코딩, 기존 %xx는 대문자, 예약되지 않은 문자의 %xx는 풀어 쓴다."""
    from urllib.parse import quote

    s = quote(s, safe="/?=&;:@!$'()*+,%#[]~-._*$")
    s = re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group(0).upper(), s)
    return _UNRESERVED.sub(lambda m: bytes.fromhex(m.group(0)[1:]).decode("ascii"), s)


def _pattern_to_regex(pattern: str) -> re.Pattern:
    pattern = _pct_normalize(pattern)
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    out = "".join(".*" if ch == "*" else re.escape(ch) for ch in pattern)
    return re.compile("^" + out + ("$" if anchored else ""))


def _select_groups(groups: list[Group], token: str) -> list[Group]:
    """제품 토큰과 정확히 같은 그룹. 없으면 '*' 그룹.
    정책(DECISIONS D-007): Claude-User 그룹이 없고 예전 이름인 Claude-Web 그룹이 있으면 그것을 따른다
    (Claude-Web은 사용자 요청형 접근의 옛 이름이다)."""
    t = token.lower()
    exact = [g for g in groups if t in g.agents]
    if exact:
        return exact
    if t == "claude-user":
        legacy = [g for g in groups if "claude-web" in g.agents]
        if legacy:
            return legacy
    return [g for g in groups if "*" in g.agents]


def is_allowed(groups: list[Group], token: str, path: str) -> bool:
    """RFC 9309: 가장 긴(구체적인) 규칙이 이긴다. 길이가 같으면 allow가 이긴다. 규칙이 없으면 허용."""
    if path == "/robots.txt":
        return True
    path = _pct_normalize(path)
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


TRANSIENT_PREFIX = "robots.txt 일시 오류"  # 5xx·429·네트워크 오류: 이번에는 금지로 보되 잠시 뒤 다시 확인한다
TRANSIENT_TTL = 5.0  # 일시 오류를 기억하는 시간(초). 재시도가 robots.txt를 다시 받게.


def is_transient_robots_note(note: str) -> bool:
    return (note or "").startswith(TRANSIENT_PREFIX)


class RobotsCache:
    """호스트별 robots.txt를 한 번만 내려받는다. 내려받기 실패 시 RFC 9309에 따라:
    4xx(없음) → 전부 허용, 5xx·네트워크 오류 → 전부 금지(보수적). 일시 오류는 TRANSIENT_TTL초만 기억한다."""

    def __init__(self, client=None, timeout: float = 15.0, transient_ttl: float = TRANSIENT_TTL):
        self._cache: dict[str, tuple[list[Group] | None, str, float | None]] = {}
        self._client = client
        self._timeout = timeout
        self._ttl = transient_ttl

    def _get(self, scheme_host: str) -> tuple[list[Group] | None, str]:
        hit = self._cache.get(scheme_host)
        if hit is not None and (hit[2] is None or time.monotonic() < hit[2]):
            return hit[0], hit[1]
        import httpx

        url = scheme_host + "/robots.txt"
        try:
            client = self._client or httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True)
            r = client.get(url, timeout=self._timeout)
            if r.status_code >= 500 or r.status_code == 429:
                res = (None, f"{TRANSIENT_PREFIX}: HTTP {r.status_code} → 보수적으로 금지(잠시 뒤 다시 확인)")
            elif r.status_code >= 400:
                res = ([], f"robots.txt {r.status_code} → 규칙 없음(허용)")
            else:
                res = (parse_robots(r.text), "ok")
        except Exception as e:  # noqa: BLE001
            res = (None, f"{TRANSIENT_PREFIX}: 가져오기 실패({type(e).__name__}) → 보수적으로 금지(잠시 뒤 다시 확인)")
        expires = time.monotonic() + self._ttl if is_transient_robots_note(res[1]) else None
        self._cache[scheme_host] = (res[0], res[1], expires)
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


def robots_get(client, robots: "RobotsCache", url: str, tokens: tuple[str, ...] = POLICY_TOKENS, max_hops: int = 5):
    """리다이렉트를 한 단계씩 따라가며 매 단계 robots.txt를 검사하는 GET.
    반환: (응답 또는 None, 사유, 최종 URL). 중간 URL이 막혀 있으면 따라가지 않는다."""
    from urllib.parse import urljoin

    cur = url
    for _ in range(max_hops + 1):
        ok, why = robots.check(cur, tokens)
        if not ok:
            return None, f"{why} ({cur})", cur
        r = client.get(cur, follow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
            cur = urljoin(cur, r.headers["location"])
            continue
        return r, "ok", cur
    return None, "리다이렉트가 너무 많다", cur


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="URL별 robots.txt 판정")
    ap.add_argument("urls", nargs="+")
    args = ap.parse_args()
    rc = RobotsCache()
    for u in args.urls:
        ok, why = rc.check(u)
        print(("ALLOW " if ok else "BLOCK ") + u + "  — " + why)
