"""A strong light that comes into a dark picture ([watch] night_lamps): looked at the moment it shows, and never taken for
a vehicle on its brightness alone."""
import importlib.util
import json
import time
from pathlib import Path

import pytest
from PIL import Image

from test_fast import door  # noqa: F401  (the fixture)

TOML = '[watch]\nearly_look_seconds = 3\nglance_seconds = 0.5\nnight_lamps = ["door"]\n'


def server():
    pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    spec = importlib.util.spec_from_file_location("vision_server", Path(__file__).parent.parent / "tools" / "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)
    return vs


def measured(paint, seconds=3.0):
    """What the vision server tells of the light in a dark clip with a clock; paint(picture, seconds in)."""
    vs = server()
    import numpy as np
    change, light = vs.Change(), vs.Light()
    for i in range(int(seconds * 10)):
        img = np.full((720, 1280, 3), 2, np.uint8)
        img[8:28, 1100:1110] = img[8:28, 1120 + i % 3:1130 + i % 3] = 255       # two figures of the clock, side by side
        paint(img, i / 10)
        change.step(img)
        light.step(change.grey, i / 10, img)
    return light.told()


def lamp(img, x, y, r):
    import cv2
    cv2.circle(img, (int(x), int(y)), int(r), (255, 255, 255), -1)


def test_a_vehicles_lamps_a_torch_and_a_lamp_switched_on_are_told_apart():
    from diane import detector

    def car(img, t):
        if t >= 1:
            img[:] = min(200, int(2 + 60 * (t - 1)))                            # its glow grows, then its two lamps
        if t >= 2:
            lamp(img, 700, 300, 60), lamp(img, 940, 305, 55)

    def glare(img, t):
        if t >= 1:
            img[:] = min(200, int(2 + 60 * (t - 1)))
        if t >= 2:
            lamp(img, 800, 300, 90)

    def torch(img, t):
        if t >= 1:
            lamp(img, 900 - 40 * t, 300, 50 + 10 * t)

    def switched(img, t):
        if t >= 1:
            img[:] = 90
            lamp(img, 900, 150, 80)

    seen = {f.__name__: measured(f) for f in (car, glare, torch, switched)}
    assert seen["car"]["pairs"] >= 5 and all(seen[k]["pairs"] == 0 for k in ("glare", "torch", "switched"))
    assert "two lamps of a vehicle" in detector.lamp_words(seen["car"])
    assert "a torch in a hand does not" in detector.lamp_words(seen["glare"])
    assert "on foot with a torch" in detector.lamp_words(seen["torch"])
    assert "switched on, NOT a vehicle" in detector.lamp_words(seen["switched"])
    assert [k for k, v in seen.items() if detector.no_vehicles_lamp(v)] == ["torch"]
    # nothing measured, or by a vision server of before: nothing said and nothing taken back
    assert detector.lamp_words(None) is None and detector.lamp_words({"moved": 0.5, "part": 0.1, "path": []}) is None
    assert not detector.no_vehicles_lamp(None) and not detector.no_vehicles_lamp({"moved": 0.5, "part": 0.1, "path": []})


@pytest.fixture
def night(door, monkeypatch):  # noqa: F811
    """A door in the dark; `lights` are its stills in turn: the part of each that shines (None: a day's picture)."""
    from diane import sara, watch
    started = []
    monkeypatch.setattr(watch.threading, "Thread", lambda target, args=(), **k: started.append((target, args)) or
                        type("T", (), {"start": lambda self: None})())

    def make(lights, toml=TOML, **k):
        d = door(toml, **k)
        d.stills, d.lamps = 0, [s for s in started if s[0].__name__ == "lamp_watch"]

        def look_still(cam, at, path, zoom=None, width=1280):
            assert (cam, at, width) == ("door", "now", 320)
            part = lights[min(d.stills, len(lights) - 1)]
            d.stills += 1
            im = Image.new("L", (100, 100), 120 if part is None else 3)
            im.paste(255, (0, 0, 100, round(100 * (part or 0))))
            im.save(path, quality=95)
            return {}
        monkeypatch.setattr(sara, "look_still", look_still)
        monkeypatch.setattr(d.stop, "wait", lambda s: False)
        return d
    return make


def test_a_lamp_that_comes_into_the_dark_is_looked_at_the_moment_it_shows(night):
    d = night([0, 0, 0.02, 0, 0.02, 0.03])                    # one still alone is no lamp yet
    (target, args), = d.lamps
    target(*args)
    assert d.stills == 6
    row = d.taken()
    raw = json.loads(row["raw"])
    assert row["look_now"] and raw["early"] and raw["since"] == row["since"] == pytest.approx(d.t0, abs=0.01)
    run = d.running["door"]
    assert run["row"] == run["lamp"] == row["id"] and run["second"]
    d.look("door", [row])
    assert d.asked == [True] and d.status(row)[0] == "triaged"
    # the early look's own time comes later: the local models look on, the observer is not asked for the same again
    early = next(i for i, (wait, fn, a) in enumerate(d.timers) if fn.__name__ == "early")
    d.fire(early)
    assert not d.pending["door"] and d.asked == [True]


def test_the_pictures_of_a_lamps_look_begin_shortly_before_it(night, monkeypatch, tmp_path):
    from diane import observer, sara, watch
    d = night([0])
    t = d.t0 - 60
    run = d.running["door"]                                    # the event began a minute ago, its lamp shows now
    run["from"], run["ev"] = t, {**run["ev"], "from": {"t": t, "time": "x"}}
    now = time.time()
    d.early("door", t, again=False, look_now=True, lamp=now)
    g = observer.merge("door", [d.taken()])
    assert g["t_from"] == pytest.approx(t, abs=0.01) and g["since"] == pytest.approx(now - watch.LAMP_SINCE_S, abs=0.01)
    assert g["going_on"]
    asked = []
    monkeypatch.setattr(sara, "clip", lambda cam, a, b, path, **k: asked.append(a) or {"from": {"t": a}})
    monkeypatch.setattr(sara, "look_sheet", lambda cam, a, b, path, tiles: asked.append((a, tiles)))
    d.vision.enabled = False
    watch.Diane.see(d, "door", g, d.policy.camera("door"), tmp_path, "e1")
    watch.Diane.sheet(d, "door", g, "e1")
    assert asked == [pytest.approx(g["since"] - 2), (pytest.approx(g["since"] - 2), 4)]
    # beside an event of its own that waits, the whole stretch is looked at
    other = {**{k: None for k in ("region", "region_at", "found_by", "peak_ratio", "key_pictures")}, "id": 9,
             "t_from": t, "t_to": now}
    assert observer.merge("door", [other, {**other, "since": now - 3}])["since"] is None


@pytest.mark.parametrize("lights, stills", [([None], 1), ([0.05] * 2, 2)])
def test_by_day_one_still_and_a_light_from_the_begin_counts(night, lights, stills):
    d = night(lights)
    (target, args), = d.lamps
    target(*args)
    assert d.stills == stills and bool(d.pending["door"]) == (lights[0] is not None)


def test_no_lamp_look_where_none_is_wanted_or_the_vehicle_is_known(night, caplog):
    caplog.set_level("INFO")
    assert not night([0.05], toml=TOML.replace('"door"', '"gate"')).lamps
    d = night([0, 0.05, 0.05])
    d.ledger.insert("verdicts", event_id=1, camera="door", model="m", t_from=round(d.t0, 3), t_to=d.t0 + 2, real=1,
                    what="vehicle", created=time.time())
    (target, args), = d.lamps
    target(*args)
    assert d.stills == 3 and not d.pending["door"]
    assert "its vehicle is known already" in caplog.text        # (a watch that ran and had nothing to add says so)
    d = night([0, 0.05, 0.05])
    d.running.clear()                                          # the event is over: its end record is judged
    (target, args), = d.lamps[-1:]
    target(*args)
    assert d.stills == 0


def test_a_vehicle_whose_light_shows_nothing_of_one_is_a_light_that_somebody_carries(night):
    from diane.observer import Verdict
    d = night([0])
    d.s.language = "en"
    v = Verdict(real=True, what="vehicle", label="a car came in", count=1, severity=1, confidence=0.8, escalate=False, reason="")
    torch = {"moved": 0.03, "part": 0.02, "path": [], "lit": 0.16, "pairs": 0, "rise": 2.0}
    g = {"t_from": time.time()}

    def said(light, tracks=(), cam="door", v=v):
        return d.whose_light(cam, g, v, {"light": light, "tracks_all": list(tracks)})
    out = said(torch)
    assert (out.what, out.real, out.severity) == ("other", True, 1) and "not clear who carries it" in out.label
    for kept in (said({**torch, "pairs": 3}), said({**torch, "lit": 0.4}), said(None), said(torch, cam="gate"),
                 said(torch, v=v.model_copy(update={"what": "person"}))):
        assert kept.what != "other"
