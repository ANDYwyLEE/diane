"""The ground just inside an entrance that Diane watches herself (src/diane/ground.py)."""
import logging
import time

import pytest

from test_core import data, early_diane      # noqa: F401  (the fixture: every test gets its own data folder)

GATE = "0.66,0.303 0.98,0.303 0.98,0.40 0.66,0.40"
TOML = f'[watch]\n[watch.ground]\ngate = "{GATE}"\n'
CYCLIST = [0.84, 0.20, 0.05, 0.093]        # on the road behind the gate: its wheels at 0.293
CAR = [0.78, 0.22, 0.09, 0.10]             # just inside: its wheels at 0.32
SOMEONE = [0.90, 0.21, 0.02, 0.11]         # beside it, feet at 0.32


def test_who_is_in_is_told_by_the_feet():
    from diane import ground
    g = ground.polygon(GATE)
    both = {"person": g, "vehicle": g}
    assert ground.grounds(GATE) == both and g == ground.polygon([[0.66, 0.303], [0.98, 0.303], [0.98, 0.40], [0.66, 0.40]])
    assert ground.stands(g, CAR) and ground.stands(g, SOMEONE) and not ground.stands(g, CYCLIST)
    assert not ground.stands(g, [0.30, 0.22, 0.09, 0.10]), "on the same height beside the ground"
    assert ground.around(both) == (0.62, 0.063, 0.38, 0.357)
    slope = ground.polygon("0.2,0.5 0.8,0.3 0.8,0.9 0.2,0.9")        # a border that runs aslant
    assert ground.stands(slope, [0.65, 0.2, 0.1, 0.2]) and not ground.stands(slope, [0.25, 0.2, 0.1, 0.2])
    for bad in ("0.1,0.1 0.2,0.2", "0.1,0.1 0.2,0.2 1.3,0.4", "gate", [1, 2, 3], 7):
        with pytest.raises((ValueError, TypeError)):
            ground.polygon(bad)
    # the detector's boxes are parts of the piece it saw; told is where they are in the whole picture
    part = ground.around(both)
    def seen(name, conf, box):
        return {"name": name, "conf": conf, "box": [(box[0] - part[0]) / part[2], (box[1] - part[1]) / part[3],
                                                   box[2] / part[2], box[3] / part[3]]}
    found = ground.standing([seen("car", 0.7, CAR), seen("truck", 0.6, CAR), seen("bicycle", 0.9, CYCLIST),
                             seen("person", 0.9, CYCLIST), seen("person", 0.4, SOMEONE), seen("bench", 0.9, SOMEONE)],
                            both, part)
    assert list(found) == ["vehicle"] and found["vehicle"]["name"] == "car"
    assert found["vehicle"]["box"] == pytest.approx(CAR, abs=0.001)
    # a track is left out when it was outside each time; one that came in, or drove on into the yard, is not
    road = [(0.0, 0.0, 1.0, 0.3333)]
    assert ground.outside("bicycle", [CYCLIST, CYCLIST], both, road)
    assert not ground.outside("bicycle", [CYCLIST, CAR], both, road)
    assert not ground.outside("car", [CYCLIST, [0.6, 0.3, 0.2, 0.3]], both, road)


def test_people_can_have_a_border_of_their_own(caplog):
    """At the first site the owner stood beside the gate post, feet at 0.300, in front of the wall that hides whoever
    is behind it; cars on the road show their wheels at the same height there."""
    from diane import ground
    people = "0.74,0.272 0.785,0.272 0.797,0.299 0.98,0.299 0.98,0.40 0.66,0.40 0.66,0.303 0.74,0.303"
    d = early_diane(f'[watch]\n[watch.ground]\ngate = {{ person = "{people}", vehicle = "{GATE}" }}\n'
                    f'door = {{ person = "{GATE}" }}\nyard = {{ dog = "{GATE}" }}\n')
    g = d.s.ground["gate"]
    assert list(d.s.ground) == ["gate", "door"] and "dog" in caplog.text and list(d.s.ground["door"]) == ["person"]
    beside, behind = [0.775, 0.200, 0.026, 0.100], [0.762, 0.214, 0.025, 0.050]      # feet at 0.300; hidden: 0.264
    passing, walker = [0.755, 0.232, 0.070, 0.060], [0.81, 0.193, 0.03, 0.100]       # a car's, a walker's on the road
    assert ground.stands(g["person"], beside) and not ground.stands(g["vehicle"], beside)
    for box in (behind, walker):
        assert not ground.stands(g["person"], box)
    part = ground.around(g)
    assert part[1] == pytest.approx(0.032) and part[1] + part[3] == pytest.approx(0.42)

    def seen(name, box):
        return {"name": name, "conf": 0.9, "box": [(box[0] - part[0]) / part[2], (box[1] - part[1]) / part[3],
                                                  box[2] / part[2], box[3] / part[3]]}
    assert list(ground.standing([seen("person", beside), seen("car", passing)], g, part)) == ["person"]
    assert not ground.standing([seen("person", walker), seen("person", behind), seen("car", passing)], g, part)
    assert not ground.standing([seen("car", CAR)], d.s.ground["door"], part), "only people are watched there"
    road = [(0.0, 0.0, 1.0, 0.3333)]
    assert ground.outside("car", [passing], g, road) and not ground.outside("person", [beside], g, road)
    assert ground.outside("person", [walker], g, road) and not ground.outside("dog", [beside], g, road)


def test_two_pictures_make_an_event_and_a_passer_by_none():
    from diane import ground
    car, person = {"name": "car", "conf": 0.9, "box": CAR}, {"name": "person", "conf": 0.8, "box": SOMEONE}
    w = ground.Watch(ground.grounds(GATE))
    assert w.see(100, {}) == ({}, {}) and w.wait() == ground.EVERY_S
    assert w.see(103, {"vehicle": car}) == ({}, {}) and w.wait() == ground.SURE_S, "seen once: asked again soon"
    assert w.see(104, {}) == ({}, {}) and w.wait() == ground.EVERY_S
    assert w.see(107, {"vehicle": car}) == ({}, {}), "once more, and not the picture before: the first time again"
    begins, over = w.see(108, {"vehicle": car})
    assert begins["vehicle"]["from"] == 107 and not over and w.wait() == ground.EVERY_S
    assert w.see(111, {"vehicle": car}) == ({}, {}), "it waits: nothing new"
    assert w.see(114, {"vehicle": car, "person": person}) == ({}, {})
    begins, over = w.see(115, {"vehicle": car, "person": person})
    assert list(begins) == ["person"] and begins["person"]["from"] == 114, "who gets out of it is news"
    assert w.see(121, {"person": person}) == ({}, {}), "behind something for a moment"
    assert w.see(124, {"vehicle": car, "person": person}) == ({}, {})
    begins, over = w.see(135, {"person": person})
    assert not begins and over["vehicle"]["last"] == 124 and list(w.here) == ["person"]
    assert list(w.see(150, {})[1]) == ["person"] and not w.here
    w.see(200, {"vehicle": car})
    assert w.see(260, {"vehicle": car}) == ({}, {}), "two pictures a minute apart are not running"


def test_the_ground_is_read_from_the_settings(caplog):
    d = early_diane('[watch]\n[watch.ground]\ngate = "' + GATE + '"\ndoor = "0.1,0.1 0.2"\nyard = 3\n')
    assert list(d.s.ground) == ["gate"] and d.s.ground["gate"]["person"][0] == (0.66, 0.303)
    assert sum("[watch.ground]" in r.message for r in caplog.records) == 2
    assert early_diane("[watch]\n").s.ground == {}


def gate_diane(monkeypatch):
    """A Diane whose gate shows what `shows` holds: {name: box}, at the moment now[0]."""
    from diane import ground, sara
    d = early_diane(TOML)
    d.s.sara_recent_minutes = 10
    w, now, shows = ground.Watch(d.s.ground["gate"]), [1000.0], {}
    monkeypatch.setattr(sara, "look_still", lambda cam, at, path, zoom=None, width=0: {"stills": [{"t": now[0]}]})
    d.vision = type("V", (), {"enabled": True, "detect": lambda self, path, model, first=False: [
        {"name": n, "conf": 0.9, "box": [(b[0] - w.part[0]) / w.part[2], (b[1] - w.part[1]) / w.part[3],
                                         b[2] / w.part[2], b[3] / w.part[3]]} for n, b in shows.items()]})()

    def look(t, **things):
        now[0] = t
        shows.clear()
        shows.update(things)
        d.ground_look("gate", w, None)
        return [d.pending["gate"].pop(0) for _ in list(d.pending["gate"])]
    return d, look


def test_a_car_that_waits_just_inside_is_an_event(monkeypatch):
    """At the first site a car stood inside the gate for 108 s before Sara's motion had it: the strip above it is
    the road's, left out on the owner's word."""
    from diane.observer import describe, merge
    d, look = gate_diane(monkeypatch)
    assert not look(1000, bicycle=CYCLIST, person=CYCLIST) and not look(1003, bicycle=CYCLIST, person=CYCLIST)
    assert not look(1010, car=CAR)
    rows = look(1011, car=CAR, bicycle=CYCLIST)
    assert len(rows) == 1 and d.ready.get_nowait() == "gate"
    r = rows[0]
    assert r["early"] and r["found_by"] == "ground" and (r["t_from"], r["t_to"], r["region_at"]) == (1010, 1011, 1011)
    g = merge("gate", [r])
    assert g["going_on"] and g["ground"] == "a vehicle"
    text = describe("gate", {}, g, d.policy.camera("gate"), None, None)[0]["text"]
    assert "a vehicle stands on it" in text and "not this site's" in text and "it has come in" in text
    assert "own watch" not in describe("gate", {}, {**g, "ground": None}, d.policy.camera("gate"), None, None)[0]["text"]
    # it goes on for a while and leaves by the road: the whole of it is looked at once more, as a row of its own
    for t in range(1014, 1041, 3):
        assert not look(t, car=CAR)
    assert not look(1043) and not look(1047)
    monkeypatch.setattr(d.s, "settle_seconds", 0)
    whole = look(1052)
    assert len(whole) == 1 and whole[0]["after_early"] == r["id"] and not whole[0]["early"]
    assert (whole[0]["t_from"], whole[0]["t_to"], whole[0]["ground"]) == (1010, 1038, "a vehicle")
    assert tuple(d.ledger.q("SELECT t_to, seconds FROM events WHERE id=?", (r["id"],))[0]) == (1038, 28)
    # one that is gone within 2 s of its early look was seen whole
    look(2000, car=CAR)
    assert len(look(2001, car=CAR)) == 1 and not look(2004) and not look(2012)
    # one that drove on into the camera's view is Sara's event by then
    look(3000, car=CAR)
    look(3001, car=CAR)
    look(3010, car=CAR)
    d.ledger.add_event("gate", {"kind": "motion", "state": "end", "t": 3016, "from": {"t": 3011}, "to": {"t": 3016},
                                "found_by": "both"}, "queued")
    assert not look(3021)
    # one that stood for longer than Sara's memory holds: nothing to look at any more
    look(4000, car=CAR)
    look(4001, car=CAR)
    for t in range(4004, 4700, 3):
        look(t, car=CAR)
    assert not look(4712)


def test_what_stays_on_the_road_is_no_evidence(monkeypatch, tmp_path):
    from diane import watch
    d, _ = gate_diane(monkeypatch)
    d.cam_info, d.cam_info_at = {"gate": {"motion_ignore": ["0,0,1,0.3333"]}}, time.time()
    def track(i, name, first, last, alive=True):
        return {"id": i, "name": name, "conf": 0.9, "frames": 20, "first": first, "last": last, "moved": 0.1,
                "alive": alive, "best": {"t": 1.0, "box": last, "conf": 0.9}}
    (tmp_path / "b.jpg").write_bytes(b"x")
    def vis():
        return {"general": {"tracks": [track(1, "bicycle", CYCLIST, CYCLIST), track(2, "car", CYCLIST, CAR)],
                            "best": {"path": str(tmp_path / "b.jpg"), "track": 1}},
                "open": {"tracks": [track(1, "person", CYCLIST, CYCLIST), track(3, "fence", CYCLIST, CYCLIST, False)],
                         "best": None}, "own": None,
                "site_in": [{"name": "car", "conf": 0.9, "box": CAR}, {"name": "person", "conf": 0.9, "box": CYCLIST}],
                "site_out": []}
    v = vis()
    assert d.leave_out("gate", v) == ["bicycle", "person"]
    assert [t["name"] for t in v["general"]["tracks"]] == ["car"] and v["open"]["tracks"] == []
    assert v["general"]["best"] is None and not (tmp_path / "b.jpg").exists(), "no picture of the cyclist"
    assert [x["name"] for x in v["site_in"]] == ["car"] and [x["name"] for x in v["site_out"]] == ["person"]
    # a camera without a ground, or one where Sara leaves nothing out: as ever
    for ini in ({"motion_ignore": []}, {}):
        d.cam_info = {"gate": ini}
        v = vis()
        assert d.leave_out("gate", v) == [] and len(v["general"]["tracks"]) == 2
    d.s.ground = {}
    d.cam_info = {"gate": {"motion_ignore": ["0,0,1,0.3333"]}}
    assert d.leave_out("gate", vis()) == []
    assert watch.sure_of([track(1, "person", CYCLIST, CYCLIST)]) == ["person"], "what a first word would have said"


def test_a_car_that_only_drove_by_is_none_that_left(monkeypatch):
    """2026-12-22: a car on the road, a second long, was told as one that had left by the gate."""
    from diane.observer import Verdict
    d, _ = gate_diane(monkeypatch)
    d.cam_info, d.cam_info_at = {"gate": {"motion_ignore": ["0,0,1,0.3333"]}}, time.time()
    road, inside = {"name": "car", "conf": 0.84, "box": CYCLIST}, {"name": "car", "conf": 0.9, "box": CAR}
    person = {"name": "person", "conf": 0.9, "box": CAR}
    says = Verdict(real=True, what="vehicle", label="a car left", count=1, severity=1, confidence=0.9, reason="r",
                   escalate=False)

    def judged(still, seconds=0.0, tracks=(), v=says, light=None, going_on=False):
        g = {"t_from": 1000.0, "t_to": 1000.0 + seconds, "going_on": going_on}
        return d.passed_by("gate", g, v, {"site_in": still, "site_out": [], "tracks_all": list(tracks), "light": light})
    out = judged([road])
    assert not out.real and out.severity == 0 and out.label == "a vehicle passed by outside" and out.reason == "r"
    assert says.real, "the observer's own answer is not changed"
    assert not judged([road], 3.4, going_on=True).real           # so far: the event is looked at again
    track = {"name": "car", "first": CYCLIST, "last": CAR, "alive": True}
    for real in (judged([road, inside]), judged([road, person]), judged([]), judged([road], 7.5),
                 judged([road], tracks=[track]), judged([road], light={"moved": 0.6}),
                 judged([road], v=says.model_copy(update={"what": "animal"}))):
        assert real.real and real.label == "a car left"
    assert not judged([road, dict(inside, fixed=True)]).real     # what always stands there is no evidence
    d.s.ground = {}
    assert judged([road]).real                                   # a camera without a ground: as ever


def test_a_ground_that_cannot_be_looked_at_is_said_once(monkeypatch, caplog):
    from diane import ground, sara, watch
    d = early_diane(TOML)
    waits, answers = [], [sara.SaraError("not_running", "off"), sara.SaraError("not_running", "off"), None, OSError("x")]

    class Stop:
        def wait(self, s):
            waits.append(round(s, 1))
            return not answers
        def is_set(self):
            return False
    d.stop = Stop()

    def look(cam, w, path):
        a = answers.pop(0)
        if a:
            raise a
    monkeypatch.setattr(d, "ground_look", look)
    caplog.set_level(logging.INFO, "diane")
    d.ground_watch("gate", d.s.ground["gate"])
    assert waits == [0, watch.GROUND_RETRY_S, watch.GROUND_RETRY_S, ground.EVERY_S, watch.GROUND_RETRY_S]
    assert sum("no look" in r.message for r in caplog.records) == 2
    assert sum("looks again, after" in r.message for r in caplog.records) == 1


def test_a_look_that_stood_in_line_is_no_slow_one(monkeypatch):
    """At the first site 15 s lay between two looks at the ground, not 3: a look had waited behind other cameras'
    clips, and four times that wait was the rest it took. A person beside a car for 8 s was never seen. The time of
    the look itself still counts: a slow computer rests."""
    from diane import ground, watch
    d = early_diane(TOML)
    now, waits, looks = [1000.0], [], [(4.3, 4.0), (0.3, 0.0), (2.0, 0.0), (5.5, 1.5), (0.1, 0.0)]
    line = [0.0]

    class Stop:
        def wait(self, s):
            waits.append(round(s, 1))
            return not looks
        def is_set(self):
            return False
    d.stop, d.vision = Stop(), type("V", (), {"in_line": lambda self: line[0]})()
    monkeypatch.setattr(watch.time, "time", lambda: now[0])

    def look(cam, w, path):
        took, line[0] = looks.pop(0)
        now[0] += took
        w.first = {"person": (now[0], {})} if took == 5.5 else {}
    monkeypatch.setattr(d, "ground_look", look)
    d.ground_watch("gate", d.s.ground["gate"])
    assert waits == [0, ground.EVERY_S, ground.EVERY_S, 8.0, ground.SURE_S, ground.EVERY_S], \
        "in line: no rest; slow by itself: a rest; seen once: asked again at once"


def test_who_waits_in_line_knows_for_how_long():
    import threading
    import time
    from diane.detector import Turn, Vision
    v = Vision.__new__(Vision)
    v.lock, v.mine, v.p = Turn(), threading.local(), type("P", (), {"poll": lambda self: None})()
    v._answer = lambda p, req: {"ok": True, "detections": []}
    assert v.in_line() == 0 and v.detect("x", "general") == [] and v.in_line() < 0.1
    stood = []

    def ask():
        v.detect("x", "general", first=True)
        stood.append(v.in_line())
    with v.lock.take():
        t = threading.Thread(target=ask)
        t.start()
        time.sleep(0.3)
    t.join()
    assert 0.2 < stood[0] < 2 and v.in_line() < 0.1, "each thread its own"

