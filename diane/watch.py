"""The standing loop: Sara's events in, the free filter, the detector, the first look, the second look for what
matters, the supervisor's regular review, and the report. One process (systemd user unit diane.service)."""
from __future__ import annotations

import json
import logging
import queue
import signal
import threading
import time
from collections import defaultdict
from pathlib import Path

import anthropic

from . import config, report, sara, saracfg
from .detector import Detector, split_by_region, summary
from .ledger import Ledger
from .policy import Policy, parse_region
from .supervisor import Supervisor
from .triage import describe, judge, merge, pictures_dir

log = logging.getLogger("diane")


class Diane:
    def __init__(self, dry: bool = False):
        self.s = config.Settings.load()
        self.ledger = Ledger()
        self.policy = Policy.load()
        self.dry = dry                     # dry: no model calls (pictures, detector and ledger only)
        self.client = None if dry else anthropic.Anthropic()
        self.detector = Detector()
        self.sup = Supervisor(self.client, self.s, self.ledger, self.policy) if self.client else None
        self.pending: dict[str, list[dict]] = defaultdict(list)   # camera -> events waiting to be looked at
        self.pending_lock = threading.Lock()
        self.ready: queue.Queue[str] = queue.Queue()               # cameras with something waiting
        self.verify_q: queue.Queue[int] = queue.Queue()
        self.stop = threading.Event()
        self.cam_info: dict[str, dict] = {}
        self.cam_info_at = 0.0
        self.policy_lock = threading.Lock()

    # -- helpers
    def watched(self, cam: str | None) -> bool:
        if not cam or cam in config.NEVER:
            return False
        return not self.s.cameras or cam in self.s.cameras

    def info(self, cam: str) -> dict:
        if time.time() - self.cam_info_at > 3600:
            try:
                self.cam_info = sara.cameras()
                self.cam_info_at = time.time()
            except sara.SaraError as e:
                log.warning("sara cameras: %s", e)
        return self.cam_info.get(cam, {})

    def over_budget(self) -> bool:
        return self.ledger.spent_today() >= self.s.budget_usd_per_day

    # -- events in
    def follow(self) -> None:
        while not self.stop.is_set():
            try:
                for cam, ev in sara.follow():
                    if self.stop.is_set():
                        break
                    self.take(cam, ev)
            except Exception as e:  # Sara restarted, a bad line: start following again
                log.warning("follow: %s", e)
            self.stop.wait(5)

    def take(self, cam: str, ev: dict) -> None:
        if not self.watched(cam):
            return
        kind = ev.get("kind")
        if kind in ("motion", "sound") and ev.get("state") != "end":
            return                                    # an event is judged once, by its end record
        with self.policy_lock:
            d = self.policy.decide(cam, ev, self.ledger.looked_recently(cam))
        if not d.go:
            self.ledger.add_event(cam, ev, "dropped", d.reason)
            return
        eid = self.ledger.add_event(cam, ev, "queued")
        row = dict(self.ledger.q("SELECT * FROM events WHERE id=?", (eid,))[0])
        with self.pending_lock:
            first = not self.pending[cam]
            self.pending[cam].append(row)
        if first:
            threading.Timer(self.s.settle_seconds, self.ready.put, (cam,)).start()

    # -- the first look
    def worker(self) -> None:
        while not self.stop.is_set():
            try:
                cam = self.ready.get(timeout=1)
            except queue.Empty:
                continue
            with self.pending_lock:
                rows, self.pending[cam] = self.pending[cam], []
            if rows:
                try:
                    self.look(cam, rows)
                except Exception as e:
                    log.exception("look %s: %s", cam, e)
                    for r in rows:
                        self.ledger.update("events", r["id"], status="error", reason=str(e)[:300])

    def look(self, cam: str, rows: list[dict]) -> None:
        g = merge(cam, rows)
        lead = rows[0]["id"]
        for r in rows[1:]:
            self.ledger.update("events", r["id"], status="merged", group_id=lead)
        self.ledger.update("events", lead, group_id=lead)
        pc = self.policy.camera(cam)
        d = pictures_dir(cam, g["t_from"])
        stem = f"e{lead}"
        # The full picture of the moment the motion was found (or the middle of the event), for the detector.
        at = g["region_at"] or (g["t_from"] + g["t_to"]) / 2
        full = d / f"{stem}-full.jpg"
        dets_in, dets_out, notes = [], [], []
        try:
            sara.look_still(cam, at, full, width=1920)
            dets = self.detector.detect(full)
            dets_in, dets_out = split_by_region(dets, g["region"])
        except sara.SaraError as e:
            notes.append(f"full still: {e.code}")
            full = None
        except Exception as e:
            notes.append(f"detector: {e}")
        if pc.get("detector_gate") == "on" and full is not None:
            good = [x for x in dets_in if x["conf"] >= pc.get("detector_min_conf", 0.35)]
            if not good:
                self.ledger.update("events", lead, status="dropped", reason="detector: nothing in the region")
                self._save_dry(cam, g, lead, None, None, full, dets_in, dets_out, "detector gate")
                return
        sheet, zoom, more = self.pictures(cam, g, stem, full)
        notes += more
        if sheet is None and zoom is None:
            self.ledger.update("events", lead, status="expired", reason="; ".join(notes)[:300])
            return
        if self.dry or self.over_budget():
            status = "dry" if self.dry else "over_budget"
            self.ledger.update("events", lead, status=status)
            self._save_dry(cam, g, lead, sheet, zoom, full, dets_in, dets_out, status)
            return
        content = describe(cam, self.info(cam), g, pc, sheet, zoom)
        det_text = (f"Local detector (YOLOv9c trained on COCO and this site's animals; good by day, weaker on small "
                    f"things at night), on the full picture at the moment the motion was found: inside the region: "
                    f"{summary(dets_in)}; elsewhere in the picture: {summary(dets_out)}.")
        content.insert(1, {"type": "text", "text": det_text})
        v, usage, ms = judge(self.client, self.s.triage_model, self.s.triage_effort, content)
        cost = config.cost_usd(self.s.triage_model, usage)
        self.ledger.add_spend(self.s.triage_model, "triage", usage, cost)
        vid = self.ledger.insert(
            "verdicts", event_id=lead, camera=cam, model=self.s.triage_model, t_from=g["t_from"], t_to=g["t_to"],
            region=g["region"], real=int(v.real), what=v.what, label=v.label, count=v.count, severity=v.severity,
            confidence=v.confidence, reason=v.reason, escalate=int(v.escalate), sheet=str(sheet or ""),
            zoom=str(zoom or ""), input_tokens=usage.input_tokens, output_tokens=usage.output_tokens, cost=cost,
            ms=ms, created=time.time())
        self.ledger.update("events", lead, status="triaged")
        self._detections(vid, full, dets_in, dets_out)
        log.info("%s %s: %s s%d c%.2f %s (%d ms, $%.4f)", cam, time.strftime("%H:%M:%S", time.localtime(g["t_from"])),
                 v.label, v.severity, v.confidence, "real" if v.real else "false", ms, cost)
        if v.real and v.severity >= 1:
            try:
                sara.note(cam, "diane", "diane-first-look", g["t_from"], g["t_to"], v.label,
                          {"what": v.what, "count": v.count, "severity": v.severity, "confidence": v.confidence,
                           "verdict": vid}, region=g["region"])
            except sara.SaraError as e:
                log.warning("note %s: %s", cam, e)
        if (v.severity >= self.s.verify_min_severity or v.escalate) and self.sup:
            if self.ledger.verifies_last_hour(cam) < self.s.verify_per_camera_per_hour:
                self.verify_q.put(vid)

    def pictures(self, cam: str, g: dict, stem: str, full: Path | None) -> tuple[Path | None, Path | None, list[str]]:
        """The sheet across the event from Sara, and the zoom cut locally out of the full still."""
        d = pictures_dir(cam, g["t_from"])
        notes = []
        sheet = d / f"{stem}-sheet.jpg"
        span = max(0.0, g["t_to"] - g["t_from"])
        tiles = 4 if span < 4 else 6 if span < 20 else 9
        try:
            sara.look_sheet(cam, g["t_from"] - 2, g["t_to"] + 1, sheet, tiles=tiles)
        except sara.SaraError as e:
            notes.append(f"sheet: {e.code}")
            sheet = None
        zoom = None
        if g["region"] and full is not None:
            zoom = d / f"{stem}-zoom.jpg"
            try:
                crop(full, parse_region(g["region"]), zoom)
            except Exception as e:
                notes.append(f"zoom: {e}")
                zoom = None
        return sheet, zoom, notes

    def _detections(self, vid: int | None, full, dets_in, dets_out) -> None:
        if vid is None:
            return
        self.ledger.insert("detections", verdict_id=vid, full=str(full or ""),
                           inside=json.dumps(dets_in), outside=json.dumps(dets_out), created=time.time())

    def _save_dry(self, cam, g, lead, sheet, zoom, full, dets_in, dets_out, why) -> None:
        self.ledger.insert("detections", verdict_id=None, event_id=lead, full=str(full or ""),
                           inside=json.dumps(dets_in), outside=json.dumps(dets_out), created=time.time(),
                           note=f"{why}; sheet={sheet or ''}; zoom={zoom or ''}")

    # -- the second look
    def verifier(self) -> None:
        while not self.stop.is_set():
            try:
                vid = self.verify_q.get(timeout=1)
            except queue.Empty:
                continue
            if self.over_budget():
                continue
            try:
                row = self.ledger.q("SELECT * FROM verdicts WHERE id=?", (vid,))[0]
                iid = self.sup.verify(row, self.info(row["camera"]))
                inc = self.ledger.q("SELECT * FROM incidents WHERE id=?", (iid,))[0]
                log.info("verified %s: %s s%d confirmed=%s notify=%s", row["camera"], inc["label"], inc["severity"],
                         bool(inc["confirmed"]), bool(inc["notify_now"]))
                report.incident(self.ledger, inc)
                if inc["confirmed"] and inc["severity"] >= 1:
                    sara.note(row["camera"], "diane", "diane-second-look", row["t_from"], row["t_to"], inc["label"],
                              {"severity": inc["severity"], "incident": iid, "notify_now": bool(inc["notify_now"])},
                              region=row["region"] or None)
            except Exception as e:
                log.exception("verify %s: %s", vid, e)

    # -- the supervisor's regular review
    def reviewer(self) -> None:
        while not self.stop.wait(60):
            if not self.sup or self.over_budget():
                continue
            for cam in self.review_due():
                try:
                    self.review(cam)
                except Exception as e:
                    log.exception("review %s: %s", cam, e)

    def review_due(self) -> list[str]:
        due = []
        for (cam,) in self.ledger.q("SELECT DISTINCT camera FROM verdicts"):
            last = self.ledger.last_review(cam) or 0
            if time.time() - last < self.s.review_every_hours * 3600:
                continue
            n = self.ledger.q("SELECT COUNT(*) FROM verdicts WHERE camera=? AND created>?", (cam, last))[0][0]
            if n >= self.s.review_min_events:
                due.append(cam)
        return due

    def review(self, cam: str) -> dict:
        try:
            motion = saracfg.read_motion(cam)
        except Exception:
            motion = {"--motion-ignore": [], "--motion-area": []}
        out = self.sup.review(cam, self.info(cam), motion)
        new = {k: out[k] for k in ("min_seconds", "sizes_only", "sound", "max_per_10min", "instructions", "severity")}
        new["ignore"] = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["ignore"]]
        new["watch"] = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["watch"]]
        for k in ("detector_gate", "detector_min_conf"):
            if k in out:
                new[k] = out[k]
        with self.policy_lock:
            before, after = self.policy.set_camera(cam, new)
            self.policy.save()
        if before != after:
            self.ledger.insert("changes", camera=cam, created=time.time(), what="policy", by="supervisor",
                               before=json.dumps(before, ensure_ascii=False), after=json.dumps(after, ensure_ascii=False),
                               reason=out["reason"], applied=1)
        if out["change_sara"]:
            self.sara_change(cam, out, motion)
        report.review(self.ledger, cam, out)
        return out

    def sara_change(self, cam: str, out: dict, motion: dict) -> None:
        ignore = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["sara_motion_ignore"]]
        area = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["sara_motion_area"]]
        before = json.dumps(motion)
        after = json.dumps({"--motion-ignore": ignore, "--motion-area": area})
        last = self.ledger.last_change(cam, "sara")
        error = None
        applied = 0
        if self.s.sara_changes != "direct":
            error = "proposed only: the owner has not allowed direct changes"
        elif cam in config.NEVER:
            error = "never changed by Diane"
        elif last and time.time() - last < self.s.sara_change_min_hours * 3600:
            error = f"the last Sara change of this camera was less than {self.s.sara_change_min_hours} h ago"
        else:
            why = saracfg.check(ignore, area)
            if why:
                error = why
            else:
                try:
                    saracfg.write_motion(cam, ignore, area)
                    sara.restart(cam)
                    applied = 1
                except Exception as e:
                    error = str(e)[:300]
        self.ledger.insert("changes", camera=cam, created=time.time(), what="sara", by="supervisor", before=before,
                           after=after, reason=out["reason"], applied=applied, error=error)
        log.info("sara change %s: %s %s", cam, "applied" if applied else "not applied", error or after)

    # -- run
    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        threads = [threading.Thread(target=self.follow, name="follow", daemon=True)]
        threads += [threading.Thread(target=self.worker, name=f"look{i}", daemon=True) for i in range(self.s.workers)]
        threads += [threading.Thread(target=self.verifier, name="verify", daemon=True),
                    threading.Thread(target=self.reviewer, name="review", daemon=True)]
        for t in threads:
            t.start()
        log.info("Diane runs: %s, budget $%.2f a day, spent today $%.4f", "dry (no models)" if self.dry else
                 f"{self.s.triage_model} + {self.s.supervisor_model}", self.s.budget_usd_per_day, self.ledger.spent_today())
        try:
            while not self.stop.wait(1):
                pass
        except KeyboardInterrupt:
            self.stop.set()
        self.detector.close()
        log.info("Diane stopped")


def crop(src: Path, region, dst: Path, max_width: int = 768) -> None:
    from PIL import Image
    with Image.open(src) as im:
        w, h = im.size
        x, y, rw, rh = region
        box = (int(x * w), int(y * h), int(min(1.0, x + rw) * w), int(min(1.0, y + rh) * h))
        c = im.crop(box)
        if c.width > max_width:
            c = c.resize((max_width, int(c.height * max_width / c.width)))
        c.save(dst, quality=90)
