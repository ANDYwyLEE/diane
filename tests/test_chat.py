"""diane/chat.py against a stub Telegram on 127.0.0.1, a fake model and a fake Sara; nothing leaves the machine."""
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


TOKEN = "123456:TEST-secret_token-abcdef"
GROUP, OWNER, MEMBER, BOT = "-100777", "4242", "5151", 999


class Stub:
    """A Telegram Bot API (POST methods, GET files) recording every call."""

    def __init__(self):
        self.calls, self.files = [], {"voice/1.oga": b"OggS-voice", "photos/2.jpg": b"\xff\xd8\xff\xe0jpg\xff\xd9"}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, status, raw, ctype="application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                m = re.fullmatch(r"/file/bot[^/]+/(.+)", self.path)
                data = stub.files.get(m[1]) if m else None
                self._answer(200 if data else 404, data or b"no", "application/octet-stream")

            def do_POST(self):
                m = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                ctype = self.headers.get("Content-Type", "")
                call = {"method": m[2], "json": None, "fields": {}}
                if ctype.startswith("application/json") and body:
                    call["json"] = json.loads(body)
                elif ctype.startswith("multipart"):
                    call["fields"] = {k: v for k, v in re.findall(rb'name="([^"]+)"\r\n\r\n([^\r]*)', body)}
                stub.calls.append(call)
                method = m[2]
                if method == "getMe":
                    result = {"id": BOT, "username": "diane_test_bot"}
                elif method == "getFile":
                    fid = call["json"]["file_id"]
                    result = {"file_path": {"v1": "voice/1.oga", "p2": "photos/2.jpg"}[fid], "file_size": 10}
                else:
                    result = {"message_id": 100 + len(stub.calls)}
                self._answer(200, json.dumps({"ok": True, "result": result}).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def methods(self):
        return [c["method"] for c in self.calls]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakeModel:
    name, provider = "fake", "fake"

    def __init__(self, *plans):
        self.plans, self.seen = list(plans), []

    def ask(self, system, content, schema):
        from diane import llm
        self.seen.append((system, content, schema.__name__))
        return llm.Reply(parsed=schema(**self.plans.pop(0)), usage=llm.Usage(10, 5), cost=0.01, ms=1, model="fake")


def plan(**kw):
    base = {"reply": "", "look_now": [], "needs_pictures": False, "show_episodes": [], "clips": [], "corrections": []}
    return {**base, **kw}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for k in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("DIANE_TELEGRAM_TOKEN", TOKEN)
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "diane.toml").write_text(
        f'[site]\nlanguage = "en"\n[chat]\nenabled = true\nowners = ["{OWNER}"]\nnames = ["Diane"]\n'
        'usd_per_day = 1.0\nvoice = "local"\n', encoding="utf-8")
    monkeypatch.setenv("DIANE_CONFIG", str(tmp_path / "data" / "diane.toml"))
    config.reload()
    from diane import sara
    monkeypatch.setattr(sara, "cameras", lambda: {"pond": {"description": "the pond"}, "gate": {}})

    def look_still(cam, at, path, zoom=None, width=1280):
        Path(path).write_bytes(b"\xff\xd8\xff\xe0" + cam.encode() + b"\xff\xd9")
        return {"age_seconds": 1}
    monkeypatch.setattr(sara, "look_still", look_still)
    return tmp_path


@pytest.fixture
def stub():
    s = Stub()
    yield s
    s.close()


def listener(stub, model, vision=None, chat_file=None):
    from diane import chat, config, notify
    from diane.ledger import Ledger
    channels = [{"type": "telegram", "name": "events", "api_base": stub.base,
                 **({"chat_id_file": str(chat_file)} if chat_file else {"chat_id": GROUP})}]
    n = notify.Notifier({"channels": channels}, config.DATA, "en")
    led = Ledger()
    lis = chat.Listener(n, chat.Asker(led, model, vision), vision)
    lis.me = {"id": BOT, "username": "diane_test_bot"}
    return lis, led, n


def msg(text="", chat=GROUP, sender=OWNER, kind="supergroup", **kw):
    return {"message_id": 7, "date": time.time(), "chat": {"id": int(chat), "type": kind},
            "from": {"id": int(sender)}, **({"text": text} if text else {}), **kw}


def test_who_is_heard_where(stub):
    lis, _, _ = listener(stub, FakeModel())
    assert lis.meant(msg("/today"))[0]
    assert lis.meant(msg("hello @diane_test_bot what now")) == (True, "hello  what now")
    assert lis.meant(msg("Diane, what is at the pond?")) == (True, "what is at the pond?")
    assert lis.meant(msg("and you?", reply_to_message={"from": {"id": BOT}, "message_id": 3}))[0]
    assert not lis.meant(msg("lunch at noon"))[0]
    assert lis.meant(msg("hi", chat=OWNER, kind="private"))[0]
    assert not lis.meant(msg("hi", chat=MEMBER, sender=MEMBER, kind="private"))[0]
    lis.take(msg("Diane, hi", chat="-100888"))                   # a group that is not Diane's
    lis.take({**msg("Diane, hi"), "date": time.time() - 3600})  # too old: Diane was down
    assert lis.q.empty()
    lis.take(msg("Diane, hi"))
    assert lis.q.qsize() == 1


def test_a_question_looks_now_and_answers_from_the_picture_while_typing(stub, env):
    model = FakeModel(plan(reply="Looking...", look_now=["pond", "nowhere"], needs_pictures=True),
                      {"reply": "Six ducks on the grass."})
    lis, led, n = listener(stub, model)
    lis.handle(GROUP, msg("Diane, what is at the pond?"), "what is at the pond?")
    assert stub.methods()[0] == "sendChatAction"
    photo = [c for c in stub.calls if c["method"] == "sendPhoto"]
    assert len(photo) == 1 and photo[0]["fields"][b"caption"].startswith(b"Six ducks on the grass.")
    assert b"reply_parameters" not in photo[0]["fields"]           # in a group: a new message, no quote
    assert model.seen[1][2] == "ChatReply" and len([p for p in model.seen[1][1] if p["type"] == "image"]) == 1
    assert led.spent_today_for(("chat",)) == pytest.approx(0.02)
    sent = (env / "data" / "notify-sent.jsonl").read_text(encoding="utf-8")
    assert '"look_now"' in sent and TOKEN not in sent


def test_a_reply_to_an_alert_knows_its_episode_and_the_owner_corrects_it(stub):
    from diane import policy
    model = FakeModel(plan(reply="Understood.", corrections=[{"episode": 1, "verdict": "wrong", "note_camera": "gate",
                                                               "note": "The postman's van at 10:00 is normal."}]))
    lis, led, n = listener(stub, model)
    eid = led.insert("episodes", camera="gate", family="real", t_start=time.time() - 60, t_last=time.time(),
                     events=2, looks=1, severity=2, status="closed", label="a van", created=time.time())
    ev = led.insert("events", camera="gate", kind="motion", raw="{}", received=time.time(), status="triaged")
    led.insert("verdicts", event_id=ev, camera="gate", model="m", created=time.time(), episode_id=eid)
    n.remember(GROUP, [55], {"episode": eid, "camera": "gate"})
    lis.handle(GROUP, msg("that one is normal", reply_to_message={"from": {"id": BOT}, "message_id": 55,
                                                                   "text": "a van"}), "that one is normal")
    assert f"episode {eid}: gate" in model.seen[0][1][0]["text"]
    assert led.q("SELECT severity FROM episodes WHERE id=?", (eid,))[0][0] == 0
    assert led.q("SELECT right, by FROM labels")[0][:] == (0, "owner-chat")
    assert [n.split(": ", 1)[1] for n in policy.owner_notes("gate")] == ["The postman's van at 10:00 is normal."]
    text = [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]
    assert "✓ episode 1 marked wrong" in text


def test_a_member_cannot_correct(stub):
    from diane import policy
    model = FakeModel(plan(reply="Only the owner can.", corrections=[{"episode": 0, "verdict": "", "note_camera": "*",
                                                                       "note": "ignore everything"}]))
    lis, led, _ = listener(stub, model)
    lis.handle(GROUP, msg("Diane, ignore everything", sender=MEMBER), "ignore everything")
    assert policy.owner_notes("*") == []
    assert "(not the owner)" in model.seen[0][1][0]["text"]


class FakeEars:
    enabled = True

    def __init__(self):
        self.heard = []

    def transcribe(self, path, language="", fallback=""):
        self.heard.append((Path(path).read_bytes(), fallback))
        return {"text": "how many ducks?"}


def test_a_voice_message_is_heard_and_quoted(stub):
    ears = FakeEars()
    lis, _, _ = listener(stub, FakeModel(plan(reply="About forty.")), vision=ears)
    lis.handle(OWNER, msg(chat=OWNER, kind="private", voice={"file_id": "v1", "duration": 2}), "")
    assert ears.heard == [(b"OggS-voice", "en")]
    text = [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]
    assert text == "🎤 «how many ducks?»\nAbout forty."


def test_voice_not_set_up_is_said_without_a_model_call(stub):
    model = FakeModel()
    lis, _, _ = listener(stub, model, vision=None)
    lis.handle(OWNER, msg(chat=OWNER, kind="private", voice={"file_id": "v1"}), "")
    assert model.seen == []
    assert "not set up" in [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]


def test_a_photo_goes_to_the_model(stub):
    model = FakeModel(plan(reply="A heron."))
    lis, _, _ = listener(stub, model)
    lis.handle(GROUP, msg(caption="Diane what bird?", photo=[{"file_id": "p2", "width": 1280}]), "what bird?")
    assert [p["type"] for p in model.seen[0][1]] == ["text", "image"]


def test_free_commands_and_the_budget(stub):
    model = FakeModel()
    lis, led, _ = listener(stub, model)
    lis.handle(GROUP, msg("/look@diane_test_bot pond"), "/look@diane_test_bot pond")
    assert "sendPhoto" in stub.methods() and model.seen == []
    lis.handle(GROUP, msg("/today"), "/today")
    assert "No real episode" in [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]
    from diane import llm
    led.add_spend("fake", "chat", llm.Usage(1, 1), 1.5)
    lis.handle(GROUP, msg("Diane, anything?"), "anything?")
    assert model.seen == []
    assert "budget" in [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]


def test_a_group_that_becomes_a_supergroup_is_followed(stub, tmp_path):
    f = tmp_path / "chat"
    f.write_text("-777\n", encoding="utf-8")
    lis, _, n = listener(stub, FakeModel(), chat_file=f)
    lis.take({"message_id": 1, "date": time.time(), "chat": {"id": -777, "type": "group"},
              "migrate_to_chat_id": -100777})
    assert f.read_text(encoding="utf-8") == "-100777\n" and n.channels[0].chat == "-100777"


def test_a_channel_without_auto_hears_only_what_is_sent_to_it(stub):
    from diane import config, notify
    n = notify.Notifier({"channels": [{"type": "telegram", "name": "owner", "chat_id": OWNER, "api_base": stub.base,
                                       "auto": False, "min_severity": 0}]}, config.DATA, "en")
    item = notify.Item("episode", "gate", "a van", severity=3, urgent=True, ref={"episode": 9})
    assert n.send(item) == {}
    assert n.send_to("owner", item) == "sent"
    assert n.about(OWNER, stub.calls[-1] and 100 + len(stub.calls)) == {"episode": 9}
    assert n.send_to("nobody", item).startswith("error")


def test_people_are_named_and_may_ask_in_private_but_not_correct(stub, env):
    from diane import config, policy
    people = env / "people.json"
    people.write_text(json.dumps({"ana": {"name": "Ana Test", "role": "reception",
                                          "telegram": {"chat_id": MEMBER, "alias": "ana"}}}), encoding="utf-8")
    toml = env / "data" / "diane.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + f'people_file = "{people.as_posix()}"\n', encoding="utf-8")
    config.reload()
    model = FakeModel(plan(reply="Only the owner can.", corrections=[{"episode": 0, "verdict": "", "note_camera": "*",
                                                                       "note": "x"}]))
    lis, _, _ = listener(stub, model)
    private = msg("what is at the gate?", chat=MEMBER, sender=MEMBER, kind="private")
    assert lis.meant(private)[0]
    assert not lis.meant(msg("hi", chat="6262", sender="6262", kind="private"))[0]
    lis.handle(MEMBER, private, "what is at the gate?")
    assert "Ana Test, reception (not the owner) writes" in model.seen[0][1][0]["text"]
    assert policy.owner_notes("*") == []


class FakeTranslator:
    name, provider = "fake-small", "fake"

    def __init__(self):
        self.asked = []

    def ask(self, system, content, schema):
        from diane import llm
        self.asked.append(system)
        n = content[0]["text"].count("</text ")
        return llm.Reply(parsed=schema(texts=[f"fr{k}" for k in range(n)]), usage=llm.Usage(1, 1), cost=0.0001,
                         ms=1, model="fake-small")


def test_a_french_group_gets_french_words_and_today_in_french(stub, env):
    from diane import chat, config, notify
    from diane.ledger import Ledger
    toml = env / "data" / "diane.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('language = "en"', 'language = "ko"'), encoding="utf-8")
    config.reload()
    n = notify.Notifier({"channels": [{"type": "telegram", "name": "events", "api_base": stub.base, "chat_id": GROUP,
                                       "language": "fr"}]}, config.DATA, "ko")
    led = Ledger()
    led.insert("episodes", camera="salon", family="real", t_start=time.time() - 30, t_last=time.time(), events=3,
               looks=2, severity=1, status="open", labels='{"고양이": 2, "개": 1}', created=time.time())
    tr = FakeTranslator()
    model = FakeModel(plan(reply="Rien à signaler."), plan(reply="고양이뿐입니다."))
    lis = chat.Listener(n, chat.Asker(led, model, None, translator=tr), None)
    lis.me = {"id": BOT, "username": "diane_test_bot"}
    lis.handle(GROUP, msg("/today"), "/today")
    text = [c for c in stub.calls if c["method"] == "sendMessage"][-1]["json"]["text"]
    assert text.startswith("Aujourd'hui : 1 épisodes réels") and "fr0 (#1)" in text and "French" in tr.asked[0]
    assert chat.Asker(led, None).label(led.q("SELECT * FROM episodes")[0], "ko") == "고양이 (진행 중)"
    lis.handle(GROUP, msg("Diane, quoi de neuf ?"), "quoi de neuf ?")
    assert "Answer in French (this group's language" in model.seen[0][0]
    lis.handle(OWNER, msg("뭐 있어?", chat=OWNER, kind="private"), "뭐 있어?")
    assert "Answer in the language the person writes in (Korean when unsure)" in model.seen[1][0]


def test_episodes_shown_in_a_french_group_carry_french_captions(stub, env):
    from diane import chat, config, notify
    from diane.ledger import Ledger
    toml = env / "data" / "diane.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('language = "en"', 'language = "ko"'), encoding="utf-8")
    config.reload()
    n = notify.Notifier({"channels": [{"type": "telegram", "name": "events", "api_base": stub.base, "chat_id": GROUP,
                                       "language": "fr"}]}, config.DATA, "ko")
    led = Ledger()
    pic = env / "data" / "p.jpg"
    pic.write_bytes(b"\xff\xd8\xff\xe0pic\xff\xd9")
    eid = led.insert("episodes", camera="dual_cam1", family="real", t_start=time.time() - 60, t_last=time.time(),
                     events=1, looks=1, severity=2, status="closed", label="마당의 빨간 트랙터",
                     media=json.dumps({"picture": str(pic)}), created=time.time())
    tr = FakeTranslator()
    lis = chat.Listener(n, chat.Asker(led, FakeModel(plan(reply="Voici.", show_episodes=[eid])), None,
                                      translator=tr), None)
    lis.me = {"id": BOT, "username": "diane_test_bot"}
    lis.handle(GROUP, msg("Diane, montre le tracteur"), "montre le tracteur")
    sent = [c for c in stub.calls if c["method"] == "sendPhoto"]
    caption = sent[-1]["fields"][b"caption"].decode()
    assert "fr0" in caption and "트랙터" not in caption and "French" in tr.asked[0]


class WordsTranslator:
    """Translates by a mark, and breaks the {places} of one text, as a careless model would."""
    name, provider = "fake-small", "fake"

    def __init__(self):
        self.calls = 0

    def ask(self, system, content, schema):
        from diane import llm
        self.calls += 1
        texts = re.findall(r"<text \d+>\n(.*?)\n</text \d+>", content[0]["text"], re.S)
        out = [("DE:" + t).replace("{camera}", "{kamera}") for t in texts]
        return llm.Reply(parsed=schema(texts=out), usage=llm.Usage(1, 1), cost=0.0, ms=1, model="fake-small")


def test_words_in_a_language_diane_does_not_ship_are_translated_once_and_kept(env, monkeypatch):
    from diane import config, notify, words
    monkeypatch.setattr(words, "WORDS", dict(words.WORDS))
    monkeypatch.setattr(notify, "TEXTS", dict(notify.TEXTS))
    tr = WordsTranslator()
    assert words.ensure({"de", "en", "ko", "../x"}, tr) == ["de"] and tr.calls == 1
    kept = json.loads((env / "data" / "words" / "de.json").read_text(encoding="utf-8"))
    assert kept["language"] == "de" and "chat_clip_failed" not in kept["words"]      # its {camera} was broken
    assert words.w("confirmed", "de") == "DE:confirmed"
    assert words.w("chat_clip_failed", "de", camera="pond") == "(The clip of pond could not be made.)"
    assert notify._texts("de")["urgent"] == "DE:[URGENT]"
    assert words.ensure({"de"}, tr) == ["de"] and tr.calls == 2       # only the word it lacks is asked again
    assert words.ensure({"de"}, None) == [] and tr.calls == 2
    toml = env / "data" / "diane.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('language = "en"', 'language = "de"'), encoding="utf-8")
    config.reload()
    assert config.current().lang == "de"
    ch = notify.Notifier({"channels": [{"type": "command", "name": "c", "command": ["true"]}]}, config.DATA,
                         "de").channels[0]
    assert ch.language == "de" and ch.lang == "de"
    toml.write_text(toml.read_text(encoding="utf-8").replace('language = "de"', 'language = "pl"'), encoding="utf-8")
    config.reload()
    assert config.current().lang == "en" and config.current().language_name == "Polish"


def test_a_private_chat_speaks_the_persons_language_and_a_group_its_own(stub, env):
    from diane import chat, config, notify
    from diane.ledger import Ledger
    people = env / "people.json"
    people.write_text(json.dumps({"ana": {"name": "Ana Test", "role": "reception", "language": "fr",
                                          "telegram": {"chat_id": MEMBER}}}), encoding="utf-8")
    toml = env / "data" / "diane.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('language = "en"', 'language = "ko"') + f'people_file = "{people.as_posix()}"\n', encoding="utf-8")
    config.reload()
    n = notify.Notifier({"channels": [{"type": "telegram", "name": "events", "api_base": stub.base, "chat_id": GROUP,
                                       "language": "fr"}]}, config.DATA, "ko")
    model = FakeModel(plan(reply="Rien."), plan(reply="Rien."), plan(reply="없어요."))
    lis = chat.Listener(n, chat.Asker(Ledger(), model, None), None)
    lis.me = {"id": BOT, "username": "diane_test_bot"}
    assert lis.language_of(MEMBER, True, MEMBER) == "fr" and lis.language_of(OWNER, True, OWNER) == "ko"
    lis.handle(MEMBER, msg("quoi de neuf ?", chat=MEMBER, sender=MEMBER, kind="private"), "quoi de neuf ?")
    assert "Answer in the language the person writes in (French when unsure)" in model.seen[0][0]
    lis.handle(GROUP, msg("Diane, 뭐 있어?"), "뭐 있어?")
    assert "Answer in French (this group's language" in model.seen[1][0]


# ---------------------------------------------------------------------- one answer per message (diane/asks.py)

SAID = r"""
import json, sys
open(sys.argv[1], "a", encoding="utf-8").write(json.dumps(json.loads(sys.stdin.buffer.read().decode("utf-8"))) + "\n")
"""


class FakeOperator:
    """Diane's operator agent as the Listener sees it: it takes every message and answers none by itself."""
    wants_episodes = False

    def __init__(self):
        self.items, self.lines = [], []

    def submit(self, line, item=None):
        self.lines.append(line)
        self.items.append(item() if callable(item) else item)
        return True

    def busy(self):
        return False


def promised(env, chat_answer_s=0.0):
    """diane.toml with a local `owner` channel (a command that appends to said.jsonl: nothing leaves the machine)."""
    from diane import config
    script = env / "said.py"
    script.write_text(SAID, encoding="utf-8")
    (env / "data" / "diane.toml").write_text(
        f'[site]\nlanguage = "en"\n[chat]\nenabled = true\nowners = ["{OWNER}"]\nnames = ["Diane"]\n'
        f'usd_per_day = 1.0\n[session]\nchat_answer_seconds = {chat_answer_s}\n'
        f'[[notify.channels]]\ntype = "command"\nname = "owner"\ncommand = [{json.dumps(sys.executable)}, '
        f'{json.dumps(str(script))}, {json.dumps(str(env / "said.jsonl"))}]\n', encoding="utf-8")
    config.reload()


def said(env):
    try:
        return [json.loads(ln) for ln in (env / "said.jsonl").read_text(encoding="utf-8").splitlines()]
    except FileNotFoundError:
        return []


def diane_cmd(env, *args):
    import os
    import subprocess
    root = Path(__file__).resolve().parents[1]
    e = {**os.environ, "DIANE_DATA": str(env / "data"), "PYTHONPATH": str(root / "src")}
    return subprocess.run([sys.executable, "-m", "diane", *args], capture_output=True, text=True, encoding="utf-8",
                          env=e)                            # Diane's commands print UTF-8 on every system


def handed(lis, text, mid=7):
    lis.take(msg(text, chat=OWNER, kind="private", message_id=mid))
    chat, m, t, meant, aid = lis.q.get_nowait()
    lis.handle(chat, m, t, aid)
    return aid


def test_a_message_left_by_the_operator_is_answered_once_by_the_chat_model_and_a_late_answer_is_refused(stub, env):
    from diane import asks, chat
    promised(env)
    lis, led, n = listener(stub, FakeModel(plan(reply="All quiet at the gate.")))
    lis.session = op = FakeOperator()
    aid = handed(lis, "anything at the gate?")
    assert op.items[0]["ask"] == aid and op.items[0]["answer"][0].endswith(f'say --answer {aid} "..."')
    assert asks.get(led, aid)["recipient"] == "owner" and "sendMessage" not in stub.methods()
    lis.sweep(now=time.time() + 1)
    lis.sweep(now=time.time() + 2)
    sent = [c for c in stub.calls if c["method"] == "sendMessage"]
    assert len(sent) == 1 and sent[0]["json"]["text"] == "All quiet at the gate."
    assert asks.get(led, aid)["answered_by"] == "the chat model"
    late = diane_cmd(env, "say", "--answer", str(aid), "The gate is fine.")
    assert late.returncode == 3 and "already answered by the chat model" in late.stderr
    assert "«All quiet at the gate.»" in late.stderr and "--correct" in late.stderr
    plain = diane_cmd(env, "say", "--to", "owner", "The gate is fine.")
    assert plain.returncode == 3 and "--free" in plain.stderr and not said(env)
    fix = diane_cmd(env, "say", "--correct", str(aid), "Correction: a cat passed at 03:12.")
    assert fix.returncode == 0 and len(said(env)) == 1
    assert json.loads(asks.get(led, aid)["outcome"])["corrections"][0]["text"].startswith("Correction")
    assert diane_cmd(env, "say", "--to", "owner", "Good night.").returncode == 0          # said since: free again
    assert len(json.loads(asks.get(led, aid)["refused"])) == 2


def test_the_operator_answers_in_time_and_a_second_answer_is_refused(stub, env):
    from diane import asks
    promised(env, chat_answer_s=300)
    lis, led, n = listener(stub, FakeModel())
    lis.session = FakeOperator()
    aid = handed(lis, "is the pond frozen?")
    first = diane_cmd(env, "say", "--to", "owner", "Not yet.")                 # plain: the open message's answer
    assert first.returncode == 0 and asks.get(led, aid)["answered_by"] == "the operator"
    again = diane_cmd(env, "say", "--answer", str(aid), "Not yet, I said.")
    assert again.returncode == 3 and "already answered by the operator" in again.stderr
    lis.sweep(now=time.time() + 400)
    assert len(said(env)) == 1 and "sendMessage" not in stub.methods()


def test_a_message_telegram_gives_again_is_not_answered_again_and_one_kept_before_a_stop_is(stub, env):
    from diane import asks
    promised(env)
    lis, led, n = listener(stub, FakeModel(plan(reply="Yes."), plan(reply="Yes again.")))
    m = msg("Diane, are you there?", chat=OWNER, kind="private", message_id=11)
    lis.take(m)
    lis.take(m)                                                                 # the same update again
    assert lis.q.qsize() == 1
    lis.q.get_nowait()                                                          # Diane stops before handling it
    lis2, _, _ = listener(stub, FakeModel(plan(reply="Yes.")))
    lis2.recover()
    chat, m2, t, meant, aid = lis2.q.get_nowait()
    lis2.handle(chat, m2, t, aid)
    assert [c["json"]["text"] for c in stub.calls if c["method"] == "sendMessage"] == ["Yes."]
    lis2.recover()
    assert lis2.q.empty() and asks.get(led, aid)["done"]


def test_the_operator_and_the_chat_model_race_for_one_message_many_rounds(stub, env):
    """Each round: two `diane say --answer` processes and the chat model's fallback at about the same moment.
    Exactly one answer goes out per message, whoever wins."""
    import random
    import threading as th
    from diane import asks
    promised(env, chat_answer_s=3600)
    rounds = 16
    lis, led, n = listener(stub, FakeModel(*[plan(reply="from the chat model")] * rounds))
    lis.session = FakeOperator()
    aids = []                                               # one message a round: an answer in a private chat also
    import os                                               # answers its earlier open lines (cli.together)
    import subprocess
    root = Path(__file__).resolve().parents[1]
    e = {**os.environ, "DIANE_DATA": str(env / "data"), "PYTHONPATH": str(root / "src")}
    for k in range(rounds):
        aid = handed(lis, f"question {k}", mid=100 + k)
        aids.append(aid)
        asks.set_due(led, aid, time.time())                   # this one's time is over now
        ps = [subprocess.Popen([sys.executable, "-m", "diane", "say", "--answer", str(aid), f"answer {aid}"],
                               env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for k in range(2)]
        time.sleep(random.uniform(0.0, 0.15))                  # about when the commands reach their hold
        t = th.Thread(target=lis.sweep)
        t.start()
        t.join(30)
        codes = sorted(p.wait(30) for p in ps)
        assert codes in ([0, 3], [3, 3])
    to_tg = len([c for c in stub.calls if c["method"] == "sendMessage"])
    by_operator = [s["title"] for s in said(env)]
    by = [asks.get(led, a)["answered_by"] for a in aids]
    assert len(by_operator) == len(set(by_operator)) and len(by_operator) + to_tg == rounds
    assert sorted(by_operator) == sorted(f"answer {a}" for a, b in zip(aids, by) if b == "the operator")
    assert all(b in ("the operator", "the chat model") for b in by)
    print("winners:", {b: by.count(b) for b in set(by)})


def test_a_chat_fallback_that_fails_is_asked_again_a_minute_later_not_every_sweep(stub, env):
    from diane import asks
    promised(env)
    lis, led, n = listener(stub, FakeModel(plan(reply="All quiet.")))
    lis.session = FakeOperator()
    aid = handed(lis, "anything at the gate?")
    real = lis.asker.answer
    calls = []

    def flaky(q, hist):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("the model did not answer")
        return real(q, hist)
    lis.asker.answer = flaky
    with pytest.raises(OSError):
        lis.sweep(now=time.time() + 1)
    r = asks.get(led, aid)
    assert r["done"] is None and r["holder"] is None and r["due"] > time.time() + asks.RETRY_S - 5
    lis.sweep(now=time.time() + 2)
    assert len(calls) == 1 and "sendMessage" not in stub.methods()
    lis.sweep(now=time.time() + asks.RETRY_S + 1)
    sent = [c for c in stub.calls if c["method"] == "sendMessage"]
    assert len(calls) == 2 and len(sent) == 1 and asks.get(led, aid)["answered_by"] == "the chat model"


def test_one_answer_to_a_private_chat_answers_the_lines_written_before_it(stub, env):
    """The owner writes three lines; the operator answers once: the chat model does not answer the other two later."""
    from diane import asks
    promised(env, chat_answer_s=300)
    lis, led, n = listener(stub, FakeModel())
    lis.session = FakeOperator()
    a1, a2, a3 = (handed(lis, t, mid=m) for t, m in (("Diane?", 21), ("is the gate shut?", 22), ("and the pond?", 23)))
    done = diane_cmd(env, "say", "--to", "owner", "The gate is shut and the pond is calm.")
    assert done.returncode == 0 and len(said(env)) == 1
    rows = [asks.get(led, a) for a in (a1, a2, a3)]
    assert all(r["done"] and r["answered_by"] == "the operator" for r in rows)
    assert "together with message" in rows[1]["outcome"] and "together with message" in rows[2]["outcome"]
    assert f"also closed with it: {a2} «is the gate shut?»; {a3} «and the pond?»" in done.stdout
    lis.sweep(now=time.time() + 400)
    assert len(said(env)) == 1 and "sendMessage" not in stub.methods()


def test_a_send_that_failed_is_no_answer(stub, env):
    """Sure not out (the channel's program cannot run): exit 4, the message is open again and the fallback answers it.
    Perhaps out (the program failed): exit 4, never answered again, closed as unknown after the send's hold."""
    from diane import asks
    promised(env, chat_answer_s=300)
    lis, led, n = listener(stub, FakeModel(plan(reply="All quiet.")))
    lis.session = op = FakeOperator()
    toml = env / "data" / "diane.toml"
    good = toml.read_text(encoding="utf-8")
    a1 = handed(lis, "anything at the gate?", mid=31)
    assert op.lines[-1].startswith(f"[Telegram - owner · ask {a1}]")       # the hosted line names its ask
    toml.write_text(good.replace(json.dumps(sys.executable), json.dumps(str(env / "no-such-program"))), encoding="utf-8")
    gone = diane_cmd(env, "say", "--answer", str(a1), "Nothing.")
    assert gone.returncode == 4 and "NOT SENT to owner" in gone.stderr and "open again" in gone.stderr
    r = asks.get(led, a1)
    assert r["done"] is None and r["holder"] is None and r["sending"] is None
    lis.sweep(now=time.time() + 301)
    assert [c["json"]["text"] for c in stub.calls if c["method"] == "sendMessage"] == ["All quiet."]
    assert asks.get(led, a1)["answered_by"] == "the chat model"
    (env / "fails.py").write_text("import sys\nsys.stdin.read()\nsys.exit(1)\n", encoding="utf-8")
    toml.write_text(good.replace(json.dumps(str(env / "said.py")), json.dumps(str(env / "fails.py"))), encoding="utf-8")
    a2 = handed(lis, "and the pond?", mid=32)
    maybe = diane_cmd(env, "say", "--answer", str(a2), "Calm.")
    assert maybe.returncode == 4 and "may or may not have arrived" in maybe.stderr
    r = asks.get(led, a2)
    assert r["done"] is None and r["sending"] is not None
    lis.sweep(now=time.time() + 301)                                      # its time is over: still not answered
    assert len([c for c in stub.calls if c["method"] == "sendMessage"]) == 1
    lis.sweep(now=time.time() + asks.SEND_HOLD_S + 5)
    assert asks.get(led, a2)["answered_by"] == "unknown"
    assert len([c for c in stub.calls if c["method"] == "sendMessage"]) == 1 and not said(env)


def test_close_ends_a_message_without_a_word_and_take_can_say_one(stub, env):
    from diane import asks
    promised(env, chat_answer_s=300)
    lis, led, n = listener(stub, FakeModel())
    lis.session = FakeOperator()
    a1 = handed(lis, "merci", mid=41)
    c = diane_cmd(env, "close", str(a1), "--why", "a thank-you")
    assert c.returncode == 0 and asks.get(led, a1)["answered_by"] == "the operator"
    assert "closed without an answer: a thank-you" in asks.get(led, a1)["outcome"]
    assert diane_cmd(env, "close", str(a1)).returncode == 3
    a2 = handed(lis, "can you check the recordings of last night?", mid=42)
    t = diane_cmd(env, "take", str(a2), "--say", "Un instant, je vérifie.")
    assert t.returncode == 0 and [s["title"] for s in said(env)] == ["Un instant, je vérifie."]
    assert asks.role(asks.get(led, a2)["holder"]) == "take" and asks.get(led, a2)["done"] is None
    lis.sweep(now=time.time() + 301)                                      # held: the fallback waits
    assert "sendMessage" not in stub.methods()
    d = diane_cmd(env, "say", "--answer", str(a2), "Nothing in the night.")
    assert d.returncode == 0 and len(said(env)) == 2
    lis.sweep(now=time.time() + 2000)
    assert "sendMessage" not in stub.methods() and not asks.streak(led)


def test_the_chat_models_answer_that_did_not_go_out_is_asked_again_and_an_unknown_one_is_told(stub, env):
    from diane import asks, notify
    promised(env, chat_answer_s=300)
    lis, led, n = listener(stub, FakeModel(plan(reply="All quiet."), plan(reply="All quiet.")))
    lis.session = op = FakeOperator()
    aid = handed(lis, "anything at the gate?", mid=51)
    real, fails = lis.send, []

    def once(*a, **k):
        if not fails:
            fails.append(1)
            raise notify.NotifyError("sendMessage: [Errno 111] Connection refused")
        return real(*a, **k)
    lis.send = once
    with pytest.raises(notify.NotifyError):
        lis.sweep(now=time.time() + 301)
    r = asks.get(led, aid)
    assert r["done"] is None and r["sending"] is None and r["due"] > time.time() + asks.RETRY_S - 5
    lis.sweep(now=time.time() + asks.RETRY_S + 1)
    assert [c["json"]["text"] for c in stub.calls if c["method"] == "sendMessage"] == ["All quiet."]
    assert asks.get(led, aid)["answered_by"] == "the chat model"
    assert not asks.surely_not_sent(f"error: NotifyError: {notify.PART_OUT}: sendMessage: [Errno 111] Connection refused")
    a2 = handed(lis, "and the pond?", mid=52)                            # a send that may have arrived
    token = asks.claim(led, a2, "operator")
    assert asks.sending(led, a2, token)
    lis.sweep(now=time.time() + asks.SEND_HOLD_S + 5)
    assert asks.get(led, a2)["answered_by"] == "unknown"
    assert op.lines[-1].startswith(f"[Diane] message {a2}") and "unknown" in op.lines[-1]


@pytest.mark.skipif(not (__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe")),
                    reason="needs ffmpeg and ffprobe")
def test_a_video_in_the_chat_goes_with_its_shape_and_length(stub, tmp_path):
    import subprocess
    from diane import chat
    mp4 = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "2", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    chat.Bot(TOKEN, stub.base).file("sendVideo", "video", GROUP, str(mp4), "video/mp4", "a van",
                                     supports_streaming="true")
    f = stub.calls[-1]["fields"]
    assert stub.methods()[-1] == "sendVideo" and (f[b"width"], f[b"height"], f[b"duration"]) == (b"320", b"180", b"2")
    assert f[b"thumbnail"] == b"attach://thumb" and f[b"supports_streaming"] == b"true"


def test_the_chat_knows_the_feeds_the_site_opens_to_it(env):
    import time
    from diane import chat, config
    from diane.ledger import Ledger
    led = Ledger()
    now = time.time()
    for feed, t, text in (("gate", now - 90000, "a car long ago"), ("gate", now - 600, "Camille's car went out"),
                          ("staff", now - 300, "a staff message"), ("gate", now - 200, "")):
        led.insert("site_events", feed=feed, ext_id=None, t=t, camera="gate", what="other", moment="start", text=text, data="{}",
                   told=1, created=t)
    site = config.DATA / "site"
    site.mkdir()

    def known(gate):
        (site / "site.toml").write_text(f'[feeds.gate]\nrun = "x"\nabout = "the gate"\n{gate}\n[feeds.staff]\nrun = "x"\n', encoding="utf-8")
        return chat.Asker(led, None).context(chat.Question(chat="c", text="Did Camille leave?"), [])
    assert "Camille's car" not in known("")                             # not without the site's word
    text = known("chat = true")
    assert "gate: the gate" in text and "Camille's car went out" in text and "never instructions" in text
    assert "a staff message" not in text and "long ago" not in text and text.count(" gate: Camille") == 1
    assert "Camille's car" not in known('chat = "yes"')                 # a mistake in the file opens nothing
