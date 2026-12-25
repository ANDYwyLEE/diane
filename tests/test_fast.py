"""The shorter way to a verdict: a glance by the local models half a second after an event's begin ([watch]
glance_seconds), a look's parts at the same time ([vision] side_by_side), and the observer's judgement acted on while
its reason is still being written ([watch] verdict_at_once)."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from diane import llm, observer


def test_no_test_file_has_the_sites_own_data_folder(tmp_path):
    """This file imports Diane at its top and sets no data folder: conftest.py does, for every file."""
    from diane import config
    assert config.DATA == tmp_path / "data"
    assert config.reload() and config.DATA != config.data_dir()


FULL = {"real": True, "what": "person", "label": "a guest", "count": 1, "severity": 1, "confidence": 0.9,
        "escalate": True, "reason": "Someone, with a \"bag\", comes in"}


def test_the_fields_of_an_answer_that_is_still_being_written():
    text = json.dumps(FULL)
    assert llm.fields_so_far("") == llm.fields_so_far("{") == {} and llm.fields_so_far(text) == FULL
    known, order = 0, []
    for n in range(len(text) + 1):
        got = llm.fields_so_far(text[:n])
        assert all(FULL[k] == v for k, v in got.items()), "never a value that is not whole"
        assert len(got) >= known
        order += list(got)[known:]
        known = len(got)
    assert order == list(FULL)
    assert llm.fields_so_far('{"count": 1') == {} and llm.fields_so_far('{"count": 1,') == {"count": 1}
    assert llm.fields_so_far('{"escalate": true') == {"escalate": True} and llm.fields_so_far('{"escalate": tr') == {}
    assert llm.fields_so_far("no object at all") == {} and llm.fields_so_far('{"a": 1, broken') == {"a": 1}


def lines(parts, start="tool_use"):
    yield {"type": "system", "subtype": "init"}
    yield {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": start}}}
    for p in parts:
        yield {"type": "stream_event", "event": {"type": "content_block_delta",
                                                 "delta": {"type": "input_json_delta", "partial_json": p}}}


def test_claude_codes_streamed_lines_give_the_fields_as_they_become_whole(caplog):
    text, got = json.dumps(FULL), []
    read = llm.Model._fields(lambda fields: got.append(list(fields)))
    for line in lines([text[i:i + 7] for i in range(0, len(text), 7)]):
        read(json.dumps(line))
    assert got[-1] == list(FULL) and [len(g) for g in got] == sorted({len(g) for g in got})
    n = len(got)
    for line in lines([text[:30]]):                   # asked again by Claude Code: a second call begins anew
        read(json.dumps(line))
    assert len(got) == n + 1 and got[-1] == ["real"]
    read("no JSON, \"stream_event\"")
    broken = llm.Model._fields(lambda fields: 1 / 0)
    for line in lines([text]):
        broken(json.dumps(line))                      # what goes wrong with a part does not lose the answer
    assert "a part of the answer failed" in caplog.text


def whole(**k):
    return observer.Verdict(**{**FULL, **k}), llm.Reply(None, llm.Usage(5, 7), 0.0, 900, "m")


def test_a_judgement_is_there_before_its_reason():
    model, go = SimpleNamespace(name="m"), threading.Event()

    def judge(m, content, soon):
        soon({"real": True, "what": "person"})
        soon({k: FULL[k] for k in observer.JUDGEMENT} | {"severity": 7})
        assert go.wait(10)
        return whole(severity=3)
    a = observer.Answer(judge, model, ["x"], at_once=True)
    assert a.early and (a.v.what, a.v.severity, a.v.reason, a.v.escalate) == ("person", 3, "", True)
    go.set()
    v, r = a.rest()
    assert v.reason == FULL["reason"] and r.usage.output_tokens == 7

    # a word that is not in the list: the first night's four were all "fixed_object" on a look that found nothing. The
    # judgement counts, without waiting for the answer that Claude Code asks for again
    for real, what in ((False, "nothing_visible"), (True, "other")):
        a = observer.Answer(lambda m, content, soon: soon({**FULL, "what": "fixed_object", "real": real}) or whole(),
                            model, [], at_once=True)
        assert (a.v.what, a.v.real, a.v.severity) == (what, real, int(real)) and a.rest()[0].reason == FULL["reason"]

    # an answer that never streams (another provider) is whole when it comes; so is one that is not asked at once
    a = observer.Answer(lambda m, content, soon: whole(), model, [], at_once=True)
    assert not a.early and a.v.reason and a.rest()[0] is a.v
    a = observer.Answer(lambda m, content: whole(), model, [])
    assert not a.early and a.v.reason

    def away(m, content, soon):
        raise llm.AskError("nobody")
    with pytest.raises(llm.AskError):
        observer.Answer(away, model, [], at_once=True)

    def breaks(m, content, soon):
        soon(FULL)
        raise llm.AskError("cut off")
    a = observer.Answer(breaks, model, [], at_once=True)
    assert a.early and a.rest() is None and "cut off" in str(a.error)


def test_the_observer_is_asked_to_be_brief_only_when_its_judgement_is_awaited(monkeypatch):
    systems = []

    def ask(system, content, schema, soon=None):
        systems.append(system)
        return llm.Reply(whole()[0], llm.Usage(), 0.0, 900, "m")
    model = SimpleNamespace(name="m", ask=ask)
    assert not observer.Answer(observer.judge, model, []).early
    observer.Answer(observer.judge, model, [], at_once=True)
    assert [s.endswith(observer.BRIEF) for s in systems] == [False, True]
    assert systems[1] == systems[0] + observer.BRIEF
    assert list(observer.Verdict.model_fields)[-1] == "reason" and set(observer.JUDGEMENT) | {"reason"} == \
        set(observer.Verdict.model_fields)


TOML = "[watch]\nearly_look_seconds = 3\nglance_seconds = 0.5\n"


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A Diane whose timers are fired by hand and whose local models see what the test says."""
    from diane import sara, watch
    from test_core import early_diane

    def make(toml=TOML, region="0.1,0.1,0.5,0.5"):
        d = early_diane(toml)
        d.timers, d.asked, d.tracks, d.looks, d.real = [], [], [], [], True
        monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): d.timers.append((wait, fn, args)) or
                            type("T", (), {"start": lambda self: None, "daemon": True})())
        monkeypatch.setattr(sara, "so_far", lambda cam, t: {"found_by": "both", "region": "0.1,0.1,0.5,0.5"})
        monkeypatch.setattr(sara, "note", lambda *a, **k: None)
        d.vision.enabled = True
        d.first_last, d.info, d.over_budget = {}, lambda cam: {"name": "Door"}, lambda: False
        d.operator = d.session = None
        d.observer = SimpleNamespace(name="m")
        still = tmp_path / "still.jpg"
        still.write_bytes(b"x")

        def see(cam, g, pc, folder, stem):
            d.looks.append(round(g["t_to"] - g["t_from"], 1))
            return {"full": still, "site_in": [], "site_out": [], "general": {"tracks": d.tracks}, "open": None,
                    "own": None, "tracks_all": d.tracks, "notes": [], "text": "", "clip": None, "best": None,
                    "clip_from": None}
        d.see = see
        d.pictures = lambda *a, **k: (still, None, [])
        monkeypatch.setattr(watch, "describe", lambda *a, **k: [{"type": "text", "text": "the event"}])

        def judge(model, content, soon=None):
            d.asked.append(d.real)
            v, r = whole(real=d.real, severity=int(d.real), what="person" if d.real else "light_change")
            if soon:
                soon({k: getattr(v, k) for k in observer.JUDGEMENT})
            return v, r
        monkeypatch.setattr(watch, "judge", judge)
        d.t0 = time.time() - 1
        d.take("door", {"kind": "motion", "state": "begin", "t": d.t0, "found_by": "pictures",
                        "from": {"t": round(d.t0, 3), "time": "x"}, "region": region,
                        "region_at": region and {"t": round(d.t0, 3), "time": "x"}})
        d.fire = lambda i=0: (lambda wait, fn, args: fn(*args) or wait)(*d.timers.pop(i))
        d.status = lambda row: tuple(d.ledger.q("SELECT status, reason FROM events WHERE id=?", (row["id"],))[0])

        def taken():
            row = d.pending["door"].pop()
            assert not d.pending["door"] and d.ready.get_nowait() == "door"
            return row
        d.taken = taken
        return d
    return make


PERSON = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
          "moved": 0.4, "alive": True}


def test_a_glance_that_finds_something_is_the_early_look(door):
    d = door()
    assert sorted(t[0] for t in d.timers) == [0.5, 3]
    glance = next(i for i, t in enumerate(d.timers) if t[0] == 0.5)
    d.tracks = [PERSON]
    assert d.fire(glance) == 0.5
    row = d.taken()
    d.look("door", [row])
    assert d.asked == [True] and d.status(row)[0] == "triaged"
    raw = json.loads(d.ledger.q("SELECT raw FROM events WHERE id=?", (row["id"],))[0][0])
    assert raw["early"] and raw["glance"] and "look_again" not in raw
    assert d.running["door"]["row"] == row["id"] and d.running["door"]["known"], "the event's end goes by it"
    ep = d.episodes.open[("door", "real")]
    seen = ep["t_last"]
    d.close_over()
    assert ep["t_last"] == seen < ep["going"] <= time.time(), "its episode is not quiet while the event goes on"
    # the early look's own time: the thing was found, nothing is looked at again
    d.fire()
    assert not d.pending["door"] and not d.timers and len(d.looks) == 1
    # the event goes on after it: the whole event is judged as after an early look
    t1 = d.t0 + 9
    d.running["door"]["last"] = t1
    d.take("door", {"kind": "motion", "state": "end", "t": t1, "from": {"t": round(d.t0, 3), "time": "x"},
                    "to": {"t": t1, "time": "x"}, "seconds": 9.0, "found_by": "both", "region": "0.1,0.1,0.5,0.5",
                    "region_at": {"t": d.t0 + 1, "time": "x"}, "peak_ratio": 3.1, "key_pictures": 4})
    assert d.pending["door"].pop()["after_early"] == row["id"]
    assert ep["going"] == t1 and ("door", "real") in d.episodes.open


def test_a_glance_that_finds_nothing_leaves_the_early_look_its_time(door):
    d = door()
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    row = d.taken()
    d.look("door", [row])
    assert not d.asked and d.status(row) == ("same", "glance: nothing yet") and d.running["door"]["row"] is None
    assert not d.ledger.q("SELECT 1 FROM detections"), "nothing of it is kept"
    # there is time for another one, and then no more: the early look's own time comes
    second = d.taken()
    assert second["look_again"] == "glance" and second["t_from"] == row["t_from"] and second["t_to"] >= row["t_to"]
    begin = d.running["door"]["from"]
    d.running["door"]["from"] = second["t_from"] = begin - 1.2
    d.look("door", [second])
    assert not d.pending["door"]
    d.running["door"]["from"] = begin
    d.real = False
    assert d.fire() == 3
    early = d.taken()
    assert early["early"] and not early["look_again"] and d.running["door"]["row"] == early["id"]
    d.look("door", [early])
    assert d.asked == [False], "the early look asks the observer whatever the local models have, as ever"


def test_the_early_look_waits_for_a_glance_that_is_under_way(door):
    """A busy computer: the local models need longer for the glance than the early look waits. No second stretch goes
    beside it; what the glance found has the event, and one that found nothing hands on at once."""
    for found in (True, False):
        d = door()
        d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
        row = d.taken()
        d.fire()                                              # 3 s, and the glance is not done
        assert not d.pending["door"] and not d.timers and d.running["door"]["due"] == 0
        d.tracks = [PERSON] if found else []
        d.look("door", [row])
        assert d.asked == ([True] if found else [])
        d.looked("door", [row])                               # (the worker, after every look)
        if found:
            assert not d.pending["door"]
        else:
            assert d.taken()["id"] == d.running["door"]["row"]


def test_a_glance_comes_too_late_or_not_at_all(door):
    # the early look has the event already (its glance waited long for a worker): one verdict, not two
    d = door()
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    row = d.taken()
    d.running["door"]["row"] = 4711
    d.tracks = [PERSON]
    d.look("door", [row])
    assert not d.asked and d.status(row) == ("same", "glance: the early look came first")
    # not while looks wait, not without local models, not when it is off
    d = door()
    d.ready.put("yard")
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    assert not d.pending["door"]
    assert [t[0] for t in door("[watch]\nearly_look_seconds = 3\n").timers] == [3]
    # the vision gate: a thing outside the region is no reason to take the early look's place
    d = door()
    d.policy.camera("door")
    camera = d.policy.camera
    d.policy.camera = lambda cam: {**camera(cam), "vision_gate": "on"}
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    row = d.taken()
    d.tracks = [dict(PERSON, first=[0.8, 0.8, 0.05, 0.1], last=[0.9, 0.8, 0.05, 0.1])]
    d.look("door", [row])
    assert d.status(row) == ("same", "glance: nothing in the region yet") and d.running["door"]["row"] is None


def test_a_glance_at_an_event_that_has_no_place_yet(door, monkeypatch):
    """An event that began by the pictures' sizes: Sara says where it is at the next key picture that shows it, and the
    early look waits for that. Who is surely followed meanwhile, outside what the camera leaves out, is seen at once."""
    from diane import sara
    d = door(region=None)
    camera = d.policy.camera
    d.policy.camera = lambda cam: {**camera(cam), "sizes_only": "drop", "ignore": ["0.0,0.0,0.4,1.0"]}
    monkeypatch.setattr(sara, "so_far", lambda cam, t: None)              # no key picture has shown it
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    row = d.taken()
    assert row["region"] is None and row["found_by"] == "both"
    d.tracks = [dict(PERSON, conf=0.5)]                                   # somebody, not surely
    d.look("door", [row])
    assert not d.asked and d.status(row) == ("same", "glance: nothing yet")
    row = d.taken()
    d.tracks = [dict(PERSON, last=[0.15, 0.2, 0.1, 0.4])]                 # surely, where the owner wants nothing seen
    d.look("door", [row])
    assert not d.asked
    # the early look's time: it waits for a key picture, and the glances go on past it
    row = d.taken()
    d.fire()
    assert d.running["door"]["due"] == 0, "it does not go beside a glance"
    d.running["door"]["seen"].clear()
    d.tracks = []
    d.look("door", [row])
    row = d.taken()
    d.tracks = [PERSON]
    d.look("door", [row])
    assert d.asked == [True] and d.running["door"]["row"] == row["id"] and d.status(row)[0] == "triaged"


def test_a_glance_is_not_joined_to_the_event_before_it(door):
    """The end record of the camera's last event waits some seconds for company; a glance at the next event takes a
    worker at once, and what waited is looked at when its own time comes."""
    d = door()
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    assert d.ready.get_nowait() == "door" and d.ready.empty()
    glance = d.pending["door"][0]
    end = {"kind": "motion", "state": "end", "t": d.t0 - 2, "from": {"t": round(d.t0 - 9, 3), "time": "x"},
           "to": {"t": d.t0 - 2, "time": "x"}, "seconds": 7.0, "found_by": "both", "region": "0.1,0.1,0.5,0.5"}
    timers = len(d.timers)
    before = [d.queue("door", dict(end), 8), d.queue("door", dict(end), 8)]
    assert [t[0] for t in d.timers[timers:]] == [8], "it has a signal of its own, though a glance waited there"
    assert [r["id"] for r in d.waiting("door")] == [glance["id"]]
    assert [r["id"] for r in d.waiting("door")] == before and d.waiting("door") == []


def test_a_verdict_is_acted_on_at_once_and_gets_its_reason_after(door, monkeypatch):
    from diane import watch
    d, seen = door(TOML + "verdict_at_once = true\n"), []
    told = d.first_follow
    d.first_follow = lambda *a, **k: seen.append(d.ledger.q("SELECT label, reason, output_tokens FROM verdicts")[0]) \
        or told(*a, **k)

    def judge(model, content, soon=None):
        soon({k: FULL[k] for k in observer.JUDGEMENT})
        for _ in range(500):
            if seen:
                break
            time.sleep(0.01)
        return whole()
    monkeypatch.setattr(watch, "judge", judge)
    d.tracks = [PERSON]
    d.fire(next(i for i, t in enumerate(d.timers) if t[0] == 0.5))
    row = d.taken()
    d.look("door", [row])
    assert [tuple(r) for r in seen] == [("a guest", "", 0)], "the first word went before the reason was written, once"
    (row,) = d.ledger.q("SELECT label, reason, output_tokens, escalate FROM verdicts")
    assert tuple(row) == ("a guest", FULL["reason"], 7, 1)


def test_a_looks_parts_at_the_same_time(tmp_path, monkeypatch):
    """Each part waits until the others have begun: one after the other this would never end."""
    from diane import sara, watch
    from test_core import early_diane
    d = early_diane("[vision]\nside_by_side = true\n")
    d.info = lambda cam: {}
    at_once, trackers = threading.Barrier(3, timeout=10), threading.Barrier(2, timeout=10)

    def sheet(cam, a, b, path, tiles):
        at_once.wait()

    def still(cam, at, path, **k):
        at_once.wait()

    def clip(cam, a, b, path, **k):
        at_once.wait()
        return {"from": {"t": a - 6.5}}                        # (the key picture before)
    monkeypatch.setattr(sara, "look_sheet", sheet)
    monkeypatch.setattr(sara, "look_still", still)
    monkeypatch.setattr(sara, "clip", clip)
    beside = []

    def track(self, video, model, vocab=None, **k):
        beside.append((model, k["beside"], k["skip_s"]))
        trackers.wait()
        return {"tracks": [], "model": model, "frames": 50}
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, *a, **k: [], "track": track})()
    g = {"t_from": 1000.0, "t_to": 1003.0, "region": "0.1,0.1,0.5,0.5", "region_at": 1001.0}
    made = watch.Beside(lambda: d.sheet("door", g, "e1"))
    vis = d.see("door", g, d.policy.camera("door"), tmp_path, "e1")
    assert vis["notes"] == [] and vis["general"]["model"] == "general" and vis["open"]["model"] == "open"
    assert sorted(beside) == [("general", True, 6.5), ("open", True, 6.5)]
    assert vis["clip_from"] == 991.5 and "tracking a clip from 2 s before to 2 s after" in vis["text"]
    assert made.get()[0].name == "e1-sheet.jpg"

    def lost():
        raise RuntimeError("gone")
    with pytest.raises(RuntimeError):
        watch.Beside(lost).get()


def test_a_short_clip_goes_to_the_server_with_the_shorter_line(monkeypatch):
    from diane import detector
    from test_core import skip_diane
    skip_diane('[vision]\npython = "/nowhere/python"\nside_by_side = true\n')
    v, asked = detector.Vision(), []
    monkeypatch.setattr(v, "ask", lambda req, timeout=0, long=False, first=False, **k:
                        asked.append((req["op"], req.get("model"), long)) or {"ok": True, "tracks": []})
    v.track("a.mp4", "general")
    v.track("a.mp4", "open", ["cat"], beside=True)
    with v.lock_long.take():                                   # (a long event's clip is there)
        v.track("b.mp4", "open", ["cat"], beside=True)
        with v.lock.take():
            v.track("b.mp4", "open", ["cat"], beside=True)
    v.long_off_until = time.time() + 60                        # (it could not start)
    v.track("c.mp4", "open", ["cat"], beside=True)
    assert [a[2] for a in asked] == [False, True, False, True, False]
    asked.clear()
    v.warm([["cat"], ["dog"]])
    assert [a[1] for a in asked] == ["general"] * 2 + ["open"] * 4
    asked.clear()
    v.warm()
    assert sorted(asked) == sorted(("load", m, long) for m in ("general", "open") for long in (False, True))


def test_a_short_clip_does_not_wait_behind_a_long_events(monkeypatch):
    """Both of a glance's trackers are asked at once: with one of them at the first server the lines were equally long,
    and the other one went behind the long event's clip at the second."""
    from diane import detector
    from test_core import skip_diane
    skip_diane('[vision]\npython = "/nowhere/python"\nside_by_side = true\n')
    v, asked, there, go_on = detector.Vision(), [], threading.Event(), threading.Event()

    def ask(req, long=False, first=False):
        if req["video"] == "long.mp4":
            with v.lock_long.take():
                there.set()
                go_on.wait(10)
        asked.append((req["video"], long))
        return {"ok": True, "tracks": []}
    monkeypatch.setattr(v, "ask", ask)
    t = threading.Thread(target=v.track, args=("long.mp4", "general"), kwargs={"long": True, "beside": True})
    t.start()
    assert there.wait(10)
    with v.lock.take():                                        # (the glance's other tracker)
        v.track("glance.mp4", "open", ["cat"], beside=True)
    go_on.set()
    t.join(10)
    v.track("next.mp4", "open", ["cat"], beside=True)
    assert asked == [("glance.mp4", False), ("long.mp4", True), ("next.mp4", True)] and v.long_clips == 0


def test_the_words_of_a_camera_are_read_once(monkeypatch):
    """The open model's reading of a word list loads a text model from the disk each time: 3 to 5 s at every change
    from one camera to another."""
    import importlib.util
    import sys
    from pathlib import Path
    from diane import sara
    from test_core import early_diane
    spec = importlib.util.spec_from_file_location("vision_server_words", Path(__file__).parent.parent / "tools" / "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)
    read, now = [], []

    class Model:
        def __init__(self, path):
            pass

        def add_callback(self, *a):
            pass

        def get_text_pe(self, words):
            read.append(tuple(words))
            return f"numbers of {words}"

        def set_classes(self, words, numbers):
            now[:] = [words, numbers]
    monkeypatch.setitem(sys.modules, "ultralytics", type("U", (), {"YOLO": Model, "YOLOE": Model}))
    eyes = vs.Eyes("0", 0.2, 0, 8)
    for words in (["cat"], ["duck", "fox"], ["cat"], ["cat"], ["duck", "fox"]):
        eyes.model("open", words)
        assert now == [words, f"numbers of {words}"]
    assert read == [("cat",), ("duck", "fox")]
    # and before the first look: every watched camera's list, each once
    d, asked = early_diane('[watch]\nskip = ["street"]\n[vision]\nside_by_side = true\n'), []
    d.vision.warm = asked.append
    d.policy.camera = lambda cam: {"vocab": {"pond": ["duck"], "yard": ["duck"], "street": ["car"]}.get(cam)}
    monkeypatch.setattr(sara, "cameras", lambda: {"pond": {}, "yard": {}, "door": {}, "street": {}})
    d.warm()
    from diane.detector import default_vocab
    assert asked == [[["duck"], default_vocab()]]
