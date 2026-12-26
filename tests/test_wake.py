"""The operator as an outside agent (diane/wake.py): one JSON object per item on a command's standard input, the
answers through `diane decide`, the fallbacks, the thread of an episode, and the example wake command. Invented
data in tmp_path; no model, no Sara, no message."""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENT = """
import json, os, subprocess, sys, time
obj = json.loads(sys.stdin.buffer.read().decode("utf-8"))
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(json.dumps(obj, ensure_ascii=False) + "\\n")
if os.environ.get("AGENT_SLEEP"):
    time.sleep(float(os.environ["AGENT_SLEEP"]))
if os.environ.get("AGENT_FAIL"):
    sys.stderr.write("first line\\nthe bus is down\\n")
    sys.exit(3)
if os.environ.get("AGENT_DECIDES") and obj["kind"] == "second_look":
    subprocess.run([sys.executable, "-m", "diane", "decide", str(obj["look_id"]), "--rejected", "--severity", "1",
                    "--label", "a cat", "--report", "A cat crossed the drive."], check=True,
                   stdout=subprocess.DEVNULL)
"""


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


def jpeg(path: Path, size=(1920, 1080)) -> str:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (40, 90, 40)).save(path, "JPEG")
    return str(path)


def settings(tmp_path, **kw):
    from diane import config
    agent = tmp_path / "agent.py"
    agent.write_text(AGENT, encoding="utf-8")
    s = config.Settings()
    s.session_wake = [sys.executable, str(agent), str(tmp_path / "heard.jsonl")]
    s.session_routes = ["second_looks", "chat", "episodes"]
    for k, v in kw.items():
        setattr(s, k, v)
    config._current[:] = [s]
    return s


def heard(tmp_path) -> list[dict]:
    try:
        return [json.loads(ln) for ln in (tmp_path / "heard.jsonl").read_text(encoding="utf-8").splitlines()]
    except FileNotFoundError:
        return []


def world(tmp_path, s, operator=None):
    """A watcher without its threads: the ledger, one episode with two first looks and their pictures."""
    from diane import config, wake
    from diane.ledger import Ledger
    from diane.watch import Diane
    led = Ledger(config.DATA / "ledger.sqlite3")
    t = time.time() - 120
    pics = config.DATA / "pictures" / time.strftime("%Y-%m-%d") / "gate"
    ep = led.insert("episodes", camera="gate", family="real", status="open", t_start=t, t_last=t + 50, events=6,
                    looks=2, severity=2, max_count=1, created=t)
    looks = []
    for k in range(2):
        e = led.insert("events", camera="gate", kind="motion", t_from=t + k, t_to=t + k + 5, status="triaged",
                       raw="{}", received=t + k)
        v = led.insert("verdicts", event_id=e, camera="gate", model="m", real=1, what="person", count=1,
                       label="a person at the gate", reason="a figure walks in", severity=2, confidence=0.8,
                       escalate=0, t_from=t + k, t_to=t + k + 5, created=t + k, episode_id=ep,
                       sheet=jpeg(pics / f"e{e}-sheet.jpg", (1200, 900)), zoom=jpeg(pics / f"e{e}-zoom.jpg", (768, 432)))
        led.insert("detections", verdict_id=v, event_id=e, full=jpeg(pics / f"e{e}-full.jpg"),
                   clip=str(jpeg(pics / f"e{e}-clip.mp4", (16, 16))), created=t + k)
        looks.append(v)
    for k in range(4):                                  # counted inside the episode: held back by pacing
        led.insert("events", camera="gate", kind="motion", t_from=t + 10 + k, t_to=t + 11 + k, status="episode",
                   raw="{}", received=time.time() - 30)
    led.insert("events", camera="gate", kind="motion", t_from=t, t_to=t + 1, status="dropped", raw="{}",
               reason="more than 6 looked at in ten minutes", received=time.time() - 20)
    d = Diane.__new__(Diane)
    d.s, d.ledger, d.operator = s, led, operator
    d.session = wake.Wake(s)
    d.wake_why, d.started = {}, time.time() - 3600
    d.info = lambda cam: {"camera": cam, "name": "Gate", "description": "the drive by the gate", "running": True}
    d.notifier = SimpleNamespace(quiet_at=lambda t: True)
    d.stop, d.verify_q = threading.Event(), queue.Queue()
    from diane.attention import Attention
    d.attention = Attention(led)
    return d, led, ep, looks


def verify(d, vids):
    """The verifier thread for these looks, until they went (to the agent or elsewhere)."""
    for v in vids:
        d.verify_q.put(v)
    th = threading.Thread(target=d.verifier, daemon=True)
    th.start()
    t0 = time.time()
    while not d.verify_q.empty() and time.time() - t0 < 10:
        time.sleep(0.02)
    time.sleep(0.2)
    d.stop.set()
    th.join(5)
    assert d.session.flush(20)


def test_a_second_look_wakes_the_agent_with_one_json_object(tmp_path):
    from diane import session, wake
    s = settings(tmp_path)
    d, led, ep, (v1, v2) = world(tmp_path, s)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    d.wake_why[v1] = wake.why("confident", ["first_after_quiet", "night"], severity=2, confidence=0.8, threshold=0.6,
                              quiet="23:00-07:00")
    verify(d, [v1])
    (w,) = heard(tmp_path)
    assert w["kind"] == "second_look" and w["v"] == 1 and w["look_id"] == v1 and w["episode_id"] == ep
    assert w["camera"] == "gate" and w["place"] == "the drive by the gate" and w["update_of"] is None
    assert w["utc_offset"] == w["ts"][-6:] and re.fullmatch(r"[+-]\d\d:\d\d", w["utc_offset"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", w["ts"])
    assert abs(w["at"]["t"] - row["t_from"]) < 0.01 and w["at"]["time"].count(":") == 2
    assert w["what"] == "person×1" and w["severity"] == 2 and w["confidence"] == 0.8
    assert w["verdict"] == {"real": True, "what": "person", "count": 1, "label": "a person at the gate",
                            "reason": "a figure walks in"}
    assert w["why"]["rule"] == "confident" and "0.80" in w["why"]["text"]
    assert [a["rule"] for a in w["why"]["also"]] == ["first_after_quiet", "night"]
    assert w["picture"].endswith("-full.jpg") and Path(w["picture"]).is_absolute()
    from PIL import Image
    with Image.open(w["picture_small"]) as im:
        assert max(im.size) == 960 and im.format == "JPEG"
    assert Path(w["picture_small"]).parent == Path(w["picture"]).parent        # pruned with it (the day's folder)
    assert w["sheet"] == row["sheet"] and w["zoom"] == row["zoom"] and w["clip"].endswith("-clip.mp4")
    assert w["suppressed"]["count"] == 5 and w["suppressed"]["counted_in_episode"] == 4 and \
        w["suppressed"]["over_rate"] == 1
    assert w["needs_answer"] is True and len(w["answer"]) == 1
    assert f" decide {v1} --confirmed|--rejected --severity 0-3" in w["answer"][0]
    assert w["answer_within_s"] == 240 and "first look stands" in w["if_no_answer"]
    assert any(m.endswith(f" case {v1}") for m in w["more"]) and any(f"episode {ep} --json" in m for m in w["more"])
    assert w["text"] == session.camera_line(row)                                # the hosted session's line
    assert w["skill"] and Path(w["skill"]).is_file()
    assert "://" not in json.dumps(w) and ".config" not in json.dumps(w)
    rec = [json.loads(x) for x in (tmp_path / "data" / "wakes.jsonl").read_text().splitlines()]
    assert len(rec) == 1 and rec[0]["ok"] and rec[0]["id"] == w["id"] and "verdict" not in rec[0]   # no content


def test_one_run_per_item_in_order(tmp_path):
    s = settings(tmp_path)
    d, led, ep, (v1, v2) = world(tmp_path, s)
    verify(d, [v1, v2])
    got = heard(tmp_path)
    assert [w["look_id"] for w in got] == [v1, v2] and len({w["id"] for w in got}) == 2
    assert got[1]["update_of"] == got[0]["id"]              # a later word on the same episode names the earlier
    assert got[1]["suppressed"]["count"] == 0               # counted since the last wake for the camera


def handed(d, led, row, t):
    """The look's ask as the verifier makes it, handed to the agent at t."""
    from diane import asks
    aid = asks.open_(led, "look", asks.key_look(row["id"]), look=row["id"])[0]
    asks.set_due(led, aid, t + d.answer_s(row), woke=t)
    return aid


def one_shot_model(led, made, **inc):
    """The operator's model, in the agent's place: its incident written with the ask, as Operator.record does."""
    from diane import asks

    def verify(row, info, ask):
        aid, token, by = ask
        made.append(asks.answer_look(led, aid, token, by, dict(camera=row["camera"], verdict_id=row["id"],
                                                               created=time.time(), **inc),
                                            {"what": f"«{inc.get('label')}»"}))
        return made[-1]
    return SimpleNamespace(verify=verify)


def test_the_answer_comes_back_through_diane_decide(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_DECIDES", "1")
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    after = []
    d.after_second_look = lambda row, iid: after.append((row["id"], iid))
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    handed(d, led, row, time.time())
    assert d.session.submit("line", lambda: d.look_wake(row))
    assert d.session.flush(30)
    d.session_answers()
    inc = led.second_look(v1)
    assert inc is not None and inc["label"] == "a cat" and not inc["confirmed"]
    assert after == [(v1, inc["id"])]
    d.session_answers()
    assert after == [(v1, inc["id"])]                       # announced once


def test_without_an_answer_the_one_shot_model_decides_and_the_agent_hears_it(tmp_path):
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    made = []
    d.operator = one_shot_model(led, made, confirmed=1, severity=2, label="a visitor", notify_now=0)
    after = []
    d.after_second_look = lambda row, i: after.append(i)
    now = time.time()
    handed(d, led, row, now - s.session_answer_s - 5)
    d.session.submit("x", lambda: d.look_wake(row))
    d.session_answers(now=now)
    assert d.session.flush()
    first, told = heard(tmp_path)
    assert after == made and told["kind"] == "decided_without_you" and told["update_of"] == first["id"]
    assert told["outcome"] == {"by": "the operator's model", "confirmed": True, "severity": 2, "label": "a visitor",
                               "notify_now": False}
    assert told["needs_answer"] is False and told["why"]["rule"] == "no_answer"
    late = subprocess.run([sys.executable, "-m", "diane", "decide", str(v1), "--confirmed", "--severity", "3",
                           "--label", "a thief", "--report", "r"], capture_output=True, text=True, encoding="utf-8")
    assert late.returncode == 3 and late.stderr.startswith(f"refused: look {v1} was already answered by the "
                                                           f"operator's model at ")
    assert "«a visitor»" in late.stderr and "Nobody was told again" in late.stderr
    assert led.q("SELECT COUNT(*) FROM incidents WHERE verdict_id=?", (v1,))[0][0] == 1
    d.session_answers()
    assert after == made                                    # nothing announced again


def test_an_urgent_look_waits_urgent_answer_seconds_and_the_wake_says_so(tmp_path):
    """Severity 3 waited at most 90 s, though an agent woken over a message bus needs 30 s to 2 minutes (12-19): its
    own setting, never longer than answer_seconds, and the wake's answer_within_s is the time that applies."""
    from diane import config
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    led.q("UPDATE verdicts SET severity=3 WHERE id=?", (v1,))
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    assert row["severity"] == 3 and d.look_wake(row)["answer_within_s"] == 90            # the default, as before
    s.session_urgent_answer_s = 150
    assert d.look_wake(row)["answer_within_s"] == 150
    d.operator = SimpleNamespace(verify=lambda row, info, ask: pytest.fail("asked too early"))
    now = time.time()
    handed(d, led, row, now - 120)
    d.session_answers(now=now)                                                            # still waits at 120 s
    s.session_urgent_answer_s = 300                                                       # never past answer_seconds
    assert d.look_wake(row)["answer_within_s"] == 240
    toml = config.DATA / "diane.toml"
    toml.write_text("[session]\nurgent_answer_seconds = 150\n", encoding="utf-8")
    assert config.Settings.load().session_urgent_answer_s == 150


def test_without_an_answer_and_without_an_operator_model_the_first_look_stands(tmp_path):
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    d.after_second_look = lambda row, i: pytest.fail("no second look was taken")
    now = time.time()
    handed(d, led, row, now - s.session_answer_s - 5)
    d.session.submit("x", lambda: d.look_wake(row))
    d.session_answers(now=now)
    assert d.session.flush()
    v = led.q("SELECT unverified FROM verdicts WHERE id=?", (v1,))[0]
    assert "did not decide" in v[0] and "no operator model" in v[0] and led.second_look(v1) is None
    told = heard(tmp_path)[-1]
    assert told["kind"] == "decided_without_you" and told["outcome"]["by"] == "the first look"
    assert told["outcome"]["severity"] == 2
    # and when no agent can be woken at all: at once, the same
    d.session.s.session_wake = [str(tmp_path / "gone")]
    d.stop.clear()
    verify(d, [row["id"] + 1])
    assert "no operator agent" in led.q("SELECT unverified FROM verdicts WHERE id=?", (row["id"] + 1,))[0][0]


def ep_row(led, ep):
    from collections import Counter
    e = dict(led.q("SELECT * FROM episodes WHERE id=?", (ep,))[0])
    e["seen"], e["labels"] = set(), Counter()
    return e


def test_an_episode_is_told_once_and_again_only_when_something_changed(tmp_path):
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    e = ep_row(led, ep)
    kept = {"look": v1, "picture": jpeg(tmp_path / "data" / "media" / "x" / f"ep{ep}" / "picture.jpg"),
            "sheet": jpeg(tmp_path / "data" / "media" / "x" / f"ep{ep}" / "sheet.jpg", (1600, 900))}
    d.wake_episode(e, "someone walked up the drive", "A person walked up and left.", "Someone came up the drive.",
                   1, False, kept, None)
    d.session.flush()
    assert heard(tmp_path) == []                            # severity 1: under wake_min_severity, not urgent
    d.wake_episode(e, "someone walked up the drive", "A person walked up and left.", "Someone came up the drive.",
                   2, False, kept, None)
    d.wake_episode(e, "someone walked up the drive", "", "", 2, False, kept, None)     # nothing new: no wake
    d.wake_episode(e, "two people at the gate", "", "", 3, True, kept, None)
    d.session.flush()
    first, update = heard(tmp_path)
    assert first["kind"] == "episode" and first["episode_id"] == ep and first["update_of"] is None
    assert first["what"] == "person×1" and first["severity"] == 2 and first["urgent"] is False
    assert first["label"] == "someone walked up the drive" and first["message"] == "Someone came up the drive."
    assert first["why"]["rule"] == "episode_end" and "dwell" not in [a["rule"] for a in first["why"]["also"]]
    assert first["picture"] == kept["picture"] and first["sheet"] == kept["sheet"]
    assert first["picture_small"].endswith("picture-small.jpg") and first["needs_answer"] is False
    assert first["seconds"] == 50.0 and first["until"]["t"] > first["at"]["t"] and "_what" not in first
    assert update["kind"] == "episode_update" and update["update_of"] == first["id"]
    assert update["why"]["rule"] == "changed" and "severity 2 → 3" in update["why"]["text"]
    assert "now urgent" in update["why"]["text"]


def test_an_episode_the_operator_asked_to_hear_the_end_of_is_told_whatever_it_weighs(tmp_path):
    """diane hear CAMERA --end ("guests at table: tell me when they have left"): the episode's end comes although
    a routine episode (severity 1) is otherwise not told, and without the route `episodes`."""
    from diane import attention
    s = settings(tmp_path, session_routes=["second_looks", "chat"])
    d, led, ep, (v1, _) = world(tmp_path, s)
    e = ep_row(led, ep)
    kept = {"look": v1, "sheet": jpeg(tmp_path / "data" / "media" / "x" / f"ep{ep}" / "sheet.jpg", (1600, 900))}
    d.wake_episode(e, "guests at table", "Two guests ate and left.", "", 1, False, kept, None)
    d.session.flush()
    assert heard(tmp_path) == []
    rule = attention.add(led, "hear", ["gate"], ["person"], ["end"], why="tell me when they have left")
    d.wake_episode(e, "guests at table", "Two guests ate and left.", "", 1, False, kept, None)
    d.session.flush()
    (item,) = heard(tmp_path)
    assert item["kind"] == "episode" and item["episode_id"] == ep and item["severity"] == 1
    assert item["asked"] == [{"id": rule["id"], "mode": "hear", "why": "tell me when they have left"}]
    assert item["why"]["rule"] == "asked" and item["why"]["also"][0]["rule"] == "episode_end"
    assert "You asked: tell me when they have left." in item["text"] and item["expected"] is False


def test_an_episode_whose_second_look_was_told_is_not_told_again_unchanged(tmp_path):
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    d.session.submit("x", lambda: d.look_wake(row))
    d.session.decided(ep, 3)                                # its second look said 3
    d.wake_episode(ep_row(led, ep), "a person", "", "", 3, False, {}, str(row["sheet"]))
    d.wake_episode(ep_row(led, ep), "a person", "", "", 2, False, {}, str(row["sheet"]))
    d.session.flush()
    got = heard(tmp_path)
    assert [w["kind"] for w in got] == ["second_look", "episode_update"]
    assert got[1]["update_of"] == got[0]["id"] and "severity 3 → 2" in got[1]["why"]["text"]
    from diane import wake                                  # a restart forgets no thread
    again = wake.Wake(s)
    assert again.previous(ep)["id"] == got[1]["id"] and again.since("gate")


def test_a_wake_that_hangs_is_ended_and_one_that_fails_is_logged(tmp_path, monkeypatch, caplog):
    s = settings(tmp_path, session_wake_timeout_s=1)
    from diane import wake
    w = wake.Wake(s)
    monkeypatch.setenv("AGENT_SLEEP", "30")
    t0 = time.time()
    assert w.submit("[Diane] one")
    assert w.flush(20) and time.time() - t0 < 10
    monkeypatch.delenv("AGENT_SLEEP")
    monkeypatch.setenv("AGENT_FAIL", "1")
    assert w.submit("[Diane] two")
    assert w.flush(20)
    monkeypatch.delenv("AGENT_FAIL")
    assert w.submit("[Diane] three") and w.flush(20)                    # the next one runs as ever
    rec = [json.loads(x) for x in (tmp_path / "data" / "wakes.jsonl").read_text().splitlines()]
    assert rec[0]["ok"] is False and rec[0]["error"].startswith("timeout")
    assert rec[1]["ok"] is False and rec[1]["exit"] == 3 and rec[1]["error"] == "the bus is down"
    assert rec[2]["ok"] is True
    assert [h["text"] for h in heard(tmp_path)] == ["[Diane] one", "[Diane] two", "[Diane] three"]
    assert heard(tmp_path)[0]["kind"] == "note"
    assert "still running after 1 s" in caplog.text and "the bus is down" in caplog.text


def test_a_wake_command_that_is_not_there_is_not_alive(tmp_path):
    from diane import wake
    s = settings(tmp_path, session_wake=[str(tmp_path / "nowhere" / "wake")])
    w = wake.Wake(s)
    assert not w.alive() and not w.submit("[Diane] x")
    s.session_wake = f'"{sys.executable}" -c pass'          # a string: split as a shell would, without one;
    assert w.alive()                                         # on Windows handed to Windows whole (its own rules)
    assert w.argv() == (s.session_wake if os.name == "nt" else [sys.executable, "-c", "pass"])


def test_off_by_default_the_settings_and_the_hosted_session_are_as_before(tmp_path):
    from diane import config, session
    s0 = config.Settings()
    assert s0.session_wake == "" and s0.session_routes == ["second_looks", "chat"]
    f = tmp_path / "d.toml"
    f.write_text("[session]\nenabled = true\nanswer_seconds = 100\n", encoding="utf-8")
    s = config.Settings.load(f)
    assert s.session_routes == ["second_looks", "chat"] and not s.session_wake
    f.write_text('[session]\nwake = ["my-wake", "--x"]\nwake_timeout = 5\n', encoding="utf-8")
    s = config.Settings.load(f)
    assert s.session_wake == ["my-wake", "--x"] and s.session_wake_timeout_s == 5
    assert s.session_routes == ["second_looks", "chat", "episodes"]
    f.write_text('[session]\nwake = "my-wake"\nroutes = ["second_looks"]\n', encoding="utf-8")
    assert config.Settings.load(f).session_routes == ["second_looks"]
    # the hosted session gets the very line it got, and is never asked to make a wake's item
    s = config.Settings()
    s.session_folder = str(tmp_path / "session")
    se = session.Session(s)
    se.alive = lambda: True
    se.submit("[Camera gate 10:00:00 · look 5] a second look", lambda: pytest.fail("no item for the session"))
    (f,) = (se.run_dir / session.INBOX).glob("*.line")
    assert f.read_text(encoding="utf-8") == "[Camera gate 10:00:00 · look 5] a second look"
    assert not getattr(se, "wants_episodes", False)


def test_the_hosted_session_hears_the_one_shot_word_as_before(tmp_path):
    from diane import config
    s = config.Settings()
    d, led, ep, (v1, _) = world(tmp_path, s)
    lines = []
    d.session = SimpleNamespace(submit=lambda line, item=None: lines.append(line) or True)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    iid = led.insert("incidents", camera="gate", verdict_id=v1, confirmed=0, severity=0, label="a cat", notify_now=0,
                     created=time.time())
    d.tell_session_of(row, iid, 241)
    t = time.strftime("%H:%M:%S", time.localtime(row["t_from"]))
    assert lines == [f"[Diane] look {v1} (gate {t}) went the one-shot way after 241 s without your decision: "
                     f"rejected, s0, «a cat». If you see it otherwise, say so to the owner and note it (case {v1})."]
    d.wake_episode(ep_row(led, ep), "a person", "", "", 3, True, {}, None)
    assert len(lines) == 1                                   # no episode lines for the hosted session


def test_the_small_picture(tmp_path):
    from PIL import Image
    from diane import wake
    big = jpeg(tmp_path / "a" / "e1-full.jpg", (1920, 1080))
    out = wake.small(big)
    with Image.open(out) as im:
        assert im.size == (960, 540) and im.format == "JPEG"
    assert wake.small(big) == out                            # made once
    tall = jpeg(tmp_path / "a" / "tall.jpg", (1000, 3000))
    with Image.open(wake.small(tall)) as im:
        assert im.size[1] == 960
    little = jpeg(tmp_path / "a" / "little.jpg", (640, 360))
    assert wake.small(little) == little                      # small enough: the original
    png = tmp_path / "a" / "p.png"
    Image.new("RGB", (300, 200)).save(png)
    assert wake.small(png).endswith("p-small.jpg")
    assert wake.small(tmp_path / "gone.jpg") is None


def test_a_chat_message_and_what_a_wake_never_holds(tmp_path):
    from diane import wake
    settings(tmp_path)
    m = wake.message_item("owner", "", False, "Is the gate closed?", [], False, "owner")
    assert m["kind"] == "message" and m["where"] == "private" and m["needs_answer"]
    assert m["answer"][0].endswith(' say --to owner "..."')
    g = wake.message_item("a member of the group", "events", False, "lunch at noon", [], False, "events")
    assert not g["needs_answer"]                             # overheard: answered only when meant for Diane
    assert wake.place_of({"description": "rtsp://user:pw@10.0.0.9/stream", "name": "Gate"}) == "Gate"
    assert wake.quote("/a b/diane") == '"/a b/diane"' and wake.quote("/a/diane") == "/a/diane"


def test_the_example_wake_command(tmp_path):
    ex = ROOT / "examples" / "wake.py"
    obj = {"v": 1, "kind": "second_look", "id": "w1-1", "camera": "gate", "severity": 2, "why": {"rule": "night"},
           "what": "person×1"}
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    inbox = tmp_path / "inbox.jsonl"
    for _ in range(2):
        assert subprocess.run([sys.executable, str(ex), "--append", str(inbox)], input=data).returncode == 0
    assert [json.loads(x) for x in inbox.read_text(encoding="utf-8").splitlines()] == [obj, obj]
    out = tmp_path / "out.txt"
    code = ("import sys, json; a = sys.argv[1:]; "
            "open(a[0], 'w', encoding='utf-8').write('|'.join(a[1:4]) + '|' + json.load(open(a[4], encoding='utf-8'))['id'])")
    r = subprocess.run([sys.executable, str(ex), "--only", "second_look", "--run", sys.executable, "-c", code,
                        str(out), "{kind}", "cam {camera}: {what}", "{why.rule}{nothing}", "{file}"], input=data)
    assert r.returncode == 0 and out.read_text(encoding="utf-8") == "second_look|cam gate: person×1|night|w1-1"
    out.unlink()
    assert subprocess.run([sys.executable, str(ex), "--only", "episode", "--run", sys.executable, "-c", code,
                           str(out)], input=data).returncode == 0 and not out.exists()
    assert subprocess.run([sys.executable, str(ex), "--min-severity", "3", "--append", str(inbox)],
                          input=data).returncode == 0 and len(inbox.read_text().splitlines()) == 2
    assert subprocess.run([sys.executable, str(ex)], input=data, capture_output=True).returncode == 2


# ---------------------------------------------------------------------- diane wait, take, pending

def diane_cmd(*args, **kw):
    return subprocess.run([sys.executable, "-m", "diane", *args], capture_output=True, text=True, encoding="utf-8", **kw)


def test_diane_wait_hands_each_kept_item_once_in_order_and_listening_is_seen(tmp_path):
    from diane import asks, config, wake
    s = settings(tmp_path, session_wake="", session_listen=True)
    d, led, ep, (v1, v2) = world(tmp_path, s)
    assert not d.session.alive()                            # nobody listens: the watcher answers at once
    p = subprocess.Popen([sys.executable, "-m", "diane", "wait", "--timeout", "30"], stdout=subprocess.PIPE, text=True)
    t0 = time.time()
    while not d.session.alive() and time.time() - t0 < 10:
        time.sleep(0.05)
    assert d.session.alive()
    second = diane_cmd("wait", "--timeout", "1")
    assert second.returncode == 1 and "another diane wait listens already" in second.stderr
    rows = [led.q("SELECT * FROM verdicts WHERE id=?", (v,))[0] for v in (v1, v2)]
    for row in rows:
        handed(d, led, row, time.time())
        assert d.session.submit("x", lambda row=row: d.look_wake(row))
    out = p.communicate(timeout=20)[0].splitlines()
    kept = Path(out[0].split()[2])
    assert out[0] == f"[Diane] second_look {kept}" and json.loads(kept.read_text())["look_id"] == v1
    if os.name != "nt":                                     # a Windows home is its user's already: no modes there
        assert kept.stat().st_mode & 0o777 == 0o600 and kept.parent.stat().st_mode & 0o777 == 0o700
    assert d.session.alive()                                # it ended lately: its agent is at the item
    token = asks.claim(led, asks.by_key(led, asks.key_look(v2))["id"], "operator")   # v2 answered meanwhile
    asks.finish(led, asks.by_key(led, asks.key_look(v2))["id"], token, "the operator", {})
    assert diane_cmd("wait", "--timeout", "1").stdout.startswith("nothing in 1 s")    # passed over, not handed
    (config.DATA / wake.WAIT_BEAT).unlink()
    assert not d.session.alive()


def test_a_first_word_for_the_agent_is_an_item_of_diane_wait(tmp_path):
    """A [[notify.first_word]] rule with the channel `operator`: the first word is kept as an item that asks
    nothing, `diane wait` hands it on within a second, and the observer's verdict after it names it in update_of."""
    from diane import wake
    s = settings(tmp_path, session_wake="", session_listen=True)
    d, led, ep, (v1, _) = world(tmp_path, s)
    p = subprocess.Popen([sys.executable, "-m", "diane", "wait", "--timeout", "30"], stdout=subprocess.PIPE, text=True)
    t0 = time.time()
    while not d.session.alive() and time.time() - t0 < 10:
        time.sleep(0.05)
    t = time.time()
    first = d.first_to_agent("first word: gate: a person, just now.",
                             wake.first_item("gate", {"description": "the front gate"}, t - 6, "person",
                                             "local models", 6.2, None, 41))
    assert first["id"].startswith("w") and first["text"] == "[Diane] first word: gate: a person, just now."
    out = p.communicate(timeout=20)[0].splitlines()
    assert time.time() - t < 5, "handed on at once"
    kept = Path(out[0].split()[2])
    item = json.loads(kept.read_text())
    assert out[0] == f"[Diane] first_word {kept}" and item["kind"] == "first_word" and item["v"] == 1
    assert (item["camera"], item["place"], item["what"], item["by"]) == \
        ("gate", "the front gate", "person", "local models")
    assert item["seconds_after_start"] == 6.2 and item["verdict"] is None and item["event"] == 41
    assert item["needs_answer"] is False and item["answer"] == [] and item["why"]["rule"] == "first_word"
    assert item["at"]["t"] == pytest.approx(t - 6, abs=0.01) and item["more"][0].endswith("look gate")
    then = d.first_to_agent("first word gate, person: the observer: real.",
                            wake.first_item("gate", None, t - 6, "person", "observer", 10.4, None, 41,
                                            {"real": True, "what": "person", "label": "a walker", "reason": "",
                                             "severity": 1}, v1, ep, update_of=first["id"]))
    got = diane_cmd("wait", "--timeout", "5", "--json").stdout.splitlines()[0]
    item = json.loads(got)
    assert item["update_of"] == first["id"] and item["id"] == then["id"] and item["verdict"]["label"] == "a walker"
    assert item["look_id"] == v1 and item["episode_id"] == ep and item["more"][1].endswith(f"case {v1}")
    d.session = None
    assert d.first_to_agent("x", {}) is None, "no agent: the caller knows"


def test_a_wake_that_fails_leaves_the_look_to_the_fallback_at_once(tmp_path, monkeypatch):
    from diane import asks
    monkeypatch.setenv("AGENT_FAIL", "1")
    s = settings(tmp_path)
    d, led, ep, (v1, _) = world(tmp_path, s)
    row = led.q("SELECT * FROM verdicts WHERE id=?", (v1,))[0]
    aid = handed(d, led, row, time.time())
    assert asks.get(led, aid)["due"] > time.time() + 60
    d.session.submit("x", lambda: d.look_wake(row))
    assert d.session.flush()
    assert asks.get(led, aid)["due"] <= time.time()          # the wake said nobody is there


def test_take_holds_a_look_off_the_fallback_and_pending_tells_what_went_without_the_operator(tmp_path):
    from diane import asks
    s = settings(tmp_path, session_wake="", session_listen=True)
    d, led, ep, (v1, v2) = world(tmp_path, s)
    made = []
    d.operator = one_shot_model(led, made, confirmed=1, severity=2, label="a visitor", notify_now=0)
    d.after_second_look = lambda row, i: None
    d.tell_session_of = lambda *a: None
    now = time.time()
    for v in (v1, v2):
        handed(d, led, led.q("SELECT * FROM verdicts WHERE id=?", (v,))[0], now - s.session_answer_s - 5)
    took = diane_cmd("take", "--look", str(v1), "--minutes", "3")
    assert took.returncode == 0 and f"look {v1} is yours until" in took.stdout
    assert d.session.busy()
    d.session_answers()
    assert led.second_look(v1) is None and made                # v1 held; v2 went to the model
    pend = json.loads(diane_cmd("pending", "--json").stdout)
    assert [r["look"] for r in pend["open"]] == [v1] and pend["open"][0]["held_by"] == "take"
    assert [r["look"] for r in pend["answered_without_you"]] == [v2]
    assert json.loads(diane_cmd("pending", "--json").stdout)["answered_without_you"] == []   # said once
    dec = diane_cmd("decide", str(v1), "--rejected", "--severity", "0", "--label", "a shadow", "--report", "r")
    assert dec.returncode == 0 and led.second_look(v1)["label"] == "a shadow"
    again = diane_cmd("take", "--look", str(v1))
    assert again.returncode == 3 and "already answered by the operator" in again.stderr


def test_items_made_in_the_same_second_by_two_processes_keep_their_own_files(tmp_path, monkeypatch):
    import itertools
    from diane import asks, wake
    s = settings(tmp_path, session_wake="", session_listen=True)
    d, led, ep, (v1, v2) = world(tmp_path, s)
    monkeypatch.setattr(time, "time", lambda: 1797658105.4)          # one second, two counters starting at 1
    paths = []
    for v in (v1, v2):
        monkeypatch.setattr(wake, "_seq", itertools.count(1))
        row = led.q("SELECT * FROM verdicts WHERE id=?", (v,))[0]
        obj = {**d.look_wake(row), "id": "w1797658105-1"}
        d.session.keep_item(obj)
        paths.append(obj["file"])
    assert paths[0] != paths[1]
    assert [json.loads(Path(p).read_text())["look_id"] for p in paths] == [v1, v2]


@pytest.mark.skipif(os.name == "nt", reason="a shell's background job; on Windows diane wait does not see its agent go")
def test_diane_wait_ends_when_the_program_that_started_it_is_gone(tmp_path):
    import signal
    sh = subprocess.Popen(["sh", "-c", f"{sys.executable} -m diane wait --timeout 60 & echo $!; sleep 60"],
                          stdout=subprocess.PIPE, text=True)
    pid = int(sh.stdout.readline())
    time.sleep(1.5)
    sh.send_signal(signal.SIGKILL)                          # the agent crashes; its child is left behind
    sh.wait(5)
    t0 = time.time()
    while time.time() - t0 < 10:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        time.sleep(0.2)
    else:
        pytest.fail("diane wait outlived the program that started it")


@pytest.mark.skipif(os.name == "nt", reason="tmux is not on Windows")
def test_the_tmux_wake_command_types_nothing_when_it_cannot_reach_a_pane(tmp_path):
    script = ROOT / "examples" / "wake-tmux.py"
    kept = tmp_path / "data" / "items" / "1-w1-1.json"
    kept.parent.mkdir(parents=True)
    kept.write_text("{}")
    def run(item):
        return subprocess.run([sys.executable, str(script), "--socket", f"diane-test-none-{os.getpid()}",
                               "--target", "operator"], input=json.dumps(item), capture_output=True, text=True)
    assert run({"kind": "second_look"}).returncode == 2                         # no file Diane kept
    assert run({"kind": "second_look", "file": str(tmp_path / "x; rm -rf ~.json")}).returncode == 2
    r = run({"kind": "second_look", "file": str(kept)})
    assert r.returncode == 3 and ("no pane" in r.stderr or "tmux" in r.stderr)
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("wake_tmux", script)
    m = module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.box_text("──\n❯ \n──\n  ⏵⏵ auto mode on") == ""
    assert m.box_text("──\n❯ Please also check the pon\n──") == "Please also check the pon"


def test_session_send_reaches_an_operator_that_listens_whole(tmp_path):
    """The developer's channel (`diane session send`) in the listening form: a note item with the whole line, handed
    by diane wait; nobody listening: "not running", as with a hosted session that does not run."""
    from diane import config, wake
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text("[session]\nlisten = true\n", encoding="utf-8")
    config.reload()
    long = "[Developer] " + "word " * 400
    assert diane_cmd("session", "send", long).stdout.strip() == "not running"
    (config.DATA / wake.WAIT_BEAT).touch()                  # a diane wait ended a moment ago: its agent listens
    assert diane_cmd("session", "send", long).stdout.strip() == "sent"
    out = diane_cmd("wait", "--json", "--timeout", "5").stdout.splitlines()[0]
    item = json.loads(out)
    assert item["kind"] == "note" and item["text"] == long.strip() and len(item["text"]) > 1500
    (config.DATA / wake.WAIT_BEAT).unlink()
    (config.DATA / "diane.toml").unlink()
    config.reload()


# --- what people hear goes through the operator ([notify] through_operator)

def people(tmp_path, d, **cfg):
    """The watcher with a real notifier whose one channel writes what it is given into a file."""
    from collections import defaultdict
    from diane import config, notify
    out = tmp_path / "people.jsonl"
    keep = "import sys; open(sys.argv[1], 'a', encoding='utf-8').write(sys.stdin.buffer.read().decode('utf-8').strip() + chr(10))"
    d.notifier = notify.Notifier({"through_operator": True, "channels": [
        {"type": "command", "name": "owner", "command": [sys.executable, "-c", keep, str(out)], "min_severity": 3,
         "digest_min_severity": 2}], **cfg}, config.DATA, "en")
    d.told, d.announced, d.dry = defaultdict(list), {}, False
    d.localize = lambda item: item
    return lambda: [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []


def end_of(d, ep, severity=3, **kw):
    from diane import notify
    row = dict(d.ledger.q("SELECT * FROM episodes WHERE id=?", (ep,))[0])
    item = notify.Item(kind="episode", camera="gate", title="A man at the gate", text="A man waits at the gate.", said=True,
                       severity=severity, t_start=row["t_start"], t_end=row["t_last"], what=["person"],
                       ref={"episode": ep, "camera": "gate"}, **kw)
    return d.ask_end(row, item, "A man at the gate", "He came at two and waits.", {}, None)


def diane(*args):
    return subprocess.run([sys.executable, "-m", "diane", *map(str, args)], capture_output=True, text=True, encoding="utf-8")


def test_an_episodes_end_is_the_operators_word_first(tmp_path):
    """One end in five days went to the owner at severity 3 by the one-shot model, of a look the observer had called
    routine; his word (12-23): what matters, by the operator's judgement."""
    s = settings(tmp_path)
    d, led, ep, _ = world(tmp_path, s)
    sent = people(tmp_path, d)
    assert end_of(d, ep) and d.session.flush()
    w = heard(tmp_path)[-1]
    assert w["kind"] == "episode_end" and w["needs_answer"] and w["message"] == "A man waits at the gate."
    assert w["answer_within_s"] == 240 and w["answer"][0].endswith(f'end {ep} --send [--say "..."]')
    d.session_answers()
    assert sent() == []                                                     # nothing before its word
    r = diane("end", ep, "--send", "--say", "A man waits at the gate; he looks lost.")
    assert r.returncode == 0, r.stderr
    d.session_answers()
    d.session_answers()
    assert [m["text"] for m in sent()] == ["A man waits at the gate; he looks lost."]
    r = diane("end", ep, "--drop", "--why", "the gardener")                  # one answer
    assert r.returncode == 3 and "already answered" in r.stderr


def test_an_end_the_operator_drops_is_not_sent_and_one_it_leaves_goes_as_written(tmp_path):
    from diane import asks
    s = settings(tmp_path)
    d, led, ep, _ = world(tmp_path, s)
    sent = people(tmp_path, d)
    assert end_of(d, ep)
    assert diane("end", ep, "--drop").returncode != 0                        # it says why
    assert diane("end", ep, "--drop", "--why", "the gardener").returncode == 0
    d.session_answers()
    assert sent() == []
    ep2 = led.insert("episodes", camera="gate", family="real", status="closed", t_start=time.time() - 60,
                     t_last=time.time(), events=2, looks=2, severity=3, max_count=1, created=time.time())
    assert end_of(d, ep2, urgent=True) and d.session.flush()
    assert heard(tmp_path)[-1]["answer_within_s"] == 90                      # urgent: not longer than an urgent look
    d.session_answers(time.time() + 80)
    assert sent() == []
    d.session_answers(time.time() + 100)
    assert [m["text"] for m in sent()] == ["A man waits at the gate."]
    assert d.session.flush() and "went to people as written" in heard(tmp_path)[-1]["text"]
    assert asks.by_key(led, asks.key_end(ep2))["answered_by"] == "Diane"


def test_an_end_nobody_takes_goes_at_once_and_an_old_one_waits_for_the_digest(tmp_path, monkeypatch):
    from diane import asks
    d, led, ep, _ = world(tmp_path, settings(tmp_path))
    sent = people(tmp_path, d)
    monkeypatch.setenv("AGENT_FAIL", "1")                                    # the wake fails: nobody is there
    assert end_of(d, ep) and d.session.flush()
    d.session_answers()
    assert len(sent()) == 1
    t = time.time() - 7300
    ep2 = led.insert("episodes", camera="gate", family="real", status="closed", t_start=t, t_last=t + 60, events=1,
                     looks=1, severity=3, max_count=1, created=t)
    assert end_of(d, ep2) and d.session.flush()                              # (or its wake ends in a later test's folder)
    led.update("asks", asks.by_key(led, asks.key_end(ep2))["id"], created=time.time() - 7200)
    d.session_answers(time.time() + 300)                                     # Diane was down for two hours
    assert len(sent()) == 1 and len(d.notifier.held()["owner"]) == 1


def test_an_end_that_waits_for_the_morning_or_a_site_without_the_setting_asks_nothing(tmp_path):
    d, led, ep, _ = world(tmp_path, settings(tmp_path))
    people(tmp_path, d)
    assert not end_of(d, ep, severity=2)                                     # for the digest: in the morning's material
    people(tmp_path, d, through_operator=False)
    assert not end_of(d, ep)
    d.session = None
    people(tmp_path, d)
    assert not end_of(d, ep)


def test_the_operator_gets_the_mornings_material_once_and_writes_the_summary(tmp_path):
    from diane import notify
    d, led, ep, looks = world(tmp_path, settings(tmp_path))
    hm = lambda t: time.strftime("%H:%M", time.localtime(t))
    now = time.time()
    if hm(now) >= "23:40":
        pytest.skip("the summary's time would be tomorrow")
    sent = people(tmp_path, d, digest_at=hm(now + 600))
    led.update("episodes", ep, status="closed", told_by="plain", label="a person at the gate", report="a figure walks in")
    d.notifier.send(notify.Item("episode", "gate", "a person at the gate", severity=2, t_start=now - 60, ref={"episode": ep}))
    assert not d.morning_to_agent(now - 900)                                 # too early
    assert d.morning_to_agent(now) and not d.morning_to_agent(now + 20)
    assert d.session.flush()
    w = heard(tmp_path)[-1]
    assert w["kind"] == "morning" and w["needs_answer"] and w["channels"] == ["owner"]
    assert [(e["episode_id"], e["severity"], e["by"], e["held"]) for e in w["episodes"]] == [(ep, 2, "the observer alone", True)]
    assert w["numbers"]["since"]["real"] == 1 and w["numbers"]["since"]["by_what"]["person"]["episodes"] == 1
    from diane import config
    (config.DATA / "diane.toml").write_text(
        f'[notify]\nthrough_operator = true\ndigest_at = "{hm(now + 600)}"\n[[notify.channels]]\ntype = "command"\n'
        f'name = "owner"\ncommand = ["true"]\n[watch]\nquiet_hours = ""\n', encoding="utf-8")
    r = diane("morning", "--say", "Good morning! One visitor at the gate.")
    assert r.returncode == 0, r.stderr
    d.notifier.tick(now + 700)
    assert [(m["kind"], m["text"]) for m in sent()] == [("digest", "Good morning! One visitor at the gate.")]
    assert d.notifier.held() == {}
