"""One real first look (Haiku) on events a dry run kept, through Diane's own code: try_triage.py DATA_DIR EVENT_ID ..."""
import json, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path.home() / "diane"))
import anthropic
from diane import config
from diane.triage import describe, judge, merge
from diane.policy import Policy
from diane.detector import split_by_region, summary, track_summary

D = Path(sys.argv[1]); ids = [int(x) for x in sys.argv[2:]]
db = sqlite3.connect(D / "ledger.sqlite3"); db.row_factory = sqlite3.Row
client = anthropic.Anthropic(); pol = Policy.load(); s = config.Settings.load()
for eid in ids:
    ev = dict(db.execute("select * from events where id=?", (eid,)).fetchone())
    det = dict(db.execute("select * from detections where event_id=?", (eid,)).fetchone())
    cam = ev["camera"]; g = merge(cam, [ev])
    stem = Path(det["full"]).with_name(f"e{eid}")
    sheet, zoom = Path(f"{stem}-sheet.jpg"), Path(f"{stem}-zoom.jpg")
    tr = json.loads(det["tracks"] or "{}")
    lines = ["Local object models (free, on this computer; good by day, weaker on small things in night pictures):",
             f"- site model, full picture: inside the region: {summary(json.loads(det['inside']))}; elsewhere: {summary(json.loads(det['outside']))}"]
    for k, name in (("general", "YOLO26x (COCO)"), ("open", "YOLOE-26x looking for this camera's words")):
        if tr.get(k):
            lines.append(f"- {name}, tracking a clip of the event: {track_summary(tr[k]['tracks'], g['region'], tr[k]['frames'])}")
    content = describe(cam, {}, g, pol.camera(cam), sheet if sheet.exists() else None, zoom if zoom.exists() else None)
    content.insert(1, {"type": "text", "text": "\n".join(lines)})
    v, usage, ms = judge(client, s.triage_model, s.triage_effort, content)
    cost = config.cost_usd(s.triage_model, usage)
    print(f"event {eid} {cam}: real={v.real} sev={v.severity} conf={v.confidence:.2f} what={v.what} label={v.label!r}")
    print(f"   reason: {v.reason}")
    print(f"   {usage.input_tokens} in / {usage.output_tokens} out, {ms} ms, ${cost:.5f}")
