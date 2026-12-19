"""Where Diane keeps its files (config.data_dir), the run lock, and the cameras.ini that Sara names (`sara paths`)."""
import os
import sys
from pathlib import Path

import pytest


@pytest.fixture
def places(tmp_path, monkeypatch):
    """A data folder of its own, without DIANE_DATA."""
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


def test_one_diane_run_at_a_time(places, monkeypatch):
    tmp, config = places
    monkeypatch.setattr(config, "DATA", tmp / "d")
    first = config.hold("run.lock")
    assert first is not None
    assert config.hold("run.lock") is None      # a second open file is refused, of this process as of another
    first.close()
    again = config.hold("run.lock")
    assert again is not None
    again.close()


def run_cli(monkeypatch, *argv):
    from diane import cli
    monkeypatch.setattr(sys, "argv", ["diane", *argv])
    cli.main()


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


def test_no_other_place_is_read(places, monkeypatch):
    """Diane reads only the places of the system: a data/ in the checkout and the session folder of Diane before
    2026-12-19 (~/.local/share/diane/session on every system) are not looked at."""
    tmp, config = places
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp / "elsewhere"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp / "elsewhere"))
    (Path(os.environ["HOME"]) / ".local" / "share" / "diane" / "session").mkdir(parents=True)
    assert config.Settings().session_folder == str(tmp / "elsewhere" / "diane" / "session")
    assert not hasattr(config, "OLD_DATA") and not hasattr(config, "OLD_SESSION")
