"""Diane is asked aloud: tools/ears.py (made-up speech models: what is not for her never leaves it) and src/diane/listen.py (made-up
ears, a chat model that gives what it is told, a speech program and a player that note what they were given)."""
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import MethodType, SimpleNamespace

import numpy as np
import pytest
from diane import chat, cli, computer, config, listen, speak
from test_speak import VOICE

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("ears", ROOT / "tools" / "ears.py")
ears = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ears)

NAMES = config.Settings().listen_names


@pytest.mark.parametrize("text,words", [
    ("Diane, is the gate open?", "is the gate open?"), ("Hey Diane, what time is it?", "what time is it?"),
    ("bonjour diane il est quelle heure", "il est quelle heure"), ("Diané, tu es là ?", "tu es là ?"),
    ("다이안, 지금 대문에 누가 있어?", "지금 대문에 누가 있어?"), ("다이안아 뒤뜰은 어때?", "뒤뜰은 어때?"),
    ("헤이 다이안지금 몇 시야", "지금 몇 시야"), ("Diane.", ""), ("다이안, 다이안, 다이안", ""),
    ("Diane! Diane, who is there?", "who is there?"), ("Diane, is Diana there?", "is Diana there?"),
    ("다이안, 왜?", "왜?"), ("Diane, did a car come in?", "did a car come in?"),
    ("The dining room is open until ten.", None), ("Dianella is a plant", None), ("", None),
    ("I told you yesterday that Diane was here", None), ("Il y a du monde ce soir", None)])
def test_what_is_for_her(text, words):
    assert ears.called(text, NAMES) == words


@pytest.mark.parametrize("again,hers", [
    ("다이안", True), ("타이안", True), ("Taiyan.", True), ("Diana?", True), ("Bonjour Diane", True), ("다이안 줄리앙 언제", True),
    ("Thank you.", False), ("감사합니다", False), ("다음 영상에서 만나요", False), ("Oh", False), ("I don't know.", False), ("", False)])
def test_a_second_writing_tells_a_call_from_a_noise(again, hers):
    assert (ears.alike(again, NAMES) >= ears.ALIKE) == hers


def test_a_name_only_begun_is_no_question():
    assert ears.begun("", NAMES) and ears.begun("다", NAMES) and ears.begun("Di", NAMES) and ears.begun("Dian 다이안 다이.", NAMES)
    assert not ears.begun("왜?", NAMES) and not ears.begun("did a car come?", NAMES) and not ears.begun("별일 없어?", NAMES)


def test_the_hint_for_the_speech_model():
    assert ears.hint(["Diane", "다이안"], []) == "Diane 다이안"
    assert ears.hint(["Diane", "다이안"], ["Camille", "gate"]) == "Diane, 다이안, Camille, gate"


def test_the_hum_of_the_mains_is_taken_out():
    """What comes in pieces is filtered as one sound: nothing of 50 Hz is left, a voice's sounds are as they were."""
    def through(hz):
        seen, wave = [], 8000 * np.sin(2 * np.pi * hz * np.arange(16000) / 16000)
        mic = ears.Mic("hall", lambda x: seen.append(x[-4000:]) or [], None)
        for i in range(0, 16000, 4000):
            mic.hear(wave[i:i + 4000].astype("<i2").tobytes(), 0.0)
        x = np.concatenate(seen[1:])
        return x.std() / (wave.std() / 32768), np.abs(np.diff(x)).max() / (np.abs(np.diff(wave)).max() / 32768)
    assert through(50)[0] < 0.01 and through(100)[0] < 0.1
    assert through(200) == pytest.approx((1, 1), abs=0.03) and through(1000) == pytest.approx((1, 1), abs=0.03)


def test_pieces_of_speech_and_none_while_she_speaks():
    def speech(x):                                          # speech: where the samples are loud
        at = np.flatnonzero(np.abs(x) > 0.02)
        return [(int(at[0]), int(at[-1]) + 1)] if len(at) else []
    took = []
    mic = ears.Mic("hall", speech, lambda name, piece, ended: took.append((name, round(len(piece) / 16000, 2), ended)))
    quiet, loud = np.zeros(4000, "<i2").tobytes(), np.tile([900, -900], 2000).astype("<i2").tobytes()

    def hear(*steps, at=100.0):
        for i, raw in enumerate(steps):
            mic.hear(raw, at + 0.25 * (i + 1))
    hear(quiet, quiet, quiet, loud, loud, loud, loud, quiet, quiet, quiet)
    assert took == [("hall", 1.0, 101.75)] and len(mic.buf) <= 8000
    mic.set_deaf(True, 200)
    hear(loud, loud, quiet, quiet, quiet)
    mic.set_deaf(False, 210)
    hear(quiet, quiet)
    assert len(took) == 1
    hear(*[loud] * 90)                                      # a radio: cut, not kept for ever
    assert len(took) == 2 and took[1][1] <= ears.LONGEST_S + 0.5
    mic.wait_until = 1.0
    mic.set_deaf(False, 300, wait=10)                       # her sign after the name alone: the question comes now
    assert mic.wait_until == 310 and not mic.talk
    mic.set_deaf(True, 305)
    mic.set_deaf(False, 306)                                # answered (another microphone gave the question)
    assert mic.wait_until == 0
    mic.set_deaf(False, 320, wait=8, talk=True)             # her answer has ended: the talk goes on
    assert mic.wait_until == 328 and mic.talk


FAKE = {"ctranslate2.py": "def get_cuda_device_count(): return 0\n",
        "faster_whisper/__init__.py": """import json, os
from types import SimpleNamespace as N
class WhisperModel:
    def __init__(self, *a, **k): self.said = json.loads(os.environ["SAID"])
    def transcribe(self, x, hotwords=None, **k):
        if hotwords is None:                                # a second writing, without the hint
            return [N(text=self.again, avg_logprob=-0.9)], N(language="en", language_probability=0.9)
        text, self.again, clear = self.said.pop(0)
        return [N(text=text, avg_logprob=clear)], N(language="en", language_probability=0.9)
""",
        "faster_whisper/vad.py": """import numpy as np
class VadOptions:
    def __init__(self, **k): pass
def get_speech_timestamps(x, options):
    at = np.flatnonzero(x)
    return [{"start": int(at[0]), "end": int(at[-1]) + 1}] if len(at) else []
"""}


def test_only_what_is_for_her_leaves_the_ears(tmp_path):
    (tmp_path / "faster_whisper").mkdir()
    for name, text in FAKE.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    said = [["the safe is behind the picture", "", -0.2], ["Diane", "Diana.", -0.9], ["who is at the gate?", "", -0.2],
            ["see you tomorrow then", "", -0.2], ["Diane, 고마워", "", -0.2], ["and now?", "", -0.2],
            ["Diane Diane Diane Di", "Thank you.", -0.6]]                                    # (the last: a noise)
    mic = ("import sys, time\nsys.stdout.buffer.write(bytes(352000))\nfor i in range(7):\n    if i == 5: sys.stdout.flush(); time.sleep(1.5)\n    sys.stdout.buffer.write(b'\\x10\\x20' * 8000 + bytes(32000))\n"
           "sys.stderr.write('the camera ended the sound')")
    p = subprocess.Popen([sys.executable, str(ROOT / "tools" / "ears.py"), "--name", "Diane", "--mic",
                          "hall=" + json.dumps([sys.executable, "-c", mic])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONPATH": str(tmp_path), "SAID": json.dumps(said), "PYTHONIOENCODING": "ascii"})
    rows, over = [], threading.Timer(30, p.kill)
    over.start()
    for line in p.stdout:
        rows.append(json.loads(line))
        if rows[-1].get("text") == "고마워":                 # her answer has ended: for ten minutes the name may be left out
            p.stdin.write('{"mic": "hall", "deaf": false, "wait": 600, "talk": true}\n')
            p.stdin.flush()
        if rows[-1].get("event") == "gone":
            break
    over.cancel()
    p.stdin.close()                                         # Diane ended: so do they
    assert p.wait(10) == 0
    assert [r.get("event") for r in rows] == [None, "hears", "silent", "passed", "called", "asked", "passed", "asked",
                                             "asked", "passed", "gone"]
    assert [r["text"] for r in rows if r.get("event") == "asked"] == ["who is at the gate?", "고마워", "and now?"]
    assert [r["talk"] for r in rows if r.get("event") == "asked"] == [False, False, True]
    everything = json.dumps(rows) + p.stderr.read()
    assert "safe" not in everything and "tomorrow" not in everything and rows[-1]["why"] == "the camera ended the sound"


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "voice.py").write_text(VOICE, encoding="utf-8")
    (tmp_path / "player.py").write_text("import os, sys; open(sys.argv[2], 'a').write(os.path.basename(sys.argv[1]) + '\\n')")
    made, played, asked, lines = tmp_path / "made", tmp_path / "played", [], []
    speakers = config._speakers({"office": {"command": [sys.executable, str(tmp_path / "player.py"), "{file}", str(played)]}})
    s = config.Settings(
        language="en", speech_voices={"en": "en_GB-one", "ko": "ko_KR-two"}, speech_per_hour=1, listen_per_hour=3,
        speech_command=[sys.executable, str(tmp_path / "voice.py"), "{voice}", "{file}", str(made)], speakers=speakers,
        mics=config._mics({"office": {"about": "the owner's office", "camera": "cam"}}, ["cam", "yard"], ["office"], speakers, []))
    monkeypatch.setattr(config, "_current", [s])
    monkeypatch.setattr(listen, "ENDED_S", 0)

    def answer(q, history):
        asked.append((q, history))
        if "break" in q.text:
            raise RuntimeError("no model")
        if "supper" in q.text:
            return chat.Out("", cost=0.01)
        if "Multiple" in q.text:                                         # (a Korean word taken for an English one)
            return chat.Out("누구 말씀이세요?", cost=0.01, language="ko")
        return chat.Out("Nobody is there. " + "The road is empty. " * 30, photos=[("gate.jpg", "", {})], cost=0.01)
    sent = []
    ear = listen.Listener(SimpleNamespace(answer=answer), SimpleNamespace(send_to=lambda to, item: sent.append((to, item)) or "sent"),
                          SimpleNamespace(submit=lines.append))
    monkeypatch.setattr(ear, "deaf", lambda on, wait=0, talk=False, mics=(): lines.append((on, wait, talk, sorted(mics))))
    yield SimpleNamespace(ear=ear, s=s, asked=asked, lines=lines, sent=sent, made=lambda: made.read_text(encoding="utf-8").splitlines(),
                          played=lambda: played.read_text().split() if played.exists() else [], folder=tmp_path)
    ear.close()
    assert not ear.folder.exists()


def ask(text="who is at the gate?", ago=1.0, event="asked", **kw):
    return {"mic": "office", "event": event, "text": text, "language": "en", "probability": 0.9, "ended": time.time() - ago, **kw}


def test_a_question_is_answered_where_it_was_asked(site):
    site.ear.answer(ask())
    q, history = site.asked[0]
    assert q.aloud == "the owner's office" and not q.owner and q.language == "en" and history == []
    voice, _, said = site.made()[0].partition("|")
    assert voice == "en_GB-one" and said.startswith("Nobody is there.") and len(said) <= speak.MOST and said.endswith("empty.")
    assert site.played() == ["sign.wav", "words.wav"]
    row = speak.spoken()[0]
    assert row["mic"] == "office" and row["asked"] == "who is at the gate?" and row["ok"]
    assert [x for x in site.lines if isinstance(x, tuple)] == [      # deaf: her sign, her words
        (True, 0, False, []), (False, 0, False, ["office"]), (True, 0, False, []), (False, 10.0, True, ["office"])]
    assert q.spoken and not site.sent
    assert site.lines[-1].startswith("[Aloud - office] somebody there asked: «who is at the gate?»")
    site.ear.answer(ask("대문은?", language="ko"))
    assert site.made()[-1].startswith("ko_KR-two|") and len(site.asked[1][1]) == 2         # (what was said before)
    site.ear.answer(ask("et alors ?", language="fr"))                    # no voice for it: the site's
    assert site.asked[2][0].language == "en"
    site.ear.answer(ask())                                               # the limit of the hour
    assert len(site.asked) == 3
    speak.say("office", "The owner's order is not counted with the answers.")


def test_the_ears_are_closed_while_the_operator_speaks(site, monkeypatch):
    """`diane speak` is a program of its own: what it said in the salon was heard there and answered (2026-12-30)."""
    told = []

    def hear(line):
        told.extend(d for d in [json.loads(line)] if d["mic"] == "office")
    monkeypatch.setattr(site.ear, "deaf", MethodType(listen.Listener.deaf, site.ear))
    monkeypatch.setattr(listen, "LOOK_S", 0.01)
    site.ear.p = SimpleNamespace(stdin=SimpleNamespace(write=hear, flush=lambda: None), poll=lambda: 0)
    threading.Thread(target=site.ear.others, daemon=True).start()

    def wait(n):
        end = time.time() + 10
        while len(told) < n and time.time() < end:
            time.sleep(0.01)
        return [d["deaf"] for d in told]
    monkeypatch.setattr(speak, "play", lambda name, path: wait(1))       # it lasts until the ears are closed
    speak.say("office", "The lamp is out.")
    assert wait(2) == [True, False] and not speak.speaking()
    monkeypatch.setattr(speak, "play", lambda name, path: time.sleep(0.2))
    speak.say("office", "An answer.", answers={"mic": "office", "asked": "?"})      # her own: she closes them herself
    assert len(told) == 2
    site.ear.deaf(True)
    site.ear.deaf(True, who="other")
    site.ear.deaf(False, 10, mics=["office"])                            # her answer ended, the operator still speaks
    assert [d["deaf"] for d in told[2:]] == [True, True]
    site.ear.deaf(False, who="other")
    assert told[-1]["deaf"] is False
    mark = config.DATA / "speaking" / "1-1"                              # a program killed while it spoke
    mark.touch()
    os.utime(mark, (time.time() - 1000,) * 2)
    assert not speak.speaking() and not mark.exists()


def test_the_name_alone_and_a_question_too_old(site):
    site.ear.answer(ask("", event="called"))
    assert site.played() == ["sign.wav"] and not site.asked and site.lines[-1] == (False, listen.WAIT_S, False, ["office"])
    site.ear.answer(ask(ago=60))
    assert not site.asked and site.played() == ["sign.wav"]


def test_the_talk_goes_on_without_her_name(site, monkeypatch):
    now = time.time()
    site.ear.lately.append((now - 1.4, "yard", "asked", "Who's at the gate?"))       # the other microphone heard it too
    site.ear.answer(ask())
    assert site.lines[-2] == (False, 10.0, True, ["office", "yard"]) and not site.asked[0][0].talk
    site.ear.answer(ask("and at the pond?", talk=True, mic="yard"))
    q, history = site.asked[1]
    assert q.talk and [who for who, _ in history] == ["somebody there", "Diane"]            # one conversation, two microphones
    kept, lines = len(speak.spoken()), len(site.lines)
    site.ear.answer(ask("is supper ready, love?", talk=True))                               # not for her
    assert len(speak.spoken()) == kept and len(site.made()) == 2 and len(site.ear.said("office")) == 4
    assert site.lines[lines:] == [(True, 0, False, []), (False, 0, False, ["office"])]      # her sign alone; no word to the session
    monkeypatch.setattr(listen, "TALK_OLD_S", -1)
    assert site.ear.said("office") == []
    site.s.listen_per_hour, site.s.listen_talk_s = 9, 0
    site.ear.answer(ask())
    assert site.lines[-2][:3] == (False, 0, True)                                           # talk_seconds = 0: her name each time


def test_what_the_model_is_told_of_a_talk():
    assert "without your name" in chat.TALK and "ask back" in chat.ALOUD


def test_the_places_an_answer_goes_to(site, caplog):
    office = site.s.mics["office"]
    office["answer"] = ["owner"]                                         # in writing alone: whole, with the picture, no voice
    site.ear.answer(ask(language="fr"))
    (to, item), q = site.sent[0], site.asked[0][0]
    assert to == "owner" and item.picture == "gate.jpg" and len(item.title) > speak.MOST and "«who is at the gate?»" in item.title
    assert not q.spoken and q.aloud and q.language == "fr" and not site.played()
    office["answer"] = ["gone", "office", "owner", "console"]
    site.s.speakers["gone"] = {"command": ["no-such-player", "{file}"], "about": "", "language": ""}
    caplog.set_level("INFO")
    site.ear.answer(ask())
    assert "words.wav" in site.played() and len(site.sent) == 2 and "Diane: «Nobody is there." in caplog.text
    assert "through gone: the player of gone: no-such-player is not there" in caplog.text
    assert "(owner, console, office)" in site.lines[-1]


def test_what_two_microphones_hear_is_answered_once(site):
    now = time.time()

    def event(mic, text="", ended=0.0, event="asked"):
        site.ear.event({"mic": mic, "event": event, "text": text, "language": "en", "probability": 0.9, "ended": now + ended})
        return site.ear.asked.qsize()
    assert event("office", "who is at the gate?") == 1 and event("yard", "Who's at the gate?", 0.8) == 1
    assert event("yard", "is the pond quiet?", 1.0) == 2                 # somebody else, somewhere else
    assert event("office", "who is at the gate?", 9.0) == 3              # asked again
    site.ear.asked.get()
    assert event("office", ended=20, event="called") == 3
    site.ear.asked.get()
    assert event("yard", ended=20.5, event="called") == 2


def test_a_model_that_gives_nothing_is_told_aloud(site):
    site.ear.answer(ask("break"))
    assert "went wrong" in site.made()[0]


def test_ears_that_end_are_started_again(site, monkeypatch):
    rows = [{"ready": True}, {"mic": "office", "event": "hears"}, {"mic": "office", "event": "passed", "seconds": 2.0}, ask()]
    code = f"import json\nfor r in json.loads({json.dumps(json.dumps(rows))}): print(json.dumps(r), flush=True)"
    monkeypatch.setattr(site.ear, "command", lambda: [sys.executable, "-c", code])
    monkeypatch.setattr(listen, "AGAIN_S", (0.05, 0.05, 0.05, 0.05))
    t = threading.Thread(target=site.ear.run, daemon=True)
    t.start()
    end = time.time() + 20
    while time.time() < end and (len(site.asked) < 2 or site.ear.passed < 2):
        time.sleep(0.05)
    site.ear.close()
    t.join(10)
    site.ear.worker.join(20)
    assert not t.is_alive() and not site.ear.worker.is_alive() and len(site.asked) >= 2 and site.ear.passed >= 2


def test_the_ears_command_and_the_settings(site, monkeypatch, caplog, capsys):
    c = site.ear.command()
    name, _, mic = c[c.index("--mic") + 1].partition("=")
    mic = json.loads(mic)
    assert c[1].endswith("ears.py") and name == "office" and c.count("--name") == len(NAMES)
    assert os.path.splitext(os.path.basename(mic[0]))[0] == "sara" and mic[1:] == ["listen", "cam"]      # sara.bat on Windows
    speakers = config._speakers({"desk": {"command": ["play", "{file}"]}, "hall": {"camera": "hall-cam"}})
    mics = config._mics({"a": {"answer": "desk"}, "b": {"camera": "x", "command": ["y"]}, "c": {"command": ["arecord"], "language": "fr"},
                         "d": {"command": ["arecord"], "answer": ["desk", "owner", "nobody", "console"]}, "yard": {"camera": "yard-cam"}},
                        ["yard-cam", "hall-cam", "pond"], ["here"], speakers, ["owner"])
    assert mics == {"d": {"command": ["arecord"], "answer": ["desk", "owner", "console"], "about": "", "language": ""},
                    "yard": {"camera": "yard-cam", "answer": ["yard"], "about": "", "language": ""},
                    "hall-cam": {"camera": "hall-cam", "answer": ["hall"], "about": "", "language": ""},
                    "pond": {"camera": "pond", "answer": ["pond"], "about": "", "language": ""}}
    assert speakers["yard"]["camera"] == "yard-cam" and speakers["pond"]["camera"] == "pond" and len(speakers) == 4
    for line in ("[listen.mics.a] needs one of", "[listen.mics.b] needs one of", "c cannot go to 'here'", "c has nowhere to answer",
                 "d cannot go to 'nobody'"):
        assert line in caplog.text
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "diane.toml").write_text(
        '[speech]\nvoices = {en = "x"}\n[speech.speakers.hall]\ncamera = "hall"\n[listen]\ncameras = ["hall", "yard"]\n'
        'answer = ["hall", "owner"]\nnames = ["Nora"]\nper_hour = 5\n[notify]\n[[notify.channels]]\nname = "owner"\ntype = "command"\n'
        'command = ["true"]\n', encoding="utf-8")
    s = config.Settings.load()
    assert {n: m["answer"] for n, m in s.mics.items()} == {"hall": ["hall", "owner"], "yard": ["hall", "owner"]}
    assert s.listen_names == ["Nora"] and s.listen_per_hour == 5
    assert config.Settings().mics == {}                                  # off until a microphone is named
    with pytest.MonkeyPatch.context() as m:
        m.setattr(sys, "argv", ["diane", "listen"])
        cli.main()
    out = capsys.readouterr().out
    assert "office: the owner's office (camera cam); the answers go to office" in out and "called: Diane" in out


def test_this_computers_microphone_in_the_settings(site, monkeypatch, capsys):
    config.DATA.mkdir(parents=True, exist_ok=True)

    def mics(words):
        (config.DATA / "diane.toml").write_text(words, encoding="utf-8")
        s = config.Settings.load()
        return s.mics, s.speakers
    m, sp = mics('[listen]\ncomputer = true\ncameras = ["yard"]\n')
    assert m["computer"] == {"computer": True, "answer": ["computer"], "about": "", "language": ""} and list(m) == ["yard", "computer"]
    assert sp["computer"]["computer"] is True and sp["yard"]["camera"] == "yard"
    m, sp = mics('[listen]\ncomputer = "Bose"\n[speech.speakers.desk]\ncomputer = true\n')
    assert m["computer"]["computer"] == "Bose" and m["computer"]["answer"] == ["desk"] and list(sp) == ["desk"]
    m, sp = mics('[listen]\ncomputer = true\n[listen.mics.desk]\ncomputer = true\nabout = "the control room"\n')
    assert list(m) == ["desk"] and sp["desk"]["about"] == "the control room"                    # named once, heard once
    assert mics('[listen]\ncomputer = false\n')[0] == {} == mics('[listen]\ncomputer = " "\n')[0]

    said = []
    site.ear.tell = said.append
    site.s.mics["desk"] = {"computer": True, "answer": ["office"], "about": "", "language": ""}
    monkeypatch.setattr(computer, "microphone", lambda device: ["hear", str(device)])
    c = site.ear.command()
    others = c.count("--mic") - 1
    assert others and 'desk=["hear", "True"]' in c

    def none(device):
        raise computer.ComputerError("no program for the microphone here")
    monkeypatch.setattr(computer, "microphone", none)
    assert site.ear.command().count("--mic") == others and "desk is not heard: no program" in said[0]    # the camera's still is
    site.ear.event({"mic": "desk", "event": "silent"})
    site.ear.event({"mic": "office", "event": "silent"})
    assert "allowed" in said[1] and "camera's own settings" in said[2]


def test_a_microphone_that_waits_to_be_allowed(monkeypatch):
    """macOS asks somebody at the screen and gives nothing until then: that is told, and waited for."""
    monkeypatch.setattr(ears, "NONE_S", 0.3)
    rows, told, heard = [], threading.Event(), threading.Event()

    def say(row):
        rows.append(row["event"])
        told.set()
    p = [sys.executable, "-c", "import sys, time; time.sleep(1.5); sys.stdout.buffer.write(bytes(range(200)) * 100); "
                               "sys.stdout.flush(); time.sleep(3)"]
    mic = SimpleNamespace(hear=lambda raw, now: heard.set())
    threading.Thread(target=ears.follow, args=("desk", p, mic, say), daemon=True).start()
    assert told.wait(20) and rows == ["silent"]
    assert heard.wait(20) and rows == ["silent", "hears"]


def test_heard_from_the_command_line(site, monkeypatch, capsys):
    rows = [{"ready": True}, {"mic": "office", "event": "hears"}, {"mic": "office", "event": "passed", "seconds": 2.0},
            {"mic": "office", "event": "silent"}, {"mic": "office", "event": "gone", "why": "the camera ended the sound"}]
    code = f"import json, time\nfor r in json.loads({json.dumps(json.dumps(rows))}): print(json.dumps(r), flush=True)\ntime.sleep(60)"
    monkeypatch.setattr(listen.Listener, "command", lambda self: [sys.executable, "-c", code])
    monkeypatch.setattr(cli, "Ledger", lambda: None)
    monkeypatch.setattr("diane.llm.Model", lambda cfg: None)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(sys, "argv", ["diane", "listen", "--try", "0.05"])
        cli.main()
    out = capsys.readouterr().out
    assert 'office hears: say "Diane, ..."' in out and "2.0 s of speech without the name, thrown away" in out
    assert "office has no sound (tried again): the camera ended the sound" in out and "nothing but silence" in out


def test_the_voice_is_that_of_the_answers_own_language(site):
    site.ear.answer(ask("Multiple", language="en"))
    assert site.asked[0][0].language == "en" and site.made() == ["ko_KR-two|누구 말씀이세요?"]


def test_the_model_is_told_that_others_hear_it(site, monkeypatch):
    seen = {}
    a = chat.Asker.__new__(chat.Asker)
    a.s, a.model, a.vision, a.translator = site.s, object(), None, None
    monkeypatch.setattr(a, "spent_today", lambda: 0.0, raising=False)
    monkeypatch.setattr(a, "context", lambda q, h: "", raising=False)
    monkeypatch.setattr(a, "cameras", lambda: {}, raising=False)
    plan = chat.AloudPlan(reply="Nobody.", look_now=[], needs_pictures=False, show_episodes=[4], clips=[], corrections=[
        chat.Correction(episode=4, verdict="wrong", note_camera="", note="")], language="en")
    monkeypatch.setattr(a, "_ask", lambda system, content, schema: seen.update(system=system, schema=schema) or
                        SimpleNamespace(parsed=plan, cost=0.0), raising=False)
    out = a.answer(chat.Question(chat="aloud:office", text="x", aloud="the owner's office", spoken=True))
    assert out.language == "en" and seen["schema"] is chat.AloudPlan
    assert out.text == "Nobody." and not out.photos and not out.videos and not out.episodes      # nothing shown, nothing corrected
    assert "said aloud (the owner's office)" in seen["system"] and "nobody's name" in seen["system"]
    a.answer(chat.Question(chat="aloud:office", text="x", aloud="the owner's office"))
    assert "said aloud" in seen["system"] and "nobody's name" not in seen["system"]         # (in writing, to the owner's channel)


def test_an_order_that_a_room_may_give(site, monkeypatch, caplog):
    seen = {}
    a = chat.Asker.__new__(chat.Asker)
    a.s, a.model, a.vision, a.translator = site.s, object(), None, None
    for name, value in {"spent_today": lambda: 0.0, "context": lambda q, h: "", "cameras": lambda: {}}.items():
        monkeypatch.setattr(a, name, value, raising=False)
    plan = chat.OrderPlan(reply="I will see to it.", look_now=[], needs_pictures=False, show_episodes=[], clips=[], corrections=[],
                          language="en", pass_on=" the lamp of the  hall: off ")
    monkeypatch.setattr(a, "_ask", lambda system, content, schema: seen.update(system=system, schema=schema) or
                        SimpleNamespace(parsed=plan, cost=0.0), raising=False)
    q = chat.Question(chat="aloud:office", text="the lamp off", aloud="the hall", spoken=True, orders="the hall's lamp on and off")
    assert a.answer(q).pass_on == "the lamp of the hall: off"
    assert seen["schema"] is chat.OrderPlan and "nothing else: the hall's lamp on and off" in seen["system"] and "never that it is done" in seen["system"]
    assert chat.NO_ORDERS not in seen["system"]
    q.orders = ""
    monkeypatch.setattr(a, "_ask", lambda system, content, schema: seen.update(system=system, schema=schema) or SimpleNamespace(
        parsed=chat.AloudPlan(**plan.model_dump(exclude={"pass_on"})), cost=0.0), raising=False)
    assert a.answer(q).pass_on == "" and seen["schema"] is chat.AloudPlan and chat.NO_ORDERS in seen["system"]
    # to the session, with what is allowed and how it is told there
    asked = []
    site.ear.asker = SimpleNamespace(answer=lambda q, history: asked.append(q) or chat.Out("I will see to it.", pass_on="the lamp off"))
    site.ear.answer(ask("the lamp off, please"))
    assert asked[-1].orders == ""                                        # (this microphone takes none)
    site.s.mics["office"]["orders"] = "the hall's lamp on and off"
    site.ear.answer(ask("the lamp off, please"))
    line = site.lines[-1]
    assert asked[-1].orders and line.startswith("[Aloud - office] ORDER of somebody there: «the lamp off»")
    assert "«the hall's lamp on and off»" in line and line.endswith('diane speak office "..."')
    site.ear.session = None                                              # nobody who could do it: no order is taken
    site.ear.answer(ask("the lamp off, please"))
    assert asked[-1].orders == ""
    speakers = config._speakers({"desk": {"command": ["play", "{file}"]}})
    mics = config._mics({"a": {"camera": "x", "orders": " the lamp \n on and off"}, "b": {"camera": "y", "orders": ["gate"]}}, [], ["desk"], speakers, [])
    assert mics["a"]["orders"] == "the lamp on and off" and "orders" not in mics["b"] and "orders is a sentence" in caplog.text


def test_what_was_said_is_kept_for_a_month(site):
    old, new = time.time() - 40 * 86400, time.time() - 86400
    log = config.DATA / "spoken.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps({"t": t, "speaker": "office", "text": "x", "ok": True}) + "\n" for t in (old, new)), encoding="utf-8")
    speak.say("office", "Good evening.")
    assert [round(r["t"]) for r in speak.spoken()][0] == round(new) and len(speak.spoken()) == 2


def test_as_much_as_is_said_at_once():
    assert speak.fit("One. Two.") == "One. Two."
    long = "A sentence of some length. " * 20
    assert speak.fit(long).endswith("length.") and len(speak.fit(long)) <= speak.MOST
    assert speak.fit("word " * 100).endswith("word…") and len(speak.fit("word " * 100)) <= speak.MOST
