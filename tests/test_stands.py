"""A second look's answer that holds for the looks after it (Ledger.decided): the same pet at the same place."""
import time
from types import SimpleNamespace

import pytest

from test_core import data      # noqa: F401  (a fixture)
from test_outage import site    # noqa: F401  (a fixture)

HERE, BESIDE, AWAY = "0.5,0.5,0.2,0.2", "0.6,0.6,0.3,0.3", "0,0.5,0.2,0.2"


@pytest.fixture
def cat(site, monkeypatch):     # noqa: F811
    """Looks at the lounge, each a pet of severity 2 unless told otherwise; asked: what went to a second look."""
    from diane import llm, watch
    d, now, asked = site.d, time.time(), []
    d.verify_q = SimpleNamespace(put=asked.append)
    d.session_takes = lambda what: True
    says = {}

    def judge(model, content):
        v = {"real": True, "what": "cat_or_dog", "label": "a cat", "count": 1, "severity": 2, "confidence": 0.9,
             "reason": "seen", "escalate": False, **says}
        return SimpleNamespace(**v), llm.Reply(None, llm.Usage(1, 1), 0.0, 10, "m")
    monkeypatch.setattr(watch, "judge", judge)

    def look(after, region=HERE, **v):
        says.clear()
        says.update(v)
        i = site.look("lounge", now - 3000 + after, region=region)
        return d.ledger.q("SELECT * FROM verdicts WHERE event_id=?", (i,))[0]

    def decide(row, ago=0.0, **values):
        d.ledger.insert("incidents", **{"camera": "lounge", "verdict_id": row["id"], "t_from": row["t_from"],
                                        "t_last": row["t_to"], "confirmed": 1, "severity": 1, "label": "the cat sleeps",
                                        "notify_now": 0, "created": time.time() - ago, **values})
        d.episodes.second_look(int(row["episode_id"]))
    return SimpleNamespace(d=d, look=look, decide=decide, asked=asked)


def test_a_sleeping_cat_is_asked_about_once(cat):
    from diane import read
    a = cat.look(0)
    assert cat.asked == [a["id"]]
    cat.decide(a)
    b, c = cat.look(200, BESIDE), cat.look(1500)            # the same episode, and one of its own
    assert cat.asked == [a["id"]] and c["episode_id"] != a["episode_id"] == b["episode_id"]
    assert int(b["stands_under"]) == int(c["stands_under"]) == a["id"] and not b["unverified"]
    assert [cat.d.ledger.episode_severity(x["episode_id"]) for x in (a, c)] == [1, 1], "they weigh what was decided"
    assert cat.d.episodes.open[("lounge", "real")]["severity"] == 1
    assert read._look(dict(b), None)["as_decided_at"] == a["id"] and "as_decided_at" not in read._look(dict(a), None)


def test_one_of_two_sleeping_cats_is_no_news_and_a_third_is(cat):
    a = cat.look(0, count=2)
    cat.decide(a)
    b, c, more = cat.look(200, count=1), cat.look(400, count=2), cat.look(1500, count=3)
    assert int(b["stands_under"]) == int(c["stands_under"]) == a["id"], "the decision's count holds, not the last look's"
    assert cat.asked == [a["id"], more["id"]] and more["stands_under"] is None


@pytest.mark.parametrize("change", [{"count": 2}, {"what": "person"}, {"what": "animal"}, {"region": AWAY},
                                    {"severity": 3}, {"escalate": True}], ids=str)
def test_what_differs_is_asked_about(cat, change):
    a = cat.look(0)
    cat.decide(a)
    b = cat.look(200, **change)
    assert cat.asked == [a["id"], b["id"]] and b["stands_under"] is None


@pytest.mark.parametrize("answer", [{"severity": 2}, {"confirmed": 0}, {"notify_now": 1}, {"ago": 1900}], ids=str)
def test_only_a_fresh_decision_that_it_matters_little_holds(cat, answer):
    a = cat.look(0)
    cat.decide(a, **answer)
    b = cat.look(1500)
    assert cat.asked == [a["id"], b["id"]] and b["stands_under"] is None


def test_another_decision_between_ends_it_and_it_can_be_switched_off(cat):
    a = cat.look(0)
    cat.decide(a)
    p = cat.look(200, what="person", label="a guest")
    cat.decide(p)
    b = cat.look(1500)
    assert cat.asked == [a["id"], p["id"], b["id"]]
    cat.decide(b)
    cat.d.s.decision_stands_min = 0
    c = cat.look(2900)
    assert cat.asked[-1] == c["id"]
