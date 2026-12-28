"""A site's own tools: commands that belong to one place alone (its lights through the house's own controller, its
door bell, its heating), kept in a folder outside Diane's repository and run through `diane site`.

Diane's code is the same everywhere and public; what one site can do beyond watching is that site's own and stays
on its machine. The folder ([site] tools in the settings; default DATA/site) holds `site.toml`:

    [tools.switch]
    run = ["python3", "switch.py"]      # a program and its first arguments; a relative path is inside the folder
    about = "a light or plug of the house: switch DEVICE on|off [--for 10m] --why TEXT"
    timeout = 20                        # seconds (default 30)

`diane site` lists the tools with their `about`; `diane site NAME ARGS...` runs one in that folder with the
arguments, passes its output and exit code on, and keeps one line in DATA/site-tools.jsonl (when, which tool, its
arguments, the exit code, how long it took): what a site's tool was asked to do can be read afterwards. Diane knows
nothing of what a tool does; the operator's agent decides when to use one, by the owner's standing orders.

A site also has other eyes than its cameras (a detector of its own at the gate, a door bell, an alarm panel). A
**feed** brings what they see to Diane as it happens:

    [feeds.gate]
    run = ["python3", "gate_feed.py"]   # a program that runs for as long as Diane runs
    about = "the gate's own detector: vehicles and people with their direction"
    camera = "gate"                     # the camera its events belong to (default: the feed's name)
    keep_days = 7                       # what its events say is forgotten after so many days (default: kept)
    chat = true                         # who answers questions (the chat, asked aloud) knows its last day (default: not)

`diane run` starts the program in the site's folder and reads its output, one JSON object per line:

    {"text": "a car came in", "what": "vehicle", "t": 1766275200.5, "id": "a17", "moment": "start", "data": {...}}

`text` is the line the operator reads (an object without it is a heartbeat and is passed over); `what` one of person,
vehicle, animal, bird, cat_or_dog, other (default other); `t` the moment in seconds (default: now); `id` the event's
own name at its source (one the ledger already holds from this feed is dropped: a feed may say a thing again after
a break); `camera` and `moment` (start or end) as above; `data` whatever a later reader needs. The program finds
the newest event Diane holds from it in the environment (`DIANE_FEED_SINCE`: its moment in seconds;
`DIANE_FEED_LAST_ID`: its id; absent when there is none), so that it can ask its source for what came after. When the program ends, Diane starts it again
after a pause that grows from 5 s to 5 min.

Each event is kept in the ledger (`site_events`) and told to the operator's agent at once as an item of kind
`site_event` (docs/WAKE.md), unless a rule of the agent's own holds it back (`diane quiet`, a pace) or it is older
than ten minutes; what the agent expects (`diane expect`) comes through. `diane now` shows the last ones. A feed
that brings people's words or names has a `keep_days`: after it the event's text and data are taken out of the
ledger (when it was and its id stay, so that it is not told again) and its item's file is deleted. What the agent
has read stays in the agent's own conversation record, and in the backups the machine makes: those are not Diane's.

What the agent does with an item often depends on something only the site knows at that moment (is it dark, is the
room's lamp on). A **context** puts it into the item, so that the agent does not have to ask first:

    [context.room]
    run = ["python3", "room.py"]        # run with the camera as its last argument; prints one JSON object
    about = "whether it is dark outside, and the room's lamps"
    cameras = ["door", "hall"]          # the cameras whose items get it
    items = ["first_word"]              # of these kinds (default: first_word and site_event)
    timeout = 5                         # seconds (default 5): the item waits no longer for it

When a first word or a site event of one of these cameras is made for the agent, the program is run and its object
goes into the item (`site`: {"room": {...}}) and its line. One that fails, takes too long or prints something else
is said in its place (`{"error": "..."}`); the item goes all the same. Each run is a line in DATA/site-tools.jsonl
(`context.room`). Diane runs it only then: never on a timer."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
import tomllib
from pathlib import Path

from . import config

log = logging.getLogger("diane.site")
LOG = "site-tools.jsonl"
TIMEOUT_S = 30.0
CONTEXT_TIMEOUT_S = 5.0         # a context's program: the item waits no longer for it
CONTEXT_ITEMS = ("first_word", "site_event")    # the kinds of item a context can go into
CONTEXT_MAX = 2000              # characters of a context's answer; a longer one is not put into the item
FEED_KINDS = ("person", "vehicle", "animal", "bird", "cat_or_dog", "other")     # attention.KINDS
FEED_PAUSE = (5.0, 300.0)       # between two runs of a feed's program: at first, at most
FEED_LONG_S = 60.0              # a run that lasted this long was a good one: the pause is small again


def folder() -> Path:
    told = getattr(config.current(), "site_tools", "")
    return Path(told).expanduser() if told else config.DATA / "site"


def _tables(key: str) -> dict[str, dict]:
    f = folder() / "site.toml"
    if not f.is_file():
        return {}
    try:
        raw = tomllib.loads(f.read_text(encoding="utf-8")).get(key) or {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{f}: {e}") from e
    out = {}
    for name, t in raw.items():
        run = t.get("run") if isinstance(t, dict) else None
        run = [run] if isinstance(run, str) else run
        if not run or not all(isinstance(x, str) for x in run):
            raise ValueError(f"{f}: [{key}.{name}] needs run = [\"program\", \"argument\", ...]")
        out[str(name)] = {"run": list(run), "about": str(t.get("about") or "").strip(),
                          "timeout": float(t.get("timeout") or (CONTEXT_TIMEOUT_S if key == "context" else TIMEOUT_S)),
                          "camera": str(t.get("camera") or name)}
        if key == "feeds":
            keep = t.get("keep_days")
            if keep is not None and (isinstance(keep, bool) or not isinstance(keep, (int, float)) or keep <= 0):
                raise ValueError(f"{f}: [feeds.{name}] keep_days is a number of days above 0")
            if not isinstance(t.get("chat", False), bool):
                raise ValueError(f"{f}: [feeds.{name}] chat is true or false")
            out[str(name)].update(keep_days=keep, chat=t.get("chat", False))
        if key == "context":
            cams, items = t.get("cameras") or [], t.get("items") or list(CONTEXT_ITEMS)
            if (not isinstance(cams, list) or not cams or not isinstance(items, list)
                    or not all(isinstance(x, str) for x in [*cams, *items]) or set(items) - set(CONTEXT_ITEMS)):
                raise ValueError(f"{f}: [context.{name}] needs cameras = [\"id\", ...]; items is a list of "
                                 f"{', '.join(CONTEXT_ITEMS)}")
            out[str(name)].update(cameras=list(cams), items=list(items))
    return out


def tools() -> dict[str, dict]:
    """The site's tools by name: {"run": [...], "about": "...", "timeout": seconds}; {} when the site has none. A
    file that cannot be read raises ValueError with the reason."""
    return _tables("tools")


def feeds() -> dict[str, dict]:
    """The site's feeds by name: {"run": [...], "about": "...", "camera": "..."}; {} when the site has none."""
    return _tables("feeds")


def contexts() -> dict[str, dict]:
    """The site's contexts by name: {"run": [...], "about": "...", "cameras": [...], "items": [...], "timeout": s};
    {} when the site has none."""
    return _tables("context")


def context(camera: str, kind: str) -> dict[str, dict]:
    """What the site's contexts say for an item of this kind at this camera, now: {name: the program's object}.
    A program that cannot say it has {"error": "..."} in its place. {} when no context is for such an item (or the
    site's file cannot be read: said in the log)."""
    try:
        known = contexts()
    except ValueError as e:
        log.warning("the site's contexts: %s", e)
        return {}
    out = {}
    for name, c in known.items():
        if camera not in c["cameras"] or kind not in c["items"]:
            continue
        t0, text = time.time(), ""
        try:
            r = subprocess.run([*c["run"], camera], cwd=folder(), capture_output=True, text=True,
                               timeout=c["timeout"], stdin=subprocess.DEVNULL)
            code, text = r.returncode, r.stdout.strip()
        except subprocess.TimeoutExpired:
            code = 124
        except OSError:
            code = 127
        _keep(f"context.{name}", [camera], code, t0)
        try:
            o = json.loads(text) if 0 < len(text) <= CONTEXT_MAX else None
        except ValueError:
            o = None
        out[name] = o if isinstance(o, dict) else {"error": (
            f"it did not answer in {c['timeout']:g} s" if code == 124 else "its program is not there" if code == 127
            else f"its answer is longer than {CONTEXT_MAX} characters" if len(text) > CONTEXT_MAX
            else f"it printed no JSON object (exit {code})")}
    return out


def forget(ledger, now: float | None = None) -> int:
    """What the events of a feed with `keep_days` say, once they are older than that: their text and data out of the
    ledger, their items' files deleted. How many events were emptied. ValueError when the site's file cannot be read."""
    now, n = time.time() if now is None else now, 0
    for name, spec in feeds().items():
        if spec["keep_days"] is None:
            continue
        limit = now - spec["keep_days"] * 86400
        with ledger.lock:
            ledger.db.execute("PRAGMA secure_delete=ON")        # (the freed bytes are overwritten in the file too)
            n += ledger.db.execute("UPDATE site_events SET text='', data='{}' WHERE feed=? AND t<? AND "
                                   "(text<>'' OR data<>'{}')", (name, limit)).rowcount
        for f in (config.DATA / "items").glob("*.json"):
            try:
                if f.stat().st_mtime < limit and json.loads(f.read_text(encoding="utf-8")).get("feed") == name:
                    f.unlink()
            except (OSError, ValueError, AttributeError):
                pass
    if n:
        log.info("%d events of the site's feeds forgotten (keep_days)", n)
    return n


def _keep(name: str, args: list[str], code: int, t0: float) -> None:
    """One line in DATA/site-tools.jsonl: when, which tool or context, its arguments, the exit code, how long."""
    try:
        config.DATA.mkdir(parents=True, exist_ok=True)
        fd = os.open(config.DATA / LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(t0, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)),
                                "tool": name, "args": list(args), "exit": code,
                                "seconds": round(time.time() - t0, 2)}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def feed_event(name: str, spec: dict, line: str, now: float | None = None) -> dict | None:
    """One line of a feed as an event {"id", "t", "camera", "what", "moment", "text", "data"}; None for a heartbeat
    (an object without text). ValueError for a line that is no JSON object."""
    try:
        o = json.loads(line)
    except ValueError:
        raise ValueError("not JSON") from None
    if not isinstance(o, dict):
        raise ValueError("not a JSON object")
    text = " ".join(str(o.get("text") or "").split())
    if not text:
        return None
    now = time.time() if now is None else now
    try:
        t = float(o["t"]) if o.get("t") is not None else now
    except (TypeError, ValueError):
        t = now
    return {"id": None if o.get("id") is None else str(o["id"])[:200], "t": t,
            "camera": str(o.get("camera") or spec.get("camera") or name),
            "what": o["what"] if o.get("what") in FEED_KINDS else "other",
            "moment": "end" if o.get("moment") == "end" else "start", "text": text[:500],
            "data": o["data"] if isinstance(o.get("data"), dict) else {}}


def follow_feed(name: str, spec: dict, stop: threading.Event, on_event, last=lambda: (None, None),
                pause: tuple[float, float] = FEED_PAUSE) -> None:
    """A feed's program, run for as long as `stop` is not set: each event of its output goes to on_event(event);
    when it ends it is started again after a pause that grows (and is small again after a run of a minute).
    last(): (moment, id) of the newest event held from this feed, each None when there is none."""
    current: list = [None]

    def end():
        stop.wait()
        p = current[0]
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
    threading.Thread(target=end, name=f"feed-{name}-end", daemon=True).start()
    wait = pause[0]
    while not stop.is_set():
        t0, bad, got = time.time(), 0, 0
        env = {**os.environ, "DIANE_FEED": name}
        env.pop("DIANE_FEED_SINCE", None)
        env.pop("DIANE_FEED_LAST_ID", None)
        try:
            s, ext = last()
            if s is not None:
                env["DIANE_FEED_SINCE"] = repr(float(s))
            if ext is not None:
                env["DIANE_FEED_LAST_ID"] = str(ext)
            proc = subprocess.Popen(spec["run"], cwd=folder(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace", env=env)
        except Exception as e:
            log.warning("feed %s: its program cannot be started: %s", name, e)
            proc = None
        code = None
        if proc is not None:
            current[0] = proc
            if stop.is_set():
                end()
            log.info("feed %s: its program runs", name)
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = feed_event(name, spec, line)
                except ValueError:
                    bad += 1
                    continue
                if ev is None:
                    continue
                got += 1
                try:
                    on_event(ev)
                except Exception as e:
                    log.exception("feed %s: an event could not be taken: %s", name, e)
            code = proc.wait()
            current[0] = None
        if stop.is_set():
            return
        ran = time.time() - t0
        if ran >= FEED_LONG_S:
            wait = pause[0]
        log.warning("feed %s: its program ended (exit %s) after %.0f s, %d events%s; again in %.0f s", name, code, ran,
                    got, f", {bad} lines that were no JSON" if bad else "", wait)
        stop.wait(wait)
        wait = min(pause[1], wait * 2)


def none_because() -> str:
    """Why the site has no tools, in a few words: no file, or a file that names none yet."""
    f = folder() / "site.toml"
    return f"{f} names none yet" if f.is_file() else f"no site.toml in {folder()}"


def run(name: str, args: list[str]) -> int:
    """One tool with these arguments, in the site's folder; its output goes where ours goes. The exit code (124: it
    did not end in its time; 127: its program is not there)."""
    known = tools()
    if name not in known:
        raise ValueError(f"this site has no tool {name!r}" + (f": it has {', '.join(sorted(known))}" if known
                                                               else f" ({none_because()})"))
    t, t0 = known[name], time.time()
    try:
        code = subprocess.run([*t["run"], *args], cwd=folder(), timeout=t["timeout"]).returncode
    except subprocess.TimeoutExpired:
        code = 124
    except OSError:
        code = 127
    _keep(name, args, code, t0)
    return code
