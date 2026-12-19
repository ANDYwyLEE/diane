"""`diane operator setup` and `diane operator status`: the operator's form set up in one step, then checked.

The install guide says one line on every system; the differences between systems live here, where they are tested,
not in prose an agent has to read right.

- console: an interactive Claude Code session in tmux (examples/operator-session.sh) that the owner can attach to,
  with Remote Control if asked; it listens with `diane wait`. Linux with tmux.
- hosted: Claude Code in print mode, fed one line at a time by `diane session run` (src/diane/session.py). Linux,
  macOS and Windows; Remote Control is not possible in it. It is Windows' form: Diane runs natively beside Sara
  there, not inside WSL (Sara's paths, files and command would all have to cross that boundary).
- listen: another agent that runs `diane wait` in the background itself; nothing is started here.
- wake: another agent woken by a command (`[session] wake`, docs/WAKE.md); nothing is started here.

What setup writes: `[session]` in diane.toml (a copy first), the folder's deny rules (added, never taken away), a
short CLAUDE.md where there is none, and on Linux the systemd user unit of the form (the other form's unit is
stopped and disabled; `Conflicts=` keeps them apart). Then it restarts the watcher and waits until the operator
listens. A trust question or a sign-in is the owner's: setup says so and waits for nobody.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from . import config, session

FORMS = ("console", "hosted", "listen", "wake")
WINDOWS = os.name == "nt"
CONSOLE_UNIT, HOSTED_UNIT, WATCHER_UNIT = "diane-operator.service", "diane-session.service", "diane.service"
TMUX = "diane-operator"
WAIT_S = 90                 # how long setup waits for the operator to listen (Claude Code starts in some seconds)


class SetupError(RuntimeError):
    """A step that cannot be done here: the message says what is missing and whose it is to do."""


def run(cmd: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    """One command (systemctl, tmux, claude); tests replace it."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def default_form() -> str:
    if WINDOWS or sys.platform == "darwin" or not shutil.which("tmux"):
        return "hosted"
    return "console"


# -- diane.toml
def _value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(json.dumps(str(x), ensure_ascii=False) for x in v) + "]"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def toml_set(text: str, table: str, values: dict) -> str:
    """The keys of one table set to values (None: the key removed), the rest of the file as it was: comments, other
    tables, order. A table that is not there is added at the end. A value over several lines (an array) is
    replaced whole."""
    lines = text.splitlines()
    head = re.compile(r"^\s*\[\s*" + re.escape(table) + r"\s*\]\s*(#.*)?$")
    any_head = re.compile(r"^\s*\[")
    start = next((i for i, ln in enumerate(lines) if head.match(ln)), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{table}]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if any_head.match(lines[i])), len(lines))
    for key, v in values.items():
        k = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
        at = next((i for i in range(start + 1, end) if k.match(lines[i])), None)
        if at is not None:
            stop = at
            rest = lines[at].split("=", 1)[1]
            if rest.strip().startswith("[") and rest.count("[") > rest.count("]"):   # an array over several lines
                depth = rest.count("[") - rest.count("]")
                while depth > 0 and stop + 1 < end:
                    stop += 1
                    depth += lines[stop].count("[") - lines[stop].count("]")
            try:
                same = v is not None and tomllib.loads("\n".join(lines[at:stop + 1])).get(key) == \
                    (list(v) if isinstance(v, tuple) else v)
            except tomllib.TOMLDecodeError:
                same = False
            if same:                                  # the line stays as it is, with its comment
                continue
            new = [] if v is None else [f"{key} = {_value(v)}"]
            lines[at:stop + 1] = new
            end += len(new) - (stop + 1 - at)
        elif v is not None:
            last = end
            while last - 1 > start and not lines[last - 1].strip():
                last -= 1
            lines.insert(last, f"{key} = {_value(v)}")
            end += 1
    return "\n".join(lines) + "\n"


def write_settings(values: dict, dry: bool = False) -> tuple[bool, Path | None, str]:
    """[session] in diane.toml set to values, a copy of the file first; (whether it changes, the copy, what it says).
    The new file must read back with the same values, or nothing is written."""
    p = Path(os.environ.get("DIANE_CONFIG") or config.DATA / "diane.toml")
    old = p.read_text(encoding="utf-8-sig") if p.exists() else ""
    new = toml_set(old, "session", values)
    got = tomllib.loads(new).get("session") or {}
    for k, v in values.items():
        if v is not None and got.get(k) != (list(v) if isinstance(v, tuple) else v):
            raise SetupError(f"diane.toml: [session] {k} did not read back as {v!r}: nothing written")
    said = ", ".join(f"{k} = {_value(v)}" if v is not None else f"no {k}" for k, v in values.items())
    if new == old:
        return False, None, said + " (as it was)"
    if dry:
        return True, None, said
    copy = None
    if p.exists():
        copy = p.with_name(f"{p.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(p, copy)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, p)
    return True, copy, said


# -- the folder
CONSOLE_NOTES = """# Diane's operator

You are Diane's operator. Read and follow the skill file: {skill}
At each start, after a compaction or a restart: `{diane} rules` once, `{diane} pending`, then `{diane} wait` in the
background.

Your own notes go below: the owner's words (with the date and time), decisions, what is open.
"""


def prepare_folder(folder: Path, form: str, dry: bool = False) -> list[str]:
    """The deny rules (the hosted session's: secrets, Sara's cameras.ini, Diane's code, push, sudo) added to the
    folder's .claude/settings.json, never taken away; CLAUDE.md written only where there is none."""
    said = []
    se = session.Session()
    rules = se.denied()
    sp = folder / ".claude" / "settings.json"
    data = {}
    if sp.exists():
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
        except ValueError:
            raise SetupError(f"{sp} is not JSON: mend it by hand first (setup never writes over it)") from None
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    added = [r for r in rules if r not in deny]
    if added:
        said.append(f"deny rules: {len(added)} added to {sp}")
        if not dry:
            deny.extend(added)
            sp.parent.mkdir(parents=True, exist_ok=True)
            tmp = sp.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, sp)
    notes = folder / "CLAUDE.md"
    if form == "console" and not notes.exists():
        said.append(f"CLAUDE.md written in {folder} (it points to the skill file; the session keeps its notes there)")
        if not dry:
            folder.mkdir(parents=True, exist_ok=True)
            skill = config.HOME / "skills" / "diane-operator" / "SKILL.md"
            notes.write_text(CONSOLE_NOTES.format(skill=skill.as_posix(), diane=session.command()), encoding="utf-8")
    return said


def keep_conversation(folder: Path, dry: bool = False) -> str | None:
    """Moving from the hosted form to the console: the console resumes the hosted session's last conversation (the
    launcher reads FOLDER/.operator/session-id), unless it has one of its own already."""
    st = session.Session().state()
    sid = st.get("session_id")
    mine = folder / ".operator" / "session-id"
    if not sid or mine.exists() or not re.fullmatch(r"[0-9a-f-]{36}", str(sid)):
        return None
    if not dry:
        mine.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(mine.parent, 0o700)
        mine.write_text(f"{sid}\n", encoding="utf-8")
    return "the console resumes the hosted session's last conversation"


# -- Claude Code
def claude_state(command) -> tuple[str | None, bool | None]:
    """(where Claude Code is, whether it is signed in; None: it did not say)."""
    path = session.find_tool(command[0] if isinstance(command, list) else command)
    if not path:
        return None, None
    try:
        r = run([path, "auth", "status", "--json"], timeout=30)
        return path, bool(json.loads(r.stdout or "{}").get("loggedIn"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return path, None


def trusted(folder: Path) -> bool | None:
    """Whether Claude Code trusts the folder (its own or a parent's answer, in ~/.claude.json); None: unknown."""
    try:
        projects = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8")).get("projects") or {}
    except (OSError, ValueError):
        return None
    f = folder.resolve()
    return any(projects.get(str(p), {}).get("hasTrustDialogAccepted") for p in (f, *f.parents))


# -- services (Linux: systemd user units)
def units_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def diane_exe() -> str:
    exe = Path(sys.executable).parent / ("diane.exe" if WINDOWS else "diane")
    return str(exe) if exe.exists() else f"{sys.executable} -m diane"


def _arg(v) -> str:
    """One argument of a unit's line: the home folder as %h, quoted when empty or with a space."""
    v = str(v)
    home = str(Path.home())
    if v == home or v.startswith(home + "/"):
        v = "%h" + v[len(home):]
    return v if v and " " not in v else '"' + v.replace('"', '\\"') + '"'


def console_unit(folder: Path, model: str, effort: str, remote_control: str) -> str:
    launcher = config.HOME / "examples" / "operator-session.sh"
    rc = f"Environment=DIANE_REMOTE_CONTROL={remote_control}\n" if remote_control else ""
    return (f"# Diane's operator: an interactive Claude Code session in tmux (examples/operator-session.sh), written\n"
            f"# by `diane operator setup`; run it again rather than edit this file. Attach: tmux -L {TMUX} attach\n"
            f"# The way back: diane operator setup --form hosted (Conflicts= never lets both run on one folder).\n"
            f"# Restarts are bounded: at most 5 starts in 10 minutes, then it stays down until somebody looks (the\n"
            f"# fallback answers meanwhile, and three unanswered items in a row are said in Diane's log).\n"
            f"[Unit]\nDescription=Diane's operator (an interactive Claude Code session in tmux)\n"
            f"After=network-online.target\nConflicts={HOSTED_UNIT}\nStartLimitIntervalSec=600\nStartLimitBurst=5\n\n"
            f"[Service]\nType=simple\n"
            f"ExecStart={_arg(launcher)} {_arg(folder)} {_arg(model or '')} {_arg(effort or '')}\n"
            f"Restart=always\nRestartSec=30\n"
            f"Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin\n{rc}"
            f"# the tmux server is the session itself: stopping the unit ends it\n"
            f"ExecStop={shutil.which('tmux') or '/usr/bin/tmux'} -L {TMUX} kill-server\n\n[Install]\nWantedBy=default.target\n")


def hosted_unit() -> str:
    return (f"# Diane's session: Claude Code in print mode, fed by `diane session run`, written by `diane operator\n"
            f"# setup`; run it again rather than edit this file. Its log: diane session screen\n"
            f"# The host owns Claude Code's process, apart from diane.service: a restart of the watcher does not end\n"
            f"# the session. It ends by itself only when Claude Code does (a fresh one starts a minute later).\n"
            f"# The way back: diane operator setup --form console\n"
            f"[Unit]\nDescription=Diane's session: one lasting Claude Code session (diane session run)\n"
            f"After=network-online.target\nConflicts={CONSOLE_UNIT}\n\n"
            f"[Service]\nType=simple\nWorkingDirectory={_arg(config.HOME)}\n"
            f"Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin\n"
            f"ExecStart={_arg(diane_exe())} session run\nRestart=on-failure\nRestartSec=60\nKillMode=mixed\n"
            f"TimeoutStopSec=60\n\n[Install]\nWantedBy=default.target\n")


def systemd_here() -> bool:
    return sys.platform.startswith("linux") and shutil.which("systemctl") is not None and \
        run(["systemctl", "--user", "is-system-running"]).returncode in (0, 1)


def unit_active(name: str) -> bool:
    return run(["systemctl", "--user", "is-active", name]).stdout.strip() == "active"


def _meaning(text: str) -> list[str]:
    """A unit's lines without comments, blank lines and order: what systemd acts on."""
    return sorted(ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))


def install_unit(name: str, text: str, other: str, dry: bool) -> list[str]:
    """The form's unit written, the other form's stopped and disabled, this one enabled and started; a unit that
    already says the same and runs is left running."""
    said = []
    path = units_dir() / name
    same = path.exists() and _meaning(path.read_text(encoding="utf-8")) == _meaning(text)
    running = unit_active(name)
    other_on = (units_dir() / other).exists() and unit_active(other)
    if dry:
        return said + ([] if same else [f"{path} would be written"]) + \
            ([f"would stop and disable {other}"] if other_on else []) + \
            ([f"{name} runs as it is"] if same and running else [f"would enable and (re)start {name}"])
    if not same:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        said.append(f"{path} written")
        run(["systemctl", "--user", "daemon-reload"])
    if (units_dir() / other).exists():
        run(["systemctl", "--user", "disable", "--now", other])
        if other_on:
            said.append(f"{other} stopped and disabled")
    r = run(["systemctl", "--user", "enable", name])
    if same and running:
        return said + [f"{name} runs as it is (left running)"]
    r2 = run(["systemctl", "--user", "restart", name])
    if r.returncode or r2.returncode:
        raise SetupError(f"systemctl could not start {name}: {(r.stderr or r2.stderr).strip()[:300]}")
    said.append(f"{name} enabled and (re)started")
    linger = run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"]).stdout.strip()
    if linger == "no":
        said.append("note: without a login it starts after a reboot only with `loginctl enable-linger` (the owner's)")
    return said


def restart_watcher(dry: bool) -> str:
    if systemd_here() and (units_dir() / WATCHER_UNIT).exists():
        if dry:
            return f"would restart {WATCHER_UNIT}"
        run(["systemctl", "--user", "restart", WATCHER_UNIT])
        return f"{WATCHER_UNIT} restarted: it reads the new [session]"
    return "restart the watcher (stop `diane run` and start it again): it reads [session] only at its start"


# -- the whole step
def setup(form: str | None = None, model: str | None = None, effort: str | None = None, remote_control: str = "",
          wake: list[str] | None = None, restart: bool = True, dry: bool = False, wait_s: float = WAIT_S) -> list[str]:
    """Set the operator's form up, then check it; the lines say what was done, what to do, and whose it is."""
    s = config.current()
    form = form or default_form()
    if form not in FORMS:
        raise SetupError(f"form is one of {', '.join(FORMS)}")
    folder = Path(os.path.expanduser(s.session_folder))
    out = [f"form: {form}" + ("" if form != default_form() else " (this system's default)")]
    if form in ("console", "hosted"):
        path, signed = claude_state(s.session_command)
        if not path:
            raise SetupError("Claude Code is not installed: the owner installs it (https://claude.com/claude-code) "
                             "and signs in, then run this again")
        if signed is False:
            raise SetupError("Claude Code is not signed in: the owner runs `claude` once and signs in (theirs to do)")
    if form == "console":
        if not (config.HOME / "examples" / "operator-session.sh").exists():
            raise SetupError("examples/operator-session.sh is not in Diane's checkout: install Diane from a checkout "
                             "(docs/INSTALL.md, `pip install -e .`), or use --form hosted")
        if WINDOWS:
            raise SetupError("on Windows the operator is the hosted session (--form hosted): Diane runs natively "
                             "beside Sara, not inside WSL, and tmux is not there")
        if sys.platform == "darwin":
            raise SetupError("the console form runs on Linux for now; here use --form hosted")
        if not shutil.which("tmux"):
            raise SetupError("tmux is missing: install it (apt install tmux, dnf install tmux), or use --form hosted")
        if not systemd_here():
            raise SetupError("no systemd user session here to keep the console running: use --form hosted")
    if form == "wake" and not wake:
        raise SetupError("--wake COMMAND...: the command that hands a wake to the agent (docs/WAKE.md)")
    if remote_control and form != "console":
        raise SetupError("Remote Control needs the console form (Claude Code in print mode cannot take it)")
    if remote_control and not re.fullmatch(r"[A-Za-z0-9_-]+|1", remote_control):
        raise SetupError("--remote-control NAME: letters, digits, - and _")

    values = {"enabled": form == "hosted", "listen": form in ("console", "listen"),
              "wake": wake if form == "wake" else None}
    changed, copy, said = write_settings(values, dry)
    if changed and not dry:
        s = config.reload()
    out.append(f"diane.toml [session]: {said}" + (f" (the file before: {copy})" if copy else ""))
    if form in ("console", "hosted"):
        out += prepare_folder(folder, form, dry)
    if form == "console":
        kept = keep_conversation(folder, dry)
        if kept:
            out.append(kept)
        if trusted(folder) is False:
            out.append(f"the owner answers Claude Code's trust question once: tmux -L {TMUX} attach, then "
                       f"'Yes, I trust this folder' (setup answers no dialog)")
        out += install_unit(CONSOLE_UNIT, console_unit(folder, model if model is not None else s.session_model,
                                                       effort if effort is not None else s.session_effort,
                                                       remote_control), HOSTED_UNIT, dry)
    elif form == "hosted":
        if systemd_here():
            out += install_unit(HOSTED_UNIT, hosted_unit(), CONSOLE_UNIT, dry)
        elif not dry:
            out.append(session.Session().start())
            out.append("it does not start by itself after a login on this system yet: `diane session start` then")
    if restart and changed:
        out.append(restart_watcher(dry))
    elif restart:
        out.append("the watcher is left running: its [session] is as it was")
    if dry:
        return out + ["(dry run: nothing written, started or stopped)"]
    if form != "wake":
        out.append(check(form, wait_s))
    return out


def check(form: str, wait_s: float) -> str:
    """Wait until the operator listens (console), or its host runs (hosted); what is missing if not."""
    from . import wake as wake_mod
    if form == "listen":
        return "now start `diane wait` in the background in the agent (the skill file says how)"
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if form == "console" and wake_mod.listening():
            return "checked: the operator listens (diane wait runs)"
        if form == "hosted" and session.Session().alive():
            return "checked: the hosted session runs"
        if form == "console":
            screen = run(["tmux", "-L", TMUX, "capture-pane", "-p", "-t", "operator"]).stdout
            foot = "\n".join([ln for ln in screen.splitlines() if ln.strip()][-12:])      # the launcher's words
            if re.search(r"rust this folder|Do you trust the files|Please run /login|Select login method", foot):
                return f"waiting for the owner: a question on the console's screen (tmux -L {TMUX} attach)"
        time.sleep(2)
    return (f"not yet listening after {wait_s:.0f} s: `diane operator status`, and the screen "
            f"(tmux -L {TMUX} attach)" if form == "console" else
            f"not yet running after {wait_s:.0f} s: `diane session status` and `diane session screen`")


def status() -> dict:
    """Which form is set, whether its parts run, and what is open."""
    from . import asks, wake as wake_mod
    from .ledger import Ledger
    s = config.reload()
    folder = Path(os.path.expanduser(s.session_folder))
    if s.session_wake:
        form = "wake"
    elif s.session_listen:
        form = "console" if (units_dir() / CONSOLE_UNIT).exists() else "listen"
    elif s.session:
        form = "hosted"
    else:
        form = "none"
    sd = systemd_here()
    units = {u: unit_active(u) for u in (CONSOLE_UNIT, HOSTED_UNIT, WATCHER_UNIT)} if sd else {}
    rc = None
    if (units_dir() / CONSOLE_UNIT).exists():
        m = re.search(r"DIANE_REMOTE_CONTROL=(\S+)", (units_dir() / CONSOLE_UNIT).read_text(encoding="utf-8"))
        rc = m.group(1) if m else None
    try:
        open_n = len(asks.pending(Ledger(), time.time())["open"])
    except Exception:           # no ledger yet
        open_n = None
    return {"ok": True, "form": form, "folder": str(folder), "units": units,
            "listening": wake_mod.listening() if form in ("console", "listen") else None,
            "hosted_runs": session.Session().alive() if form == "hosted" else None,
            "trusted": trusted(folder) if form == "console" else None, "remote_control": rc, "open": open_n}
