"""Diane's parts that need no model and no camera."""
import os
import stat
import sys
import time
from pathlib import Path

import pytest



@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch, own_home):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    return tmp_path


def test_overlap_and_union():
    from diane.policy import overlap, union_area
    assert overlap((0, 0, 0.5, 0.5), (0, 0, 1, 1)) == 1
    assert overlap((0, 0, 0.5, 0.5), (0.25, 0, 1, 1)) == pytest.approx(0.5)
    assert overlap((0, 0, 0.1, 0.1), (0.5, 0.5, 0.1, 0.1)) == 0
    assert union_area([(0, 0, 0.5, 0.5), (0.25, 0, 0.5, 0.5)]) == pytest.approx(0.375)


def test_decide():
    from diane.policy import Policy
    p = Policy()
    ev = {"kind": "motion", "state": "end", "seconds": 2, "region": "0.6,0,0.2,0.3"}
    assert p.decide("cam", ev, 0).go
    p.set_camera("cam", {"ignore": ["0.5,0,0.4,0.4"]})
    d = p.decide("cam", ev, 0)
    assert not d.go and "ignored" in d.reason
    p.set_camera("cam", {"ignore": [], "watch": ["0,0.5,1,0.5"]})
    assert not p.decide("cam", ev, 0).go
    p.set_camera("cam", {"watch": [], "max_per_10min": 3})
    assert not p.decide("cam", ev, 3).go
    assert not p.decide("cam", {"kind": "sound", "state": "end"}, 0).go
    assert p.decide("cam", {"kind": "motion", "region": None, "seconds": 1}, 0).go
    p.set_camera("cam", {"sizes_only": "drop", "max_per_10min": 20})
    assert not p.decide("cam", {"kind": "motion", "region": None, "seconds": 1}, 0).go


INI = """\
# the owner's comment
[defaults]
opts = --opengl --accel cuda

[lounge]
url = rtsp://user:secret@192.0.2.1:554/x
opts = --motion-ignore 0.5625,0,0.25,0.5556 --recent 5m --events
description = Salon "bleu"

[gate]
url = rtsp://user:secret@192.0.2.2/y
opts = --recent 5m --ffmpeg "-rtsp_transport tcp" --events

[yard]
url = rtsp://192.0.2.3/z
enabled = yes
"""


def test_write_motion_keeps_the_rest(tmp_path):
    from diane import saracfg
    ini = tmp_path / "cameras.ini"
    ini.write_text(INI, encoding="utf-8")
    os.chmod(ini, 0o600)
    assert saracfg.read_motion("lounge", str(ini))["--motion-ignore"] == ["0.5625,0,0.25,0.5556"]
    before, after, backup = saracfg.write_motion("lounge", ["0.5,0,0.3,0.5"], [], str(ini))
    assert before["--motion-ignore"] == ["0.5625,0,0.25,0.5556"]
    text = ini.read_text(encoding="utf-8")
    assert "opts = --recent 5m --events --motion-ignore 0.5,0,0.3,0.5\n" in text
    assert text.replace("opts = --recent 5m --events --motion-ignore 0.5,0,0.3,0.5",
                        "opts = --motion-ignore 0.5625,0,0.25,0.5556 --recent 5m --events") == INI
    assert backup.read_text(encoding="utf-8") == INI
    from pathlib import Path
    assert backup.parent == Path.home() / ".config" / "diane" / "backups"     # beside the secrets, not in DATA
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(backup.parent).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(backup.parent.parent).st_mode) == 0o700
    if os.name != "nt":                         # Windows has no such bits (an ACL keeps who may read)
        assert stat.S_IMODE(os.stat(ini).st_mode) == 0o600 and stat.S_IMODE(os.stat(backup).st_mode) == 0o600
    # quotes in other options stay as written
    saracfg.write_motion("gate", [], ["0,0.3,1,0.7"], str(ini))
    assert 'opts = --recent 5m --ffmpeg "-rtsp_transport tcp" --events --motion-area 0,0.3,1,0.7\n' in ini.read_text(encoding="utf-8")
    # a section without opts gets one
    saracfg.write_motion("yard", ["0,0,0.2,0.2"], [], str(ini))
    assert saracfg.read_motion("yard", str(ini))["--motion-ignore"] == ["0,0,0.2,0.2"]
    # removing all motion options
    saracfg.write_motion("lounge", [], [], str(ini))
    assert saracfg.read_motion("lounge", str(ini)) == {"--motion-ignore": [], "--motion-area": []}


def test_write_motion_refuses(tmp_path):
    from diane import config, saracfg
    (config.DATA).mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text('[site]\nnever_touch = ["stream"]\n', encoding="utf-8")
    config.reload()
    ini = tmp_path / "cameras.ini"
    ini.write_text(INI + "\n[stream]\nurl = rtsp://x\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        saracfg.write_motion("stream", [], [], str(ini))
    with pytest.raises(ValueError):
        saracfg.write_motion("lounge", ["0,0,0.9,0.9"], [], str(ini))      # more than 60 % ignored
    with pytest.raises(ValueError):
        saracfg.write_motion("lounge", ["0.9,0.9,0.5,0.5"], [], str(ini))  # out of the picture
    with pytest.raises(ValueError):
        saracfg.write_motion("lounge", [], ["0,0,0.2,0.2"], str(ini))      # watched area under 10 %
    with pytest.raises(KeyError):
        saracfg.write_motion("nosuch", [], [], str(ini))
    assert ini.read_text(encoding="utf-8") == INI + "\n[stream]\nurl = rtsp://x\n"


def test_merge():
    from diane.observer import merge
    rows = [{"id": 1, "t_from": 10.0, "t_to": 12.0, "found_by": "pictures", "peak_ratio": None, "key_pictures": 1,
             "region": "0.1,0.1,0.2,0.2", "region_at": 11.0},
            {"id": 2, "t_from": 13.0, "t_to": 15.5, "found_by": "both", "peak_ratio": 4.2, "key_pictures": 2,
             "region": "0.3,0.1,0.2,0.2", "region_at": 14.0},
            {"id": 3, "t_from": 15.0, "t_to": 16.0, "found_by": "sizes", "peak_ratio": 2.0, "key_pictures": 0,
             "region": None, "region_at": None}]
    g = merge("cam", rows)
    assert (g["t_from"], g["t_to"], g["events"], g["key_pictures"]) == (10.0, 16.0, 3, 3)
    assert g["region"] == "0.3,0.1,0.2,0.2" and g["region_at"] == 14.0 and g["peak_ratio"] == 4.2


def test_ledger_and_cost():
    from diane import llm
    from diane.ledger import Ledger
    led = Ledger(":memory:")
    eid = led.add_event("cam", {"kind": "motion", "state": "end", "from": {"t": 1.0}, "to": {"t": 3.0},
                                "seconds": 2, "region": "0,0,1,1", "region_at": {"t": 2.0}}, "queued")
    row = led.q("SELECT * FROM events WHERE id=?", (eid,))[0]
    assert (row["t_from"], row["t_to"], row["region_at"]) == (1.0, 3.0, 2.0)
    u = llm.Usage(input_tokens=3000, output_tokens=300)
    c = llm.cost("claude-haiku-5-5", u)
    assert c == pytest.approx(0.00045)
    led.add_spend("claude-haiku-5-5", "triage", u, c)
    assert led.spent_today() == pytest.approx(0.00045)


def test_schemas_are_strict_enough():
    """Structured outputs take a JSON schema made from these models: they must build."""
    from diane.operator import CameraReview, EpisodeSummary, Verification
    from diane.observer import Verdict
    for m in (Verdict, Verification, CameraReview, EpisodeSummary):
        s = m.model_json_schema()
        assert s["type"] == "object" and set(s["required"]) == set(s["properties"])


def test_track_summary_and_gate():
    from diane.detector import anything_found, track_summary
    still = {"id": 1, "name": "toilet", "frames": 80, "conf": 0.5, "first": [0.2, 0.3, 0.05, 0.1],
             "last": [0.2, 0.3, 0.05, 0.1], "moved": 0.0004, "path": [[0.22, 0.35], [0.22, 0.35]], "t0": 0, "t1": 8}
    full = {"id": 2, "name": "person", "frames": 120, "conf": 0.55, "first": [0, 0, 1, 1], "last": [0, 0, 1, 1],
            "moved": 0.001, "path": [[0.5, 0.5], [0.5, 0.5]], "t0": 0, "t1": 12}
    boar = {"id": 3, "name": "wild boar", "frames": 40, "conf": 0.6, "first": [0.1, 0.6, 0.1, 0.08],
            "last": [0.5, 0.62, 0.1, 0.08], "moved": 0.28, "path": [[0.15, 0.64], [0.55, 0.66]], "t0": 1, "t1": 5}
    text = track_summary([still, full, boar], "0,0.5,1,0.5", 120)
    assert "stood still" in text and "whole picture" in text and "moved 0.28" in text and "inside the region" in text
    assert not anything_found([], [still, full], None, 0.35)
    assert anything_found([], [boar], "0,0.5,1,0.5", 0.35)
    assert not anything_found([], [boar], "0,0,0.3,0.3", 0.35)
    assert track_summary([], None, 50) == "no track in 50 frames"


def test_the_direction_of_vehicles_is_measured_by_where_their_wheels_go():
    """Two cars left the first site one behind the other; the second's round tail lamps were headlights to the observer."""
    from diane.detector import headed, way_words

    def car(first, last, name="car", **more):
        return {"id": 1, "name": name, "frames": 20, "conf": 0.9, "first": first, "last": last, "alive": True,
                "moved": abs(first[0] - last[0]) + abs(first[1] - last[1]), "t0": 0, "t1": 3, **more}
    ahead = car([0.0, 0.55, 0.40, 0.44], [0.67, 0.21, 0.15, 0.17])
    behind = car([0.0, 0.58, 0.36, 0.41], [0.36, 0.29, 0.32, 0.34])          # cut by the picture's edge: it hardly shrank
    comes = car([0.67, 0.21, 0.15, 0.17], [0.0, 0.55, 0.40, 0.44])
    passes = car([0.1, 0.20, 0.10, 0.10], [0.8, 0.21, 0.10, 0.10])
    assert [headed(t) for t in (ahead, behind, comes, passes)] == ["away", "away", "nearer", ""]
    assert headed(car([0.1, 0.5, 0.1, 0.4], [0.5, 0.3, 0.3, 0.4])) == "", "its wheels went up and it grew: not sure"
    assert headed(dict(ahead, name="person")) == "" and headed(dict(ahead, alive=False)) == ""
    (left,), (came,) = way_words([ahead, behind, ahead]), way_words([comes])
    assert "AWAY from the camera" in left["text"] and "tail lights" in left["text"] and "TOWARDS" in came["text"]
    assert way_words([ahead, dict(comes, alive=False), car([0, 0, 1, 1], [0, 0, 1, 1])]) == [left], "what stands says nothing"
    for unsure in ([], [passes], [ahead, comes], [ahead, passes], [dict(ahead, name="person")]):
        assert way_words(unsure) == []
    late = car([0.03, 0.27, 0.50, 0.48], [0.19, 0.24, 0.51, 0.51])           # the third model found the same car late
    assert headed(late) == "" and way_words([ahead, behind, late]) == [left], "two are sure, and none says the opposite"
    assert way_words([ahead, behind, late, comes]) == []


def test_what_the_light_told_is_said_last_when_the_tracks_are_not_sure():
    from diane.detector import way_words

    def car(first, last):
        return {"id": 1, "name": "car", "frames": 20, "conf": 0.9, "first": first, "last": last, "alive": True,
                "moved": abs(first[0] - last[0]) + abs(first[1] - last[1]), "t0": 0, "t1": 3}
    ahead, comes = (car(*w) for w in (([0.0, 0.55, 0.40, 0.44], [0.67, 0.21, 0.15, 0.17]), ([0.67, 0.21, 0.15, 0.17], [0.0, 0.55, 0.40, 0.44])))
    late, lit = car([0.03, 0.27, 0.50, 0.48], [0.19, 0.24, 0.51, 0.51]), "lit from behind"
    for tracks in ([], [late], [ahead, late]):
        assert way_words(tracks, lit) == [{"type": "text", "text": lit}] and way_words(tracks) == []
    assert way_words([ahead], lit) == way_words([ahead]) != [], "once is enough"
    for tracks in ([comes, late], [ahead, comes]):
        assert way_words(tracks, lit) == [], "the tracks say the opposite: nothing is sure"
    assert way_words([comes], lit) == way_words([comes])


def test_track_zoom():
    from diane.detector import track_zoom
    cat = {"id": 3, "name": "cat", "frames": 23, "conf": 0.52, "first": [0.30, 0.60, 0.05, 0.04],
           "last": [0.45, 0.58, 0.05, 0.04], "moved": 0.135, "path": [], "t0": 1, "t1": 4}
    pot = {"id": 1, "name": "potted plant", "frames": 63, "conf": 0.47, "first": [0.73, 0.0, 0.11, 0.39],
           "last": [0.73, 0.0, 0.11, 0.39], "moved": 0.0006, "path": [], "t0": 0, "t1": 8}
    x, y, w, h = track_zoom([pot, cat])
    assert x <= 0.30 and x + w >= 0.50 and y <= 0.58 and y + h >= 0.64 and w < 0.5
    assert track_zoom([pot]) is None
    x, y, w, h = track_zoom([dict(cat, first=[0.95, 0.95, 0.04, 0.04], last=[0.96, 0.96, 0.04, 0.04])])
    assert x + w <= 1.0 and y + h <= 1.0


def test_still_detections_that_are_always_there():
    """A model trained for a gate named a couch "car" and a sideboard "tractor" in most looks of five rooms (first
    site: 1,636 of 2,574 detections there, in the event's region in a fifth of the false looks): evidence in every
    look, a look forced in every false episode. The same name at the same place in most of the camera's looks for
    hours is a fixed thing or a false box: named apart, no evidence."""
    import json
    import time
    from diane.detector import anything_found, fixed_names, mark_fixed, split_by_region, summary
    from diane.episodes import seen_names
    from diane.ledger import Ledger
    now = time.time()
    couch = {"name": "car", "conf": 0.62, "box": [0.2, 0.5, 0.3, 0.3]}
    board = {"name": "tractor", "conf": 0.55, "box": [0.7, 0.4, 0.2, 0.2]}

    def look(*dets):
        return [dict(d) for d in dets]
    hours = [70, 30, 20, 9, 8, 7, 5, 3, 2, 1]
    earlier = [(now - h * 3600, look(couch, board) if i % 3 else look(board)) for i, h in enumerate(hours)]
    cat = {"name": "cat", "conf": 0.7, "box": [0.25, 0.55, 0.1, 0.1]}
    shifted = {"name": "car", "conf": 0.8, "box": [0.6, 0.1, 0.3, 0.3]}                 # a car, elsewhere
    dets = mark_fixed(look(couch, board, cat, shifted), earlier, now)
    assert [d.get("fixed", False) for d in dets] == [True, True, False, False]
    assert summary(dets) == "car 0.80, cat 0.70" and fixed_names(dets) == "car, tractor"
    assert fixed_names(look(couch, cat)) == "" and summary(mark_fixed(look(couch), earlier, now)) == "nothing"
    chairs = [{"name": "chair", "conf": 0.9 - i / 100, "box": [i / 10, 0.5, 0.05, 0.1]} for i in range(6)]
    assert summary(chairs + look(cat)) == "chair x6 0.90, cat 0.70", "six chairs do not push the cat out"
    inside, outside = split_by_region(dets, "0.1,0.4,0.5,0.5")
    assert [d["name"] for d in inside] == ["car", "cat"] and inside[0]["fixed"]
    assert anything_found(inside, [], None, 0.35) and not anything_found(inside[:1], [], None, 0.35)
    assert seen_names({"site_in": inside}) == {"cat"} and seen_names({"site_in": look(couch)}) == {"car"}
    # too few looks, a thing there only since two hours, a share under a half: not fixed
    assert not any(d.get("fixed") for d in mark_fixed(look(couch, board), earlier[:7], now))
    recent = [(now - m * 60, look(couch)) for m in range(10, 130, 10)]
    assert not any(d.get("fixed") for d in mark_fixed(look(couch), recent, now)), "a car parked for a visit"
    rare = [(now - h * 3600, look(couch) if i < 4 else look()) for i, h in enumerate(hours)]
    assert not any(d.get("fixed") for d in mark_fixed(look(couch), rare, now))
    # counted from the thing's first look: a camera's stills got another model 8 hours ago, which calls the couch
    # "couch"; three days of looks with "car" before that do not keep it from being fixed
    before = [(now - h * 3600, look(couch, board)) for h in range(70, 8, -2)]
    renamed = dict(couch, name="couch")
    after = [(now - h * 3600, look(renamed)) for h in (8, 7.5, 7, 6, 5, 4, 3, 2, 1)]
    assert mark_fixed(look(renamed), before + after, now)[0].get("fixed")
    assert not mark_fixed(look(renamed), before + after[-7:], now)[0].get("fixed"), "seven looks, 5 h: not yet"
    # the ledger gives the camera's earlier looks, also those with nothing, and their fixed ones
    led = Ledger()
    for i, (cam, ago, ins, outs, full) in enumerate([
            ("room", 3600, [dict(couch, fixed=True)], [board], "f.jpg"), ("room", 1800, [], [], "f.jpg"),
            ("room", 900, [couch], [], ""), ("gate", 600, [cat], [], "f.jpg"), ("room", 90 * 3600, [couch], [], "f.jpg")]):
        eid = led.add_event(cam, {"kind": "motion", "from": {"t": now - ago}, "to": {"t": now - ago}}, "triaged")
        led.insert("detections", event_id=eid, full=full, inside=json.dumps(ins), outside=json.dumps(outs),
                   created=now - ago)
    got = led.earlier_detections("room", now - 72 * 3600)
    assert [[d["name"] for d in dets] for _, dets in got] == [["car", "tractor"], []], "no still: no look of the detector"
    assert abs(got[0][0] - (now - 3600)) < 1


def test_tracks_that_stay_and_stir():
    """A cat at its bowl travels nowhere, and the picture changes under its box: the vision server calls it alive.
    The observer reads it before the furniture, and the zoom goes to it when nothing travelled."""
    from diane.detector import alive, anything_found, track_summary, track_zoom
    T = lambda i, name, frames, moved, stir, n, live, box: {
        "id": i, "name": name, "frames": frames, "conf": 0.6, "first": box, "last": box, "moved": moved,
        "stir": stir, "stir_frames": n, "alive": live, "path": [[0.3, 0.3], [0.3, 0.3]], "t0": 0, "t1": 6}
    things = [T(i, n, 60, 0.0002, 0.0, 0, False, [0.1 * i, 0.1, 0.08, 0.1])
              for i, n in enumerate(["tv", "clock", "couch", "clock", "refrigerator", "bowl", "chair", "vase"])]
    cat = T(20, "cat", 58, 0.004, 0.62, 36, True, [0.10, 0.52, 0.05, 0.07])
    duck = T(21, "bird", 30, 0.001, 0.0, 0, False, [0.6, 0.6, 0.03, 0.03])                 # asleep: not alive
    text = track_summary(things + [duck, cat], None, 60)
    assert text.startswith("cat #20 in 58/60 frames") and "stirred (the picture changed under it in 36" in text
    assert "stood still with nothing changing under them" in text and "clock x2" in text and "bird" in text
    assert "tv #0" not in text                      # furniture by name alone
    assert alive(cat) and not alive(duck) and not alive(things[0])
    x, y, w, h = track_zoom(things + [duck, cat])
    assert x <= 0.10 and x + w >= 0.15 and y <= 0.52 and y + h >= 0.59 and w < 0.3
    walker = dict(T(22, "person", 12, 0.2, 0.9, 10, True, [0.5, 0.3, 0.1, 0.4]), last=[0.8, 0.3, 0.1, 0.4])
    x, y, w, h = track_zoom([cat, walker])          # what travelled comes before what stirred, however short
    assert x <= 0.5 and x + w >= 0.9
    assert track_zoom(things + [duck]) is None
    # with a region from Sara: the stirring thing takes the zoom only when it lies in it; a traveller always does
    assert track_zoom([cat], "0,0.4,0.3,0.4") is not None and track_zoom([cat], "0.5,0,0.5,0.5") is None
    assert track_zoom([cat, walker], "0,0,0.2,0.2") is not None
    assert not anything_found([], [cat], None, 0.35)    # the gate and the second look count what travelled
    drift = dict(T(23, "couch", 80, 0.04, 0.0, 0, False, [0.5, 0.6, 0.3, 0.3]), last=[0.54, 0.6, 0.3, 0.3])
    assert not anything_found([], [drift], None, 0.35) and track_zoom([drift]) is None
    assert "couch #23" not in track_summary([drift, cat], None, 80)      # a box drifting on furniture: furniture
    # tracks kept before the server measured the change: their travel alone, the old words
    old = {k: v for k, v in cat.items() if k not in ("stir", "stir_frames", "alive")}
    assert not alive(old) and "stood still" in track_summary([old], None, 60)


def test_vision_server_change_under_a_box():
    """The picture's change under a box: a thing that stirs, furniture, and a light that changes everything."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    import importlib.util
    spec = importlib.util.spec_from_file_location("vision_server", Path(__file__).parent.parent / "tools" /
                                                  "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)
    rng = np.random.default_rng(1)
    base = rng.integers(60, 70, (360, 640, 3), dtype=np.uint8)
    cat, couch = [0.10, 0.50, 0.10, 0.20], [0.50, 0.50, 0.30, 0.30]

    def clip(light=False):
        change, seen = vs.Change(), {"cat": 0, "couch": 0, "n": 0}
        for i in range(20):
            img = base.copy()
            x = 70 + (i % 4) * 6                               # a dark thing shifting inside the cat's box
            img[190:240, x:x + 30] = 10
            if light and i >= 10:                              # a lamp goes on over the right of the room
                img[:, 384:] = (img[:, 384:].astype(int) + 60).clip(0, 255).astype(np.uint8)
            mask, wide = change.step(img)
            if mask is None:
                continue
            seen["n"] += 1
            seen["cat"] += vs.Change.under(mask, wide, cat)[1]
            seen["couch"] += vs.Change.under(mask, wide, couch)[1]
            seen["couch changed"] = seen.get("couch changed", 0) + vs.Change.under(mask, wide, couch)[0]
        return seen

    seen = clip()
    assert seen["n"] == 17 and seen["cat"] >= 12 and seen["couch"] == 0 and seen["couch changed"] == 0
    lit = clip(light=True)
    assert lit["couch changed"] == 3 and lit["couch"] == 0     # all around it changed as well: it did not stir
    assert lit["cat"] >= 12
    big = [0.0, 0.2, 0.6, 0.7]                                 # a thing over much of the picture stirs too
    mask = np.zeros((180, 320), bool)
    mask[60:150, 20:180] = True
    assert vs.Change.under(mask, float(mask.mean()), big) == (True, True)
    assert vs.inside([0.6, 0.1, 0.1, 0.1], [0.5, 0.0, 0.5, 0.5]) == pytest.approx(1.0)
    assert vs.inside([0.45, 0.1, 0.1, 0.1], [0.5, 0.0, 0.5, 0.5]) == pytest.approx(0.5)
    assert vs.inside([0.1, 0.6, 0.1, 0.1], [0.5, 0.0, 0.5, 0.5]) == 0.0


def test_a_strong_light_that_travels_through_a_dark_picture_is_told():
    """A car that came in by night in the rain was glare in every still, "a cat" to the object models and "insect or
    web" to the observer (2026-12-21); its lights had crossed the picture."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    import importlib.util
    from diane import detector
    spec = importlib.util.spec_from_file_location("vision_server", Path(__file__).parent.parent / "tools" /
                                                  "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)

    def clip(places, base=4, size=60):
        """10 pictures a second, a shining square at each of these places in turn (None: none there)."""
        change, light = vs.Change(), vs.Light()
        for i, at in enumerate([None] * 5 + places + [None] * 5):
            img = np.full((360, 640, 3), base, np.uint8)
            img[4:14, 560:630] = 255                       # the clock in the picture
            if at:
                x, y = int(at[0] * 640), int(at[1] * 360)
                img[max(0, y - size // 2):y + size // 2, max(0, x - size // 2):x + size // 2] = 255
            change.step(img)
            light.step(change.grey, i / 10)
        return light.told()
    way = [(0.85 - 0.75 * i / 29, 0.25 + 0.55 * i / 29) for i in range(30)]
    light = clip(way)
    assert light["moved"] == pytest.approx(0.65, abs=0.03) and 0.01 < light["part"] < 0.03 and len(light["path"]) == 6
    assert light["path"][0] == [0.5, pytest.approx(0.85, abs=0.03), pytest.approx(0.25, abs=0.03)]
    assert light["path"][-1] == [3.4, pytest.approx(0.10, abs=0.02), pytest.approx(0.80, abs=0.02)]
    said = detector.light_words(light, 1797877108.0)
    at = time.strftime("%H:%M:%S", time.localtime(1797877108.5))
    assert f"{at} at (0.8" in said and "a strong light travelled through the dark picture" in said
    assert "0.5 s at (0.8" in detector.light_words(light, None)
    # one that stays (a car that waits at the gate, a lamp), a small one, a passing blink, a picture that is not dark
    assert clip([(0.85, 0.25)] * 30)["moved"] == 0 and detector.light_words(clip([(0.85, 0.25)] * 30), None) is None
    assert clip(way, size=20) is None and clip(way[:3]) is None and clip(way, base=70) is None
    assert not detector.travelling_light(None) and detector.light_words(None, 0) is None


def test_ground_lit_before_any_lamp_shows_tells_that_the_car_came_from_behind_the_camera():
    """A guest's car left on an evening; the early look saw its bright tail lights and said "came in" (2026-12-24)."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    import importlib.util
    from diane import detector
    spec = importlib.util.spec_from_file_location("vision_server", Path(__file__).parent.parent / "tools" /
                                                  "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)

    def clip(steps, base=4):
        """10 pictures a second; steps: (how many pictures, the lower half lit, the upper half lit, lamps shown)."""
        change, light, i = vs.Change(), vs.Light(), 0
        for n, low, high, lamps in steps:
            for _ in range(n):
                img = np.full((360, 640, 3), base, np.uint8)
                img[4:14, 560:630] = 255                   # the clock in the picture
                if high:
                    img[60:170, 420:600] = 90
                if low:
                    img[200:350, 60:500] = 90
                if lamps:
                    img[150:190, 250:290] = img[150:190, 380:420] = 255
                change.step(img)
                light.step(change.grey, i / 10)
                i += 1
        return light.behind()
    dark, ground, car = (20, 0, 0, 0), (18, 1, 0, 0), (10, 1, 0, 1)
    assert clip([dark, ground, car]) == 2.0
    assert clip([dark, (10, 0, 1, 0), (5, 0, 1, 1), car]) is None      # it comes in: its lamps show first
    assert clip([dark, ground]) is None                                # no lamp after it: a lamp switched on somewhere
    assert clip([dark, (3, 1, 0, 0), car]) is None and clip([dark, (80, 1, 0, 0), car]) is None
    assert clip([dark, ground, car], base=70) is None                  # not dark
    said = detector.behind_words(2.0, 1797877108.0)
    assert time.strftime("%H:%M:%S", time.localtime(1797877110.0)) in said and "drives AWAY from the camera" in said
    assert detector.behind_words(None, 0) is None and "2.0 s" in detector.behind_words(2.0, None)


def test_the_line_before_the_local_models():
    """One request at a time, in the order they came; those of a camera that goes first before all that wait."""
    import threading
    from diane.detector import Turn
    turn, went, busy = Turn(), [], []

    def ask(name, first):
        with turn.take(first):
            busy.append(name)
            assert len(busy) == 1
            went.append(name)
            busy.remove(name)
    threads = []
    with turn.take():
        for i, (name, first) in enumerate((("pond 1", False), ("pond 2", False), ("gate 1", True), ("pond 3", False),
                                           ("gate 2", True))):
            threads.append(threading.Thread(target=ask, args=(name, first)))
            threads[-1].start()
            end = time.time() + 5
            while turn.waiting() <= i and time.time() < end:
                time.sleep(0.002)
        assert turn.waiting() == 5 and went == []
    for t in threads:
        t.join(5)
    assert went == ["gate 1", "gate 2", "pond 1", "pond 2", "pond 3"] and turn.waiting() == 0
    with pytest.raises(ValueError):
        with turn.take():
            raise ValueError
    with turn.take():                                  # a request that failed gave its place back
        pass


def test_whose_looks_go_first(tmp_path):
    from diane import attention, config, ledger
    from diane.watch import Diane
    d = Diane.__new__(Diane)
    d.s = config.Settings()
    d.s.ground = {"gate": {}}
    d.attention = attention.Attention(ledger.Ledger(tmp_path / "l.sqlite3"))
    assert d.goes_first("gate") and not d.goes_first("pond") and not d.goes_first("desk")
    d.attention.rules = lambda now=None: [{"mode": "hear", "cameras": ["desk"]}, {"mode": "quiet", "cameras": ["pond"]},
                                          {"mode": "hear", "cameras": ["*"]}]
    assert d.goes_first("desk") and not d.goes_first("pond")


def test_wants_verify(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from diane import config
    from diane.watch import Diane
    d = Diane.__new__(Diane)
    d.s = config.Settings()
    vis = {"site_in": [], "tracks_all": []}
    V = lambda **k: SimpleNamespace(**{"severity": 2, "confidence": 0.4, "escalate": False, **k})
    assert d.wants_verify(V(severity=3, confidence=0.1), vis, None) == "severity 3"
    assert d.wants_verify(V(severity=1), vis, None) is None
    assert d.wants_verify(V(confidence=0.7), vis, None) == "sure enough"
    assert d.wants_verify(V(), vis, None) is None
    boar = {"id": 1, "name": "wild boar", "frames": 30, "conf": 0.5, "first": [0.1, 0.6, 0.1, 0.1],
            "last": [0.4, 0.6, 0.1, 0.1], "moved": 0.2, "path": [], "t0": 0, "t1": 3}
    assert d.wants_verify(V(), {"site_in": [], "tracks_all": [boar]}, "0,0.5,1,0.5") == "local evidence"
    assert d.wants_verify(V(severity=1, escalate=True, confidence=0.8), vis, None) == "sure enough"


def test_a_camera_never_touched_is_still_watched():
    """An installer put its one camera in never_touch to protect it, and Diane looked at nothing for 53 minutes
    (12-19): never_touch only keeps her from changing or restarting it; [watch] cameras and skip decide what is
    watched, and `diane status --json` says the same."""
    from diane import config, read
    from diane.watch import Diane
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text('[site]\nnever_touch = ["stream"]\n', encoding="utf-8")
    d = Diane.__new__(Diane)
    d.s = config.reload()
    assert d.watched("stream") and d.watched("gate") and not d.watched(None)
    assert read.status()["watched"] == "all"
    (config.DATA / "diane.toml").write_text('[site]\nnever_touch = ["stream"]\n[watch]\ncameras = ["gate"]\n',
                                            encoding="utf-8")
    d.s = config.reload()
    assert d.watched("gate") and not d.watched("stream")
    assert read.status()["watched"] == ["gate"]
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_a_cameras_stills_can_have_a_model_of_their_own(monkeypatch, caplog):
    """A model trained for a gate (vehicles, tractors, the wood's animals, by night) saw every camera's still: in
    the rooms it called couches "car" and found a fraction of the cats and persons the general model finds (first
    site: animals on 126 of 1,078 stills against 586, persons 16 against 88 of 159). [vision.models.NAME] gives a
    model the cameras it is for; the others keep site_model, else the general one."""
    from pathlib import Path
    from diane import config, detector
    (Path.home() / "models").mkdir()
    (Path.home() / "models" / "gate.pt").write_bytes(b"")
    d = skip_diane('''
[vision]
python = "/nowhere/python"
[vision.models.gate]
path = "~/models/gate.pt"
about = "vehicles, tractors and the wood's animals at a gate, day and night"
cameras = ["gate", "drive"]
[vision.models.hens]
path = "yolo11x.pt"
cameras = "henhouse"
[vision.models.general]
path = "x.pt"
[vision.models.nopath]
cameras = ["a"]
[vision.models.gone]
path = "~/models/gone.pt"
cameras = ["yard"]
''')
    s = d.s
    assert list(s.still_models) == ["gate", "hens"], \
        "left out: a name of the server's own, one without a path, one whose file is not there"
    assert "gone.pt is not there" in caplog.text and s.still_model("yard")[0] == "general"
    assert s.still_models["gate"]["path"] == str(Path.home() / "models" / "gate.pt")
    assert s.still_models["hens"]["cameras"] == ["henhouse"]
    assert s.still_model("gate") == ("gate", "this camera's own model (vehicles, tractors and the wood's animals at "
                                             "a gate, day and night)")
    assert s.still_model("drive")[0] == "gate" and s.still_model("henhouse") == (
        "hens", "this camera's own model (trained for this site)")
    assert s.still_model("lounge") == ("general", "YOLO26x (COCO)") and s.still_model(None)[0] == "general"
    args = detector.Vision().args
    assert args[args.index("--model") + 1] == f"gate={s.still_models['gate']['path']}" and args.count("--model") == 2
    assert "--site-model" not in args
    # with a site model too: the cameras no model names get it, as before
    d = skip_diane('''
[vision]
python = "/nowhere/python"
site_model = "/models/site.pt"
site_model_about = "COCO plus fox"
[vision.models.gate]
path = "gate.pt"
cameras = ["gate"]
''')
    assert d.s.still_model("lounge") == ("site", "site model (COCO plus fox)") and d.s.still_model("gate")[0] == "gate"
    args = detector.Vision().args
    assert args[args.index("--site-model") + 1] == str(Path("/models/site.pt")) and "gate=gate.pt" in args
    assert skip_diane("").s.still_models == {} and skip_diane("").s.still_model("gate") == ("general", "YOLO26x (COCO)")


def test_the_vision_server_takes_models_of_the_sites_own():
    import importlib.util
    from diane import config
    spec = importlib.util.spec_from_file_location("vision_server", config.HOME / "tools" / "vision_server.py")
    vs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vs)
    a = vs.settings(["--site-model", "/m/site.pt", "--model", "gate=/m/gate.pt", "--model", "open=/m/x.pt",
                     "--model", "hens=~/hens.pt", "--conf", "0.3"])
    assert vs.MODELS["gate"] == "/m/gate.pt" and vs.MODELS["site"] == "/m/site.pt" and "~" not in vs.MODELS["hens"]
    assert vs.MODELS["open"] != "/m/x.pt", "the server's own names stay its own"
    assert a.conf == 0.3 and vs.settings([]).site_model == "" and vs.MODELS["site"] is None


def test_the_vision_server_gives_idle_memory_back(tmp_path):
    """Once nothing was asked for a while, not between two requests that follow each other, and not without a GPU."""
    import subprocess
    import sys
    from diane import config
    (tmp_path / "run.py").write_text(f"""
import sys, types
sys.path.insert(0, {str(config.HOME / "tools")!r})
import vision_server as vs
from pathlib import Path
vs.HOME, vs.IDLE_S = Path({str(tmp_path)!r}), 1.0
vs.give_back()                                                  # nothing loaded yet: nothing to give
torch = types.ModuleType("torch")
torch.cuda = types.SimpleNamespace(is_initialized=lambda: True, empty_cache=lambda: print("GIVEN", file=sys.stderr, flush=True))
sys.modules["torch"] = torch
sys.argv = ["vision_server.py"]
vs.main()
""", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(tmp_path / "run.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert "ready" in p.stdout.readline()
        for _ in range(3):                                      # three in a row: one giving back after the last
            p.stdin.write('{"op": "detect"}\n')
            p.stdin.flush()
            assert '"ok": false' in p.stdout.readline()
        assert p.stderr.readline().strip() == "GIVEN"
        p.stdin.write('{"op": "detect"}\n')                     # and the server answers after it
        p.stdin.flush()
        assert '"ok": false' in p.stdout.readline()
        out, err = p.communicate(timeout=20)                    # its input ends: it ends too, no timer holds it
        assert "GIVEN" not in err and p.returncode == 0
    finally:
        p.kill()


def skip_diane(toml: str):
    from diane import config
    from diane.watch import Diane
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text(toml, encoding="utf-8")
    d = Diane.__new__(Diane)
    d.s = config.reload()
    d.unwatched_told = set()
    return d


def test_watch_skip_wins_over_cameras_and_never_touch_stays_apart(monkeypatch, capsys):
    """[watch] skip: a camera never looked at, every other one watched as before; where cameras and skip both name
    one, skip wins; never_touch decides nothing about watching. `diane status` names the skipped ones."""
    from diane import cli, config, read
    d = skip_diane('[site]\nnever_touch = ["gate"]\n[watch]\nskip = ["stream"]\n')
    assert d.watched("gate") and d.watched("new") and not d.watched("stream")
    st = read.status()
    assert st["watched"] == "all" and st["skipped"] == ["stream"]
    monkeypatch.setattr(sys, "argv", ["diane", "status"])
    cli.main()
    assert "watched: all cameras but stream; skipped: stream" in capsys.readouterr().out
    d = skip_diane('[watch]\ncameras = ["gate", "stream"]\nskip = ["stream"]\n')
    assert d.watched("gate") and not d.watched("stream") and not d.watched("new")
    st = read.status()
    assert st["watched"] == ["gate"] and st["skipped"] == ["stream"]
    assert d.s.watching() == "gate"
    d = skip_diane("")
    assert read.status()["skipped"] == [] and d.s.watching() == "all cameras"
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_a_skipped_camera_is_not_reviewed():
    from types import SimpleNamespace
    from diane import config
    d = skip_diane('[watch]\nskip = ["stream"]\n[operator]\nreview_min_events = 1\n')
    d.ledger = SimpleNamespace(q=lambda sql, args=(): [("gate",), ("stream",)] if "DISTINCT" in sql else [(5,)],
                               last_review=lambda cam: 0)
    assert d.review_due() == ["gate"]
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_an_unwatched_camera_s_events_are_said_once_a_run(caplog):
    import logging
    from diane import config
    d = skip_diane('[watch]\ncameras = ["gate", "stream"]\nskip = ["stream"]\n')
    with caplog.at_level(logging.INFO, logger="diane"):
        for _ in range(3):
            d.take("stream", {"kind": "motion", "state": "end"})
            d.take("new", {"kind": "motion", "state": "end"})
    said = [(r.levelname, r.getMessage()) for r in caplog.records if "not looked at" in r.getMessage()]
    assert said == [("INFO", "events of stream are not looked at: [watch] skip names it"),
                    ("WARNING", "events of new are not looked at: [watch] cameras does not name it")]
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_names_in_watch_that_sara_does_not_know_are_said_at_the_start(monkeypatch, caplog):
    import logging
    from diane import config, sara
    d = skip_diane('[watch]\ncameras = ["gate", "gaet"]\nskip = ["strem"]\n')
    monkeypatch.setattr(sara, "cameras", lambda: {"gate": {}, "stream": {}})
    with caplog.at_level(logging.INFO, logger="diane"):
        d.check_names()
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warned == ["[watch] skip names cameras Sara does not know: strem",
                      "[watch] cameras names cameras Sara does not know: gaet"]
    caplog.clear()

    def away():
        raise sara.SaraError("failed", "no answer")
    monkeypatch.setattr(sara, "cameras", away)
    with caplog.at_level(logging.INFO, logger="diane"):
        d.check_names()                                            # Sara cannot be asked: no false warning
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
    assert any("names not checked" in r.getMessage() for r in caplog.records)
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_episodes_ducks(tmp_path):
    from types import SimpleNamespace
    from diane.episodes import Episodes, plain_label
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    eps = Episodes(led)
    pc = {"episode_gap_s": 300, "episode_sample_s": 60}
    duck = {"id": 1, "name": "bird", "frames": 40, "conf": 0.6, "first": [0.2, 0.6, 0.05, 0.05],
            "last": [0.3, 0.6, 0.05, 0.05], "moved": 0.1, "path": [], "t0": 0, "t1": 4}
    fox = dict(duck, id=2, name="fox")
    vis = {"tracks_all": [duck], "site_in": []}
    v = SimpleNamespace(real=True, severity=1, count=30, label="오리 떼", what="bird")
    t0 = 1_000_000.0
    vid = led.insert("verdicts", event_id=1, camera="backyard", model="m", created=t0)
    ep, new = eps.add_look("backyard", {"t_from": t0, "t_to": t0 + 2, "events": 1}, v, vis, vid, pc)
    assert new and ep["family"] == "real"
    assert eps.current("backyard", t0 + 30, pc) is ep
    assert eps.skip(ep, t0 + 30, vis, pc)                                   # same ducks, within a minute: counted
    eps.roll(ep, {"t_from": t0 + 30, "t_to": t0 + 33, "events": 2}, vis)
    assert not eps.skip(ep, t0 + 40, {"tracks_all": [duck, fox], "site_in": []}, pc)   # a fox: look now
    assert not eps.skip(ep, t0 + 70, vis, pc)                               # a minute on: sample
    ep2, new2 = eps.add_look("backyard", {"t_from": t0 + 70, "t_to": t0 + 72, "events": 1}, v, vis, vid, pc)
    assert ep2 is ep and not new2 and ep["events"] == 4 and ep["looks"] == 2
    assert eps.current("backyard", t0 + 72 + 301, pc) is None
    assert eps.due(now=t0 + 100) == []
    over = eps.due(now=t0 + 72 + 301)
    assert [e["id"] for e in over] == [ep["id"]]
    assert plain_label(ep) == "오리 떼 (1 min, 4 events)"                      # Diane's words: the site's language
    from diane import config
    (config.DATA / "diane.toml").write_text('[site]\nlanguage = "ko"\n', encoding="utf-8")
    config.reload()
    assert plain_label(ep) == "오리 떼 (1분, 이벤트 4건)"
    eps.close(ep, "오리 떼 30마리", "", 1, False, None, 0.0, "plain")
    assert led.q("SELECT status, label FROM episodes")[0]["status"] == "closed"
    assert Episodes(led).open == {}                                         # nothing open after a restart


def test_an_episode_replaced_before_the_watcher_stopped_is_closed_at_the_next_start(tmp_path):
    """A newer episode of the same camera and kind replaces one that is over; the closer tells the old one at its
    next round. When the watcher stops before that round (or the closer hangs: a kernel fault did that for half an
    hour), the old one stood open in the ledger for ever: the next start took only the newest of each camera and
    kind. It now hands the others to the closer."""
    from types import SimpleNamespace
    from diane.episodes import Episodes
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    eps = Episodes(led)
    pc = {"episode_gap_s": 300, "episode_sample_s": 60}
    vis = {"tracks_all": [], "site_in": []}
    v = SimpleNamespace(real=True, severity=1, count=1, label="a cat", what="cat")
    t0 = 1_000_000.0
    ids = []
    for n in range(3):                                   # three happenings, each long after the one before
        t = t0 + n * 1000
        vid = led.insert("verdicts", event_id=n + 1, camera="salon", model="m", created=t)
        ep, new = eps.add_look("salon", {"t_from": t, "t_to": t + 2, "events": 1}, v, vis, vid, pc)
        assert new
        ids.append(ep["id"])
    other, _ = eps.add_look("gate", {"t_from": t0 + 2000, "t_to": t0 + 2002, "events": 1}, v, vis, vid, pc)
    assert eps.left == 0
    assert len(led.q("SELECT id FROM episodes WHERE status='open'")) == 4   # the closer never came
    again = Episodes(led)                                # the next start
    assert again.left == 2
    assert again.open[("salon", "real")]["id"] == ids[2] and again.open[("gate", "real")]["id"] == other["id"]
    assert again.current("salon", t0 + 2010, pc)["id"] == ids[2]            # the newest goes on
    over = again.due(now=t0 + 2010)                      # the first round: the two that were replaced, in order
    assert [e["id"] for e in over] == ids[:2] and all(e["due"] for e in over)
    for e in over:
        again.close(e, "a cat", "", 1, False, None, 0.0, "plain")
    assert [r["id"] for r in led.q("SELECT id FROM episodes WHERE status='open' ORDER BY id")] == [ids[2], other["id"]]
    assert Episodes(led).left == 0


def test_second_look_stands_over_the_first(tmp_path):
    """A tractor in the daytime: the small model said 3, the big model's second look said 2; the episode is 2.
    A first look the big model rejected counts 0."""
    from types import SimpleNamespace
    from diane.episodes import Episodes
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    eps = Episodes(led)
    pc = {"episode_gap_s": 300, "episode_sample_s": 60}
    vis = {"tracks_all": [], "site_in": []}
    t0 = 1_000_000.0
    v3 = SimpleNamespace(real=True, severity=3, count=1, label="트랙터", what="vehicle")
    vid = led.insert("verdicts", event_id=1, camera="dual_cam1", model="m", severity=3, created=t0)
    ep, _ = eps.add_look("dual_cam1", {"t_from": t0, "t_to": t0 + 2, "events": 1}, v3, vis, vid, pc)
    assert ep["severity"] == 3 and led.episode_severity(ep["id"]) == 3
    led.insert("incidents", camera="dual_cam1", verdict_id=vid, confirmed=1, severity=2, label="낮 트랙터",
               report="r", created=t0 + 20)
    assert led.episode_severity(ep["id"]) == 2
    assert eps.second_look(ep["id"]) is ep and ep["severity"] == 2 and ep["verified"] == 1
    v2 = SimpleNamespace(real=True, severity=2, count=1, label="트랙터 2", what="vehicle")
    vid2 = led.insert("verdicts", event_id=2, camera="dual_cam1", model="m", severity=2, created=t0 + 60)
    eps.add_look("dual_cam1", {"t_from": t0 + 60, "t_to": t0 + 62, "events": 1}, v2, vis, vid2, pc)
    led.insert("incidents", camera="dual_cam1", verdict_id=vid2, confirmed=0, severity=2, label="기각",
               report="r", created=t0 + 80)
    assert led.episode_severity(ep["id"]) == 2                              # the rejected look counts 0
    assert led.second_look(vid2)["label"] == "기각"
    eps.due(now=t0 + 62 + 301)
    assert eps.second_look(ep["id"]) is None                                # over: the caller mends the row


def test_settings_file():
    """Generic defaults; the owner's file sets the site; a table of another provider replaces the default model."""
    from diane import config
    s = config.Settings.load()
    assert s.language == "en" and s.never_touch == [] and s.sara_changes == "propose"
    assert s.observer["model"] == "claude-haiku-5-5" and s.operator["fallbacks"] is True
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text('''
[site]
about = "A farm."
language = "ko"
never_touch = ["stream"]
[models.observer]
effort = "medium"
[models.operator]
provider = "openai"
model = "qwen2.5vl:32b"
base_url = "http://localhost:11434/v1"
[budget]
usd_per_day = 2.5
[vision]
device = "1"
site_model = "~/m.pt"
[notify]
quiet_hours = "22:00-06:00"
[[notify.channels]]
type = "command"
command = ["true"]
[nosuch]
x = 1
''', encoding="utf-8")
    s = config.reload()
    assert s.site_about == "A farm." and s.language_name == "Korean" and s.lang == "ko" and config.never() == {"stream"}
    assert s.observer == {"provider": "anthropic", "model": "claude-haiku-5-5", "effort": "medium"}
    assert s.operator == {"provider": "openai", "model": "qwen2.5vl:32b", "base_url": "http://localhost:11434/v1"}
    assert s.budget_usd_per_day == 2.5 and s.vision_device == "1" and not s.site_model.startswith("~")
    assert s.notify["channels"][0]["type"] == "command"
    from diane.policy import site_orders, severity_guide, GENERIC_SEVERITY
    assert "A farm." in site_orders() and "Korean" in site_orders()
    assert severity_guide({}) == GENERIC_SEVERITY and severity_guide({"severity": "x"}) == "x"


def test_media_keep_and_gallery(tmp_path, monkeypatch):
    """A real episode's keepsake: the best picture of the look the narrator named, its clip; the day's page."""
    import json
    import time
    from diane import config, media, report
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    pics = tmp_path / "p"
    pics.mkdir()
    t0 = time.time() - 600
    ids = []
    for i, (sev, count) in enumerate([(1, 3), (1, 40), (1, 5)]):
        best = pics / f"b{i}.jpg"
        best.write_bytes(b"jpg%d" % i)
        clip = pics / f"c{i}.mp4"
        clip.write_bytes(b"mp4%d" % i)
        vid = led.insert("verdicts", event_id=i, camera="pond", model="m", t_from=t0 + i * 60, t_to=t0 + i * 60 + 5,
                         severity=sev, count=count, confidence=0.8, label=f"ducks {count}", episode_id=1,
                         created=t0)
        led.insert("detections", verdict_id=vid, event_id=i, best=json.dumps({"path": str(best)}), clip=str(clip),
                   created=t0)
        ids.append(vid)
    led.insert("episodes", camera="pond", family="real", t_start=t0, t_last=t0 + 125, events=9, looks=3,
               severity=1, status="closed", label="about 40 ducks", report="They ate.", created=t0)
    ep = dict(led.q("SELECT * FROM episodes WHERE id=1")[0])
    kept = media.keep(led, ep)                                   # no hint: the most counted
    assert Path(kept["picture"]).read_bytes() == b"jpg1" and Path(kept["clip"]).read_bytes() == b"mp41"
    assert "timelapse" not in kept                               # 2 minutes: too short for one
    kept = media.keep(led, ep, hint=ids[2])                      # the narrator's choice
    assert Path(kept["picture"]).read_bytes() == b"jpg2" and kept["look"] == ids[2]
    led.update("episodes", 1, media=json.dumps(kept))
    page = report.gallery(led, time.strftime("%Y-%m-%d", time.localtime(t0))).read_text(encoding="utf-8")
    assert "about 40 ducks" in page and "../media/" in page and "They ate." in page
    old = config.DATA / "pictures" / "2000-01-01"
    old.mkdir(parents=True)
    assert media.prune() == {"pictures": ["2000-01-01"]} and not old.exists()


def test_media_are_kept_by_the_days_of_their_camera(tmp_path, caplog):
    """A camera where people are seen keeps its episodes' pictures and clips a month, one that watches animals a
    year: with `keep_media_days_by_camera` a day's folder goes episode by episode, each by its camera's days."""
    import shutil
    import time
    from diane import config, media
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    now = time.time()
    day = lambda n: time.strftime("%Y-%m-%d", time.localtime(now - n * 86400))
    for cam in ("reception", "pond"):                                    # episodes 1 and 2; ep9 is in no ledger
        led.insert("episodes", camera=cam, family="real", t_start=now, t_last=now, status="closed", created=now)
    root = config.DATA / "media"

    def left(settings: str) -> tuple[set, dict]:
        """The media of four days, pruned with these [media] settings: what is left, and what prune says is gone."""
        shutil.rmtree(root, ignore_errors=True)
        for n in (400, 100, 40, 10):
            for ep in ("ep1", "ep2", "ep9"):
                (root / day(n) / ep).mkdir(parents=True)
                (root / day(n) / ep / "clip.mp4").write_bytes(b"x")
        (config.DATA / "diane.toml").write_text("[media]\n" + settings, encoding="utf-8")
        config.reload()
        gone = media.prune(now, led)
        return {f"{n} {ep}" for n in (400, 100, 40, 10) for ep in ("ep1", "ep2", "ep9")
                if (root / day(n) / ep / "clip.mp4").exists()}, gone

    try:
        every = {f"{n} {ep}" for n in (100, 40, 10) for ep in ("ep1", "ep2", "ep9")}
        assert left("") == (every, {"media": [day(400)]})                # one time for all: whole days, as ever
        kept, gone = left("keep_media_days_by_camera = { reception = 30 }")
        assert kept == every - {"100 ep1", "40 ep1"}                     # the reception's go after a month
        assert gone == {"episodes": [f"{day(400)}/ep1", f"{day(400)}/ep2", f"{day(400)}/ep9", f"{day(100)}/ep1",
                                     f"{day(40)}/ep1"], "media": [day(400)]}
        assert not (root / day(400)).exists() and (root / day(100)).is_dir()
        kept, _ = left("keep_media_days = 30\nkeep_media_days_by_camera = { pond = 365 }")
        assert kept == every - {"100 ep1", "40 ep1"}       # longer than the others, too; ep9, which the ledger does
        kept, _ = left("keep_media_days = 30\nkeep_media_days_by_camera = { pond = 0 }")       # not know: the longest
        assert kept == every - {"100 ep1", "40 ep1"} | {"400 ep2", "400 ep9"}                    # 0: never
        kept, _ = left('keep_media_days_by_camera = { reception = "a month", pond = -1 }')
        assert kept == every and caplog.text.count("is not a number of days") == 2  # what is no time shortens nothing
        (root / day(100) / "note.txt").write_text("x")                   # what else lies in a day: by keep_media_days
        config.current().keep_media_days_by_camera = {"reception": 30}
        config.current().keep_media_days = 50
        assert media.prune(now, led)["media"] == [day(100)] and not (root / day(100)).exists()

        class Shut:
            def q(self, *a):
                raise OSError("database is locked")
        kept, gone = left("keep_media_days_by_camera = { reception = 30 }")
        (root / day(100) / "ep1").mkdir()
        assert media.prune(now, Shut()) == {} and (root / day(100) / "ep1").is_dir()   # whose it is not known: it stays
        assert "no media deleted this time" in caplog.text
    finally:
        (config.DATA / "diane.toml").unlink()
        config.reload()


def test_cameras_ini_is_found_beside_the_launcher_or_beside_the_venv_of_the_sara_command(tmp_path):
    """./sara keeps cameras.ini beside it; `pip install -e .` makes venv/bin/sara (venv\\Scripts\\sara.exe), and
    the folder that holds the venv is Sara's. A sara_ini set by hand wins."""
    from diane import config
    sara = tmp_path / "sara"
    (sara / "venv" / "bin").mkdir(parents=True)
    (sara / "venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    for cmd in (sara / "sara", sara / "venv" / "bin" / "sara"):
        cmd.write_text("#!/bin/sh\n")
        assert config.Settings(sara_command=str(cmd)).ini_path == str(sara / "cameras.ini")
    link = tmp_path / "bin" / "sara"
    link.parent.mkdir()
    if hasattr(os, "symlink") and os.name != "nt":
        link.symlink_to(sara / "venv" / "bin" / "sara")      # ~/.local/bin/sara
        assert config.Settings(sara_command=str(link)).ini_path == str(sara / "cameras.ini")
    assert config.Settings(sara_command=str(sara / "sara"), sara_ini="/x/cameras.ini").ini_path == "/x/cameras.ini"


def test_settings_with_the_old_names_are_read_as_the_new(caplog):
    """[models.triage], [models.supervisor], [supervisor] and supervisor_share (before 2026-12-17) still work; a new
    name in the same file wins."""
    from diane import config
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text('''
[models.triage]
model = "old-small"
[models.operator]
provider = "openai"
model = "new-big"
[models.supervisor]
provider = "openai"
model = "old-big"
[budget]
supervisor_share = 0.5
[supervisor]
review_every_hours = 3.0
sara_changes = "direct"
''', encoding="utf-8")
    s = config.reload()
    assert s.observer["model"] == "old-small" and s.operator["model"] == "new-big"
    assert s.operator_share == 0.5 and s.review_every_hours == 3.0 and s.sara_changes == "direct"
    assert s.chat_role == s.operator
    assert "[models] triage is now observer" in caplog.text and "[supervisor] is now [operator]" in caplog.text


def test_files_written_with_a_bom_are_read(tmp_path):
    """PowerShell 5's `Set-Content -Encoding utf8` begins a file with a BOM: settings, the people list and a token
    written so on Windows read as written (a BOM left in a token would make every Telegram call fail)."""
    from diane import config, notify
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_bytes('﻿[site]\nabout = "Un étang"\nlanguage = "fr"\n'.encode("utf-8"))
    s = config.Settings.load()
    assert s.site_about == "Un étang" and s.language == "fr"
    token = tmp_path / "telegram.token"
    token.write_bytes("﻿123:abc\n".encode("utf-8"))
    token.chmod(0o600)
    assert notify._secret_file(str(token), "token") == "123:abc"


def test_a_stopped_diane_ends_sara_follower_that_waits_for_a_line(tmp_path, monkeypatch):
    """With no event coming, the follow thread waits in a read and never reaches its finally: end_followers() ends
    Sara's process at Diane's stop all the same."""
    import sys
    import threading
    from diane import config, sara
    quiet = tmp_path / "quiet.py"
    quiet.write_text("import time\nprint('started', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    monkeypatch.setattr(config.current(), "sara_command", sys.executable)
    real = sara.subprocess.Popen
    monkeypatch.setattr(sara.subprocess, "Popen", lambda args, **kw: real([sys.executable, str(quiet)], **kw))
    threading.Thread(target=lambda: list(sara.follow()), daemon=True).start()
    for _ in range(100):
        if sara._followers:
            break
        __import__("time").sleep(0.05)
    (p,) = list(sara._followers)
    sara.end_followers()
    assert p.poll() is not None and not sara._followers


def test_a_message_is_as_short_as_its_severity():
    from diane.watch import _message
    report = "A fox walked along the pond. It stopped at the fence. Then it left to the left."
    assert _message("Un renard près de la clôture.", report, 2, False) == "Un renard près de la clôture."
    assert _message("", report, 3, True) == ""                     # the operator chose to say nothing more
    assert _message(None, report, 1, False) == ""                  # routine: the label is enough
    assert _message(None, report, 2, False) == "A fox walked along the pond."
    assert _message(None, report, 3, False) == "A fox walked along the pond. It stopped at the fence."


def test_an_episode_end_after_an_announcement_goes_only_with_something_new():
    from diane.watch import _end_goes
    told = {"severity": 3, "message": "급한 일이에요.", "urgent": True, "t": 0}
    assert _end_goes(None, None, 1) and _end_goes(None, False, 2)     # nothing told yet: the end is the message
    assert not _end_goes(told, False, 3)                               # the operator: it adds nothing
    assert _end_goes(told, True, 1)                                    # a correction
    assert not _end_goes(told, None, 3) and _end_goes(told, None, 1)   # without the operator: when the weight changed


class _Model:
    """The operator's model, answering with a fixed object and keeping what it was shown."""
    name = "stub"

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def ask(self, system, content, schema):
        from diane import llm
        self.seen.append((system, "\n".join(c.get("text", "") for c in content if c.get("type") == "text")))
        return llm.Reply(parsed=self.answer, usage=llm.Usage(), cost=0.0, ms=1, model="stub")


def _operator(answer, monkeypatch):
    from diane import config, sara
    from diane.ledger import Ledger
    from diane.operator import Operator
    from diane.policy import Policy

    def no_sara(*a, **k):
        raise sara.SaraError("test", "no Sara in the tests")
    monkeypatch.setattr(sara, "look_sheet", no_sara)
    monkeypatch.setattr(sara, "look_still", no_sara)
    model = _Model(answer)
    return Operator(model, config.Settings(), Ledger(), Policy()), model


def _look(ledger, eid, t, what, label, severity):
    return ledger.insert("verdicts", event_id=0, camera="lounge", model="haiku", t_from=t, t_to=t + 2, real=1,
                         what=what, label=label, count=1, severity=severity, confidence=0.8, reason="", escalate=1,
                         created=t, episode_id=eid)


def test_a_second_look_sees_the_earlier_ones_of_its_episode(monkeypatch):
    from diane.operator import Verification
    op, model = _operator(Verification(confirmed=False, severity=1, label="고양이", ongoing=True, notify_now=False,
                                       report="고양이.", message="", best_picture="now"), monkeypatch)
    t = 1797564000.0
    first = _look(op.ledger, 503, t, "animal", "라운지 고양이", 1)
    guess = _look(op.ledger, 503, t + 120, "person", "소파 뒤 사람", 3)
    op.ledger.insert("incidents", camera="lounge", verdict_id=guess, t_from=t + 120, t_last=t + 122, confirmed=0,
                     severity=1, label="라운지의 고양이", ongoing=1, notify_now=0,
                     report="사람처럼 보였던 것은 소파 위의 고양이였습니다.", created=t + 130)
    now = _look(op.ledger, 503, t + 180, "person", "소파 뒤 사람", 3)
    elsewhere = _look(op.ledger, 600, t + 150, "person", "다른 사건", 3)
    row = op.ledger.q("SELECT * FROM verdicts WHERE id=?", (now,))[0]
    op.verify(row, {"name": "Lounge"})
    system, text = model.seen[-1]
    assert "a cat seen from behind looks like a head of dark hair" in system
    assert "라운지 고양이 s1" in text                                        # the observer's other looks
    assert "your second look: rejected, s1, 라운지의 고양이: 사람처럼 보였던 것은" in text   # and its own earlier word
    assert "다른 사건" not in text and first and elsewhere


def test_the_end_of_an_announced_episode_knows_what_was_told(monkeypatch):
    from diane.operator import EpisodeSummary
    answer = EpisodeSummary(label="라운지의 고양이", count=1, severity=1, report="고양이.", notify_now=False, adds=True,
                            message="아까 사람이라고 한 건 우리 고양이였어요.", best_look=1, against="")
    op, model = _operator(answer, monkeypatch)
    t = 1797564000.0
    _look(op.ledger, 503, t, "animal", "라운지 고양이", 1)
    ep = {"id": 503, "camera": "lounge", "t_start": t, "t_last": t + 540, "events": 14, "looks": 8, "seen": set()}
    out, _, _ = op.tell(ep, {"name": "Lounge"}, {"severity": 3, "message": "급한 일이에요. 소파 끝에 누군가 있어요.",
                                                  "urgent": True, "t": t + 220})
    assert out.adds
    text = model.seen[-1][1]
    assert "already told of this episode at" in text and ", as urgent" in text
    assert "급한 일이에요. 소파 끝에 누군가 있어요." in text and "a correction" in text
    op.tell(ep, {"name": "Lounge"})
    assert "Nothing of this episode was told" in model.seen[-1][1]


def test_the_end_of_an_announced_episode_knows_what_was_said_in_the_chat_since(tmp_path, monkeypatch):
    """An open door was announced; the owner answered "I shut it"; ten minutes later the episode's end told him
    that somebody passing by seemed to have shut it (12-20): the end is asked with what was said in the chats that
    were told, from then on."""
    import json
    from diane import asks, notify
    from diane.ledger import Ledger
    from diane.operator import EpisodeSummary
    from diane.watch import Diane
    now = time.time()
    led = Ledger(tmp_path / "l.sqlite3")
    n = notify.Notifier({"channels": [{"type": "command", "name": "owner", "command": "true"},
                                      {"type": "command", "name": "events", "command": "true", "auto": False}]},
                        tmp_path / "state", "ko")
    n.remember("c1", [1], {"episode": 7, "look": 70, "camera": "frontdesk"}, "owner")       # the announcement
    n.remember("c2", [2], {"episode": 7, "look": 70, "camera": "frontdesk"}, "events")      # hears nothing by itself
    n.remember("c1", [3], {"episode": 8, "look": 80, "camera": "salon"}, "owner")           # another episode
    assert n.told_in(7) == [("c1", n.told_in(7)[0][1])] and now - 5 < n.told_in(7)[0][1] <= time.time()
    assert n.told_in(9) == []

    def message(chat, mid, text, t, answer=None, **q):
        aid, _ = asks.open_(led, "message", asks.key_message(chat, mid), chat=chat, mid=mid, raw="{}")
        led.update("asks", aid, created=t, recipient="owner",
                   question=json.dumps({"chat": chat, "text": text, **q}, ensure_ascii=False),
                   **({"done": t + 20, "outcome": json.dumps({"what": answer, "to": "owner"})} if answer else {}))

    message("c1", 10, "earlier, about something else", now - 600, "ok", owner=True)   # before it was told
    message("c1", 11, "내가 닫았어", now + 120, "봤어요, 고마워요", owner=True)
    message("c1", 12, "", now + 130, owner=True)                                       # a picture without words
    message("c1", 13, "문 또 열렸나요?", now + 200, who="Mina")                          # not answered yet
    message("c2", 14, "in a chat that was not told by itself", now + 150, "ok")
    d = Diane.__new__(Diane)
    d.ledger, d.notifier = led, n
    talk = d.talk_since(7)
    assert len(talk) == 2 and "the owner: \"내가 닫았어\"; your answer: 봤어요, 고마워요; to owner" in talk[0]
    assert "Mina: \"문 또 열렸나요?\"" in talk[1] and "your answer" not in talk[1]
    assert d.talk_since(9) == []

    answer = EpisodeSummary(label="열린 문", count=0, severity=2, report="문이 닫혔다.", notify_now=False, adds=False,
                            message="", best_look=1, against="")
    op, model = _operator(answer, monkeypatch)
    t = 1797564000.0
    _look(op.ledger, 507, t, "other", "열린 문", 2)
    ep = {"id": 507, "camera": "frontdesk", "t_start": t, "t_last": t + 540, "events": 4, "looks": 3, "seen": set()}
    told = {"severity": 2, "message": "입구 문이 열려 있어요.", "urgent": False, "t": t + 60}
    op.tell(ep, {"name": "Front desk"}, {**told, "talk": talk})
    text = model.seen[-1][1]
    assert "Since then this was said in the chat where they were told" in text
    assert "- " + talk[0] in text and "say nothing of it again as news" in text
    op.tell(ep, {"name": "Front desk"}, {**told, "talk": []})                          # nothing said: as before
    assert "Since then this was said" not in model.seen[-1][1]
    op.tell(ep, {"name": "Front desk"}, told)
    assert "Since then this was said" not in model.seen[-1][1] and "already told of this episode" in model.seen[-1][1]


def test_what_the_operator_said_itself_stands_in_what_is_told_later(tmp_path, monkeypatch):
    """A courier at a desk (2026-12-22): the operator told the owner at once that the parcel was probably left behind
    it. The episode's end was written on "nothing of this episode was told", and the next morning's message said that
    the courier had just left and advised to call the carrier."""
    import json
    from types import SimpleNamespace
    from diane import notify
    from diane.operator import EpisodeSummary, MorningNote
    from diane.watch import Diane
    now = time.time()
    n = notify.Notifier({"channels": [{"type": "command", "name": "owner", "command": "true"},
                                      {"type": "command", "name": "events", "command": "true", "auto": False}]},
                        tmp_path / "state", "en")
    n.remember("c1", [1], {"kind": "message", "camera": ""}, "owner", "The parcel is probably behind the desk.")
    n.remember("c1", [2], {"episode": 7, "camera": "desk"}, "owner", "A person, just now.")      # not its own words
    n.remember("c2", [3], {"kind": "message"}, "events", "in a chat that hears nothing by itself")
    n.remember("c1", [4], {"kind": "message"}, "owner")                                          # its text not kept
    with open(n.sent_path, "a", encoding="utf-8") as f:
        f.write("not json\n" + json.dumps({"t": now - 900, "channel": "owner", "chat": "c1", "ids": [5],
                                           "ref": {"kind": "message"}, "text": "before it began"}) + "\n")
    said = n.own_words(now - 60)
    assert [w for _, w in said] == ["The parcel is probably behind the desk."] and now - 5 < said[0][0]
    assert len(n.own_words(0)) == 2

    def summary(adds, severity=2, notify_now=False):
        return EpisodeSummary(label="a courier at the desk", count=1, severity=severity, report="A courier.",
                              notify_now=notify_now, adds=adds, message="A courier waited.", best_look=1, against="")
    op, model = _operator(summary(True), monkeypatch)
    t = 1797564000.0
    _look(op.ledger, 507, t, "person", "a courier", 2)
    ep = {"id": 507, "camera": "desk", "t_start": t, "t_last": t + 90, "events": 4, "looks": 3, "seen": set()}
    told = {"severity": 2, "message": "A courier waits.", "urgent": False, "t": t + 60}
    for given in (None, told):
        op.tell(ep, {"name": "Desk"}, given, said)
        text = model.seen[-1][1]
        assert "\"The parcel is probably behind the desk.\"" in text and "Contradict none of it" in text
        assert "Nothing of this episode was told" not in text
        op.tell(ep, {"name": "Desk"}, given, [])
        assert "Contradict none of it" not in model.seen[-1][1]
    assert "already told of this episode" in model.seen[-1][1]

    # the watcher asks with it, and an end that tells nothing beyond those words is not sent; a grave one always is
    d = early_diane()
    d.notifier, sent, asked = n, [], []
    n.send = lambda item: sent.append(item) or {}
    d.announced, d.told, d.session = {}, __import__("collections").defaultdict(list), None
    d.info, d.localize = lambda cam: {"name": "Desk"}, lambda item: item
    d.operator_over_budget = lambda: False
    monkeypatch.setattr("diane.media.keep", lambda *a: {})
    monkeypatch.setattr("diane.report.episode", lambda *a: None)
    monkeypatch.setattr("diane.report.gallery", lambda *a: None)
    monkeypatch.setattr("diane.sara.note", lambda *a, **k: None)
    d.wake_episode = lambda *a: None
    for answer, goes in ((summary(False), 0), (summary(True), 1), (summary(False, 3), 1), (summary(False, 2, True), 1)):
        del sent[:]
        d.operator = SimpleNamespace(model=SimpleNamespace(name="m", provider="p"), decided=lambda eid: {},
                                     tell=lambda *a, answer=answer: asked.append(a) or (answer, 0.0, None))
        eid = d.ledger.insert("episodes", camera="desk", family="real", t_start=now - 30, t_last=now, status="open",
                              created=now)
        vid = d.ledger.insert("verdicts", event_id=1, camera="desk", model="m", real=1, what="person",
                              severity=answer.severity, episode_id=eid, created=now)
        d.told["desk"].clear()
        d.tell({"id": eid, "camera": "desk", "family": "real", "t_start": now - 30, "t_last": now, "looks": 2,
                "events": 2, "severity": 2, "max_count": 1, "labels": {}, "seen": set(), "first_verdict": vid})
        assert len(sent) == goes, answer
        assert [w for _, w in asked[-1][3]] == ["The parcel is probably behind the desk."]

    # the morning message: under its list, what was said to the same people since the first thing on it
    got = []
    d.operator = SimpleNamespace(morning=lambda *a: got.append(a) or MorningNote(text="Good morning.", pictures=[]))
    d.morning_words([notify.Item(kind="episode", camera="desk", title="a courier", text="", t_start=now - 60,
                                 t_end=now)], "en", now)
    assert [w for _, w in got[0][2]] == ["The parcel is probably behind the desk."]
    op, model = _operator(MorningNote(text="Good morning.", pictures=[]), monkeypatch)
    op.morning(["1. 14:56 desk: a courier"], "English", said)
    assert "What you said to them yourself meanwhile" in model.seen[-1][1]
    assert "\"The parcel is probably behind the desk.\"" in model.seen[-1][1]


def test_a_look_labelled_wrong_counts_for_its_episode(tmp_path, monkeypatch, capsys):
    """The first site, 2026-12-23: the observer saw legs in an empty dining room; the operator labelled the look wrong
    five minutes before the episode ended, and it closed as real all the same: "staff clear the tables"."""
    from types import SimpleNamespace
    from diane import cli, config, notify, read
    from diane.ledger import Ledger
    led, now = Ledger(), time.time()

    def episode(*looks, status="closed"):
        eid = led.insert("episodes", camera="room", family="real", t_start=now - 60, t_last=now, events=len(looks),
                         looks=len(looks), severity=1, status=status, label="staff at the tables", labels="{}", seen="[]",
                         report="A person clears the tables.", created=now)
        vids = []
        for real, what, sev in looks:
            ev = led.insert("events", camera="room", kind="motion", t_from=now - 60, t_to=now, received=now, status="looked", raw="{}")
            vids.append(led.insert("verdicts", event_id=ev, camera="room", model="m", t_from=now - 60, t_to=now,
                                   real=real, what=what, label="legs", severity=sev, confidence=0.75, episode_id=eid,
                                   created=now))
        return eid, vids

    def label(vid, word="wrong", what=None, severity=None, text=None):
        cli.cmd_label(SimpleNamespace(verdict=vid, word=word, what=what, severity=severity, text=text))
        return capsys.readouterr().out

    def row(eid):
        return led.q("SELECT family, severity, label, report FROM episodes WHERE id=?", (eid,))[0]
    # over already: a false cause from now on, and the look shows the word on it
    eid, (vid,) = episode((1, "person", 1))
    assert f"nothing real of episode {eid} stands" in label(vid, what="light", severity=0, text="sun on the chairs")
    assert tuple(row(eid)) == ("false", 0, "sun on the chairs", "sun on the chairs")
    look = read.episode(eid)["looks"][0]
    assert look["real"] is True and look["labelled"]["right"] is False and look["labelled"]["what"] == "light"
    # another real look stands: the episode does too, with that look's severity
    eid, (one, two) = episode((1, "person", 2), (1, "person", 1))
    assert label(one) == "noted\n" and row(eid)["family"] == "real" and led.episode_severity(eid) == 1
    label(two)
    assert row(eid)["family"] == "false" and led.episode_severity(eid) == 0
    # wrong only in its kind, or right after all (the last word counts): real
    eid, (vid,) = episode((1, "person", 2))
    label(vid, what="cat_or_dog", severity=1)
    assert row(eid)["family"] == "real" and led.episode_severity(eid) == 1
    label(vid, "right")
    assert led.episode_severity(eid) == 2 and led.refuted(eid) is None

    # still open: weighed at its end, which nobody hears of
    d = early_diane()
    d.ledger = led
    from diane.episodes import Episodes
    d.episodes, d.operator, d.announced = Episodes(led), None, {}
    monkeypatch.setattr(d, "wake_episode", lambda *a: pytest.fail("nobody is woken for it"))
    eid, (vid,) = episode((1, "person", 1), status="open")
    assert "it closes as a false cause" in label(vid, text="an empty room") and row(eid)["family"] == "real"
    d.tell(d.episodes.open[("room", "real")] if ("room", "real") in d.episodes.open else
           next(e for e in Episodes(led).open.values() if e["id"] == eid))
    assert row(eid)["family"] == "false" and row(eid)["severity"] == 0 and "an empty room" in row(eid)["label"]

    # what waited of it for the morning is not sent
    n = notify.Notifier({"digest_at": "00:00", "channels": [{"type": "command", "name": "owner", "command": "true",
                         "digest_min_severity": 1, "min_severity": 3}]}, tmp_path / "state", "en")
    n.fallen = d.fallen
    gone, stays = (notify.Item("episode", "room", t, "x", severity=1, t_start=now, ref={"episode": e})
                   for t, e in (("legs", eid), ("a guest", episode((1, "person", 1))[0])))
    assert n.send(gone) == n.send(stays) == {"owner": "held"}
    seen = []
    monkeypatch.setattr(n.channels[0], "deliver_digest", lambda items, *a, **k: seen.extend(i.title for i in items) or [])
    n.tick(now + 86400)
    assert seen == ["a guest"] and not n.held().get("owner")


def test_an_episode_is_not_over_while_the_event_it_has_seen_goes_on(tmp_path):
    """The restaurant, 2026-12-25: two people talked for five minutes in one motion event. Its early look had opened
    the episode, whose quiet was counted from there: it closed as one of a second, and the rest was told as another."""
    from types import SimpleNamespace
    from diane.episodes import EVENT_S, Episodes
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    t, vis = time.time() - 1000, {"tracks_all": [], "site_in": []}
    v = SimpleNamespace(real=True, label="two people talk", severity=1, count=2, what="person")

    def look(eps, t0, t1):
        vid = led.insert("verdicts", event_id=1, camera="room", model="m", real=1, what="person", severity=1,
                         created=time.time())
        return eps.add_look("room", {"t_from": t0, "t_to": t1, "events": 1}, v, vis, vid, {})
    eps = Episodes(led)
    ep, _ = look(eps, t, t + 1)
    eps.goes_on("room", t, t + 290)
    eps.goes_on("elsewhere", t, t + 290)
    assert eps.due(now=t + 303) == [], "the event goes on"
    eps.goes_on("room", t, t + 300)                                          # its end
    assert ep["t_last"] == t + 1 and led.q("SELECT t_last FROM episodes")[0][0] == t + 1, "told from the looks alone"
    assert eps.current("room", t + 302, {}) is ep and look(eps, t + 302, t + 303) == (ep, False)
    assert look(eps, t, t + 300) == (ep, False) and eps.due(now=t + 600) == []
    assert eps.due(now=t + 604) == [ep]

    # an event the episode has not seen says nothing about it, and one whose end record never came is over in time
    eps = Episodes(led, fresh=True)
    ep, _ = look(eps, t, t + 1)
    eps.goes_on("room", t + 20, t + 290)
    assert eps.due(now=t + 302) == [ep]
    ep, _ = look(eps, t, t + 1)
    eps.goes_on("room", t, t + 5000)
    assert eps.due(now=t + EVENT_S + 299) == [] and eps.due(now=t + EVENT_S + 301) == [ep]


def test_an_episode_of_an_early_look_alone_is_false_when_the_whole_event_is(tmp_path):
    """The gate, 2026-12-23: a car on the road outside stood in the day's record as one that came in, after the look
    at the whole event had said that it was none; a car that really came within the next five minutes would have had
    no first word, since the open episode had a vehicle already."""
    from types import SimpleNamespace
    from diane.episodes import Episodes
    from diane.ledger import Ledger
    led = Ledger(tmp_path / "l.sqlite3")
    t, vis = time.time() - 60, {"tracks_all": [], "site_in": []}

    def verdict(real, label):
        return SimpleNamespace(real=real, label=label, severity=int(real), count=int(real), what="vehicle")

    def look(eps, real, label, t0, t1):
        vid = led.insert("verdicts", event_id=1, camera="gate", model="m", real=int(real), what="vehicle",
                         severity=int(real), created=time.time())
        return eps.add_look("gate", {"t_from": t0, "t_to": t1, "events": 1}, verdict(real, label), vis, vid, {})[0]

    def whole(t0, t1):
        return {"t_from": t0, "t_to": t1, "events": 1}
    eps = Episodes(led)
    early = look(eps, True, "a car comes in", t, t + 6)
    other = look(eps, False, "lights on the road", t, t + 9)
    assert eps.taken_back("gate", whole(t, t + 9), "lights on the road") == early["id"]
    assert eps.current("gate", t + 30, {})["id"] == other["id"], "no real episode is open any more"
    row = led.q("SELECT * FROM episodes WHERE id=?", (early["id"],))[0]
    assert (row["family"], row["severity"]) == ("false", 0) and "lights on the road" in row["labels"]
    assert [e["id"] for e in eps.due()] == [early["id"]] and eps.due() == []
    assert eps.taken_back("gate", whole(t, t + 9), "x") is None

    # not one with a look before that event, with two looks, or that the operator was asked about
    eps = Episodes(led, fresh=True)
    look(eps, True, "a car comes in", t, t + 6)
    assert eps.taken_back("gate", whole(t + 20, t + 29), "x") is None
    eps.open[("gate", "real")]["verified"] = 1
    assert eps.taken_back("gate", whole(t, t + 9), "x") is None
    eps.open[("gate", "real")]["verified"] = 0
    look(eps, True, "somebody gets out", t + 7, t + 8)
    assert eps.taken_back("gate", whole(t, t + 9), "x") is None


def test_the_end_of_a_long_episode_is_written_from_looks_of_all_of_it(tmp_path, monkeypatch):
    """A breakfast of an hour, 53 looks, four people at the table in its first half: the end was written from the
    newest thirty looks and said "two or three guests" (12-23)."""
    from diane import sara
    from diane.operator import EpisodeSummary, looks_told
    answer = EpisodeSummary(label="Guests at breakfast", count=4, severity=1, report="Breakfast.", notify_now=False,
                            adds=False, message="", best_look=2, against="")
    op, model = _operator(answer, monkeypatch)
    t = 1797564000.0
    ids = [_look(op.ledger, 504, t + 60 * i, "person", "guests", 1) for i in range(53)]
    for i in range(53):
        op.ledger.db.execute("UPDATE verdicts SET count=? WHERE id=?", (4 if 8 <= i < 14 else 2, ids[i]))
    ep = {"id": 504, "camera": "restaurant", "t_start": t, "t_last": t + 3200, "events": 170, "looks": 53, "seen": set()}
    out, _, _ = op.tell(ep, {"name": "Restaurant"})
    text = model.seen[-1][1]
    looks = [ln for ln in text.splitlines() if " guests person n" in ln]
    assert len(looks) == 30 and sum(" n4 " in ln for ln in looks) >= 2
    assert "30 of the 53 looks" in text and "the highest count in one look: 4, at " in text
    shown = looks_told(op.ledger.q("SELECT id, count, severity, NULL AS i_severity FROM verdicts ORDER BY id"))
    assert out.best_look == shown[1]["id"]                      # the number is that of the list the model was given

    # the stills: Sara's memory no longer reaches the beginning
    asked = []

    def sheet(camera, t_from, t_to, path, tiles=6, width=1280):
        asked.append((t_from, t_to))
        if t_from < t + 1400:
            raise sara.SaraError("not_held", "not in memory", t + 1400)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpeg")
        return {}
    monkeypatch.setattr(sara, "look_sheet", sheet)
    _, _, kept = op.tell(ep, {"name": "Restaurant"})
    text = model.seen[-1][1]
    assert kept and asked == [(t - 2, t + 3202), (t + 1405, t + 3202)]
    assert f"Stills from {time.strftime('%H:%M', time.localtime(t + 1405))} to the end" in text
    assert "Stills across the whole episode" not in text
    with pytest.raises(sara.SaraError):                         # all of it is out of the memory
        sara.episode_sheet("restaurant", t, t + 1300, tmp_path / "x.jpg")

    # what must stand in the list whatever its place: a decision, a second look, the most severe, both ends
    rows = [{"id": i, "count": 1, "severity": 1, "i_severity": None} for i in range(200)]
    rows[40]["severity"], rows[55]["count"], rows[61]["i_severity"] = 3, 9, 2
    got = [v["id"] for v in looks_told(rows, {33: "a cat"})]
    assert len(got) == len(set(got)) == 30 and got == sorted(got)
    assert {0, 33, 40, 55, 61, *range(190, 200)} <= set(got)
    assert max(b - a for a, b in zip(got, got[1:])) <= 24       # no long stretch is left out
    assert len(looks_told(rows, {i: "" for i in range(100)})) == 30
    assert looks_told(rows[:30]) == rows[:30]


def test_what_the_operators_agent_decided_stands_in_what_is_told_of_the_episode(tmp_path, monkeypatch):
    """The agent decided "a fox" from the look's own pictures; the episode's end, from small dark stills and another
    look that guessed a marten, told people "it was not a fox after all" (12-22), as a correction of a word that still
    waited for the morning. The end is asked with the decision marked as one; where the stills speak against it, the
    episode is told by it all the same and the agent hears of it."""
    from types import SimpleNamespace
    from diane import asks, media, notify, sara
    from diane.episodes import Episodes
    from diane.operator import EpisodeSummary
    from diane.watch import Diane
    answer = EpisodeSummary(label="A fox crossed the straw", count=1, severity=2, report="One fox.", notify_now=False,
                            adds=False, message="A fox was in the stable.", best_look=1,
                            against="At 05:52 the ears look small and round.")
    op, model = _operator(answer, monkeypatch)
    led, now = op.ledger, time.time()
    eps = Episodes(led)

    def look(label, t):
        v = SimpleNamespace(real=True, what="animal", label=label, severity=2, count=1)
        vid = led.insert("verdicts", event_id=0, camera="stable", model="haiku", t_from=t, t_to=t + 2, real=1,
                         what="animal", label=label, count=1, severity=2, confidence=0.8, reason="", created=t)
        eps.add_look("stable", {"t_from": t, "t_to": t + 2, "events": 1}, v, {}, vid, {})
        return vid
    first = look("a fox in the stable", now - 400)
    look("a marten in the stable", now - 390)
    (ep,) = eps.open.values()
    lines = []
    d = Diane.__new__(Diane)
    d.s, d.ledger, d.operator, d.episodes = op.s, led, op, eps
    d.notifier = notify.Notifier({"quiet_hours": "00:00-23:59", "channels": [
        {"type": "command", "name": "owner", "command": "true"}]}, tmp_path / "state", "en")
    monkeypatch.setattr(d.notifier, "quiet_at", lambda now: True)
    d.outage, d.announced, d.told = SimpleNamespace(on=False), {}, {"stable": []}
    d.operator_over_budget, d.info, d.localize = lambda: False, lambda cam: {}, lambda item: item
    monkeypatch.setattr(sara, "note", lambda *a, **k: None)
    monkeypatch.setattr(media, "keep", lambda *a: {})
    d.wake_episode = lambda *a: None
    d.session = SimpleNamespace(submit=lambda line, item=None: lines.append((line, item())))

    def told(message):
        item = notify.Item("incident", "stable", "a fox", message, severity=2, t_start=ep["t_start"], said=True,
                           ref={"episode": ep["id"]})
        assert d.notifier.send(item) == {"owner": "held"}
        d.announced[ep["id"]] = {"severity": 2, "message": message, "urgent": False, "t": now - 380, "held": True}

    def end():
        led.update("episodes", ep["id"], status="open")
        d.tell(ep)
        return model.seen[-1][1]

    # 1. the one-shot question took the second look: no decision of the agent's, nobody to tell
    aid, _ = asks.open_(led, "look", asks.key_look(first), look=first)
    token = asks.claim(led, aid, "operator")
    assert asks.answer_look(led, aid, token, "the operator", dict(
        camera="stable", verdict_id=first, t_from=now - 400, t_last=now - 398, confirmed=1, severity=2, label="a fox",
        ongoing=0, notify_now=0, report="Pointed ears, a bushy tail.", message="A fox!", pictures="{}", cost=0.0,
        created=now - 380), {"what": "confirmed"})
    led.update("asks", aid, holder="fallback:x")
    text = end()
    assert "[your second look: confirmed, s2, a fox]" in text and "DECIDED" not in text and lines == []
    # 2. the agent decided it: marked, with its reason; its word that waits is no word people know
    led.update("asks", aid, holder="operator:x")
    told("A fox is in the stable.")
    text = end()
    assert "[DECIDED: confirmed, s2, a fox: Pointed ears, a bushy tail.]" in text
    assert text.count("DECIDED") == 1, "the look nobody decided has no such mark"
    assert "waits for the morning message, nobody has read it yet" in text and "already told" not in text
    ((line, item),) = lines
    assert f"told as you decided look {first}, «a fox»" in line and "ears look small and round" in line
    assert item["kind"] == "note" and item["doubt"] == {"decided": "a fox", "against": answer.against}
    assert item["episode_id"] == ep["id"] and item["look_id"] == first and not item["needs_answer"]
    assert [i.text for i in d.notifier.held()["owner"]] == ["A fox is in the stable."], "her own word stays"
    # 3. the end adds something: it takes the waiting word's place
    told("A fox is in the stable.")
    answer.adds, answer.against = True, ""
    end()
    assert [i.text for i in d.notifier.held()["owner"]] == ["A fox was in the stable."] and len(lines) == 1
    # 4. the digest went meanwhile: people have read it, so the end is asked as before
    told("A fox is in the stable.")
    d.notifier._drop_held("owner", ep["id"])
    assert "already told of this episode at" in end()


def test_the_same_thing_is_not_told_again_from_a_camera_for_three_hours():
    from diane import notify
    from diane.watch import REPEAT_S, _told_lately
    now = 1797580000.0
    told = [(now - 3600, {"other"}, 3)]                                  # a cat in the lounge, told an hour ago
    cat = notify.Item("incident", "lounge", "고양이", severity=3, t_start=now, what=["cat_or_dog"])
    assert _told_lately(told, cat, now)
    assert not _told_lately(told, cat, now + REPEAT_S)                   # three hours on: again
    person = notify.Item("incident", "lounge", "사람", severity=3, t_start=now, what=["person"])
    assert not _told_lately(told, person, now)                           # another kind of thing
    assert not _told_lately(told, notify.Item("incident", "lounge", "사람", severity=3, t_start=now,
                                              what=["cat_or_dog"], urgent=True), now)   # urgent always goes
    assert not _told_lately([(now - 60, {"other"}, 2)], cat, now)       # weightier than what was told


def test_a_restart_remembers_what_was_told(tmp_path):
    """The lounge's cat was told at 07:20; Diane restarted at 07:55 and told it again at 08:03 (12-18): what was sent
    is read back at the start, so the same thing is not told again, and an open episode keeps the word it was told."""
    from diane import notify
    from diane.ledger import Ledger
    from diane.watch import REPEAT_S, Diane, _told_lately
    now = time.time()                    # what was sent is recorded at the clock's time
    led = Ledger(tmp_path / "l.sqlite3")
    n = notify.Notifier({"channels": [{"type": "command", "name": "owner", "command": "true"},
                                      {"type": "command", "name": "events", "command": "true", "auto": False}]},
                        tmp_path / "state", "ko")

    def episode(cam, status, sev, what):
        eid = led.insert("episodes", camera=cam, family="real", status=status, severity=sev, created=now)
        vid = led.insert("verdicts", event_id=1, camera=cam, model="m", real=1, what=what, severity=sev,
                         episode_id=eid, created=now)
        led.insert("incidents", camera=cam, verdict_id=vid, confirmed=1, severity=sev, label="l", message="고양이예요",
                   notify_now=0, created=now)
        return eid, vid

    lounge, lv = episode("lounge", "open", 3, "cat_or_dog")
    front, fv = episode("frontdesk", "closed", 3, "cat_or_dog")
    salon, sv = episode("salon", "open", 3, "cat_or_dog")
    n.remember("c1", [1], {"episode": lounge, "look": lv, "camera": "lounge"}, "owner")
    n.remember("c1", [2], {"episode": front, "look": fv, "camera": "frontdesk"}, "owner")
    n.remember("c2", [3], {"episode": salon, "look": sv, "camera": "salon"}, "events")     # no longer automatic
    n.remember("c1", [4], {"episode": salon, "look": sv, "camera": "salon"}, "chat")       # a chat's answer
    d = Diane.__new__(Diane)
    d.ledger, d.notifier, d.told, d.announced = led, n, notify_defaultdict(), {}
    d.recall_told(now + 60)
    cat = notify.Item("incident", "lounge", "고양이", severity=3, t_start=now, what=["cat_or_dog"])
    assert _told_lately(d.told["lounge"], cat, now + 60) and _told_lately(d.told["frontdesk"], cat, now + 60)
    assert not d.told["salon"]
    assert set(d.announced) == {lounge} and d.announced[lounge]["message"] == "고양이예요"
    d2 = Diane.__new__(Diane)
    d2.ledger, d2.notifier, d2.told, d2.announced = led, n, notify_defaultdict(), {}
    d2.recall_told(now + REPEAT_S + 60)                                   # three hours on: nothing held against it
    assert not any(d2.told.values()) and not d2.announced


def notify_defaultdict():
    from collections import defaultdict
    return defaultdict(list)


def test_a_translation_still_in_the_source_script_is_no_translation():
    from diane import llm, translate

    class Echo:                       # a small model that hands the texts back, or half-translates them
        name = "stub"

        def __init__(self, answers):
            self.answers, self.bodies = list(answers), []

        def ask(self, system, content, schema):
            self.bodies.append(content[0]["text"])
            return llm.Reply(parsed=schema(texts=self.answers.pop(0)), usage=llm.Usage(), cost=0.0, ms=1, model="stub")

    ko = ["리셉션에 들어온 고양이", "7시 조금 넘어서 리셉션에 고양이가 있었어요."]
    echo = Echo([ko, ["Un chat à la réception", "Vers 7 h, un 고양이 était à la réception."]])
    assert translate.translate(echo, ko, "fr", source="ko") is None
    assert echo.bodies[0].startswith("Translate these 2 texts from Korean into French")
    fr = ["Un chat à la réception", "Un peu après 7 h, un chat était à la réception."]
    assert translate.translate(Echo([fr]), ko, "fr", source="ko") == fr
    assert translate._foreign_script(["un chat"], "fr") is False and translate._foreign_script(["고양이"], "ja") is False


class Heard:
    """The operator, as the watcher sees it: what it was handed."""
    def __init__(self):
        self.lines, self.items = [], []

    def submit(self, line, item=None, limit=1500):
        self.lines.append(line)
        self.items.append(item() if callable(item) else item)
        return True


def cam(running=True, playing=True, held=None, standby=False):
    return {"running": running, "playing": playing, "standby": standby,
            "held": {"to": {"t": held, "time": "?"}} if held else None}


def test_a_camera_without_a_picture_is_told_to_the_operator_once_and_again_when_back(caplog):
    """12-19: the back pond's camera gave nothing from 08:07 and nobody was told. A watched camera that Sara runs but
    that plays nothing, or whose process ended after it played, is told after camera_gone_after_s, in one line for
    those gone together; once more when it plays again. Off ones, standby, skipped ones: never."""
    import logging
    from diane import config, wake
    d = skip_diane('[watch]\nskip = ["stream"]\n')
    d.session, d.gone, d.cam_info, d.cam_info_at = Heard(), {}, {"pond": {"description": "the back pond"}}, 1e12
    d.recalled = set()
    t0 = 1_800_000_000.0
    rows = {"gate": cam(), "pond": cam(playing=False, held=t0 - 600), "off": cam(running=False, playing=None),
            "stream": cam(playing=False, held=t0 - 900), "held": cam(playing=False, standby=True)}
    with caplog.at_level(logging.INFO, logger="diane"):
        d.camera_state(rows, t0)            # already without a picture at the start: counted from its last picture
    assert len(d.session.lines) == 1
    line = d.session.lines[0]
    assert line.startswith("[Diane] camera without a picture: pond since ") and "(10 min; Sara runs it" in line
    assert "stream" not in line and "off" not in line and "held" not in line and "gate" not in line
    item = d.session.items[0]
    assert item["kind"] == "note" and item["camera_state"] == "gone" and item["camera"] == "pond"
    assert item["cameras"][0]["minutes"] == 10 and item["cameras"][0]["place"] == "the back pond"
    assert item["needs_answer"] is False and item["v"] == wake.VERSION
    assert any("pond since" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)
    d.camera_state(rows, t0 + 60)
    assert len(d.session.lines) == 1                                    # told once
    # a short loss is not told
    rows["gate"] = cam(playing=False, held=t0 + 100)
    d.camera_state(rows, t0 + 120)
    rows["gate"] = cam()
    d.camera_state(rows, t0 + 240)
    assert len(d.session.lines) == 1
    # three go within a minute or so (one switch): one line for them; the gate's process ends
    rows.update({"gate": cam(running=False, playing=None), "a": cam(playing=False, held=t0 + 290)})
    for t in range(300, 660, 60):
        if t == 420:                        # b goes 2 minutes after the others: told with them, before its 5 minutes
            rows["b"] = cam(playing=False, held=t0 + 410)
        d.camera_state(rows, t0 + t)
        assert len(d.session.lines) == (2 if t >= 600 else 1), t
    assert d.gone["b"]["told"] and "(3 min;" in d.session.lines[1]
    line = d.session.lines[1]
    assert line.startswith("[Diane] 3 cameras without a picture: a since ") and "gate since" in line and "b since" in line
    assert "its Sara process ended" in line and "perhaps one switch" in line
    assert d.session.items[1]["camera"] is None and [c["camera"] for c in d.session.items[1]["cameras"]] == ["a", "gate", "b"]
    # pond and a play again: one line
    rows.update({"pond": cam(), "a": cam()})
    d.camera_state(rows, t0 + 720)
    assert len(d.session.lines) == 3
    assert d.session.lines[2].startswith("[Diane] 2 cameras giving pictures again at ")
    assert "pond (without a picture from" in d.session.lines[2] and d.session.items[2]["camera_state"] == "back"
    # the operator is down for a moment: asked again at the next look, not lost
    d.session.submit = lambda line, item=None, limit=1500: False
    rows["c"] = cam(playing=False, held=t0 + 300)
    d.camera_state(rows, t0 + 720)
    assert not d.gone["c"]["told"]
    d.session = Heard()
    d.camera_state(rows, t0 + 780)
    assert d.gone["c"]["told"] and d.session.lines[0].startswith("[Diane] camera without a picture: c since")
    # a camera gone from Sara's list is forgotten; no operator at all: the log says so, once
    del rows["b"], rows["c"]
    d.session = None
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="diane"):
        rows["e"] = cam(playing=False, held=t0)
        d.camera_state(rows, t0 + 840)
        d.camera_state(rows, t0 + 900)
    assert "b" not in d.gone and d.gone["e"]["told"]
    assert len([r for r in caplog.records if "no operator runs to hear it" in r.getMessage()]) == 1
    (config.DATA / "diane.toml").unlink()
    config.reload()


def restarted(d, toml='[watch]\nskip = ["stream"]\n'):
    """The watcher started again: nothing in memory, what it kept in DATA read as cameras_watch does at its start."""
    n = skip_diane(toml)
    n.session, n.gone, n.recalled, n.cam_info, n.cam_info_at = Heard(), {}, set(), {}, 1e12
    n.recall_played()
    return n


def test_cameras_that_played_before_a_restart_and_do_not_run_after_it_are_told(tmp_path):
    """12-19 21:20: a power cut. The machine came up with every camera process ended and the watcher said nothing:
    each camera "did not run and never played in this run", so it counted as off on purpose. The cameras that played
    at the watcher's last look are kept on disk; at its next start those that do not run are told, in ONE line, and
    when (nearly) none of them runs after about a minute, not five: the house is blind."""
    import json
    from diane import config, watch
    assert tmp_path.resolve() in config.DATA.resolve().parents
    d = skip_diane('[watch]\nskip = ["stream"]\n')
    d.session, d.gone, d.recalled, d.cam_info, d.cam_info_at = Heard(), {}, set(), {}, 1e12
    t0 = 1_800_000_000.0
    names = ["gate", "hall", "bar", "coop"]
    rows = {**{c: cam() for c in names}, "pond": cam(playing=False), "off": cam(running=False, playing=None),
            "stream": cam(), "held": cam(playing=False, standby=True)}
    d.camera_state(rows, t0)
    d.camera_state(rows, t0 + 60)
    kept = json.loads((config.DATA / watch.PLAYED).read_text(encoding="utf-8"))
    assert kept["t"] == t0 + 60 and kept["cameras"] == {c: t0 + 60 for c in names}  # not pond, off, held, the skipped one
    assert d.session.lines == []

    # the power goes; the machine is up again five minutes later, the watcher with it, no camera process runs
    t1 = t0 + 400
    dead = {c: cam(running=False, playing=None) for c in rows}
    n = restarted(d)
    assert n.recalled == set(names)
    n.camera_state(dead, t1)
    assert n.session.lines == []                        # a moment for the cameras to be started after the watcher
    n.camera_state(dead, t1 + 30)
    assert n.session.lines == []
    n.camera_state(dead, t1 + 61)
    assert len(n.session.lines) == 1
    line = n.session.lines[0]
    assert line.startswith("[Diane] 4 cameras without a picture since ") and "their Sara processes ended): " in line
    assert "(7 min; their" in line                      # since the last look before the cut, not since the start
    assert line.count("since") == 1 and "Ended together" in line and "perhaps one switch" not in line
    assert line.split("): ")[1].split(".")[0].split(", ") == names     # not pond, off, held, the skipped one
    item = n.session.items[0]
    assert item["camera_state"] == "gone" and sorted(c["camera"] for c in item["cameras"]) == sorted(names)
    assert item["cameras"][0]["minutes"] == 7
    n.camera_state(dead, t1 + 400)
    assert len(n.session.lines) == 1                    # told once
    assert json.loads((config.DATA / watch.PLAYED).read_text(encoding="utf-8"))["cameras"] == {}
    # Sara starts them: one line when they play again; the pond's camera still gives nothing and was never in it
    up = {**{c: cam() for c in names}, "pond": cam(playing=False), "off": cam(running=False, playing=None)}
    n.camera_state(up, t1 + 460)
    assert len(n.session.lines) == 2 and n.session.lines[1].startswith("[Diane] 4 cameras giving pictures again at ")
    assert sorted(json.loads((config.DATA / watch.PLAYED).read_text(encoding="utf-8"))["cameras"]) == sorted(names)

    # a restart of the watcher alone: the cameras play on, nothing is said
    m = restarted(n)
    m.camera_state(up, t1 + 500)
    m.camera_state(up, t1 + 900)
    assert [x for x in m.session.lines if "pond" not in x] == []
    # the cameras are started a few seconds after the watcher (both at boot): nothing is said
    m = restarted(m)
    m.camera_state({c: cam(running=False, playing=None) for c in up}, t1 + 1000)
    m.camera_state({**up, "pond": cam(running=False, playing=None)}, t1 + 1060)
    m.camera_state({**up, "pond": cam(running=False, playing=None)}, t1 + 1400)
    assert m.session.lines == []
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_one_camera_of_many_that_does_not_run_after_a_restart_waits_like_any_other(tmp_path, monkeypatch, caplog):
    """One of four not running at the start is no blind house: told after camera_gone_after_s from the start, as
    without a picture since the last look before it. One that Sara runs again but that plays nothing: the same.
    A site's only camera not running at the start is the whole house: a minute. A file that is not ours: as before."""
    import json
    from diane import config, watch
    d = skip_diane("")
    d.session, d.gone, d.recalled, d.cam_info, d.cam_info_at = Heard(), {}, set(), {}, 1e12
    t0 = 1_800_000_000.0
    names = ["gate", "hall", "bar", "coop"]
    d.camera_state({c: cam() for c in names}, t0)
    n = restarted(d, "")
    t1 = t0 + 120
    rows = {"gate": cam(running=False, playing=None), "hall": cam(playing=False), "bar": cam(), "coop": cam()}
    for t in (0, 60, 120, 240):
        n.camera_state(rows, t1 + t)
        assert n.session.lines == [], t
    n.camera_state(rows, t1 + 300)
    assert len(n.session.lines) == 1
    line = n.session.lines[0]
    assert line.startswith("[Diane] 2 cameras without a picture: gate since ") and "hall since" in line
    assert "(7 min; its Sara process ended)" in line and "(7 min; Sara runs it" in line and "bar" not in line
    # three of four do not run: the house is blind, a minute
    n = restarted(d, "")
    assert n.recalled == {"bar", "coop"}                # gate and hall were told: no longer among those that played
    d.camera_state({c: cam() for c in names}, t0)
    n = restarted(d, "")
    rows = {"gate": cam(), "hall": cam(running=False, playing=None), "bar": cam(running=False, playing=None),
            "coop": cam(running=False, playing=None)}
    n.camera_state(rows, t1)
    n.camera_state(rows, t1 + 60)
    assert len(n.session.lines) == 1 and n.session.lines[0].startswith("[Diane] 3 cameras without a picture since ")
    # the only camera
    d = skip_diane("")
    d.session, d.gone, d.recalled, d.cam_info, d.cam_info_at = Heard(), {}, set(), {}, 1e12
    d.camera_state({"gate": cam()}, t0)
    n = restarted(d, "")
    n.camera_state({"gate": cam(running=False, playing=None)}, t1)
    n.camera_state({"gate": cam(running=False, playing=None)}, t1 + 60)
    assert n.session.lines and n.session.lines[0].startswith("[Diane] camera without a picture: gate since ")
    assert "its Sara process ended" in n.session.lines[0]
    # Sara's list comes short at the first look after the start (one reply): the cameras kept are not dropped for it
    d.camera_state({c: cam() for c in names}, t0)
    n = restarted(d, "")
    dead = {c: cam(running=False, playing=None) for c in names}
    n.camera_state({"gate": dead["gate"]}, t1)
    assert sorted(json.loads((config.DATA / watch.PLAYED).read_text(encoding="utf-8"))["cameras"]) == sorted(names)
    n.camera_state(dead, t1 + 60)
    n.camera_state(dead, t1 + 120)
    assert len(n.session.lines) == 1 and n.session.lines[0].startswith("[Diane] 4 cameras without a picture since ")
    # ... but one that Sara no longer lists at all is forgotten after camera_gone_after_s, without a word
    d.camera_state({c: cam() for c in names}, t0)
    n = restarted(d, "")
    rows = {c: cam() for c in names if c != "coop"}
    for t in (0, 60, 240, 300, 360):
        n.camera_state(rows, t1 + t)
    assert n.session.lines == [] and "coop" not in n.gone
    assert "coop" not in json.loads((config.DATA / watch.PLAYED).read_text(encoding="utf-8"))["cameras"]
    # the file is on the disk before it takes the old one's place (it is read after a power cut)
    synced = []
    monkeypatch.setattr(watch.os, "fsync", lambda fd: synced.append(fd))
    n.camera_state(rows, t1 + 420)
    assert len(synced) == 1
    # what is in DATA is not what the watcher wrote: the start goes on as if nothing were kept, and says so
    for text in ("", "[]", '{"cameras": [1]}', '{"cameras": {"gate": "x"}}', "{"):
        (config.DATA / watch.PLAYED).write_text(text, encoding="utf-8")
        caplog.clear()
        n = restarted(d, "")
        assert n.recalled == set() and n.gone == {}, text
        assert any("is not what the watcher wrote" in r.getMessage() for r in caplog.records), text
    (config.DATA / watch.PLAYED).unlink()
    caplog.clear()
    assert restarted(d, "").recalled == set() and not caplog.records      # the first start: nothing to say
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_the_camera_check_is_off_at_zero(monkeypatch):
    from diane import config, sara
    d = skip_diane('[watch]\ncamera_gone_after_s = 0\n')
    monkeypatch.setattr(sara, "cameras", lambda: (_ for _ in ()).throw(AssertionError("asked")))
    d.cameras_watch()                       # returns at once, Sara not asked
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_events_left_waiting_by_a_stopped_watcher_are_looked_at_or_closed_at_the_start(caplog):
    """The waiting list is in memory: an event that waited for its look when the watcher stopped stayed 'queued'
    in the ledger for ever (12 of 37,000 on the first site). The next watcher takes them over."""
    import logging
    import queue
    import threading
    import time
    from collections import defaultdict
    from diane import config
    from diane.ledger import Ledger
    d = skip_diane('[watch]\nskip = ["stream"]\n[sara]\nrecent_minutes = 10\n')
    d.ledger, d.dry = Ledger(), False
    d.pending, d.pending_lock, d.ready = defaultdict(list), threading.Lock(), queue.Queue()
    now = time.time()

    def ev(t):
        return {"kind": "motion", "state": "end", "from": {"t": t - 4}, "to": {"t": t}}
    fresh = d.ledger.add_event("gate", ev(now - 60), "queued")
    fresh2 = d.ledger.add_event("gate", ev(now - 30), "queued")
    old = d.ledger.add_event("gate", ev(now - 3600), "queued")
    unwatched = d.ledger.add_event("stream", ev(now - 60), "queued")
    done = d.ledger.add_event("gate", ev(now - 90), "triaged")

    def status(i):
        return d.ledger.q("SELECT status, reason FROM events WHERE id=?", (i,))[0]
    with caplog.at_level(logging.INFO, logger="diane"):
        d.take_over()
    assert [r["id"] for r in d.pending["gate"]] == [fresh, fresh2] and d.ready.get_nowait() == "gate"
    assert d.ready.empty(), "one look for the camera's events together"
    assert status(fresh)[0] == "queued" and status(done)[0] == "triaged"
    for i in (old, unwatched):
        assert status(i)[0] == "expired" and "watcher stopped" in status(i)[1]
    assert "2 looked at now, 2 too old (expired)" in caplog.text
    d.dry, d.pending = True, defaultdict(list)                     # a dry run leaves them for the real watcher
    d.take_over()
    assert not d.pending and status(fresh)[0] == "queued"
    # ... a look again at an event that went on then (Diane.look_again) has nothing to add now
    d.dry = False
    again = d.ledger.add_event("gate", {**ev(now - 20), "early": True, "look_again": 2}, "queued")
    d.take_over()
    assert tuple(status(again)) == ("same", "look again: the watcher stopped")
    assert again not in [r["id"] for r in d.pending["gate"]]
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_a_look_that_the_stop_cut_is_no_error_and_waits_for_the_next_start(caplog, monkeypatch):
    """The watcher's stop ends the observer's process under a running look: its call fails. That was an error with
    a traceback at every restart (the first site's operator found one in her log check each time). The events
    stay 'queued' for the next watcher; a look that fails while the watcher runs is an error as before."""
    import logging
    import queue
    import threading
    from collections import defaultdict
    from diane import config, watch
    from diane.ledger import Ledger
    monkeypatch.setattr(watch, "STOP_GRACE_S", 0.01)
    d = skip_diane('[watch]\n')
    d.ledger, d.dry, d.stop = Ledger(), False, threading.Event()
    d.pending, d.pending_lock, d.ready = defaultdict(list), threading.Lock(), queue.Queue()
    now = time.time()

    def waiting(cam, n):
        for i in range(n):
            eid = d.ledger.add_event(cam, {"kind": "motion", "state": "end", "from": {"t": now - 9 + i},
                                           "to": {"t": now - 5 + i}}, "queued")
            d.pending[cam].append(dict(d.ledger.q("SELECT * FROM events WHERE id=?", (eid,))[0]))
        d.ready.put(cam)
        return [r["id"] for r in d.pending[cam]]

    def status(i):
        return tuple(d.ledger.q("SELECT status, reason, group_id FROM events WHERE id=?", (i,))[0])
    failed, cut = waiting("yard", 1), waiting("gate", 2)

    def look(cam, rows):
        if cam == "gate":                                  # as Diane.look leaves a group when the observer is asked
            d.ledger.update("events", rows[1]["id"], status="merged", group_id=rows[0]["id"])
            d.stop.set()
        raise RuntimeError(f"the observer's call failed at {cam}")
    d.look = look
    with caplog.at_level(logging.INFO, logger="diane"):
        d.worker()
    assert status(failed[0])[:2] == ("error", "the observer's call failed at yard")
    assert [status(i)[::2] for i in cut] == [("queued", None)] * 2, "the group is undone: both wait again"
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == ["look yard: the observer's call failed at yard"], "the cut look writes no error"
    assert "look gate: cut by the stop; 2 event(s) wait for the next start" in caplog.text
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_the_zoom_is_cut_at_the_moment_the_thing_was_seen_best(monkeypatch):
    """The zoom was cut out of the still of the moment Sara found the motion; in a third of the first site's kept
    clips the thing the trackers followed was not in view then (a person crossing a doorway two seconds later: the
    zoom showed the empty doorway and the first look called a cat). It is cut out of the camera's picture of the
    moment the tracker saw the thing best, counted from the clip's real start, and the caption names the moment."""
    import time
    from PIL import Image
    from diane import sara
    from diane.detector import track_zoom, zoom_moment, zoom_track
    from diane.observer import describe, pictures_dir
    walker = {"id": 3, "name": "person", "frames": 12, "conf": 0.7, "first": [0.10, 0.40, 0.05, 0.20],
              "last": [0.30, 0.40, 0.05, 0.20], "moved": 0.14, "alive": True, "path": [], "t0": 5.0, "t1": 6.2,
              "best": {"t": 5.6, "box": [0.20, 0.30, 0.06, 0.34], "conf": 0.8}}
    couch = {"id": 1, "name": "couch", "frames": 80, "conf": 0.6, "first": [0.5, 0.5, 0.3, 0.3],
             "last": [0.5, 0.5, 0.3, 0.3], "moved": 0.0, "alive": False, "path": [], "t0": 0, "t1": 8,
             "best": {"t": 1.0, "box": [0.5, 0.5, 0.3, 0.3], "conf": 0.6}}
    assert zoom_track([couch, walker])["id"] == 3 and zoom_track([couch]) is None
    x, y, w, h = track_zoom([couch, walker])
    assert y <= 0.30 and y + h >= 0.64, "the box where it was seen best is inside the zoom"
    t0 = time.time() - 60
    assert zoom_moment(walker, t0 - 3.5) == t0 - 3.5 + 5.6, "from the clip's real start, not 2 s before the event"
    assert zoom_moment(None, t0) is None and zoom_moment(walker, None) is None
    assert zoom_moment({**walker, "best": None}, t0) is None

    d = early_diane("")
    asked = []

    def look_still(cam, at, path, zoom=None, width=1280):
        asked.append((cam, at, width))
        Image.new("RGB", (1920, 1080), (40, 40, 40)).save(path)
        return {}
    monkeypatch.setattr(sara, "look_still", look_still)
    monkeypatch.setattr(sara, "look_sheet", lambda *a, **k: (_ for _ in ()).throw(sara.SaraError("x", "no sheet")))
    full = pictures_dir("gate", t0) / "full.jpg"
    Image.new("RGB", (1920, 1080), (90, 90, 90)).save(full)
    g = {"t_from": t0, "t_to": t0 + 4, "region": "0.5,0.5,0.2,0.2", "events": 1, "found_by": {"pictures"},
         "peak_ratio": None, "key_pictures": 2, "region_at": t0 + 1}
    when = zoom_moment(walker, t0 - 3.5)
    sheet, zoom, notes = d.pictures("gate", g, "s1", full, track_zoom([couch, walker]), when)
    assert asked == [("gate", when, 1920)] and zoom.exists() and g["zoom_at"] == when and g["zoom_from"] == "track"
    assert not (zoom.parent / "s1-thing.jpg").exists(), "the picture of that moment is only cut from"
    with Image.open(zoom) as im:
        assert im.getpixel((5, 5)) == (40, 40, 40), "cut out of the picture of the thing's moment"
    text = "\n".join(c["text"] for c in describe("gate", {}, g, d.policy.camera("gate"), None, zoom)
                     if c.get("type") == "text")
    assert time.strftime("%H:%M:%S", time.localtime(when)) in text and "saw the thing it followed best" in text
    # Sara has that moment no more: the full still, and the caption of before
    monkeypatch.setattr(sara, "look_still", lambda *a, **k: (_ for _ in ()).throw(sara.SaraError("gone", "no")))
    sheet, zoom, notes = d.pictures("gate", g, "s2", full, track_zoom([couch, walker]), when)
    with Image.open(zoom) as im:
        assert im.getpixel((5, 5)) == (90, 90, 90) and g["zoom_at"] is None
    assert "at the moment the motion was found, around the thing" in "\n".join(
        c["text"] for c in describe("gate", {}, g, d.policy.camera("gate"), None, zoom) if c.get("type") == "text")
    # no track: Sara's region out of the full still, no second picture asked for
    asked.clear()
    monkeypatch.setattr(sara, "look_still", look_still)
    sheet, zoom, notes = d.pictures("gate", g, "s3", full, None, None)
    assert not asked and g["zoom_from"] == "region" and g["zoom_at"] is None and zoom.exists()


def test_a_cameras_own_model_follows_the_clip_and_a_track_says_where_it_went(monkeypatch):
    """A look at a gate before dawn read headlights that came down the drive as a car leaving (the owner corrected
    it): the two general trackers had no track in the clip's 211 pictures, and nine small pictures of lights read
    either way. The gate's own model, run on the same clip, followed the car from the upper right to the lower
    left, its box growing 16 times. So a model of a camera's own follows the clip too, and a travelling track is
    told from its first box to its last, with whether the box grew or shrank."""
    import time
    from pathlib import Path
    from diane import sara
    from diane.detector import track_summary
    coming = {"id": 6, "name": "car", "frames": 26, "conf": 0.82, "first": [0.70, 0.20, 0.10, 0.10],
              "last": [0.0, 0.30, 0.40, 0.60], "moved": 0.46, "alive": True, "stir": 0.9, "stir_frames": 20,
              "path": [[0.75, 0.25], [0.49, 0.47]], "t0": 13.7, "t1": 16.3, "best": None}
    leaving = {**coming, "id": 7, "first": [0.10, 0.40, 0.40, 0.50], "last": [0.72, 0.20, 0.10, 0.125]}
    across = {**coming, "id": 8, "name": "person", "first": [0.10, 0.50, 0.10, 0.20], "last": [0.60, 0.50, 0.10, 0.22]}
    text = track_summary([coming, leaving, across], None, 211)
    assert "car #6 in 26/211 frames, conf 0.82, moved 0.46 from (0.75,0.25) to (0.20,0.60), its box grew 24x" in text
    assert "from (0.30,0.65) to (0.77,0.26), its box shrank 16x" in text
    assert "from (0.15,0.60) to (0.65,0.61), inside" in text, "about the same size: nothing said of it"

    (Path.home() / "gate.pt").write_bytes(b"")
    d = early_diane('''
[vision.models.gate]
path = "~/gate.pt"
about = "vehicles at a gate, day and night"
cameras = ["gate"]
''')
    asked, bounds, frames = [], [], [211]

    class Vision:
        enabled = True

        def detect(self, image, model="site", vocab=None, first=False):
            asked.append(("detect", model))
            return []

        def track(self, video, model="general", vocab=None, fps=10, best_image=None, ignore=None, max_frames=0,
                  long=False, first=False):
            asked.append(("track", model))
            bounds.append((max_frames, long))
            return {"tracks": [dict(coming)] if model == "gate" else [], "frames": frames[0], "best": None,
                    "cut": frames[0] == max_frames}
    d.vision = Vision()
    d.info = lambda cam: {}
    monkeypatch.setattr(sara, "look_still", lambda cam, at, path, zoom=None, width=1280: {})
    made = []
    monkeypatch.setattr(sara, "clip", lambda cam, a, b, path, fps=10, width=1280: made.append(b - a) or {})
    t0 = time.time() - 60
    d.see("gate", {"t_from": t0 - 1200, "t_to": t0, "region": None, "region_at": None}, d.policy.camera("gate"), Path.home(), "s0")
    assert round(made.pop()) == 307, "of a long one no more is cut than the trackers read"
    asked.clear()
    bounds.clear()
    g = {"t_from": t0, "t_to": t0 + 17, "region": "0.6,0.2,0.2,0.3", "region_at": t0 + 1}
    vis = d.see("gate", g, d.policy.camera("gate"), Path.home(), "s1")
    assert round(made[0]) == 21
    assert asked == [("detect", "gate"), ("track", "general"), ("track", "open"), ("track", "gate")]
    assert vis["tracks_all"] == [coming] and vis["own"]["frames"] == 211
    assert "this camera's own model (vehicles at a gate, day and night), tracking a clip" in vis["text"]
    assert "its box grew 24x" in vis["text"] and "from the picture's top left" in vis["text"]
    assert vis["text"].count("no track in 211 frames") == 2, "the two general trackers had nothing"
    asked.clear()
    vis = d.see("lounge", g, d.policy.camera("lounge"), Path.home(), "s2")
    assert asked == [("detect", "general"), ("track", "general"), ("track", "open")] and vis["own"] is None
    assert "this camera's own model" not in vis["text"]
    # a long event's clip goes to the second vision server; the trackers follow five minutes of a clip, no more,
    # and the line says so
    from diane.watch import TRACK_FRAMES
    assert set(bounds) == {(TRACK_FRAMES, False)} and "tracking a clip from 2 s before to 2 s after" in vis["text"]
    bounds.clear()
    frames[0] = TRACK_FRAMES
    vis = d.see("lounge", {**g, "t_to": t0 + 400}, d.policy.camera("lounge"), Path.home(), "s3")
    assert set(bounds) == {(TRACK_FRAMES, True)}
    assert f"tracking the first {TRACK_FRAMES // 10} s of a clip from 2 s before the event (the event goes on after them)" \
        in vis["text"]


def test_a_clip_waits_for_another_one_of_its_camera(monkeypatch):
    """Sara makes one clip of a camera at a time and says "busy" to the next: a look gave its clip up then, and the
    trackers had nothing to follow."""
    from pathlib import Path
    from diane import sara
    replies, asked = ["busy", "busy", None], []

    def run(args, timeout=60):
        asked.append(args)
        why = replies.pop(0)
        if why:
            raise sara.SaraError(why, "one at a time")
        return [{"pictures": 40}]
    monkeypatch.setattr(sara, "run", run)
    monkeypatch.setattr(sara.time, "sleep", lambda s: None)
    assert sara.clip("yard", 1.0, 2.0, Path("a.mp4")) == {"pictures": 40} and len(asked) == 3
    replies[:] = ["not_held"]
    with pytest.raises(sara.SaraError):                       # anything else is said at once
        sara.clip("yard", 1.0, 2.0, Path("a.mp4"))
    monkeypatch.setattr(sara, "CLIP_BUSY_S", -1)
    replies[:] = ["busy", None]
    with pytest.raises(sara.SaraError):                       # and not for ever
        sara.clip("yard", 1.0, 2.0, Path("a.mp4"))


def test_a_reason_in_another_script_is_asked_for_once_more_in_the_sites_language():
    """What the observer reads is English, and its reason came in English beside a Korean label in 23 of 326 looks
    of the first site's midday (in 3 with the language named as the question's last words). A language with a
    script of its own shows it: the same answer is asked for once more in the language; its label and reason are
    taken, the judgement stays the first one's."""
    from diane import llm
    from diane.observer import Verdict, describe, in_language, judge
    assert in_language("빛 변화", "ko") and not in_language("Only the light band moved.", "ko")
    assert in_language("Only the light band moved.", "fr") and in_language("", "ko")
    assert in_language("Свет", "ru") and not in_language("light", "ja") and in_language("光の変化", "ja")

    def verdict(reason, label="빛 변화", real=False, what="light_change"):
        return Verdict(real=real, what=what, label=label, count=0, severity=0, confidence=0.8, reason=reason,
                       escalate=False)

    class Model:
        def __init__(self, *answers):
            self.answers, self.asked = list(answers), []

        def ask(self, system, content, schema):
            self.asked.append(content)
            return llm.Reply(self.answers.pop(0), llm.Usage(100, 20), 0.01, 3000, "m")

    skip_diane('[site]\nlanguage = "ko"\n')
    m = Model(verdict("Only the light band moved."), verdict("빛 띠만 움직였습니다.", "조명 변화", True, "person"))
    v, r = judge(m, [llm.text("q")])
    assert len(m.asked) == 2 and "not in Korean" in m.asked[1][-1]["text"] and "light band" in m.asked[1][-1]["text"]
    assert (v.reason, v.label) == ("빛 띠만 움직였습니다.", "조명 변화") and (v.real, v.what) == (False, "light_change")
    assert round(r.cost, 2) == 0.02 and r.ms == 6000 and r.usage.input_tokens == 200
    m = Model(verdict("빛 띠만 움직였습니다."))
    assert judge(m, [llm.text("q")])[0].reason.startswith("빛") and len(m.asked) == 1
    m = Model(verdict("English."), verdict("English again."))          # the first answer stands; no third try
    assert judge(m, [llm.text("q")])[0].reason == "English." and len(m.asked) == 2
    skip_diane('[site]\nlanguage = "fr"\n')
    m = Model(verdict("Only the light band moved."))
    assert judge(m, [llm.text("q")])[0].reason.startswith("Only") and len(m.asked) == 1
    # and the question ends with the language
    g = {"t_from": 1e9, "t_to": 1e9 + 4, "region": None, "events": 1, "found_by": {"sizes"}, "peak_ratio": None,
         "key_pictures": 0}
    from diane.policy import Policy
    assert describe("gate", {}, g, Policy().camera("gate"), None, None)[-1]["text"].endswith(
        "Write label and reason in French.")


def test_long_clips_have_a_vision_server_of_their_own(monkeypatch, caplog):
    """The vision server takes one request at a time. Both trackers on the clip of a 3.4-minute event held it for
    51 s, and three other cameras' looks, begun 3 s after their events, waited 50 s for their first word. Cutting
    long clips to their first 30 s was measured on the first site's 114 kept ones: the trackers then miss a person
    in 8 and a cat in 5. So the clips of long events go to a second server, started with the first of them; when
    it cannot start or load (no memory left on the GPU), the first server takes them as before."""
    import json
    from diane import detector

    class Proc:
        def __init__(self, name, answers=None):
            self.name, self.got, self.dead, self.answers = name, [], False, answers or []
            self.stdin, self.stdout = self, self

        def write(self, line):
            self.got.append(json.loads(line))

        def flush(self):
            pass

        def readline(self):
            return json.dumps(self.answers.pop(0) if self.answers else
                              {"ok": True, "tracks": [], "detections": [], "by": self.name}) + "\n"

        def poll(self):
            return 0 if self.dead else None

        def kill(self):
            self.dead = True

        def wait(self):
            pass

    skip_diane('[vision]\npython = "/nowhere/python"\n')
    v = detector.Vision()
    started = []

    def start():
        started.append(Proc(f"server {len(started) + 1}"))
        return started[-1]
    monkeypatch.setattr(v, "_start", start)
    assert v.track("a.mp4")["by"] == "server 1" and v.detect("a.jpg", "general") is not None
    assert v.track("b.mp4", long=True)["by"] == "server 2" and v.track("c.mp4", long=True)["by"] == "server 2"
    assert [len(p.got) for p in started] == [2, 2] and v.track("d.mp4")["by"] == "server 1"
    v.close()
    assert all(p.dead for p in started)

    # the second server cannot start: the first takes the long clip, one line, and no new try within the hour
    v, started[:] = detector.Vision(), []

    def start_one():
        if started:
            raise RuntimeError("the vision server did not start (DATA/vision.log)")
        return start()
    monkeypatch.setattr(v, "_start", start_one)
    v.track("a.mp4")
    assert v.track("b.mp4", long=True)["by"] == "server 1" and v.track("c.mp4", long=True)["by"] == "server 1"
    assert caplog.text.count("no second server") == 1 and len(started) == 1

    # it starts, and has no memory for the models: it is ended, the first takes the clip
    v, started[:] = detector.Vision(), []

    def start_full():
        p = start()
        if len(started) == 2:
            p.answers = [{"ok": False, "error": "CUDA out of memory. Tried to allocate 20.00 MiB"}]
        return p
    monkeypatch.setattr(v, "_start", start_full)
    v.track("a.mp4")
    assert v.track("b.mp4", long=True)["by"] == "server 1" and started[1].dead and not started[0].dead
    # another error of the second server is the clip's, not the server's: it is raised as before
    v.long_off_until = 0.0
    monkeypatch.setattr(v, "_start", lambda: Proc("server 3", [{"ok": False, "error": "cannot open the video"}]))
    with pytest.raises(RuntimeError, match="cannot open"):
        v.track("e.mp4", long=True)


def test_long_clips_do_not_hold_every_look():
    """2026-12-24: another program had the first site's GPUs, a long clip took minutes, all eight looks stood in the
    second server's line, and for 14 minutes only one camera got a verdict while the first server had nothing to do.
    When its line is full a long clip's first 30 s go to the first server."""
    import threading
    from diane import detector
    skip_diane('[vision]\npython = "/nowhere/python"\n[watch]\nworkers = 8\n')
    v, asked, go = detector.Vision(), [], threading.Event()
    v.p = v.p_long = type("P", (), {"poll": lambda self: None, "kill": lambda self: None, "wait": lambda self: None})()
    v.p_long = type("P", (), {"poll": lambda self: None})()

    def answer(p, req):
        asked.append(("long" if p is v.p_long else "first", req.get("max_frames")))
        if p is v.p_long:
            assert go.wait(10)
        return {"ok": True, "tracks": [], "frames": 1}
    v._answer = answer
    assert v.long_line == 2
    held = [threading.Thread(target=v.track, args=(f"{i}.mp4",), kwargs={"max_frames": 3000, "long": True})
            for i in range(3)]
    for n, t in enumerate(held, 1):
        t.start()
        end = time.time() + 5
        while v.lock_long.busy() < n and time.time() < end:
            time.sleep(0.005)
    assert v.lock_long.busy() == 3 and v.lock_long.waiting() == 2
    v.track("d.mp4", max_frames=3000, long=True)              # the fourth does not wait
    v.track("e.mp4", max_frames=3000)                         # a short event's clip is never cut
    assert asked == [("long", 3000), ("first", 300), ("first", 3000)]
    go.set()
    for t in held:
        t.join(5)
    v.track("f.mp4", max_frames=3000, long=True)
    assert asked[3:] == [("long", 3000)] * 3, "with room in the line: whole again"
    # one server for all: a line of its own work does not cut the clip, a full one does
    v.long_off_until, asked[:] = time.time() + 60, []
    v.track("g.mp4", max_frames=3000, long=True)
    v.lock.waiting = lambda: 3
    v.track("h.mp4", max_frames=3000, long=True)
    assert asked == [("first", 3000), ("first", 300)]


def test_a_part_of_a_clip_does_not_close_the_gate(monkeypatch):
    """The vision gate drops an event in which the local models found nothing: not when they saw a part of it."""
    for cut, status in ((False, "dropped"), (True, "asked")):
        d = early_diane()
        t0 = time.time() - 60
        d.policy.camera = lambda cam: {"vision_gate": "on"}
        eid = d.ledger.add_event("hall", {"kind": "motion", "from": {"t": t0}, "to": {"t": t0 + 40}}, "queued")
        row = dict(d.ledger.q("SELECT * FROM events WHERE id=?", (eid,))[0])
        found = {"tracks": [], "frames": 300, "cut": cut, "best": None}
        d.see = lambda *a: {"full": "x.jpg", "site_in": [], "site_out": [], "general": found, "open": found, "own": None,
                            "tracks_all": [], "notes": [], "text": "", "clip": None, "best": None, "light": None}

        class Asked(Exception):
            pass

        def came_back(*a):
            raise Asked
        d.came_back = came_back
        try:
            d.look_at("hall", [row])
            got = d.ledger.q("SELECT status FROM events WHERE id=?", (eid,))[0][0]
        except Asked:
            got = "asked"
        assert got == status, cut


def test_the_operator_hears_that_the_looks_are_behind(monkeypatch, caplog):
    """2026-12-24: the looks came 20 s late, then 60, then for one camera alone, and nobody knew for an hour."""
    import logging
    caplog.set_level(logging.INFO)
    d = early_diane()
    said, now = [], time.time()
    d.behind, d.session = None, type("S", (), {"submit": lambda self, line, item=None: said.append(line) or True})()
    old = d.ledger.add_event("hall", {"kind": "motion"}, "triaged")
    d.ledger.update("events", old, received=now - 9000)
    a, b = (d.ledger.add_event(c, {"kind": "motion"}, "queued") for c in ("hall", "gate"))
    d.ledger.update("events", a, received=now - 170)
    d.ledger.update("events", b, received=now - 5)
    d.looks_behind(now)
    assert d.behind is None and not said, "not yet"
    d.looks_behind(now + 20)
    assert d.behind and not said, "seen once: the machine may just have slept"
    d.looks_behind(now + 40)
    d.looks_behind(now + 60)
    assert len(said) == 1 and "the looks are behind: 2 events wait" in said[0] and "(4 min)" in said[0]
    assert "silence from the cameras means nothing" in said[0] and caplog.text.count("the looks are behind") == 1
    d.ledger.update("events", a, status="triaged")
    d.looks_behind(now + 80)
    assert len(said) == 1, "the other one waits since 85 s: not in time yet"
    d.ledger.update("events", b, status="dropped")
    d.looks_behind(now + 100)
    d.looks_behind(now + 120)
    assert len(said) == 2 and "in time again" in said[1] and d.behind is None
    # a long event whose early look has spoken may wait; one that joined its group and had no look may not
    long = d.ledger.add_event("hall", {"kind": "motion", "after_early": a}, "queued")
    d.ledger.update("events", long, received=now - 400, group_id=long)
    d.looks_behind(now)
    assert d.behind is None
    more = d.ledger.add_event("hall", {"kind": "motion"}, "merged")
    d.ledger.update("events", more, received=now - 300, group_id=long)
    d.looks_behind(now)
    assert d.behind["since"] == now - 300
    d.ledger.update("events", long, status="triaged")
    d.looks_behind(now)
    assert d.behind is None and len(said) == 2
    assert "the looks are in time again" in caplog.text


def early_diane(toml: str = '[watch]\nearly_look_seconds = 3\n'):
    import queue
    import threading
    from collections import defaultdict
    from diane.episodes import Episodes
    from diane.ledger import Ledger
    from diane.policy import Policy
    d = skip_diane(toml)
    d.ledger, d.dry, d.stop = Ledger(), False, threading.Event()
    d.policy, d.policy_lock, d.episodes = Policy(), threading.Lock(), Episodes(d.ledger)
    d.pending, d.pending_lock, d.ready = defaultdict(list), threading.Lock(), queue.Queue()
    d.running, d.running_lock, d.just_ended = {}, threading.Lock(), {}
    from diane import config, notify, outage
    d.observer = None
    d.outage = outage.Outage(d)
    d.notifier = notify.Notifier(None, config.DATA)       # no channel, no first word
    from diane.attention import Attention
    d.attention = Attention(d.ledger)
    d.seen_at, d.began, d.first_lock, d.first_denied, d.first_stands = {}, 0.0, threading.Lock(), {}, {}
    d.first_weak, d.first_open = {}, {}
    d.vision = type("V", (), {"enabled": False, "waiting": lambda self: 0, "in_line": lambda self: 0.0})()   # (no local models: no look again, Diane.look_again)
    return d


def test_an_event_that_goes_on_is_looked_at_before_its_end(monkeypatch):
    """A verdict came after the event's end record: 15 s after the start of the median event of the first site, a
    minute after the start for a person who stayed (Sara ends an event 5 s after its last motion). With [watch]
    early_look_seconds the stretch so far is looked at that long after the begin record."""
    import json
    import threading
    import time
    from diane import config
    from diane.observer import describe, merge
    timers = []
    monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): timers.append((wait, fn, args)) or
                        type("T", (), {"start": lambda self: None, "daemon": True})())
    d = early_diane()
    now = time.time()

    def moment(t):
        return {"t": round(t, 3), "time": "x"}

    def begin(t, **k):
        return {"kind": "motion", "state": "begin", "t": t, "from": moment(t), "found_by": "pictures",
                "region": "0.1,0.1,0.2,0.2", "region_at": moment(t), **k}

    def end(t0, t1, **k):
        return {"kind": "motion", "state": "end", "t": t1, "from": moment(t0), "to": moment(t1),
                "seconds": round(t1 - t0, 1), "found_by": "both", "region": "0.1,0.1,0.2,0.2",
                "region_at": moment(t0), "peak_ratio": 3.1, "key_pictures": 2, **k}

    def row(i):
        return dict(d.ledger.q("SELECT * FROM events WHERE id=?", (i,))[0])

    def fire():
        wait, fn, args = timers.pop(0)
        fn(*args)
        return wait

    # 1. a short event: it ended before the early look's time; the end record is judged as ever
    d.take("gate", begin(now - 1))
    d.take("gate", end(now - 1, now - 0.5))
    assert fire() == 3 and not d.running, "the early timer finds the event ended"
    assert [r["status"] for r in map(row, (1,))] == ["queued"] and d.pending["gate"][0]["early"] is False
    assert fire() == d.s.settle_seconds, "the end record waits for its neighbours as before"
    d.pending["gate"].clear()

    # 2. an event that goes on: looked at 3 s after its begin record, at once, as its beginning
    t0 = now - 1
    d.take("gate", begin(t0))
    assert fire() == 3
    early = d.pending["gate"][0]
    assert early["early"] and d.ready.get_nowait() == "gate" and not timers, "no settle wait for an early look"
    assert early["t_from"] == round(t0, 3) and abs(early["t_to"] - time.time()) < 2 and early["region"]
    g = merge("gate", [early])
    assert g["going_on"] and "still goes on" in describe("gate", {}, g, d.policy.camera("gate"), None, None)[0]["text"]
    assert "still goes on" not in describe("gate", {}, {**g, "going_on": False}, d.policy.camera("gate"), None,
                                           None)[0]["text"]
    assert not merge("gate", [early, {**early, "early": False, "after_early": early["id"]}])["going_on"], \
        "the whole event waits in the same group: the look is at all of it"
    d.pending["gate"].clear()
    # ... it ended within 2 s of that look: the look's row takes the end record's facts, nothing is looked at again
    d.take("gate", end(t0, early["t_to"] + 1.5))
    r = row(early["id"])
    assert not d.pending["gate"] and not timers and d.ledger.q("SELECT COUNT(*) FROM events")[0][0] == 2
    assert r["t_to"] == round(early["t_to"] + 1.5, 3) and r["found_by"] == "both" and r["key_pictures"] == 2
    assert json.loads(r["raw"])["early"] is True

    # 3. an event that went on after its early look: its end record is a row of its own, looked at as a whole
    t0 = time.time() - 1
    d.take("gate", begin(t0))
    fire()
    early = d.pending["gate"].pop()
    d.ready.get_nowait()
    d.take("gate", end(t0, early["t_to"] + 30))
    whole = d.pending["gate"].pop()
    assert whole["after_early"] == early["id"] and whole["early"] is False and fire() == d.s.settle_seconds
    assert d.again([whole]), "the early look has not answered yet: the whole event is looked at"
    d.ledger.update("events", early["id"], status="episode", reason="episode 1")
    assert not d.again([whole]), "an episode counted the early look without a verdict: its rule decides the rest"
    d.ledger.update("events", early["id"], status="triaged")
    vid = d.ledger.insert("verdicts", event_id=early["id"], camera="gate", model="m", real=0, created=time.time())
    assert d.again([whole]), "the early look called it not real: the whole event is looked at, whatever episode"
    d.ledger.update("verdicts", vid, real=1)
    assert d.again([whole]), "and after a real early look too: 5 of 29 events of severity 2 were a 1 at their start"
    assert not d.again([early]) and not d.again([{"id": 99}])

    # 4. an early look that failed (no clip from Sara): the end record is an event like any other
    t0 = time.time() - 1
    d.take("gate", begin(t0))
    fire()
    early = d.pending["gate"].pop()
    d.ledger.update("events", early["id"], status="error", reason="clip: failed")
    d.take("gate", end(t0, early["t_to"] + 1))
    assert d.pending["gate"].pop()["after_early"] is None and fire() == d.s.settle_seconds

    # 5. the free rules judge the early record too; their no is not written (the end record's row says it)
    d.policy.data["cameras"]["gate"] = {**d.policy.camera("gate"), "ignore": ["0,0,0.5,0.5"]}
    before = d.ledger.q("SELECT COUNT(*) FROM events")[0][0]
    t0 = time.time() - 1
    d.take("gate", begin(t0))
    fire()
    assert not d.pending["gate"] and d.ledger.q("SELECT COUNT(*) FROM events")[0][0] == before
    d.take("gate", end(t0, time.time()))
    assert not d.pending["gate"] and not timers
    last = d.ledger.q("SELECT status, reason FROM events ORDER BY id DESC LIMIT 1")[0]
    assert tuple(last) == ("dropped", "in the ignored region 0,0,0.5,0.5")

    # 6. an old begin record (Sara's follow began again) gets no early look; nor does any with the setting at 0
    d.take("gate", begin(time.time() - 120))
    assert not timers and not d.running
    d1 = early_diane('[watch]\nearly_look_seconds = 3\nearly_look_cameras = ["door"]\n')
    d1.take("gate", begin(time.time() - 1))
    assert not timers and not d1.running, "the gate is not among the cameras that get an early look"
    d1.take("door", begin(time.time() - 1))
    assert fire() == 3 and d1.pending["door"][0]["early"]
    d0 = early_diane('[watch]\n')
    assert d0.s.early_look_seconds == 0
    d0.take("gate", begin(time.time() - 1))
    assert not timers and not d0.running
    d0.take("gate", end(time.time() - 1, time.time()))
    assert len(d0.pending["gate"]) == 1 and fire() == d0.s.settle_seconds
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_an_event_that_began_by_sizes_gets_its_early_look_once_a_key_picture_shows_it(monkeypatch):
    """At the first site's gate 25 of the 29 events of two days that the pictures confirmed began by the pictures'
    sizes (a car's lights), with no region in the begin record: where sizes alone are dropped their early look was
    refused, and the verdict on a car came 40 s after its start. Sara's seconds say whether a key picture showed
    the event since (within 3 s in 16 of the 25, 6 s in 23, 10 s in all)."""
    import threading
    import time
    from diane import config, sara
    from diane.observer import describe, merge
    timers, asked, answers = [], [], []
    monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): timers.append((wait, fn, args)) or
                        type("T", (), {"start": lambda self: None, "daemon": True})())

    def shown(cam, t_from, t_to):
        asked.append((cam, t_from))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(sara, "shown", shown)
    d = early_diane()
    d.policy.data["cameras"]["gate"] = {**d.policy.camera("gate"), "sizes_only": "drop"}

    def moment(t):
        return {"t": round(t, 3), "time": "x"}

    def begin(t):
        return {"kind": "motion", "state": "begin", "t": t, "from": moment(t), "found_by": "sizes", "region": None,
                "region_at": None}

    def end(t0, t1, by="both"):
        return {"kind": "motion", "state": "end", "t": t1, "from": moment(t0), "to": moment(t1),
                "seconds": round(t1 - t0, 1), "found_by": by, "region": "0.5,0.2,0.2,0.3" if by == "both" else None,
                "region_at": moment(t0 + 5) if by == "both" else None, "peak_ratio": 400.0, "key_pictures": 3}

    def fire():
        wait, fn, args = timers.pop(0)
        fn(*args)
        return wait

    def rows():
        return d.ledger.q("SELECT COUNT(*) FROM events")[0][0]

    # 1. no key picture shows it: asked at 3 s and every 2 s for as long as the event goes on (a car that came up
    #    to the first site's gate by night was shown by no key picture before 22 s), then the end record, dropped
    t0 = time.time() - 1
    answers[:] = [None, RuntimeError("timeout")] + [None] * 10
    d.take("gate", begin(t0))
    assert [fire() for _ in range(12)] == [3] + [2.0] * 11 and len(timers) == 1 and len(asked) == 12
    assert not d.pending["gate"] and rows() == 0, "a refused early look writes nothing"
    d.take("gate", end(t0, time.time(), by="sizes"))
    assert not d.pending["gate"] and tuple(d.ledger.q("SELECT status, reason FROM events")[0]) == (
        "dropped", "found by sizes alone")
    assert fire() == 2.0 and not timers and len(asked) == 12, "the event has ended: Sara is asked no more"
    # ... less often as the event grows old, and no more after ten minutes (a begin whose end never came)
    from diane import watch
    assert [watch.early_again(a) for a in (0, 29.9, 30, 119.9, 120, 599.9)] == [2.0, 2.0, 5.0, 5.0, 15.0, 15.0]
    assert watch.early_again(600) is None and watch.early_again(86400) is None
    for age, wait in ((60, [5.0]), (700, [])):
        t0 = time.time() - age
        d.running["gate"] = {"from": t0, "ev": begin(t0), "row": None, "to": None, "looking": {}, "known": False}
        answers[:] = [None]
        d.early("gate", t0)
        assert [w for w, _, _ in timers] == wait and not answers and not d.pending["gate"]
        timers.clear()
    d.running.pop("gate")

    # 2. the second try finds a key picture that showed it: the look goes on without a region
    t0 = time.time() - 4
    answers[:] = [None, float(int(t0) + 3)]
    d.take("gate", begin(t0))
    assert [fire(), fire()] == [3, 2.0] and not timers
    early = d.pending["gate"].pop()
    assert early["early"] and d.ready.get_nowait() == "gate" and early["found_by"] == "both" and not early["region"]
    assert early["region_at"] == int(t0) + 3.5, "the still is taken at that key picture's second"
    g = merge("gate", [early])
    text = describe("gate", {}, g, d.policy.camera("gate"), None, None)[0]["text"]
    assert g["region"] is None and g["region_at"] == early["region_at"] and g["going_on"]
    assert "found by both" in text and "region not known yet." in text and "sizes alone" not in text
    sizes = merge("gate", [{**early, "found_by": "sizes", "region_at": None}])
    assert "region none (sizes alone)." in describe("gate", {}, sizes, d.policy.camera("gate"), None, None)[0]["text"]
    # ... it ended within 2 s: the row takes the end record's facts, and the region Sara tells then
    d.take("gate", end(t0, early["t_to"] + 1))
    r = dict(d.ledger.q("SELECT * FROM events WHERE id=?", (early["id"],))[0])
    assert r["region"] == "0.5,0.2,0.2,0.3" and r["region_at"] == round(t0 + 5, 3) and r["key_pictures"] == 3
    assert not d.pending["gate"] and not timers

    # 3. it ended before the next try: that try does nothing, the end record is judged as ever
    t0 = time.time() - 1
    answers[:] = [None]
    d.take("gate", begin(t0))
    fire()
    d.take("gate", end(t0, time.time()))
    assert len(d.pending["gate"]) == 1 and d.pending["gate"].pop()["early"] is False
    assert sorted(fire() for _ in range(2)) == sorted([2.0, d.s.settle_seconds]) and not answers and not timers

    # 3b. the look without a region found nothing real and the event goes on: its stretch so far is looked at once
    #     more (a car's lights at a gate by night: a light at 5 s, a car at 12 s), whatever episode is open
    from types import SimpleNamespace
    t0 = time.time() - 4
    answers[:] = [float(int(t0) + 2), float(int(t0) + 3), float(int(t0) + 3)]
    d.take("gate", begin(t0))
    fire()
    first = d.pending["gate"].pop()
    d.ready.get_nowait()
    g = merge("gate", [first])
    d.second("gate", g, True)
    d.second("gate", {**g, "region": "0.1,0.1,0.2,0.2"}, False)
    d.second("gate", {**g, "found_by": {"sizes"}}, False)
    assert not d.pending["gate"], "a real first look, one with a region, one of sizes alone: no second look"
    d.second("gate", g, False)
    again = d.pending["gate"].pop()
    assert again["early"] and again["look_now"] and again["id"] != first["id"] and not first["look_now"]
    assert again["t_from"] == first["t_from"] and again["t_to"] >= first["t_to"] and d.ready.get_nowait() == "gate"
    assert merge("gate", [again])["going_on"] and not timers
    d.second("gate", g, False)
    assert not d.pending["gate"], "one second look for an event"
    # ... an open episode of false causes would count it unseen; the second look is judged all the same
    vis = {"full": None, "site_in": [], "site_out": [], "general": None, "open": None, "own": None,
           "tracks_all": [], "notes": [], "text": "", "clip": None, "best": None, "clip_from": None}
    d.see = lambda cam, g, pc, folder, stem: dict(vis, notes=[])
    d.pictures = lambda *a, **k: (None, None, ["no picture in this test"])
    vid = d.ledger.insert("verdicts", event_id=first["id"], camera="gate", model="m", real=0, created=time.time())
    d.episodes.add_look("gate", g, SimpleNamespace(real=False, severity=0, count=0, label="a light"), vis, vid,
                        d.policy.camera("gate"))
    def status(row):
        return d.ledger.q("SELECT status FROM events WHERE id=?", (row["id"],))[0][0]
    d.look("gate", [again])
    assert status(again) == "expired", "it went on to the pictures"
    d.look("gate", [dict(first)])
    assert status(first) == "episode", "as any other is counted"
    # ... and a look without a region that such an episode counted unseen gets its second look too
    d.take("gate", end(t0, time.time() + 30))
    d.pending["gate"].clear()
    timers.clear()
    t0 = time.time() - 4
    answers[:] = [float(int(t0) + 2), float(int(t0) + 3)]
    d.take("gate", begin(t0))
    fire()
    first = d.pending["gate"].pop()
    d.look("gate", [first])
    assert status(first) == "episode"
    assert d.pending["gate"].pop()["look_now"], "the stretch so far is looked at once the first was counted unseen"
    d.take("gate", end(t0, time.time() + 30))
    d.pending["gate"].clear()
    timers.clear()
    while not d.ready.empty():
        d.ready.get_nowait()

    # 4. a camera with an ignored region gets no look without a region: it could fall on what is left out there
    #    (Sara is asked where the event is so far instead: the test after this one)
    d.policy.data["cameras"]["door"] = {**d.policy.camera("door"), "sizes_only": "drop", "ignore": ["0,0,0.5,0.5"]}
    monkeypatch.setattr(sara, "so_far", lambda cam, t: None)
    n = len(asked)
    d.take("door", begin(time.time() - 1))
    assert fire() == 3 and len(asked) == n and not d.pending["door"]
    assert [w for w, _, _ in timers] == [2.0]
    timers.clear()
    # ... and where sizes alone are looked at, the early look is what it was: Sara's seconds are not asked
    d.take("yard", begin(time.time() - 1))
    assert fire() == 3 and len(asked) == n and d.pending["yard"][0]["found_by"] == "sizes"
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_on_a_camera_with_ignored_regions_the_early_look_waits_for_the_region_sara_knows_so_far(monkeypatch):
    """A reception with an ignored region (a screen, a shelf's lights): 74 of the 133 events of two days that the
    pictures confirmed began by sizes, and none of them had an early look, since a look without a region could fall
    on what the owner left out. Sara says in the begin record of an event that goes on what is known of it so far
    (`so_far`, since 2026-12-20): with its region the look goes on like that of an event the pictures began."""
    import threading
    import time
    from diane import sara
    from diane.observer import merge
    timers, asked, answers = [], [], []
    monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): timers.append((wait, fn, args)) or
                        type("T", (), {"start": lambda self: None, "daemon": True})())

    def so_far(cam, t_from):
        asked.append((cam, t_from))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(sara, "so_far", so_far)
    monkeypatch.setattr(sara, "shown", lambda *a: pytest.fail("Sara's seconds say not where"))
    d = early_diane()
    d.policy.data["cameras"]["gate"] = {**d.policy.camera("gate"), "sizes_only": "drop",
                                        "ignore": ["0,0,0.3,0.3"]}

    def moment(t):
        return {"t": round(t, 3), "time": "x"}

    def begin(t):
        return {"kind": "motion", "state": "begin", "t": t, "from": moment(t), "found_by": "sizes", "region": None,
                "region_at": None}

    def known(t, region, by="both"):
        return {"to": moment(t + 4), "seconds": 4.0, "found_by": by, "region": region,
                "region_at": moment(t + 3.2) if region else None, "peak_ratio": 30.0, "key_pictures": 1 if region else 0}

    def fire():
        wait, fn, args = timers.pop(0)
        fn(*args)
        return wait

    # 1. a Sara of before (no `so_far`), one that cannot be read, a region not known yet: asked on while the event
    #    goes on, no look
    t0 = time.time() - 1
    answers[:] = [None, RuntimeError("timeout"), known(t0, None, "sizes"), None, None]
    d.take("gate", begin(t0))
    assert [fire() for _ in range(5)] == [3, 2.0, 2.0, 2.0, 2.0] and len(timers) == 1 and len(asked) == 5
    assert not d.pending["gate"] and d.ledger.q("SELECT COUNT(*) FROM events")[0][0] == 0
    timers.clear()                                    # (the next begin of the camera ends that waiting)

    # 2. the region so far lies in what the owner left out: asked again; then it is elsewhere and the look goes on
    #    with that region and its key picture's moment
    t0 = time.time() - 4
    answers[:] = [known(t0, "0.05,0.05,0.2,0.2"), known(t0, "0.5,0.4,0.2,0.3")]
    d.take("gate", begin(t0))
    assert fire() == 3 and not d.pending["gate"] and d.ledger.q("SELECT COUNT(*) FROM events")[0][0] == 0
    assert fire() == 2.0 and not timers
    early = d.pending["gate"].pop()
    assert early["early"] and d.ready.get_nowait() == "gate" and not early["look_now"]
    assert (early["found_by"], early["region"], early["region_at"]) == ("both", "0.5,0.4,0.2,0.3", round(t0 + 3.2, 3))
    import json
    raw = json.loads(early["raw"])
    assert raw["early"] and raw["so_far"]["key_pictures"] == 1 and raw["so_far"]["region"] == early["region"]
    g = merge("gate", [early])
    assert g["region"] == "0.5,0.4,0.2,0.3" and g["going_on"]
    d.second("gate", g, False)
    assert not d.pending["gate"], "a look with a region has no second look of that kind"

    # 3. the region stays in the ignored one at every try: nothing is written, and Sara is asked on until the
    #    event has ended; the end record is judged as ever
    t0 = time.time() - 1
    answers[:] = [known(t0, "0.05,0.05,0.2,0.2")] * 5
    d.take("gate", begin(t0))
    assert [fire() for _ in range(5)] == [3, 2.0, 2.0, 2.0, 2.0] and len(timers) == 1 and not answers
    assert not d.pending["gate"]
    d.take("gate", {"kind": "motion", "state": "end", "t": time.time(), "from": begin(t0)["from"],
                    "to": {"t": round(time.time(), 3), "time": "x"}, "seconds": 11.0, "found_by": "sizes",
                    "region": None, "region_at": None, "peak_ratio": 30.0, "key_pictures": 0})
    n = len(asked)
    assert fire() == 2.0 and len(asked) == n and not [w for w, fn, _ in timers if fn == d.early]


def test_an_event_that_goes_on_is_looked_at_again_until_a_look_finds_the_thing(tmp_path, monkeypatch):
    """Nothing looked between the early look and the event's end: of the first site's seven people of a morning
    three switched the light on first and came into the picture 5 to 7 s after the begin; the early look at 3 s
    saw a light change and their first word came 27, 27 and 116 s after the begin. The event is looked at again
    while it goes on (5 s after the early look, then each time it is twice as old) by the local models alone: the
    observer is asked when they have something the event's looks before had not."""
    import json
    import threading
    from types import SimpleNamespace
    from diane import config, notify, sara, watch
    assert [watch.look_again_at(a) for a in (1, 3, 8, 16.4, 299)] == [6, 8, 16, 32.8, 598]
    assert watch.look_again_at(300) is None and watch.look_again_at(86400) is None, "a begin whose end never came"
    timers, order, so_far = [], [], []
    monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): timers.append((wait, fn, args)) or
                        type("T", (), {"start": lambda self: None, "daemon": True})())
    monkeypatch.setattr(sara, "so_far", lambda cam, t: so_far.append(cam) or known[0])
    d = early_diane()
    d.vision.enabled = True

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            order.append(("sent", item.text))
            return [len(order)]
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}],
                                      "first_word": [{"cameras": ["door"]}]}, tmp_path)
    finally:
        del notify.CHANNELS["chat-test"]
    d.first_last, d.first_denied, d.first_lock = {}, {}, threading.Lock()
    d.info, d.over_budget, d.operator, d.session = lambda cam: {"name": "Door"}, lambda: False, None, None
    d.observer = SimpleNamespace(name="m")
    sheet = tmp_path / "sheet.jpg"
    sheet.write_bytes(b"x")
    person = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True}
    faint = dict(person, conf=0.5)                           # followed, not surely
    seen, looks = [[]], []                                   # the tracks of the next look; the local models' looks
    d.see = lambda cam, g, pc, folder, stem: looks.append(stem) or {
        "full": sheet, "site_in": [], "site_out": [], "general": {"tracks": seen[0]}, "open": None, "own": None,
        "tracks_all": seen[0], "notes": [], "text": "", "clip": None, "best": None, "clip_from": None}

    def pictures(*a, **k):
        if seen[0] and seen[0][0]["conf"] >= 0.7:
            for _ in range(200):                             # (the first word goes from a thread of its own)
                if any(o[0] == "sent" for o in order):
                    break
                time.sleep(0.01)
        return sheet, None, []
    d.pictures = pictures
    monkeypatch.setattr(watch, "describe", lambda *a, **k: [{"type": "text", "text": "the event"}])
    real = [False]

    def judge(model, content):
        order.append(("asked", real[0]))
        return (SimpleNamespace(real=real[0], what="person" if real[0] else "light_change",
                                label="a guest comes in" if real[0] else "the light went on", count=int(real[0]),
                                severity=int(real[0]), confidence=0.9, reason="", escalate=False),
                SimpleNamespace(usage=SimpleNamespace(input_tokens=1, output_tokens=1), ms=10, cost=0.0, model="m"))
    monkeypatch.setattr(watch, "judge", judge)
    monkeypatch.setattr(watch.sara, "note", lambda *a, **k: None)                    # (no Sara in a test)

    def moment(t):
        return {"t": round(t, 3), "time": "x"}

    def begin(t):
        return {"kind": "motion", "state": "begin", "t": t, "from": moment(t), "found_by": "pictures",
                "region": "0.1,0.1,0.5,0.5", "region_at": moment(t)}

    def end(t0, t1):
        return {"kind": "motion", "state": "end", "t": t1, "from": moment(t0), "to": moment(t1),
                "seconds": round(t1 - t0, 1), "found_by": "both", "region": "0.5,0.2,0.2,0.3",
                "region_at": moment(t0 + 5), "peak_ratio": 3.1, "key_pictures": 4}

    def fire():
        wait, fn, args = timers.pop(0)
        fn(*args)
        return wait

    def taken():
        row = d.pending["door"].pop()
        assert not d.pending["door"] and d.ready.get_nowait() == "door"
        return row

    def status(row):
        return tuple(d.ledger.q("SELECT status, reason FROM events WHERE id=?", (row["id"],))[0])

    # 1. the early look, and the look again it arms: 5 s after it for an event of 1 s
    t0 = time.time() - 1
    known = [{"found_by": "both", "region": "0.5,0.2,0.2,0.3", "region_at": moment(t0 + 6), "seconds": 7.0}]
    d.take("door", begin(t0))
    assert fire() == 3 and not so_far, "the early look is of the begin record's region"
    early = taken()
    (wait, fn, args), = timers
    assert 4.9 < wait <= 5.0 and args == ("door", round(t0, 3), False, False, 1)
    d.look("door", [early])
    assert order == [("asked", False)] and status(early)[0] == "triaged", "a light went on: nothing real"
    # ... the look again: the stretch from the begin to now, with the region Sara has by now; nothing the local
    #     models had not: the observer is not asked
    fire()
    again = taken()
    assert so_far == ["door"] and again["early"] and again["look_again"] == 1 and not again["look_now"]
    assert again["t_from"] == early["t_from"] and again["region"] == "0.5,0.2,0.2,0.3"
    assert again["region_at"] == round(t0 + 6, 3) and json.loads(again["raw"])["look_again"] == 1
    assert d.running["door"]["row"] == early["id"], "the event's end goes by the early look"
    (wait, fn, args), = timers
    assert args[-1] == 2, "the next one is armed"
    d.look("door", [again])
    assert status(again) == ("same", "look again: nothing new since the look before") and len(order) == 1
    assert d.ledger.q("SELECT note FROM detections WHERE event_id=?", (again["id"],))[0][0] == \
        "look again: nothing new since the look before"
    # ... a person the trackers follow, not surely: new, the observer is asked (not real, it says); the same once
    #     more is nothing new; followed surely: new again, the first word goes and the observer says the rest
    seen[0] = [faint]
    fire()
    second = taken()
    d.look("door", [second])
    assert second["look_again"] == 2 and status(second)[0] == "triaged" and order == [("asked", False)] * 2
    fire()
    third = taken()
    d.look("door", [third])
    assert status(third)[0] == "same" and len(order) == 2
    seen[0], real[0] = [person], True
    fire()
    fourth = taken()
    d.look("door", [fourth])
    assert order[2:] == [("sent", "Door: a person, just now. More in a moment."), ("asked", True),
                         ("sent", "a guest comes in")]
    assert status(fourth)[0] == "triaged" and d.running["door"]["known"]
    # ... found: the look again that was armed does nothing and arms none
    assert len(timers) == 1 and fire() and not timers and not d.pending["door"] and len(so_far) == 4
    # ... the event's end is judged as ever: a row of its own that names the early look
    d.take("door", end(t0, time.time() + 30))
    whole = d.pending["door"].pop()
    assert whole["after_early"] == early["id"] and not whole.get("look_again") and d.again([whole])
    timers.clear()

    # ... a strong light that went through the dark picture is news as well, where no model has a name for it
    t1 = time.time() - 1
    d.take("door", begin(t1))
    timers.clear()
    dark = {"tracks_all": [], "general": {"tracks": []}, "open": None, "own": None, "site_in": [], "site_out": []}
    lamp = {"moved": 0.7, "part": 0.1, "path": [[1.0, 0.9, 0.2], [9.0, 0.1, 0.8]]}
    g = {"going_on": True, "t_from": round(t1, 3), "ids": []}
    assert d.news("door", g, dict(dark, light=dict(lamp, moved=0.02))) == set(), "it stands at the gate"
    assert d.news("door", g, dict(dark, light=lamp)) == {"a travelling light"}
    assert d.news("door", g, dict(dark, light=lamp)) == set()
    d.running.clear()

    # 2. an early look that an open real episode counts unseen: the thing is known, no look again
    t0 = time.time() - 1
    d.take("door", begin(t0))
    fire()
    early = taken()
    d.look("door", [early])
    assert status(early) == ("episode", f"episode {d.episodes.open[('door', 'real')]['id']}")
    assert d.running["door"]["known"] and len(timers) == 1 and fire() and not timers and not d.pending["door"]
    d.take("door", end(t0, time.time() + 30))
    d.pending["door"].clear()
    timers.clear()

    # 3. the event ended while its look again waited: the end record is judged, the look again is dropped before the
    #    local models are asked
    d.episodes.open.clear()
    seen[0], real[0] = [], False
    t0 = time.time() - 1
    d.take("door", begin(t0))
    fire()
    early = taken()
    d.look("door", [early])
    fire()
    again = taken()
    d.take("door", end(t0, time.time() + 30))
    seen[0] = [person]
    n, m = len(order), len(looks)
    d.look("door", [again])
    assert status(again) == ("same", "look again: the event ended meanwhile") and (len(order), len(looks)) == (n, m)
    assert fire() and len(d.pending["door"]) == 1 and [w for w, _, _ in timers] == [d.s.settle_seconds], \
        "the next look again finds the event ended and arms none; the end record waits for its neighbours"
    fire()
    assert len(d.pending["door"]) == 1 and d.pending["door"].pop()["after_early"] == early["id"]

    while not d.ready.empty():
        d.ready.get_nowait()

    # ... it ended while the local models were at the look again: what they found is told at once, and the end record
    #     is judged after it; once the whole event's look has begun, the look again is late and adds nothing
    see = d.see
    for whole_first in (False, True):
        d.episodes.open.clear()
        d.first_last.clear()
        timers.clear()
        seen[0], real[0] = [], False
        t0 = time.time() - 1
        d.take("door", begin(t0))
        fire()
        early = taken()
        d.look("door", [early])
        fire()
        again = taken()
        seen[0], real[0] = [person], True

        def ends_meanwhile(cam, *a):
            d.see = see
            d.take("door", end(t0, time.time() + 30))
            whole = d.pending["door"].pop()
            assert whole["after_early"] == early["id"] and d.again([whole])
            if whole_first:
                d.look("door", [whole])
            return see(cam, *a)
        d.see = ends_meanwhile
        order.clear()
        d.look("door", [again])
        assert status(again) == (("same", "look again: the event ended meanwhile") if whole_first else ("triaged", ""))
        assert [o[0] for o in order] == ["sent", "asked", "sent"], "told once either way"
        timers.clear()
        while not d.ready.empty():
            d.ready.get_nowait()
    d.episodes.open.clear()
    real[0] = False

    # 4. Sara does not say where the event is by now (a Sara of before 2026-12-20): no look this time, the next
    #    one is armed; and with the local models off nothing is looked at again
    t0 = time.time() - 1
    known[0] = None
    d.take("door", begin(t0))
    fire()
    seen[0] = []
    d.look("door", [taken()])
    fire()
    assert not d.pending["door"] and [a[-1] for _, _, a in timers] == [2]
    d.take("door", end(t0, time.time() + 30))
    d.pending["door"].clear()
    timers.clear()
    # 5. no second look beside one under way, unless its local models are done and had nothing. (Until the noon of
    #    2026-12-21 the look at 8 s went to every event that lasted: the early look's answer comes at 11 s.)
    d.episodes.open.clear()
    d.first_last.clear()
    known[0] = {"found_by": "both", "region": "0.5,0.2,0.2,0.3", "region_at": moment(time.time()), "seconds": 7.0}

    def started():
        t = time.time() - 1
        d.take("door", begin(t))
        fire()
        return t, taken()

    def over(t):
        d.take("door", end(t, time.time() + 30))
        d.pending["door"].clear()
        timers.clear()
        d.episodes.open.clear()
    # ... the early look still waits for a worker (the computer is busy): the look again waits for its end
    t0, early = started()
    fire()
    assert not d.pending["door"] and not timers and d.running["door"]["due"] == 1
    d.look("door", [early])
    again = taken()
    assert again["look_again"] == 1 and d.running["door"]["due"] is None, "not real: it goes at once now"
    over(t0)
    # ... the observer is asked and the local models had something: the look again waits, and is not needed (real)
    seen[0], real[0] = [faint], True
    t0, early = started()
    ask = watch.judge

    def meanwhile(model, content):
        fire()                                               # the look again's time comes while the observer looks
        assert not d.pending["door"] and d.running["door"]["due"] == 1
        return ask(model, content)
    monkeypatch.setattr(watch, "judge", meanwhile)
    d.look("door", [early])
    assert not d.pending["door"] and not timers and d.running["door"]["known"]
    over(t0)
    # ... they had nothing (a light went on): it goes beside the observer's look
    seen[0], real[0] = [], False
    t0, early = started()

    def beside(model, content):
        fire()
        assert d.pending["door"][-1]["look_again"] == 1
        return ask(model, content)
    monkeypatch.setattr(watch, "judge", beside)
    d.look("door", [early])
    taken()
    over(t0)
    monkeypatch.setattr(watch, "judge", ask)
    # ... cameras wait for a worker: none this time, the next is armed
    t0, early = started()
    d.look("door", [early])
    d.ready.put("yard")
    fire()
    assert not d.pending["door"] and [a[-1] for _, _, a in timers] == [2] and d.ready.get_nowait() == "yard"
    over(t0)
    d.vision.enabled = False
    d.take("door", begin(time.time() - 1))
    assert fire() == 3 and taken()["early"] and not timers
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_a_camera_that_goes_first_is_looked_at_again_while_others_wait(monkeypatch):
    """While looks waited no event was looked at again, at a reception the operator listens to neither, though its
    requests stand before the others' in line: 18 events in a minute, and the first word of a man who came in 5 s
    after an event's begin went 45 s after it."""
    import threading
    from diane import attention, sara
    timers = []
    monkeypatch.setattr(threading, "Timer", lambda wait, fn, args=(): timers.append(args) or
                        type("T", (), {"start": lambda self: None, "daemon": True})())
    d = early_diane()
    d.vision = type("V", (), {"enabled": True, "waiting": lambda self: 4, "in_line": lambda self: 0.0})()
    attention.add(d.ledger, "hear", ["door"], ["person"], ["start"])
    monkeypatch.setattr(sara, "so_far", lambda cam, t: {"found_by": "both", "region": "0.5,0.2,0.2,0.3",
                                                       "region_at": {"t": t + 5, "time": "x"}, "seconds": 7.0})
    d.ready.put("pond")                                      # (all the workers are at work)
    t = round(time.time() - 9, 3)
    ev = {"kind": "motion", "state": "begin", "t": t, "from": {"t": t, "time": "x"}, "found_by": "pictures",
          "region": "0.1,0.1,0.5,0.5", "region_at": {"t": t, "time": "x"}}
    for cam, rows in (("door", 1), ("hens", 0)):
        d.running[cam] = {"from": t, "ev": ev, "row": 1, "to": t + 3, "seen": set(), "known": False, "looking": {},
                          "due": None}
        d.early(cam, t, False, False, 1)
        assert len(d.pending[cam]) == rows, cam
        assert timers.pop() == (cam, t, False, False, 2) and not timers, "the next one is armed either way"


def test_sara_says_what_it_knows_so_far_of_an_event_that_goes_on(monkeypatch):
    from diane import sara
    seen = []
    so_far = {"to": {"t": 106.0}, "seconds": 6.0, "found_by": "both", "region": "0.5,0.2,0.2,0.3",
              "region_at": {"t": 105.0}, "peak_ratio": 40.0, "key_pictures": 1}
    events = [{"kind": "motion", "state": "end", "from": {"t": 80.0}, "to": {"t": 90.0}},
              {"kind": "motion", "state": "begin", "from": {"t": 100.2}, "found_by": "sizes", "region": None,
               "so_far": so_far}]

    def run(args, timeout=60):
        seen.append(args)
        return [{"ok": True, "events": events}]
    monkeypatch.setattr(sara, "run", run)
    assert sara.so_far("gate", 100.2) == so_far
    assert seen == [["events", "gate", "--from", "99.200", "--kind", "motion"]]
    assert sara.so_far("gate", 80.0) is None, "that event has ended"
    assert sara.so_far("gate", 101.0) is None, "another event"
    events[1] = {k: v for k, v in events[1].items() if k != "so_far"}
    assert sara.so_far("gate", 100.2) is None, "a camera of a Sara of before"
    monkeypatch.setattr(sara, "run", lambda args, timeout=60: [])
    assert sara.so_far("gate", 100.2) is None


def test_the_local_models_word_goes_first_and_the_observers_follows(tmp_path):
    """A verdict came 10 s after an event's start on the first site (3.3 s the wait of the early look, 2.4 s the clip
    and the local models, 4.2 s the observer's answer), and people were told after a second look, later still. A
    tracker that followed a living person was right in 65 of 66 looks: where a rule of the owner's asks for it, that
    word goes out at once and the observer's follows."""
    import threading
    from types import SimpleNamespace
    from diane import notify
    from diane.detector import sure_of
    d = early_diane()
    sent = []

    class Chat(notify.Channel):
        chat = property(lambda self: "c-" + self.name)

        def deliver(self, item):
            sent.append((self.name, item.text, item.picture, item.reply_to, item.ref))
            return [100 + len(sent)]
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner", "replies": True},
                                                   {"type": "chat-test", "name": "staff", "language": "fr"}],
                                      "first_word": [{"cameras": ["door"], "what": ["person"]}]}, tmp_path, "ko")
    finally:
        del notify.CHANNELS["chat-test"]
    d.s.language, d.first_last, d.first_denied, d.first_lock = "ko", {}, {}, threading.Lock()
    d.info = lambda cam: {"name": "Reception"} if cam == "door" else {}
    d.over_budget = lambda: False
    d.say_in = lambda lines, lang: [f"({lang}) {x}" for x in lines]
    full = tmp_path / "full.jpg"
    full.write_bytes(b"x")

    def track(**k):
        return {"name": "person", "frames": 30, "conf": 0.86, "first": [0.1, 0.2, 0.1, 0.4],
                "last": [0.5, 0.2, 0.1, 0.4], "moved": 0.4, "alive": True, **k}
    assert sure_of([track()]) == ["person"] and sure_of([track(name="car"), track()]) == ["person", "vehicle"]
    assert sure_of([track(conf=0.69)]) == sure_of([track(frames=4)]) == sure_of([track(alive=False)]) == []
    assert sure_of([track(name="couch")]) == sure_of([track(first=[0, 0, 1, 1])]) == []
    g = {"t_from": time.time() - 5, "t_to": time.time()}

    def vis(*tracks):
        return {"tracks_all": list(tracks), "best": None, "full": full}

    def verdict(real, label, what="person"):
        return SimpleNamespace(real=real, label=label, what=what, severity=1 if real else 0)

    # 1. nothing sure, a camera no rule names, a real episode that had a person already, a dry run: no first word
    assert d.first_word("door", g, vis(track(conf=0.5)), 1, None) is None
    assert d.first_word("yard", g, vis(track()), 1, None) is None
    d.ledger.insert("verdicts", event_id=1, camera="door", model="m", real=1, what="person", episode_id=3,
                    created=time.time())
    d.ledger.insert("verdicts", event_id=2, camera="door", model="m", real=1, what="cat_or_dog", episode_id=4,
                    created=time.time())
    assert d.first_word("door", g, vis(track()), 1, {"id": 3, "family": "real"}) is None
    d.dry = True
    assert d.first_word("door", g, vis(track()), 1, None) is None and not sent
    d.dry = False
    d.first_follow(None, "door", g, verdict(False, "x", "shadow"), 5, {"id": 3})
    assert not sent

    # 2. a living person at the door, a false episode open: the line goes out with the picture, each channel in its
    #    language; then the observer's label follows, as an answer where the channel answers
    first = d.first_word("door", g, vis(track()), 31, {"id": 2, "family": "false"})
    first["thread"].join(5)
    assert first["kind"] == "person" and first["out"] == {"owner": "sent", "staff": "sent"}
    assert sent == [("owner", "Reception: 방금 사람이 보였어요. 곧 이어서 알려 드릴게요.", str(full), None,
                     {"first": 31, "camera": "door"}),
                    ("staff", "Reception : une personne, à l'instant. La suite arrive.", str(full), None,
                     {"first": 31, "camera": "door"})]
    del sent[:]
    d.first_follow(first, "door", g, verdict(True, "손님 두 명이 들어옴"), 40, {"id": 9})
    ref = {"episode": 9, "look": 40, "camera": "door", "first": 31}
    assert sent == [("owner", "손님 두 명이 들어옴", None, 101, ref), ("staff", "(fr) 손님 두 명이 들어옴", None, None, ref)]
    assert d.notifier.about("c-owner", 101) == ref, "an answer to the first word in the chat finds the episode"
    assert "door" not in d.first_denied

    # 3. the observer takes it back: said so, and no first word from that camera for ten minutes
    del sent[:]
    assert d.first_word("door", g, vis(track()), 32, None) is None, "two looks at once: one first word"
    d.first_last["door"] -= 61
    first = d.first_word("door", g, vis(track()), 32, None)
    d.first_follow(first, "door", g, verdict(False, "커튼의 그림자", "shadow"), 41, {"id": 10})
    assert [x[1] for x in sent] == ["Reception: 방금 사람이 보였어요. 곧 이어서 알려 드릴게요.",
                                    "Reception : une personne, à l'instant. La suite arrive.",
                                    "다시 보니 아니에요. 커튼의 그림자", "En regardant mieux : non. (fr) 커튼의 그림자"]
    d.first_last["door"] -= 61
    assert d.first_word("door", g, vis(track()), 33, None) is None
    d.first_denied["door"] -= 601
    del sent[:]

    # 4. the observer could not look: a plain line; the first message stays about its event; ten minutes as well
    first = d.first_word("door", g, vis(track()), 34, None)
    d.first_follow(first, "door", g)
    assert [x[1] for x in sent][2:] == ["이번에는 자세히 보지 못했어요.", "Je n'ai pas pu regarder de plus près cette fois."]
    assert sent[2][4] == {"first": 34, "camera": "door"}
    d.first_last["door"] -= 61
    assert d.first_word("door", g, vis(track()), 35, None) is None

    # 5. the observer saw another real thing than the local models said: its label follows, and ten minutes
    d.first_last["door"], d.first_denied["door"] = 0, 0
    del sent[:]
    first = d.first_word("door", g, vis(track()), 36, {"id": 4, "family": "real"})   # a cat's episode: a person is new
    d.first_follow(first, "door", g, verdict(True, "큰 개 한 마리", "cat_or_dog"), 43, {"id": 4})
    assert sent[2][1] == "큰 개 한 마리" and d.first_denied["door"] > time.time() - 5

    # 6. what follows never fails the look: a channel that breaks is an answer, an error inside is logged
    d.first_last["door"], d.first_denied["door"] = 0, 0
    d.info = lambda cam: {"name": "rtsp://somewhere"}             # an address is never a name
    first = d.first_word("door", g, vis(track()), 37, None)
    first["thread"].join(5)
    assert sent[-2][1].startswith("door: ")
    d.notifier.adopt = lambda *a: 1 / 0
    d.first_follow(first, "door", g, verdict(True, "x"), 42, {"id": 11})


def test_a_first_word_reaches_the_operators_agent_and_the_observer_says_it_when_the_models_were_not_sure(tmp_path):
    """The owner (2026-12-20): what matters is not a message to him but how fast Diane's operator knows what goes
    on ("when the guests come down in the morning, tell me"). A first-word rule may name `operator` among its
    channels: the agent gets an item that asks nothing, at once, and the observer's verdict after it. And where the
    local models were not sure (10 of 60 person events on the first site's early clips), the observer's first real
    verdict of that kind in the episode is the first word, for people and for the agent."""
    import re
    import threading
    from types import SimpleNamespace
    from diane import notify
    d = early_diane()
    sent, items = [], []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            sent.append((item.text, item.picture, item.ref))
            return [100 + len(sent)]

    class Agent:
        def submit(self, line, item=None, limit=1500):
            item["id"] = f"w{len(items) + 1}"
            items.append((line, item))
            return True
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}], "first_word": [
            {"cameras": ["door"], "what": ["person"], "channels": ["owner"]},
            {"cameras": ["gate"], "what": ["person"], "channels": ["owner"], "hours": "08:00-23:00"},
            {"cameras": ["door", "stairs", "gate"], "channels": ["operator"]}]}, tmp_path, "en")
    finally:
        del notify.CHANNELS["chat-test"]
    day = time.mktime(time.strptime("2026-12-21 12:00", "%Y-%m-%d %H:%M"))
    night = time.mktime(time.strptime("2026-12-21 03:00", "%Y-%m-%d %H:%M"))
    assert d.notifier.first_word("gate", ["person"], day) == ("person", ["owner", "operator"])
    assert d.notifier.first_word("gate", ["person"], night) == ("person", ["operator"]), "his phone keeps its hours"
    assert d.notifier.first_word("door", ["vehicle"], day) == ("vehicle", ["operator"])
    assert d.first_targets(["owner", "operator"]) == (["owner"], True)
    assert d.first_targets(["owner"]) == (["owner"], False)
    d.s.language, d.first_last, d.first_denied, d.first_lock = "en", {}, {}, threading.Lock()
    d.info = lambda cam: {"name": "Stairs", "description": "the stairs"}
    d.over_budget, d.session = lambda: False, Agent()
    d.say_in = lambda lines, lang: lines
    full = tmp_path / "full.jpg"
    full.write_bytes(b"x")
    person = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True}
    g = {"t_from": time.time() - 6, "t_to": time.time()}

    def verdict(real, label, what="person"):
        return SimpleNamespace(real=real, label=label, what=what, severity=1 if real else 0,
                               reason="seen on the stairs")

    def look(cam, what, ep):                  # a look's verdict in the ledger, as Diane.look leaves it
        return d.ledger.insert("verdicts", event_id=1, camera=cam, model="m", real=1, what=what, episode_id=ep,
                               created=time.time())

    # 1. the stairs: only the agent is named. The item at once, then the observer's verdict as its update
    first = d.first_word("stairs", g, {"tracks_all": [person], "best": None, "full": full}, 51, None)
    first["thread"].join(5)
    assert not sent and len(items) == 1
    line, item = items[0]
    assert re.match(r"\[Diane\] first word: stairs: a person, just now \(\d+ s after the event's start\), by the local",
                    line)
    assert (item["kind"], item["camera"], item["place"], item["what"], item["by"]) == \
        ("first_word", "stairs", "the stairs", "person", "local models")
    assert item["verdict"] is None and item["needs_answer"] is False and item["answer"] == [] and item["event"] == 51
    assert item["picture"] == str(full.resolve()) and 5 <= item["seconds_after_start"] <= 60
    assert item["why"]["rule"] == "first_word" and item["more"][0].endswith("look stairs")
    vid = look("stairs", "person", 7)
    d.first_follow(first, "stairs", g, verdict(True, "a guest comes down"), vid, {"id": 7})
    line, item = items[1]
    assert "the observer: real, person: a guest comes down" in line and f"(look {vid}, episode 7)" in line
    assert item["update_of"] == "w1" and item["by"] == "observer" and item["look_id"] == vid and item["episode_id"] == 7
    assert item["verdict"] == {"real": True, "what": "person", "label": "a guest comes down",
                               "reason": "seen on the stairs", "severity": 1}
    assert not sent and "stairs" not in d.first_denied

    # 2. the local models were not sure: the observer's verdict is the first word, once for the kind in the episode
    del items[:]
    vis = {"tracks_all": [dict(person, conf=0.5)], "best": None, "full": full}
    assert d.first_word("door", g, vis, 52, None) is None
    vid = look("door", "person", 8)
    d.first_follow(None, "door", g, verdict(True, "two guests at the desk"), vid, {"id": 8}, vis, 52)
    assert [x[0] for x in sent] == ["Stairs: two guests at the desk"] and sent[0][1] == str(full)
    assert sent[0][2] == {"episode": 8, "look": vid, "camera": "door", "first": 52}
    line, item = items[0]
    assert re.match(r"\[Diane\] first word: door: person, by the observer \(\d+ s after the event's start\): two guests",
                    line)
    assert item["by"] == "observer" and item["update_of"] is None
    assert item["verdict"]["label"] == "two guests at the desk"
    vid = look("door", "person", 8)
    d.first_follow(None, "door", g, verdict(True, "the guests leave"), vid, {"id": 8}, vis, 53)
    assert len(sent) == 1 and len(items) == 1, "the episode had a person already"
    # ... not for a kind no rule names, a verdict that is not real, or a camera without a rule
    vid = look("door", "cat_or_dog", 8)
    d.first_follow(None, "door", g, verdict(True, "a cat", "cat_or_dog"), vid, {"id": 8}, vis, 54)
    d.first_follow(None, "door", g, verdict(False, "a shadow", "shadow"), 1, {"id": 9}, vis, 55)
    vid = look("yard", "person", 10)
    d.first_follow(None, "yard", g, verdict(True, "a walker"), vid, {"id": 10}, vis, 56)
    assert len(sent) == 1 and len(items) == 1

    # (the looks were behind, 2026-12-24: a word 7.6 min after its pictures came like any other. The agent hears it as
    # late, the people not at all; minutes after the event's begin alone are not late: somebody came in meanwhile)
    del items[:], sent[:]
    d.first_last.clear()
    old = {"t_from": time.time() - 706, "t_to": time.time() - 458}
    vid = look("door", "person", 18)
    d.first_follow(None, "door", old, verdict(True, "four at the table"), vid, {"id": 18}, vis, 57)
    d.first_last.clear()
    first = d.first_word("door", {**old, "going_on": True}, {"tracks_all": [person], "best": None, "full": full}, 58, None)
    first["thread"].join(5)
    assert not sent and [i[1]["late"] for i in items] == [True, True] and all("first word, LATE: door: " in i[0] for i in items)
    assert "8 min ago, for the looks are behind: no news" in items[0][0] and "just now" not in items[1][0]
    d.first_last.clear()
    d.first_open.clear()
    vid = look("door", "person", 19)
    d.first_follow(None, "door", {"t_from": time.time() - 706, "t_to": time.time() - 9}, verdict(True, "a guest"), vid,
                   {"id": 19}, vis, 59)
    assert len(sent) == 1 and items[2][1]["late"] is False and "LATE" not in items[2][0]
    d.first_last.clear()

    # 3. the observer alone saw a person, the local models nobody at all (a table's feet in the sun, 12-23): the agent
    #    hears it with that said, the people when a later look has the local models' person too
    del items[:], sent[:]
    chair = {"name": "chair", "conf": 0.9, "box": [0.6, 0.6, 0.1, 0.3], "fixed": True}
    cat = dict(person, name="cat")
    alone = {"tracks_all": [cat], "best": None, "full": full, "general": {"tracks": []}, "site_in": [chair],
             "site_out": [dict(chair, name="person")]}
    vid = look("door", "person", 20)
    d.first_follow(None, "door", g, verdict(True, "legs between the tables"), vid, {"id": 20}, alone, 60)
    assert not sent and len(items) == 1 and "The local models saw no person at all" in items[0][0]
    assert items[0][1]["weak"] is True and items[0][1]["by"] == "observer"
    vid = look("door", "person", 20)
    d.first_follow(None, "door", g, verdict(True, "legs again"), vid, {"id": 20}, alone, 61)
    assert not sent and len(items) == 1
    seen = {**alone, "site_out": [dict(chair, name="person", conf=0.3, fixed=False)]}
    vid = look("door", "person", 20)
    d.first_follow(None, "door", g, verdict(True, "a guest sits down"), vid, {"id": 20}, seen, 62)
    assert [x[0] for x in sent] == ["Stairs: a guest sits down"] and len(items) == 1
    vid = look("door", "person", 20)
    d.first_follow(None, "door", g, verdict(True, "the guest eats"), vid, {"id": 20}, seen, 63)
    assert len(sent) == 1 and len(items) == 1
    from diane.detector import nobody_there
    assert not nobody_there({**alone, "tracks_all": [dict(person, alive=False, moved=0.0)]}), "somebody sits still"
    # ... where they did not look (no vision server, no clip), nothing speaks against the observer
    vid = look("door", "person", 21)
    d.first_follow(None, "door", g, verdict(True, "a guest"), vid, {"id": 21}, {**alone, "general": None}, 64)
    assert len(sent) == 2 and items[-1][1]["weak"] is False and "saw no person" not in items[-1][0]
    del items[1:], sent[1:]

    # ... one car, two events 3 s apart, looked at side by side: the other event's verdict is the observer's word on the
    #    first word that went, and its own look says nothing more, not even against it (12-23)
    del items[:], sent[:]
    d.first_last.clear()
    car = dict(person, name="car")
    first = d.first_word("stairs", g, {"tracks_all": [car], "best": None, "full": full}, 70, None)
    first["thread"].join(5)
    vid = look("stairs", "vehicle", 30)
    d.first_follow(None, "stairs", g, verdict(True, "a car leaves", "vehicle"), vid, {"id": 30}, vis, 71)
    assert [i["update_of"] for _, i in items] == [None, items[0][1]["id"]] and items[1][1]["look_id"] == vid
    vid = look("stairs", "vehicle", 30)
    d.first_follow(first, "stairs", g, verdict(False, "headlights", "light"), vid, {"id": 30})
    assert len(items) == 2 and "stairs" not in d.first_denied
    d.first_last.clear()                    # a verdict on something else, or one long after, is no word on it
    first = d.first_word("stairs", g, {"tracks_all": [car], "best": None, "full": full}, 72, None)
    first["thread"].join(5)
    vid = look("stairs", "person", 31)
    d.first_follow(None, "stairs", g, verdict(True, "a guest"), vid, {"id": 31}, vis, 73)
    assert items[-1][1]["update_of"] is None and items[-1][1]["what"] == "person" and len(items) == 4
    d.first_follow(first, "stairs", g, verdict(False, "headlights", "light"), 1, {"id": 32})
    assert len(items) == 5 and "not real" in items[-1][0] and "stairs" in d.first_denied
    d.first_denied.clear()
    del items[1:]

    # 4. no agent runs: the people's channel has its word all the same
    d.session = None
    d.first_last.clear()
    first = d.first_word("door", g, {"tracks_all": [person], "best": None, "full": full}, 57, None)
    first["thread"].join(5)
    assert first["agent"] is None and first["out"] == {"owner": "sent"} and len(items) == 1


def test_a_first_word_is_taken_back_when_the_whole_event_says_otherwise(tmp_path):
    """The first site's gate, 2026-12-23: a car passed on the road outside, the early look called it "came in", and
    that went to the operator as the first word. The look at the whole event said ten seconds later that it was no
    vehicle; nobody was told, and the operator lit the way for it. The rule of that camera even asked for just this
    (`diane hear --follow changes`: the observer's verdict only when it was not so)."""
    import threading
    from types import SimpleNamespace
    from diane import attention, notify
    d = early_diane()
    sent, items = [], []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            sent.append((item.text, item.ref))
            return [100 + len(sent)]

    class Agent:
        def submit(self, line, item=None, limit=1500):
            item["id"] = f"w{len(items) + 1}"
            items.append((line, item))
            return True
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}], "first_word": [
            {"cameras": ["gate"], "channels": ["owner", "operator"]}]}, tmp_path, "en")
    finally:
        del notify.CHANNELS["chat-test"]
    d.s.language, d.first_last = "en", {}
    d.info = lambda cam: {"name": "Gate"}
    d.over_budget, d.session, d.say_in = lambda: False, Agent(), lambda lines, lang: lines
    nothing = {"tracks_all": [], "best": None, "full": None}
    t = time.time() - 20

    def look(real, what, label, ep, going_on=False, t0=t, t1=None, first=None):
        """A look's verdict in the ledger and what follows it, as Diane.look_at does."""
        vid = d.ledger.insert("verdicts", event_id=1, camera="gate", model="m", real=int(real), what=what,
                              episode_id=ep, created=time.time())
        g = {"t_from": t0, "t_to": t1 or t0 + (6 if going_on else 9), "going_on": going_on}
        d.first_follow(first, "gate", g, SimpleNamespace(real=real, label=label, what=what, reason="",
                                                         severity=int(real)), vid, {"id": ep}, nothing, 61)
        return vid

    def fresh():
        del sent[:], items[:]
        d.first_last.clear()

    # 1. the observer's own first word, then its look at the whole event: once, to everybody who got the first word
    look(True, "vehicle", "a car comes in", 1, going_on=True)
    assert len(sent) == len(items) == 1
    vid = look(False, "light_change", "lights on the road", 2)
    line, item = items[1]
    assert "taken back. The observer's look at the whole event: not real, light_change: lights on the road" in line
    assert item["update_of"] == "w1" and item["verdict"]["real"] is False and item["look_id"] == vid
    assert [x[0] for x in sent] == ["Gate: a car comes in", "Looked closer: not that. lights on the road"]
    assert "gate" not in d.first_denied, "the local models said nothing wrong: the next car has its first word"
    look(False, "light_change", "lights on the road", 2)
    assert len(sent) == len(items) == 2

    # 2. the local models' first word, which the early look bore out
    fresh()
    track = {"name": "car", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
             "moved": 0.4, "alive": True}
    first = d.first_word("gate", {"t_from": t, "t_to": t + 6, "going_on": True},
                         {"tracks_all": [track], "best": None, "full": None}, 62, None)
    look(True, "vehicle", "a car comes in", 3, going_on=True, first=first)
    look(True, "cat_or_dog", "a big dog", 3)
    assert [i["update_of"] for _, i in items] == [None, "w1", "w1"]
    assert items[2][1]["verdict"]["what"] == "cat_or_dog" and sent[-1][0] == "a big dog"

    # 3. nothing is taken back by a look that agrees, by one that sees who got out of the car, by one that files a
    #    tractor under "other", by another look while the event goes on, or by the look at a later event
    for n, (real, what, k) in enumerate(((True, "vehicle", {}), (True, "person", {}), (True, "other", {}),
                                         (False, "light_change", {"going_on": True}),
                                         (False, "light_change", {"t0": t + 12})), 10):
        fresh()
        d.first_stands.clear()
        look(True, "vehicle", "a car comes in", n, going_on=True)
        look(real, what, "x", n, **k)
        assert not any("taken back" in line for line, _ in items), (real, what, k)

    # a thing that is no person takes a person back, of whatever kind it is
    fresh()
    d.first_stands.clear()
    look(True, "person", "somebody at the gate", 18, going_on=True)
    look(True, "other", "a ball", 18)
    assert "taken back" in items[-1][0]

    # 4. the operator's own rule: only when it was not so (changes), or never
    d.notifier.first = []
    for follow, told in (("changes", 2), ("never", 1)):
        fresh()
        rule = attention.add(d.ledger, "hear", ["gate"], ["vehicle"], follow=follow)
        look(True, "vehicle", "a car comes in", 20 + told, going_on=True)
        look(False, "light_change", "lights on the road", 30 + told)
        assert len(items) == told and not sent, follow
        attention.drop(d.ledger, rule["id"])


def test_the_operators_own_rules_turn_what_reaches_it(tmp_path):
    """The owner (2026-12-21): when first words reach Diane's operator too often, it sets the pace itself by the
    situation; and it must know the situation: what goes on, what will come of it. Its own rules (diane hear, quiet,
    expect) add to the site's rule, hold back, or wait for something; the people's channels are not touched."""
    import threading
    from types import SimpleNamespace
    from diane import attention, notify
    d = early_diane()
    sent, items = [], []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            sent.append(item.text)
            return [len(sent)]

    class Agent:
        def submit(self, line, item=None, limit=1500):
            item["id"] = f"w{len(items) + 1}"
            items.append((line, item))
            return True
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}], "first_word": [
            {"cameras": ["door"], "what": ["person"], "channels": ["owner", "operator"]}]}, tmp_path, "en")
    finally:
        del notify.CHANNELS["chat-test"]
    d.s.language, d.first_last, d.first_denied, d.first_lock = "en", {}, {}, threading.Lock()
    d.info, d.over_budget, d.session = lambda cam: {"name": cam.title()}, lambda: False, Agent()
    d.say_in = lambda lines, lang: lines
    person = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True}
    vis = {"tracks_all": [person], "best": None, "full": None}
    unsure = {"tracks_all": [], "best": None, "full": None}
    g = {"t_from": time.time() - 6, "t_to": time.time()}

    def verdict(real, label, what="person"):
        return SimpleNamespace(real=real, label=label, what=what, severity=1 if real else 0, reason="")

    def first(cam, lead):
        d.first_last.clear()
        f = d.first_word(cam, g, vis, lead, None)
        if f is not None:
            f["thread"].join(5)
        return f

    def look(cam, what, ep):
        return d.ledger.insert("verdicts", event_id=1, camera=cam, model="m", real=1, what=what, episode_id=ep,
                               created=time.time())

    # 1. a camera the settings do not name: its own rule brings the first word, and says why it asked
    assert first("yard", 60) is None
    rule = attention.add(d.ledger, "hear", ["yard"], ["person"], follow="changes", why="the children play outside")
    f = first("yard", 61)
    assert not sent and len(items) == 1
    line, item = items[0]
    assert "You asked: the children play outside." in line and item["why"]["rule"] == "asked"
    assert item["asked"] == [{"id": rule["id"], "mode": "hear", "why": "the children play outside"}]
    assert item["expected"] is False and item["held"] == 0
    # ... the observer's verdict follows only when it changes something (follow = changes)
    d.first_follow(f, "yard", g, verdict(True, "two children"), look("yard", "person", 20), {"id": 20})
    assert len(items) == 1
    d.first_denied.clear()
    f = first("yard", 62)
    d.first_follow(f, "yard", g, verdict(False, "a shadow", "shadow"), 1, {"id": 21})
    assert len(items) == 3 and items[2][1]["verdict"]["real"] is False and items[2][1]["update_of"] == "w2"
    attention.drop(d.ledger, rule["id"])
    d.first_denied.clear()

    # ... and every first word says how usual such a thing is here at this hour: a person on none of three days
    assert items[1][1]["usual"] is None and "usual" not in items[1][0].lower(), "no earlier day in the ledger"
    t = time.time()
    for days in (1, 2, 3):
        e = d.ledger.insert("episodes", camera="yard", family="real", status="closed", t_start=t - days * 86400,
                            t_last=t - days * 86400 + 600, created=t)
        d.ledger.insert("verdicts", event_id=1, camera="yard", model="m", real=1, what="cat_or_dog", episode_id=e,
                        created=t)
    rule = attention.add(d.ledger, "hear", ["yard"], ["person"], why="the children play outside")
    first("yard", 69)
    assert items[3][1]["usual"] == {"days": 0, "of_days": 3}
    assert "Not usual here at this hour: on none of the last 3 days." in items[3][0]
    from diane import read
    assert read.usual_here("yard", "cat_or_dog") == {"days": 3, "of_days": 3, "usually_at": read.usual_here(
        "yard", "cat_or_dog")["usually_at"], "usually_seconds": 600.0}

    # 2. quiet: the agent hears nothing of the door for a while; the owner's channel has its line as ever
    attention.drop(d.ledger, rule["id"])
    del items[:]
    quiet = attention.add(d.ledger, "quiet", ["door"], t_until=time.time() + 600, why="guests at table")
    f = first("door", 63)
    assert f["agent"] is None and sent == ["Door: a person, just now. More in a moment."] and not items
    d.first_follow(f, "door", g, verdict(True, "a guest"), look("door", "person", 22), {"id": 22})
    assert len(sent) == 2 and not items
    # ... but what it expects comes through, with its reason, once
    attention.add(d.ledger, "expect", ["door"], ["person"], t_until=time.time() + 600, why="the car that came in")
    f = first("door", 64)
    assert len(items) == 1 and items[0][1]["expected"] is True
    assert "You expected it: the car that came in." in items[0][0]
    first("door", 65)
    assert len(items) == 1
    assert attention.row(d.ledger.q("SELECT * FROM attention WHERE id=?", (quiet["id"],))[0])["held"] == 2

    # 3. a kind only the observer names (the mallards): its first real verdict in the episode is the first word
    del items[:], sent[:]
    attention.add(d.ledger, "hear", ["pond"], ["bird"], ["start", "end"], why="the mallards' hour")
    vid = look("pond", "bird", 30)
    d.first_follow(None, "pond", g, verdict(True, "six mallards land", "bird"), vid, {"id": 30}, unsure, 66)
    assert not sent and len(items) == 1 and items[0][1]["by"] == "observer" and items[0][1]["what"] == "bird"
    assert "You asked: the mallards' hour." in items[0][0]
    d.first_follow(None, "pond", g, verdict(True, "a heron", "bird"), look("pond", "bird", 30), {"id": 30}, unsure, 67)
    d.first_follow(None, "pond", g, verdict(True, "a walker"), look("pond", "person", 30), {"id": 30}, unsure, 68)
    assert len(items) == 1, "once for the kind in the episode; a kind nobody asked for is not said"

    # 4. by the clock: the quiet that held something back, an expectation that did not happen
    del items[:]
    attention.add(d.ledger, "expect", ["gate"], ["vehicle"], t_until=time.time() + 300, why="the delivery van")
    d.attention_over(time.time() + 1000)
    lines = sorted(x[0] for x in items)
    assert len(items) == 2
    assert lines[0].startswith("[Diane] expected and it did not happen: no vehicle at gate (appearing) between ")
    assert "(the delivery van)" in lines[0]
    assert lines[1].startswith("[Diane] your quiet at door (anything real) is over: 2 held back since ")
    notes = {x[1]["attention"]["outcome"]: x[1] for x in items}
    assert notes["missed"]["kind"] == "note" and notes["missed"]["attention"]["why"] == "the delivery van"
    assert notes["over"]["attention"]["held"] == 2 and notes["over"]["camera"] == "door"
    d.attention_over(time.time() + 1000)
    assert len(items) == 2


def test_who_comes_in_while_the_episode_is_of_something_else_is_found(tmp_path, monkeypatch):
    """At the first site a van behind the glass of the door had opened the reception's real episode. A courier's event
    was counted into it at its early look, so it was "known" and nothing looked until its end: they stood at the desk
    for half a minute and were gone for 40 s when the first word went ("just now"). It is looked at again until the
    person is found; and what is over and gone is told by the observer's line alone."""
    from types import SimpleNamespace
    from diane import notify, watch
    d, sent = early_diane(), []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            sent.append(item.text)
            return [len(sent)]
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}],
                                      "first_word": [{"cameras": ["door"], "what": ["person"]}]}, tmp_path)
    finally:
        del notify.CHANNELS["chat-test"]
    d.first_last, d.vision.enabled = {}, False
    d.info, d.over_budget, d.operator, d.session = lambda cam: {"name": "Door"}, lambda: False, None, None
    d.observer = SimpleNamespace(name="m")
    sheet = tmp_path / "sheet.jpg"
    sheet.write_bytes(b"x")
    vis = {"full": sheet, "site_in": [], "site_out": [], "general": {"tracks": []}, "open": None, "own": None,
           "tracks_all": [], "notes": [], "text": "", "clip": None, "best": None, "clip_from": None}
    d.see = lambda cam, g, pc, folder, stem: dict(vis, notes=[])
    d.pictures = lambda *a, **k: (sheet, None, [])
    what = ["cat_or_dog"]
    monkeypatch.setattr(watch, "describe", lambda *a, **k: [{"type": "text", "text": "the event"}])
    monkeypatch.setattr(watch, "judge", lambda model, content: (
        SimpleNamespace(real=True, what=what[0], label=f"seen: {what[0]}", count=1, severity=1, confidence=0.9, reason="",
                        escalate=False),
        SimpleNamespace(usage=SimpleNamespace(input_tokens=1, output_tokens=1), ms=10, cost=0.0, model="m")))
    monkeypatch.setattr(watch.sara, "note", lambda *a, **k: None)

    def early(t, n=0, cam="door"):
        """A look at the event that began at t and goes on: the early one, or the look again n."""
        ev = {"kind": "motion", "state": "end", "t": t + 3, "from": {"t": t}, "to": {"t": t + 3}, "found_by": "both",
              "region": "0,0,1,1", "region_at": {"t": t + 1}, "early": True, **({"look_again": n} if n else {})}
        if not n:
            d.running[cam] = {"from": t, "ev": ev, "row": None, "to": None, "seen": set(), "known": False, "looking": {},
                              "due": None}
        d.queue(cam, ev, 0, early=True)
        d.look(cam, [d.pending[cam].pop()])
        return d.ledger.q("SELECT status FROM events ORDER BY id DESC LIMIT 1")[0][0], d.running[cam]["known"]

    def told(n):
        for _ in range(200):
            if len(sent) >= n:
                break
            time.sleep(0.01)
        return sent
    t = time.time() - 20
    assert early(t, cam="yard") == ("triaged", True), "nobody waits for a person there: a cat is the thing"
    assert early(t) == ("triaged", False), "a cat, and a person is what somebody waits to hear of"
    assert early(t + 10) == ("episode", False), "counted into the cat's episode: looked at again all the same"
    person = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True, "t0": 5.0, "t1": 8.0}
    what[0], vis["tracks_all"] = "person", [person]
    assert early(t + 10, 1) == ("triaged", True)
    assert told(2) == ["Door: a person, just now. More in a moment.", "seen: person"]
    assert early(t + 15) == ("episode", True), "the episode has its person: known, as before"

    # over, and gone for longer than half a minute: one line, not "just now"
    d.episodes.open.clear()
    d.running.clear()
    d.first_last.clear()
    sent.clear()
    vis["clip_from"] = t - 100
    ev = {"kind": "motion", "state": "end", "t": t - 80, "from": {"t": t - 98}, "to": {"t": t - 80}, "found_by": "both",
          "region": "0,0,1,1", "region_at": {"t": t - 97}}
    d.queue("door", ev, 60)
    d.look("door", [d.pending["door"].pop()])
    assert told(1) == ["Door: seen: person"]


def test_a_look_says_its_first_word_before_the_observer_is_asked(tmp_path, monkeypatch):
    """The whole look with a first-word rule for the door: the line is out before the observer is asked, the
    observer's label follows, the first message is about the look's episode, and the look after it (the episode
    is open and real) says nothing."""
    import threading
    from types import SimpleNamespace
    from diane import notify, watch
    d = early_diane()
    order = []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            order.append(("sent", item.text))
            return [len(order)]
    notify.CHANNELS["chat-test"] = Chat
    try:
        d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"}],
                                      "first_word": [{"cameras": ["door"]}]}, tmp_path)
    finally:
        del notify.CHANNELS["chat-test"]
    d.first_last, d.first_denied, d.first_lock = {}, {}, threading.Lock()
    d.info, d.over_budget, d.operator, d.session = lambda cam: {"name": "Door"}, lambda: False, None, None
    d.observer = SimpleNamespace(name="m")
    sheet = tmp_path / "sheet.jpg"
    sheet.write_bytes(b"x")
    person = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
              "moved": 0.4, "alive": True}
    vis = {"full": sheet, "site_in": [], "site_out": [], "general": {"tracks": [person]}, "open": None, "own": None,
           "tracks_all": [person], "notes": [], "text": "", "clip": None, "best": None, "clip_from": None}
    d.see = lambda cam, g, pc, folder, stem: dict(vis, notes=[])

    def pictures(*a, **k):
        for _ in range(200):                      # (the first word goes from a thread of its own)
            if order:
                break
            time.sleep(0.01)
        return sheet, None, []
    d.pictures = pictures
    monkeypatch.setattr(watch, "describe", lambda *a, **k: [{"type": "text", "text": "the event"}])

    def judge(model, content):
        order.append(("asked", ""))
        return (SimpleNamespace(real=True, what="person", label="a guest comes in", count=1, severity=1,
                                confidence=0.9, reason="", escalate=False),
                SimpleNamespace(usage=SimpleNamespace(input_tokens=1, output_tokens=1), ms=10, cost=0.0, model="m"))
    monkeypatch.setattr(watch, "judge", judge)
    monkeypatch.setattr(watch.sara, "note", lambda *a, **k: order.append(("note", a[2])))    # (no Sara in a test)

    def row(t):
        d.take("door", {"kind": "motion", "state": "end", "t": t + 4, "from": {"t": t, "time": "x"},
                        "to": {"t": t + 4, "time": "x"}, "seconds": 4.0, "found_by": "both",
                        "region": "0.1,0.1,0.5,0.5", "region_at": {"t": t + 1, "time": "x"}, "peak_ratio": 400.0,
                        "key_pictures": 3})
        return d.pending["door"].pop()
    first = row(time.time() - 10)
    d.look("door", [first])
    assert order == [("sent", "Door: a person, just now. More in a moment."), ("asked", ""),
                     ("note", "diane-first-look"), ("sent", "a guest comes in")]
    ep = d.episodes.open[("door", "real")]
    assert d.notifier.about("c1", 1) == d.notifier.about("c1", 4) != None
    assert d.notifier.about("c1", 1)["episode"] == ep["id"] and d.notifier.about("c1", 1)["first"] == first["id"]
    d.first_last.clear()
    monkeypatch.setattr(d, "again", lambda rows: True)            # (looked at, whatever the episode's sampling)
    d.look("door", [row(time.time() - 3)])
    assert order[4:] == [("asked", "")], "an open real episode: no first word again"


def test_saras_seconds_say_whether_a_key_picture_showed_the_event(monkeypatch):
    from diane import sara
    from diane.policy import Policy
    seen = []

    def run(args, timeout=60):
        seen.append(args)
        return [{"ok": True, "samples": [{"t": 100, "changed_cells": None}, {"t": 101, "changed_cells": 0},
                                         {"t": 102, "changed_cells": 4}, {"t": 103, "changed_cells": None},
                                         {"t": 104, "changed_cells": 1}, {"t": 105, "changed_cells": 90}]}]
    monkeypatch.setattr(sara, "run", run)
    assert sara.shown("gate", 100.2, 105.9) == 104, "the newest second with 1 to 72 changed cells (90: the light)"
    assert seen == [["samples", "gate", "--from", "100.200", "--to", "105.900"]]
    monkeypatch.setattr(sara, "run", lambda args, timeout=60: [{"ok": True,
                                                                "samples": [{"t": 100, "changed_cells": 0}]}])
    assert sara.shown("gate", 100, 101) is None
    monkeypatch.setattr(sara, "run", lambda args, timeout=60: [])
    assert sara.shown("gate", 100, 101) is None
    # the free rules: without a region a record is "sizes alone" unless it says that the pictures found it
    p = Policy()
    p.data["cameras"]["gate"] = {**p.camera("gate"), "sizes_only": "drop"}
    ev = {"kind": "motion", "seconds": 4, "region": None}
    assert p.decide("gate", {**ev, "found_by": "sizes"}, 0).reason == "found by sizes alone"
    assert p.decide("gate", ev, 0).reason == "found by sizes alone"
    assert p.decide("gate", {**ev, "found_by": "both"}, 0).go


def test_a_settings_file_that_is_not_toml_is_said_in_one_line():
    import subprocess
    import sys
    from diane import config
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text('[site]\nabout = "a gate\n', encoding="utf-8")
    with pytest.raises(config.SettingsError, match=r"diane\.toml is not valid TOML: .*line 2"):
        config.reload()
    r = subprocess.run([sys.executable, "-m", "diane", "status"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 1 and "Traceback" not in r.stderr
    assert r.stderr.strip().startswith("diane: ") and "is not valid TOML" in r.stderr and "line 2" in r.stderr
    (config.DATA / "diane.toml").unlink()
    config.reload()
