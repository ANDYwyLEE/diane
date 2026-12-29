"""Things in one of a few states, read in a camera's picture (src/diane/states.py): a drawn room with two doors."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

np = pytest.importorskip("numpy")
from diane import cli, config, read, sara, states, wake  # noqa: E402

T = 1798000000.0
DOOR, INNER = "0.05,0.1,0.2,0.8", "0.5,0.2,0.16,0.6"        # where the two are in the picture


def leaf(d, x, y, w, h, opened, wood, glass):
    """Two leaves of panes; the open one has turned and covers part of the other, one that is ajar has turned a little."""
    halves = {False: ((x, w // 2 - 4), (x + w // 2, w // 2 - 4)), True: ((x, int(w * 0.72)), (x + int(w * 0.8), w // 6)),
              "ajar": ((x, int(w * 0.36)), (x + w // 2, w // 2 - 4))}[opened]
    for x0, lw in halves:
        d.rectangle([x0, y, x0 + lw, y + h], fill=wood)
        for row in range(4):
            top = y + 16 + row * (h // 5)
            for i in range(2):
                pw = (lw - 24) // 2
                d.rectangle([x0 + 8 + i * (pw + 8), top, x0 + 8 + i * (pw + 8) + pw, top + h // 5 - 14], fill=glass)


def room(door=False, inner=False, dx=0, dy=0, wood=60, glass=230, wall=120, person=None, other=False, dim=1.0):
    """The camera's picture; turned by dx, dy pixels of 1920 x 1080."""
    im = Image.new("L", (4000, 1700), wall)
    d, rng = ImageDraw.Draw(im), np.random.default_rng(9 if other else 5)
    for _ in range(140):
        x, y, w, h = (int(rng.integers(0, 3900)), int(rng.integers(0, 1600)), *(int(n) for n in rng.integers(30, 220, 2)))
        d.rectangle([x, y, x + w, y + h], outline=int(rng.integers(20, 240)), width=7,
                    fill=int(rng.integers(20, 240)) if rng.integers(0, 2) else None)
    x0, y0 = 1000, 300
    if not other:
        for box, opened in ((DOOR, door), (INNER, inner)):
            x, y, w, h = (float(n) for n in box.split(","))
            x, y, w, h = x0 + int(x * 1920) + 20, y0 + int(y * 1080) + 20, int(w * 1920) - 40, int(h * 1080) - 40
            d.rectangle([x - 20, y - 20, x + w + 20, y + h + 20], fill=wall)
            leaf(d, x, y, w, h, opened, wood, glass)
    if person:
        px = x0 + int(person * 1920)
        d.rectangle([px - 220, y0 + 150, px + 220, y0 + 1080], fill=30)
        d.ellipse([px - 90, y0 + 20, px + 90, y0 + 200], fill=95)
    a = np.asarray(im.crop((x0 + dx, y0 + dy, x0 + dx + 1920, y0 + dy + 1080)), np.float32) * dim
    a += np.random.default_rng(1).normal(0, 2, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


@pytest.fixture(autouse=True)
def camera(tmp_path, monkeypatch):
    """Sara gives the picture that is in camera["hall"]; how often it was asked is in camera["asked"]."""
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    cam = {"hall": room(), "asked": 0}

    def look_still(camera, at, path, zoom=None, width=1280):
        cam["asked"] += 1
        if cam.get(camera) is None:
            raise sara.SaraError("not_held", f"{camera}: that moment is not held")
        im = cam[camera]
        im.resize((width, round(width * 9 / 16)), Image.Resampling.BOX).save(path, quality=92)
    monkeypatch.setattr(states.sara, "look_still", look_still)
    return cam


def two_doors(camera):
    states.add("front-door", "hall", DOOR, "shut,open", "open=10m")
    states.add("inner-door", "hall", INNER, "shut,open", None)
    for name in ("front-door", "inner-door"):
        states.is_(name, "shut")
    camera["hall"] = room(door=True, inner=True)
    for name in ("front-door", "inner-door"):
        states.is_(name, "open")


def says(name="front-door"):
    return states.now(name)["now"]


def test_one_reference_of_each_and_the_light_does_not_matter(camera):
    t = states.add("front-door", "hall", DOOR, "shut,open", None)
    with Image.open(t.dir / "where.jpg") as im:                                     # the frame is where it was asked for
        assert im.size == (1280, 720) and im.getpixel((65, 400))[2] < 90 < im.getpixel((65, 400))[0]
    assert says() == "no references"
    states.is_("front-door", "shut")
    r = states.now("front-door")
    assert r["now"] == "no references" and "open" in r["why"]        # half of them: nothing is said
    camera["hall"] = room(door=True)
    f = states.is_("front-door", "open")
    assert f.name.startswith("open-") and f.exists()
    for light in ({}, {"glass": 30, "wood": 90, "wall": 150}, {"glass": 100, "wood": 45, "wall": 80, "dim": 0.5}):
        for opened in (False, True):
            camera["hall"] = room(door=opened, **light)
            r = states.now("front-door")
            assert r["now"] == ("open" if opened else "shut"), (light, r)
            assert r["most_like"].startswith(r["now"])


def test_a_turn_of_the_camera_is_found_and_a_large_one_said(camera):
    two_doors(camera)
    for dx, dy in ((66, 42), (-90, 60), (-300, 0), (-120, -180)):
        for opened in (False, True):
            camera["hall"] = room(door=opened, inner=not opened, dx=dx, dy=dy)
            assert says() == ("open" if opened else "shut"), (dx, dy)
            assert says("inner-door") == ("shut" if opened else "open"), (dx, dy)
    camera["hall"] = room(door=True, dx=-300)                                       # and the frame goes with it
    with Image.open(states.now("front-door")["where"]) as im:
        assert im.getpixel((265, 400))[2] < 90 < im.getpixel((265, 400))[0]
    camera["hall"] = room(door=True, dx=300)                         # half of it is out of the picture
    assert says() == "out of the picture" and says("inner-door") == "shut"
    camera["hall"] = room(other=True)
    assert says() == "another view" and "diane states place front-door" in states.now("front-door")["why"]
    camera["hall"] = Image.new("L", (1920, 1080), 3)
    assert says() == "dark"
    camera["hall"] = None
    assert says() == "no picture"


def test_somebody_before_it_hides_it_and_the_state_holds(camera):
    two_doors(camera)
    eye, thing, t = states.Eye("front-door"), states.Thing("front-door"), T
    camera["hall"], w = room(door=True), states.Watch(lambda ev: None)
    d = config.DATA
    for _ in range(2):
        w.round(d)
    assert thing.holds()["state"] == "open"
    camera["hall"] = room(door=True, person=0.15)
    w.round(d)
    r = states.told(thing, thing.holds())
    assert (r["state"], r["now"], r["sure"]) == ("open", "hidden", False)
    assert r["line"].startswith("open since at least ") and "hidden now" in r["line"]
    assert eye and t


def test_one_still_a_camera_for_all_its_things(camera):
    two_doors(camera)
    camera["asked"] = 0
    assert states.Watch(lambda ev: None).round(config.DATA) == 2 and camera["asked"] == 1


def goes(thing, looks, start=T, waiting=None):
    """looks: a state a minute; the events that were made: [(minute, moment, state)]"""
    waiting, out = [] if waiting is None else waiting, []
    for i, now in enumerate(looks):
        if now is None:                                              # nobody looked
            continue
        t = start + 60 * i
        s, events, new = states.follow(thing, {"now": now, "like": {}, "ref": None}, t, waiting)
        states._write(thing.dir / "state.json", s)
        out += [(i, e["moment"], e["data"]["state"]) for e in events]
    return out


def test_told_after_its_time_once_and_when_it_ends(camera):
    states.add("front-door", "hall", DOOR, "shut,open", "open=10m")
    t = states.Thing("front-door")
    assert goes(t, ["shut"] * 3 + ["open"] + ["shut"] * 3) == []                    # one look alone makes no state
    assert goes(t, ["open"] * 9 + ["shut"] * 3, T + 3600) == []                     # not for ten minutes
    # open from minute 0, somebody before it now and then, told at 10 and once; shut at 20 is sure at 21
    looks = ["open"] * 5 + ["hidden"] * 2 + ["open"] * 13 + ["shut"] * 5
    assert goes(t, looks, T + 7200) == [(10, "start", "open"), (21, "end", "open")]
    s = t.holds()
    assert s["state"] == "shut" and s["since"] == T + 7200 + 20 * 60 and s["since_known"]


def test_what_nobody_saw_is_not_counted(camera):
    states.add("front-door", "hall", DOOR, "shut,open", "open=10m")
    t = states.Thing("front-door")
    assert goes(t, ["open"] * 4 + [None] * 60 + ["open"] * 9) == []                 # an hour without a look
    assert not t.holds()["since_known"] and "at least" in states.told(t, t.holds())["line"]
    assert goes(t, ["open"] * 4, T + 73 * 60) == [(1, "start", "open")]


def test_a_view_that_is_not_known_any_more_is_told_once(camera):
    states.add("front-door", "hall", DOOR, "shut,open", "open=10m")
    t = states.Thing("front-door")
    out = goes(t, ["shut"] * 3 + ["another view"] * 90)
    assert out == [(33, "start", "unknown")]
    assert goes(t, ["dark"] * 90, T + 9000) == []                                   # the night is no news
    assert t.holds()["state"] == "shut"


def test_the_watch_tells_with_a_picture_and_takes_changes_at_once(camera, monkeypatch):
    two_doors(camera)
    events = []
    w, d = states.Watch(events.append), config.DATA
    clock = [T]
    monkeypatch.setattr(states.time, "time", lambda: clock[0])
    camera["hall"] = room(door=True)

    def minutes(n):
        for _ in range(n):
            w.round(d)
            clock[0] += 60
    minutes(12)
    assert [(e["camera"], e["moment"], e["data"]["thing"]) for e in events] == [("hall", "start", "front-door")]
    assert "10 minutes" in events[0]["text"]
    with Image.open(events[0]["data"]["picture"]) as im:                            # the door alone
        assert im.size == (384, 864)
    item = wake.site_event_item("states", events[0], None)
    assert item["picture"] == str(Path(events[0]["data"]["picture"]).resolve()) and item["picture_small"]
    states.tell("inner-door", "shut=0s")                                            # heard from the next look on
    states.remove("front-door")
    minutes(1)
    assert events[-1]["data"]["thing"] == "inner-door" and len(events) == 2
    assert states.names() == ["inner-door"]
    assert (states.Thing("inner-door").dir / "last-shut.jpg").exists()


def minutes(watch, n, clock):
    for _ in range(n):
        watch.round(config.DATA)
        clock[0] += 60


@pytest.fixture
def clock(monkeypatch):
    t = [T]
    monkeypatch.setattr(states.time, "time", lambda: t[0])
    return t


def test_a_change_that_the_state_does_not_show_is_told(camera, clock):
    two_doors(camera)
    states.tell("front-door", "open=10m,change")
    events = []
    w = states.Watch(events.append)
    camera["hall"] = room()
    minutes(w, 5, clock)
    moved = clock[0]
    camera["hall"] = room(door="ajar", inner="ajar")
    minutes(w, 2, clock)
    assert events == []                                              # it may swing on
    minutes(w, 10, clock)
    assert [(e["moment"], e["data"]["thing"], e["data"]["state"], e["data"]["since"]) for e in events] == [
        ("start", "front-door", "change", moved)]                    # once, and nothing of the door that was not asked for
    assert "still reads shut (like shut 0." in events[0]["text"]
    assert states.Thing("front-door").holds()["state"] == "shut"
    was, is_now = (states.grey(events[0]["data"][k]) for k in ("before", "picture"))
    assert was.shape == is_now.shape and abs(was.astype(int) - is_now).mean() > 3
    camera["hall"] = room()                                          # and that it is as it was
    minutes(w, 3, clock)
    assert len(events) == 2 and events[1]["id"] != events[0]["id"]
    camera["hall"] = room(door=True)                                 # what has a state of its own is told by that alone
    minutes(w, 9, clock)
    assert len(events) == 2
    minutes(w, 3, clock)
    assert len(events) == 3 and events[2]["data"]["state"] == "open"


def test_the_light_is_no_change_nor_what_nobody_saw(camera, clock):
    two_doors(camera)
    states.tell("front-door", "change")
    events = []
    w = states.Watch(events.append)
    camera["hall"] = room()
    minutes(w, 4, clock)
    clock[0] += 1200                                                 # twenty minutes without a look: not compared
    camera["hall"] = room(door="ajar")
    minutes(w, 4, clock)
    assert events == []
    camera["hall"] = room(person=0.15)                               # somebody walks by: two looks are no standing still
    minutes(w, 2, clock)
    camera["hall"] = room(door="ajar")
    minutes(w, 4, clock)
    assert events == []
    stand, eye = states.Stand(), states.Eye("front-door")
    eye.read()
    was, ajar = states.view_lines(np.asarray(room())), room(door="ajar")
    other = states.view_lines(np.asarray(room(other=True)))
    for same_light in (True, False):
        shut, now = (states.cut(np.asarray(p), eye.thing.region) for p in (room(), ajar))
        for i in range(3):
            assert stand.look(eye, shut, was, T + 60 * i, "shut") is None
        told = [stand.look(eye, now, was if same_light else other, T + 60 * i, "shut") for i in range(3, 6)]
        assert told[:2] == [None, None] and (told[2] is not None) == same_light
        stand = states.Stand()


def test_a_reference_that_takes_another_state_away_is_said(camera, monkeypatch, capsys):
    """By day there is one of each; by night only the open door gets one, and the shut one is like it."""
    two_doors(camera)
    assert states.spoilt("front-door", states.Thing("front-door").refs()["open"][0]) is None
    t = states.Thing("front-door")
    states.save(states.cut(np.asarray(room()), t.region), t.dir / "last-shut.jpg")
    f = states.is_("front-door", "open")                             # (the open door again: harmless)
    assert states.spoilt("front-door", f) is None
    camera["hall"] = room()                                          # as if the shut one were hardly another picture
    code, out = run(monkeypatch, capsys, "is", "front-door", "open", "--json")
    bad = json.loads(out)["spoils"]
    assert code == 0 and bad["state"] == "shut" and set(bad["like"]) == {"shut", "open"}
    assert Path(bad["picture"]).name == "last-shut.jpg"
    states.forget("front-door", Path(json.loads(out)["reference"]).name)
    code, out = run(monkeypatch, capsys, "is", "front-door", "open")
    assert "a reference of shut in this light is missing" in out


def test_place_after_a_large_turn_puts_the_old_references_aside(camera):
    two_doors(camera)
    camera["hall"] = room(dx=-900)                                                  # the door is at 0.52 now
    assert says() == "another view"
    aside = states.place("front-door", "0.519,0.1,0.2,0.8")
    assert {f.name.split("-")[0].split(".")[0] for f in aside.iterdir()} == {"view", "shut", "open"}
    assert says() == "no references"
    states.is_("front-door", "shut")
    camera["hall"] = room(door=True, dx=-900)
    states.is_("front-door", "open")
    camera["hall"] = room(door=False, dx=-870, dy=15)
    assert says() == "shut"


def test_no_reference_is_taken_of_what_cannot_be_seen(camera):
    states.add("front-door", "hall", DOOR, "shut,open", None)
    camera["hall"] = room(other=True)
    with pytest.raises(states.StatesError, match="no reference taken"):
        states.is_("front-door", "shut")
    with pytest.raises(states.StatesError, match="one of shut, open"):
        states.is_("front-door", "ajar")


@pytest.mark.parametrize("args, says_", [
    (("Front Door", "hall", DOOR, "shut,open", None), "small letters"),
    (("door", "hall", "0.9,0,0.3,1", "shut,open", None), "in the picture"),
    (("door", "hall", "left", "shut,open", None), "X,Y,W,H"),
    (("door", "hall", DOOR, "open", None), "two to four"),
    (("door", "hall", DOOR, "shut,open", "ajar=10m"), "STATE=TIME"),
    (("door", "hall", DOOR, "shut,open", "open=soon"), "STATE=TIME"),
    (("door", "hall", DOOR, "shut,open", "change=10m"), "change, without a time"),
    (("door", "hall", DOOR, "shut,change", None), "change is no state"),
    (("door", "cellar", DOOR, "shut,open", None), "no picture from cellar")])
def test_what_cannot_be_is_said(args, says_):
    with pytest.raises(states.StatesError, match=says_):
        states.add(*args)
    assert states.names() == []


def run(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["diane", "states", *args])
    try:
        cli.main()
        code = 0
    except SystemExit as e:
        code = e.code
    return code, capsys.readouterr().out


def test_the_command_line_and_the_situation(camera, monkeypatch, capsys):
    code, out = run(monkeypatch, capsys)
    assert code == 0 and "diane states add" in out
    assert run(monkeypatch, capsys, "add", "front-door", "hall", DOOR, "--tell", "open=10m")[0] == 0
    code, out = run(monkeypatch, capsys, "is", "front-door", "shut", "--at", "-5m", "--json")
    assert code == 0 and Path(json.loads(out)["reference"]).exists()
    camera["hall"] = room(door=True)
    assert run(monkeypatch, capsys, "is", "front-door", "open")[0] == 0
    code, out = run(monkeypatch, capsys, "now", "front-door")
    assert code == 0 and "open at one look" in out and "most like open-" in out
    w = states.Watch(lambda ev: None)
    w.round(config.DATA), w.round(config.DATA)
    code, out = run(monkeypatch, capsys)
    assert ", sure" in out and "shut 1; open 1" in out and "open after 10 min" in out
    assert read.now()["states"][0]["state"] == "open"
    ref = states.Thing("front-door").refs()["open"][0].name
    assert run(monkeypatch, capsys, "forget", "front-door", ref)[0] == 0 and says() == "no references"
    code, out = run(monkeypatch, capsys, "tell", "front-door", "open=10m,change")
    assert code == 0 and "open after 10 min, a change that its state does not show" in out
    assert run(monkeypatch, capsys, "tell", "front-door", "none")[0] == 0 and states.Thing("front-door").tell == {}
    assert run(monkeypatch, capsys, "place", "front-door")[0].startswith("diane states place NAME")
    assert "no thing named" in run(monkeypatch, capsys, "now", "garage")[0]
    camera["hall"] = None
    code, out = run(monkeypatch, capsys, "is", "front-door", "open", "--at", "03:00", "--json")
    assert code == 1 and "not held" in json.loads(out)["message"]                    # Sara's own reason
    assert run(monkeypatch, capsys, "remove", "front-door", "--json")[0] == 0 and states.names() == []


def test_the_watch_ends_with_diane(camera):
    stop = threading.Event()
    th = threading.Thread(target=states.Watch(lambda ev: None).run, args=(stop,), daemon=True)
    th.start()
    time.sleep(0.05)
    stop.set()
    th.join(5)
    assert not th.is_alive()


def test_without_a_thing_numpy_is_not_needed():
    """An installation that was not renewed runs on: the module is read only where a thing is set."""
    src = str(Path(states.__file__).resolve().parent.parent)
    code = ("import sys; sys.modules['numpy'] = None; sys.path.insert(0, %r)\n"
            "from diane import states, watch\nfrom pathlib import Path\n"
            "print(states.Watch(None).round(Path('.')), states.all_told())" % src)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert p.stdout.split() == ["0", "[]"], p.stderr
