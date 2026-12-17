"""The free middle tier: Ultralytics models (tools/vision_server.py, in venv-detect) on Sara's pictures.

- the full picture of the moment Sara found the motion: noa's site model (this site's animals)
- a short clip of the event: tracked by YOLO26x (COCO) and by YOLOE-26x with the camera's own vocabulary
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

from . import config
from .policy import overlap, parse_region

PYTHON = os.environ.get("DIANE_VISION_PYTHON", str(config.HOME / "venv-detect" / "bin" / "python"))
DEVICE = os.environ.get("DIANE_DETECT_DEVICE", "1")   # raptor's second GPU

# What the open model looks for when a camera's policy names nothing else (the site's subjects, in English).
DEFAULT_VOCAB = ["person", "car", "truck", "van", "motorcycle", "bicycle", "tractor", "dog", "cat", "fox",
                 "wild boar", "badger", "deer", "rabbit", "squirrel", "nutria", "rat", "duck", "goose", "swan",
                 "heron", "cormorant", "hawk", "crow", "pigeon", "chicken", "bird", "horse", "smoke", "fire"]

MOVED = 0.02   # a track whose centre travels less than this (fraction of the diagonal) stood still
WHOLE = 0.8    # a box over more than this part of the picture is the picture itself (night noise), not a thing


def whole(box) -> bool:
    return box[2] * box[3] > WHOLE


class Vision:
    def __init__(self, conf: float = 0.20):
        self.args = [PYTHON, str(config.HOME / "tools" / "vision_server.py"), "--device", DEVICE, "--conf", str(conf)]
        self.p: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self) -> None:
        log = open(config.DATA / "vision.log", "a")
        self.p = subprocess.Popen(self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                  text=True, bufsize=1)
        line = self.p.stdout.readline()
        if not line.startswith("{") or not json.loads(line).get("ready"):
            raise RuntimeError("the vision server did not start (data/vision.log)")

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
        return self.ask({"op": "detect", "model": model, "image": str(image), "vocab": vocab})["detections"]

    def track(self, video: Path, model: str = "general", vocab: list[str] | None = None, fps: float = 10) -> dict:
        return self.ask({"op": "track", "model": model, "video": str(video), "vocab": vocab, "fps": fps})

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
    if not tracks:
        return f"no track in {frames} frames"
    parts = []
    for t in tracks[:8]:
        if whole(t["first"]) or whole(t["last"]):
            parts.append(f"{t['name']} #{t['id']} over the whole picture (a false box, not a thing)")
            continue
        how = "stood still" if t["moved"] < MOVED else \
            f"moved {t['moved']:.2f} from ({t['path'][0][0]:.2f},{t['path'][0][1]:.2f}) to ({t['path'][-1][0]:.2f},{t['path'][-1][1]:.2f})"
        parts.append(f"{t['name']} #{t['id']} in {t['frames']}/{frames} frames, conf {t['conf']:.2f}, {how}, "
                     f"{'inside' if track_in_region(t, region) else 'outside'} the region, {t['t0']:.1f}-{t['t1']:.1f} s")
    more = f" (+{len(tracks) - 8} more)" if len(tracks) > 8 else ""
    return "; ".join(parts) + more


def anything_found(site_in: list[dict], tracks: list[dict], region: str | None, min_conf: float) -> bool:
    """For the vision gate: a site detection in the region, or a moving track there, at min_conf."""
    if any(d["conf"] >= min_conf and not whole(d["box"]) for d in site_in):
        return True
    return any(t["conf"] >= min_conf and t["moved"] >= MOVED and not whole(t["first"]) and track_in_region(t, region)
               for t in tracks)


def track_zoom(tracks: list[dict], min_conf: float = 0.3) -> tuple[float, float, float, float] | None:
    """Where the thing went: the longest moving track's first and last boxes together, with a margin, as a region
    for the zoom picture (Sara's region is where the key pictures changed, which can be a light, not the thing)."""
    best = None
    for t in tracks:
        if t["moved"] < MOVED or t["conf"] < min_conf or whole(t["first"]) or whole(t["last"]):
            continue
        if best is None or t["frames"] > best["frames"]:
            best = t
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
