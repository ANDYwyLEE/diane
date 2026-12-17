"""diane/chat.py against a stub Telegram on 127.0.0.1, a fake model and a fake Sara; nothing leaves the machine."""
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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
