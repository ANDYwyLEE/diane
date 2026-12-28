"""Diane's session (diane/session.py) without Claude Code: its host fed and read through a stand-in that speaks
stream-json (tests/fake_claude.py), the lines it is handed, the second looks it takes and the one-shot question
when it does not answer."""
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    return tmp_path


def settings(tmp_path):
    from diane import config
    s = config.Settings()
    s.session_folder = str(tmp_path / "session")
    s.session_command = [sys.executable, str(FAKE)]
    return s


def until(cond, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_the_host_hands_lines_to_claude_code_and_keeps_its_state_and_log(tmp_path, monkeypatch):
    from diane import session
    heard = tmp_path / "heard.txt"
    monkeypatch.setenv("FAKE_CLAUDE_HEARD", str(heard))
    se = session.Session(settings(tmp_path))
    assert not se.alive() and not se.submit("[Diane] nobody there")          # not running: the one-shot way
    host = session.Host(se)
    code = []
    t = threading.Thread(target=lambda: code.append(host.run()), daemon=True)
    t.start()
    assert until(lambda: se.alive() and se.state().get("session_id") == "fake-session")
    assert until(lambda: not se.busy())                                       # the first words: read your notes
    assert se.submit("[Camera lounge 04:36:12 · look 1259] a second look\nSLEEP 1")
    assert until(se.busy, 5)                                                  # a turn under way: "typing..."
    assert until(lambda: not se.busy(), 10)
    assert se.context_tokens() == 1235                                        # the last answer's usage
    assert se.submit("/compact")
    assert until(lambda: "compacted" in se.screen())
    lines = heard.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("[Diane] You start as Diane's session")
    assert lines[1:] == ["[Camera lounge 04:36:12 · look 1259] a second look SLEEP 1", "/compact"]   # one line
    log = se.screen()
    assert "» [Camera lounge" in log and "⎿ Bash: diane rules" in log and "● ok: [Camera" in log and "✓ 2 s" in log
    assert se.stop(wait_s=20) == "stopped"
    t.join(10)
    assert code == [0] and not se.alive() and se.state()["claude"] is None and se.stop() == "not running"


def test_a_long_text_from_diane_session_send_reaches_claude_code_whole(tmp_path, monkeypatch, capsys):
    """The developer's `diane session send` is not cut (it was, past 1,500 characters, without a word)."""
    from diane import cli, config, session
    heard = tmp_path / "heard.txt"
    monkeypatch.setenv("FAKE_CLAUDE_HEARD", str(heard))
    s = settings(tmp_path)
    monkeypatch.setattr(config, "_current", [s])
    se = session.Session(s)
    host = session.Host(se)
    t = threading.Thread(target=host.run, daemon=True)
    t.start()
    assert until(lambda: se.alive() and not se.busy())
    text = "[Developer] " + " ".join(f"word{i}" for i in range(1000)) + " END"       # about 9,000 characters
    monkeypatch.setattr(sys, "argv", ["diane", "session", "send", text])
    cli.main()
    assert capsys.readouterr().out.strip() == "sent"
    assert until(lambda: heard.exists() and "END" in heard.read_text(encoding="utf-8"), 10)
    assert heard.read_text(encoding="utf-8").splitlines()[-1] == text
    assert se.stop(wait_s=20) == "stopped"
    t.join(10)


def test_the_host_ends_when_claude_code_does(tmp_path):
    from diane import session
    se = session.Session(settings(tmp_path))
    host = session.Host(se)
    code = []
    t = threading.Thread(target=lambda: code.append(host.run()), daemon=True)
    t.start()
    assert until(se.alive)
    se.submit("[Diane] EXIT 3")
    t.join(15)
    assert code == [1] and not se.alive() and se.state()["exit"] == 3        # a service starts a fresh one
    assert "Claude Code exited with 3" in se.screen()


def test_start_puts_the_host_in_the_background_and_stop_ends_it(tmp_path, monkeypatch):
    from diane import session
    s = settings(tmp_path)
    toml = tmp_path / "diane.toml"
    toml.write_text(f"[session]\nenabled = true\nfolder = {json.dumps(s.session_folder)}\n"
                    f"command = {json.dumps(s.session_command)}\n", encoding="utf-8")
    monkeypatch.setenv("DIANE_CONFIG", str(toml))
    se = session.Session(s)
    assert se.start(wait_s=30) == "started"
    try:
        assert se.start() == "running" and se.submit("[Diane] hello")
        assert until(lambda: "● ok: [Diane] hello" in se.screen())
    finally:
        assert se.stop(wait_s=30) == "stopped"


def test_claude_code_is_run_in_print_mode_with_the_owners_subscription(tmp_path, monkeypatch):
    from diane import config, session
    s = config.Settings()
    s.session_folder = str(tmp_path / "session")
    se = session.Session(s)
    monkeypatch.setattr(session, "find_tool", lambda name: "/opt/claude/bin/claude")
    cmd = se.command()
    assert cmd[0] == "/opt/claude/bin/claude" and cmd[1:7] == ["-p", "--input-format", "stream-json",
                                                             "--output-format", "stream-json", "--verbose"]
    assert "auto" in cmd and "--strict-mcp-config" in cmd and cmd[-2:] == ["--effort", "high"]
    for k, v in (("ANTHROPIC_API_KEY", "k"), ("CLAUDECODE", "1"), ("CLAUDE_CODE_SESSION_ID", "x"),
                 ("CLAUDE_CODE_MESSAGING_SOCKET", "/s"), ("CLAUDE_CODE_USE_BEDROCK", "1")):
        monkeypatch.setenv(k, v)
    env = se.env()
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDECODE" not in env and "CLAUDE_CODE_SESSION_ID" not in env
    assert "CLAUDE_CODE_MESSAGING_SOCKET" not in env and env["CLAUDE_CODE_USE_BEDROCK"] == "1"
    assert env["PATH"].split(os.pathsep)[0] == str(Path("/opt/claude/bin")) and env["DISABLE_AUTOUPDATER"] == "1"


def test_lines_are_one_safe_line():
    from diane import session
    assert session.one_line("a\nb\t c\x07") == "a b c"
    line = session.telegram_line("Marie (marie, réception)", "Le chat est où ?\nmerci", "events", mention=True)
    assert line == "[Telegram - Marie (marie, réception) @events, mention=y] Le chat est où ? merci"
    assert session.telegram_line("owner", "regarde", kind="Image 1", files=["/p/a.jpg"]) == \
        "[Telegram(Image 1) - owner] regarde — files: /p/a.jpg"
    row = {"t_from": time.mktime((2026, 12, 18, 4, 36, 12, 0, 0, -1)), "camera": "lounge", "id": 1259,
           "what": "person", "severity": 3, "label": "새벽 라운지 소파에 사람"}
    assert session.camera_line(row) == ("[Camera lounge 04:36:12 · look 1259] a second look: the first look says "
                                        "person, s3, «새벽 라운지 소파에 사람» → case 1259")


def test_a_group_hears_from_the_session_only_soon_after_a_question_there():
    from diane import session
    now = 1797580000.0
    assert not session.may_answer("events", now)
    session.asked("events", now)
    assert session.may_answer("events", now + 60) and not session.may_answer("events",
                                                                              now + session.ANSWER_WINDOW_S + 1)


def test_the_sessions_first_notes_and_what_it_is_denied(tmp_path):
    from diane import session
    s = settings(tmp_path)
    s.sara_ini = str(tmp_path / "sara" / "cameras.ini")
    se = session.Session(s)
    se.prepare()
    notes = (tmp_path / "session" / "CLAUDE.md").read_text(encoding="utf-8")
    assert notes.startswith("# Diane") and "diane.py case" not in notes and "D case N" in notes and "{" not in notes
    skill = notes.split("**Read `")[1].split("`")[0]                       # the guide with every command is there
    assert skill.endswith("skills/diane-operator/SKILL.md") and Path(skill).is_file()
    d = notes.split("(D = `")[1].split("`")[0]
    assert (d.rsplit("/", 1)[-1] in ("diane", "diane.exe") or d.endswith(" -m diane")) and "\\" not in d  # every shell
    deny = json.loads((tmp_path / "session" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    deny = deny["permissions"]["deny"]
    assert "Read(~/.config/diane/**)" in deny and "Bash(git push:*)" in deny
    assert any(r.startswith("Edit(//") and r.endswith("/src/**)") for r in deny)
    assert any(r.endswith("/pyproject.toml)") for r in deny)
    ini = session.rule_path(tmp_path / "sara" / "cameras.ini")             # Sara's camera passwords, its copies
    assert f"Read({ini}*)" in deny and f"Read({ini[:-len('cameras.ini')]}backups/**)" in deny
    (tmp_path / "session" / "CLAUDE.md").write_text("# mine now", encoding="utf-8")
    se.prepare()                                                           # never written over
    assert (tmp_path / "session" / "CLAUDE.md").read_text(encoding="utf-8") == "# mine now"
    assert session.rule_path(Path("/home/a/diane/diane")) == "//home/a/diane/diane"
    assert session.rule_path("C:\\Users\\a\\diane\\diane") == "//c/Users/a/diane/diane"


def test_the_old_mind_settings_are_read_as_the_sessions(tmp_path, caplog):
    from diane import config
    toml = tmp_path / "diane.toml"
    toml.write_text('[mind]\nenabled = true\nsession = "diane"\nremote_control = true\nanswer_seconds = 200\n'
                    'developer = "tmux:creator-bot"\n', encoding="utf-8")
    s = config.Settings.load(toml)
    assert s.session and s.session_answer_s == 200 and s.session_developer == "tmux:creator-bot"
    said = caplog.text
    assert "[mind] is now [session]" in said and "remote_control is no longer read" in said
    assert "is not a setting" not in said


def test_the_context_says_when_to_compact(tmp_path):
    from diane import session
    se = session.Session(settings(tmp_path))
    se.run_dir.mkdir(parents=True)
    (se.run_dir / session.STATE).write_text(json.dumps({"claude": 1, "beat": time.time(), "context": 251005}),
                                            encoding="utf-8")
    assert se.context_tokens() == 251005 and se.alive()
    assert se.maybe_compact(now=10_000.0)
    assert [f.read_text(encoding="utf-8") for f in (se.run_dir / session.INBOX).glob("*.line")] == ["/compact"]
    assert not se.maybe_compact(now=10_000.0 + 60)                        # not again so soon
    (se.run_dir / session.STATE).write_text(json.dumps({"claude": 1, "beat": time.time() - 60}), encoding="utf-8")
    assert not se.alive() and not se.submit("[Diane] x")                  # a stale state: no host runs


def test_second_looks_go_to_the_session_and_fall_back_when_it_does_not_decide(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from diane import asks, config
    from diane.ledger import Ledger
    from diane.watch import Diane
    led = Ledger(tmp_path / "l.sqlite3")
    t = time.time()
    v1 = led.insert("verdicts", event_id=1, camera="lounge", model="m", real=1, what="person", severity=3,
                    t_from=t, t_to=t + 5, created=t)
    v2 = led.insert("verdicts", event_id=2, camera="lounge", model="m", real=1, what="person", severity=3,
                    t_from=t, t_to=t + 5, created=t)
    d = Diane.__new__(Diane)
    d.ledger, d.s = led, config.Settings()
    after, asked = [], []
    d.after_second_look = lambda row, iid: after.append((row["id"], iid))
    d.info = lambda cam: {}

    def verify(row, info, ask):                                           # the operator's model
        asked.append(row["id"])
        aid, token, by = ask
        return asks.answer_look(led, aid, token, by, dict(camera="lounge", verdict_id=row["id"], confirmed=1,
                                                          severity=2, label="x", created=time.time()), {"what": "x"})
    d.operator = SimpleNamespace(verify=verify)
    told = []
    d.tell_session_of = lambda row, iid, waited: told.append((row["id"], iid))
    a1, a2 = (asks.open_(led, "look", asks.key_look(v), look=v)[0] for v in (v1, v2))
    for a, v in ((a1, v1), (a2, v2)):
        asks.set_due(led, a, t + d.answer_s(led.q("SELECT * FROM verdicts WHERE id=?", (v,))[0]), woke=t)
    token = asks.claim(led, a1, "operator")                               # the session's `diane decide`
    i1 = asks.answer_look(led, a1, token, "the operator", dict(camera="lounge", verdict_id=v1, confirmed=0,
                                                              severity=0, label="un chat", created=t + 30), {})
    d.session_answers(now=t + 31)
    assert after == [(v1, i1)] and not asked
    d.session_answers(now=t + 91)                                         # severity 3: 90 s at most
    i2 = led.second_look(v2)["id"]
    assert asked == [v2] and after[-1] == (v2, i2)
    assert told == [(v2, i2)]                                             # it hears what went in its name
    d.session_answers(now=t + 200)
    assert asked == [v2] and len(after) == 2                              # once each, however often it looks
    v3 = led.insert("verdicts", event_id=3, camera="lounge", model="m", real=1, what="person", severity=2,
                    t_from=t, t_to=t + 5, created=t)
    a3 = asks.open_(led, "look", asks.key_look(v3), look=v3)[0]
    asks.set_due(led, a3, t + d.answer_s(led.q("SELECT * FROM verdicts WHERE id=?", (v3,))[0]), woke=t)
    d.session_answers(now=t + 91)
    assert asked == [v2]                                                  # severity 2 may take its time
    d.session_answers(now=t + d.s.session_answer_s + 1)
    assert asked == [v2, v3]


def test_record_keeps_a_second_look_whoever_gave_it(tmp_path):
    from diane import config
    from diane.ledger import Ledger
    from diane.operator import Operator, Verification
    from diane.policy import Policy
    led = Ledger(tmp_path / "l.sqlite3")
    vid = led.insert("verdicts", event_id=1, camera="lounge", model="m", real=1, what="person", severity=3,
                     t_from=1.0, t_to=2.0, sheet="/p/s.jpg", zoom="/p/z.jpg", created=1.0)
    op = Operator(None, config.Settings(), led, Policy())
    out = Verification(confirmed=False, severity=5, label="un chat", ongoing=False, notify_now=False,
                       report="r", message="", best_picture="around")
    iid = op.record(led.q("SELECT * FROM verdicts WHERE id=?", (vid,))[0], out,
                    {"sheet": "/p/s.jpg", "zoom": "/p/z.jpg", "around": "/p/a.jpg", "now": None})
    inc = led.q("SELECT * FROM incidents WHERE id=?", (iid,))[0]
    assert inc["severity"] == 3 and json.loads(inc["pictures"])["best"] == "/p/a.jpg"


def test_a_word_to_the_developer_is_kept_in_the_outbox(tmp_path):
    from diane import session
    s = settings(tmp_path)
    how, f = session.to_developer("The cats: a door sensor?\nThe salon door was open all night.", s)
    assert how == "github" and f.parent.name == "outbox" and "salon door" in f.read_text(encoding="utf-8")
    s.session_developer = "creator-bot"                                   # a developer reads the outbox here
    how, f2 = session.to_developer("Please look at look 1259.", s)
    assert how == "kept" and f2.parent == f.parent


def test_a_look_at_an_old_event_marks_the_owners_notes_written_after_it(tmp_path):
    from diane import policy
    (tmp_path / "data").mkdir()
    policy.owner_set("lounge", "A dark shape behind the sofa is a cat.")
    now = time.time()
    assert policy.owner_notes("lounge", now - 86400)[0].endswith("(written after this event)")
    assert not policy.owner_notes("lounge", now + 120)[0].endswith("(written after this event)")
    assert not policy.owner_notes("lounge")[0].endswith(")")


def test_the_owners_word_opens_a_quiet_channel_for_a_while(tmp_path):
    from diane import session
    (tmp_path / "data").mkdir(exist_ok=True)
    now = time.time()
    w = session.OWNER_WINDOW_S
    assert not session.may_answer(session.OWNER_WORD, now, w)
    session.asked(session.OWNER_WORD, now - 1200)
    assert session.may_answer(session.OWNER_WORD, now, w)                   # 20 min: yes
    assert not session.may_answer(session.OWNER_WORD, now)                  # not the question window
    assert not session.may_answer(session.OWNER_WORD, now + 700, w)         # 31 min: no


def test_typing_lasts_until_the_answer_or_the_end_of_the_sessions_turn(tmp_path):
    from diane import session
    (tmp_path / "data").mkdir(exist_ok=True)
    now = time.time()
    for chat, age in (("111", 3), ("222", 30), ("333", 400)):
        session.typing_start(chat)
        f = tmp_path / "data" / "typing" / chat
        os.utime(f, (now - age, now - age))
    assert session.typing_chats(lambda: True, now) == ["111", "222"]       # working: both; 400 s: gone
    assert session.typing_chats(lambda: False, now) == ["111"]             # its turn ended: only the fresh one
    session.typing_stop("111")                                             # `diane say` answered
    assert session.typing_chats(lambda: False, now) == []


def test_a_groups_message_not_meant_for_diane_is_overheard_by_the_session(tmp_path):
    from types import SimpleNamespace
    from diane import chat, session
    (tmp_path / "data").mkdir(exist_ok=True)
    lines = []
    lst = chat.Listener.__new__(chat.Listener)
    lst.session = SimpleNamespace(submit=lambda line, item=None: lines.append(line) or True)
    lst.owners, lst.me = set(), {"id": 1, "username": "dianebot"}
    lst.channels = [SimpleNamespace(name="events", chat="-100")]
    lst.attachments = lambda m, q: None
    lst.language_of = lambda *a: "fr"
    m = {"chat": {"id": -100, "type": "supergroup"}, "from": {"id": 7}, "text": "Je nettoie les caméras demain"}
    lst.overheard("-100", m, m["text"])
    assert lines == ["[Telegram - a member of the group @events, mention=n] Je nettoie les caméras demain"]
    assert not (tmp_path / "data" / "typing").exists()                     # no "typing..." for what was overheard
    assert session.may_answer("events")                                    # but it may answer it, by context


def test_a_fallback_that_fails_is_asked_again_a_minute_later_and_answered_once(tmp_path):
    """The operator's model fails (a network error): the look is not dropped; asked again after RETRY_S, once."""
    from types import SimpleNamespace
    from diane import asks, config
    from diane.ledger import Ledger
    from diane.watch import Diane
    led = Ledger(tmp_path / "l.sqlite3")
    t = time.time()
    v = led.insert("verdicts", event_id=1, camera="lounge", model="m", real=1, what="person", severity=2,
                   t_from=t, t_to=t + 5, created=t)
    d = Diane.__new__(Diane)
    d.ledger, d.s = led, config.Settings()
    after, tries = [], []
    d.after_second_look = lambda row, iid: after.append((row["id"], iid))
    d.info = lambda cam: {}
    d.tell_session_of = lambda row, iid, waited: None

    def verify(row, info, ask):
        tries.append(time.time())
        if len(tries) == 1:
            raise OSError("the model did not answer")
        aid, token, by = ask
        return asks.answer_look(led, aid, token, by, dict(camera="lounge", verdict_id=row["id"], confirmed=1,
                                                          severity=2, label="x", created=time.time()), {"what": "x"})
    d.operator = SimpleNamespace(verify=verify)
    a = asks.open_(led, "look", asks.key_look(v), look=v)[0]
    asks.set_due(led, a, t, woke=t - 300)
    d.session_answers(now=t + 1)
    r = asks.get(led, a)
    assert len(tries) == 1 and r["done"] is None and r["told"] is None and r["holder"] is None
    assert r["due"] == pytest.approx(t + 1 + asks.RETRY_S)
    d.session_answers(now=t + 2)
    assert len(tries) == 1                                                # not every second
    d.session_answers(now=t + 2 + asks.RETRY_S)
    d.session_answers(now=t + 3 + asks.RETRY_S)
    assert len(tries) == 2 and len(after) == 1 and asks.get(led, a)["answered_by"] == "the operator's model"


def test_session_deny_prints_the_rules_an_operator_folder_takes(tmp_path, monkeypatch, capsys):
    """examples/operator-session.sh writes a missing .claude/settings.json from it: the hosted session's rules."""
    from diane import cli, config
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text(f'[sara]\nini = "{(tmp_path / "s" / "cameras.ini").as_posix()}"\n',
                                            encoding="utf-8")
    config.reload()
    monkeypatch.setattr(sys, "argv", ["diane", "session", "deny"])
    cli.main()
    deny = json.loads(capsys.readouterr().out)["permissions"]["deny"]
    assert "Read(~/.config/diane/**)" in deny and "Bash(sudo:*)" in deny
    assert any(r.startswith("Read(//") and r.endswith("/s/cameras.ini*)") for r in deny)
    (config.DATA / "diane.toml").unlink()
    config.reload()


def test_two_notes_written_in_one_tick_of_the_clock_are_both_kept(tmp_path):
    from diane import policy
    (tmp_path / "data").mkdir()
    for n in range(1, 4):
        policy.owner_set("lounge", f"note {n}")
        os.utime(policy.owner_path(), (1_800_000_000, 1_800_000_000))
        assert len(policy.owner_notes("lounge")) == n


def test_a_note_with_an_end_is_read_until_then_and_by_a_look_at_what_was_before(tmp_path, monkeypatch):
    from diane import observer, policy, read
    (tmp_path / "data").mkdir()
    now = time.time()
    policy.owner_set("lounge", "A cat lives here.")
    policy.owner_set("lounge", "Two cats were let in.", until=now + 3600)
    end = time.strftime("%Y-%m-%d %H:%M", time.localtime(now + 3600))
    assert policy.owner_notes("lounge")[1].endswith(f"Two cats were let in. (holds only until {end})")
    assert read.policy("lounge")["owner_notes"][1]["until"] == end and "until" not in read.policy("lounge")["owner_notes"][0]

    def told(t):
        group = {"t_from": t, "t_to": t + 5, "events": 1, "found_by": {"pictures"}, "peak_ratio": 1, "key_pictures": 1}
        return observer.describe("lounge", {}, group, policy.Policy().camera("lounge"), None, None)[0]["text"]
    assert "let in" in told(now) and "written after" not in told(now - 600)
    clock = time.time
    monkeypatch.setattr(time, "time", lambda: clock() + 7200)
    assert [n.split(": ", 1)[1] for n in policy.owner_notes("lounge")] == ["A cat lives here."]
    assert len(read.policy("lounge")["owner_notes"]) == 1 and read.policy()["cameras"][0]["owner_notes"] == 1
    assert "let in" in told(now) and "let in" not in told(now + 7200), "an event of before its end is judged with it"
    assert len(policy.owner_set("lounge", "The door is shut.")) == 3, "it stays in the list for a week: its number holds"
    monkeypatch.setattr(time, "time", lambda: clock() + 8 * 86400)
    assert [n["text"] for n in policy.owner_set("lounge", "A new sofa.")] == ["A cat lives here.", "The door is shut.",
                                                                             "A new sofa."]


def test_the_note_command_takes_an_end_and_refuses_one_it_cannot_keep(tmp_path, monkeypatch, capsys):
    from diane import cli, policy
    (tmp_path / "data").mkdir()

    def run(*args):
        monkeypatch.setattr("sys.argv", ["diane", "note", *args])
        cli.main()
        return capsys.readouterr().out
    assert run("lounge", "A party", "tonight.", "--until", "2099-12-31 02:00").endswith(
        "A party tonight. (until 2099-12-31 02:00)\n")
    for bad in (["lounge", "x", "--until", "noon"], ["lounge", "x", "--until", "2026-01-01 10:00"],
                ["lounge", "--until", "12:00"]):
        with pytest.raises(SystemExit) as e:
            run(*bad)
        assert "--until" in str(e.value.code)
    assert len(policy.owner_all()["lounge"]) == 1
    policy.owner_all()["lounge"][0]["until"] = "2026-01-01 10:00"
    assert "(over since 2026-01-01 10:00)" in run("lounge")
    policy.owner_all()["lounge"][0]["until"] = "soon"                    # (a hand's slip: a note that cannot end holds)
    assert policy.owner_notes("lounge")
