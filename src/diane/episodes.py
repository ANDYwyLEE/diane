"""Episodes: what a person would call one happening.

Sara raises motion again and again while one thing goes on (a flock of birds feeding for half an hour, rain,
wind in a tree, a guest waiting at the desk). Diane keeps, for each camera, one open episode of real things and one
of false causes. While one is open the first look is sampled (once a minute for real things, every five minutes for
false causes) and the events in between are only counted, unless the local models see something the episode has
not had yet (a fox among the hens). An episode closes after some minutes of quiet (or two hours at most); a real
one that lasted is then told in one line by the operator, from a sheet across the whole of it, and that line is
what Sara's notes and the morning report carry.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter

from .detector import travelled, whole

GAP_S = 300            # quiet that closes an episode (policy: episode_gap_s)
REAL_SAMPLE_S = 60     # one first look a minute inside a real episode (policy: episode_sample_s)
FALSE_SAMPLE_S = 300   # one every five minutes inside an episode of false causes
LONGEST_S = 7200       # an episode is closed after two hours even when it goes on; the next one begins
EVENT_S = 330          # Sara cuts a motion event at 300 s: one that seems to go on for longer has lost its end record


def quiet_since(ep: dict) -> float:
    """When it went quiet: the end of what was looked at or counted last, or later, while the event that was seen
    there went on (Episodes.goes_on)."""
    return max(ep["t_last"], ep.get("going") or 0.0)


def seen_names(vis: dict, min_conf: float = 0.35) -> set[str]:
    """The things the local models saw: names of tracks that moved, and of the site model's detections in the
    region that are not always there (fixed things a model names at night, a planter or a "toilet", do not move
    and are left out; so is a still detection that the camera's earlier looks had at the same place:
    detector.mark_fixed)."""
    names = set()
    for t in vis.get("tracks_all") or []:
        if t["conf"] >= min_conf and travelled(t) and not whole(t["first"]):
            names.add(t["name"])
    for d in vis.get("site_in") or []:
        if d["conf"] >= max(min_conf, 0.5) and not whole(d["box"]) and not d.get("fixed"):
            names.add(d["name"])
    return names


class Episodes:
    def __init__(self, ledger, fresh: bool = False):
        """fresh: with none of the ledger's open episodes (the looks that waited out an outage have episodes of their
        own: src/diane/outage.py)."""
        self.ledger = ledger
        self.lock = threading.Lock()
        self.open: dict[tuple[str, str], dict] = {}
        self._closing: list[dict] = []                     # replaced by a new one before the closer saw them
        for r in [] if fresh else ledger.q("SELECT * FROM episodes WHERE status='open' ORDER BY t_start, id"):
            ep = dict(r)
            ep["labels"] = Counter(json.loads(ep["labels"] or "{}"))
            ep["seen"] = set(json.loads(ep["seen"] or "[]"))
            old = self.open.get((ep["camera"], ep["family"]))
            if old:                                        # replaced, and the watcher stopped before the closer
                old["due"] = True                          # saw it: the closer tells it at its first round
                self._closing.append(old)
            self.open[(ep["camera"], ep["family"])] = ep
        self.left = len(self._closing)                     # such episodes found at this start (the watcher says it)

    def _save(self, ep: dict) -> None:
        self.ledger.update("episodes", ep["id"], t_last=ep["t_last"], events=ep["events"], looks=ep["looks"],
                           severity=ep["severity"], max_count=ep["max_count"], labels=json.dumps(ep["labels"],
                           ensure_ascii=False), seen=json.dumps(sorted(ep["seen"])), verified=ep["verified"],
                           last_look=ep["last_look"])

    def current(self, cam: str, t: float, pc: dict) -> dict | None:
        """The open episode an event at t belongs to, real before false (None when there is none, or it is over)."""
        gap = pc.get("episode_gap_s", GAP_S)
        with self.lock:
            for fam in ("real", "false"):
                ep = self.open.get((cam, fam))
                if ep and t - quiet_since(ep) <= gap and t - ep["t_start"] <= LONGEST_S:
                    return ep
        return None

    def goes_on(self, cam: str, t_from: float, t: float) -> None:
        """The motion event that began at t_from went on until t (now, or its end): an episode that has seen it is not
        quiet yet. Its early look comes 3 s after its begin and the next one when it is over: two people talked in a
        dining room for five minutes without a pause, and at the first site's gap of five minutes the episode closed
        as one of a second, two seconds after the event's end, before the look at the whole of it. The rest of the same
        talk was told as another one (first site: 4 of 1,258 such events in a week). Only the quiet is counted from
        here: what is told of the episode's length still comes from the looks (t_last)."""
        with self.lock:
            for fam in ("real", "false"):
                ep = self.open.get((cam, fam))
                if ep and ep["t_last"] >= t_from - 0.01:
                    ep["going"] = max(ep.get("going") or 0.0, min(t, t_from + EVENT_S))

    def skip(self, ep: dict, t: float, vis: dict, pc: dict) -> bool:
        """Whether this event can be counted into the episode without a first look."""
        names = seen_names(vis)
        if names - ep["seen"]:
            return False                                   # something the episode has not had: look now
        if ep["family"] == "false" and names:
            return False                                   # a thing moved during an episode of false causes
        every = pc.get("episode_sample_s", REAL_SAMPLE_S) if ep["family"] == "real" else FALSE_SAMPLE_S
        return t - ep["last_look"] < every

    def roll(self, ep: dict, g: dict, vis: dict) -> None:
        with self.lock:
            ep["events"] += g["events"]
            ep["t_last"] = max(ep["t_last"], g["t_to"])
            ep["seen"] |= seen_names(vis)
            self._save(ep)

    def add_look(self, cam: str, g: dict, v, vis: dict, vid: int, pc: dict) -> tuple[dict, bool]:
        """Put a verdict into its episode (opening one if none is open); (episode, new)."""
        fam = "real" if v.real else "false"
        gap = pc.get("episode_gap_s", GAP_S)
        with self.lock:
            ep = self.open.get((cam, fam))
            if ep and (g["t_from"] - quiet_since(ep) > gap or g["t_from"] - ep["t_start"] > LONGEST_S):
                ep = None                                  # the old one is over; the closer will tell it
            new = ep is None
            if new:
                old = self.open.pop((cam, fam), None)
                if old:
                    old["due"] = True
                    self._closing.append(old)
                now = time.time()
                eid = self.ledger.insert("episodes", camera=cam, family=fam, t_start=g["t_from"], t_last=g["t_to"],
                                         events=0, looks=0, severity=0, max_count=0, labels="{}", seen="[]",
                                         verified=0, last_look=0, status="open", first_verdict=vid, created=now)
                ep = {"id": eid, "camera": cam, "family": fam, "t_start": g["t_from"], "t_last": g["t_to"],
                      "events": 0, "looks": 0, "severity": 0, "max_count": 0, "labels": Counter(), "seen": set(),
                      "verified": 0, "last_look": 0, "first_verdict": vid}
                self.open[(cam, fam)] = ep
            ep["prev_severity"] = ep["severity"]
            ep["events"] += g["events"]
            ep["looks"] += 1
            ep["t_last"] = max(ep["t_last"], g["t_to"])
            ep["last_look"] = g["t_to"]
            ep["severity"] = max(ep["severity"], v.severity)
            ep["max_count"] = max(ep["max_count"], v.count or 0)
            ep["labels"][v.label] += 1
            ep["seen"] |= seen_names(vis)
            self._save(ep)
        self.ledger.update("verdicts", vid, episode_id=ep["id"])
        return ep, new

    def taken_back(self, cam: str, g: dict, label: str) -> int | None:
        """The look at a whole event found nothing real: the open real episode that rests on the early look at that
        event alone was a false cause too, and is over (its id, or None when there is none). It stayed real before: a
        car on the road outside stood in the day's record as one that came in, and a car that really came within the
        episode's gap would have had no first word, since the episode had a vehicle already. Not when the operator was
        asked for a second look: that one stands."""
        with self.lock:
            ep = self.open.get((cam, "real"))
            if (ep is None or ep["looks"] != 1 or ep["verified"]
                    or ep["t_start"] < g["t_from"] - 0.01 or ep["t_last"] > g["t_to"] + 0.01):
                return None
            del self.open[(cam, "real")]
            ep.update(family="false", severity=0, labels=Counter({label: 1}), due=True)
            self._save(ep)
            self.ledger.update("episodes", ep["id"], family="false")
            self._closing.append(ep)
        return ep["id"]

    def second_look(self, episode_id: int) -> dict | None:
        """The operator looked again at one of the episode's first looks: its severity now stands for that look.
        Returns the episode while it is open, None when it is over (the caller mends the closed row)."""
        sev = self.ledger.episode_severity(episode_id)
        with self.lock:
            for ep in list(self.open.values()) + self._closing:
                if ep["id"] == episode_id:
                    if sev is not None:
                        ep["severity"] = sev
                    ep["verified"] = 1
                    self._save(ep)
                    return ep
        return None

    def due(self, now: float | None = None, gaps: dict | None = None) -> list[dict]:
        """Episodes that are over: quiet for their gap, or two hours long. They leave the open set."""
        now = now or time.time()
        out = []
        with self.lock:
            out, self._closing[:] = list(self._closing), []
            for key, ep in list(self.open.items()):
                gap = (gaps or {}).get(ep["camera"], GAP_S)
                if now - quiet_since(ep) > gap or now - ep["t_start"] > LONGEST_S:
                    out.append(self.open.pop(key))
        return out

    def close(self, ep: dict, label: str, report: str, severity: int, notify_now: bool, sheet: str | None,
              cost: float, by: str, message: str = "") -> None:
        self.ledger.update("episodes", ep["id"], status="closed", label=label, report=report, message=message,
                           severity=severity,
                           notify_now=int(notify_now), sheet=sheet or None, cost=cost, told_by=by, closed=time.time(),
                           events=ep["events"], looks=ep["looks"], t_last=ep["t_last"])


def labelled(ledger, eid: int) -> str:
    """After a label on one of its looks (diane label): what became of the episode, "false" when nothing real of it
    stands (one that is over is mended here, an open one at its end: Diane.tell), "open", or "" (nothing changed).
    An empty dining room with the sun on its chairs closed as "staff at the tables", five minutes after the
    operator had labelled its only look wrong."""
    rows = ledger.q("SELECT status, family FROM episodes WHERE id=?", (eid,)) if eid else []
    word = ledger.refuted(eid) if rows and rows[0]["family"] == "real" else None
    if word is None:
        return ""
    if rows[0]["status"] != "closed":
        return "open"
    said = word["text"] or word["what"] or "?"
    ledger.update("episodes", eid, family="false", severity=0, notify_now=0, label=said, report=said, message="")
    return "false"


def plain_label(ep: dict) -> str:
    """The episode told without a model: its most frequent first-look label, its length and its events."""
    from .words import span, w
    top = ep["labels"].most_common(1)[0][0] if ep["labels"] else "?"
    return w("plain", label=top, span=span(max(0.0, ep["t_last"] - ep["t_start"])), events=w("events", n=ep["events"]))
