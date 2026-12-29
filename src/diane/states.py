"""Things that are in one of a few states, read in a camera's picture: a door open or shut, a gate, a shutter
(`diane states`).

No look can say that a door stands open: a look sees its own seconds, and the leaf does not move in them (at the first
site one had stood open for an hour when a cat came in by it). So the operator's agent names the thing and where it is
in the picture, and takes a reference picture of each state when it is so:

    diane states add front-door hall 0,0.05,0.21,0.9 --are shut,open --tell open=10m
    diane states is front-door shut         (now that it is shut; again by night, when the picture is another one)
    diane states is front-door open         (when it is open)

From then on `diane run` looks once a minute (one still a camera, however many things it has) and compares the edges in
that part of the picture with the references: their directions, each weighed by the contrast around it, so that day,
infrared and a lamp look alike. No model, no cost. Two looks in a row make a new state. What was asked for with --tell
reaches the agent as an item of kind `site_event` (feed "states"): when the thing has been in that state for so long,
and when it no longer is.

`--tell change` is for what the references do not know: a leaf that the wind has pushed ajar may still read as shut.
The thing is then compared with itself: when it stood still, moved, and stands still again in another way while its
state reads the same, that is told too, with a picture of now and one of before.

A camera is turned now and then, by hand or by its own motor. Each look therefore first finds how far the whole view
has slid against the kept one (view.jpg, the edges of the whole picture) and takes the thing from where it is now; a
turn beyond a fifth of the picture is another view, and the agent says where the thing is in it (`place`).

Measured at the first site on 121 pictures that Diane had kept of ten days, by day, infrared and lamp light, the
camera turned once between them, each looked at by eye: an entrance door with twelve references was told rightly in
all 107 that gave a state; the other 14 had somebody before it. A second door in the same picture, with ONE reference
of each state: of the 65 others where the eye could tell, 58 right, 7 without a state, none wrong; with four of each
56 of 59, none wrong. Of twelve cameras eleven were recognised by one kept view by day and by night. What it cannot
do: a thing outside without light by night, and a state that changes nothing in the edges (a lamp on or off).

`change`, at the same two doors in two days of a look a minute: told three times, and each time the leaf had moved.
Forty times more the thing looked as different because the light had been switched, once because the daylight had faded
for 22 minutes; none of these is told, and so neither is a leaf that moves in the minute in which the light is switched.

All of it lies in DATA/states/NAME: thing.json, view.jpg, the references (STATE-YYYYMMDD-HHMMSS.jpg: pictures of the
site), state.json (what holds now, written by `diane run` alone), last-STATE.jpg (the thing when it last came into
that state), before.jpg (how it stood before a change that was told) and where.jpg (the picture with a frame around it,
made by `add`, `place` and `now`)."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

from . import config, sara

log = logging.getLogger("diane.states")
EVERY_S = 60.0
SURE = 2                    # so many looks in a row make a new state
LEAST = 0.45                # the best likeness below this: something is before it
MARGIN = 0.06               # and one state must be this much more like it than the next
WIDTH = 1920                # of the still that is looked at
VIEW = (320, 180)           # the whole view is compared at this size...
REACH = (60, 40)            # ...and looked for this far to each side
KNOWN = 0.2                 # the view is recognised from this likeness on (another picture: 0.07 at most)
KNOWN_HERE = 0.1            # and from this one where it lay before
OUTSIDE = 0.25              # more of the thing than this is out of the picture: not told (from 0.4 on it was wrong)
AREA = 28800                # the thing itself is compared at about so many pixels
GAP_S = 900.0               # no look for this long: when it came into its state is not known any more
LOST_S = 1800.0             # a view that is not recognised for this long is told once
STILL = 0.90                # two looks a minute apart this much alike: it did not move between them...
SETTLED = 3                 # ...and so many of them in a row: it stands still
MOVED = 0.85                # less like it stood before than this: it stands in another way
SAME_LIGHT = 0.90           # but only while the whole view is this much as it was: else the light changed
STALE_S = 600.0             # how it stood longer ago than this is not compared: daylight comes and goes
DARK = 12                   # the picture's middle brightness (of 255) below which it is too dark
CHANGE = "change"           # what --tell calls it; no state has this name
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
STATE = re.compile(r"[a-z]{1,20}")
REF = re.compile(r"([a-z]{1,20})-\d{8}-\d{6}\.jpg")


class StatesError(ValueError):
    """What the agent asked for cannot be: said in one line."""


# --- the pictures ---------------------------------------------------------------------------------------------------
def _numpy():
    """numpy, with one thread for its products: the pictures are small, and its many threads only wait for each other
    (6 s of processor time for a look of 0.2 s). The setting holds for this program alone, not for those it starts."""
    if "numpy" not in sys.modules:
        had = {k: os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "OMP_NUM_THREADS")}
        os.environ.update(dict.fromkeys(had, "1"))
        try:
            import numpy  # noqa: F401
        finally:
            for k, v in had.items():
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})
    return sys.modules["numpy"]


def grey(path):
    """The picture as numbers (rows, columns), None when it cannot be read."""
    np = _numpy()
    from PIL import Image
    try:
        with Image.open(path) as im:
            return np.asarray(im.convert("L"))
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=32)
def _blur(n: int, sigma: float):
    """A line of n pixels blurred, as a matrix; the line is mirrored at its ends."""
    np = _numpy()
    r = max(1, round(4 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    m, at = np.zeros((n, n), np.float32), np.arange(n)
    for d, w in zip(range(-r, r + 1), k):
        i = np.abs(at + d) % (2 * n - 2) if n > 1 else at * 0
        np.add.at(m, (at, np.where(i < n, i, 2 * n - 2 - i)), w)
    return m


def blurred(im, sigma: float):
    return _blur(im.shape[0], sigma) @ im @ _blur(im.shape[1], sigma).T


def lines(im, size: tuple[int, int], fine: float, soft: float):
    """The picture's edges as one vector of length 1: their directions, each against the contrast around it."""
    np = _numpy()
    from PIL import Image
    im = np.asarray(Image.fromarray(im).resize(size, Image.Resampling.BOX), np.float32)
    p = np.pad(blurred(np.log1p(im), fine), 1, mode="reflect")
    gx = p[:, 2:] - p[:, :-2]
    gx = gx[:-2] + 2 * gx[1:-1] + gx[2:]
    gy = p[2:] - p[:-2]
    gy = gy[:, :-2] + 2 * gy[:, 1:-1] + gy[:, 2:]
    strong = np.hypot(gx, gy)
    strong /= blurred(strong, 12) + 0.03                        # against what is around it: the light falls out
    turn = 2 * np.arctan2(gy, gx)                               # an edge, whichever of its sides is the bright one
    v = np.stack([blurred(strong * f(turn), soft) if soft else strong * f(turn) for f in (np.cos, np.sin)])
    v -= v.mean(axis=(1, 2), keepdims=True)
    return v / (np.linalg.norm(v) + 1e-6)


def view_lines(im):
    return lines(im, VIEW, 1.0, 0)


def slid(kept, now) -> tuple[float, float, float]:
    """How far the view `now` lies from the kept one (view_lines of both), in parts of the picture's width and
    height, and the likeness there."""
    np = _numpy()
    (w, h), (mx, my) = VIEW, REACH
    c = sum(np.fft.irfft2(np.conj(np.fft.rfft2(p)) * np.fft.rfft2(q), p.shape) for p, q in zip(kept, now))
    c = np.fft.fftshift(c)[h // 2 - my:h // 2 + my + 1, w // 2 - mx:w // 2 + mx + 1]
    y, x = np.unravel_index(c.argmax(), c.shape)
    return float(x - mx) / w, float(y - my) / h, float(c.max())


def cut(im, region, dx: float = 0.0, dy: float = 0.0):
    """That part of the picture, whose view has slid by dx, dy; what lies outside is filled with the nearest edge."""
    np = _numpy()
    h, w = im.shape
    x, y, rw, rh = region
    cols = np.clip(np.arange(round(rw * w)) + round((x + dx) * w), 0, w - 1)
    rows = np.clip(np.arange(round(rh * h)) + round((y + dy) * h), 0, h - 1)
    return im[rows][:, cols]


def outside(region, dx: float, dy: float) -> float:
    """How much of the thing lies out of the picture, 0 to 1."""
    x, y, w, h = region[0] + dx, region[1] + dy, region[2], region[3]
    return 1 - max(0.0, min(x + w, 1) - max(x, 0)) * max(0.0, min(y + h, 1) - max(y, 0)) / (w * h)


def save(im, path: Path) -> None:
    from PIL import Image
    tmp = path.with_name(f".{path.name}.tmp")
    Image.fromarray(im).save(tmp, "JPEG", quality=93)
    os.replace(tmp, path)


# --- a thing and its folder -----------------------------------------------------------------------------------------
def folder() -> Path:
    return config.DATA / "states"


def names() -> list[str]:
    try:
        return sorted(n for p in folder().glob("*/thing.json") if NAME.fullmatch(n := p.parent.name))
    except OSError:
        return []


def region_of(text: str) -> list[float]:
    """X,Y,W,H as parts of the picture."""
    try:
        x, y, w, h = (float(n) for n in str(text).split(","))
    except ValueError:
        raise StatesError(f"where it is in the picture: X,Y,W,H, each a part of it from 0 to 1, not {text!r}") from None
    if not (0 <= x < 1 and 0 <= y < 1 and 0.02 <= w <= 1 - x + 1e-6 and 0.02 <= h <= 1 - y + 1e-6):
        raise StatesError(f"{text}: it must lie in the picture and be at least 0.02 wide and high "
                          "(left, top, width, height, each from 0 to 1)")
    return [round(n, 4) for n in (x, y, w, h)]


def tell_of(text: str | None, states: list[str]) -> dict[str, float]:
    """`open=10m,ajar=0s` as {state: seconds}; none: nothing is told. `change` among them (as {"change": 0}): it moved
    and stays so, though its state reads the same."""
    out: dict[str, float] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part or part == "none":
            continue
        if part == CHANGE:
            out[CHANGE] = 0.0
            continue
        state, _, span = part.partition("=")
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([smh])", span.strip() or "0s")
        if state not in states or m is None:
            raise StatesError(f"--tell {text}: STATE=TIME, such as {states[-1]}=10m (s, m or h), with one of its "
                              f"states ({', '.join(states)}); or {CHANGE}, without a time")
        out[state] = float(m[1]) * {"s": 1, "m": 60, "h": 3600}[m[2]]
    return out


def told_when(tell: dict[str, float]) -> str:
    """What tell_of made, in words."""
    return ", ".join("a change that its state does not show" if s == CHANGE else f"{s} after {t / 60:g} min"
                     for s, t in tell.items()) or "nothing"


class Thing:
    def __init__(self, name: str):
        self.name, self.dir = name, folder() / name
        try:
            t = json.loads((self.dir / "thing.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = names()
            raise StatesError(f"no thing named {name!r}: " + (", ".join(known) if known else "none is set yet "
                              "(diane states add NAME CAMERA X,Y,W,H --are shut,open)")) from None
        self.camera, self.region, self.states = t["camera"], t["region"], t["states"]
        self.tell: dict[str, float] = t.get("tell") or {}

    def write(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        _write(self.dir / "thing.json", {"camera": self.camera, "region": self.region, "states": self.states,
                                         "tell": self.tell})

    def refs(self) -> dict[str, list[Path]]:
        """The reference pictures by state, oldest first."""
        out: dict[str, list[Path]] = {s: [] for s in self.states}
        for f in sorted(self.dir.glob("*.jpg")):
            m = REF.fullmatch(f.name)
            if m and m[1] in out:
                out[m[1]].append(f)
        return out

    def holds(self) -> dict:
        """What `diane run` keeps of it: state, since, seen (the last look that could tell), now, why."""
        try:
            return json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


def _write(path: Path, value: dict) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class Eye:
    """One thing as its camera sees it, its references read once and again when one came or went."""

    def __init__(self, name: str):
        self.name, self.stamp = name, None
        self.shift = (0.0, 0.0)                     # where the view lay when it was last recognised

    def read(self) -> Thing:
        thing = Thing(self.name)
        files = [thing.dir / "thing.json", thing.dir / "view.jpg", *(f for fs in thing.refs().values() for f in fs)]
        stamp = [(f.name, f.stat().st_mtime_ns) for f in files if f.exists()]
        if stamp != self.stamp:
            w, h = thing.region[2] * 16, thing.region[3] * 9
            k = (AREA / (w * h)) ** 0.5
            self.size = (max(24, round(w * k)), max(24, round(h * k)))
            view = grey(thing.dir / "view.jpg")
            self.view = None if view is None else view_lines(view)
            self.refs = {s: [(f.name, self.lines(im)) for f in fs if (im := grey(f)) is not None]
                         for s, fs in thing.refs().items()}
            self.stamp = stamp
        self.thing = thing
        return thing

    def lines(self, im):
        return lines(im, self.size, 1.2, 1.5)

    def find(self, im, lay=None):
        """The thing cut out of the whole picture, or (None, why)."""
        if self.view is None:
            return None, "no view is kept"
        x, y, like = slid(self.view, view_lines(im) if lay is None else lay)
        here = abs(x - self.shift[0]) * VIEW[0] <= 2 and abs(y - self.shift[1]) * VIEW[1] <= 2
        if like < (KNOWN_HERE if here else KNOWN):
            return None, "dark" if im.mean() < DARK else "another view"
        self.shift = (x, y)
        if outside(self.thing.region, x, y) > OUTSIDE:
            return None, "out of the picture"
        return cut(im, self.thing.region, x, y), None

    def judge(self, part) -> dict:
        """{"now": a state, or hidden, unclear, no references; "like": {state: likeness}, "ref": the reference it is
        most like}"""
        v = self.lines(part)
        best = {s: max(((float((v * r).sum()), n) for n, r in rs), default=None) for s, rs in self.refs.items()}
        like = {s: round(b[0], 2) for s, b in best.items() if b}
        out = {"like": like, "ref": None}
        missing = [s for s, b in best.items() if b is None]
        if missing:
            return {**out, "now": "no references", "why": f"no reference of {', '.join(missing)} yet"}
        order = sorted(best, key=lambda s: best[s][0], reverse=True)
        a, b = best[order[0]], best[order[1]]
        out["ref"] = a[1]
        if a[0] < LEAST:
            return {**out, "now": "hidden"}
        return {**out, "now": order[0] if a[0] - b[0] >= MARGIN else "unclear"}

    def look(self, im, lay=None) -> tuple[dict, object]:
        part, why = self.find(im, lay)
        return ({"now": why, "like": {}, "ref": None}, None) if part is None else (self.judge(part), part)


WHY = {"hidden": "something stands before it, or it looks like none of its references",
       "unclear": "it is about as much like one state as like another: a reference in this light would help",
       "dark": "the picture is too dark",
       "another view": "the camera shows another view, or is dazzled: look at the picture; when it was turned, "
                       "diane states place NAME X,Y,W,H says where the thing is now",
       "out of the picture": "the camera was turned and much of it is out of the picture: turning it back helps",
       "no picture": "the camera gave no picture", "no view is kept": "diane states place NAME X,Y,W,H sets it anew"}


def still(camera: str, at: float | str, path: Path):
    """The camera's whole picture; StatesError with Sara's reason when there is none."""
    try:
        sara.look_still(camera, at, path, width=WIDTH)
    except sara.SaraError as e:
        raise StatesError(f"no picture from {camera}: {e.message or e.code}") from e
    except Exception as e:                                      # (Sara is not there, or did not answer in time)
        raise StatesError(f"no picture from {camera}: {str(e)[:200]}") from e
    im = grey(path)
    if im is None:
        raise StatesError(f"no picture from {camera}: what Sara wrote cannot be read")
    return im


# --- what holds, over time ------------------------------------------------------------------------------------------
def hm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def follow(thing: Thing, seen: dict, t: float, waiting: list) -> tuple[dict, list[dict], bool]:
    """One look at the thing at moment t: (what holds now, the events it makes, whether the state is a new one).
    waiting: the looks that say another state than the one that holds, kept by the caller from look to look."""
    s, events, new = thing.holds(), [], False
    now, state = seen["now"], s.get("state")
    if now not in thing.states:
        pass
    elif now == state:
        waiting.clear()
        if t - s["seen"] > GAP_S and not s.get("told"):         # not read for a while: it may have come and gone, and
            s.update(since=t, since_known=False)                # it counts from now on
        s["seen"] = t
    else:
        waiting[:] = [x for x in waiting if x[0] == now] + [(now, t)]
        if len(waiting) >= SURE:
            since = waiting[0][1]
            waiting.clear()
            if s.get("told"):
                events.append(event(thing, "end", state, s["since"], since,
                                    f"{thing.name} is {now} since {hm(since)}; it had been {state} since "
                                    f"{hm(s['since'])}, {(since - s['since']) / 60:.0f} minutes."))
            s = {"state": now, "since": since, "since_known": state is not None, "seen": t, "told": False}
            new = True
    if (s.get("state") in thing.tell and not s.get("told") and s.get("seen") == t
            and t - s["since"] >= thing.tell[s["state"]]):
        s["told"] = True
        for_ = (t - s["since"]) / 60
        events.append(event(thing, "start", s["state"], s["since"], t, f"{thing.name} is {s['state']} since "
                            + ("" if s.get("since_known") else "at least ") + hm(s["since"])
                            + (f", {for_:.0f} minutes now." if for_ >= 1 else ".")))
    lost = now in ("another view", "out of the picture")
    if not lost:
        s.pop("lost", None)
    elif not s.get("lost"):
        s["lost"] = t
    elif t - abs(s["lost"]) >= LOST_S and s["lost"] > 0:
        events.append(event(thing, "start", "unknown", s["lost"], t, f"{thing.name} cannot be read since "
                            f"{hm(s['lost'])}: {WHY[now].replace('NAME', thing.name)}."))
        s["lost"] = -s["lost"]                      # said
    s.update(now=now, like=seen["like"], ref=seen["ref"], why=seen.get("why"), at=t)
    return s, events, new


class Stand:
    """How one thing stood when it last stood still: the thing compared with itself, not with its references."""

    def __init__(self):
        self.region, self.looks, self.kept = None, [], None

    def look(self, eye: Eye, part, lay, t: float, state: str | None):
        """One look at moment t, `state` holding: (since when it stands in another way, how it stood before, how much
        alike the two are) when it has just settled so, in the same light and with the same state; else None."""
        if part is None:
            self.looks.clear()
            return None
        if eye.thing.region != self.region:                     # (placed anew: another cut, nothing to compare)
            self.region, self.kept = eye.thing.region, None
            self.looks.clear()
        v = eye.lines(part)
        if self.looks and (float((self.looks[-1][1] * v).sum()) < STILL or t - self.looks[-1][0] > STALE_S):
            self.looks.clear()
        self.looks = [*self.looks, (t, v)][-SETTLED:]
        if len(self.looks) < SETTLED:
            return None
        since, was = self.looks[0][0], self.kept
        self.kept = (t, v, lay, part, state)                    # it goes along with the slow light
        if was is None or was[4] != state or since - was[0] > STALE_S:
            return None
        like = float((was[1] * v).sum())
        if like >= MOVED or slid(was[2], lay)[2] < SAME_LIGHT:
            return None
        return since, was[3], like


def changed(thing: Thing, s: dict, since: float, t: float) -> dict:
    """The event of a thing that stands in another way since then, though its state reads the same."""
    like = ", ".join(f"{k} {n:.2f}" for k, n in s["like"].items())
    reads = f"it still reads {s['state']}" if s.get("state") else "it has no state yet"
    ev = event(thing, "start", CHANGE, since, t, f"{thing.name} moved at {hm(since)} and stays so, though {reads}"
               + (f" (like {like})" if like else "") + ": look at the picture, and at how it stood before.")
    ev["data"]["before"] = str(thing.dir / "before.jpg")
    return ev


def event(thing: Thing, moment: str, state: str, since: float, t: float, text: str) -> dict:
    """As a feed of the site's would tell it (sitetools.feed_event)."""
    return {"id": f"{thing.name}-{state}-{moment}-{since:.0f}", "t": t, "camera": thing.camera, "what": "other",
            "moment": moment, "text": text,
            "data": {"thing": thing.name, "state": state, "since": round(since),
                     "picture": str(thing.dir / "last.jpg")}}


class Watch:
    """Every thing of the site, looked at once a minute by `diane run`. The things are read anew each time: one that
    is added, moved or gets a reference is watched so from the next look on."""

    def __init__(self, on_event):
        self.on_event = on_event
        self.eyes: dict[str, Eye] = {}
        self.waiting: dict[str, list] = {}
        self.stands: dict[str, Stand] = {}
        self.said: dict[str, str] = {}              # what is wrong with a thing, said once and not every minute

    def round(self, d: Path) -> int:
        """One look at each thing, one still a camera; how many things there are."""
        by_camera: dict[str, list[Eye]] = {}
        known = names()
        for gone in set(self.eyes) - set(known):
            del self.eyes[gone]
            self.stands.pop(gone, None)
        for n in known:
            eye = self.eyes.setdefault(n, Eye(n))
            try:
                by_camera.setdefault(eye.read().camera, []).append(eye)
                self.said.pop(n, None)
            except Exception as e:
                if self.said.get(n) != str(e):
                    log.warning("states: %s cannot be read: %s", n, e)
                self.said[n] = str(e)
        for camera, eyes in by_camera.items():
            t = time.time()
            try:
                im = still(camera, "now", d / "now.jpg")
                lay = view_lines(im)
            except StatesError as e:
                log.debug("states: %s", e)
                im = lay = None
            for eye in eyes:
                try:
                    self.one(eye, im, lay, t)
                except Exception as e:
                    log.exception("states: %s: %s", eye.name, e)
        return len(known)

    def one(self, eye: Eye, im, lay, t: float) -> None:
        thing = eye.thing
        seen, part = ({"now": "no picture", "like": {}, "ref": None}, None) if im is None else eye.look(im, lay)
        s, events, new = follow(thing, seen, t, self.waiting.setdefault(eye.name, []))
        if CHANGE not in thing.tell:
            self.stands.pop(eye.name, None)
        elif other := self.stands.setdefault(eye.name, Stand()).look(eye, part, lay, t, s.get("state")):
            events.append(changed(thing, s, other[0], t))
            save(other[1], thing.dir / "before.jpg")
            log.info("states: %s (%s) moved at %s and stays so (%.2f like before), still %s", eye.name, thing.camera,
                     hm(other[0]), other[2], s.get("state") or "without a state")
        if part is not None:
            if new:
                save(part, thing.dir / f"last-{s['state']}.jpg")
                log.info("states: %s (%s) is %s since %s", eye.name, thing.camera, s["state"], hm(s["since"]))
            if events:
                save(part, thing.dir / "last.jpg")
        elif events and im is not None:
            save(im, thing.dir / "last.jpg")
        if not (thing.dir / "thing.json").exists():
            return                                  # removed while it was looked at
        _write(thing.dir / "state.json", s)
        for ev in events:
            self.on_event(ev)

    def run(self, stop) -> None:
        with tempfile.TemporaryDirectory(prefix="diane-states-") as d:
            last = time.monotonic()
            while not stop.is_set():
                try:
                    self.round(Path(d))
                except Exception as e:
                    log.exception("states: %s", e)
                last = max(last + EVERY_S, time.monotonic() + 1)
                stop.wait(last - time.monotonic())


# --- what the operator's agent does ---------------------------------------------------------------------------------
def add(name: str, camera: str, where: str, are: str, tell: str | None) -> Thing:
    if not NAME.fullmatch(name):
        raise StatesError(f"{name!r}: a name of small letters, digits, - and _ (40 at most)")
    if (folder() / name / "thing.json").exists():
        raise StatesError(f"{name} is there already: diane states place, is or tell change it, remove takes it away")
    states = [s.strip() for s in are.split(",") if s.strip()]
    if not 2 <= len(states) <= 4 or len(set(states)) < len(states) or not all(map(STATE.fullmatch, states)):
        raise StatesError(f"--are {are}: two to four different words of small letters, such as shut,open")
    if CHANGE in states:
        raise StatesError(f"--are {are}: {CHANGE} is no state, --tell has a meaning for it")
    region, telling = region_of(where), tell_of(tell, states)
    im = _whole(camera, "now")
    t = Thing.__new__(Thing)
    t.name, t.dir, t.camera, t.region, t.states, t.tell = name, folder() / name, camera, region, states, telling
    t.dir.mkdir(parents=True, exist_ok=True)
    _view(t, im)
    t.write()
    drawn(t, im)
    return t


def _whole(camera: str, at: float | str):
    with tempfile.TemporaryDirectory(prefix="diane-states-") as d:
        return still(camera, at, Path(d) / "still.jpg")


def _view(thing: Thing, im) -> None:
    np = _numpy()
    from PIL import Image
    save(np.asarray(Image.fromarray(im).resize((640, 360), Image.Resampling.BOX)), thing.dir / "view.jpg")


def drawn(thing: Thing, im, dx: float = 0.0, dy: float = 0.0) -> Path:
    """where.jpg: the camera's picture with a frame around the part that is read, to be looked at."""
    from PIL import Image, ImageDraw
    pic = Image.fromarray(im).convert("RGB")
    pic.thumbnail((1280, 1280))
    (w, h), (x, y, rw, rh) = pic.size, thing.region
    box = [(x + dx) * w, (y + dy) * h, (x + dx + rw) * w - 1, (y + dy + rh) * h - 1]
    ImageDraw.Draw(pic).rectangle(box, outline=(255, 210, 0), width=3)
    f = thing.dir / "where.jpg"
    tmp = f.with_name(".where.jpg.tmp")
    pic.save(tmp, "JPEG", quality=88)
    os.replace(tmp, f)
    return f


def place(name: str, where: str) -> Path | None:
    """The thing is there in the view the camera shows now. What was kept of the old view is put aside; its references
    are no use any more when the camera sees the thing from elsewhere. The folder they went to."""
    thing, region = Thing(name), region_of(where)
    im = _whole(thing.camera, "now")
    old = [f for f in [thing.dir / "view.jpg", *(f for fs in thing.refs().values() for f in fs)] if f.exists()]
    aside = None
    if old:
        aside = Path(tempfile.mkdtemp(prefix=f"before-{time.strftime('%Y%m%d-%H%M%S')}-", dir=thing.dir))
        for f in old:
            f.rename(aside / f.name)
    thing.region = region
    _view(thing, im)
    thing.write()
    drawn(thing, im)
    return aside


def is_(name: str, state: str, at: float | str = "now") -> Path:
    """The thing as it is now (or was at a moment Sara still holds) is one more reference of that state."""
    eye = Eye(name)
    thing = eye.read()
    if state not in thing.states:
        raise StatesError(f"{name} is one of {', '.join(thing.states)}, not {state!r}")
    part, why = eye.find(_whole(thing.camera, at))
    if part is None:
        raise StatesError(f"{name}: no reference taken: {WHY[why].replace('NAME', name)}")
    f = thing.dir / f"{state}-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    while f.exists():
        time.sleep(0.2)
        f = thing.dir / f"{state}-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    save(part, f)
    return f


def spoilt(name: str, ref: Path) -> dict | None:
    """Whether this new reference takes another state's picture away from it: the thing as it last came into that state
    read so before, and would not any more. It happens when the light is new and one state alone has a reference in it.
    {"state", "picture", "like": {state: likeness}} or None."""
    eye = Eye(name)
    thing = eye.read()
    mine = REF.fullmatch(ref.name)[1]
    for other in thing.states:
        im = grey(thing.dir / f"last-{other}.jpg") if other != mine else None
        if im is None or not eye.refs[other]:
            continue
        v = eye.lines(im)
        own = max(float((v * r).sum()) for _, r in eye.refs[other])
        at = {n: float((v * r).sum()) for n, r in eye.refs[mine]}
        new = at.pop(ref.name, 0.0)
        if own >= LEAST and own - max(at.values(), default=0.0) >= MARGIN > own - new:
            return {"state": other, "picture": str(thing.dir / f"last-{other}.jpg"),
                    "like": {other: round(own, 2), mine: round(new, 2)}}
    return None


def now(name: str) -> dict:
    """A look at it at once, and what holds."""
    eye = Eye(name)
    thing = eye.read()
    where = None
    try:
        im = _whole(thing.camera, "now")
        seen = eye.look(im)[0]
        if seen["now"] not in ("dark", "another view", "no view is kept"):
            where = str(drawn(thing, im, *eye.shift))
    except StatesError as e:
        seen = {"now": "no picture", "like": {}, "ref": None, "why": str(e)}
    return {**told(thing, {**thing.holds(), "why": None, **seen, "at": time.time()}), "where": where}


def told(thing: Thing, s: dict) -> dict:
    """One thing for the agent: its state, since when, whether the last look says so too, in fields and in a line."""
    state, now_ = s.get("state"), s.get("now")
    sure = state is not None and now_ == state
    why = None if now_ is None or now_ in thing.states else s.get("why") or WHY.get(now_, now_).replace("NAME",
                                                                                                      thing.name)
    if state is None:
        line = (f"{now_} at one look; the second that says so, a minute later, makes it the state"
                if now_ in thing.states else "not known yet")
    else:
        line = f"{state} since " + ("" if s.get("since_known") else "at least ") + hm(s["since"])
    if sure:
        line += ", sure"
    elif state is not None and now_ in thing.states:
        line += f"; the newest look says {now_}"
    if why:
        line += f"; {why}" if now_ == "no references" else f"; {now_} now: {why}"
    refs = thing.refs()
    return {"name": thing.name, "camera": thing.camera, "state": state,
            "since": s.get("since"), "since_known": bool(s.get("since_known")), "sure": sure, "now": now_, "why": why,
            "like": s.get("like") or {}, "most_like": s.get("ref"), "looked": s.get("at"), "region": thing.region,
            "states": thing.states, "tell": thing.tell, "folder": str(thing.dir),
            "references": {k: [f.name for f in v] for k, v in refs.items()}, "line": line}


def all_told() -> list[dict]:
    out = []
    for n in names():
        try:
            t = Thing(n)
            out.append(told(t, t.holds()))
        except (StatesError, KeyError, TypeError) as e:
            out.append({"name": n, "camera": None, "state": None, "line": f"cannot be read: {e}"})
    return out


def forget(name: str, ref: str) -> None:
    """One reference less."""
    thing = Thing(name)
    if ref not in {f.name for fs in thing.refs().values() for f in fs}:
        raise StatesError(f"{name} has no reference {ref!r}: diane states lists them with --json")
    (thing.dir / ref).unlink()


def tell(name: str, text: str) -> Thing:
    thing = Thing(name)
    thing.tell = tell_of(text, thing.states)
    thing.write()
    return thing


def remove(name: str) -> Path:
    """The thing is watched no longer; its folder is put aside, not deleted."""
    thing = Thing(name)
    aside = folder() / f".removed-{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    thing.dir.rename(aside)
    return aside
