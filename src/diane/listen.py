"""Diane is asked aloud: a microphone of the settings hears her name, and the sentence after it is a question to her.

tools/ears.py (in venv-detect, on this machine) cuts the speech out of the sound, writes it down and throws away every piece
that does not begin with her name: its words never reach this program. What is for her goes to the chat's model with what she
knows (src/diane/chat.py: she may look at cameras), and the answer goes where the settings say: through a loudspeaker
(src/diane/speak.py), in writing to a channel (src/diane/notify.py), to the log. While she speaks she does not hear. A sentence
that several microphones hear is answered once. For some seconds after an answer the talk goes on without her name. Whoever
stands there may ask; nobody is the owner by their voice, so nothing is corrected and nothing is ordered this way. Off until a
microphone is named."""
from __future__ import annotations

import json
import logging
import math
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path

from . import chat, computer, config, notify, speak
from .words import w

log = logging.getLogger("diane.listen")

AGAIN_S = (5, 30, 120, 600)     # the ears that ended are started again after these times
READY_S = 180                   # the speech model is loaded (the first time: fetched) within this
OLD_S = 45.0                    # a question that waited so long is not answered any more: nobody stands there now
ENDED_S = 0.4                   # the last of her words has left the room
LOOK_S = 0.1                    # whether another program of hers speaks is looked at so often
WAIT_S = 10.0                   # after her name alone, the question is waited for so long
TALK_OLD_S = 600                # what was said longer ago is no part of the conversation any more
SAME_S = 3.0                    # two microphones that hear the same words within this heard one person


def sign(path: Path) -> None:
    """Two short tones: she has heard her name."""
    rate, out = 16000, bytearray()
    for tone in (660, 880):
        n = int(0.16 * rate)
        out += b"".join(struct.pack("<h", int(11000 * math.sin(2 * math.pi * tone * i / rate) * math.sin(math.pi * i / n) ** 2))
                        for i in range(n))
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes(bytes(out))


class Listener:
    def __init__(self, asker: chat.Asker, notifier=None, session=None, stop: threading.Event | None = None, tell=None):
        """notifier: the channels, for answers in writing. session: Diane's session, told in a line what was asked and
        answered. tell(words): for `diane listen --try`."""
        self.s, self.asker, self.session = config.current(), asker, session
        self.stop, self.tell = stop or threading.Event(), tell or (lambda words: None)
        self.p: subprocess.Popen | None = None
        self.asked: queue.Queue = queue.Queue(maxsize=3)
        self.answered: deque = deque(maxlen=1000)           # (microphone, when): the limit of the hour
        self.history: dict[tuple, deque] = {}               # one conversation where the same answers are heard: (when, who, words)
        self.notifier = notifier
        self.speaking, self.closing = set(), threading.Lock()   # who speaks now: "her" (an answer), "other" (diane speak)
        self.passed, self.lately = 0, deque(maxlen=20)      # lately: what the microphones gave, (when, which, what, words)
        self.folder = Path(tempfile.mkdtemp(prefix="diane-listen-"))
        self.sign = self.folder / "sign.wav"
        sign(self.sign)

    # --- the ears
    def command(self) -> list[str]:
        python = self.s.vision_python or str(config.venv_python(config.HOME / "venv-detect"))
        out = [python, str(config.HOME / "tools" / "ears.py"), "--model", self.s.listen_model,
               "--device", str(self.s.listen_device or self.s.vision_device), "--models-dir", str(config.HOME / "models" / "whisper")]
        for name in self.s.listen_names:
            out += ["--name", name]
        for word in self.s.listen_words:
            out += ["--word", word]
        for name, m in self.s.mics.items():
            try:
                command = m.get("command") or (computer.microphone(m["computer"]) if m.get("computer") else
                                               [self.s.sara_command, "listen", m["camera"]])
            except computer.ComputerError as e:             # (the others are heard all the same)
                log.warning("listen: %s is not heard: %s", name, e)
                self.tell(f"{name} is not heard: {e}")
                continue
            out += ["--mic", f"{name}=" + json.dumps(command)]
            out += ["--language", f"{name}={m['language']}"] if m["language"] else []
        return out

    def run(self) -> None:
        self.worker = threading.Thread(target=self.answers, name="listen-answers", daemon=True)
        self.worker.start()
        threading.Thread(target=self.others, name="listen-others", daemon=True).start()
        failed = 0
        while not self.stop.is_set():
            began = time.time()
            try:
                self.hear()
            except Exception as e:
                log.warning("listen: %s", str(e)[:200])
            if self.stop.is_set():
                return
            failed = 0 if time.time() - began > 600 else failed + 1
            log.warning("listen: the ears ended (DATA/ears.log); started again in %d s", AGAIN_S[min(failed, 4) - 1])
            self.stop.wait(AGAIN_S[min(failed, 4) - 1])

    def hear(self) -> None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        with open(config.DATA / "ears.log", "w", encoding="utf-8") as err:
            self.p = p = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True,
                                          encoding="utf-8", errors="replace", bufsize=1)
        late = threading.Timer(READY_S, p.kill)             # (a model that cannot be fetched, a graphics card that hangs)
        late.daemon = True
        late.start()
        try:
            for line in p.stdout:
                late.cancel()
                if line.startswith("{"):
                    self.event(json.loads(line))
        finally:
            late.cancel()
            p.kill()
            p.wait()
            for pipe in (p.stdin, p.stdout):
                try:
                    pipe.close()
                except OSError:                             # (a word to ears that have ended)
                    pass

    def close(self) -> None:
        self.stop.set()
        if self.p and self.p.poll() is None:
            self.p.kill()
        shutil.rmtree(self.folder, ignore_errors=True)

    def event(self, d: dict) -> None:
        what, mic = d.get("event"), d.get("mic")
        if d.get("ready"):
            self.tell("the speech model is loaded")
        elif what == "hears":
            log.info("listen: %s hears", mic)
            self.tell(f"{mic} hears: say \"{self.s.listen_names[0]}, ...\"")
        elif what == "gone":
            log.warning("listen: %s has no sound (tried again): %s", mic, str(d.get("why"))[:200])
            self.tell(f"{mic} has no sound (tried again): {d.get('why')}")
        elif what == "silent":
            where = self.allowed(mic)
            log.warning("listen: %s sends nothing but silence: %s", mic, where)
            self.tell(f"{mic} sends nothing but silence: {where}")
        elif what == "passed":
            self.passed += 1
            self.tell(f"{mic}: {d['seconds']} s of speech without the name, thrown away")
        elif what in ("called", "asked"):
            if self.heard_twice(d):
                self.tell(f"{mic}: the same words, answered already")
                return
            try:
                self.asked.put_nowait(d)
            except queue.Full:
                log.warning("listen: %s asked faster than she answers: left out", mic)

    def allowed(self, mic: str) -> str:
        """Where a microphone that gives only silence is switched on."""
        if self.s.mics.get(mic, {}).get("camera"):
            return "its microphone is switched on in the camera's own settings"
        if sys.platform == "darwin":
            return "macOS lets no program hear before it is allowed (System Settings, Privacy & Security, Microphone)"
        return "is the microphone muted, or not allowed to this program?"

    def heard_twice(self, d: dict) -> bool:
        """Whether another microphone gave the same words just now (or her name alone, called once)."""
        twice = any(mic != d["mic"] and self.same(d, t, what, words) for t, mic, what, words in self.lately)
        self.lately.append((d["ended"], d["mic"], d["event"], d.get("text", "")))
        return twice

    @staticmethod
    def same(d: dict, t: float, what: str, words: str) -> bool:
        return abs(t - d["ended"]) < SAME_S and what == d["event"] and (
            what == "called" or SequenceMatcher(None, words.lower(), d.get("text", "").lower()).ratio() >= 0.5)

    def with_(self, d: dict) -> set[str]:
        """The microphones that heard this sentence."""
        return {d["mic"]} | {mic for t, mic, what, words in list(self.lately) if self.same(d, t, what, words)}

    def said(self, mic: str) -> list[tuple[str, str]]:
        """The conversation so far, where this microphone's answers are heard."""
        old = time.time() - TALK_OLD_S
        return [(who, words) for t, who, words in self.history.get(tuple(self.s.mics[mic]["answer"]), ()) if t > old]

    def deaf(self, on: bool, wait: float = 0, talk: bool = False, mics=(), who: str = "her") -> None:
        """No microphone hears her speak. wait: `mics` take the next sentence without her name when it begins within so many
        seconds: the question after her name, or (talk) the next one after her answer. who: the ears open when nobody speaks."""
        with self.closing:
            (self.speaking.add if on else self.speaking.discard)(who)
            if self.speaking and not on:
                return
            for name in self.s.mics:
                try:
                    self.p.stdin.write(json.dumps({"mic": name, "deaf": on, "wait": wait if name in mics else 0, "talk": talk}) + "\n")
                    self.p.stdin.flush()
                except (OSError, ValueError, AttributeError):
                    return

    def others(self) -> None:
        """The ears are closed too while `diane speak` speaks, in a program of its own: a sentence of the operator's through the
        loudspeaker of a room was heard there and answered as a question (2026-12-30)."""
        while not self.stop.wait(LOOK_S):
            on = speak.speaking()
            if on != ("other" in self.speaking):
                self.stop.wait(0 if on else ENDED_S)
                self.deaf(on, who="other")

    # --- the answers
    def answers(self) -> None:
        while not self.stop.is_set():
            try:
                d = self.asked.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.answer(d)
            except Exception as e:                          # (one question that failed is not the end of the listening)
                log.warning("listen: %s: %s: %s", d.get("mic"), type(e).__name__, str(e)[:200])
                self.tell(f"no answer: {e}")

    def speakers(self, mic: str) -> list[str]:
        return [a for a in self.s.mics[mic]["answer"] if a in self.s.speakers]

    def _signal(self, d: dict) -> None:
        mic, wait = d["mic"], WAIT_S if d["event"] == "called" else 0
        self.deaf(True)
        try:
            speak.play(self.speakers(mic)[0], self.sign)
            time.sleep(ENDED_S)
        except speak.SpeakError as e:
            log.warning("listen: %s: the sign: %s", mic, e)
        finally:
            self.deaf(False, wait, mics=self.with_(d))

    def language(self, mic: str, d: dict) -> str:
        """The language it was asked in, where there is a voice for it; else the loudspeaker's, the site's."""
        aloud, sure = self.speakers(mic), d.get("probability", 1) >= 0.5
        if sure and d.get("language") and (not aloud or d["language"] in self.s.speech_voices):
            return d["language"]
        return speak.voice(None, aloud[0])[0] if aloud and self.s.speech_voices else self.s.language

    def answer(self, d: dict) -> None:
        mic, now = d["mic"], time.time()
        m, aloud = self.s.mics[mic], self.speakers(mic)
        if now - d["ended"] > OLD_S:
            return
        if sum(1 for name, t in self.answered if name == mic and t > now - 3600) >= self.s.listen_per_hour:
            log.warning("listen: %s has been answered %d times within the hour ([listen] per_hour): not answered", mic,
                        self.s.listen_per_hour)
            self.tell("the limit of the hour ([listen] per_hour) is reached: not answered")
            return
        only_called = d["event"] == "called"
        sign_ = threading.Thread(target=self._signal, args=(d,), name="listen-sign", daemon=True)
        if aloud:
            sign_.start()
        if only_called:
            self.tell(f"{mic}: her name; the next sentence is the question")
        else:
            self.answered.append((mic, now))
            self.tell(f"{mic} [{d.get('language')}] {d['text']}")
            lang = self.language(mic, d)
            where = m["about"] or (f"by the camera {m['camera']}" if m.get("camera") else mic)
            try:
                out = self.asker.answer(chat.Question(chat=f"aloud:{mic}", text=d["text"], language=lang, aloud=where,
                                                      spoken=bool(aloud), talk=bool(d.get("talk")), who=f"somebody ({where})",
                                                      orders=m.get("orders", "") if self.session is not None else ""),
                                        self.said(mic))
                out.text = out.text.strip() or ("" if d.get("talk") else w("chat_error", lang))
            except Exception as e:
                log.warning("listen: %s: the model gave no answer: %s", mic, str(e)[:200])
                out = chat.Out(w("chat_error", lang))
        if aloud:
            sign_.join()
        if not only_called and not out.text:                # (not for her: nothing of it is kept, and the talk is over)
            self.tell(f"{mic}: that was not for her: no answer")
            return
        if not only_called:                                 # (a short sentence is easily taken for another language: the
            spoken = out.language.strip().lower()[:2]       # voice is that of the answer's own words)
            self.give(mic, d, out, spoken if spoken in self.s.speech_voices else lang, aloud)

    def give(self, mic: str, d: dict, out: chat.Out, lang: str, aloud: list[str]) -> None:
        """The answer, to every place the settings name."""
        text, went, first = speak.fit(out.text) if aloud else out.text, [], []
        for way in self.s.mics[mic]["answer"]:
            if way == "console":
                log.info("listen: %s: «%s» Diane: «%s»", mic, d["text"][:400], out.text)
                went.append(way)
            elif way not in aloud:
                item = notify.Item(kind="message", camera="", title=f"🎤 «{notify.cut(d['text'], 300)}»\n{out.text}", text="",
                                   t_start=time.time(), picture=out.photos[0][0] if out.photos else None, urgent=True, said=True)
                sent = self.notifier.send_to(way, item) if self.notifier else "error: no channels"
                went += [way] if not sent.startswith("error") else []
                if sent.startswith("error"):
                    log.warning("listen: %s: the answer to %s: %s", mic, way, sent[:200])

        def say(name: str) -> None:
            try:
                first.append(speak.say(name, text, lang, answers={"mic": mic, "asked": d["text"][:500]})["began"])
                went.append(name)
            except speak.SpeakError as e:
                log.warning("listen: %s: the answer through %s: %s", mic, name, e)
                self.tell(f"not said through {name}: {e}")
        if aloud:
            self.deaf(True)
            try:
                ways = [threading.Thread(target=say, args=(name,), daemon=True) for name in aloud]
                for t in ways:
                    t.start()
                for t in ways:
                    t.join()
                time.sleep(ENDED_S)
            finally:                                        # (who has not heard her answer does not talk on)
                self.deaf(False, max(0.0, self.s.listen_talk_s) if first else 0, talk=True, mics=self.with_(d))
        said = self.history.setdefault(tuple(self.s.mics[mic]["answer"]), deque(maxlen=2 * max(0, self.s.chat_history)))
        said += [(time.time(), "somebody there", d["text"][:300]), (time.time(), "Diane", text[:300])]
        took = min(first, default=time.time()) - d["ended"]
        log.info("listen: %s was answered (%s), %.1f s after the last word ($%.4f)", mic, ", ".join(went) or "nowhere", took, out.cost)
        self.tell(f"Diane: {text}  ({', '.join(went) or 'went nowhere'}; {took:.1f} s after the last word, ${out.cost:.4f})")
        may = self.s.mics[mic].get("orders")
        if self.session is not None and may and out.pass_on:
            how = f'diane speak {aloud[0]} "..."' if aloud else f"where the answer went ({', '.join(went) or 'nowhere'})"
            self.session.submit(f"[Aloud - {mic}] ORDER of somebody there: «{out.pass_on}» (heard: «{d['text'][:400]}»; the chat "
                                f"model said: «{text}»). What may be ordered there aloud, by the settings: «{may}». "
                                f"If it is within that and the owner's orders, do it now; then say there in one short sentence "
                                f"how it went: {how}")
        elif self.session is not None:
            self.session.submit(f"[Aloud - {mic}] somebody there asked: «{d['text'][:400]}» — the chat model answered "
                                f"({', '.join(went) or 'nowhere: it failed'}): «{text}» (nothing to do, unless the answer was wrong)")
