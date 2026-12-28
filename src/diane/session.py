"""Diane's session: one lasting Claude Code session that takes the second looks and the chat.

The observer's first looks stay one-shot questions, and so does the operator's question when the session cannot
answer. The session is the operator as a colleague who stays: one Claude Code session that keeps what it saw, said
and was told today, with notes of its own (CLAUDE.md in its folder, written from src/diane/session.md the first time and
its own after that, Claude Code's memory, a journal) and Diane's commands (`diane case / decide / say / note ...`).

Claude Code runs in print mode with stream-json input and output, the way its SDK drives it: one process that reads
one user message per line on its standard input and writes every event on its standard output. A small host
(`diane session run`: under a service, or put in the background by `diane session start`) owns that process.
It hands it the lines that other processes leave in its inbox (`<folder>/run/inbox/`, one file each), keeps a
readable log of the turns (`diane session screen`) and a state file (the process, whether a turn runs, how full
the context is, a heartbeat). The same on Linux, macOS and Windows: no terminal, no screen to read, no keys to
type. A line that arrives while a turn runs is folded into that turn by Claude Code.

What reaches it is one line each, `[Camera ...]`, `[Telegram - ...]`, `[Diane] ...`, `[Developer] ...` or `[Terminal] ...`. What it
decides comes back through the commands, which keep the guardrails: the channels and their rules, quiet hours,
Events' own. Nobody reads what it writes in the session itself but the log. Its context is the last answer's usage;
/compact is sent past `compact_at` tokens: every turn re-reads the whole context.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config

log = logging.getLogger("diane.session")

COMPACT_EVERY_S = 2700.0    # /compact is asynchronous: context reads high a while after it
ASKED_FILE = "session-asked.json"   # when a group's question was handed to the session (diane say reads it)
ANSWER_WINDOW_S = 900.0     # a group hears from the session only within this long after a question there

RUN = "run"                 # the host's folder inside the session's folder
STATE, INBOX, LOG, STOP = "state.json", "inbox", "log.txt", "stop"
CLAUDE_ERR, HOST_ERR = "claude-stderr.txt", "host-stderr.txt"
BEAT_S = 5.0                # the host writes its state at least this often
STALE_S = 30.0              # a state older than this: no host runs
TICK_S = 0.3                # how often the host looks into its inbox
STOP_WAIT_S = 30.0          # a stop lets the turn under way end this long before Claude Code is ended
LOG_MAX = 2_000_000         # bytes: past this the log keeps its newer half

BOOT = ("[Diane] You start as Diane's session: read CLAUDE.md and journal/ (the newest day), run the rules command "
        "it names once, then wait for what comes. What you write here is read by nobody but Diane's log: people "
        "hear you only through Diane's commands (say, decide), the developer through dev.")

TOOL_DIRS = ("~/.local/bin", "/opt/local/bin", "/opt/homebrew/bin", "/usr/local/bin")   # installers' and MacPorts'/
                                                                                        # Homebrew's, maybe off PATH
# What a Claude Code session leaves in the environment of the commands it runs: not for a session of Diane's own
# (started by an agent's shell, it would take itself for that agent's child)
_INHERITED = re.compile(r"^(CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_CODE_(ENTRYPOINT|EXECPATH|SSE_PORT|SESSION\w*|"
                        r"CHILD\w*|MESSAGING\w*|BRIDGE\w*|STARTER\w*))$")
_NO_WINDOW = 0x08000000                     # Windows: CREATE_NO_WINDOW (no console window for Claude Code)
_DETACHED = 0x00000008 | 0x00000200         # Windows: DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_BREAKAWAY = 0x01000000                     # Windows: CREATE_BREAKAWAY_FROM_JOB (outlive an ssh session's job)
_seq = itertools.count()


def find_tool(name: str) -> str | None:
    """A program on the PATH, else in the folders its installers use (a service's PATH is short). On Windows its
    .exe or .cmd is found from the bare name."""
    name = os.path.expanduser(name)
    if os.path.dirname(name):
        return shutil.which(name)
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(os.path.expanduser(d) for d in TOOL_DIRS))


def command() -> str:
    """How a shell runs Diane's commands: the `diane` command beside this Python (`pip install -e .` puts it in the
    venv, `uv tool install` in its own), else this Python with -m diane. Forward slashes: the same path in a POSIX
    shell and in Git Bash (Claude Code's shell on Windows)."""
    py = Path(sys.executable)
    for name in ("diane.exe", "diane") if os.name == "nt" else ("diane",):
        if (py.parent / name).is_file():
            return (py.parent / name).as_posix()
    return f"{py.as_posix()} -m diane"


def one_line(text: str, limit: int | None = 1500) -> str:
    """A message as one safe line: newlines and tabs to spaces, control characters out, cut past limit (None: whole)."""
    s = re.sub(r"[\r\n\t]+", " ", text or "")
    s = "".join(ch for ch in s if ch.isprintable())
    s = re.sub(r" {2,}", " ", s).strip()
    return s if limit is None or len(s) <= limit else s[:limit - 1] + "…"


def rule_path(p: Path) -> str:
    """An absolute path as Claude Code's permission rules write one: //home/x; on Windows //c/Users/x."""
    s = str(p).replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/(.*)$", s)
    if m:
        s = f"/{m.group(1).lower()}/{m.group(2)}"
    return "/" + s


def _write(path: Path, text: str) -> bool:
    """Write a file whole (a reader sees the old text or the new one). Windows refuses to replace a file another
    process has open: a few tries."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for i in range(10):
            try:
                os.replace(tmp, path)
                return True
            except PermissionError:
                time.sleep(0.05 * (i + 1))
    except OSError as e:
        log.warning("session: %s: %s", path.name, e)
    tmp.unlink(missing_ok=True)
    return False


def _kill_tree(pid) -> None:
    """End a process and what it started (Windows: taskkill /T; elsewhere a SIGTERM, which the host passes on)."""
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], capture_output=True, timeout=30)
        else:
            os.kill(int(pid), signal.SIGTERM)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


class Session:
    """Diane's lasting Claude Code session, seen from Diane's other processes: its state, its inbox, its log."""

    def __init__(self, s: config.Settings | None = None, popen=subprocess.Popen, sleep=time.sleep):
        self.s = s or config.current()
        self.folder = Path(os.path.expanduser(self.s.session_folder))
        self.run_dir = self.folder / RUN
        self.popen, self.sleep = popen, sleep
        self.compacted = 0.0

    # -- what the host says
    def state(self) -> dict:
        for _ in range(3):                     # Windows: a read can meet the moment the file is replaced
            try:
                return json.loads((self.run_dir / STATE).read_text(encoding="utf-8"))
            except FileNotFoundError:
                return {}
            except (OSError, ValueError):
                time.sleep(0.05)
        return {}

    def alive(self) -> bool:
        """A host runs and Claude Code with it (its state was written lately)."""
        st = self.state()
        return bool(st.get("claude")) and time.time() - float(st.get("beat") or 0) < STALE_S

    def busy(self) -> bool:
        """A turn is under way (from a line handed in until Claude Code's result)."""
        st = self.state()
        return bool(st.get("claude") and st.get("busy")) and time.time() - float(st.get("beat") or 0) < STALE_S

    def context_tokens(self) -> int | None:
        """The prompt the session last sent (input + cache), from its last answer's usage."""
        n = self.state().get("context")
        return int(n) if n is not None else None

    # -- one line in
    def submit(self, line: str, item=None, limit: int | None = 1500) -> bool:
        """Hand the session one line (its inbox; the host passes it on within a moment). False when it does not
        run: the caller does it the one-shot way. item: what an outside agent would get instead (src/diane/wake.py);
        the session reads the line alone. limit: where the line is cut (None: whole, `diane session send`)."""
        if not self.alive():
            return False
        self.drop(one_line(line, limit))
        return True

    def drop(self, line: str) -> Path:
        inbox = self.run_dir / INBOX
        inbox.mkdir(parents=True, exist_ok=True)
        f = inbox / f"{time.time_ns()}-{os.getpid()}-{next(_seq):04d}.line"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(line, encoding="utf-8")
        os.replace(tmp, f)
        return f

    # -- its folder
    def prepare(self) -> None:
        """The session's folder: its CLAUDE.md (from src/diane/session.md, once: after that it is the session's own), its
        journal, and Claude Code's settings there (what it is denied, whatever the permission mode allows)."""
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
        diane = config.HOME
        text = (Path(__file__).with_name("session.md")).read_text(encoding="utf-8")
        return text.format(D=command(), skill=(diane / "skills" / "diane-operator" / "SKILL.md").as_posix(),
                           diane=diane.as_posix(), data=Path(config.DATA).as_posix(),
                           sara=Path(os.path.expanduser(self.s.sara_command)).as_posix(),
                           never=", ".join(self.s.never_touch) or "none",
                           answer_s=int(self.s.session_answer_s), language=self.s.language_name)

    def denied(self) -> list[str]:
        """Claude Code's deny rules for the session: secrets, Diane's code (the developer's), pushing."""
        diane = config.HOME
        rules = ["Read(~/.config/diane/**)", "Read(~/.claude/.credentials.json)", "Read(~/.config/anthropic/**)",
                 "Bash(git push:*)", "Bash(sudo:*)",
                 f"Read({rule_path(Path(config.DATA) / 'backups')}/cameras.ini*)"]   # copies made before 12-19
        try:                    # Sara's camera file and copies beside it: passwords; the watcher and sara read it
            ini = Path(self.s.ini_path).expanduser()
            rules += [f"Read({rule_path(ini)}*)", f"Read({rule_path(ini.parent / 'backups')}/**)"]
        except Exception:       # Sara not there to say where: the rule waits for the next folder
            pass
        for p in ("src", "tests", "docs", "deploy", "examples", "tools", "skills", "pyproject.toml", "README.md"):
            rules.append(f"Edit({rule_path(diane / p)}{'' if '.' in p else '/**'})")  # and Write
        return rules

    # -- Claude Code
    def claude(self) -> str | None:
        c = self.s.session_command
        return find_tool(c[0] if isinstance(c, list) else c)

    def command(self) -> list[str]:
        """Claude Code in print mode, fed and read as JSON lines; the account's own MCP connectors stay out."""
        c = self.s.session_command
        head = [self.claude() or c[0], *c[1:]] if isinstance(c, list) else [self.claude() or c]
        cmd = head + ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                      "--model", self.s.session_model, "--permission-mode", "auto", "--strict-mcp-config"]
        if self.s.session_effort:
            cmd += ["--effort", self.s.session_effort]
        return cmd

    def env(self) -> dict:
        """The owner's subscription (no API key), no self-update, the program's own folder on the PATH, nothing of
        the Claude Code session that may have started us."""
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") and not _INHERITED.match(k)}
        env["DISABLE_AUTOUPDATER"] = "1"
        claude = self.claude()
        first = [str(Path(claude).parent)] if claude else []
        env["PATH"] = os.pathsep.join(dict.fromkeys(first + [d for d in env.get("PATH", "").split(os.pathsep) if d]))
        return env

    # -- start and stop
    def start(self, wait_s: float = 60.0) -> str:
        """Start the host in the background unless one runs: "running", "started", or "failed: <why>"."""
        if self.alive():
            return "running"
        if not self.claude():
            c = self.s.session_command
            return (f"failed: Claude Code ({c[0] if isinstance(c, list) else c}) is not installed "
                    f"(nor in {', '.join(TOOL_DIRS)})")
        self.prepare()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / STOP).unlink(missing_ok=True)
        t0 = time.time()
        self.spawn_host()
        while time.time() - t0 < wait_s:
            self.sleep(1)
            st = self.state()
            if float(st.get("started") or 0) >= t0 - 1:
                if st.get("claude") and st.get("session_id"):
                    return "started"
                if st.get("ended"):
                    break
        return "failed: " + (self.why() or f"no word from the host in {wait_s:.0f} s")

    def spawn_host(self) -> None:
        """`diane session run`, apart from this process: its own session (POSIX) or detached, out of the job an
        ssh session puts it in when Windows allows (it ends with the ssh session otherwise)."""
        diane = config.HOME
        args = [sys.executable, "-m", "diane", "session", "run"]
        with open(self.run_dir / HOST_ERR, "ab") as err:
            kw = dict(cwd=str(diane), stdin=subprocess.DEVNULL, stdout=err, stderr=err, close_fds=True)
            if os.name == "nt":
                try:
                    self.popen(args, creationflags=_DETACHED | _BREAKAWAY, **kw)
                except OSError:
                    self.popen(args, creationflags=_DETACHED, **kw)
            else:
                self.popen(args, start_new_session=True, **kw)

    def why(self) -> str:
        """The last words of Claude Code or the host, when the session did not come up."""
        for name in (CLAUDE_ERR, HOST_ERR, LOG):
            try:
                lines = [ln.strip() for ln in (self.run_dir / name).read_text(encoding="utf-8", errors="replace")
                         .splitlines() if ln.strip()]
            except OSError:
                continue
            if lines:
                return one_line(" / ".join(lines[-3:]), 300) + f" ({name} in {self.run_dir})"
        return ""

    def stop(self, wait_s: float = STOP_WAIT_S + 15) -> str:
        """Ask the host to end the session (the turn under way may finish), and end both by force if it does not."""
        if not self.alive():
            return "not running"
        st = self.state()
        (self.run_dir / STOP).touch()
        t0 = time.time()
        while time.time() - t0 < wait_s:
            self.sleep(1)
            if not self.alive():
                return "stopped"
        for pid in (st.get("claude"), st.get("host")):      # their ids are fresh: the state was written lately
            _kill_tree(pid)
        return "stopped (ended by force)"

    def screen(self, lines: int = 60) -> str:
        """The newest lines of the session's log: what was handed in, what it said and did, each turn's end."""
        try:
            with open(self.run_dir / LOG, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200_000))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])

    def maybe_compact(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        n = self.context_tokens()
        if n is None or n < self.s.session_compact_at or now - self.compacted < COMPACT_EVERY_S or not self.alive():
            return False
        self.compacted = now
        log.info("session: context %d tokens: /compact", n)
        return self.submit("/compact")


class Host:
    """The one process that owns Claude Code's: lines in from the inbox, events out to the log and the state."""

    def __init__(self, session: Session, popen=subprocess.Popen):
        self.se, self.popen = session, popen
        self.p: subprocess.Popen | None = None
        self.st: dict = {}
        self.lock = threading.Lock()                # the state
        self.wlock = threading.Lock()               # its file: one writer at a time, the newest state last
        self.stopping = threading.Event()
        self.wrote = 0.0

    def run(self) -> int:
        """Until Claude Code ends or a stop is asked: 0 when asked, 1 when it ended by itself (a service restarts)."""
        se = self.se
        if se.alive():
            log.warning("session: a host runs already (pid %s)", se.state().get("host"))
            return 0
        se.prepare()
        (se.run_dir / INBOX).mkdir(parents=True, exist_ok=True)
        (se.run_dir / STOP).unlink(missing_ok=True)
        for f in (se.run_dir / INBOX).glob("*.line"):        # lines for a session that has ended
            f.unlink(missing_ok=True)
        self.st = {"host": os.getpid(), "claude": None, "started": time.time(), "busy": False, "context": None,
                   "session_id": None, "turns": 0}
        try:
            with open(se.run_dir / CLAUDE_ERR, "w", encoding="utf-8", errors="replace") as err:
                self.p = self.popen(se.command(), cwd=str(se.folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=err, text=True, encoding="utf-8", errors="replace", env=se.env(),
                                    bufsize=1, **({"creationflags": _NO_WINDOW} if os.name == "nt" else {}))
        except OSError as e:
            self.note(f"✗ cannot start Claude Code: {e}")
            self.st.update(ended=time.time())
            self.save()
            return 1
        self.st["claude"] = self.p.pid
        self.note(f"— started (Claude Code pid {self.p.pid}, model {se.s.session_model})")
        self.save()
        threading.Thread(target=self.read, name="session-read", daemon=True).start()
        if threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), lambda *_: self.stopping.set())
        try:
            self.send(BOOT)
            while self.p.poll() is None and not self.stopping.is_set():
                if (se.run_dir / STOP).exists():
                    self.stopping.set()
                    break
                for f in sorted((se.run_dir / INBOX).glob("*.line")):
                    try:
                        text = f.read_text(encoding="utf-8")
                        f.unlink()
                    except OSError:
                        continue
                    if text.strip():
                        self.send(text.strip())
                if time.time() - self.wrote >= BEAT_S:
                    self.save()
                time.sleep(TICK_S)
        except OSError as e:                                  # a broken pipe: Claude Code has gone
            self.note(f"✗ {e}")
        return self.end()

    def send(self, text: str) -> None:
        msg = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        self.p.stdin.write(json.dumps(msg) + "\n")           # ASCII: any language, any console code page
        self.p.stdin.flush()
        with self.lock:
            self.st["busy"] = True
        self.note("» " + one_line(text, 400))
        self.save()

    def end(self) -> int:
        asked = self.stopping.is_set()
        try:
            self.p.stdin.close()                              # Claude Code ends at the end of its input
        except OSError:
            pass
        try:
            self.p.wait(STOP_WAIT_S if asked else 5)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                _kill_tree(self.p.pid)
            else:
                self.p.terminate()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait(10)
        with self.lock:
            self.st.update(claude=None, busy=False, ended=time.time(), exit=self.p.returncode)
        (self.se.run_dir / STOP).unlink(missing_ok=True)
        self.note(f"— ended ({'asked' if asked else f'Claude Code exited with {self.p.returncode}'})")
        self.save()
        return 0 if asked else 1

    # -- what Claude Code says
    def read(self) -> None:
        for line in self.p.stdout:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            try:
                self.event(r)
            except Exception as e:
                log.exception("session: an event: %s", e)

    def event(self, r: dict) -> None:
        t, sub = r.get("type"), r.get("subtype")
        if t == "system" and sub == "init":
            with self.lock:
                self.st.update(session_id=r.get("session_id"), model=r.get("model"))
        elif t == "system" and sub == "compact_boundary":
            pre = (r.get("compact_metadata") or {}).get("pre_tokens")
            self.note(f"— compacted{f' (from {pre} tokens)' if pre else ''}")
        elif t == "assistant":
            m = r.get("message") or {}
            u = m.get("usage") or {}
            with self.lock:
                self.st["busy"] = True
                if u:
                    self.st["context"] = int(u.get("input_tokens") or 0) + \
                        int(u.get("cache_creation_input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
            for b in m.get("content") or []:
                if b.get("type") == "text" and (b.get("text") or "").strip():
                    self.note("● " + one_line(b["text"], 800))
                elif b.get("type") == "tool_use":
                    i = b.get("input") or {}
                    what = i.get("command") or i.get("file_path") or i.get("pattern") or json.dumps(i)
                    self.note(f"  ⎿ {b.get('name')}: {one_line(str(what), 300)}")
            if time.time() - self.wrote < 1:                  # a long turn: its state at most once a second
                return
        elif t == "result":
            with self.lock:
                self.st.update(busy=False, turns=int(self.st.get("turns") or 0) + 1, last_turn=time.time())
            if r.get("is_error") or sub != "success":
                self.note("✗ " + one_line(str(r.get("result") or sub or "error"), 300))
            else:
                self.note(f"✓ {float(r.get('duration_ms') or 0) / 1000:.0f} s")
        else:
            return
        self.save()

    # -- its files
    def save(self) -> None:
        with self.wlock:
            with self.lock:
                self.st["beat"] = self.wrote = time.time()
                text = json.dumps(self.st)
            _write(self.se.run_dir / STATE, text)

    def note(self, text: str) -> None:
        f = self.se.run_dir / LOG
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            if f.exists() and f.stat().st_size > LOG_MAX:
                keep = f.read_bytes()[-LOG_MAX // 2:]
                f.write_bytes(keep[keep.find(b"\n") + 1:])
            with open(f, "a", encoding="utf-8") as out:
                out.write(f"{time.strftime('%m-%d %H:%M:%S')} {text}\n")
        except OSError as e:
            log.warning("session: log: %s", e)


ISSUES = "https://github.com/ANDYwyLEE/diane/issues"


def to_developer(text: str, s: config.Settings | None = None) -> tuple[str, Path]:
    """The session's word to Diane's developer, kept as a file in its outbox (`<folder>/outbox`). When a developer
    reads that outbox on this machine ([session] developer names them), they are told by their own means; elsewhere
    an issue is the way. (how, file): how is "kept" or "github"."""
    s = s or config.current()
    out = Path(os.path.expanduser(s.session_folder)) / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    first = one_line(text, 80)
    name = time.strftime("%Y%m%d-%H%M%S-") + (re.sub(r"[^a-z0-9]+", "-", first.lower()).strip("-")[:40] or "note")
    f = out / f"{name}.md"
    f.write_text(f"# {first}\n\nFrom Diane's session, {time.strftime('%Y-%m-%d %H:%M')}\n\n{text.strip()}\n",
                 encoding="utf-8")
    return ("kept" if s.session_developer.strip() else "github"), f


# -- the lines (one each, starting with "[": a line never begins as a slash command)
def camera_line(row, why: str = "a second look") -> str:
    t = time.strftime("%H:%M:%S", time.localtime(row["t_from"]))
    return (f"[Camera {row['camera']} {t} · look {row['id']}] {why}: the first look says {row['what']}, "
            f"s{row['severity']}, «{one_line(row['label'] or '', 120)}» → case {row['id']}")


def telegram_line(who: str, text: str, where: str = "", mention: bool = False, kind: str = "",
                  files: list[str] | None = None, ask: int | None = None) -> str:
    head = f"[Telegram{'(' + kind + ')' if kind else ''} - {who}{' @' + where if where else ''}" \
           f"{(', mention=y' if mention else ', mention=n') if where else ''}{f' · ask {ask}' if ask else ''}]"
    tail = f" — files: {', '.join(files)}" if files else ""
    return f"{head} {one_line(text, 1200)}{tail}"


def asked(channel: str, when: float | None = None) -> None:
    """A group's question went to the session: it may answer there for a while (diane say checks)."""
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
        log.warning("session: %s", e)


def may_answer(channel: str, now: float | None = None, window: float = ANSWER_WINDOW_S) -> bool:
    now = time.time() if now is None else now
    try:
        d = json.loads((config.DATA / ASKED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return now - float(d.get(channel) or 0) < window


OWNER_WORD = "owner's word"     # the owner's last message in their private chat (to the session), kept like a question
OWNER_WINDOW_S = 1800.0         # diane say --owner-asked may post where nothing is announced for this long after


# -- "typing..." while the session works on a Telegram message (the way minis' poller does it: a flag file per chat,
# refreshed by the listener every 4 s, removed by `diane say` when the answer goes out)
TYPING_DIR = "typing"
TYPING_MAX_S = 300.0            # never longer than this without an answer
TYPING_GRACE_S = 10.0           # after this, typing also stops once the session's turn has ended (no answer meant)


def typing_start(chat: str) -> None:
    d = config.DATA / TYPING_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / str(chat)).touch()
    except OSError as e:
        log.warning("session: typing: %s", e)


def typing_stop(chat: str) -> None:
    try:
        (config.DATA / TYPING_DIR / str(chat)).unlink(missing_ok=True)
    except OSError:
        pass


def typing_chats(busy, now: float | None = None) -> list[str]:
    """The chats that should show "typing..." now; stale flags are removed. busy(): the session is working."""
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
