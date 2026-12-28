"""The standing loop: Sara's events in, the free filter, the detector, the first look, the second look for what
matters, the operator's regular review, and the report. One process (systemd user unit diane.service)."""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import signal
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import (asks, attention, chat, config, ground, llm, media, notify, outage, report, sara, saracfg, session, sitetools,
               standstill, states, translate, wake, words)
from .episodes import Episodes, plain_label, seen_names
from .detector import (FIXED_WINDOW_S, Vision, alive, anything_found, default_vocab, fixed_names, mark_fixed,
                       behind_words, light_words, nobody_there, split_by_region, summary, sure_of, track_summary, track_zoom,
                       lamp_words, no_vehicles_lamp, travelling_light, way_words, zoom_moment, zoom_track)
from .ledger import Ledger
from .policy import Policy, overlap, parse_region, region_text
from .operator import Operator
from .observer import Answer, describe, judge, merge, pictures_dir

log = logging.getLogger("diane")


def _message(msg: str | None, report: str, severity: int, urgent: bool) -> str:
    """What a channel's people read under the picture: the operator's message, else (an episode told without the
    operator, or a second look from before messages) the report's first sentence, two when urgent; nothing below 2."""
    if msg is not None:
        return msg.strip()
    if (severity < 2 and not urgent) or not report:
        return ""
    sentences = re.split(r"(?<=[.!?。])\s+", report.strip())
    return " ".join(sentences[:2 if severity >= 3 or urgent else 1])


CAMERA_POLL_S = 60        # how often Sara's cameras are read, for one that gives no picture (Diane.camera_state)
TOGETHER_S = 120          # cameras gone within this of each other are told in one line (one switch, the power)
BLIND_AFTER_S = 60        # at the watcher's start: (nearly) none of the cameras that played at its last look runs
BLIND_SHARE = 0.75        # ... this share of them or more: told after BLIND_AFTER_S, not camera_gone_after_s
PLAYED = "cameras-played.json"    # in DATA: the watched cameras that played at the last look, for the next start
REPEAT_S = 3 * 3600      # a thing told from a camera is not told again from there for this long, unless urgent
EARLY_TAIL_S = 2.0        # an event that ended within this of its early look was seen whole (Diane.ended)
GLANCE_BEFORE_S = 1.0     # no glance begins later than this before the early look's time (Diane.looked)
GLANCE_SIZES_S = 8.0      # but those of an event that began by the pictures' sizes go on until here
EARLY_STALE_S = 30.0      # a begin record older than this (Sara's follow started again) gets no early look
FIRST_AGAIN_S = 600.0     # after a first word that the observer took back or could not check: none from that
                          # camera for this long
FIRST_GONE_S = 30.0       # a thing last seen longer ago than this is not told as "just now" (Diane.first_word)
FIRST_LATE_S = 120.0      # a first word this long after the pictures it is about: no news to people any more, and the
                          # operator is told how late it is (8 s in the middle, 108 s at most on an ordinary day)
BEHIND_S = 180.0          # an event that waits this long for its look: the operator hears that the looks are behind
BEHIND_ROWS = 5000        # ... looked for among this many of the newest events
FIRST_GAP_S = 60.0        # and never two from a camera within this (two looks at once; the seconds until the verdict)
EARLY_AGAIN = ((30.0, 2.0), (120.0, 5.0), (None, 15.0))
                          # an early look that waits for a key picture to show the event asks Sara again while the
                          # event goes on: every 2 s in the event's first 30 s, every 5 s up to two minutes, then
                          # every 15 s (early_again)
EARLY_AGAIN_UNTIL_S = 600.0   # ... and no longer than this: then the event is left to its end record
STOP_GRACE_S = 0.5        # a look that fails within this of the watcher's stop was cut by it (Diane.worker)
LOOK_AGAIN_AFTER_S = 5.0  # an event that goes on is looked at again this long after its early look, and then each
                          # time it is twice as old as at the look before (look_again_at): 8, 16, 32 ... s after
                          # its begin with the early look at 3 s
LAMP_EVERY_S = 0.5        # a camera of [watch] night_lamps: a small still this often while an event goes on in the dark,
LAMP_FOR_S = 120.0        # for this long at most
LAMP_DARK = 20            # dark: the still's middle grey (of 255); a pixel shines from LAMP_LEVEL on, and a lamp has come
LAMP_LEVEL = 235          # when LAMP_PART of the picture shines in two stills in a row (as LIGHT_... of
LAMP_PART = 0.01          # tools/vision_server.py)
LAMP_SINCE_S = 3.0        # the look at a lamp begins this long before the moment it was found
LONG_CLIP_S = 30.0        # the clip of an event this long goes to the second vision server (detector.Vision): on
                          # the first, both trackers on a 3.4-minute clip took 51 s while three other cameras' looks
                          # waited. Cutting the clip instead was measured on 114 kept long clips of the first site:
                          # in its first 30 s the trackers miss a person in 8 and a cat in 5, anything alive in 3
TRACK_FRAMES = 3000       # the trackers follow this many pictures of a clip (its first 5 minutes) and no more
THERE_CONF = 0.4          # the general model's confidence from which somebody counts as there (Diane.there)
BEFORE_S = 3.0            # whether somebody was there before an event is asked of the picture this long before it
BACK_STEP_S = 15.0        # and whether nobody was there all the time before, of a picture every so long ...
BACK_LOOKS = 12           # ... at most this many of them (a longer time: further apart)
BACK_SEEN = 2             # somebody in this many of them was not away (one alone can be a coat on a chair)
GROUND_RETRY_S = 30.0     # a look at the ground that failed (the camera is off) is tried again after this
TALK_LINES = 12           # an episode's end is given this many of the newest lines said in the chats that were told
TALK_CHARS = 300          # of it, and this much of each


def _moment(m) -> float | None:
    """The time of one of Sara's moments ({"t": ..., "time": ...})."""
    return m.get("t") if isinstance(m, dict) else None


def early_again(age: float) -> float | None:
    """How long an early look that waits for a key picture waits before it asks Sara again, for an event that
    began age seconds ago (EARLY_AGAIN); None once the event is older than EARLY_AGAIN_UNTIL_S."""
    if age >= EARLY_AGAIN_UNTIL_S:
        return None
    return next(wait for until, wait in EARLY_AGAIN if until is None or age < until)


def look_again_at(age: float) -> float | None:
    """The age at which an event that was looked at age seconds after its begin is looked at again while it goes on
    (Diane.look_again); None once that is EARLY_AGAIN_UNTIL_S or more (Sara cuts an event at five minutes: one that
    seems to go on for longer has lost its end record)."""
    at = max(age + LOOK_AGAIN_AFTER_S, 2 * age)
    return at if at < EARLY_AGAIN_UNTIL_S else None


def shine(path: Path) -> tuple[int, float]:
    """A still's middle grey (of 255) and the part of it that shines (LAMP_LEVEL and brighter)."""
    with Image.open(path) as im:
        h = im.convert("L").histogram()
    n, half, mid = sum(h), 0, 0
    for mid, k in enumerate(h):
        half += k
        if half * 2 >= n:
            break
    return mid, sum(h[LAMP_LEVEL:]) / n


def _kind(what) -> set[str]:
    return {"person" if w == "person" else "vehicle" if w == "vehicle" else "other" for w in (what or [])} or {"other"}


def _told_lately(told: list[tuple[float, set, int]], item: notify.Item, now: float) -> bool:
    """Whether the same kind of thing, as weighty, was told from this camera lately: a cat that stays in a room all
    morning is one message, not one per episode. Urgent things always go."""
    if item.urgent or item.kind not in ("incident", "episode"):
        return False
    return any(t > now - REPEAT_S and sev >= item.severity and kinds & _kind(item.what) for t, kinds, sev in told)


def _end_goes(told: dict | None, adds: bool | None, severity: int) -> bool:
    """Whether an episode's end is sent. Nothing told of it yet: yes. Told at its second look: only when the operator
    says its end adds something the people should hear (a correction, what came of it); without the operator's word,
    when the severity changed. One happening, one message, unless there is something new to say."""
    if told is None:
        return True
    if adds is not None:
        return adds
    return severity != told["severity"]


MORNING_LISTED = 60             # at most this many episodes in the morning summary's material
FEED_OLD_S = 600.0              # an event of a site's feed older than this is kept and not told: old news


class Diane:
    stood = None                           # (standstill.Standstill, set at the start of a watcher that asks models)

    def __init__(self, dry: bool = False):
        self.s = config.current()
        self.ledger = Ledger()
        self.policy = Policy.load()
        self.dry = dry                     # dry: no model calls (pictures, detector and ledger only)
        self.observer = None if dry else llm.Model(self.s.observer)          # any provider: src/diane/llm.py
        if self.observer is not None and self.observer.provider == "claude-code" and self.observer.timeout is None:
            self.observer.timeout = outage.OBSERVER_WAIT_S
        self.outage = outage.Outage(self)       # looks wait while the observer cannot be reached
        self.stood = None if dry else standstill.Standstill(self)       # whether Diane was away before this start
        self.vision = Vision()
        self.episodes = Episodes(self.ledger)
        if self.episodes.left:
            log.info("episodes a newer one had replaced before the watcher stopped, never closed: %d, closed now",
                     self.episodes.left)
        self.storm_reviewed: set[int] = set()
        self.operator = None if dry or no_model(self.s.operator) else \
            Operator(llm.Model(self.s.operator), self.s, self.ledger, self.policy)
        self.notifier = notify.Notifier({"quiet_hours": self.s.quiet_hours, **self.s.notify}, config.DATA,
                                        self.s.language, writer=None if dry else self.morning_words)
        self.notifier.fallen = self.fallen
        self.pruned_day = ""
        self.forgot = 0.0               # when the feeds' old events were last looked through (sitetools.forget)
        self.announced: dict[int, dict] = {}  # episodes told at their second look: severity, message, urgent, t
        self.pending: dict[str, list[dict]] = defaultdict(list)   # camera -> events waiting to be looked at
        self.told: dict[str, list[tuple[float, set, int]]] = defaultdict(list)  # camera -> (when, kinds, severity) sent
        self.recall_told()
        # The operator as an agent: Diane's hosted session (src/diane/session.py), or an outside agent woken by a
        # command (src/diane/wake.py); the same items and answers either way
        self.session = None if dry else wake.Wake(self.s) if self.s.session_wake or self.s.session_listen else \
            session.Session(self.s) if self.s.session else None
        self.wake_why: dict[int, dict] = {}     # look -> why it goes to the outside agent (the wake's `why`)
        self.first_last: dict[str, float] = {}      # camera -> when its last first word went
        self.first_denied: dict[str, float] = {}    # camera -> when the observer took one back or could not check it
        self.first_lock = threading.Lock()
        self.first_stands: dict[str, dict] = {}     # camera -> its last first word that the observer bore out
        self.first_open: dict[str, dict] = {}       # camera -> its last first word the observer has not answered yet
        self.first_weak: dict[str, int] = {}        # camera -> the episode whose first person the observer alone saw
        self.attention = attention.Attention(self.ledger)   # what the operator set itself to hear (diane hear)
        self.started = time.time()
        self.pending_lock = threading.Lock()
        self.ready: queue.Queue[str] = queue.Queue()               # cameras with something waiting
        self.running: dict[str, dict] = {}        # camera -> its motion event that goes on (Diane.begun)
        self.just_ended: dict[str, dict] = {}     # camera -> the last one that ended, until its look as a whole
        self.seen_at: dict[tuple[str, str], float] = {}     # (camera, person or vehicle) -> when a look last had one
        self.began = time.time()                  # (before the first look: nobody seen since the start)
        self.running_lock = threading.Lock()
        self.behind: dict | None = None           # since when the looks are behind, and whether it was told (looks_behind)
        self.verify_q: queue.Queue[int] = queue.Queue()
        self.stop = threading.Event()
        self.cam_info: dict[str, dict] = {}
        self.unwatched_told: set[str] = set()     # cameras whose unwatched events were said (once a run)
        self.gone: dict[str, dict] = {}           # camera -> {"played", "since", "wait", "told", "last", "before",
                                                  # "start"} (Diane.camera_state)
        self.recalled: set[str] = set()           # cameras that played at the last look of the run before this one
        self.cam_info_at = 0.0
        self.policy_lock = threading.Lock()

    # -- helpers
    def watched(self, cam: str | None) -> bool:
        """Whether a camera's events are looked at (config.Settings.watches): [watch] cameras and skip."""
        return self.s.watches(cam)

    def unwatched(self, cam: str) -> None:
        """An event of a camera not watched: said once per camera and run. A warning when the camera is only missing
        from [watch] cameras (a new camera unwatched without a word), an info line for one in [watch] skip."""
        if not cam or cam in self.unwatched_told:
            return
        self.unwatched_told.add(cam)
        if cam in self.s.skip:
            log.info("events of %s are not looked at: [watch] skip names it", cam)
        else:
            log.warning("events of %s are not looked at: [watch] cameras does not name it", cam)

    def check_names(self) -> None:
        """At the start: a name in [watch] skip or cameras that Sara does not know is said, once (a typing error
        in skip would leave the camera watched without a word). Nothing is said of names while Sara does not
        answer."""
        if not self.s.skip and not self.s.cameras:
            return
        try:
            known = set(sara.cameras())
        except Exception as e:      # Sara not there, not answering, or a reply of another shape
            log.info("[watch] names not checked: sara cameras: %s", e)
            return
        for key in ("skip", "cameras"):
            unknown = [c for c in getattr(self.s, key) if c not in known]
            if unknown:
                log.warning("[watch] %s names cameras Sara does not know: %s", key, ", ".join(unknown))

    # -- a camera that gives no picture
    def cameras_watch(self) -> None:
        """Every CAMERA_POLL_S, Sara's cameras (`sara cameras --json`) for camera_state. 12-19: the back pond's camera
        gave nothing from 08:07 and nobody was told; Sara's lost events were only counted. Off with
        camera_gone_after_s = 0."""
        if self.s.camera_gone_after_s <= 0:
            return
        self.recall_played()
        while not self.stop.is_set():
            try:
                rows = sara.cameras()
            except Exception as e:          # Sara not answering: nothing is said of its cameras
                log.info("cameras not checked: %s", e)
            else:
                self.camera_state(rows, time.time())
            self.stop.wait(CAMERA_POLL_S)

    def camera_state(self, rows: dict, now: float) -> None:
        """A watched camera that Sara runs but that plays nothing, or whose process ended after it played, for
        camera_gone_after_s: one line to the operator (only to it, at night too: it decides who hears it); one more
        when it plays again. Cameras gone within TOGETHER_S of each other go in one line. A camera already without
        a picture when the watcher starts counts from its last picture. Not told: one in standby (held on purpose),
        one that did not run and never played in this run (off on purpose), one no longer in Sara's list.

        Over a restart of the watcher (12-19: after a power cut the machine came up with every camera process ended
        and the watcher said nothing, each one "did not run and never played in this run"): the cameras that played
        at the last look are kept in DATA (remember_played) and count as played at the next start. One of them that
        does not play then is said to be without a picture since that last look, and its wait runs from the first
        look of this run (the cameras may be started a moment after the watcher). When BLIND_SHARE or more of them
        do not run at all, the house is blind: told after BLIND_AFTER_S instead. Such a camera missing from Sara's
        list is forgotten only when it has been missing for camera_gone_after_s (one short reply of Sara's just
        after a start would otherwise drop it from what is kept, for good)."""
        for cam in [c for c in self.gone if c not in rows]:
            st = self.gone[cam]
            if not st.get("before") or now - st.setdefault("missing", now) >= self.s.camera_gone_after_s:
                del self.gone[cam]
        back = []
        for cam, r in rows.items():
            if not self.watched(cam):
                continue
            st = self.gone.setdefault(cam, {"played": False, "since": None, "told": False})
            st.pop("missing", None)
            if r.get("standby"):
                st.update(since=None, told=False, last=None, before=None, start=False)
            elif r.get("running") and r.get("playing"):
                if st["told"]:
                    back.append((cam, st["since"]))
                st.update(played=True, since=None, told=False, last=now, before=None, start=False)
            elif r.get("running") or st["played"]:
                if st["since"] is None:
                    held = ((r.get("held") or {}).get("to") or {}).get("t")
                    if held and r.get("running"):
                        st["since"] = st["wait"] = min(now, float(held))
                    else:               # "before": it played at the last look of the run before, not yet in this one
                        st.update(since=min(now, st.get("before") or now), wait=now)
                st["start"] = bool(st.get("before")) and not r.get("running") and st.get("start", True)
        waiting = {c: st for c, st in self.gone.items() if c in rows and st["since"] is not None and not st["told"]}
        at_start = [c for c, st in waiting.items() if st.get("start")]
        recalled = [c for c in self.recalled if c in rows and self.watched(c)]
        blind = bool(at_start) and len(at_start) >= BLIND_SHARE * len(recalled)
        after = lambda c: min(BLIND_AFTER_S, self.s.camera_gone_after_s) if blind and waiting[c].get("start") else \
            self.s.camera_gone_after_s
        due = [c for c in waiting if now - waiting[c]["wait"] >= after(c)]
        if due:
            first = min(waiting[c]["since"] for c in due)
            edge = max(waiting[c]["wait"] for c in due) + TOGETHER_S
            told = sorted((c for c, st in waiting.items() if st["wait"] <= edge), key=lambda c: waiting[c]["since"])
            if self.tell_cameras("gone", [(c, waiting[c]["since"], rows[c]) for c in told], now, first) or \
                    self.session is None:
                for c in told:
                    self.gone[c]["told"] = True     # else the operator is down for now: asked again in a minute
        if back:
            self.tell_cameras("back", [(c, t, rows[c]) for c, t in back], now, min(t for _, t in back))
        self.remember_played(now)

    def remember_played(self, now: float) -> None:
        """The watched cameras that play, or played until a moment ago and are not yet told as gone, with when each
        played last: written at every look, read by the next start of the watcher (recall_played)."""
        played = {c: st["last"] for c, st in self.gone.items() if st["played"] and not st["told"] and st.get("last")}
        try:
            tmp = config.DATA / (PLAYED + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps({"t": now, "cameras": played}))
                f.flush()
                os.fsync(f.fileno())    # read after a power cut: never an empty file where the list was
            tmp.replace(config.DATA / PLAYED)
        except OSError as e:
            log.info("cameras that played not kept: %s", e)

    def recall_played(self) -> None:
        """At the start: the cameras that played at the last look of the run before count as played in this one."""
        try:
            kept = json.loads((config.DATA / PLAYED).read_text(encoding="utf-8"))["cameras"]
            kept = {str(c): float(t) for c, t in kept.items()}
        except FileNotFoundError:
            return                      # the first start
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("%s is not what the watcher wrote (%s): cameras that do not run now are not told",
                        PLAYED, type(e).__name__)
            return
        for cam, t in kept.items():
            self.gone.setdefault(cam, {"played": True, "since": None, "told": False, "last": t, "before": t})
        self.recalled = set(kept)

    def tell_cameras(self, state: str, cams: list, now: float, since: float) -> bool:
        hm = lambda t: time.strftime("%H:%M", time.localtime(t))
        mins = lambda t: max(1, round((now - t) / 60))
        if state == "gone":
            runs = {bool(r.get("running")) for _, _, r in cams}
            if len(cams) > 1 and len(runs) == 1 and len({hm(t) for _, t, _ in cams}) == 1:
                t = cams[0][1]              # gone in the same minute, in the same way: said once, then the names
                what = (f" since {hm(t)} ({mins(t)} min; " + ("Sara runs them, nothing comes from the cameras"
                                                             if True in runs else "their Sara processes ended")
                        + "): " + ", ".join(c for c, _, _ in cams) + ".")
            else:
                what = ": " + "; ".join(
                    f"{c} since {hm(t)} ({mins(t)} min; " + ("Sara runs it, nothing comes from the camera)"
                                                           if r.get("running") else "its Sara process ended)")
                    for c, t, r in cams) + "."
            together = "" if len(cams) == 1 else \
                " Ended together: Sara was stopped or the machine started again; they stay off until Sara starts " \
                "them." if runs == {False} else " Gone together: perhaps one switch, link or power supply."
            line = (f"[Diane] {'camera' if len(cams) == 1 else f'{len(cams)} cameras'} without a picture{what}"
                    f"{together} Only you hear this from me; I say when it gives pictures again.")
        else:
            line = (f"[Diane] {'camera' if len(cams) == 1 else f'{len(cams)} cameras'} giving pictures again at "
                    f"{hm(now)}: " + "; ".join(f"{c} (without a picture from {hm(t)}, {mins(t)} min)" for c, t, _ in cams)
                    + ".")
        heard = self.session is not None and self.session.submit(
            line, lambda: wake.cameras_item(state, [(c, t, self.info(c)) for c, t, _ in cams], since, now))
        (log.warning if state == "gone" else log.info)(
            "%s%s", line[len("[Diane] "):], "" if heard else " (no operator runs to hear it)")
        return heard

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

    def operator_over_budget(self) -> bool:
        """The operator stops at its share of the day's budget, so the observer goes on all day."""
        return self.over_budget() or self.ledger.spent_today_for(("verify", "episode", "review")) >= \
            self.s.budget_usd_per_day * self.s.operator_share

    def wants_verify(self, v, vis: dict, region: str | None) -> str | None:
        """Why the operator should look again, or None. Severity 3 always; severity 2 (or a raised hand) when the
        observer is fairly sure, or when the local models saw a thing in the region (a site detection or a track
        that moves). Unsure verdicts without any such evidence were false in the first trials: they stay in the
        morning report as unverified, for free."""
        if v.severity >= 3:
            return "severity 3"
        if v.severity < self.s.verify_min_severity and not v.escalate:
            return None
        if v.confidence >= self.s.verify_min_confidence:
            return "sure enough"
        if anything_found(vis["site_in"], vis["tracks_all"], region, 0.3):
            return "local evidence"
        return None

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
            self.unwatched(cam)
            return
        kind = ev.get("kind")
        if kind == "motion" and ev.get("state") == "begin":
            self.begun(cam, ev)
            return
        if kind in ("motion", "sound") and ev.get("state") != "end":
            return                                    # an event is judged by its end record (and Diane.early)
        if kind == "motion" and self.ended(cam, ev):
            return                                    # its early look saw all of it
        self.queue(cam, ev, self.s.settle_seconds)

    def queue(self, cam: str, ev: dict, settle: float, early: bool = False) -> int | None:
        """An event through the free rules into its camera's waiting list; its row, or None when a rule dropped
        it. early: Diane's own record of an event that goes on (a rule's no is not written: the event's end
        record is judged by the rules again, and that is the row)."""
        with self.policy_lock:
            pc = self.policy.camera(cam)
            inside = self.episodes.current(cam, time.time(), pc) is not None    # sampling inside takes over the cap
            d = self.policy.decide(cam, ev, 0 if inside else self.ledger.looked_recently(cam))
        if not d.go:
            if not early:
                self.ledger.add_event(cam, ev, "dropped", d.reason)
            return None
        eid = self.ledger.add_event(cam, ev, "queued")
        row = dict(self.ledger.q("SELECT * FROM events WHERE id=?", (eid,))[0])
        row["early"], row["after_early"], row["look_now"] = early, ev.get("after_early"), ev.get("look_now")
        row["look_again"], row["ground"], row["since"] = ev.get("look_again"), ev.get("ground"), ev.get("since")
        with self.pending_lock:
            first = all(r.get("look_again") == "glance" for r in self.pending[cam])     # (those are taken alone)
            self.pending[cam].append(row)
        if settle <= 0:
            self.ready.put(cam)                       # at once, with whatever of the camera waits
        elif first:
            timer = threading.Timer(settle, self.ready.put, (cam,))
            timer.daemon = True                       # (a stop does not wait for it)
            timer.start()
        return eid

    # -- the early look ([watch] early_look_seconds)
    def begun(self, cam: str, ev: dict) -> None:
        """A motion event began. Sara ends an event 5 s after its last motion and Diane judged it by its end
        record, so the verdict on a person who stayed a minute came after that minute (first site: 15 s after the
        start for the median event, 26 s for a person, 71 s for one in ten of them). With early_look_seconds the
        stretch so far is looked at that long after the begin record, like an event (Diane.early), on the cameras
        of early_look_cameras (empty: all): where a first word matters (a gate, a door), since every event that
        goes on costs a second look (27 % more looks on the first site with every camera at 3 s)."""
        wait, t = self.s.early_look_seconds, _moment(ev.get("from"))
        if wait <= 0 or t is None or self.dry or time.time() - t > EARLY_STALE_S:
            return
        if self.s.early_look_cameras and cam not in self.s.early_look_cameras:
            return
        with self.running_lock:
            self.running[cam] = {"from": t, "ev": ev, "row": None, "to": None, "seen": set(), "known": False,
                                 "looking": {}, "due": None}
        timer = threading.Timer(wait, self.early, (cam, t))
        timer.daemon = True
        timer.start()
        if 0 < self.s.glance_seconds < wait and self.vision.enabled:
            timer = threading.Timer(self.s.glance_seconds, self.glance, (cam, t))
            timer.daemon = True
            timer.start()
        if cam in self.s.night_lamps:
            threading.Thread(target=self.lamp_watch, args=(cam, t), name="lamps", daemon=True).start()

    def lamp_watch(self, cam: str, t: float) -> None:
        """A strong light that comes into the dark picture of an event that goes on is looked at the moment it shows
        ([watch] night_lamps). A car that comes up to a gate by night begins as a far glow: the event was found by the
        pictures' sizes 6 to 10 s before the lamps, the early look saw a light change, and the look that saw the car
        waited for that one's answer, or for a key picture: the 13 cars of four nights had their first word 5 to
        18 s after their lamps. Asked half a second after the lamps showed, the observer knew all 19 of a week. In 17 dark hours of that camera a light this strong shone three times, a car each time.
        Only when to look is decided here, never whose light it is: that is the observer's, with what was measured of it
        (detector.lamp_words). Off by day, by the event's first still."""
        path, fixed, lit = Path(tempfile.gettempdir()) / f"diane-lamp-{os.getpid()}-{threading.get_ident()}.jpg", None, False
        try:
            while self.goes_on(cam, t) and time.time() - t < LAMP_FOR_S and not self.stop.is_set():
                begun = time.time()
                try:
                    sara.look_still(cam, "now", path, width=320)
                    grey, part = shine(path)
                except Exception as e:
                    log.info("lamps %s: no still (%s)", cam, str(e)[:120])
                    return
                if fixed is None:
                    if grey > LAMP_DARK:
                        return
                    fixed = part if part < LAMP_PART else 0.0      # (the clock in the picture, a lamp far off)
                shines = part - fixed >= LAMP_PART
                if shines and lit:
                    told = self.ledger.q("SELECT 1 FROM verdicts WHERE camera=? AND real=1 AND what='vehicle' "
                                         "AND ABS(t_from-?)<0.01", (cam, t))
                    log.info("lamps %s: a strong light %.1f s after the event's begin%s", cam, begun - t,
                             ", its vehicle is known already" if told else "")
                    if not told:
                        self.early(cam, t, again=False, look_now=True, lamp=begun)
                    return
                lit = shines
                self.stop.wait(max(0.0, LAMP_EVERY_S - (time.time() - begun)))
        finally:
            path.unlink(missing_ok=True)

    def warm(self) -> None:
        """The local models loaded with the words of every watched camera (Vision.warm)."""
        try:
            cams = [c for c in sara.cameras() if self.watched(c)]
        except Exception as e:
            log.info("vision: Sara's cameras not known yet (%s): the usual words alone are loaded", str(e)[:120])
            cams = []
        with self.policy_lock:
            vocabs = [self.policy.camera(c).get("vocab") or default_vocab() for c in cams]
        self.vision.warm([v for i, v in enumerate(vocabs) if v not in vocabs[:i]] or None)

    def side_by_side(self) -> bool:
        """Whether a look's pictures, clip and trackers are made at the same time ([vision] side_by_side)."""
        return bool(self.s.side_by_side and self.vision.enabled)

    def glance(self, cam: str, t: float) -> None:
        """The local models alone look at the event that began at t, glance_seconds after its begin. When they have
        something the observer is asked at once, and this was the early look (Diane.glanced); when not, the early
        look comes at its time as if nothing had been. On the first site's kept early looks (four days, events of up
        to 5 s) a tracker had the thing the observer then named half a second after the begin: a person in 80 %, a
        cat or dog in 92 %, a bird in 97 %, a vehicle in 96 %. But what has not moved yet is no news: of the first
        11 real events the first glance had 5. So the next one follows as soon as one is over (Diane.looked), while
        there is time for it before the early look. Not while looks wait (as Diane.look_again)."""
        with self.running_lock:
            run = self.running.get(cam)
            if run is None or run["from"] != t or run["row"] is not None or self.stop.is_set():
                return
            begin = run["ev"]
        if not self.goes_first(cam) and (self.ready.qsize() or self.vision.waiting() > 1):
            return
        with self.policy_lock:
            sizes = not begin.get("region") and self.policy.camera(cam)["sizes_only"] == "drop"
        now = time.time()
        ev = {**begin, "state": "end", "t": round(now, 3), "seconds": round(now - t, 1), "early": True, "glance": True,
              "look_again": "glance",
              # (it began by the pictures' sizes: only who is surely followed counts, Diane.sure_there)
              **({"found_by": "both", "glance_sure": True} if sizes else {}),
              "to": {"t": round(now, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))}}
        with self.running_lock:
            run = self.running.get(cam)
            if run is None or run["from"] != t or run["row"] is not None:
                return
            row = self.queue(cam, ev, 0, early=True)
            if row is not None:
                run["looking"][row] = None
                run["glance"] = row

    @staticmethod
    def sure_there(vis: dict, pc: dict) -> list[str]:
        """Who the trackers follow surely (detector.sure_of) outside what the camera leaves out. Of an event that began by
        the pictures' sizes Sara cannot say where it is before a key picture shows it: 28 % of the early looks at the
        first site's reception and restaurant waited for that, more than half of them for a person who was in sight."""
        out, only = [parse_region(r) for r in pc.get("ignore") or []], [parse_region(r) for r in pc.get("watch") or []]
        def there(t):
            boxes = (t["first"], t["last"])
            return not any(all(overlap(b, r) >= 0.8 for b in boxes) for r in out if r) and \
                (not only or any(overlap(b, r) >= 0.1 for b in boxes for r in only if r))
        return sure_of([t for t in vis["tracks_all"] if there(t)])

    def glanced(self, cam: str, g: dict, rows: list[dict]) -> bool:
        """The local models had something at a glance: from here on it is the event's early look, whose row and moment
        Diane.ended goes by. False when the early look's own time came first: that one has the event."""
        lead = rows[0]["id"]
        with self.running_lock:
            run = next((r for r in (self.running.get(cam), self.just_ended.get(cam))
                        if r is not None and abs(r["from"] - g["t_from"]) <= 0.01), None)
            if run is None or run["row"] is not None:
                return False
            run["row"], run["to"] = lead, g["t_to"]
        for r in rows:
            r["look_again"] = None                    # no answer from the observer: it waits, as an early look does
            raw = json.loads(r["raw"] or "{}")
            raw.pop("look_again", None)
            self.ledger.update("events", r["id"], raw=json.dumps(raw, ensure_ascii=False))
        with self.pending_lock:                       # the event ended meanwhile: its look as a whole knows of this one
            for r in self.pending[cam]:
                if not r.get("early") and abs(r["t_from"] - g["t_from"]) <= 0.01:
                    r["after_early"] = lead
        return True

    def early(self, cam: str, t: float, again: bool = True, look_now: bool = False, nth: int = 0,
              lamp: float | None = None) -> None:
        """The early look at the motion event of camera cam that began at t, if it still goes on: its stretch up
        to now, as an end record of Diane's own (`"early": true` in the row's record).
        An event that began by the pictures' sizes has no region yet, and where the camera's rule drops what sizes
        alone found, its early look was refused: at a gate 25 of the 29 events of two days that the pictures
        confirmed began so (a car's lights, a door), and their verdict came 40 s and more after the start. Sara's
        seconds say whether a key picture showed it since (sara.shown; within 3 s of the begin in 16 of those 25,
        within 6 s in 23, within 10 s in all): then the look goes on without a region, else Sara is asked again
        (early_again) for as long as the event goes on. Until 2026-12-21 the look gave up 11 s after the begin: a
        car that came up to the gate by night, its lights growing from far, was shown by no key picture before
        22 s, and the verdict waited for the event's end, 96 s after its start.
        On a camera with ignored or watched regions a look without a region could fall on what the owner left out
        there: it waits until Sara says where the event is so far (sara.so_far), and then goes on with that
        region as the look of an event that the pictures began does, the free rules judging the region; a region
        they refuse is asked again likewise (a later key picture can show the thing elsewhere).
        again: False asks once (the second look).
        look_now: the second look without a region of the event (Diane.second), judged whatever episode is open.
        lamp: the look at a lamp that came into the dark at that moment (Diane.lamp_watch, with look_now): its pictures
        begin LAMP_SINCE_S before it, and it is the event's early look and its second one.
        nth: the look again of that number (Diane.look_again): the stretch from the begin to now once more, with
        the region Sara has for the event by now (what its end record would say); not when a look found the thing
        meanwhile. Diane.ended goes by the early look alone: a look again leaves its row and moment alone."""
        def running():
            run = self.running.get(cam)
            return None if run is None or run["from"] != t or self.stop.is_set() else run

        with self.running_lock:
            run = running()
            if run is not None and not nth and not look_now and run["row"] is not None \
                    and run["row"] in (run.get("glance"), run.get("lamp")):
                nth = 1                               # that was the early look: the local models look on from here
            if run is None or (nth and run["known"]):
                return                                # ended meanwhile: its end record is judged, as ever
            if not nth and not look_now and run["looking"].get(run.get("glance"), ()) is None:
                run["due"] = 0                        # the local models are still at the glance (a busy computer): no
                return                                # second stretch beside it, Diane.looked goes on from here
            if nth and any(have is None or have for have in run["looking"].values()):
                run["due"] = nth                      # (Diane.looked goes on with it: see Diane.look_again)
                return
            begin = run["ev"]
        def later():
            if nth:
                return self.look_again(cam, t, nth + 1)       # nothing to look at this time: the next one
            wait = early_again(time.time() - t) if again else None
            if wait is not None:
                timer = threading.Timer(wait, self.early, (cam, t))
                timer.daemon = True
                timer.start()
            elif again:
                log.info("early look %s: Sara showed nothing of the event in %.0f s: left to its end record",
                         cam, time.time() - t)

        shown = known = None
        with self.policy_lock:
            pc = self.policy.camera(cam)
        if nth and not self.goes_first(cam) and (self.ready.qsize() or self.vision.waiting() > 1):
            return later()                            # looks wait: no work of this kind now
        if nth:
            try:
                known = sara.so_far(cam, t)
                known = known if known and known.get("region") else None
            except Exception as e:
                log.info("look again %s: Sara was not read (%s)", cam, str(e)[:120])
            if known is None and begin.get("region"):
                return later()                        # (it ends this moment, or a Sara of before 2026-12-20)
        if lamp is not None:
            shown = lamp
        elif known is None and not begin.get("region") and pc["sizes_only"] == "drop":
            try:
                if pc["ignore"] or pc["watch"]:
                    known = None if nth else sara.so_far(cam, t)
                    known = known if known and known.get("region") else None
                else:
                    shown = sara.shown(cam, t, time.time())
            except Exception as e:
                log.info("early look %s: Sara was not read (%s)", cam, str(e)[:120])
            if shown is None and known is None:
                return later()
        with self.running_lock:
            run = running()
            if run is None:
                return
            now = time.time()
            ev = {**run["ev"], "state": "end", "t": round(now, 3), "seconds": round(now - t, 1), "early": True,
                  "to": {"t": round(now, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))}}
            if nth:
                ev["look_again"] = nth
            if shown is not None:                     # the middle of that key picture's second, for the still
                at = min(shown + 0.5, now)
                ev.update(found_by="both", region_at={
                    "t": round(at, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))})
                if look_now:
                    ev["look_now"] = True
            if lamp is not None:
                ev.update(lamp=round(lamp, 3), since=round(max(t, lamp - LAMP_SINCE_S), 3), look_now=True)
            if known is not None:             # (kept in the row's record: what Sara said at that moment)
                ev.update(found_by=known.get("found_by") or "both", region=known["region"],
                          region_at=known.get("region_at"), so_far=known)
            row = self.queue(cam, ev, 0, early=True)
            if row is not None:
                run["looking"][row] = None
            if not nth:
                run["to"], run["row"] = now, row
            if lamp is not None and row is not None:
                run["lamp"], run["second"] = row, True
            refused = known is not None and row is None
        if again and not nth and not begin.get("region") and now - t > 15:
            log.info("early look %s: Sara showed the event %.0f s after its begin", cam, now - t)
        if nth:
            self.look_again(cam, t, nth + 1)
        elif refused:
            later()
        elif not look_now:
            self.look_again(cam, t, 1)

    def look_again(self, cam: str, t: float, nth: int) -> None:
        """An event that goes on after its early look is looked at again, for as long as it goes on and no look
        has found the thing: LOOK_AGAIN_AFTER_S after the early look, then each time it is twice as old
        (look_again_at). Until 2026-12-21 nothing looked between the early look and the event's end: of the first
        morning's seven people at a reception and a breakfast room three switched the light on first and came
        into the picture 5 to 7 s after the begin, the early look at 3 s saw a light change, and their first word
        came 27, 27 and 116 s after the begin where the others' came after 5 to 9 s. Each such look is the local
        models' alone (Diane.look: the observer is asked only when they have something its looks before had not;
        Diane.news). Replayed on 20 hours of the first site's ledger: 185 events a day went on after an early look
        with nothing real, 273 looks again a day, 40 of them with something new; the three people were followed
        surely at the first one, 8 s after the begin. Not where the local models are off: nothing could be new.
        That replay counted the events whose early look had ended with nothing real, but the early look's answer
        comes 11 s after the begin: the look at 8 s went to every event that lasted (2,000 a day, two of three at
        hens the early look had already seen), and when the computer's GPUs were taken by another program the
        looks waited up to 25 minutes. So since the noon of 2026-12-21: while a look of the event is under way, one
        goes beside it only when that look's local models are done and had nothing (a light went on; the observer
        is still asked): else the next look waits for its end (Diane.looked). None while cameras wait for a worker,
        and one whose event ended before its turn costs no local model (Diane.look). A camera whose looks go before
        the others' (goes_first) does not stand back for them here either: on a sunny afternoon with 18 events a
        minute a reception's looks at 9 and 18 s of an event were left out while hens and a stable waited, the next
        came at 35 s, and the first word of a man who was in the picture from the fifth second went after 45 s; the
        trackers have him surely in the stretch of the look at 9 s."""
        if not self.vision.enabled:
            return
        age = time.time() - t
        at = look_again_at(age)
        if at is not None:
            timer = threading.Timer(at - age, self.early, (cam, t, False, False, nth))
            timer.daemon = True
            timer.start()

    def news(self, cam: str, g: dict, vis: dict) -> set[str] | None:
        """What the local models have in this look of the camera's event that goes on and had in none of its looks
        before: the names of things that moved (episodes.seen_names) and the kinds they followed surely
        (detector.sure_of, as "a sure person"). Kept with the event. None when the look is of no event that goes
        on now (it ended meanwhile and is looked at as a whole by now, or the look is of another).
        One that ended while the local models were at this look counts until its look as a whole begins. What the
        look had found was thrown away before, and found once more from the start: a person who switched the lights
        on was in a look's tracks 0.3 s after the event's end record came, and the first word went 12 s later; of
        the 5 looks that lost their event so in the first afternoon, 2 had a person."""
        have = seen_names(vis) | {f"a sure {k}" for k in sure_of(vis["tracks_all"])}
        if travelling_light(vis.get("light")):
            have.add("a travelling light")
        with self.running_lock:
            run = next((r for r in (self.running.get(cam), self.just_ended.get(cam))
                        if r is not None and abs(r["from"] - g["t_from"]) <= 0.01), None)
            if run is None or not g.get("going_on"):
                return None
            new = have - run["seen"]
            run["seen"] |= have
            for i in g.get("ids") or []:
                if i in run["looking"]:
                    run["looking"][i] = have
        return new

    def goes_on(self, cam: str, t: float) -> bool:
        """Whether the motion event of camera cam that began at t still goes on."""
        with self.running_lock:
            run = self.running.get(cam)
            return run is not None and abs(run["from"] - t) <= 0.01

    def looked(self, cam: str, rows: list[dict]) -> None:
        """A look is over, however it ended: a look again that waited for it (Diane.early, nth) goes now, when the
        event goes on and no look found the thing."""
        with self.running_lock:
            run = self.running.get(cam)
            if run is None:
                return
            for r in rows:
                run["looking"].pop(r["id"], None)
            nth, t = run["due"], run["from"]
            glanced = run.get("glance") in [r["id"] for r in rows] and run["row"] is None
            if (nth is None and not glanced) or run["looking"]:
                return
            run["due"] = None
        if nth is not None and not self.stop.is_set():
            self.early(cam, t, nth == 0, False, nth)
        # a glance that had nothing: the next, while there is time for it. The early look of an event that began by the
        # pictures' sizes has no time of its own (it waits for a key picture): glances go on until it comes
        until = GLANCE_SIZES_S if any("glance_sure" in (r["raw"] or "") for r in rows) else \
            self.s.early_look_seconds - GLANCE_BEFORE_S
        if glanced and time.time() - t < until:
            self.glance(cam, t)

    def second(self, cam: str, g: dict, real: bool) -> None:
        """After the verdict of an early look without a region (Diane.early) that found nothing real: when the
        event still goes on, its stretch up to now is looked at once more. What begins by sizes shows little at
        first: of a gate's five night arrivals the four that were looked at 4.5 to 6.5 s after their start were a
        light and no vehicle to the observer, 12.5 s after it all five were a vehicle; by day the first look had
        every car."""
        if real and g.get("going_on"):                # found: the event is not looked at again (Diane.look_again)
            with self.running_lock:
                run = self.running.get(cam)
                if run is not None and abs(run["from"] - g["t_from"]) <= 0.01:
                    run["known"] = True
        if real or not g.get("going_on") or g.get("region") or "both" not in g["found_by"]:
            return
        with self.running_lock:
            run = self.running.get(cam)
            if run is None or abs(run["from"] - g["t_from"]) > 0.01 or run.get("second"):
                return
            run["second"], t = True, run["from"]
        self.early(cam, t, again=False, look_now=True)

    # -- the ground inside an entrance ([watch.ground], src/diane/ground.py)
    def ground_watch(self, cam: str, corners: ground.Ground) -> None:
        """A thread for one camera: a look at its ground every few seconds for as long as Diane runs. A computer that
        is slow to answer (its GPU taken by another program) is asked less often, by the time a look took itself. The
        time it stood in line for the local models is none of it: counted as the look's own it was rested four times
        over, and at the first site 15 s lay between two looks on an ordinary afternoon. A car had stood inside for
        17 s before it was seen, and who got out of it a second time, for 5 s at one side of it and 8 s at the other,
        was not seen at all."""
        w, failed = ground.Watch(corners), None
        with tempfile.TemporaryDirectory(prefix="diane-ground-") as d:      # (a still each time: never on the disk
            wait = 0.0                                                      # where /tmp is memory)
            while not self.stop.wait(wait):
                t0 = time.time()
                try:
                    self.ground_look(cam, w, Path(d) / "now.jpg")
                    wait = w.wait(time.time() - t0 - self.vision.in_line())
                    if failed is not None:
                        log.info("ground %s: looks again, after %.0f s without one", cam, time.time() - failed)
                    failed = None
                except Exception as e:
                    if failed is None and not self.stop.is_set():      # said once, not every half minute
                        log.warning("ground %s: no look (%s); tried again every %.0f s", cam, str(e)[:160],
                                    GROUND_RETRY_S)
                    wait, failed = GROUND_RETRY_S, failed or t0

    def ground_look(self, cam: str, w: ground.Watch, path: Path) -> None:
        """One look: what begins to stand there is an event of the camera (its early look at once, and the rest of it
        like the early look of any event); what is gone ends its event."""
        still = sara.look_still(cam, "now", path, zoom=region_text(w.part), width=1280)
        t = ((still.get("stills") or [{}])[0]).get("t") or time.time()
        begins, over = w.see(t, ground.standing(self.vision.detect(path, "general", first=True), w.ground, w.part))
        if begins:
            x0, y0 = (min(b["box"][i] for b in begins.values()) for i in (0, 1))
            x1, y1 = (max(b["box"][i] + b["box"][i + 2] for b in begins.values()) for i in (0, 1))
            t0 = min(b["from"] for b in begins.values())
            what = " and ".join(f"a {k}" for k in sorted(begins))
            row = self.queue(cam, self.ground_event(t0, t, what, region_text((x0, y0, x1 - x0, y1 - y0)), early=True),
                             0, early=True)
            for b in begins.values():
                b.update(row=row, to=t, what=what)
            log.info("ground %s: %s inside, conf %s: event %s", cam, what,
                     ", ".join(f"{b['conf']:.2f}" for b in begins.values()), row)
        for row in {b["row"] for b in over.values() if b.get("row")}:
            if not any(h.get("row") == row for h in w.here.values()):      # (both of one event are gone)
                self.ground_over(cam, max((b for b in over.values() if b.get("row") == row), key=lambda b: b["last"]))

    @staticmethod
    def ground_event(t0: float, t: float, what: str, region: str, **more) -> dict:
        """An event of the ground as a record in the form of Sara's end records."""
        def moment(at):
            return {"t": round(at, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))}
        return {"kind": "motion", "state": "end", "t": round(t, 3), "from": moment(t0), "to": moment(t),
                "seconds": round(t - t0, 1), "found_by": "ground", "region": region, "region_at": moment(t),
                "ground": what, **more}

    def ground_over(self, cam: str, b: dict) -> None:
        """What stood on the ground is gone: the event's row takes its end. One that went on after its early look is
        looked at once more as a whole, like any event (Diane.ended), unless Sara had it meanwhile (it drove on into
        the camera's view: that is an event of hers) or it stood there for longer than Sara's memory holds."""
        self.ledger.update("events", b["row"], t_to=b["last"], seconds=round(b["last"] - b["from"], 1))
        if b["last"] <= b["to"] + EARLY_TAIL_S or b["last"] - b["from"] > self.s.sara_recent_minutes * 60 - 60:
            return
        if cam in self.running or self.ledger.q(
                "SELECT 1 FROM events WHERE camera=? AND id>? AND found_by!='ground' AND t_to>? LIMIT 1",
                (cam, b["row"], b["last"] - ground.GONE_S)):
            return
        self.queue(cam, self.ground_event(b["from"], b["last"], b["what"], region_text(b["box"]),
                                          after_early=b["row"]), 0)

    def road(self, cam: str) -> tuple:
        """A camera's ground inside its entrance and what lies outside (Sara's ignored regions); (None, []) where
        one of them is not set."""
        corners = self.s.ground.get(cam)
        ignored = [r for r in map(parse_region, self.info(cam).get("motion_ignore") or []) if r] if corners else []
        return (corners, ignored) if ignored else (None, [])

    def passed_by(self, cam: str, g: dict, v, vis: dict):
        """The observer's verdict; "a vehicle" of a look that had one on the road alone is none of this site's
        (ground.passed). An event that goes on is looked at again: what then comes in is found by the next look."""
        corners, ignored = self.road(cam)
        if (not corners or not v.real or v.what != "vehicle"
                or not (g.get("going_on") or g["t_to"] - g["t_from"] <= ground.PASSED_S)
                or travelling_light(vis.get("light"))
                or not ground.passed(vis["site_in"] + vis["site_out"], vis["tracks_all"], corners, ignored)):
            return v
        log.info("%s %s: the vehicle was on the road outside alone (%s)", cam,
                 time.strftime("%H:%M:%S", time.localtime(g["t_from"])), v.label)
        return v.model_copy(update={"real": False, "severity": 0, "count": 0, "escalate": False,
                                    "label": words.w("passed_by", self.s.language)})

    def whose_light(self, cam: str, g: dict, v, vis: dict):
        """The observer's verdict; "a vehicle" of a light in the dark that shows nothing of a vehicle's lamps
        (detector.no_vehicles_lamp) is a light that somebody carries, who is not known yet: somebody on foot with a torch
        is no car that came in. Only at a camera of [watch] night_lamps, and not when a tracker followed a vehicle."""
        if (cam not in self.s.night_lamps or not v.real or v.what != "vehicle" or not no_vehicles_lamp(vis.get("light"))
                or "vehicle" in sure_of(vis["tracks_all"])):
            return v
        log.info("%s %s: a light, and nothing of a vehicle's lamps in it", cam,
                 time.strftime("%H:%M:%S", time.localtime(g["t_from"])))
        return v.model_copy(update={"what": "other", "label": words.w("whose_light", self.s.language)})

    def leave_out(self, cam: str, vis: dict) -> list[str]:
        """On a camera with a ground of its own: what stayed outside for the whole of a look (a cyclist on the road
        behind the gate) is no evidence of it. Taken out of the trackers' and the still's findings; its names."""
        corners, ignored = self.road(cam)
        if not corners:
            return []
        gone = []
        for key in ("general", "open", "own"):
            if vis.get(key) is None:
                continue
            out = [t for t in vis[key]["tracks"] if ground.outside(t["name"], ground.track_boxes(t), corners, ignored)]
            vis[key]["tracks"] = [t for t in vis[key]["tracks"] if t not in out]
            best = vis[key].get("best")
            if best and best.get("track") in [t["id"] for t in out]:
                Path(best["path"]).unlink(missing_ok=True)
                vis[key]["best"] = None
            gone += [t["name"] for t in out if alive(t)]
        out = [d for d in vis["site_in"] if ground.outside(d["name"], [d["box"]], corners, ignored)]
        vis["site_in"] = [d for d in vis["site_in"] if d not in out]
        vis["site_out"] = vis["site_out"] + out
        return sorted(set(gone))

    def ended(self, cam: str, ev: dict) -> bool:
        """The end record of a motion event. True when its early look saw all of it (it ended within EARLY_TAIL_S
        of that look): the look's row takes the end record's facts and nothing is looked at again. An event
        that went on is looked at again as a whole, a row of its own that names the early one (`after_early`;
        Diane.again)."""
        with self.running_lock:
            run = self.running.pop(cam, None)
            if run:
                self.just_ended[cam] = run
                if run["from"] == _moment(ev.get("from")):
                    self.episodes.goes_on(cam, run["from"], _moment(ev.get("to")) or time.time())
        if not run or not run["row"] or run["from"] != _moment(ev.get("from")):
            return False
        status = self.ledger.q("SELECT status FROM events WHERE id=?", (run["row"],))[0][0]
        if status in ("error", "expired"):
            return False                              # the early look failed: the event is looked at as ever
        if (_moment(ev.get("to")) or 0) > run["to"] + EARLY_TAIL_S:
            ev["after_early"] = run["row"]
            return False
        self.ledger.update(
            "events", run["row"], t_to=_moment(ev.get("to")), seconds=ev.get("seconds"),
            found_by=ev.get("found_by"), peak_ratio=ev.get("peak_ratio"), key_pictures=ev.get("key_pictures"),
            raw=json.dumps({**ev, "early": True, "early_to": round(run["to"], 3)}, ensure_ascii=False),
            # (an early look without a region, Diane.early: the row gets the one Sara tells at the end)
            **({} if run["ev"].get("region") or not ev.get("region") else
               {"region": ev["region"], "region_at": _moment(ev.get("region_at"))}))
        return True

    def again(self, rows: list[dict]) -> bool:
        """Whether a group holds an event that went on after its early look gave (or still owes) a verdict: the
        whole event gets a look of its own, whatever episode is open. On the first site the early look's verdict
        was the whole event's in 220 of 236 real events and its severity in 213 of those, but it put 5 of 29
        events of severity 2 at 1 and called 16 real ones not real (the thing came later): the early look is a
        first word, the whole event is still judged, and a severity that rises goes to the second look. An early
        look that an episode counted without a verdict leaves the whole event to the episode's rule too."""
        for r in rows:
            if r.get("after_early"):
                st = self.ledger.q("SELECT status, COALESCE(group_id, id) FROM events WHERE id=?", (r["after_early"],))
                if st and (st[0][0] in ("queued", "waiting") or self.ledger.q("SELECT 1 FROM verdicts WHERE event_id=?",
                                                                 (st[0][1],))):
                    return True
        return False

    def take_over(self) -> None:
        """At the start: events the watcher before left waiting (it stopped between an event's arrival and its
        look; the waiting list is in memory). One still in Sara's memory is looked at now; an older one, or one of
        a camera no longer watched, is closed as expired, so that none waits for ever."""
        if self.dry:
            return                                    # a dry run asks no model: the events stay for the real one
        oldest = time.time() - self.s.sara_recent_minutes * 60
        cams, gone = [], 0
        for r in [dict(r) for r in self.ledger.q("SELECT * FROM events WHERE status='queued' ORDER BY id")]:
            if '"look_again"' in (r["raw"] or ""):    # a look again at an event that went on then: nothing to add now
                self.ledger.update("events", r["id"], status="same", reason="look again: the watcher stopped")
                continue
            if (r["t_to"] or 0) < oldest or not self.watched(r["camera"]):
                self.ledger.update("events", r["id"], status="expired",
                                   reason="waiting when the watcher stopped; not looked at after its restart")
                gone += 1
                continue
            with self.pending_lock:
                self.pending[r["camera"]].append(r)
            cams.append(r["camera"])
        for cam in dict.fromkeys(cams):
            self.ready.put(cam)
        if cams or gone:
            log.info("events left waiting by the watcher before: %d looked at now, %d too old (expired)",
                     len(cams), gone)

    # -- the first look
    def waiting(self, cam: str) -> list[dict]:
        """What of the camera waits, taken to be looked at together. A glance goes alone and first: joined to the event
        before it, whose end record waits a few seconds for company, it was that event's look, and its own event had no
        early one (10 in 45 minutes of the first site). The others keep the signal that was theirs (Diane.queue)."""
        with self.pending_lock:
            rows = self.pending[cam]
            one = next((r for r in rows if r.get("look_again") == "glance"), None)
            self.pending[cam] = [] if one is None else [r for r in rows if r is not one]
            return rows if one is None else [one]

    def worker(self) -> None:
        while not self.stop.is_set():
            try:
                cam = self.ready.get(timeout=1)
            except queue.Empty:
                continue
            rows = self.waiting(cam)
            if rows:
                try:
                    self.look(cam, rows)
                except Exception as e:
                    if self.stop.wait(STOP_GRACE_S):
                        self.cut(cam, rows)
                        continue
                    log.exception("look %s: %s", cam, e)
                    for r in rows:
                        self.ledger.update("events", r["id"], status="error", reason=str(e)[:300])

    def cut(self, cam: str, rows: list[dict]) -> None:
        """A look that the watcher's stop cut: the stop ends the observer's process under it and its call fails,
        which was written as an error with its traceback at every restart (first site: one at each of two restarts
        of a morning, in the operator's log check each time). No error: the events that had no verdict yet wait as
        'queued', and the next watcher looks at them (Diane.take_over)."""
        n = 0
        for r in rows:
            st = self.ledger.q("SELECT status FROM events WHERE id=?", (r["id"],))
            if st and st[0][0] in ("queued", "merged"):
                self.ledger.update("events", r["id"], status="queued", group_id=None)
                n += 1
        log.info("look %s: cut by the stop; %d event(s) wait for the next start", cam, n)

    def look(self, cam: str, rows: list[dict]) -> None:
        try:
            self.look_at(cam, rows)
        finally:
            self.looked(cam, rows)

    @staticmethod
    def gated(pc: dict, g: dict, vis: dict) -> bool:
        """Whether the camera's vision gate drops this look: its local models found nothing in the region."""
        cut = any((vis.get(k) or {}).get("cut") for k in ("general", "open", "own"))     # (nothing in a part of it)
        return (pc.get("vision_gate") == "on" and vis["full"] is not None and not cut
                and not travelling_light(vis.get("light"))
                and not anything_found(vis["site_in"], vis["tracks_all"], g["region"], pc.get("vision_min_conf", 0.35)))

    def look_at(self, cam: str, rows: list[dict]) -> None:
        if all(r.get("look_again") and not self.goes_on(cam, r["t_from"]) for r in rows):
            for r in rows:                            # before the local models are asked: the end record is judged
                self.ledger.update("events", r["id"], status="same", reason="look again: the event ended meanwhile")
            return
        if not all(r.get("early") for r in rows):     # an event as a whole: a look again at it is late now (news)
            with self.running_lock:
                self.just_ended.pop(cam, None)
        g = merge(cam, rows)
        lead = rows[0]["id"]
        for r in rows[1:]:
            self.ledger.update("events", r["id"], status="merged", group_id=lead)
        self.ledger.update("events", lead, group_id=lead)
        pc = self.policy.camera(cam)
        d = pictures_dir(cam, g["t_from"])
        stem = f"e{lead}"
        sheet_made = None
        if self.side_by_side() and not any(r.get("look_again") for r in rows) \
                and self.episodes.current(cam, g["t_from"], pc) is None:
            sheet_made = Beside(lambda: self.sheet(cam, g, stem))     # the observer will be asked: made meanwhile
        vis = self.see(cam, g, pc, d, stem)
        news = self.news(cam, g, vis)
        if news and any(r.get("look_again") == "glance" and "glance_sure" in (r["raw"] or "") for r in rows) \
                and not self.sure_there(vis, pc):
            news = set()
        if all(r.get("look_again") for r in rows):        # a look again (Diane.look_again): the local models' alone
            if not news:
                why = "the event ended meanwhile" if news is None else "nothing new since the look before"
                if all(r.get("look_again") == "glance" for r in rows):    # nothing of it is kept: several an event
                    self.ledger.update("events", lead, status="same", reason="glance: nothing yet")
                    for f in (vis.get("clip"), vis.get("full"), d / f"{stem}-best-g.jpg", d / f"{stem}-best-o.jpg",
                              d / f"{stem}-best-s.jpg"):
                        if f:
                            Path(f).unlink(missing_ok=True)
                    return
                self.ledger.update("events", lead, status="same", reason=f"look again: {why}")
                self._record(None, lead, vis, f"look again: {why}")
                return
            if any(r.get("look_again") == "glance" for r in rows):
                why = "nothing in the region yet" if self.gated(pc, g, vis) else \
                    "the early look came first" if not self.glanced(cam, g, rows) else None
                if why:
                    self.ledger.update("events", lead, status="same", reason=f"glance: {why}")
                    self._record(None, lead, vis, f"glance: {why}")
                    return
                g["until"] = min(time.time(), g["t_to"] + 2)      # the sheet shows what the trackers saw
            log.info("look again %s: new to the local models %.1f s after the event's begin: %s", cam,
                     time.time() - g["t_from"], ", ".join(sorted(news)))
        if self.gated(pc, g, vis):
            self.ledger.update("events", lead, status="dropped", reason="vision: nothing in the region")
            self._record(None, lead, vis, "vision gate")
            return
        ep = self.episodes.current(cam, g["t_from"], pc)
        waits = self.waits_for(cam, g["t_from"], ep)
        if waits & set(sure_of(vis["tracks_all"])):
            waits = set()                             # here they are
        self.came_back(cam, g, vis, lead, ep)
        if (ep and not self.again(rows) and not any(r.get("look_now") for r in rows)
                and self.episodes.skip(ep, g["t_from"], vis, pc)):
            self.episodes.roll(ep, g, vis)
            self.ledger.update("events", lead, status="episode", reason=f"episode {ep['id']}")
            self._record(None, lead, vis, f"episode {ep['id']}")
            # counted unseen among false causes: as if not real; so is one of a real episode while somebody waits to
            # hear of a person (one switches the light on first and comes into the picture then)
            self.second(cam, g, ep["family"] == "real" and not waits)
            return
        first = self.first_word(cam, g, vis, lead, ep)
        sheet, zoom, more = self.pictures(cam, g, stem, vis["full"], track_zoom(vis["tracks_all"], g["region"]),
                                          zoom_moment(zoom_track(vis["tracks_all"], g["region"]), vis.get("clip_from")),
                                          sheet_made)
        vis["notes"] += more
        if sheet is None and zoom is None:
            self.ledger.update("events", lead, status="expired", reason="; ".join(vis["notes"])[:300])
            media.drop_clip(vis.get("clip"))
            self.first_follow(first, cam, g)
            return
        if self.dry or self.over_budget():
            status = "dry" if self.dry else "over_budget"
            self.ledger.update("events", lead, status=status)
            self._record(None, lead, vis, f"{status}; sheet={sheet or ''}; zoom={zoom or ''}")
            self.first_follow(first, cam, g)
            return
        content = describe(cam, self.info(cam), g, pc, sheet, zoom)
        content.insert(1, {"type": "text", "text": vis["text"]})
        content += way_words(vis["tracks_all"], vis.get("lit"))
        asked = time.time()
        try:
            if self.outage.on:                  # nobody answers now: asked again when somebody does
                raise outage.Away("the observer gives no answer now")
            answer = Answer(judge, self.observer, content, self.s.verdict_at_once)
            v, r = self.whose_light(cam, g, self.passed_by(cam, g, answer.v, vis), vis), answer.r
        except llm.AskError as e:
            self.ledger.add_spend(e.model or self.observer.name, "triage", e.usage, e.cost)
            if not e.later:
                self.first_follow(first, cam, g)
                raise
            if not isinstance(e, outage.Away):
                self.outage.failed(str(e)[:160], asked, e.spared)
            if all(x.get("look_again") for x in rows):   # the whole event will wait, or be judged when it ends
                self.ledger.update("events", lead, status="same", reason="look again: the observer gave no answer")
                self._record(None, lead, vis, "look again: the observer gave no answer")
            else:
                self.outage.put_by(cam, g, lead, vis, sheet, zoom)
            self.first_follow(first, cam, g, waits=True)
            return
        vid = self.verdict(cam, g, lead, v, r, sheet, zoom, spent=not answer.early)
        self.ledger.update("events", lead, status="triaged")
        self._record(vid, lead, vis, "", keep_clip=v.real)
        ep, new_ep = self.episodes.add_look(cam, g, v, vis, vid, pc)
        if not v.real and not g.get("going_on"):
            back = self.episodes.taken_back(cam, g, v.label)
            if back:
                log.info("episode %s %s: its early look alone made it real, the whole event does not", back, cam)
        # (a lamp without an owner yet is not found: the local models look on, Diane.look_again)
        self.second(cam, g, bool(v.real) and (not waits or v.what in waits) and not (g.get("since") and v.what == "other"))
        rose = new_ep or v.severity > ep.get("prev_severity", 0)
        if v.real and v.severity >= 1 and rose:
            try:
                sara.note(cam, "diane", "diane-first-look", g["t_from"], g["t_to"], v.label,
                          {"what": v.what, "count": v.count, "severity": v.severity, "confidence": v.confidence,
                           "verdict": vid}, region=g["region"])
            except sara.SaraError as e:
                log.warning("note %s: %s", cam, e)
        followed = answer.early and v.severity < 3         # a first word goes now; what is urgent goes to the second look
        if followed:
            self.first_follow(first, cam, g, v, vid, ep, vis, lead)
        if answer.early:
            v = self.completed(cam, answer, v, vid)
        asks = self.operator is not None or self.session_takes("second_looks")
        why = self.wants_verify(v, vis, g["region"]) if asks and (rose or not ep["verified"]) else None
        done = self.ledger.decided(cam, v, g["region"], time.time() - self.s.decision_stands_min * 60) if why else None
        if done:
            self.ledger.update("verdicts", vid, stands_under=done["verdict_id"])
            self.episodes.second_look(ep["id"])             # (it weighs what was decided, not what the observer said)
            log.info("look %d %s: as decided at look %d, s%d", vid, cam, done["verdict_id"], done["severity"])
        elif why and (v.severity >= 3 or (self.ledger.verifies_last_hour(cam) < self.s.verify_per_camera_per_hour
                                          and self.ledger.verifies_last_hour() < self.s.verify_per_hour)):
            if getattr(self.session, "wants_episodes", False):
                if len(self.wake_why) > 500:            # looks that never went (over the budget): forgotten
                    self.wake_why.pop(next(iter(self.wake_why)))
                self.wake_why[vid] = self.why_of(why, v, new_ep, rose, pc, g["t_from"])
            self.verify_q.put(vid)
            ep["verified"] = 1
            self.ledger.update("episodes", ep["id"], verified=1)
        elif v.severity >= self.s.verify_min_severity or v.escalate:
            self.ledger.update("verdicts", vid, unverified=why or "no local evidence, unsure")
        if not followed:
            self.first_follow(first, cam, g, v, vid, ep, vis, lead)   # (last: a second look is on its way by now)

    def completed(self, cam: str, answer, v, vid: int):
        """The verdict with its reason, once the observer has written it: into the ledger's row, with what the answer
        cost. The judgement acted on stays; an answer that then judges otherwise (Claude Code asked twice) is a line in
        the log. An answer that breaks off after its judgement leaves it without a reason."""
        rest = answer.rest()
        if rest is None:
            log.warning("%s: the observer's answer broke off after its judgement (%s)", cam, str(answer.error)[:120])
            return v
        w, r = rest
        self.ledger.add_spend(r.model, "triage", r.usage, r.cost)
        if (w.real, w.what, w.severity) != (answer.v.real, answer.v.what, answer.v.severity):
            log.warning("%s: look %d: the whole answer judges otherwise than its beginning", cam, vid)
        v = v.model_copy(update={"reason": w.reason})
        self.ledger.update("verdicts", vid, reason=v.reason, model=r.model, cost=r.cost, ms=r.ms,
                           input_tokens=r.usage.input_tokens, output_tokens=r.usage.output_tokens)
        return v

    def verdict(self, cam: str, g: dict, event: int, v, r, sheet, zoom, unverified: str | None = None,
                spent: bool = True) -> int:
        """The observer's answer on an event in the ledger (its row's number), its cost and a line in the log.
        spent: false for a judgement whose answer is still being written (Diane.completed)."""
        if spent:
            self.ledger.add_spend(r.model, "triage", r.usage, r.cost)
        vid = self.ledger.insert(
            "verdicts", event_id=event, camera=cam, model=r.model, t_from=g["t_from"], t_to=g["t_to"],
            region=g["region"], real=int(v.real), what=v.what, label=v.label, count=v.count, severity=v.severity,
            confidence=v.confidence, reason=v.reason, escalate=int(v.escalate), sheet=str(sheet or ""),
            zoom=str(zoom or ""), input_tokens=r.usage.input_tokens, output_tokens=r.usage.output_tokens, cost=r.cost,
            ms=r.ms, created=time.time(), unverified=unverified)
        log.info("%s %s: %s s%d c%.2f %s (%d ms, $%.4f)%s", cam,
                 time.strftime("%H:%M:%S", time.localtime(g["t_from"])), v.label, v.severity, v.confidence,
                 "real" if v.real else "false", r.ms, r.cost, f", {unverified}" if unverified else "")
        return vid

    # -- the first word ([[notify.first_word]])
    def first_word(self, cam: str, g: dict, vis: dict, lead: int, ep: dict | None) -> dict | None:
        """A short line at once on the local models' word alone, before the observer is asked: "Reception: a
        person, just now. More in a moment.", with the picture. On the first site a verdict came 10 s after an
        event's start with the early look (3.3 s the wait, 2.4 s the clip and the local models, 4.2 s the
        observer's answer), and what people were sent came after a second look, later still; a tracker that
        followed a living person was right in 65 of 66 looks (detector.sure_of). Only where a rule of the owner's
        asks for it (Notifier.first_word: by camera, kind, hours), to the people's channels it names and, with
        `operator` among them, to the operator's agent (wake.first_item). One first word per kind in a real
        episode (not when the episode had that kind already), none within FIRST_GAP_S of the last from the
        camera, none for FIRST_AGAIN_S after one that the observer took back or could not check. Sent from a
        thread of its own: the observer is not kept waiting. What comes back goes to Diane.first_follow."""
        now = time.time()
        if self.dry or not (self.notifier.first or self.attention.any(now)):
            return None
        if self.stood is not None and self.stood.covers(g["t_from"]):
            return None                          # it was while Diane stood still: "just now" would be wrong
        kinds, clip = sure_of(vis["tracks_all"]), vis.get("clip_from")
        if kinds and clip is not None and not g.get("going_on"):     # over by now, and gone: the observer's word is
            last = [clip + t["t1"] for t in vis["tracks_all"]        # the first (first_by_observer), without "just now"
                    if ground.kind_of(t["name"]) in kinds and alive(t) and t.get("t1") is not None]
            if last and now - max(last) > FIRST_GONE_S:
                return None
        if kinds and ep is not None and ep["family"] == "real":
            had = self.what_of(ep["id"])
            kinds = [k for k in kinds if k not in had]
        kind = next((k for k in kinds if self.notifier.first_word(cam, [k], now)
                     or self.attention.wants(cam, k, "start", now)), None)
        if kind is None or self.over_budget():
            return None
        late = self.late(g, now)
        with self.first_lock:
            if (now - self.first_denied.get(cam, 0.0) < FIRST_AGAIN_S
                    or now - self.first_last.get(cam, 0.0) < FIRST_GAP_S):
                return None
            people, att = self.first_for(cam, kind, now)
            if late:
                people = []
            if not people and not att["tell"]:
                return None
            self.first_last[cam] = now
        agent = att["tell"]
        place = self.place(cam)
        langs = {ch.language for ch in map(self.notifier.channel, people) if ch is not None} | {self.s.language}
        said = {lang: words.w(f"first_{kind}", lang, camera=place) for lang in langs}
        best = (vis.get("best") or {}).get("path")
        picture = best if best and Path(best).exists() else str(vis["full"]) if vis["full"] else None
        item = notify.Item(kind="first", camera=cam, title=said[self.s.language], text=said[self.s.language],
                           said=True, t_start=g["t_from"], t_end=g["t_to"], what=[kind], picture=picture,
                           texts={lang: {"title": t, "text": t} for lang, t in said.items()},
                           ref={"first": lead, "camera": cam})
        first = {"kind": kind, "names": people, "lead": lead, "out": {}, "agent": None, "att": att, "t": now}

        def send():
            after = time.time() - g["t_from"]
            told = None
            if people:                # beside the agent's item: that one waits for the site's word (sitetools.context)
                told = threading.Thread(target=lambda: first.update(out=self.notifier.send_only(people, item)),
                                        name="first-word-people", daemon=True)
                told.start()
            if agent:
                usual = self.usual_here(cam, kind)
                first["agent"] = self.first_to_agent(
                    f"first word{', LATE' if late else ''}: {cam}: a {kind}, {late or 'just now'} ({after:.0f} s after "
                    f"the event's start), by the local object models; the observer's word follows."
                    + (f" Picture: {picture}." if picture else "")
                    + self.usual_words(usual) + self.att_words(att) + " Nothing is asked.",
                    wake.first_item(cam, self.info(cam), g["t_from"], kind, "local models", after, picture, lead,
                                    att=att, usual=usual, late=bool(late)))
            if told is not None:
                told.join()
            log.info("first word %s: %s, %.1f s after the start: %s%s", cam, kind, after, first["out"] or "",
                     " operator" if first["agent"] else "")
        first["thread"] = threading.Thread(target=send, name="first-word", daemon=True)
        first["thread"].start()
        with self.first_lock:
            self.first_open[cam] = first
        return first

    @staticmethod
    def late(g: dict, now: float) -> str:
        """Words for a first word that comes FIRST_LATE_S or more after the end of the pictures it is about (the
        looks were behind), else nothing. Not the time since the event's begin: somebody can come in minutes after it.
        On the first site a word on four people at breakfast came 7.6 minutes after its pictures, as a first word
        like any other."""
        ago = now - g["t_to"]
        return "" if ago < FIRST_LATE_S else (f"seen until {time.strftime('%H:%M:%S', time.localtime(g['t_to']))}, "
                                              f"{ago / 60:.0f} min ago, for the looks are behind: no news, the "
                                              f"scene now may be another")

    # -- who comes back, who is still there (diane hear --back, diane remind)
    def there(self, cam: str, at: float | str, path: Path) -> list[dict]:
        """Who and what the general model sees in the camera's picture of that moment (a time of Sara's memory, or
        "now"): [{"what": person or vehicle, "conf"}], the surest first, one for each thing."""
        sara.look_still(cam, at, path, width=1280)
        found = [{"what": ground.kind_of(d["name"]), "conf": round(float(d["conf"]), 2)}
                 for d in self.vision.detect(path, "general", first=True) if d["conf"] >= THERE_CONF]
        return sorted((f for f in found if f["what"]), key=lambda f: -f["conf"])

    def seen_between(self, cam: str, kind: str, a: float, b: float) -> tuple[dict[float, bool], str]:
        """Whether one of that kind is in the camera's pictures from a to b, the newest at b and one every BACK_STEP_S
        before it: {moment: seen} without the moments that could not be asked, and why not. All at once: nine
        pictures and the model's word on them take about half a second."""
        step = max(BACK_STEP_S, (b - a) / (BACK_LOOKS - 1))
        moments, failed = [b - i * step for i in range(int(max(0.0, b - a) / step + 1e-6) + 1)], ""
        with tempfile.TemporaryDirectory(prefix="diane-before-") as d, ThreadPoolExecutor(len(moments)) as pool:
            asked = [(t, pool.submit(self.there, cam, t, Path(d) / f"before-{i}.jpg")) for i, t in enumerate(moments)]
            out = {}
            for t, f in asked:
                try:
                    out[t] = any(x["what"] == kind for x in f.result())
                except Exception as e:                # (its moment is out of Sara's memory)
                    failed = str(e)[:120]
        return out, failed

    def awaited(self, cam: str, at: float) -> set[str]:
        """The kinds of which the operator waits to hear who comes back to this camera, and nobody is there now."""
        return {k for k, gap in ((k, self.attention.back_after(cam, k)) for k in attention.SEEN_KINDS)
                if gap is not None and at - self.seen_at.get((cam, k), self.began) >= gap}

    def waits_for(self, cam: str, at: float, ep: dict | None) -> set[str]:
        """The kinds somebody waits to hear of at this camera: who comes back (awaited), and whoever a rule of a
        first word names while the open real episode had none of them yet. An event that goes on is looked at again
        until one of them is found, whatever else is known of it (Diane.second). At the first site a van seen through the
        glass of the door had opened the reception's episode; the courier's event 5 s later was counted into it at
        its early look, "known" by that, and nothing looked until its end: they came in 10 s after its begin, stood
        at the desk for half a minute, left, and the first word went 40 s after that."""
        now = time.time()
        named = {k for k in attention.SEEN_KINDS
                 if self.notifier.first_word(cam, [k], now) or self.attention.wants(cam, k, "start", now)}
        if named and ep is not None and ep["family"] == "real" and named & set(self.what_of(ep["id"])):
            named = set()
        return self.awaited(cam, at) | named

    def came_back(self, cam: str, g: dict, vis: dict, lead: int, ep: dict | None) -> dict | None:
        """Somebody appears in a real episode that had such a one before, after nobody was there for as long as the
        operator's own rule says (`diane hear CAMERA --back 2m`): told to the operator's agent alone, as a first word
        with `back`. An episode of a room goes on while people come and go, and only its first person was told: on
        the first evening of a site's lamp order the owner came back to a dark reception twice and nothing said so.
        The time between two looks that had a person is not enough: whoever sits still makes no event, and moves
        again after minutes. So the picture BEFORE_S before the event is asked: somebody there already was never
        away. (That evening: nobody in the pictures before the three returns, a person at 0.53 to 0.89 in all six
        before somebody seated moved.)
        Nor do the looks know all of the time between: an event that goes on for minutes is looked at after its end,
        and "nobody was there for 139 s" was said of a desk where three people had stood through all but the last 20
        of them (their event waited in line; the one who stayed sat behind the desk, a head's top in the picture 3 s
        before). So the pictures of the rule's whole time are asked (Diane.seen_between), and what is told is that
        nobody was seen.
        And the observer's word is a sight like the local models': where they were not sure of the one who came
        in, the observer's verdict was the episode's first word, and the next event 6 s later, of which they were
        sure, was told as "back, the looks saw none for 8814 s" (the time since Diane's start). The absence counts
        from the last real verdict of that kind in the episode too."""
        kinds, now, clip = sure_of(vis["tracks_all"]), time.time(), vis.get("clip_from")
        came: dict[str, float] = {}               # kind -> when this look first had one, and last
        left: dict[str, float] = {}
        for t in vis["tracks_all"]:
            k = ground.kind_of(t["name"])
            if k and alive(t) and t["conf"] >= THERE_CONF:
                a, b = ((clip + t["t0"], clip + t["t1"]) if clip is not None and t.get("t1") is not None
                        else (g["t_from"], g["t_to"]))
                came[k], left[k] = min(a, came.get(k, a)), max(b, left.get(k, b))
        with self.first_lock:
            was = {k: self.seen_at.get((cam, k), self.began) for k in kinds}
            away = self.awaited(cam, g["t_from"]) if g.get("going_on") else set()
            for k, t in left.items():
                if k not in away or k in kinds:       # (a glimpse of one who comes back, a door that opens, ends no
                    # absence while the event goes on: they are told when a look again has them surely)
                    self.seen_at[(cam, k)] = max(self.seen_at.get((cam, k), 0.0), t)
        if self.dry or not kinds or ep is None or ep["family"] != "real":
            return None                               # (an episode's first one is the first word's: Diane.first_word)
        for kind in kinds:
            gap = self.attention.back_after(cam, kind, now)
            if gap is None:
                continue
            judged = self.judged_last(ep["id"], kind)
            if judged is None:                        # (the episode had none yet: the first word's)
                continue
            since = max(was[kind], judged)
            nobody = came[kind] - since
            if nobody < gap or now - self.first_denied.get(cam, 0.0) < FIRST_AGAIN_S:
                continue
            last = g["t_from"] - BEFORE_S
            before, failed = self.seen_between(cam, kind, min(last, came[kind] - gap), last)
            if failed:                                # (nothing left to ask: the looks' word alone)
                log.info("back %s: %s of the pictures before the event could be asked (%s)", cam,
                         len(before) or "none", failed)
            seen = [t for t, yes in before.items() if yes]
            if before.get(last) or len(seen) >= BACK_SEEN:
                with self.first_lock:
                    self.seen_at[(cam, kind)] = max(self.seen_at.get((cam, kind), 0.0), *seen)
                log.info("back %s: no, a %s was there %.0f s before (in %d of %d pictures)", cam, kind,
                         max(0.0, came[kind] - max(seen)), len(seen), len(before))
                continue
            with self.first_lock:
                att = self.attention.decide(cam, kind, "back", False, now)
            if not att["tell"]:
                continue
            best = (vis.get("best") or {}).get("path")
            picture = best if best and Path(best).exists() else str(vis["full"]) if vis["full"] else None
            after, late = now - g["t_from"], self.late(g, now)
            line = (f"first word{', LATE' if late else ''}: {cam}: a {kind} is back, {late or 'just now'} ({after:.0f} s "
                    f"after the event's start), by the local object models; the looks saw none for {nobody:.0f} s"
                    + (f", nor did {len(before) - len(seen)} of {len(before)} pictures of the last "
                       f"{came[kind] - min(before):.0f} s" if before else "")
                    + f" (who sits hidden is not seen), and episode {ep['id']} is still open."
                    + (f" Picture: {picture}." if picture else "") + self.att_words(att) + " Nothing is asked.")
            item = wake.first_item(cam, self.info(cam), g["t_from"], kind, "local models", after, picture, lead,
                                   episode=ep["id"], att=att, late=bool(late), back={"last": since, "nobody_s": nobody,
                                                                    "pictures": len(before), "seen_in": len(seen)})
            log.info("back %s: %s, %.1f s after the start, nobody seen for %.0f s (in %d of %d pictures)", cam, kind,
                     after, nobody, len(seen), len(before))
            threading.Thread(target=self.first_to_agent, args=(line, item), name="back", daemon=True).start()
            return item
        return None

    def reminder(self) -> None:
        """The thread of the operator's reminders: a look at the list every 2 s."""
        while not self.stop.wait(2):
            try:
                for r in self.attention.reminders():
                    self.remind(r)
            except Exception as e:
                log.exception("reminders: %s", e)

    def remind(self, r: dict) -> dict | None:
        """A reminder's moment has come: is somebody there? Three pictures a second apart, until one shows it. Told
        when one is there, when it could not be seen, and otherwise only where the reminder asks for either way."""
        cam, now = r["cameras"][0], time.time()
        folder = pictures_dir(cam, now)
        folder.mkdir(parents=True, exist_ok=True)
        path, found, seen, error = folder / f"remind-{r['id']}.jpg", [], False, ""
        for i in range(3):
            if i and self.stop.wait(1):
                break
            try:
                if not self.vision.enabled:
                    raise RuntimeError("the local models are off")
                found, seen = [f for f in self.there(cam, "now", path) if f["what"] in r["what"]], True
            except Exception as e:
                error = str(e)[:160]
            if found:
                break
        outcome = "there" if found else "nobody" if seen else "unknown"
        self.ledger.update("attention", r["id"], outcome=outcome)
        log.info("reminder %s: %s%s", cam, outcome, "" if seen else f" ({error})")
        if outcome == "nobody" and "end" not in r["moments"]:
            path.unlink(missing_ok=True)
            return None
        kind = r["what"][0] if len(r["what"]) == 1 else "person or vehicle"
        said = {"there": " and ".join(f"a {w}" for w in dict.fromkeys(f["what"] for f in found)) + " is there now",
                "nobody": f"no {kind} is there now",
                "unknown": f"whether a {kind} is there could not be seen ({error})"}[outcome]
        shown = path if path.exists() else None
        return self.first_to_agent(
            f"your reminder: {cam}: {said}" + (f" ({r['why']})" if r["why"] else "") + "."
            + (f" Picture: {shown}." if shown else "") + " Nothing is asked.",
            wake.reminder_item(r, self.info(cam), outcome, found, shown, now))

    def first_for(self, cam: str, kind: str, now: float) -> tuple[list[str], dict]:
        """Who hears of this kind at this camera now: the people's channels by the site's rules, and what the
        operator's own rules make of it for the agent (attention.Attention.decide: counted there, so asked once
        per occurrence)."""
        want = self.notifier.first_word(cam, [kind], now) if kind in notify.FIRST_KINDS else None
        people, base = self.first_targets(want[1]) if want else ([], False)
        return people, self.attention.decide(cam, kind, "start", base, now)

    @staticmethod
    def usual_here(cam: str, kind: str) -> dict | None:
        """How usual such a thing is at this camera at this time of day (read.usual_here); None when it cannot be
        said."""
        try:
            from . import read
            return read.usual_here(cam, kind)
        except Exception as e:
            log.info("usual %s %s: %s", cam, kind, e)
            return None

    @staticmethod
    def usual_words(usual: dict | None) -> str:
        if not usual:
            return ""
        if not usual["days"]:
            return f" Not usual here at this hour: on none of the last {usual['of_days']} days."
        return f" Usual here at this hour: on {usual['days']} of the last {usual['of_days']} days."

    @staticmethod
    def att_words(att: dict) -> str:
        """What the operator's own rules add to an item's line."""
        why = "; ".join(a["why"] for a in att.get("asked") or [] if a.get("why"))
        return ((" You expected it" + (f": {why}." if why else ".") if att.get("expected") else
                 f" You asked: {why}." if why else "")
                + (f" {att['held']} like it were held back by your pace before it." if att.get("held") else ""))

    def first_targets(self, names: list[str]) -> tuple[list[str], bool]:
        """A first word's channels, and whether the operator's agent hears it (the name `operator` where no channel
        is called so)."""
        agent = notify.OPERATOR in names and self.notifier.channel(notify.OPERATOR) is None
        return [n for n in names if not (agent and n == notify.OPERATOR)], agent

    def place(self, cam: str) -> str:
        """A camera's name for a line people read (never an address), else its id."""
        name = self.info(cam).get("name")
        return name if isinstance(name, str) and name.strip() and "://" not in name else cam

    def first_to_agent(self, line: str, item: dict) -> dict | None:
        """A first word handed to the operator's agent (`diane wait`, the wake command, or the hosted session's
        line); the item, with its id when the transport gave one, or None when no agent runs."""
        session_ = getattr(self, "session", None)
        if (session_ is not None and item.get("kind") in sitetools.CONTEXT_ITEMS and item.get("camera")
                and not item.get("update_of")):       # what the site knows at this moment (sitetools.context)
            site = sitetools.context(item["camera"], item["kind"])
            if site:
                item["site"] = site
                line += "".join(f" Site {name}: {json.dumps(o, ensure_ascii=False)}." for name, o in site.items())
        if session_ is None or not session_.submit("[Diane] " + line, item):
            log.info("no operator runs to hear it (%s)", item.get("kind"))
            return None
        return item

    def first_follow(self, first: dict | None, cam: str, g: dict, v=None, vid: int | None = None,
                     ep: dict | None = None, vis: dict | None = None, lead: int | None = None,
                     waits: bool = False) -> None:
        """After the look. A first word went: what follows it, on the channels and to the agent that got it: the
        observer's label when the thing is real; that it was not so, with the label, when not; a plain line when
        the observer could not look (v None; waits: it will, when it can be reached); in the last two, and when the observer saw another kind of thing, no
        first word from that camera for FIRST_AGAIN_S. None went (the local models were not sure): the observer's
        verdict is the first word when it is real, of a kind a rule names, and the first of that kind in its
        episode (Diane.first_by_observer). Never raises: the look is done by now."""
        try:
            if v is not None:
                self.first_taken_back(cam, g, v, vid, ep)
            if first is not None:
                with self.first_lock:
                    if self.first_open.get(cam) is first:
                        del self.first_open[cam]
                    elif first.get("borne_out"):    # the look at another event of the same thing has answered it
                        return
                self._first_follow(first, cam, g, v, vid, ep, waits)
            elif v is not None and ep is not None:
                same = self.first_of_same(cam, v)
                if same is not None:
                    self._first_follow(same, cam, g, v, vid, ep)
                else:
                    self.first_by_observer(cam, g, vis or {}, lead, v, vid, ep)
        except Exception as e:
            log.exception("first word %s: what follows it: %s", cam, e)

    def first_of_same(self, cam: str, v) -> dict | None:
        """The local models' first word of this kind from this camera, a moment ago and not answered yet: a real
        verdict on another event is the observer's word on it, not a first word of its own. One car had made two
        events 3 s apart; the looks ran side by side, the second event's verdict came before the first's, and the
        operator heard of a vehicle twice: after dark that is a second car (12-23, looks 8920 and 8921)."""
        with self.first_lock:
            first = self.first_open.get(cam)
            if first is None or not v.real or v.what != first["kind"] or time.time() - first["t"] >= FIRST_GAP_S:
                return None
            del self.first_open[cam]
            first["borne_out"] = True
            return first

    def stands(self, first: dict, cam: str, g: dict) -> None:
        """A first word the observer bore out while its event goes on is kept for the look at the whole event."""
        if g.get("going_on"):
            first["t_from"] = g["t_from"]
            with self.first_lock:
                self.first_stands[cam] = first

    def first_taken_back(self, cam: str, g: dict, v, vid: int | None, ep: dict | None) -> None:
        """A first word that the observer's early look bore out (or was), and the look at the whole event does not:
        told to whoever got it, once, as when the observer takes back what the local models said. At the first site
        a car that passed on the road outside was "came in" at the early look; ten seconds later the look at the
        whole event said that it was no vehicle, nobody was told, and the operator lit the way for it seven seconds
        after that. Rare: 3 of 422 early looks with a person or a vehicle in two and a half days. A vehicle where a
        person was said, or the other way round, takes nothing back: somebody gets out of a car. Neither does a real
        thing of kind "other" where a vehicle was said: it was a tractor (12-23, look 8177)."""
        with self.first_lock:
            first = self.first_stands.get(cam)
            if first is None or g.get("going_on") or not g["t_from"] - 0.01 <= first["t_from"] <= g["t_to"]:
                return
            del self.first_stands[cam]                # the whole event is judged: this is the last word on it
        stands = (*notify.FIRST_KINDS, "other") if first["kind"] == "vehicle" else notify.FIRST_KINDS
        if not v.real or v.what not in stands:
            self._first_follow(first, cam, g, v, vid, ep, whole=True)

    def _first_follow(self, first: dict, cam: str, g: dict, v, vid: int | None, ep: dict | None,
                      waits: bool = False, whole: bool = False) -> None:
        """whole: v is of the look at the whole event, after one that bore the first word out (first_taken_back):
        nothing against the camera's next first word."""
        if whole:
            pass
        elif v is None or not v.real or v.what != first["kind"]:
            self.first_denied[cam] = time.time()
        else:
            self.stands(first, cam, g)
        first["thread"].join(60)
        names = [n for n, out in first["out"].items() if out == "sent"]
        follow = (first.get("att") or {}).get("follow", "always")
        if first["agent"] is not None and (follow == "always" or (
                follow == "changes" and (v is None or not v.real or v.what != first["kind"]))):
            verdict = None if v is None else {"real": bool(v.real), "what": v.what, "label": v.label,
                                              "reason": getattr(v, "reason", ""), "severity": int(v.severity)}
            line = ("the observer cannot be reached; it looks when it can." if waits else
                    "the observer could not look." if v is None else
                    ("taken back. The observer's look at the whole event: " if whole else "the observer: ")
                    + f"{'real' if v.real else 'not real'}, {v.what}: {v.label}"
                    + (f" (look {vid}, episode {ep['id']})." if ep else "."))
            self.first_to_agent(
                f"first word {cam}, {first['kind']}: {line} Nothing is asked.",
                wake.first_item(cam, self.info(cam), g["t_from"], first["kind"], "observer",
                                time.time() - g["t_from"], None, first["lead"], verdict, vid,
                                ep["id"] if ep else None, update_of=first["agent"].get("id")))
        if not names:
            return
        old = {"first": first["lead"], "camera": cam}
        ref = {"episode": ep["id"], "look": vid, "camera": cam, "first": first["lead"]} if ep else old
        if ep:
            self.notifier.adopt(old, ref)
        said = self.labels(names, v.label if v is not None else "")
        said = {lang: words.w("first_waits" if waits else "first_failed", lang) if v is None else label if v.real else
                words.w("first_not", lang, label=label) for lang, label in said.items()}
        site = self.s.language
        item = notify.Item(kind="first", camera=cam, title=said[site], text=said[site], said=True,
                           severity=int(v.severity) if v is not None else 0, t_start=g["t_from"], t_end=g["t_to"],
                           what=[v.what] if v is not None and v.what else [], thread=True, ref=ref,
                           texts={lang: {"title": t, "text": t} for lang, t in said.items()})
        out = self.notifier.follow(names, item)
        log.info("first word %s followed (%s): %s", cam, "waits" if waits else "no look" if v is None else "real" if v.real else
                 "taken back", out)

    def labels(self, names: list[str], label: str) -> dict[str, str]:
        """The observer's label in the language of each of these channels (it wrote it in the site's)."""
        site = self.s.language
        out = {site: label}
        for lang in {ch.language for ch in map(self.notifier.channel, names) if ch is not None} - {site}:
            t = self.say_in([label], lang) if label else None
            out[lang] = t[0] if t else label
        return out

    def first_by_observer(self, cam: str, g: dict, vis: dict, lead: int | None, v, vid: int | None, ep: dict) -> None:
        """The observer's verdict as the first word: the local models were not sure at this look (on the first
        site's early clips, 10 of 60 person events and 9 of 17 vehicles), the verdict is real and of a kind a rule
        names for the camera, and no earlier look of the episode had that kind. One line with the picture to the
        rule's channels ("Reception: two guests come down the stairs"), the item to the agent. A person of whom the
        local models saw nothing at all (detector.nobody_there) is told to the agent alone, with that said; the people hear
        of it when a later look of the episode has the local models' person too."""
        now = time.time()
        if self.dry or not v.real or not (self.notifier.first or self.attention.any(now)):
            return
        if not (v.what in notify.FIRST_KINDS and self.notifier.first_word(cam, [v.what], now)) \
                and not self.attention.wants(cam, v.what, "start", now):
            return
        weak = v.what == "person" and nobody_there(vis)
        later = v.what == "person" and self.first_weak.get(cam) == ep["id"]      # the agent has heard of it
        if later and weak:
            return
        if not later and self.ledger.q("SELECT COUNT(*) FROM verdicts WHERE episode_id=? AND real=1 AND what=?",
                                       (ep["id"], v.what))[0][0] != 1:
            return
        with self.first_lock:
            if later:
                del self.first_weak[cam]
                want = self.notifier.first_word(cam, [v.what], now)
                people, att = self.first_targets(want[1])[0] if want else [], {"tell": False}
            else:
                people, att = self.first_for(cam, v.what, now)
            if weak:
                self.first_weak[cam], people = ep["id"], []
            late = self.late(g, now)
            if late:
                people = []
            if not people and not att["tell"]:
                return
            self.first_last[cam] = now
        agent = att["tell"]
        best = (vis.get("best") or {}).get("path")
        picture = best if best and Path(best).exists() else str(vis["full"]) if vis.get("full") else None
        after = now - g["t_from"]
        first = {"kind": v.what, "names": people, "lead": lead, "out": {}, "agent": None, "att": att}

        def tell_people():
            place, site = self.place(cam), self.s.language
            said = {lang: f"{place}: {label}" for lang, label in self.labels(people, v.label).items()}
            first["out"].update(self.notifier.send_only(people, notify.Item(
                kind="first", camera=cam, title=said[site], text=said[site], said=True, severity=int(v.severity),
                t_start=g["t_from"], t_end=g["t_to"], what=[v.what], picture=picture,
                texts={lang: {"title": t, "text": t} for lang, t in said.items()},
                ref={"episode": ep["id"], "look": vid, "camera": cam, "first": lead})) or {})

        def send():
            told = threading.Thread(target=tell_people, name="first-word-people", daemon=True) if people else None
            if told is not None:      # beside the agent's item: that one waits for the site's word (sitetools.context)
                told.start()
            if agent:
                usual = self.usual_here(cam, v.what)
                first["agent"] = self.first_to_agent(
                    f"first word{', LATE' if late else ''}: {cam}: {v.what}, by the observer ({after:.0f} s after the "
                    f"event's start{'; ' + late if late else ''}): {v.label} (look {vid}, episode {ep['id']})."
                    + (f" Picture: {picture}." if picture else "")
                    + (" The local models saw no person at all, in the still or the clip: such a word is often "
                       "wrong, look at the picture before you act on it; the people were not told." if weak else "")
                    + self.usual_words(usual) + self.att_words(att) + " Nothing is asked.",
                    wake.first_item(cam, self.info(cam), g["t_from"], v.what, "observer", after, picture, lead,
                                    {"real": True, "what": v.what, "label": v.label,
                                     "reason": getattr(v, "reason", ""), "severity": int(v.severity)},
                                    vid, ep["id"], att=att, usual=usual, weak=weak, late=bool(late)))
            if told is not None:
                told.join()
            log.info("first word %s: %s by the observer, %.1f s after the start: %s%s", cam, v.what, after,
                     first["out"] or "", " operator" if agent else "")
        first["thread"] = threading.Thread(target=send, name="first-word", daemon=True)
        first["thread"].start()
        self.stands(first, cam, g)    # (a look at the whole event that ends meanwhile waits for this thread)
        first["thread"].join()

    def say_in(self, lines: list[str], lang: str) -> list[str] | None:
        """lines in lang, by the operator's model, by the observer's when it cannot; None when neither could."""
        for m in ((self.operator.model if self.operator and not self.operator_over_budget() else None),
                  self.observer):
            t = translate.translate(m, lines, lang, self.ledger, source=self.s.language) if m is not None else None
            if t:
                return t
        return None

    def goes_first(self, cam: str) -> bool:
        """Whether this camera's looks go before the others' at the local models: an entrance whose ground is watched,
        or a camera the operator asked to hear of. On a wet evening nine looks came within 20 s, most of them insects
        at one lamp, and the car at the gate stood 19 s in line among them."""
        return cam in (self.s.ground or {}) or any(r["mode"] == "hear" and cam in r["cameras"]
                                                   for r in self.attention.rules())

    def see(self, cam: str, g: dict, pc: dict, d: Path, stem: str) -> dict:
        """The middle tier: the camera's model for stills (its own, the site's or the general one:
        Settings.still_model) on the full picture of the moment, both trackers on
        a clip of the event, and the clip's best picture of its main thing. Free (a local GPU); what it found goes
        to the observer as evidence and to the vision gate; the clip and the best picture are kept to show."""
        vis = {"full": None, "site_in": [], "site_out": [], "general": None, "open": None, "own": None, "tracks_all": [],
               "notes": [], "text": "", "clip": None, "best": None, "clip_from": None}
        t0 = g.get("since") or g["t_from"]
        at = g["region_at"] or (t0 + g["t_to"]) / 2
        full, first = d / f"{stem}-full.jpg", self.vision.enabled and self.goes_first(cam)
        clip, side = d / f"{stem}-clip.mp4", self.side_by_side()

        def still():
            try:
                sara.look_still(cam, at, full, width=1920)
                vis["full"] = full
                if self.vision.enabled:
                    now = time.time()
                    found = mark_fixed(self.vision.detect(full, self.s.still_model(cam)[0], first=first),
                                       self.ledger.earlier_detections(cam, now - FIXED_WINDOW_S), now)
                    vis["site_in"], vis["site_out"] = split_by_region(found, g["region"])
            except sara.SaraError as e:
                vis["notes"].append(f"full still: {e.code}")
            except Exception as e:
                vis["notes"].append(f"the still's model: {e}")

        def film():
            try:
                # (no more of it than the trackers read, and a little: looks that waited grew into one of 19 minutes)
                made = sara.clip(cam, t0 - 2, min(g["t_to"] + 2, t0 + TRACK_FRAMES / 10 + 5), clip,
                                 fps=10, width=1280)
                vis["clip"] = clip
                # Sara begins a clip at the key picture before the moment asked for: 0 to 2 s earlier on most cameras,
                # 8 s on those with a key picture every 10 s; the tracks' times count from there
                vis["clip_from"] = _moment((made or {}).get("from")) or t0 - 2
                if not self.vision.enabled:
                    return
                vocab = pc.get("vocab") or default_vocab()
                quiet = [r for r in map(parse_region, self.info(cam).get("motion_ignore") or []) if r]
                if g.get("ground"):       # the ground inside lies in what Sara leaves out: who stands there stirs
                    quiet = []
                how = {"ignore": quiet, "max_frames": TRACK_FRAMES, "long": g["t_to"] - t0 >= LONG_CLIP_S,
                       "first": first}
                if side:
                    vis["skip_s"] = max(0.0, t0 - 2 - vis["clip_from"])
                    how.update(beside=True, skip_s=vis["skip_s"])

                def words():
                    vis["open"] = self.vision.track(clip, "open", vocab, best_image=d / f"{stem}-best-o.jpg", **how)
                other = Beside(words) if side else None
                vis["general"] = self.vision.track(clip, "general", best_image=d / f"{stem}-best-g.jpg", **how)
                other.get() if other else words()
                own = self.s.still_model(cam)[0]
                if own not in ("site", "general"):      # a model of this camera's own follows the clip too: by
                    # night a gate's model followed the headlights down the drive where the other two had no track
                    vis["own"] = self.vision.track(clip, own, best_image=d / f"{stem}-best-s.jpg", **how)
            except sara.SaraError as e:
                vis["notes"].append(f"clip: {e.code}")
            except Exception as e:
                vis["notes"].append(f"trackers: {e}")
        if side:
            other = Beside(still)
            film()
            other.get()
        else:
            still()
            film()
        left_out = self.leave_out(cam, vis)
        vis["tracks_all"] = [t for key in ("general", "open", "own") if vis[key] for t in vis[key]["tracks"]]
        vis["best"] = self._best(vis)
        if not self.vision.enabled:
            vis["text"] = "Local object models: not on this computer."
            return vis
        lines = ["Local object models (free, on this computer; good by day, weaker on small things in night pictures; "
                 "places are (x,y) from the picture's top left, as parts of its width and height):"]
        if vis["full"] is not None:
            name = self.s.still_model(cam)[1]
            fixed = fixed_names(vis["site_in"] + vis["site_out"])
            lines.append(f"- {name}, full picture at the moment the motion was found: inside the region: "
                         f"{summary(vis['site_in'])}; elsewhere: {summary(vis['site_out'])}"
                         + (f"; always there, no evidence of this event (the same name at the same place in most "
                            f"of this camera's looks for hours: a fixed thing or a false box): {fixed}"
                            if fixed else ""))
        for key, name in (("general", "YOLO26x (COCO)"), ("open", "YOLOE-26x looking for this camera's words"),
                          ("own", self.s.still_model(cam)[1])):
            if vis[key] is not None:
                before = t0 - vis["clip_from"] - vis.get("skip_s", 0) if vis["clip_from"] else 2
                span = (f"the first {vis[key]['frames'] / 10:.0f} s of a clip from {max(0.0, before):.0f} s before "
                        f"the event (the event goes on after them)") if vis[key].get("cut") else \
                    f"a clip of the last {g['t_to'] - t0 + before:.0f} s" if g.get("since") else \
                    (f"a clip from {max(0.0, before):.0f} s before "
                     f"{'the event to now' if g.get('going_on') else 'to 2 s after the event'}")
                lines.append(f"- {name}, tracking {span}: "
                             f"{track_summary(vis[key]['tracks'], g['region'], vis[key]['frames'])}")
        vis["light"] = next((vis[k]["light"] for k in ("general", "open", "own") if vis[k] and vis[k].get("light")), None)
        told = light_words(vis["light"], vis["clip_from"])
        if told:
            lines.append(f"- {told}")
        whose = lamp_words(vis["light"]) if cam in self.s.night_lamps else None
        if whose:
            lines.append(f"- {whose}")
        behind = next((vis[k]["behind"] for k in ("general", "open", "own") if vis[k] and vis[k].get("behind") is not None), None)
        vis["lit"] = behind_words(behind, vis["clip_from"])       # told last (way_words)
        if left_out:
            lines.append(f"- left out, for they stayed outside on the road (not this site's, no part of this event): "
                         f"{', '.join(left_out)}")
        if vis["notes"]:
            lines.append(f"- missing: {'; '.join(vis['notes'])}")
        vis["text"] = "\n".join(lines)
        return vis

    @staticmethod
    def _best(vis: dict) -> dict | None:
        """Of the trackers' best pictures, the one of a thing that moved (a flock, else the surer), the others
        deleted."""
        cands = [b for b in ((vis.get(k) or {}).get("best") for k in ("general", "open", "own")) if b]
        if not cands:
            return None
        best = max(cands, key=lambda b: (b.get("crowd") or 0, b.get("conf") or 0))
        for b in cands:
            if b is not best:
                Path(b["path"]).unlink(missing_ok=True)
        return best

    def sheet(self, cam: str, g: dict, stem: str) -> tuple[Path | None, list[str]]:
        """The stills across the event on one sheet, from Sara; with a note why there is none."""
        sheet = pictures_dir(cam, g["t_from"]) / f"{stem}-sheet.jpg"
        t0 = g.get("since") or g["t_from"]
        span = max(0.0, g["t_to"] - t0)
        tiles = 4 if span < 4 else 6 if span < 20 else 9
        try:
            sara.look_sheet(cam, t0 - 2, g.get("until") or g["t_to"] + 1, sheet, tiles=tiles)
        except sara.SaraError as e:
            return None, [f"sheet: {e.code}"]
        return sheet, []

    def pictures(self, cam: str, g: dict, stem: str, full: Path | None, around: tuple | None = None,
                 when: float | None = None, made=None) -> tuple[Path | None, Path | None, list[str]]:
        """The sheet across the event from Sara (made: one that is being made already, a Beside), and the zoom: around
        the thing a tracker followed when there is one, cut out of the camera's picture of the moment the tracker saw it
        best (when; g["zoom_at"] says so), else Sara's region out of the full still of the moment the motion was found."""
        d = pictures_dir(cam, g["t_from"])
        if made is None and self.side_by_side():
            made = Beside(lambda: self.sheet(cam, g, stem))
        sheet, notes = (None, []) if made is not None else self.sheet(cam, g, stem)
        zoom = None
        where = around or (parse_region(g["region"]) if g["region"] else None)
        g["zoom_from"] = "track" if around else "region"
        g["zoom_at"] = None
        if around and when is not None:
            thing = d / f"{stem}-thing.jpg"                 # the camera's picture of that moment: only cut from
            try:
                sara.look_still(cam, when, thing, width=1920)
                zoom = d / f"{stem}-zoom.jpg"
                crop(thing, where, zoom)
                g["zoom_at"] = when
            except Exception as e:                          # Sara has it no more, or no answer: the full still
                log.info("%s: no picture of the thing's moment (%s): the zoom is cut out of the full still", cam, e)
                zoom = None
            thing.unlink(missing_ok=True)
        if zoom is None and where and full is not None:
            zoom = d / f"{stem}-zoom.jpg"
            try:
                crop(full, where, zoom)
            except Exception as e:
                notes.append(f"zoom: {e}")
                zoom = None
        if made is not None:
            sheet, more = made.get()
            notes += more
        return sheet, zoom, notes

    def _record(self, vid: int | None, event_id: int, vis: dict, note: str, keep_clip: bool = False) -> None:
        """What the local models found, the best picture and (for a real look) the clip; a clip nobody will show
        is deleted (media.drop_clip)."""
        if not keep_clip:
            media.drop_clip(vis.get("clip"))
        self.ledger.insert("detections", verdict_id=vid, event_id=event_id, full=str(vis["full"] or ""),
                           inside=json.dumps(vis["site_in"]), outside=json.dumps(vis["site_out"]),
                           tracks=json.dumps({"general": vis["general"], "open": vis["open"],
                                              **({"own": vis["own"]} if vis.get("own") else {})}),
                           best=json.dumps(vis["best"]) if vis.get("best") else None,
                           clip=str(vis["clip"]) if keep_clip and vis.get("clip") else None,
                           note=note or None, created=time.time())

    # -- the second look
    def session_takes(self, route: str) -> bool:
        return self.session is not None and route in self.s.session_routes

    def verifier(self) -> None:
        """Second looks. Each is a row of the ledger's asks (src/diane/asks.py) before anybody is woken: handed to
        the operator agent when one takes it (its answer comes through `diane decide`); past its time without one,
        or at once when nobody takes it, the fallback: the one-shot question, or the first look stands. Whoever
        answers holds the row first, so a look gets one answer and one announcement."""
        while not self.stop.is_set():
            self.session_answers()
            try:
                vid = self.verify_q.get(timeout=1)
            except queue.Empty:
                continue
            if self.operator_over_budget():
                self.ledger.update("verdicts", vid, unverified="over the operator's budget")
                continue
            try:
                row = self.ledger.q("SELECT * FROM verdicts WHERE id=?", (vid,))[0]
                now = time.time()
                aid, _ = asks.open_(self.ledger, "look", asks.key_look(vid), look=vid)
                asks.set_due(self.ledger, aid, now + self.answer_s(row))
                if self.session_takes("second_looks") and self.session.submit(
                        session.camera_line(row), lambda: self.look_wake(row)):
                    asks.set_due(self.ledger, aid, now + self.answer_s(row), woke=now)
                else:
                    asks.set_due(self.ledger, aid, now)     # nobody takes it: the fallback at once
                self.session_answers()
            except Exception as e:
                log.exception("verify %s: %s", vid, e)

    def answer_s(self, row) -> float:
        """How long a second look waits for the session's (or the outside agent's) decision: answer_seconds; for a
        first look of severity 3, urgent_answer_seconds, never longer than answer_seconds."""
        if int(row["severity"] or 0) < 3:
            return self.s.session_answer_s
        return min(self.s.session_answer_s, self.s.session_urgent_answer_s)

    def session_answers(self, now: float | None = None) -> None:
        """The second looks asked (rows of asks with a time): those answered are announced, once; those past their
        time without an answer go to the fallback."""
        now = time.time() if now is None else now
        for r in self.ledger.q("SELECT * FROM asks WHERE kind IN ('look','end') AND due IS NOT NULL AND told IS NULL "
                               "ORDER BY id"):
            end = r["kind"] == "end"
            try:
                if r["done"] is None and now >= r["due"]:
                    (self.fallback_end if end else self.fallback_look)(r, now)
                    r = asks.get(self.ledger, r["id"])
                if r["done"] is not None:
                    (self.told_end if end else self.told_look)(r, now)
            except Exception as e:
                log.exception("%s: %s", asks.name_of(r), e)
                again = asks.get(self.ledger, r["id"])
                if again is not None and again["done"] is None:     # not answered: asked again in a minute (an
                    asks.set_due(self.ledger, r["id"], now + asks.RETRY_S)   # hour old: the first look stands)
                else:
                    self.ledger.update("asks", r["id"], told=now)  # said once; not tried every second

    def fallback_look(self, r, now: float) -> None:
        """A look left past its time (or nobody took it): held by the fallback first, then the operator's model, or the
        first look stands. Not held (the operator holds it, or an answer is under way): left to that holder."""
        token = asks.claim(self.ledger, r["id"], "fallback", now=now)
        if token is None:
            return
        row = self.ledger.q("SELECT * FROM verdicts WHERE id=?", (r["look"],))[0]
        waited = now - r["woke"] if r["woke"] else 0
        if now - r["created"] > asks.STALE_S:            # Diane was down: an hour-old look is not announced now
            self.first_look_stands(row, "no second look: Diane was not running at its time")
            asks.finish(self.ledger, r["id"], token, "nobody", {"what": "too old when Diane came back"})
            return
        if getattr(self, "operator", None) is None:
            why = (f"the operator agent did not decide in {waited:.0f} s and no operator model is set" if r["woke"]
                   else "no operator agent answers and no operator model is set")
            self.first_look_stands(row, why)
            asks.finish(self.ledger, r["id"], token, "the first look",
                        {"what": f"the first look stands, s{row['severity']}, «{row['label'] or ''}»"})
            return
        try:
            iid = self.operator.verify(row, self.info(row["camera"]), ask=(r["id"], token, "the operator's model"))
        except BaseException:
            asks.release(self.ledger, r["id"], token)
            raise
        if iid is None:
            log.info("look %s was answered by another while the operator's model looked", r["look"])

    def told_look(self, r, now: float) -> None:
        """An answered look, announced once (the row marked told first: a restart never announces it again)."""
        with self.ledger.lock:
            if self.ledger.db.execute("UPDATE asks SET told=? WHERE id=? AND told IS NULL", (now, r["id"])).rowcount != 1:
                return
        if now - r["done"] > asks.STALE_S:              # answered while the watcher was down, long ago
            log.info("look %s was answered at %s while Diane was not running: not announced now", r["look"],
                     time.strftime("%H:%M", time.localtime(r["done"])))
            return
        row = self.ledger.q("SELECT * FROM verdicts WHERE id=?", (r["look"],))[0]
        iid = json.loads(r["outcome"] or "{}").get("incident")
        by_operator = asks.role(r["holder"]) in ("operator", "take")
        waited = (r["done"] - r["woke"]) if r["woke"] else 0
        if by_operator:
            log.info("the operator decided look %s in %.0f s", r["look"], waited)
        elif r["woke"]:
            log.warning("the operator left look %s for %.0f s: %s", r["look"], waited, r["answered_by"])
        if iid:
            self.after_second_look(row, iid)
        if r["woke"] and not by_operator and r["answered_by"] != "nobody":
            self.tell_session_of(row, iid, waited)

    # -- an episode's end that would go to people: the operator's word first ([notify] through_operator)
    def ask_end(self, ep: dict, item: notify.Item, label: str, rep: str, kept: dict, sheet: str | None) -> bool:
        """Asks the operator's agent whether and how this end goes to people now, when the site says so and somebody
        is there; True: asked (its answer, or the time without one, sends it: told_end)."""
        if not (self.notifier.through_operator and self.session is not None and self.session.alive()
                and self.session_takes("second_looks") and self.notifier.at_once(item)):
            return False
        now = time.time()
        within = self.answer_s({"severity": 3 if item.urgent else 0})
        aid, _ = asks.open_(self.ledger, "end", asks.key_end(ep["id"]),
                            question=json.dumps({"item": notify.asdict(item)}, ensure_ascii=False))
        asks.set_due(self.ledger, aid, now + within)
        t0, t1 = (time.strftime("%H:%M", time.localtime(x)) for x in (ep["t_start"], ep["t_last"]))
        prev = self.session.previous(ep["id"]) if getattr(self.session, "wants_episodes", False) else None
        line = (f"[Diane] the end of episode {ep['id']} ({ep['camera']} {t0}-{t1}, s{item.severity}"
                f"{', urgent' if item.urgent else ''}) would go to people now: «{session.one_line(item.text or label, 600)}». "
                f"Yours first, within {within:.0f} s: diane end {ep['id']} --send [--say \"...\"] or --drop --why \"...\"; "
                f"else it goes as written.")
        taken = self.session.submit(line, lambda: wake.end_item(
            ep, self.info(ep["camera"]), label, rep, item, kept, sheet, self.suppressed(ep["camera"]), aid, within,
            prev and prev["id"]))
        asks.set_due(self.ledger, aid, now + within if taken else now, woke=now if taken else None)
        log.info("the end of episode %s: %s", ep["id"], "asked of the operator" if taken else "nobody takes it")
        return True

    def fallback_end(self, r, now: float) -> None:
        """Nobody said whether this end goes: it goes as written; long past (Diane was down), with the next digest."""
        token = asks.claim(self.ledger, r["id"], "fallback", now=now)
        if token is not None:
            old = now - r["created"] > asks.STALE_S
            asks.finish(self.ledger, r["id"], token, "nobody" if old else "Diane",
                        {"what": "too old when Diane came back: kept for the digest" if old else "it went as written",
                         "send": not old, "hold": old})

    def told_end(self, r, now: float) -> None:
        """An answered end, sent once (the row marked told first), in the operator's words when it gave some."""
        with self.ledger.lock:
            if self.ledger.db.execute("UPDATE asks SET told=? WHERE id=? AND told IS NULL", (now, r["id"])).rowcount != 1:
                return
        eid, out = asks.episode_of(r), json.loads(r["outcome"] or "{}")
        item = notify._item(json.loads(r["question"])["item"])
        if out.get("text"):
            item = notify.replace(item, text=out["text"], said=True, texts=None)
        if out.get("hold"):
            log.info("the end of episode %s: %s", eid, self.notifier.hold(item))
        elif not out.get("send"):
            log.info("the end of episode %s is not sent, by the operator's word: %s", eid, out.get("why"))
        else:
            sent = self.notifier.send(self.localize(item))
            self.remember_told(item, sent)
            log.info("the end of episode %s, by %s: %s", eid, r["answered_by"], sent)
            if r["woke"] and asks.role(r["holder"]) == "fallback" and self.session is not None:
                self.session.submit(f"[Diane] the end of episode {eid} went to people as written, {r['done'] - r['woke']:.0f} s "
                                    f"after you were asked: «{session.one_line(item.text or item.title, 600)}». If you see it "
                                    f"otherwise, say so to them.")

    def tell_session_of(self, row, iid: int | None, waited: float) -> None:
        """A second look decided the one-shot way in the session's place (iid; None: no operator model, the first
        look stands): the session hears what was decided in its name, so that it can say otherwise (to the owner,
        in a correction) and keeps the episode's thread."""
        if self.session is None:
            return
        t = time.strftime("%H:%M:%S", time.localtime(row["t_from"]))
        prev = self.session.previous(row["episode_id"]) if getattr(self.session, "wants_episodes", False) else None
        if iid is None:
            self.session.submit(
                f"[Diane] look {row['id']} ({row['camera']} {t}) had no decision after {waited:.0f} s and there is no "
                f"operator model: the first look stands, s{row['severity']}, "
                f"«{session.one_line(row['label'] or '', 120)}». If you see it otherwise, say so to the owner and "
                f"note it (case {row['id']}).",
                lambda: wake.decided_item(row, None, waited, "no operator model is set: the first look stands",
                                          prev and prev["id"]))
            return
        inc = self.ledger.q("SELECT confirmed, severity, label, notify_now FROM incidents WHERE id=?", (iid,))
        if not inc:
            return
        i = inc[0]
        self.session.submit(
            f"[Diane] look {row['id']} ({row['camera']} {t}) went the one-shot way after {waited:.0f} s "
            f"without your decision: {'confirmed' if i['confirmed'] else 'rejected'}, s{i['severity']}, "
            f"«{session.one_line(i['label'] or '', 120)}»{', told at once' if i['notify_now'] else ''}. "
            f"If you see it otherwise, say so to the owner and note it (case {row['id']}).",
            lambda: wake.decided_item(row, i, waited, "the operator's model decided in its place",
                                      prev and prev["id"]))

    # -- the outside agent's wakes (src/diane/wake.py)
    def why_of(self, why: str, v, new_ep: bool, rose: bool, pc: dict, t: float) -> dict:
        """Why a first look goes to the agent: the rule of wants_verify, and what else held."""
        rule = {"severity 3": "severity", "sure enough": "confident", "local evidence": "local_evidence"}.get(why, why)
        if v.escalate and v.severity < self.s.verify_min_severity:
            rule = "escalate"
        also = ["first_after_quiet" if new_ep else "rose" if rose else None,
                "night" if self.notifier.quiet_at(t) else None, "watch_region" if pc.get("watch") else None,
                "escalate" if v.escalate else None]
        return wake.why(rule, [a for a in also if a], severity=v.severity, confidence=v.confidence,
                        threshold=self.s.verify_min_confidence, quiet=self.s.quiet_hours)

    def suppressed(self, cam: str) -> dict:
        """What pacing held back at a camera since its last wake (else since Diane started): events only counted
        inside an episode, and events over the camera's rate (max_per_10min)."""
        since = self.session.since(cam) if hasattr(self.session, "since") else None
        since = since or self.started
        r = self.ledger.q("SELECT SUM(status='episode'), SUM(status='dropped' AND reason LIKE 'more than % looked at "
                          "in ten minutes') FROM events WHERE camera=? AND received>?", (cam, since))[0]
        counted, over = int(r[0] or 0), int(r[1] or 0)
        return {"count": counted + over, "since": wake.moment(since), "counted_in_episode": counted,
                "over_rate": over}

    def look_wake(self, row) -> dict:
        """The wake of a second look (what the outside agent gets in place of session.camera_line)."""
        det = self.ledger.q("SELECT full, best, clip FROM detections WHERE verdict_id=?", (row["id"],))
        why = self.wake_why.pop(int(row["id"]), None) or wake.why("rules")
        answer_s = self.answer_s(row)
        if_not = ("the operator's model takes the second look" if self.operator is not None else
                  "no operator model is set: the first look stands and is recorded as unverified")
        prev = self.session.previous(row["episode_id"])
        return wake.look_item(row, dict(det[0]) if det else None, self.info(row["camera"]), why,
                              self.suppressed(row["camera"]), answer_s, if_not, prev and prev["id"])

    def wake_episode(self, ep: dict, label: str, rep: str, msg: str, sev: int, urgent: bool, kept: dict,
                     sheet: str | None) -> None:
        """An episode that is over, told to the outside agent: the first word on it when it weighs enough, a later
        one only when something changed since the last."""
        w = self.session
        if w is None:
            return
        what = self.what_of(ep["id"])
        att = None                    # the operator asked to hear when such an episode is over (diane hear --end)
        if self.attention.any():
            att = next((a for a in (self.attention.decide(ep["camera"], k, "end", False) for k in what or ["other"])
                        if a["tell"]), None)
        if not getattr(w, "wants_episodes", False):
            if att is not None:       # the hosted session reads a line
                t0, t1 = (time.strftime("%H:%M", time.localtime(x)) for x in (ep["t_start"], ep["t_last"]))
                w.submit(f"[Episode {ep['id']} {ep['camera']} {t0}-{t1}] over: {label}, s{sev}."
                         + self.att_words(att) + " Nothing is asked.")
            return
        if att is None and not self.session_takes("episodes"):
            return
        prev = w.previous(ep["id"])
        lasted = ep["t_last"] - ep["t_start"]
        also = ["urgent" if urgent else None, "dwell" if lasted >= 60 else None,
                "night" if self.notifier.quiet_at(ep["t_start"]) else None]
        facts = dict(severity=sev, least=self.s.session_wake_min_severity, minutes=lasted / 60,
                     quiet=self.s.quiet_hours)
        if prev is None or att is not None:
            if att is None and sev < self.s.session_wake_min_severity and not urgent:
                return
            kind, why = "episode", wake.why("episode_end", [a for a in also if a], **facts)
        else:
            change = w.changed(ep["id"], sev, what, urgent)
            if not change:
                log.info("episode %s: nothing changed since the agent's last word on it", ep["id"])
                return
            kind, why = "episode_update", wake.why("changed", ["episode_end", *[a for a in also if a]],
                                                   change=change, **facts)
        if not sheet and not kept.get("sheet"):
            out = pictures_dir(ep["camera"], ep["t_start"]) / f"ep{ep['id']}-sheet.jpg"
            try:
                sara.episode_sheet(ep["camera"], ep["t_start"] - 2, ep["t_last"] + 2, out)
                sheet = str(out)
            except sara.SaraError as e:
                log.info("episode %s: no sheet for the agent (%s)", ep["id"], e.code)
        t0, t1 = (time.strftime("%H:%M", time.localtime(x)) for x in (ep["t_start"], ep["t_last"]))
        line = f"[Episode {ep['id']} {ep['camera']} {t0}-{t1}] {label}, s{sev}{', urgent' if urgent else ''}" \
            + (self.att_words(att) if att else "")
        self.session.submit(line, lambda: wake.asked(wake.episode_item(
            kind, ep, self.info(ep["camera"]), label, rep, msg, sev, urgent, what, kept, sheet, why,
            self.suppressed(ep["camera"]), prev and prev["id"]), att))

    def first_look_stands(self, row, why: str) -> None:
        """No second look can be had (no agent answered, no operator model): the first look's judgement under the
        rules stands, recorded as unverified; the episode is told from it when it is over."""
        self.ledger.update("verdicts", row["id"], unverified=why)
        log.info("look %s: %s: the first look stands (s%s)", row["id"], why, row["severity"])

    def after_second_look(self, row, iid: int) -> None:
        inc = self.ledger.q("SELECT * FROM incidents WHERE id=?", (iid,))[0]
        log.info("verified %s: %s s%d confirmed=%s notify=%s", row["camera"], inc["label"], inc["severity"],
                 bool(inc["confirmed"]), bool(inc["notify_now"]))
        if getattr(getattr(self, "session", None), "wants_episodes", False):
            self.session.decided(row["episode_id"], int(inc["severity"]) if inc["confirmed"] else 0)
        report.incident(self.ledger, inc)
        self.mend_episode(row["episode_id"])
        if inc["confirmed"] and inc["severity"] >= 1:
            self.announce(row, inc)
        if inc["confirmed"] and inc["severity"] >= 1:
            sara.note(row["camera"], "diane", "diane-second-look", row["t_from"], row["t_to"], inc["label"],
                      {"severity": inc["severity"], "incident": iid, "notify_now": bool(inc["notify_now"])},
                      region=row["region"] or None)

    def localize(self, item: notify.Item) -> notify.Item:
        """The item with its title and text in the languages of the channels that are not the site's, when a channel
        will take it: what people read is Diane's own voice, so the operator's model translates it (a few messages a
        day); the observer's when the operator cannot. Never sent in the site's language instead: a channel without
        its translation gets the site's text only when neither model could."""
        langs = self.notifier.languages() - {self.s.language}
        if not langs or self.dry or not self.notifier.wants(item):
            return item
        texts = {}
        for lang in sorted(langs):
            t = self.say_in([item.title, item.text or ""], lang)
            if t:
                texts[lang] = {"title": t[0], "text": t[1]}
        return notify.replace(item, texts=texts or None)

    def morning_words(self, items: list[notify.Item], language: str, now: float):
        """The digest as Diane says it, by the operator's model, with the items whose pictures go under it, as she
        chose them: (words, items); None (the plain list) without the operator or over its budget."""
        if not self.operator or self.operator_over_budget():
            return None
        order = sorted(items, key=lambda i: i.t_start)
        a, b = self.night(now)
        lines = [f"The night, {time.strftime('%H:%M', time.localtime(a))} to {time.strftime('%H:%M', time.localtime(b))}, "
                 f"in numbers: {self.numbers_line(self.numbers(a, b))}.", "The list:"]
        for n, it in enumerate(order, 1):
            about = (self.info(it.camera).get("description") or self.info(it.camera).get("name") or "")[:120]
            told = " ".join(x for x in (it.title, it.text) if x)
            lines.append(f"{n}. {time.strftime('%H:%M', time.localtime(it.t_start))} {it.camera} ({about}): {told}")
        if not order:
            lines.append("(empty: nothing of the night waits to be told)")
        note = self.operator.morning(lines, translate.name(language),
                                     self.notifier.own_words(order[0].t_start if order else a))
        if not note.text:
            return None
        picks = [order[k - 1] for k in dict.fromkeys(note.pictures) if 1 <= k <= len(order)]
        return note.text, picks

    def night(self, now: float) -> tuple[float, float]:
        """The quiet hours that ended last or end next (none set: the last twelve hours), up to now."""
        if not self.notifier.quiet:
            return now - 12 * 3600, now
        first, last = self.notifier.quiet
        end = min(now, self.notifier.digest_time(now))
        lt = time.localtime(end)
        b = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, last // 60, last % 60, 0, 0, 0, -1))
        return b - 60 * ((last - first) % 1440), min(b, now)

    def numbers(self, a: float, b: float) -> dict:
        """The real episodes that began from a to b, counted: all, by severity, and by what their looks saw, each
        with when the first began and the last ended."""
        eps = self.ledger.q("SELECT id, t_start, t_last, severity FROM episodes WHERE family='real' AND status='closed' "
                            "AND t_start>=? AND t_start<? ORDER BY t_start", (a, b))
        kinds: dict[str, dict] = {}
        for e in eps:
            for k in self.what_of(e["id"]):
                n = kinds.setdefault(k, {"episodes": 0, "first": e["t_start"], "last": e["t_last"]})
                n["episodes"] += 1
                n["last"] = max(n["last"], e["t_last"])
        sev = Counter(int(e["severity"] or 0) for e in eps)
        return {"real": len(eps), "by_severity": {str(k): sev[k] for k in sorted(sev)},
                "by_what": {k: {**v, "first": wake.moment(v["first"]), "last": wake.moment(v["last"])}
                            for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]["episodes"])}}

    @staticmethod
    def numbers_line(n: dict) -> str:
        if not n["real"]:
            return "nothing real happened"
        return (f"{n['real']} real happenings, the heaviest of severity {max(map(int, n['by_severity']))} (1 is routine)"
                + "".join(f"; {k} in {v['episodes']}, from {v['first']['time'][11:16]} to {v['last']['time'][11:16]}"
                          for k, v in n["by_what"].items()))

    def morning_to_agent(self, now: float | None = None) -> bool:
        """Some minutes before the morning summary the operator's agent gets its material, once a day, and writes it
        (`diane morning --say`); nobody there, or no word by then: the automatic one goes (Notifier.tick)."""
        now = time.time() if now is None else now
        names = self.notifier.morning_due(now)
        if not names or self.session is None or not self.session.alive():
            return False
        aid, new = asks.open_(self.ledger, "word", f"morning:{time.strftime('%Y-%m-%d', time.localtime(now))}")
        if not new:
            return False
        at = self.notifier.digest_time(now)
        since, night = at - 86400, self.night(now)
        held = {(it.ref or {}).get("episode") for its in self.notifier.held().values() for it in its}
        eps = []
        for r in self.ledger.q("SELECT * FROM episodes WHERE family='real' AND status='closed' AND t_start>=? AND "
                               "t_start<? AND (severity>=2 OR t_start>=?) ORDER BY severity DESC, t_start DESC LIMIT ?",
                               (since, now, night[0], MORNING_LISTED)):
            e = dict(r)
            looked = self.ledger.q("SELECT a.holder FROM asks a JOIN verdicts v ON v.id=a.look WHERE a.kind='look' AND "
                                   "a.done IS NOT NULL AND v.episode_id=?", (e["id"],))
            by = ("you" if any(asks.role(x["holder"]) in ("operator", "take") for x in looked) else
                  "the operator's model" if looked or e["told_by"] != "plain" else "the observer alone")
            told = [t for _, t in self.notifier.told_in(e["id"])]
            eps.append({**e, "kept": json.loads(e["media"] or "{}"), "by": by, "held": e["id"] in held,
                        "told": wake.moment(min(told)) if told else None})
        eps.sort(key=lambda e: e["t_start"])
        n = self.numbers(since, now)
        hm = time.strftime("%H:%M", time.localtime(at))
        line = (f"[Diane] the morning summary goes at {hm} and is yours to write: diane morning --say \"...\". The night "
                f"in numbers: {self.numbers_line(self.numbers(*night))}. Held for it: {len(held)}; of severity 2 or more since "
                f"{time.strftime('%H:%M', time.localtime(since))} yesterday: {sum(int(e['severity']) >= 2 for e in eps)}. "
                f"Without your words the automatic one goes at {hm}.")
        return self.session.submit(line, lambda: wake.morning_item(
            names, at, since, night, eps, {"since": n, "night": self.numbers(*night)}, self.notifier.own_words(since), aid,
            self.info))

    def fallen(self, item: notify.Item) -> bool:
        """An item held for the morning whose episode turned out a false cause since (a look labelled wrong)."""
        eid = (item.ref or {}).get("episode")
        r = self.ledger.q("SELECT family FROM episodes WHERE id=?", (eid,)) if eid else []
        return bool(r) and r[0]["family"] == "false"

    def what_of(self, episode_id) -> list[str]:
        """What an episode's real first looks saw (person, vehicle, animal...)."""
        if not episode_id:
            return []
        return [r[0] for r in self.ledger.q("SELECT DISTINCT what FROM verdicts WHERE episode_id=? AND real=1 AND "
                                            "what IS NOT NULL", (episode_id,))]

    def judged_last(self, episode_id, kind: str) -> float | None:
        """Until when the episode's real looks had one of that kind, by the observer's word (the end of what the
        last such look was given); None: none had."""
        return self.ledger.q("SELECT MAX(t_to) FROM verdicts WHERE episode_id=? AND real=1 AND what=?",
                             (episode_id, kind))[0][0]

    def announce(self, row, inc) -> None:
        """A second look confirmed something real: its picture and clip go now to the channels that take its
        severity (urgent: at any hour), once per episode; the episode's end follows only when it adds something (a
        correction, what came of it)."""
        eid = int(row["episode_id"]) if row["episode_id"] else None
        if eid is not None and eid in self.announced:
            return
        said = (inc["message"] or "").strip()
        item = notify.Item(kind="incident", camera=row["camera"], title=inc["label"], said=bool(said),
                           text=said or _message(None, inc["report"], inc["severity"], bool(inc["notify_now"])),
                           severity=inc["severity"], t_start=row["t_from"], t_end=row["t_to"],
                           urgent=bool(inc["notify_now"]), what=self.what_of(eid) or [row["what"]],
                           ref={"episode": eid, "look": row["id"], "camera": row["camera"]})
        if not self.notifier.wants(item):
            return
        det = self.ledger.q("SELECT best, clip FROM detections WHERE verdict_id=?", (row["id"],))
        best = json.loads(det[0]["best"]).get("path") if det and det[0]["best"] else None
        item.picture = best if best and Path(best).exists() else json.loads(inc["pictures"] or "{}").get("best")
        item.video = det[0]["clip"] if det and det[0]["clip"] and Path(det[0]["clip"]).exists() else None
        if _told_lately(self.told[row["camera"]], item, time.time()):
            log.info("announce %s %s: told from there lately, not again", row["camera"], inc["label"])
            if eid is not None:     # its end is not a new message either, unless it corrects or adds
                self.announced[eid] = {"severity": int(inc["severity"]), "message": item.text, "urgent": False,
                                       "t": time.time()}
            return
        out = self.notifier.send(self.localize(item))
        self.remember_told(item, out)
        if eid is not None and any(v in ("sent", "held") for v in out.values()):
            self.announced[eid] = {"severity": int(inc["severity"]), "message": item.text, "urgent": item.urgent,
                                   "t": time.time(), "held": "sent" not in out.values()}
        log.info("announced %s %s: %s", row["camera"], inc["label"], out or "no channel")

    def mend_episode(self, eid) -> None:
        """The second look stands over the first look it checked: in the open episode, or in one already told
        plainly (a verify can come back after its episode closed)."""
        if not eid:
            return
        eid = int(eid)
        if self.episodes.second_look(eid) is not None:
            return
        rows = self.ledger.q("SELECT status, told_by, looks, first_verdict, family FROM episodes WHERE id=?", (eid,))
        if not rows or rows[0]["status"] != "closed" or rows[0]["told_by"] != "plain" or rows[0]["family"] != "real":
            return
        sev = self.ledger.episode_severity(eid)
        values = {"verified": 1, **({"severity": sev} if sev is not None else {})}
        inc = self.ledger.second_look(rows[0]["first_verdict"]) if rows[0]["looks"] == 1 else None
        if inc is not None:
            values.update(label=inc["label"], report=inc["report"])
        self.ledger.update("episodes", eid, **values)
        log.info("episode %s mended after its second look: s%s", eid, sev)

    # -- the operator's regular review
    def reviews(self) -> None:
        while not self.stop.wait(60):
            if not self.operator or self.operator_over_budget():
                continue
            for cam in self.review_due():
                try:
                    self.review(cam)
                except Exception as e:
                    log.exception("review %s: %s", cam, e)

    def review_due(self) -> list[str]:
        due = []
        for (cam,) in self.ledger.q("SELECT DISTINCT camera FROM verdicts"):
            if not self.watched(cam):
                continue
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
        out = self.operator.review(cam, self.info(cam), motion)
        new = {k: out[k] for k in ("min_seconds", "sizes_only", "sound", "max_per_10min", "instructions", "severity")}
        new["ignore"] = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["ignore"]]
        new["watch"] = [f"{r['x']:.4g},{r['y']:.4g},{r['w']:.4g},{r['h']:.4g}" for r in out["watch"]]
        for k in ("vision_gate", "vision_min_conf", "vocab", "episode_gap_s", "episode_sample_s"):
            if k in out:
                new[k] = out[k]
        if "episode_gap_s" in new:
            new["episode_gap_s"] = int(min(1800, max(60, new["episode_gap_s"])))
        if "episode_sample_s" in new:
            new["episode_sample_s"] = int(min(600, max(15, new["episode_sample_s"])))
        with self.policy_lock:
            before, after = self.policy.set_camera(cam, new)
            self.policy.save()
        if before != after:
            self.ledger.insert("changes", camera=cam, created=time.time(), what="policy", by="operator",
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
        elif cam in config.never():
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
        self.ledger.insert("changes", camera=cam, created=time.time(), what="sara", by="operator", before=before,
                           after=after, reason=out["reason"], applied=applied, error=error)
        log.info("sara change %s: %s %s", cam, "applied" if applied else "not applied", error or after)

    # -- run
    # -- episodes
    def save_quota(self) -> None:
        """What the Claude subscription said last, for `diane status` (another process)."""
        if llm.QUOTA["info"]:
            tmp = config.DATA / "quota.tmp"
            tmp.write_text(json.dumps({**llm.QUOTA, "used": llm.quota_used()}), encoding="utf-8")
            tmp.replace(config.DATA / "quota.json")

    def close_over(self) -> None:
        """The episodes that are over, each told; after a standstill all of them in one message, when the looks at
        what was missed are done (src/diane/standstill.py)."""
        stood = self.stood if self.stood is not None and self.stood.on else None
        if stood is not None and not stood.settled():
            return
        gaps = {cam: self.policy.camera(cam).get("episode_gap_s", 300) for cam, _ in list(self.episodes.open)}
        with self.running_lock:
            on = [(cam, run["from"]) for cam, run in self.running.items()]
        for cam, t in on:
            self.episodes.goes_on(cam, t, time.time())
        over = self.episodes.due(gaps=gaps)
        if stood is not None:
            stood.tell(over)
            return
        for ep in over:
            try:
                self.tell(ep)
            except Exception as e:
                log.exception("episode %s: %s", ep["id"], e)
            if self.stood is not None:
                self.stood.alive()                        # (each may wait for the operator's model)

    def looks_behind(self, now: float | None = None) -> None:
        """Tells the operator's agent when events wait BEHIND_S or longer for their look, and when they no longer do.
        Diane's silence means that nothing happened, and it did not on a morning when another program of the owner's
        took the first site's GPUs: the looks came 20 s late, then 60, then not at all for all cameras but one, and
        nobody knew for an hour. Told at the second time in a row (the machine may just have slept). An event that its
        early look has seen does not count: the look at the whole of a long one may take minutes on a busy computer
        while every new event is looked at in time (that same morning: one waited 243 s, the others 12 to 31)."""
        now = time.time() if now is None else now
        n, oldest = self.ledger.q(
            "SELECT COUNT(*), MIN(received) FROM events e WHERE id > (SELECT MAX(id) FROM events) - ? AND "
            "(status='queued' OR (status='merged' AND (SELECT status FROM events WHERE id=e.group_id)='queued')) AND "
            "COALESCE(raw, '') NOT LIKE '%\"after_early\"%'", (BEHIND_ROWS,))[0]
        waits = now - oldest if n and oldest else 0.0
        hm = lambda t: time.strftime("%H:%M", time.localtime(t))
        if waits >= BEHIND_S:
            if self.behind is None:
                self.behind = {"since": oldest, "told": False}
            elif not self.behind["told"]:
                self.behind["told"] = True
                busy = f" (load {os.getloadavg()[0]:.0f} on {os.cpu_count()} processors)" if hasattr(os, "getloadavg") else ""
                log.warning("the looks are behind: %d events wait, the oldest for %.0f s%s", n, waits, busy)
                if self.session is not None:
                    self.session.submit(
                        f"[Diane] the looks are behind: {n} events wait for theirs, the oldest since {hm(oldest)} "
                        f"({waits / 60:.0f} min). Most often another program keeps this computer or its GPU busy{busy}. "
                        f"Until I say that they are in time again, silence from the cameras means nothing, and what "
                        f"comes is late: `{wake.sara()} look CAMERA` shows one now. Nothing is asked.")
        elif self.behind is not None and waits < BEHIND_S / 3:
            since, told, self.behind = self.behind["since"], self.behind["told"], None
            if told:
                log.info("the looks are in time again, after %.0f min", (now - since) / 60)
                if self.session is not None:
                    self.session.submit(f"[Diane] the looks are in time again: they were behind from {hm(since)} to "
                                        f"{hm(now)}. Nothing is asked.")

    def behind_watch(self) -> None:
        """A thread of its own: the closer's waits for the operator's model at each episode's end, and "in time again"
        came minutes late there."""
        while not self.stop.wait(20):
            try:
                self.looks_behind()
            except Exception as e:
                log.exception("looks behind: %s", e)

    def closer(self) -> None:
        while not self.stop.wait(20):
            self.close_over()
            self.storms()
            try:
                self.attention_over()
                if self.session is not None:
                    self.session.maybe_compact()                # every turn re-reads the whole context
                self.morning_to_agent()
                self.notifier.tick()                         # the morning digest of what was held overnight
                self.save_quota()
                if self.stood is not None and not self.stood.on:       # (a stop before it was told: told next time)
                    self.stood.alive()
                today = time.strftime("%Y-%m-%d")
                if today != self.pruned_day:
                    self.pruned_day = today
                    media.prune(ledger=self.ledger)
                if time.time() - self.forgot > 3600:
                    self.forgot = time.time()
                    sitetools.forget(self.ledger)
            except Exception as e:
                log.exception("closer: %s", e)

    # -- the site's feeds: other eyes than the cameras (src/diane/sitetools.py)
    def feed_threads(self) -> list:
        try:
            feeds = sitetools.feeds()
        except ValueError as e:
            log.warning("the site's feeds: %s", e)
            return []
        return [threading.Thread(target=sitetools.follow_feed, name=f"feed-{n}", daemon=True,
                                 args=(n, spec, self.stop, lambda ev, n=n: self.site_event(n, ev),
                                       lambda n=n: self.feed_last(n)))
                for n, spec in feeds.items()]

    def feed_last(self, feed: str) -> tuple[float | None, str | None]:
        """(moment, id) of the newest event held from this feed: where its program goes on after a break."""
        r = self.ledger.q("SELECT t, ext_id FROM site_events WHERE feed=? ORDER BY id DESC LIMIT 1", (feed,))
        return (r[0]["t"], r[0]["ext_id"]) if r else (None, None)

    def site_event(self, feed: str, ev: dict, now: float | None = None) -> dict | None:
        """An event of a feed: kept, and told to the operator's agent at once unless a rule of its own holds it back
        or it is old news (FEED_OLD_S: a feed that says again what it missed telling). The item, or None."""
        now = time.time() if now is None else now
        if ev["id"] is not None and self.ledger.q("SELECT 1 FROM site_events WHERE feed=? AND ext_id=? LIMIT 1",
                                                  (feed, ev["id"])):
            return None
        rid = self.ledger.insert("site_events", feed=feed, ext_id=ev["id"], t=ev["t"], camera=ev["camera"],
                                 what=ev["what"], moment=ev["moment"], text=ev["text"],
                                 data=json.dumps(ev["data"], ensure_ascii=False), told=0, created=now)
        age = max(0.0, now - ev["t"])
        log.info("site event %s: %s %s (%s), %.0f s old", feed, ev["camera"], ev["what"], ev["moment"], age)
        if age > FEED_OLD_S:
            return None
        with self.first_lock:
            att = self.attention.decide(ev["camera"], ev["what"], ev["moment"], True, now)
        if not att["tell"]:
            return None
        try:
            info = self.info(ev["camera"])
        except Exception:
            info = {}
        item = self.first_to_agent(f"site event ({feed}): {ev['camera']}: {ev['text']} ({age:.0f} s ago)."
                                   + self.att_words(att) + " Nothing is asked.",
                                   wake.site_event_item(feed, ev, info, att, now))
        if item is not None:
            self.ledger.update("site_events", rid, told=1)
        return item

    def attention_over(self, now: float | None = None) -> None:
        """The operator's rules whose time is over: one line for a quiet or a pace that held something back, one
        for an expectation that did not happen."""
        now = time.time() if now is None else now
        hm = lambda t: time.strftime("%H:%M", time.localtime(t))      # noqa: E731
        for it in self.attention.due(now):
            r = it["rule"]
            what, cams = ", ".join(r["what"]) or "anything real", ", ".join(r["cameras"])
            why = f" ({r['why']})" if r["why"] else ""
            if it["outcome"] == "missed":
                line = (f"expected and it did not happen: no {what} at {cams} "
                        f"({'its end' if r['moments'] == ['end'] else 'appearing'}) between {hm(r['t_from'])} and "
                        f"{hm(r['t_until'])}{why}.")
            else:
                line = (f"your {'quiet' if r['mode'] == 'quiet' else 'pace'} at {cams} ({what}) is over: {r['held']} "
                        f"held back since {hm(r['t_from'])}" + (f", the last at {hm(r['last'])}" if r["last"] else "")
                        + f"{why}.")
            self.first_to_agent(line + " Nothing is asked.", wake.attention_item(r, it["outcome"], now))

    def talk_since(self, eid) -> list[str]:
        """What was said in the chats that were told of this episode, from then on: the people's messages there,
        each with the answer it got. The episode's end is written knowing it: the owner had answered an announced
        open door with "I shut it", and ten minutes later the end told him that somebody passing by seemed to have
        shut it (12-20)."""
        lines = []
        try:
            for chat, t in self.notifier.told_in(eid):
                for r in self.ledger.q("SELECT * FROM asks WHERE kind='message' AND chat=? AND created>=? "
                                       "ORDER BY created", (chat, t)):
                    q = json.loads(r["question"] or "{}")
                    words = (q.get("text") or q.get("heard") or "").strip()
                    if not words:
                        continue
                    who = "the owner" if q.get("owner") else q.get("who") or "someone"
                    answer = asks.said(r) if r["done"] else ""
                    lines.append((r["created"], f"{time.strftime('%H:%M', time.localtime(r['created']))} {who}: "
                                                f"\"{words[:TALK_CHARS]}\"" + (f"; your answer: {answer[:TALK_CHARS]}"
                                                                              if answer else "")))
        except Exception as e:
            log.warning("episode %s: the talk since it was told: %s", eid, e)
        return [ln for _, ln in sorted(lines)[-TALK_LINES:]]

    def tell(self, ep: dict, late: bool = False) -> dict | None:
        """An episode that is over: closed, into the report, to the operator's agent and to people. late: one of the
        time Diane stood still; nobody hears of it here, and a real one is given back (standstill.tell)."""
        cam = ep["camera"]
        word = self.ledger.refuted(ep["id"]) if ep["family"] == "real" else None
        if word is not None:                # its looks were labelled wrong meanwhile (diane label): a false cause
            ep.update(family="false", labels=Counter({word["text"] or word["what"] or "?": 1}))
            self.ledger.update("episodes", ep["id"], family="false")
        # the second looks stand over the first looks they checked; a false one weighs nothing, also when its early
        # look had thought otherwise (Episodes.taken_back)
        sev = self.ledger.episode_severity(ep["id"]) if ep["family"] == "real" else 0
        label, rep, sev, urgent, sheet, cost, by, hint = (plain_label(ep), "", ep["severity"] if sev is None else sev,
                                                          False, None, 0.0, "plain", None)
        msg = None                                          # None: made from the report below
        adds = None                                         # the operator's word on an end after an announcement
        told = self.announced.pop(ep["id"], None)
        known = False                                       # the operator told the people all of it itself
        lasted = ep["t_last"] - ep["t_start"]
        if ep["family"] == "real" and (ep["looks"] >= 2 or lasted >= 60) and self.operator and not self.operator_over_budget():
            if told is not None:
                told = {**told, "waits": bool(told.get("held")) and self.notifier.holds(ep["id"]),
                        "talk": self.talk_since(ep["id"])}
            try:
                if self.outage.on and self.outage.covers(self.operator.model.provider):
                    raise outage.Away("the operator's model cannot be reached now")
                said = self.notifier.own_words(ep["t_start"])
                out, cost, sheet = self.operator.tell(ep, self.info(cam), told, said)
                label, rep, sev, urgent, by = (out.label, out.report, out.severity, out.notify_now,
                                               self.operator.model.name)
                hint, msg, adds = out.best_look or None, out.message.strip(), out.adds
                known = told is None and bool(said) and not adds and not urgent and sev < 3
                self.doubt(ep, out.against)
            except llm.AskError as e:       # told plainly; before 2026-12-21 it stayed open until the next start
                log.warning("episode %s is told without the operator's model: %s", ep["id"], str(e)[:160])
        elif ep["family"] == "real":
            v = self.ledger.q("SELECT label, reason FROM verdicts WHERE id=?", (ep["first_verdict"],))
            if v and ep["looks"] == 1:
                label, rep = v[0]["label"], v[0]["reason"]
                inc = self.ledger.second_look(ep["first_verdict"])
                if inc is not None:
                    label, rep, msg = inc["label"], inc["report"], inc["message"]
        said = bool(msg and msg.strip())
        msg = _message(msg, rep, sev, urgent)
        self.episodes.close(ep, label, rep, sev, urgent, sheet, cost, by, msg)
        log.info("episode %s %s %s~%s: %s (s%d, %d events, %d looks%s)", ep["id"], cam,
                 time.strftime("%H:%M", time.localtime(ep["t_start"])), time.strftime("%H:%M", time.localtime(ep["t_last"])),
                 label, sev, ep["events"], ep["looks"], f", ${cost:.3f}" if cost else "")
        if ep["family"] != "real":
            return
        kept = {}
        try:
            kept = media.keep(self.ledger, ep, hint, sheet)
            self.ledger.update("episodes", ep["id"], media=json.dumps(kept))
        except Exception as e:
            log.exception("media ep%s: %s", ep["id"], e)
        report.episode(ep, label, rep, sev, urgent, kept)
        item = None if late else self.end_message(ep, label, rep, msg, said, sev, urgent, told, adds, known, kept)
        asked = False
        try:
            asked = item is not None and not self.dry and self.ask_end(ep, item, label, rep, kept, sheet)
            if not late and not asked:
                self.wake_episode(ep, label, rep, msg, sev, urgent, kept, sheet)
        except Exception as e:
            log.exception("wake ep%s: %s", ep["id"], e)
        try:
            report.gallery(self.ledger, time.strftime("%Y-%m-%d", time.localtime(ep["t_start"])))
        except Exception as e:
            log.exception("gallery: %s", e)
        if sev >= 1:
            try:
                sara.note(cam, "diane", "diane-episode", ep["t_start"], ep["t_last"], label,
                          {"episode": ep["id"], "severity": sev, "events": ep["events"], "looks": ep["looks"],
                           "count": ep["max_count"], "report": rep, **{k: v for k, v in kept.items() if k != "look"}})
            except sara.SaraError as e:
                log.warning("episode note %s: %s", cam, e)
        if late:
            return {**ep, "label": label, "report": rep, "severity": sev, "kept": kept}
        if item is None or asked:
            return
        out = self.notifier.send(self.localize(item))
        self.remember_told(item, out)
        if any(v != "skipped" for v in out.values()):
            log.info("episode %s sent: %s", ep["id"], out)

    def end_message(self, ep: dict, label: str, rep: str, msg: str, said: bool, sev: int, urgent: bool,
                    told: dict | None, adds: bool | None, known: bool, kept: dict) -> notify.Item | None:
        """What an episode's end tells people; None: nothing they have not heard."""
        cam = ep["camera"]
        long = ep["t_last"] - ep["t_start"] >= self.s.timelapse_from_s and kept.get("timelapse")
        if known or not _end_goes(told, adds, sev):
            log.info("episode %s: its end adds nothing to what was told", ep["id"])   # one happening, one message
            return None
        item = notify.Item(kind="episode", camera=cam, title=label, text=msg, said=said, severity=sev,
                           t_start=ep["t_start"],
                           t_end=ep["t_last"], urgent=urgent and told is None, what=self.what_of(ep["id"]),
                           ref={"episode": ep["id"], "look": kept.get("look"), "camera": cam},
                           thread=told is not None and not told.get("waits"))
        item.picture, item.video = kept.get("picture"), kept.get("timelapse") if long else kept.get("clip")
        if told is None and _told_lately(self.told[cam], item, time.time()):
            log.info("episode %s: told from %s lately, not again", ep["id"], cam)
            return None
        return item

    def doubt(self, ep: dict, against: str) -> None:
        """The stills across an episode speak against what the operator's agent decided of one of its looks: the
        episode is told by the decision, and the agent hears of it, to look again."""
        against = (against or "").strip()
        mine = self.operator.decided(ep["id"]) if against else {}
        if not mine:
            return
        look, label = list(mine.items())[-1]
        log.info("episode %s: told by the decision of look %s, against the stills", ep["id"], look)
        if self.session is None:
            return
        t0, t1 = (time.strftime("%H:%M", time.localtime(x)) for x in (ep["t_start"], ep["t_last"]))
        self.session.submit(
            f"[Diane] episode {ep['id']} ({ep['camera']} {t0}-{t1}) is told as you decided look {look}, "
            f"«{session.one_line(label or '', 120)}»; the stills across it speak against that: "
            f"«{session.one_line(against, 300)}». If you see it otherwise now (case {look}, episode {ep['id']}), say so "
            f"to the owner and note it; else nothing.",
            lambda: wake.doubt_item(ep, self.info(ep["camera"]), look, label, against))

    def recall_told(self, now: float | None = None) -> None:
        """What went out lately, from the notifier's record of what it sent (a restart forgets nothing): the same
        thing is not told again from a camera, and an open episode that was announced keeps its word. Only what an
        automatic channel took counts: a chat's answers and the messages of a channel that hears nothing by itself
        any more do not."""
        now = time.time() if now is None else now
        auto = {ch.name for ch in self.notifier.channels if ch.auto}
        try:
            lines = self.notifier.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        n = 0
        for ln in lines:
            try:
                rec = json.loads(ln)
                t, ref = float(rec.get("t") or 0), rec.get("ref") or {}
                eid, cam = ref.get("episode"), ref.get("camera")
            except (ValueError, TypeError, AttributeError):
                continue
            if rec.get("channel") not in auto or not eid or not cam or t <= now - REPEAT_S or ref.get("first"):
                continue                              # (a first word and what followed it: no word of that weight)
            n += 1
            ep = self.ledger.q("SELECT status, severity FROM episodes WHERE id=?", (eid,))
            inc = self.ledger.second_look(ref["look"]) if ref.get("look") else None
            sev = int(inc["severity"] if inc is not None and inc["severity"] is not None else
                      (ep[0]["severity"] if ep and ep[0]["severity"] is not None else 0))
            self.told[cam].append((t, _kind(self.what_of(eid)), sev))
            if ep and ep[0]["status"] == "open" and inc is not None:
                self.announced[int(eid)] = {"severity": sev, "message": (inc["message"] or "").strip(),
                                            "urgent": bool(inc["notify_now"]), "t": t}
        if n:
            log.info("told lately (from what was sent): %s", ", ".join(f"{c} {len(v)}" for c, v in self.told.items()))

    def remember_told(self, item: notify.Item, out: dict[str, str]) -> None:
        """What went out at once (not held for the digest), so that the same thing is not told again soon."""
        if any(v == "sent" for v in out.values()):
            now = time.time()
            self.told[item.camera] = [x for x in self.told[item.camera] if x[0] > now - REPEAT_S]
            self.told[item.camera].append((now, _kind(item.what), int(item.severity)))

    def storms(self) -> None:
        """A camera that keeps raising false motion (wind, rain, a light) gets the operator's look now, not at its
        next regular review: once per such episode, and not within an hour of its last review."""
        if not self.operator or self.operator_over_budget():
            return
        for (cam, fam), ep in list(self.episodes.open.items()):
            if fam != "false" or ep["events"] < 30 or ep["id"] in self.storm_reviewed:
                continue
            if time.time() - (self.ledger.last_review(cam) or 0) < 3600:
                continue
            self.storm_reviewed.add(ep["id"])
            log.info("storm review %s: %d false events since %s", cam, ep["events"],
                     time.strftime("%H:%M", time.localtime(ep["t_start"])))
            try:
                self.review(cam)
            except Exception as e:
                log.exception("storm review %s: %s", cam, e)

    def languages(self) -> set[str]:
        """Every language Diane speaks here: the site's, the channels', the people's."""
        return ({self.s.language} | {c.language for c in self.notifier.channels} |
                {p["language"] for p in config.people().values() if p.get("language")})

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        if hasattr(signal, "SIGHUP"):                     # the terminal it was started from closed
            signal.signal(signal.SIGHUP, lambda *_: self.stop.set())
        try:
            words.ensure(self.languages(), None if self.dry else self.observer, self.ledger)
        except Exception as e:
            log.warning("words: %s", e)
        try:
            self.take_over()
        except Exception as e:
            log.warning("events left waiting: %s", e)
        threads = [threading.Thread(target=self.follow, name="follow", daemon=True),
                   threading.Thread(target=self.check_names, name="names", daemon=True),
                   threading.Thread(target=self.cameras_watch, name="cameras", daemon=True)]
        threads += [threading.Thread(target=self.worker, name=f"look{i}", daemon=True) for i in range(self.s.workers)]
        threads += [threading.Thread(target=self.verifier, name="verify", daemon=True),
                    threading.Thread(target=self.reviews, name="review", daemon=True),
                    threading.Thread(target=self.closer, name="episodes", daemon=True)]
        threads += self.feed_threads()
        threads.append(threading.Thread(target=states.Watch(lambda ev: self.site_event("states", ev)).run,
                                        args=(self.stop,), name="states", daemon=True))
        if not self.dry:
            threads.append(threading.Thread(target=self.outage.run, name="outage", daemon=True))
            threads.append(threading.Thread(target=self.stood.missed, name="standstill", daemon=True))
            threads.append(threading.Thread(target=self.reminder, name="reminders", daemon=True))
            threads.append(threading.Thread(target=self.behind_watch, name="behind", daemon=True))
        if self.s.ground and not self.dry:
            if self.vision.enabled:
                threads += [threading.Thread(target=self.ground_watch, args=(c, g), name=f"ground-{c}", daemon=True)
                            for c, g in self.s.ground.items() if self.watched(c)]
            else:
                log.warning("[watch.ground] needs the local models (venv-detect): not watched")
        if self.s.chat:
            try:
                model = None if self.dry or no_model(self.s.chat_role) else llm.Model(self.s.chat_role)
                asker = chat.Asker(self.ledger, model, self.vision, translator=None if self.dry else self.observer)
                listener = chat.Listener(self.notifier, asker, self.vision, self.stop,
                                         session=self.session if self.session_takes("chat") else None)
                threads.append(threading.Thread(target=listener.run, name="chat", daemon=True))
            except RuntimeError as e:
                log.warning("chat: %s", e)
        ears = None
        if self.s.mics and not self.dry and not no_model(self.s.chat_role):
            from . import listen                            # (somebody who calls her name is answered aloud)
            ears = listen.Listener(chat.Asker(self.ledger, llm.Model(self.s.chat_role), self.vision, translator=self.observer),
                                   self.notifier, session=self.session if self.session_takes("chat") else None, stop=self.stop)
            threads.append(threading.Thread(target=ears.run, name="listen", daemon=True))
        if self.side_by_side():
            threads.append(threading.Thread(target=self.warm, name="vision-warm", daemon=True))
        for t in threads:
            t.start()
        log.info("Diane runs: %s, watching %s, budget $%.2f a day, spent today $%.4f; vision %s; channels %s",
                 "dry (no models)" if self.dry else
                 f"{self.observer.provider}:{self.observer.name} + " +
                 (f"{self.operator.model.provider}:{self.operator.model.name}" if self.operator else "no operator model")
                 + (f"; the operator agent is woken by {self.s.session_wake!r}" if self.s.session_wake else "")
                 + ("; the operator agent listens with diane wait" if self.s.session_listen else ""),
                 self.s.watching(), self.s.budget_usd_per_day, self.ledger.spent_today(), "on" if self.vision.enabled else "off",
                 [c.name for c in self.notifier.channels] or "none (DATA/alerts.jsonl only)")
        try:
            while not self.stop.wait(1):
                pass
        except KeyboardInterrupt:
            self.stop.set()
        sara.end_followers()
        if ears is not None:
            ears.close()
        self.vision.close()
        log.info("Diane stopped")


class Beside:
    """fn in a thread of its own; get() waits for it and gives what it gave, or raises what it raised."""

    def __init__(self, fn):
        self.out, self.error = None, None

        def run():
            try:
                self.out = fn()
            except BaseException as e:
                self.error = e
        self.thread = threading.Thread(target=run, name="beside", daemon=True)
        self.thread.start()

    def get(self):
        self.thread.join()
        if self.error is not None:
            raise self.error
        return self.out


def no_model(cfg: dict | None) -> bool:
    """A role set to provider "none": no model (the operator's place is then the agent's alone)."""
    return str((cfg or {}).get("provider") or "").lower() == "none"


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
