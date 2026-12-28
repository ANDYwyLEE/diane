"""read.py and mcp.py: what Diane knows, read without touching it, through `diane COMMAND --json` and the tools of
`diane mcp`. A made-up site: two cameras, a day of events, looks, second looks and episodes."""
import base64
import hashlib
import importlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODERN = "2026-07-28"
SECRET = "s3cr3t-token-never-shown"
ADDRESS = "rtsp://user:pw@10.9.8.7/stream"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch, own_home):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    monkeypatch.setattr(config, "_current", [])
    secrets = own_home / ".config" / "diane"            # what the replies must never carry
    secrets.mkdir(parents=True)
    (secrets / "telegram.token").write_text(SECRET, encoding="utf-8")
    return tmp_path / "data"


def jpeg(path: Path, size=(64, 36), noise=False):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (40, 90, 160))
    if noise:
        img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path, "JPEG", quality=95)
    return path


def midday():
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))


@pytest.fixture
def world(data):
    """A ledger written as `diane run` writes it, then closed (no writer): returns its facts."""
    from diane.ledger import Ledger
    led = Ledger()
    t = midday()
    day = time.strftime("%Y-%m-%d", time.localtime(t))
    pics = data / "pictures" / day / "gate"
    sheet = jpeg(pics / "g1-sheet.jpg")
    zoom = jpeg(pics / "g1-zoom.jpg")
    old_sheet = "/far/away/old-checkout/data/pictures/" + day + "/pond/p1-sheet.jpg"   # before the data folder moved
    jpeg(data / "pictures" / day / "pond" / "p1-sheet.jpg")
    for i, (cam, status) in enumerate([("gate", "triaged"), ("gate", "episode"), ("gate", "dropped"),
                                       ("pond", "triaged"), ("pond", "triaged")]):
        led.insert("events", camera=cam, kind="motion", t_from=t + i, t_to=t + i + 5, raw=json.dumps(
            {"kind": "motion", "url": ADDRESS}), received=time.time(), status=status)
    e1 = led.insert("episodes", camera="gate", family="real", t_start=t, t_last=t + 600, events=7, looks=2,
                    severity=2, max_count=1, labels=json.dumps({"a fox": 2}), seen='["fox"]', verified=1, last_look=t,
                    status="closed", label="a fox crossed", report="A fox crossed the drive.", notify_now=1,
                    sheet=str(sheet), created=t, closed=t + 900, media=json.dumps({"look": 1}))
    e2 = led.insert("episodes", camera="pond", family="false", t_start=t + 1000, t_last=t + 1300, events=30, looks=3,
                    severity=0, max_count=0, labels=json.dumps({"rain": 3}), seen="[]", verified=0, last_look=t,
                    status="open", created=t + 1000, sheet=old_sheet)
    e3 = led.insert("episodes", camera="pond", family="real", t_start=t - 86400, t_last=t - 86000, events=2, looks=1,
                    severity=3, max_count=2, labels="{}", seen="[]", verified=0, last_look=0, status="closed",
                    label="yesterday", created=t - 86400, sheet=str(data / "pictures" / "gone.jpg"))
    v1 = led.insert("verdicts", event_id=1, camera="gate", model="small", t_from=t, t_to=t + 5, real=1, what="animal",
                    label="a fox", count=1, severity=2, confidence=0.9, reason="a fox in the drive", escalate=1,
                    sheet=str(sheet), zoom=str(zoom), created=time.time(), episode_id=e1)
    v2 = led.insert("verdicts", event_id=2, camera="gate", model="small", t_from=t + 60, t_to=t + 65, real=1,
                    what="animal", label="a fox", count=1, severity=2, confidence=0.8, reason="still there",
                    escalate=0, sheet=str(sheet), created=time.time(), episode_id=e1)
    v3 = led.insert("verdicts", event_id=4, camera="pond", model="small", t_from=t + 1000, t_to=t + 1005, real=0,
                    what="weather", label="rain", count=0, severity=0, confidence=0.7, reason="drops on the lens",
                    escalate=0, created=time.time(), episode_id=e2)
    led.insert("incidents", camera="gate", verdict_id=v1, t_from=t, t_last=t + 5, confirmed=1, severity=2,
               label="a fox", ongoing=0, notify_now=1, report="Confirmed: a fox.", created=time.time())
    led.insert("spend", created=time.time(), day=day, model="small", purpose="triage", input_tokens=1,
               output_tokens=1, cost=0.25)
    led.db.close()
    (data / "policy.json").write_text(json.dumps({"version": 3, "cameras": {"gate": {"instructions": "foxes at night",
                                                                                    "ignore": ["0,0,0.2,0.2"]}}}))
    (data / "owner.json").write_text(json.dumps({"gate": [{"since": "2026-12-01 10:00", "text": "a lamp by the door"}],
                                                 "*": [{"since": "2026-12-02 10:00", "text": "guests this week"}]}))
    return {"t": t, "day": day, "e1": e1, "e2": e2, "e3": e3, "v1": v1, "v2": v2, "v3": v3, "sheet": str(sheet),
            "zoom": str(zoom), "pond_sheet": str(data / "pictures" / day / "pond" / "p1-sheet.jpg")}


def tree(folder: Path) -> dict:
    """Every file under folder: its bytes' hash and its time (what a write or a new file would change)."""
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(folder))] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        else:
            out[str(p.relative_to(folder))] = "dir"
    return out


def every_question(w=None):
    from diane import read
    return [read.status(), read.looks(), read.looks("gate", "-1d", True, 5), read.episodes(),
            read.episodes(since="-3d", family="real"), read.episode(w["e1"] if w else 1), read.policy(),
            read.policy("gate"), read.rules()]


# ---------------------------------------------------------------------- the data

def test_status_counts_today(world):
    from diane import read
    s = read.status()
    assert s["ok"] and s["day"] == world["day"] and s["running"] == {"watcher": False, "session": False}
    assert s["events"] == {"triaged": 3, "episode": 1, "dropped": 1}
    assert s["cameras"][0] == {"camera": "gate", "events": 3, "looks": 2, "real": 2}
    assert {"camera": "pond", "events": 2, "looks": 1, "real": 0} in s["cameras"]
    assert s["episodes"] == {"real": 1, "false": 1, "open": 1}        # yesterday's is not today's
    assert s["second_looks"] == 1 and s["spend"]["usd"] == 0.25 and s["spend"]["budget_usd"] == 5.0
    assert s["watched"] == "all"            # [watch] cameras names none: every camera with event files


def test_each_reply_carries_the_utc_offset_of_its_local_times(world):
    """The moments' `time` is local text without an offset: each reply (and so each tool) says the offset now."""
    from diane import read
    from datetime import datetime
    z = datetime.now().astimezone().strftime("%z")          # Python's own %z (time.strftime's differs on Windows)
    for r in every_question(world) + [read.episode(999), read.looks(since="soon")]:
        assert r["utc_offset"] == f"{z[:3]}:{z[3:]}", r
    assert call("diane_status")["structuredContent"]["utc_offset"] == read.utc_offset()


def test_each_episode_of_the_list_carries_its_newest_sheet(world, data):
    """An open episode had `files: {}` in the list and only `diane episode N` gave a picture: `picture` is the
    episode's own sheet, else its newest look's sheet still on disk, else null."""
    from diane import read
    from diane.ledger import Ledger
    t = world["t"]
    led = Ledger()
    e4 = led.insert("episodes", camera="gate", family="real", t_start=t + 2000, t_last=t + 2100, events=3, looks=3,
                    severity=2, status="open", created=t + 2000)
    newer = str(jpeg(data / "pictures" / world["day"] / "gate" / "g4-sheet.jpg"))
    for sheet in (world["sheet"], newer, str(data / "pictures" / "pruned-sheet.jpg")):      # the newest is gone
        led.insert("verdicts", event_id=5, camera="gate", model="small", t_from=t + 2000, t_to=t + 2005, real=1,
                   what="person", label="a man", severity=2, confidence=0.8, sheet=sheet, created=time.time(),
                   episode_id=e4)
    led.db.close()
    eps = {e["id"]: e for e in read.episodes(since="-3d")["episodes"]}
    assert eps[world["e1"]]["picture"] == world["sheet"] and eps[world["e2"]]["picture"] == world["pond_sheet"]
    assert eps[e4]["files"] == {} and eps[e4]["picture"] == newer
    assert eps[world["e3"]]["picture"] is None                     # its sheet is gone and it has no looks


def test_episodes_filters_and_bounds(world):
    from diane import read
    r = read.episodes()
    assert r["ok"] and [e["id"] for e in r["episodes"]] == [world["e1"], world["e2"]] and r["found"] == 2
    e = r["episodes"][0]
    assert e["camera"] == "gate" and e["family"] == "real" and e["status"] == "closed" and e["verified"] is True
    assert e["start"] == read.moment(world["t"]) and e["seconds"] == 600.0 and e["label"] == "a fox crossed"
    assert e["report"] == "A fox crossed the drive." and e["files"] == {"sheet": world["sheet"]}
    assert set(e["start"]) == {"t", "time"}
    assert [x["id"] for x in read.episodes(camera="pond")["episodes"]] == [world["e2"]]
    assert [x["id"] for x in read.episodes(family="false")["episodes"]] == [world["e2"]]
    assert [x["id"] for x in read.episodes(min_severity=1)["episodes"]] == [world["e1"]]
    assert [x["id"] for x in read.episodes(day="yesterday")["episodes"]] == [world["e3"]]
    assert [x["id"] for x in read.episodes(since="-3d")["episodes"]] == [world["e3"], world["e1"], world["e2"]]
    cut = read.episodes(since="-3d", limit=1)
    assert [x["id"] for x in cut["episodes"]] == [world["e2"]] and cut["found"] == 3 and "2 earlier" in cut["notes"][0]
    for bad in ({"limit": 0}, {"limit": 10_000}, {"family": "maybe"}, {"day": "monday"}, {"since": "soon"},
                {"day": "today", "since": "-1h"}, {"min_severity": 7}):
        r = read.episodes(**bad)
        assert r["ok"] is False and r["error"] == "bad_parameter" and r["message"].endswith(".")


def test_an_episode_with_its_looks_second_looks_and_picture(world):
    from diane import read
    r = read.episode(world["e1"])
    assert r["ok"] and r["episode"]["seen"] == ["fox"] and r["episode"]["notify_now"] is True
    assert [lk["id"] for lk in r["looks"]] == [world["v1"], world["v2"]] and r["looks_found"] == 2
    first = r["looks"][0]
    assert first["second_look"]["confirmed"] is True and first["second_look"]["report"] == "Confirmed: a fox."
    assert first["pictures"] == {"sheet": world["sheet"], "zoom": world["zoom"]}
    assert r["looks"][1]["second_look"] is None
    assert r["picture"] == world["sheet"] and r["picture_kind"] == "sheet"
    assert read.episode(999)["error"] == "not_found" and read.episode("x")["error"] == "bad_parameter"


def test_a_path_from_before_the_data_folder_moved_is_found_where_the_file_is_now(world):
    from diane import read
    r = read.episode(world["e2"])
    assert r["episode"]["files"] == {"sheet": world["pond_sheet"]} and r["picture"] == world["pond_sheet"]
    gone = read.episode(world["e3"])
    assert gone["episode"]["files"] == {} and gone["episode"]["files_gone"] == ["sheet"] and gone["picture"] is None


def test_looks_newest_last_with_filters(world):
    from diane import read
    r = read.looks()
    assert [lk["id"] for lk in r["looks"]] == [world["v1"], world["v2"], world["v3"]] and r["found"] == 3
    assert [lk["id"] for lk in read.looks(real_only=True)["looks"]] == [world["v1"], world["v2"]]
    assert [lk["id"] for lk in read.looks(camera="pond")["looks"]] == [world["v3"]]
    assert [lk["id"] for lk in read.looks(limit=1)["looks"]] == [world["v3"]]
    assert read.looks(since=world["t"] + 30)["found"] == 2
    assert read.looks(limit=101)["error"] == "bad_parameter"


def test_policy_and_rules(world):
    from diane import read
    from diane.operator import MESSAGE_RULE, VERIFY_SYSTEM
    p = read.policy("gate")
    assert p["set"] and p["policy"]["instructions"] == "foxes at night" and p["policy"]["max_per_10min"] == 20
    assert p["owner_notes"] == [{"since": "2026-12-01 10:00", "text": "a lamp by the door"}]
    assert p["owner_notes_all_cameras"][0]["text"] == "guests this week"
    assert read.policy("other")["set"] is False
    all_ = read.policy()
    assert all_["version"] == 3 and all_["cameras"] == [{"camera": "gate", "ignore": 1, "watch": 0,
        "vision_gate": "off", "max_per_10min": 20, "instructions": True, "own_severity": False,
        "changed": ["ignore", "instructions"], "owner_notes": 1}]
    r = read.rules()
    assert r["second_look"] == VERIFY_SYSTEM.strip() and r["messages"] == MESSAGE_RULE.strip()
    assert r["text"].startswith(VERIFY_SYSTEM.strip()) and "diane decide N" in r["answer"]


def test_nothing_secret_and_no_camera_address_in_any_reply(world):
    text = json.dumps(every_question(world))
    assert SECRET not in text and "rtsp://" not in text and "10.9.8.7" not in text


# ---------------------------------------------------------------------- read-only

def test_no_ledger_yet_answers_and_makes_nothing(data, own_home):
    from diane import read
    before = tree(own_home)
    for r in every_question():
        assert r.get("ok") or r["error"] == "no_ledger", r
    assert read.status()["notes"][0].startswith("Diane has recorded nothing yet")
    assert not data.exists() and tree(own_home) == before


def test_reading_writes_nothing_with_no_writer(world, data):
    before = tree(data)
    every_question(world)
    assert tree(data) == before            # no -wal, no -shm, no lock file, no folder


def test_reading_while_diane_run_writes_disturbs_nothing(world, data):
    from diane import read
    from diane.ledger import Ledger
    led = Ledger()                          # the writer: WAL open, -wal and -shm beside the file
    led.insert("verdicts", event_id=9, camera="gate", model="small", t_from=world["t"] + 90, real=1, label="new",
               severity=1, confidence=0.5, reason="", created=time.time())
    names = sorted(p.name for p in data.iterdir())
    main = hashlib.sha256((data / "ledger.sqlite3").read_bytes()).hexdigest()
    wal = hashlib.sha256((data / "ledger.sqlite3-wal").read_bytes()).hexdigest()
    assert read.looks()["found"] == 4      # what the writer committed is read
    every_question(world)
    assert sorted(p.name for p in data.iterdir()) == names
    assert hashlib.sha256((data / "ledger.sqlite3").read_bytes()).hexdigest() == main
    assert hashlib.sha256((data / "ledger.sqlite3-wal").read_bytes()).hexdigest() == wal
    led.insert("labels", event_id=1, created=time.time(), by="owner", right=1)   # and the writer goes on
    led.db.close()


def test_the_connection_refuses_to_write(world):
    import sqlite3
    from diane import read
    db = read.connect()
    with pytest.raises(sqlite3.OperationalError):
        db.execute("DELETE FROM verdicts")
    db.close()


def test_a_running_diane_is_seen_by_its_lock_and_none_is_made(data):
    from diane import config, read
    assert read.lock_held("run.lock") is False and not data.exists()
    held = config.hold("run.lock")
    try:
        assert read.lock_held("run.lock") is True and read.status()["running"]["watcher"] is True
    finally:
        held.close()
    assert read.lock_held("run.lock") is False


# ---------------------------------------------------------------------- the commands

def run_cli(monkeypatch, capsys, *args):
    from diane import cli
    monkeypatch.setattr(sys, "argv", ["diane", *args])
    code = 0
    try:
        cli.main()
    except SystemExit as e:
        code = e.code
    return capsys.readouterr().out, code


def test_what_people_read_is_shown_word_for_word_and_without_chat_ids(world, data, monkeypatch, capsys):
    from diane import config, read
    t = time.time() - 3600
    rows = [{"t": t, "channel": "owner", "chat": "4242", "ids": [1], "ref": {"kind": "digest", "episodes": [7, 8]},
             "text": "Good morning.\nA fox came by."},
            {"t": t + 5, "channel": "owner", "chat": "4242", "ids": [2], "ref": {"episode": 7}},     # of before: no text
            {"t": t + 9, "channel": "chat", "chat": "4242", "ids": [3], "ref": {"episode": 7, "camera": "gate"},
             "text": "Yes, a fox."}]
    (config.DATA / "notify-sent.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n", encoding="utf-8")
    r = read.sent()
    assert [(m["channel"], m["episodes"]) for m in r["sent"]] == [("owner", [7, 8]), ("chat", [7])] and r["found"] == 2
    assert "4242" not in json.dumps(r) and r["sent"][0]["text"] == "Good morning.\nA fox came by."
    assert [m["text"] for m in read.sent(1)["sent"]] == ["Yes, a fox."] and read.sent(1)["notes"]
    assert read.sent(since="-10m")["sent"] == [] and read.sent(0)["error"] == "bad_parameter"
    out, code = run_cli(monkeypatch, capsys, "sent", "--since", "-2h")
    assert not code and "owner (digest ep7 ep8): Good morning.\nA fox came by." in out and "4242" not in out
    out, _ = run_cli(monkeypatch, capsys, "sent", "--json")
    assert json.loads(out)["found"] == 2


def test_the_morning_takes_a_time_as_the_other_commands_do(world, monkeypatch, capsys):
    from diane import report
    asked = []
    monkeypatch.setattr(report, "morning", lambda led, t_from, now: asked.append(now - t_from) or "the night")
    for since in ("-2h", str(time.time() - 7200)):                      # seconds since 1970 go on working
        out, code = run_cli(monkeypatch, capsys, "morning", "--since", since)
        assert not code and out == "the night\n"
    assert all(abs(s - 7200) < 60 for s in asked) and len(asked) == 2


def test_json_of_each_command_is_the_data(world, monkeypatch, capsys):
    from diane import read
    pairs = [(("status", "--json"), read.status()), (("last", "--json"), read.looks()),
             (("last", "2", "--camera", "gate", "--real", "--json"), read.looks("gate", None, True, 2)),
             (("episodes", "--json"), read.episodes()),
             (("episodes", "--since", "-3d", "--family", "real", "--json"), read.episodes(since="-3d", family="real")),
             (("episode", str(world["e1"]), "--json"), read.episode(world["e1"])),
             (("policy", "--json"), read.policy()), (("policy", "gate", "--json"), read.policy("gate"))]
    for args, want in pairs:
        out, code = run_cli(monkeypatch, capsys, *args)
        got = json.loads(out)
        for r in (got, want):               # (moments of "now" differ by the time between the two)
            r.pop("to", None)
            if "--since" in args:
                r.pop("from", None)
        assert code == 0 and got == want, args
    out, code = run_cli(monkeypatch, capsys, "rules", "--json")
    want = read.rules()
    want.pop("text")
    assert json.loads(out) == want
    out, code = run_cli(monkeypatch, capsys, "episode", "999", "--json")
    assert code == 1 and json.loads(out)["error"] == "not_found"
    out, code = run_cli(monkeypatch, capsys, "episodes", "--day", "x", "--json")
    assert code == 2 and json.loads(out)["error"] == "bad_parameter"


def test_the_text_of_the_old_commands_is_as_before(world, monkeypatch, capsys):
    from diane import config
    from diane.operator import MESSAGE_RULE, VERIFY_SYSTEM
    from diane.policy import site_orders
    from diane.cli import DECIDE_SYNTAX

    def hms(t):
        return time.strftime('%m-%d %H:%M:%S', time.localtime(t))
    out, _ = run_cli(monkeypatch, capsys, "last")
    t = world["t"]
    assert out == (f"{world['v1']:>6} {hms(t)} {'gate':<18} REAL  s2 c0.90 {'animal':<16} a fox | a fox in the drive\n"
                   f"{world['v2']:>6} {hms(t + 60)} {'gate':<18} REAL  s2 c0.80 {'animal':<16} a fox | still there\n"
                   f"{world['v3']:>6} {hms(t + 1000)} {'pond':<18} false s0 c0.70 {'weather':<16} rain | drops on the lens\n")
    out2, _ = run_cli(monkeypatch, capsys, "last", "--camera", "pond")
    assert out2 == out.splitlines(keepends=True)[2]
    out, _ = run_cli(monkeypatch, capsys, "status")
    assert out == ("events today: {'dropped by the free filter': 1, 'counted (an episode goes on)': 1, 'looked at': 3}\n"
                   f"  {'gate':<20} looked {2:>4}  real {2:>4}\n  {'pond':<20} looked {1:>4}  real {0:>4}\n"
                   f"incidents today: 1; spent today $0.2500 of $5.00\nwatched: all cameras\n")
    out, _ = run_cli(monkeypatch, capsys, "rules")
    assert out == "\n\n".join([VERIFY_SYSTEM.strip(), MESSAGE_RULE.strip(), site_orders().strip(),
                               "In Diane's session, the second look's answer is given with: " + DECIDE_SYNTAX]) + "\n"
    out, _ = run_cli(monkeypatch, capsys, "policy")
    assert out == json.dumps(json.loads((config.DATA / "policy.json").read_text()), indent=2, ensure_ascii=False) + "\n"


def test_episodes_and_episode_as_text(world, monkeypatch, capsys):
    out, code = run_cli(monkeypatch, capsys, "episodes")
    lines = out.splitlines()
    assert code == 0 and len(lines) == 2 and lines[0].startswith(f"ep{world['e1']}")
    assert "gate" in lines[0] and "verified" in lines[0] and "a fox crossed | A fox crossed the drive." in lines[0]
    assert "open" in lines[1] and "rain" in lines[1]
    out, code = run_cli(monkeypatch, capsys, "episode", str(world["e1"]))
    assert code == 0 and f"picture: {world['sheet']}" in out and "second look: confirmed s2 a fox" in out
    out, code = run_cli(monkeypatch, capsys, "episode", "999")
    assert code == "There is no episode 999."


def test_ask_and_review_without_a_model_say_so_in_one_line(data, monkeypatch, capsys):
    """With the operator's provider "none" and no [models.chat], `diane ask` ended in a traceback (12-19): one line
    that names the setting, exit code 1 (sys.exit with a text)."""
    from diane import config
    data.mkdir(parents=True, exist_ok=True)
    (data / "diane.toml").write_text('[models.operator]\nprovider = "none"\n', encoding="utf-8")
    out, code = run_cli(monkeypatch, capsys, "ask", "what is at the gate?")
    assert out == "" and isinstance(code, str) and "\n" not in code
    assert "needs a chat model" in code and "[models.chat] is not set" in code and 'provider "none"' in code
    out, code = run_cli(monkeypatch, capsys, "review", "gate")
    assert out == "" and isinstance(code, str) and "needs an operator model" in code and "[models.operator]" in code
    (data / "diane.toml").write_text('[models.operator]\nprovider = "none"\n[models.chat]\nprovider = "none"\n',
                                     encoding="utf-8")
    config.reload()
    out, code = run_cli(monkeypatch, capsys, "ask", "what is at the gate?")
    assert '[models.chat] has provider "none"' in code


def test_ask_whose_model_gives_no_answer_says_so_in_one_line(data, monkeypatch, capsys):
    """A fresh agent's check over ssh on a Mac whose keychain was locked ended in a traceback (12-19); the provider's
    own words are the answer to "why"."""
    from diane import chat, config, llm
    data.mkdir(parents=True, exist_ok=True)
    (data / "diane.toml").write_text('[models.operator]\nprovider = "claude-code"\nmodel = "claude-opus-5-5"\n',
                                     encoding="utf-8")
    config.reload()

    def answer(self, q):
        raise llm.AskError("claude-code: Not logged in · Please run /login")
    monkeypatch.setattr(chat.Asker, "answer", answer)
    out, code = run_cli(monkeypatch, capsys, "ask", "what is at the gate?")
    assert out == "" and isinstance(code, str) and "\n" not in code
    assert code == "diane ask: the chat's model gave no answer: claude-code: Not logged in · Please run /login"


# ---------------------------------------------------------------------- the MCP server

def meta(version=MODERN):
    return {"io.modelcontextprotocol/protocolVersion": version, "io.modelcontextprotocol/clientCapabilities": {}}


def ask(msg, state=None):
    from diane import mcp
    return mcp.answer(msg, state or mcp.State())


def call(name, args=None, rid=5, version=None, state=None):
    params = {"name": name, "arguments": args or {}}
    if version:
        params["_meta"] = meta(version)
    status, r = ask({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": params}, state)
    return r["result"]


def test_legacy_handshake_then_list_then_call(world):
    from diane import mcp
    st = mcp.State()
    _, r = ask({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, st)
    assert r["result"]["protocolVersion"] == "2025-06-18" and r["result"]["serverInfo"]["name"] == "diane"
    assert "Sara" in r["result"]["instructions"] and "sara look" in r["result"]["instructions"]
    assert ask({"jsonrpc": "2.0", "method": "notifications/initialized"}, st) == (202, None)
    _, r = ask({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, st)
    tools = r["result"]["tools"]
    assert [t["name"] for t in tools] == ["diane_status", "diane_episodes", "diane_episode", "diane_looks",
                                          "diane_policy", "diane_rules"]
    assert all(t["annotations"]["readOnlyHint"] for t in tools) and "ttlMs" not in r["result"]
    assert sum(len(t["description"]) for t in tools) + len(mcp.INSTRUCTIONS) < 4000
    res = call("diane_episodes", {"family": "real"}, state=st)
    assert res["isError"] is False and [e["id"] for e in res["structuredContent"]["episodes"]] == [world["e1"]]
    assert json.loads(res["content"][0]["text"]) == res["structuredContent"]
    _, r = ask({"jsonrpc": "2.0", "id": 3, "method": "ping"}, st)
    assert r["result"] == {}


def test_the_stateless_shape(world):
    _, r = ask({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta()}})
    assert r["result"]["resultType"] == "complete" and MODERN in r["result"]["supportedVersions"]
    assert r["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "diane"
    _, r = ask({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": meta()}})
    assert r["result"]["ttlMs"] > 0 and len(r["result"]["tools"]) == 6
    res = call("diane_status", version=MODERN)
    assert res["resultType"] == "complete" and res["structuredContent"]["events"]["triaged"] == 3
    status, r = ask({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": meta("1999-01-01")}})
    assert status == 400 and r["error"]["code"] == -32022


def test_bad_requests_and_unknown_tools(world):
    status, r = ask([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
    assert status == 400 and r["error"]["code"] == -32600
    assert ask({"id": 1, "method": "ping"})[1]["error"]["code"] == -32600
    assert ask({"jsonrpc": "2.0", "id": True, "method": "ping"})[1]["error"]["code"] == -32600
    assert ask({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})[1]["error"]["code"] == -32601
    _, r = ask({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "sara_look"}})
    assert r["error"]["code"] == -32602 and "diane_status" in r["error"]["message"]
    _, r = ask({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "diane_status", "arguments": [1]}})
    assert r["error"]["code"] == -32602
    for name, args in (("diane_episodes", {"colour": "red"}), ("diane_episodes", {"limit": "many"}),
                       ("diane_episode", {}), ("diane_looks", {"real_only": "yes"}), ("diane_episodes", {"limit": 0})):
        res = call(name, args)
        assert res["isError"] is True and res["structuredContent"]["error"] == "bad_parameter", (name, args)
    assert call("diane_looks", {"since": world["t"]})["isError"] is False     # a reply's `t` as a number
    res = call("diane_episode", {"id": 999})
    assert res["isError"] is True and res["structuredContent"]["error"] == "not_found"


def test_an_episode_comes_with_its_picture(world, data):
    from diane import mcp
    res = call("diane_episode", {"id": world["e1"]})
    image, text = res["content"]
    assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
    assert base64.b64decode(image["data"]) == Path(world["sheet"]).read_bytes()
    assert json.loads(text["text"])["picture"] == world["sheet"]
    res = call("diane_episode", {"id": world["e3"]})              # its picture is gone
    assert [c["type"] for c in res["content"]] == ["text"] and "No picture" in res["structuredContent"]["notes"][-1]
    jpeg(Path(world["sheet"]), size=(1200, 900), noise=True)       # larger than an image block
    assert Path(world["sheet"]).stat().st_size > mcp.IMAGE_BYTES
    res = call("diane_episode", {"id": world["e1"]})
    assert [c["type"] for c in res["content"]] == ["text"] and "larger than" in res["structuredContent"]["notes"][-1]


def test_rules_as_a_tool_is_its_text(world):
    from diane import read
    res = call("diane_rules")
    assert res["content"][0]["text"] == read.rules()["text"] and "text" not in res["structuredContent"]


def test_the_loop_answers_line_by_line_and_says_what_is_not_json(world):
    from diane import mcp
    lines = [b'{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}\n', b"\n", b"not json\n",
             b'{"jsonrpc": "2.0", "method": "notifications/initialized"}\n',
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "diane_looks", "arguments": {"limit": 1}}}).encode() + b"\n"]
    out = io.BytesIO()
    mcp.stdio_loop(io.BytesIO(b"".join(lines)), out)
    got = [json.loads(x) for x in out.getvalue().decode("utf-8").splitlines()]
    assert [g.get("id") for g in got] == [1, None, 2] and got[1]["error"]["code"] == -32700
    assert got[2]["result"]["structuredContent"]["looks"][0]["id"] == world["v3"]


def test_the_server_as_a_process_over_pipes(world, data, own_home):
    before = tree(data)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "DIANE_DATA": str(data), "PYTHONIOENCODING": "cp1252"}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "diane_episode",
                                                                            "arguments": {"id": world["e1"]}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "diane_policy",
                                                                            "arguments": {"camera": "gate"}}}]
    p = subprocess.run([sys.executable, "-m", "diane", "mcp"], input="".join(json.dumps(m) + "\n" for m in msgs).encode(),
                       capture_output=True, env=env, timeout=60, cwd=str(own_home))
    assert p.returncode == 0, p.stderr.decode()
    got = [json.loads(x) for x in p.stdout.decode("utf-8").splitlines()]     # nothing but messages, in UTF-8
    assert [g["id"] for g in got] == [1, 2, 3, 4]
    assert got[2]["result"]["content"][0]["type"] == "image"
    assert got[3]["result"]["structuredContent"]["owner_notes"][0]["text"] == "a lamp by the door"
    assert b"tools/call diane_episode  ok" in p.stderr
    assert tree(data) == before
    p = subprocess.run([sys.executable, "-m", "diane", "mcp", "--help"], capture_output=True, env=env, timeout=60)
    assert p.returncode == 0 and b"claude mcp add diane" in p.stdout


def test_a_lock_held_for_an_instant_does_not_stop_diane_from_starting(tmp_path, monkeypatch):
    """A reader that asks whether Diane runs holds the lock for an instant on macOS and Windows: `diane run`
    asks for half a second before it says another Diane runs, and a lock that stays held is still refused."""
    import threading
    from diane import config
    monkeypatch.setattr(config, "DATA", tmp_path)
    first = config.hold("run.lock")
    assert first is not None
    threading.Timer(0.15, first.close).start()               # given back while the second asks
    second = config.hold("run.lock")
    assert second is not None
    t0 = time.monotonic()
    assert config.hold("run.lock") is None                   # held for good: refused, after the half second
    assert 0.3 < time.monotonic() - t0 < 3
    second.close()


def test_a_file_named_jpg_that_is_no_jpeg_is_not_sent(tmp_path):
    from diane import mcp
    p = tmp_path / "x.jpg"
    p.write_bytes(b"not a picture")
    block, note = mcp.jpeg(str(p))
    assert block is None and "not a JPEG" in note


def test_a_time_ago_after_since_is_one_argument_on_every_python():
    """argparse before Python 3.14 refuses `--since -2h` (a value that begins with `-`): the line is joined first."""
    from diane import cli
    assert cli.time_values(["episodes", "--since", "-2h", "--json"]) == ["episodes", "--since=-2h", "--json"]
    assert cli.time_values(["last", "--since", "-30m"]) == ["last", "--since=-30m"]
    assert cli.time_values(["last", "--since", "14:03", "--real"]) == ["last", "--since", "14:03", "--real"]
    assert cli.time_values(["episodes", "--since", "--json"]) == ["episodes", "--since", "--json"]
    assert cli.time_values(["morning", "--since"]) == ["morning", "--since"]
