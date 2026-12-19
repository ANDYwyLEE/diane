"""`diane operator setup` and `status`: the operator's form set up in one step (settings, folder, unit), then checked.
No systemctl, tmux or Claude Code runs here: `run` is a fake that records what would have run."""
import importlib
import json
import tomllib

import pytest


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
    from diane import operator_setup as o, session, wake
    importlib.reload(session)
    importlib.reload(o)
    ran = []

    def run(cmd, timeout=60):
        ran.append(cmd)
        out = ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            out = "inactive\n"
        return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(o, "run", run)
    monkeypatch.setattr(o, "systemd_here", lambda: True)
    monkeypatch.setattr(o, "claude_state", lambda c: ("/usr/bin/claude", True))
    monkeypatch.setattr(o, "WINDOWS", False)
    monkeypatch.setattr(o.sys, "platform", "linux")
    monkeypatch.setattr(o.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")
    monkeypatch.setattr(wake, "listening", lambda: True)
    o.ran = ran
    return o


def toml(o):
    from diane import config
    return tomllib.loads((config.DATA / "diane.toml").read_text(encoding="utf-8"))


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
    unit = (op.units_dir() / op.CONSOLE_UNIT).read_text(encoding="utf-8")
    assert "Conflicts=diane-session.service" in unit and "DIANE_REMOTE_CONTROL=diane" in unit
    assert f"operator-session.sh {folder} claude-opus-5-5 high" in unit
    assert ["systemctl", "--user", "enable", op.CONSOLE_UNIT] in op.ran
    assert ["systemctl", "--user", "restart", op.WATCHER_UNIT] not in op.ran      # no watcher unit in this home
    assert "restart the watcher" in text and "checked: the operator listens" in text


def test_a_second_setup_changes_nothing_and_never_takes_a_rule_away(op, tmp_path):
    op.setup("console", wait_s=1)
    before = (tmp_path / "session" / ".claude" / "settings.json").read_text(encoding="utf-8")
    (tmp_path / "session" / "CLAUDE.md").write_text("her own notes\n", encoding="utf-8")
    lines = op.setup("console", wait_s=1)
    assert "(as it was)" in lines[1] and not any("deny rules" in ln for ln in lines)
    assert (tmp_path / "session" / ".claude" / "settings.json").read_text(encoding="utf-8") == before
    assert (tmp_path / "session" / "CLAUDE.md").read_text(encoding="utf-8") == "her own notes\n"


def test_a_unit_that_says_the_same_and_runs_is_left_running(op, monkeypatch):
    op.setup("console", remote_control="diane", wait_s=1)
    real = op.run

    def active(cmd, timeout=60):
        r = real(cmd, timeout)
        if cmd[:3] == ["systemctl", "--user", "is-active"] and cmd[3] == op.CONSOLE_UNIT:
            r.stdout = "active\n"
        return r

    monkeypatch.setattr(op, "run", active)
    op.ran.clear()
    lines = op.setup("console", remote_control="diane", wait_s=1)
    assert any("runs as it is" in ln for ln in lines) and any("watcher is left running" in ln for ln in lines)
    assert not any(c[:3] == ["systemctl", "--user", "restart"] for c in op.ran)
    assert not any(c[:3] == ["systemctl", "--user", "daemon-reload"] for c in op.ran)


def test_the_way_back_to_the_hosted_form(op, tmp_path):
    op.setup("console", wait_s=1)
    (op.units_dir() / op.WATCHER_UNIT).write_text("[Unit]\n", encoding="utf-8")
    from diane import session
    session.Session.alive = lambda self: True
    try:
        lines = op.setup("hosted", wait_s=1)
    finally:
        importlib.reload(session)
    s = toml(op)["session"]
    assert s["enabled"] is True and s["listen"] is False
    assert "Conflicts=diane-operator.service" in (op.units_dir() / op.HOSTED_UNIT).read_text(encoding="utf-8")
    assert ["systemctl", "--user", "disable", "--now", op.CONSOLE_UNIT] in op.ran
    assert ["systemctl", "--user", "restart", op.WATCHER_UNIT] in op.ran
    assert "checked: the hosted session runs" in "\n".join(lines)


def test_a_dry_run_writes_and_starts_nothing(op, tmp_path):
    from diane import config
    before = (config.DATA / "diane.toml").read_text(encoding="utf-8")
    lines = op.setup("console", remote_control="diane", dry=True)
    assert (config.DATA / "diane.toml").read_text(encoding="utf-8") == before
    assert not (tmp_path / "session").exists() and not (op.units_dir() / op.CONSOLE_UNIT).exists()
    assert not any(c[:3] in (["systemctl", "--user", "enable"], ["systemctl", "--user", "restart"]) for c in op.ran)
    assert lines[-1].startswith("(dry run")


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
    monkeypatch.setattr(op, "WINDOWS", True)
    monkeypatch.setattr(op, "claude_state", lambda c: ("/usr/bin/claude", True))
    with pytest.raises(op.SetupError, match="not inside WSL"):
        op.setup("console")
    monkeypatch.setattr(op, "WINDOWS", False)
    monkeypatch.setattr(op.sys, "platform", "darwin")
    with pytest.raises(op.SetupError, match="--form hosted"):
        op.setup("console")
    assert (config.DATA / "diane.toml").read_text(encoding="utf-8") == before


def test_another_agent_that_listens_or_is_woken(op):
    lines = op.setup("listen", wait_s=1)
    assert toml(op)["session"]["listen"] is True and "diane wait" in lines[-1]
    op.setup("wake", wake=["python3", "/x/wake.py", "--append", "/x/in.jsonl"])
    s = toml(op)["session"]
    assert s["wake"] == ["python3", "/x/wake.py", "--append", "/x/in.jsonl"] and s["listen"] is False
    assert not (op.units_dir() / op.CONSOLE_UNIT).exists()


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


def test_status_says_the_form_and_what_runs(op):
    op.setup("console", remote_control="diane", wait_s=1)
    st = op.status()
    assert st["form"] == "console" and st["listening"] is True and st["remote_control"] == "diane"
    assert set(st["units"]) == {op.CONSOLE_UNIT, op.HOSTED_UNIT, op.WATCHER_UNIT}
