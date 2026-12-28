"""A site's feeds: other eyes than Diane's cameras, told to the operator as they happen (src/diane/sitetools.py)."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    (tmp_path / "data").mkdir()
    return tmp_path


def diane_cmd(*args):
    return subprocess.run([sys.executable, "-m", "diane", *args], capture_output=True, text=True, timeout=60)


def site(tmp_path, feed_py: str, more: str = "") -> Path:
    from diane import config
    folder = tmp_path / "my-site"
    folder.mkdir(exist_ok=True)
    (folder / "feed.py").write_text(feed_py, encoding="utf-8")
    (folder / "site.toml").write_text(
        f'[feeds.gate]\nrun = [{json.dumps(sys.executable)}, "-u", "feed.py"]\n'
        f'about = "the gate\'s own detector"\ncamera = "drive"\n{more}', encoding="utf-8")
    (config.DATA / "diane.toml").write_text(f"[site]\ntools = {json.dumps(str(folder))}\n", encoding="utf-8")
    import importlib
    importlib.reload(config)
    return folder


def test_a_line_of_a_feed_is_an_event_or_a_heartbeat():
    from diane import sitetools
    spec = {"camera": "drive"}
    ev = sitetools.feed_event("gate", spec, json.dumps({"text": " a car\ncame in ", "what": "vehicle", "t": 100.5,
                                                        "id": 17, "data": {"direction": "in"}}), now=200.0)
    assert ev == {"id": "17", "t": 100.5, "camera": "drive", "what": "vehicle", "moment": "start",
                  "text": "a car came in", "data": {"direction": "in"}}
    ev = sitetools.feed_event("gate", {}, '{"text": "x", "what": "tractor", "moment": "end", "camera": "yard", '
                                          '"t": "soon", "data": 3}', now=200.0)
    assert ev == {"id": None, "t": 200.0, "camera": "yard", "what": "other", "moment": "end", "text": "x", "data": {}}
    assert sitetools.feed_event("gate", {}, '{"text": "x"}', now=1.0)["camera"] == "gate"
    assert sitetools.feed_event("gate", spec, '{"hb": true}') is None
    for bad in ("hello", "[1, 2]", "17"):
        with pytest.raises(ValueError):
            sitetools.feed_event("gate", spec, bad)


def test_a_feeds_program_is_followed_started_again_and_ended_with_diane(tmp_path):
    """The program runs for as long as Diane runs: its lines come as events, lines that are none are passed over,
    it finds the moment of the newest event Diane holds, it is started again when it ends, and it ends with Diane."""
    from diane import sitetools
    runs = tmp_path / "runs.txt"
    site(tmp_path, f'''import json, os, sys, time
open({str(runs)!r}, "a").write(" ".join(os.environ.get(k, "-") for k in
                                           ("DIANE_FEED", "DIANE_FEED_SINCE", "DIANE_FEED_LAST_ID")) + "\\n")
n = len(open({str(runs)!r}).read().splitlines())
print("starting up, not JSON")
print(json.dumps({{"hb": True}}))
print(json.dumps({{"text": f"a car came in ({{n}})", "what": "vehicle", "id": n, "t": time.time()}}))
if n >= 2:
    time.sleep(60)
''')
    feeds = sitetools.feeds()
    assert feeds == {"gate": {"run": [sys.executable, "-u", "feed.py"], "about": "the gate's own detector",
                              "timeout": 30.0, "camera": "drive", "keep_days": None, "chat": False}}
    got, stop = [], threading.Event()
    t = threading.Thread(target=sitetools.follow_feed, daemon=True, args=(
        "gate", feeds["gate"], stop, got.append, lambda: (got[-1]["t"], got[-1]["id"]) if got else (None, None),
        (0.2, 0.4)))
    t.start()
    for _ in range(100):
        if len(got) >= 2:
            break
        time.sleep(0.1)
    assert [e["text"] for e in got] == ["a car came in (1)", "a car came in (2)"]
    assert got[0]["camera"] == "drive" and got[0]["what"] == "vehicle" and got[0]["id"] == "1"
    lines = runs.read_text().splitlines()
    assert lines[0] == "gate - -" and lines[1] == f"gate {got[0]['t']!r} 1", "the second run knows where the first ended"
    stop.set()
    t.join(10)
    assert not t.is_alive(), "the sleeping program was ended with Diane"


def test_an_event_of_a_feed_is_kept_and_told_unless_the_operator_holds_it_back(tmp_path):
    """The gate's own detector says a car came in: the operator's agent has it at once as an item of its own kind,
    the ledger keeps it, diane now shows it; a quiet of the agent's holds it back, what it expects comes through,
    the same event said again is dropped, old news is kept and not told."""
    from test_core import early_diane
    from diane import attention, read
    d = early_diane()
    items = []

    class Agent:
        def submit(self, line, item=None, limit=1500):
            item["id"] = f"w{len(items) + 1}"
            items.append((line, item))
            return True
    d.first_lock, d.session, d.info = threading.Lock(), Agent(), lambda cam: {"name": "The drive"}
    t = time.time()
    ev = {"id": "a1", "t": t - 2, "camera": "drive", "what": "vehicle", "moment": "start", "text": "a car came in",
          "data": {"direction": "in", "known": True}}
    item = d.site_event("gate", ev, t)
    line, got = items[0]
    assert item is got and line == "[Diane] site event (gate): drive: a car came in (2 s ago). Nothing is asked."
    assert got["kind"] == "site_event" and got["feed"] == "gate" and got["camera"] == "drive"
    assert got["what"] == "vehicle" and got["moment"] == "start" and got["text"] == "a car came in"
    assert got["data"] == {"direction": "in", "known": True} and got["seconds_ago"] == 2.0
    assert got["why"]["rule"] == "site_feed" and got["needs_answer"] is False and got["place"]
    assert d.site_event("gate", ev, t) is None and len(items) == 1, "said again after a break: dropped"
    assert d.feed_last("gate") == (t - 2, "a1") and d.feed_last("bell") == (None, None)

    attention.add(d.ledger, "quiet", ["drive"], t_until=t + 600, why="the delivery is unloading", now=t - 1)
    assert d.site_event("gate", {**ev, "id": "a2", "t": t, "text": "a van came in"}, t) is None
    attention.add(d.ledger, "expect", ["drive"], ["person"], t_until=t + 600, why="the driver walks to the door",
                  now=t - 1)
    d.site_event("gate", {**ev, "id": "a3", "t": t, "what": "person", "text": "a person walks in"}, t)
    assert len(items) == 2 and items[1][1]["expected"] is True
    assert "You expected it: the driver walks to the door." in items[1][0]
    assert d.site_event("gate", {**ev, "id": "a4", "t": t - 3600, "text": "a car went out"}, t) is None, "old news"
    rows = d.ledger.q("SELECT ext_id, told, what FROM site_events ORDER BY id")
    assert [(r["ext_id"], r["told"]) for r in rows] == [("a1", 1), ("a2", 0), ("a3", 1), ("a4", 0)]

    now = read.now(30)
    assert [(e["text"], e["told"]) for e in now["site_events"]] == [
        ("a car came in", True), ("a van came in", False), ("a person walks in", True)]
    out = diane_cmd("now").stdout
    assert "from the site's feeds:" in out and "gate: drive: a van came in (not told)" in out


def test_what_a_feed_says_is_forgotten_after_its_keep_days(tmp_path):
    """The staff's group chat as a feed: its words stay a week. The event's id and time stay, so that it is not told
    again; another feed's events and items stay whole."""
    from diane import config, sitetools
    from diane.ledger import Ledger
    folder = site(tmp_path, "", 'keep_days = 7\n[feeds.bell]\nrun = "bell"\n')
    assert {n: f["keep_days"] for n, f in sitetools.feeds().items()} == {"gate": 7, "bell": None}
    led, now = Ledger(), time.time()
    items = config.DATA / "items"
    items.mkdir()
    for n, (feed, days) in enumerate([("gate", 8), ("gate", 6), ("bell", 8)]):
        led.insert("site_events", feed=feed, ext_id=f"e{n}", t=now - days * 86400, camera="drive", what="other",
                   moment="start", text=f"unmistakable words {n}", data='{"from": "somebody"}', told=1, created=now)
        f = items / f"{n}-w.json"
        f.write_text(json.dumps({"feed": feed, "text": "words"}), encoding="utf-8")
        os.utime(f, (now - days * 86400,) * 2)
    (items / "9-broken.json").write_text("[1", encoding="utf-8")
    os.utime(items / "9-broken.json", (1e9, 1e9))
    assert sitetools.forget(led, now) == 1 and sitetools.forget(led, now) == 0
    rows = led.q("SELECT ext_id, text, data FROM site_events ORDER BY id")
    assert [(r["ext_id"], r["text"], r["data"] == "{}") for r in rows] == [
        ("e0", "", True), ("e1", "unmistakable words 1", False), ("e2", "unmistakable words 2", False)]
    assert sorted(f.name for f in items.glob("*.json")) == ["1-w.json", "2-w.json", "9-broken.json"]
    led.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw = (config.DATA / "ledger.sqlite3").read_bytes()
    assert b"unmistakable words 0" not in raw and b"unmistakable words 1" in raw, "gone from the file too"
    for bad in ("0", "-1", '"week"', "true"):
        (folder / "site.toml").write_text(f'[feeds.gate]\nrun = "x"\nkeep_days = {bad}\n', encoding="utf-8")
        with pytest.raises(ValueError, match="keep_days"):
            sitetools.feeds()


def test_diane_site_names_the_feeds_and_a_running_diane_follows_them(tmp_path):
    from test_core import early_diane
    site(tmp_path, 'import json, time\nprint(json.dumps({"text": "the bell rang", "id": 1}))\ntime.sleep(60)\n')
    out = diane_cmd("site").stdout
    assert "its feeds (other eyes than the cameras" in out and "  gate (camera drive): the gate's own detector" in out
    assert json.loads(diane_cmd("site", "--json").stdout)["feeds"] == [
        {"name": "gate", "about": "the gate's own detector", "camera": "drive"}]
    from diane import config
    d = early_diane((config.DATA / "diane.toml").read_text(encoding="utf-8"))
    d.first_lock, d.info = threading.Lock(), lambda cam: {}
    d.session = type("A", (), {"submit": lambda self, line, item=None, limit=1500: True})()
    threads = d.feed_threads()
    assert [t.name for t in threads] == ["feed-gate"]
    for t in threads:
        t.start()
    for _ in range(100):
        if d.ledger.q("SELECT 1 FROM site_events"):
            break
        time.sleep(0.1)
    d.stop.set()
    for t in threads:
        t.join(10)
    (row,) = d.ledger.q("SELECT * FROM site_events")
    assert (row["feed"], row["camera"], row["what"], row["text"], row["told"]) == (
        "gate", "drive", "other", "the bell rang", 1)
    assert not threads[0].is_alive()


def test_what_the_site_knows_at_that_moment_comes_in_the_item(tmp_path, caplog):
    """The first site's operator switches a room's lamp on a first word when it is dark: before each switch it read
    by hand whether it is dark and the room's lamps (three reads, 10 to 17 s to the switch). A context of the site
    puts that into the item: a program run when the item is made, never on a timer."""
    import logging
    from test_core import early_diane
    from diane import config, sitetools, wake
    room = ('import json, sys, time\ncam = sys.argv[-1]\n'
            'if "slow" in sys.argv: time.sleep(5)\n'
            'if "broken" in sys.argv:\n    print("Permission denied")\n    sys.exit(255)\n'
            'print(json.dumps({"dark": True, "lamps": {"lamp1": "off"}, "asked_for": cam}))\n')
    py = json.dumps(sys.executable)
    folder = site(tmp_path, "", more=(
        f'[context.room]\nrun = [{py}, "room.py"]\nabout = "dark or not, and the room\'s lamps"\n'
        f'cameras = ["drive", "door"]\n'
        f'[context.slow]\nrun = [{py}, "room.py", "slow"]\ncameras = ["door"]\nitems = ["first_word"]\ntimeout = 0.3\n'
        f'[context.broken]\nrun = [{py}, "room.py", "broken"]\ncameras = ["door"]\nitems = ["first_word"]\n'))
    (folder / "room.py").write_text(room, encoding="utf-8")
    known = sitetools.contexts()
    assert known["room"] == {"run": [sys.executable, "room.py"], "about": "dark or not, and the room's lamps",
                             "timeout": 5.0, "camera": "room", "cameras": ["drive", "door"],
                             "items": ["first_word", "site_event"]}
    assert known["slow"]["timeout"] == 0.3 and known["slow"]["items"] == ["first_word"]
    said = {"dark": True, "lamps": {"lamp1": "off"}, "asked_for": "drive"}
    assert sitetools.context("drive", "site_event") == {"room": said}
    assert sitetools.context("yard", "first_word") == {} and sitetools.context("drive", "episode") == {}
    assert sitetools.context("door", "site_event") == {"room": {**said, "asked_for": "door"}}, "by kind of item"
    assert sitetools.context("door", "first_word") == {
        "room": {**said, "asked_for": "door"}, "slow": {"error": "it did not answer in 0.3 s"},
        "broken": {"error": "it printed no JSON object (exit 255)"}}, "the item goes all the same"
    kept = [json.loads(x) for x in (config.DATA / "site-tools.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(k["tool"], k["args"], k["exit"]) for k in kept] == [
        ("context.room", ["drive"], 0), ("context.room", ["door"], 0), ("context.room", ["door"], 0),
        ("context.slow", ["door"], 124), ("context.broken", ["door"], 255)]

    # in the item and its line: a site event, a first word; not in what follows a first word, not without an agent
    d = early_diane((config.DATA / "diane.toml").read_text(encoding="utf-8"))
    items = []

    class Agent:
        def submit(self, line, item=None, limit=1500):
            items.append((line, item))
            return True
    d.first_lock, d.session, d.info = threading.Lock(), Agent(), lambda cam: {"name": "The drive"}
    t = time.time()
    d.site_event("gate", {"id": "a1", "t": t - 2, "camera": "drive", "what": "vehicle", "moment": "start",
                          "text": "a car came in", "data": {}}, t)
    line, item = items[0]
    assert item["site"] == {"room": said}
    assert line == ('[Diane] site event (gate): drive: a car came in (2 s ago). Nothing is asked. Site room: '
                    '{"dark": true, "lamps": {"lamp1": "off"}, "asked_for": "drive"}.')
    first = wake.first_item("drive", {}, t, "person", "local models", 5.5, None, 7)
    d.first_to_agent("first word: drive: a person, just now.", first)
    assert items[1][1]["site"] == {"room": said} and items[1][0].endswith('"asked_for": "drive"}.')
    n = len((config.DATA / "site-tools.jsonl").read_text(encoding="utf-8").splitlines())
    d.first_to_agent("the observer's word", wake.first_item("drive", {}, t, "person", "observer", 11.0, None, 7,
                                                           update_of="w1"))
    d.first_to_agent("your quiet is over", {"kind": "attention", "camera": "drive"})
    d.session = None
    assert d.first_to_agent("nobody hears it", wake.first_item("drive", {}, t, "person", "local models", 5.5, None,
                                                               7)) is None
    assert "site" not in items[2][1] and "site" not in items[3][1] and len(items) == 4
    assert len((config.DATA / "site-tools.jsonl").read_text(encoding="utf-8").splitlines()) == n, "none was run"

    # diane site names them; a table without cameras is said, and no item waits for it
    out = diane_cmd("site").stdout
    assert "its contexts (what the site knows at the moment of an item" in out
    assert "  room (first_word, site_event of drive, door): dark or not, and the room's lamps" in out
    assert json.loads(diane_cmd("site", "--json").stdout)["contexts"][1] == {
        "name": "room", "about": "dark or not, and the room's lamps", "cameras": ["drive", "door"],
        "items": ["first_word", "site_event"]}
    (folder / "site.toml").write_text(f'[context.room]\nrun = [{py}, "room.py"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="needs cameras"):
        sitetools.contexts()
    with caplog.at_level(logging.WARNING, logger="diane"):
        assert sitetools.context("drive", "first_word") == {}
    assert "the site's contexts:" in caplog.text
