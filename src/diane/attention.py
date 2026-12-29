"""What the operator's agent hears, as it sets it itself from one situation to the next (`diane hear`, `diane quiet`,
`diane expect`, `diane remind`).

The site's settings say where a first word goes at all ([[notify.first_word]], with `operator` among the channels:
the owner's order). On top of that the operator turns its own attention, without a restart and for as long as the
situation lasts:

  hear    a camera and kinds of thing it wants to know of: when one appears (start: the first word) and, with
          `end`, when its episode is over; `every`: at most one item per that long from the camera (the others are
          counted and the count comes with the next); `follow`: whether the observer's verdict comes after a first
          word (always, changes: only when it was not so, never); `back`: also when one comes back while its
          episode is still open, after none was there for that long (an episode of a room goes on for as long as
          people come and go: only its first person was told)
  quiet   nothing of that from that camera for a while (guests are at table: it knows): what is held back is
          counted, and one line says the count when the quiet is over
  expect  something it thinks will happen within a time (a car came in: a person at the reception within ten
          minutes): told when it happens, whatever is quiet or paced, and told when the time passed without it;
          one who comes back while an episode is still open has appeared too
  remind  a moment at which it wants to know whether somebody is (still) there: the local models look at the camera
          then, and it is told when they see one (or either way); the same camera and the same `why` once more
          takes the place of the one before

Rules live in the ledger (table attention): the commands write them, the watcher reads them at every occurrence.
What a rule matches is an occurrence: a camera, a kind of thing in the observer's words (person, vehicle, animal,
bird, cat_or_dog, other), and a moment (start, end, back)."""
from __future__ import annotations

import json
import re
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS attention (
    id INTEGER PRIMARY KEY, mode TEXT NOT NULL,     -- hear, quiet, expect, remind
    cameras TEXT NOT NULL,                          -- JSON list; ["*"]: every camera
    what TEXT NOT NULL,                             -- JSON list of kinds; []: anything real
    moments TEXT NOT NULL,                          -- JSON list of start, end, back (remind: start: told when one is
                                                    -- there; start and end: either way)
    every REAL, follow TEXT,                        -- hear: the pace in seconds; always, changes, never
    t_from REAL NOT NULL, t_until REAL,             -- when it holds (t_until NULL: until dropped; remind: its moment)
    why TEXT, created REAL NOT NULL,
    ended REAL, outcome TEXT,                       -- dropped, over, happened, missed; remind: there, nobody, unknown
    held INTEGER NOT NULL DEFAULT 0, last REAL,     -- occurrences it held back (or counted), the last one's time
    gap REAL                                        -- back: none there for this many seconds before
);
"""
MODES = ("hear", "quiet", "expect", "remind")
MOMENTS = ("start", "end", "back")
FOLLOW = ("always", "changes", "never")
KINDS = ("person", "vehicle", "animal", "bird", "cat_or_dog", "other")
SEEN_KINDS = ("person", "vehicle")      # what the local models name by themselves: back and remind go by them
EXPECT_BACK_S = 60.0                    # an expectation: one who comes back after none was there this long has appeared
REMIND_LATE_S = 3600.0                  # a reminder whose moment passed while the watcher was away: not after this
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def span(text: str) -> float:
    """Seconds of "90s", "40m", "2h", "1d" (a unit is needed: a bare number could be either)."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd])\s*", str(text).lower())
    if not m:
        raise ValueError(f"a time span is a number and a unit, like 90s, 40m, 2h or 1d: {text!r}")
    return float(m[1]) * _UNIT[m[2]]


def moment(text: str, now: float | None = None) -> float:
    """A moment: "HH:MM" (the next time the clock shows it), "YYYY-MM-DD HH:MM", or a span from now ("40m")."""
    now = time.time() if now is None else now
    text = str(text).strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if m and int(m[1]) < 24 and int(m[2]) < 60:
        lt = time.localtime(now)
        t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(m[1]), int(m[2]), 0, 0, 0, -1))
        return t if t > now else time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, int(m[1]), int(m[2]), 0, 0, 0, -1))
    try:
        return time.mktime(time.strptime(text.replace("T", " ")[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        return now + span(text)


def row(r) -> dict:
    d = dict(r)
    for k in ("cameras", "what", "moments"):
        d[k] = json.loads(d[k] or "[]")
    return d


def add(led, mode: str, cameras: list[str], what: list[str] | None = None, moments: list[str] | None = None,
        every: float | None = None, follow: str | None = None, t_from: float | None = None,
        t_until: float | None = None, why: str = "", now: float | None = None, gap: float | None = None) -> dict:
    """A rule of the operator's own; the row as kept. ValueError says what is wrong in words for the command line."""
    now = time.time() if now is None else now
    cameras = [c.strip() for c in cameras if c and c.strip()]
    what = [w.strip().lower() for w in what or [] if w and w.strip()]
    moments = list(dict.fromkeys(moments or ["start"]))
    if mode not in MODES:
        raise ValueError(f"a rule is one of {', '.join(MODES)}")
    if not cameras:
        raise ValueError("name a camera (Sara's id), several with commas, or * for every camera")
    if set(what) - set(KINDS):
        raise ValueError(f"kinds are {', '.join(KINDS)} (none: anything real); not {', '.join(set(what) - set(KINDS))}")
    if not moments or set(moments) - set(MOMENTS):
        raise ValueError(f"moments are {', '.join(MOMENTS)}")
    if ("back" in moments) != (gap is not None) or (gap is not None and (mode != "hear" or gap <= 0)):
        raise ValueError("back is a hear rule's, with how long nobody was there: --back 2m")
    if (gap is not None or mode == "remind") and set(what) - set(SEEN_KINDS):
        raise ValueError(f"the local models tell {' and '.join(SEEN_KINDS)} alone: --what one of them")
    if mode == "remind" and (len(cameras) != 1 or cameras == ["*"] or t_until is None):
        raise ValueError("a reminder is for one camera and a moment: diane remind CAMERA --in 9m")
    if follow is not None and follow not in FOLLOW:
        raise ValueError(f"follow is one of {', '.join(FOLLOW)}")
    if mode == "expect" and t_until is None:
        raise ValueError("an expectation needs its time: --within 10m")
    if t_until is not None and t_until <= (t_from or now):
        raise ValueError("its end is not after its beginning")
    if mode == "remind":
        what = what or ["person"]
        for r in listing(led, now):
            if r["mode"] == "remind" and r["cameras"] == cameras and (r["why"] or "") == (why or "").strip()[:300]:
                led.update("attention", r["id"], ended=now, outcome="dropped")
    rid = led.insert("attention", mode=mode, cameras=json.dumps(cameras), what=json.dumps(what), gap=gap,
                     moments=json.dumps(moments), every=every if mode == "hear" else None,
                     follow=follow if mode == "hear" else None, t_from=t_from or now, t_until=t_until,
                     why=(why or "").strip()[:300], created=now)
    return row(led.q("SELECT * FROM attention WHERE id=?", (rid,))[0])


def drop(led, rid: int, now: float | None = None) -> dict | None:
    """The rule ended now by its maker's word; the row as it was (with what it held), None when there is no such
    open rule."""
    r = led.q("SELECT * FROM attention WHERE id=? AND ended IS NULL", (rid,))
    if not r:
        return None
    led.update("attention", rid, ended=time.time() if now is None else now, outcome="dropped")
    return row(r[0])


def listing(led, now: float | None = None) -> list[dict]:
    """The rules that hold now or will, oldest first."""
    now = time.time() if now is None else now
    return [row(r) for r in led.q("SELECT * FROM attention WHERE ended IS NULL AND (t_until IS NULL OR t_until>?) "
                                  "ORDER BY id", (now,))]


def matches(r: dict, cam: str, kind: str, moment_: str) -> bool:
    if r["mode"] == "remind":
        return False                                  # (no occurrence: a moment of the clock)
    if moment_ == "back" and r["mode"] in ("quiet", "expect"):
        moment_ = "start"                             # who comes back appears: held back, or expected, like the first
    return (("*" in r["cameras"] or cam in r["cameras"]) and (not r["what"] or kind in r["what"])
            and moment_ in r["moments"])


def words(r: dict) -> str:
    """A rule in one line, for the lists and the items."""
    hm = lambda t: time.strftime("%H:%M", time.localtime(t))        # noqa: E731
    if r["mode"] == "remind":
        return (f"remind {r['cameras'][0]}; {','.join(r['what'])}; "
                f"{'told either way' if 'end' in r['moments'] else 'told when one is there'}; at "
                + time.strftime("%H:%M:%S", time.localtime(r["t_until"])) + (f" ({r['why']})" if r.get("why") else ""))
    bits = [f"{r['mode']} {','.join(r['cameras'])}", ",".join(r["what"]) or "anything real",
            "+".join(m for m in r["moments"] if m != "back")]
    if r.get("gap"):
        bits.append(f"back after {r['gap'] / 60:g} min of nobody")
    if r.get("every"):
        bits.append(f"at most one per {r['every'] / 60:g} min")
    if r.get("follow"):
        bits.append(f"verdict after a first word: {r['follow']}")
    bits.append(f"from {hm(r['t_from'])}" + (f" until {hm(r['t_until'])}" if r.get("t_until") else ""))
    if r.get("held"):
        bits.append(f"{r['held']} held back")
    return "; ".join(bits) + (f" ({r['why']})" if r.get("why") else "")


class Attention:
    """The watcher's side: what a rule says of an occurrence, and what ends by the clock."""

    def __init__(self, ledger):
        self.led = ledger
        self.told: dict[tuple[str, str], float] = {}      # (camera, moment) -> when the agent last got an item
        self.lock = threading.Lock()

    def rules(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        return [row(r) for r in self.led.q(
            "SELECT * FROM attention WHERE ended IS NULL AND mode!='remind' AND t_from<=? "
            "AND (t_until IS NULL OR t_until>?) ORDER BY id", (now, now))]

    def any(self, now: float | None = None) -> bool:
        return bool(self.rules(now))

    def wants(self, cam: str, kind: str, moment_: str, now: float | None = None) -> bool:
        """Whether a rule of the operator's asks to hear of such an occurrence (nothing is counted)."""
        return any(r["mode"] != "quiet" and matches(r, cam, kind, moment_) for r in self.rules(now))

    def back_after(self, cam: str, kind: str, now: float | None = None) -> float | None:
        """How long nobody of that kind must have been at this camera for the operator to hear that one is back while
        the episode goes on; None: it did not ask. An expectation asks too, for as long as it holds: at the first
        site a person was expected within ten minutes, came back after seven into an episode still open, and the
        note said that no person had appeared."""
        gaps = [r["gap"] if r["mode"] == "hear" else EXPECT_BACK_S for r in self.rules(now)
                if (r["gap"] if r["mode"] == "hear" else r["mode"] == "expect") and matches(r, cam, kind, "back")]
        return min(gaps) if gaps else None

    def reminders(self, now: float | None = None) -> list[dict]:
        """The reminders whose moment has come, taken off the list here (their outcome follows: told). One whose
        moment passed more than REMIND_LATE_S ago is over without a word."""
        now = time.time() if now is None else now
        out = []
        with self.lock:
            for r in self.led.q("SELECT * FROM attention WHERE ended IS NULL AND mode='remind' AND t_until<=?", (now,)):
                late = now - r["t_until"] > REMIND_LATE_S
                self.led.update("attention", r["id"], ended=now, outcome="missed" if late else None)
                if not late:
                    out.append(row(r))
        return out

    def decide(self, cam: str, kind: str, moment_: str, base: bool, now: float | None = None) -> dict:
        """An occurrence happened. base: the site's settings send it to the operator. The answer: `tell`, the rules
        that asked for it (`asked`), whether it was expected (`expected`: those rules end, it happened), how many
        the pace held back since the last one told (`held`), and `follow`. An expectation is told whatever is quiet
        or paced; a quiet rule holds back and counts; the newest hear rule that names a pace sets it."""
        now = time.time() if now is None else now
        with self.lock:
            rules = [r for r in self.rules(now) if matches(r, cam, kind, moment_)]
            expect = [r for r in rules if r["mode"] == "expect"]
            quiet = [r for r in rules if r["mode"] == "quiet"]
            hear = [r for r in rules if r["mode"] == "hear"]
            out = {"tell": False, "asked": [], "expected": False, "held": 0,
                   "follow": next((r["follow"] for r in reversed(hear) if r["follow"]), "always")}
            if expect:
                for r in expect:
                    self.led.update("attention", r["id"], ended=now, outcome="happened", last=now)
                out.update(tell=True, expected=True, asked=expect)
            elif quiet:
                r = quiet[-1]
                self.led.update("attention", r["id"], held=r["held"] + 1, last=now)
            elif base or hear:
                paced = next((r for r in reversed(hear) if r["every"]), None)
                if paced is not None and now - self.told.get((cam, moment_), 0.0) < paced["every"]:
                    self.led.update("attention", paced["id"], held=paced["held"] + 1, last=now)
                else:
                    if paced is not None and paced["held"]:
                        out["held"] = paced["held"]
                        self.led.update("attention", paced["id"], held=0)
                    out.update(tell=True, asked=hear)
            if out["tell"]:
                self.told[(cam, moment_)] = now
            out["asked"] = [{"id": r["id"], "mode": r["mode"], "why": r["why"] or ""} for r in out["asked"]]
            return out

    def due(self, now: float | None = None) -> list[dict]:
        """The rules whose time is over, ended here: {"rule", "outcome"} for those the operator hears of: an
        expectation that did not happen (missed), a quiet or a pace that held something back (over)."""
        now = time.time() if now is None else now
        out = []
        with self.lock:
            for r in self.led.q("SELECT * FROM attention WHERE ended IS NULL AND mode!='remind' AND t_until IS NOT "
                                "NULL AND t_until<=?", (now,)):
                r = row(r)
                outcome = "missed" if r["mode"] == "expect" else "over"
                self.led.update("attention", r["id"], ended=now, outcome=outcome)
                if outcome == "missed" or r["held"]:
                    out.append({"rule": r, "outcome": outcome})
        return out
