"""When Diane herself stood still: the machine froze or lost its power, the watcher was stopped or hung.

An outage (src/diane/outage.py) is the models being away while Diane goes on. Here Diane was away: on 2026-12-22 a
fault of the kernel at the first site hung the thread that closes the happenings and the way to the operator's agent
for half an hour, then the machine was started again. Looks had gone on for most of that time, but a car that came in
at the gate was told to nobody, neither then nor after the start.

- The closer's thread says every round (20 s) that it lives: DATA/alive.json. A start that finds that word older than
  STOOD_S knows from when to when nothing was closed or told.
- What Sara wrote of that time and Diane never took is taken now (missed). An event whose pictures a camera still
  holds is looked at like any other; one whose pictures are gone (Sara's memory ends with the camera's process) is
  entered as `expired` and counted.
- When those looks are done, the happenings that are over are closed into the report, and one message tells it all:
  to the operator's agent as one item (what it says to people is its own), without one to the owner's channels, by
  their own rules. Nothing of it is told as if it were now, and no first word goes out for a moment of that time."""
from __future__ import annotations

import json
import logging
import threading
import time

from . import config, notify, outage, sara, wake, words

log = logging.getLogger("diane")

ALIVE = "alive.json"      # in DATA: {"t": when the closer's thread last finished a round}
STOOD_S = 120.0           # an ordinary restart takes seconds, and nothing is said of it
SETTLE_S = 300.0          # the looks at what was missed are waited for this long, then what is there is told
SLACK_S = 60.0            # Sara is asked from this much before the last word of life: a round's length and more


class Standstill:
    """The watcher's side of it. d: the Diane it belongs to. since is None when Diane did not stand still."""

    def __init__(self, d, now: float | None = None):
        self.d = d
        self.until = time.time() if now is None else now
        self.since: float | None = None
        self.events: list[int] = []           # the rows of what was missed or left waiting
        self.asked = threading.Event()        # Sara has been asked what was missed
        try:
            last = float(json.loads((config.DATA / ALIVE).read_text(encoding="utf-8"))["t"])
        except (OSError, ValueError, KeyError, TypeError):
            return                            # the first start, or the first with this code
        if self.until - last >= STOOD_S:
            self.since = last
            self.events = [r["id"] for r in d.ledger.q("SELECT id FROM events WHERE status='queued'")]

    @property
    def on(self) -> bool:
        """Whether something of a standstill is still to be told."""
        return self.since is not None

    def covers(self, t: float | None) -> bool:
        return self.on and t is not None and self.since - SLACK_S <= t < self.until

    @staticmethod
    def alive(now: float | None = None) -> None:
        tmp = config.DATA / (ALIVE + ".tmp")
        tmp.write_text(json.dumps({"t": time.time() if now is None else now}), encoding="utf-8")
        tmp.replace(config.DATA / ALIVE)

    def missed(self) -> None:
        """What Sara wrote while nobody took it: into the waiting lists where a camera may still hold the pictures.
        Sara answers from her files, also for a camera that does not run. A thread of its own: after a boot she may
        be slow, and what happens now does not wait for it."""
        try:
            if self.on:
                self._missed()
        except Exception as e:
            log.warning("after the standstill: %s", e)
        finally:
            self.asked.set()

    def _missed(self) -> None:
        d, taken, gone = self.d, 0, 0
        oldest = time.time() - d.s.sara_recent_minutes * 60
        try:
            cams = [c for c in sara.cameras() if d.watched(c)]
        except Exception as e:
            log.warning("after the standstill: Sara's cameras: %s", str(e)[:160])
            cams = []
        for cam in cams:
            try:
                found = sara.events(cam, self.since - SLACK_S, self.until)
            except Exception as e:
                if getattr(e, "code", "") == "not_recorded":        # a camera that is off and keeps no event files
                    continue
                log.warning("after the standstill: %s: %s", cam, str(e)[:160])
                continue
            for ev in found:
                a, b = ((ev.get(k) or {}).get("t") for k in ("from", "to"))
                if ev.get("state") != "end" or a is None or b is None or b >= self.until or d.ledger.q(
                        "SELECT 1 FROM events WHERE camera=? AND kind='motion' AND ABS(t_from-?)<0.05 AND t_to>=?-1 "
                        "LIMIT 1", (cam, a, b)):
                    continue
                if b >= oldest:
                    eid = d.queue(cam, ev, 0)
                    taken += eid is not None
                else:
                    eid = d.ledger.add_event(cam, ev, "expired", "Diane stood still, and its pictures are gone")
                    gone += 1
                if eid is not None:
                    self.events.append(eid)
        log.info("Diane stood still from %s to %s: %d missed events are looked at now, %d are too old",
                 _hm(self.since), _hm(self.until), taken, gone)

    def settled(self, now: float | None = None) -> bool:
        """Whether the looks at what was missed are done (or have been waited for long enough)."""
        now = time.time() if now is None else now
        return now - self.until > SETTLE_S or (self.asked.is_set() and not any(
            r["status"] == "queued" for r in self._rows()))

    def _rows(self) -> list:
        out = []
        for i in range(0, len(self.events), 500):
            part = self.events[i:i + 500]
            out += self.d.ledger.q(f"SELECT id, camera, t_from, status, group_id FROM events WHERE id IN "
                                   f"({','.join('?' * len(part))}) ORDER BY t_from", tuple(part))
        return out

    def tell(self, over: list[dict]) -> None:
        """over: the episodes that are over by now, each closed without a word (Diane.tell, late). One message."""
        d, a, b = self.d, self.since, self.until
        rows = self._rows()
        expired = {r["id"] for r in rows if r["status"] == "expired"}
        lost = [r for r in rows if r["id"] in expired or r["group_id"] in expired]
        self.since = None                                   # from here on everything is told as ever
        real = []
        for ep in over:
            try:
                e = d.tell(ep, late=True)
            except Exception as err:
                log.exception("episode %s: %s", ep["id"], err)
                continue
            if e is not None:
                real.append(e)
        site = [dict(r) for r in d.ledger.q("SELECT id, feed, t, camera, what, moment, text FROM site_events "
                                            "WHERE told=0 AND t BETWEEN ? AND ? ORDER BY t", (a, b))]
        log.info("the standstill %s to %s worked off: %d real happenings, %d site events nobody was given, %d events "
                 "without pictures", _hm(a), _hm(b), len(real), len(site), len(lost))
        if not (real or site or lost) and b - a < outage.TELL_S:
            return
        shown = sorted(sorted(real, key=lambda e: -e["severity"])[:outage.LISTED], key=lambda e: e["t_start"])
        cams = sorted({r["camera"] for r in lost})
        line = (f"[Diane] I stood still from {_hm(a)} to {_hm(b)} ({max(1, round((b - a) / 60))} min: the machine or "
                "the watcher), and in that time little or nothing reached you. "
                + ("Real, " + f"{len(real)}: " + "; ".join(
                    f"{_hm(e['t_start'])}~{_hm(e['t_last'])} {e['camera']}: {e['label']} (severity {e['severity']}, "
                    f"episode {e['id']})" for e in shown) + "." if real else "No real happening ended in it.")
                + (f" From the site's feeds, {len(site)}: " + "; ".join(
                    f"{_hm(r['t'])} {r['camera']}: {r['text']}" for r in site[-outage.LISTED:]) + "." if site else "")
                + (f" {len(lost)} events could not be looked at any more, their pictures are gone ({', '.join(cams)})."
                   if lost else "")
                + " None of it is now. Nothing is asked: what of it people should hear, in one message, is yours.")
        if d.session is not None and d.session.submit(
                line, lambda: wake.standstill_item(a, b, shown, len(real), site[-outage.LISTED:], len(site), lost,
                                                   d.info), limit=None):
            for r in site:
                d.ledger.update("site_events", r["id"], told=1)
            return
        if not real:
            return
        top = max(shown, key=lambda e: e["severity"])
        texts = {}
        for lang in {ch.language for ch in d.notifier.channels} | {d.s.language}:
            head = words.w("standstill", lang, a=_hm(a), b=_hm(b))
            texts[lang] = {"title": head, "text": head + "".join(
                f"\n{_hm(e['t_start'])} {d.place(e['camera'])}: {e['label']}" for e in shown)}
        out = d.notifier.send(notify.Item(
            kind="episode", camera=top["camera"], **texts[d.s.language], texts=texts, said=True,
            severity=top["severity"], t_start=a, t_end=b, what=sorted({w for e in shown for w in d.what_of(e["id"])}),
            picture=top["kept"].get("picture"), ref={"episode": top["id"], "camera": top["camera"]}))
        log.info("the standstill told: %s", out)


def _hm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))
