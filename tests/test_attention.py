"""What the operator's agent hears, as it sets it itself: diane hear, quiet, expect (src/diane/attention.py)."""
import json
import os
import subprocess
import sys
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


def ledger():
    from diane.ledger import Ledger
    return Ledger()


def test_spans_and_moments():
    from diane import attention
    assert [attention.span(x) for x in ("90s", "40m", "2h", "1d", " 1.5 h ")] == [90, 2400, 7200, 86400, 5400]
    with pytest.raises(ValueError, match="a number and a unit"):
        attention.span("10")
    noon = time.mktime(time.strptime("2026-12-21 12:00", "%Y-%m-%d %H:%M"))
    assert attention.moment("16:00", noon) == noon + 4 * 3600
    assert attention.moment("08:00", noon) == noon + 20 * 3600, "the next time the clock shows it"
    assert attention.moment("2026-12-22 08:00", noon) == noon + 20 * 3600
    assert attention.moment("40m", noon) == noon + 2400


def test_a_rule_says_what_is_wrong_in_words():
    from diane import attention
    led = ledger()
    for kw, text in ((dict(cameras=[]), "name a camera"), (dict(cameras=["a"], what=["cat"]), "kinds are person"),
                     (dict(cameras=["a"], moments=["middle"]), "moments are"),
                     (dict(cameras=["a"], follow="perhaps"), "follow is one of"),
                     (dict(cameras=["a"], t_until=time.time() - 5), "not after its beginning")):
        with pytest.raises(ValueError, match=text):
            attention.add(led, "hear", **kw)
    with pytest.raises(ValueError, match="needs its time"):
        attention.add(led, "expect", ["a"])
    assert attention.listing(led) == []


def test_the_operator_turns_its_own_attention():
    """The owner (2026-12-21): when too much goes to Diane, she must be able to set the pace by the situation; and
    what matters is knowing the situation: guests at table will leave, a car that came in brings a person to the
    reception, the mallards come about now."""
    from diane import attention
    led = ledger()
    att = attention.Attention(led)
    t = time.time()
    # nothing of its own: the site's rule alone decides
    assert not att.any(t) and not att.wants("door", "person", "start", t)
    assert att.decide("hall", "person", "start", False, t)["tell"] is False
    d = att.decide("hall", "person", "start", True, t)
    assert d == {"tell": True, "asked": [], "expected": False, "held": 0, "follow": "always"}

    # hear: a camera and a kind the settings do not name; the end of its episode too
    r = attention.add(led, "hear", ["pond"], ["bird"], ["start", "end"], why="the mallards' hour", now=t)
    assert att.wants("pond", "bird", "start", t) and att.wants("pond", "bird", "end", t)
    assert not att.wants("pond", "person", "start", t) and not att.wants("door", "bird", "start", t)
    d = att.decide("pond", "bird", "start", False, t)
    assert d["tell"] and d["asked"] == [{"id": r["id"], "mode": "hear", "why": "the mallards' hour"}]
    assert att.decide("pond", "bird", "end", False, t)["tell"]
    attention.drop(led, r["id"], t)
    assert not att.any(t)

    # a pace: at most one per ten minutes from the camera; the others are counted and the count comes with the next
    p = attention.add(led, "hear", ["door"], ["person"], every=600, follow="changes", why="breakfast", now=t)
    assert att.decide("door", "person", "start", True, t + 1) == {
        "tell": True, "asked": [{"id": p["id"], "mode": "hear", "why": "breakfast"}], "expected": False, "held": 0,
        "follow": "changes"}
    assert not att.decide("door", "person", "start", True, t + 100)["tell"]
    assert not att.decide("door", "person", "start", True, t + 500)["tell"]
    d = att.decide("door", "person", "start", True, t + 700)
    assert d["tell"] and d["held"] == 2
    assert att.decide("door", "person", "start", True, t + 1400)["held"] == 0

    # quiet: held back and counted, also what the site's rule sends; an expectation comes through all the same
    q = attention.add(led, "quiet", ["door"], t_until=t + 5000, why="guests at table", now=t + 1500)
    assert not att.decide("door", "person", "start", True, t + 1600)["tell"]
    assert not att.decide("door", "vehicle", "start", True, t + 1700)["tell"]
    e = attention.add(led, "expect", ["door"], ["person"], t_until=t + 2400, why="the car at 08:02", now=t + 1800)
    d = att.decide("door", "person", "start", True, t + 1900)
    assert d["tell"] and d["expected"] and d["asked"] == [{"id": e["id"], "mode": "expect", "why": "the car at 08:02"}]
    assert not att.decide("door", "person", "start", True, t + 2000)["tell"], "it happened: once"
    rows = {r["id"]: r for r in map(attention.row, led.q("SELECT * FROM attention"))}
    assert rows[e["id"]]["outcome"] == "happened" and rows[q["id"]]["held"] == 3

    # by the clock: an expectation that did not happen, a quiet that held something back; a rule that held nothing
    # ends without a word
    m = attention.add(led, "expect", ["gate"], ["vehicle"], ["end"], t_until=t + 2600, why="it will leave",
                      now=t + 2100)
    attention.add(led, "hear", ["yard"], t_until=t + 2600, now=t + 2100)
    assert att.due(t + 2500) == []
    due = att.due(t + 6000)
    assert [(x["rule"]["id"], x["outcome"]) for x in due] == [(q["id"], "over"), (m["id"], "missed")]
    assert due[0]["rule"]["held"] == 3 and att.due(t + 6000) == []
    assert [r["id"] for r in attention.listing(led, t + 6000)] == [p["id"]]
    assert "at most one per 10 min" in attention.words(attention.listing(led, t + 6000)[0])

    # every camera, anything real
    attention.add(led, "hear", ["*"], now=t + 6000)
    assert att.wants("anywhere", "animal", "start", t + 6001) and not att.wants("anywhere", "animal", "end", t + 6001)


def diane_cmd(*args):
    return subprocess.run([sys.executable, "-m", "diane", *args], capture_output=True, text=True, encoding="utf-8")


def test_the_commands_set_list_and_drop_the_rules_and_now_tells_the_situation():
    from diane import attention
    led = ledger()
    assert diane_cmd("hear").stdout.strip() == "you hear: nothing but second looks and the chat"
    out = diane_cmd("hear", "door,stairs", "--what", "person", "--every", "10m", "--follow", "changes", "--why",
                    "breakfast", "service").stdout
    assert out.startswith("1. hear door,stairs; person; start; at most one per 10 min; verdict after a first word: "
                          "changes; from ") and out.strip().endswith("(breakfast service)")
    assert json.loads(diane_cmd("quiet", "door", "--for", "40m", "--json").stdout)["rule"] == 2
    assert json.loads(diane_cmd("expect", "door", "--what", "person", "--within", "10m", "--end", "--json").stdout) == {
        "ok": True, "rule": 3, "words": attention.words(attention.listing(led)[2])}
    rules = attention.listing(led)
    assert [(r["mode"], r["moments"]) for r in rules] == [("hear", ["start"]), ("quiet", ["start", "end"]),
                                                          ("expect", ["end"])]
    assert rules[1]["t_until"] - rules[1]["t_from"] == pytest.approx(2400, abs=1)
    assert diane_cmd("quiet", "door", "--keep-end", "--until", "23:59").returncode == 0
    assert attention.listing(led)[3]["moments"] == ["start"]
    for args, text in ((("hear", "door", "--what", "cat"), "kinds are person"), (("quiet",), "name the camera"),
                       (("quiet", "door", "--for", "10"), "a number and a unit"), (("hear", "--drop", "99"), "no open rule")):
        bad = diane_cmd(*args)
        assert bad.returncode == 1 and text in bad.stderr, args
    assert diane_cmd("hear", "--drop", "2").stdout.startswith("dropped 2. quiet door;")
    assert [r["id"] for r in attention.listing(led)] == [1, 3, 4]

    # the situation: an open real episode, one that ended lately, what usually begins about now, what I hear
    t = time.time()
    ep = led.insert("episodes", camera="door", family="real", status="open", t_start=t - 600, t_last=t - 20, events=7,
                    looks=2, severity=1, max_count=2, created=t - 600)
    led.insert("verdicts", event_id=1, camera="door", model="m", real=1, what="person", label="two guests at table",
               episode_id=ep, created=t - 30)
    old = led.insert("episodes", camera="gate", family="real", status="closed", t_start=t - 900, t_last=t - 840,
                     events=1, looks=1, severity=1, label="a car comes in", created=t - 900, closed=t - 500)
    led.insert("verdicts", event_id=2, camera="gate", model="m", real=1, what="vehicle", episode_id=old, created=t - 880)
    for days in (1, 2, 3):                                   # the same hour on three earlier days: birds at the pond
        e = led.insert("episodes", camera="pond", family="real", status="closed", t_start=t - days * 86400 + 900,
                       t_last=t - days * 86400 + 2400, events=3, looks=1, severity=1, created=t)
        led.insert("verdicts", event_id=3, camera="pond", model="m", real=1, what="bird", episode_id=e, created=t)
    now = json.loads(diane_cmd("now", "--json").stdout)
    assert now["ok"] and [(e["id"], e["camera"], e["what"], e["label"]) for e in now["going_on"]] == [
        (ep, "door", ["person"], "two guests at table")]
    assert 9.9 <= now["going_on"][0]["minutes"] <= 10.5 and 19 <= now["going_on"][0]["last_motion_s"] <= 40
    assert [(e["id"], e["what"], e["label"]) for e in now["ended"]] == [(old, ["vehicle"], "a car comes in")]
    pond = [u for u in now["usual"] if u["camera"] == "pond"]
    if time.localtime(t).tm_yday == time.localtime(t + 900).tm_yday:         # (not across midnight)
        assert pond and pond[0]["what"] == "bird" and pond[0]["days"] == 3 and pond[0]["usually_seconds"] == 1500.0
    assert [r["id"] for r in now["hearing"]["own"]] == [1, 3, 4] and now["hearing"]["site"] == []
    text = diane_cmd("now").stdout
    assert f"  ep{ep} door: since " in text and "person: two guests at table (2 looks)" in text
    assert "ended lately:" in text and "you hear:" in text and "  1. hear door,stairs; person" in text
    assert json.loads(diane_cmd("now", "--minutes", "5", "--json").stdout)["ended"] == []


def test_a_sites_own_tools_live_outside_the_repository_and_run_through_diane_site(tmp_path):
    """What one place can do beyond watching (its lights through the house's own controller) is that site's own: a
    folder on its machine with site.toml, never in Diane's repository. `diane site` lists and runs its tools, and
    every run is kept in a line."""
    from diane import config
    assert "no tools of its own (no site.toml in " in diane_cmd("site").stdout
    site = tmp_path / "my-site"
    site.mkdir()
    (site / "site.toml").write_text("[tools]\n", encoding="utf-8")
    (config.DATA / "diane.toml").write_text(f"[site]\ntools = {json.dumps(str(site))}\n", encoding="utf-8")
    assert f"no tools of its own ({site / 'site.toml'} names none yet)" in diane_cmd("site").stdout
    none = diane_cmd("site", "lamp", "on")
    assert none.returncode == 1 and "this site has no tool 'lamp' (" in none.stderr and "names none yet" in none.stderr
    assert not (config.DATA / "site-tools.jsonl").exists(), "nothing ran, nothing is logged"
    (site / "lamp.py").write_text("import sys\nprint('lamp', *sys.argv[1:])\nsys.exit(3 if 'fail' in sys.argv else 0)\n",
                                  encoding="utf-8")
    (site / "site.toml").write_text(
        f'[tools.lamp]\nrun = [{json.dumps(sys.executable)}, "lamp.py"]\nabout = "the hall lamp: lamp on|off --why TEXT"\n'
        f'[tools.slow]\nrun = [{json.dumps(sys.executable)}, "-c", "import time; time.sleep(5)"]\ntimeout = 0.5\n'
        '[tools.gone]\nrun = "no-such-program-here"\n', encoding="utf-8")
    (config.DATA / "diane.toml").write_text(f"[site]\ntools = {json.dumps(str(site))}\n", encoding="utf-8")
    out = diane_cmd("site").stdout
    assert f"this site's own tools ({site}):" in out and "  diane site lamp: the hall lamp: lamp on|off --why TEXT" in out
    assert [t["name"] for t in json.loads(diane_cmd("site", "--json").stdout)["tools"]] == ["gone", "lamp", "slow"]
    ran = diane_cmd("site", "lamp", "on", "--why", "a guest came down", "--json")
    assert ran.returncode == 0 and ran.stdout.strip() == "lamp on --why a guest came down --json", "its own arguments"
    ran = diane_cmd("site", "lamp", "--since", "-1h", "--limit", "5")
    assert ran.stdout.strip() == "lamp --since -1h --limit 5", "a time ago is the tool's word too, not joined for ours"
    assert diane_cmd("site", "lamp", "fail").returncode == 3
    assert diane_cmd("site", "slow").returncode == 124 and diane_cmd("site", "gone").returncode == 127
    bad = diane_cmd("site", "door")
    assert bad.returncode == 1 and "this site has no tool 'door': it has gone, lamp, slow" in bad.stderr
    log = [json.loads(ln) for ln in (config.DATA / "site-tools.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["tool"], r["exit"]) for r in log] == [("lamp", 0), ("lamp", 0), ("lamp", 3), ("slow", 124), ("gone", 127)]
    assert log[0]["args"] == ["on", "--why", "a guest came down", "--json"] and log[0]["seconds"] < 5
    assert "this site's own tools: diane site gone; diane site lamp (the hall lamp" in diane_cmd("now").stdout
    (site / "site.toml").write_text("[tools.x]\nabout = 'no run'\n", encoding="utf-8")
    bad = diane_cmd("site")
    assert bad.returncode == 1 and "[tools.x] needs run" in bad.stderr


def test_a_rule_for_who_comes_back_and_a_reminder():
    from diane import attention
    led, t = ledger(), time.time()
    att = attention.Attention(led)
    for mode, kw, text in (("hear", dict(moments=["back"]), "--back 2m"), ("quiet", dict(gap=60), "--back 2m"),
                           ("hear", dict(moments=["start", "back"], gap=60, what=["bird"]), "tell person and vehicle"),
                           ("remind", dict(what=["bird"], t_until=t + 9), "tell person and vehicle"),
                           ("remind", {}, "one camera and a moment")):
        with pytest.raises(ValueError, match=text):
            attention.add(led, mode, ["hall"], **kw)
    with pytest.raises(ValueError, match="one camera and a moment"):
        attention.add(led, "remind", ["*"], t_until=t + 9)

    r = attention.add(led, "hear", ["hall"], ["person"], ["start", "back"], gap=120, why="the lamps", now=t)
    assert attention.words(r).startswith("hear hall; person; start; back after 2 min of nobody; from ")
    assert att.back_after("hall", "person", t) == 120 and att.back_after("hall", "vehicle", t) is None
    assert att.back_after("door", "person", t) is None
    assert att.decide("hall", "person", "back", False, t)["asked"] == [{"id": r["id"], "mode": "hear", "why": "the lamps"}]
    attention.add(led, "quiet", ["hall"], t_until=t + 60, now=t)
    assert not att.decide("hall", "person", "back", False, t + 1)["tell"], "quiet holds it back like a first one"
    attention.drop(led, r["id"], t)

    # a reminder is no rule of occurrences; the same one again takes the place of the first; it comes at its moment
    a = attention.add(led, "remind", ["hall"], t_until=t + 540, why="the lamp goes off", now=t)
    assert a["what"] == ["person"] and a["moments"] == ["start"] and "told when one is there; at " in attention.words(a)
    b = attention.add(led, "remind", ["hall"], t_until=t + 700, why="the lamp goes off", now=t + 160)
    other = attention.add(led, "remind", ["hall"], ["vehicle"], ["start", "end"], t_until=t + 700, why="x", now=t)
    assert "told either way" in attention.words(other)
    assert not att.wants("hall", "person", "start", t + 200) and att.back_after("hall", "person", t + 200) is None
    assert att.reminders(t + 600) == []
    assert [x["rule"]["mode"] for x in att.due(t + 710)] == ["quiet"], "a reminder is not over by the clock alone"
    assert [x["id"] for x in att.reminders(t + 701)] == [b["id"], other["id"]] and att.reminders(t + 701) == []
    attention.add(led, "remind", ["hall"], t_until=t + 10, now=t)
    assert att.reminders(t + 10 + attention.REMIND_LATE_S + 1) == [], "the watcher was away for longer: no word"
    assert led.q("SELECT outcome FROM attention WHERE id=?", (a["id"],))[0][0] == "dropped"


def test_the_commands_for_who_comes_back_and_a_reminder():
    from diane import attention
    led = ledger()
    out = json.loads(diane_cmd("hear", "hall", "--what", "person", "--back", "2m", "--why", "the lamps", "--json").stdout)
    assert out["ok"] and "back after 2 min of nobody" in out["words"]
    out = diane_cmd("remind", "hall", "--in", "9m", "--why", "the lamp goes off").stdout
    assert out.startswith("2. remind hall; person; told when one is there; at ") and out.strip().endswith("(the lamp goes off)")
    r = attention.listing(led)[1]
    assert r["t_until"] - r["t_from"] == pytest.approx(540, abs=1)
    assert diane_cmd("remind", "hall", "--at", "23:59", "--what", "vehicle", "--always").returncode == 0
    assert attention.listing(led)[2]["moments"] == ["start", "end"]
    assert diane_cmd("remind", "hall").returncode == 2, "it needs its moment"
    own = json.loads(diane_cmd("now", "--json").stdout)["hearing"]["own"]
    assert [(o["mode"], o["back_after_s"]) for o in own] == [("hear", 120.0), ("remind", None), ("remind", None)]


def test_a_ledger_of_before_gets_the_new_column(data):
    import sqlite3
    from diane import attention
    db = sqlite3.connect(data / "data" / "ledger.sqlite3")
    db.execute("CREATE TABLE attention (id INTEGER PRIMARY KEY, mode TEXT NOT NULL, cameras TEXT NOT NULL, what TEXT NOT "
               "NULL, moments TEXT NOT NULL, every REAL, follow TEXT, t_from REAL NOT NULL, t_until REAL, why TEXT, "
               "created REAL NOT NULL, ended REAL, outcome TEXT, held INTEGER NOT NULL DEFAULT 0, last REAL)")
    db.execute("INSERT INTO attention (mode, cameras, what, moments, t_from, created) VALUES "
               "('hear', '[\"hall\"]', '[\"person\"]', '[\"start\"]', 1, 1)")
    db.commit()
    db.close()
    led = ledger()
    att = attention.Attention(led)
    assert att.wants("hall", "person", "start") and att.back_after("hall", "person") is None
    attention.add(led, "hear", ["hall"], ["person"], ["start", "back"], gap=90)
    assert att.back_after("hall", "person") == 90.0


def judged(d, episode: int, what: str, t_to: float, cam: str = "hall") -> None:
    """The observer called what it was shown of that episode a real one of this kind; that look's time ended at t_to."""
    d.ledger.insert("verdicts", event_id=1, camera=cam, model="m", t_from=t_to - 3, t_to=t_to, real=1, what=what,
                    episode_id=str(episode), created=time.time())


def test_who_comes_back_to_an_empty_room_is_told_and_who_sat_still_is_not(monkeypatch, tmp_path):
    """The first evening of a site's lamp order (2026-12-21): the owner came back to a dark reception twice while its
    episode was still open, and nothing said so."""
    from diane import attention, sara
    from test_core import early_diane
    d = early_diane()
    t = time.time() - 1000
    d.began, d.info = t - 5000, lambda cam: {"name": "Hall"}
    ep = {"id": 7, "family": "real"}
    before, asked, told = [[]], [], []
    monkeypatch.setattr(sara, "look_still", lambda cam, at, path, zoom=None, width=0: asked.append(at))
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, path, model, first=False: before[0]})()
    judged(d, 7, "person", t - 5000)
    d.first_to_agent = lambda line, item: told.append((line, item)) or item

    def look(t_from, t0, t1, conf=0.9, name="person", ep=ep):
        """A look at an event from t_from on whose clip begins 2 s earlier; the person is in it from t0 to t1."""
        tr = {"name": name, "frames": 30, "conf": conf, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True, "t0": t0 - (t_from - 2), "t1": t1 - (t_from - 2)}
        return d.came_back("hall", {"t_from": t_from, "t_to": t1}, {"tracks_all": [tr], "clip_from": t_from - 2,
                                                                    "full": None}, 1, ep)
    assert look(t, t, t + 10) is None and not asked, "the operator asked for nothing"
    assert not d.awaited("hall", t + 500)
    attention.add(d.ledger, "hear", ["hall"], ["person"], ["start", "back"], gap=120, why="the lamps")
    assert not d.awaited("hall", t + 100) and d.awaited("hall", t + 131)
    assert look(t + 60, t + 60, t + 70) is None and not asked, "away for 50 s"
    # the event began with the light, 119 s after they left; they are in the picture 14 s later
    item = look(t + 189, t + 203, t + 215)
    # (the picture 3 s before the event and one every 15 s through the rule's two minutes)
    assert sorted(asked) == pytest.approx([t + 186 - 15 * i for i in range(6, -1, -1)])
    assert item["kind"] == "first_word" and item["back"]["nobody_s"] == 133
    assert (item["back"]["pictures"], item["back"]["seen_in"]) == (7, 0)
    assert item["back"]["last_seen"]["t"] == pytest.approx(t + 70, abs=0.01) and item["episode_id"] == 7
    assert item["asked"][0]["why"] == "the lamps" and item["what"] == "person"
    for _ in range(100):
        if told:
            break
        time.sleep(0.01)
    assert "a person is back" in told[0][0]
    assert "the looks saw none for 133 s, nor did 7 of 7 pictures of the last 107 s" in told[0][0]
    asked.clear()
    # the look at the whole event, longer than the rule's time: they were in it all along
    assert look(t + 189, t + 203, t + 400) is None and not asked
    # seated and still for three minutes, then a move: the picture before it shows them
    before[0] = [{"name": "person", "conf": 0.53, "box": [0, 0, 0.1, 0.1]}]
    assert look(t + 580, t + 580, t + 584) is None and asked
    before[0] = []
    # not surely seen: nobody is told, and they count as there; an episode of false causes, or a first one: not here
    assert look(t + 800, t + 800, t + 805, conf=0.5) is None and not d.awaited("hall", t + 900)
    assert look(t + 990, t + 990, t + 995, ep={"id": 8, "family": "false"}) is None
    assert look(t + 1200, t + 1200, t + 1205, ep=None) is None and len(told) == 1
    # a glimpse of them at the early look of an event that goes on (a door opens) ends no absence: the look again
    # that has them surely tells
    glimpse = {"name": "person", "frames": 3, "conf": 0.6, "first": [0.1, 0.2, 0.1, 0.4], "alive": True,
               "last": [0.1, 0.2, 0.1, 0.4], "moved": 0.0, "t0": 5.0, "t1": 5.2}
    g = {"t_from": t + 1400, "t_to": t + 1404, "going_on": True}
    assert d.came_back("hall", g, {"tracks_all": [glimpse], "clip_from": t + 1398, "full": None}, 1, ep) is None
    assert d.awaited("hall", t + 1404) == {"person"}
    assert look(t + 1400, t + 1410, t + 1416)["back"]["nobody_s"] == 205
    judged(d, 9, "vehicle", t + 1700)
    assert look(t + 1800, t + 1800, t + 1805, ep={"id": 9, "family": "real"}) is None, \
        "the episode's first person is the first word's"


def test_who_comes_back_into_an_open_episode_was_expected(monkeypatch):
    """At the first site (2026-12-29) a person was expected at the reception within ten minutes; the owner came back
    with two guests after three, into an episode still open, and the note said that nobody had appeared."""
    from diane import attention, sara
    from test_core import early_diane
    d = early_diane()
    t = time.time() - 300
    d.began, d.info, d.first_to_agent = t - 5000, lambda cam: {"name": "Hall"}, lambda line, item: item
    monkeypatch.setattr(sara, "look_still", lambda cam, at, path, zoom=None, width=0: None)
    before = [[]]
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, path, model, first=False: before[0]})()
    judged(d, 7, "person", t - 200)

    def look(t_from):
        tr = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True, "t0": 2, "t1": 6}
        return d.came_back("hall", {"t_from": t_from, "t_to": t_from + 4},
                           {"tracks_all": [tr], "clip_from": t_from - 2, "full": None}, 1, {"id": 7, "family": "real"})
    att = d.attention
    assert look(t - 100) is None, "the operator asked for nothing"
    r = attention.add(d.ledger, "expect", ["hall"], ["person"], t_until=time.time() + 600, why="the car")
    end = attention.add(d.ledger, "expect", ["hall"], ["person"], ["end"], t_until=time.time() + 600)
    assert att.back_after("hall", "person") == attention.EXPECT_BACK_S and att.back_after("door", "person") is None
    assert att.back_after("hall", "vehicle") is None
    assert look(t - 60) is None, "away for 36 s"
    before[0] = [{"name": "person", "conf": 0.6, "box": [0, 0, 0.1, 0.1]}]
    assert look(t + 60) is None, "seated all the while: nobody appeared"
    before[0] = []
    item = look(t + 180)
    assert item["back"] and item["expected"] and item["asked"] == [{"id": r["id"], "mode": "expect", "why": "the car"}]
    assert [x["id"] for x in attention.listing(d.ledger)] == [end["id"]] and att.back_after("hall", "person") is None
    assert [x["rule"]["id"] for x in att.due(time.time() + 700)] == [end["id"]], "what happened is not told as missed"

    # beside a rule of its own for who comes back, whose time is longer; quiet holds back no expectation
    attention.add(d.ledger, "hear", ["hall"], ["person"], ["start", "back"], gap=120)
    attention.add(d.ledger, "quiet", ["hall"], t_until=time.time() + 600)
    attention.add(d.ledger, "expect", ["hall"], t_until=time.time() + 600)
    assert att.back_after("hall", "person") == attention.EXPECT_BACK_S
    assert att.decide("hall", "person", "back", False)["expected"] and att.back_after("hall", "person") == 120
    assert not att.decide("hall", "person", "back", False)["tell"]


def test_who_was_there_while_their_event_waited_for_its_look_is_not_back(monkeypatch, tmp_path):
    """A desk by day (2026-12-22): three people stood at it for two minutes, an event that went on and was looked at
    after its end; a new event was looked at first, and "nobody was there for 139 s" was said. The one who had stayed
    sat behind the desk, seen by no model in the picture 3 s before."""
    from diane import attention, sara
    from test_core import early_diane
    d = early_diane()
    t = time.time() - 1000
    d.began, d.info = t - 5000, lambda cam: {"name": "Hall"}
    there, told, asked = [], [], []

    def look_still(cam, at, path, zoom=None, width=0):
        if at < t - 60:
            raise RuntimeError("out of the camera's memory")
        asked.append(at)
        Path(path).write_text(json.dumps([{"name": "person", "conf": 0.9, "box": [0, 0, 0.1, 0.1]}]
                                         if any(a <= at <= b for a, b in there) else []))
    monkeypatch.setattr(sara, "look_still", look_still)
    d.vision = type("V", (), {"enabled": True,
                              "detect": lambda self, path, model, first=False: json.loads(Path(path).read_text())})()
    judged(d, 7, "person", t - 5000)
    d.first_to_agent = lambda line, item: told.append(line) or item
    attention.add(d.ledger, "hear", ["hall"], ["person"], ["start", "back"], gap=120)

    def look(at):
        tr = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True, "t0": 0.0, "t1": 3.0}
        asked.clear()
        return d.came_back("hall", {"t_from": at, "t_to": at + 3}, {"tracks_all": [tr], "clip_from": at, "full": None},
                           1, {"id": 7, "family": "real"})
    d.seen_at[("hall", "person")] = t + 3.0             # the early look at that event; it goes on
    there.append((t, t + 119))
    assert look(t + 139) is None and len(asked) == 8, "they stood there until 20 s before"
    assert d.seen_at[("hall", "person")] == t + 142
    # one picture alone does not say so (a coat on a chair): told, with that
    there[:] = [(t + 235, t + 240)]
    item = look(t + 300)
    assert item["back"]["nobody_s"] == 158 and (item["back"]["pictures"], item["back"]["seen_in"]) == (8, 1)
    # nothing left to ask in Sara's memory: the looks' word alone
    d.seen_at.clear()
    item = look(t - 500)
    assert (item["back"]["pictures"], item["back"]["seen_in"]) == (0, 0) and not asked


def test_who_the_observer_saw_a_moment_ago_is_not_back(monkeypatch):
    """A reception in the evening (2026-12-22): the local models were not sure of the one who came in, so the
    observer's verdict was the episode's first word; of the next event, 6 s later, they were sure, and it was told
    as "back, the looks saw none for 8814 s": the time since Diane's start."""
    from diane import attention, sara
    from test_core import early_diane
    d = early_diane()
    t = time.time() - 1000
    d.began, d.info = t - 8814, lambda cam: {"name": "Hall"}
    asked, told = [], []
    monkeypatch.setattr(sara, "look_still", lambda cam, at, path, zoom=None, width=0: asked.append(at))
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, path, model, first=False: []})()
    d.first_to_agent = lambda line, item: told.append(line) or item
    attention.add(d.ledger, "hear", ["hall"], ["person"], ["start", "back"], gap=120)

    def look(at, ep=7):
        tr = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True, "t0": 0.0, "t1": 3.0}
        return d.came_back("hall", {"t_from": at, "t_to": at + 3}, {"tracks_all": [tr], "clip_from": at, "full": None},
                           1, {"id": ep, "family": "real"})
    judged(d, 7, "person", t)                           # the observer's word on the event before, the first word
    assert look(t + 6) is None and not asked, "6 s after the observer saw them"
    assert not told
    # the local models are never sure of the one at the door, the observer is: an absence counts from its word
    d.seen_at.clear()
    judged(d, 7, "person", t + 500)
    assert look(t + 560) is None and not asked
    d.seen_at.clear()
    item = look(t + 700)
    assert item["back"]["nobody_s"] == 200 and item["back"]["last_seen"]["t"] == pytest.approx(t + 500, abs=0.01)
    # ... and of that episode alone: another one's first person is its first word's
    assert look(t + 1000, ep=8) is None


def test_a_reminder_looks_at_its_moment_and_says_who_is_there(monkeypatch):
    from diane import attention, sara
    from test_core import early_diane
    d = early_diane()
    d.info, told, shows = lambda cam: {"name": "Hall"}, [], []

    def still(cam, at, path, zoom=None, width=0):
        assert at == "now"
        if shows and isinstance(shows[0], Exception):
            raise shows.pop(0)
        path.write_bytes(b"x")
    monkeypatch.setattr(sara, "look_still", still)
    d.stop = type("Stop", (), {"wait": lambda self, s: False, "is_set": lambda self: False})()
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, path, model, first=False: [
        {"name": n, "conf": c, "box": [0, 0, 0.1, 0.1]} for n, c in shows.pop(0)]})()
    d.first_to_agent = lambda line, item: told.append(line) or item

    def remind(*now, moments=("start",)):
        shows[:] = now
        r = attention.add(d.ledger, "remind", ["hall"], moments=list(moments), t_until=time.time() + 0.01, why="the lamp")
        time.sleep(0.02)
        got, = d.attention.reminders()
        assert got["id"] == r["id"]
        out = d.remind(got)
        return out, d.ledger.q("SELECT outcome FROM attention WHERE id=?", (r["id"],))[0][0]
    item, outcome = remind([("chair", 0.9)], [("person", 0.3)], [("person", 0.62), ("car", 0.9)])
    assert outcome == "there" and item["reminder"]["there"] == [{"what": "person", "conf": 0.62}]
    assert item["kind"] == "note" and item["picture"] and told == [f"your reminder: hall: a person is there now (the lamp). "
                                                                   f"Picture: {item['picture']}. Nothing is asked."]
    assert remind([], [], []) == (None, "nobody") and len(told) == 1, "nobody there: no word, and no picture is kept"
    from diane import config
    assert len(list((config.DATA / "pictures").rglob("remind-*.jpg"))) == 1
    item, outcome = remind([], [], [], moments=("start", "end"))
    assert outcome == "nobody" and "no person is there now" in told[-1]
    item, outcome = remind(OSError("off"), OSError("off"), OSError("the camera is off"))
    assert outcome == "unknown" and "could not be seen (the camera is off)" in told[-1]
