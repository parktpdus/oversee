"""개발용: 테스트 픽스처 사건에 aggregate의 derived를 계산해 site/src/generated/sample-event.json으로 쓴다.
배포 빌드에서는 쓰지 않는다(OVERSEE_SAMPLE=1일 때만 사이트가 읽음)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aggregate import derive_event  # noqa: E402
from common import ROOT, STATE_DIR, dump_json, iter_outlet_files, load_json, load_outlet_config  # noqa: E402

ev = load_json(ROOT / "tests" / "unit" / "fixtures" / "event_min.json")
outlets = {p.stem: load_json(p) for p in iter_outlet_files()}
cfg = {o["id"]: o for o in load_outlet_config()}
health = load_json(STATE_DIR / "source-health.json", {"outlets": {}})["outlets"]
ev["derived"] = derive_event(ev, outlets, cfg, health)
dump_json(ROOT / "site" / "src" / "generated" / "sample-event.json", ev)
print("sample-event.json 생성")
