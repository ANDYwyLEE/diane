"""When the models cannot be reached: the internet is away, or this one destination is, or the service or the
subscription gives no answers for a while.

What is on the site goes on: Sara finds the motion, the local models look, the pictures and the clip are kept. Only
the observer's word is missing. Before 2026-12-21 a look whose question got no answer was an error and stayed one, and
each held its worker for up to three minutes, while Sara's memory of the minutes ran out behind it.

- A look whose question nobody answers (llm.AskError.later) is put by: the event is `waiting`, and what the observer
  would have been shown is kept in DATA/waiting/ID.json beside its pictures and its clip. From then on no look asks:
  each is put by as soon as the local models are done, so that its pictures are there while Sara still has them.
- Once a minute (TRY_S) the oldest look that waits is asked again. Nothing else tests the line: a probe of its own can
  reach a host whose answers never come, and the question itself is what has to get through.
- With the first answer the others follow in the order they happened, by the rules of the day itself (one look a
  minute inside a happening that goes on: Episodes, one of its own for the late ones, so that what happens now is not
  mixed with what happened then), and the happenings are closed into the day's report.
- Then one message tells it all: to the operator's agent as one item (what it says to people is its own), without one
  to the owner's channels, by their own rules. Nothing of it is told as if it were now.

The operator's agent mostly hangs on the same line: while it is away, `diane wait` hands on nothing (wake.held), and
what was said to it of moments that are over by then is passed over."""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from . import config, llm, media, notify, report, wake, words
from .detector import way_words
from .episodes import Episodes, plain_label
from .observer import describe, judge

log = logging.getLogger("diane")

TRY_S = 60.0              # the oldest waiting look is asked again this often
KEEP_S = 24 * 3600.0      # a look that waited for longer is not judged any more: its pictures stay, the row says so
TELL_S = 300.0            # an outage as long as this is told to the operator's agent even when nothing real happened
OBSERVER_WAIT_S = 45.0    # how long the observer is waited for, where the settings give no time of their own and the
                          # provider is Claude Code (its own limit is 3 minutes: in 5,308 answers at the first site
                          # the slowest took 20 s)
OWN_FAULT_TRIES = 3       # a look that got no answer this often while others did is given up as an error
LISTED = 30               # so many happenings are named in the item and the message, the weightiest first


class Away(llm.AskError):
    """Not asked: the observer gives no answer now."""
    later = True


class Outage:
    """The watcher's side of it, one for the observer's line. d: the Diane it belongs to."""

    def __init__(self, d):
        self.d = d
        self.lock = threading.Lock()
        self.since: float | None = None      # no answers since then; None: the line works
        self.began: float | None = None      # the outage that is being worked off (kept until it is told)
        self.back: float | None = None       # when the line came back
        self.why = ""
        self.next_try = 0.0
        self.answered = 0.0                  # when a look that waited was last answered
        self.tries: dict[int, list] = {}     # a look that waits -> [how often it got no answer, the first time]
        self.passed = 0                      # items for the operator's agent that were passed over
        self.late: Episodes | None = None    # the happenings of the looks that waited
        self.done = {"judged": 0, "counted": 0, "lost": 0, "over_budget": 0}

    @property
    def on(self) -> bool:
        return self.since is not None

    def covers(self, provider: str) -> bool:
        """Whether a model of this provider is reached over the line that the observer's questions take."""
        mine = getattr(self.d.observer, "provider", "")
        return provider == mine or {provider, mine} <= {"claude-code", "anthropic"}

    # -- the line
    def failed(self, why: str, since: float | None = None, spared: bool = False) -> None:
        """A question got no answer. since: when it was asked. spared: the subscription is not used up, only the
        observer stopped at its part of it (quota_stop): the operator's agent goes on, and hears that looks wait."""
        now = time.time()
        with self.lock:
            first, self.next_try = self.since is None, now + TRY_S
            if first:
                self.since, self.why = since or now, why
                self.began = self.began or self.since
        if first:
            log.warning("the observer gives no answer (%s): looks wait with their pictures; asked again every %.0f s",
                        why, TRY_S)
        if spared:
            if first and self.d.session is not None:
                self.d.session.submit(
                    f"[Diane] the observer gives no answer now ({why}): looks wait with their pictures from "
                    f"{time.strftime('%H:%M', time.localtime(self.since))} on, and I tell you of all of them in one "
                    f"when it answers. Until then you hear only of what the site's feeds and first words bring. "
                    f"Nothing is asked.")
        elif self.covers("claude-code"):             # what the operator's agent runs on, at most sites
            try:
                (config.DATA / wake.OUTAGE).write_text(json.dumps({"since": self.since}), encoding="utf-8")
            except OSError as e:
                log.warning("outage: %s", e)

    def worked(self, known: bool = True) -> None:
        """A question was answered (known), or none is left that waits."""
        if self.since is None:
            return
        with self.lock:
            since, self.since, self.back = self.since, None, time.time()
        if since is None:
            return
        if wake.held():
            self.passed += wake.pass_over(self.d.ledger, since, self.back)
        (config.DATA / wake.OUTAGE).unlink(missing_ok=True)
        if known:
            log.info("the observer answers again after %.0f min", (self.back - since) / 60)

    # -- a look put by
    @staticmethod
    def path(event: int) -> Path:
        return config.DATA / "waiting" / f"{event}.json"

    def put_by(self, cam: str, g: dict, lead: int, vis: dict, sheet, zoom) -> None:
        """The look waits: all that the observer would be shown, beside the pictures and the clip that are kept."""
        p = self.path(lead)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "camera": cam, "g": {**g, "found_by": sorted(g["found_by"])}, "text": vis["text"],
            "tracks_all": vis["tracks_all"], "lit": vis.get("lit"), "site_in": vis["site_in"], "sheet": str(sheet or ""),
            "zoom": str(zoom or "")}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        self.d._record(None, lead, vis, "waiting", keep_clip=True)
        self.d.ledger.update("events", lead, status="waiting", reason="the observer gave no answer")

    def waiting(self) -> list[dict]:
        return [dict(r) for r in self.d.ledger.q("SELECT * FROM events WHERE status='waiting' ORDER BY t_from, id")]

    # -- afterwards
    def run(self) -> None:
        """The thread: tries the line while it is away, and works off what waited."""
        rows = self.waiting()
        if rows:                                    # Diane stopped in the middle of one
            self.failed("looks were left waiting", rows[0]["received"])
            self.next_try = 0.0
        else:
            (config.DATA / wake.OUTAGE).unlink(missing_ok=True)
        while not self.d.stop.wait(5):
            try:
                if self.began is not None and time.time() >= (self.next_try if self.on else 0.0):
                    self.catch_up()
            except Exception as e:
                log.exception("outage: %s", e)
                self.next_try = time.time() + TRY_S

    def catch_up(self) -> None:
        rows = self.waiting()
        whole = {json.loads(r["raw"] or "{}").get("after_early") for r in rows} - {None}
        if self.on:                                  # the line is tried with the oldest; after some tries with another,
            rows.sort(key=lambda r: self.tries.get(r["id"], [0])[0] // OWN_FAULT_TRIES)      # it may be that look's own
            rows = rows[:1]
        elif not rows:
            return self.tell()
        self.late = self.late or Episodes(self.d.ledger, fresh=True)
        for r in rows:
            if self.d.stop.is_set():
                return
            if r["id"] in whole:                     # the early look of an event that waits as a whole too
                self.close(r, "merged", "its whole event waited too")
            elif time.time() - r["t_from"] > KEEP_S:
                self.close(r, "expired", "waited too long for the observer", "lost")
            elif not self.look(r):
                return                               # no answer: the next try
        if self.on and not self.waiting():           # nothing is left to ask: the next look tries the line
            self.worked(known=False)

    def close(self, r: dict, status: str, reason: str, count: str | None = None) -> None:
        self.d.ledger.update("events", r["id"], status=status, reason=reason)
        self.tries.pop(r["id"], None)
        self.path(r["id"]).unlink(missing_ok=True)
        if count:
            self.done[count] += 1

    def look(self, r: dict) -> bool:
        """One look that waited, judged now. False when there is still no answer."""
        d, cam = self.d, r["camera"]
        try:
            w = json.loads(self.path(r["id"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.close(r, "expired", "what it was to be judged by is gone", "lost")
            return True
        g, pc = {**w["g"], "found_by": set(w["g"]["found_by"])}, d.policy.camera(cam)
        vis = {"tracks_all": w["tracks_all"], "site_in": w["site_in"]}
        ep = self.late.current(cam, g["t_from"], pc)
        if ep and not json.loads(r["raw"] or "{}").get("after_early") and self.late.skip(ep, g["t_from"], vis, pc):
            self.late.roll(ep, g, vis)
            self.close(r, "episode", f"episode {ep['id']}", "counted")
            self.drop(r["id"])
            return True
        if d.over_budget():
            self.close(r, "over_budget", "", "over_budget")
            return True
        sheet, zoom = (Path(w[k]) if w[k] and Path(w[k]).exists() else None for k in ("sheet", "zoom"))
        content = describe(cam, d.info(cam), {**g, "going_on": False}, pc, sheet, zoom)
        content.insert(1, llm.text(w["text"]))
        content += way_words(w["tracks_all"], w.get("lit"))
        asked = time.time()
        try:
            v, reply = judge(d.observer, content)
        except Exception as e:
            if not getattr(e, "later", False) and d.stop.wait(0.5):      # cut by Diane's stop: it goes on waiting
                return False
            if not isinstance(e, llm.AskError):
                log.exception("a look that waited: %s", e)
                self.close(r, "error", str(e)[:300])
                return True
            d.ledger.add_spend(e.model or d.observer.name, "triage", e.usage, e.cost)
            t = self.tries.setdefault(r["id"], [0, asked])
            t[0] += 1
            if e.later and not (t[0] >= OWN_FAULT_TRIES and self.answered > t[1]):
                self.failed(str(e)[:160], asked, e.spared)
                return False
            self.close(r, "error", str(e)[:300])
            return True
        self.answered = time.time()
        self.worked()
        vid = d.verdict(cam, g, r["id"], v, reply, sheet, zoom,
                        unverified="judged after an outage" if v.real and v.severity >= 2 else None)
        d.ledger.link_look(r["id"], vid)
        self.late.add_look(cam, g, v, vis, vid, pc)
        self.close(r, "triaged", "judged after an outage", "judged")
        if not v.real:
            self.drop(r["id"])
        return True

    def drop(self, event: int) -> None:
        """The clip of a look that nobody will show (as Diane._record does at once)."""
        for x in self.d.ledger.q("SELECT id, clip FROM detections WHERE event_id=? AND clip IS NOT NULL", (event,)):
            media.drop_clip(x["clip"])
            self.d.ledger.update("detections", x["id"], clip=None)

    def happenings(self) -> list[dict]:
        """The late looks' episodes closed, plainly labelled, into the report; the real ones, as they happened."""
        real = []
        for ep in self.late.due(now=float("inf")) if self.late else []:
            label = plain_label(ep) if ep["looks"] > 1 else next(iter(ep["labels"]), "?")
            rep = (self.d.ledger.q("SELECT reason FROM verdicts WHERE id=?", (ep["first_verdict"],)) or [[""]])[0][0]
            kept = {}
            if ep["family"] == "real":
                try:
                    kept = media.keep(self.d.ledger, ep)
                except Exception as e:
                    log.warning("media ep%s: %s", ep["id"], e)
            self.late.close(ep, label, rep or "", ep["severity"], False, None, 0.0, "late")
            if ep["family"] != "real":
                continue
            self.d.ledger.update("episodes", ep["id"], media=json.dumps(kept))
            report.episode(ep, label, rep or "", ep["severity"], False, kept)
            real.append({**ep, "label": label, "report": rep or "", "kept": kept})
        for day in {time.strftime("%Y-%m-%d", time.localtime(e["t_start"])) for e in real}:
            report.gallery(self.d.ledger, day)
        return sorted(real, key=lambda e: e["t_start"])

    def tell(self) -> None:
        """All that waited is judged: one message about the whole of it."""
        d, a, b = self.d, self.began, self.back or time.time()
        done, self.done, passed, self.passed = self.done, dict.fromkeys(self.done, 0), self.passed, 0
        real, self.late = self.happenings(), None
        self.began = self.back = None
        self.tries.clear()
        site = d.ledger.q("SELECT COUNT(*) FROM site_events WHERE created BETWEEN ? AND ?", (a, b))[0][0]
        hm = lambda t: time.strftime("%H:%M", time.localtime(t))      # noqa: E731
        log.info("outage %s to %s worked off: %s; %d real happenings", hm(a), hm(b), done, len(real))
        if not real and b - a < TELL_S:
            return
        shown = sorted(sorted(real, key=lambda e: -e["severity"])[:LISTED], key=lambda e: e["t_start"])
        rows = "; ".join(f"{hm(e['t_start'])}~{hm(e['t_last'])} {e['camera']}: {e['label']} (severity {e['severity']}, "
                         f"episode {e['id']})" for e in shown)
        line = (f"[Diane] the observer could not be reached from {hm(a)} to {hm(b)} ({max(1, round((b - a) / 60))} min: "
                f"{self.why}). I went on watching and kept the pictures; {done['judged']} looks are judged now, "
                f"{done['counted']} counted into them" + (f", {done['lost']} lost" if done["lost"] else "")
                + (f", {done['over_budget']} over the budget" if done["over_budget"] else "") + ". "
                + (f"Real, {len(real)}: {rows}." if real else "Nothing real happened.")
                + (f" {site} site events came meanwhile (diane now)." if site else "")
                + (f" {passed} words to you about moments that are over were passed over." if passed else "")
                + " None of it is now. Nothing is asked: what of it people should hear, in one message, is yours.")
        if d.session is not None and d.session.submit(
                line, lambda: wake.outage_item(a, b, self.why, done, shown, len(real), site, passed, d.info), limit=None):
            return
        if not real:
            return
        top = max(shown, key=lambda e: e["severity"])
        texts = {}
        for lang in {ch.language for ch in d.notifier.channels} | {d.s.language}:
            head = words.w("outage", lang, a=hm(a), b=hm(b))
            texts[lang] = {"title": head, "text": head + "".join(
                f"\n{hm(e['t_start'])} {d.place(e['camera'])}: {e['label']}" for e in shown)}
        out = d.notifier.send(notify.Item(
            kind="episode", camera=top["camera"], **texts[d.s.language], texts=texts, said=True,
            severity=top["severity"], t_start=a, t_end=b, what=sorted({w for e in shown for w in d.what_of(e["id"])}),
            picture=top["kept"].get("picture"), ref={"episode": top["id"], "camera": top["camera"]}))
        log.info("outage told: %s", out)
