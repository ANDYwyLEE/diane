"""A voice for Diane: words said aloud where somebody stands (`diane speak`).

The sound is made on this machine by a speech program (Piper in venv-speech, or any command of the site's that writes a
sound file), and goes out through a loudspeaker the settings name: a camera's (`sara speak`), or any command that plays
a file. What is said, and when, is an order of the owner: nothing here speaks by itself. Every sentence is kept in
DATA/spoken.jsonl."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

from . import config, sara

MOST = 300                  # characters of one sentence or two: some twenty seconds
MAKE_S, PLAY_S = 60, 120    # a speech program, a player that hang are ended


class SpeakError(Exception):
    """Why nothing was said, in words for the operator."""


def _log() -> Path:
    return config.DATA / "spoken.jsonl"


def spoken(since: float = 0.0) -> list[dict]:
    """What was said since a moment, oldest first."""
    try:
        lines = _log().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue                    # (a line cut by a full disk)
        if isinstance(row, dict) and row.get("t", 0) >= since:
            out.append(row)
    return out


def speaker(name: str) -> dict:
    known = config.current().speakers
    if name not in known:
        raise SpeakError(f"no loudspeaker {name!r} ([speech.speakers.NAME] in the settings; there are: "
                         f"{', '.join(known) or 'none'})")
    return known[name]


def voice(language: str | None = None, name: str | None = None) -> tuple[str, str]:
    """(language, voice) of a sentence: the language asked for, else the loudspeaker's own, the site's, the first voice."""
    s = config.current()
    if not s.speech_voices:
        raise SpeakError("there is no voice yet ([speech] voices in the settings: docs/INSTALL.md, A voice)")
    if language:
        if language not in s.speech_voices:
            raise SpeakError(f"no voice for {language!r} (there are: {', '.join(s.speech_voices)})")
        return language, s.speech_voices[language]
    for lang in ((speaker(name).get("language") if name else None), s.language, *s.speech_voices):
        if lang in s.speech_voices:
            return lang, s.speech_voices[lang]
    raise AssertionError


def _run(args: list, seconds: float, what: str, given: str | None = None) -> None:
    try:
        p = subprocess.run(args, input=given, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=seconds)
    except FileNotFoundError:
        raise SpeakError(f"{what}: {args[0]} is not there") from None
    except OSError as e:
        raise SpeakError(f"{what}: {e.strerror or e}") from None
    except subprocess.TimeoutExpired:
        raise SpeakError(f"{what} did not end within {seconds:g} s") from None
    if p.returncode:
        raise SpeakError(f"{what}: {(p.stderr or p.stdout).strip()[-300:] or f'ended with {p.returncode}'}")


def make(text: str, path: Path, language: str | None = None, name: str | None = None) -> tuple[str, str]:
    """The words as a sound file; (language, voice)."""
    s = config.current()
    text = " ".join(text.split())
    if not text:
        raise SpeakError("nothing to say")
    if len(text) > MOST:
        raise SpeakError(f"{len(text)} characters: say it in {MOST} at most")
    lang, v = voice(language, name)
    voices = config.DATA / "voices"
    python = s.speech_python or str(config.venv_python(config.HOME / "venv-speech"))
    command = s.speech_command or [python, "-m", "piper", "-m", "{voice}", "--data-dir", "{voices}", "-f", "{file}"]
    for a, b in (("{voice}", v), ("{voices}", str(voices)), ("{language}", lang), ("{file}", str(path))):
        command = [part.replace(a, b) for part in command]
    _run(command, MAKE_S, "the speech program", text + "\n")
    if not path.exists() or path.stat().st_size < 100:
        raise SpeakError("the speech program wrote no sound")
    return lang, v


def say(name: str, text: str, language: str | None = None) -> dict:
    """Say it through that loudspeaker; returns when it was heard there."""
    sp, most, t = speaker(name), config.current().speech_per_hour, time.time()
    lately = [r for r in spoken(t - 3600) if r.get("speaker") == name and r.get("ok")]
    if len(lately) >= most:
        raise SpeakError(f"{name} has spoken {len(lately)} times within the hour ([speech] per_hour = {most})")
    row = {"t": round(t, 1), "speaker": name, "text": " ".join(text.split())}
    try:
        with tempfile.TemporaryDirectory(prefix="diane-speak-") as d:
            path = Path(d) / "words.wav"
            row["language"], row["voice"] = make(text, path, language, name)
            row["began"] = round(time.time(), 1)
            if sp.get("camera"):
                try:
                    sara.run(["speak", sp["camera"], str(path)], timeout=PLAY_S)
                except sara.SaraError as e:
                    raise SpeakError(f"Sara: {e.message}") from None
                except subprocess.TimeoutExpired:
                    raise SpeakError(f"Sara did not end within {PLAY_S} s") from None
            else:
                _run([part.replace("{file}", str(path)) for part in sp["command"]], PLAY_S, f"the player of {name}")
        row["ok"], row["ended"] = True, round(time.time(), 1)
    except SpeakError as e:
        row["ok"], row["why"] = False, str(e)
        raise
    finally:
        config.DATA.mkdir(parents=True, exist_ok=True)
        with open(_log(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row
