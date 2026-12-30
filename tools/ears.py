"""What is said to Diane aloud: microphones in, the sentences that begin with her name out (src/diane/listen.py starts it with
venv-detect's Python: faster-whisper brings both models).

  ears.py --model large-v3-turbo --device cuda:0 --name Diane --name 다이안 --mic 'office=["sara", "listen", "office"]'

Each microphone is a program that writes plain samples to its standard output (16-bit, mono, 16000 a second). Speech is cut out
of the sound on the processor (Silero), and each piece is written down here, on this machine (Whisper). A piece that does not
begin with one of the names is thrown away in this program: its words are not printed, not logged and not kept, and the sound of
none is ever written to a file. A noise is no call: a doubtful piece is written down a second time. For some seconds after the
name alone, and after an answer of hers, the name may be left out.

Out, one JSON line each: {"ready": true}, then of a microphone ("mic"):
  "event": "hears"    its sound has come           "event": "gone", "why"    it ended (started again in a while)
  "event": "silent"   for FLAT_S every sample was the same, or none came at all: switched off, or not allowed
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
from difflib import SequenceMatcher

RATE = 16000
STEP_S = 0.25           # the sound is looked at this often
SILENCE_S = 0.65        # so long without speech: the sentence has ended
LONGEST_S = 20.0        # a longer piece (a radio) is cut here
FLAT_S = 10.0           # a camera whose microphone is off may send this instead of no sound (a Reolink: zeros)
WAIT_S = 10.0           # after the name alone, the next sentence is waited for so long
DOUBT = -0.7            # the speech model's own measure of a sentence (avg_logprob): under it, it guessed
ALIKE = 0.7             # a second writing sounds like her name from here on (noises reached 0.67)
WORDS_BEFORE = 2        # this many words may stand before the name ("Bonjour Diane", "OK, hey Diane")
NONE_S = 20             # no sample at all within this is told as silence (macOS waits for somebody's yes at the screen)
AGAIN_S = (3, 10, 30, 60)       # a microphone that ended is started again after these times
HUM_HZ, TAPS = 130, 641         # what is lower is taken out: the hum of the mains (50 and 100 Hz), engines, wind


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


# Hangul as letters (each syllable: a first sound, a vowel, a last sound), so that names and words of both scripts compare.
FIRST = "g kk n d tt r m b pp s ss  j jj ch k t p h".split(" ")
VOWEL = "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split()
LAST = ["", *"k k k n n n t l k m p l l p l m p p t t ng t t k t p t".split()]


def sound(text: str) -> str:
    out = ""
    for ch in text:
        k = ord(ch) - 0xAC00
        out += FIRST[k // 588] + VOWEL[k % 588 // 28] + LAST[k % 28] if 0 <= k < 11172 else plain(ch)
    return re.sub(r"\W+", "", out)


def alike(text: str, names: list[str], before: int = WORDS_BEFORE) -> float:
    """How much the beginning of the text sounds like one of the names (0 to 1), from any of its first words on."""
    words, best = re.findall(r"\w+", text), 0.0
    for first in range(min(before + 1, len(words))):
        said = sound("".join(words[first:]))
        for name in filter(None, map(sound, names)):
            for more in (-1, 0, 1):
                best = max(best, SequenceMatcher(None, said[:len(name) + more], name, autojunk=False).ratio())
    return best


def begun(text: str, names: list[str]) -> bool:
    """Whether every word is a name or only the beginning of one ("다이안 다이안 다"), or there is none."""
    return all(any(plain(n.strip()).startswith(word) for n in names) for word in re.findall(r"\w+", plain(text)))


def hint(names: list[str], words: list[str]) -> str:
    """What the speech model is told to expect: her names, then the words of the site. Measured on made voices: with
    words, commas between them all (a name of the site written down right 89 times of 96, against 84 with spaces and 74
    without the words); her names alone are heard best with spaces."""
    return ", ".join(names + words) if words else " ".join(names)


class Mic:
    """The pieces of speech in one microphone's sound."""

    def __init__(self, name: str, speech, take):
        """speech: samples -> [(first, last), ...]; take(name, samples, when the last word was said)."""
        import numpy as np
        self.np, self.name, self.speech, self.take = np, name, speech, take
        self.deaf, self.wait_until, self.talk = False, 0.0, False
        self.buf = np.zeros(0, np.float32)
        # Speech needs nothing under 130 Hz (a telephone gives it from 300 on), and each piece is made equally loud: where a
        # camera hums, the hum was what was made loud. Of 80 calls from far away in the hum of one 31 were heard, 74 without.
        t = np.arange(TAPS) - TAPS // 2
        low = 2 * HUM_HZ / RATE * np.sinc(2 * HUM_HZ / RATE * t) * np.hamming(TAPS)
        self.high = ((t == 0) - low / low.sum()).astype(np.float32)
        self.before = np.zeros(TAPS - 1, np.float32)

    def hear(self, raw: bytes, now: float) -> None:
        """The next samples (16-bit), the last of them from this moment."""
        x = self.np.concatenate([self.before, self.np.frombuffer(raw, "<i2").astype(self.np.float32) / 32768])
        self.before = x[1 - TAPS:]
        if self.deaf:
            self.buf = self.buf[:0]
            return
        self.buf = self.np.concatenate([self.buf, self.np.convolve(x, self.high, "valid")])
        parts = self.speech(self.buf)
        if not parts:
            self.buf = self.buf[-RATE // 2:]                # (the beginning of a first word is quiet)
            return
        first, last = parts[0][0], parts[-1][1]
        quiet = len(self.buf) - last
        if quiet >= RATE * (SILENCE_S - STEP_S) or len(self.buf) > RATE * LONGEST_S:
            piece, self.buf = self.buf[first:last], self.buf[:0]
            self.take(self.name, piece, now - (quiet + TAPS // 2) / RATE)       # (the filter is half its length late)

    def set_deaf(self, deaf: bool, now: float, wait: float = 0, talk: bool = False) -> None:
        self.deaf = deaf
        if not deaf:                                        # (the time runs from the end of her words)
            self.wait_until, self.talk = now + wait if wait else 0.0, talk


def follow(name: str, command: list[str], mic: Mic, say) -> None:
    """A microphone's program for as long as the ears run: started again whenever it ends."""
    failed = 0
    while True:
        why, tail, came, flat = "", [], False, 0
        try:
            p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            threading.Thread(target=lambda: tail.append(p.stderr.read()[-300:]), daemon=True).start()
            late = threading.Timer(NONE_S, say, [{"mic": name, "event": "silent"}])
            late.daemon = True
            late.start()
            while raw := p.stdout.read(int(RATE * STEP_S) * 2):
                if not came:
                    late.cancel()
                    came, failed = True, 0
                    say({"mic": name, "event": "hears"})
                flat = flat + 1 if raw == raw[:2] * (len(raw) // 2) else 0
                if flat == int(FLAT_S / STEP_S):
                    say({"mic": name, "event": "silent"})
                if len(raw) % 2 == 0:
                    mic.hear(raw, time.time())
            late.cancel()
            p.wait()
            time.sleep(0.1)
            why = b"".join(tail).decode("utf-8", "replace").strip()
        except OSError as e:
            why = f"{command[0]}: {e.strerror or e}"
        say({"mic": name, "event": "gone", "why": why[-300:]})
        time.sleep(AGAIN_S[min(failed, len(AGAIN_S) - 1)])
        failed += 1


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

    def write_down(x, language, **more):
        with lock:
            parts, info = model.transcribe(x, language=language or None, beam_size=5, condition_on_previous_text=False, **more)
            parts = list(parts)
            return " ".join(p.text.strip() for p in parts).strip(), info, min((p.avg_logprob for p in parts), default=-9.0)

    # The hint makes the speech model hear her name in a noise: a camera pushed over a desk, a cough and running water become
    # "다이안 다이안 다". Without the hint such a noise is "Oh" or "Thank you", and a real call still sounds like her name.
    # (Of 211 everyday noises that passed for speech 44 were her name, and none with this; of 190 calls 182 are still heard.)
    def really(x) -> bool:
        latin = [n for n in a.name if n.isascii()]
        hangul = [n for n in a.name if any("\uac00" <= ch <= "\ud7a3" for ch in n)]
        for language in [code for code, there in (("en", latin), ("ko", hangul)) if there] or [None]:
            if alike(write_down(x, language, temperature=0.0)[0], a.name) >= ALIKE:
                return True
        return False

    def take(name, piece, ended):
        mic = mics[name]
        loud = float(np.sqrt((piece ** 2).mean()))          # somebody far away is quiet: every piece is made as loud
        piece = np.clip(piece * (0.1 / max(1e-4, loud)), -1, 1)
        text, info, clear = write_down(piece, languages.get(name), hotwords=hint(a.name, a.word))
        language, sure = info.language, info.language_probability
        named, waited = called(text, a.name), ended - len(piece) / RATE < mic.wait_until
        words = named
        if named is not None and (begun(named, a.name) or clear < DOUBT):
            words = None if not really(piece) else "" if begun(named, a.name) else named
        elif named is None and waited and clear >= DOUBT and re.search(r"\w", text):      # (a cough is no question)
            words = text
        if words is None:
            say({"mic": name, "event": "passed", "seconds": round(len(piece) / RATE, 1)})
        elif not re.search(r"\w", words):
            mic.wait_until, mic.talk = time.time() + WAIT_S + 5, False      # (Diane's sign sets it anew when it has ended)
            say({"mic": name, "event": "called", "ended": round(ended, 2)})
        else:
            talk = mic.talk and named is None
            mic.wait_until = 0.0
            say({"mic": name, "event": "asked", "text": words, "language": language, "probability": round(sure, 2),
                 "ended": round(ended, 2), "talk": talk})

    mics = {n: Mic(n, speech, take) for n in commands}

    say({"ready": True})
    for n, c in commands.items():
        threading.Thread(target=follow, args=(n, c, mics[n], say), daemon=True).start()
    for row in sys.stdin:                                   # it ends when Diane does: her end of the pipe closes
        try:
            d = json.loads(row)
            mics[d["mic"]].set_deaf(bool(d["deaf"]), time.time(), float(d.get("wait") or 0), bool(d.get("talk")))
        except (ValueError, KeyError, TypeError):
            continue


if __name__ == "__main__":
    main()
