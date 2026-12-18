"""Diane's mind: one lasting Claude Code session, in tmux, that takes the second looks and the chat.

The observer's first looks stay one-shot questions, and so does the operator's question when the mind cannot answer.
The mind is the operator as a colleague who stays: one session that keeps what it saw, said and was told today,
with notes of its own (CLAUDE.md in its folder, written from diane/mind.md the first time and its own after that,
Claude Code's memory, a journal) and Diane's commands (`diane.py case / decide / say / note / label ...`).

What reaches it is one line each, `[Camera ...]` or `[Telegram - ...]`, typed into its input box the way a person
would: only into an empty box (a draft or a dialog makes the line wait in a queue), the Enter on its own after a
pause and only while the box holds exactly that line. This is how a group of Claude Code sessions has been fed for
months; Claude Code folds an Enter that follows typed text too closely into the paste. What it decides comes back
through the commands, which keep the guardrails: the channels and their rules, quiet hours, Events' own.

The session lives in tmux's own server for it (`tmux -L <session>`), started by its own unit (deploy/diane-mind
.service) or `diane.py mind start`, so that a restart of the watcher does not end it; Remote Control lets the owner
open it from the Claude app. Its context is read from the transcript's last usage, and /compact is typed in past
`compact_at` tokens: every turn re-reads the whole context.
"""
from __future__ import annotations

import json
from datetime import datetime
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from . import config

log = logging.getLogger("diane.mind")

PAUSE = 0.3                 # between the typed line and its Enter
TRIES = 3                   # Enters while the box still holds our line
QUEUE_MAX_S = 900.0         # a line still waiting after this is dropped (the case falls to the one-shot question)
COMPACT_EVERY_S = 2700.0    # /compact is asynchronous: context reads high a while after it
ASKED_FILE = "mind-asked.json"   # when a group's question was handed to the mind (diane.py say reads it)
ANSWER_WINDOW_S = 900.0     # a group hears from the mind only within this long after a question there

_RULE = "────────"
_ESC = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_DIM = re.compile(r"\x1b\[2m.*?(?:\x1b\[(?:0|22)?m|$)")    # dim: Claude Code's placeholder or a suggestion
_PASTED = re.compile(r"\[Pastedtext#\d+(?:\+\d+lines?)?\]")  # a long line is drawn folded
_TRUST = re.compile(r"trust (the files in )?this folder|Do you trust", re.I)


_FIRST_RUN = re.compile(r"Choose the text style|Press Enter to continue")
_SPIN = re.compile(r"^\s*[·✢✳✶✻✽*]\s+\w[^…]*…\s*(\(.*\))?\s*$")     # Claude Code's spinner glyphs


TOOL_DIRS = ("~/.local/bin", "/opt/local/bin", "/opt/homebrew/bin", "/usr/local/bin")   # installers' and MacPorts'/
                                                                                        # Homebrew's, maybe off PATH


def find_tool(name: str) -> str | None:
    """A program on the PATH, else in the folders its installers use (a service's PATH is short)."""
    name = os.path.expanduser(name)
    if os.sep in name:
        return name if os.access(name, os.X_OK) else None
    found = shutil.which(name)
    if found:
        return found
    for d in TOOL_DIRS:
        p = Path(os.path.expanduser(d)) / name
        if os.access(p, os.X_OK):
            return str(p)
    return None


_VERSION = re.compile(r"\d+(\.\d+)+")             # Claude Code's binary named by its version (macOS: tmux shows it)


def parse_box(screen: str) -> str | None:
    """The input box's text on a `capture-pane -e` screen, whitespace removed: "" when empty, None when no box is
    drawn (a dialog is up). The box is between the last two horizontal rules; dim spans are dropped first."""
    lines = [_ESC.sub("", _OSC.sub("", _DIM.sub("", ln))) for ln in screen.splitlines()]
    rules = [i for i, ln in enumerate(lines) if ln.lstrip().startswith(_RULE)]
    if len(rules) < 2:
        return None
    body = "".join(lines[rules[-2] + 1:rules[-1]]).replace("\xa0", " ")
    body = re.sub(r"^\s*[❯>]", "", body)
    return _norm(body)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text.replace("\xa0", " "))


def one_line(text: str, limit: int = 1500) -> str:
    """A message as one safe line: newlines and tabs to spaces, control characters out, cut."""
    s = re.sub(r"[\r\n\t]+", " ", text or "")
    s = "".join(ch for ch in s if ch.isprintable())
    s = re.sub(r" {2,}", " ", s).strip()
    return s if len(s) <= limit else s[:limit - 1] + "…"


def slug(folder: Path) -> str:
    """Claude Code's name for a working folder's transcripts under ~/.claude/projects."""
    return re.sub(r"[/.]", "-", str(folder))


class Pane:
    """A Claude Code session's pane in tmux, fed one line at a time the way a person would type it."""

    def __init__(self, socket: str, name: str, run=subprocess.run, sleep=time.sleep):
        self.socket, self.name = socket, name          # -L socket: never $TMUX's server by accident
        self.run, self.sleep = run, sleep
        self.queue: deque[tuple[float, str]] = deque()
        self.lock = threading.Lock()
        self.draining = False

    # -- tmux
    def tmux(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return self.run([find_tool("tmux") or "tmux", "-L", self.socket, *args], capture_output=True, text=True,
                            timeout=15)
        except (OSError, subprocess.TimeoutExpired) as e:
            return subprocess.CompletedProcess(args, 1, "", str(e))

    def alive(self) -> bool:
        """The session is up and Claude Code is what runs in it."""
        r = self.tmux("display-message", "-p", "-t", self.name, "#{pane_current_command}")
        cmd = r.stdout.strip()
        return r.returncode == 0 and (cmd in ("claude", "node") or bool(_VERSION.fullmatch(cmd)))

    def screen(self) -> str | None:
        r = self.tmux("capture-pane", "-p", "-e", "-t", self.name)
        return r.stdout if r.returncode == 0 else None

    def box(self) -> str | None:
        sc = self.screen()
        return parse_box(sc) if sc is not None else None

    # -- one line in
    def submit(self, line: str) -> bool:
        """Hand the mind one line: typed now if its box is empty, else queued (in order) for a drainer. False when
        the mind is not running: the caller does it the one-shot way."""
        if not self.alive():
            return False
        line = one_line(line)
        with self.lock:
            self.queue.append((time.time(), line))
            if not self.draining:
                self.draining = True
                threading.Thread(target=self._drain, name="mind-drain", daemon=True).start()
        return True

    def _drain(self) -> None:
        try:
            while True:
                with self.lock:
                    while self.queue and time.time() - self.queue[0][0] > QUEUE_MAX_S:
                        _, old = self.queue.popleft()
                        log.warning("mind: a line waited %.0f min and was dropped: %s", QUEUE_MAX_S / 60, old[:80])
                    if not self.queue:
                        self.draining = False
                        return
                    line = self.queue[0][1]
                how = self.type_line(line)
                if how == "submitted":
                    with self.lock:
                        if self.queue and self.queue[0][1] == line:
                            self.queue.popleft()
                    continue
                if how == "gone":
                    with self.lock:
                        self.queue.clear()
                        self.draining = False
                    return
                self.sleep(2)                               # a draft, a dialog: wait for an empty box
        except Exception as e:
            log.exception("mind: drain: %s", e)
            with self.lock:
                self.draining = False

    def type_line(self, line: str) -> str:
        """submitted | busy (no empty box) | mixed (someone typed meanwhile) | stuck | gone (not running)."""
        if not self.alive():
            return "gone"
        if self.box() != "":
            return "busy"
        if self.tmux("send-keys", "-t", self.name, "-l", "--", line).returncode != 0:
            return "gone"
        want = _norm(line)

        def ours(b):
            return b == want or (b is not None and _PASTED.fullmatch(b) is not None)

        for i in range(TRIES):
            self.sleep(PAUSE)
            b = self.box()
            for _ in range(5):                              # not redrawn yet
                if i > 0 or b != "":
                    break
                self.sleep(PAUSE)
                b = self.box()
            if not ours(b):
                if i > 0 and (b is None or want not in b) and not _PASTED.search(b or ""):
                    return "submitted"
                return "mixed"
            self.tmux("send-keys", "-t", self.name, "Enter")
        self.sleep(PAUSE)
        b = self.box()
        if ours(b):
            return "stuck"
        return "submitted" if (b is None or want not in b) and not _PASTED.search(b or "") else "mixed"

    def busy(self) -> bool:
        """Claude Code is working on a turn: its spinner line ("✶ Wrangling… (3s · …)") shows above the box; a finished
        turn leaves "✻ Baked for 3s · done 4:16 PM"."""
        sc = self.screen()
        if not sc:
            return False
        lines = [_ESC.sub("", _OSC.sub("", x)).replace("\xa0", " ") for x in sc.splitlines()]
        rules = [i for i, x in enumerate(lines) if _RULE in x]
        above = lines[:rules[-2]] if len(rules) >= 2 else lines
        return any(_SPIN.match(x) for x in above[-6:])

    def deliver(self, line: str, wait_s: float = 60.0) -> str:
        """Type one line now, waiting up to wait_s for an empty box (a short-lived command has no drainer):
        "submitted", "gone", or the last obstacle ("busy", "mixed", "stuck")."""
        line = one_line(line)
        t0, how = time.time(), "gone"
        while True:
            how = self.type_line(line)
            if how in ("submitted", "gone") or time.time() - t0 >= wait_s:
                return how
            self.sleep(2)


class Mind(Pane):
    def __init__(self, s: config.Settings | None = None, run=subprocess.run, sleep=time.sleep):
        self.s = s or config.current()
        super().__init__(self.s.mind_session, self.s.mind_session, run, sleep)
        self.folder = Path(os.path.expanduser(self.s.mind_folder))
        self.compacted = 0.0

    # -- start and stop
    def prepare(self) -> None:
        """The mind's folder: its CLAUDE.md (from diane/mind.md, once: after that it is the mind's own), its journal,
        and Claude Code's settings there (what it is denied, whatever the permission mode allows)."""
        (self.folder / "journal").mkdir(parents=True, exist_ok=True)
        notes = self.folder / "CLAUDE.md"
        if not notes.exists():
            notes.write_text(self.first_notes(), encoding="utf-8")
        settings = self.folder / ".claude" / "settings.json"
        if not settings.exists():
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps({"permissions": {"deny": self.denied()}}, indent=2) + "\n",
                                encoding="utf-8")

    def first_notes(self) -> str:
        diane = Path(__file__).resolve().parent.parent
        py = diane / "venv" / "bin" / "python"
        text = (Path(__file__).with_name("mind.md")).read_text(encoding="utf-8")
        return text.format(D=f"{py if py.exists() else 'python3'} {diane / 'diane.py'}", diane=diane,
                           data=config.DATA, sara=os.path.expanduser(self.s.sara_command),
                           never=", ".join(self.s.never_touch) or "none",
                           answer_s=int(self.s.mind_answer_s), language=self.s.language_name)

    def denied(self) -> list[str]:
        """Claude Code's deny rules for the mind: secrets, Diane's code (the developer's), pushing."""
        diane = Path(__file__).resolve().parent.parent
        rules = ["Read(~/.config/diane/**)", "Read(~/.claude/.credentials.json)", "Read(~/.config/anthropic/**)",
                 "Bash(git push:*)", "Bash(sudo:*)"]
        for p in ("diane", "tests", "docs", "deploy", "examples", "tools", "diane.py", "README.md"):
            rules.append(f"Edit(/{diane / p}{'' if p.endswith(('.py', '.md')) else '/**'})")   # Edit covers Write
        return rules

    def command(self) -> list[str]:
        boot = ("[Diane] You start as Diane's mind: read CLAUDE.md and journal/ (the newest day), run the rules "
                "command it names once, then wait for what comes.")
        cmd = ["env", "-u", "ANTHROPIC_API_KEY", "-u", "ANTHROPIC_AUTH_TOKEN", "DISABLE_AUTOUPDATER=1",
               find_tool(self.s.mind_command) or self.s.mind_command, "--model", self.s.mind_model,
               "--permission-mode", "auto"]
        if self.s.mind_effort:
            cmd += ["--effort", self.s.mind_effort]
        if self.s.mind_remote_control:
            cmd += ["--remote-control", self.name]
        return cmd + [boot]

    def start(self, wait_s: float = 60.0) -> str:
        """Start the session unless it runs: "running", "started", or "failed: <why>"."""
        if self.alive():
            return "running"
        tmux, claude = find_tool("tmux"), find_tool(self.s.mind_command)
        if not tmux:
            return "failed: tmux is not installed (nor in " + ", ".join(TOOL_DIRS) + ")"
        if not claude:
            return f"failed: Claude Code ({self.s.mind_command}) is not installed (nor in {', '.join(TOOL_DIRS)})"
        self.prepare()
        self.tmux("kill-session", "-t", self.name)       # a session whose Claude Code ended
        path = os.pathsep.join(dict.fromkeys([str(Path(tmux).parent), str(Path(claude).parent),
                                              *os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep)]))
        r = self.tmux("new-session", "-d", "-s", self.name, "-x", "200", "-y", "50", "-c", str(self.folder),
                      "-e", f"PATH={path}", *self.command())
        if r.returncode != 0:
            return f"failed: {r.stderr.strip()[:200]}"
        self.tmux("set-option", "-g", "focus-events", "on")    # Claude Code asks for it
        t0, plain = time.time(), ""
        while time.time() - t0 < wait_s:                 # a first start asks things: on a new machine the text style
            self.sleep(2)                                # and the security notes, in a new folder whether to trust it
            sc = self.screen() or ""
            plain = _ESC.sub("", _OSC.sub("", sc))
            if _TRUST.search(plain):                     # our own folder: "Yes, I trust this folder", not the default
                chosen = next((ln for ln in plain.splitlines() if "❯" in ln), "")
                self.tmux("send-keys", "-t", self.name, "Enter" if re.search(r"\bYes\b", chosen) else "Down")
                continue
            if _FIRST_RUN.search(plain):                 # the default text style; the notes: Enter to continue
                self.tmux("send-keys", "-t", self.name, "Enter")
                continue
            if parse_box(sc) is not None and self.alive():
                return "started"
        if self.alive() and parse_box(self.screen() or "") is not None:
            return "started"
        shown = next((ln.strip() for ln in reversed(plain.splitlines()) if re.search(r"[A-Za-z]{3}", ln)), "")
        return (f"failed: Claude Code did not come up; its screen ends with «{shown[:120]}» "
                f"(diane.py mind screen; answer it in: {self.attach_line()}, then mind start again)")

    def attach_line(self) -> str:
        return f"tmux -L {self.socket} attach -t {self.name}"

    def plain_screen(self, lines: int = 60) -> str:
        """What the session shows, without colours: what a person attached to it would read."""
        sc = _ESC.sub("", _OSC.sub("", self.screen() or ""))
        return "\n".join([ln.rstrip() for ln in sc.splitlines() if ln.strip()][-lines:])

    def stop(self) -> str:
        r = self.tmux("kill-session", "-t", self.name)
        return "stopped" if r.returncode == 0 else "not running"

    # -- context
    def _transcript_tail(self) -> list[str] | None:
        d = Path.home() / ".claude" / "projects" / slug(self.folder)
        try:
            newest = max(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
            with open(newest, "rb") as f:
                f.seek(max(0, newest.stat().st_size - 400_000))
                return f.read().decode("utf-8", "replace").splitlines()
        except (OSError, ValueError):
            return None

    def console_word(self) -> float | None:
        """When a person last typed into the session's console (tmux or Remote Control: the owner; every line Diane
        and its developer type begins with "[", and /compact with "/"), from its newest transcript."""
        for ln in reversed(self._transcript_tail() or []):
            if '"user"' not in ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("type") != "user" or r.get("isMeta"):
                continue
            c = (r.get("message") or {}).get("content")
            texts = [c] if isinstance(c, str) else [b.get("text", "") for b in (c or [])
                                                   if isinstance(b, dict) and b.get("type") == "text"]
            if any(t.strip() and not t.lstrip().startswith(("[", "/", "<")) for t in texts):
                try:
                    return datetime.fromisoformat(str(r.get("timestamp")).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    return None
        return None

    def context_tokens(self) -> int | None:
        """The prompt the session last sent (input + cache), from its newest transcript's last assistant usage."""
        tail = self._transcript_tail()
        if tail is None:
            return None
        for ln in reversed(tail):
            if '"usage"' not in ln or '"assistant"' not in ln:
                continue
            try:
                u = (json.loads(ln).get("message") or {}).get("usage") or {}
            except ValueError:
                continue
            return int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + \
                int(u.get("cache_read_input_tokens") or 0)
        return None

    def maybe_compact(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        n = self.context_tokens()
        if n is None or n < self.s.mind_compact_at or now - self.compacted < COMPACT_EVERY_S or not self.alive():
            return False
        self.compacted = now
        log.info("mind: context %d tokens: /compact", n)
        return self.submit("/compact")


ISSUES = "https://github.com/ANDYwyLEE/diane/issues"


def to_developer(text: str, s: config.Settings | None = None, pane: Pane | None = None,
                 wait_s: float = 60.0) -> tuple[str, Path]:
    """The mind's word to Diane's developer: kept as a file in its outbox, and, when the developer's session runs on
    this machine ([mind] developer = "tmux:SESSION"), announced there by one line that names the file (never its
    contents: a line lands as if typed by a person). (how, file): how is "submitted", "queued" (the file waits, the
    session was busy or down) or "github" (no developer here: an issue is the way)."""
    s = s or config.current()
    out = Path(os.path.expanduser(s.mind_folder)) / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    first = one_line(text, 80)
    name = time.strftime("%Y%m%d-%H%M%S-") + (re.sub(r"[^a-z0-9]+", "-", first.lower()).strip("-")[:40] or "note")
    f = out / f"{name}.md"
    f.write_text(f"# {first}\n\nFrom Diane's mind, {time.strftime('%Y-%m-%d %H:%M')}\n\n{text.strip()}\n",
                 encoding="utf-8")
    target = s.mind_developer.strip()
    if not target.startswith("tmux:"):
        return "github", f
    pane = pane or Pane("default", target[5:])
    how = pane.deliver(f"[Diane → developer] {f}", wait_s)
    return ("submitted" if how == "submitted" else "queued"), f


# -- the lines (one each, starting with "[": a line never begins as a slash command)
def camera_line(row, why: str = "a second look") -> str:
    t = time.strftime("%H:%M:%S", time.localtime(row["t_from"]))
    return (f"[Camera {row['camera']} {t} · look {row['id']}] {why}: the first look says {row['what']}, "
            f"s{row['severity']}, «{one_line(row['label'] or '', 120)}» → case {row['id']}")


def telegram_line(who: str, text: str, where: str = "", mention: bool = False, kind: str = "",
                  files: list[str] | None = None) -> str:
    head = f"[Telegram{'(' + kind + ')' if kind else ''} - {who}{' @' + where if where else ''}" \
           f"{(', mention=y' if mention else ', mention=n') if where else ''}]"
    tail = f" — files: {', '.join(files)}" if files else ""
    return f"{head} {one_line(text, 1200)}{tail}"


def asked(channel: str, when: float | None = None) -> None:
    """A group's question went to the mind: it may answer there for a while (diane.py say checks)."""
    p = config.DATA / ASKED_FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        d = {}
    d[channel] = time.time() if when is None else when
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d), encoding="utf-8")
    except OSError as e:
        log.warning("mind: %s", e)


def may_answer(channel: str, now: float | None = None, window: float = ANSWER_WINDOW_S) -> bool:
    now = time.time() if now is None else now
    try:
        d = json.loads((config.DATA / ASKED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return now - float(d.get(channel) or 0) < window


OWNER_WORD = "owner's word"     # the owner's last message in his private chat (to the mind), kept like a question
OWNER_WINDOW_S = 1800.0         # diane.py say --owner-asked may post where nothing is announced for this long after


# -- "typing..." while the mind works on a Telegram message (the way minis' poller does it: a flag file per chat,
# refreshed by the listener every 4 s, removed by `diane.py say` when the answer goes out)
TYPING_DIR = "typing"
TYPING_MAX_S = 300.0            # never longer than this without an answer
TYPING_GRACE_S = 10.0           # after this, typing also stops once the mind's turn has ended (no answer meant)


def typing_start(chat: str) -> None:
    d = config.DATA / TYPING_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / str(chat)).touch()
    except OSError as e:
        log.warning("mind: typing: %s", e)


def typing_stop(chat: str) -> None:
    try:
        (config.DATA / TYPING_DIR / str(chat)).unlink(missing_ok=True)
    except OSError:
        pass


def typing_chats(busy, now: float | None = None) -> list[str]:
    """The chats that should show "typing..." now; stale flags are removed. busy(): the mind is working."""
    now = time.time() if now is None else now
    d = config.DATA / TYPING_DIR
    out, idle = [], None
    for f in (sorted(d.iterdir()) if d.is_dir() else []):
        try:
            age = now - f.stat().st_mtime
        except OSError:
            continue
        if age > TYPING_GRACE_S and idle is None:
            idle = not busy()
        if age > TYPING_MAX_S or (age > TYPING_GRACE_S and idle):
            f.unlink(missing_ok=True)
        else:
            out.append(f.name)
    return out
