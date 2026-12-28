"""Words said aloud (src/diane/speak.py): a made-up speech program and player, and a Sara that notes what she is asked."""
import json
import sys
import time
from types import SimpleNamespace

import pytest
from diane import cli, config, sara, speak

VOICE = """import sys, wave
words = sys.stdin.read()
if "break" in words:
    sys.exit("no such voice")
if "nothing" not in words:
    w = wave.open(sys.argv[2], "wb"); w.setparams((1, 2, 8000, 0, "NONE", "")); w.writeframes(b"ab" * 4000); w.close()
open(sys.argv[3], "a", encoding="utf-8").write(sys.argv[1] + "|" + words)
"""
PLAYER = "import os, sys; open(sys.argv[2], 'a').write(f'{os.path.getsize(sys.argv[1])}\\n')"


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "voice.py").write_text(VOICE, encoding="utf-8")
    (tmp_path / "player.py").write_text(PLAYER, encoding="utf-8")
    made, played, asked = tmp_path / "made", tmp_path / "played", []
    s = config.Settings(
        language="ko", speech_voices={"en": "en_GB-one", "fr": "fr_FR-two"}, speech_per_hour=3,
        speech_command=[sys.executable, str(tmp_path / "voice.py"), "{voice}", "{file}", str(made)],
        speakers=config._speakers({
            "desk": {"about": "the office", "command": [sys.executable, str(tmp_path / "player.py"), "{file}", str(played)]},
            "yard": {"about": "outside", "language": "fr", "camera": "yard-cam"}}))
    monkeypatch.setattr(config, "_current", [s])
    monkeypatch.setattr(sara, "run", lambda args, timeout=60: asked.append(args) or [{"ok": True}])
    return SimpleNamespace(s=s, asked=asked, made=lambda: made.read_text(encoding="utf-8").splitlines(),
                           played=lambda: played.read_text().split() if played.exists() else [], folder=tmp_path)


def diane(*argv):
    with pytest.MonkeyPatch.context() as m:
        m.setattr(sys, "argv", ["diane", *argv])
        cli.main()


def test_said_through_a_player_and_through_a_camera(site, capsys):
    diane("speak", "desk", "Good evening.\n Could you   close the door?")
    assert site.made() == ["en_GB-one|Good evening. Could you close the door?"] and site.played() == ["8044"]
    assert capsys.readouterr().out.startswith("said through desk in en")
    diane("speak", "yard", "Bonsoir.", "--json")                             # (the loudspeaker's own language)
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["language"] == "fr" and out["voice"] == "fr_FR-two"
    assert site.asked[0][:2] == ["speak", "yard-cam"] and site.asked[0][2].endswith("words.wav")
    diane("speak", "yard", "Hello.", "--language", "en")
    assert site.made()[-1] == "en_GB-one|Hello."
    assert [(r["speaker"], r["ok"]) for r in speak.spoken()] == [("desk", True), ("yard", True), ("yard", True)]
    diane("speak")
    out = capsys.readouterr().out
    assert "desk: the office" in out and "yard: outside (camera yard-cam)" in out and "yard: Bonsoir." in out


def test_only_the_file(site, capsys):
    diane("speak", "--file", str(site.folder / "x.wav"), "Good evening.")
    assert (site.folder / "x.wav").stat().st_size == 8044 and not site.played() and not speak.spoken()
    assert "written, not said" in capsys.readouterr().out


@pytest.mark.parametrize("argv,why", [
    (("hall", "x"), "no loudspeaker 'hall'"), (("desk", " "), "nothing to say"), (("desk", "x" * 301), "301 characters"),
    (("desk", "x", "--language", "de"), "no voice for 'de'"), (("desk", "break"), "the speech program: no such voice"),
    (("desk", "nothing"), "wrote no sound")])
def test_why_nothing_was_said(site, capsys, argv, why):
    with pytest.raises(SystemExit) as e:
        diane("speak", *argv, "--json")
    out = json.loads(capsys.readouterr().out)
    assert e.value.code == 1 and out["error"] == "not_said" and why in out["message"] and not site.played()
    assert [r["ok"] for r in speak.spoken()] == ([] if argv[0] == "hall" else [False])


def test_what_the_camera_says_is_told(site, monkeypatch):
    def no(args, timeout=60):
        raise sara.SaraError("no_loudspeaker", "the camera offers no way to a loudspeaker")
    monkeypatch.setattr(sara, "run", no)
    with pytest.raises(speak.SpeakError, match="offers no way"):
        speak.say("yard", "Hello.")
    assert speak.spoken()[0]["why"].startswith("Sara: the camera")


def test_so_many_within_the_hour(site, monkeypatch):
    for _ in range(3):
        speak.say("desk", "Hello.")
    with pytest.raises(speak.SpeakError, match="3 times within the hour"):
        speak.say("desk", "Hello.")
    speak.say("yard", "Hello.")                                              # (each loudspeaker by itself)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 3700)
    speak.say("desk", "Hello.")


def test_without_a_voice_and_the_speech_program_by_default(site, monkeypatch):
    seen = []
    monkeypatch.setattr(speak, "_run", lambda args, *a: seen.append(args))
    site.s.speech_command = []
    with pytest.raises(speak.SpeakError, match="wrote no sound"):
        speak.make("Hello.", site.folder / "y.wav")
    assert seen[0][1:5] == ["-m", "piper", "-m", "en_GB-one"] and "venv-speech" in seen[0][0]
    site.s.speech_voices = {}
    with pytest.raises(speak.SpeakError, match="no voice yet"):
        speak.make("Hello.", site.folder / "y.wav")


def test_a_program_that_is_not_there(site):
    site.s.speakers["desk"]["command"] = [str(site.folder / "gone"), "{file}"]
    with pytest.raises(speak.SpeakError, match="is not there"):
        speak.say("desk", "Hello.")


def test_the_settings(tmp_path, caplog):
    f = tmp_path / "diane.toml"
    f.write_text("""[speech]
voices = {en = "en_GB-cori-high"}
per_hour = 5
[speech.speakers.hall]
camera = "hall-cam"
about = "the entrance hall"
[speech.speakers.none]
about = "no way"
[speech.speakers.both]
camera = "x"
command = ["play", "{file}"]
[speech.speakers.deaf]
command = ["play"]
[speech.speakers.desk]
computer = true
[speech.speakers.off]
computer = false
""", encoding="utf-8")
    s = config.Settings.load(f)
    assert s.speakers == {"hall": {"about": "the entrance hall", "language": "", "camera": "hall-cam"},
                          "desk": {"about": "", "language": "", "computer": True}}
    assert s.speech_voices == {"en": "en_GB-cori-high"} and s.speech_per_hour == 5
    assert caplog.text.count("needs one of camera") == 4 and "is not a setting" not in caplog.text
