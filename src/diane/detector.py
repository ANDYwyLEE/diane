"""The free middle tier: Ultralytics models (tools/vision_server.py, in venv-detect) on Sara's pictures.

- the full picture of the moment Sara found the motion: the site's own model when the settings name one, else the
  general model
- a short clip of the event: tracked by the general model (YOLO26x, COCO) and by the open model (YOLOE-26x) with
  the camera's own vocabulary; the server keeps the clip's best picture of the main thing, boxes drawn

A track is alive (the vision server says) when its centre travelled and the picture changed under its box at all,
or when it stayed where it was while the picture changed under its box (a cat at its bowl, a duck preening: to a
tracker they stand as still as the couch). The zoom the observer gets and the words it reads go by that; the vision
gate, the episodes and the second look count what travelled.

The zoom is cut out of the camera's picture of the moment the tracker saw that thing best (zoom_moment): the still
of the moment Sara found the motion had the thing in it in two of three looks only (first site: in 186 of 561 kept
clips the tracked thing was not in view then, 2 s away for the median one).

Without venv-detect (or with [vision] enabled = false) Diane goes on without it: the models judge from pictures alone.
"""
from __future__ import annotations

import contextlib
import heapq
import json
import logging
import subprocess
import threading
import time
from pathlib import Path

from . import config
from .policy import overlap, parse_region

log = logging.getLogger("diane")

# What the open model looks for when a camera's policy names nothing else; the site's [site] vocab is added.
GENERIC_VOCAB = ["person", "car", "truck", "bus", "van", "motorcycle", "bicycle", "dog", "cat", "bird", "horse",
                 "cow", "sheep", "deer", "fox", "smoke", "fire"]


def default_vocab() -> list[str]:
    return list(dict.fromkeys(GENERIC_VOCAB + list(config.current().vocab)))


MOVED = 0.02   # a track whose centre travels less than this (fraction of the diagonal) stayed where it was
WHOLE = 0.8    # a box over more than this part of the picture is the picture itself (night noise), not a thing


def whole(box) -> bool:
    return box[2] * box[3] > WHOLE


def alive(t: dict) -> bool:
    """The track travelled, or stayed while the picture changed under its box (the vision server's "alive"; tracks
    kept before the server measured that have their travel alone)."""
    return bool(t["alive"]) if "alive" in t else t["moved"] >= MOVED


def travelled(t: dict) -> bool:
    """Its centre travelled, and it is alive: a box that drifts on a couch while the picture never changes under
    it travels too, and is furniture."""
    return t["moved"] >= MOVED and alive(t)


LONG_RETRY_S = 3600.0            # a second server that could not start or load is tried again after this
SHORT_CUT_S = 30.0               # what the trackers follow of a long clip whose line is full (Vision.track)


class Turn:
    """A lock with a line: who came first goes next, those who take it with first before the others."""

    def __init__(self):
        self.cond, self.held, self.line, self.n = threading.Condition(), False, [], 0

    @contextlib.contextmanager
    def take(self, first: bool = False):
        """Gives how long it stood in line, in seconds."""
        t0 = time.time()
        with self.cond:
            self.n += 1
            me = (not first, self.n)
            heapq.heappush(self.line, me)
            while self.held or self.line[0] != me:
                self.cond.wait()
            heapq.heappop(self.line)
            self.held = True
        try:
            yield time.time() - t0
        finally:
            with self.cond:
                self.held = False
                self.cond.notify_all()

    def waiting(self) -> int:
        with self.cond:
            return len(self.line)

    def busy(self) -> int:
        """Those who wait and the one whose turn it is."""
        with self.cond:
            return len(self.line) + self.held


class Vision:
    def __init__(self):
        s = config.current()
        self.python = s.vision_python or str(config.venv_python(config.HOME / "venv-detect"))
        self.enabled = bool(s.vision) and Path(self.python).exists()
        if s.vision and not self.enabled:
            log.warning("vision: %s is missing; the models judge from pictures alone (docs/INSTALL.md, 2: venv-detect)", self.python)
        self.has_site = bool(s.site_model)
        self.args = [self.python, str(config.HOME / "tools" / "vision_server.py"), "--device", str(s.vision_device),
                     "--conf", str(s.vision_conf), "--at-a-time", str(s.at_a_time),
                     "--general-model", s.general_model, "--open-model", s.open_model,
                     "--whisper-model", s.voice_model if s.voice == "local" else "large-v3-turbo",
                     *(["--site-model", s.site_model] if s.site_model else []),
                     *(x for name, m in s.still_models.items() for x in ("--model", f"{name}={m['path']}"))]
        self.p: subprocess.Popen | None = None
        self.lock = Turn()
        self.mine = threading.local()       # .line: how long this thread's last request stood in line (in_line)
        # A server takes one request at a time, and the clip of a long event is a long one: both trackers on a
        # 3.4-minute clip held the first site's server for 51 s while three other cameras' looks waited. So the
        # clips of long events go to a second server: it starts with the first of them and loads only the models
        # it is asked for (the trackers). Where it cannot start or load (no memory left on the GPU) the first
        # server takes its work, as before.
        self.p_long: subprocess.Popen | None = None
        self.lock_long = Turn()
        # At the second server, beside the clip it works on, no more than this many. On a morning when another program
        # had the first site's GPUs all eight looks stood there, the groups that waited behind them grew to long ones
        # themselves, and for 14 minutes no camera but one got a verdict, while the first server had nothing to do.
        self.long_line = s.workers // 4
        self.long_clips, self.long_count = 0, threading.Lock()   # clips of long events there: no short one goes behind them
        self.long_off_until = 0.0

    def warm(self, vocabs: list[list[str]] | None = None) -> None:
        """Both servers with the trackers loaded and each camera's words known, before the first look needs them
        (side_by_side). Each word list is a request of its own: a look goes between them."""
        for model, words in [("general", None)] + [("open", w) for w in vocabs or [default_vocab()]]:
            for long in (False, True):
                try:
                    self.ask({"op": "load", "model": model, "vocab": words}, long=long)
                except Exception as e:
                    log.warning("vision: %s could not be loaded before its first look: %s", model, str(e)[:160])

    def _start(self) -> subprocess.Popen:
        config.DATA.mkdir(parents=True, exist_ok=True)
        log = open(config.DATA / "vision.log", "a", encoding="utf-8")
        p = subprocess.Popen(self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                             text=True, encoding="utf-8", errors="replace", bufsize=1)
        line = p.stdout.readline()
        if not line.startswith("{") or not json.loads(line).get("ready"):
            raise RuntimeError("the vision server did not start (DATA/vision.log)")
        return p

    def waiting(self) -> int:
        """How many requests stand in line for the first server."""
        return self.lock.waiting()

    def in_line(self) -> float:
        """How long the last request of the thread that asks stood in line, in seconds: the time the others' work
        took, not its own."""
        return getattr(self.mine, "line", 0.0)

    def ask(self, req: dict, long: bool = False, first: bool = False) -> dict:
        """One request to the vision server, its answer. long: to the second server (the clips of long events).
        first: before those that wait already."""
        if long and time.time() >= self.long_off_until:
            try:
                with self.lock_long.take(first) as self.mine.line:
                    if self.p_long is None or self.p_long.poll() is not None:
                        self.p_long = self._start()
                    return self._answer(self.p_long, req)
            except RuntimeError as e:
                if "did not start" not in str(e) and "out of memory" not in str(e).lower():
                    raise
                self.long_off_until = time.time() + LONG_RETRY_S
                self._kill(self.p_long)
                log.warning("vision: no second server for the clips of long events (%s); the first one takes them "
                            "for the next hour", str(e)[:200])
        with self.lock.take(first) as self.mine.line:
            if self.p is None or self.p.poll() is not None:
                self.p = self._start()
            return self._answer(self.p, req)

    @staticmethod
    def _answer(p: subprocess.Popen, req: dict) -> dict:
        p.stdin.write(json.dumps(req) + "\n")
        p.stdin.flush()
        line = p.stdout.readline()
        r = json.loads(line) if line.startswith("{") else {"ok": False, "error": "no answer"}
        if not r.get("ok"):
            raise RuntimeError(r.get("error", "the vision server gave no answer"))
        return r

    @staticmethod
    def _kill(p: subprocess.Popen | None) -> None:
        if p and p.poll() is None:
            p.kill()
            p.wait()

    def detect(self, image: Path, model: str = "site", vocab: list[str] | None = None,
               first: bool = False) -> list[dict]:
        if model == "site" and not self.has_site:
            model = "general"
        return self.ask({"op": "detect", "model": model, "image": str(image), "vocab": vocab},
                        first=first)["detections"]

    def track(self, video: Path, model: str = "general", vocab: list[str] | None = None, fps: float = 10,
              best_image: Path | None = None, ignore: list | None = None, max_frames: int = 0,
              long: bool = False, first: bool = False, beside: bool = False, skip_s: float = 0.0) -> dict:
        """Tracks in the clip; with best_image the server also writes the clip's best picture of its main thing
        (the longest track that is alive, where it is largest and surest), every track's box drawn: reply["best"].
        ignore: regions (x, y, w, h) where the camera's owner said that what changes is no motion: a thing that
        stays there is not alive for the picture changing under it (lamps that twinkle). max_frames: only the
        clip's first pictures (reply["cut"] says whether it was longer). long: the clip of a long event, for the
        second server; where its line is full (long_line) the first server takes the clip's first SHORT_CUT_S
        alone. first: before the requests that wait (Diane.goes_first). beside: a short clip goes to the server with
        the shorter line, the second when they are the same (the look's still has the first), but never behind a long
        event's clip (15 of 170 glances of the first site stood there for up to 14 s). skip_s: seconds at the clip's
        begin that are left out."""
        if beside and not long:
            long = time.time() >= self.long_off_until and not self.long_clips and self.lock_long.busy() <= self.lock.busy()
            return self._track(video, model, vocab, fps, best_image, ignore, max_frames, long, first, skip_s)
        if long:
            second = time.time() >= self.long_off_until
            if (self.lock_long.busy() if second else self.lock.waiting()) > self.long_line:
                short = int(SHORT_CUT_S * fps)
                long, max_frames = False, min(max_frames or short, short)
        with self.long_count:
            self.long_clips += long
        try:
            return self._track(video, model, vocab, fps, best_image, ignore, max_frames, long, first, skip_s)
        finally:
            with self.long_count:
                self.long_clips -= long

    def _track(self, video, model, vocab, fps, best_image, ignore, max_frames, long, first, skip_s) -> dict:
        return self.ask({"op": "track", "model": model, "video": str(video), "vocab": vocab, "fps": fps,
                         **({"best_image": str(best_image)} if best_image else {}),
                         **({"max_frames": max_frames} if max_frames else {}),
                         **({"skip_s": round(skip_s, 2)} if skip_s >= 0.1 else {}),
                         **({"ignore": [list(r) for r in ignore]} if ignore else {})}, long=long, first=first)

    def transcribe(self, audio: Path, language: str = "", fallback: str = "") -> dict:
        """Speech to text: {"text", "language", "probability", "seconds"} (requirements-detect: faster-whisper)."""
        return self.ask({"op": "transcribe", "audio": str(audio), "language": language, "fallback": fallback},
                        first=True)                   # (somebody spoke and waits)

    def close(self) -> None:
        self._kill(self.p)
        self._kill(self.p_long)


def split_by_region(dets: list[dict], region: str | None) -> tuple[list[dict], list[dict]]:
    """Detections whose box lies at least a third inside the event's region, and the others."""
    r = parse_region(region)
    if r is None:
        return dets, []
    inside, outside = [], []
    for d in dets:
        (inside if overlap(d["box"], r) >= 0.33 else outside).append(d)
    return inside, outside


def track_in_region(t: dict, region: str | None) -> bool:
    r = parse_region(region)
    return r is None or overlap(t["first"], r) >= 0.33 or overlap(t["last"], r) >= 0.33


def summary(dets: list[dict]) -> str:
    """A still's detections in words, the surest first, those that are always there left out: "person 0.61,
    chair x6 0.92" (a name once with its surest confidence, so that six chairs do not push the person out)."""
    names: dict[str, list] = {}
    for d in sorted((d for d in dets if not d.get("fixed")), key=lambda d: -d["conf"]):
        names.setdefault(d["name"], [0, d["conf"]])[0] += 1
    if not names:
        return "nothing"
    return ", ".join(f"{n} {c:.2f}" if k == 1 else f"{n} x{k} {c:.2f}" for n, (k, c) in list(names.items())[:10])


# A detection that is always there. A detector names fixed things, rightly (a parked car, a statue) or wrongly (a
# model trained for a gate called a couch "car" and a sideboard "tractor" in 1,636 of 2,574 detections in five
# rooms of the first site, in the region of the event in a fifth of those rooms' false looks): the same name at the
# same place look after look. Such a box is no evidence of this event: it is named apart for the observer and does
# not count for the vision gate, the episodes or the second look. On the first site's four days the rule marked
# 1,789 of that model's 3,506 still detections, and 1 of the 257 of the kind a real look was about. The general
# model on the same 7,784 stills (what a camera without a model of its own gets): 16,464 of 34,857 detections
# marked (bottles, chairs, bowls, cups, a television, tables), 1 of the 1,745 of the kind a real look was about.
FIXED_WINDOW_S = 72 * 3600.0     # the camera's looks this far back are compared
FIXED_LOOKS = 8                  # with fewer of them (since the thing was first there) nothing is called fixed
FIXED_SHARE = 0.5                # the same name at the same place in this part of the looks since its first one ...
FIXED_SPAN_S = 6 * 3600.0        # ... and that first one this long ago (a car parked for a visit is not fixed)
FIXED_IOU = 0.5                  # the same place: the boxes overlap this much (intersection over union)


def iou(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    both = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    return both / max(1e-9, a[2] * a[3] + b[2] * b[3] - both)


def mark_fixed(dets: list[dict], earlier: list[tuple[float, list[dict]]], now: float) -> list[dict]:
    """Sets "fixed" on the detections of a look that were always there: earlier holds the camera's earlier looks
    of the last FIXED_WINDOW_S as (when, detections), with their fixed ones. Always there: in FIXED_SHARE of the
    looks since the first one that had it (FIXED_LOOKS of them or more), and that first one FIXED_SPAN_S ago or
    more. Counted from its first look, not over the whole window: a camera whose stills get another model (a
    couch is "car" to one and "couch" to the next) has its furniture named fixed again after hours, not days.
    The same list is returned."""
    if len(earlier) < FIXED_LOOKS:
        return dets
    for d in dets:
        seen = [t for t, old in earlier if any(o["name"] == d["name"] and iou(o["box"], d["box"]) >= FIXED_IOU
                                               for o in old)]
        if not seen or now - min(seen) < FIXED_SPAN_S:
            continue
        since = sum(1 for t, _ in earlier if t >= min(seen))
        if since >= FIXED_LOOKS and len(seen) >= FIXED_SHARE * since:
            d["fixed"] = True
    return dets


def fixed_names(dets: list[dict]) -> str:
    """The detections that are always there, by name: "car x2, tractor" ("" when none)."""
    names: dict[str, int] = {}
    for d in dets:
        if d.get("fixed"):
            names[d["name"]] = names.get(d["name"], 0) + 1
    return ", ".join(n if c == 1 else f"{n} x{c}" for n, c in names.items())


GREW = 1.5                       # a box whose area changed this many times is said to have grown or shrunk


def _centre(box) -> tuple[float, float]:
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def _grew(t: dict) -> float:
    """How many times the area of a track's box grew from its first picture to its last (under 1: it shrank)."""
    a0, a1 = t["first"][2] * t["first"][3], t["last"][2] * t["last"][3]
    return a1 / a0 if a0 > 0 and a1 > 0 else 0.0


WHEELS = 0.08                    # the lower edge of a box went this far up or down the picture


def headed(t: dict) -> str:
    """"away" from the camera or "nearer", for a vehicle's track that travelled; "" where that is not sure. Measured
    where it stands: a camera looks down on the ground, so the wheels of what drives away go up in the picture. The box's
    size must not speak against it; alone it says too little (a car that comes into the picture from below is cut by its
    edge, and its box hardly shrinks). In nine days at the first site's gate no look that named one direction for all it
    saw said another than this (80 looks)."""
    if str(t.get("name") or "").lower() not in FIRST_NAMES["vehicle"] or not travelled(t):
        return ""
    up, g = (t["first"][1] + t["first"][3]) - (t["last"][1] + t["last"][3]), _grew(t)
    return "away" if up >= WHEELS and 0 < g <= 1.1 else "nearer" if up <= -WHEELS and g >= 1 / 1.1 else ""


def way_words(tracks: list[dict], lit: str | None = None) -> list[dict]:
    """The direction of the vehicles the trackers followed (the tracks of all of them), where it is one for all: what the
    observer is told last, after the pictures ([] when it is not sure). Two cars left the first site one behind the other,
    and the round lamps on the second's rear were headlights to the observer, "came in", in 23 of 24 answers; so it was with
    these words among the trackers' lines before the pictures (47 of 48). After the pictures: 11 of 48, and 60 of 60 other
    looks were told as rightly as before.
    Two tracks that say the same are enough when others are not sure and none says the opposite: three models follow one
    car, and the one that found it late has hardly seen it move (16 days of the first site's gate: 23 more looks with these
    words, none of them wrong). Two leaving cars that had gone without them were told as "came in" in 18 of 18 and 13 of 16
    answers, with them in none of 12 and 1 of 24.
    lit: what the light told (behind_words), said in this place when the tracks are not sure and none says the opposite."""
    each = [headed(t) for t in tracks if str(t.get("name") or "").lower() in FIRST_NAMES["vehicle"] and travelled(t)]
    ways = set(each) - {""}
    if len(ways) != 1 or ("" in each and len(each) - each.count("") < 2):
        return [{"type": "text", "text": lit}] if lit and ways <= {"away"} else []
    told = "THE DIRECTION IS MEASURED (on all pictures of the clip; this is no hint): every vehicle that the trackers followed "
    return [{"type": "text", "text": told + ("came TOWARDS the camera." if ways == {"nearer"} else (
        "drove AWAY from the camera, and none came towards it. The side it shows is the REAR: the lamps on it are tail lights, "
        "however bright and white they look, not headlights. A vehicle behind it that shows the same side drives the same "
        "way."))}]


def track_summary(tracks: list[dict], region: str | None, frames: int) -> str:
    """The tracks in words for the observer: those that travelled first, then those that stayed and stirred, each
    with where and when; what stood still with nothing changing under it (furniture, a parked car, a false box on
    a fixed thing) only by name, so that eight couches and clocks do not push the cat out of the list. One that
    travelled is told from the centre of its first box to that of its last, and whether its box grew or shrank:
    a car coming towards the camera and one driving away read alike on a sheet of small pictures at night (a look
    at a gate said "leaving" of headlights that came down the drive; the track's box grew 16 times)."""
    if not tracks:
        return f"no track in {frames} frames"
    measured = any("stir" in t for t in tracks)
    fake, moving, staying, still = [], [], [], []
    for t in tracks:
        (fake if whole(t["first"]) or whole(t["last"]) else still if not alive(t) else
         moving if travelled(t) else staying).append(t)
    told = (moving + staying + ([] if measured else still))[:8]
    parts = []
    for t in told:
        (x0, y0), (x1, y1), g = _centre(t["first"]), _centre(t["last"]), _grew(t)
        how = (f"moved {t['moved']:.2f} from ({x0:.2f},{y0:.2f}) to ({x1:.2f},{y1:.2f})"
               + (f", its box {'grew' if g > 1 else 'shrank'} {max(g, 1 / g):.{0 if max(g, 1 / g) >= 10 else 1}f}x"
                  if g and max(g, 1 / g) >= GREW else "")) if travelled(t) else \
            (f"stayed where it was and stirred (the picture changed under it in {t['stir_frames']} of its "
             f"frames)") if alive(t) else "stood still"
        parts.append(f"{t['name']} #{t['id']} in {t['frames']}/{frames} frames, conf {t['conf']:.2f}, {how}, "
                     f"{'inside' if track_in_region(t, region) else 'outside'} the region, {t['t0']:.1f}-{t['t1']:.1f} s")
    left = len(moving) + len(staying) + (0 if measured else len(still)) - len(told)
    if left:
        parts.append(f"(+{left} more)")
    if measured and still:
        names: dict[str, int] = {}
        for t in still:
            names[t["name"]] = names.get(t["name"], 0) + 1
        shown = [f"{n} x{c}" if c > 1 else n for n, c in sorted(names.items(), key=lambda kv: -kv[1])[:12]]
        parts.append(f"stood still with nothing changing under them (furniture, parked things, false boxes on "
                     f"fixed things): {', '.join(shown)}{' and more' if len(names) > 12 else ''}")
    parts += [f"{t['name']} #{t['id']} over the whole picture (a false box, not a thing)" for t in fake[:2]]
    return "; ".join(parts)


LIGHT_MOVED = 0.2     # a strong light went through the dark picture (tools/vision_server.py, Light: "moved")


def travelling_light(light: dict | None) -> bool:
    return bool(light) and light["moved"] >= LIGHT_MOVED


def light_words(light: dict | None, clip_from: float | None) -> str | None:
    """A strong light's way through a dark clip, for the observer; None when none travelled. A car that comes in by
    night before a camera without a lamp of its own is glare to every model and in every still: on a wet evening the
    object models saw "a cat" in it, and the observer an insect at the lens; the sheet's stills, 4 s apart, had
    missed the second in which two lamps crossed the picture. The light's way was the same at every arrival that was
    measured (four), and the other way round at the two departures."""
    if not travelling_light(light):
        return None
    def at(t):
        return time.strftime("%H:%M:%S", time.localtime(clip_from + t)) if clip_from is not None else f"{t:.1f} s"
    way = ", ".join(f"{at(t)} at ({x:.2f},{y:.2f})" for t, x, y in light["path"])
    return (f"a strong light travelled through the dark picture (measured on all pictures of the clip; it took up to "
            f"{light['part']:.0%} of it): {way}. Something with lamps went through the view along this way (a vehicle; "
            f"on foot, somebody with a torch): real, also when the stills show glare alone and no body. A beam from a "
            f"far road, a reflection, a lamp switched on and an insect at the lens do not travel like this. Which way it "
            f"went says whether it came or left.")


LAMP_LIT = 0.25       # a vehicle's lamps lit at least this part of the dark picture (tools/vision_server.py, Light: "lit"),
LAMP_ROSE_S = 0.4     # and their glow grew for this long before they shone in it ("rise"): a lamp switched on is there
LAMP_STAYS = 0.02     # at once, and moves less than this


def no_vehicles_lamp(light: dict | None) -> bool:
    """A strong light in a dark picture that shows nothing a vehicle's lamps show: neither two of them side by side nor
    much of the picture lit (somebody on foot with a torch, for one). False where nothing was measured."""
    return bool(light) and "lit" in light and light["pairs"] < 2 and light["lit"] < LAMP_LIT


def lamp_words(light: dict | None) -> str | None:
    """What was measured of a strong light in a dark picture, for the observer: whose light it can be. Shown a torch
    carried in on foot, a torch held to the ground and a floodlight that went on (painted into a gate's own night), the
    first site's observer said "a vehicle came in" 30 times of 30: the site's notes call a light that stays at the gate
    and grows a car. With these words the floodlight was a lamp 10 times of 12, the torches still a vehicle in two
    answers of three: Diane.whose_light sees to those. None for a light of an older vision server."""
    if not light or "lit" not in light:
        return None
    says = "whose light it is, MEASURED on all pictures of the clip (it goes before what the notes say about lights): "
    lit = f"{light['lit']:.0%} of the picture"
    if light["pairs"] >= 2:
        return (f"{says}two lamps of one size side by side at one height in {light['pairs']} pictures, lighting {lit}: the two "
                f"lamps of a vehicle.")
    if no_vehicles_lamp(light):
        return (f"{says}it lit only {lit} (a vehicle's lamps: a quarter and more), and no two lamps stood side by side: not "
                f"known to be a vehicle, it can be somebody on foot with a torch. Unless a vehicle's body is seen: what=other, "
                f"real, or person when one is seen.")
    if light["rise"] < LAMP_ROSE_S and light["moved"] < LAMP_STAYS:
        return (f"{says}it was there at once, {light['rise']:.1f} s after the first glow, and has not moved since; no two lamps "
                f"side by side: a lamp that was switched on, NOT a vehicle, whose glow grows before its lamps show, and "
                f"moves. light_change, not real, unless a body is seen.")
    return (f"{says}it lit {lit}, its glow growing for {light['rise']:.1f} s before the lamp itself showed: a vehicle's lamps "
            f"light a dark place so widely, a torch in a hand does not.")


def behind_words(behind: float | None, clip_from: float | None) -> str | None:
    """Ground that was lit before any lamp showed (tools/vision_server.py, Light.behind), for the observer. Said as the
    fact it is: the tail lights of a leaving car are as white as headlights to a black-and-white camera, and the
    first site's observer said "came in" of such looks in 12 of 27 answers, with this told as a hint in 11 of 27, in
    these words in none of 34."""
    if behind is None:
        return None
    at = time.strftime("%H:%M:%S", time.localtime(clip_from + behind)) if clip_from is not None else f"{behind:.1f} s"
    return (f"THE DIRECTION IS MEASURED (on all pictures of the clip; this is no hint): the ground near the camera was lit "
            f"from {at} on while no lamp was in the picture yet, so the lamps came from behind the camera. A vehicle in "
            f"these pictures drives AWAY from the camera, and the two lamps it shows are its tail lights, however bright "
            f"and white they look: not headlights.")


def zoom_moment(track: dict | None, clip_from: float | None) -> float | None:
    """The moment the tracker saw the zoom's track best (largest and surest), as a time of day: the clip's real
    start (Sara begins a clip at the key picture before the moment asked for, up to seconds earlier, and says so)
    plus the track's best moment in the clip. None without a track, its best moment or the clip's start."""
    if not track or clip_from is None or (track.get("best") or {}).get("t") is None:
        return None
    return clip_from + track["best"]["t"]


def anything_found(site_in: list[dict], tracks: list[dict], region: str | None, min_conf: float) -> bool:
    """For the vision gate: a site detection in the region that is not always there (mark_fixed), or a moving
    track there, at min_conf."""
    if any(d["conf"] >= min_conf and not whole(d["box"]) and not d.get("fixed") for d in site_in):
        return True
    return any(t["conf"] >= min_conf and travelled(t) and not whole(t["first"]) and track_in_region(t, region)
               for t in tracks)


# What the local models are sure of by themselves, for a first word before the observer has looked (Diane.first_word).
# Measured on the first site's ledger, a day of looks after the trackers began to say "alive" (635 looks): a living
# track named person at 0.7 or more over 5 pictures or more stood in 66 looks; the observer called 65 of them a
# person, 1 another real thing, none nothing real; of the observer's 75 person looks it stood in 65. Vehicles 4 of 4.
# (The observer reads the trackers' lines, so the two are not independent; a still's detection alone said less: 17
# of the 75.)
FIRST_CONF = 0.7
FIRST_FRAMES = 5
FIRST_NAMES = {"person": {"person"},
               "vehicle": {"car", "truck", "bus", "van", "motorcycle", "bicycle", "tractor", "vehicle"}}


def sure_of(tracks: list[dict], conf: float = FIRST_CONF, frames: int = FIRST_FRAMES) -> list[str]:
    """The kinds ("person", "vehicle") of which a tracker followed a living thing surely enough to say so before
    the observer looks, a person first; [] when none."""
    names = {str(t.get("name") or "").lower() for t in tracks
             if alive(t) and t["conf"] >= conf and t["frames"] >= frames
             and not whole(t["first"]) and not whole(t["last"])}
    return [kind for kind, known in FIRST_NAMES.items() if names & known]


def nobody_there(vis: dict) -> bool:
    """The local models looked, the still and the clip, and found no person at all, however unsure: a person the
    observer names then is weak. 14 of the first site's 1055 person looks in six days were so; of the 11 that opened
    an episode 3 were surely people, and a table's feet in the sun were "legs with dark trousers". A tracked person who
    never stirred counts as found: with those left out it would be 94 looks, most of them of people who sat still."""
    if vis.get("full") is None or vis.get("general") is None:
        return False                            # they did not look: nothing speaks against it
    still = [d for d in (vis.get("site_in") or []) + (vis.get("site_out") or []) if not d.get("fixed")]
    return not any(str(t.get("name") or "").lower() in FIRST_NAMES["person"]
                   for t in still + (vis.get("tracks_all") or []))


def zoom_track(tracks: list[dict], region: str | None = None, min_conf: float = 0.3) -> dict | None:
    """The track the zoom picture is about: the longest one that travelled; when nothing travelled, the one that
    stayed and stirred the longest, where Sara gave no region (motion found by sizes) or the track lies in it (a
    thing stirring elsewhere does not take the zoom away from where the pictures changed)."""
    best, rank = None, None
    for t in tracks:
        if not alive(t) or t["conf"] < min_conf or whole(t["first"]) or whole(t["last"]):
            continue
        if travelled(t):
            r = (1, t["frames"])
        elif track_in_region(t, region):
            r = (0, t.get("stir_frames", 0))
        else:
            continue
        if rank is None or r > rank:
            best, rank = t, r
    return best


def track_zoom(tracks: list[dict], region: str | None = None,
               min_conf: float = 0.3) -> tuple[float, float, float, float] | None:
    """Where the thing was: the first and last boxes of zoom_track's track together (and the box where it was
    seen best), with a margin, as a region for the zoom picture (Sara's region is where the key pictures changed,
    which can be a light, not the thing)."""
    best = zoom_track(tracks, region, min_conf)
    if best is None:
        return None
    boxes = [best["first"], best["last"]] + ([best["best"]["box"]] if (best.get("best") or {}).get("box") else [])
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    w, h = max(x1 - x0, 0.12), max(y1 - y0, 0.12)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = min(1.0, w * 1.4), min(1.0, h * 1.4)
    x, y = min(max(0.0, cx - w / 2), 1.0 - w), min(max(0.0, cy - h / 2), 1.0 - h)
    return round(x, 4), round(y, 4), round(w, 4), round(h, 4)
