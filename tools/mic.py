"""This computer's microphone as plain samples on the standard output (16-bit, mono, 16000 a second), on macOS and Windows:
src/diane/computer.py starts it with venv-detect's Python, whose PyAV opens the device. Linux has programs of its own for it.

  mic.py                      the default microphone
  mic.py --device Bose        the first one with this in its name
  mic.py --list               the microphones there are

macOS asks once whether the program Diane was started from may use the microphone; until somebody allows it (System Settings,
Privacy & Security, Microphone) it gives silence, or nothing at all."""
from __future__ import annotations

import argparse
import sys

RATE = 16000


def microphones(form: str) -> list[tuple[str, str, bool]]:
    """(what opens it, its name, whether it is the default) of each microphone."""
    from av.device import enumerate_input_devices
    out = []
    for d in enumerate_input_devices(form):
        kinds = getattr(d, "media_types", None)
        if kinds and "audio" not in kinds:                  # (a webcam's picture)
            continue
        name = d.description.split("  [uid:")[0].strip() or d.name
        out.append((f":{d.name}" if form == "avfoundation" else f"audio={d.name}", name, bool(d.is_default)))
    return out


def choose(there: list[tuple[str, str, bool]], wanted: str, form: str) -> str:
    if wanted:
        for opens, name, _ in there:
            if wanted.lower() in name.lower():
                return opens
        raise SystemExit(f"no microphone has {wanted!r} in its name; there are: {', '.join(n for _, n, _ in there) or 'none'}")
    if form == "avfoundation":
        return ":default"
    if not there:
        raise SystemExit("this computer has no microphone")
    return next((opens for opens, _, default in there if default), there[0][0])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    import av
    form = {"darwin": "avfoundation", "win32": "dshow"}.get(sys.platform)
    if form is None:
        raise SystemExit("mic.py is for macOS and Windows; elsewhere Diane takes the system's own programs")
    try:
        there = microphones(form)
    except (OSError, ImportError):                          # (Windows without any says "I/O error")
        there = []
    if a.list:
        print("\n".join(name + (" (default)" if default else "") for _, name, default in there) or "none")
        return
    try:
        sound = av.open(choose(there, a.device, form), format=form)
    except OSError as e:
        raise SystemExit(f"the microphone cannot be opened: {e.strerror or e}") from None
    plain = av.AudioResampler("s16", "mono", RATE)
    out = sys.stdout.buffer
    try:
        for frame in sound.decode(audio=0):
            for piece in plain.resample(frame):
                out.write(piece.to_ndarray().tobytes())
            out.flush()
    except (BrokenPipeError, KeyboardInterrupt):            # (its reader has ended)
        pass


if __name__ == "__main__":
    main()
