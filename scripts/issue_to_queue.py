"""GitHub 이슈(사이트의 '분석 요청' 양식)를 data/queue.json 요청으로 옮긴다. GitHub Actions(issue-to-queue.yml)가 부른다.

  ISSUE_NUMBER=12 ISSUE_TITLE="분석 요청: ..." ISSUE_BODY="..." python scripts/issue_to_queue.py

이슈 본문은 누구나 쓸 수 있는 입력이다. 셸에 끼워 넣지 않고 환경 변수로만 받는다.
본문에서 첫 http(s) URL 하나만 뽑아 검사한다. 포털 뉴스(네이버·다음)는 받지 않는다(CLAUDE.md 5).
결과(queued / duplicate / rejected)와 이유를 표준 출력의 마지막 줄 JSON으로 알린다(워크플로가 이슈 댓글에 쓴다).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import DATA, canonical_url, dump_json, iso, load_json, now_kst  # noqa: E402

QUEUE = DATA / "queue.json"
URL_RE = re.compile(r"https?://[^\s<>\"'`]+")
PORTAL = re.compile(r"(^|\.)(naver\.com|daum\.net|kakao\.com)$", re.I)
NOTE_RE = re.compile(r"메모\(선택\):\s*\n(.*?)(?:\n---|\Z)", re.S)


def parse_issue(title: str, body: str) -> tuple[str | None, str | None, str]:
    """(url, note, 거부 사유) — URL이 없거나 받을 수 없으면 url=None"""
    m = URL_RE.search(body or "")
    if not m:
        return None, None, "본문에서 기사 URL을 찾지 못했다"
    url = m.group(0).rstrip(".,);]")
    if len(url) > 800:
        return None, None, "URL이 너무 길다"
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    if not host or "." not in host:
        return None, None, "URL 형식이 올바르지 않다"
    if PORTAL.search(host):
        return None, None, "포털 뉴스 페이지는 수집하지 않는다. 언론사 원문 URL을 보내 달라"
    note = None
    nm = NOTE_RE.search(body or "")
    if nm:
        n = nm.group(1).strip()
        if n and n != "-":
            note = n[:300]
    return url, note, ""


def enqueue(issue_number: int, title: str, body: str, queue: dict) -> tuple[dict, str, str]:
    url, note, why = parse_issue(title, body)
    if not url:
        return queue, "rejected", why
    reqs = queue.setdefault("requests", [])
    canon = canonical_url(url)
    for r in reqs:
        if r.get("issue_number") == issue_number or canonical_url(r.get("url", "")) == canon:
            return queue, "duplicate", "이미 큐에 있는 요청이다"
    item = {"url": url, "requested_at": iso(now_kst()), "status": "queued", "source": "issue", "issue_number": issue_number}
    if note:
        item["note"] = note
    reqs.append(item)
    return queue, "queued", "다음 정기 실행 때 처리한다"


def main() -> None:
    n = int(os.environ.get("ISSUE_NUMBER", "0") or 0)
    title = os.environ.get("ISSUE_TITLE", "")
    body = os.environ.get("ISSUE_BODY", "")
    queue = load_json(QUEUE, {"requests": []})
    queue, result, why = enqueue(n, title, body, queue)
    if result == "queued":
        dump_json(QUEUE, queue)
    print(json.dumps({"result": result, "reason": why}, ensure_ascii=False))


if __name__ == "__main__":
    main()
