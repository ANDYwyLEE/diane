"""Diane's eyes for objects: Ultralytics models behind one line protocol (a JSON request per line on standard
input, a JSON answer per line on standard output). Runs under Diane's own venv-detect (newest Ultralytics, torch
with CUDA). Models are loaded on first use and stay:

  site     noa's YOLOv9c: COCO's 80 classes and this site's tractor, fox, badger, roe deer, wild boar, donkey,
           rabbit, raccoon, animal
  general  YOLO26x, Ultralytics' newest base model (COCO's 80 classes): detection and tracking
  open     YOLOE-26x, open vocabulary: finds and tracks the words it is given (each camera's own list)

Requests:
  {"op": "detect", "model": M, "image": PATH, "vocab": [...]}       -> {"ok", "detections": [...], "ms"}
  {"op": "track", "model": M, "video": PATH, "vocab": [...]}        -> {"ok", "tracks": [...], "frames", "ms"}
A detection: {"name", "conf", "box": [x, y, w, h] as fractions}. A track: {"id", "name", "frames", "conf" (mean),
"first", "last" (boxes), "moved" (centre's travel as a fraction of the picture's diagonal), "path" (up to 6
centres), "t0", "t1" (seconds into the video)}.

    vision_server.py [--device D] [--conf C] [--imgsz N]
"""
import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
MODELS = {
    "site": os.environ.get("DIANE_NOA_MODEL", str(Path.home() / "noa" / "models" / "yolov9c_noa.pt")),
    "general": "yolo26x.pt",
    "open": "yoloe-26x-seg.pt",
}


class Eyes:
    def __init__(self, device: str, conf: float, imgsz: int):
        self.device, self.conf, self.imgsz = device, conf, imgsz
        self.models = {}
        self.vocab = {}

    def model(self, key: str, vocab=None):
        from ultralytics import YOLO, YOLOE
        if key not in self.models:
            path = MODELS[key]
            self.models[key] = YOLOE(path) if key == "open" else YOLO(path)
        m = self.models[key]
        if key == "open":
            words = tuple(vocab or ())
            if not words:
                raise ValueError("the open model needs a vocabulary")
            if self.vocab.get(key) != words:
                try:
                    m.set_classes(list(words), m.get_text_pe(list(words)))
                except (TypeError, AttributeError):
                    m.set_classes(list(words))
                self.vocab[key] = words
        return m

    def _boxes(self, r):
        h, w = r.orig_shape
        out = []
        if r.boxes is None:
            return out
        ids = r.boxes.id.tolist() if r.boxes.id is not None else [None] * len(r.boxes)
        for box, cls, conf, tid in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist(), r.boxes.conf.tolist(), ids):
            x0, y0, x1, y1 = box
            out.append({"name": str(r.names[int(cls)]).lower(), "conf": round(float(conf), 3),
                        "box": [round(x0 / w, 4), round(y0 / h, 4), round((x1 - x0) / w, 4), round((y1 - y0) / h, 4)],
                        "id": int(tid) if tid is not None else None})
        return out

    def detect(self, req):
        m = self.model(req["model"], req.get("vocab"))
        r = m.predict(req["image"], conf=self.conf, device=self.device, verbose=False,
                      **({"imgsz": self.imgsz} if self.imgsz else {}))[0]
        dets = self._boxes(r)
        for d in dets:
            d.pop("id", None)
        return {"detections": dets}

    def track(self, req):
        m = self.model(req["model"], req.get("vocab"))
        tracks, frames, fps = {}, 0, req.get("fps") or 10
        for r in m.track(req["video"], stream=True, persist=False, tracker=req.get("tracker", "bytetrack.yaml"),
                         conf=self.conf, device=self.device, verbose=False,
                         **({"imgsz": self.imgsz} if self.imgsz else {})):
            for d in self._boxes(r):
                if d["id"] is None:
                    continue
                t = tracks.setdefault(d["id"], {"id": d["id"], "names": {}, "frames": 0, "confs": [],
                                                "boxes": [], "t": []})
                t["names"][d["name"]] = t["names"].get(d["name"], 0) + 1
                t["frames"] += 1
                t["confs"].append(d["conf"])
                t["boxes"].append(d["box"])
                t["t"].append(frames / fps)
            frames += 1
        out = []
        for t in tracks.values():
            b0, b1 = t["boxes"][0], t["boxes"][-1]
            c = [(b[0] + b[2] / 2, b[1] + b[3] / 2) for b in t["boxes"]]
            moved = math.dist(c[0], c[-1]) / math.sqrt(2)
            step = max(1, len(c) // 6)
            out.append({"id": t["id"], "name": max(t["names"], key=t["names"].get), "frames": t["frames"],
                        "conf": round(sum(t["confs"]) / len(t["confs"]), 3), "first": b0, "last": b1,
                        "moved": round(moved, 4), "path": [[round(x, 3), round(y, 3)] for x, y in c[::step][:6]],
                        "t0": round(t["t"][0], 2), "t1": round(t["t"][-1], 2)})
        out.sort(key=lambda t: (-t["frames"], -t["conf"]))
        return {"tracks": out, "frames": frames}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="1")
    ap.add_argument("--conf", type=float, default=0.20)
    ap.add_argument("--imgsz", type=int, default=0)
    a = ap.parse_args()
    (HOME / "models").mkdir(exist_ok=True)
    os.chdir(HOME / "models")              # Ultralytics downloads its weights into the working folder
    # Answers go to the real standard output; whatever else prints there (download bars, notes) goes to stderr.
    answers = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    eyes = Eyes(a.device, a.conf, a.imgsz)

    def say(obj):
        answers.write(json.dumps(obj) + "\n")
        answers.flush()

    say({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        t = time.monotonic()
        try:
            req = json.loads(line)
            res = eyes.detect(req) if req["op"] == "detect" else eyes.track(req)
            res.update(ok=True, ms=int((time.monotonic() - t) * 1000))
        except Exception as e:  # one bad request must not end the server
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        say(res)


if __name__ == "__main__":
    main()
