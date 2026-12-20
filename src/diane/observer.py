"""The observer: Diane's first look. A small, fast model judges one motion event (or a burst of them) from Sara's
pictures; what matters goes on to the operator (src/diane/operator.py)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import config, llm, sara
from .policy import owner_text, parse_region, region_text, severity_guide, site_orders

WHAT = Literal["person", "vehicle", "animal", "bird", "cat_or_dog", "light_change", "shadow", "weather",
               "insect_or_spider", "plants_wind", "screen_or_lamp", "camera_problem", "nothing_visible", "other"]


class Verdict(BaseModel):
    real: bool          # something that matters to a person moved or appeared (not light, shadow, noise)
    what: WHAT
    label: str          # short, in the site's language: "3 wild boars", "1 staff member", "light change"
    count: int          # how many of the thing (0 when nothing real)
    severity: int       # 0 to 3, by the severity guide
    confidence: float   # 0 to 1
    reason: str         # one short sentence, in the site's language: what in the pictures says so
    escalate: bool      # true when the operator should look (unsure and it could matter, or severity 3)


SYSTEM = """\
You are the observer, Diane's first look: a fast filter for motion events from the security cameras of one site. The
camera software (Sara) finds motion by a simple rule that cannot tell what moved: most of its events are false
(light changing, infrared switching on or off, shadows, headlight glare, rain, insects or spiders near the lens,
leaves, screens and lamps, compression noise). From the pictures you are given, say what really happened and how
much it matters by the severity guide.

Rules:
- Report only what you can see. If nothing in the pictures moved or appeared, it is not real (real=false,
  what=nothing_visible or the false cause you can see, severity 0).
- Night pictures are grey (infrared); a thing can be small and blurred: say what it most likely is and lower your
  confidence rather than guessing boldly.
- Count what you can see (count). Name animals as precisely as the pictures allow.
- The local object models' findings (given as text) are hints, not facts: they find many real things, but at night
  they give wrong names (a cat called "rat", a planter called "potted plant", fixed objects called "toilet") and boxes
  over the whole picture. A track that moved, or one that stayed where it was and stirred (the picture changed
  under its box: an animal eating, a bird preening, a person at a desk), where the pictures show a thing supports
  it; the name comes from what you see. What stood still with nothing changing under it did not move.
  A thing they did not find can still be there (small, far, dark).
- Things ON or just in front of the lens: at night the infrared lamp makes an insect, a spider, its thread or a drop
  of rain glow white and huge, blurred, often cut by the picture's edge, in one or a few pictures, not standing on the
  ground; thin bright straight or diagonal lines are threads of a web. Such a shape is never a person or an animal,
  however its blobs look like legs, a body or raised arms: what=insect_or_spider, real=false.
- A person or an animal stands on the ground at a size that fits the place (feet or paws on the ground, smaller far
  away), and usually shows in more than one picture. Severity 3 for a person needs that.
- escalate=true when severity is 3, or when you are unsure and it could be severity 2 or 3.
- label and reason short (label: a few words; reason: one sentence), in the language the site's notes name.
"""


_image = llm.image          # a picture for any provider (src/diane/llm.py turns it into that provider's form)


def pictures_dir(camera: str, t: float) -> Path:
    d = config.DATA / "pictures" / time.strftime("%Y-%m-%d", time.localtime(t)) / camera
    d.mkdir(parents=True, exist_ok=True)
    return d


def take_pictures(camera: str, group: dict, stem: str) -> tuple[Path | None, Path | None, list[str]]:
    """A sheet across the event and a still of where the key pictures changed. Missing ones are said in notes
    (memory holds the last minutes only)."""
    d = pictures_dir(camera, group["t_from"])
    notes = []
    sheet = zoom = None
    span = max(0.0, group["t_to"] - group["t_from"])
    tiles = 4 if span < 4 else 6 if span < 20 else 9
    try:
        sara.look_sheet(camera, group["t_from"] - 2, group["t_to"] + 1, d / f"{stem}-sheet.jpg", tiles=tiles)
        sheet = d / f"{stem}-sheet.jpg"
    except sara.SaraError as e:
        notes.append(f"sheet: {e.code}")
    if group.get("region") and group.get("region_at"):
        try:
            sara.look_still(camera, group["region_at"], d / f"{stem}-zoom.jpg", zoom=group["region"], width=768)
            zoom = d / f"{stem}-zoom.jpg"
        except sara.SaraError as e:
            notes.append(f"zoom: {e.code}")
    return sheet, zoom, notes


def describe(camera: str, cam_info: dict, group: dict, policy_cam: dict, sheet: Path | None, zoom: Path | None) -> list:
    t0 = group["t_from"]
    when = time.strftime("%Y-%m-%d %H:%M:%S (%A)", time.localtime(t0))
    lines = [
        f"Camera: {camera}" + (f" ({cam_info.get('name')})" if cam_info.get("name") else ""),
        f"What it shows (owner's words): {cam_info.get('description') or 'not given'}",
        f"Local time: {when}",
        f"Event: {group['events']} motion record(s) over {max(0.0, group['t_to'] - t0):.1f} s; found by "
        f"{', '.join(sorted(group['found_by'])) or 'unknown'}; largest size ratio {group['peak_ratio'] or 'n/a'}; "
        f"key pictures that changed: {group['key_pictures']}; region {group.get('region') or 'none (sizes alone)'}.",
        *(["The event still goes on: the pictures are of its beginning, up to now. Judge what they show so far."]
          if group.get("going_on") else []),
        "",
        "Severity guide for this camera:",
        severity_guide(policy_cam),
    ]
    if owner_text(camera):
        lines += [owner_text(camera)]
    if policy_cam.get("instructions"):
        lines += ["What to know about this camera:", policy_cam["instructions"]]
    content: list = [{"type": "text", "text": "\n".join(lines)}]
    if sheet:
        content += [{"type": "text", "text": "Picture 1: stills across the event, each with its time in its corner, "
                                             "row by row."}, _image(sheet)]
    if zoom:
        text = (f"Picture 2: cut out of the camera's picture at "
                f"{time.strftime('%H:%M:%S', time.localtime(group['zoom_at']))}, the moment a local tracker saw "
                f"the thing it followed best, around that thing (its path, or the place where it stayed and stirred)."
                if group.get("zoom_from") == "track" and group.get("zoom_at") else
                "Picture 2: cut out of the camera's picture at the moment the motion was found, around the thing a "
                "local tracker followed (its path, or the place where it stayed and stirred)."
                if group.get("zoom_from") == "track" else
                "Picture 2: the region where the key pictures changed, cut out of the camera's picture at that moment "
                "(a thing that moved would be inside; a light or shadow change also shows here).")
        content += [{"type": "text", "text": text}, _image(zoom)]
    content.append({"type": "text", "text": "What happened in this event, and how much does it matter?"})
    return content


def judge(model: llm.Model, content: list) -> tuple[Verdict, llm.Reply]:
    """The observer's verdict on one event (any provider: src/diane/llm.py)."""
    reply = model.ask(SYSTEM + "\n" + site_orders(), content, Verdict)
    v = reply.parsed
    v.severity = max(0, min(3, int(v.severity)))
    v.confidence = max(0.0, min(1.0, float(v.confidence)))
    if not v.real:
        v.severity = 0
    return v, reply


def merge(camera: str, rows: list[dict]) -> dict:
    """Events of one camera close together, looked at as one: their stretch, the smallest region of the last
    event that had one (where the thing was last seen whole)."""
    g = {"camera": camera, "events": len(rows), "ids": [r["id"] for r in rows],
         "t_from": min(r["t_from"] for r in rows), "t_to": max(r["t_to"] for r in rows),
         "found_by": {r["found_by"] for r in rows if r.get("found_by")},
         "peak_ratio": max((r["peak_ratio"] for r in rows if r.get("peak_ratio")), default=None),
         "key_pictures": sum(r.get("key_pictures") or 0 for r in rows), "region": None, "region_at": None,
         # an early look (watch.Diane.early), unless the whole event waits in the same group
         "going_on": any(r.get("early") for r in rows) and not any(r.get("after_early") for r in rows)}
    with_region = [r for r in rows if r.get("region") and r.get("region_at")]
    if with_region:
        last = max(with_region, key=lambda r: r["region_at"])
        g["region"] = region_text(parse_region(last["region"]))
        g["region_at"] = last["region_at"]
    return g
