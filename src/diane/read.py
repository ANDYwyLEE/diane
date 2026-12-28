"""What Diane knows, read without touching it: the data behind `diane status`, `last`, `episodes`, `episode`,
`policy` and `rules` with --json, and behind the tools of `diane mcp` (src/diane/mcp.py). One function per question,
each returning plain data; the command's --json prints it and the tool returns it.

Read-only for real: the ledger is opened by SQLite as read-only (`mode=ro`), and as immutable where no writer has it
open (no -wal beside it: `mode=ro` alone would create -wal and -shm files there and leave them); nothing here makes a
folder or a file, takes a lock, or calls a model or Sara. It works while `diane run` writes the ledger (a reader of a
WAL database neither waits for the writer nor holds it up) and in a data folder that has no ledger yet.

The replies follow Sara's: {"ok": true, ...} or {"ok": false, "error": CODE, "message": a sentence, "hint": ...};
a camera is `camera` (Sara's id), a moment is {"t": seconds since 1970, "time": local text}, and `utc_offset`
("+01:00") is the offset of that local time from UTC now. Picture paths are
absolute; one written in the ledger before the data folder moved is given where the file is now (read.placed)."""
from __future__ import annotations

import functools
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from . import config

ERRORS = ("bad_parameter", "not_found", "no_ledger", "ledger_unreadable")
LIMITS = {"episodes": (20, 200), "looks": (20, 100), "episode_looks": 30,    # (default, most); looks in one episode
          "sent": (10, 200)}
SECOND_LOOK_PURPOSES = ("verify", "episode", "review")


class Failed(Exception):
    """A question that cannot be answered: its reply (failure())."""
    def __init__(self, reply):
        super().__init__(reply["message"])
        self.reply = reply


def failure(code: str, message: str, hint: str | None = None, **facts) -> dict:
    if code not in ERRORS:
        raise ValueError(f"not an error code: {code}")
    return {"ok": False, "error": code, "message": message, "hint": hint, **facts}


# ---------------------------------------------------------------------- moments (as Sara writes them)

def stamp(t: float) -> str:
    """2026-12-12 02:13:20.4: a moment on this computer's clock, to the tenth of a second (rounded down)."""
    whole = math.floor(float(t) * 10) / 10
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(whole)) + f".{int(round(whole * 10)) % 10}"


def utc_offset() -> str:
    """The offset of this computer's local time from UTC now: "+01:00", "-05:30"."""
    off = time.localtime().tm_gmtoff
    return f"{'-' if off < 0 else '+'}{abs(off) // 3600:02d}:{abs(off) % 3600 // 60:02d}"


def answer(question):
    """A reply of the question with the clock's `utc_offset` beside its moments."""
    @functools.wraps(question)
    def asked(*args, **kwargs) -> dict:
        return {**question(*args, **kwargs), "utc_offset": utc_offset()}
    return asked


def moment(t) -> dict | None:
    """{"t": seconds since 1970, "time": its local text}; None stays None."""
    if t is None:
        return None
    t = math.ceil(float(t) * 1000 - 0.001) / 1000
    return {"t": t, "time": stamp(t)}


WHEN_TEXT = ("`now`, a time ago (`-30m`, `-2h`, `-3d`), a time of day today (`14:03`), `2026-12-12 02:13:20`, or "
             "seconds since 1970")


def when(text, name: str = "since") -> float:
    """A WHEN (WHEN_TEXT) -> seconds since 1970; Failed(bad_parameter) when it is none."""
    if isinstance(text, bool):
        text = None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text or "").strip()
    if s == "now":
        return time.time()
    m = re.fullmatch(r"-(\d+(?:\.\d+)?)([smhd])", s)
    if m:
        return time.time() - float(m[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]]
    try:
        return float(s)
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?", s)
    if m:
        lt = time.localtime()
        sec = float(m[3] or 0)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(m[1]), int(m[2]), int(sec), 0, 0, -1)) + sec % 1
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(s, fmt))
        except ValueError:
            pass
    raise Failed(failure("bad_parameter", f"`{name}` is {WHEN_TEXT}; not {s[:40]!r}."))


def day_window(day) -> tuple[float, float, str]:
    """A day (YYYY-MM-DD, `today`, `yesterday`; None: today) -> its local midnight, the next one, its name."""
    s = str(day or "today").strip()
    if s in ("today", "yesterday"):
        lt = time.localtime(time.time() - (86400 if s == "yesterday" else 0))
        s = time.strftime("%Y-%m-%d", lt)
    try:
        lt = time.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise Failed(failure("bad_parameter", f"`day` is YYYY-MM-DD, today or yesterday; not {s[:40]!r}.")) from None
    t0 = time.mktime(lt)
    t1 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1))   # (a day of 23 or 25 hours)
    return t0, t1, s


def bounded(value, name: str, default: int, most: int, least: int = 1) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) and not (isinstance(value, str) and value.isdigit()):
        raise Failed(failure("bad_parameter", f"`{name}` is a whole number from {least} to {most}."))
    value = int(value)
    if not least <= value <= most:
        raise Failed(failure("bad_parameter", f"`{name}` is from {least} to {most}; not {value}."))
    return value


# ---------------------------------------------------------------------- the ledger, read-only

def ledger_path() -> Path:
    return config.DATA / "ledger.sqlite3"


def connect(path: Path | None = None) -> sqlite3.Connection | None:
    """The ledger opened read-only, or None when there is none yet. With a writer at work (-wal and -shm beside
    it) SQLite's read-only mode reads what the writer committed; with none, the file alone is read as immutable,
    so that no -wal or -shm file is made beside it. A writer that starts meanwhile writes into a new -wal, not
    the file, so a reading of a few milliseconds stays whole."""
    p = Path(path or ledger_path())
    if not p.is_file():
        return None
    p = p.resolve()
    live = all(p.with_name(p.name + x).exists() for x in ("-wal", "-shm"))
    try:
        db = sqlite3.connect(p.as_uri() + ("?mode=ro" if live else "?mode=ro&immutable=1"), uri=True, timeout=5,
                             check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except sqlite3.Error as e:
        raise Failed(failure("ledger_unreadable", f"Diane's ledger cannot be read now ({e}).")) from None
    return db


class Reader:
    """One read-only look at the ledger (a connection for the time of one question)."""
    def __init__(self, path: Path | None = None):
        self.db = connect(path)
        self._cols: dict[str, set[str]] = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.close()

    def cols(self, table: str) -> set[str]:
        if table not in self._cols:
            self._cols[table] = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")} if self.db else set()
        return self._cols[table]

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        try:
            return self.db.execute(sql, args).fetchall()
        except sqlite3.Error as e:
            raise Failed(failure("ledger_unreadable", f"Diane's ledger cannot be read now ({e}).")) from None


NO_LEDGER = ("Diane has recorded nothing yet: there is no ledger in her data folder (`diane run` makes it with the "
             "first event).")


def lock_held(name: str) -> bool:
    """Is DATA/name (run.lock: `diane run`; session.lock: the session's host) held by a running Diane? Never
    creates the file. On Linux it reads /proc/locks (no lock taken); elsewhere it tries a shared lock and gives it
    back at once (a `diane run` starting in that instant waits for it: config.hold asks for half a second)."""
    p = config.DATA / name
    try:
        st = p.stat()
    except OSError:
        return False
    try:
        with open("/proc/locks", encoding="ascii", errors="replace") as f:
            mine = f":{st.st_ino}"
            dev = (f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}{mine}",
                   f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}{mine}")
            for line in f:
                parts = line.split()
                if "FLOCK" in parts and any(x in dev for x in parts):
                    return True
            return False
    except OSError:
        pass
    try:
        f = open(p, "rb")
    except OSError:
        return False
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBRLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        f.close()


# ---------------------------------------------------------------------- pictures

ANCHORS = ("pictures", "media", "reports")      # the data folder's own folders that hold what the ledger names


def placed(path) -> str | None:
    """Where a picture the ledger names is now (absolute), or None when it is gone (pruned, or never made). A path
    written before the data folder moved is found under today's data folder by its folder there (pictures/...,
    media/...)."""
    if not path or not isinstance(path, str):
        return None
    p = Path(path)
    if not p.is_absolute():
        p = config.DATA / p
    if p.is_relative_to(config.DATA) and p.is_file():
        return str(p)
    parts = p.parts                                 # today's data folder first, then the place it names
    for i, part in enumerate(parts):
        if part in ANCHORS:
            q = config.DATA.joinpath(*parts[i:])
            if q.is_file():
                return str(q)
    return str(p) if p.is_file() else None


def pictures(named: dict) -> tuple[dict, list]:
    """{name: path} of a row -> ({name: where it is now}, [names recorded but gone])."""
    here, gone = {}, []
    for name, path in named.items():
        if not path or not isinstance(path, str):
            continue
        at = placed(path)
        if at:
            here[name] = at
        else:
            gone.append(name)
    return here, gone


def _json(text, default):
    try:
        v = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return v if isinstance(v, type(default)) else default


# ---------------------------------------------------------------------- looks (first looks, and the second)

def _look(r: dict, second: dict | None) -> dict:
    """A first look: the moment of its event (`from`), what it found, why, its pictures; `unverified` (what the
    local models did not confirm) only where it says something."""
    pics, gone = pictures({"sheet": r.get("sheet"), "zoom": r.get("zoom")})
    out = {"id": r["id"], "camera": r["camera"], "episode": r.get("episode_id"), "from": moment(r.get("t_from")),
           "real": bool(r.get("real")), "what": r.get("what"), "label": r.get("label"), "count": r.get("count"),
           "severity": r.get("severity"), "confidence": r.get("confidence"), "reason": r.get("reason"),
           "pictures": pics}
    if r.get("unverified"):
        out["unverified"] = r["unverified"]
    if r.get("stands_under"):                      # not asked about: the second look at that one holds for it
        out["as_decided_at"] = int(r["stands_under"])
    if gone:
        out["pictures_gone"] = gone
    out["second_look"] = None if second is None else {
        "confirmed": bool(second["confirmed"]), "severity": second["severity"], "label": second["label"],
        "report": second["report"], "notify_now": bool(second["notify_now"]), "at": moment(second["created"])}
    return out


def _seconds(rd: Reader, ids: list[int]) -> dict[int, dict]:
    """The operator's newest second look at each of these first looks."""
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    out = {}
    for r in rd.q(f"SELECT * FROM incidents WHERE verdict_id IN ({marks}) ORDER BY id", ids):
        out[r["verdict_id"]] = dict(r)
    return out


@answer
def looks(camera: str | None = None, since=None, real_only: bool = False, limit=None) -> dict:
    """The newest first looks (`diane last`), oldest first, each with the operator's second look if it took one."""
    try:
        n = bounded(limit, "limit", *LIMITS["looks"])
        t0 = when(since) if since is not None else None
        with Reader() as rd:
            if rd.db is None:
                return {"ok": True, "looks": [], "found": 0, "notes": [NO_LEDGER]}
            where, args = [], []
            if camera:
                where.append("camera=?")
                args.append(str(camera))
            if t0 is not None:
                where.append("t_from>=?")
                args.append(t0)
            if real_only:
                where.append("real=1")
            cond = (" WHERE " + " AND ".join(where)) if where else ""
            found = rd.q(f"SELECT COUNT(*) FROM verdicts{cond}", args)[0][0]
            rows = [dict(r) for r in reversed(rd.q(f"SELECT * FROM verdicts{cond} ORDER BY id DESC LIMIT ?",
                                                   (*args, n)))]
            second = _seconds(rd, [r["id"] for r in rows])
            out = {"ok": True, "looks": [_look(r, second.get(r["id"])) for r in rows], "found": found}
            if found > len(rows):
                out["notes"] = [f"{found - len(rows)} older looks left out (limit {n})."]
            return out
    except Failed as f:
        return f.reply


@answer
def sent(limit=None, since=None) -> dict:
    """What went out to people, as they read it (`diane sent`), oldest first: alerts, digests, answers, on every
    channel, from the notifier's own record (notify-sent.jsonl; messages without a kept text are left out). No chat
    ids."""
    try:
        n = bounded(limit, "limit", *LIMITS["sent"])
        t0 = when(since) if since is not None else 0.0
    except Failed as f:
        return f.reply
    out = []
    try:
        lines = (config.DATA / "notify-sent.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for ln in lines:
        try:
            r = json.loads(ln)
            ref = r.get("ref") or {}
            if not r.get("text") or float(r["t"]) < t0:
                continue
            out.append({"at": moment(r["t"]), "channel": r.get("channel") or None, "text": r["text"],
                        "kind": ref.get("kind"), "camera": ref.get("camera") or None,
                        "episodes": [e for e in [ref.get("episode"), *(ref.get("episodes") or [])] if e]})
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    reply = {"ok": True, "sent": out[-n:], "found": len(out)}
    if len(out) > n:
        reply["notes"] = [f"{len(out) - n} older messages left out (limit {n})."]
    return reply


# ---------------------------------------------------------------------- episodes

def _episode(r: dict, full: bool = False) -> dict:
    media = _json(r.get("media"), {})
    named = {"sheet": r.get("sheet") or media.get("sheet")}
    for k in ("picture", "clip", "timelapse"):
        named[k] = media.get(k)
    pics, gone = pictures(named)
    t0, t1 = r.get("t_start"), r.get("t_last")
    out = {"id": r["id"], "camera": r["camera"], "family": r["family"], "status": r["status"],
           "start": moment(t0), "last": moment(t1),
           "seconds": round(max(0.0, t1 - t0), 1) if t0 is not None and t1 is not None else None,
           "events": r.get("events"), "looks": r.get("looks"), "severity": r.get("severity"),
           "max_count": r.get("max_count"), "label": r.get("label"),
           "labels": dict(Counter(_json(r.get("labels"), {})).most_common(None if full else 3)),
           "report": r.get("report"), "verified": bool(r.get("verified")), "files": pics}
    if gone:
        out["files_gone"] = gone
    if full:
        out.update(seen=_json(r.get("seen"), []), message=r.get("message") or None,
                   notify_now=bool(r.get("notify_now")), told_by=r.get("told_by"),
                   cost_usd=r.get("cost"), closed=moment(r.get("closed")),
                   representative_look=media.get("look") if isinstance(media.get("look"), int) else None)
    return out


FAMILIES = ("real", "false")


@answer
def episodes(day=None, since=None, camera: str | None = None, min_severity=None, family: str | None = None,
             limit=None) -> dict:
    """What happened, one episode a happening: those that began on `day` (default today) or since `since`, the
    newest `limit`, oldest first."""
    try:
        if day is not None and since is not None:
            raise Failed(failure("bad_parameter", "Give `day` or `since`, not both."))
        n = bounded(limit, "limit", *LIMITS["episodes"])
        sev = bounded(min_severity, "min_severity", 0, 3, least=0) if min_severity is not None else None
        if family is not None and family not in FAMILIES:
            raise Failed(failure("bad_parameter", f"`family` is real or false; not {str(family)[:20]!r}."))
        if since is not None:
            t0, t1, named = when(since), None, None
        else:
            t0, t1, named = day_window(day)
        with Reader() as rd:
            out = {"ok": True, "day": named, "from": moment(t0), "to": moment(t1 if t1 is not None else time.time())}
            if rd.db is None:
                return {**out, "episodes": [], "found": 0, "notes": [NO_LEDGER]}
            where, args = ["t_start>=?"], [t0]
            if t1 is not None:
                where.append("t_start<?")
                args.append(t1)
            if camera:
                where.append("camera=?")
                args.append(str(camera))
            if sev is not None:
                where.append("severity>=?")
                args.append(sev)
            if family:
                where.append("family=?")
                args.append(family)
            cond = " WHERE " + " AND ".join(where)
            found = rd.q(f"SELECT COUNT(*) FROM episodes{cond}", args)[0][0]
            rows = reversed(rd.q(f"SELECT * FROM episodes{cond} ORDER BY t_start DESC, id DESC LIMIT ?", (*args, n)))
            out.update(episodes=[_episode(dict(r)) for r in rows], found=found)
            looked = "episode_id" in rd.cols("verdicts")
            for e in out["episodes"]:                # its newest sheet: the episode's own, else its newest look's
                e["picture"] = e["files"].get("sheet") or next(
                    (p for (s,) in (rd.q("SELECT sheet FROM verdicts WHERE episode_id=? AND sheet IS NOT NULL ORDER "
                                         "BY id DESC LIMIT 5", (e["id"],)) if looked else []) if (p := placed(s))), None)
            if found > len(out["episodes"]):
                out["notes"] = [f"{found - len(out['episodes'])} earlier episodes left out (limit {n})."]
            return out
    except Failed as f:
        return f.reply


@answer
def episode(episode_id) -> dict:
    """One episode: its fields, its first looks (with the second looks) and the picture that shows it."""
    try:
        if isinstance(episode_id, bool) or not isinstance(episode_id, int) and not str(episode_id).isdigit():
            raise Failed(failure("bad_parameter", "`id` is an episode's number (`id` in diane_episodes)."))
        eid = int(episode_id)
        with Reader() as rd:
            if rd.db is None:
                raise Failed(failure("no_ledger", NO_LEDGER))
            rows = rd.q("SELECT * FROM episodes WHERE id=?", (eid,))
            if not rows:
                raise Failed(failure("not_found", f"There is no episode {eid}.",
                                     hint="diane_episodes lists them, with their ids."))
            ep = _episode(dict(rows[0]), full=True)
            vs = []
            if "episode_id" in rd.cols("verdicts"):
                vs = [dict(r) for r in rd.q("SELECT * FROM verdicts WHERE episode_id=? ORDER BY id", (eid,))]
            most = LIMITS["episode_looks"]
            shown = vs if len(vs) <= most else vs[:most // 2] + vs[-(most - most // 2):]
            second = _seconds(rd, [v["id"] for v in shown])
            out = {"ok": True, "episode": ep, "looks": [_look(v, second.get(v["id"])) for v in shown],
                   "looks_found": len(vs)}
            for lk, v in zip(out["looks"], shown):      # the word on it since (diane label), where there is one
                lab = rd.q("SELECT * FROM labels WHERE event_id=? ORDER BY created DESC LIMIT 1", (v["event_id"],)) \
                    if v.get("event_id") and rd.cols("labels") else []
                if lab:
                    lk["labelled"] = {"right": bool(lab[0]["right"]), "what": lab[0]["what"],
                                      "severity": lab[0]["severity"], "text": lab[0]["text"],
                                      "at": moment(lab[0]["created"])}
            if len(vs) > len(shown):
                out["notes"] = [f"{len(vs) - len(shown)} looks in the middle of the episode left out (the first "
                                f"{most // 2} and the last {most - most // 2} are here); diane_looks with its camera "
                                f"and `since` gives them."]
            pic, kind = None, None
            for k in ("sheet", "picture"):
                if ep["files"].get(k):
                    pic, kind = ep["files"][k], k
                    break
            if pic is None:                         # a short or open episode: its looks' own pictures
                for lk in reversed(out["looks"]):
                    for k in ("sheet", "zoom"):
                        if lk["pictures"].get(k):
                            pic, kind = lk["pictures"][k], f"look {lk['id']} {k}"
                            break
                    if pic:
                        break
            out["picture"] = pic
            out["picture_kind"] = kind
            return out
    except Failed as f:
        return f.reply


# ---------------------------------------------------------------------- status

NOW_MINUTES = (30, 720)       # what ended lately: default, most
USUAL_DAYS = 14               # how far back "usual at this hour" looks
USUAL_AHEAD_S = 3600.0        # and how far ahead of now's time of day


def _kinds(rd: Reader, eid) -> list[str]:
    if "episode_id" not in rd.cols("verdicts"):
        return []
    return [r[0] for r in rd.q("SELECT DISTINCT what FROM verdicts WHERE episode_id=? AND real=1 AND what IS NOT NULL",
                               (eid,))]


def _newest_label(rd: Reader, r: dict) -> str | None:
    """An open episode's line: its newest real look's label (the episode's own label comes at its end)."""
    if r.get("label"):
        return r["label"]
    if "episode_id" in rd.cols("verdicts"):
        v = rd.q("SELECT label FROM verdicts WHERE episode_id=? AND real=1 ORDER BY id DESC LIMIT 1", (r["id"],))
        if v:
            return v[0][0]
    return next(iter(Counter(_json(r.get("labels"), {})).most_common(1)), (None,))[0]


def usual(rd: Reader, now: float, ahead: float = USUAL_AHEAD_S, days: int = USUAL_DAYS, back: float = 0.0,
          camera: str | None = None) -> list[dict]:
    """What usually begins in the time of day from `back` before now to `ahead` after: for each camera and kind of
    thing, on how many of the last `days` days (that the ledger has) a real episode with it began in that window,
    when (the middle one's time of day) and for how long (the middle one). Today is left out: it is what is being
    foretold. With `camera`, that camera alone and a first entry {"of_days": N} that says how many days are known
    even when nothing was ever seen."""
    lt = time.localtime(now)
    today = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    since = today - days * 86400
    first = rd.q("SELECT MIN(t_start) FROM episodes WHERE t_start>=?", (since,))[0][0]
    if first is None or "episode_id" not in rd.cols("verdicts"):
        return []
    known = max(1, min(days, int((today - first) // 86400) + (1 if first < today else 0)))
    lo, hi = now - today - back, now - today + ahead
    seen: dict[tuple[str, str], dict] = {}
    for eid, cam, t0, t1 in rd.q("SELECT id, camera, t_start, t_last FROM episodes WHERE family='real' AND t_start>=? "
                                 "AND t_start<?" + (" AND camera=?" if camera else ""),
                                 (since, today, camera) if camera else (since, today)):
        d0 = time.localtime(t0)
        at = t0 - time.mktime((d0.tm_year, d0.tm_mon, d0.tm_mday, 0, 0, 0, 0, 0, -1))
        if not (lo <= at < hi or lo <= at + 86400 < hi or lo <= at - 86400 < hi):
            continue
        for kind in _kinds(rd, eid):
            s = seen.setdefault((cam, kind), {"days": set(), "at": [], "seconds": []})
            s["days"].add((d0.tm_year, d0.tm_yday))
            s["at"].append(at)
            s["seconds"].append(max(0.0, (t1 or t0) - t0))
    out = []
    for (cam, kind), s in seen.items():
        at = sorted(s["at"])[len(s["at"]) // 2]
        out.append({"camera": cam, "what": kind, "days": len(s["days"]), "of_days": known, "episodes": len(s["at"]),
                    "usually_at": f"{int(at // 3600):02d}:{int(at % 3600 // 60):02d}",
                    "usually_seconds": round(sorted(s["seconds"])[len(s["seconds"]) // 2], 1)})
    out = sorted(out, key=lambda u: (-u["days"], u["usually_at"], u["camera"]))
    return [{"of_days": known}, *out] if camera else out


def usual_here(camera: str, what: str, now: float | None = None, around: float = 1800.0) -> dict | None:
    """How usual this kind of thing is at this camera at this time of day (half an hour either side): {"days",
    "of_days", "usually_at", "usually_seconds"}; days 0 when it was never seen then. None when the ledger knows no
    earlier day."""
    with Reader() as rd:
        if rd.db is None:
            return None
        got = usual(rd, time.time() if now is None else now, around, back=around, camera=camera)
    if not got:
        return None
    return next(({k: u[k] for k in ("days", "of_days", "usually_at", "usually_seconds")} for u in got[1:]
                 if u["what"] == what), {"days": 0, "of_days": got[0]["of_days"]})


@answer
def now(minutes=None) -> dict:
    """The situation now, in one reply: what goes on (`going_on`: the open real episodes of every camera: since
    when, what kinds of thing, the newest look's label, how long ago its last motion), what ended in the last
    `minutes` (`ended`, default 30), what usually begins within the next hour at this time of day (`usual`, from the
    ledger's last 14 days), what the operator's agent hears (`hearing`: the site's first-word rules that name
    it, and the rules it set itself with diane hear, quiet and expect), what the site's feeds told in the last
    `minutes` (`site_events`: other eyes than Diane's cameras, at most the newest 30), and the site's own tools
    (`site_tools`: what this place can do beyond watching, run with diane site NAME), and the doors and other things
    whose state she reads (`states`: diane states)."""
    from . import attention
    try:
        n = bounded(minutes, "minutes", *NOW_MINUTES)
    except Failed as f:
        return f.reply
    t = time.time()
    out = {"ok": True, "now": moment(t), "going_on": [], "ended": [], "usual": [], "hearing": {"site": [], "own": []},
           "site_events": [], "site_tools": [], "states": []}
    try:
        from . import states
        out["states"] = [{**{k: x.get(k) for k in ("name", "camera", "state", "sure", "now", "line")},
                          "since": moment(x.get("since"))} for x in states.all_told()]
    except Exception:
        pass
    try:
        from . import sitetools
        out["site_tools"] = [{"name": k, "about": v["about"]} for k, v in sorted(sitetools.tools().items())]
    except Exception:
        pass
    try:
        for r in config.current().notify.get("first_word") or []:
            ch = r.get("channels")
            if isinstance(r, dict) and ch and "operator" in ([ch] if isinstance(ch, str) else ch):
                out["hearing"]["site"].append({k: r[k] for k in ("cameras", "what", "hours") if r.get(k)})
    except Exception:
        pass
    with Reader() as rd:
        if rd.db is None:
            return {**out, "notes": [NO_LEDGER]}
        for r in rd.q("SELECT * FROM episodes WHERE family='real' AND status='open' ORDER BY t_start"):
            r = dict(r)
            out["going_on"].append({
                "id": r["id"], "camera": r["camera"], "since": moment(r["t_start"]),
                "minutes": round((t - r["t_start"]) / 60, 1), "last_motion_s": round(max(0.0, t - r["t_last"])),
                "what": _kinds(rd, r["id"]), "label": _newest_label(rd, r), "events": r.get("events"),
                "looks": r.get("looks"), "severity": r.get("severity")})
        for r in rd.q("SELECT * FROM episodes WHERE family='real' AND status='closed' AND t_last>=? ORDER BY t_last",
                      (t - n * 60,)):
            r = dict(r)
            out["ended"].append({
                "id": r["id"], "camera": r["camera"], "from": moment(r["t_start"]), "to": moment(r["t_last"]),
                "minutes": round((r["t_last"] - r["t_start"]) / 60, 1), "ago_minutes": round((t - r["t_last"]) / 60, 1),
                "what": _kinds(rd, r["id"]), "label": _newest_label(rd, r), "severity": r.get("severity")})
        out["usual"] = usual(rd, t)
        if rd.cols("site_events"):
            rows = rd.q("SELECT * FROM site_events WHERE t>=? ORDER BY t DESC, id DESC LIMIT 30", (t - n * 60,))
            out["site_events"] = [{"feed": r["feed"], "camera": r["camera"], "what": r["what"], "moment": r["moment"],
                                   "at": moment(r["t"]), "ago_minutes": round((t - r["t"]) / 60, 1),
                                   "text": r["text"], "told": bool(r["told"])} for r in reversed(rows)]
        if rd.cols("attention"):
            for r in rd.q("SELECT * FROM attention WHERE ended IS NULL AND (t_until IS NULL OR t_until>?) ORDER BY id",
                          (t,)):
                a = attention.row(r)
                out["hearing"]["own"].append({
                    "id": a["id"], "mode": a["mode"], "cameras": a["cameras"], "what": a["what"],
                    "moments": a["moments"], "every_s": a["every"], "follow": a["follow"],
                    "back_after_s": a.get("gap"), "from": moment(a["t_from"]),
                    "until": moment(a["t_until"]), "held": a["held"], "why": a["why"] or "",
                    "words": attention.words(a)})
    return out


@answer
def status() -> dict:
    """Today: is Diane running, events by status, looks and real ones per camera, episodes, second looks, money,
    which cameras she watches."""
    try:
        s = config.current()
        t0, _, day = day_window(None)
        out = {"ok": True, "day": day, "data": str(config.DATA),
               "running": {"watcher": lock_held("run.lock"), "session": lock_held("session.lock")},
               "watched": [c for c in s.cameras if c not in s.skip] if s.cameras else "all",  # [watch] cameras, or all
               "skipped": list(s.skip)}                    # [watch] skip: never looked at, also within "all"
        try:                                                         # looks wait (src/diane/outage.py)
            since = json.loads((config.DATA / "outage.json").read_text(encoding="utf-8")).get("since")
            out["observer_away"] = {"since": moment(since)}
        except (OSError, ValueError, AttributeError):
            pass
        with Reader() as rd:
            if rd.db is None:
                return {**out, "events": {}, "cameras": [], "episodes": {"real": 0, "false": 0, "open": 0}, "second_looks": 0,
                        "spend": {"usd": 0.0, "budget_usd": s.budget_usd_per_day}, "notes": [NO_LEDGER]}
            out["events"] = {r["status"]: r["n"] for r in rd.q(
                "SELECT status, COUNT(*) n FROM events WHERE received>? GROUP BY status ORDER BY n DESC", (t0,))}
            looked = {r["camera"]: (r["n"], r["r"] or 0) for r in rd.q(
                "SELECT camera, COUNT(*) n, SUM(real) r FROM verdicts WHERE created>? GROUP BY camera", (t0,))}
            evs = {r["camera"]: r["n"] for r in rd.q(
                "SELECT camera, COUNT(*) n FROM events WHERE received>? AND status<>'same' GROUP BY camera", (t0,))}
            cams = sorted(set(looked) | set(evs), key=lambda c: (-looked.get(c, (0, 0))[0], -evs.get(c, 0), c))
            out["cameras"] = [{"camera": c, "events": evs.get(c, 0), "looks": looked.get(c, (0, 0))[0],
                               "real": looked.get(c, (0, 0))[1]} for c in cams]
            eps = Counter()
            for r in rd.q("SELECT family, status, COUNT(*) n FROM episodes WHERE t_start>=? GROUP BY 1, 2", (t0,)):
                eps[r["family"]] += r["n"]
                if r["status"] == "open":
                    eps["open"] += r["n"]
            out["episodes"] = {k: eps.get(k, 0) for k in ("real", "false", "open")}
            out["second_looks"] = rd.q("SELECT COUNT(*) FROM incidents WHERE created>?", (t0,))[0][0]
            by = {r["model"]: round(r["c"] or 0, 4) for r in rd.q(
                "SELECT model, SUM(cost) c FROM spend WHERE day=? GROUP BY model ORDER BY c DESC", (day,))}
            out["spend"] = {"usd": round(sum(by.values()), 4), "budget_usd": s.budget_usd_per_day, "by_model": by}
        try:
            q = json.loads((config.DATA / "quota.json").read_text(encoding="utf-8"))
            out["subscription"] = {"fullest_window": q.get("used"), "at": moment(q.get("at")),
                                   "calls": q.get("calls"), "list_usd": q.get("list_usd")}
        except (OSError, ValueError, AttributeError):
            pass
        return out
    except Failed as f:
        return f.reply


# ---------------------------------------------------------------------- policy and rules

@answer
def policy(camera: str | None = None) -> dict:
    """A camera's policy and the owner's notes about it (and about every camera); without a camera, each camera
    in short."""
    from .policy import CAMERA_DEFAULT, Policy, owner_all, owner_over
    try:
        p = Policy.load()
        notes = owner_all()
    except (OSError, ValueError) as e:
        return failure("ledger_unreadable", f"Diane's policy or the owner's notes cannot be read now ({e}).")

    def listed(cam):
        return [{k: n.get(k) for k in ("since", "text", "until") if k != "until" or n.get(k)}
                for n in notes.get(cam, []) if isinstance(n, dict) and not owner_over(n)]

    if camera:
        cam = str(camera)
        s = config.current()
        return {"ok": True, "camera": cam, "set": cam in p.data.get("cameras", {}), "policy": p.camera(cam),
                "still_model": s.still_model(cam)[1] if s.vision else None,     # which detector sees its stills
                "owner_notes": listed(cam), "owner_notes_all_cameras": listed("*")}
    cams = sorted(set(p.data.get("cameras", {})) | {c for c in notes if c != "*"})
    short = []
    for cam in cams:
        c = p.camera(cam)
        changed = sorted(k for k in CAMERA_DEFAULT if c.get(k) != CAMERA_DEFAULT[k])
        short.append({"camera": cam, "ignore": len(c["ignore"]), "watch": len(c["watch"]),
                      "vision_gate": c["vision_gate"], "max_per_10min": c["max_per_10min"],
                      "instructions": bool(c["instructions"]), "own_severity": bool(c["severity"]),
                      "changed": changed, "owner_notes": len(listed(cam))})
    return {"ok": True, "version": p.data.get("version"), "cameras": short,
            "owner_notes_all_cameras": listed("*")}


@answer
def rules() -> dict:
    """How a second look and a message are weighed: the operator's instructions, the message rule, the site's
    words, and the session's way to answer (what `diane rules` prints)."""
    from .operator import MESSAGE_RULE, VERIFY_SYSTEM
    from .policy import site_orders
    from .commands import DECIDE_SYNTAX
    parts = {"second_look": VERIFY_SYSTEM.strip(), "messages": MESSAGE_RULE.strip(), "site": site_orders().strip(),
             "answer": "In Diane's session, the second look's answer is given with: " + DECIDE_SYNTAX}
    return {"ok": True, **parts, "text": "\n\n".join(parts.values())}
