"""The ledger: every event Diane saw, what it decided, what each model said and cost, every change it made.
One SQLite file in DATA/; the test set grows in it (the owner's labels beside the models' verdicts)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

from . import asks, attention, config
from .policy import overlap, parse_region

STANDS = ("cat_or_dog",)     # the kinds for which a second look's answer holds for the looks after it (Ledger.decided)

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    camera TEXT NOT NULL, kind TEXT NOT NULL,
    t_from REAL, t_to REAL, seconds REAL,
    found_by TEXT, region TEXT, region_at REAL, peak_ratio REAL, key_pictures INTEGER,
    raw TEXT NOT NULL, received REAL NOT NULL,
    status TEXT NOT NULL,        -- dropped, queued, merged, triaged, episode, expired, error, over_budget, same
                                 -- (same: a look again at an event that goes on, nothing new: watch.Diane.look)
    reason TEXT, group_id INTEGER
);
CREATE INDEX IF NOT EXISTS events_cam_t ON events(camera, t_from);
CREATE TABLE IF NOT EXISTS verdicts (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL, camera TEXT NOT NULL, model TEXT NOT NULL,
    t_from REAL, t_to REAL, region TEXT,
    real INTEGER, what TEXT, label TEXT, count INTEGER, severity INTEGER, confidence REAL,
    reason TEXT, escalate INTEGER, sheet TEXT, zoom TEXT, unverified TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cost REAL, ms INTEGER, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS verdicts_cam ON verdicts(camera, created);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    camera TEXT NOT NULL, verdict_id INTEGER, t_from REAL, t_last REAL,
    confirmed INTEGER, severity INTEGER, label TEXT, ongoing INTEGER, notify_now INTEGER,
    report TEXT, pictures TEXT, cost REAL, created REAL NOT NULL, message TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    camera TEXT NOT NULL, created REAL NOT NULL, since REAL, events INTEGER,
    summary TEXT, output TEXT, cost REAL
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    camera TEXT NOT NULL, created REAL NOT NULL, what TEXT NOT NULL,   -- policy or sara
    by TEXT NOT NULL, before TEXT, after TEXT, reason TEXT,
    applied INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS labels (
    event_id INTEGER NOT NULL, created REAL NOT NULL, by TEXT NOT NULL,
    right INTEGER, what TEXT, severity INTEGER, text TEXT
);
CREATE TABLE IF NOT EXISTS detections (
    id INTEGER PRIMARY KEY, verdict_id INTEGER, event_id INTEGER, full TEXT,
    inside TEXT, outside TEXT, tracks TEXT, note TEXT, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (
    id INTEGER PRIMARY KEY, created REAL NOT NULL, day TEXT NOT NULL, model TEXT NOT NULL, purpose TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cost REAL
);
CREATE INDEX IF NOT EXISTS spend_day ON spend(day);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY, camera TEXT NOT NULL, family TEXT NOT NULL,   -- real, or false (rain, wind, light)
    t_start REAL, t_last REAL, events INTEGER, looks INTEGER, severity INTEGER, max_count INTEGER,
    labels TEXT, seen TEXT, verified INTEGER, last_look REAL, first_verdict INTEGER,
    status TEXT NOT NULL,        -- open, closed
    label TEXT, report TEXT, notify_now INTEGER, sheet TEXT, cost REAL, told_by TEXT,
    created REAL NOT NULL, closed REAL
);
CREATE INDEX IF NOT EXISTS episodes_cam ON episodes(camera, t_start);
"""


SITE_EVENTS = """
CREATE TABLE IF NOT EXISTS site_events (            -- what a feed of the site's own told (src/diane/sitetools.py)
    id INTEGER PRIMARY KEY, feed TEXT NOT NULL, ext_id TEXT,       -- ext_id: the event's own name at its source
    t REAL NOT NULL, camera TEXT NOT NULL, what TEXT NOT NULL, moment TEXT NOT NULL,
    text TEXT NOT NULL, data TEXT,                  -- data: JSON, whatever a later reader needs
    told INTEGER NOT NULL DEFAULT 0,                -- 1: handed to the operator's agent
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS site_events_t ON site_events(t);
CREATE INDEX IF NOT EXISTS site_events_ext ON site_events(feed, ext_id);
"""

def day_of(t: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t if t is not None else time.time()))


class Ledger:
    def __init__(self, path=None):
        config.DATA.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path or (config.DATA / "ledger.sqlite3"), check_same_thread=False,
                                  isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA + asks.SCHEMA + attention.SCHEMA + SITE_EVENTS)
        for table, col in (("verdicts", "unverified"), ("detections", "tracks"), ("verdicts", "episode_id"),
                           ("verdicts", "stands_under"),
                           ("detections", "best"), ("detections", "clip"), ("episodes", "media"),
                           ("incidents", "message"), ("episodes", "message")):                    # added later
            if col not in [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        if "gap" not in [r[1] for r in self.db.execute("PRAGMA table_info(attention)")]:
            self.db.execute("ALTER TABLE attention ADD COLUMN gap REAL")                      # added 2026-12-21
        # the operator was called supervisor until a63068a (2026-12-17 18:00:51 CET); since then a row by supervisor
        # is the coding agent's own
        self.db.execute("UPDATE changes SET by='operator' WHERE by='supervisor' AND created < 1797526851")
        self.lock = threading.Lock()

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def insert(self, table: str, **values) -> int:
        cols = ",".join(values)
        marks = ",".join("?" for _ in values)
        with self.lock:
            return self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values())).lastrowid

    def update(self, table: str, row_id: int, **values) -> None:
        sets = ",".join(f"{k}=?" for k in values)
        with self.lock:
            self.db.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*values.values(), row_id))

    # -- events
    def add_event(self, camera: str, ev: dict, status: str, reason: str = "") -> int:
        def t(m):
            return m.get("t") if isinstance(m, dict) else None
        return self.insert(
            "events", camera=camera, kind=ev.get("kind", "?"), t_from=t(ev.get("from")) or ev.get("t"),
            t_to=t(ev.get("to")) or ev.get("t"), seconds=ev.get("seconds"), found_by=ev.get("found_by"),
            region=ev.get("region"), region_at=t(ev.get("region_at")), peak_ratio=ev.get("peak_ratio"),
            key_pictures=ev.get("key_pictures"), raw=json.dumps(ev, ensure_ascii=False), received=time.time(),
            status=status, reason=reason)

    def link_look(self, event_id: int, verdict_id: int) -> None:
        """What the local models found at an event belongs to this verdict, given later (src/diane/outage.py)."""
        with self.lock:
            self.db.execute("UPDATE detections SET verdict_id=? WHERE event_id=? AND verdict_id IS NULL",
                            (verdict_id, event_id))

    def earlier_detections(self, camera: str, since: float) -> list[tuple[float, list[dict]]]:
        """What the still's detector found at the camera's looks since then, as (when, detections): every look
        counts, also one with nothing (detector.mark_fixed)."""
        out = []
        for created, inside, outside in self.q(
                "SELECT d.created, d.inside, d.outside FROM detections d JOIN events e ON e.id=d.event_id "
                "WHERE e.camera=? AND d.created>? AND d.full<>''", (camera, since)):
            dets = []
            for text in (inside, outside):
                if text and text != "[]":
                    try:
                        dets += json.loads(text)
                    except ValueError:
                        pass
            out.append((created, dets))
        return out

    def looked_recently(self, camera: str, seconds: float = 600) -> int:
        return self.q("SELECT COUNT(*) FROM verdicts WHERE camera=? AND created>?",
                      (camera, time.time() - seconds))[0][0]

    # -- money
    def add_spend(self, model: str, purpose: str, usage, cost: float) -> None:
        self.insert("spend", created=time.time(), day=day_of(), model=model, purpose=purpose,
                    input_tokens=getattr(usage, "input_tokens", 0), output_tokens=getattr(usage, "output_tokens", 0),
                    cost=cost)

    def spent_today(self) -> float:
        return self.q("SELECT COALESCE(SUM(cost),0) FROM spend WHERE day=?", (day_of(),))[0][0]

    def last_change(self, camera: str, what: str) -> float | None:
        r = self.q("SELECT MAX(created) FROM changes WHERE camera=? AND what=? AND applied=1", (camera, what))
        return r[0][0]

    def weighed(self, episode_id: int) -> list[dict]:
        """The episode's first looks, each with what it weighs by the last word on it: the operator's second look (a
        first look it rejected weighs 0; so weighs the one a look stands under, `decided`), or a label (diane label):
        one that says `wrong` weighs the severity it names, else 0, unless it names another real kind. `nothing`: that
        word found nothing real; `word`: the label, when it is the last."""
        out = []
        for v in self.q("SELECT id, event_id, real, severity, stands_under FROM verdicts WHERE episode_id=? ORDER BY id",
                        (episode_id,)):
            inc = self.second_look(v["id"]) or (self.second_look(v["stands_under"]) if v["stands_under"] else None)
            lab = self.q("SELECT * FROM labels WHERE event_id=? ORDER BY created DESC, rowid DESC LIMIT 1",
                         (v["event_id"],)) if v["event_id"] else []
            lab = lab[0] if lab and (inc is None or lab[0]["created"] >= inc["created"]) else None
            sev = v["severity"] if inc is None else inc["severity"] if inc["confirmed"] else 0
            nothing = inc is not None and not inc["confirmed"]
            if lab is not None:
                thing = bool(lab["right"]) or lab["what"] in attention.KINDS
                sev = lab["severity"] if lab["severity"] is not None else sev if thing else 0
                nothing = not thing and not sev
            out.append({"id": v["id"], "real": bool(v["real"]), "severity": sev, "nothing": nothing, "word": lab})
        return out

    def episode_severity(self, episode_id: int) -> int | None:
        """The episode's severity by the last word on each of its looks (weighed)."""
        return max((w["severity"] or 0 for w in self.weighed(episode_id)), default=None)

    def refuted(self, episode_id: int):
        """The label that leaves nothing real of the episode: every look that said "real" was called wrong since, by
        a label or by the operator's second look, one label at least among them; else None."""
        real = [w for w in self.weighed(episode_id) if w["real"]]
        words = [w["word"] for w in real if w["word"] is not None]
        return words[-1] if words and all(w["nothing"] for w in real) else None

    def second_look(self, verdict_id: int):
        """The operator's second look at a first look, or None."""
        r = self.q("SELECT * FROM incidents WHERE verdict_id=? ORDER BY id DESC LIMIT 1", (verdict_id,))
        return r[0] if r else None

    def decided(self, camera: str, v, region: str | None, since: float):
        """The camera's last second look, when its answer holds for this first look too: the same pet, no more of
        them, at the same place, found to matter little a while ago. A cat asleep on a sofa brought the operator three
        second looks in 35 s; of the first site's 173 in eleven days 13 asked about a cat again within two hours, and
        each was answered as the one before. Fewer hold too: of two cats asleep on a sofa a look counts one (look
        14975). Not for what may be another one of its kind (a person, a wild animal, a vehicle), nor when this look
        is graver than that one was, or its observer unsure."""
        if v.what not in STANDS or v.escalate or v.severity >= 3:
            return None
        r = self.q("SELECT i.*, v.what, v.count, v.region, v.severity AS first FROM incidents i JOIN verdicts v ON "
                   "v.id=i.verdict_id WHERE i.camera=? ORDER BY i.id DESC LIMIT 1", (camera,))
        if not r or r[0]["created"] <= since or not r[0]["confirmed"] or r[0]["severity"] > 1 or r[0]["notify_now"]:
            return None
        here, there = parse_region(region), parse_region(r[0]["region"])
        same = r[0]["what"] == v.what and (v.count or 0) <= (r[0]["count"] or 0) and v.severity <= r[0]["first"]
        return r[0] if same and here and there and overlap(here, there) > 0 else None

    def last_review(self, camera: str) -> float | None:
        return self.q("SELECT MAX(created) FROM reviews WHERE camera=?", (camera,))[0][0]

    def verifies_last_hour(self, camera: str | None = None) -> int:
        if camera is None:
            return self.q("SELECT COUNT(*) FROM incidents WHERE created>?", (time.time() - 3600,))[0][0]
        return self.q("SELECT COUNT(*) FROM incidents WHERE camera=? AND created>?",
                      (camera, time.time() - 3600))[0][0]

    def spent_today_by(self, model: str) -> float:
        return self.q("SELECT COALESCE(SUM(cost), 0) FROM spend WHERE day=? AND model=?", (day_of(), model))[0][0]

    def spent_today_for(self, purposes: tuple[str, ...]) -> float:
        """Today's spend on these purposes (the operator's: verify, episode, review), whichever model answered."""
        marks = ",".join("?" for _ in purposes)
        return self.q(f"SELECT COALESCE(SUM(cost), 0) FROM spend WHERE day=? AND purpose IN ({marks})",
                      (day_of(), *purposes))[0][0]
