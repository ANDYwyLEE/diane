"""No test reaches this user's own folders: home, the data and settings folders of every system, and the old
places Diane's migrate moves from all point into the test's temporary folder (a test of migrate once emptied the
real session folder)."""
import pytest


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    for var, sub in (("XDG_DATA_HOME", ".local/share"), ("XDG_CONFIG_HOME", ".config"), ("XDG_STATE_HOME", ".local/state"),
                     ("XDG_CACHE_HOME", ".cache"), ("LOCALAPPDATA", "AppData/Local"), ("APPDATA", "AppData/Roaming")):
        monkeypatch.setenv(var, str(home / sub))
    from diane import config
    monkeypatch.setattr(config, "OLD_SESSION", home / ".local" / "share" / "diane" / "session")
    monkeypatch.setattr(config, "OLD_DATA", tmp_path / "checkout" / "data")
    return home
