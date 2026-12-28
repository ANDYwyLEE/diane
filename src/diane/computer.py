"""This computer's own microphone and loudspeaker: the desk where Diane runs can talk with her without a camera.

`computer = true` in [listen], [listen.mics.NAME] or [speech.speakers.NAME] is the system's default device; a text is another
one by (a part of) its name. Linux has its programs for both (PipeWire's, PulseAudio's, ALSA's: the first there is). On macOS
and Windows the microphone is opened by tools/mic.py with PyAV, which venv-detect has through faster-whisper, and a sound is
played by afplay or by Windows itself, on the default device alone."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from . import config

RATE = 16000


class ComputerError(Exception):
    """What this computer lacks, in words."""


def _first(what: str, ways: list[tuple[str, list[str]]]) -> list[str]:
    for program, args in ways:
        path = shutil.which(program)
        if path and not (program == "pw-record" and "--raw" not in subprocess.run(
                [path, "--help"], capture_output=True, text=True, errors="replace", timeout=10).stdout):   # (an older PipeWire)
            return [path, *args]
    raise ComputerError(f"no program for {what} here: install one of {', '.join(p for p, _ in ways)}")


def microphone(device: bool | str = True) -> list[str]:
    """The program that writes this computer's microphone to its standard output (tools/ears.py says in which form)."""
    name = device if isinstance(device, str) else ""
    if sys.platform.startswith("linux"):
        return _first("the microphone", [
            ("pw-record", ["--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", *(["--target", name] if name else []), "-"]),
            ("parecord", ["--raw", f"--rate={RATE}", "--channels=1", "--format=s16le", *([f"--device={name}"] if name else [])]),
            ("arecord", ["-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1", *(["-D", name] if name else [])])])
    python = config.current().vision_python or str(config.venv_python(config.HOME / "venv-detect"))
    return [python, str(config.HOME / "tools" / "mic.py"), *(["--device", name] if name else [])]


def player(path: str | Path, device: bool | str = True) -> list[str] | None:
    """The program that plays a sound file on this computer; None: Windows plays it itself."""
    name, file = device if isinstance(device, str) else "", str(path)
    if sys.platform.startswith("linux"):
        return _first("the loudspeaker", [
            ("pw-play", [*(["--target", name] if name else []), file]), ("paplay", [*([f"--device={name}"] if name else []), file]),
            ("aplay", ["-q", *(["-D", name] if name else []), file])])
    if name:
        raise ComputerError(f"a sound goes to the default loudspeaker here, not to {name!r}: computer = true")
    return ["afplay", file] if sys.platform == "darwin" else None


def play_on_windows(path: str | Path) -> None:
    import winsound
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
