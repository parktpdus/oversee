"""공통 픽스처: 임시 캐시에 가상 기사·1차 자료를 넣고, 검증 가능한 최소 사건을 돌려준다."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import source  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def tmp_cache(tmp_path, monkeypatch):
    arts = tmp_path / "articles"
    srcs = tmp_path / "sources"
    arts.mkdir()
    srcs.mkdir()
    monkeypatch.setattr(common, "CACHE_ARTICLES", arts)
    monkeypatch.setattr(source, "CACHE_SOURCES", srcs)
    ev = json.loads((FIX / "event_min.json").read_text(encoding="utf-8"))
    titles = {a["id"]: a["title"] for a in ev["articles"]}
    for aid, fname in (("yna-00000000a1", "article_yna.txt"), ("chosun-00000000b2", "article_chosun.txt")):
        (arts / f"{aid}.json").write_text(
            json.dumps({"id": aid, "outlet_id": aid.split("-")[0], "url": "https://www.example.com/x", "title": titles[aid], "text": (FIX / fname).read_text(encoding="utf-8"), "fetched_at": "2026-11-01T12:00:00+09:00"}, ensure_ascii=False),
            encoding="utf-8",
        )
    url = "https://www.example.go.kr/press/1"
    source.path_for(url).write_text(json.dumps({"url": url, "kind": "html", "text": (FIX / "source_p1.txt").read_text(encoding="utf-8")}, ensure_ascii=False), encoding="utf-8")
    return tmp_path


@pytest.fixture()
def event():
    return json.loads((FIX / "event_min.json").read_text(encoding="utf-8"))


@pytest.fixture()
def check(tmp_cache):
    import validate

    def _check(ev, ci=False):
        path = tmp_cache / f"{ev['id']}.json"
        titles = {a["id"]: a["title"] for a in json.loads((FIX / "event_min.json").read_text(encoding="utf-8"))["related_articles"]}
        return validate.check_event(copy.deepcopy(ev), path, ci=ci, titles=titles)

    return _check
