"""The free middle tier: noa's detector on the full picture of the moment Sara's motion was found."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

from . import config
from .policy import overlap, parse_region

NOA_PYTHON = os.environ.get("DIANE_NOA_PYTHON", str(Path.home() / "noa" / "python3.14" / "bin" / "python"))
NOA_MODEL = os.environ.get("DIANE_NOA_MODEL", str(Path.home() / "noa" / "models" / "yolov9c_noa.pt"))
DEVICE = os.environ.get("DIANE_DETECT_DEVICE", "1")   # raptor's second GPU


class Detector:
    def __init__(self, imgsz: int = 0, conf: float = 0.20):
        self.args = [NOA_PYTHON, str(config.HOME / "tools" / "detect_server.py"), NOA_MODEL,
                     "--imgsz", str(imgsz), "--conf", str(conf), "--device", DEVICE]
        self.p: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.info: dict = {}

    def _start(self) -> None:
        self.p = subprocess.Popen(self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        line = self.p.stdout.readline()
        self.info = json.loads(line) if line.startswith("{") else {}
        if not self.info.get("ready"):
            raise RuntimeError("the detector did not start")

    def detect(self, path: Path) -> list[dict]:
        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self._start()
            self.p.stdin.write(str(path) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        r = json.loads(line) if line.startswith("{") else {"ok": False}
        if not r.get("ok"):
            raise RuntimeError(r.get("error", "the detector gave no answer"))
        return r["detections"]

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


def summary(dets: list[dict]) -> str:
    if not dets:
        return "nothing"
    return ", ".join(f"{d['name']} {d['conf']:.2f}" for d in sorted(dets, key=lambda d: -d["conf"])[:8])
