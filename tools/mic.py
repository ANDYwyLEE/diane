"""This computer's microphone as plain samples on the standard output (16-bit, mono, 16000 a second), on macOS and Windows:
src/diane/computer.py starts it with venv-detect's Python, whose sounddevice (PortAudio) opens the device; the system makes the
samples of whatever the microphone gives. Linux has programs of its own for it.

  mic.py                      the default microphone
  mic.py --device Bose        the first one with this in its name
  mic.py --list               the microphones there are

macOS asks once whether the program Diane was started from may use the microphone; until somebody allows it (System Settings,
Privacy & Security, Microphone) it gives silence, or nothing at all."""
from __future__ import annotations

import argparse
import sys

RATE, STEP = 16000, 1600


def microphones(sd) -> list[tuple[int, str, bool]]:
    """(its number, its name, whether it is the default) of each microphone. Windows lists one once for each of its sound
    systems: those of the default one are taken."""
    devices, default = sd.query_devices(), sd.default.device[0]
    api = devices[default]["hostapi"] if default >= 0 else None
    return [(i, d["name"], i == default) for i, d in enumerate(devices)
            if d["max_input_channels"] > 0 and api in (None, d["hostapi"])]


def choose(there: list[tuple[int, str, bool]], wanted: str) -> int:
    if not there:
        raise SystemExit("this computer has no microphone")
    for number, name, default in there:
        if wanted.lower() in name.lower() if wanted else default:
            return number
    if wanted:
        raise SystemExit(f"no microphone has {wanted!r} in its name; there are: {', '.join(n for _, n, _ in there)}")
    return there[0][0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    try:
        import sounddevice as sd
    except (ImportError, OSError) as e:                     # (OSError: no PortAudio)
        raise SystemExit(f"{e}: venv-detect needs sounddevice (pip install -r requirements-detect.txt)") from None
    there = microphones(sd)
    if a.list:
        print("\n".join(name + (" (default)" if default else "") for _, name, default in there) or "none")
        return
    out = sys.stdout.buffer
    try:
        with sd.RawInputStream(device=choose(there, a.device), samplerate=RATE, channels=1, dtype="int16", blocksize=STEP) as sound:
            while True:
                out.write(bytes(sound.read(STEP)[0]))
                out.flush()
    except sd.PortAudioError as e:
        raise SystemExit(f"the microphone cannot be opened: {e}") from None
    except (BrokenPipeError, KeyboardInterrupt):            # (its reader has ended)
        pass


if __name__ == "__main__":
    main()
