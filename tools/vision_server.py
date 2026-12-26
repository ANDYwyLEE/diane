"""Diane's eyes for objects: Ultralytics models behind one line protocol (a JSON request per line on standard
input, a JSON answer per line on standard output). Runs under Diane's own venv-detect (newest Ultralytics, torch
with CUDA). Models are loaded on first use and stay:

  site     an optional detector trained for the site (--site-model), run on full stills
  NAME     more detectors of the site's own, each under its name (--model NAME=PATH): a camera's stills can have
           a model of their own (a gate's model sees the gate, not the lounge)
  general  YOLO26x, Ultralytics' newest base model (COCO's 80 classes): detection and tracking
  open     YOLOE-26x, open vocabulary: finds and tracks the words it is given (each camera's own list)

Requests:
  {"op": "detect", "model": M, "image": PATH, "vocab": [...]}       -> {"ok", "detections": [...], "ms"}
  {"op": "transcribe", "audio": PATH, "language": "" or a code, "fallback": a code}
      -> {"ok", "text", "language", "probability", "seconds", "ms"}: speech to text with faster-whisper (loaded on
      the first request; the language detected, or the fallback when the detection is unsure)
  {"op": "track", "model": M, "video": PATH, "vocab": [...], "best_image": PATH (optional),
   "ignore": [[x, y, w, h], ...] (optional)}                        -> {"ok", "tracks": [...], "frames", "best", "ms"}
A detection: {"name", "conf", "box": [x, y, w, h] as fractions}. A track: {"id", "name", "frames", "conf" (mean),
"first", "last" (boxes), "moved" (centre's travel as a fraction of the picture's diagonal), "stir" (the part of its
frames in which the picture changed under its box), "stir_frames" (how many), "alive", "path" (up to 6 centres),
"t0", "t1" (seconds into the video), "best": {"t", "box", "conf"} (where it is largest and surest)}.

A thing is alive when its centre travelled (and the picture changed under its box at all: a box that drifts on a
couch travels too), or when it stayed where it was while the picture changed under its box (a cat at its bowl, a
duck preening, a person at a desk: to a tracker they stand as still as the couch). A light going on changes the
picture everywhere and counts for nobody; lamps that twinkle do change under their boxes, so a thing that stays
inside one of the "ignore" regions (where the camera's owner said that what changes is no motion) is alive only
when it travels.
With best_image the clip's best picture of its main thing (the longest track that travels, else the longest that
is alive) is written there with every track's box drawn, and "best" says which: {"path", "track", "name", "t",
"box", "conf"}.
"light" (null when there was none): a strong light that shone in a dark picture, {"moved", "part", "path"}: how far
its centre went from its first to its last picture (as "moved" of a track), the most of the picture it took, and up
to 6 of its places [seconds, x, y].

    vision_server.py [--device auto|cpu|0|1] [--conf C] [--imgsz N] [--site-model PATH] [--general-model PATH]
                     [--open-model PATH] [--model NAME=PATH ...]
"""
import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
MODELS = {"site": None, "general": "yolo26x.pt", "open": "yoloe-26x-seg.pt"}
IDLE_S = 20.0  # nothing asked for this long: the graphics memory that is only kept goes back to the card (give_back)
MOVED = 0.02   # as src/diane/detector.py: a track whose centre travels less stayed where it was
WHOLE = 0.8    # a box over more of the picture is the picture itself (night noise)
# A thing that stays is alive when the picture changed under its box. Measured on 1,414 kept clips of a site
# (2026-12): by the numbers below 63 % of the tracks of living things that stay are alive, 2 % of the furniture's.
STIR_WIDTH = 320      # the grey picture the change is measured on
STIR_BACK = 3         # against the picture this many steps earlier (0.3 s at 10 pictures a second)
STIR_LEVEL = 10.0     # grey levels (of 255) a pixel must change by; more where the picture is grainy
STIR_PART = 0.05      # the picture changed under a box when this part of the box did; the box stirred when
STIR_OVER = 4.0       # that is also this many times the part that changed outside it (a light changes both)
STIR = 0.2            # a track that stays is alive when this part of its frames stirred,
STIR_FRAMES = 3       # and at least this many
# A strong light in a dark picture: a car at night is glare to a camera whose own lamp is off, no box and no body.
# Measured on 1,540 kept clips of all cameras between 16:30 and 9:00, 100 of them dark: a light over 1 % of the
# picture travelled over 0.2 (as "moved") at one gate only, and was a car each time; lamps that go on one after the
# other in rooms stay at 0.17 and below.
LIGHT_DARK = 20.0     # the picture's middle grey (of 255) in its darkest moment, at most
LIGHT_LEVEL = 235     # a pixel this bright shines
LIGHT_PART = 0.01     # it is a strong light when this part of the picture shines (a clock in the picture is less),
LIGHT_FRAMES = 4      # in at least this many pictures
# Ground lit by lamps that are not in the picture: a car behind the camera. On 51 kept clips of a gate in the dark, the
# lower half of the picture was lit 1.6 to 2.4 s before any lamp showed at all 7 departures, and at no arrival (10) or
# light of the road, nor on the 29 dark clips of the other cameras.
GROUND_LEVEL = 25     # grey levels a pixel of the lower half must gain on the clip's first picture,
GROUND_PART = 0.08    # over this part of the lower half,
GROUND_FRAMES = 5     # in at least this many pictures without a lamp,
GROUND_LAMP = 0.0004  # before a lamp shows: this part of the picture shines (0.0001 to 0.001 told the same),
GROUND_S = 6.0        # at most this many seconds after the ground lit up
# What tells a vehicle's lamps from another light (detector.lamp_words). On the 18 kept clips of a gate in the dark in
# which a vehicle came or left, a second after its lamps shone: it had lit 0.36 to 1.0 of the picture, or 0.26 with two
# lamps seen side by side (as in 14 of the 18), its glow growing for 0.4 s and more; painted torches lit 0.2 at most.
PAIR_WIDTH = 640      # looked for on a picture this wide
PAIR_SIZE = 6         # each lamp has at least this many of its pixels
PAIR_AWAY = 6         # and this many away from what shone before
LAMP_PAIR = 0.35      # two lamps: the smaller has at least this part of the larger one's size,
LAMP_LEAN = 1.5       # they stand this many times farther apart sideways than in height,
LAMP_APART = 0.35     # and no farther apart than this part of the picture's width
DRIFT_FRAMES = 5      # a track that travels over this many frames and the picture never changed under it: a box
                      # drifting on a fixed thing


class Change:
    """Which pixels of the clip's pictures changed against the picture STIR_BACK steps earlier."""

    def __init__(self):
        self.past = []
        self.grey = None          # the last picture, small and grey

    def step(self, img):
        """(mask of changed pixels, the part of the picture that changed); (None, 0) for the first pictures. The
        bar rises with the picture's own grain, and with it when most of the picture changes at once (a lamp, the
        infrared switching): then nothing counts as changed."""
        import cv2
        import numpy as np
        h, w = img.shape[:2]
        small = cv2.resize(img, (STIR_WIDTH, max(1, round(STIR_WIDTH * h / w))), interpolation=cv2.INTER_AREA)
        grey = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small, (3, 3), 0)
        self.grey = grey
        self.past.append(grey)
        if len(self.past) <= STIR_BACK:
            return None, 0.0
        diff = cv2.absdiff(grey, self.past.pop(0))
        mask = diff > max(STIR_LEVEL, 3.0 * float(np.median(diff)) + 4.0)
        return mask, float(mask.mean())

    @staticmethod
    def under(mask, wide: float, box) -> tuple[bool, bool]:
        """(the picture changed under this box, it stirred: changed there and not as much around it); the box as
        fractions, wide the part of the whole picture that changed."""
        h, w = mask.shape
        x0, y0 = min(w - 1, max(0, int(box[0] * w))), min(h - 1, max(0, int(box[1] * h)))
        x1 = max(x0 + 1, min(w, math.ceil((box[0] + box[2]) * w)))
        y1 = max(y0 + 1, min(h, math.ceil((box[1] + box[3]) * h)))
        area = (x1 - x0) * (y1 - y0)
        part = float(mask[y0:y1, x0:x1].mean())
        outside = max(0.0, wide * w * h - part * area) / max(1, w * h - area)
        return part >= STIR_PART, part >= STIR_PART and part >= STIR_OVER * outside


class Light:
    """The way of a strong light through a dark clip: the centre of all that shines, picture by picture. Small lights
    that are there from the first picture on (the clock in the picture, a lamp far off) are no part of it."""

    def __init__(self):
        self.dark, self.way, self.fixed = 255.0, [], None
        self.first, self.ground, self.lamp = None, [], None     # the first picture's lower half; when it was lit; a lamp
        self.start, self.lit, self.glow, self.pairs = None, 0.0, None, 0    # the first picture; the most of it that was
        # lit since; when that began; the pictures with two lamps side by side
        self.there = None                                       # what shone in the first picture (pair)

    def step(self, grey, t: float, img=None) -> None:
        """The clip's next picture, small and grey (Change.grey), t seconds into it; img: the picture itself, for the two
        lamps of a vehicle, which run into one light on the small one."""
        import numpy as np
        self.dark = min(self.dark, float(np.median(grey)))
        shines = grey >= LIGHT_LEVEL
        if self.fixed is None:
            self.fixed = shines if shines.mean() < LIGHT_PART else shines & False
        shines = shines & ~self.fixed
        part = float(shines.mean())
        if self.start is None:
            self.start = grey.astype(np.int16)
        if self.dark <= LIGHT_DARK:
            lit = float((grey - self.start >= GROUND_LEVEL).mean())
            self.lit = max(self.lit, lit)
            if self.glow is None and lit >= 2 * LIGHT_PART:
                self.glow = t
            self.pairs += self.pair(grey if img is None else img, lit >= LIGHT_PART)
        low = grey[grey.shape[0] // 2:].astype(np.int16)
        if self.first is None:
            self.first = low
        if self.lamp is None and part >= GROUND_LAMP:
            self.lamp = t
        elif self.lamp is None and float((low - self.first >= GROUND_LEVEL).mean()) >= GROUND_PART:
            self.ground.append(t)
        if part >= LIGHT_PART:
            y, x = np.nonzero(shines)
            self.way.append((t, float(x.mean() + 0.5) / grey.shape[1], float(y.mean() + 0.5) / grey.shape[0], part))

    def pair(self, img, lit: bool) -> bool:
        """Whether the two largest lights stand side by side, as large as each other: a vehicle's two lamps. What shone
        in the first picture (the clock in the picture: two of its figures stand like that) and close to it is left out;
        lit: nothing is looked for before the picture is lit at all."""
        import cv2
        import numpy as np
        h, w = img.shape[:2]
        if w > PAIR_WIDTH:
            img = cv2.resize(img, (PAIR_WIDTH, max(1, round(PAIR_WIDTH * h / w))), interpolation=cv2.INTER_AREA)
        grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        shines = (grey >= LIGHT_LEVEL).astype(np.uint8)
        if self.there is None:
            self.there = cv2.dilate(shines, np.ones((2 * PAIR_AWAY + 1,) * 2, np.uint8))
        if not lit:
            return False
        n, _, stats, at = cv2.connectedComponentsWithStats(shines & (1 - self.there))
        if n < 3:
            return False
        size = stats[1:, cv2.CC_STAT_AREA]
        a, b = np.argsort(size)[::-1][:2]
        dx, dy = np.abs(at[a + 1] - at[b + 1])
        return bool(size[b] >= max(PAIR_SIZE, LAMP_PAIR * size[a]) and dx > LAMP_LEAN * dy
                    and dx < LAMP_APART * grey.shape[1])

    def told(self) -> dict | None:
        if self.dark > LIGHT_DARK or len(self.way) < LIGHT_FRAMES:
            return None
        a, z, n = self.way[0], self.way[-1], len(self.way)
        some = [self.way[round(i * (n - 1) / 5)] for i in range(6)] if n > 6 else self.way
        return {"moved": round(math.dist(a[1:3], z[1:3]) / math.sqrt(2), 3), "part": round(max(w[3] for w in self.way), 3),
                "path": [[round(t, 1), round(x, 2), round(y, 2)] for t, x, y, _ in some],
                "lit": round(self.lit, 2), "pairs": self.pairs,
                "rise": round(a[0] - (self.glow if self.glow is not None else a[0]), 1)}

    def behind(self) -> float | None:
        """When the ground near the camera lit up, before the lamps that lit it came into the dark picture: they were
        behind the camera. None when it was not so."""
        if self.dark > LIGHT_DARK or self.lamp is None or len(self.ground) < GROUND_FRAMES \
                or self.lamp - self.ground[0] > GROUND_S:
            return None
        return round(self.ground[0], 1)


def inside(box, region) -> float:
    """The part of the box that lies in the region (both [x, y, w, h] as fractions)."""
    w = min(box[0] + box[2], region[0] + region[2]) - max(box[0], region[0])
    h = min(box[1] + box[3], region[1] + region[3]) - max(box[1], region[1])
    return max(0.0, w) * max(0.0, h) / max(box[2] * box[3], 1e-9)


class Eyes:
    def __init__(self, device: str, conf: float, imgsz: int, at_a_time: int = 1):
        self.device, self.conf, self.imgsz, self.at_a_time = device, conf, imgsz, max(1, at_a_time)
        self.skip = 0                         # pictures left out at the beginning of the clip in hand (track)
        self.models = {}
        self.vocab = {}
        self.texts = {}                       # words -> what the open model makes of them (model)

    def model(self, key: str, vocab=None):
        from ultralytics import YOLO, YOLOE
        if key not in self.models:
            path = MODELS[key]
            if not path:
                raise ValueError(f"no {key} model is set")
            self.models[key] = YOLOE(path) if key == "open" else YOLO(path)
            self.models[key].add_callback("on_predict_start", self._skip)
        m = self.models[key]
        if key == "open":
            words = tuple(vocab or ())
            if not words:
                raise ValueError("the open model needs a vocabulary")
            if self.vocab.get(key) != words:
                # Ultralytics loads its text model from the disk for every get_text_pe: 3 to 5 s on a busy computer,
                # and each camera has words of its own. What it makes of the same words is always the same: kept.
                try:
                    if words not in self.texts:
                        self.texts[words] = m.get_text_pe(list(words))
                    m.set_classes(list(words), self.texts[words])
                except (TypeError, AttributeError):
                    m.set_classes(list(words))
                self.vocab[key] = words
        return m

    def _skip(self, predictor):
        for _ in range(self.skip):
            predictor.dataset.cap.grab()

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

    def load(self, req):
        """The model in memory and used once, on nothing."""
        import numpy as np
        m = self.model(req["model"], req.get("vocab"))
        m.predict(np.zeros((720, 1280, 3), dtype=np.uint8), conf=self.conf, device=self.device, verbose=False,
                  **({"imgsz": self.imgsz} if self.imgsz else {}))
        return {}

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
        # A clip begins at the key picture before the moment asked for, up to 10 s early: skip_s leaves that out. A
        # track's times and picture numbers count from the clip's begin all the same.
        fps = req.get("fps") or 10
        skipped = self.skip = max(0, int((req.get("skip_s") or 0) * fps))
        try:
            return self._track(m, req, fps, skipped)
        finally:
            self.skip = 0

    def _track(self, m, req, fps, skipped):
        # at_a_time: that many of the clip's pictures go to the GPU together; the tracks are the same, the time about
        # half (8 on an RTX 4090 that another program used too: 50.7 -> 26.9 ms a picture, measured 2026-12-24).
        tracks, frames = {}, skipped
        change, light, ignore = Change(), Light(), req.get("ignore") or []
        limit, cut = int(req.get("max_frames") or 0), False
        for r in m.track(req["video"], stream=True, persist=False, tracker=req.get("tracker", "bytetrack.yaml"),
                         conf=self.conf, device=self.device, verbose=False,
                         **({"batch": self.at_a_time} if self.at_a_time > 1 else {}),
                         **({"imgsz": self.imgsz} if self.imgsz else {})):
            mask, wide = change.step(r.orig_img)
            light.step(change.grey, frames / fps, r.orig_img)
            for d in self._boxes(r):
                if d["id"] is None:
                    continue
                t = tracks.setdefault(d["id"], {"id": d["id"], "names": {}, "frames": 0, "confs": [],
                                                "boxes": [], "t": [], "fi": [], "best": None, "seen": 0,
                                                "changed": 0, "stirred": 0})
                t["names"][d["name"]] = t["names"].get(d["name"], 0) + 1
                t["frames"] += 1
                if mask is not None:
                    changed, stirred = Change.under(mask, wide, d["box"])
                    t["seen"] += 1
                    t["changed"] += changed
                    t["stirred"] += stirred
                t["confs"].append(d["conf"])
                t["boxes"].append(d["box"])
                t["t"].append(frames / fps)
                t["fi"].append(frames)
                score = d["conf"] * math.sqrt(max(d["box"][2] * d["box"][3], 1e-6))
                if (t["best"] is None or score > t["best"][0]) and d["box"][2] * d["box"][3] <= WHOLE:
                    t["best"] = (score, frames, d["box"], d["conf"])
            frames += 1
            if limit and frames - skipped >= limit:       # a long clip: its first part only, so that one long event does
                cut = True                      # not hold every other camera's look for a minute
                break
        out = []
        for t in tracks.values():
            b0, b1 = t["boxes"][0], t["boxes"][-1]
            c = [(b[0] + b[2] / 2, b[1] + b[3] / 2) for b in t["boxes"]]
            t["moved"] = moved = math.dist(c[0], c[-1]) / math.sqrt(2)
            stir = t["stirred"] / t["seen"] if t["seen"] else 0.0
            if moved >= MOVED:
                alive = t["changed"] > 0 or t["seen"] < DRIFT_FRAMES
            else:
                alive = t["stirred"] >= STIR_FRAMES and stir >= STIR and \
                    not any(inside(b0, q) >= 0.5 for q in ignore)
            step = max(1, len(c) // 6)
            best = t["best"]
            out.append({"id": t["id"], "name": max(t["names"], key=t["names"].get), "frames": t["frames"],
                        "conf": round(sum(t["confs"]) / len(t["confs"]), 3), "first": b0, "last": b1,
                        "moved": round(moved, 4), "stir": round(stir, 3), "stir_frames": t["stirred"],
                        "alive": alive,
                        "path": [[round(x, 3), round(y, 3)] for x, y in c[::step][:6]],
                        "t0": round(t["t"][0], 2), "t1": round(t["t"][-1], 2),
                        "best": {"t": round(best[1] / fps, 2), "box": best[2], "conf": best[3]} if best else None})
        out.sort(key=lambda t: (-t["frames"], -t["conf"]))
        res = {"tracks": out, "frames": frames - skipped, "best": None, "cut": cut, "light": light.told(),
               "behind": light.behind()}
        if req.get("best_image"):
            res["best"] = self._best_picture(req["video"], req["best_image"], tracks, out, fps)
        return res

    @staticmethod
    def _frame(video, index):
        """Picture number index of the video (read through: exact, and these clips are short)."""
        import cv2
        cap = cv2.VideoCapture(str(video))
        try:
            img = None
            for _ in range(index + 1):
                ok, img = cap.read()
                if not ok:
                    return None
            return img
        finally:
            cap.release()

    def _best_picture(self, video, path, tracks, out, fps):
        """The best picture of what was alive in the clip. One or a few things: the main one (the longest track
        that travels, else the longest that stirs where it stays) where it is largest and surest, its box bright,
        the others' thin (no names: a local model's name can be wrong, the caption says what it is), and an
        enlarged inset of it when it is small. Many things (a flock): the moment the most are in sight, as it is.
        None when nothing was alive (furniture, a parked car)."""
        import cv2
        moving = [t for t in out if t["best"] and t["frames"] >= 3 and t["alive"]
                  and t["first"][2] * t["first"][3] <= WHOLE]
        if not moving:
            return None
        moving.sort(key=lambda t: t["moved"] < MOVED)       # those that travel first; each kind longest first
        ids = {t["id"] for t in moving}
        if len(moving) >= 4:
            counts = {}
            for tid in ids:
                for fi, b in zip(tracks[tid]["fi"], tracks[tid]["boxes"]):
                    if b[2] * b[3] <= WHOLE:
                        counts[fi] = counts.get(fi, 0) + 1
            fi, n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            if n >= 4:
                img = self._frame(video, fi)
                if img is None:
                    return None
                cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
                return {"path": str(path), "track": None, "name": moving[0]["name"], "t": round(fi / fps, 2),
                        "box": None, "conf": None, "crowd": n}
        main = moving[0]
        fi = tracks[main["id"]]["best"][1]
        clean = self._frame(video, fi)
        if clean is None:
            return None
        img = clean.copy()
        h, w = img.shape[:2]
        th = max(2, w // 400)
        boxes = []
        for tid in ids:
            t = tracks[tid]
            if fi in t["fi"]:
                b = t["boxes"][t["fi"].index(fi)]
                boxes.append(b)
                if tid != main["id"]:
                    cv2.rectangle(img, (int(b[0] * w), int(b[1] * h)), (int((b[0] + b[2]) * w), int((b[1] + b[3]) * h)),
                                  (200, 200, 200), max(1, th // 2))
        x, y, bw, bh = main["best"]["box"]
        cv2.rectangle(img, (int(x * w), int(y * h)), (int((x + bw) * w), int((y + bh) * h)), (0, 215, 255), th)
        if bw * bh < 0.02:
            # a small thing: a square around it, three times its size (at least a tenth of the width), enlarged into
            # the corner that hides the fewest boxes
            side = max(bw * w, bh * h) * 3
            side = min(max(side, w * 0.1), h * 0.9)
            cx, cy = (x + bw / 2) * w, (y + bh / 2) * h
            x0 = int(min(max(cx - side / 2, 0), w - side))
            y0 = int(min(max(cy - side / 2, 0), h - side))
            size = int(min(w, h) * 0.45)
            pad = th * 4
            corners = [(ix, iy) for ix in (pad, w - size - pad) for iy in (pad, h - size - pad)]

            def hidden(c):
                ix, iy = c
                over = sum(1 for b in boxes + [[x0 / w, y0 / h, side / w, side / h]]
                           if b[0] * w < ix + size and (b[0] + b[2]) * w > ix and b[1] * h < iy + size
                           and (b[1] + b[3]) * h > iy)
                return over, -((ix + size / 2 - cx) ** 2 + (iy + size / 2 - cy) ** 2)

            ix, iy = min(corners, key=hidden)
            crop = clean[y0:y0 + int(side), x0:x0 + int(side)]
            img[iy:iy + size, ix:ix + size] = cv2.resize(crop, (size, size), interpolation=cv2.INTER_CUBIC)
            cv2.rectangle(img, (ix, iy), (ix + size, iy + size), (0, 215, 255), th)
            cv2.rectangle(img, (x0, y0), (x0 + int(side), y0 + int(side)), (0, 215, 255), max(1, th // 2))
        cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return {"path": str(path), "track": main["id"], "name": main["name"], "t": round(fi / fps, 2),
                "box": main["best"]["box"], "conf": main["best"]["conf"]}


class Ears:
    """Speech to text (faster-whisper), loaded on the first voice message. The audio is decoded by ffmpeg, not by
    faster-whisper's own PyAV call (which newer PyAV refuses)."""
    SURE = 0.5          # a detected language below this probability is replaced by the fallback

    def __init__(self, model: str, device: str | None):
        self.name, self.device, self.m = model, device, None

    def _load(self):
        import ctranslate2
        from faster_whisper import WhisperModel
        dev, index = "cpu", 0
        d = (self.device or "auto").lower()
        if d != "cpu" and ctranslate2.get_cuda_device_count() > 0:
            dev = "cuda"
            digits = d.rsplit(":", 1)[-1]
            index = int(digits) if digits.isdigit() else 0
        self.m = WhisperModel(self.name, device=dev, device_index=index,
                              compute_type="float16" if dev == "cuda" else "int8",
                              download_root=str(HOME / "models" / "whisper"))

    @staticmethod
    def _pcm(path: str):
        import numpy as np
        raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1",
                              "-ar", "16000", "-"], capture_output=True, check=True, timeout=120).stdout
        return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0

    def transcribe(self, req):
        if self.m is None:
            self._load()
        audio = self._pcm(req["audio"])
        lang = req.get("language") or None
        segs, info = self.m.transcribe(audio, language=lang, vad_filter=True)
        text = "".join(s.text for s in segs).strip()
        if not lang and req.get("fallback") and info.language_probability < self.SURE \
                and info.language != req["fallback"]:
            segs, info = self.m.transcribe(audio, language=req["fallback"], vad_filter=True)
            text = "".join(s.text for s in segs).strip()
        return {"text": text, "language": info.language, "probability": round(info.language_probability, 3),
                "seconds": round(len(audio) / 16000, 1)}


def settings(argv: list[str] | None = None) -> argparse.Namespace:
    """The command line, with the models it names put into MODELS."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="auto")
    ap.add_argument("--conf", type=float, default=0.20)
    ap.add_argument("--imgsz", type=int, default=0)
    ap.add_argument("--at-a-time", type=int, default=1)
    ap.add_argument("--site-model", default="")
    ap.add_argument("--model", action="append", default=[], metavar="NAME=PATH",
                    help="a detector of your own under a name of its own, for {\"op\": \"detect\", \"model\": NAME}")
    ap.add_argument("--general-model", default=MODELS["general"])
    ap.add_argument("--open-model", default=MODELS["open"])
    ap.add_argument("--whisper-model", default="large-v3-turbo")
    a = ap.parse_args(argv)
    MODELS.update(site=os.path.expanduser(a.site_model) or None, general=a.general_model, open=a.open_model)
    for own in a.model:
        name, _, path = own.partition("=")
        if name and path and name not in ("site", "general", "open"):
            MODELS[name] = os.path.expanduser(path)
    return a


def give_back() -> None:
    """The graphics memory PyTorch keeps for the next picture, back to the card's other programs. Clips of many sizes
    pile it up: two servers that had looked for nine hours held 6.5 and 8.4 GB, where the same models at work use 1.1
    (measured 2026-12-26). It takes 10 ms; the looks after it took 11.8 and 10.9 s, the one before 11.0 s."""
    cuda = getattr(sys.modules.get("torch"), "cuda", None)
    if cuda is not None and cuda.is_initialized():
        cuda.empty_cache()


def main() -> None:
    a = settings()
    (HOME / "models").mkdir(exist_ok=True)
    os.chdir(HOME / "models")              # Ultralytics downloads its weights into the working folder
    # Answers go to the real standard output; whatever else prints there (download bars, notes) goes to stderr.
    answers = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    eyes = Eyes(None if a.device == "auto" else a.device, a.conf, a.imgsz, a.at_a_time)
    ears = Ears(a.whisper_model, None if a.device == "auto" else a.device)

    def say(obj):
        answers.write(json.dumps(obj) + "\n")
        answers.flush()

    say({"ready": True})
    sys.stdin.reconfigure(encoding="utf-8")
    idle = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if idle:
            idle.cancel()
        t = time.monotonic()
        try:
            req = json.loads(line)
            op = req["op"]
            res = eyes.detect(req) if op == "detect" else ears.transcribe(req) if op == "transcribe" \
                else eyes.load(req) if op == "load" else eyes.track(req)
            res.update(ok=True, ms=int((time.monotonic() - t) * 1000))
        except Exception as e:  # one bad request must not end the server
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        say(res)
        idle = threading.Timer(IDLE_S, give_back)
        idle.daemon = True
        idle.start()


if __name__ == "__main__":
    main()
