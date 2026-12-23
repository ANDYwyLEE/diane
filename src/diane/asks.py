"""The promise of one answer: what the operator is asked, kept in the ledger's `asks` table.

A second look, a chat message meant for Diane, and an episode's end that would go to people at once (where the site
lets the operator decide that: [notify] through_operator) are each one row, written before anybody is woken (a chat message
before Telegram is told it was received). Whoever answers takes the row first, in one database step that succeeds
only when nobody holds it: the operator's commands (`diane decide`, `diane say --answer`, `diane take`) and the
fallback (the operator's model, the chat model, or the first look) alike. Only the holder may answer, and only once:
an answer that comes after another, or while another is under way, is refused with a line saying what was answered,
by whom, to whom and when, and is kept in the row for review.

Waking the operator (the hosted session's line, a wake command, `diane wait`) is only a hint: a lost wake costs time,
never an answer, because the fallback answers what is still open when the row's time (`due`) is over.

A hold has a time limit (`until`): an answer whose process died lets the row go again when it is over, and the next
one answers. A chat answer marks the row (`sending`) right before it goes to Telegram: a row whose holder died after
that mark is never answered again (it may have arrived); it is closed as unknown and said in the log. A second look's
answer is written with its row in one transaction, so it has no such moment.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time

log = logging.getLogger("diane.asks")

SCHEMA = """
CREATE TABLE IF NOT EXISTS asks (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,          -- look, message, end: one answer promised; word: only told (an episode, a note)
    key TEXT UNIQUE,             -- look:N, msg:CHAT:MID, end:EPISODE: the same thing is one row
    look INTEGER, chat TEXT, mid INTEGER, recipient TEXT,   -- recipient: who `diane say --to` reaches (owner, ...)
    raw TEXT, question TEXT,     -- message: Telegram's message, then the question as the chat read it
    created REAL NOT NULL, due REAL, woke REAL,              -- due: the fallback answers from then; woke: handed on
    holder TEXT, until REAL, sending REAL,                   -- who holds it (role:token), till when; send under way
    done REAL, answered_by TEXT, outcome TEXT, refused TEXT, told REAL,
    item TEXT, path TEXT, given REAL                         -- the item kept whole (DATA/items), given by diane wait
);
CREATE INDEX IF NOT EXISTS asks_open ON asks(done, due);
"""

OPERATOR_HOLD_S = 120.0     # an answer of the operator under way holds the row this long
FALLBACK_HOLD_S = 600.0     # the fallback's model may need that long (a chat answer with clips)
SEND_HOLD_S = 300.0         # from the mark before a chat answer goes out (a clip or several stills take a while;
                            # past it the row is closed as unknown, never answered again)
RETRY_S = 60.0              # a fallback that failed (the model did not answer) is tried again after this long
TAKE_MAX_MIN = 15.0         # `diane take` gives at most this many minutes at a time
STREAK = 3                  # this many items in a row left to the fallback: one line for the developer
STALE_S = 3600.0            # an open row older than this when the watcher meets it (Diane was down): closed unanswered
EXIT_ALREADY = 3            # the exit code of an answer refused because another came first
EXIT_NOT_SENT = 4           # the exit code of a message that did not go out (or may not have)
ROLES = ("operator", "take", "fallback")


def key_look(look: int) -> str:
    return f"look:{int(look)}"


def key_message(chat, mid) -> str:
    return f"msg:{chat}:{mid}"


def key_end(episode: int) -> str:
    return f"end:{int(episode)}"


def episode_of(r) -> int | None:
    """The episode of an end's row."""
    return int(r["key"].split(":", 1)[1]) if r["kind"] == "end" else None


def role(holder: str | None) -> str | None:
    return holder.split(":", 1)[0] if holder else None


def _hms(t) -> str:
    return time.strftime("%H:%M:%S", time.localtime(float(t))) if t else "?"


def _j(v) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False)


def get(led, ask_id: int):
    r = led.q("SELECT * FROM asks WHERE id=?", (int(ask_id),))
    return r[0] if r else None


def by_key(led, key: str):
    r = led.q("SELECT * FROM asks WHERE key=?", (key,))
    return r[0] if r else None


def open_(led, kind: str, key: str | None = None, **cols) -> tuple[int, bool]:
    """The row for this thing: (id, made now). The same look or message is one row, whoever asks first."""
    now = time.time()
    names = ["kind", "key", "created", *cols]
    with led.lock:
        cur = led.db.execute(f"INSERT OR IGNORE INTO asks ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                             (kind, key, now, *cols.values()))
        if cur.rowcount == 1:
            return int(cur.lastrowid), True
        return int(led.db.execute("SELECT id FROM asks WHERE key=?", (key,)).fetchone()[0]), False


def set_due(led, ask_id: int, due: float, woke: float | None = None) -> None:
    """When the fallback may answer (an open row only); woke: the operator was handed it then."""
    with led.lock:
        led.db.execute("UPDATE asks SET due=?, woke=COALESCE(?, woke) WHERE id=? AND done IS NULL",
                       (due, woke, int(ask_id)))


def claim(led, ask_id: int, who: str, minutes: float | None = None, now: float | None = None) -> str | None:
    """Take the row in one step; the hold's token, or None when it cannot be had. who: `operator` (an answer now),
    `take` (the operator asks for minutes more), `fallback` (only once the row's time is over). The operator may
    take a row it holds with `take`; nobody takes a row somebody else holds before that hold's time is over, a row
    that is answered, or one whose answer was already going out."""
    assert who in ROLES
    now = time.time() if now is None else now
    if who == "take":
        until = now + 60 * max(0.5, min(TAKE_MAX_MIN, float(minutes or 5)))
    else:
        until = now + (OPERATOR_HOLD_S if who == "operator" else FALLBACK_HOLD_S)
    token = f"{who}:{os.getpid()}:{secrets.token_hex(4)}"
    free = "(holder IS NULL OR until < ?)" if who == "fallback" else \
        "(holder IS NULL OR holder LIKE 'take:%' OR until < ?)"
    late = " AND due IS NOT NULL AND due <= ?" if who == "fallback" else ""
    args = [token, until, int(ask_id), now] + ([now] if who == "fallback" else [])
    with led.lock:
        n = led.db.execute(f"UPDATE asks SET holder=?, until=? WHERE id=? AND done IS NULL AND sending IS NULL "
                           f"AND {free}{late}", args).rowcount
    return token if n == 1 else None


def release(led, ask_id: int, token: str) -> None:
    """An answer that could not be given: the row is free again (its time still runs)."""
    with led.lock:
        led.db.execute("UPDATE asks SET holder=NULL, until=NULL WHERE id=? AND holder=? AND done IS NULL "
                       "AND sending IS NULL", (int(ask_id), token))


def sending(led, ask_id: int, token: str) -> bool:
    """Right before a chat answer goes out: False when the hold was lost meanwhile (then nothing may be sent)."""
    now = time.time()
    with led.lock:
        return led.db.execute("UPDATE asks SET sending=?, until=? WHERE id=? AND holder=? AND done IS NULL AND "
                              "sending IS NULL", (now, now + SEND_HOLD_S, int(ask_id), token)).rowcount == 1


def unsend(led, ask_id: int, token: str) -> None:
    """A send that surely did not go out (Telegram refused it, no connection): the row is open again, mark and hold
    taken off; its time runs on, so the fallback answers it if nobody does."""
    with led.lock:
        led.db.execute("UPDATE asks SET holder=NULL, until=NULL, sending=NULL WHERE id=? AND holder=? AND done IS NULL",
                       (int(ask_id), token))


NOT_OUT = re.compile(r": 4\d\d\b|no connection|Errno (111|101|113|-2|-3|-5)\b|Connection refused|Name or service not known|"
                     r"Temporary failure in name resolution|Network is unreachable|No route to host|^error: no channel|"
                     r"cannot run |not configured|no token|no chat")


def surely_not_sent(result: str) -> bool:
    """A send's "error: ..." that says it did not go out: Telegram answered with a refusal (4xx), or there was no
    connection at all. A timeout, a server error after the retry, or a command that failed may have delivered."""
    from .notify import PART_OUT
    return PART_OUT not in (result or "") and bool(NOT_OUT.search(result or ""))


def finish(led, ask_id: int, token: str, by: str, outcome: dict) -> bool:
    """The answer is out: by (a plain name: the operator, the operator's model, the chat model, the first look),
    outcome (what was decided or said, to whom). False: the row was not this holder's to finish."""
    with led.lock:
        ok = led.db.execute("UPDATE asks SET done=?, answered_by=?, outcome=? WHERE id=? AND holder=? AND done IS NULL",
                            (time.time(), by, _j(outcome), int(ask_id), token)).rowcount == 1
    if ok and role(token) == "fallback":
        streak(led)
    return ok


def answer_look(led, ask_id: int, token: str, by: str, values: dict, outcome: dict) -> int | None:
    """A second look's answer (the incident row) and the end of its ask in one transaction: the incident id, or None
    when the hold was lost (nothing written)."""
    cols = ",".join(values)
    with led.lock:
        led.db.execute("BEGIN IMMEDIATE")
        try:
            r = led.db.execute("SELECT 1 FROM asks WHERE id=? AND holder=? AND done IS NULL",
                               (int(ask_id), token)).fetchone()
            if r is None:
                led.db.execute("ROLLBACK")
                return None
            iid = led.db.execute(f"INSERT INTO incidents ({cols}) VALUES ({','.join('?' * len(values))})",
                                 tuple(values.values())).lastrowid
            led.db.execute("UPDATE asks SET done=?, answered_by=?, outcome=? WHERE id=?",
                           (time.time(), by, _j({**outcome, "incident": iid}), int(ask_id)))
            led.db.execute("COMMIT")
        except BaseException:
            led.db.execute("ROLLBACK")
            raise
    if role(token) == "fallback":
        streak(led)
    return int(iid)


def streak(led) -> bool:
    """Alarm in place of "alive": the newest STREAK items handed to the operator all went to the fallback (and the
    one before them did not): one warning, for the developer."""
    last = led.q("SELECT holder FROM asks WHERE done IS NOT NULL AND woke IS NOT NULL AND kind IN ('look','message') "
                 "ORDER BY done DESC LIMIT ?", (STREAK + 1,))
    roles = [role(r["holder"]) for r in last]
    if roles[:STREAK] == ["fallback"] * STREAK and (len(roles) == STREAK or roles[STREAK] != "fallback"):
        log.warning("the operator left %d items in a row to the fallback: is it there? (diane pending)", STREAK)
        return True
    return False


def said(r) -> str:
    """What the row's answer was, in one line."""
    out = json.loads(r["outcome"] or "{}")
    parts = [out.get("what") or ""]
    if out.get("to"):
        parts.append(f"to {out['to']}")
    return "; ".join(p for p in parts if p)


def name_of(r) -> str:
    return f"the end of episode {episode_of(r)}" if r["kind"] == "end" else f"look {r['look']}" if r["kind"] == "look" else f"message {r['id']}" + \
        (f" (from {r['recipient']})" if r["recipient"] else "")


def refuse(led, ask_id: int, attempt: dict) -> str:
    """An answer that came after another or while another was under way: kept in the row for review, and the line
    that says why it was refused."""
    with led.lock:
        r = led.db.execute("SELECT refused FROM asks WHERE id=?", (int(ask_id),)).fetchone()
        old = json.loads(r[0] or "[]") if r else []
        old.append({"t": time.time(), **attempt})
        led.db.execute("UPDATE asks SET refused=? WHERE id=?", (_j(old[-20:]), int(ask_id)))
    r = get(led, ask_id)
    what = name_of(r)
    fix = (f"to say otherwise: diane label {r['look']} wrong ... and diane say --to owner ..." if r["kind"] == "look"
           else "to say otherwise: diane say --free --to owner ..." if r["kind"] == "end"
           else f"to correct it: diane say --correct {r['id']} \"...\"")
    if r["done"]:
        return (f"refused: {what} was already answered by {r['answered_by']} at {_hms(r['done'])}: {said(r)}. "
                f"Nobody was told again; your answer is kept for review; {fix}")
    if r["sending"]:
        return f"refused: the answer to {what} is going out since {_hms(r['sending'])}; your answer is kept for review"
    holder = {"take": "the operator (diane take)", "operator": "another answer of the operator",
              "fallback": "the fallback"}.get(role(r["holder"]), "nobody")
    return (f"refused: {what} is being answered by {holder}, held until {_hms(r['until'])}; your answer is kept "
            f"for review; diane pending shows how it ends")


def abandoned(led, now: float | None = None) -> list:
    """Chat rows whose answer was going out when its holder stopped: whether it arrived is unknown. Closed as
    unknown (never answered again) and said in the log; the rows."""
    now = time.time() if now is None else now
    closed = []
    for r in led.q("SELECT * FROM asks WHERE sending IS NOT NULL AND done IS NULL AND until < ?", (now,)):
        with led.lock:
            n = led.db.execute("UPDATE asks SET done=?, answered_by='unknown', outcome=? WHERE id=? AND done IS NULL "
                               "AND until < ?", (now, _j({"what": "an answer was going out when its sender stopped: "
                                                                  "whether it arrived is unknown"}), r["id"], now)).rowcount
        if n:
            log.warning("%s: an answer was going out when its sender stopped (%s): not answered again; whether it "
                        "arrived is unknown", name_of(r), role(r["holder"]))
            closed.append(r)
    return closed


# ---------------------------------------------------------------------- what the operator reads

def taken_now(led) -> bool:
    """The operator holds something now (`diane take`): "typing..." stays on in its chat meanwhile."""
    return bool(led.q("SELECT 1 FROM asks WHERE holder LIKE 'take:%' AND done IS NULL AND until > ? LIMIT 1",
                      (time.time(),)))


def pending(led, since: float, now: float | None = None) -> dict:
    """What is open now, the items no `diane wait` has given out yet, and what was answered without the operator
    (or refused) since `since`. No chat id and no raw message: recipients by their name in Diane."""
    now = time.time() if now is None else now
    def text_of(r):
        q = json.loads(r["question"] or "{}")
        return q.get("text") or q.get("heard") or None
    open_rows = [{"ask": r["id"], "kind": r["kind"], "look": r["look"], "episode": episode_of(r), "from": r["recipient"], "text": text_of(r),
                  "file": r["path"], "answer_within_s": None if r["due"] is None else max(0, round(r["due"] - now)),
                  "held_by": role(r["holder"]) if r["holder"] and (r["until"] or 0) > now else None}
                 for r in led.q("SELECT * FROM asks WHERE kind IN ('look','message','end') AND done IS NULL AND "
                                "due IS NOT NULL AND created > ? ORDER BY id", (now - STALE_S,))]
    unread = [{"ask": r["id"], "kind": r["kind"], "file": r["path"]}
              for r in led.q("SELECT * FROM asks WHERE path IS NOT NULL AND given IS NULL AND done IS NULL AND "
                             "created > ? ORDER BY id", (now - STALE_S,))]
    without = [{"ask": r["id"], "kind": r["kind"], "look": r["look"], "episode": episode_of(r), "by": r["answered_by"], "at": _hms(r["done"]),
                "said": said(r)}
               for r in led.q("SELECT * FROM asks WHERE done > ? AND woke IS NOT NULL AND holder NOT LIKE 'operator:%' "
                              "AND holder NOT LIKE 'take:%' ORDER BY done", (since,))]
    refused = []
    for r in led.q("SELECT * FROM asks WHERE refused IS NOT NULL AND created > ? ORDER BY id", (since - 86400,)):
        for a in json.loads(r["refused"]):
            if a["t"] > since:
                refused.append({"ask": r["id"], "kind": r["kind"], "look": r["look"], "episode": episode_of(r), "at": _hms(a["t"]),
                                "command": a.get("command")})
    return {"open": open_rows, "unread": unread, "answered_without_you": without, "refused": refused}
