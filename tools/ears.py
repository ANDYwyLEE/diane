"""What is said to Diane aloud: microphones in, the sentences that begin with her name out (src/diane/listen.py starts it with
venv-detect's Python: faster-whisper brings both models).

  ears.py --model large-v3-turbo --device cuda:0 --name Diane --name 다이안 --mic 'office=["sara", "listen", "office"]'

Each microphone is a program that writes plain samples to its standard output (16-bit, mono, 16000 a second). Speech is cut out
of the sound on the processor (Silero), and each piece is written down here, on this machine (Whisper). A piece that does not
begin with one of the names is thrown away in this program: its words are not printed, not logged and not kept, and the sound of
none is ever written to a file. For some seconds after the name alone, and after an answer of hers, the name may be left out.

Out, one JSON line each: {"ready": true}, then of a microphone ("mic"):
  "event": "hears"    its sound has come           "event": "gone", "why"    it ended (started again in a while)
  "event": "silent"   for FLAT_S every sample was the same: no microphone sends that, it is switched off
  "event": "called"   the name alone was said: the next sentence, within WAIT_S, is taken without it
  "event": "asked", "text", "language", "probability", "ended"    a sentence for Diane; ended: when its last word was said;
                      "talk": true: it came without her name after an answer of hers (it may be meant for somebody else)
  "event": "passed", "seconds"    a piece that was not for her: how long it was, nothing else
In: {"mic": NAME, "deaf": true or false, "wait": seconds, "talk": true or false}: Diane speaks now, or has ended; wait: a
sentence that begins within so long is taken without the name: the question after the name alone, or (talk) the next word of a
conversation.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import threading
import time
import unicodedata

RATE = 16000
STEP_S = 0.25           # the sound is looked at this often
SILENCE_S = 0.65        # so long without speech: the sentence has ended
LONGEST_S = 20.0        # a longer piece (a radio) is cut here
FLAT_S = 10.0           # a camera whose microphone is off may send this instead of no sound (a Reolink: zeros)
WAIT_S = 10.0           # after the name alone, the next sentence is waited for so long
WORDS_BEFORE = 2        # this many words may stand before the name ("Bonjour Diane", "OK, hey Diane")
AGAIN_S = (3, 10, 30, 60)       # a microphone that ended is started again after these times


def plain(text: str) -> str:
    """Small letters without accents; as long as the text (each letter one), so a place in it is the same place."""
    return "".join((unicodedata.normalize("NFD", ch)[:1] if ord(ch) < 0x250 else ch).lower()[:1] or ch for ch in text)


def called(text: str, names: list[str], before: int = WORDS_BEFORE) -> str | None:
    """What was said after the name, "" for the name alone; None: not for her. The name is called first: no more than
    `before` words stand in front of it."""
    hay, found = plain(text), None
    for name in names:
        n = plain(name.strip())
        if not n:
            continue
        # Speech recognition writes 다이안아, or joins it to the next word: only a name in Latin letters ends at a word's end.
        for m in re.finditer(rf"(?<!\w){re.escape(n)}" + (r"(?!\w)" if n.isascii() else "[아야]?"), hay):
            if len(re.findall(r"\w+", hay[:m.start()])) <= before and (found is None or m.start() < found[0]):
                found = m.span()
            break
    if found is None:
        return None
    rest = re.sub(r"^\W+|[\s,]+$", "", text[found[1]:])
    again = called(rest, names, 0) if rest else None        # ("Diane! Diane, who is at the gate?")
    return rest if again is None else again


class Mic:
    """The pieces of speech in one microphone's sound."""

    def __init__(self, name: str, speech, take):
        """speech: samples -> [(first, last), ...]; take(name, samples, when the last word was said)."""
        import numpy as np
        self.np, self.name, self.speech, self.take = np, name, speech, take
        self.deaf, self.wait_until, self.talk = False, 0.0, False
        self.buf = np.zeros(0, np.float32)

    def hear(self, raw: bytes, now: float) -> None:
        """The next samples (16-bit), the last of them from this moment."""
        if self.deaf:
            self.buf = self.buf[:0]
            return
        self.buf = self.np.concatenate([self.buf, self.np.frombuffer(raw, "<i2").astype(self.np.float32) / 32768])
        parts = self.speech(self.buf)
        if not parts:
            self.buf = self.buf[-RATE // 2:]                # (the beginning of a first word is quiet)
            return
        first, last = parts[0][0], parts[-1][1]
        quiet = len(self.buf) - last
        if quiet >= RATE * (SILENCE_S - STEP_S) or len(self.buf) > RATE * LONGEST_S:
            piece, self.buf = self.buf[first:last], self.buf[:0]
            self.take(self.name, piece, now - quiet / RATE)

    def set_deaf(self, deaf: bool, now: float, wait: float = 0, talk: bool = False) -> None:
        self.deaf = deaf
        if not deaf:                                        # (the time runs from the end of her words)
            self.wait_until, self.talk = now + wait if wait else 0.0, talk


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="large-v3-turbo")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--models-dir")
    ap.add_argument("--name", action="append", default=[])
    ap.add_argument("--word", action="append", default=[], help="a name or a word that is said here, as a hint")
    ap.add_argument("--mic", action="append", default=[], metavar="NAME=JSON", help="NAME=[\"program\", \"argument\", ...]")
    ap.add_argument("--language", action="append", default=[], metavar="NAME=CODE")
    a = ap.parse_args()
    commands = {n: json.loads(c) for n, _, c in (m.partition("=") for m in a.mic)}
    languages = dict(x.split("=", 1) for x in a.language)
    lock, line = threading.Lock(), threading.Lock()
    for pipe in (sys.stdin, sys.stdout):                    # (Windows: a pipe is not UTF-8 by itself)
        pipe.reconfigure(encoding="utf-8")

    def say(row: dict) -> None:
        with line:
            sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    import ctranslate2
    import numpy as np
    from faster_whisper import WhisperModel
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    cuda = a.device.lower() != "cpu" and ctranslate2.get_cuda_device_count() > 0
    number = a.device.rsplit(":", 1)[-1]
    model = WhisperModel(a.model, device="cuda" if cuda else "cpu", device_index=int(number) if number.isdigit() else 0,
                         compute_type="float16" if cuda else "int8", download_root=a.models_dir)
    options = VadOptions(threshold=0.5, min_speech_duration_ms=250, min_silence_duration_ms=int(SILENCE_S * 1000), speech_pad_ms=200)

    def speech(x):
        return [(s["start"], s["end"]) for s in get_speech_timestamps(x, options)]

    def write_down(x, language):
        loud = float(np.sqrt((x ** 2).mean()))              # somebody far away is quiet: every piece is made as loud
        x = np.clip(x * (0.1 / max(1e-4, loud)), -1, 1)
        with lock:
            parts, info = model.transcribe(x, language=language or None, beam_size=5, hotwords=" ".join(a.name + a.word),
                                           condition_on_previous_text=False)
            return " ".join(p.text.strip() for p in parts).strip(), info.language, info.language_probability

    def take(name, piece, ended):
        mic = mics[name]
        text, language, sure = write_down(piece, languages.get(name))
        words, waited = called(text, a.name), ended - len(piece) / RATE < mic.wait_until
        if words is None and waited and re.search(r"\w", text):       # (a cough is no question)
            words = text
        if words is None:
            say({"mic": name, "event": "passed", "seconds": round(len(piece) / RATE, 1)})
        elif not re.search(r"\w", words):
            mic.wait_until, mic.talk = time.time() + WAIT_S + 5, False      # (Diane's sign sets it anew when it has ended)
            say({"mic": name, "event": "called", "ended": round(ended, 2)})
        else:
            talk = mic.talk and called(text, a.name) is None
            mic.wait_until = 0.0
            say({"mic": name, "event": "asked", "text": words, "language": language, "probability": round(sure, 2),
                 "ended": round(ended, 2), "talk": talk})

    mics = {n: Mic(n, speech, take) for n in commands}

    def follow(name, command):
        failed = 0
        while True:
            why, tail, came, flat = "", [], False, 0
            try:
                p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                threading.Thread(target=lambda: tail.append(p.stderr.read()[-300:]), daemon=True).start()
                while raw := p.stdout.read(int(RATE * STEP_S) * 2):
                    if not came:
                        came, failed = True, 0
                        say({"mic": name, "event": "hears"})
                    flat = flat + 1 if raw == raw[:2] * (len(raw) // 2) else 0
                    if flat == int(FLAT_S / STEP_S):
                        say({"mic": name, "event": "silent"})
                    if len(raw) % 2 == 0:
                        mics[name].hear(raw, time.time())
                p.wait()
                time.sleep(0.1)
                why = b"".join(tail).decode("utf-8", "replace").strip()
            except OSError as e:
                why = f"{command[0]}: {e.strerror or e}"
            say({"mic": name, "event": "gone", "why": why[-300:]})
            time.sleep(AGAIN_S[min(failed, len(AGAIN_S) - 1)])
            failed += 1

    say({"ready": True})
    for n, c in commands.items():
        threading.Thread(target=follow, args=(n, c), daemon=True).start()
    for row in sys.stdin:                                   # it ends when Diane does: her end of the pipe closes
        try:
            d = json.loads(row)
            mics[d["mic"]].set_deaf(bool(d["deaf"]), time.time(), float(d.get("wait") or 0), bool(d.get("talk")))
        except (ValueError, KeyError, TypeError):
            continue


if __name__ == "__main__":
    main()
