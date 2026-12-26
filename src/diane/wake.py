"""The operator as an outside agent, woken by a command (`[session] wake`, docs/WAKE.md).

Diane's operator is an agent: her own hosted session (src/diane/session.py, one line at a time into a Claude Code
process), or an agent the owner already has, woken by a command of the site's. Both take the same things (the
second looks, a word when one was decided in their place, the chat's messages) and answer the same way: with
Diane's commands (`diane decide`, `diane say`, `diane label`, `diane note`), which keep the guardrails. Diane decides
whether something matters and how urgent it is; the agent decides how to say it and to whom.

The wake transport hands each item to the command as one JSON object on its standard input, one run per item, one
run at a time, in order, apart from the watcher (a run that hangs is ended after `wake_timeout` seconds and logged;
one that fails is logged; neither stops anything). It also tells the agent of episodes (route "episodes"): an
episode's report when it is over and weighs `wake_min_severity` or more, and later words on an episode already told
only when something changed. What each run did is kept, without its content, in DATA/wakes.jsonl.

What goes into a wake is chosen here: ids, Sara's camera id and the owner's description of it, times, Diane's
judgement and its reason, absolute paths of pictures and clips, and the command lines that answer. Never a camera's
address, a token, a chat id, or anything from ~/.config/diane.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import queue
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import asks, commands, config, session

log = logging.getLogger("diane.wake")

VERSION = 1                 # the JSON's shape; a field is only ever added
WAKES = "wakes.jsonl"       # DATA: one line per run (no content), read again at the start for update_of
ITEMS = "items"             # DATA/items/<id>.json: each item kept whole (0600, in a 0700 folder) before any wake
ITEMS_KEEP_S = 7 * 86400    # how long a kept item stays
WAIT_LOCK, WAIT_BEAT = "wait.lock", "wait.beat"     # held and touched by a running `diane wait`
OUTAGE = "outage.json"      # in DATA while the observer's line, which the agent hangs on too, gives no answer
OUTAGE_FRESH_S = 300.0      # it is touched at each try (once a minute): older than this, its writer is gone
LISTEN_GRACE_S = 300.0      # a `diane wait` that ended this lately: its agent is at an item and will wait again
RECALL_S = 2 * 86400        # what is read again of it
SMALL_PX = 960              # picture_small: at most this many pixels on its long side
KINDS = ("second_look", "decided_without_you", "episode", "episode_update", "message", "note", "first_word",
         "site_event", "episode_end", "morning")
THREAD = ("second_look", "episode", "episode_update", "episode_end", "decided_without_you")   # an episode's words
_NO_WINDOW = 0x08000000     # Windows: CREATE_NO_WINDOW
_NEW_GROUP = 0x00000200     # Windows: CREATE_NEW_PROCESS_GROUP
_seq = itertools.count(1)


# ---------------------------------------------------------------------- the pieces of a wake

def iso(t: float | None) -> str | None:
    """ISO 8601 with the numeric UTC offset of this computer's clock: 2026-12-19T03:15:02+01:00."""
    if t is None:
        return None
    return datetime.fromtimestamp(float(t)).astimezone().isoformat(timespec="seconds")


def moment(t: float | None) -> dict | None:
    from .read import moment as m      # Sara's {"t", "time"}, as the --json replies give it
    return m(t)


def utc_offset() -> str:
    from .read import utc_offset as u  # "+01:00": the offset of this computer's local time now, as the replies give it
    return u()


def what_text(what, count=None) -> str | None:
    """A short class and count: "person×1", "vehicle", "animal, person"."""
    names = [w for w in ([what] if isinstance(what, str) else list(what or [])) if w]
    if not names:
        return None
    names = sorted(dict.fromkeys(names))
    if len(names) == 1 and count:
        return f"{names[0]}×{int(count)}"
    return ", ".join(names)


def place_of(info: dict | None) -> str | None:
    """The owner's line on where a camera is (Sara's `description`), else its name; never its address."""
    info = info or {}
    for k in ("description", "name"):
        v = info.get(k)
        if isinstance(v, str) and v.strip() and "://" not in v:
            return session.one_line(v, 200)
    return None


def small(path) -> str | None:
    """picture_small: a JPEG of at most SMALL_PX on its long side, beside the original (pruned with it, the same
    day's folder): <name>-small.jpg, made once. The original itself when it is that small already."""
    if not path or not Path(path).is_file():
        return None
    p = Path(path)
    out = p.with_name(p.stem + "-small.jpg")
    try:
        if out.is_file() and out.stat().st_mtime >= p.stat().st_mtime:
            return str(out)
        from PIL import Image
        with Image.open(p) as im:
            if max(im.size) <= SMALL_PX and im.format == "JPEG":
                return str(p)
            im = im.convert("RGB")
            im.thumbnail((SMALL_PX, SMALL_PX))
            tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
            im.save(tmp, "JPEG", quality=85)
            os.replace(tmp, out)
        return str(out)
    except Exception as e:                  # a picture Pillow cannot read: the wake goes without it
        log.warning("wake: small picture of %s: %s", p.name, e)
        return None


def existing(path) -> str | None:
    """Where a file the ledger names is now (absolute; one named before the data folder moved is found in the new
    one), or None when it is gone."""
    from .read import placed
    at = placed(str(path)) if path else None
    return str(Path(at).resolve()) if at else None


def quote(arg: str) -> str:
    """One argument as a POSIX shell, Git Bash and cmd all read it: bare when safe, else in double quotes."""
    s = str(arg)
    if s and re.fullmatch(r"[\w@%+=:,./\\-]+", s):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def diane() -> str:
    """The diane command, as an agent's shell runs it (absolute)."""
    c = session.command()
    return c if " -m " in c else quote(c)


def sara() -> str:
    return quote(Path(os.path.expanduser(config.current().sara_command)).as_posix())


def cameras_item(state: str, cams: list, since: float, now: float) -> dict:
    """Cameras without a picture (state "gone": Sara runs them and nothing comes, or their process ended) or giving
    pictures again ("back"): a note with the facts; cams [(camera, since, Sara's info)]. Nothing is asked."""
    item = _base("note", cams[0][0] if len(cams) == 1 else None, cams[0][2] if len(cams) == 1 else None, now)
    item.update({"needs_answer": False, "answer": [], "camera_state": state, "since": moment(since),
                 "cameras": [{"camera": c, "place": place_of(info), "since": moment(t),
                              "minutes": max(1, round((now - t) / 60))} for c, t, info in cams],
                 "more": [f"{sara()} status {c}" for c, _, _ in cams]})
    return item


def skill() -> str | None:
    p = config.HOME / "skills" / "diane-operator" / "SKILL.md"
    return str(p) if p.is_file() else None


WHY = {
    "severity": "The first look gave severity 3: urgent by the site's severity guide.",
    "confident": "The first look gave severity {severity} at confidence {confidence:.2f}, at or above the "
                 "threshold of {threshold:.2f}.",
    "local_evidence": "The first look was unsure, but the local object models found a thing in the event's region.",
    "escalate": "The first look asked for a second look although its severity is low.",
    "rose": "The severity rose within an episode already under way.",
    "first_after_quiet": "The first look at this camera after a quiet time: a new episode.",
    "night": "In the quiet hours ({quiet}).",
    "watch_region": "Inside a watched region of this camera.",
    "episode_end": "The episode is over and weighs severity {severity}, the least that is told is {least}.",
    "urgent": "Diane judged that it cannot wait.",
    "would_go": "Its end would go to people now: whether and how is your word first.",
    "morning": "The morning summary goes at {at}: it is yours to write.",
    "dwell": "It went on for {minutes:.0f} minutes.",
    "changed": "Something changed since the last word on this episode: {change}.",
    "no_answer": "No second look came in time: {how}.",
    "chat": "A message in Diane's chat.",
    "first_word": "A first-word rule of the site names this camera, this kind of thing and you.",
    "asked": "You asked to hear of this (diane hear, diane expect).",
    "site_feed": "A feed of this site's own reported it (diane site lists the feeds).",
}


def why(rule: str, also: list[str] | None = None, **facts) -> dict:
    """The reason of a wake: a short stable word, a plain sentence, and the other reasons that held."""
    def say(r):
        try:
            return WHY.get(r, r).format(**facts)
        except (KeyError, ValueError, IndexError):
            return WHY.get(r, r).split("{")[0].strip()
    return {"rule": rule, "text": say(rule),
            "also": [{"rule": r, "text": say(r)} for r in dict.fromkeys(also or []) if r != rule]}


def _base(kind: str, camera: str | None, info: dict | None, t: float | None) -> dict:
    return {"v": VERSION, "kind": kind, "id": None, "update_of": None, "camera": camera or None,
            "place": place_of(info) if camera else None, "ts": iso(t), "at": moment(t), "utc_offset": utc_offset()}


def look_item(row, det, info: dict | None, why_: dict, suppressed: dict | None, answer_s: float,
              if_no_answer: str, update_of: str | None = None) -> dict:
    """A second look asked of the agent: the first look's verdict and pictures, and `diane decide`."""
    n = int(row["id"])
    det = det or {}
    full = existing(det.get("full")) if det else None
    best = (json.loads(det["best"]).get("path") if det.get("best") else None) if det else None
    picture = full or existing(best) or existing(row["zoom"]) or existing(row["sheet"])
    eid = row["episode_id"] if "episode_id" in row.keys() else None
    item = _base("second_look", row["camera"], info, row["t_from"])
    item.update({
        "update_of": update_of, "episode_id": int(eid) if eid else None, "look_id": n,
        "until": moment(row["t_to"]),
        "what": what_text(row["what"], row["count"]), "severity": int(row["severity"] or 0),
        "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
        "verdict": {"real": bool(row["real"]), "what": row["what"], "count": row["count"], "label": row["label"],
                    "reason": row["reason"]},
        "why": why_,
        "picture": picture, "picture_small": small(picture), "zoom": existing(row["zoom"]),
        "sheet": existing(row["sheet"]), "clip": existing(det.get("clip")) if det else None,
        "suppressed": suppressed,
        "needs_answer": True,
        "answer": [commands.DECIDE_SYNTAX.replace("diane decide N", f"{diane()} decide {n}")],
        "answer_within_s": int(answer_s),
        "if_no_answer": if_no_answer,
        "more": [f"{diane()} case {n}", *([f"{diane()} episode {int(eid)} --json"] if eid else []),
                 f"{sara()} look {quote(row['camera'])}"],
    })
    return item


def decided_item(row, inc, waited: float, how: str, update_of: str | None = None) -> dict:
    """A second look decided in the agent's place (the one-shot model), or left to the first look: so that it can
    say otherwise and keeps the episode's thread."""
    n = int(row["id"])
    eid = row["episode_id"] if "episode_id" in row.keys() else None
    item = _base("decided_without_you", row["camera"], None, row["t_from"])
    if inc is not None:
        outcome = {"by": "the operator's model", "confirmed": bool(inc["confirmed"]), "severity": int(inc["severity"]),
                   "label": inc["label"], "notify_now": bool(inc["notify_now"])}
    else:
        outcome = {"by": "the first look", "confirmed": None, "severity": int(row["severity"] or 0),
                   "label": row["label"], "notify_now": False}
    item.update({
        "update_of": update_of, "episode_id": int(eid) if eid else None, "look_id": n,
        "what": what_text(row["what"], row["count"]), "severity": outcome["severity"],
        "why": why("no_answer", how=how), "waited_s": int(waited), "outcome": outcome,
        "needs_answer": False, "answer": [],
        "if_you_disagree": [commands.SAY_SYNTAX.replace("diane say", f"{diane()} say"),
                            commands.LABEL_SYNTAX.replace("diane label N", f"{diane()} label {n}")],
        "more": [f"{diane()} case {n}", *([f"{diane()} episode {int(eid)} --json"] if eid else [])],
    })
    return item


def doubt_item(ep: dict, info: dict | None, look: int, label: str | None, against: str) -> dict:
    """An episode told as the agent decided one of its looks, although the stills across it speak against that: a
    note, so that the agent can look again."""
    eid = int(ep["id"])
    item = _base("note", ep["camera"], info, ep["t_start"])
    item.update({
        "episode_id": eid, "look_id": int(look), "until": moment(ep["t_last"]),
        "doubt": {"decided": label, "against": against}, "needs_answer": False, "answer": [],
        "if_you_disagree": [commands.SAY_SYNTAX.replace("diane say", f"{diane()} say"),
                            commands.NOTE_SYNTAX.replace("diane note", f"{diane()} note")],
        "more": [f"{diane()} case {int(look)}", f"{diane()} episode {eid} --json"],
    })
    return item


def episode_item(kind: str, ep: dict, info: dict | None, label: str, report: str, message: str, severity: int,
                 urgent: bool, what: list[str], kept: dict, sheet: str | None, why_: dict,
                 suppressed: dict | None, update_of: str | None = None) -> dict:
    """An episode that is over, as Diane recorded it: its line, its report, the words Diane would say (`message`,
    "" when she has none), its picture, the sheet across it, the clip."""
    picture = existing(kept.get("picture"))
    item = _base(kind, ep["camera"], info, ep["t_start"])
    item.update({
        "update_of": update_of, "episode_id": int(ep["id"]), "look_id": kept.get("look"),
        "until": moment(ep["t_last"]), "seconds": round(float(ep["t_last"] - ep["t_start"]), 1),
        "events": ep.get("events"), "looks": ep.get("looks"),
        "what": what_text(what, ep.get("max_count")), "severity": int(severity), "urgent": bool(urgent),
        "label": label, "report": report or "", "message": message or "",
        "why": why_,
        "picture": picture, "picture_small": small(picture),
        "sheet": existing(kept.get("sheet")) or existing(sheet),
        "clip": existing(kept.get("timelapse")) or existing(kept.get("clip")),
        "suppressed": suppressed,
        "needs_answer": False, "answer": [],
        "teach": [commands.LABEL_SYNTAX.replace("diane label", f"{diane()} label"),
                  commands.NOTE_SYNTAX.replace("diane note", f"{diane()} note")],
        "more": [f"{diane()} episode {int(ep['id'])} --json", f"{sara()} look {quote(ep['camera'])}"],
        "_what": list(what or []),         # for the thread of the episode (remember()); not sent
    })
    return item


def end_item(ep: dict, info: dict | None, label: str, report: str, item, kept: dict, sheet: str | None,
             suppressed: dict | None, ask: int, answer_s: float, update_of: str | None = None) -> dict:
    """An episode's end that would go to people now, asked of the agent first ([notify] through_operator): `message`
    is what would go, as written (item: a notify.Item)."""
    n = int(ep["id"])
    out = episode_item("episode_end", ep, info, label, report, item.text or item.title, item.severity, item.urgent,
                       item.what, kept, sheet, why("would_go", ["urgent"] if item.urgent else None), suppressed,
                       update_of)
    line = commands.END_SYNTAX.replace("diane end EPISODE", f"{diane()} end {n}").split(" | ")
    out.update({"needs_answer": True, "ask": ask, "answer": [line[0], f"{diane()} end {n} {line[1]}"],
                "answer_within_s": int(answer_s), "if_no_answer": "it goes as written"})
    return out


def morning_item(names: list[str], at: float, since: float, night: tuple[float, float], eps: list[dict],
                 numbers: dict, said: list[tuple[float, str]], ask: int, info: Callable[[str], dict]) -> dict:
    """The material of the morning summary, some minutes before it goes: the agent writes it (diane morning --say).
    eps: the real episodes to choose from (dicts of the ledger, with `kept`, `by`, `held`, `told`), by time;
    numbers: all of the time, counted; said: what the agent said to people itself meanwhile."""
    now = time.time()
    out = _base("morning", None, None, now)
    hm = time.strftime("%H:%M", time.localtime(at))
    out.update({
        "channels": names, "goes_at": moment(at), "since": moment(since),
        "night": {"from": moment(night[0]), "until": moment(night[1])}, "numbers": numbers,
        "episodes": [{**{k: v for k, v in _late_episode(e, info).items()       # a routine one: its line is enough
                         if int(e["severity"]) >= 2 or k not in ("report", "picture", "clip", "events", "looks")},
                      "by": e["by"], "held": e["held"], "told": e["told"]} for e in eps],
        "said": [{"at": moment(t), "text": x} for t, x in said],
        "why": why("morning", at=hm), "needs_answer": True, "ask": ask,
        "answer": [commands.MORNING_SYNTAX.replace("diane morning", f"{diane()} morning")],
        "answer_within_s": max(0, int(at - now)),
        "if_no_answer": f"the automatic summary goes at {hm}, from what was held",
        "more": [f"{diane()} episode N --json", f"{diane()} sent --since -24h", f"{diane()} now"]})
    return out


def outage_item(a: float, b: float, why_: str, done: dict, shown: list, real: int, site: int, passed: int,
                info: Callable[[str], dict]) -> dict:
    """The observer could not be reached from a to b, and what waited is judged now (src/diane/outage.py): a note
    with all of it. done: how many looks were judged, counted into those, lost, over the budget; shown: the real
    episodes (of `real`) that weigh most, by time."""
    item = _base("note", None, None, b)
    item.update({"needs_answer": False, "answer": [], "outage": {
        "from": moment(a), "until": moment(b), "minutes": max(1, round((b - a) / 60)), "why": why_, "looks": done,
        "real": real, "site_events": site, "passed_over": passed,
        "episodes": [_late_episode(e, info) for e in shown]}, "more": [f"{diane()} episode N --json", f"{diane()} now"]})
    return item


def standstill_item(a: float, b: float, shown: list, real: int, site: list, sites: int, lost: list,
                    info: Callable[[str], dict]) -> dict:
    """Diane herself stood still from a to b (src/diane/standstill.py): a note with all that was not told. shown:
    the real episodes (of `real`) that weigh most, by time; site: the feeds' events (of `sites`) nobody was given;
    lost: the events whose pictures were gone."""
    item = _base("note", None, None, b)
    item.update({"needs_answer": False, "answer": [], "standstill": {
        "from": moment(a), "until": moment(b), "minutes": max(1, round((b - a) / 60)), "real": real,
        "episodes": [_late_episode(e, info) for e in shown],
        "site_events": sites, "from_feeds": [{"feed": r["feed"], "camera": r["camera"], "at": moment(r["t"]),
                                              "what": r["what"], "moment": r["moment"], "text": r["text"]}
                                             for r in site],
        "not_looked_at": len(lost),
        "without_pictures": [{"camera": r["camera"], "at": moment(r["t_from"])} for r in lost[:30]]},
        "more": [f"{diane()} episode N --json", f"{diane()} now"]})
    return item


def _late_episode(e: dict, info: Callable[[str], dict]) -> dict:
    return {"episode_id": int(e["id"]), "camera": e["camera"], "place": place_of(info(e["camera"])),
            "at": moment(e["t_start"]), "until": moment(e["t_last"]), "severity": int(e["severity"]),
            "events": e["events"], "looks": e["looks"], "label": e["label"], "report": e["report"],
            "picture": existing(e["kept"].get("picture")), "clip": existing(e["kept"].get("clip"))}


def pass_over(led, a: float, b: float) -> int:
    """First words and site events kept for the agent between a and b that no `diane wait` gave out: they told of a
    moment that is over, and are marked as given. How many."""
    n = 0
    for r in led.q("SELECT id, path FROM asks WHERE kind='word' AND given IS NULL AND path IS NOT NULL AND "
                   "created BETWEEN ? AND ?", (a, b)):
        try:
            kind = json.loads(Path(r["path"]).read_text(encoding="utf-8")).get("kind")
        except (OSError, ValueError):
            continue
        if kind in ("first_word", "site_event"):
            led.update("asks", r["id"], given=time.time())
            n += 1
    return n


def first_item(camera: str, info: dict | None, t_from: float, what: str, by: str, after_s: float, picture,
               event: int | None, verdict: dict | None = None, look: int | None = None, episode: int | None = None,
               update_of: str | None = None, att: dict | None = None, usual: dict | None = None,
               back: dict | None = None, weak: bool = False, late: bool = False) -> dict:
    """A first word for the agent (a [[notify.first_word]] rule with the channel `operator`): a person or a vehicle
    at a camera, now. by "local models": the object models followed it in the event's clip and the observer has not
    looked yet (`verdict` null); by "observer": the observer's verdict, either as the first word itself (the local
    models were not sure) or, with `update_of`, on what the local models said (`verdict.real` false: it was not
    so). `usual`: on how many of the days the ledger knows such a thing began at this camera within half an hour
    of this time of day (days 0: never). `back`: this one came back while the camera's episode is still open, the
    agent's own rule asked for it (`diane hear --back`): when one was last seen there, how long the looks saw nobody,
    how many pictures of that time were asked and in how many of them one was; null for an episode's first. `weak`:
    a person the observer alone named, of whom the local models saw nothing at all. `late`: the pictures ended minutes
    ago (the looks were behind), the people's channels got nothing. Nothing is asked: what to do with it is the agent's, by the owner's standing orders."""
    item = _base("first_word", camera, info, t_from)
    item.update({
        "back": back and {"last_seen": moment(back["last"]), "nobody_s": round(back["nobody_s"]),
                          "pictures": back["pictures"], "seen_in": back["seen_in"]},
        "update_of": update_of, "event": event, "look_id": look, "episode_id": episode,
        "what": what, "by": by, "weak": weak, "late": late, "seconds_after_start": round(float(after_s), 1), "verdict": verdict,
        "why": why("first_word"), "usual": usual,
        "picture": existing(picture), "picture_small": small(existing(picture)),
        "needs_answer": False, "answer": [],
        "more": [f"{sara()} look {quote(camera)}", *([f"{diane()} case {int(look)}"] if look else []),
                 *([f"{diane()} episode {int(episode)} --json"] if episode else [])],
    })
    return asked(item, att)


def asked(item: dict, att: dict | None) -> dict:
    """The operator's own rules in an item (src/diane/attention.py): `asked` (the rules that asked for it: id, mode,
    why), `expected` (it had said this would happen), `held` (how many like it the pace held back before it)."""
    if att:
        item.update({"asked": att.get("asked") or [], "expected": bool(att.get("expected")),
                     "held": int(att.get("held") or 0)})
        if att.get("asked"):
            item["why"] = why("asked", [item["why"]["rule"]] if item.get("why") else None)
    return item


def site_event_item(feed: str, ev: dict, info: dict | None, att: dict | None = None,
                    now: float | None = None) -> dict:
    """What a feed of the site's own reported (src/diane/sitetools.py): another eye than Diane's cameras. `text` is
    the feed's line, `data` what its source gave; nothing is asked."""
    now = time.time() if now is None else now
    item = _base("site_event", ev["camera"], info, ev["t"])
    item.update({"feed": feed, "what": ev["what"], "moment": ev["moment"], "text": ev["text"], "data": ev["data"],
                 "seconds_ago": round(max(0.0, now - ev["t"]), 1), "needs_answer": False, "answer": [],
                 "why": why("site_feed"), "more": [f"{diane()} now",
                                                   f"{diane()} {'states' if feed == 'states' else 'site'}"]})
    pic = existing(ev["data"].get("picture"))
    if pic:                                         # one on this machine: a feed may name its own
        item.update({"picture": pic, "picture_small": small(pic)})
    return asked(item, att)


def attention_item(rule: dict, outcome: str, now: float) -> dict:
    """A rule of the operator's whose time is over: a quiet or a pace that held something back (`over`), an
    expectation that did not happen (`missed`). A note; nothing is asked."""
    cams = rule["cameras"]
    item = _base("note", cams[0] if len(cams) == 1 and cams[0] != "*" else None, None, now)
    item.update({"needs_answer": False, "answer": [],
                 "attention": {"id": rule["id"], "mode": rule["mode"], "outcome": outcome, "cameras": cams,
                               "what": rule["what"], "moments": rule["moments"], "held": int(rule["held"] or 0),
                               "last": moment(rule["last"]), "from": moment(rule["t_from"]),
                               "until": moment(rule["t_until"]), "why": rule["why"] or ""},
                 "more": [f"{diane()} now", f"{diane()} hear"]})
    return item


def reminder_item(rule: dict, info: dict | None, outcome: str, there: list[dict], picture, now: float) -> dict:
    """A reminder of the operator's own (`diane remind`): its moment has come, and the local models looked at the
    camera. `reminder.outcome`: there (`there`: what they see, with their confidence), nobody, or unknown (the camera
    or the models gave nothing). A note; nothing is asked."""
    item = _base("note", rule["cameras"][0], info, now)
    item.update({"needs_answer": False, "answer": [],
                 "reminder": {"id": rule["id"], "outcome": outcome, "there": there, "what": rule["what"],
                              "for": moment(rule["t_until"]), "set": moment(rule["t_from"]), "why": rule["why"] or ""},
                 "picture": existing(picture), "picture_small": small(existing(picture)),
                 "more": [f"{sara()} look {quote(rule['cameras'][0])}", f"{diane()} now"]})
    return item


def message_item(who: str, where: str, mention: bool, text: str, files: list[str] | None, voice: bool,
                 to: str | None, ask: int | None = None) -> dict:
    """A message in Diane's chat (route "chat"), answered with `diane say --answer ASK` (one answer: a second, or
    one after the chat model answered in its place, is refused)."""
    item = _base("message", None, None, time.time())
    needs = bool(to) and (mention or not where)
    item.update({"from": who, "where": where or "private", "mention": bool(mention), "voice": bool(voice),
                 "text": text, "files": [str(Path(f)) for f in files or []], "why": why("chat"),
                 "needs_answer": needs, "ask": ask if needs else None,
                 "answer": ([f'{diane()} say --answer {ask} "..."'] if needs and ask else
                            [f'{diane()} say --to {quote(to)} "..."'] if to else [])})
    return item


# ---------------------------------------------------------------------- the transport

def held(now: float | None = None) -> bool:
    """Whether the agent is better not woken now: what it runs on cannot be reached (src/diane/outage.py keeps
    DATA/outage.json fresh meanwhile). An item that wakes it then costs it a turn that fails, and an agent whose turn
    failed listens no more."""
    try:
        return (time.time() if now is None else now) - (config.DATA / OUTAGE).stat().st_mtime < OUTAGE_FRESH_S
    except OSError:
        return False


def listening() -> bool:
    """A `diane wait` runs now, or ended lately (its agent is at an item and will wait again)."""
    from .read import lock_held
    if lock_held(WAIT_LOCK):
        return True
    try:
        return time.time() - (config.DATA / WAIT_BEAT).stat().st_mtime < LISTEN_GRACE_S
    except OSError:
        return False


class Wake:
    """The outside agent, seen from the watcher: like session.Session, it takes items (submit) and may be alive (a
    wake command is there, or `diane wait` listens); busy while it holds an item with `diane take`; no context to
    compact. Every item is kept whole in DATA/items before anybody is woken, and named in its row of asks."""
    wants_episodes = True

    def __init__(self, s: config.Settings | None = None, popen=subprocess.Popen):
        self.s = s or config.current()
        self.popen = popen
        self.q: queue.Queue[dict] = queue.Queue()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.episodes: dict[int, dict] = {}     # episode -> the last wake about it: id, severity, what, urgent
        self.cameras: dict[str, float] = {}     # camera -> when its last wake went
        self.recall()

    # -- the command
    def argv(self) -> list[str] | str:
        """The command as Popen takes it without a shell: a list as written (its program found like Claude
        Code's); a string split as a POSIX shell would, or on Windows handed to Windows whole (its own rules)."""
        c = self.s.session_wake
        if isinstance(c, list):
            parts = [os.path.expanduser(str(x)) for x in c]
        elif os.name == "nt":
            return str(c)
        else:
            parts = [os.path.expanduser(x) for x in shlex.split(str(c))]
        if parts:
            parts[0] = session.find_tool(parts[0]) or parts[0]
        return parts

    def program(self) -> str | None:
        c = self.s.session_wake
        if not c:
            return None
        if isinstance(c, list):
            first = str(c[0]) if c else ""
        else:
            try:
                first = shlex.split(str(c), posix=os.name != "nt")[0].strip('"')
            except (ValueError, IndexError):
                return None
        return session.find_tool(first)

    def alive(self) -> bool:
        return self.program() is not None or (bool(self.s.session_listen) and listening())

    def ledger(self):
        if getattr(self, "_ledger", None) is None:
            from .ledger import Ledger
            self._ledger = Ledger()
        return self._ledger

    def busy(self) -> bool:
        try:
            return asks.taken_now(self.ledger())
        except Exception:
            return False

    def keep_item(self, obj: dict) -> None:
        """The item whole in DATA/items/<id>.json (0600, in a 0700 folder) and its row of asks: the look's or the
        message's, or a row of its own for a word that asks nothing. `diane wait` and a wake command hand on its
        path; the file stays ITEMS_KEEP_S."""
        led = self.ledger()
        if obj.get("kind") == "second_look" and obj.get("look_id"):
            aid = asks.open_(led, "look", asks.key_look(obj["look_id"]), look=int(obj["look_id"]))[0]
        elif obj.get("ask"):
            aid = int(obj["ask"])
        else:
            aid = asks.open_(led, "word")[0]
        d = config.DATA / ITEMS
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        path = d / f"{aid}-{obj['id']}.json"           # the row's number first: unique whoever made the item
        obj["file"] = str(path)
        tmp = d / f".{aid}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
        led.update("asks", aid, item=obj["id"], path=str(path))
        obj["_ask"] = aid
        if next(_seq) % 50 == 0:
            old = time.time() - ITEMS_KEEP_S
            for f in d.glob("*.json"):
                try:
                    if f.stat().st_mtime < old:
                        f.unlink()
                except OSError:
                    pass

    def maybe_compact(self, now: float | None = None) -> bool:
        return False

    # -- items in
    def submit(self, line: str, item=None, limit: int | None = 1500) -> bool:
        """Hand the agent one item (made now from `item`, a dict or a function that makes it; a bare line becomes a
        note). False when the command is not there: the caller does it the one-shot way. limit: where `text` is cut
        (None: whole, `diane session send`)."""
        if not self.alive():
            return False
        obj = item() if callable(item) else item
        if obj is None:
            obj = {**_base("note", None, None, time.time()), "needs_answer": False, "answer": []}
        obj["id"] = f"w{int(time.time())}-{next(_seq)}"
        obj["text"] = session.one_line(line, limit)
        obj["skill"] = skill()
        self.remember(obj)
        self.keep_item(obj)
        if self.program() is None or (self.s.session_listen and listening()):
            obj.pop("_ask", None)
            return True                         # `diane wait` hands it on; the wake command is for when nobody listens
        self.q.put(obj)
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.work, name="wake", daemon=True)
                self.thread.start()
        return True

    def previous(self, episode_id) -> dict | None:
        """The last wake about an episode (id, severity, what, urgent), or None."""
        if not episode_id:
            return None
        with self.lock:
            return self.episodes.get(int(episode_id))

    def changed(self, episode_id, severity: int, what, urgent: bool) -> str | None:
        """What changed since the last wake about an episode ("severity 2 → 3", "now: person, vehicle", "now
        urgent"), or None."""
        prev = self.previous(episode_id)
        if prev is None:
            return None
        out = []
        if int(severity) != int(prev.get("severity") or 0):
            out.append(f"severity {prev.get('severity')} → {int(severity)}")
        now = sorted(set(what or []))
        if now and now != sorted(prev.get("what") or []):
            out.append("now " + ", ".join(now))
        if urgent and not prev.get("urgent"):
            out.append("now urgent")
        return "; ".join(out) or None

    def decided(self, episode_id, severity: int) -> None:
        """A second look was recorded: its severity is what the agent knows of the episode now."""
        if not episode_id:
            return
        with self.lock:
            if int(episode_id) in self.episodes:
                self.episodes[int(episode_id)]["severity"] = int(severity)

    def since(self, camera: str) -> float | None:
        with self.lock:
            return self.cameras.get(camera)

    def remember(self, obj: dict) -> None:
        with self.lock:
            if obj.get("camera"):
                self.cameras[obj["camera"]] = time.time()
            eid = obj.get("episode_id")
            if eid and obj["kind"] in THREAD:
                prev = self.episodes.get(int(eid)) or {}
                what = obj.get("verdict", {}).get("what") if obj["kind"] == "second_look" else None
                self.episodes[int(eid)] = {
                    "id": obj["id"], "severity": int(obj.get("severity") or 0),
                    "what": sorted(set(prev.get("what") or []) | ({what} if what else set()) |
                                   set(obj.get("_what") or [])),
                    "urgent": bool(obj.get("urgent")) or bool(prev.get("urgent"))}
            obj.pop("_what", None)

    def recall(self) -> None:
        """The wakes of the last two days, from DATA/wakes.jsonl: a restart forgets no episode's thread."""
        try:
            lines = (config.DATA / WAKES).read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        old = time.time() - RECALL_S
        for ln in lines[-5000:]:
            try:
                r = json.loads(ln)
                if float(r.get("t") or 0) < old:
                    continue
                if r.get("camera"):
                    self.cameras[r["camera"]] = float(r["t"])
                if r.get("episode_id") and r.get("kind") in THREAD:
                    self.episodes[int(r["episode_id"])] = {"id": r["id"], "severity": int(r.get("severity") or 0),
                                                           "what": list(r.get("what_classes") or []),
                                                           "urgent": bool(r.get("urgent"))}
            except (ValueError, TypeError, KeyError):
                continue

    # -- the runs
    def work(self) -> None:
        while True:
            try:
                obj = self.q.get(timeout=60)
            except queue.Empty:
                return                          # submit() starts another when something comes
            while held():                # the agent hangs on a line that is away: woken when it is back
                time.sleep(2)
            try:
                self.run(obj)
            except Exception as e:
                log.exception("wake %s: %s", obj.get("id"), e)
            finally:
                self.q.task_done()

    def flush(self, timeout: float = 30.0) -> bool:
        """Wait until every item handed in has been run (tests, a clean stop)."""
        t0 = time.time()
        while self.q.unfinished_tasks and time.time() - t0 < timeout:
            time.sleep(0.02)
        return not self.q.unfinished_tasks

    def env(self) -> dict:
        """This process's environment, without what a Claude Code session leaves in it (a wake that starts an
        agent's own one-shot command must not take itself for that session's child)."""
        return {k: v for k, v in os.environ.items() if not session._INHERITED.match(k)}

    def run(self, obj: dict) -> dict:
        """One run of the wake command with obj on its standard input. Its output is not read (a wake that starts
        something longer leaves it running when it exits); its error output's last line goes to the log. A run that
        fails (or says by its exit code that nobody is there) leaves its look or message to the fallback at once,
        unless `diane wait` listens."""
        aid = obj.pop("_ask", None)
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        rec = {"t": time.time(), "id": obj["id"], "kind": obj["kind"], "camera": obj.get("camera"),
               "episode_id": obj.get("episode_id"), "look_id": obj.get("look_id"), "severity": obj.get("severity"),
               "urgent": obj.get("urgent"), "update_of": obj.get("update_of")}
        with self.lock:
            prev = self.episodes.get(int(obj["episode_id"])) if obj.get("episode_id") else None
        if prev and prev.get("id") == obj["id"]:
            rec["what_classes"] = prev.get("what")
        timeout = float(self.s.session_wake_timeout_s)
        t0 = time.time()
        with tempfile.TemporaryFile() as err:
            kw = {"creationflags": _NO_WINDOW | _NEW_GROUP} if os.name == "nt" else {"start_new_session": True}
            try:
                p = self.popen(self.argv(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err,
                               env=self.env(), **kw)
            except OSError as e:
                rec.update(ok=False, error=f"cannot start: {e}")
                log.warning("wake %s (%s): cannot start the wake command: %s", obj["id"], obj["kind"], e)
                return self.keep(rec, t0, aid)
            try:
                p.stdin.write(data)
                p.stdin.close()
            except OSError:
                pass                            # it did not read: its exit code says the rest
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                self.kill(p)
                rec.update(ok=False, error=f"timeout after {timeout:.0f} s")
                log.warning("wake %s (%s): still running after %.0f s: ended", obj["id"], obj["kind"], timeout)
                return self.keep(rec, t0, aid)
            rec.update(ok=p.returncode == 0, exit=p.returncode)
            if p.returncode:
                err.seek(0)
                last = [ln for ln in err.read()[-4000:].decode("utf-8", "replace").splitlines() if ln.strip()][-1:]
                rec["error"] = session.one_line(last[0], 300) if last else f"exit {p.returncode}"
                log.warning("wake %s (%s): the wake command failed (exit %s): %s", obj["id"], obj["kind"],
                            p.returncode, rec["error"])
            else:
                log.info("wake %s (%s%s) handed over in %.1f s", obj["id"], obj["kind"],
                         f", look {obj['look_id']}" if obj.get("look_id") else
                         f", episode {obj['episode_id']}" if obj.get("episode_id") else "", time.time() - t0)
        return self.keep(rec, t0, aid)

    @staticmethod
    def kill(p) -> None:
        """End a wake that hangs, and what it started in its process group."""
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=30)
            else:
                os.killpg(p.pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            try:
                p.kill()
            except OSError:
                pass
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            pass

    def keep(self, rec: dict, t0: float, aid: int | None = None) -> dict:
        if not rec.get("ok") and aid and not (self.s.session_listen and listening()):
            try:
                r = asks.get(self.ledger(), aid)
                if r is not None and r["kind"] in ("look", "message", "end") and r["done"] is None:
                    asks.set_due(self.ledger(), aid, time.time())
            except Exception as e:
                log.warning("wake: %s", e)
        rec["seconds"] = round(time.time() - t0, 2)
        try:
            config.DATA.mkdir(parents=True, exist_ok=True)
            with open(config.DATA / WAKES, "a", encoding="utf-8") as f:
                f.write(json.dumps({k: v for k, v in rec.items() if v is not None}, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("wake: %s: %s", WAKES, e)
        return rec
