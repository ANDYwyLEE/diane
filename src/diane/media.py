"""What Diane keeps to show what happened.

Every first look leaves pictures in DATA/pictures/DAY/CAMERA (Sara's sheet across the event, the full still, a zoom)
and the clip the trackers ran on (the event and 2 s around it, 10 pictures a second); the vision server adds the
clip's best picture of its main thing (boxes drawn, an enlarged inset when the thing is small; for a flock the moment
the most are in sight). When a real episode is over, its keepsake goes to DATA/media/DAY/epN/:

  picture.jpg     the best picture of the look that shows the episode best
  clip.mp4        that look's clip
  timelapse.mp4   for a long episode, up to 15 minutes of it (Sara's key pictures) played in about 30 s
  sheet.jpg       stills across the episode

These are what the report, the gallery page, Sara's note and the messages carry. Sara's memory holds the last
minutes only (its --recent), so the picture and the clip are taken at the look, not at the end.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path

from . import config, sara

log = logging.getLogger("diane")

SARA_CLIP_MAX_S = 900          # Sara makes clips of at most 15 minutes


def media_dir(ep: dict) -> Path:
    d = config.DATA / "media" / time.strftime("%Y-%m-%d", time.localtime(ep["t_start"])) / f"ep{ep['id']}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _link(src: str | Path | None, dst: Path) -> str | None:
    """dst as a hard link to src (a copy across file systems); None when src is missing."""
    if not src or not Path(src).exists():
        return None
    try:
        if dst.exists():
            dst.unlink()
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return str(dst)


def looks(ledger, episode_id: int) -> list[dict]:
    """The episode's first looks with what they left: the best picture and clip (detections), the second look."""
    rows = ledger.q(
        "SELECT v.id, v.t_from, v.t_to, v.label, v.count, v.severity, v.confidence, v.sheet, v.zoom, "
        "d.full, d.best, d.clip, i.severity AS i_severity, i.confirmed AS i_confirmed "
        "FROM verdicts v LEFT JOIN detections d ON d.verdict_id = v.id "
        "LEFT JOIN incidents i ON i.verdict_id = v.id WHERE v.episode_id=? ORDER BY v.t_from", (episode_id,))
    out = []
    for r in rows:
        r = dict(r)
        r["best"] = json.loads(r["best"]) if r.get("best") else None
        r["sev"] = r["severity"] if r["i_severity"] is None else (r["i_severity"] if r["i_confirmed"] else 0)
        out.append(r)
    return out


def picture_of(look: dict) -> str | None:
    """A look's best picture: the vision server's (boxes, inset), else the full still of the moment (the whole
    scene: a zoom can be a light change's empty corner), the zoom, the sheet."""
    for p in ((look.get("best") or {}).get("path"), look.get("full"), look.get("zoom"), look.get("sheet")):
        if p and Path(p).exists():
            return p
    return None


def choose(items: list[dict], hint: int | None = None) -> dict | None:
    """The look that shows the episode best: the narrator's choice (a verdict id) when it has a picture; else the
    most severe, with a picture of its own thing, the most counted, the surest."""
    if not items:
        return None
    if hint:
        for lk in items:
            if lk["id"] == hint and picture_of(lk):
                return lk
    return max(items, key=lambda lk: (lk["sev"], bool(lk.get("best")), picture_of(lk) is not None,
                                      lk["count"] or 0, lk["confidence"] or 0))


def keep(ledger, ep: dict, hint: int | None = None, sheet: str | None = None) -> dict:
    """The keepsake of a real episode that is over (see the module's text); its paths, for the ledger."""
    s = config.current()
    items = looks(ledger, ep["id"])
    lk = choose(items, hint)
    d = media_dir(ep)
    out: dict = {"look": lk["id"] if lk else None}
    if lk:
        out["picture"] = _link(picture_of(lk), d / "picture.jpg")
        out["clip"] = _link(lk.get("clip"), d / "clip.mp4")
    out["sheet"] = _link(sheet, d / "sheet.jpg")
    lasted = ep["t_last"] - ep["t_start"]
    if lasted >= s.timelapse_from_s:
        out["timelapse"] = timelapse(ep, d / "timelapse.mp4", lk["t_from"] if lk else None)
    return {k: v for k, v in out.items() if v is not None}


def timelapse(ep: dict, path: Path, around: float | None = None) -> str | None:
    """Up to 15 minutes of the episode, the key pictures played in about timelapse_seconds: the stretch around the
    look that shows it best, else its end. A stretch memory no longer holds is moved on to what it still has."""
    s = config.current()
    t0, t1 = ep["t_start"], ep["t_last"]
    if t1 - t0 > SARA_CLIP_MAX_S:
        mid = around if around is not None else t1 - SARA_CLIP_MAX_S / 2
        t0 = max(ep["t_start"], min(mid - SARA_CLIP_MAX_S / 2, t1 - SARA_CLIP_MAX_S))
        t1 = t0 + SARA_CLIP_MAX_S
    for attempt in range(2):
        speed = max(1.0, (t1 - t0) / max(5.0, s.timelapse_seconds))
        try:
            sara.clip(ep["camera"], t0, t1, path, width=1280, as_="keys", speed=speed)
            return str(path)
        except sara.SaraError as e:
            if e.code not in ("not_held", "no_pictures") or attempt:
                log.warning("timelapse ep%s: %s", ep["id"], e)
                return None
            t0 = max(t0, t1 - 300)                  # the episode's last minutes, which a short memory still holds
            if t1 - t0 < 30:
                return None
    return None


def drop_clip(path: str | Path | None) -> None:
    """A tracking clip nobody will show (the look found nothing real, or its event was only counted)."""
    if path and not config.current().keep_false_clips:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError as e:
            log.warning("clip %s: %s", path, e)


def prune(now: float | None = None, ledger=None) -> dict:
    """Days of pictures older than keep_pictures_days and of media older than keep_media_days are deleted; the
    media of an episode of a camera in keep_media_days_by_camera, when they are older than that camera's days."""
    s = config.current()
    now = now or time.time()
    day = lambda days: time.strftime("%Y-%m-%d", time.localtime(now - days * 86400))
    gone = {}
    subs = [("pictures", s.keep_pictures_days), ("chat", s.keep_pictures_days)]
    if not s.keep_media_days_by_camera:              # one time for every camera: whole days go
        subs.append(("media", s.keep_media_days))
    for sub, days in subs:
        root = config.DATA / sub
        if not root.is_dir() or days <= 0:
            continue
        limit = day(days)
        for d in sorted(root.iterdir()):
            if d.is_dir() and len(d.name) == 10 and d.name < limit:
                shutil.rmtree(d, ignore_errors=True)
                gone.setdefault(sub, []).append(d.name)
    if s.keep_media_days_by_camera:
        _prune_by_camera(s, day, ledger, gone)
    if gone:
        log.info("pruned %s", {k: len(v) for k, v in gone.items()})
    return gone


def _prune_by_camera(s, day, ledger, gone: dict) -> None:
    """The media folder where cameras differ: each episode's folder goes by the days of its camera (the ledger
    says whose it is), what else lies in a day's folder by keep_media_days, and a day's folder when nothing is
    left in it. An episode the ledger does not know stays as long as the longest of the times, and when the
    ledger cannot be asked nothing is deleted: a ledger that was lost never shortens what was to be kept."""
    root = config.DATA / "media"
    every = (s.keep_media_days, *s.keep_media_days_by_camera.values())
    times = [d for d in every if d > 0]
    if not root.is_dir() or not times:
        return
    longest = max(times) if len(times) == len(every) else 0          # 0: one of them is never deleted
    try:
        if ledger is None:
            from .ledger import Ledger
            ledger = Ledger()
        cams = {r["id"]: r["camera"] for r in ledger.q("SELECT id, camera FROM episodes")}
    except Exception as e:
        log.warning("prune: the ledger does not say whose the episodes are (%s): no media deleted this time", e)
        return
    first = day(min(times))                          # from this day on every camera's media stay
    for d in sorted(root.iterdir()):
        if not (d.is_dir() and len(d.name) == 10 and d.name < first):
            continue
        for e in sorted(d.iterdir()):
            n = e.name[2:] if e.name.startswith("ep") else ""
            if n.isdigit():
                days = s.keep_media_days_by_camera.get(cams[int(n)], s.keep_media_days) if int(n) in cams else longest
            else:
                days = s.keep_media_days
            if days <= 0 or d.name >= day(days):
                continue
            if e.is_dir():
                shutil.rmtree(e, ignore_errors=True)
            else:
                try:
                    e.unlink(missing_ok=True)
                except OSError:
                    continue
            if n.isdigit():
                gone.setdefault("episodes", []).append(f"{d.name}/{e.name}")
        try:
            d.rmdir()                                    # nothing left in it
            gone.setdefault("media", []).append(d.name)
        except OSError:
            pass
