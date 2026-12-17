"""One real first look on events Diane already looked at, through Diane's own code, with the settings' observer model or
another one: a way to try a new provider or a local model on the site's own events before switching.

    venv/bin/python tools/try_observer.py [--data DIR] [--provider anthropic|openai|claude-code] [--model ID] [--base-url URL]
                                        [--api-key-env NAME] [--json-mode schema|object|prompt] EVENT_ID ...

e.g. a local model behind Ollama:  --provider openai --base-url http://localhost:11434/v1 --model qwen2.5vl:7b
"""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("ids", nargs="+", type=int)
ap.add_argument("--data", help="Diane's data folder (default: the settings')")
ap.add_argument("--provider")
ap.add_argument("--model")
ap.add_argument("--base-url")
ap.add_argument("--api-key-env")
ap.add_argument("--json-mode")
a = ap.parse_args()
if a.data:
    os.environ["DIANE_DATA"] = a.data

from diane import config, llm  # noqa: E402
from diane.detector import summary, track_summary  # noqa: E402
from diane.policy import Policy  # noqa: E402
from diane.observer import describe, judge, merge  # noqa: E402

s = config.current()
cfg = dict(s.observer)
if a.provider or a.model:
    cfg = {"provider": a.provider or "anthropic", "model": a.model or cfg["model"]}
for key, val in (("base_url", a.base_url), ("api_key_env", a.api_key_env), ("json_mode", a.json_mode)):
    if val:
        cfg[key] = val
model = llm.Model(cfg)
db = sqlite3.connect(config.DATA / "ledger.sqlite3")
db.row_factory = sqlite3.Row
pol = Policy.load()
for eid in a.ids:
    ev = dict(db.execute("select * from events where id=?", (eid,)).fetchone())
    det = dict(db.execute("select * from detections where event_id=?", (eid,)).fetchone())
    cam = ev["camera"]
    g = merge(cam, [ev])
    stem = Path(det["full"]).with_name(f"e{eid}")
    sheet, zoom = Path(f"{stem}-sheet.jpg"), Path(f"{stem}-zoom.jpg")
    tr = json.loads(det["tracks"] or "{}")
    lines = ["Local object models (free, on this computer; good by day, weaker on small things in night pictures):",
             f"- full picture: inside the region: {summary(json.loads(det['inside']))}; "
             f"elsewhere: {summary(json.loads(det['outside']))}"]
    for k, name in (("general", "YOLO26x (COCO)"), ("open", "YOLOE-26x looking for this camera's words")):
        if tr.get(k):
            lines.append(f"- {name}, tracking a clip of the event: "
                         f"{track_summary(tr[k]['tracks'], g['region'], tr[k]['frames'])}")
    content = describe(cam, {}, g, pol.camera(cam), sheet if sheet.exists() else None, zoom if zoom.exists() else None)
    content.insert(1, llm.text("\n".join(lines)))
    v, r = judge(model, content)
    print(f"event {eid} {cam}: real={v.real} sev={v.severity} conf={v.confidence:.2f} what={v.what} label={v.label!r}")
    print(f"   reason: {v.reason}")
    print(f"   {r.model}: {r.usage.input_tokens} in / {r.usage.output_tokens} out, {r.ms} ms, ${r.cost:.5f}")
