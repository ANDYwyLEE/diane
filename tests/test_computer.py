"""This computer's own microphone and loudspeaker (src/diane/computer.py, tools/mic.py): the programs asked for on each system, with
made-up devices; nothing is heard or played here."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from diane import computer, config, speak

spec = importlib.util.spec_from_file_location("mic", Path(__file__).parent.parent / "tools" / "mic.py")
mic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mic)


def system(monkeypatch, name, programs=(), help_="--raw"):
    monkeypatch.setattr(computer.sys, "platform", name)
    monkeypatch.setattr(computer.shutil, "which", lambda p: f"/bin/{p}" if p in programs else None)
    monkeypatch.setattr(computer.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=help_))


def test_linux_takes_the_first_program_there_is(monkeypatch):
    everything = ("pw-record", "parecord", "arecord", "pw-play", "paplay", "aplay")
    system(monkeypatch, "linux", everything)
    c = computer.microphone()
    assert c[0] == "/bin/pw-record" and c[-1] == "-" and "--raw" in c and "16000" in c and "--target" not in c
    assert computer.microphone("desk-mic")[-3:] == ["--target", "desk-mic", "-"]
    assert computer.player("x.wav") == ["/bin/pw-play", "x.wav"]
    assert computer.player("x.wav", "desk") == ["/bin/pw-play", "--target", "desk", "x.wav"]
    system(monkeypatch, "linux", everything, help_="an older PipeWire")                  # its recorder writes no plain samples
    assert computer.microphone()[0] == "/bin/parecord" and computer.microphone("m")[-1] == "--device=m"
    system(monkeypatch, "linux", ("arecord", "aplay"))
    assert computer.microphone("hw:1")[-2:] == ["-D", "hw:1"] and computer.player("x.wav") == ["/bin/aplay", "-q", "x.wav"]
    system(monkeypatch, "linux")
    with pytest.raises(computer.ComputerError, match="install one of pw-record, parecord, arecord"):
        computer.microphone()
    with pytest.raises(computer.ComputerError, match="loudspeaker"):
        computer.player("x.wav")


@pytest.mark.parametrize("name,player", [("darwin", ["afplay", "x.wav"]), ("win32", None)])
def test_macos_and_windows(monkeypatch, name, player):
    system(monkeypatch, name)
    c = computer.microphone("Bose")
    assert Path(c[1]) == config.HOME / "tools" / "mic.py" and c[2:] == ["--device", "Bose"] and len(computer.microphone()) == 2
    assert computer.player("x.wav") == player
    with pytest.raises(computer.ComputerError, match="default loudspeaker"):
        computer.player("x.wav", "Bose")


def test_a_sound_through_this_computer(monkeypatch):
    ran, played = [], []
    monkeypatch.setattr(speak, "speaker", lambda name: {"computer": True})
    monkeypatch.setattr(speak, "_run", lambda command, *a, **k: ran.append(command))
    monkeypatch.setattr(computer, "player", lambda path, device: ["play", str(path)])
    speak.play("desk", Path("x.wav"))
    monkeypatch.setattr(computer, "player", lambda path, device: None)
    monkeypatch.setattr(computer, "play_on_windows", lambda path: played.append(str(path)))
    speak.play("desk", Path("y.wav"))
    assert ran == [["play", "x.wav"]] and played == ["y.wav"]

    def none(path, device):
        raise computer.ComputerError("no program for the loudspeaker here")
    monkeypatch.setattr(computer, "player", none)
    with pytest.raises(speak.SpeakError, match="desk: no program"):
        speak.play("desk", Path("x.wav"))


def test_which_microphone_is_opened():
    there = [(":0", "Built-in Microphone", False), (":1", "Bose Flex", True)]
    assert mic.choose(there, "", "avfoundation") == ":default" and mic.choose(there, "built-in", "avfoundation") == ":0"
    assert mic.choose(there, "", "dshow") == ":1" and mic.choose(there[:1], "", "dshow") == ":0"
    with pytest.raises(SystemExit, match="there are: Built-in Microphone, Bose Flex"):
        mic.choose(there, "desk", "avfoundation")
    with pytest.raises(SystemExit, match="no microphone"):
        mic.choose([], "", "dshow")


def test_the_microphones_there_are(monkeypatch):
    devices = [SimpleNamespace(name="0", description="Camera  [uid:1]", is_default=False, media_types=["video"]),
               SimpleNamespace(name="0", description="Built-in Microphone  [uid:2]", is_default=False, media_types=["audio"])]
    monkeypatch.setitem(sys.modules, "av", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "av.device", SimpleNamespace(enumerate_input_devices=lambda form: devices))
    assert mic.microphones("avfoundation") == [(":0", "Built-in Microphone", False)]
    assert mic.microphones("dshow") == [("audio=0", "Built-in Microphone", False)]
