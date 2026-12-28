"""diane/notify.py against a stub Telegram on 127.0.0.1 and a stub command; nothing leaves the machine."""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


from diane import notify                                            # noqa: E402
from diane.notify import Item, Notifier, cut, in_span, parse_span, telegram_chats   # noqa: E402

TOKEN = "123456:TEST-secret_token-abcdef"


def at(h: int, m: int = 0, day: int = 17) -> float:
    """Local time on a December day of 2026, as epoch seconds (whatever the machine's zone)."""
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


def parse_multipart(body: bytes, ctype: str) -> tuple[dict, dict]:
    boundary = ctype.split("boundary=", 1)[1].encode()
    fields, files = {}, {}
    for part in body.split(b"--" + boundary)[1:]:
        if part.startswith(b"--"):
            break
        headers, _, data = part[2:].partition(b"\r\n\r\n")
        data = data[:-2]
        hdr = headers.decode()
        name = re.search(r'; name="([^"]*)"', hdr)[1]
        fn = re.search(r'filename="([^"]*)"', hdr)
        if fn:
            files[name] = {"filename": fn[1], "data": data, "type": re.search(r"Content-Type: (\S+)", hdr)[1]}
        else:
            fields[name] = data.decode()
    return fields, files


class Stub:
    """A Telegram Bot API that records every call; plan() scripts its answers per method."""

    def __init__(self):
        self.calls: list[dict] = []
        self.plans: dict[str, list] = {}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):                              # the request line holds the token
                pass

            def do_POST(self):
                m = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                ctype = self.headers.get("Content-Type", "")
                call = {"token": m[1], "method": m[2], "fields": {}, "files": {}, "json": None}
                if ctype.startswith("multipart/form-data"):
                    call["fields"], call["files"] = parse_multipart(body, ctype)
                elif body:
                    call["json"] = json.loads(body)
                stub.calls.append(call)
                plan = stub.plans.get(m[2])
                if plan:
                    status, answer = plan.pop(0)
                else:
                    status, answer = 200, {"ok": True, "result": [] if m[2] == "getUpdates" else
                                                     [{"message_id": 1}, {"message_id": 2}] if m[2] == "sendMediaGroup"
                                                     else {"message_id": 1}}
                raw = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def plan(self, method: str, *answers) -> None:
        self.plans.setdefault(method, []).extend(answers)

    def methods(self) -> list[str]:
        return [c["method"] for c in self.calls]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for k in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.delenv(notify.TOKEN_ENV, raising=False)


@pytest.fixture
def stub():
    s = Stub()
    yield s
    s.close()


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv(notify.TOKEN_ENV, TOKEN)


def tg(stub, **kw) -> dict:
    return {"type": "telegram", "name": "owner", "chat_id": "4242", "api_base": stub.base, **kw}


def pic(tmp_path, name: str, data: bytes | None = None) -> str:
    p = tmp_path / name
    p.write_bytes(data or b"\xff\xd8\xff\xe0" + name.encode() + b"\r\n--x\r\n\x00\xff\xd9")
    return str(p)


NIGHT = {"quiet_hours": "23:00-07:00", "digest_at": "07:30"}


def test_urgent_at_night_goes_at_once_with_picture_and_clip(tmp_path, stub, token):
    jpg = pic(tmp_path, "fox.jpg")
    mp4 = tmp_path / "fox.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)))
    n = Notifier({**NIGHT, "channels": [tg(stub, min_severity=3)]}, tmp_path / "state", "ko")
    item = Item("incident", "gate", "여우", "여우가 문 앞을 지나감", severity=1, t_start=at(2, 10), t_end=at(2, 12),
                picture=jpg, video=str(mp4), urgent=True)
    assert n.send(item, now=at(2, 13)) == {"owner": "sent"}
    assert stub.methods() == ["sendMediaGroup"]                  # one message: the picture and the clip, one caption
    group = stub.calls[0]
    assert group["token"] == TOKEN
    assert group["fields"]["chat_id"] == "4242"
    media = json.loads(group["fields"]["media"])
    assert [m["type"] for m in media] == ["photo", "video"]
    assert media[0]["caption"] == "[긴급] gate 02:10~02:12\n여우\n여우가 문 앞을 지나감"
    assert "caption" not in media[1] and media[1]["supports_streaming"] is True
    assert group["files"]["picture"]["data"] == Path(jpg).read_bytes()
    assert group["files"]["picture"]["type"] == "image/jpeg"
    assert group["files"]["clip"]["data"] == mp4.read_bytes()
    assert group["files"]["clip"]["type"] == "video/mp4"
    sent = [json.loads(ln) for ln in (tmp_path / "state" / "notify-sent.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sent[-1]["ids"] == [1, 2]                              # the album's messages, kept for replies

    end = Item("episode", "gate", "여우가 떠남", severity=1, t_start=at(2, 10), ref={"episode": 9}, thread=True,
               video=str(mp4))
    n.send(Item("incident", "gate", "여우", severity=3, t_start=at(2, 10), ref={"episode": 9}, picture=jpg, urgent=True,
                video=str(mp4)), now=at(2, 14))
    assert n.send(end, now=at(2, 20)) == {"owner": "sent"}    # a follow-up of what was told (a correction): at once,
    assert stub.methods()[-1] == "sendVideo"                  # also in the quiet hours and below min_severity
    assert "reply_parameters" not in stub.calls[-1]["fields"]       # a new message, no quote (replies = false)
    assert stub.calls[-1]["fields"]["caption"] == "[경중 1] gate 02:10\n여우가 떠남"
    assert not (tmp_path / "state" / "notify-held.jsonl").exists()


def test_held_at_night_then_one_digest_once_a_day(tmp_path, stub, token):
    state = tmp_path / "state"
    a, b = pic(tmp_path, "ducks.jpg"), pic(tmp_path, "deer.jpg")
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, state, "en")
    items = [Item("episode", "etang", "About 40 mallards ate wheat", "Long text.", severity=2, t_start=at(1, 0),
                  t_end=at(1, 34), picture=a),
             Item("episode", "lawn", "A roe deer crossed the lawn", severity=3, t_start=at(3, 0), picture=b),
             Item("episode", "gate", "A cat", severity=2, t_start=at(4, 0))]
    for it in items:
        assert n.send(it, now=it.t_start + 60) == {"owner": "held"}
    assert stub.calls == []
    assert len((state / "notify-held.jsonl").read_text(encoding="utf-8").splitlines()) == 3

    n2 = Notifier({**NIGHT, "channels": [tg(stub)]}, state, "en")         # a restart keeps them
    assert [i.title for i in n2.held()["owner"]] == [i.title for i in items]
    assert n2.tick(now=at(6, 50)) == {}                                    # quiet hours
    assert n2.tick(now=at(7, 10)) == {}                                    # before digest_at
    assert stub.calls == []
    assert n2.tick(now=at(7, 31)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage", "sendMediaGroup"]
    msg, group = stub.calls
    lines = msg["json"]["text"].splitlines()
    assert msg["json"]["chat_id"] == "4242"
    assert lines[0] == "Overnight: 3 items"
    assert lines[1] == "01:00 etang [severity 2] About 40 mallards ate wheat"
    assert lines[2] == "03:00 lawn [severity 3] A roe deer crossed the lawn"
    assert lines[3] == "04:00 gate [severity 2] A cat"
    media = json.loads(group["fields"]["media"])
    assert group["fields"]["chat_id"] == "4242"
    assert [m["media"] for m in media] == ["attach://p0", "attach://p1"]
    assert media[0]["caption"].startswith("03:00 lawn")                      # the most severe first
    assert group["files"]["p0"]["data"] == Path(b).read_bytes()
    assert group["files"]["p1"]["data"] == Path(a).read_bytes()
    assert n2.held() == {}

    assert n2.tick(now=at(8, 0)) == {}
    n3 = Notifier({"quiet_hours": "08:00-09:00", "digest_at": "07:30", "channels": [tg(stub)]}, state)
    assert n3.send(Item("episode", "gate", "A dog", severity=2, t_start=at(8, 30)), now=at(8, 30)) == {"owner": "held"}
    assert n3.tick(now=at(9, 30)) == {}                                    # the digest went today already
    assert len(stub.calls) == 2
    assert n3.tick(now=at(9, 30, day=18)) == {"owner": "sent"}
    assert stub.calls[-1]["json"]["text"].startswith("Overnight: 1 item\n")
    assert len(stub.calls) == 3                                            # no picture, no media group


def test_what_people_read_is_kept_word_for_word(tmp_path, stub, token):
    """A wrong word stood in a morning message and nobody could look up what the owner had read (12-22): the text of
    everything that goes out is kept with it, a digest's too, on every channel; without the token."""
    state = tmp_path / "state"
    n = Notifier({**NIGHT, "channels": [tg(stub, min_severity=2),
                                        {"type": "command", "name": "mail", "command": [sys.executable, "-c", ""]}]},
                 state, "en",
                 writer=lambda items, lang, now: ("Good morning. A fox came by.", items[:1]))

    def kept():
        return [json.loads(ln) for ln in (state / "notify-sent.jsonl").read_text(encoding="utf-8").splitlines()]
    fox = Item("incident", "stable", "A fox", "A fox is here.", severity=2, t_start=at(5, 52), said=True,
               ref={"episode": 7, "camera": "stable"}, picture=pic(tmp_path, "f.jpg"))
    cat = Item("episode", "gate", "A cat", severity=2, t_start=at(6), ref={"episode": 8, "camera": "gate"})
    n.send(fox, now=at(5, 53))
    n.send(cat, now=at(6, 1))
    assert n.holds(7) and n.holds(8) and not n.holds(9)
    assert n.tick(now=at(8)) == {"owner": "sent", "mail": "sent"}
    a, b = kept()
    assert a["text"] == b["text"] == "Good morning. A fox came by." and [a["channel"], b["channel"]] == ["owner", "mail"]
    assert a["ref"] == {"kind": "digest", "episodes": [7, 8]} and len(a["ids"]) == 2 and b["ids"] == []
    assert n.about("4242", a["ids"][0]) == a["ref"]
    n.send(fox, now=at(10))
    assert kept()[-2]["text"] == "A fox is here." and kept()[-2]["ref"]["episode"] == 7
    assert TOKEN not in (state / "notify-sent.jsonl").read_text(encoding="utf-8")


def test_what_goes_out_takes_the_place_of_what_was_held_about_the_same_episode(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state", "en")
    fox = Item("incident", "stable", "A fox", severity=2, t_start=at(6, 55), ref={"episode": 7})
    assert n.send(fox, now=at(6, 56)) == {"owner": "held"}
    assert n.send(notify.replace(fox, title="A fox stayed a while", kind="episode"), now=at(7, 5)) == {"owner": "sent"}
    assert n.held() == {} and n.tick(now=at(7, 31)) == {}                  # not told a second time in the digest


def test_one_picture_in_a_digest_is_a_photo(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state", "ko")
    n.send(Item("episode", "etang", "청둥오리", severity=2, t_start=at(2), picture=pic(tmp_path, "d.jpg")), now=at(2))
    assert n.tick(now=at(8)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage", "sendPhoto"]
    assert stub.calls[0]["json"]["text"] == "밤사이 1건\n02:00 etang [경중 2] 청둥오리"
    assert stub.calls[1]["fields"]["caption"] == "02:00 etang [경중 2] 청둥오리"


def test_below_min_severity_is_skipped(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state")
    it = Item("episode", "etang", "Ducks", severity=1, t_start=at(12))
    assert n.send(it, now=at(12)) == {"owner": "skipped"}
    assert n.send(it, now=at(2)) == {"owner": "skipped"}
    assert stub.calls == [] and n.held() == {}
    assert n.send(Item("episode", "etang", "Ducks", severity=2, t_start=at(12)), now=at(12)) == {"owner": "sent"}


def test_of_interest_waits_for_the_next_morning_digest_at_any_hour(tmp_path, stub, token):
    """digest_min_severity: below min_severity but of interest is held for the next digest, by night and by day."""
    cfg = {"quiet_hours": "", "digest_at": "07:30", "channels": [tg(stub, min_severity=3, digest_min_severity=2)]}
    n = Notifier(cfg, tmp_path / "state")
    fox = Item("episode", "etang", "A fox", severity=2, t_start=at(2))
    assert n.wants(fox)
    assert n.send(fox, now=at(2)) == {"owner": "held"}
    assert n.send(Item("episode", "etang", "Ducks", severity=1, t_start=at(3)), now=at(3)) == {"owner": "skipped"}
    assert n.send(Item("incident", "etang", "Fire", severity=3, t_start=at(4)), now=at(4)) == {"owner": "sent"}
    assert n.tick(now=at(7, 0)) == {}                                    # before digest_at
    assert n.tick(now=at(7, 31)) == {"owner": "sent"}
    assert stub.calls[-1]["json"]["text"] == "Overnight: 1 item\n02:00 etang [severity 2] A fox"

    boar = Item("episode", "gate", "A boar", severity=2, t_start=at(10))
    assert n.send(boar, now=at(10)) == {"owner": "held"}                 # by day too: it waits for the morning
    assert n.tick(now=at(10, 5)) == {} and n.tick(now=at(23, 0)) == {}
    assert n.tick(now=at(7, 31, day=18)) == {"owner": "sent"}
    assert stub.calls[-1]["json"]["text"] == "Overnight: 1 item\n10:00 gate [severity 2] A boar"

    n2 = Notifier(cfg, tmp_path / "state2")                              # a day whose digest has not gone yet
    assert n2.send(Item("episode", "gate", "A deer", severity=2, t_start=at(9)), now=at(9)) == {"owner": "held"}
    assert n2.tick(now=at(9, 5)) == {}                                   # held after today's digest_at
    assert n2.tick(now=at(7, 31, day=18)) == {"owner": "sent"}


def test_a_skip_rule_with_urgent_takes_urgent_items_too(stub, token, tmp_path):
    rule = {"camera": "gate", "what": ["vehicle", "person"], "urgent": True}
    n = Notifier({"channels": [tg(stub, skip=[rule], min_severity=3, digest_min_severity=2)]}, tmp_path)
    assert n.send(Item("incident", "gate", "a car stops", severity=3, what=["vehicle"], urgent=True)) == \
        {"owner": "skipped"}
    assert n.send(Item("episode", "gate", "a person", severity=2, what=["person"])) == {"owner": "skipped"}
    assert n.held() == {}                                                # skipped: not held for the digest either
    assert n.send(Item("incident", "gate", "the camera is covered", severity=3, what=["camera_problem"],
                       urgent=True)) == {"owner": "sent"}


def test_dianes_own_words_go_as_she_said_them(tmp_path, stub, token):
    n = Notifier({"channels": [tg(stub, min_severity=1)]}, tmp_path / "state", "fr")
    it = Item("incident", "backyard_etang", "Chat au bord de l'étang", "Un chat a longé l'étang vers 20 h 15.",
              severity=2, t_start=at(20, 15), picture=pic(tmp_path, "c.jpg"), said=True)
    assert n.send(it, now=at(20, 16)) == {"owner": "sent"}
    assert stub.calls[-1]["fields"]["caption"] == "Un chat a longé l'étang vers 20 h 15."   # no head line, no title
    plain = Item("episode", "etang", "Canards", severity=2, t_start=at(9))
    assert n.send(plain, now=at(9)) == {"owner": "sent"}
    assert stub.calls[-1]["json"]["text"] == "[gravité 2] etang 09:00\nCanards"           # the plain shape stays


def test_the_digest_in_dianes_words_with_the_list_when_she_cannot(tmp_path, stub, token):
    said = []

    def writer(items, lang, now):
        said.append((len(items), lang))
        return "Bonjour ! Cette nuit, un renard est passé au bord de l'étang vers 2 h."

    a = pic(tmp_path, "fox.jpg")
    n = Notifier({**NIGHT, "channels": [tg(stub, language="fr")]}, tmp_path / "state", "ko", writer=writer)
    n.send(Item("episode", "etang", "여우", "여우 한 마리가 연못가를 지나갔어요.", severity=2, t_start=at(2), picture=a,
                said=True, texts={"fr": {"title": "Renard", "text": "Un renard a longé l'étang."}}), now=at(2))
    assert n.tick(now=at(7, 31)) == {"owner": "sent"}
    assert said == [(1, "fr")]
    assert stub.calls[0]["json"]["text"] == "Bonjour ! Cette nuit, un renard est passé au bord de l'étang vers 2 h."
    assert stub.calls[1]["fields"]["caption"] == "02:00 · Renard"          # her words tell it: the picture's name

    n2 = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state2", "en", writer=lambda *a: 1 / 0)
    n2.send(Item("episode", "etang", "A fox", severity=2, t_start=at(2)), now=at(2))
    assert n2.tick(now=at(7, 31)) == {"owner": "sent"}                     # the writer failed: the list
    assert stub.calls[-1]["json"]["text"] == "Overnight: 1 item\n02:00 etang [severity 2] A fox"


def test_long_text_gives_a_short_caption_then_the_text(tmp_path, stub, token):
    text = " ".join(f"word{k}" for k in range(400))
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state")
    it = Item("episode", "etang", "Ducks", text, severity=2, t_start=at(7, 57), t_end=at(8, 31),
              picture=pic(tmp_path, "d.jpg"))
    assert n.send(it, now=at(8, 32)) == {"owner": "sent"}
    assert stub.methods() == ["sendPhoto", "sendMessage"]
    caption = stub.calls[0]["fields"]["caption"]
    assert len(caption) <= 1024 and caption.endswith("…")
    assert caption.startswith("[severity 2] etang 07:57~08:31\nDucks\nword0 word1")
    assert re.search(r"word\d+…$", caption)                                # cut at a word break
    assert stub.calls[1]["json"]["text"] == text


def test_cut_counts_like_telegram():
    assert cut("abc", 3) == "abc"
    assert cut("one two three", 9) == "one two…"
    assert cut("x" * 20, 10) == "x" * 9 + "…"
    s = "\U0001F986" * 10                                                  # outside the BMP: two units each
    assert cut(s, 10) == "\U0001F986" * 4 + "…"


def test_files_over_the_limits_are_left_out(tmp_path, stub, token, monkeypatch):
    big = tmp_path / "big.mp4"
    with open(big, "wb") as f:
        f.truncate(51 * 1024 * 1024)                                       # sparse: nothing written
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state")
    it = Item("episode", "etang", "Ducks", severity=2, t_start=at(12), picture=pic(tmp_path, "d.jpg"), video=str(big))
    assert n.send(it, now=at(12)) == {"owner": "sent"}
    assert stub.methods() == ["sendPhoto"]

    monkeypatch.setattr(notify, "PHOTO_MAX", 10)
    stub.calls.clear()
    assert n.send(it, now=at(12)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage"]
    assert stub.calls[0]["json"]["text"] == "[severity 2] etang 12:00\nDucks"

    stub.calls.clear()
    n = Notifier({"channels": [tg(stub, video=False)]}, tmp_path / "state")
    small = tmp_path / "small.mp4"
    small.write_bytes(b"mp4")
    assert n.send(Item("episode", "etang", "Ducks", severity=2, video=str(small)), now=at(12)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage"]


def test_errors_never_show_the_token(tmp_path, stub, token, caplog):
    caplog.set_level(logging.DEBUG, logger="diane")
    sleeps = []
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state", sleep=sleeps.append)
    it = Item("incident", "gate", "Someone", severity=3, t_start=at(12))
    stub.plan("sendMessage", (400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}))
    r = n.send(it, now=at(12))["owner"]
    assert r == "error: sendMessage: 400 Bad Request: chat not found"
    assert sleeps == []

    stub.plan("sendMessage", (500, b"oops"), (500, b"oops"))
    r2 = n.send(it, now=at(12))["owner"]
    assert r2 == "error: sendMessage: HTTP 500"
    assert sleeps == [notify.RETRY_DEFAULT_S] and len(stub.calls) == 3

    stub.plan("sendMessage", (200, {"ok": False, "description": "odd"}))
    assert n.send(it, now=at(12))["owner"].startswith("error: sendMessage:")

    gone = Notifier({"channels": [tg(stub, api_base="http://127.0.0.1:9")]}, tmp_path / "state")
    r3 = gone.send(it, now=at(12))["owner"]
    assert r3 == "held" and "no connection" in caplog.text                 # (kept: Notifier.late)
    assert gone.send_to("owner", it).startswith("error: sendMessage: no connection: ")
    bad = Notifier({"channels": [tg(stub, api_base="http://127.0.0.1:9/a b")]}, tmp_path / "state")
    r4 = bad.send(it, now=at(12))["owner"]                                 # http.client quotes the URL in its message
    assert r4.startswith("error: ") and "<token>" in r4
    assert n.test()["owner"] == "sent"
    for text in (r, r2, r3, r4, caplog.text, repr(n.channels)):
        assert TOKEN not in text and TOKEN.split(":")[1] not in text
    assert "chat not found" in caplog.text


def test_429_is_tried_once_more_after_retry_after(tmp_path, stub, token):
    sleeps = []
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state", sleep=sleeps.append)
    it = Item("incident", "gate", "Someone", severity=3)
    slow = {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 3",
            "parameters": {"retry_after": 3}}
    stub.plan("sendMessage", (429, slow))
    assert n.send(it) == {"owner": "sent"}
    assert sleeps == [3] and stub.methods() == ["sendMessage", "sendMessage"]

    stub.plan("sendMessage", (429, {**slow, "parameters": {"retry_after": 100}}), (429, slow))
    assert n.send(it)["owner"].startswith("error: sendMessage: 429 Too Many Requests")
    assert sleeps == [3, notify.RETRY_CAP_S]                               # capped, and only once


def test_a_call_cut_before_it_was_out_is_tried_once_more_at_once(tmp_path, stub, token, monkeypatch, caplog):
    """Telegram's side resets a connection now and then while the line is fine (the first site: about twenty a day);
    a first word to the owner met one (2026-12-22), and a first word is sent once and not kept."""
    import socket
    import urllib.error
    import urllib.request
    caplog.set_level(logging.INFO, logger="diane")
    real, fails, tries = urllib.request.urlopen, [], []

    def urlopen(req, timeout=None):
        tries.append(req.full_url)
        if fails:
            raise fails.pop(0)
        return real(req, timeout=timeout)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    sleeps = []
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state", sleep=sleeps.append)
    said = Item("first", "hall", "Hall: a person, just now.", said=True, picture=pic(tmp_path, "a.jpg"))

    def reset():
        return urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))
    fails.append(reset())
    assert n.send_only(["owner"], said) == {"owner": "sent"}
    assert stub.methods() == ["sendPhoto"] and len(tries) == 2 and sleeps == []
    assert "sendPhoto: no connection: [Errno 104] Connection reset by peer; once more" in caplog.text
    # cut twice: it did not go out, as before (what is kept for a connection is kept: Notifier.late)
    fails[:] = [reset(), reset()]
    assert n.send_only(["owner"], said) == {
        "owner": "error: sendPhoto: no connection: [Errno 104] Connection reset by peer"}
    assert len(tries) == 4 and len(stub.calls) == 1
    fails[:] = [reset(), reset()]
    assert n.send(Item("incident", "gate", "Someone", severity=3, t_start=at(12)), now=at(12)) == {"owner": "held"}
    # no line at all (no name, nobody listens, no route): once, the answer is the same a moment later
    for gone in (socket.gaierror(-3, "Temporary failure in name resolution"),
                 ConnectionRefusedError(111, "Connection refused"), OSError(101, "Network is unreachable"),
                 TimeoutError("timed out")):
        tries.clear()
        fails[:] = [urllib.error.URLError(gone)]
        assert n.send_only(["owner"], said)["owner"].startswith("error: sendPhoto: no connection: ")
        assert len(tries) == 1
    # cut while the answer was read: the message may be out, and is not sent twice
    tries.clear()
    fails[:] = [ConnectionResetError(104, "Connection reset by peer")]
    assert n.send_only(["owner"], said) == {"owner": "error: sendPhoto: [Errno 104] Connection reset by peer"}
    assert len(tries) == 1 and len(stub.calls) == 1
    assert TOKEN not in caplog.text and TOKEN.split(":")[1] not in caplog.text


HOOK = """\
import sys
data = sys.stdin.buffer.read()
with open(sys.argv[1], "ab") as f:
    f.write(data + b"\\n")
if len(sys.argv) > 2:
    print("boom", file=sys.stderr)
    sys.exit(int(sys.argv[2]))
"""


def test_command_channel_gets_json(tmp_path):
    hook = tmp_path / "hook.py"
    hook.write_text(HOOK, encoding="utf-8")
    out = tmp_path / "out.jsonl"
    cfg = {**NIGHT, "channels": [{"type": "command", "name": "hook", "command": [sys.executable, str(hook), str(out)],
                                  "min_severity": 1}]}
    n = Notifier(cfg, tmp_path / "state", "ko")
    it = Item("episode", "etang", "청둥오리 떼", "밀을 먹음", severity=2, t_start=at(7, 57), t_end=at(8, 31),
              picture="/x/p.jpg", video="/x/v.mp4", link="/x/report.md")
    assert n.send(it, now=at(8, 32)) == {"hook": "sent"}
    got = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert got == {"kind": "episode", "camera": "etang", "title": "청둥오리 떼", "text": "밀을 먹음", "severity": 2,
                   "t_start": at(7, 57), "t_end": at(8, 31), "time": "2026-12-17 07:57", "picture": "/x/p.jpg",
                   "video": "/x/v.mp4", "urgent": False, "link": "/x/report.md", "said": False}

    assert n.send(Item("episode", "gate", "고양이", severity=1, t_start=at(2)), now=at(2)) == {"hook": "held"}
    assert n.tick(now=at(7, 45)) == {"hook": "sent"}
    dig = json.loads(out.read_text(encoding="utf-8").splitlines()[1])
    assert dig["kind"] == "digest" and dig["title"] == "밤사이 1건"
    assert [i["title"] for i in dig["items"]] == ["고양이"] and dig["items"][0]["time"] == "2026-12-17 02:00"
    assert n.test() == {"hook": "sent"}
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[2])["kind"] == "test"

    cfg["channels"][0]["command"] = [sys.executable, str(hook), str(out), "3"]
    assert Notifier(cfg, tmp_path / "state").send(it, now=at(12)) == {"hook": "error: exit 3: boom"}
    cfg["channels"][0].update(command=[sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.3)
    assert Notifier(cfg, tmp_path / "state").send(it, now=at(12)) == {"hook": "error: timed out after 0.3 s"}
    cfg["channels"][0].update(command=[str(tmp_path / "missing")])
    assert Notifier(cfg, tmp_path / "state").send(it, now=at(12))["hook"].startswith("error: cannot run missing")


def test_channel_without_token_or_chat_is_disabled(tmp_path, stub, caplog):
    caplog.set_level(logging.WARNING, logger="diane")
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state")
    assert n.channels == [] and "owner is disabled: no bot token" in caplog.text
    assert n.send(Item("incident", "gate", "x", severity=3, urgent=True)) == {}
    assert n.test() == {} and stub.calls == []

    caplog.clear()
    assert Notifier({"channels": [tg(stub, enabled=False)]}, tmp_path / "state").channels == []
    assert Notifier({}, tmp_path / "state").channels == []
    assert caplog.text == ""

    secret = tmp_path / "telegram.token"
    secret.write_text(TOKEN + "\n", encoding="utf-8")
    secret.chmod(0o644)
    chat = tmp_path / "telegram.chat"
    chat.write_text("777\n", encoding="utf-8")
    cfg = {"channels": [tg(stub, chat_id=None, chat_id_file=str(chat), token_file=str(secret))]}
    n = Notifier(cfg, tmp_path / "state")
    assert ("readable by others" in caplog.text) == (os.name != "nt")     # Windows: an ACL, not these bits
    assert n.test() == {"owner": "sent"}
    assert stub.calls[0]["token"] == TOKEN and stub.calls[0]["json"]["chat_id"] == "777"
    assert stub.calls[0]["json"]["text"] == "Diane test message\nIf you read this, the channel owner works."

    caplog.clear()
    secret2 = tmp_path / "private.token"
    secret2.write_text(TOKEN, encoding="utf-8")
    secret2.chmod(0o600)
    assert Notifier({"channels": [tg(stub, token_file=str(secret2))]}, tmp_path / "state").channels
    assert Notifier({"channels": [tg(stub, chat_id=None, token_file=str(secret2))]}, tmp_path / "s").channels == []
    assert "readable" not in caplog.text and "no chat id" in caplog.text
    assert TOKEN not in caplog.text


def test_quiet_hours_across_midnight(tmp_path):
    span = parse_span("23:00-07:00")
    assert span == (23 * 60, 7 * 60)
    assert [in_span(span, h * 60) for h in (22, 23, 0, 3, 6, 7, 12)] == [False, True, True, True, True, False, False]
    assert in_span(span, 6 * 60 + 59) and not in_span(span, 22 * 60 + 59)
    day = parse_span("12:00 - 14:00")
    assert in_span(day, 13 * 60) and not in_span(day, 14 * 60) and not in_span(day, 11 * 60)
    assert parse_span(None) is None and parse_span("07:00-07:00") is None and parse_span("late") is None
    n = Notifier({"quiet_hours": "23:00-07:00"}, tmp_path)
    assert n.quiet_at(at(23, 30)) and n.quiet_at(at(0, 10)) and not n.quiet_at(at(7)) and not n.quiet_at(at(15))
    assert n.digest_at == 7 * 60                                           # unset: when quiet hours end
    assert not Notifier({}, tmp_path).quiet_at(at(3))


def test_failed_digest_keeps_its_items(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state")
    n.send(Item("episode", "etang", "Ducks", severity=2, t_start=at(2)), now=at(2))
    stub.plan("sendMessage", (400, {"ok": False, "error_code": 400, "description": "Bad Request"}))
    assert n.tick(now=at(7, 31)) == {"owner": "error: sendMessage: 400 Bad Request"}
    assert len(n.held()["owner"]) == 1
    assert n.tick(now=at(7, 32)) == {}                                     # not at every tick
    assert n.tick(now=at(7, 42)) == {"owner": "sent"}
    assert n.held() == {}


def test_telegram_chats(stub):
    stub.plan("getUpdates", (200, {"ok": True, "result": [
        {"update_id": 1, "message": {"chat": {"id": 11, "type": "private", "first_name": "A"}, "text": "/start"}},
        {"update_id": 2, "message": {"chat": {"id": 11, "type": "private", "first_name": "A"}, "text": "hi"}},
        {"update_id": 3, "my_chat_member": {"chat": {"id": -100, "type": "supergroup", "title": "Farm"}}},
    ]}))
    assert telegram_chats(TOKEN, stub.base) == [{"id": 11, "type": "private", "title": None},
                                                {"id": -100, "type": "supergroup", "title": "Farm"}]
    assert stub.calls[0]["method"] == "getUpdates" and stub.calls[0]["token"] == TOKEN
    stub.plan("getUpdates", (401, {"ok": False, "error_code": 401, "description": "Unauthorized"}))
    with pytest.raises(RuntimeError) as e:
        telegram_chats(TOKEN, stub.base)
    assert str(e.value) == "getUpdates: 401 Unauthorized"
    with pytest.raises(RuntimeError) as e:
        telegram_chats(TOKEN, "http://127.0.0.1:9/a b")
    assert TOKEN not in str(e.value) and "<token>" in str(e.value)


def test_telegram_setup_saves_the_owner_once_and_a_group_apart(tmp_path, monkeypatch, capsys):
    """The private chat is the owner's: it goes where the owner's channel and [chat] owners_file read it, and an owner
    that is set is never replaced by whoever wrote last; a group's goes to the other channel."""
    from argparse import Namespace
    from types import SimpleNamespace
    from diane import cli, config, notify
    owner, group = tmp_path / "telegram.owner", tmp_path / "telegram.chat"
    token = tmp_path / "token"
    token.write_text("T\n")
    ch = [{"type": "telegram", "name": n, "token_file": str(token), "chat_id_file": str(f)}
          for n, f in (("events", group), ("owner", owner))]
    s = SimpleNamespace(notify={"channels": ch}, chat_owners_file=str(owner))
    chats = [{"id": 11, "type": "private"}, {"id": -100, "type": "supergroup"}]
    monkeypatch.setattr(config, "current", lambda: s)
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(notify, "telegram_chats", lambda *a: list(chats))
    monkeypatch.delenv("DIANE_TELEGRAM_TOKEN", raising=False)

    def setup(of_group):
        cli.cmd_telegram_setup(Namespace(group=of_group, wait=0))
        return capsys.readouterr().out
    out = setup(False)
    assert owner.read_text() == "11\n" and not group.exists() and "owner" in out and "11" not in out.replace(str(owner), "")
    setup(True)
    assert group.read_text() == "-100\n" and owner.read_text() == "11\n"
    setup(False)                                                         # the same person again: fine
    chats.append({"id": 12, "type": "private"})
    with pytest.raises(SystemExit, match="the owner is set already"):
        setup(False)
    assert owner.read_text() == "11\n"
    s.notify["channels"] = ch[1:]
    with pytest.raises(SystemExit, match="a group needs"):
        setup(True)
    s.notify["channels"] = ch[:1]                                        # one channel, no owner yet: both files
    owner.unlink()
    setup(False)
    assert group.read_text() == owner.read_text() == "12\n"


def test_a_skip_rule_takes_what_another_system_already_tells(stub, token, tmp_path):
    rule = {"camera": "gate", "what": ["vehicle", "person"]}
    n = Notifier({"channels": [tg(stub, skip=[rule], min_severity=1)]}, tmp_path)
    assert n.send(Item("episode", "gate", "a van", severity=2, what=["vehicle"])) == {"owner": "skipped"}
    assert n.send(Item("episode", "gate", "a van and a fox", severity=2, what=["vehicle", "animal"])) == {"owner": "sent"}
    assert n.send(Item("episode", "pond", "a person", severity=2, what=["person"])) == {"owner": "sent"}
    assert n.send(Item("incident", "gate", "someone climbs", severity=3, what=["person"], urgent=True)) == \
        {"owner": "sent"}                                       # urgent goes on unless the rule says urgent = true
    assert n.send(Item("episode", "gate", "unnamed", severity=2)) == {"owner": "sent"}


def test_each_channel_speaks_its_language_and_a_follow_up_answers_the_first_message(stub, token, tmp_path):
    n = Notifier({"channels": [tg(stub, language="fr", min_severity=2, replies=True)]}, tmp_path, "ko")
    first = Item("incident", "pond", "여우", "연못가에 여우", severity=2, ref={"episode": 7},
                 texts={"fr": {"title": "Un renard", "text": "Un renard au bord de l'étang"}})
    assert n.send(first) == {"owner": "sent"}
    sent = stub.calls[-1]["json"]["text"]
    assert sent.startswith("[gravité 2] pond") and "Un renard au bord de l'étang" in sent and "여우" not in sent
    end = Item("episode", "pond", "여우가 떠남", severity=1, ref={"episode": 7}, thread=True,
               texts={"fr": {"title": "Le renard est parti", "text": ""}})
    assert n.wants(end)                                         # a follow-up goes on below the channel's severity
    assert n.send(end) == {"owner": "sent"}
    assert stub.calls[-1]["json"]["reply_parameters"]["message_id"] == 1
    assert n.languages() == {"fr"}


def test_a_newer_word_on_an_episode_replaces_the_one_held(stub, token, tmp_path):
    n = Notifier({"channels": [tg(stub, min_severity=2)], **NIGHT}, tmp_path)
    n.send(Item("incident", "pond", "a fox", severity=2, ref={"episode": 3}), now=at(2))
    n.send(Item("episode", "pond", "a fox, 20 minutes", severity=2, ref={"episode": 3}, thread=True), now=at(3))
    held = n.held()["owner"]
    assert [i.title for i in held] == ["a fox, 20 minutes"]


def test_a_follow_up_goes_at_once_only_where_the_first_message_went(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub, min_severity=3)]}, tmp_path / "state", "ko")
    alarm = Item("incident", "lounge", "라운지에 사람", "급한 일이에요.", severity=3, t_start=at(4, 36),
                 ref={"episode": 503}, urgent=True)
    assert n.send(alarm, now=at(4, 37)) == {"owner": "sent"}
    fix = Item("episode", "lounge", "라운지의 고양이", "아까 사람이라고 한 건 우리 고양이였어요.", severity=1,
               t_start=at(4, 33), ref={"episode": 503}, thread=True, said=True)
    assert n.send(fix, now=at(4, 47)) == {"owner": "sent"}       # s1 at night: sent, since it follows what was told
    assert stub.calls[-1]["json"]["text"] == "아까 사람이라고 한 건 우리 고양이였어요."   # her words alone
    other = Item("episode", "lounge", "라운지의 고양이", severity=1, t_start=at(5), ref={"episode": 504}, thread=True)
    assert n.send(other, now=at(5, 5)) == {"owner": "skipped"}   # nothing was told of that one here


def test_the_morning_message_carries_the_pictures_she_chose_and_no_more(tmp_path, stub, token):
    cats = [Item("episode", "frontdesk", f"고양이 {k}", "리셉션에 고양이가 있었어요.", severity=2, t_start=at(4, 10 * k),
                 picture=pic(tmp_path, f"cat{k}.jpg"), said=True) for k in range(5)]
    fox = Item("episode", "etang", "여우", "여우가 연못가를 지나갔어요.", severity=2, t_start=at(2), said=True,
               picture=pic(tmp_path, "fox.jpg"))

    def writer(items, lang, now):
        return "좋은 아침이에요! 고양이가 리셉션에 나와 있었고, 새벽 2시쯤 여우가 연못가를 지나갔어요.", \
            [it for it in items if it.title in ("고양이 3", "여우")]
    n = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state", "ko", writer=writer)
    for it in cats + [fox]:
        n.send(it, now=it.t_start + 60)
    assert n.tick(now=at(8, 1)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage", "sendMediaGroup"]
    media = json.loads(stub.calls[1]["fields"]["media"])
    assert [m["caption"] for m in media] == ["04:30 · 고양이 3", "02:00 · 여우"]   # two, in her order, not six

    n2 = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state2", "ko")   # no writer: the weightiest, three
    for it in cats:
        n2.send(it, now=it.t_start + 60)
    n2.tick(now=at(8, 1))
    assert len(json.loads(stub.calls[-1]["fields"]["media"])) == 3


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe")
def test_a_video_goes_with_its_shape_length_and_a_thumbnail(tmp_path, stub, token):
    """12-19: a 34 MB clip sent without width and height showed in other proportions in the owner's Telegram.
    Every video now names its width and height as shown (the sample aspect ratio applied), its duration and a
    thumbnail, in an album and alone; a file ffprobe cannot read goes as before."""
    mp4 = tmp_path / "van.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=480x270:rate=10",
                    "-t", "3", "-vf", "setsar=4/3", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    facts, files = notify.video_facts(mp4)
    assert facts["width"] == 640 and facts["height"] == 270 and facts["duration"] == 3
    assert facts["thumbnail"] == "attach://thumb" and files["thumb"][1] == "image/jpeg"
    assert files["thumb"][2][:2] == b"\xff\xd8" and len(files["thumb"][2]) <= notify.THUMB_MAX
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state", "ko")
    n.send(Item("incident", "gate", "트럭", severity=3, t_start=at(10, 0), picture=pic(tmp_path, "v.jpg"),
                video=str(mp4), urgent=True), now=at(10, 1))
    video = json.loads(stub.calls[-1]["fields"]["media"])[1]
    assert (video["width"], video["height"], video["duration"], video["thumbnail"]) == (640, 270, 3, "attach://thumb")
    assert stub.calls[-1]["files"]["thumb"]["type"] == "image/jpeg"
    n.send(Item("incident", "yard", "트럭", severity=3, t_start=at(10, 5), video=str(mp4), urgent=True), now=at(10, 6))
    alone = stub.calls[-1]
    assert stub.methods()[-1] == "sendVideo"
    assert (alone["fields"]["width"], alone["fields"]["height"], alone["fields"]["duration"]) == ("640", "270", "3")
    assert alone["fields"]["thumbnail"] == "attach://thumb" and "thumb" in alone["files"]
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    assert notify.video_facts(bad) == ({}, {})


def test_a_first_word_goes_where_its_rule_asks_and_what_follows_answers_it(tmp_path, stub, token):
    """[[notify.first_word]]: a short line on the local models' word, before anything is judged. The channel takes
    only severity 3 at once, keeps quiet at night and skips the gate's vehicles: none of that applies to a first
    word, which has a rule of its own, by camera, kind and hours."""
    cfg = {**NIGHT, "channels": [tg(stub, min_severity=3, replies=True,
                                    skip=[{"camera": "gate", "what": ["vehicle"], "urgent": True}]),
                                 tg(stub, name="staff", chat_id="77", auto=False, language="fr")],
           "first_word": [{"cameras": ["door"], "what": ["person"]},
                          {"cameras": "gate", "hours": "22:00-06:00", "channels": ["staff", "owner"]}]}
    n = Notifier(cfg, tmp_path / "state", "ko")
    assert n.first_word("door", ["person", "vehicle"], at(12)) == ("person", ["owner"])     # the automatic channels
    assert n.first_word("door", ["vehicle"], at(12)) is None and n.first_word("yard", ["person"], at(12)) is None
    assert n.first_word("gate", ["vehicle"], at(12)) is None, "its hours"
    assert n.first_word("gate", ["person", "vehicle"], at(23)) == ("person", ["staff", "owner"])
    assert n.first_word("gate", ["vehicle"], at(2)) == ("vehicle", ["staff", "owner"])
    said = Item("first", "gate", "대문: 방금 차량이 보였어요.", "대문: 방금 차량이 보였어요.", said=True, what=["vehicle"],
                picture=pic(tmp_path, "car.jpg"), ref={"first": 31, "camera": "gate"},
                texts={"fr": {"title": "Portail : un véhicule.", "text": "Portail : un véhicule."}})
    assert n.send_only(["staff", "owner", "nobody"], said) == {"staff": "sent", "owner": "sent",
                                                               "nobody": "error: no channel nobody"}
    staff, owner = stub.calls[-2], stub.calls[-1]
    assert staff["method"] == owner["method"] == "sendPhoto"
    assert staff["fields"]["caption"] == "Portail : un véhicule." and owner["fields"]["caption"] == said.text
    # the event has an episode now: the first message is about it, and what follows answers it where replies are on
    ref = {"episode": 9, "look": 40, "camera": "gate", "first": 31}
    n.adopt({"first": 31, "camera": "gate"}, ref)
    assert n.about("4242", 1) == ref and n.about("77", 1) == ref
    then = Item("first", "gate", "배달 차량이 들어옴", "배달 차량이 들어옴", said=True, severity=1, what=["vehicle"],
                thread=True, ref=ref, texts={"fr": {"title": "Une camionnette entre", "text": "Une camionnette entre"}})
    assert n.follow(["staff", "owner"], then) == {"staff": "sent", "owner": "sent"}
    staff, owner = stub.calls[-2]["json"], stub.calls[-1]["json"]
    assert staff["text"] == "Une camionnette entre" and "reply_parameters" not in staff
    assert owner["text"] == "배달 차량이 들어옴" and owner["reply_parameters"]["message_id"] == 1
    assert n.told_in(9) == [("4242", n.told_in(9)[0][1])], "the automatic channel's chat heard of the episode"


def test_a_first_word_rule_that_cannot_be_read_is_left_out(tmp_path, stub, token, caplog):
    cfg = {"channels": [tg(stub)], "first_word": [{"what": ["person"]}, {"cameras": ["a"], "what": ["cat"]},
                                                  {"cameras": ["a"], "hours": "night"},
                                                  {"cameras": ["a"], "channels": ["nobody"]}, "door",
                                                  {"cameras": ["a"]}]}
    with caplog.at_level(logging.WARNING, logger="diane"):
        n = Notifier(cfg, tmp_path)
    assert n.first == [{"cameras": ["a"], "what": ["person", "vehicle"], "hours": None, "channels": None}]
    assert caplog.text.count("a first_word rule is left out") == 4
    assert Notifier({"channels": [tg(stub)]}, tmp_path).first == []
    # `operator` among a rule's channels is the operator's agent: no channel of that name is needed
    n = Notifier({"channels": [tg(stub)], "first_word": [{"cameras": ["a"], "channels": ["operator", "owner"]}]},
                 tmp_path)
    assert n.first_word("a", ["person"], at(12)) == ("person", ["operator", "owner"])
    assert n.send_only(["operator"], Item("first", "a", "x")) == {"operator": "error: no channel operator"}



def test_what_found_no_connection_goes_as_one_message_when_there_is_one(tmp_path, stub, token):
    """Each such message was an error in the log and never came (until 2026-12-21). Now it is kept, whatever the
    number, and goes as one that says when each thing was: by day and in the quiet hours, and not in the digest."""
    state, dead = tmp_path / "state", "http://127.0.0.1:9"
    cfg = {"quiet_hours": "23:00-07:00", "digest_at": "07:00", "channels": [tg(stub, api_base=dead)]}
    n = Notifier(cfg, state)
    a = Item("incident", "gate", "A van at the gate", "A white van waits.", severity=3, t_start=at(12), urgent=True,
             picture=pic(tmp_path, "van"), ref={"episode": 1})
    b = Item("episode", "etang", "Ducks", "I saw ducks on the bank.", severity=3, t_start=at(12, 30), said=True,
             ref={"episode": 2})
    assert n.send(a, now=at(12)) == {"owner": "held"}
    assert n.send(b, now=at(12, 30)) == {"owner": "held"}
    assert n.send(Item("episode", "etang", "Leaves", severity=1), now=at(12, 31)) == {"owner": "skipped"}
    assert n.late(at(12, 40)) == {} and n.held() == {}, "still none; the digest knows nothing of them"

    back = Notifier({**cfg, "channels": [tg(stub)]}, state)            # (also after a restart)
    assert back.late(at(13, 10)) == {"owner": "sent"}
    assert stub.methods() == ["getMe", "sendMessage", "sendPhoto"]
    text = stub.calls[1]["json"]["text"].splitlines()
    assert text == ["I had no connection to you from 12:00 to 13:10. What I wanted to say meanwhile (2):",
                    "12:00 A van at the gate", "12:30 I saw ducks on the bank."]
    assert back.late(at(13, 20)) == {} and (state / "notify-held.jsonl").read_text() == ""

    stub.calls.clear()
    assert n.send(a, now=at(23, 30)) == {"owner": "held"}
    assert back.tick(at(23, 40)) == {}, "no digest in the quiet hours"
    assert stub.methods() == ["getMe", "sendPhoto"], "one alone goes as itself, with its picture"
    assert stub.calls[1]["fields"]["caption"].startswith("Not sent at 23:30 (no connection), only now:\n[")
    assert "A white van waits." in stub.calls[1]["fields"]["caption"]


def test_a_message_that_may_have_arrived_is_not_kept(tmp_path, stub, token):
    """A refusal, a server's error and an answer that did not come in time: sent twice would be worse."""
    n = Notifier({"channels": [tg(stub)]}, tmp_path / "state", sleep=lambda s: None)
    stub.plan("sendMessage", (500, b"oops"), (500, b"oops"), (403, {"ok": False, "error_code": 403, "description": "x"}))
    for _ in range(2):
        assert n.send(Item("incident", "gate", "Someone", severity=3), now=at(12))["owner"].startswith("error: ")
    assert not (tmp_path / "state" / "notify-held.jsonl").exists()


OPERATOR_FIRST = {**NIGHT, "through_operator": True}


def test_the_summary_as_the_operator_wrote_it_goes_in_the_digests_place(tmp_path, stub, token):
    """Its owner had asked why no summary came at eight: what had come was one line on a parcel (12-23)."""
    n = Notifier({**OPERATOR_FIRST, "quiet_hours": "23:00-07:30", "channels": [
        tg(stub, min_severity=3, digest_min_severity=2)]}, tmp_path / "state", "en", writer=lambda *a: 1 / 0)
    fox = pic(tmp_path, "fox.jpg")
    n.send(Item("episode", "etang", "A fox", severity=2, t_start=at(2), ref={"episode": 7}), now=at(2))
    assert n.morning_due(at(7, 10)) == [] and n.morning_due(at(7, 20)) == ["owner"]
    assert n.summary_open("owner", at(7, 20)) and not n.summary_open("owner", at(7, 30))
    n.write_morning("owner", "first try", [], at(7, 20))
    n.write_morning("owner", "Good morning! A quiet night: only a fox at two.", [fox], at(7, 25))
    n.send(Item("episode", "gate", "A man at the gate", severity=3, t_start=at(7, 27), ref={"episode": 8}), now=at(7, 27))
    n.send(Item("episode", "gate", "A cat", severity=2, t_start=at(7, 28), ref={"episode": 9}), now=at(7, 28))
    assert n.tick(now=at(7, 29)) == {} and stub.calls == []
    assert n.tick(now=at(7, 31)) == {"owner": "sent"}
    assert stub.methods() == ["sendMessage", "sendPhoto", "sendMessage"]
    assert stub.calls[0]["json"]["text"] == "Good morning! A quiet night: only a fox at two."
    assert stub.calls[1]["files"]["photo"]["data"] == Path(fox).read_bytes()
    assert not stub.calls[1]["fields"].get("caption")
    assert "A man at the gate" in stub.calls[2]["json"]["text"]               # held after it wrote: a message of its own
    assert [i.title for i in n.held()["owner"]] == ["A cat"]                 # of interest only: the next morning
    assert n.tick(now=at(7, 40)) == {} and len(stub.calls) == 3
    assert not n.summary_open("owner", at(7, 40))
    assert n.tick(now=at(7, 31, day=18)) == {"owner": "sent"}                # yesterday's words are not said again
    assert "A cat" in stub.calls[-1]["json"]["text"]


def test_a_quiet_night_has_its_summary_too_and_only_in_the_morning(tmp_path, stub, token):
    asked = []
    n = Notifier({**OPERATOR_FIRST, "channels": [tg(stub)]}, tmp_path / "state", "en",
                 writer=lambda items, lang, now: asked.append(items) or ("The night's summary: only the cats.", []))
    assert n.tick(now=at(7, 31)) == {"owner": "sent"}
    assert asked == [[]] and stub.calls[0]["json"]["text"] == "The night's summary: only the cats."
    n2 = Notifier({**OPERATOR_FIRST, "channels": [tg(stub)]}, tmp_path / "state2", "ko", writer=lambda *a: None)
    assert n2.tick(now=at(12, 0)) == {}                                      # started at noon: no summary hours late
    assert n2.tick(now=at(7, 31, day=18)) == {"owner": "sent"}               # no model: said all the same
    assert stub.calls[-1]["json"]["text"] == "밤사이 요약: 따로 전할 일은 없어요."
    n3 = Notifier({**NIGHT, "channels": [tg(stub)]}, tmp_path / "state3", "en")
    assert n3.tick(now=at(7, 31)) == {} and n3.morning_due(at(7, 20)) == []  # without the setting: as before


def test_a_summary_that_did_not_go_out_is_tried_again_and_keeps_what_was_held(tmp_path, stub, token):
    n = Notifier({**OPERATOR_FIRST, "channels": [tg(stub)]}, tmp_path / "state", "en")
    n.send(Item("episode", "etang", "A fox", severity=2, t_start=at(2)), now=at(2))
    n.write_morning("owner", "A fox at two.", [], at(7, 20))
    stub.plans["sendMessage"] = [(400, {"ok": False, "description": "Bad Request"})]
    assert n.tick(now=at(7, 31))["owner"].startswith("error") and len(n.held()["owner"]) == 1
    assert n.tick(now=at(7, 31) + notify.DIGEST_RETRY_S + 1) == {"owner": "sent"} and n.held() == {}
    assert stub.calls[-1]["json"]["text"] == "A fox at two."


def test_what_goes_at_once_is_known_beforehand(tmp_path, stub, token):
    n = Notifier({**NIGHT, "channels": [tg(stub, min_severity=3, digest_min_severity=2,
                                           skip=[{"camera": "gate", "what": ["vehicle"], "urgent": True}])]}, tmp_path / "state")
    it = Item("episode", "desk", "A man", severity=3, t_start=at(14))
    assert n.at_once(it, at(14)) and not n.at_once(it, at(2))                # held at night
    assert not n.at_once(notify.replace(it, severity=2), at(14))             # for the digest
    assert n.at_once(notify.replace(it, urgent=True), at(2))
    assert not n.at_once(notify.replace(it, camera="gate", what=["vehicle"], urgent=True), at(14))
    assert n.hold(it, at(14)) == {"owner": "held"} and stub.calls == []
