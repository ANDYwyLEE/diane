"""Diane's mind (diane/mind.py) without tmux or Claude Code: the input box read from a screen, a line typed the way
a person would, the second looks it takes and the one-shot question when it does not answer."""
import json
import subprocess
import time
from pathlib import Path

import pytest

RULE = "\x1b[38;5;244m" + "─" * 60 + "\x1b[39m"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    return tmp_path


def screen(box: str, above: str = "some answer") -> str:
    return "\n".join([above, "", RULE, box, RULE, "  ⏵⏵ auto mode on"])


def test_the_input_box_is_read_from_the_screen():
    from diane.mind import parse_box
    assert parse_box(screen("\x1b[38;5;246m❯\xa0\x1b[39m")) == ""                      # empty
    assert parse_box(screen("❯\xa0\x1b[2mTry \"how does it work\"\x1b[22m")) == ""   # a dim placeholder
    assert parse_box(screen("❯ [Camera lounge 04:36] a second look")) == "[Cameralounge04:36]asecondlook"
    assert parse_box(screen("❯ [Pasted text #1 +2 lines]")) == "[Pastedtext#1+2lines]"
    assert parse_box("Do you trust the files in this folder?\n 1. Yes, proceed") is None   # a dialog: no box


class FakeTmux:
    """A pane whose box shows what was typed, until an Enter submits it (or does not, `swallow` times)."""

    def __init__(self, draft: str = "", swallow: int = 0, running: bool = True):
        self.draft, self.swallow, self.running, self.sent = draft, swallow, running, []

    def __call__(self, argv, **kw):
        args = argv[3:]                                  # after: tmux -L <name>
        out = ""
        if args[0] == "display-message":
            out = "claude\n" if self.running else ""
        elif args[0] == "capture-pane":
            out = screen("❯\xa0" + self.draft)
        elif args[0] == "send-keys" and "-l" in args:
            self.draft += args[-1]
        elif args[0] == "send-keys" and args[-1] == "Enter":
            if self.swallow:
                self.swallow -= 1
            else:
                self.sent.append(self.draft)
                self.draft = ""
        return subprocess.CompletedProcess(argv, 0 if self.running or args[0] != "display-message" else 1, out, "")


def mind_with(fake, monkeypatch):
    from diane import config, mind
    s = config.Settings()
    m = mind.Mind(s, run=fake, sleep=lambda _: None)
    return m


def test_a_line_is_typed_only_into_an_empty_box_and_entered_on_its_own(monkeypatch):
    fake = FakeTmux()
    m = mind_with(fake, monkeypatch)
    assert m.type_line("[Telegram - owner] bonjour") == "submitted" and fake.sent == ["[Telegram - owner] bonjour"]
    fake = FakeTmux(swallow=1)                           # the first Enter folded into the paste: one more
    assert mind_with(fake, monkeypatch).type_line("[Diane] hello") == "submitted" and fake.sent == ["[Diane] hello"]
    fake = FakeTmux(draft="the owner is typing")
    assert mind_with(fake, monkeypatch).type_line("[Diane] hello") == "busy" and not fake.sent
    assert mind_with(FakeTmux(running=False), monkeypatch).type_line("[Diane] x") == "gone"


def test_submit_is_refused_when_the_mind_does_not_run(monkeypatch):
    assert mind_with(FakeTmux(running=False), monkeypatch).submit("[Diane] x") is False


def test_lines_are_one_safe_line():
    from diane import mind
    assert mind.one_line("a\nb\t c\x07") == "a b c"
    line = mind.telegram_line("Marie (marie, réception)", "Le chat est où ?\nmerci", "events", mention=True)
    assert line == "[Telegram - Marie (marie, réception) @events, mention=y] Le chat est où ? merci"
    assert mind.telegram_line("owner", "regarde", kind="Image 1", files=["/p/a.jpg"]) == \
        "[Telegram(Image 1) - owner] regarde — files: /p/a.jpg"
    row = {"t_from": time.mktime((2026, 12, 18, 4, 36, 12, 0, 0, -1)), "camera": "lounge", "id": 1259,
           "what": "person", "severity": 3, "label": "새벽 라운지 소파에 사람"}
    assert mind.camera_line(row) == ("[Camera lounge 04:36:12 · look 1259] a second look: the first look says person, "
                                     "s3, «새벽 라운지 소파에 사람» → case 1259")


def test_a_group_hears_from_the_mind_only_soon_after_a_question_there():
    from diane import mind
    now = 1797580000.0
    assert not mind.may_answer("events", now)
    mind.asked("events", now)
    assert mind.may_answer("events", now + 60) and not mind.may_answer("events", now + mind.ANSWER_WINDOW_S + 1)


def test_the_minds_first_notes_and_what_it_is_denied(tmp_path):
    from diane import config, mind
    s = config.Settings()
    s.mind_folder = str(tmp_path / "mind")
    m = mind.Mind(s)
    m.prepare()
    notes = (tmp_path / "mind" / "CLAUDE.md").read_text(encoding="utf-8")
    assert notes.startswith("# Diane") and "diane.py case" not in notes and "D case N" in notes and "{" not in notes
    deny = json.loads((tmp_path / "mind" / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    assert "Read(~/.config/diane/**)" in deny and "Bash(git push:*)" in deny
    assert any(r.startswith("Edit(//") and r.endswith("/diane/**)") for r in deny)
    (tmp_path / "mind" / "CLAUDE.md").write_text("# mine now", encoding="utf-8")
    m.prepare()                                                           # never written over
    assert (tmp_path / "mind" / "CLAUDE.md").read_text(encoding="utf-8") == "# mine now"
    cmd = m.command()
    assert cmd[:5] == ["env", "-u", "ANTHROPIC_API_KEY", "-u", "ANTHROPIC_AUTH_TOKEN"]
    assert "--remote-control" in cmd and cmd[-1].startswith("[Diane]")


def test_the_context_is_read_from_the_transcripts_last_usage(tmp_path, monkeypatch):
    from diane import config, mind
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    s = config.Settings()
    s.mind_folder = str(tmp_path / "m.d")
    m = mind.Mind(s)
    d = tmp_path / ".claude" / "projects" / mind.slug(tmp_path / "m.d")
    d.mkdir(parents=True)
    usage = {"input_tokens": 5, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 250000}
    (d / "x.jsonl").write_text(json.dumps({"type": "assistant", "message": {"usage": usage}}) + "\n" +
                               json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n", encoding="utf-8")
    assert m.context_tokens() == 251005
    sent = []
    m.alive = lambda: True
    m.submit = lambda line: sent.append(line) or True
    assert m.maybe_compact(now=10_000.0) and sent == ["/compact"]
    assert not m.maybe_compact(now=10_000.0 + 60)                        # not again so soon


def test_second_looks_go_to_the_mind_and_fall_back_when_it_does_not_decide(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from diane import config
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
    d.operator = SimpleNamespace(verify=lambda row, info: asked.append(row["id"]) or 99)
    told = []
    d.tell_mind_of = lambda row, iid, waited: told.append((row["id"], iid))
    waiting = {v1: t, v2: t}
    i1 = led.insert("incidents", camera="lounge", verdict_id=v1, confirmed=0, severity=0, label="un chat",
                    created=t + 30)                                       # the mind's `diane.py decide`
    d.mind_answers(waiting, now=t + 31)
    assert after == [(v1, i1)] and waiting == {v2: t} and not asked
    d.mind_answers(waiting, now=t + 91)                                  # severity 3: 90 s at most
    assert asked == [v2] and after[-1] == (v2, 99) and not waiting
    assert told == [(v2, 99)]                                             # the mind hears what went in its name
    led.update("verdicts", v2, severity=2)
    waiting = {v2: t}
    d.mind_answers(waiting, now=t + 91)
    assert waiting == {v2: t}                                             # severity 2 may take its time
    d.mind_answers(waiting, now=t + d.s.mind_answer_s + 1)
    assert asked == [v2, v2] and not waiting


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


def test_a_word_to_the_developer_is_kept_and_announced_by_its_path_alone(tmp_path):
    from diane import config, mind
    s = config.Settings()
    s.mind_folder = str(tmp_path / "mind")
    how, f = mind.to_developer("The cats: a door sensor?\nThe salon door was open all night.", s)
    assert how == "github" and f.parent.name == "outbox" and "salon door" in f.read_text(encoding="utf-8")
    s.mind_developer = "tmux:creator-bot"
    fake = FakeTmux()
    pane = mind.Pane("default", "creator-bot", run=fake, sleep=lambda _: None)
    how, f = mind.to_developer("Please look at look 1259.", s, pane)
    assert how == "submitted" and fake.sent == [f"[Diane → developer] {f}"]
    how, _ = mind.to_developer("again", s, mind.Pane("default", "x", run=FakeTmux(draft="typing"),
                                                     sleep=lambda _: None), wait_s=0)
    assert how == "queued"


def test_a_look_at_an_old_event_marks_the_owners_notes_written_after_it(tmp_path):
    from diane import policy
    (tmp_path / "data").mkdir()
    policy.owner_set("lounge", "A dark shape behind the sofa is a cat.")
    now = time.time()
    assert policy.owner_notes("lounge", now - 86400)[0].endswith("(written after this event)")
    assert not policy.owner_notes("lounge", now + 120)[0].endswith("(written after this event)")
    assert not policy.owner_notes("lounge")[0].endswith(")")


def test_the_owners_word_opens_a_quiet_channel_for_a_while(tmp_path):
    from diane import mind
    (tmp_path / "data").mkdir(exist_ok=True)
    now = time.time()
    assert not mind.may_answer(mind.OWNER_WORD, now, mind.OWNER_WINDOW_S)
    mind.asked(mind.OWNER_WORD, now - 1200)
    assert mind.may_answer(mind.OWNER_WORD, now, mind.OWNER_WINDOW_S)          # 20 min: yes
    assert not mind.may_answer(mind.OWNER_WORD, now)                           # not the question window
    assert not mind.may_answer(mind.OWNER_WORD, now + 700, mind.OWNER_WINDOW_S)  # 31 min: no


def test_the_spinner_says_the_mind_is_working():
    from diane import mind
    rule = "─" * 40
    def screen(status):
        return f"● Earlier answer\n\n{status}\n\n{rule}\n❯ \n{rule}\n  ⏵⏵ auto mode on\n"
    for status, working in [("✶ Wrangling…", True), ("* Wrangling… (2s · ↓ 94 tokens)", True),
                            ("✶ Wrangling… (3s · ↓ 142 tokens · thinking with high effort)", True),
                            ("✻ Baked for 3s · done 4:16 PM", False), ("● I would decide 1259 as a cat…", False)]:
        p = mind.Pane("diane", "diane", run=lambda *a, **k: None)
        p.screen = lambda st=status: screen(st)
        assert p.busy() is working, status


def test_typing_lasts_until_the_answer_or_the_end_of_the_minds_turn(tmp_path):
    import os
    from diane import mind
    (tmp_path / "data").mkdir(exist_ok=True)
    now = time.time()
    for chat, age in (("111", 3), ("222", 30), ("333", 400)):
        mind.typing_start(chat)
        f = tmp_path / "data" / "typing" / chat
        os.utime(f, (now - age, now - age))
    assert mind.typing_chats(lambda: True, now) == ["111", "222"]       # working: both; 400 s: gone
    assert mind.typing_chats(lambda: False, now) == ["111"]             # her turn ended: only the fresh one
    mind.typing_stop("111")                                             # `diane.py say` answered
    assert mind.typing_chats(lambda: False, now) == []


def test_a_groups_message_not_meant_for_diane_is_overheard_by_the_mind(tmp_path):
    from types import SimpleNamespace
    from diane import chat, mind
    (tmp_path / "data").mkdir(exist_ok=True)
    lines = []
    lst = chat.Listener.__new__(chat.Listener)
    lst.mind = SimpleNamespace(submit=lambda line: lines.append(line) or True)
    lst.owners, lst.me = set(), {"id": 1, "username": "dianebot"}
    lst.channels = [SimpleNamespace(name="events", chat="-100")]
    lst.attachments = lambda m, q: None
    lst.language_of = lambda *a: "fr"
    m = {"chat": {"id": -100, "type": "supergroup"}, "from": {"id": 7}, "text": "Je nettoie les caméras demain"}
    lst.overheard("-100", m, m["text"])
    assert lines == ["[Telegram - a member of the group @events, mention=n] Je nettoie les caméras demain"]
    assert not (tmp_path / "data" / "typing").exists()                     # no "typing..." for what was overheard
    assert mind.may_answer("events")                                       # but she may answer it, by context


def test_the_owners_word_in_the_console_is_found_in_the_transcript(tmp_path, monkeypatch):
    import json as _json
    from diane import config, mind
    monkeypatch.setattr(mind.Path, "home", lambda: tmp_path)
    s = config.Settings()
    s.mind_folder = str(tmp_path / "mind")
    m = mind.Mind(s, run=lambda *a, **k: None)
    d = tmp_path / ".claude" / "projects" / mind.slug(m.folder)
    d.mkdir(parents=True)
    rows = [{"type": "user", "timestamp": "2026-12-18T15:26:29.000Z", "message": {"content": "앞으로 콘솔에서는 한글로"}},
            {"type": "user", "timestamp": "2026-12-18T15:30:00.000Z", "message": {"content": "[Developer] hello"}},
            {"type": "user", "timestamp": "2026-12-18T15:31:00.000Z", "message": {"content": [
                {"type": "tool_result", "content": "x"}]}},
            {"type": "user", "timestamp": "2026-12-18T15:32:00.000Z", "message": {"content": "/compact"}}]
    (d / "a.jsonl").write_text("\n".join(_json.dumps(r) for r in rows), encoding="utf-8")
    assert m.console_word() == 1797607589.0


def test_claude_code_named_by_its_version_is_alive_and_first_run_screens_are_passed(monkeypatch):
    from diane import mind
    class T(FakeTmux):
        def __init__(self, command, screens):
            super().__init__()
            self.command, self.screens, self.keys = command, list(screens), []
        def __call__(self, argv, **kw):
            args = argv[3:]
            if args[:2] == ["display-message", "-p"]:
                return subprocess.CompletedProcess(argv, 0, self.command + "\n", "")
            if args[:1] == ["capture-pane"]:
                return subprocess.CompletedProcess(argv, 0, self.screens.pop(0) if len(self.screens) > 1
                                                   else self.screens[0], "")
            if args[:1] == ["send-keys"]:
                self.keys.append(args[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")
    rule = "─" * 40
    p = mind.Pane("diane", "diane", run=T("2.1.351", []))
    assert p.alive()                                                     # macOS: tmux names the versioned binary
    assert not mind.Pane("diane", "diane", run=T("zsh", [])).alive()
    screens = [" Let's get started.\n Choose the text style that looks best with your terminal\n ❯ ✔ Auto\n",
               " Security notes:\n 1. Claude can make mistakes.\n Press Enter to continue\n",
               f"● ready\n{rule}\n❯ \n{rule}\n"]
    fake = T("claude", screens)
    from diane import config
    s = config.Settings()
    m = mind.Mind(s, run=fake, sleep=lambda _: None)
    m.alive = lambda: fake.screens == [screens[-1]]                       # up once the box shows
    m.prepare = lambda: None
    monkeypatch.setattr(mind, "find_tool", lambda name: "/usr/bin/" + name.split("/")[-1])
    assert m.start(wait_s=30) == "started" and fake.keys == ["Enter", "Enter"]
