"""No test reaches this user's own folders: home and the data and settings folders of every system all point into
the test's temporary folder (a test of code that moved files once emptied the real session folder), and so does
Diane's data folder, from before the first test file is read: diane.config takes it when it is imported, and a test
file that imported it at its top without a data folder of its own wrote its settings over the site's (12-24)."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

NOWHERE = Path(tempfile.mkdtemp(prefix="diane-tests-"))
atexit.register(shutil.rmtree, NOWHERE, True)
os.environ["DIANE_DATA"] = str(NOWHERE / "data")
os.environ.pop("DIANE_CONFIG", None)


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    for var, sub in (("XDG_DATA_HOME", ".local/share"), ("XDG_CONFIG_HOME", ".config"), ("XDG_STATE_HOME", ".local/state"),
                     ("XDG_CACHE_HOME", ".cache"), ("LOCALAPPDATA", "AppData/Local"), ("APPDATA", "AppData/Roaming")):
        monkeypatch.setenv(var, str(home / sub))
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    if "diane.config" in sys.modules:
        monkeypatch.setattr(sys.modules["diane.config"], "DATA", tmp_path / "data")
    return home
