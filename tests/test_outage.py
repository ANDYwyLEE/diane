"""Looks that wait while the observer cannot be reached (src/diane/outage.py): no model, no network, no Sara."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_core import Heard, data, early_diane      # noqa: F401  (data: the fixture that every test here uses)

TRACK = {"name": "person", "frames": 30, "conf": 0.9, "first": [0.1, 0.2, 0.1, 0.4], "last": [0.5, 0.2, 0.1, 0.4],
         "moved": 0.4, "alive": True}
CAR = {**TRACK, "name": "car", "first": [0.0, 0.55, 0.40, 0.44], "last": [0.67, 0.21, 0.15, 0.17]}      # it drives away


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A Diane whose observer answers or not (site.away), and whose events are made by site.event."""
    from diane import llm, outage, watch
    d = early_diane()
    d.observer = SimpleNamespace(name="m", provider="claude-code", timeout=None)
    d.operator, d.session = None, Heard()
    d.wake_why, d.verify_q, d.announced = {}, SimpleNamespace(put=lambda v: None), {}
    d.told = defaultdict(list)
    d.first_last, d.first_denied, d.first_lock = {}, {}, threading.Lock()
    d.info, d.over_budget = lambda cam: {"name": cam.title()}, lambda: False
    s = SimpleNamespace(d=d, away=True, asked=[], says={}, later=True, spared=False)

    def see(cam, g, pc, folder, stem):
        folder.mkdir(parents=True, exist_ok=True)
        full, clip = folder / f"{stem}-full.jpg", folder / f"{stem}-clip.mp4"
        full.write_bytes(b"full")
        clip.write_bytes(b"clip")
        tracks = {"door": [TRACK], "gate": [CAR]}.get(cam, [])
        return {"full": full, "site_in": [], "site_out": [], "general": {"tracks": tracks}, "open": None, "own": None,
                "tracks_all": tracks, "notes": [], "text": "the local models' lines", "clip": clip, "best": None,
                "clip_from": None}

    def pictures(cam, g, stem, full, *a, **k):
        sheet = Path(full).with_name(f"{stem}-sheet.jpg")
        sheet.write_bytes(b"sheet")
        return sheet, None, []

    def judge(model, content):
        cam = content[0]["text"].split("Camera: ")[1].split(" ")[0]
        s.asked.append(cam)
        s.shown = content
        if s.away or s.says.get(cam) == "never":
            e = llm.AskError("claude-code: no answer", model="m")
            e.later, e.spared = s.later, s.spared
            raise e
        assert any(p.get("text") == "the local models' lines" for p in content)
        real, label, sev = s.says.get(cam, (True, "a guest comes in", 1))
        return (SimpleNamespace(real=real, what="person" if real else "light_change", label=label, count=1, severity=sev,
                                confidence=0.9, reason=f"seen: {label}", escalate=False),
                llm.Reply(None, llm.Usage(1, 1), 0.0, 10, "m"))

    def event(cam, t, seconds=4.0, **raw):
        d.take(cam, {"kind": "motion", "state": "end", "t": t + seconds, "from": {"t": t, "time": "x"},
                     "to": {"t": t + seconds, "time": "x"}, "seconds": seconds, "found_by": "both",
                     "region": "0.1,0.1,0.5,0.5", "region_at": {"t": t + 1, "time": "x"}, "peak_ratio": 400.0,
                     "key_pictures": 3, **raw})
        row = d.pending[cam].pop()
        row.update({k: v for k, v in raw.items()})
        return row

    def look(cam, t, **raw):
        r = event(cam, t, **raw)
        d.look(cam, [r])
        return r["id"]
    d.see, d.pictures = see, pictures
    monkeypatch.setattr(watch, "judge", judge)
    monkeypatch.setattr(outage, "judge", judge)
    monkeypatch.setattr(watch.sara, "note", lambda *a, **k: None)
    s.event, s.look = event, look
    s.status = lambda i: d.ledger.q("SELECT status FROM events WHERE id=?", (i,))[0][0]
    return s


def settle(d, most: int = 10) -> None:
    """What the thread does until all is worked off and told (Outage.run, without its pauses)."""
    for _ in range(most):
        if d.outage.began is None:
            return
        d.outage.catch_up()
    pytest.fail("not worked off")


def test_the_measured_direction_of_a_vehicle_stands_after_the_pictures(site):
    now = time.time()
    site.look("gate", now - 1200)                         # asked at once (nobody answers), and again when it has waited
    last = site.shown[-1]["text"]
    assert "drove AWAY from the camera" in last and sum("AWAY" in p.get("text", "") for p in site.shown) == 1
    site.shown, site.away, site.d.outage.next_try = None, False, 0.0
    site.d.outage.catch_up()
    assert site.shown[-1]["text"] == last
    site.look("door", now)
    assert "MEASURED" not in str(site.shown)


def test_looks_wait_with_their_pictures_and_are_told_as_one_when_the_observer_is_back(site, tmp_path, caplog):
    import logging
    from diane import config, wake
    caplog.set_level(logging.INFO, logger="diane")
    d, now = site.d, time.time()
    site.says = {"door": (True, "a guest comes in", 2), "yard": (False, "headlights", 0)}
    a = site.look("door", now - 1200)
    assert site.asked == ["door"] and d.outage.on and wake.held() and site.status(a) == "waiting"
    b, c = site.look("door", now - 1180), site.look("yard", now - 900)
    early = site.look("yard", now - 600)
    whole = site.look("yard", now - 600, seconds=60.0, after_early=early)
    assert len(site.asked) == 1, "one question is enough to know: the others wait at once"
    clips = {i: next(config.DATA.glob(f"pictures/*/*/e{i}-clip.mp4")) for i in (a, b, c, whole)}
    assert not d.episodes.open and not d.session.items

    d.outage.next_try = 0.0
    d.outage.catch_up()                                   # still away: one question, with the oldest
    assert site.asked[1:] == ["door"] and d.outage.on and site.status(a) == "waiting"

    site.away = False
    d.outage.catch_up()
    assert not d.outage.on and not wake.held(), "the first answer: whoever hangs on the line may be woken again"
    d.outage.catch_up()
    assert [site.status(i) for i in (a, b, c, early, whole)] == ["triaged", "episode", "triaged", "merged", "triaged"]
    assert site.asked[2:] == ["door", "yard", "yard"], "the event 20 s after the first is counted, as by day"
    assert clips[a].exists() and not any(clips[i].exists() for i in (b, c, whole))
    assert not d.session.items and not list((config.DATA / "waiting").iterdir())

    d.outage.catch_up()                                   # nothing waits: told
    (item,), (line,) = d.session.items, d.session.lines
    assert item["kind"] == "note" and item["needs_answer"] is False
    o = item["outage"]
    assert o["looks"] == {"judged": 3, "counted": 1, "lost": 0, "over_budget": 0} and o["real"] == 1
    (e,) = o["episodes"]
    assert (e["camera"], e["severity"], e["events"], e["looks"], e["label"]) == ("door", 2, 2, 1, "a guest comes in")
    assert Path(e["picture"]).exists() and Path(e["clip"]).exists() and "Door" in e["place"]
    assert "a guest comes in" in line and "None of it is now" in line and "headlights" not in line
    row = d.ledger.q("SELECT * FROM episodes WHERE id=?", (e["episode_id"],))[0]
    assert row["status"] == "closed" and row["told_by"] == "late" and row["t_start"] == pytest.approx(now - 1200)
    v = d.ledger.q("SELECT * FROM verdicts WHERE event_id=?", (a,))[0]
    assert v["unverified"] == "judged after an outage" and int(v["episode_id"]) == e["episode_id"]
    assert not d.episodes.open, "what happens now has episodes of its own"
    assert d.outage.began is None

    site.look("door", now)                                # and the next look is asked at once, as ever
    assert site.asked[-1] == "door" and d.episodes.open[("door", "real")]["looks"] == 1


def test_without_an_operators_agent_the_owner_gets_one_message(site, tmp_path):
    from diane import notify
    sent = []

    class Chat(notify.Channel):
        chat = "c1"

        def deliver(self, item):
            sent.append(item)
    notify.CHANNELS["chat-test"] = Chat
    try:
        site.d.notifier = notify.Notifier({"channels": [{"type": "chat-test", "name": "owner"},
                                                        {"type": "chat-test", "name": "staff", "language": "fr"}]}, tmp_path)
    finally:
        del notify.CHANNELS["chat-test"]
    d, now = site.d, time.time()
    d.session = None
    site.says = {"door": (True, "a guest comes in", 3), "yard": (True, "a cat", 1), "road": (False, "light", 0)}
    for cam, ago in (("door", 1200), ("yard", 900), ("road", 800)):
        site.look(cam, now - ago)
    assert not sent
    site.away = False
    settle(d)
    assert len(sent) == 2 and sent[0].severity == 3 and Path(sent[0].picture).exists()
    lines = sent[0].text.splitlines()
    assert lines[0].startswith("I could not judge what I saw from ") and lines[0].endswith("this happened meanwhile:")
    assert [ln[6:] for ln in lines[1:]] == ["Door: a guest comes in", "Yard: a cat"]
    assert sent[1].text.startswith("De ") and "sans connexion" in sent[1].text


def test_a_short_gap_with_nothing_real_is_not_told_and_the_first_word_says_that_it_waits(site):
    d, now = site.d, time.time()
    site.says = {"yard": (False, "light", 0)}
    first = {"kind": "person", "names": [], "lead": 1, "out": {}, "agent": {"id": "w1"}, "att": {},
             "thread": threading.Thread(target=lambda: None)}
    first["thread"].start()
    d.first_word = lambda *a: first
    site.look("yard", now - 20)
    assert "it looks when it can" in d.session.lines[0] and d.session.items[0]["update_of"] == "w1"
    d.first_word = lambda *a: None
    site.away = False
    settle(d)
    assert len(d.session.items) == 1


def test_a_look_that_never_gets_an_answer_does_not_hold_up_the_others(site):
    d, now = site.d, time.time()
    site.away, site.says = False, {"door": "never"}
    bad = site.look("door", now - 300)
    good = site.look("yard", now - 200)
    settle(d)
    assert site.status(good) == "triaged" and site.status(bad) == "error" and not d.outage.on
    assert site.asked.count("door") <= 5


def test_an_observer_that_stopped_at_its_part_of_the_subscription_leaves_the_operators_agent_awake(site):
    from diane import wake
    d, now = site.d, time.time()
    site.spared = True
    site.look("door", now - 60)
    site.look("yard", now - 50)
    assert d.outage.on and not wake.held()
    assert len(d.session.lines) == 1 and "looks wait" in d.session.lines[0], "said once"
    site.away = False
    settle(d)
    assert len(d.session.items) == 2 and d.session.items[1]["outage"]["real"] == 2


def test_an_answer_that_is_no_answer_is_an_error_as_before_and_no_outage(site):
    from diane import llm
    site.later = False
    with pytest.raises(llm.AskError):
        site.look("door", time.time() - 10)
    assert not site.d.outage.on


def test_what_waited_too_long_or_lost_its_file_is_closed_and_counted(site):
    from diane import outage
    d, now = site.d, time.time()
    old, gone, ok = (site.look("door", now - outage.KEEP_S - 60), site.look("yard", now - 900),
                     site.look("road", now - 800))
    d.outage.path(gone).unlink()
    site.away = False
    settle(d)
    assert [site.status(i) for i in (old, gone, ok)] == ["expired", "expired", "triaged"]
    assert d.session.items[-1]["outage"]["looks"]["lost"] == 2


def test_looks_left_waiting_by_a_stopped_diane_are_asked_by_the_next(site):
    from diane import outage, wake
    d = site.d
    i = site.look("door", time.time() - 400)
    d.outage = outage.Outage(d)                           # the next start
    site.away = False
    real_wait, n = d.stop.wait, []

    def wait(s=None):                                     # the thread's pause, without waiting
        n.append(1)
        return len(n) > 4 or real_wait(0)
    d.stop.wait = wait
    d.outage.run()
    assert site.status(i) == "triaged" and len(d.session.items) == 1 and not wake.held()


def test_a_look_cut_by_dianes_stop_goes_on_waiting(site):
    d = site.d
    i = site.look("door", time.time() - 100)
    site.later = False
    d.stop.set()
    d.outage.since = None
    d.outage.catch_up()
    d.stop.clear()
    d.outage.d.stop.wait = lambda s=None: True            # the stop comes while the question is out
    d.outage.catch_up()
    assert len(site.asked) == 2
    assert site.status(i) == "waiting" and d.outage.path(i).exists()


def test_an_episode_that_ends_without_the_operators_model_is_told_plainly(site, monkeypatch):
    """Its question failed, the episode stayed open in the ledger, and the next start told it hours late."""
    from diane import llm
    d, now = site.d, time.time()
    site.away = False
    site.look("door", now - 900)
    site.look("door", now - 800)

    def tell(*a):
        raise llm.AskError("claude-code: no answer")
    d.operator = SimpleNamespace(tell=tell, model=SimpleNamespace(name="op", provider="claude-code"))
    d.operator_over_budget = lambda: False
    d.wake_episode = lambda *a: None
    (ep,) = d.episodes.due()
    d.tell(ep)
    r = d.ledger.q("SELECT * FROM episodes WHERE id=?", (ep["id"],))[0]
    assert r["status"] == "closed" and r["told_by"] == "plain" and "a guest comes in" in r["label"]


def test_diane_wait_wakes_nobody_while_the_line_is_away_and_old_words_are_passed_over(site):
    from diane import config, wake
    from diane.ledger import Ledger
    led, t0 = Ledger(), time.time()
    (config.DATA / wake.OUTAGE).write_text("{}")
    w = wake.Wake.__new__(wake.Wake)
    w._ledger = led
    items = []
    for k, item in enumerate(({"kind": "first_word"}, {"kind": "site_event"}, {"kind": "note", "camera_state": "gone"})):
        items.append({**item, "id": f"w1-{k}"})
        w.keep_item(items[-1])
    p = subprocess.Popen([sys.executable, "-m", "diane", "wait", "--timeout", "1"], stdout=subprocess.PIPE, text=True)
    try:
        time.sleep(2.5)
        assert p.poll() is None, "neither an item nor the time it was given ends it"
        assert wake.pass_over(led, t0, time.time()) == 2
        (config.DATA / wake.OUTAGE).unlink()
        assert p.communicate(timeout=10)[0].startswith(f"[Diane] note {items[2]['file']}")
    finally:
        p.kill()
    old = time.time() - wake.OUTAGE_FRESH_S - 5
    (config.DATA / wake.OUTAGE).write_text("{}")
    assert wake.held()
    os.utime(config.DATA / wake.OUTAGE, (old, old))
    assert not wake.held(), "its writer is gone"


def test_what_is_put_by_reads_back_as_the_observer_would_have_been_shown_it(site):
    i = site.look("door", time.time() - 30)
    w = json.loads(site.d.outage.path(i).read_text(encoding="utf-8"))
    assert w["g"]["found_by"] == ["both"] and w["tracks_all"] == [TRACK] and Path(w["sheet"]).exists()


def test_status_says_that_looks_wait(site):
    from diane import read
    assert "observer_away" not in read.status()
    site.look("door", time.time() - 30)
    st = read.status()
    assert st["events"] == {"waiting": 1} and st["observer_away"]["since"]["t"] > time.time() - 60


@pytest.mark.skipif(os.name == "nt" or not shutil.which("tmux"), reason="the console form: a POSIX shell and tmux")
def test_the_console_whose_turn_failed_is_told_to_listen_again(tmp_path, own_home):
    """A session that nobody listens in and that waits at an empty input box gets one line; one with a half-typed
    text, or while the API is out of reach (diane wait --check: all is well), gets none."""
    bin_, folder = tmp_path / "bin", tmp_path / "operator"
    bin_.mkdir()
    (folder / ".claude").mkdir(parents=True)
    (folder / ".claude" / "settings.json").write_text("{}")
    got, check = tmp_path / "got.txt", tmp_path / "listens"
    for name, text in (
            ("claude", f"#!/bin/sh\nprintf '\\342\\235\\257 '\nwhile read -r l; do echo \"$l\" >> {got}; printf '\\342\\235\\257 '; done\n"),
            ("diane", f"#!/bin/sh\n[ \"$1 $2\" = 'wait --check' ] && [ -e {check} ]\n"),
            ("sleep", "#!/bin/sh\nexec /bin/sleep 0.05\n")):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    sock = f"diane-test-{os.getpid()}"
    check.touch()
    script = Path(__file__).parent.parent / "examples" / "operator-session.sh"
    short = tempfile.mkdtemp(prefix="dt", dir="/tmp")       # (a socket's path has 104 letters at most on macOS)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "DIANE_TMUX": sock, "DIANE_UNHEARD_MIN": "2",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMUX_TMPDIR": short}
    env.pop("TMUX", None)
    p = subprocess.Popen(["sh", str(script), str(folder)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         text=True)

    def keys(*k):
        subprocess.run(["tmux", "-L", sock, "send-keys", "-t", "operator", *k], env=env, check=True)
    try:
        t0 = time.time()
        while subprocess.run(["tmux", "-L", sock, "has-session", "-t", "operator"], env=env,
                             stderr=subprocess.DEVNULL).returncode and time.time() - t0 < 10:
            time.sleep(0.05)
        time.sleep(2)
        assert not got.exists(), "somebody listens"
        keys("-l", "half typed")
        time.sleep(0.3)
        check.unlink()
        time.sleep(2)
        assert not got.exists(), "the owner is typing"
        keys("Enter")
        t0 = time.time()
        while (not got.exists() or len(got.read_text().splitlines()) < 2) and time.time() - t0 < 15:
            time.sleep(0.05)
        assert got.read_text().splitlines()[:2] == [
            "half typed", "[Diane] Nobody listens for me: run diane pending, then start diane wait in the background."]
    finally:
        p.terminate()
        p.communicate(timeout=10)
        subprocess.run(["tmux", "-L", sock, "kill-server"], env=env, stderr=subprocess.DEVNULL)
        shutil.rmtree(short, ignore_errors=True)
