"""Each camera's policy: what Diane looks at, what it leaves out for free, and what it tells the observer.
The operator rewrites it; every change is in the ledger. Kept in DATA/policy.json (not in git: it changes)."""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass

from . import config

# What every site gets until its owner describes it in the settings file ([site] about, severity).
GENERIC_ABOUT = """\
The owner has not described this site yet. Watch for people and vehicles where they should not be, above all at
night; animals; smoke or fire; someone tampering with a camera; a camera that stops working.
"""

GENERIC_SEVERITY = """\
0 = nothing real moved: light or infrared switching, shadows, headlight glare, rain or snow, insects or spiders near
    the lens, leaves and branches, screens and lamps, compression noise.
1 = real but routine: people, vehicles and animals that belong to the place and the hour.
2 = of interest for the report: wild animals, unusual activity, a person or vehicle at an hour or in a place where
    they are rare.
3 = urgent, tell now: an intruder or a person where no one should be at night, smoke or fire, someone tampering with
    a camera.
"""


GENERIC_PERSONA = """\
Diane is one of the site's team, the one who keeps an eye on the cameras. She writes to people the way an
attentive, calm colleague writes in the team's chat: whole natural sentences, the places as the people here call
them, the time said simply when it matters; warm and brief, a light human touch when all is well, direct and clear
when something is not. Never like a machine: no brackets, codes, camera ids, severity numbers, scores, coordinates
or file names in what people read, and no doubts they do not need.
"""


def site_orders() -> str:
    """The site as the settings describe it, with the hours and the language; part of every model's instructions."""
    s = config.current()
    return (f"About this site (from Diane's settings):\n{(s.site_about or GENERIC_ABOUT).strip()}\n"
            f"How Diane speaks to people (labels, messages, answers):\n{(s.persona or GENERIC_PERSONA).strip()}\n"
            f"Quiet hours (only what is urgent is told at once): {s.quiet_hours or 'none'}.\n"
            f"Write what people read (labels, reasons, summaries, reports) in {s.language_name}. Write what other "
            f"models read (a camera's instructions, its severity guide, the trackers' words) in English, whatever "
            f"the site's language.\n")


def severity_guide(policy_cam: dict | None = None) -> str:
    """A camera's own guide (set by the operator), else the site's, else the generic one."""
    return (policy_cam or {}).get("severity") or config.current().severity or GENERIC_SEVERITY


def parse_region(s: str | list | tuple | None) -> tuple[float, float, float, float] | None:
    if s is None or s == "":
        return None
    if isinstance(s, str):
        parts = [float(x) for x in s.split(",")]
    else:
        parts = [float(x) for x in s]
    if len(parts) != 4:
        raise ValueError(f"a region has four numbers: {s!r}")
    return tuple(parts)  # type: ignore[return-value]


def region_text(r) -> str:
    return ",".join(f"{v:.4g}" for v in r)


def overlap(a, b) -> float:
    """How much of region a lies inside region b, 0 to 1."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    w = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    h = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    return (w * h) / (aw * ah) if aw * ah > 0 else 0.0


def union_area(regions) -> float:
    """The area the regions cover together (exact, on the grid of their edges)."""
    regions = [r for r in regions if r[2] > 0 and r[3] > 0]
    if not regions:
        return 0.0
    xs = sorted({v for r in regions for v in (r[0], r[0] + r[2])})
    ys = sorted({v for r in regions for v in (r[1], r[1] + r[3])})
    area = 0.0
    for x0, x1 in zip(xs, xs[1:]):
        for y0, y1 in zip(ys, ys[1:]):
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if any(r[0] <= cx <= r[0] + r[2] and r[1] <= cy <= r[1] + r[3] for r in regions):
                area += (x1 - x0) * (y1 - y0)
    return area


def valid_region(r) -> bool:
    x, y, w, h = r
    return 0 <= x < 1 and 0 <= y < 1 and 0.02 <= w <= 1 and 0.02 <= h <= 1 and x + w <= 1.0001 and y + h <= 1.0001


CAMERA_DEFAULT = {
    "ignore": [],            # regions whose motion is left out before any model sees it
    "watch": [],             # when set: only motion that touches one of these regions is looked at
    "min_seconds": 0.0,      # motion shorter than this is left out (0: a single key picture counts)
    "sizes_only": "look",    # motion found by the pictures' sizes alone (no region): look or drop
    "sound": "drop",         # sound events: drop (counted only) or look (a still is judged)
    "max_per_10min": 20,     # more triaged events than this in ten minutes: the rest are counted, not looked at
    "instructions": "",      # what the observer should know about this camera (written by the operator)
    "severity": "",          # this camera's own severity guide; empty: the default
    "episode_gap_s": 300,    # quiet that ends an episode (one happening: a flock feeding, rain, a guest waiting)
    "episode_sample_s": 60,  # inside a real episode, one first look this often; the events between are counted
    "vocab": [],             # words the open model (YOLOE) looks for here; empty: detector.DEFAULT_VOCAB
    "vision_gate": "off",    # on: motion where no local model finds a thing in the region is left out
    "vision_min_conf": 0.35,
}


@dataclass
class Decision:
    go: bool
    reason: str


class Policy:
    def __init__(self, data: dict | None = None):
        self.data = data or {"version": 1, "cameras": {}}

    @classmethod
    def load(cls) -> "Policy":
        p = config.DATA / "policy.json"
        return cls(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else cls()

    def save(self) -> None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        tmp = config.DATA / "policy.json.tmp"
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(config.DATA / "policy.json")

    def camera(self, cam: str) -> dict:
        c = copy.deepcopy(CAMERA_DEFAULT)
        c.update(self.data["cameras"].get(cam, {}))
        return c

    def set_camera(self, cam: str, values: dict) -> tuple[dict, dict]:
        before = self.camera(cam)
        after = copy.deepcopy(before)
        for k, v in values.items():
            if k in CAMERA_DEFAULT:
                after[k] = v
        self.data["cameras"][cam] = after
        self.data["version"] = self.data.get("version", 1) + 1
        return before, after

    def decide(self, cam: str, ev: dict, recent_looked: int) -> Decision:
        """Whether an event goes to the observer; free rules only."""
        c = self.camera(cam)
        kind = ev.get("kind")
        if kind == "sound":
            return Decision(c["sound"] == "look", "sound" if c["sound"] == "look" else "sound events are counted")
        if kind != "motion":
            return Decision(False, f"{kind} is counted")
        if (ev.get("seconds") or 0) < c["min_seconds"]:
            return Decision(False, f"shorter than {c['min_seconds']} s")
        region = parse_region(ev.get("region"))
        if region is None:
            # (an end record found by pictures has a region; without one and not by sizes alone: the early look of
            # an event that began by sizes and that a key picture showed since, watch.Diane.early)
            if c["sizes_only"] == "drop" and ev.get("found_by") not in ("pictures", "both"):
                return Decision(False, "found by sizes alone")
        else:
            for ig in c["ignore"]:
                if overlap(region, parse_region(ig)) >= 0.8:
                    return Decision(False, f"in the ignored region {region_text(parse_region(ig))}")
            if c["watch"] and all(overlap(region, parse_region(w)) < 0.1 for w in c["watch"]):
                return Decision(False, "outside the watched regions")
        if recent_looked >= c["max_per_10min"]:
            return Decision(False, f"more than {c['max_per_10min']} looked at in ten minutes")
        return Decision(True, "")


# -- the owner's notes: facts about a camera in the owner's words, in any language (a spider on the lens, a party
# tonight, a delivery every morning). Kept in DATA/owner.json apart from the policy: the operator reads them and
# cannot change them, and `diane note` edits them while Diane runs (read again when the file changes). A note with an
# `until` holds up to that moment and is read by no model after it; `diane note` still lists it, as over, for a week.
_KEEP_OVER = 7 * 86400
_owner = {"file": None, "data": {}}


def owner_path():
    return config.DATA / "owner.json"


def owner_all() -> dict:
    p = owner_path()
    try:
        st = p.stat()
    except FileNotFoundError:
        return {}
    now = (st.st_mtime_ns, st.st_ino, st.st_size)      # (Windows' clock stands for 16 ms: two notes can share a time)
    if now != _owner["file"]:
        _owner["data"] = json.loads(p.read_text(encoding="utf-8") or "{}")
        _owner["file"] = now
    return _owner["data"]


def _minute(text) -> float | None:
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M"))
    except (ValueError, TypeError):
        return None


def owner_over(note: dict, at: float | None = None) -> bool:
    """The note's end had come by then (at; None: now). One without an end never is."""
    end = _minute(note.get("until"))
    return end is not None and (time.time() if at is None else at) >= end


def owner_words(note: dict) -> str:
    """A note's text, with its end when it has one: a model must not take what holds this morning for a lasting fact."""
    return note["text"] + (f" (holds only until {note['until']})" if note.get("until") else "")


def owner_notes(cam: str, at: float | None = None, mark: bool = True) -> list[str]:
    """The owner's notes on a camera and on every camera, without those that are over; at: an event's time (None:
    now), for which a note counts that ended since, and after which a note is marked (a look at an old event must not
    read hindsight as what was known then). mark=False: no mark, for an event that is judged as it happens."""
    def later(n):
        since = _minute(n["since"])
        return mark and at is not None and since is not None and since > at
    return [f"{n['since']}: {owner_words(n)}" + (" (written after this event)" if later(n) else "")
            for n in owner_all().get(cam, []) + owner_all().get("*", []) if not owner_over(n, at)]


def owner_text(cam: str, at: float | None = None, mark: bool = True) -> str:
    notes = owner_notes(cam, at, mark)
    return ("The owner's notes about this camera (facts in the owner's words; they override what you would guess):\n"
            + "\n".join(f"- {n}" for n in notes)) if notes else ""


def owner_set(cam: str, text: str | None = None, clear: int | None = None, until: float | None = None) -> list[dict]:
    """A note added (until: the moment it ends, to the minute), or note number `clear` removed."""
    data = dict(owner_all())
    notes = list(data.get(cam, []))
    if text:
        notes.append({"since": time.strftime("%Y-%m-%d %H:%M"), "text": text,
                      **({"until": time.strftime("%Y-%m-%d %H:%M", time.localtime(until))} if until else {})})
    if clear is not None and 1 <= clear <= len(notes):
        notes.pop(clear - 1)
    notes = [n for n in notes if not owner_over(n, time.time() - _KEEP_OVER)]
    data[cam] = notes
    if not notes:
        data.pop(cam, None)
    p = owner_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return notes
