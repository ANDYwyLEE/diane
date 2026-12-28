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
    there = [(0, "Built-in Microphone", False), (3, "Bose Flex", True)]
    assert mic.choose(there, "") == 3 and mic.choose(there, "built-in") == 0 and mic.choose(there[:1], "") == 0
    with pytest.raises(SystemExit, match="there are: Built-in Microphone, Bose Flex"):
        mic.choose(there, "desk")
    with pytest.raises(SystemExit, match="has no microphone"):
        mic.choose([], "Bose")


class Sound:
    """A made-up sounddevice: a microphone that ends after three pieces."""
    PortAudioError = type("PortAudioError", (Exception,), {})

    def __init__(self, devices, default):
        self.devices, self.default, self.opened = devices, SimpleNamespace(device=(default, 0)), {}

    def query_devices(self):
        return [{"name": n, "max_input_channels": c, "hostapi": h} for n, c, h in self.devices]

    def RawInputStream(self, **how):
        self.opened, self.left = how, 3
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        self.left -= 1
        if self.left < 0:
            raise self.PortAudioError("the device is gone")
        return memoryview(b"\x01\x02" * n), False


def test_the_microphones_there_are():
    sound = Sound([("Loudspeaker", 0, 0), ("Desk", 1, 0), ("Bose", 1, 0), ("Desk (again, another sound system)", 2, 1)], 2)
    assert mic.microphones(sound) == [(1, "Desk", False), (2, "Bose", True)]
    assert mic.microphones(Sound([("Desk", 1, 0)], -1)) == [(0, "Desk", False)] and mic.microphones(Sound([], -1)) == []


def test_the_samples_that_are_written(monkeypatch, capsysbinary):
    sound = Sound([("Desk", 1, 0)], 0)
    monkeypatch.setitem(sys.modules, "sounddevice", sound)
    monkeypatch.setattr(sys, "argv", ["mic.py"])
    with pytest.raises(SystemExit, match="cannot be opened: the device is gone"):
        mic.main()
    assert capsysbinary.readouterr().out == b"\x01\x02" * mic.STEP * 3
    assert sound.opened["samplerate"] == 16000 and sound.opened["channels"] == 1 and sound.opened["dtype"] == "int16"
    monkeypatch.setattr(sys, "argv", ["mic.py", "--list"])
    mic.main()
    assert capsysbinary.readouterr().out.decode().split() == ["Desk", "(default)"]
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(SystemExit, match="requirements-detect.txt"):
        mic.main()
