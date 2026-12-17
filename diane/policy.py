"""Each camera's policy: what Diane looks at, what it leaves out for free, and what it tells the small model.
The supervisor rewrites it; every change is in the ledger. Kept in data/policy.json (not in git: it changes)."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass

from . import config

# The owner's standing orders, in his words where he gave them (2026-12-16 night). The supervisor may add to
# the cameras' policies but does not rewrite this text; the owner does.
SITE_ORDERS = """\
Site: a château in France run as a hotel (reception, restaurant, lounge, salon, offices), with a gate on the road,
gardens, a back pond with ducks and geese, a large pond, poultry houses.
What the owner wants watched:
- Security, always: people or vehicles where they should not be, above all at night; a camera that stops working.
- The gate at night: animals pass (cats, foxes, wild boars, badgers, dogs, hawks, crows, rabbits, squirrels,
  pigeons). Wild boars at night are common here but of interest: note them for the morning report, do not wake
  anyone for them.
- The back pond: ducks and geese; mornings and evenings 50 to 80 mallards come from the large pond to eat wheat;
  they behave differently when the wheat bin is empty. A predator near the duck fence matters (last winter a fallen
  tree broke the fence and dozens of ducks, most of the females, went missing).
- The large pond: wild ducks, nutria, cormorants, herons.
- Indoors: guests and staff in public rooms by day are routine; a person indoors where no one should be at night is
  not. The cats live here.
Reports: at night (23:00-07:00) only what is urgent is told at once; everything of interest waits for the morning
report, with one or two good pictures.
"""

DEFAULT_SEVERITY = """\
0 = nothing real moved: light or IR switching, shadows, headlight glare, rain or snow, insects or spiders near the
    lens, leaves and branches, screens and lamps, compression noise.
1 = real but routine: the cats, birds, staff or guests going about by day, a car passing on the road.
2 = of interest for the morning report: wild animals (boar, fox, badger, deer, nutria, heron, cormorant, hawk), many
    ducks arriving, unusual activity, a person or vehicle at an unusual hour where people are rare.
3 = urgent, tell now: an intruder or a person where no one should be at night, a predator at the duck fence, smoke
    or fire, someone tampering with a camera.
"""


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
    "instructions": "",      # what the small model should know about this camera (written by the supervisor)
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
        return cls(json.loads(p.read_text())) if p.exists() else cls()

    def save(self) -> None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        tmp = config.DATA / "policy.json.tmp"
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")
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
        """Whether an event goes to the small model; free rules only."""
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
            if c["sizes_only"] == "drop":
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


# -- the owner's notes: facts about a camera in the owner's words (a spider on the lens, a party tonight, the ducks'
# feeding time). Kept in data/owner.json apart from the policy: the supervisor reads them and cannot change them, and
# `diane.py note` edits them while Diane runs (read again when the file changes).
_owner = {"mtime": None, "data": {}}


def owner_path():
    from . import config
    return config.DATA / "owner.json"


def owner_all() -> dict:
    p = owner_path()
    try:
        m = p.stat().st_mtime
    except FileNotFoundError:
        return {}
    if m != _owner["mtime"]:
        _owner["data"] = json.loads(p.read_text(encoding="utf-8") or "{}")
        _owner["mtime"] = m
    return _owner["data"]


def owner_notes(cam: str) -> list[str]:
    return [f"{n['since']}: {n['text']}" for n in owner_all().get(cam, []) + owner_all().get("*", [])]


def owner_text(cam: str) -> str:
    notes = owner_notes(cam)
    return ("The owner's notes about this camera (facts in his words; they override what you would guess):\n"
            + "\n".join(f"- {n}" for n in notes)) if notes else ""


def owner_set(cam: str, text: str | None = None, clear: int | None = None) -> list[dict]:
    import time as _t
    data = dict(owner_all())
    notes = list(data.get(cam, []))
    if text:
        notes.append({"since": _t.strftime("%Y-%m-%d %H:%M"), "text": text})
    if clear is not None and 1 <= clear <= len(notes):
        notes.pop(clear - 1)
    data[cam] = notes
    if not notes:
        data.pop(cam, None)
    p = owner_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return notes
