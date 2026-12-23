"""Notifications: the owner hears of what Diane saw, with its picture and clip, on the channels they set up.

A channel is Telegram (a bot of the owner's, through the Bot API) or a command: any program, given each item as one
JSON object on its standard input, which is how ntfy, Slack, e-mail or a webhook with curl are plugged in. Another
kind is a subclass of Channel entered in CHANNELS. Urgent things go at once, at any hour; the rest go at once outside
quiet hours, wait inside them and come as one digest after digest_at. A channel may keep a band below its
min_severity for the digest alone (digest_min_severity): what is of interest but not worth a message now waits, at
any hour, for the next morning's digest. What waits, and the day each channel's digest last went, live in the state
folder, so a restart loses nothing.

A channel with auto = false hears nothing by itself: only what is sent to it by name (Notifier.send_to: the owner's or the supervisor's
message, a chat's answer). What a channel sent is kept in notify-sent.jsonl: the text as people read it (`diane sent`
shows it) and the item's ref, so that a reply to an alert in the chat knows which episode it answers.

This file uses the standard library only and nothing else of Diane's, so that it can be read, tested and replaced on
its own. A bot token is in every Telegram URL: it never reaches a log line, an error or a return value.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Callable

log = logging.getLogger("diane")

API_BASE = "https://api.telegram.org"
TOKEN_ENV = "DIANE_TELEGRAM_TOKEN"
CAPTION_MAX = 1024              # Telegram's limits, counted in UTF-16 units as Telegram counts them
TEXT_MAX = 4096
PHOTO_MAX = 10 * 1024 * 1024    # the largest photo a bot may upload
VIDEO_MAX = 50 * 1024 * 1024    # the largest file a bot may upload, also taken as the bound of one media group
GROUP_MAX = 10                  # pictures in one media group
DIGEST_PICTURES = 3             # pictures under a digest: one for each thing it tells, not one for each item
LINE_MAX = 300                  # one digest line or picture caption
HTTP_TIMEOUT_S = 60.0
RETRY_DEFAULT_S = 2.0           # wait before the one retry when Telegram does not say how long
RETRY_CAP_S = 30.0
LATE_TRY_S = 60             # what could not go out for want of a connection is tried again this often
DIGEST_RETRY_S = 600            # a digest that failed is tried again ten minutes later, not at every tick
SENT_KEEP = 3000                # lines of notify-sent.jsonl kept (the newest)
SENT_LINE = 1500                # bytes a line of it has at most, as a rule: over SENT_KEEP of these it is cut
COMMAND_TIMEOUT_S = 60.0

TEXTS = {
    "en": {"severity": "[severity {n}]", "urgent": "[URGENT]", "digest": "Overnight: {n} items",
           "digest_one": "Overnight: 1 item", "more": "... and {n} more", "test": "Diane test message",
           "test_text": "If you read this, the channel {name} works.",
           "late_one": "Not sent at {a} (no connection), only now:",
           "late": "I had no connection to you from {a} to {b}. What I wanted to say meanwhile ({n}):",
           "nothing": "The night's summary: nothing more to tell."},
    "ko": {"severity": "[경중 {n}]", "urgent": "[긴급]", "digest": "밤사이 {n}건", "digest_one": "밤사이 1건",
           "more": "... 외 {n}건", "test": "Diane 알림 시험", "test_text": "이 메시지가 보이면 {name} 채널이 작동합니다.",
           "late_one": "{a}에 연결이 끊겨 보내지 못한 소식이에요:",
           "late": "{a}부터 {b}까지 연결이 끊겨 보내지 못한 소식 {n}건이에요:",
           "nothing": "밤사이 요약: 따로 전할 일은 없어요."},
    "fr": {"severity": "[gravité {n}]", "urgent": "[URGENT]", "digest": "Cette nuit : {n} événements",
           "digest_one": "Cette nuit : 1 événement", "more": "... et {n} de plus", "test": "Message de test de Diane",
           "test_text": "Si vous lisez ceci, le canal {name} fonctionne.",
           "late_one": "Pas envoyé à {a} (pas de connexion), seulement maintenant :",
           "late": "Je n'avais pas de connexion de {a} à {b}. Ce que je voulais dire entre-temps ({n}) :",
           "nothing": "Résumé de la nuit : rien de plus à signaler."},
}


@dataclass
class Item:
    kind: str                       # "episode" | "incident" | "test" | "first" (a first word and what follows it)
    camera: str
    title: str                      # one line (the label), in the owner's language
    text: str = ""                  # two or three sentences (the report)
    severity: int = 0               # 0..3
    t_start: float = 0.0            # epoch seconds
    t_end: float = 0.0
    picture: str | None = None      # JPEG path
    video: str | None = None        # MP4 path
    urgent: bool = False            # the owner must hear of it now
    link: str | None = None         # a local report path or a URL
    ref: dict | None = None         # what it is about ({"episode": id, "look": verdict id}): a reply to it in a
                                    # chat finds it again (notify-sent.jsonl)
    what: list[str] = field(default_factory=list)   # what it saw ("vehicle", "person", "animal"...): skip rules
    texts: dict | None = None       # the title and text in other languages: {"fr": {"title": ..., "text": ...}}
    thread: bool = False            # a follow-up of the first message about the same episode
    reply_to: int | None = None     # (set per channel, with replies = true) the message it answers
    said: bool = False              # text is Diane's own whole message: nothing is put before it (no head line,
                                    # no title); the title stays for digests and records


QUIET_NIGHT_S = 3600.0     # a summary with nothing held goes at its time, not hours later (Diane started at noon)
FIRST_KINDS = ("person", "vehicle")    # what a first word can be about (detector.sure_of)
OPERATOR = "operator"                  # in a first_word rule's channels: the operator's agent itself (no channel here)
PART_OUT = "after a part went out"     # a NotifyError's head when a message in several calls failed after the first


class NotifyError(Exception):
    """A channel could not deliver; the message is the short reason shown after "error: "."""
    unreached = False           # there was no connection: it surely did not go out
    cut = False                 # ... because the other side closed it while the request went out (_api: once more)


class Disabled(Exception):
    """A channel the owner's settings leave unusable (no token, no chat, no command)."""


# --- words and shapes ------------------------------------------------------------------------------------------


def _texts(lang: str) -> dict[str, str]:
    return TEXTS.get(_lang(lang), TEXTS["en"])


def _lang(lang: str | None) -> str:
    code = re.split(r"[-_.]", str(lang or "en"))[0].lower()
    return code if code in TEXTS else "en"


def _units(s: str) -> int:
    """Length as Telegram counts it (UTF-16 units: a character outside the BMP counts twice)."""
    return len(s) + sum(1 for c in s if ord(c) > 0xFFFF)


def cut(text: str, limit: int) -> str:
    """text, or as much of it as fits in limit, ended at a line or word break and marked with an ellipsis."""
    if _units(text) <= limit:
        return text
    room, n, end = limit - 1, 0, 0
    for i, c in enumerate(text):
        n += 2 if ord(c) > 0xFFFF else 1
        if n > room:
            end = i
            break
    part = text[:end]
    brk = max(part.rfind("\n"), part.rfind(" "))
    if brk >= len(part) * 0.6:                   # at a break, unless that throws away much of what fits
        part = part[:brk]
    return part.rstrip() + "…"


def _hm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _minute(t: float) -> int:
    lt = time.localtime(t)
    return lt.tm_hour * 60 + lt.tm_min


def _minutes(hm) -> int | None:
    """Minutes after midnight of "HH:MM" (or "HH"); None when it is not a time of day."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*", str(hm))
    if not m:
        return None
    h, mi = int(m[1]), int(m[2] or 0)
    if mi > 59 or h > 24 or (h == 24 and mi):
        return None
    return (h * 60 + mi) % 1440


def parse_span(text) -> tuple[int, int] | None:
    """Quiet hours "23:00-07:00" as (start, end) minutes; None when unset, unreadable or empty."""
    if not text:
        return None
    parts = re.split(r"[-–~]", str(text))
    span = (_minutes(parts[0]), _minutes(parts[1])) if len(parts) == 2 else (None, None)
    if None in span:
        log.warning("notify: quiet_hours %r is not like 23:00-07:00: no quiet hours", text)
        return None
    return None if span[0] == span[1] else span


def in_span(span: tuple[int, int] | None, minute: int) -> bool:
    if not span:
        return False
    a, b = span
    return a <= minute < b if a < b else minute >= a or minute < b      # a span over midnight


def _span(item: Item) -> str:
    if not item.t_start:
        return ""
    a = _hm(item.t_start)
    b = _hm(item.t_end) if item.t_end and item.t_end > item.t_start else a
    return a if a == b else f"{a}~{b}"


def head(item: Item, lang: str) -> str:
    """The first line: "[URGENT] front_door 07:57~08:31", or "[severity 2] front_door 07:57~08:31"."""
    t = _texts(lang)
    parts = [t["urgent"] if item.urgent else t["severity"].format(n=item.severity)]
    parts += [p for p in (item.camera, _span(item)) if p]
    return " ".join(parts)


def message(item: Item, lang: str) -> str:
    """The whole message: the head line, the title, the text, and the link when it is a URL."""
    if item.kind in ("test", "message"):          # a test, or a message of the owner's or the supervisor's: its words alone
        lines = [item.title, item.text]
    elif item.said and item.text:                 # Diane's own words, as she says them
        lines = [item.text, item.link if item.link and re.match(r"https?://", item.link) else ""]
    else:
        link = item.link if item.link and re.match(r"https?://", item.link) else ""
        lines = [head(item, lang), item.title, item.text, link]
    return "\n".join(x for x in lines if x)


def _when(t: float, now: float) -> str:
    if not t:
        return ""
    return _hm(t) if abs(now - t) < 86400 else time.strftime("%m-%d %H:%M", time.localtime(t))


def _held_at(raw: str) -> float:
    try:
        return float(json.loads(raw).get("held_at") or 0)
    except (ValueError, TypeError, AttributeError):
        return 0.0


def caption_of(item: Item, lang: str, now: float, said: bool) -> str:
    """A digest picture's caption: its list line, or, beside Diane's own words (which tell it already), the time and
    what it shows in a few words; nothing under a picture the operator put to its own summary."""
    if item.kind == "summary":
        return ""
    if not said:
        return line(item, lang, now)
    return cut(f"{_when(item.t_start, now)} · {item.title or item.text}", LINE_MAX)


def line(item: Item, lang: str, now: float) -> str:
    """One held item in a digest: "07:57 front_door [severity 2] title"."""
    t = _texts(lang)
    parts = [_when(item.t_start, now), item.camera, t["urgent"] if item.urgent else t["severity"].format(n=item.severity),
             item.title]
    return cut(" ".join(p for p in parts if p), LINE_MAX)


def digest_text(items: list[Item], lang: str, now: float) -> tuple[str, str]:
    """(header, whole text) of a digest: the header, then one line per item by time, within TEXT_MAX."""
    t = _texts(lang)
    title = t["digest_one"] if len(items) == 1 else t["digest"].format(n=len(items))
    return title, _within(title, [line(it, lang, now) for it in sorted(items, key=lambda i: i.t_start)], t["more"])


def _within(text: str, lines: list[str], more_: str) -> str:
    """The text and the lines under it, as many as fit in one message; the rest as a number."""
    for k, ln in enumerate(lines):
        rest = len(lines) - k
        more = "\n" + more_.format(n=rest - 1) if rest > 1 else ""
        if _units(text + "\n" + ln + more) > TEXT_MAX:
            return text + "\n" + more_.format(n=rest)
        text += "\n" + ln
    return text


def _payload(item: Item, now: float | None = None) -> dict:
    """The item as the command channel gets it."""
    t = item.t_start or (time.time() if now is None else now)
    return {"kind": item.kind, "camera": item.camera, "title": item.title, "text": item.text,
            "severity": item.severity, "t_start": item.t_start, "t_end": item.t_end,
            "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), "picture": item.picture,
            "video": item.video, "urgent": item.urgent, "link": item.link, "said": item.said}


def _item(d: dict) -> Item:
    names = {f.name for f in fields(Item)}
    return Item(**{k: v for k, v in d.items() if k in names})


def _usable(path: str | None, limit: int, what: str) -> Path | None:
    """The file to upload, or None when there is none, it is gone, or it is over Telegram's limit."""
    if not path:
        return None
    p = Path(path).expanduser()
    try:
        size = p.stat().st_size
    except OSError:
        log.warning("notify: the %s %s is not there: sent without it", what, p)
        return None
    if size > limit:
        log.info("notify: the %s %s is %.1f MB, over Telegram's %.0f MB: sent without it", what, p, size / 2**20,
                 limit / 2**20)
        return None
    return p


# --- Telegram's Bot API --------------------------------------------------------------------------------------------


def _masker(token: str) -> Callable[[str], str]:
    quoted = urllib.request.quote(token, safe="") if token else ""

    def mask(s: str) -> str:
        if token:
            s = s.replace(token, "<token>")
            if quoted != token:
                s = s.replace(quoted, "<token>")
        return s
    return mask


def _multipart(fields_: dict[str, str], files: dict[str, tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "diane-" + uuid.uuid4().hex
    out: list[bytes] = []
    for name, value in fields_.items():
        out += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                str(value).encode("utf-8"), b"\r\n"]
    for name, (filename, ctype, data) in files.items():
        out += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n".encode(), data, b"\r\n"]
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


THUMB_MAX = 200 * 1024         # Telegram's bound for a video's thumbnail (JPEG, at most 320 px a side)


def video_facts(path: Path) -> tuple[dict, dict]:
    """What Telegram is told with a video, by ffprobe and ffmpeg: its width and height as shown (the sample aspect
    ratio applied, a rotation turned), its duration, and a thumbnail; ({}, {}) when they cannot say. Without them
    Telegram's apps showed a 34 MB clip in other proportions (12-19). Returns (fields, files): the thumbnail is the
    file part "thumb", named in fields as attach://thumb."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,sample_aspect_ratio:stream_side_data=rotation:format=duration",
                            "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
        d = json.loads(r.stdout or "{}")
        s = (d.get("streams") or [{}])[0]
        w, h = int(s["width"]), int(s["height"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
        return {}, {}
    m = re.fullmatch(r"(\d+):(\d+)", str(s.get("sample_aspect_ratio") or ""))
    if m and int(m.group(1)) and int(m.group(2)) and m.group(1) != m.group(2):
        w = max(2, round(w * int(m.group(1)) / int(m.group(2))))
    rot = next((sd.get("rotation") for sd in s.get("side_data_list") or [] if "rotation" in sd), 0)
    if abs(int(rot or 0)) % 180 == 90:
        w, h = h, w
    fields_ = {"width": w, "height": h}
    try:
        fields_["duration"] = max(1, round(float((d.get("format") or {}).get("duration"))))
    except (TypeError, ValueError):
        pass
    files = {}
    try:
        t = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", "1" if fields_.get("duration", 0) > 1
                            else "0", "-i", str(path), "-frames:v", "1", "-vf",
                            "scale=320:320:force_original_aspect_ratio=decrease,setsar=1", "-q:v", "5", "-f", "mjpeg",
                            "pipe:1"], capture_output=True, timeout=30).stdout
        if t and len(t) <= THUMB_MAX:
            files["thumb"] = ("thumb.jpg", "image/jpeg", t)
            fields_["thumbnail"] = "attach://thumb"
    except (OSError, subprocess.SubprocessError):
        pass
    return fields_, files


def _filename(p: Path, default: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", p.name)
    return name if name.strip("._") else default


def _post(url: str, body: bytes, ctype: str, timeout: float, method: str,
          mask: Callable[[str], str]) -> tuple[int, str | None, bytes]:
    req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype, "User-Agent": "diane-notify"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, None, r.read()
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except OSError:
            raw = b""
        finally:
            e.close()
        return e.code, (e.headers.get("Retry-After") if e.headers else None), raw
    except Exception as e:                      # the URL holds the token: the reason is masked, the chain dropped
        reason = getattr(e, "reason", None) or e
        if isinstance(e, urllib.error.URLError):     # it never got there whole; a read that fails is no URLError
            err = NotifyError(mask(f"{method}: no connection: {reason}")[:200])
            err.unreached = True
            err.cut = isinstance(reason, ConnectionError) and not isinstance(reason, ConnectionRefusedError)
            raise err from None
        raise NotifyError(mask(f"{method}: {reason}")[:200]) from None


def _api(api_base: str, token: str, method: str, *, payload: dict | None = None, fields_: dict | None = None,
         files: dict | None = None, timeout: float = HTTP_TIMEOUT_S,
         sleep: Callable[[float], None] = time.sleep):
    """One Bot API call; its result, or NotifyError. A 429 or 5xx is tried once more, after Telegram's
    retry_after (at most RETRY_CAP_S). So is, at once, a call whose connection was cut before the request was out
    (NotifyError.cut): it cannot have arrived, so nothing goes twice. At the first site Telegram's side reset
    about twenty connections a day while the line itself was fine, and in three days two of them met a first
    word to the owner, which is sent once and not kept."""
    mask = _masker(token)
    url = f"{api_base.rstrip('/')}/bot{token}/{method}"
    if files is not None:
        body, ctype = _multipart(fields_ or {}, files)
    else:
        body, ctype = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8"), "application/json"
    for attempt in (0, 1):
        try:
            status, after, raw = _post(url, body, ctype, timeout, method, mask)
        except NotifyError as e:
            if attempt == 0 and e.cut:
                log.info("notify: %s; once more", e)
                continue
            raise
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            answer = None
        if 200 <= status < 300 and answer and answer.get("ok"):
            return answer.get("result")
        if attempt == 0 and (status == 429 or status >= 500):
            wait = ((answer or {}).get("parameters") or {}).get("retry_after") or after or RETRY_DEFAULT_S
            try:
                wait = min(max(float(wait), 0.0), RETRY_CAP_S)
            except (TypeError, ValueError):
                wait = RETRY_DEFAULT_S
            log.info("notify: Telegram answered %s to %s: once more in %.0f s", status, method, wait)
            sleep(wait)
            continue
        if answer:
            reason = f"{method}: {answer.get('error_code', status)} {answer.get('description') or ''}".rstrip()
        else:
            reason = f"{method}: HTTP {status}"
        raise NotifyError(mask(reason)[:200])


def telegram_chats(token: str, api_base: str = API_BASE) -> list[dict]:
    """The chats that wrote to the bot lately (getUpdates), for a setup command to save the chat id without
    showing it: [{"id", "type" ("private", "group", ...), "title" (a group's title, None for a person)}].
    Raises RuntimeError with a reason that never holds the token."""
    try:
        updates = _api(api_base, token, "getUpdates", payload={}, timeout=30.0) or []
    except NotifyError as e:
        raise RuntimeError(str(e)) from None
    chats: dict = {}
    for u in updates:
        msgs = [u.get(k) for k in ("message", "edited_message", "channel_post", "edited_channel_post",
                                   "my_chat_member", "chat_member", "chat_join_request")]
        msgs.append((u.get("callback_query") or {}).get("message"))
        for m in msgs:
            chat = (m or {}).get("chat") if isinstance(m, dict) else None
            if chat and "id" in chat and chat["id"] not in chats:
                kind = chat.get("type")
                chats[chat["id"]] = {"id": chat["id"], "type": kind,
                                     "title": chat.get("title") if kind != "private" else None}
    return list(chats.values())


# --- channels ------------------------------------------------------------------------------------------------------


class Channel:
    """One way to reach the owner. A new kind subclasses this (deliver and deliver_digest raise on failure) and is
    entered in CHANNELS under the type its settings give."""
    kind = ""
    sleep: Callable[[float], None] = staticmethod(time.sleep)

    def __init__(self, name: str, cfg: dict, lang: str):
        self.name, self.cfg = name, cfg
        self.min_severity = int(cfg.get("min_severity", 2))
        dm = cfg.get("digest_min_severity")         # from it up to min_severity: held for the next digest, any hour
        self.digest_min_severity = int(dm) if dm is not None else None
        self.urgent = bool(cfg.get("urgent", True))
        self.auto = bool(cfg.get("auto", True))     # false: only what is sent to it by name
        self.language = re.split(r"[-_.]", str(cfg.get("language") or lang or "en"))[0].lower()
        self.skip = [r for r in cfg.get("skip") or [] if isinstance(r, dict)]
        self.replies = bool(cfg.get("replies", False))   # a follow-up as a reply quoting the first message; false: a
                                                         # new message (a small group reads it better)

    @property
    def lang(self) -> str:
        """The language of this channel's marks: its own when Diane has words in it, else English."""
        return _lang(self.language)

    def for_digest(self, item: Item) -> bool:
        """Below min_severity, but of interest for the next morning's digest (digest_min_severity)."""
        return self.digest_min_severity is not None and int(item.severity) >= self.digest_min_severity

    def skips(self, item: Item) -> bool:
        """A skip rule takes the item: its camera, and everything it saw among the rule's `what` (an urgent item
        only when the rule says urgent = true). An item that saw nothing named is never skipped by `what`."""
        for r in self.skip:
            cams = r.get("camera")
            cams = [cams] if isinstance(cams, str) else list(cams or [])
            if cams and item.camera not in cams:
                continue
            what = set(r.get("what") or [])
            if what and not (item.what and set(item.what) <= what):
                continue
            if item.urgent and not r.get("urgent", False):
                continue
            return True
        return False

    def localized(self, item: Item) -> Item:
        """The item in this channel's language, when it carries that translation."""
        t = (item.texts or {}).get(self.language)
        return replace(item, title=t.get("title") or item.title, text=t.get("text") or item.text) if t else item

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name}>"

    def mask(self, text: str) -> str:
        """text with the channel's secrets taken out."""
        return text

    def deliver(self, item: Item):
        """Send it; raise on failure. May return the ids of the messages it made (Telegram), kept with item.ref."""
        raise NotImplementedError

    def deliver_digest(self, items: list[Item], now: float, words: str | None = None,
                       picks: list[Item] | None = None):
        """The held items as one digest; words: the digest's text as Diane wrote it (else the list); picks: the items
        whose pictures go under it, as she chose them (else the weightiest). May return the ids of its messages."""
        raise NotImplementedError

    def reachable(self) -> bool:
        """Whether what this channel sends through answers now."""
        return True

    def deliver_test(self) -> None:
        t = _texts(self.lang)
        self.deliver(Item(kind="test", camera="", title=t["test"], text=t["test_text"].format(name=self.name),
                          t_start=time.time()))


_warned: set[str] = set()


def _secret_file(path: str, what: str, private: bool = True) -> str:
    p = Path(path).expanduser()
    try:
        mode = p.stat().st_mode
        value = p.read_text(encoding="utf-8-sig").strip()
    except OSError as e:
        log.warning("notify: cannot read the %s file %s: %s", what, p, e.strerror or e)
        return ""
    # Windows keeps who may read a file in its ACL, not in these bits (always "readable by others" there)
    if private and os.name != "nt" and mode & (stat.S_IRGRP | stat.S_IROTH) and str(p) not in _warned:
        _warned.add(str(p))
        log.warning("notify: the %s file %s is readable by others than its owner (chmod 600 it)", what, p)
    return value


class TelegramChannel(Channel):
    """A Telegram bot writing to one chat: one message for one item, the picture and the clip as one album under
    one caption."""
    kind = "telegram"

    def __init__(self, name: str, cfg: dict, lang: str):
        super().__init__(name, cfg, lang)
        self.api_base = str(cfg.get("api_base") or API_BASE).rstrip("/")
        self.video = bool(cfg.get("video", True))
        self.timeout = float(cfg.get("timeout", HTTP_TIMEOUT_S))
        env = cfg.get("token_env", TOKEN_ENV)
        token = os.environ.get(env, "").strip() if env else ""
        if not token and cfg.get("token_file"):
            token = _secret_file(cfg["token_file"], "token")
        if not token:
            raise Disabled(f"no bot token (set {env or TOKEN_ENV} or token_file)")
        chat = str(cfg.get("chat_id") or "").strip()
        if not chat and cfg.get("chat_id_file"):
            chat = _secret_file(cfg["chat_id_file"], "chat id", private=False)
        if not chat:
            raise Disabled("no chat id (set chat_id or chat_id_file)")
        self._token, self._chat = token, chat
        self.mask = _masker(token)

    @property
    def token(self) -> str:             # for the chat listener in this process (src/diane/chat.py); never printed
        return self._token

    @property
    def chat(self) -> str:
        return self._chat

    def _call(self, method: str, **kw):
        return _api(self.api_base, self._token, method, timeout=self.timeout, sleep=self.sleep, **kw)

    def reachable(self) -> bool:
        try:
            _api(self.api_base, self._token, "getMe", timeout=10, sleep=self.sleep)
        except NotifyError as e:
            return not e.unreached
        return True

    @staticmethod
    def _id(result) -> list[int]:
        return [result["message_id"]] if isinstance(result, dict) and "message_id" in result else []

    @staticmethod
    def _ids(result) -> list[int]:
        return [m["message_id"] for m in result or [] if isinstance(m, dict) and "message_id" in m]

    def _text(self, text: str) -> list[int]:
        return self._id(self._call("sendMessage", payload={"chat_id": self._chat, "text": cut(text, TEXT_MAX)}))

    def _file(self, method: str, field: str, path: Path, ctype: str, default: str, more: dict | None = None,
              **extra: str) -> list[int]:
        return self._id(self._call(method, fields_={"chat_id": self._chat, **extra},
                                   files={field: (_filename(path, default), ctype, path.read_bytes()), **(more or {})}))

    def deliver(self, item: Item) -> list[int]:
        """The picture and the clip as one album with the text as its caption; the picture alone, the clip alone or
        the text alone when that is all there is. A text longer than a caption follows as a message of its own."""
        text = message(item, self.lang)
        photo = _usable(item.picture, PHOTO_MAX, "picture")
        clip = _usable(item.video, VIDEO_MAX, "clip") if self.video else None
        reply = {"message_id": item.reply_to, "allow_sending_without_reply": True} if item.reply_to else None
        answer = {"reply_parameters": json.dumps(reply)} if reply else {}
        caption = cut(text, CAPTION_MAX)
        facts, thumb = video_facts(clip) if clip else ({}, {})
        if photo and clip:
            media = [{"type": "photo", "media": "attach://picture", "caption": caption},
                     {"type": "video", "media": "attach://clip", "supports_streaming": True, **facts}]
            files = {"picture": (_filename(photo, "picture.jpg"), "image/jpeg", photo.read_bytes()),
                     "clip": (_filename(clip, "clip.mp4"), "video/mp4", clip.read_bytes()), **thumb}
            result = self._call("sendMediaGroup", fields_={"chat_id": self._chat, "media": json.dumps(
                media, ensure_ascii=False), **answer}, files=files)
            ids = self._ids(result)
        elif photo:
            ids = self._file("sendPhoto", "photo", photo, "image/jpeg", "picture.jpg", caption=caption, **answer)
        elif clip:
            ids = self._file("sendVideo", "video", clip, "video/mp4", "clip.mp4", thumb, caption=caption,
                             supports_streaming="true", **{k: str(v) for k, v in facts.items()}, **answer)
        else:
            return self._id(self._call("sendMessage", payload={"chat_id": self._chat, "text": cut(text, TEXT_MAX),
                                                              **({"reply_parameters": reply} if reply else {})}))
        if caption != text:
            try:
                ids += self._text(item.text or text)
            except NotifyError as e:                # the picture went out: the rest failing is no "not sent"
                raise NotifyError(f"{PART_OUT}: {e}") from None
        return ids

    def deliver_digest(self, items: list[Item], now: float, words: str | None = None,
                       picks: list[Item] | None = None) -> list[int]:
        ids = self._text(words.strip() if words and words.strip() else digest_text(items, self.lang, now)[1])
        pics, total = [], 0
        chosen = [it for it in picks if it in items] if picks is not None else \
            sorted(items, key=lambda i: (-i.severity, i.t_start))
        for it in chosen[:DIGEST_PICTURES]:
            p = _usable(it.picture, PHOTO_MAX, "picture")
            if p and total + p.stat().st_size <= VIDEO_MAX:
                pics.append((it, p))
                total += p.stat().st_size
        if len(pics) == 1:                       # a media group needs two at least
            it, p = pics[0]
            ids += self._file("sendPhoto", "photo", p, "image/jpeg", "picture.jpg",
                              caption=caption_of(it, self.lang, now, bool(words)))
        elif pics:
            media = [{"type": "photo", "media": f"attach://p{k}", "caption": caption_of(it, self.lang, now, bool(words))}
                     for k, (it, _) in enumerate(pics)]
            files = {f"p{k}": (_filename(p, f"p{k}.jpg"), "image/jpeg", p.read_bytes()) for k, (_, p) in
                     enumerate(pics)}
            ids += self._ids(self._call("sendMediaGroup", fields_={"chat_id": self._chat, "media": json.dumps(
                media, ensure_ascii=False)}, files=files))
        return ids


class CommandChannel(Channel):
    """Any program: it gets one JSON object on standard input; a non-zero exit or a timeout is an error."""
    kind = "command"

    def __init__(self, name: str, cfg: dict, lang: str):
        super().__init__(name, cfg, lang)
        cmd = cfg.get("command")
        cmd = shlex.split(cmd) if isinstance(cmd, str) else [str(c) for c in cmd or []]
        if not cmd:
            raise Disabled("no command")
        self.command = [os.path.expanduser(cmd[0])] + cmd[1:]
        self.timeout = float(cfg.get("timeout", COMMAND_TIMEOUT_S))

    def _run(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            p = subprocess.run(self.command, input=data, capture_output=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise NotifyError(f"timed out after {self.timeout:g} s") from None
        except OSError as e:
            raise NotifyError(f"cannot run {Path(self.command[0]).name}: {e.strerror or e}") from None
        if p.returncode:
            tail = p.stderr.decode("utf-8", "replace").strip().splitlines()
            raise NotifyError(f"exit {p.returncode}" + (f": {tail[-1][:120]}" if tail else ""))

    def deliver(self, item: Item) -> None:
        self._run(_payload(item))

    def deliver_digest(self, items: list[Item], now: float, words: str | None = None,
                       picks: list[Item] | None = None) -> None:
        title, text = digest_text(items, self.lang, now)
        text = words.strip() if words and words.strip() else text
        self._run({"kind": "digest", "title": title, "text": text,
                   "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
                   "items": [_payload(it, now) for it in sorted(items, key=lambda i: i.t_start)]})


CHANNELS: dict[str, type[Channel]] = {"telegram": TelegramChannel, "command": CommandChannel}


# --- the notifier --------------------------------------------------------------------------------------------------


class Notifier:
    """The owner's [notify] table at work: which channel hears of an item now, which holds it for the digest."""

    def __init__(self, cfg: dict | None, state_dir: Path, lang: str = "en", *,
                 sleep: Callable[[float], None] = time.sleep,
                 writer: Callable[[list[Item], str, float], str | None] | None = None):
        cfg = cfg or {}
        self.writer = writer        # the digest's words as Diane says them (items, language, now); None: the list
        self.fallen: Callable[[Item], bool] | None = None   # whether a held item stands no longer: not in the digest
        self.language = re.split(r"[-_.]", str(lang or "en"))[0].lower()    # the site's
        self.quiet = parse_span(cfg.get("quiet_hours"))
        at = cfg.get("digest_at")
        self.digest_at = _minutes(at) if at else None
        if at and self.digest_at is None:
            log.warning("notify: digest_at %r is not like 07:30: the end of quiet hours instead", at)
        if self.digest_at is None:                  # unset: when quiet hours end (no quiet hours: at any tick)
            self.digest_at = self.quiet[1] if self.quiet else 0
        # what people hear goes through the operator's agent: the morning summary and an episode's end are its word
        # first (watch.morning_to_agent, watch.ask_end); what it leaves goes as it would without this setting
        self.through_operator = bool(cfg.get("through_operator", False))
        self.morning_lead_s = 60 * float(cfg.get("morning_minutes", 15))
        self.state_dir = Path(state_dir).expanduser()
        self.held_path = self.state_dir / "notify-held.jsonl"
        self.digest_path = self.state_dir / "notify-digest.json"
        self.sent_path = self.state_dir / "notify-sent.jsonl"
        self.morning_path = self.state_dir / "notify-morning.json"      # the summary as the operator wrote it
        self._lock = threading.Lock()
        self._tick_lock = threading.Lock()
        self._late_at = 0.0         # when what waits for a connection was last tried
        self.channels: list[Channel] = []
        names: set[str] = set()
        for k, c in enumerate(cfg.get("channels") or []):
            if not isinstance(c, dict) or c.get("enabled", True) is False:
                continue
            kind = str(c.get("type") or "").lower()
            name = str(c.get("name") or kind or f"channel{k + 1}")
            if name in names:
                name = f"{name}-{k + 1}"
            cls = CHANNELS.get(kind)
            if not cls:
                log.warning("notify: channel %s has an unknown type %r: left out", name, kind)
                continue
            try:
                ch = cls(name, c, self.language)
            except Disabled as e:
                log.warning("notify: channel %s is disabled: %s", name, e)
                continue
            except (TypeError, ValueError) as e:
                log.warning("notify: channel %s has a setting that cannot be read (%s): left out", name, e)
                continue
            ch.sleep = sleep
            names.add(name)
            self.channels.append(ch)
        # [[notify.first_word]]: where a short line goes out at once on the local models' word (Notifier.first_word)
        self.first: list[dict] = []
        for r in cfg.get("first_word") or []:
            if not isinstance(r, dict):
                continue
            cams, what, chans = (([v] if isinstance(v, str) else list(v or [])) for v in
                                 (r.get("cameras"), r.get("what"), r.get("channels")))
            hours = parse_span(r.get("hours"))
            unknown = [n for n in chans if n not in names and n != OPERATOR]
            if not cams or (r.get("hours") and hours is None) or unknown or set(what) - set(FIRST_KINDS):
                log.warning("notify: a first_word rule is left out (it needs cameras; what is of %s; hours are like "
                            "23:00-07:00; channels are names of channels here, or operator): %s",
                            ", ".join(FIRST_KINDS),
                            {k: r.get(k) for k in ("cameras", "what", "hours", "channels")})
                continue
            self.first.append({"cameras": cams, "what": what or list(FIRST_KINDS), "hours": hours,
                               "channels": chans or None})


    @property
    def lang(self) -> str:
        return _lang(self.language)
    def quiet_at(self, now: float) -> bool:
        return in_span(self.quiet, _minute(now))

    def send(self, item: Item, now: float | None = None) -> dict[str, str]:
        """Each channel's answer for this item: "sent", "held", "skipped" or "error: <reason>". Never raises. An
        item for which there is no connection is held too, and goes when there is one again (Notifier.late)."""
        now = time.time() if now is None else now
        out: dict[str, str] = {}
        for ch in self.channels:
            if not ch.auto:
                continue
            try:
                it = ch.localized(item)
                first = self.thread_of(ch, item) if item.thread else None
                if first and ch.replies:
                    it = replace(it, reply_to=first)
                way = self._way(ch, item, now, first)
                out[ch.name] = ("skipped" if way == "skip" else self._hold(ch, item, now) if way == "hold" else
                                self._deliver_or_keep(ch, it, now))
                if out[ch.name] == "sent":          # it says what an earlier word held for the digest would
                    self._drop_held(ch.name, (item.ref or {}).get("episode"))
            except Exception as e:
                out[ch.name] = "error: " + ch.mask(f"{type(e).__name__}: {e}")[:200]
        return out

    def first_word(self, camera: str, kinds: list[str], now: float | None = None) -> tuple[str, list[str]] | None:
        """Whether a first word goes out for what the local models are sure of at this camera (kinds, the first
        that a rule asks for): (the kind, the names of the channels), by the [[notify.first_word]] rules: `cameras`
        (needed: a first word is asked for by camera), `what` (person, vehicle; left out: both), `hours` (left out:
        any hour), `channels` (left out: every automatic channel; OPERATOR among them: the operator's agent hears
        it too, or alone). None when no rule asks. Such a line comes before anything is judged: a channel's
        severity, quiet hours and skip rules do not apply to it; its rule is the owner's word for that camera."""
        now = time.time() if now is None else now
        for kind in kinds:
            names: list[str] = []
            for r in self.first:
                if camera in r["cameras"] and kind in r["what"] and \
                        (r["hours"] is None or in_span(r["hours"], _minute(now))):
                    names += r["channels"] if r["channels"] is not None else [c.name for c in self.channels if c.auto]
            names = list(dict.fromkeys(names))
            if names:
                return kind, names
        return None

    def send_only(self, names: list[str], item: Item) -> dict[str, str]:
        """The item now on the channels of these names, each in its language, whatever its severity, the hour or
        the channel's own rules: "sent" or "error: <reason>" for each. Never raises."""
        out: dict[str, str] = {}
        for name in names:
            ch = self.channel(name)
            if ch is None:
                out[name] = f"error: no channel {name}"
                continue
            try:
                out[name] = self._deliver(ch, ch.deliver, ch.localized(item))
            except Exception as e:
                out[name] = "error: " + ch.mask(f"{type(e).__name__}: {e}")[:200]
        return out

    def follow(self, names: list[str], item: Item) -> dict[str, str]:
        """What follows a first word, on the channels that got it: at once, as an answer to the first message
        about the item's episode where the channel answers so (replies = true). Never raises."""
        out: dict[str, str] = {}
        for name in names:
            ch = self.channel(name)
            if ch is None:
                continue
            try:
                it, first = ch.localized(item), self.thread_of(ch, item)
                out[name] = self._deliver(ch, ch.deliver, replace(it, reply_to=first) if first and ch.replies else it)
            except Exception as e:
                out[name] = "error: " + ch.mask(f"{type(e).__name__}: {e}")[:200]
        return out

    def adopt(self, old: dict, ref: dict) -> None:
        """The messages kept as about `old` are about `ref` from now on (a first word names its event; once the
        event has an episode, a follow-up finds the first message by it, and a person's answer to it in a chat
        finds the episode)."""
        try:
            with self._lock:
                lines = self.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if rec.get("ref") == old and rec.get("chat") and rec.get("ids"):
                self.remember(rec["chat"], rec["ids"], ref, rec.get("channel") or "")

    def wants(self, item: Item) -> bool:
        """Whether some automatic channel would take the item now or hold it (before paying for a translation)."""
        return any(ch.auto and not ch.skips(item) and ((item.urgent and ch.urgent) or
                   int(item.severity) >= ch.min_severity or ch.for_digest(item) or
                   (item.thread and self.thread_of(ch, item)))
                   for ch in self.channels)

    def languages(self) -> set[str]:
        """The languages of the automatic channels."""
        return {ch.language for ch in self.channels if ch.auto}

    def thread_of(self, ch: Channel, item: Item) -> int | None:
        """The first message this channel's chat got about the item's episode."""
        eid = (item.ref or {}).get("episode")
        chat = getattr(ch, "chat", None)
        if not eid or not chat:
            return None
        try:
            with self._lock:
                lines = self.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if rec.get("chat") == str(chat) and (rec.get("ref") or {}).get("episode") == eid and rec.get("ids"):
                return rec["ids"][0]
        return None

    def told_in(self, eid) -> list[tuple[str, float]]:
        """The chats of the automatic channels that got a message about this episode, each with the time of its
        first one."""
        names = {ch.name for ch in self.channels if ch.auto}
        try:
            with self._lock:
                lines = self.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        first: dict[str, float] = {}
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if (rec.get("ref") or {}).get("episode") == eid and rec.get("chat") and rec.get("ids") \
                    and rec.get("channel") in names:
                first.setdefault(str(rec["chat"]), float(rec.get("t") or 0))
        return list(first.items())

    def own_words(self, since: float) -> list[tuple[float, str]]:
        """What the operator said itself (`diane say`, `diane send`) on the automatic channels from then on, oldest
        first: (time, words). It names no camera or episode: who reads this judges what it is about."""
        names = {ch.name for ch in self.channels if ch.auto}
        try:
            with self._lock:
                lines = self.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                rec = json.loads(ln)
                if (rec.get("text") and rec.get("channel") in names and float(rec["t"]) >= since
                        and (rec.get("ref") or {}).get("kind") == "message"):
                    out.append((float(rec["t"]), str(rec["text"])))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return out

    def _way(self, ch: Channel, item: Item, now: float, first) -> str:
        """How a channel takes an item: "now", "hold" (for the digest) or "skip". first: the message of the same
        episode it follows (a correction goes at once, whatever its weight)."""
        if ch.skips(item):
            return "skip"
        if (item.urgent and ch.urgent) or first:
            return "now"
        if int(item.severity) < ch.min_severity:
            return "hold" if ch.for_digest(item) else "skip"
        return "hold" if self.quiet_at(now) else "now"

    def at_once(self, item: Item, now: float | None = None) -> bool:
        """Whether some channel would send this item now."""
        now = time.time() if now is None else now
        return any(ch.auto and self._way(ch, item, now, self.thread_of(ch, item) if item.thread else None) == "now"
                   for ch in self.channels)

    def hold(self, item: Item, now: float | None = None) -> dict[str, str]:
        """Kept for the next digest on every channel that would take it now or later."""
        now = time.time() if now is None else now
        return {ch.name: self._hold(ch, item, now) for ch in self.channels
                if ch.auto and self._way(ch, item, now, None) != "skip"}

    # -- the morning summary, written by the operator's agent
    def digest_time(self, now: float) -> float:
        """The moment of today's digest: digest_at, or the end of the quiet hours when it lies inside them."""
        at = self.quiet[1] if in_span(self.quiet, self.digest_at) else self.digest_at
        lt = time.localtime(now)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, at // 60, at % 60, 0, 0, 0, -1))

    def summary_open(self, name: str, now: float) -> bool:
        """Whether today's summary on that channel is still to come (its text can be written)."""
        return now < self.digest_time(now) and (self._read_state().get(name) or {}).get("day") != _day(now)

    def morning_due(self, now: float) -> list[str]:
        """The channels whose summary goes within morning_minutes: the operator's agent is asked for it now."""
        if not self.through_operator or not 0 < self.digest_time(now) - now <= self.morning_lead_s:
            return []
        return [ch.name for ch in self.channels if ch.auto and self.summary_open(ch.name, now)]

    def write_morning(self, name: str, text: str, pictures: list[str], now: float) -> None:
        """The operator's own words for today's summary on that channel; written again, they take the place of the
        earlier ones."""
        with self._lock:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            kept = {k: v for k, v in self._read_morning().items() if v.get("day") == _day(now)}
            kept[name] = {"day": _day(now), "t": now, "text": text, "pictures": pictures}
            tmp = self.morning_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.morning_path)

    def _read_morning(self) -> dict:
        try:
            d = json.loads(self.morning_path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _own_summary(self, ch: Channel, own: dict, mine: list[tuple[str, Item]], now: float) -> str:
        """The summary as the operator wrote it, in the digest's place. What was held before it wrote is covered by
        it; what was held after that and is worth a message goes on its own."""
        pics = [Item(kind="summary", camera="", title="", picture=p, t_start=now) for p in own.get("pictures") or []]
        covered = [(raw, it) for raw, it in mine if _held_at(raw) <= float(own["t"])]
        done = self._deliver(ch, ch.deliver_digest, pics + [it for _, it in covered], now, own["text"], pics)
        if done == "sent":
            self._unhold([raw for raw, _ in covered])
            for raw, it in mine:
                if _held_at(raw) > float(own["t"]) and int(it.severity) >= ch.min_severity and \
                        not self._deliver_or_keep(ch, ch.localized(it), now).startswith("error"):
                    self._unhold([raw])
            log.info("notify %s: the summary as the operator wrote it, sent (%d held items covered)", ch.name,
                     len(covered))
        return done

    def tick(self, now: float | None = None) -> dict[str, str]:
        """Once a day, when digest_at has passed and quiet hours are over, each channel's held items go as one
        digest and are cleared. The channels that had one to send, with their answer. With through_operator the
        operator's own summary goes in its place when it wrote one, and there is one each morning, also after a
        night with nothing to tell."""
        now = time.time() if now is None else now
        self.late(now)
        if self.quiet_at(now) or _minute(now) < self.digest_at:
            return {}
        if not self._tick_lock.acquire(blocking=False):
            return {}
        try:
            held = self._read_held()
            if not held and not self.through_operator:
                return {}
            today, state, out = _day(now), self._read_state(), {}
            written = self._read_morning() if self.through_operator else {}
            for ch in self.channels:
                mine = [(raw, it) for raw, name, it in held if name == ch.name and self._due(raw, now)]
                fallen = [raw for raw, it in mine if self.fallen and self.fallen(it)]
                if fallen:
                    self._unhold(fallen)
                    mine = [(raw, it) for raw, it in mine if raw not in fallen]
                st = state.get(ch.name) or {}
                own = written.get(ch.name) or {}
                own = own if own.get("day") == today and own.get("text") else None
                each = self.through_operator and ch.auto and now - self.digest_time(now) < QUIET_NIGHT_S
                if not (mine or own or each) or st.get("day") == today \
                        or now - float(st.get("failed_at") or 0) < DIGEST_RETRY_S:
                    continue
                if own:
                    out[ch.name] = self._own_summary(ch, own, mine, now)
                    state[ch.name] = {"day": today} if out[ch.name] == "sent" else {**st, "failed_at": now}
                    continue
                items = [ch.localized(it) for _, it in mine]
                words, picks = None, None
                if self.writer:
                    try:
                        w = self.writer(items, ch.language, now)     # her words, or (her words, the pictures she chose)
                        words, picks = w if isinstance(w, tuple) else (w, None)
                    except Exception as e:
                        log.warning("notify: the digest's words: %s", self._mask_all(f"{type(e).__name__}: {e}")[:200])
                if not items and not words:
                    words = _texts(ch.lang)["nothing"]
                out[ch.name] = self._deliver(ch, ch.deliver_digest, items, now, words, picks if words else None)
                if out[ch.name] == "sent":
                    state[ch.name] = {"day": today}
                    self._unhold([raw for raw, _ in mine])
                    log.info("notify %s: digest of %d items sent", ch.name, len(mine))
                else:
                    state[ch.name] = {**st, "failed_at": now}
            if out:
                self._write_state(state)
            return out
        except Exception as e:
            log.warning("notify: the digest failed: %s", self._mask_all(f"{type(e).__name__}: {e}")[:200])
            return {}
        finally:
            self._tick_lock.release()

    def late(self, now: float) -> dict[str, str]:
        """What could not go out for want of a connection, once there is one: one message to a channel, whatever
        the number, that says when each thing was."""
        if now - self._late_at < LATE_TRY_S:
            return {}
        kept = self._read_held(late=True)
        if not kept:
            return {}
        self._late_at, out = now, {}
        for ch in self.channels:
            mine = sorted(((raw, it) for raw, name, it in kept if name == ch.name), key=lambda x: x[1].t_start)
            if not mine or not ch.reachable():
                continue
            items = [it for _, it in mine]
            since = min(float(json.loads(raw).get("held_at") or now) for raw, _ in mine)
            t = _texts(ch.lang)
            if len(items) == 1:
                it = items[0]
                text = t["late_one"].format(a=_when(since, now)) + "\n" + message(it, ch.lang)
                out[ch.name] = self._deliver(ch, ch.deliver, replace(it, text=text, said=True))
            else:
                head_ = t["late"].format(a=_when(since, now), b=_hm(now), n=len(items))
                text = _within(head_, [cut(f"{_when(it.t_start, now)} {it.title if not it.said else it.text or it.title}",
                                           LINE_MAX) for it in items], t["more"])
                out[ch.name] = self._deliver(ch, ch.deliver_digest, items, now, text)
            if out[ch.name] == "sent":
                self._unhold([raw for raw, _ in mine])
                log.info("notify %s: %d kept while there was no connection, sent", ch.name, len(mine))
        return out

    def _due(self, raw: str, now: float) -> bool:
        """Whether a held item goes in the digest due now: one held in the quiet hours does, and one held outside
        them (digest_min_severity) only when it was held before today's digest_at: the rest wait for the next."""
        try:
            at = float(json.loads(raw).get("held_at") or 0)
        except (ValueError, TypeError, AttributeError):
            return True
        if self.quiet_at(at):
            return True
        lt = time.localtime(now)
        return at < time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)) + self.digest_at * 60

    def send_to(self, name: str, item: Item) -> str:
        """The item on the channel of that name now, whatever its severity, the hour or the channel's auto: "sent",
        "error: <reason>", or "error: no channel <name>". Never raises."""
        for ch in self.channels:
            if ch.name == name:
                try:
                    return self._deliver(ch, ch.deliver, item)
                except Exception as e:
                    return "error: " + ch.mask(f"{type(e).__name__}: {e}")[:200]
        return f"error: no channel {name}"

    def channel(self, name: str) -> Channel | None:
        return next((ch for ch in self.channels if ch.name == name), None)

    def remember(self, chat: str, ids: list[int], ref: dict | None, channel: str = "", text: str = "") -> None:
        """Messages made in a Telegram chat (elsewhere: no chat and no ids), what they are about and what they say
        (a chat's answers use it too)."""
        if not ids and not text:
            return
        rec = json.dumps({"t": time.time(), "channel": channel, "chat": str(chat), "ids": ids, "ref": ref,
                          **({"text": text} if text else {})}, ensure_ascii=False)
        try:
            with self._lock:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                with open(self.sent_path, "a", encoding="utf-8") as f:
                    f.write(rec + "\n")
                if self.sent_path.stat().st_size > SENT_KEEP * SENT_LINE:
                    lines = self.sent_path.read_text(encoding="utf-8").splitlines()[-SENT_KEEP:]
                    tmp = self.sent_path.with_suffix(".tmp")
                    tmp.write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
                    os.replace(tmp, self.sent_path)
        except OSError as e:
            log.warning("notify: cannot keep what was sent: %s", e.strerror or e)

    def about(self, chat, message_id: int) -> dict | None:
        """What the message of that id in that chat was about (its item's ref), if Diane made it."""
        try:
            with self._lock:
                lines = self.sent_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        for ln in reversed(lines):
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if rec.get("chat") == str(chat) and message_id in (rec.get("ids") or []):
                return rec.get("ref") or {}
        return None

    def test(self) -> dict[str, str]:
        """A short test message on every channel."""
        return {ch.name: self._deliver(ch, ch.deliver_test) for ch in self.channels}

    def held(self) -> dict[str, list[Item]]:
        """The items waiting for the digest, by channel name."""
        out: dict[str, list[Item]] = {}
        for _, name, it in self._read_held():
            out.setdefault(name, []).append(it)
        return out

    def _mask_all(self, text: str) -> str:
        for ch in self.channels:
            text = ch.mask(text)
        return text

    def _deliver(self, ch: Channel, fn: Callable, *args, tell_unreached: bool = False) -> str:
        try:
            ids = fn(*args)
            self._keep_sent(ch, ids or [], *args)
            return "sent"
        except NotifyError as e:
            if tell_unreached and e.unreached:
                raise
            reason = ch.mask(str(e))
        except Exception as e:
            reason = ch.mask(f"{type(e).__name__}: {e}")[:200]
        log.warning("notify %s: %s", ch.name, reason)
        return "error: " + reason

    def _keep_sent(self, ch: Channel, ids: list[int], what=None, now: float = 0.0, words: str | None = None,
                   *_) -> None:
        """What went out on a channel, as people read it: an item, or a digest (a list of items, with its words)."""
        chat = getattr(ch, "chat", "")
        if isinstance(what, Item):
            self.remember(chat, ids, what.ref or {"kind": what.kind, "camera": what.camera}, ch.name,
                          message(what, ch.lang))
        elif isinstance(what, list):
            eids = [(it.ref or {}).get("episode") for it in what]
            self.remember(chat, ids, {"kind": "digest", "episodes": [e for e in dict.fromkeys(eids) if e]}, ch.name,
                          (words or "").strip() or digest_text(what, ch.lang, now)[1])

    def _deliver_or_keep(self, ch: Channel, item: Item, now: float) -> str:
        """The item on the channel now; when there is no connection it is kept, and goes when there is one."""
        if now - self._late_at < LATE_TRY_S and any(name == ch.name for _, name, _ in self._read_held(late=True)):
            return self._hold(ch, item, now, late=True)          # tried within the minute: no connection
        try:
            return self._deliver(ch, ch.deliver, item, tell_unreached=True)
        except NotifyError as e:
            self._late_at = now
            log.warning("notify %s: %s; kept until there is a connection", ch.name, ch.mask(str(e)))
            return self._hold(ch, item, now, late=True)

    def _hold(self, ch: Channel, item: Item, now: float, late: bool = False) -> str:
        """Kept for the day's digest; late: for the moment there is a connection again."""
        rec = json.dumps({"channel": ch.name, "held_at": now, "item": asdict(item), **({"late": True} if late else {})},
                         ensure_ascii=False)
        self._drop_held(ch.name, (item.ref or {}).get("episode"), late)     # the newer word replaces the one held
        try:
            with self._lock:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                with open(self.held_path, "a", encoding="utf-8") as f:
                    f.write(rec + "\n")
        except OSError as e:
            return f"error: cannot hold it: {e.strerror or e}"
        return "held"

    def holds(self, eid) -> bool:
        """Whether a word about this episode waits for the digest."""
        return any((it.ref or {}).get("episode") == eid for _, _, it in self._read_held())

    def _drop_held(self, name: str, eid, late: bool = False) -> None:
        """The words held for a channel about this episode, taken out: a newer one went out or is held instead."""
        if not eid:
            return
        try:
            gone = [raw for raw, n, it in self._read_held(late) if n == name and (it.ref or {}).get("episode") == eid]
            if gone:
                self._unhold(gone)
        except OSError as e:
            log.warning("notify: cannot take back what was held: %s", e.strerror or e)

    def _read_held(self, late: bool = False) -> list[tuple[str, str, Item]]:
        """What is held for the digest; late: what waits for a connection."""
        with self._lock:
            try:
                raws = self.held_path.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                return []
        out = []
        for raw in raws:
            if not raw.strip():
                continue
            try:
                rec = json.loads(raw)
                if bool(rec.get("late")) == late:
                    out.append((raw, str(rec["channel"]), _item(rec["item"])))
            except (ValueError, KeyError, TypeError):
                log.warning("notify: a line of %s cannot be read: left there", self.held_path.name)
        return out

    def _unhold(self, raws: list[str]) -> None:
        """Take these lines out of the held file (lines added meanwhile stay)."""
        gone = Counter(raws)
        with self._lock:
            try:
                lines = self.held_path.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                return
            keep = []
            for ln in lines:
                if gone[ln] > 0:
                    gone[ln] -= 1
                elif ln.strip():
                    keep.append(ln)
            tmp = self.held_path.with_suffix(".tmp")
            tmp.write_text("".join(ln + "\n" for ln in keep), encoding="utf-8")
            os.replace(tmp, self.held_path)

    def _read_state(self) -> dict:
        try:
            state = json.loads(self.digest_path.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, state: dict) -> None:
        with self._lock:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.digest_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.digest_path)
