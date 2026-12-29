"""Diane: the monitoring assistant on Sara.

  diane run [--dry]               the standing loop (diane.service); --dry: pictures, detector and ledger, no model
  diane status [--json]           today: events, what was looked at, verdicts, incidents, money
  diane review CAMERA             the operator's review of one camera now
  diane morning [--since WHEN]    the summary of the night (default: since 19:00 yesterday)
  diane morning --say "..." [--picture P] [--to CHANNEL]    today's morning summary in the operator's words
  diane end EPISODE --send [--say "..."] | --drop --why "..."    whether an episode's end goes to people
  diane last [N] [--camera C] [--since WHEN] [--real] [--json]   the newest verdicts
  diane episodes [--day DAY | --since WHEN] [--camera C] [--min-severity N] [--family real|false] [--limit N]
                                  [--json]   what happened, one episode per happening (default: today)
  diane episode N [--json]        one episode: its fields, its looks, its picture
  diane label VERDICT right|wrong [--what WHAT] [--severity N] [--text TEXT]   the owner's word on a verdict
  diane policy [CAMERA] [--json]  the policy now (--json: with the owner's notes; all cameras in short)
  diane note CAMERA [TEXT...] [--until WHEN]   the owner's facts about a camera (* for all); --until HH:MM (the next
                                  time the clock shows it), "2026-12-31 02:00" or 3h: it ends by itself then;
                                  --clear N removes one
  diane keep EPISODE... | --day DAY   make (again) a real episode's picture, clip and timelapse; the day's gallery
  diane gallery [DAY]             the day's page of real episodes (DATA/reports/DAY.html)
  diane notify-test               a test message on every channel of [notify]
  diane send [--channel NAME | --person HANDLE] TEXT [--picture P] [--video V]   a message now: on every
                                  automatic channel, the one named (also one with auto = false), or to a person of
                                  [chat] people_file in private (they must have pressed Start on the bot once)
  diane ask TEXT [--owner] [--picture P]   what Diane would answer in the chat (calls the chat model; prints the
                                  answer and the files it would send)
  diane now [--minutes N] [--json]   the situation: what goes on at every camera, what ended lately, what usually
                                  begins about now, what the operator hears
  diane hear [CAMERA[,..]|*] [--what KINDS] [--end|--only-end] [--back SPAN] [--every SPAN]
             [--follow always|changes|never] [--for SPAN|--until HH:MM] [--from HH:MM] [--why TEXT] | --drop N
                                  the operator's own rules on what reaches it (alone: the list); diane quiet CAMERA
                                  [--for SPAN] holds back and counts; diane expect CAMERA --within SPAN tells when
                                  it happened and when it did not; diane remind CAMERA --in SPAN|--at HH:MM
                                  [--what person] [--always] tells then whether somebody is there
  diane states [add|is|now|place|tell|forget|remove ...]   things that are in one of a few states, read in a camera's
                                  picture once a minute: a door open or shut (alone: each with its state now)
  diane speak [SPEAKER TEXT] [--language L] [--file F]   words said aloud through a loudspeaker of [speech.speakers]
                                  (alone: which there are, and what was said lately; --file: only the sound file)
  diane site [NAME ARGS...]       this site's own tools and feeds (a folder outside the repository: [site]
                                  tools): the list, or one of the tools run
  diane telegram-setup [--wait S] after writing to your bot once (or while waiting S s for it): saves the chat
                                  id (never shown) for [notify]
  diane prune                     deletes pictures and media older than the settings keep
  diane service install|status|remove   the watcher as a service that starts by itself (systemd, launchd, Task Scheduler)
  diane operator setup [--form console|hosted|listen|wake] [--remote-control NAME] [--dry-run] | status
                       the operator's form set up in one step and checked (default: this system's form)
  diane session start|stop|status|screen|send TEXT|deny   Diane's session: one lasting Claude Code session that takes
                                  the second looks and the chat (src/diane/session.py; `session run` is its host, for
                                  a service)
  diane mcp                       the read-only tools of an MCP server on standard input and output, for the
                                  owner's own AI agent (an app starts it: diane mcp --help)
  diane rules [--json] | case LOOK | decide LOOK ... | say --to WHO TEXT | dev TEXT   the session's commands: the rules of a
                                  second look, its case, its answer, a message, a word to Diane's developer
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import re
import sys
import time
from pathlib import Path

from diane import config
from diane.commands import DECIDE_SYNTAX
from diane.ledger import Ledger, day_of
from diane.policy import Policy


def _print_json(reply: dict) -> None:
    """A reply of read.py on one line; the exit code says whether it was answered (2: the question was wrong)."""
    print(json.dumps(reply, ensure_ascii=False))
    if not reply.get("ok"):
        sys.exit(2 if reply.get("error") == "bad_parameter" else 1)


def cmd_status(a) -> None:
    if a.json:
        from diane import read
        return _print_json(read.status())
    led = Ledger()
    t0 = time.mktime(time.strptime(day_of(), "%Y-%m-%d"))
    rows = led.q("SELECT status, COUNT(*) n FROM events WHERE received>? GROUP BY status", (t0,))
    named = {"episode": "counted (an episode goes on)", "triaged": "looked at", "dry": "dry run", "queued": "waiting",
             "dropped": "dropped by the free filter", "error": "failed",
             "waiting": "waiting for the observer (no connection)",
             "same": "looked at again while going on: nothing new"}
    print("events today:", {named.get(r["status"], r["status"]): r["n"] for r in rows})
    rows = led.q("SELECT camera, COUNT(*) n, SUM(real) r FROM verdicts WHERE created>? GROUP BY camera ORDER BY n DESC", (t0,))
    for r in rows:
        print(f"  {r['camera']:<20} looked {r['n']:>4}  real {r['r'] or 0:>4}")
    n = led.q("SELECT COUNT(*) FROM incidents WHERE created>?", (t0,))[0][0]
    print(f"incidents today: {n}; spent today ${led.spent_today():.4f} of ${config.current().budget_usd_per_day:.2f}")
    s = config.current()
    print("watched:", s.watching() + (f"; skipped: {', '.join(s.skip)}" if s.skip else ""))
    try:
        q = json.loads((config.DATA / "quota.json").read_text(encoding="utf-8"))
        print(f"Claude subscription (claude-code roles): fullest window {100 * (q.get('used') or 0):.0f}% as of "
              f"{time.strftime('%H:%M', time.localtime(q['at']))}; {q['calls']} questions since Diane started, "
              f"${q['list_usd']:.2f} at API list prices (not billed)")
    except (OSError, ValueError, KeyError):
        pass


def cmd_last(a) -> None:
    from diane import read
    if a.json:
        return _print_json(read.looks(a.camera, a.since, a.real, a.n))
    led = Ledger()
    where, args = [], []
    if a.camera:
        where.append("camera=?"); args.append(a.camera)
    if a.since:
        try:
            where.append("t_from>=?"); args.append(read.when(a.since))
        except read.Failed as f:
            sys.exit(f.reply["message"])
    if a.real:
        where.append("real=1")
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    for v in reversed(led.q(f"SELECT * FROM verdicts{cond} ORDER BY id DESC LIMIT ?", (*args, a.n))):
        print(f"{v['id']:>6} {time.strftime('%m-%d %H:%M:%S', time.localtime(v['t_from']))} {v['camera']:<18} "
              f"{'REAL ' if v['real'] else 'false'} s{v['severity']} c{v['confidence']:.2f} {v['what']:<16} "
              f"{v['label']} | {v['reason']}")


def cmd_sent(a) -> None:
    """What people read from Diane, word for word."""
    from diane import read
    reply = read.sent(a.n, a.since)
    if a.json or not reply["ok"]:
        return _print_json(reply) if a.json else sys.exit(reply["message"])
    for m in reply["sent"]:
        about = " ".join(x for x in (m["kind"], m["camera"], *(f"ep{e}" for e in m["episodes"])) if x)
        print(f"{m['at']['time'][5:16]} {m['channel'] or '?'}{f' ({about})' if about else ''}: {m['text']}")


def cmd_label(a) -> None:
    led = Ledger()
    v = led.q("SELECT event_id, episode_id FROM verdicts WHERE id=?", (a.verdict,))
    if not v:
        sys.exit(f"no verdict {a.verdict}")
    led.insert("labels", event_id=v[0][0], created=time.time(), by="owner", right=int(a.word == "right"),
               what=a.what, severity=a.severity, text=a.text)
    from diane.episodes import labelled
    eid = int(v[0]["episode_id"] or 0)
    became = labelled(led, eid)
    if became == "false":
        from diane import report
        t = led.q("SELECT t_start FROM episodes WHERE id=?", (eid,))[0][0]
        report.gallery(led, time.strftime("%Y-%m-%d", time.localtime(t)))
    print("noted" + {"false": f"; nothing real of episode {eid} stands: it is a false cause now",
                     "open": f"; nothing real of episode {eid} stands so far: it closes as a false cause unless a "
                             "later look finds something"}.get(became, ""))


def cmd_policy(a) -> None:
    if a.json:
        from diane import read
        return _print_json(read.policy(a.camera))
    p = Policy.load()
    if a.camera:
        print(json.dumps(p.camera(a.camera), indent=2, ensure_ascii=False))
    else:
        print(json.dumps(p.data, indent=2, ensure_ascii=False))


def _span(e: dict) -> str:
    a, b = e["start"], e["last"]
    if not a:
        return "?"
    same = b and a["time"][:10] == b["time"][:10]
    return f"{a['time'][5:16]}~{(b['time'][11:16] if same else b['time'][5:16]) if b else '?'}"


def cmd_episodes(a) -> None:
    from diane import read
    reply = read.episodes(a.day, a.since, a.camera, a.min_severity, a.family, a.limit)
    if a.json or not reply.get("ok"):
        return _print_json(reply) if a.json else sys.exit(reply["message"])
    for e in reply["episodes"]:
        marks = [e["family"], f"s{e['severity']}", f"{e['events']} events", f"{e['looks']} looks"]
        marks += [e["status"]] if e["status"] != "closed" else []
        marks += ["verified"] if e["verified"] else []
        label = e["label"] or next(iter(e["labels"]), "") or "?"
        print(f"ep{e['id']:<6} {_span(e)} {e['camera']:<18} {' '.join(marks):<34} {label}"
              + (f" | {e['report']}" if e["report"] else ""))
    for n in reply.get("notes") or []:
        print(n)
    if not reply["episodes"] and not reply.get("notes"):
        print("no episode began " + (f"on {reply['day']}" if reply["day"] else f"since {reply['from']['time']}"))


def cmd_episode(a) -> None:
    from diane import read
    reply = read.episode(a.id)
    if a.json or not reply.get("ok"):
        return _print_json(reply) if a.json else sys.exit(reply["message"])
    e = reply["episode"]
    print(f"ep{e['id']} {e['camera']} {e['family']} {e['status']}{' verified' if e['verified'] else ''}: "
          f"{_span(e)} ({e['seconds']:.0f} s), {e['events']} events, {e['looks']} looks, severity {e['severity']}"
          + (f", up to {e['max_count']}" if e["max_count"] else ""))
    print(f"label: {e['label'] or '?'}; first looks: " + ", ".join(f"{k} {n}" for k, n in e["labels"].items()))
    if e["seen"]:
        print("the local models saw: " + ", ".join(e["seen"]))
    for name in ("report", "message"):
        if e.get(name):
            print(f"{name}: {e[name]}")
    for name, path in e["files"].items():
        print(f"{name}: {path}")
    if e.get("files_gone"):
        print("gone from the disk: " + ", ".join(e["files_gone"]))
    print(f"looks ({reply['looks_found']}):")
    for v in reply["looks"]:
        s2 = v["second_look"]
        conf = f"c{v['confidence']:.2f}" if v["confidence"] is not None else "c?"
        print(f"{v['id']:>6} {v['from']['time'][5:19] if v['from'] else '?':<14} {'REAL ' if v['real'] else 'false'} "
              f"s{v['severity']} {conf} {v['label']}"
              + (f" | second look: {'confirmed' if s2['confirmed'] else 'rejected'} s{s2['severity']} {s2['label']}"
                 if s2 else "")
              + (f" | labelled {'right' if v['labelled']['right'] else 'wrong'}: "
                 + (v["labelled"]["text"] or v["labelled"]["what"] or "") if v.get("labelled") else ""))
    for n in reply.get("notes") or []:
        print(n)
    print(f"picture: {reply['picture'] or '(none on the disk)'}")


def _write_morning(a) -> None:
    """The operator's own words for today's morning summary, sent at its time in the digest's place."""
    from diane import notify
    s = config.current()
    n = notify.Notifier({"quiet_hours": s.quiet_hours, **s.notify}, config.DATA, s.language)
    if not n.through_operator:
        sys.exit("[notify] through_operator is off: the automatic summary would go beside yours (diane say --free sends a "
                 "word now)")
    names = [ch.name for ch in n.channels if ch.auto]
    if a.to:
        names = [x for x in names if x == a.to] or sys.exit(f"no channel {a.to} that takes announcements")
    text, now = a.say.strip(), time.time()
    if not text:
        sys.exit("morning --say: the text is empty")
    for p in a.picture or []:
        if not Path(p).expanduser().is_file():
            sys.exit(f"no picture {p}")
    for name in names:
        if not n.summary_open(name, now):
            sys.exit(f"too late: today's summary on {name} is on its way or went (diane sent shows it); a word now: "
                     f"diane say --free --to {name} ...")
    for name in names:
        n.write_morning(name, text, [str(Path(p).expanduser().resolve()) for p in a.picture or []], now)
    print(f"kept: it goes to {', '.join(names)} at {time.strftime('%H:%M', time.localtime(n.digest_time(now)))}, and the "
          f"automatic summary does not; written again before then, the new text goes")


def cmd_end(a) -> None:
    """The operator's word on an episode's end that would go to people now ([notify] through_operator)."""
    from diane import asks
    led = Ledger()
    r = asks.by_key(led, asks.key_end(a.episode))
    if r is None:
        sys.exit(f"no end of episode {a.episode} waits (diane pending shows what is open)")
    if not a.send and not (a.why or "").strip():
        sys.exit("end --drop: say why in one line (--why)")
    token = asks.claim(led, r["id"], "operator")
    if token is None:
        print(asks.refuse(led, r["id"], {"command": "end", "send": a.send, "text": a.say, "why": a.why}), file=sys.stderr)
        sys.exit(asks.EXIT_ALREADY)
    asks.finish(led, r["id"], token, "the operator", {
        "what": (f"it goes: «{a.say[:200]}»" if a.say else "it goes as written") if a.send else f"not sent: {a.why}",
        "send": a.send, "text": (a.say or "").strip() or None, "why": a.why})
    print(f"the end of episode {a.episode} " + ("goes to people now" if a.send else "is not sent; it stays in the ledger"))


def cmd_morning(a) -> None:
    if a.say is not None:
        return _write_morning(a)
    from diane import read, report
    led = Ledger()
    if a.since:
        t_from = read.when(a.since)
    else:
        lt = time.localtime()
        t_from = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 19, 0, 0, 0, 0, -1)) - 86400
    print(report.morning(led, t_from, time.time()))


def cmd_review(a) -> None:
    from diane.watch import Diane, no_model
    if no_model(config.current().operator):
        sys.exit('diane review needs an operator model, and none is set: [models.operator] has provider "none" '
                 '(give it a provider and a model: docs/INSTALL.md, section 4)')
    d = Diane()
    out = d.review(a.camera)
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_note(a) -> None:
    from diane import attention
    from diane.policy import owner_all, owner_over, owner_set
    until = None
    if a.until:
        if not a.text:
            sys.exit('--until goes with a new note: diane note CAMERA "fact" --until 12:00')
        try:
            until = attention.moment(a.until)
        except ValueError:
            sys.exit(f'--until is HH:MM (the next time the clock shows it), "YYYY-MM-DD HH:MM", or a span from now '
                     f"like 3h; not {a.until!r}")
        if until <= time.time():
            sys.exit(f"--until {a.until}: that moment is over")
    if a.text or a.clear:
        owner_set(a.camera, " ".join(a.text) if a.text else None, a.clear, until)
    for cam, notes in sorted(owner_all().items()):
        if a.camera in (cam, None):
            for i, n in enumerate(notes, 1):
                end = f" ({'over since' if owner_over(n) else 'until'} {n['until']})" if n.get("until") else ""
                print(f"{cam} {i}. {n['since']}: {n['text']}{end}")


def cmd_keep(a) -> None:
    """A real episode's keepsake, made again (or for the first time, for episodes told before Diane kept them):
    the representative look gets a best picture from its clip when it has none."""
    from diane import media, report
    from diane.detector import Vision
    led = Ledger()
    if a.day:
        t0 = time.mktime(time.strptime(a.day, "%Y-%m-%d"))
        ids = [r[0] for r in led.q("SELECT id FROM episodes WHERE family='real' AND status='closed' AND t_start "
                                   "BETWEEN ? AND ? ORDER BY t_start", (t0, t0 + 86400))]
    else:
        ids = a.episodes
    vision = Vision()
    days = set()
    try:
        for eid in ids:
            ep = dict(led.q("SELECT * FROM episodes WHERE id=?", (eid,))[0])
            for lk in media.looks(led, eid):            # clips of looks recorded before the ledger kept their path
                det = led.q("SELECT id, full FROM detections WHERE verdict_id=?", (lk["id"],))
                if det and not lk["clip"] and det[0]["full"]:
                    clip = Path(det[0]["full"]).with_name(Path(det[0]["full"]).name.replace("-full.jpg", "-clip.mp4"))
                    if clip.exists():
                        led.update("detections", det[0]["id"], clip=str(clip))
            lk = media.choose(media.looks(led, eid))
            if lk and not lk["best"] and lk["clip"] and vision.enabled:
                det = led.q("SELECT id FROM detections WHERE verdict_id=?", (lk["id"],))
                for model in ("general", "open"):
                    from diane.detector import default_vocab
                    r = vision.track(Path(lk["clip"]), model, default_vocab() if model == "open" else None,
                                     best_image=Path(lk["clip"]).with_name(Path(lk["clip"]).stem.replace("-clip", "") + f"-best-{model[0]}.jpg"))
                    if r.get("best"):
                        led.update("detections", det[0]["id"], best=json.dumps(r["best"]))
                        break
            kept = media.keep(led, ep, sheet=ep.get("sheet"))
            led.update("episodes", eid, media=json.dumps(kept))
            days.add(time.strftime("%Y-%m-%d", time.localtime(ep["t_start"])))
            print(f"ep{eid} {ep['camera']} {ep['label']}: {', '.join(k for k in kept if k != 'look') or 'nothing'}")
    finally:
        vision.close()
    for day in sorted(days):
        print(report.gallery(led, day))


def cmd_gallery(a) -> None:
    from diane import report
    print(report.gallery(Ledger(), a.day))


def cmd_notify_test(a) -> None:
    from diane import notify
    s = config.current()
    n = notify.Notifier({"quiet_hours": s.quiet_hours, **s.notify}, config.DATA, s.language)
    print(n.test() or "no channel in [notify] (see examples/diane.example.toml)")


def cmd_send(a) -> None:
    from diane import notify
    s = config.current()
    n = notify.Notifier({"quiet_hours": s.quiet_hours, **s.notify}, config.DATA, s.language)
    text = " ".join(a.text)
    title, _, rest = text.partition("\n")
    item = notify.Item(kind="message", camera="", title=title, text=rest.strip(), t_start=time.time(),
                       picture=a.picture, video=a.video, urgent=True)
    if a.person:
        uid = next((u for u, p in config.people().items() if p["handle"] == a.person), None)
        tg = next((c for c in n.channels if isinstance(c, notify.TelegramChannel)), None)
        if not uid or not tg:
            sys.exit(f"no {'person ' + a.person + ' in [chat] people_file' if not uid else 'Telegram channel'}")
        ch = notify.TelegramChannel("person", {**tg.cfg, "chat_id": uid, "chat_id_file": None}, s.lang)
        n.channels.append(ch)
        print({a.person: n.send_to("person", item)})
    elif a.channel:
        print({a.channel: n.send_to(a.channel, item)})
    else:
        print(n.send(item) or "no channel in [notify]")


def cmd_ask(a) -> None:
    from diane import chat, llm
    from diane.detector import Vision
    from diane.watch import no_model
    s = config.current()
    if no_model(s.chat_role):
        sys.exit("diane ask needs a chat model, and none is set: " + ('[models.chat] has provider "none"' if s.chat_model
                 else '[models.chat] is not set and [models.operator] has provider "none"') +
                 " (give [models.chat] a provider and a model: docs/INSTALL.md, section 4)")
    asker = chat.Asker(Ledger(), llm.Model(s.chat_role), Vision(), translator=llm.Model(s.observer))
    try:
        out = asker.answer(chat.Question(chat="cli", text=" ".join(a.text), owner=a.owner, pictures=a.picture or []))
    except llm.AskError as e:               # not signed in, no key, the provider down: its words in one line
        sys.exit(f"diane ask: the chat's model gave no answer: {e}")
    print(out.text)
    for path, cap, _ in out.photos + out.videos:
        print(f"  {cap}: {path}")
    print(f"  (${out.cost:.4f})")


def cmd_telegram_setup(a) -> None:
    """Finds the chat that wrote to the bot and writes its id where the channel reads it, without showing it: a
    person's chat is the owner's (the channel that reads [chat] owners_file, else the first one; the owners file too
    when there is none yet), a group's belongs to the first other channel. An owner that is set stays."""
    import os
    from diane import notify
    s = config.current()
    chans = [c for c in s.notify.get("channels", []) if c.get("type") == "telegram"]
    if not chans:
        sys.exit("no telegram channel in [notify]: take the comment marks off one first (examples/diane.example.toml)")
    owners = Path(s.chat_owners_file).expanduser() if s.chat_owners_file else None

    def chat_file(c) -> Path:
        return Path(c.get("chat_id_file") or "~/.config/diane/telegram.chat").expanduser()
    ch = next((c for c in chans if (chat_file(c) == owners) != a.group), None)
    if ch is None and a.group and owners:
        sys.exit("every telegram channel is the owner's private chat: a group needs a [[notify.channels]] block of its "
                 "own, with another chat_id_file (examples/diane.example.toml, \"events\")")
    ch = ch or chans[0]
    token = os.environ.get(ch.get("token_env", "DIANE_TELEGRAM_TOKEN"), "")
    if not token and ch.get("token_file"):
        token = Path(ch["token_file"]).expanduser().read_text(encoding="utf-8-sig").strip()
    if not token:
        sys.exit("no token: put the bot's token in token_file (chmod 600) or the token_env variable")
    api = ch.get("api_base", "https://api.telegram.org")

    def from_listener():                # Diane's chat listener holds the bot's updates: the chats it met
        try:
            seen = json.loads((config.DATA / "chat-seen.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [{"id": int(k), "type": v.get("type"), "t": v.get("t", 0)}
                for k, v in sorted(seen.items(), key=lambda kv: kv[1].get("t", 0))]

    def wanted():                       # the chats of the kind asked for (a person's, or a group's with --group)
        try:
            chats = notify.telegram_chats(token, api)
        except RuntimeError as e:
            if "409" in str(e):         # the running Diane listens to this bot
                chats = []
            elif not a.wait:            # a passing network fault while waiting: try again; at once: say it
                raise
            else:
                print(f"({e}; trying again)", flush=True)
                return []
        known = {c["id"] for c in chats}  # a running Diane takes the updates first: the chats it met count too
        chats = [c for c in from_listener() if c["id"] not in known] + chats
        return [c for c in chats if (c["type"] != "private") == a.group]

    chats = wanted()
    deadline = time.time() + a.wait
    if not chats and a.wait:
        print(f"waiting up to {a.wait:.0f} s for {'the bot to be added to a group' if a.group else 'a message to the bot'}",
              flush=True)
    while not chats and time.time() < deadline:
        time.sleep(3)
        chats = wanted()
    if not chats:
        sys.exit("nothing yet: " + ("add the bot to the group and write in it" if a.group else
                                    "write anything to the bot") + ", then run this again (--wait S)")
    if len(chats) > 1:
        print(f"{len(chats)} {'group' if a.group else 'private'} chats wrote to the bot; the newest is used")
    chat = chats[-1]
    target = chat_file(ch)
    if target == owners and owners.exists() and str(chat["id"]) not in owners.read_text(encoding="utf-8-sig").split():
        sys.exit(f"the owner is set already ({owners}), and the newest private chat is another one: nothing was changed "
                 f"(another owner: take that file away first)")
    for f in [target] + ([owners] if not a.group and owners and owners != target and not owners.exists() else []):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(chat["id"]) + "\n", encoding="utf-8")
        f.chmod(0o600)
        print(f"saved the {chat['type']} chat's id to {f}" + (": its person is Diane's owner" if f == owners else ""))
    print("now: diane notify-test" + ("" if a.group else " (it must be the owner's phone that gets it)"))


def cmd_prune(a) -> None:
    from diane import media
    print(media.prune() or "nothing older than the settings keep")


def cmd_run(a) -> None:
    from diane.watch import Diane
    held = config.hold("run.lock")
    if held is None:
        sys.exit(f"another `diane run` works on {config.DATA} already")
    Diane(dry=a.dry).run()


def cmd_init(a) -> None:
    """A first settings file, from examples/diane.example.toml, where Diane reads it."""
    p = Path(os.environ.get("DIANE_CONFIG") or config.DATA / "diane.toml")
    if p.exists():
        print(f"{p} is there already")
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    example = config.HOME / "examples" / "diane.example.toml"
    if not example.is_file():
        sys.exit(f"{example} is not there: Diane runs from its folder (git clone, then `pip install -e .` in it)")
    shutil.copyfile(example, p)
    print(f"wrote {p} from examples/diane.example.toml: then the site, from the owner's words")


def _operator():
    from diane.operator import Operator
    return Operator(None, config.current(), Ledger(), Policy.load())


def cmd_rules(a) -> None:
    if a.json:
        from diane import read
        reply = read.rules()
        reply.pop("text")
        return _print_json(reply)
    from diane.operator import MESSAGE_RULE, VERIFY_SYSTEM
    from diane.policy import site_orders
    print(VERIFY_SYSTEM.strip(), MESSAGE_RULE.strip(), site_orders().strip(),
          "In Diane's session, the second look's answer is given with: " + DECIDE_SYNTAX, sep="\n\n")


def cmd_case(a) -> None:
    from diane import sara
    op = _operator()
    rows = op.ledger.q("SELECT * FROM verdicts WHERE id=?", (a.look,))
    if not rows:
        sys.exit(f"no look {a.look}")
    try:
        info = sara.cameras().get(rows[0]["camera"], {})
    except sara.SaraError:
        info = {}
    text, pics = op.case(rows[0], info)
    done = op.ledger.second_look(a.look)
    print(text, "", "Pictures (Read them):", sep="\n")
    for name, path in pics.items():
        print(f"- {name}: {path or '(none)'}  ({op.PICTURES[name]})")
    if done is not None:
        print(f"\nAlready decided: {'confirmed' if done['confirmed'] else 'rejected'}, s{done['severity']}, {done['label']}")
    print("\nDecide: " + DECIDE_SYNTAX.replace(" N ", f" {a.look} "))


def cmd_decide(a) -> None:
    import json as _json
    from diane.operator import Verification
    op = _operator()
    rows = op.ledger.q("SELECT * FROM verdicts WHERE id=?", (a.look,))
    if not rows:
        sys.exit(f"no look {a.look}")
    v = rows[0]
    d = Path(v["sheet"] or v["zoom"] or ".").parent
    pics = {"sheet": v["sheet"], "zoom": v["zoom"]}
    for name, stem in (("around", f"v{v['id']}-around.jpg"), ("now", f"v{v['id']}-now.jpg")):
        pics[name] = str(d / stem) if (d / stem).exists() else None
    out = Verification(confirmed=a.real, severity=a.severity, label=a.label, ongoing=a.ongoing,
                       notify_now=a.notify_now, report=a.report, message=a.message or "", best_picture=a.best)
    from diane import asks
    aid, _ = asks.open_(op.ledger, "look", asks.key_look(a.look), look=a.look)
    token = asks.claim(op.ledger, aid, "operator")       # one answer per look: whoever holds it first
    iid = op.record(v, out, pics, ask=(aid, token, "the operator")) if token else None
    if iid is None:
        print(asks.refuse(op.ledger, aid, {"command": "decide", "confirmed": a.real, "severity": out.severity,
                                           "label": a.label, "report": a.report, "message": a.message or ""}),
              file=sys.stderr)
        sys.exit(asks.EXIT_ALREADY)
    print(_json.dumps({"incident": iid, "look": a.look, "confirmed": a.real, "severity": out.severity,
                       "notify_now": a.notify_now}, ensure_ascii=False))


SAID = "said.json"          # DATA: when the operator last said something to each recipient (cmd_say)


def cmd_say(a) -> None:
    """A message now. --answer ASK: the answer to that chat message (one answer: refused, exit 3, when another
    came first or is under way); --correct ASK: a word after an answer that was given, kept with it; --free: the
    operator's own word, never refused. Plain: the answer to the oldest open message from that recipient, when there
    is one; refused when the chat model answered that recipient in the operator's place lately and the operator has
    said nothing there since (then --correct or --free says which it is)."""
    from diane import asks
    led = Ledger()
    t0 = time.time()
    text = " ".join(a.text)
    target = a.answer or a.correct
    if target is not None:
        r = asks.get(led, target)
        if r is None or r["kind"] != "message":
            sys.exit(f"no message {target} (diane pending shows the open ones)")
        if a.correct is not None and not r["done"]:
            sys.exit(f"message {target} is not answered yet: answer it with --answer {target}")
        a.to = a.to or r["recipient"]
    if not a.to:
        sys.exit("say: --to is needed")
    try:
        said = json.loads((config.DATA / SAID).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        said = {}
    if a.answer is None and a.correct is None and not a.free and not a.owner_asked:    # --owner-asked: their word
        open_ = led.q("SELECT * FROM asks WHERE kind='message' AND recipient=? AND done IS NULL AND due IS NOT NULL "
                      "AND created > ? ORDER BY id LIMIT 1", (a.to, time.time() - asks.STALE_S))
        if open_:
            a.answer = open_[0]["id"]
        else:
            late = led.q("SELECT * FROM asks WHERE kind='message' AND recipient=? AND woke IS NOT NULL AND done > ? "
                         "AND holder NOT LIKE 'operator:%' AND holder NOT LIKE 'take:%' ORDER BY done DESC LIMIT 1",
                         (a.to, max(time.time() - session_answer_window(), float(said.get(a.to) or 0))))
            if late:
                print(asks.refuse(led, late[0]["id"], {"command": "say", "to": a.to, "text": text[:500]}) +
                      f". A new word of your own: diane say --free --to {a.to} ...", file=sys.stderr)
                sys.exit(asks.EXIT_ALREADY)
    token = None
    if a.answer is not None:
        token = asks.claim(led, a.answer, "operator")
        if token is None:
            print(asks.refuse(led, a.answer, {"command": "say", "to": a.to, "text": text[:500]}), file=sys.stderr)
            sys.exit(asks.EXIT_ALREADY)

        def before_send():
            if not asks.sending(led, a.answer, token):
                print(asks.refuse(led, a.answer, {"command": "say", "to": a.to, "text": text[:500]}), file=sys.stderr)
                sys.exit(asks.EXIT_ALREADY)
        a.before_send = before_send
    else:
        a.before_send = None
    try:
        sent = _say(a)
    except BaseException:
        if token is not None:
            asks.release(led, a.answer, token)          # nothing went out (a guardrail said no): the row is free
        raise
    print(sent)
    result = str(next(iter(sent.values()), ""))
    if result.startswith("error"):
        gone = asks.surely_not_sent(result)
        if token is not None and gone:
            asks.unsend(led, a.answer, token)
            why = (f"NOT SENT to {a.to}: {result}. Message {a.answer} is open again: answer it again, or the fallback "
                   f"answers it at its time")
        elif token is not None:                     # the mark stays: closed as unknown later, never answered twice
            why = (f"SENDING to {a.to} FAILED, it may or may not have arrived: {result}. Message {a.answer} is not "
                   f"answered again (closed as unknown in {asks.SEND_HOLD_S / 60:.0f} min); to say it once more: "
                   f"diane say --free --to {a.to} ...")
        else:
            why = f"NOT SENT to {a.to}: {result}" if gone else \
                f"SENDING to {a.to} FAILED, it may or may not have arrived: {result}"
        print(why, file=sys.stderr)
        sys.exit(asks.EXIT_NOT_SENT)
    said[a.to] = time.time()
    tmp = config.DATA / (SAID + ".tmp")
    tmp.write_text(json.dumps(said), encoding="utf-8")
    tmp.replace(config.DATA / SAID)
    if token is not None:
        asks.finish(led, a.answer, token, "the operator", {"what": f"«{text[:200]}»", "to": a.to, "result": sent})
        also = together(led, a.answer, t0)
        if also:
            print("also closed with it: " + "; ".join(also))
    elif a.correct is not None:
        r = asks.get(led, a.correct)
        out = json.loads(r["outcome"] or "{}")
        out.setdefault("corrections", []).append({"t": time.time(), "to": a.to, "text": text[:500], "result": sent})
        led.update("asks", a.correct, outcome=json.dumps(out, ensure_ascii=False))


def together(led, aid: int, before: float) -> list[str]:
    """A private chat's other open messages, written before this answer, are answered with it: a person who writes
    three lines gets one reply, not one from the operator and two from the chat model later. Not in a group, where
    the open questions may be other people's. A row another answer holds is left to it."""
    from diane import asks
    r = asks.get(led, aid)
    if r is None or json.loads(r["question"] or "{}").get("group", True):
        return []
    closed = []
    for o in led.q("SELECT id, question FROM asks WHERE kind='message' AND chat=? AND id!=? AND done IS NULL AND "
                   "created<=? AND created>?", (r["chat"], aid, before, before - asks.STALE_S)):
        token = asks.claim(led, o["id"], "operator")
        if token:
            asks.finish(led, o["id"], token, "the operator", {"what": f"answered together with message {aid}",
                                                              "to": r["recipient"]})
            q = json.loads(o["question"] or "{}")
            closed.append(f"{o['id']} «{(q.get('text') or q.get('heard') or '(a picture)')[:60]}»")
    return closed


def session_answer_window() -> float:
    from diane import session
    return session.ANSWER_WINDOW_S


def _say(a) -> dict:
    """The message itself, under the guardrails of the channels: {to: "sent" | "error: ..."}."""
    from diane import notify, session
    s = config.current()
    n = notify.Notifier({"quiet_hours": s.quiet_hours, **s.notify}, config.DATA, s.language)
    item = notify.Item(kind="message", camera="", title=" ".join(a.text), text="", t_start=time.time(),
                       picture=a.picture, video=a.video, urgent=True, said=True)
    names = {c.name for c in n.channels}
    if a.to in names:
        ch = n.channel(a.to)
        own = Path(str(ch.cfg.get("chat_id_file") or "")).expanduser()
        owner = bool(s.chat_owners_file) and own == Path(s.chat_owners_file).expanduser()
        if not (ch.auto or owner or a.to == "owner") and not session.may_answer(a.to):
            if not a.owner_asked:
                sys.exit(f"{a.to} takes no announcement now: answer there only within "
                         f"{session.ANSWER_WINDOW_S / 60:.0f} minutes of a question asked there, or, when the owner "
                         f"asked for this message in their private chat, add --owner-asked")
            if not session.may_answer(session.OWNER_WORD, window=session.OWNER_WINDOW_S):
                sys.exit(f"--owner-asked: the owner has not written in their private chat in the last "
                         f"{session.OWNER_WINDOW_S / 60:.0f} minutes; ask them first")
            logging.getLogger("diane").warning("say: to %s on the owner's word (a channel that takes no announcement now)", a.to)
        if a.before_send is not None:
            a.before_send()
        sent = {a.to: n.send_to(a.to, item)}
        session.typing_stop(getattr(ch, "chat", ""))
        return sent
    uid = next((u for u, p in config.people().items() if p["handle"] == a.to), None)
    tg = next((c for c in n.channels if isinstance(c, notify.TelegramChannel)), None)
    if not uid or not tg:
        sys.exit(f"no channel or person {a.to!r} (channels: {', '.join(sorted(names)) or 'none'})")
    ch = notify.TelegramChannel("person", {**tg.cfg, "chat_id": uid, "chat_id_file": None}, s.lang)
    n.channels.append(ch)
    if a.before_send is not None:
        a.before_send()
    sent = {a.to: n.send_to("person", item)}
    session.typing_stop(uid)
    return sent


def cmd_take(a) -> None:
    """The operator holds an open look or message a few minutes more: the fallback waits (the chat shows
    "typing..."); answered by then, or taken again, or it goes back to the fallback."""
    from diane import asks, session
    led = Ledger()
    r = asks.by_key(led, asks.key_look(a.look)) if a.look is not None else asks.get(led, a.ask) if a.ask else None
    if r is None or r["kind"] not in ("look", "message", "end"):
        sys.exit("say which: diane take ASK (a message's, an episode's end's), or diane take --look N (diane pending shows them)")
    if asks.claim(led, r["id"], "take", minutes=a.minutes) is None:
        print(asks.refuse(led, r["id"], {"command": "take"}), file=sys.stderr)
        sys.exit(asks.EXIT_ALREADY)
    r = asks.get(led, r["id"])
    if r["chat"]:
        session.typing_start(r["chat"])
    print(f"{asks.name_of(r)} is yours until {time.strftime('%H:%M:%S', time.localtime(r['until']))}: answer by "
          f"then, or take it again")
    if a.say:                                       # "Un instant, je vérifie.": a word under the hold, not the answer
        if not r["recipient"]:
            sys.exit("take --say: this item has nobody to say it to")
        word = argparse.Namespace(to=r["recipient"], text=[a.say], picture=None, video=None, owner_asked=False,
                                  before_send=None)
        result = str(next(iter(_say(word).values()), ""))
        if result.startswith("error"):
            print(f"the word was not sent to {r['recipient']}: {result}; the hold stands", file=sys.stderr)
            sys.exit(asks.EXIT_NOT_SENT)
        print(f"said to {r['recipient']}: «{a.say[:80]}»")
        session.typing_start(r["chat"])


def cmd_close(a) -> None:
    """A chat message that needs no answer ("merci", a mention said in passing): closed without a word, so that the
    chat model does not answer it later. Kept in the row with the reason; not counted as left to the fallback."""
    from diane import asks
    led = Ledger()
    r = asks.get(led, a.ask)
    if r is None or r["kind"] != "message":
        sys.exit(f"no message {a.ask} (diane pending shows the open ones)")
    token = asks.claim(led, a.ask, "operator")
    if token is None:
        print(asks.refuse(led, a.ask, {"command": "close", "why": a.why}), file=sys.stderr)
        sys.exit(asks.EXIT_ALREADY)
    asks.finish(led, a.ask, token, "the operator", {"what": f"closed without an answer: {a.why}"[:300],
                                                    "to": r["recipient"]})
    from diane import session
    session.typing_stop(r["chat"] or "")
    print(f"{asks.name_of(r)} closed without an answer")


SEEN = "pending-seen.json"      # DATA: when the operator last ran diane pending


def cmd_pending(a) -> None:
    """What is open for the operator now, the items no diane wait gave out yet, and what was answered without it
    (or refused) since it last asked."""
    from diane import asks
    led = Ledger()
    now = time.time()
    try:
        since = float(json.loads((config.DATA / SEEN).read_text(encoding="utf-8"))["t"])
    except (OSError, ValueError, KeyError, TypeError):
        since = now - 86400
    reply = asks.pending(led, since, now)
    (config.DATA / SEEN).write_text(json.dumps({"t": now}), encoding="utf-8")
    if a.json:
        from diane.read import moment
        return _print_json({"ok": True, "since": moment(since), **reply})
    for r in reply["open"]:
        what = f"look {r['look']}" if r["kind"] == "look" else f"the end of episode {r['episode']}" \
            if r["kind"] == "end" else f"message {r['ask']} from {r['from']}: {r['text'] or ''}"
        print(f"open: {what} ({'held by ' + r['held_by'] if r['held_by'] else 'free'}, "
              f"{r['answer_within_s']} s left){' ' + r['file'] if r['file'] else ''}")
    for r in reply["unread"]:
        print(f"not given out yet: {r['kind']} {r['file']}")
    for r in reply["answered_without_you"]:
        what = f"look {r['look']}" if r["kind"] == "look" else f"the end of episode {r['episode']}" \
            if r["kind"] == "end" else f"message {r['ask']}"
        print(f"answered without you: {what} by {r['by']} at {r['at']}: {r['said']}")
    for r in reply["refused"]:
        print(f"refused at {r['at']}: your {r['command']} on {'look ' + str(r['look']) if r['look'] else 'episode ' + str(r['episode']) if r['episode'] else 'message ' + str(r['ask'])}")
    if not any(reply.values()):
        print("nothing open")


def _attend(a, mode: str) -> None:
    """diane hear / quiet / expect / remind: a rule of the operator's own on what reaches it (src/diane/attention.py)."""
    from diane import attention
    led = Ledger()
    now = time.time()
    try:
        if mode == "hear" and a.drop is not None:
            r = attention.drop(led, a.drop, now)
            if r is None:
                sys.exit(f"no open rule {a.drop}: diane hear lists them")
            reply = {"ok": True, "dropped": r["id"], "held": r["held"], "words": attention.words(r)}
        elif not a.cameras:
            if mode != "hear":
                sys.exit(f"diane {mode} CAMERA[,CAMERA|*] ...: name the camera")
            return cmd_now(a, only_hearing=True)
        else:
            until = (attention.moment(a.until, now) if getattr(a, "until", None) else
                     now + attention.span(a.span) if getattr(a, "span", None) else None)
            if mode == "expect":
                until = now + attention.span(a.within)
            elif mode == "remind":
                until = now + attention.span(a.within) if a.within else attention.moment(a.at, now)
            moments = (["end"] if a.end else ["start"]) if mode == "expect" else \
                (["start"] if a.keep_end else ["start", "end"]) if mode == "quiet" else \
                (["start", "end"] if a.always else ["start"]) if mode == "remind" else \
                (["end"] if a.only_end else ["start", "end"] if a.end else ["start"]) + (["back"] if a.back else [])
            r = attention.add(led, mode, a.cameras.split(","), (a.what or "").split(","), moments,
                              attention.span(a.every) if getattr(a, "every", None) else None,
                              getattr(a, "follow", None),
                              attention.moment(a.start, now) if getattr(a, "start", None) else None, until,
                              " ".join(a.why or []), now,
                              attention.span(a.back) if getattr(a, "back", None) else None)
            reply = {"ok": True, "rule": r["id"], "words": attention.words(r)}
    except ValueError as e:
        sys.exit(str(e))
    if a.json:
        return _print_json(reply)
    print(("dropped " if "dropped" in reply else "") + f"{reply.get('rule', reply.get('dropped'))}. {reply['words']}")


def cmd_hear(a) -> None:
    _attend(a, "hear")


def cmd_quiet(a) -> None:
    _attend(a, "quiet")


def cmd_expect(a) -> None:
    _attend(a, "expect")


def cmd_remind(a) -> None:
    _attend(a, "remind")


def cmd_now(a, only_hearing: bool = False) -> None:
    """The situation in one reply: what goes on, what just ended, what usually begins about now, what I hear."""
    from diane import read
    reply = read.now(getattr(a, "minutes", None))
    if a.json or not reply.get("ok"):
        return _print_json(reply) if a.json else sys.exit(reply["message"])
    hm = lambda m: m["time"][11:16] if m else "?"                      # noqa: E731
    if not only_hearing:
        print(f"now {reply['now']['time'][:16]}")
        print("going on:" if reply["going_on"] else "going on: nothing real")
        for e in reply["going_on"]:
            print(f"  ep{e['id']} {e['camera']}: since {hm(e['since'])} ({e['minutes']:.0f} min), last motion "
                  f"{e['last_motion_s']} s ago: {', '.join(e['what']) or '?'}: {e['label'] or '?'} "
                  f"({e['looks']} looks)")
        if reply["ended"]:
            print("ended lately:")
        for e in reply["ended"]:
            print(f"  ep{e['id']} {e['camera']}: {hm(e['from'])}-{hm(e['to'])} ({e['ago_minutes']:.0f} min ago): "
                  f"{', '.join(e['what']) or '?'}: {e['label'] or '?'}")
        if reply.get("site_events"):
            print("from the site's feeds:")
        for e in reply.get("site_events") or []:
            print(f"  {hm(e['at'])} ({e['ago_minutes']:.0f} min ago) {e['feed']}: {e['camera']}: {e['text']}"
                  + ("" if e["told"] else " (not told)"))
        if reply.get("states"):
            print("doors and other things (diane states):")
        for x in reply.get("states") or []:
            print(f"  {x['name']} ({x['camera']}): {x['line']}")
        if reply["usual"]:
            print("usual within the next hour at this time of day:")
        for u in reply["usual"]:
            print(f"  {u['camera']} {u['what']}: on {u['days']} of {u['of_days']} days, about {u['usually_at']} for "
                  f"{u['usually_seconds'] / 60:.0f} min")
    h = reply["hearing"]
    print("you hear:" if h["site"] or h["own"] else "you hear: nothing but second looks and the chat")
    for r in h["site"]:
        cams = r["cameras"] if isinstance(r["cameras"], list) else [r["cameras"]]
        what = r.get("what") or ["person", "vehicle"]
        what = ", ".join([what] if isinstance(what, str) else what)
        print(f"  the site's rule: first words of {', '.join(cams)} ({what}{'; ' + r['hours'] if r.get('hours') else ''})")
    for r in h["own"]:
        print(f"  {r['id']}. {r['words']}")
    if reply.get("site_tools"):
        print("this site's own tools: " + "; ".join(f"diane site {t['name']}" + (f" ({t['about']})" if t["about"] else "")
                                                    for t in reply["site_tools"]))
    for n in reply.get("notes") or []:
        print(n)


def cmd_site(a) -> None:
    """This site's own tools and feeds (src/diane/sitetools.py): alone the list, with a name that tool is run."""
    from diane import sitetools
    try:
        if not a.tool:
            known, feeds, ctx = sitetools.tools(), sitetools.feeds(), sitetools.contexts()
            if a.json:
                return _print_json({"ok": True, "folder": str(sitetools.folder()),
                                    "tools": [{"name": n, "about": t["about"]} for n, t in sorted(known.items())],
                                    "feeds": [{"name": n, "about": t["about"], "camera": t["camera"]}
                                              for n, t in sorted(feeds.items())],
                                    "contexts": [{"name": n, "about": t["about"], "cameras": t["cameras"],
                                                  "items": t["items"]} for n, t in sorted(ctx.items())]})
            print(f"this site's own tools ({sitetools.folder()}):" if known else
                  f"this site has no tools of its own ({sitetools.none_because()})")
            for n, t in sorted(known.items()):
                print(f"  diane site {n}: {t['about']}")
            if feeds:
                print("its feeds (other eyes than the cameras; diane run follows them, their events reach the "
                      "operator as they happen):")
            for n, t in sorted(feeds.items()):
                print(f"  {n} (camera {t['camera']}): {t['about']}")
            if ctx:
                print("its contexts (what the site knows at the moment of an item; it comes in the item as `site`):")
            for n, t in sorted(ctx.items()):
                print(f"  {n} ({', '.join(t['items'])} of {', '.join(t['cameras'])}): {t['about']}")
            return
        sys.exit(sitetools.run(a.tool, a.args))
    except ValueError as e:
        sys.exit(str(e))


def cmd_states(a) -> None:
    """The things whose state is read in a camera's picture (src/diane/states.py): alone the list."""
    from diane import states
    do, args = a.action, a.args
    need = {"add": 3, "is": 2, "now": 1, "place": 2, "tell": 2, "forget": 2, "remove": 1}
    if do and len(args) != need[do]:
        sys.exit("diane states " + {"add": "add NAME CAMERA X,Y,W,H --are shut,open [--tell open=10m]",
                                    "is": "is NAME STATE [--at WHEN]", "now": "now NAME", "place": "place NAME X,Y,W,H",
                                    "tell": "tell NAME STATE=TIME[,STATE=TIME][,change] (or none)",
                                    "forget": "forget NAME REFERENCE", "remove": "remove NAME"}[do])
    try:
        if not do:
            rows = states.all_told()
            if a.json:
                return _print_json({"ok": True, "folder": str(states.folder()), "things": rows})
            if not rows:
                return print("no thing is watched for its state (diane states add NAME CAMERA X,Y,W,H --are shut,open)")
            for r in rows:
                print(f"{r['name']} ({r['camera']}): {r['line']}")
                if r.get("references"):
                    print("  references: " + "; ".join(f"{s} {len(v)}" for s, v in r["references"].items()) + ". Told: "
                          + f"{states.told_when(r['tell'])}. {r['folder']}")
            return
        if do == "now":
            r = states.now(args[0])
            if a.json:
                return _print_json({"ok": True, **r})
            like = ", ".join(f"{s} {n:.2f}" for s, n in r["like"].items())
            return print(f"{r['name']} ({r['camera']}): {r['line']}"
                         + (f" (like {like}; most like {r['most_like']})" if like and r["most_like"] else "")
                         + (f". Where it was read: {r['where']}" if r["where"] else ""))
        if do == "add":
            t = states.add(args[0], args[1], args[2], a.are, a.tell)
            out = {"name": t.name, "folder": str(t.dir), "where": str(t.dir / "where.jpg"), "next": f"when it is {t.states[0]}: diane states is {t.name} "
                   f"{t.states[0]}; the same for {', '.join(t.states[1:])}; and again by night"}
            words = (f"{t.name} is watched, in the view the camera shows now. Look at {out['where']}: the frame must hold "
                     f"it in each of its states, with a little around. It has no state before it has a reference of "
                     f"each. Next: {out['next']}")
        elif do == "is":
            f = states.is_(args[0], args[1], a.at or "now")
            bad = states.spoilt(args[0], f)
            out = {"name": args[0], "reference": str(f), "spoils": bad}
            words = f"kept: {f}. Look at it: it must show {args[0]} {args[1]}, with nobody before it"
            if bad:
                like = ", ".join(f"{s} {n:.2f}" for s, n in bad["like"].items())
                words += (f". With it {bad['picture']}, until now read as {bad['state']}, is told so no more (like "
                          f"{like}). Look at that one too: if it does show {args[0]} {bad['state']}, a reference of "
                          f"{bad['state']} in this light is missing (diane states is {args[0]} {bad['state']}, when it "
                          "is so, or --at a moment when it was)")
        elif do == "place":
            aside = states.place(args[0], args[1])
            out = {"name": args[0], "region": args[1], "where": str(states.folder() / args[0] / "where.jpg"),
                   "put_aside": aside and str(aside)}
            words = (f"{args[0]} is at {args[1]} in the view of now: look at {out['where']}. It has no references yet: diane states is "
                     f"{args[0]} STATE, for each when it is so" + (f". What was kept before: {aside}" if aside else ""))
        elif do == "tell":
            t = states.tell(args[0], args[1])
            out = {"name": t.name, "tell": t.tell}
            words = f"{t.name}: told is {states.told_when(t.tell)}"
        elif do == "forget":
            states.forget(args[0], args[1])
            out = {"name": args[0], "forgotten": args[1]}
            words = f"{args[1]} is no reference of {args[0]} any more"
        else:
            aside = states.remove(args[0])
            out = {"name": args[0], "put_aside": str(aside)}
            words = f"{args[0]} is watched no longer; its folder is now {aside}"
        _print_json({"ok": True, **out}) if a.json else print(words)
    except (states.StatesError, ModuleNotFoundError) as e:
        why = str(e) if isinstance(e, states.StatesError) else (f"{e}: Diane's own Python needs it (pip install -e . in "
                                                                "her folder, as at the installation)")
        if a.json:
            _print_json({"ok": False, "error": "refused", "message": why})
            sys.exit(1)
        sys.exit(why)


def cmd_listen(a) -> None:
    """The microphones that hear Diane's name (src/diane/listen.py); --try: they are heard now, here, for some minutes."""
    import threading
    from diane import chat, listen, llm, notify, speak
    from diane.watch import no_model
    s = config.current()
    if a.try_ is None:
        last = [r for r in speak.spoken(time.time() - 7 * 86400) if r.get("mic")][-10:]
        if a.json:
            return _print_json({"ok": True, "mics": s.mics, "names": s.listen_names, "answered": last})
        for name, m in s.mics.items():
            print(f"{name}: {m['about'] or 'no word on which room'} ({config.sound_way(m)}); "
                  f"the answers go to {', '.join(m['answer'])}")
        if not s.mics:
            print("no microphone is set ([listen] cameras in the settings: docs/SITE.md, Asked aloud): Diane hears nothing")
        print("called: " + ", ".join(s.listen_names))
        for r in last:
            print(f"{time.strftime('%a %H:%M:%S', time.localtime(r['t']))} {r['mic']}: {r['asked']} -> {r['text']}"
                  + ("" if r.get("ok") else f" (NOT said: {r.get('why')})"))
        return
    if not s.mics:
        sys.exit("no microphone is set ([listen] cameras in the settings: docs/SITE.md, Asked aloud)")
    if no_model(s.chat_role):
        sys.exit("diane listen needs a chat model ([models.chat] in the settings: docs/INSTALL.md, section 4)")
    ears = listen.Listener(chat.Asker(Ledger(), llm.Model(s.chat_role), None, translator=llm.Model(s.observer)),
                           notify.Notifier({"quiet_hours": s.quiet_hours, **s.notify}, config.DATA, s.language),
                           tell=lambda words: print(time.strftime("%H:%M:%S"), words, flush=True))
    print(f"for {a.try_:g} min (Ctrl-C ends it); if Diane's service hears the same microphone, both answer", flush=True)
    over = threading.Timer(a.try_ * 60, ears.close)
    over.daemon = True
    over.start()
    try:
        ears.run()
    except KeyboardInterrupt:
        pass
    finally:
        ears.close()


def cmd_speak(a) -> None:
    """Words said aloud (src/diane/speak.py): alone the loudspeakers and what was said lately."""
    from diane import speak
    s = config.current()
    try:
        if a.speaker and a.text is None and not a.file:
            sys.exit('diane speak SPEAKER "the words" [--language fr], or diane speak --file OUT.wav "the words"')
        if a.file:
            text = " ".join(x for x in (a.speaker, a.text) if x)
            lang, v = speak.make(text, Path(a.file), a.language)
            out = {"file": a.file, "language": lang, "voice": v}
            words = f"written, not said: {a.file} ({v})"
        elif a.speaker:
            out = speak.say(a.speaker, a.text, a.language)
            words = f"said through {a.speaker} in {out['language']}, {out['ended'] - out['began']:.0f} s"
        else:
            last = speak.spoken(time.time() - 7 * 86400)[-10:]
            if a.json:
                return _print_json({"ok": True, "speakers": s.speakers, "voices": s.speech_voices, "spoken": last})
            for name, m in s.speakers.items():
                print(f"{name}: {m['about'] or 'no word on where it is heard'} ({config.sound_way(m)})")
            if not s.speakers:
                print("no loudspeaker is set ([speech.speakers.NAME] in the settings: docs/SITE.md, A voice)")
            print("voices: " + (", ".join(f"{k} {v}" for k, v in s.speech_voices.items()) or "none"))
            for r in last:
                print(f"{time.strftime('%a %H:%M:%S', time.localtime(r['t']))} {r['speaker']}: {r['text']}"
                      + ("" if r.get("ok") else f" (NOT said: {r.get('why')})"))
            return
        _print_json({"ok": True, **out}) if a.json else print(words)
    except speak.SpeakError as e:
        if a.json:
            _print_json({"ok": False, "error": "not_said", "message": str(e)})
            sys.exit(1)
        sys.exit(f"not said: {e}")


def cmd_wait(a) -> None:
    """Block until an item for the operator is there; print it and end. The operator's agent runs it as a
    background command: its end wakes the agent, which handles the item and runs diane wait again. While it runs,
    the watcher knows somebody listens."""
    from diane import asks, wake
    if a.check:
        sys.exit(0 if wake.listening() or wake.held() else 1)
    held = config.hold(wake.WAIT_LOCK)
    if held is None:
        sys.exit("another diane wait listens already: its end will wake you")
    led = Ledger()
    beat = config.DATA / wake.WAIT_BEAT
    t0 = time.time()
    parent, above = os.getppid(), _ancestors(os.getppid(), 2)
    try:
        while True:
            if os.getppid() != parent or not all(_alive(p) for p in above):   # its agent is gone (a crash, an end
                sys.exit("diane wait: the program that started it ended")      # that left its shell behind)
            beat.touch()
            if wake.held():              # what the agent runs on cannot be reached: nothing wakes it until it can
                time.sleep(1)
                continue
            r = next_item(led)
            if r is not None:
                if a.json:
                    print(Path(r["path"]).read_text(encoding="utf-8").strip())
                else:
                    try:
                        kind = json.loads(Path(r["path"]).read_text(encoding="utf-8")).get("kind", "note")
                    except (OSError, ValueError):
                        kind = "note"
                    print(f"[Diane] {re.sub(r'[^a-z_]', '', str(kind))} {r['path']}")
                print("Read it and answer; then run diane wait again in the background.")
                return
            if time.time() - t0 > a.timeout:
                print(f"nothing in {a.timeout:.0f} s: run diane wait again in the background")
                return
            time.sleep(1)
    finally:
        beat.touch()
        held.close()


def _ancestors(pid: int, n: int) -> list[int]:
    """The parent's parents (Linux: /proc), n levels: an agent's shell may outlive the agent."""
    out = []
    for _ in range(n):
        try:
            with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if pid <= 1:
            break
        out.append(pid)
    return out


def _alive(pid: int) -> bool:
    if os.name == "nt":             # os.kill(pid, 0) is CTRL_C_EVENT there: never sent (no /proc ancestors anyway)
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def next_item(led):
    """The oldest kept item no diane wait gave out yet, marked as given in one step; a look or message answered
    meanwhile is marked and passed over."""
    from diane import asks
    while True:
        rows = led.q("SELECT id FROM asks WHERE path IS NOT NULL AND given IS NULL AND created > ? ORDER BY id LIMIT 1",
                     (time.time() - asks.STALE_S,))
        if not rows:
            return None
        with led.lock:
            n = led.db.execute("UPDATE asks SET given=? WHERE id=? AND given IS NULL",
                               (time.time(), rows[0]["id"])).rowcount
        r = asks.get(led, rows[0]["id"])
        if n == 1 and not (r["kind"] in ("look", "message", "end") and r["done"]):
            return r


def cmd_dev(a) -> None:
    from diane import session
    text = sys.stdin.read() if a.text == ["-"] else " ".join(a.text)
    how, f = session.to_developer(text)
    if how == "kept":
        print(f"kept in {f}; {config.current().session_developer.strip()} reads the outbox on this machine")
    else:
        print(f"kept in {f}; no developer on this machine: open an issue at {session.ISSUES} (public: no addresses, "
              "passwords, tokens, ids, plates, names or pictures of people)")


def cmd_operator(a) -> None:
    from diane import operator_setup as operator, service
    if a.action == "status":
        st = operator.status()
        if a.json:
            return _print_json(st)
        units = ", ".join(f"{u} {'runs' if on else 'does not run'}" for u, on in st["services"].items())
        print(f"form: {st['form']}; folder {st['folder']}" + (f"; services ({service.CALLED.get(st['manager'], st['manager'])}): {units}" if units else ""))
        for k, say in (("listening", "listens (diane wait)"), ("hosted_runs", "hosted session runs"),
                       ("trusted", "Claude Code trusts the folder")):
            if st[k] is not None:
                print(f"{say}: {'yes' if st[k] else 'no'}")
        if st["remote_control"]:
            print(f"Remote Control: {st['remote_control']}")
        if st["open"] is not None:
            print(f"open now: {st['open']}")
        return
    try:
        for line in operator.setup(a.form, a.model, a.effort, a.remote_control or "", a.wake, not a.no_restart, a.dry_run):
            print(line)
    except operator.SetupError as e:
        sys.exit(f"diane operator setup: {e}")


def cmd_service(a) -> None:
    from diane import operator_setup, service
    if a.action == "status":
        m = service.manager()
        on = service.active(service.WATCHER)
        st = {"ok": True, "manager": m, "file": str(service.file(service.WATCHER)) if m else None,
              "installed": service.exists(service.WATCHER), "runs": on}
        if a.json:
            return _print_json(st)
        if m is None:
            print("no service manager here (systemd's user manager on Linux, launchd on macOS, Task Scheduler on "
                  "Windows): the watcher runs where `diane run` was started (docs/INSTALL.md, step 6)")
        else:
            print(f"the watcher's service ({service.CALLED[m]}): {'installed' if st['installed'] else 'not installed'}, "
                  f"{'runs' if on else 'does not run'}; {st['file']}")
        return
    try:
        if a.action == "restart":
            if not service.exists(service.WATCHER):
                sys.exit("the watcher is no service here: stop `diane run` and start it again (or `diane service install`)")
            if not a.dry_run:
                service.restart(service.WATCHER)
            return print(f"{service.WATCHER} {'would be restarted' if a.dry_run else 'restarted'}")
        lines = service.remove(service.WATCHER, a.dry_run) if a.action == "remove" else operator_setup.install_watcher(a.dry_run)
    except (operator_setup.SetupError, service.ServiceError) as e:
        sys.exit(f"diane service {a.action}: {e}")
    for line in lines:
        print(line)


def cmd_session(a) -> None:
    from diane import session
    se = session.Session()
    if a.action == "deny":                  # an operator folder's .claude/settings.json (examples/operator-session.sh)
        print(json.dumps({"permissions": {"deny": se.denied()}}, indent=2))
    elif a.action == "start":
        print(se.start())
    elif a.action == "run":                 # the host, in the foreground: what a service runs
        held = config.hold("session.lock")
        if held is None:
            sys.exit(f"another host of Diane's session works on {config.DATA} already")
        sys.exit(session.Host(se).run())
    elif a.action == "stop":
        print(se.stop())
    elif a.action == "status":
        st, n = se.state(), se.context_tokens()
        up = se.alive()
        if not up:                          # the console form: this command is the hosted session's
            from diane import operator_setup
            if operator_setup.console_screen() is not None:
                print("the operator is a console here, not the hosted session: `diane operator status` says how it "
                      f"is; its screen: `diane session screen`, or attached: tmux -L {operator_setup.TMUX} attach")
                return
        print(f"{('running, ' + ('working on a turn' if st.get('busy') else 'waiting')) if up else 'not running'}; "
              f"context {n if n is not None else '?'} tokens; {st.get('turns') or 0} turns since "
              f"{time.strftime('%m-%d %H:%M', time.localtime(st['started'])) if st.get('started') else '?'}; "
              f"folder {se.folder}; its log: diane session screen")
    elif a.action == "screen":
        text = se.screen()
        if not se.alive():                  # a console keeps no log of Diane's: what there is to read is its screen
            from diane import operator_setup
            text = operator_setup.console_screen() or text
        print(text)
    elif a.action == "send":                # to the operator as it is set: the hosted session, or an agent that
        from diane import wake              # listens with diane wait or is woken (a note item)
        s = config.current()
        to = wake.Wake(s) if s.session_wake or s.session_listen else se
        line = " ".join(a.text)
        # a line without a label of its own is someone's at this machine, not the watcher's ([Diane])
        print("sent" if to.submit(line if line.startswith("[") else "[Terminal] " + line, limit=None) else "not running")


AGO = re.compile(r"-\d+(?:\.\d+)?[a-z]*")       # a time ago: -30m, -2h, -3d


def time_values(argv: list[str]) -> list[str]:
    """`--since -2h` as `--since=-2h`: argparse before Python 3.14 takes a value that begins with `-` for an option
    and refuses the line. The words of a site's own tool (`diane site NAME ...`) are the tool's: they stay."""
    if argv[:1] == ["site"]:
        return list(argv)
    out, i = [], 0
    while i < len(argv):
        if argv[i] in ("--since", "--at") and i + 1 < len(argv) and AGO.fullmatch(argv[i + 1]):
            out.append(f"{argv[i]}={argv[i + 1]}")
            i += 2
        else:
            out.append(argv[i])
            i += 1
    return out


def main() -> None:
    for stream in (sys.stdout, sys.stderr):     # Windows' pipes speak cp1252: every word Diane prints is UTF-8
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%m-%d %H:%M:%S")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.argv[1:2] == ["mcp"]:                # its own options (--help), and nothing else before it
        from diane import mcp
        sys.exit(mcp.main(sys.argv[2:]))
    ap = argparse.ArgumentParser(prog="diane", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run"); p.add_argument("--dry", action="store_true"); p.set_defaults(f=cmd_run)
    p = sub.add_parser("status"); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_status)
    p = sub.add_parser("review"); p.add_argument("camera"); p.set_defaults(f=cmd_review)
    p = sub.add_parser("morning", help="the night from the ledger; --say: the morning summary in the operator's words")
    p.add_argument("--since", metavar="WHEN", help="a time ago (-12h), a time of day, a date (default: 19:00 yesterday)")
    p.add_argument("--say", metavar="TEXT", help="today's morning summary, sent at its time in the automatic one's place")
    p.add_argument("--picture", action="append", metavar="P"); p.add_argument("--to", metavar="CHANNEL")
    p.set_defaults(f=cmd_morning)
    p = sub.add_parser("end", help="whether an episode's end goes to people (Diane's session)")
    p.add_argument("episode", type=int)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--send", action="store_true"); g.add_argument("--drop", dest="send", action="store_false")
    p.add_argument("--say", metavar="TEXT", help="with --send: your words in place of the ones shown")
    p.add_argument("--why", metavar="LINE"); p.set_defaults(f=cmd_end)
    p = sub.add_parser("last"); p.add_argument("n", nargs="?", type=int, default=20)
    p.add_argument("--camera"); p.add_argument("--since", help="a time ago (-2h), a time of day (14:03), a date")
    p.add_argument("--real", action="store_true", help="only looks that found something real")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_last)
    p = sub.add_parser("sent", help="what people read from Diane lately, word for word (alerts, digests, answers)")
    p.add_argument("n", nargs="?", type=int); p.add_argument("--since", help="a time ago (-2h), a time of day, a date")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_sent)
    p = sub.add_parser("episodes", help="what happened, one episode per happening (default: those that began today)")
    p.add_argument("--day", help="YYYY-MM-DD, today or yesterday"); p.add_argument("--since")
    p.add_argument("--camera"); p.add_argument("--min-severity", type=int); p.add_argument("--family", choices=["real", "false"])
    p.add_argument("--limit", type=int); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_episodes)
    p = sub.add_parser("episode", help="one episode: its fields, its looks, its picture"); p.add_argument("id", type=int)
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_episode)
    sub.add_parser("mcp", help="the read-only tools of an MCP server on standard input and output (an AI app starts "
                              "it; main() runs it before this parser)")
    p = sub.add_parser("label"); p.add_argument("verdict", type=int); p.add_argument("word", choices=["right", "wrong"])
    p.add_argument("--what"); p.add_argument("--severity", type=int); p.add_argument("--text"); p.set_defaults(f=cmd_label)
    p = sub.add_parser("note", help="the owner's facts about a camera (* for all); --clear N removes one")
    p.add_argument("camera"); p.add_argument("text", nargs="*"); p.add_argument("--clear", type=int)
    p.add_argument("--until", metavar="WHEN", help="with a new note: it ends by itself then (HH:MM, a date and time, 3h)")
    p.set_defaults(f=cmd_note)
    p = sub.add_parser("policy"); p.add_argument("camera", nargs="?"); p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_policy)
    p = sub.add_parser("keep"); p.add_argument("episodes", nargs="*", type=int); p.add_argument("--day")
    p.set_defaults(f=cmd_keep)
    p = sub.add_parser("gallery"); p.add_argument("day", nargs="?"); p.set_defaults(f=cmd_gallery)
    sub.add_parser("notify-test").set_defaults(f=cmd_notify_test)
    p = sub.add_parser("send"); p.add_argument("text", nargs="+"); p.add_argument("--channel")
    p.add_argument("--person")
    p.add_argument("--picture"); p.add_argument("--video"); p.set_defaults(f=cmd_send)
    p = sub.add_parser("ask"); p.add_argument("text", nargs="+"); p.add_argument("--owner", action="store_true")
    p.add_argument("--picture", action="append"); p.set_defaults(f=cmd_ask)
    p = sub.add_parser("telegram-setup"); p.add_argument("--group", action="store_true")
    p.add_argument("--wait", type=float, default=0, help="seconds to wait for the first message to the bot")
    p.set_defaults(f=cmd_telegram_setup)
    sub.add_parser("prune").set_defaults(f=cmd_prune)
    sub.add_parser("init", help="a first settings file, from the example, in Diane's data folder").set_defaults(f=cmd_init)
    p = sub.add_parser("rules", help="how second looks and messages are weighed (for Diane's session)")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_rules)
    p = sub.add_parser("case", help="a second look's case: text and pictures"); p.add_argument("look", type=int)
    p.set_defaults(f=cmd_case)
    p = sub.add_parser("decide", help="a second look's answer (Diane's session)"); p.add_argument("look", type=int)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--confirmed", dest="real", action="store_true",
                   help="the first look was right: something real of that kind and weight happened")
    g.add_argument("--rejected", dest="real", action="store_false",
                   help="it was not: nothing real, or something else (a cat, not a person): give your own label and "
                        "severity; a rejected look is not announced (the episode's end still tells what it was)")
    p.add_argument("--severity", type=int, required=True); p.add_argument("--label", required=True)
    p.add_argument("--report", required=True); p.add_argument("--message", default="")
    p.add_argument("--notify-now", action="store_true"); p.add_argument("--ongoing", action="store_true")
    p.add_argument("--best", choices=["sheet", "zoom", "around", "now"], default="zoom"); p.set_defaults(f=cmd_decide)
    p = sub.add_parser("say", help="a message now from Diane's session"); p.add_argument("text", nargs="+")
    p.add_argument("--to"); p.add_argument("--picture"); p.add_argument("--video")
    p.add_argument("--answer", type=int, metavar="ASK", help="the answer to chat message ASK (one answer: refused, "
                   "exit 3, when another came first); --to defaults to who wrote")
    p.add_argument("--correct", type=int, metavar="ASK", help="a correction after message ASK was answered")
    p.add_argument("--free", action="store_true", help="your own word, not an answer: never refused")
    p.add_argument("--owner-asked", action="store_true",
                   help="the owner asked for this message in their private chat (in the last 30 "
                        "minutes): it may go to a channel that takes no announcement now; logged. It is your own "
                        "word and closes nothing: to answer an open question with their OK, give --answer ASK too")
    p.set_defaults(f=cmd_say)
    p = sub.add_parser("take", help="hold an open message (ASK) or look (--look N) a few minutes more")
    p.add_argument("ask", type=int, nargs="?"); p.add_argument("--look", type=int)
    p.add_argument("--minutes", type=float, default=5)
    p.add_argument("--say", metavar="TEXT", help="a word to the person now, under the hold (not the answer)")
    p.set_defaults(f=cmd_take)
    p = sub.add_parser("close", help="a chat message (ASK) that needs no answer: closed without a word")
    p.add_argument("ask", type=int); p.add_argument("--why", default="no answer needed"); p.set_defaults(f=cmd_close)
    p = sub.add_parser("pending", help="what is open for the operator, and what was answered without it")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_pending)
    p = sub.add_parser("now", help="the situation: what goes on, what just ended, what is usual about now, "
                                   "what you hear")
    p.add_argument("--minutes", type=int); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_now)
    for name, f, text in (
            ("hear", cmd_hear, "the operator's own rule: hear of this camera and these kinds; alone: the list"),
            ("quiet", cmd_quiet, "the operator's own rule: nothing of that from that camera for a while"),
            ("expect", cmd_expect, "the operator's own rule: this will happen within a time; told either way"),
            ("remind", cmd_remind, "at that moment the local models look at the camera: told when somebody is there")):
        p = sub.add_parser(name, help=text)
        p.add_argument("cameras", nargs="?", help="Sara's camera id, several with commas, * for all")
        p.add_argument("--what", help="person,vehicle,animal,bird,cat_or_dog,other (none: anything real)")
        p.add_argument("--why", nargs="+", help="in your words: it comes back with every item")
        p.add_argument("--json", action="store_true")
        if name == "expect":
            p.add_argument("--within", required=True, help="90s, 10m, 2h")
            p.add_argument("--end", action="store_true", help="its episode's end, not its appearing")
        elif name == "remind":
            g = p.add_mutually_exclusive_group(required=True)
            g.add_argument("--in", dest="within", metavar="SPAN", help="90s, 9m, 2h from now")
            g.add_argument("--at", help="HH:MM (the next time the clock shows it)")
            p.add_argument("--always", action="store_true", help="told also when nobody is there")
        else:
            p.add_argument("--for", dest="span", help="how long: 40m, 2h, 1d (none: until dropped)")
            p.add_argument("--until", help="or until HH:MM (the next time the clock shows it)")
        if name == "quiet":
            p.add_argument("--keep-end", action="store_true", help="episodes' ends that you asked for still come")
        if name == "hear":
            p.add_argument("--end", action="store_true", help="also when its episode is over")
            p.add_argument("--only-end", action="store_true", help="only when its episode is over")
            p.add_argument("--every", help="at most one item per 5m, 15m, 1h from a camera; the rest are counted")
            p.add_argument("--follow", choices=["always", "changes", "never"],
                           help="the observer's verdict after a first word: always, only when it was not so, never")
            p.add_argument("--back", metavar="SPAN", help="also when one comes back while the episode is open, after "
                                                          "nobody was there for this long (2m)")
            p.add_argument("--from", dest="start", help="from HH:MM on (none: now)")
            p.add_argument("--drop", type=int, metavar="N", help="end rule N now")
        p.set_defaults(f=f)
    p = sub.add_parser("site", help="this site's own tools ([site] tools): alone the list; NAME ARGS... runs one")
    p.add_argument("tool", nargs="?"); p.add_argument("args", nargs=argparse.REMAINDER)
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_site)
    p = sub.add_parser("speak", help="words said aloud through a loudspeaker of the settings; alone: which there are, and "
                                     "what was said lately")
    p.add_argument("speaker", nargs="?"); p.add_argument("text", nargs="?")
    p.add_argument("--language", help="the voice's language (en, fr ...; default: the loudspeaker's, else the site's)")
    p.add_argument("--file", metavar="OUT.wav", help="only write the sound, say nothing")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_speak)
    p = sub.add_parser("listen", help="the microphones that hear Diane's name, and what was asked aloud lately")
    p.add_argument("--try", dest="try_", nargs="?", type=float, const=5.0, metavar="MINUTES",
                   help="hear them now, here, for some minutes (5): what is for her is answered aloud")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_listen)
    p = sub.add_parser("states", help="things that are in one of a few states, read in a camera's picture: a door open or "
                                      "shut; alone: each with its state now")
    p.add_argument("action", nargs="?", choices=["add", "is", "now", "place", "tell", "forget", "remove"],
                   help="add NAME CAMERA X,Y,W,H --are shut,open: watch it (where it is in the picture: left, top, width, "
                        "height, from 0 to 1); is NAME STATE: as it is now is a reference of that state; now NAME: look "
                        "at once; place NAME X,Y,W,H: the camera shows another view, it is there now; tell NAME "
                        "STATE=TIME[,change]: hear of it; forget NAME REFERENCE; remove NAME")
    p.add_argument("args", nargs="*")
    p.add_argument("--are", default="shut,open", help="add: its states, two to four words (default shut,open)")
    p.add_argument("--tell", metavar="STATE=TIME", help="add: told when it has been so for this long (open=10m; 0s: at "
                                                        "once), and when that ends; change (open=10m,change): when it "
                                                        "moved and stays so though its state reads the same")
    p.add_argument("--at", metavar="WHEN", help="is: as it was at a moment Sara still holds (HH:MM:SS, -5m)")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_states)
    p = sub.add_parser("wait", help="block until an item for the operator is there, print it, end")
    p.add_argument("--timeout", type=float, default=6600); p.add_argument("--json", action="store_true")
    p.add_argument("--check", action="store_true", help="only say, by the exit code, whether a diane wait listens (0), "
                                                        "or need not now: what the operator runs on is out of reach")
    p.set_defaults(f=cmd_wait)
    p = sub.add_parser("dev", help="the session's word to Diane's developer (TEXT, or - for standard input)")
    p.add_argument("text", nargs="+"); p.set_defaults(f=cmd_dev)
    p = sub.add_parser("operator", help="set up the operator's form and check it (setup), or see it (status)")
    p.add_argument("action", choices=["setup", "status"])
    p.add_argument("--form", choices=["console", "hosted", "listen", "wake"],
                   help="console: Claude Code in tmux (Linux); hosted: Claude Code fed by Diane (any system); "
                        "listen/wake: another agent (default: this system's)")
    p.add_argument("--model", help="the operator's model, written to [session] model (default: what is there)")
    p.add_argument("--effort", help="its effort, written to [session] effort (default: what is there)")
    p.add_argument("--remote-control", metavar="NAME", help="console: Remote Control on, shown as NAME")
    p.add_argument("--wake", nargs=argparse.REMAINDER, metavar="ARG", help="wake: the command that hands a wake to the "
                   "agent, with its arguments: the last option on the line")
    p.add_argument("--no-restart", action="store_true", help="leave the watcher running as it is")
    p.add_argument("--dry-run", action="store_true", help="say what would be done, do nothing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_operator)
    p = sub.add_parser("service", help="the watcher as a service that starts by itself (systemd on Linux, launchd on macOS, Task Scheduler on "
                                        "Windows)")
    p.add_argument("action", choices=["install", "restart", "status", "remove"], help="restart: after a change of the settings")
    p.add_argument("--dry-run", action="store_true", help="say what would be done, do nothing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_service)
    p = sub.add_parser("session", help="Diane's session (run: its host, in the foreground)")
    p.add_argument("action", choices=["start", "stop", "status", "screen", "send", "run", "deny"])
    p.add_argument("text", nargs="*"); p.set_defaults(f=cmd_session)
    a = ap.parse_args(time_values(sys.argv[1:]))
    try:
        from diane import words
        words.load_all()
        a.f(a)
    except config.SettingsError as e:           # a settings file written by hand: one line, not a traceback
        sys.exit(f"diane: {e}")


if __name__ == "__main__":
    main()
