"""The promise of one answer (diane/asks.py) on the real SQLite ledger: answerers racing in threads and in separate
processes, many rounds; an answerer killed between its hold and its answer; the refusal's line. Invented data in
tmp_path; no model, no message leaves the machine."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DIANE_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    import importlib
    from diane import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "diane.toml").write_text('[site]\nlanguage = "en"\n', encoding="utf-8")
    monkeypatch.setenv("DIANE_CONFIG", str(tmp_path / "data" / "diane.toml"))
    config.reload()
    return tmp_path


def looks(led, n, due):
    from diane import asks
    out = []
    for k in range(n):
        v = led.insert("verdicts", event_id=k, camera="gate", model="m", real=1, what="person", label="a person",
                       severity=2, t_from=1.0, t_to=2.0, created=time.time())
        aid = asks.open_(led, "look", asks.key_look(v), look=v)[0]
        asks.set_due(led, aid, due, woke=due - 60)
        out.append((v, aid))
    return out


def answer(led, who, v, aid):
    """One answerer: hold, then the incident and the ask's end in one step."""
    from diane import asks
    token = asks.claim(led, aid, who)
    if token is None:
        return None
    return asks.answer_look(led, aid, token, who, dict(camera="gate", verdict_id=v, confirmed=1, severity=2,
                                                       label=who, created=time.time()), {"what": who})


def test_threads_race_the_fallback_and_two_operator_answers_many_rounds(tmp_path):
    from diane import config
    from diane.ledger import Ledger
    led = Ledger()
    rounds = looks(led, 200, time.time() - 1)
    for v, aid in rounds:
        own = [Ledger() for _ in range(3)]                  # a connection each, as separate commands have
        go = threading.Barrier(3)
        def run(i, who):
            go.wait()
            answer(own[i], who, v, aid)
        ts = [threading.Thread(target=run, args=(i, w)) for i, w in enumerate(("operator", "operator", "fallback"))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        for c in own:
            c.db.close()
    per = led.q("SELECT verdict_id, COUNT(*) FROM incidents GROUP BY verdict_id")
    assert len(per) == 200 and all(n == 1 for _, n in per)
    assert led.q("SELECT COUNT(*) FROM asks WHERE done IS NULL")[0][0] == 0
    won = {r[0] for r in led.q("SELECT label FROM incidents")}
    assert won <= {"operator", "fallback"}


RACER = r"""
import json, os, sys, time
from diane import asks, config
from diane.ledger import Ledger
who, first, last, out, go = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], float(sys.argv[5])
led = Ledger()
while time.time() < go:
    time.sleep(0.001)
for aid in range(first, last + 1):
    r = asks.get(led, aid)
    token = asks.claim(led, aid, who)
    if token is None:
        continue
    if r["kind"] == "look":
        iid = asks.answer_look(led, aid, token, who, dict(camera="gate", verdict_id=r["look"], confirmed=1,
                               severity=2, label=who, created=time.time()), {"what": who})
    elif asks.sending(led, aid, token):                     # a chat answer: the mark, the send, the end
        with open(f"{out}.{os.getpid()}", "a") as f:        # a file of its own: Windows loses lines of a shared one
            f.write(json.dumps({"ask": aid, "who": who}) + "\n")
        asks.finish(led, aid, token, who, {"what": "hello", "to": "owner"})
"""


def test_processes_race_on_looks_and_chat_messages_many_rounds(tmp_path):
    """Four processes (two operators, two fallbacks) go through the same 300 rows at the same moment: each look has
    one incident and each message one send."""
    from diane import asks
    from diane.ledger import Ledger
    led = Ledger()
    rows = looks(led, 150, time.time() - 1)
    for k in range(150):
        aid = asks.open_(led, "message", asks.key_message("c", k), chat="c", mid=k, recipient="owner")[0]
        asks.set_due(led, aid, time.time() - 1, woke=time.time() - 60)
    first, last = 1, led.q("SELECT MAX(id) FROM asks")[0][0]
    script = tmp_path / "racer.py"
    script.write_text(RACER, encoding="utf-8")
    sent = tmp_path / "sent.jsonl"
    go = time.time() + 2.0
    ps = [subprocess.Popen([sys.executable, str(script), who, str(first), str(last), str(sent), str(go)])
          for who in ("operator", "fallback", "operator", "fallback")]
    for p in ps:
        assert p.wait(60) == 0
    per = led.q("SELECT verdict_id, COUNT(*) FROM incidents GROUP BY verdict_id")
    assert len(per) == 150 and all(n == 1 for _, n in per)
    sends = [json.loads(ln)["ask"] for f in tmp_path.glob("sent.jsonl.*") for ln in f.read_text().splitlines()]
    assert len(sends) == 150 and len(set(sends)) == 150
    assert led.q("SELECT COUNT(*) FROM asks WHERE done IS NULL")[0][0] == 0
    print("winners:", {r[0]: r[1] for r in led.q("SELECT answered_by, COUNT(*) FROM asks GROUP BY answered_by")})


HOLDER = r"""
import sys, time
from diane import asks
from diane.ledger import Ledger
led = Ledger()
aid, stage = int(sys.argv[1]), sys.argv[2]
token = asks.claim(led, aid, "operator")
assert token
if stage == "sending":
    assert asks.sending(led, aid, token)
print("held", flush=True)
time.sleep(60)                                               # killed here
"""


@pytest.mark.parametrize("stage", ["held", "sending"])
def test_an_answerer_killed_between_its_hold_and_its_answer(tmp_path, stage):
    """Killed after the hold, before anything went out: the row waits for the hold's time, then the fallback answers
    it, once. Killed after the mark that the answer is going out: never answered again (it may have arrived); the
    next reader closes it as unknown and says so in the log. Nobody hangs on it."""
    from diane import asks
    from diane.ledger import Ledger
    led = Ledger()
    aid = asks.open_(led, "message", asks.key_message("c", 1), chat="c", mid=1, recipient="owner")[0]
    asks.set_due(led, aid, time.time() - 1, woke=time.time() - 60)
    script = tmp_path / "holder.py"
    script.write_text(HOLDER, encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(script), str(aid), stage], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    p.kill()                                                     # no word of goodbye (Windows has no SIGKILL to send)
    p.wait(10)
    assert asks.claim(led, aid, "fallback") is None              # its hold still runs
    later = time.time() + asks.OPERATOR_HOLD_S + asks.SEND_HOLD_S + 1
    asks.abandoned(led, now=later)
    token = asks.claim(led, aid, "fallback", now=later)
    r = asks.get(led, aid)
    if stage == "held":
        assert token and asks.sending(led, aid, token) and asks.finish(led, aid, token, "the chat model", {})
        assert asks.get(led, aid)["answered_by"] == "the chat model"
    else:
        assert token is None and r["done"] and r["answered_by"] == "unknown"
    assert asks.claim(led, aid, "operator", now=later) is None   # and never again


def test_a_second_answer_is_refused_with_what_was_answered(tmp_path):
    from diane import asks
    from diane.ledger import Ledger
    led = Ledger()
    (v, aid), = looks(led, 1, time.time() - 1)
    assert answer(led, "fallback", v, aid)
    assert asks.claim(led, aid, "operator") is None
    line = asks.refuse(led, aid, {"command": "decide", "label": "a cat"})
    assert line.startswith(f"refused: look {v} was already answered by fallback at ") and "Nobody was told again" in line
    assert json.loads(asks.get(led, aid)["refused"])[0]["label"] == "a cat"


def test_take_holds_off_the_fallback_until_its_time_is_over_and_the_operator_answers_through_it(tmp_path):
    from diane import asks
    from diane.ledger import Ledger
    led = Ledger()
    (v, aid), = looks(led, 1, time.time() - 1)
    now = time.time()
    assert asks.claim(led, aid, "take", minutes=3, now=now)
    assert asks.claim(led, aid, "fallback", now=now + 60) is None
    assert asks.claim(led, aid, "fallback", now=now + 181)          # lapsed: back to the fallback
    (v2, a2), = looks(led, 1, time.time() - 1)
    assert asks.claim(led, a2, "take", now=now)
    assert answer(led, "operator", v2, a2)                          # the operator answers what it took


def test_three_left_to_the_fallback_in_a_row_is_said_once(tmp_path, caplog):
    from diane.ledger import Ledger
    led = Ledger()
    rows = looks(led, 5, time.time() - 1)
    with caplog.at_level("WARNING", logger="diane.asks"):
        for v, aid in rows:
            answer(led, "fallback", v, aid)
            time.sleep(0.01)
    assert sum("in a row to the fallback" in r.message for r in caplog.records) == 1
