"""The observer: Diane's first look. A small, fast model judges one motion event (or a burst of them) from Sara's
pictures; what matters goes on to the operator (src/diane/operator.py)."""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel

from . import config, llm, sara
from .policy import owner_text, parse_region, region_text, severity_guide, site_orders

log = logging.getLogger("diane")

WHAT = Literal["person", "vehicle", "animal", "bird", "cat_or_dog", "light_change", "shadow", "weather",
               "insect_or_spider", "plants_wind", "screen_or_lamp", "camera_problem", "nothing_visible", "other"]


class Verdict(BaseModel):
    real: bool          # something that matters to a person moved or appeared (not light, shadow, noise)
    what: WHAT
    label: str          # short, in the site's language: "3 wild boars", "1 staff member", "light change"
    count: int          # how many of the thing (0 when nothing real)
    severity: int       # 0 to 3, by the severity guide
    confidence: float   # 0 to 1
    escalate: bool      # true when the operator should look (unsure and it could matter, or severity 3)
    reason: str         # one short sentence, in the site's language: what in the pictures says so (last: what stands
                        # before it is acted on while it is still being written, Answer)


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
- Count the different ones you can see, in all the pictures together (count). Who is far away in one still and close
  before the camera in another (large, blurred, dark against the light), or goes out and comes back, is one: count a
  second only when one still shows both, or when their clothes or hair plainly differ. Name animals as precisely as
  the pictures allow.
- The local object models' findings (given as text) are hints, not facts: they find many real things, but at night
  they give wrong names (a cat called "rat", a planter called "potted plant", fixed objects called "toilet") and boxes
  over the whole picture. A track that moved, or one that stayed where it was and stirred (the picture changed
  under its box: an animal eating, a bird preening, a person at a desk), where the pictures show a thing supports
  it; the name comes from what you see. What stood still with nothing changing under it did not move.
  A thing they did not find can still be there (small, far, dark).
- what=vehicle is everything people drive or ride: a car, a van, a lorry, a tractor or another machine, a motorcycle,
  a bicycle.
- A vehicle's direction: read it first from where it goes and whether it grows or shrinks in the pictures (the
  trackers' lines say from where to where, and whether its box grew: it came nearer, or shrank: it went away). The
  colour or brightness of its lamps alone does not tell front from back: in a black-and-white picture tail lights
  are as white as headlights. At night, when only lights are seen, follow the lights in the same way: growing and
  coming nearer, or shrinking and going away; a beam that lights the ground ahead of the car is a headlight's.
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


def _no_region(group: dict) -> str:
    """An event without a region: found by sizes alone, or (an early look, watch.Diane.early) one that began by
    sizes and that a key picture showed since: Sara tells its region at its end."""
    return "none (sizes alone)" if not {"pictures", "both"} & set(group["found_by"]) else "not known yet"


def describe(camera: str, cam_info: dict, group: dict, policy_cam: dict, sheet: Path | None, zoom: Path | None) -> list:
    t0 = group["t_from"]
    when = time.strftime("%Y-%m-%d %H:%M:%S (%A)", time.localtime(t0))
    lines = [
        f"Camera: {camera}" + (f" ({cam_info.get('name')})" if cam_info.get("name") else ""),
        f"What it shows (owner's words): {cam_info.get('description') or 'not given'}",
        f"Local time: {when}",
        f"Event: {group['events']} motion record(s) over {max(0.0, group['t_to'] - t0):.1f} s; found by "
        f"{', '.join(sorted(group['found_by'])) or 'unknown'}; largest size ratio {group['peak_ratio'] or 'n/a'}; "
        f"key pictures that changed: {group['key_pictures']}; region {group.get('region') or _no_region(group)}.",
        *(["The event still goes on: the pictures are of its beginning, up to now. Judge what they show so far."]
          if group.get("going_on") else []),
        *([f"Found by Diane's own watch of the ground just inside this camera's entrance, not by motion: "
           f"{group['ground']} stands on it (feet or wheels on the ground inside). What stays outside, passing on the "
           f"road behind it, is not this event and not this site's: judge what is inside. The camera looks out "
           f"through the entrance, so a vehicle that stands there tells its direction without moving: its front "
           f"towards the camera, it has come in; its back towards the camera, it is leaving. Say which."]
          if group.get("ground") else []),
        "",
        "Severity guide for this camera:",
        severity_guide(policy_cam),
    ]
    notes = owner_text(camera, t0, mark=False)
    if notes:
        lines += [notes]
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
    # The language once more, as the last words before the answer: named only in the site's notes far above, the
    # reason came in English beside a label in the site's language in 3.6 % of the first site's looks (79 of 2,198).
    content.append({"type": "text", "text": "What happened in this event, and how much does it matter? Write label "
                                            f"and reason in {config.current().language_name}."})
    return content


# Languages written in a script of their own: a text with no letter of it is not in the language.
SCRIPTS = {"ko": "\uac00-\ud7a3", "ja": "\u3040-\u30ff\u4e00-\u9fff", "zh": "\u4e00-\u9fff",
           "ru": "\u0400-\u04ff", "uk": "\u0400-\u04ff", "el": "\u0370-\u03ff", "ar": "\u0600-\u06ff",
           "he": "\u0590-\u05ff", "hi": "\u0900-\u097f", "th": "\u0e00-\u0e7f"}


def in_language(text: str, code: str) -> bool:
    """False when the language has a script of its own and the text has no letter of it. A language in Latin
    letters cannot be told this way: True."""
    chars = SCRIPTS.get(code)
    return not chars or not text.strip() or bool(re.search(f"[{chars}]", text))


JUDGEMENT = ("real", "what", "label", "count", "severity", "confidence", "escalate")   # acted on; the reason comes after
# With [watch] verdict_at_once. Asked again with these words, 28 kept looks of the first site gave the same verdicts in
# 3.55 s instead of 4.19 (middle), the slowest in 4.3 instead of 6.2: the model thought in 517 tokens instead of 696.
BRIEF = ("\n\nSomebody waits for this answer, and every second counts. Look at the pictures, decide, and answer: think in "
         "one or two short sentences at most, without going through the rules or weighing the wording of the label.")


def bounded(v: Verdict) -> Verdict:
    v.severity = max(0, min(3, int(v.severity)))
    v.confidence = max(0.0, min(1.0, float(v.confidence)))
    if not v.real:
        v.severity = 0
    return v


class Answer:
    """The observer's answer. at_once: it can be used from the moment its judgement stands in it, while its reason is
    still being written (0.6 s sooner on the first site): `v` is then without a reason, and rest() waits for the whole.
    Else `v` and `r` are whole from the start. Raises what judge() raises when no judgement came."""

    def __init__(self, judge, model: llm.Model, content: list, at_once: bool = False):
        self.whole, self.error, self.t0 = None, None, time.monotonic()
        if not at_once:
            self.whole = self.v, self.r = judge(model, content)
            return
        self.v = None
        self.there, self.done = threading.Event(), threading.Event()

        def soon(fields: dict) -> None:
            if self.v is None and all(k in fields for k in JUDGEMENT):
                judged = {k: fields[k] for k in JUDGEMENT}
                if judged["what"] not in get_args(WHAT):    # a word of its own ("fixed_object"): Claude Code asks again
                    judged["what"] = "other" if judged["real"] else "nothing_visible"
                self.v = bounded(llm.without_markup(Verdict(**judged, reason="")))
                self.r = llm.Reply(self.v, llm.Usage(), 0.0, int((time.monotonic() - self.t0) * 1000), model.name)
                self.there.set()

        def run() -> None:
            try:
                self.whole = judge(model, content, soon)
            except Exception as e:
                self.error = e
            finally:
                self.done.set()
                self.there.set()
        threading.Thread(target=run, name="observer", daemon=True).start()
        self.there.wait()
        if self.v is None:
            if self.error is not None:
                raise self.error
            self.v, self.r = self.whole

    @property
    def early(self) -> bool:
        """Whether `v` is the judgement alone."""
        return self.whole is None or self.v is not self.whole[0]

    def rest(self) -> tuple[Verdict, llm.Reply] | None:
        """The whole answer; None when it broke off after its judgement."""
        if self.whole is None:
            self.done.wait()
        return self.whole


def judge(model: llm.Model, content: list, soon=None) -> tuple[Verdict, llm.Reply]:
    """The observer's verdict on one event (any provider: src/diane/llm.py). What the observer reads is English
    (the rules, the local models' lines, often the camera's notes), and its reason came in English beside a label
    in the site's language: in 23 of 326 looks of the first site's midday, in 3 with the language named as the
    last words of the question (describe). For those the same answer is asked for once more in the language: its
    label and reason are taken, the judgement stays the first one's."""
    system = SYSTEM + "\n" + site_orders() + (BRIEF if soon else "")
    reply = model.ask(system, content, Verdict, **({"soon": soon} if soon else {}))
    v = reply.parsed
    s = config.current()
    if not in_language(v.reason, s.language):
        try:
            again = model.ask(SYSTEM + "\n" + site_orders(), content + [llm.text(
                f"Your answer was: {v.model_dump_json()}\nIts reason is not in {s.language_name}. Give the same "
                f"answer again, every field as it is, with label and reason written in {s.language_name}.")], Verdict)
            if in_language(again.parsed.reason, s.language):
                v.label, v.reason = again.parsed.label, again.parsed.reason
            reply.cost += again.cost
            reply.ms += again.ms
            reply.usage = reply.usage + again.usage
        except Exception as e:          # the first answer stands
            log.info("observer: no second answer in %s (%s)", s.language_name, str(e)[:120])
    return bounded(v), reply


def merge(camera: str, rows: list[dict]) -> dict:
    """Events of one camera close together, looked at as one: their stretch, the smallest region of the last
    event that had one (where the thing was last seen whole)."""
    g = {"camera": camera, "events": len(rows), "ids": [r["id"] for r in rows],
         "t_from": min(r["t_from"] for r in rows), "t_to": max(r["t_to"] for r in rows),
         "found_by": {r["found_by"] for r in rows if r.get("found_by")},
         "peak_ratio": max((r["peak_ratio"] for r in rows if r.get("peak_ratio")), default=None),
         "key_pictures": sum(r.get("key_pictures") or 0 for r in rows), "region": None, "region_at": None,
         # an early look (watch.Diane.early), unless the whole event waits in the same group
         "going_on": any(r.get("early") for r in rows) and not any(r.get("after_early") for r in rows),
         # a look at a lamp that came into the dark (watch.Diane.lamp_watch): its pictures begin here, not at the
         # event's begin
         "since": max(r.get("since") or r["t_from"] for r in rows) if all(r.get("since") for r in rows) else None,
         # what stands on the ground that Diane watches herself (watch.Diane.ground_watch): "a person, a vehicle"
         "ground": next((r["ground"] for r in rows if r.get("ground")), None)}
    with_region = [r for r in rows if r.get("region") and r.get("region_at")]
    if with_region:
        last = max(with_region, key=lambda r: r["region_at"])
        g["region"] = region_text(parse_region(last["region"]))
        g["region_at"] = last["region_at"]
    else:                           # no region yet: the key picture that showed it, for the still (Diane.early)
        g["region_at"] = max((r["region_at"] for r in rows if r.get("region_at")), default=None)
    return g
