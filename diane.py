#!/usr/bin/env python3
"""Diane: the monitoring assistant on Sara.

  diane run [--dry]               the standing loop (diane.service); --dry: pictures, detector and ledger, no model
  diane status                    today: events, what was looked at, verdicts, incidents, money
  diane review CAMERA             the supervisor's review of one camera now
  diane morning [--from WHEN]     the summary of the night (default: since 19:00 yesterday)
  diane last [N]                  the newest verdicts
  diane label VERDICT right|wrong [--what WHAT] [--severity N] [--text TEXT]   the owner's word on a verdict
  diane policy [CAMERA]           the policy now
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))

from diane import config  # noqa: E402
from diane.ledger import Ledger, day_of  # noqa: E402
from diane.policy import Policy  # noqa: E402


def cmd_status(a) -> None:
    led = Ledger()
    t0 = time.mktime(time.strptime(day_of(), "%Y-%m-%d"))
    rows = led.q("SELECT status, COUNT(*) n FROM events WHERE received>? GROUP BY status", (t0,))
    print("events today:", {r["status"]: r["n"] for r in rows})
    rows = led.q("SELECT camera, COUNT(*) n, SUM(real) r FROM verdicts WHERE created>? GROUP BY camera ORDER BY n DESC", (t0,))
    for r in rows:
        print(f"  {r['camera']:<20} looked {r['n']:>4}  real {r['r'] or 0:>4}")
    n = led.q("SELECT COUNT(*) FROM incidents WHERE created>?", (t0,))[0][0]
    print(f"incidents today: {n}; spent today ${led.spent_today():.4f} of ${config.Settings.load().budget_usd_per_day:.2f}")


def cmd_last(a) -> None:
    led = Ledger()
    for v in reversed(led.q("SELECT * FROM verdicts ORDER BY id DESC LIMIT ?", (a.n,))):
        print(f"{v['id']:>6} {time.strftime('%m-%d %H:%M:%S', time.localtime(v['t_from']))} {v['camera']:<18} "
              f"{'REAL ' if v['real'] else 'false'} s{v['severity']} c{v['confidence']:.2f} {v['what']:<16} "
              f"{v['label']} | {v['reason']}")


def cmd_label(a) -> None:
    led = Ledger()
    v = led.q("SELECT event_id FROM verdicts WHERE id=?", (a.verdict,))
    if not v:
        sys.exit(f"no verdict {a.verdict}")
    led.insert("labels", event_id=v[0][0], created=time.time(), by="owner", right=int(a.word == "right"),
               what=a.what, severity=a.severity, text=a.text)
    print("noted")


def cmd_policy(a) -> None:
    p = Policy.load()
    if a.camera:
        print(json.dumps(p.camera(a.camera), indent=2, ensure_ascii=False))
    else:
        print(json.dumps(p.data, indent=2, ensure_ascii=False))


def cmd_morning(a) -> None:
    from diane import report
    led = Ledger()
    if a.since:
        t_from = float(a.since)
    else:
        lt = time.localtime()
        t_from = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 19, 0, 0, 0, 0, -1)) - 86400
    print(report.morning(led, t_from, time.time()))


def cmd_review(a) -> None:
    from diane.watch import Diane
    d = Diane()
    out = d.review(a.camera)
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_note(a) -> None:
    from diane.policy import owner_all, owner_set
    if a.text or a.clear:
        owner_set(a.camera, " ".join(a.text) if a.text else None, a.clear)
    for cam, notes in sorted(owner_all().items()):
        if a.camera in (cam, None):
            for i, n in enumerate(notes, 1):
                print(f"{cam} {i}. {n['since']}: {n['text']}")


def cmd_run(a) -> None:
    from diane.watch import Diane
    Diane(dry=a.dry).run()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%m-%d %H:%M:%S")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser(prog="diane", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run"); p.add_argument("--dry", action="store_true"); p.set_defaults(f=cmd_run)
    sub.add_parser("status").set_defaults(f=cmd_status)
    p = sub.add_parser("review"); p.add_argument("camera"); p.set_defaults(f=cmd_review)
    p = sub.add_parser("morning"); p.add_argument("--since"); p.set_defaults(f=cmd_morning)
    p = sub.add_parser("last"); p.add_argument("n", nargs="?", type=int, default=20); p.set_defaults(f=cmd_last)
    p = sub.add_parser("label"); p.add_argument("verdict", type=int); p.add_argument("word", choices=["right", "wrong"])
    p.add_argument("--what"); p.add_argument("--severity", type=int); p.add_argument("--text"); p.set_defaults(f=cmd_label)
    p = sub.add_parser("note", help="the owner's facts about a camera (* for all); --clear N removes one")
    p.add_argument("camera"); p.add_argument("text", nargs="*"); p.add_argument("--clear", type=int)
    p.set_defaults(f=cmd_note)
    p = sub.add_parser("policy"); p.add_argument("camera", nargs="?"); p.set_defaults(f=cmd_policy)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
