"""`diane operator setup`, `diane operator status` and `diane service install`: the operator's form set up in one step
(settings, folder, service), then checked; the services on systemd and on launchd. No systemctl, launchctl, tmux or
Claude Code runs here: `run` is a fake service manager that records what would have run."""
import importlib
import json
import os
import plistlib
import sys
import tomllib
from pathlib import Path

import pytest

posix = pytest.mark.skipif(os.name == "nt", reason="systemd's and launchd's service files hold POSIX paths")


@pytest.fixture
def op(tmp_path, monkeypatch):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    config.DATA.mkdir(parents=True)
    (config.DATA / "diane.toml").write_text(
        '# the site\n[watch]\ncamera_gone_after_s = 300\n\n[session]\n# who answers\nroutes = [\n  "second_looks",\n'
        f'  "chat",\n]\nfolder = "{(tmp_path / "session").as_posix()}"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_current", [])
    from diane import operator_setup as o, service, session, wake
    importlib.reload(session)
    importlib.reload(service)
    importlib.reload(o)
    ran = []
    there = {"active": set(), "loaded": set(), "login": True}     # the fake manager's state, by service name or label

    def run(cmd, timeout=60):
        ran.append(cmd)
        out, rc = "", 0
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            out = "active\n" if cmd[3] in there["active"] else "inactive\n"
        elif cmd[:2] == ["launchctl", "print"]:
            if cmd[2].count("/") == 1:
                rc = 0 if there["login"] else 113
            else:
                label = cmd[2].split("/")[-1]
                rc = 0 if label in there["loaded"] else 113
                out = "state = running\n" if label in there["active"] else "state = waiting\n"
        elif cmd[:2] == ["launchctl", "bootstrap"]:
            there["loaded"].add(Path(cmd[3]).stem)
            there["active"].add(Path(cmd[3]).stem)
        elif cmd[:2] == ["launchctl", "bootout"]:
            there["loaded"].discard(cmd[2].split("/")[-1])
            there["active"].discard(cmd[2].split("/")[-1])
        elif cmd[0] == "whoami":
            out = "pc\\owner\n"
        elif cmd[0] == "schtasks":                      # Task Scheduler: tasks by their names, keepers by service
            name = {v: k for k, v in service.TASKS.items()}[cmd[3]]
            if cmd[1] == "/Query":
                rc = 0 if name in there["loaded"] else 1
            elif cmd[1] == "/Create":
                there["loaded"].add(name)
            elif cmd[1] == "/Run" and there["login"]:   # (with nobody logged in it says success and runs nothing)
                there["active"].add(name)
            elif cmd[1] == "/End":
                there["active"].discard(name)
            elif cmd[1] == "/Delete":
                there["loaded"].discard(name)
        return type("R", (), {"returncode": rc, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(o, "run", run)
    monkeypatch.setattr(service, "run", run)
    monkeypatch.setattr(service, "manager", lambda: "systemd")
    monkeypatch.setattr(service, "sleep", lambda s: None)
    monkeypatch.setattr(o, "tmux", lambda: "/usr/bin/tmux")
    monkeypatch.setattr(o, "claude_state", lambda c: ("/usr/bin/claude", True))
    monkeypatch.setattr(o, "WINDOWS", False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(wake, "listening", lambda: True)
    monkeypatch.setattr(o, "waiting_now", lambda: True)
    monkeypatch.setattr(o, "hosted_by_hand", lambda: False)
    monkeypatch.setattr(service, "windows", lambda: False)
    o.ran, o.there, o.service = ran, there, service
    return o


@pytest.fixture
def win(op, monkeypatch):
    from diane import session
    monkeypatch.setattr(op, "WINDOWS", True)
    monkeypatch.setattr(op, "tmux", lambda: None)
    monkeypatch.setattr(op.service, "windows", lambda: True)
    monkeypatch.setattr(op.service, "manager", lambda: "taskscheduler")
    monkeypatch.setattr(op.service, "keeper_runs", lambda name: name in op.there["active"])
    monkeypatch.setattr(session.Session, "alive", lambda self: "diane-session" in op.there["active"])
    return op


def task(o, name):
    return o.service.file(name).read_text(encoding="utf-16")


@pytest.fixture
def mac(op, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(op.service, "manager", lambda: "launchd")
    monkeypatch.delenv("LANG", raising=False)
    return op


def toml(o):
    from diane import config
    return tomllib.loads((config.DATA / "diane.toml").read_text(encoding="utf-8"))


def agent(o, name):
    return plistlib.loads(o.service.file(name).read_bytes())


def test_toml_set_changes_one_table_and_keeps_the_rest():
    from diane.operator_setup import toml_set
    text = '# top\n[a]\nx = 1 # mine\n\n[session]\n# note\nwake = [\n  "a",\n  "b",\n]\nenabled = true\n\n[b]\ny = 2\n'
    new = toml_set(text, "session", {"enabled": False, "listen": True, "wake": None})
    assert new.startswith('# top\n[a]\nx = 1 # mine\n\n[session]\n# note\n')
    got = tomllib.loads(new)
    assert got["session"] == {"enabled": False, "listen": True} and got["a"] == {"x": 1} and got["b"] == {"y": 2}
    assert toml_set("", "session", {"listen": True}) == "[session]\nlisten = true\n"
    kept = "[session]\nenabled = false   # the owner said so, 10:35\n"
    assert toml_set(kept, "session", {"enabled": False}) == kept
    assert tomllib.loads(toml_set(text, "session", {"wake": ["python3", "w.py"]}))["session"]["wake"] == ["python3", "w.py"]


def test_the_console_form_is_set_up_in_one_step_and_checked(op, tmp_path):
    folder = tmp_path / "session"
    (folder / ".claude").mkdir(parents=True)
    (folder / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"deny": ["Bash(rm -rf:*)"]},
                                                                   "model": "x"}), encoding="utf-8")
    lines = op.setup("console", remote_control="diane", wait_s=1)
    text = "\n".join(lines)
    s = toml(op)["session"]
    assert s["enabled"] is False and s["listen"] is True and "wake" not in s
    assert s["routes"] == ["second_looks", "chat"] and toml(op)["watch"]["camera_gone_after_s"] == 300
    from diane import config
    assert list(config.DATA.glob("diane.toml.bak-*")), "a copy of the settings before"
    settings = json.loads((folder / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["model"] == "x" and settings["permissions"]["deny"][0] == "Bash(rm -rf:*)"
    assert "Read(~/.config/diane/**)" in settings["permissions"]["deny"]
    assert "skills/diane-operator/SKILL.md" in (folder / "CLAUDE.md").read_text(encoding="utf-8")
    unit = op.service.file("diane-operator").read_text(encoding="utf-8")
    assert unit.startswith("# Diane's operator") and "Conflicts=diane-session.service" in unit
    assert "Environment=DIANE_REMOTE_CONTROL=diane" in unit and "Restart=always" in unit
    assert "StartLimitBurst=5" in unit and "ExecStop=/usr/bin/tmux -L diane-operator kill-server" in unit
    assert f"operator-session.sh {folder} claude-opus-5-5 high" in unit
    assert ["systemctl", "--user", "enable", "diane-operator.service"] in op.ran
    assert ["systemctl", "--user", "restart", "diane.service"] not in op.ran      # no watcher service in this home
    assert "restart the watcher" in text and "checked: the operator listens" in text


def test_a_second_setup_changes_nothing_and_never_takes_a_rule_away(op, tmp_path):
    op.setup("console", wait_s=1)
    before = (tmp_path / "session" / ".claude" / "settings.json").read_text(encoding="utf-8")
    (tmp_path / "session" / "CLAUDE.md").write_text("her own notes\n", encoding="utf-8")
    lines = op.setup("console", wait_s=1)
    assert "(as it was)" in lines[1] and not any("deny rules" in ln for ln in lines)
    assert (tmp_path / "session" / ".claude" / "settings.json").read_text(encoding="utf-8") == before
    assert (tmp_path / "session" / "CLAUDE.md").read_text(encoding="utf-8") == "her own notes\n"


def test_a_unit_that_says_the_same_and_runs_is_left_running(op):
    op.setup("console", remote_control="diane", wait_s=1)
    op.there["active"].add("diane-operator.service")
    hand = op.service.file("diane-operator")                 # the same unit as a person wrote it: comments, order
    lines = hand.read_text(encoding="utf-8").splitlines()
    hand.write_text("# copied by hand\n" + "\n".join(ln for ln in lines if not ln.startswith("#")) + "\n", encoding="utf-8")
    op.ran.clear()
    said = op.setup("console", remote_control="diane", wait_s=1)
    assert any("runs as it is" in ln for ln in said) and any("watcher is left running" in ln for ln in said)
    assert not any(c[:3] == ["systemctl", "--user", "restart"] for c in op.ran)
    assert not any(c[:3] == ["systemctl", "--user", "daemon-reload"] for c in op.ran)
    assert hand.read_text(encoding="utf-8").startswith("# copied by hand")


def test_the_way_back_to_the_hosted_form(op, tmp_path):
    op.setup("console", model="claude-haiku-5-5", effort="low", wait_s=1)
    assert toml(op)["session"]["model"] == "claude-haiku-5-5" and toml(op)["session"]["effort"] == "low"
    assert "session claude-haiku-5-5 low" in op.service.file("diane-operator").read_text(encoding="utf-8")
    op.there["active"].add("diane-operator.service")
    op.service.file("diane").write_text("[Unit]\n", encoding="utf-8")
    from diane import session
    session.Session.alive = lambda self: True
    try:
        lines = op.setup("hosted", wait_s=1)
    finally:
        importlib.reload(session)
    s = toml(op)["session"]
    assert s["enabled"] is True and s["listen"] is False
    unit = op.service.file("diane-session").read_text(encoding="utf-8")
    assert "Conflicts=diane-operator.service" in unit and "KillMode=mixed" in unit and "Restart=on-failure" in unit
    assert " session run" in unit and "TimeoutStopSec=60" in unit
    assert ["systemctl", "--user", "disable", "--now", "diane-operator.service"] in op.ran
    assert ["systemctl", "--user", "restart", "diane.service"] in op.ran
    text = "\n".join(lines)
    assert "diane-operator stopped and disabled" in text and "checked: the hosted session runs" in text


def test_a_dry_run_writes_and_starts_nothing(op, tmp_path):
    from diane import config
    before = (config.DATA / "diane.toml").read_text(encoding="utf-8")
    lines = op.setup("console", remote_control="diane", dry=True)
    assert (config.DATA / "diane.toml").read_text(encoding="utf-8") == before
    assert not (tmp_path / "session").exists() and not op.service.file("diane-operator").exists()
    assert not any(c[:3] in (["systemctl", "--user", "enable"], ["systemctl", "--user", "restart"]) for c in op.ran)
    assert lines[0].startswith("dry run: what would be done") and not any(" written in " in x for x in lines)
    assert any("deny rules:" in x and " to add to " in x for x in lines) and any("CLAUDE.md to write in" in x for x in lines)


def test_the_session_s_screen_and_status_serve_the_console_form(op, monkeypatch, capsys):
    """A fresh agent that installed the console form asked `diane session screen` for the answer, as the guide
    said, and got an empty line: the hosted session's log is not the console's."""
    from argparse import Namespace
    from diane import cli
    pane = {"rc": 0, "out": "● I folded handover.md into CLAUDE.md\n\n❯ \n\n\n"}

    def run(cmd, timeout=60):
        assert cmd == ["/usr/bin/tmux", "-L", "diane-operator", "capture-pane", "-p", "-t", "operator"]
        return type("R", (), {"returncode": pane["rc"], "stdout": pane["out"], "stderr": ""})()
    monkeypatch.setattr(op, "run", run)
    assert op.console_screen() == "● I folded handover.md into CLAUDE.md\n\n❯"
    cli.cmd_session(Namespace(action="screen", text=[]))
    assert "I folded handover.md" in capsys.readouterr().out
    cli.cmd_session(Namespace(action="status", text=[]))
    said = capsys.readouterr().out
    assert "the operator is a console here" in said and "diane operator status" in said
    pane.update(rc=1, out="")                                # no server of the operator's: the hosted session's own words
    assert op.console_screen() is None
    cli.cmd_session(Namespace(action="status", text=[]))
    assert capsys.readouterr().out.startswith("not running; ")
    cli.cmd_session(Namespace(action="screen", text=[]))
    assert capsys.readouterr().out == "\n"
    monkeypatch.setattr(op, "tmux", lambda: None)            # Windows, or no tmux installed
    assert op.console_screen() is None


def test_without_tmux_the_hosted_form_is_chosen_and_the_first_line_says_why(op, monkeypatch):
    monkeypatch.setattr(op, "tmux", lambda: None)
    lines = op.setup(dry=True)
    assert lines[1].startswith("form: hosted (chosen because tmux is not installed here") and "apt install tmux" in lines[1]
    monkeypatch.setattr(op, "WINDOWS", True)                 # Windows: hosted is the form, nothing to install
    assert op.setup(dry=True)[1] == "form: hosted (this system's default)"
    monkeypatch.setattr(op, "WINDOWS", False)
    assert op.setup("hosted", dry=True)[1] == "form: hosted (this system's default)"      # asked for: no reason to give
    monkeypatch.setattr(op, "tmux", lambda: "/usr/bin/tmux")
    assert op.setup("hosted", dry=True)[1] == "form: hosted"
    assert op.setup(dry=True)[1] == "form: console (this system's default)"


def test_what_cannot_be_done_here_is_said_and_nothing_written(op, monkeypatch):
    from diane import config
    before = (config.DATA / "diane.toml").read_text(encoding="utf-8")
    for kw, said in (({"form": "hosted", "remote_control": "x"}, "Remote Control needs the console form"),
                     ({"form": "wake"}, "--wake COMMAND"),
                     ({"form": "console", "remote_control": "a b"}, "letters, digits")):
        with pytest.raises(op.SetupError, match=said):
            op.setup(**kw)
    monkeypatch.setattr(op, "claude_state", lambda c: ("/usr/bin/claude", False))
    with pytest.raises(op.SetupError, match="not signed in"):
        op.setup("console")
    monkeypatch.setattr(op, "claude_state", lambda c: (None, None))
    with pytest.raises(op.SetupError, match="not installed"):
        op.setup("hosted")
    monkeypatch.setattr(op, "claude_state", lambda c: ("/usr/bin/claude", True))
    monkeypatch.setattr(op, "tmux", lambda: None)
    with pytest.raises(op.SetupError, match="sudo port install tmux"):
        op.setup("console")
    assert op.default_form() == "hosted"
    monkeypatch.setattr(op, "tmux", lambda: "/usr/bin/tmux")
    monkeypatch.setattr(op.service, "manager", lambda: None)
    with pytest.raises(op.SetupError, match="no service manager"):
        op.setup("console")
    monkeypatch.setattr(op, "WINDOWS", True)
    with pytest.raises(op.SetupError, match="not inside WSL"):
        op.setup("console")
    assert (config.DATA / "diane.toml").read_text(encoding="utf-8") == before


def test_another_agent_that_listens_or_is_woken(op):
    op.setup("console", wait_s=1)
    assert op.service.file("diane-operator").exists()
    lines = op.setup("listen", wait_s=1)
    assert toml(op)["session"]["listen"] is True and "diane wait" in lines[-1]
    assert ["systemctl", "--user", "disable", "--now", "diane-operator.service"] in op.ran    # never two operators
    assert any("diane-operator stopped" in ln for ln in lines)
    op.setup("wake", wake=["python3", "/x/wake.py", "--append", "/x/in.jsonl"])
    s = toml(op)["session"]
    assert s["wake"] == ["python3", "/x/wake.py", "--append", "/x/in.jsonl"] and s["listen"] is False
    assert not op.service.file("diane-operator").exists()


def test_the_lines_of_the_install_page_are_taken_as_written(op, monkeypatch, capsys):
    from diane import cli
    got = []
    monkeypatch.setattr(op, "setup", lambda *a: got.append(a) or ["done"])
    monkeypatch.setattr(sys, "argv", "diane operator setup --form wake --wake python3 /d/wake.py --append /d/in.jsonl".split())
    cli.main()
    assert got[0][0] == "wake" and got[0][4] == ["python3", "/d/wake.py", "--append", "/d/in.jsonl"]
    monkeypatch.setattr(sys, "argv", ["diane", "service", "restart"])
    with pytest.raises(SystemExit, match="no service here"):
        cli.main()
    op.service.file("diane").parent.mkdir(parents=True, exist_ok=True)
    op.service.file("diane").write_text("[Unit]\n", encoding="utf-8")
    cli.main()
    assert ["systemctl", "--user", "restart", "diane.service"] in op.ran and "diane restarted" in capsys.readouterr().out


def test_the_console_resumes_the_hosted_conversation(op, tmp_path):
    from diane import session
    session.Session.state = lambda self: {"session_id": "8b90de39-b1b3-475c-a0de-029a86c48154"}
    try:
        lines = op.setup("console", wait_s=1)
    finally:
        importlib.reload(session)
    mine = tmp_path / "session" / ".operator" / "session-id"
    assert mine.read_text(encoding="utf-8").strip() == "8b90de39-b1b3-475c-a0de-029a86c48154"
    assert any("resumes" in ln for ln in lines)


def test_a_question_on_the_console_s_screen_is_the_owner_s(op, monkeypatch):
    real = op.run

    def dialog(cmd, timeout=60):
        r = real(cmd, timeout)
        if cmd[1:4] == ["-L", "diane-operator", "capture-pane"]:
            r.stdout = " Accessing workspace:\n ❯ No, exit\n   Yes, I trust this folder\n enter to confirm\n"
        return r

    monkeypatch.setattr(op, "run", dialog)
    lines = op.setup("console", wait_s=1)           # a `diane wait` of the session before still counts for nothing
    assert lines[-1].startswith("waiting for the owner: a question on the console's screen")
    # Claude Code's first start in a terminal on a machine (a Linux PC, 12-19): the look of the text comes first
    first = " Welcome to Claude Code v2.1\n Choose the text style\n ❯ 1. Dark mode\n ↑/↓ to navigate · enter to continue\n"

    def welcome(cmd, timeout=60):
        r = real(cmd, timeout)
        if cmd[1:4] == ["-L", "diane-operator", "capture-pane"]:
            r.stdout = first
        return r

    monkeypatch.setattr(op, "run", welcome)
    said = op.setup("console", wait_s=1)[-1]
    assert said.startswith("waiting for the owner: a question on the console's screen") and "diane session screen" in said


def test_status_says_the_form_and_what_runs(op):
    op.setup("console", remote_control="diane", wait_s=1)
    op.there["active"].add("diane-operator.service")
    st = op.status()
    assert st["form"] == "console" and st["listening"] is True and st["remote_control"] == "diane"
    assert st["manager"] == "systemd"
    assert st["services"] == {"diane-operator": True, "diane-session": False, "diane": False}


# -- the watcher's service
@posix
def test_the_watcher_as_a_systemd_unit(op, monkeypatch):
    from diane import config
    home = Path.home()
    monkeypatch.setattr(config, "HOME", home / "diane")
    monkeypatch.setattr(op, "diane_cmd", lambda: [str(home / "diane" / "venv" / "bin" / "diane")])
    lines = op.install_watcher()
    unit = op.service.file("diane").read_text(encoding="utf-8")
    by_hand = ("[Unit]\nDescription=Diane: the monitoring assistant on Sara\nAfter=network-online.target\n\n[Service]\n"
               "Type=simple\nWorkingDirectory=%h/diane\nEnvironment=PYTHONUNBUFFERED=1\n"
               "ExecStart=%h/diane/venv/bin/diane run\nRestart=on-failure\nRestartSec=30\n\n[Install]\n"
               "WantedBy=default.target\n")                 # the file the guide had people copy: it says the same
    assert op.service._meaning(unit) == op.service._meaning(by_hand)
    assert any("enabled and (re)started" in ln for ln in lines)
    assert op.service.remove("diane") and not op.service.file("diane").exists()
    assert ["systemctl", "--user", "disable", "--now", "diane.service"] in op.ran


def test_no_service_manager_is_said(op, monkeypatch):
    monkeypatch.setattr(op.service, "manager", lambda: None)
    with pytest.raises(op.SetupError, match="no service manager"):
        op.install_watcher()


# -- macOS: launchd agents in the owner's login session
@posix
def test_on_a_mac_the_console_is_a_launchd_agent(mac, tmp_path):
    lines = mac.setup("console", remote_control="diane", wait_s=1)
    path = mac.service.file("diane-operator")
    assert path == Path.home() / "Library" / "LaunchAgents" / "diane.operator.plist"
    a = agent(mac, "diane-operator")
    assert a["Label"] == "diane.operator" and a["KeepAlive"] is True and a["RunAtLoad"] is True
    assert a["ProgramArguments"][0].endswith("examples/operator-session.sh")
    assert a["ProgramArguments"][1:] == [str(tmp_path / "session"), "claude-opus-5-5", "high"]
    env = a["EnvironmentVariables"]
    assert env["DIANE_REMOTE_CONTROL"] == "diane" and env["LANG"] == "en_US.UTF-8"
    assert "/opt/local/bin" in env["PATH"].split(":") and "/opt/homebrew/bin" in env["PATH"].split(":")
    assert a["StandardOutPath"] == str(Path.home() / "Library" / "Logs" / "diane" / "diane-operator.log")
    assert (Path.home() / "Library" / "Logs" / "diane").is_dir()
    assert "<!--\nDiane's operator" in path.read_text(encoding="utf-8")
    assert [c[1] for c in mac.ran if c[0] == "launchctl" and c[1] in ("enable", "bootstrap")] == ["enable", "bootstrap"]
    assert any("loaded and started" in ln for ln in lines) and "checked: the operator listens" in lines[-1]
    st = mac.status()
    assert st["form"] == "console" and st["remote_control"] == "diane" and st["manager"] == "launchd"
    assert st["services"]["diane-operator"] is True


@posix
def test_on_a_mac_a_sign_in_that_cannot_be_read_does_not_stop_the_setup(mac, monkeypatch):
    monkeypatch.setattr(mac, "claude_state", lambda c: ("/Users/x/.local/bin/claude", False))    # over ssh: keychain shut
    lines = mac.setup("console", wait_s=1)
    assert any("cannot be read from this terminal" in ln for ln in lines)
    assert any("loaded and started" in ln for ln in lines)


@posix
def test_on_a_mac_a_second_setup_leaves_the_agent_running(mac):
    mac.setup("console", wait_s=1)
    mac.ran.clear()
    lines = mac.setup("console", wait_s=1)
    assert any("runs as it is" in ln for ln in lines)
    assert not any(c[:2] in (["launchctl", "bootout"], ["launchctl", "bootstrap"]) for c in mac.ran)
    mac.ran.clear()
    mac.setup("console", remote_control="diane", wait_s=1)             # what it says changes: loaded again
    assert [c[1] for c in mac.ran if c[0] == "launchctl" and c[1] in ("bootout", "bootstrap")] == ["bootout", "bootstrap"]


@posix
def test_on_a_mac_the_other_form_s_agent_is_taken_away(mac):
    mac.setup("console", wait_s=1)
    from diane import session
    session.Session.alive = lambda self: True
    try:
        lines = mac.setup("hosted", wait_s=1)
    finally:
        importlib.reload(session)
    assert not mac.service.file("diane-operator").exists(), "an agent file that is there starts at every login"
    assert ["launchctl", "bootout", f"gui/{os.getuid()}/diane.operator"] in mac.ran
    a = agent(mac, "diane-session")
    assert a["KeepAlive"] == {"SuccessfulExit": False} and a["ExitTimeOut"] == 60 and a["ThrottleInterval"] == 60
    assert a["ProgramArguments"][-2:] == ["session", "run"]
    assert any("diane-operator stopped, its file removed" in ln for ln in lines)


@posix
def test_on_a_mac_nobody_logged_in_is_said_and_nothing_is_loaded(mac):
    mac.there["login"] = False
    lines = mac.setup("console", wait_s=1)
    assert mac.service.file("diane-operator").exists()
    assert not any(c[:2] == ["launchctl", "bootstrap"] for c in mac.ran)
    assert "starts when the owner logs in at this Mac" in "\n".join(lines) and "not started yet" in lines[-1]


@posix
def test_the_watcher_as_a_launchd_agent(mac):
    lines = mac.install_watcher()
    a = agent(mac, "diane")
    assert a["Label"] == "diane.watcher" and a["ProgramArguments"][-1] == "run"
    assert a["KeepAlive"] == {"SuccessfulExit": False} and a["EnvironmentVariables"]["PYTHONUNBUFFERED"] == "1"
    assert "/opt/local/bin" in a["EnvironmentVariables"]["PATH"]
    assert any("loaded and started" in ln for ln in lines)
    mac.ran.clear()
    mac.setup("listen", wait_s=1)                                       # [session] changes: the watcher starts again
    assert ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/diane.watcher"] in mac.ran
    assert mac.service.remove("diane") and not mac.service.file("diane").exists()


@posix
def test_launchd_refusing_is_said_with_its_words(mac, monkeypatch):
    real = mac.service.run

    def refuse(cmd, timeout=60):
        r = real(cmd, timeout)
        if cmd[:2] == ["launchctl", "bootstrap"]:
            mac.there["loaded"].clear()
            r.returncode, r.stderr = 5, "Bootstrap failed: 5: Input/output error"
        return r

    monkeypatch.setattr(mac.service, "run", refuse)
    with pytest.raises(mac.SetupError, match="Input/output error"):
        mac.setup("console", wait_s=1)


def test_on_windows_the_watcher_is_a_task_at_the_owner_s_login(win):
    from xml.dom import minidom
    from diane import config
    lines = win.install_watcher()
    assert win.service.file("diane") == config.DATA / "services" / "diane.xml"
    xml = task(win, "diane")
    minidom.parseString(xml.replace(' encoding="UTF-16"', ""))
    for part in ("<LogonTrigger><Enabled>true</Enabled><UserId>pc\\owner</UserId>", "<LogonType>InteractiveToken<",
                 "<RunLevel>LeastPrivilege<", "<ExecutionTimeLimit>PT0S<", "<DisallowStartIfOnBatteries>false<",
                 "pythonw.exe</Command>", "<Arguments>-m diane.keeper diane --every 30 --env PYTHONUNBUFFERED=1 -- "):
        assert part in xml, part
    assert xml.split("<Arguments>")[1].split("</Arguments>")[0].endswith(" run")
    assert ["schtasks", "/Create", "/TN", "Diane watcher", "/XML", str(win.service.file("diane")), "/F"] in win.ran
    assert ["schtasks", "/Run", "/TN", "Diane watcher"] in win.ran
    assert 'registered as the task "Diane watcher" and started' in lines[-1] and "logs" in lines[-1]
    win.ran.clear()
    assert win.install_watcher() == ["diane runs as it is (left running)"]
    assert not any(c[1] in ("/Create", "/Run", "/End") for c in win.ran if c[0] == "schtasks")
    win.there["loaded"].clear()                         # the task deleted in Task Scheduler's own window
    assert win.service.exists("diane") is False
    assert "registered as the task" in win.install_watcher()[-1], "the file alone is not the service"


def test_on_windows_the_operator_is_the_hosted_session_as_a_task(win):
    lines = win.setup(wait_s=1)
    assert lines[0] == "form: hosted (this system's default)"
    assert toml(win)["session"]["enabled"] is True and toml(win)["session"]["listen"] is False
    xml = task(win, "diane-session")
    args = xml.split("<Arguments>")[1].split("</Arguments>")[0]
    assert args.startswith("-m diane.keeper diane-session --every 60 -- ") and args.endswith(" session run")
    assert "--env" not in args, "the task runs with the owner's own PATH"
    assert ["schtasks", "/Run", "/TN", "Diane session"] in win.ran
    assert lines[-1] == "checked: the hosted session runs"
    st = win.status()
    assert st["form"] == "hosted" and st["manager"] == "taskscheduler" and st["hosted_runs"] is True
    assert st["services"] == {"diane-session": True, "diane": False}
    with pytest.raises(win.SetupError, match="on Windows the operator is the hosted session"):
        win.setup("console")


def test_on_windows_nobody_logged_in_is_said(win):
    win.there["login"] = False
    lines = win.install_watcher()
    assert "it did not start now" in lines[-1] and "at their next login" in lines[-1]
    assert win.service.exists("diane") and not win.service.active("diane")
    with pytest.raises(win.service.ServiceError, match="did not start again"):
        win.service.restart("diane")


def test_on_windows_a_restart_and_a_removal_end_the_keeper_s_whole_tree(win):
    from diane import keeper
    win.install_watcher()
    keeper.pid_file("diane").write_text("4242")
    win.ran.clear()
    win.service.restart("diane")
    order = [c[:2] if c[0] == "schtasks" else c for c in win.ran if c[0] in ("taskkill", "schtasks")]
    assert order[:3] == [["taskkill", "/T", "/F", "/PID", "4242"], ["schtasks", "/End"], ["schtasks", "/Run"]]
    assert win.service.active("diane")
    assert win.service.remove("diane")[0].startswith("diane stopped")
    assert ["schtasks", "/Delete", "/TN", "Diane watcher", "/F"] in win.ran
    assert not win.service.file("diane").exists() and not win.service.active("diane")


def test_on_windows_a_session_started_by_hand_gives_way_to_the_task(win, monkeypatch):
    from diane import session
    monkeypatch.setattr(win, "hosted_by_hand", lambda: True)
    monkeypatch.setattr(session.Session, "stop", lambda self: "stopped")
    lines = win.setup(wait_s=1)
    assert "a hosted session started by hand runs: stopped (the service runs it from now on)" in lines
    assert 'registered as the task "Diane session" and started' in "\n".join(lines)


def test_a_watcher_started_by_hand_is_said_at_the_install(op, monkeypatch):
    from diane import read
    monkeypatch.setattr(read, "lock_held", lambda name: name == "run.lock")
    lines = op.install_watcher()
    assert "started by hand" in lines[-1] and "only one watcher runs at a time" in lines[-1]
