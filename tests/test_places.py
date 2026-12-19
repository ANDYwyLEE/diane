"""Where Diane keeps its files (config.data_dir), the checkout's data/ of Diane before 2026-12-19 until `diane
migrate` moves it, the run lock that migrate asks for, and the cameras.ini that Sara names (`sara paths`)."""
import importlib
import json
import os
import sys
from pathlib import Path

import pytest


@pytest.fixture
def places(tmp_path, monkeypatch):
    """A checkout and a data folder of their own, without DIANE_DATA."""
    monkeypatch.delenv("DIANE_DATA", raising=False)
    monkeypatch.delenv("DIANE_CONFIG", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "share"))
    from diane import config
    return tmp_path, config


def test_the_data_folder_is_the_system_s(places):
    tmp, config = places
    assert config.data_dir() == tmp / "share" / "diane"
    assert config.Settings().session_folder == str(tmp / "share" / "diane" / "session")


def test_a_checkout_s_data_is_used_until_it_is_moved(places):
    tmp, config = places
    assert not config.kept_in_checkout()
    config.OLD_DATA.mkdir(parents=True)
    (config.OLD_DATA / "diane.toml").write_text('[site]\nlanguage = "fr"\n')
    assert config.kept_in_checkout()
    (tmp / "share" / "diane").mkdir(parents=True)
    (tmp / "share" / "diane" / "ledger.sqlite3").write_text("")
    assert not config.kept_in_checkout()


def test_one_diane_run_at_a_time(places, monkeypatch):
    tmp, config = places
    monkeypatch.setattr(config, "DATA", tmp / "d")
    first = config.hold("run.lock")
    assert first is not None
    if os.name != "nt":                         # flock: a second open file of this process is refused as well
        assert config.hold("run.lock") is None
    first.close()
    again = config.hold("run.lock")
    assert again is not None
    again.close()


def run_cli(monkeypatch, *argv):
    from diane import cli
    monkeypatch.setattr(sys, "argv", ["diane", *argv])
    cli.main()


def test_migrate_moves_the_checkout_s_data_and_the_session_s_notes_follow(places, monkeypatch, capsys):
    tmp, config = places
    old, new = config.OLD_DATA, tmp / "share" / "diane"
    (old / "media" / "2026-12-18").mkdir(parents=True)
    (old / "media" / "2026-12-18" / "a.jpg").write_text("jpg")
    (old / "diane.toml").write_text('[site]\nlanguage = "fr"\n')
    (old / "ledger.sqlite3").write_text("db")
    (new / "session").mkdir(parents=True)
    (new / "session" / "CLAUDE.md").write_text(f"The ledger is {old.as_posix()}/ledger.sqlite3.\n")
    monkeypatch.setattr(config, "DATA", old)
    run_cli(monkeypatch, "migrate", "--dry-run")
    assert "would move" in capsys.readouterr().out and (old / "diane.toml").exists()
    run_cli(monkeypatch, "migrate")
    out = capsys.readouterr().out
    assert not old.exists()
    assert (new / "diane.toml").read_text() == '[site]\nlanguage = "fr"\n'
    assert (new / "media" / "2026-12-18" / "a.jpg").exists() and (new / "ledger.sqlite3").exists()
    assert (new / "session" / "CLAUDE.md").read_text() == f"The ledger is {new.as_posix()}/ledger.sqlite3.\n"
    assert "done" in out
    run_cli(monkeypatch, "migrate")
    assert "nothing to move" in capsys.readouterr().out


def test_migrate_brings_the_session_s_folder_where_the_data_folder_is_not_beside_it(places, monkeypatch, own_home):
    """macOS and Windows: the session's folder was ~/.local/share/diane/session there too; it follows the data."""
    tmp, config = places
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp / "elsewhere"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp / "elsewhere"))
    config.OLD_DATA.mkdir(parents=True)
    (config.OLD_DATA / "diane.toml").write_text("")
    config.OLD_SESSION.mkdir(parents=True)
    (config.OLD_SESSION / "journal.md").write_text("j")
    monkeypatch.setattr(config, "DATA", config.OLD_DATA)
    run_cli(monkeypatch, "migrate")
    assert (tmp / "elsewhere" / "diane" / "session" / "journal.md").read_text() == "j"
    assert not (config.OLD_SESSION / "journal.md").exists()


def test_migrate_waits_while_diane_runs(places, monkeypatch):
    tmp, config = places
    config.OLD_DATA.mkdir(parents=True)
    (config.OLD_DATA / "diane.toml").write_text("")
    monkeypatch.setattr(config, "DATA", config.OLD_DATA)
    held = config.hold("run.lock")
    try:
        if os.name != "nt":
            with pytest.raises(SystemExit) as e:
                run_cli(monkeypatch, "migrate")
            assert "stop Diane first" in str(e.value)
            assert (config.OLD_DATA / "diane.toml").exists()
    finally:
        held.close()


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for sara")
def test_cameras_ini_is_where_sara_says(tmp_path, monkeypatch):
    from diane import config
    sara = tmp_path / "sara"
    sara.write_text("#!/bin/sh\n[ \"$1 $2\" = \"paths --json\" ] && echo '{\"ok\": true, \"config\": \"/c/sara/cameras.ini\"}'\n")
    sara.chmod(0o755)
    monkeypatch.setattr(config, "_PATHS", {})
    assert config.Settings(sara_command=str(sara)).ini_path == "/c/sara/cameras.ini"
    old = tmp_path / "old" / "sara"                 # a Sara before 2026-12-19: no `paths`
    old.parent.mkdir()
    old.write_text("#!/bin/sh\necho 'unknown command' >&2; exit 1\n")
    old.chmod(0o755)
    assert config.Settings(sara_command=str(old)).ini_path == str(old.parent / "cameras.ini")


def test_init_writes_the_first_settings_file_and_never_over_one(places, monkeypatch, capsys):
    tmp, config = places
    monkeypatch.setattr(config, "DATA", tmp / "share" / "diane")
    run_cli(monkeypatch, "init")
    p = tmp / "share" / "diane" / "diane.toml"
    assert p.read_text(encoding="utf-8") == (config.HOME / "examples" / "diane.example.toml").read_text(encoding="utf-8")
    p.write_text("[site]\n")
    run_cli(monkeypatch, "init")
    assert "is there already" in capsys.readouterr().out and p.read_text() == "[site]\n"
