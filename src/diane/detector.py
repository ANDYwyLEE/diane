"""The free middle tier: Ultralytics models (tools/vision_server.py, in venv-detect) on Sara's pictures.

- the full picture of the moment Sara found the motion: the site's own model when the settings name one, else the
  general model
- a short clip of the event: tracked by the general model (YOLO26x, COCO) and by the open model (YOLOE-26x) with
  the camera's own vocabulary; the server keeps the clip's best picture of the main thing, boxes drawn

A track is alive (the vision server says) when its centre travelled and the picture changed under its box at all,
or when it stayed where it was while the picture changed under its box (a cat at its bowl, a duck preening: to a
tracker they stand as still as the couch). The zoom the observer gets and the words it reads go by that; the vision
gate, the episodes and the second look count what travelled.

Without venv-detect (or with [vision] enabled = false) Diane goes on without it: the models judge from pictures alone.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading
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


class Vision:
    def __init__(self):
        s = config.current()
        self.python = s.vision_python or str(config.venv_python(config.HOME / "venv-detect"))
        self.enabled = bool(s.vision) and Path(self.python).exists()
        if s.vision and not self.enabled:
            log.warning("vision: %s is missing; the models judge from pictures alone (README: venv-detect)", self.python)
        self.has_site = bool(s.site_model)
        self.args = [self.python, str(config.HOME / "tools" / "vision_server.py"), "--device", str(s.vision_device),
                     "--conf", str(s.vision_conf), "--general-model", s.general_model, "--open-model", s.open_model,
                     "--whisper-model", s.voice_model if s.voice == "local" else "large-v3-turbo",
                     *(["--site-model", s.site_model] if s.site_model else [])]
        self.p: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self) -> None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        log = open(config.DATA / "vision.log", "a", encoding="utf-8")
        self.p = subprocess.Popen(self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        line = self.p.stdout.readline()
        if not line.startswith("{") or not json.loads(line).get("ready"):
            raise RuntimeError("the vision server did not start (DATA/vision.log)")

    def ask(self, req: dict) -> dict:
        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self._start()
            self.p.stdin.write(json.dumps(req) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        r = json.loads(line) if line.startswith("{") else {"ok": False, "error": "no answer"}
        if not r.get("ok"):
            raise RuntimeError(r.get("error", "the vision server gave no answer"))
        return r

    def detect(self, image: Path, model: str = "site", vocab: list[str] | None = None) -> list[dict]:
        if model == "site" and not self.has_site:
            model = "general"
        return self.ask({"op": "detect", "model": model, "image": str(image), "vocab": vocab})["detections"]

    def track(self, video: Path, model: str = "general", vocab: list[str] | None = None, fps: float = 10,
              best_image: Path | None = None, ignore: list | None = None) -> dict:
        """Tracks in the clip; with best_image the server also writes the clip's best picture of its main thing
        (the longest track that is alive, where it is largest and surest), every track's box drawn: reply["best"].
        ignore: regions (x, y, w, h) where the camera's owner said that what changes is no motion: a thing that
        stays there is not alive for the picture changing under it (lamps that twinkle)."""
        return self.ask({"op": "track", "model": model, "video": str(video), "vocab": vocab, "fps": fps,
                         **({"best_image": str(best_image)} if best_image else {}),
                         **({"ignore": [list(r) for r in ignore]} if ignore else {})})

    def transcribe(self, audio: Path, language: str = "", fallback: str = "") -> dict:
        """Speech to text: {"text", "language", "probability", "seconds"} (requirements-detect: faster-whisper)."""
        return self.ask({"op": "transcribe", "audio": str(audio), "language": language, "fallback": fallback})

    def close(self) -> None:
        if self.p and self.p.poll() is None:
            self.p.kill()
            self.p.wait()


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
    if not dets:
        return "nothing"
    return ", ".join(f"{d['name']} {d['conf']:.2f}" for d in sorted(dets, key=lambda d: -d["conf"])[:8])


def track_summary(tracks: list[dict], region: str | None, frames: int) -> str:
    """The tracks in words for the observer: those that travelled first, then those that stayed and stirred, each
    with where and when; what stood still with nothing changing under it (furniture, a parked car, a false box on
    a fixed thing) only by name, so that eight couches and clocks do not push the cat out of the list."""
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
        how = (f"moved {t['moved']:.2f} from ({t['path'][0][0]:.2f},{t['path'][0][1]:.2f}) to "
               f"({t['path'][-1][0]:.2f},{t['path'][-1][1]:.2f})") if travelled(t) else \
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


def anything_found(site_in: list[dict], tracks: list[dict], region: str | None, min_conf: float) -> bool:
    """For the vision gate: a site detection in the region, or a moving track there, at min_conf."""
    if any(d["conf"] >= min_conf and not whole(d["box"]) for d in site_in):
        return True
    return any(t["conf"] >= min_conf and travelled(t) and not whole(t["first"]) and track_in_region(t, region)
               for t in tracks)


def track_zoom(tracks: list[dict], region: str | None = None,
               min_conf: float = 0.3) -> tuple[float, float, float, float] | None:
    """Where the thing was: the first and last boxes of the longest track that travelled together, with a margin,
    as a region for the zoom picture (Sara's region is where the key pictures changed, which can be a light, not
    the thing). When nothing travelled: the track that stayed and stirred the longest, where Sara gave no region
    (motion found by sizes) or the track lies in it; a thing stirring elsewhere does not take the zoom away from
    where the pictures changed."""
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
    if best is None:
        return None
    a, b = best["first"], best["last"]
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    w, h = max(x1 - x0, 0.12), max(y1 - y0, 0.12)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = min(1.0, w * 1.4), min(1.0, h * 1.4)
    x, y = min(max(0.0, cx - w / 2), 1.0 - w), min(max(0.0, cy - h / 2), 1.0 - h)
    return round(x, 4), round(y, 4), round(w, 4), round(h, 4)
