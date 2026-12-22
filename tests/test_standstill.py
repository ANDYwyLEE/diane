"""What is made good after Diane herself stood still (src/diane/standstill.py): no model, no network, no Sara."""
import json
import time

import pytest

from test_core import data      # noqa: F401
from test_outage import site    # noqa: F401  (the fixture: a Diane with stand-ins for the looks)


def record(t, seconds=4.0):
    return {"kind": "motion", "state": "end", "t": t + seconds, "from": {"t": t, "time": "x"},
            "to": {"t": t + seconds, "time": "x"}, "seconds": seconds, "found_by": "both",
            "region": "0.1,0.1,0.5,0.5", "region_at": {"t": t + 1, "time": "x"}, "peak_ratio": 400.0, "key_pictures": 3}


def stands(d, monkeypatch, ago, written=None):
    """The next start, `ago` seconds after the last word of life; written: what Sara has in her files, by camera."""
    from diane import config, standstill
    now = time.time()
    (config.DATA / standstill.ALIVE).write_text(json.dumps({"t": now - ago}), encoding="utf-8")
    monkeypatch.setattr(standstill.sara, "cameras", lambda: {c: {} for c in (written or {})})
    monkeypatch.setattr(standstill.sara, "events", lambda cam, a, b, **k: [
        e for e in (written or {})[cam] if e["from"]["t"] >= a and e["from"]["t"] <= b])
    d.stood = standstill.Standstill(d, now)
    return now


def work(d):
    """The workers' part: every camera that waits is looked at."""
    while not d.ready.empty():
        cam = d.ready.get()
        rows, d.pending[cam] = d.pending[cam], []
        if rows:
            d.look(cam, rows)


@pytest.fixture
def quick(site, monkeypatch):                                                    # noqa: F811
    from diane import media, report
    site.away = False
    monkeypatch.setattr(media, "keep", lambda *a, **k: {})
    monkeypatch.setattr(report, "gallery", lambda *a, **k: None)
    site.d.s.sara_recent_minutes = 30
    return site


def test_an_ordinary_restart_says_nothing(quick, monkeypatch):
    from diane import config, standstill
    d = quick.d
    stands(d, monkeypatch, 40)
    assert not d.stood.on and not d.stood.covers(time.time() - 10)
    (config.DATA / standstill.ALIVE).unlink()
    assert not standstill.Standstill(d).on                                       # the first start with this code
    d.stood.alive()
    assert abs(json.loads((config.DATA / standstill.ALIVE).read_text())["t"] - time.time()) < 5


def test_what_was_missed_is_looked_at_and_told_as_one(quick, monkeypatch):
    """2026-12-22: the way to the operator's agent hung for half an hour, a car came in at the gate, the machine was
    started again, and nobody ever told it."""
    d = quick.d
    now = time.time()
    known = quick.look("door", now - 1500)                                        # looked at, never closed or told
    d.ledger.insert("site_events", feed="gate", ext_id="1", t=now - 900, camera="gate", what="vehicle",
                    moment="start", text="a car came in", data="{}", told=0, created=now - 900)
    d.ledger.insert("site_events", feed="gate", ext_id="2", t=now - 890, camera="gate", what="vehicle",
                    moment="start", text="told already", data="{}", told=1, created=now - 890)
    d.session.items.clear(), d.session.lines.clear()
    stands(d, monkeypatch, 1700, {"door": [record(now - 1500), record(now - 1000)], "pond": [record(now - 1650, 2)]})
    d.s.sara_recent_minutes = 25                                                  # the pond's pictures are gone
    assert d.stood.on and not d.stood.settled()                                   # Sara has not been asked yet
    d.close_over()
    assert d.session.items == []                                                  # so nothing is told yet
    d.stood.missed()
    assert not d.stood.settled()
    work(d)
    assert d.stood.settled()
    rows = d.ledger.q("SELECT id, camera, status FROM events ORDER BY id")
    assert [(r["camera"], r["status"]) for r in rows] == [("door", "triaged"), ("door", "triaged"), ("pond", "expired")]
    assert rows[0]["id"] == known                                                 # not taken twice
    d.close_over()
    assert len(d.session.items) == 1
    item, line = d.session.items[0], d.session.lines[0]
    s = item["standstill"]
    assert item["kind"] == "note" and not item["needs_answer"] and s["minutes"] == 28
    assert s["real"] == 2 and [e["camera"] for e in s["episodes"]] == ["door", "door"]
    assert [e["text"] for e in s["from_feeds"]] == ["a car came in"] and s["site_events"] == 1
    assert s["not_looked_at"] == 1 and s["without_pictures"][0]["camera"] == "pond"
    assert "a car came in" in line and "told already" not in line and "None of it is now" in line
    assert d.ledger.q("SELECT COUNT(*) FROM site_events WHERE told=0")[0][0] == 0
    assert d.ledger.q("SELECT COUNT(*) FROM episodes WHERE status='open'")[0][0] == 0
    assert not d.stood.on
    d.close_over()
    assert len(d.session.items) == 1                                              # once


def test_no_first_word_for_a_moment_of_the_standstill(quick, monkeypatch):
    d = quick.d
    d.attention.any = lambda now: True
    now = stands(d, monkeypatch, 600)
    monkeypatch.setattr("diane.watch.sure_of", lambda tracks: pytest.fail("asked for a moment that is over"))
    assert d.first_word("door", {"t_from": now - 300, "t_to": now - 296}, {"tracks_all": []}, 1, None) is None


def test_a_sara_that_does_not_answer_holds_nothing_up_for_ever(quick, monkeypatch):
    from diane import standstill
    d = quick.d
    now = stands(d, monkeypatch, 600)

    def no(*a, **k):
        raise RuntimeError("no answer")
    monkeypatch.setattr(standstill.sara, "cameras", no)
    assert not d.stood.settled(now + 10) and d.stood.settled(now + standstill.SETTLE_S + 1)
    d.stood.missed()
    assert d.stood.settled(now + 10)
    d.close_over()                                                                # ten minutes, nothing known: told
    assert d.session.items[0]["standstill"]["real"] == 0 and "No real happening" in d.session.lines[0]


def test_without_an_operators_agent_the_channels_get_one_message(quick, monkeypatch):
    d = quick.d
    now = time.time()
    quick.look("door", now - 1500)
    d.session, sent = None, []
    monkeypatch.setattr(d.notifier, "send", lambda item: sent.append(item) or {"owner": "sent"})
    stands(d, monkeypatch, 1700, {})
    d.stood.missed()
    d.close_over()
    assert len(sent) == 1 and "a guest comes in" in sent[0].text and sent[0].t_end == d.stood.until
