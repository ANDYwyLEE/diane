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
GONE_S = 10.0         # not seen for this long: it is gone (a person can stand behind a tree or a car for a moment)
CONF = 0.5            # the general model's confidence from which a thing counts
UP, SIDE, DOWN = 0.24, 0.04, 0.02      # the part of the picture that is looked at: the ground and this much around it
                      # (a thing stands on the ground and reaches up out of it)

Point = tuple[float, float]


def polygon(value) -> list[Point]:
    """The corners of a stretch of ground: "0.66,0.30 0.98,0.30 0.98,0.40 0.66,0.40", or a list of pairs; parts of
    the picture's width and height from its top left. ValueError when it is none."""
    pairs = [p.split(",") for p in value.split()] if isinstance(value, str) else list(value)
    pts = [(float(x), float(y)) for x, y in pairs]
    if len(pts) < 3 or not all(0 <= v <= 1 for p in pts for v in p):
        raise ValueError("a stretch of ground has three corners or more, each x,y from 0 to 1")
    return pts


def stands(ground: list[Point], box) -> bool:
    """Whether what the box (x, y, w, h) holds stands on the ground: the middle of its lower edge lies on it."""
    x, y = box[0] + box[2] / 2, box[1] + box[3]
    on = False
    for (x0, y0), (x1, y1) in zip(ground, ground[1:] + ground[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            on = not on
    return on


def around(ground: list[Point]) -> tuple[float, float, float, float]:
    """The part of the picture (x, y, w, h) that is looked at for this ground."""
    xs, ys = [p[0] for p in ground], [p[1] for p in ground]
    x0, y0 = max(0.0, min(xs) - SIDE), max(0.0, min(ys) - UP)
    x1, y1 = min(1.0, max(xs) + SIDE), min(1.0, max(ys) + DOWN)
    return round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)


def standing(dets: list[dict], ground: list[Point], part) -> dict[str, dict]:
    """Of a detector's findings in that part of the picture, the surest person and the surest vehicle that stand on
    the ground: {kind: {"name", "conf", "box"}}, the boxes as parts of the whole picture."""
    out: dict[str, dict] = {}
    for d in dets:
        kind = next((k for k, names in FIRST_NAMES.items() if d["name"] in names), None)
        if kind is None or d["conf"] < CONF or whole(d["box"]):
            continue
        x, y, w, h = d["box"]
        box = [round(part[0] + x * part[2], 4), round(part[1] + y * part[3], 4), round(w * part[2], 4),
               round(h * part[3], 4)]
        if stands(ground, box) and d["conf"] > out.get(kind, {"conf": 0})["conf"]:
            out[kind] = {"name": d["name"], "conf": d["conf"], "box": box}
    return out


def outside(boxes: list, ground: list[Point], ignored: list) -> bool:
    """Whether a thing seen at these places never came in: it stood in what Sara leaves out (the camera's
    motion_ignore regions: the road) each time, and never on the ground inside."""
    def there(b):
        x, y = b[0] + b[2] / 2, b[1] + b[3]
        return any(q[0] <= x <= q[0] + q[2] and q[1] <= y <= q[1] + q[3] for q in ignored)
    return all(there(b) and not stands(ground, b) for b in boxes)


def track_boxes(t: dict) -> list:
    """The places a track is known at: its first, its last and its best."""
    return [t["first"], t["last"]] + ([t["best"]["box"]] if (t.get("best") or {}).get("box") else [])


class Watch:
    """What stands on one camera's ground, from look to look: a person and a vehicle each on their own (someone who
    gets out of the car that waits is news)."""

    def __init__(self, ground: list[Point]):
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

    def wait(self) -> float:
        """How long until the next look."""
        return SURE_S if self.first else EVERY_S
