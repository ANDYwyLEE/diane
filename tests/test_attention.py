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
