"""Diane: the monitoring assistant on Sara.

  diane run [--dry]               the standing loop (diane.service); --dry: pictures, detector and ledger, no model
  diane status [--json]           today: events, what was looked at, verdicts, incidents, money
  diane review CAMERA             the operator's review of one camera now
  diane morning [--from WHEN]     the summary of the night (default: since 19:00 yesterday)
  diane last [N] [--camera C] [--since WHEN] [--real] [--json]   the newest verdicts
  diane episodes [--day DAY | --since WHEN] [--camera C] [--min-severity N] [--family real|false] [--limit N]
                                  [--json]   what happened, one episode per happening (default: today)
  diane episode N [--json]        one episode: its fields, its looks, its picture
  diane label VERDICT right|wrong [--what WHAT] [--severity N] [--text TEXT]   the owner's word on a verdict
  diane policy [CAMERA] [--json]  the policy now (--json: with the owner's notes; all cameras in short)
  diane note CAMERA [TEXT...]     the owner's facts about a camera (* for all); --clear N removes one
  diane keep EPISODE... | --day DAY   make (again) a real episode's picture, clip and timelapse; the day's gallery
  diane gallery [DAY]             the day's page of real episodes (DATA/reports/DAY.html)
  diane notify-test               a test message on every channel of [notify]
  diane send [--channel NAME | --person HANDLE] TEXT [--picture P] [--video V]   a message now: on every
                                  automatic channel, the one named (also one with auto = false), or to a person of
                                  [chat] people_file in private (they must have pressed Start on the bot once)
  diane ask TEXT [--owner] [--picture P]   what Diane would answer in the chat (calls the chat model; prints the
                                  answer and the files it would send)
  diane telegram-setup [--wait S] after writing to your bot once (or while waiting S s for it): saves the chat
                                  id (never shown) for [notify]
  diane prune                     deletes pictures and media older than the settings keep
  diane session start|stop|status|screen|send TEXT   Diane's session: one lasting Claude Code session that takes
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
             "dropped": "dropped by the free filter", "error": "failed"}
    print("events today:", {named.get(r["status"], r["status"]): r["n"] for r in rows})
    rows = led.q("SELECT camera, COUNT(*) n, SUM(real) r FROM verdicts WHERE created>? GROUP BY camera ORDER BY n DESC", (t0,))
    for r in rows:
        print(f"  {r['camera']:<20} looked {r['n']:>4}  real {r['r'] or 0:>4}")
    n = led.q("SELECT COUNT(*) FROM incidents WHERE created>?", (t0,))[0][0]
    print(f"incidents today: {n}; spent today ${led.spent_today():.4f} of ${config.current().budget_usd_per_day:.2f}")
    print("watched:", ", ".join(config.current().cameras) or "all cameras")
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


def cmd_label(a) -> None:
    led = Ledger()
    v = led.q("SELECT event_id FROM verdicts WHERE id=?", (a.verdict,))
    if not v:
        sys.exit(f"no verdict {a.verdict}")
    led.insert("labels", event_id=v[0][0], created=time.time(), by="owner", right=int(a.word == "right"),
               what=a.what, severity=a.severity, text=a.text)
    print("noted")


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
                 if s2 else ""))
    for n in reply.get("notes") or []:
        print(n)
    print(f"picture: {reply['picture'] or '(none on the disk)'}")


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
    from diane.watch import Diane, no_model
    if no_model(config.current().operator):
        sys.exit('diane review needs an operator model, and none is set: [models.operator] has provider "none" '
                 '(give it a provider and a model: docs/INSTALL.md, section 4)')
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
    out = asker.answer(chat.Question(chat="cli", text=" ".join(a.text), owner=a.owner, pictures=a.picture or []))
    print(out.text)
    for path, cap, _ in out.photos + out.videos:
        print(f"  {cap}: {path}")
    print(f"  (${out.cost:.4f})")


def cmd_telegram_setup(a) -> None:
    """Finds the chat that wrote to the bot and writes its id where the channel reads it, without showing it."""
    import os
    from diane import notify
    s = config.current()
    ch = next((c for c in s.notify.get("channels", []) if c.get("type") == "telegram"), None)
    if ch is None:
        sys.exit("no telegram channel in [notify] (see examples/diane.example.toml)")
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
    target = Path(ch.get("chat_id_file", "~/.config/diane/telegram.chat")).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(chat["id"]) + "\n", encoding="utf-8")
    target.chmod(0o600)
    print(f"saved the {chat['type']} chat's id to {target}; now: diane notify-test")


def cmd_prune(a) -> None:
    from diane import media
    print(media.prune() or "nothing older than the settings keep")


def _whole() -> None:
    if config.split():
        sys.exit(f"Diane's files are in two places ({config.OLD_DATA} and {config.data_dir()}): a move that stopped "
                 f"before its end. Run `diane migrate` again")


def cmd_run(a) -> None:
    from diane.watch import Diane
    _whole()
    held = config.hold("run.lock")
    if held is None:
        sys.exit(f"another `diane run` works on {config.DATA} already")
    Diane(dry=a.dry).run()


def _other_disk(e: OSError) -> bool:
    import errno
    return e.errno == errno.EXDEV or getattr(e, "winerror", None) == 17


def _move(a: Path, b: Path, left: list) -> None:
    """a to b, so that a move that stopped halfway can be run again. A rename on one disk; else file by file,
    each copied under another name and renamed when it is whole (no half file has the final name). A folder
    already at b takes what it lacks; the same name at both places stays where it is (-> left). A link is made
    anew at b, pointing where it pointed."""
    b.parent.mkdir(parents=True, exist_ok=True)
    there = b.exists() or b.is_symlink()
    if a.is_symlink():
        if there:
            left.append(a)
            return
        try:
            os.symlink(os.path.realpath(a), b)
        except OSError:                 # Windows without the right to make links
            left.append(a)
            return
        a.unlink()
    elif a.is_dir():
        if not there:
            try:
                os.rename(a, b)         # one disk: at once
                return
            except OSError as e:
                if not _other_disk(e):
                    raise
            b.mkdir()
        elif not b.is_dir():
            left.append(a)
            return
        for c in sorted(a.iterdir()):
            _move(c, b / c.name, left)
        try:
            a.rmdir()
        except OSError:
            pass
    elif there:
        left.append(a)
    else:
        try:
            os.rename(a, b)
        except OSError as e:
            if not _other_disk(e):
                raise
            part = b.with_name(b.name + ".moving")
            shutil.copy2(a, part)
            os.replace(part, b)
            a.unlink()


def _size(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        try:
            return path.lstat().st_size
        except OSError:
            return 0
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _nearest(path: Path) -> Path:
    while not path.exists():
        path = path.parent
    return path


def free_bytes(path: Path) -> int:
    return shutil.disk_usage(_nearest(path)).free


def device(path: Path) -> int:
    return _nearest(path).stat().st_dev


LOCKS = ("run.lock", "session.lock")
LAST = ("ledger.sqlite3", "diane.toml")     # what says where Diane's files are (config.kept_in_checkout) moves last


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


def cmd_migrate(a) -> None:
    """What the checkout's data/ kept (Diane before 2026-12-19) to Diane's data folder, once. One that stopped
    before its end is run again and goes on: what says where Diane's files are moves last."""
    import re
    import sqlite3
    import tomllib
    old, new = config.OLD_DATA, config.data_dir()
    if os.environ.get("DIANE_DATA"):
        sys.exit(f"DIANE_DATA names Diane's folder ({config.DATA}): nothing to move")
    entries = [e for e in sorted(old.iterdir()) if e.name not in LOCKS] if old.is_dir() else []
    entries.sort(key=lambda e: LAST.index(e.name) if e.name in LAST else -1)
    if not entries:
        print(f"nothing to move: Diane keeps its files in {new}")
        return
    stop = ("stop Diane first (`diane run` and its session's host: on Linux `systemctl --user stop diane "
            "diane-session`), then run this again")
    held = []
    try:
        for folder in (old, new):               # no Diane starts on either folder while things move
            for name in LOCKS:
                h = config.hold(name, folder)
                if h is None:
                    sys.exit(stop)
                held.append(h)
        ledger = old / "ledger.sqlite3"
        if ledger.is_file() and not a.dry_run:  # one file to move: what waits in its -wal goes into it, and a
            try:                                # Diane without lock files (before 2026-12-19) shows by keeping it open
                con = sqlite3.connect(ledger, timeout=5)
                try:
                    busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
                finally:
                    con.close()
                if busy or (old / "ledger.sqlite3-shm").exists():
                    sys.exit("the ledger is open in another program (a Diane that still runs?): " + stop)
            except sqlite3.Error:
                pass
            entries = [e for e in entries if e.exists() or e.is_symlink()]
        if device(old) != device(new):
            size, free = sum(_size(e) for e in entries), free_bytes(new)
            if size + (64 << 20) > free:
                sys.exit(f"not enough room on the disk of {new}: {size / 1e9:.1f} GB to copy there, "
                         f"{free / 1e9:.1f} GB free. Nothing was moved (DIANE_DATA names a folder of your own)")
        left: list = []
        for entry in entries:
            print(f"{'would move' if a.dry_run else 'moving'} {entry} -> {new / entry.name}", flush=True)
            if not a.dry_run:
                _move(entry, new / entry.name, left)
        toml = new / "diane.toml" if (new / "diane.toml").is_file() else old / "diane.toml"
        try:
            named = (tomllib.loads(toml.read_text(encoding="utf-8")).get("session") or {}).get("folder")
        except (OSError, ValueError):
            named = None
        folder = Path(os.path.expanduser(named)) if named else new / "session"
        if not named and config.OLD_SESSION != folder and config.OLD_SESSION.is_dir():
            print(f"{'would move' if a.dry_run else 'moving'} {config.OLD_SESSION} -> {folder}")
            if not a.dry_run:
                _move(config.OLD_SESSION, folder, left)
    finally:
        for h in held:
            h.close()
    if a.dry_run:
        return
    for name in LOCKS:
        (old / name).unlink(missing_ok=True)
    try:
        old.rmdir()
    except OSError:
        pass
    notes = folder / "CLAUDE.md"                # the session's notes name the data folder: the new one now
    if notes.is_file():
        text = moved = notes.read_text(encoding="utf-8")
        for was, now in ((old.as_posix(), new.as_posix()), (str(old), str(new))):
            moved = re.sub(re.escape(was) + r"(?![\w.-])", lambda _: now, moved)
        if moved != text:
            notes.write_text(moved, encoding="utf-8")
            print(f"{notes}: names {new} now")
    for x in left:
        print(f"left where it is (that name is at the new place too): {x}   <- Diane no longer looks there: "
              f"keep one of the two by hand")
    print("done: start Diane and its session again")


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
    iid = op.record(v, out, pics)
    print(_json.dumps({"incident": iid, "look": a.look, "confirmed": a.real, "severity": out.severity,
                       "notify_now": a.notify_now}, ensure_ascii=False))


def cmd_say(a) -> None:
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
                         f"asked for this message in his private chat, add --owner-asked")
            if not session.may_answer(session.OWNER_WORD, window=session.OWNER_WINDOW_S):
                sys.exit(f"--owner-asked: the owner has not written in his private chat in the last "
                         f"{session.OWNER_WINDOW_S / 60:.0f} minutes; ask him first")
            logging.getLogger("diane").warning("say: to %s on the owner's word (a channel that takes no announcement now)", a.to)
        print({a.to: n.send_to(a.to, item)})
        session.typing_stop(getattr(ch, "chat", ""))
        return
    uid = next((u for u, p in config.people().items() if p["handle"] == a.to), None)
    tg = next((c for c in n.channels if isinstance(c, notify.TelegramChannel)), None)
    if not uid or not tg:
        sys.exit(f"no channel or person {a.to!r} (channels: {', '.join(sorted(names)) or 'none'})")
    ch = notify.TelegramChannel("person", {**tg.cfg, "chat_id": uid, "chat_id_file": None}, s.lang)
    n.channels.append(ch)
    print({a.to: n.send_to("person", item)})
    session.typing_stop(uid)


def cmd_dev(a) -> None:
    from diane import session
    text = sys.stdin.read() if a.text == ["-"] else " ".join(a.text)
    how, f = session.to_developer(text)
    if how == "kept":
        print(f"kept in {f}; {config.current().session_developer.strip()} reads the outbox on this machine")
    else:
        print(f"kept in {f}; no developer on this machine: open an issue at {session.ISSUES} (public: no addresses, "
              "passwords, tokens, ids, plates, names or pictures of people)")


def cmd_session(a) -> None:
    from diane import session
    se = session.Session()
    if a.action == "start":
        print(se.start())
    elif a.action == "run":                 # the host, in the foreground: what a service runs
        _whole()
        held = config.hold("session.lock")
        if held is None:
            sys.exit(f"another host of Diane's session works on {config.DATA} already")
        sys.exit(session.Host(se).run())
    elif a.action == "stop":
        print(se.stop())
    elif a.action == "status":
        st, n = se.state(), se.context_tokens()
        up = se.alive()
        print(f"{('running, ' + ('working on a turn' if st.get('busy') else 'waiting')) if up else 'not running'}; "
              f"context {n if n is not None else '?'} tokens; {st.get('turns') or 0} turns since "
              f"{time.strftime('%m-%d %H:%M', time.localtime(st['started'])) if st.get('started') else '?'}; "
              f"folder {se.folder}; its log: diane session screen")
    elif a.action == "screen":
        print(se.screen())
    elif a.action == "send":
        line = " ".join(a.text)
        print("sent" if se.submit(line if line.startswith("[") else "[Diane] " + line) else "not running")


AGO = re.compile(r"-\d+(?:\.\d+)?[a-z]*")       # a time ago: -30m, -2h, -3d


def time_values(argv: list[str]) -> list[str]:
    """`--since -2h` as `--since=-2h`: argparse before Python 3.14 takes a value that begins with `-` for an option
    and refuses the line."""
    out, i = [], 0
    while i < len(argv):
        if argv[i] == "--since" and i + 1 < len(argv) and AGO.fullmatch(argv[i + 1]):
            out.append(f"--since={argv[i + 1]}")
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
    p = sub.add_parser("morning"); p.add_argument("--since"); p.set_defaults(f=cmd_morning)
    p = sub.add_parser("last"); p.add_argument("n", nargs="?", type=int, default=20)
    p.add_argument("--camera"); p.add_argument("--since", help="a time ago (-2h), a time of day (14:03), a date")
    p.add_argument("--real", action="store_true", help="only looks that found something real")
    p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_last)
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
    p = sub.add_parser("migrate", help="move what the checkout's data/ kept (Diane before 2026-12-19) to Diane's data folder")
    p.add_argument("--dry-run", action="store_true"); p.set_defaults(f=cmd_migrate)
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
    p.add_argument("--to", required=True); p.add_argument("--picture"); p.add_argument("--video")
    p.add_argument("--owner-asked", action="store_true",
                   help="the owner asked for this message in his private chat (in the last 30 "
                        "minutes): it may go to a channel that takes no announcement now; logged")
    p.set_defaults(f=cmd_say)
    p = sub.add_parser("dev", help="the session's word to Diane's developer (TEXT, or - for standard input)")
    p.add_argument("text", nargs="+"); p.set_defaults(f=cmd_dev)
    p = sub.add_parser("session", help="Diane's session (run: its host, in the foreground)")
    p.add_argument("action", choices=["start", "stop", "status", "screen", "send", "run"])
    p.add_argument("text", nargs="*"); p.set_defaults(f=cmd_session)
    a = ap.parse_args(time_values(sys.argv[1:]))
    from diane import words
    words.load_all()
    a.f(a)


if __name__ == "__main__":
    main()
