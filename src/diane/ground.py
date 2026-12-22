"""Ground that Diane watches herself ([watch.ground]): the strip just inside an entrance, where Sara's motion is left
out because a road runs behind it.

A camera that looks out through a gate sees the road too, and in the picture the road lies right above the ground
inside. Sara's motion works on parts of the picture, so what keeps the road out (`--motion-ignore`) keeps out a car
that has come in and waits just inside the gate as well: at the first site one stood there for 108 s before the first
motion of its event. In or out is told by where a thing stands, not by where it is in the picture: the feet of a
person, the wheels of a car (the middle of its box's lower edge) are on the ground inside, or they are not. Measured
there on two months of a gate detector's pictures and on 26 hours of the camera: of 110 cyclists on the road none had
its wheels below 0.297 of the picture's height, and nor had any of 41 cars that drove past; the ground inside begins
there. In the 26 hours three things stood on it, the three cars that came in or left, and nothing else.

People and vehicles can have a border each. On the first afternoon the owner got out of the car just inside, stood
beside the gate post and waved, and was no event: the feet were at 0.294 to 0.304, on the border. A person who stands
there is inside all the same, for beside the post runs a wall that hides the feet of whoever is behind it: in the two
months nobody outside came lower than 0.264 there, and whoever got out of a car inside stood at 0.278 or lower. The
cars on the road show their wheels there at 0.291 to 0.295 (17 in the 26 hours), so theirs stays where it was. In the
opening itself walkers outside came down to 0.297, and from 0.298 on everyone was inside (24 pictures looked at one
by one): 0.299 for people there.

So every few seconds the general model looks at that part of the newest picture (a still from Sara, the free local
models). Two pictures running with a person or a vehicle that stands on the ground begin an event of the camera
(`found_by` "ground"), which goes the way of Sara's own (watch.Diane.ground_watch). What stays outside is no event, and
is left out of the evidence of the camera's other events too (outside)."""
from __future__ import annotations

from .detector import FIRST_NAMES, whole

EVERY_S = 3.0         # a look at the ground this often (at the first site 0.2 s of a core for one, most of it Sara's:
                      # she decodes from the key picture to now)
SURE_S = 1.0          # and this soon after one that saw something for the first time: two pictures make an event
PAIR_S = 8.0          # ... when they are no more than this apart (a busy computer looks later)
SLOW = 4              # a computer that is slow to look rests this many times as long as its look took
GONE_S = 10.0         # not seen for this long: it is gone (a person can stand behind a tree or a car for a moment)
CONF = 0.5            # the general model's confidence from which a thing counts
UP, SIDE, DOWN = 0.24, 0.04, 0.02      # the part of the picture that is looked at: the ground and this much around it
                      # (a thing stands on the ground and reaches up out of it)

Point = tuple[float, float]
Ground = dict[str, list[Point]]        # what stands -> the corners of its ground: "person", "vehicle"


def polygon(value) -> list[Point]:
    """The corners of a stretch of ground: "0.66,0.30 0.98,0.30 0.98,0.40 0.66,0.40", or a list of pairs; parts of
    the picture's width and height from its top left. ValueError when it is none."""
    pairs = [p.split(",") for p in value.split()] if isinstance(value, str) else list(value)
    pts = [(float(x), float(y)) for x, y in pairs]
    if len(pts) < 3 or not all(0 <= v <= 1 for p in pts for v in p):
        raise ValueError("a stretch of ground has three corners or more, each x,y from 0 to 1")
    return pts


def grounds(value) -> Ground:
    """A camera's ground: one stretch for people and vehicles alike (polygon), or {"person": ..., "vehicle": ...}, a
    stretch for each (one of them alone: only that kind is watched). ValueError when it is none."""
    if not isinstance(value, dict):
        return dict.fromkeys(FIRST_NAMES, polygon(value))
    if not value or set(value) - set(FIRST_NAMES):
        raise ValueError(f"a ground of its own is given for {' and '.join(FIRST_NAMES)}, not for "
                         f"{', '.join(sorted(set(value) - set(FIRST_NAMES))) or 'nothing'}")
    return {kind: polygon(v) for kind, v in value.items()}


def kind_of(name: str) -> str | None:
    """A detector's name as "person" or "vehicle"; None: neither."""
    return next((k for k, names in FIRST_NAMES.items() if name in names), None)


def stands(ground: list[Point], box) -> bool:
    """Whether what the box (x, y, w, h) holds stands on the ground: the middle of its lower edge lies on it."""
    x, y = box[0] + box[2] / 2, box[1] + box[3]
    on = False
    for (x0, y0), (x1, y1) in zip(ground, ground[1:] + ground[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            on = not on
    return on


def around(ground: Ground) -> tuple[float, float, float, float]:
    """The part of the picture (x, y, w, h) that is looked at for this ground."""
    xs, ys = ([p[i] for corners in ground.values() for p in corners] for i in (0, 1))
    x0, y0 = max(0.0, min(xs) - SIDE), max(0.0, min(ys) - UP)
    x1, y1 = min(1.0, max(xs) + SIDE), min(1.0, max(ys) + DOWN)
    return round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)


def standing(dets: list[dict], ground: Ground, part) -> dict[str, dict]:
    """Of a detector's findings in that part of the picture, the surest person and the surest vehicle that stand on
    the ground: {kind: {"name", "conf", "box"}}, the boxes as parts of the whole picture."""
    out: dict[str, dict] = {}
    for d in dets:
        kind = kind_of(d["name"])
        if kind not in ground or d["conf"] < CONF or whole(d["box"]):
            continue
        x, y, w, h = d["box"]
        box = [round(part[0] + x * part[2], 4), round(part[1] + y * part[3], 4), round(w * part[2], 4),
               round(h * part[3], 4)]
        if stands(ground[kind], box) and d["conf"] > out.get(kind, {"conf": 0})["conf"]:
            out[kind] = {"name": d["name"], "conf": d["conf"], "box": box}
    return out


def outside(name: str, boxes: list, ground: Ground, ignored: list) -> bool:
    """Whether a thing of that name, seen at these places, never came in: it stood in what Sara leaves out (the
    camera's motion_ignore regions: the road) each time, and never on its ground inside (what is neither a person nor
    a vehicle: on none)."""
    kind = kind_of(name)
    inside = [ground[kind]] if kind in ground else list(ground.values())

    def there(b):
        x, y = b[0] + b[2] / 2, b[1] + b[3]
        return any(q[0] <= x <= q[0] + q[2] and q[1] <= y <= q[1] + q[3] for q in ignored)
    return all(there(b) and not any(stands(g, b) for g in inside) for b in boxes)


PASSED_S = 3.0      # a vehicle that comes in or leaves is in motion before the camera for longer than this


def passed(still: list[dict], tracks: list[dict], ground: Ground, ignored: list) -> bool:
    """Whether a look had a vehicle on the road alone: in its still outside, and no person or vehicle inside, neither
    there nor followed by a tracker. At the first site a car that drove by was in one key picture, too short for the
    trackers, and the observer, who sees a car between the posts of a gate, called it one that came in or left; told
    in words where it stood it did so as often (10 of 20, 11 of 20). Of the 29 looks in five days with a vehicle
    outside alone, 26 were cars passing by, 24 of them 2 s or shorter; the two that did come in took 7 and 11 s."""
    found = [d for d in still if kind_of(d["name"]) and not d.get("fixed")]
    out = [d for d in found if outside(d["name"], [d["box"]], ground, ignored)]
    return (any(kind_of(d["name"]) == "vehicle" for d in out) and len(out) == len(found)
            and all(outside(t["name"], track_boxes(t), ground, ignored)
                    for t in tracks if kind_of(t["name"]) and t.get("alive", True)))


def track_boxes(t: dict) -> list:
    """The places a track is known at: its first, its last and its best."""
    return [t["first"], t["last"]] + ([t["best"]["box"]] if (t.get("best") or {}).get("box") else [])


class Watch:
    """What stands on one camera's ground, from look to look: a person and a vehicle each on their own (someone who
    gets out of the car that waits is news)."""

    def __init__(self, ground: Ground):
        self.ground = ground
        self.part = around(ground)
        self.first: dict[str, tuple[float, dict]] = {}     # kind -> seen in one picture so far: (when, what)
        self.here: dict[str, dict] = {}                    # kind -> {"from", "last", "box"}: an event that goes on

    def see(self, t: float, found: dict[str, dict]) -> tuple[dict[str, dict], dict[str, dict]]:
        """A look at moment t: what begins now and what is over, each {kind: {"from", "last", "name", "conf",
        "box"}}."""
        begins, over = {}, {}
        for kind, d in found.items():
            if kind in self.here:
                self.here[kind].update(d, last=t)
            elif kind in self.first and 0 < t - self.first[kind][0] <= PAIR_S:
                begins[kind] = self.here[kind] = {**d, "from": self.first.pop(kind)[0], "last": t}
            else:
                self.first[kind] = (t, d)
        for kind in list(self.first):
            if kind not in found:
                del self.first[kind]
        for kind, h in list(self.here.items()):
            if t - h["last"] > GONE_S:
                over[kind] = self.here.pop(kind)
        return begins, over

    def wait(self, took: float = 0.0) -> float:
        """How long until the next look, after one that took this long by itself. What was seen for the first time is
        asked for again at once on a slow computer too: a rest between the two pictures would be longer than PAIR_S,
        and nothing there would ever be an event."""
        return SURE_S if self.first else max(EVERY_S, SLOW * took)
