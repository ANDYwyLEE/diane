"""`diane operator setup` and `diane operator status`: the operator's form set up in one step, then checked.

The install guide says one line on every system; the differences between systems live here, where they are tested,
not in prose an agent has to read right.

- console: an interactive Claude Code session in tmux (examples/operator-session.sh) that the owner can attach to,
  with Remote Control if asked; it listens with `diane wait`. Linux and macOS with tmux.
- hosted: Claude Code in print mode, fed one line at a time by `diane session run` (src/diane/session.py). Linux,
  macOS and Windows; Remote Control is not possible in it. It is Windows' form: Diane runs natively beside Sara
  there, not inside WSL (Sara's paths, files and command would all have to cross that boundary).
- listen: another agent that runs `diane wait` in the background itself; nothing is started here.
- wake: another agent woken by a command (`[session] wake`, docs/WAKE.md); nothing is started here.

What setup writes: `[session]` in diane.toml (a copy first), the folder's deny rules (added, never taken away), a
short CLAUDE.md where there is none, and the form's service (service.py: a systemd user unit on Linux, a launchd
agent on macOS, a task of Task Scheduler on Windows; the other form's is stopped and put out of use). Then it restarts the watcher and waits until the
operator listens. A trust question or a sign-in is the owner's: setup says so and waits for nobody.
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

from . import config, service, session

FORMS = ("console", "hosted", "listen", "wake")
WINDOWS = os.name == "nt"
TMUX = "diane-operator"
WAIT_S = 90                 # how long setup waits for the operator to listen (Claude Code starts in some seconds)


DRY = "dry run: what would be done here (nothing is written, started or stopped):"   # first, so no line reads as done


class SetupError(RuntimeError):
    """A step that cannot be done here: the message says what is missing and whose it is to do."""


def run(cmd: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    """One command (tmux, claude); tests replace it."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def tmux() -> str | None:
    """tmux on the PATH, or where MacPorts and Homebrew put it (a service's and an ssh session's PATH are short)."""
    return session.find_tool("tmux")


def console_screen(lines: int = 60) -> str | None:
    """What the console shows now, as text; None where no console of the operator's runs (no tmux, no server)."""
    t = tmux()
    if not t:
        return None
    try:
        r = run([t, "-L", TMUX, "capture-pane", "-p", "-t", "operator"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    rows = [ln.rstrip() for ln in r.stdout.splitlines()]
    while rows and not rows[-1]:
        rows.pop()
    return "\n".join(rows[-lines:])


def default_form() -> str:
    if WINDOWS or not tmux() or service.manager() is None:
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
As the console (an interactive session that listens): at each start, after a compaction or a restart, run
`{diane} rules` once, `{diane} pending`, then `{diane} wait` in the background. As the hosted session (Diane hands
you each item as a line): do what the first line says; no `diane wait` there.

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
        said.append(f"deny rules: {len(added)} {'to add' if dry else 'added'} to {sp}")
        if not dry:
            deny.extend(added)
            sp.parent.mkdir(parents=True, exist_ok=True)
            tmp = sp.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, sp)
    notes = folder / "CLAUDE.md"
    if form == "console" and not notes.exists():
        said.append(f"CLAUDE.md {'to write' if dry else 'written'} in {folder} (it points to the skill file; the session "
                    f"keeps its notes there)")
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
    return ("the console would resume" if dry else "the console resumes") + " the hosted session's last conversation"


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


# -- the services
def diane_cmd() -> list[str]:
    exe = Path(sys.executable).parent / ("diane.exe" if WINDOWS else "diane")
    return [str(exe)] if exe.exists() else [sys.executable, "-m", "diane"]


def watcher_service() -> service.Service:
    env = {"PYTHONUNBUFFERED": "1"}
    if sys.platform == "darwin":                # launchd's own PATH has neither sara nor ffmpeg nor claude
        env["PATH"] = service.path_env()
    return service.Service(
        service.WATCHER, "Diane: the monitoring assistant on Sara", [*diane_cmd(), "run"], cwd=config.HOME, env=env,
        comment="Diane's watcher (diane run), written by `diane service install`; run it again rather than edit\n"
                "this file.")


def console_service(folder: Path, model: str, effort: str, remote_control: str) -> service.Service:
    env = {"PATH": service.path_env()}
    if sys.platform == "darwin" and not os.environ.get("LANG", "").lower().endswith(("utf-8", "utf8")):
        env["LANG"] = "en_US.UTF-8"             # launchd gives none: the session's commands print in UTF-8
    if remote_control:
        env["DIANE_REMOTE_CONTROL"] = remote_control
    return service.Service(
        service.CONSOLE, "Diane's operator (an interactive Claude Code session in tmux)",
        [config.HOME / "examples" / "operator-session.sh", folder, model or "", effort or ""], env=env,
        always=True, restart_s=30, burst=(5, 600), conflicts=service.HOSTED,
        stop=[tmux() or "/usr/bin/tmux", "-L", TMUX, "kill-server"],      # the tmux server is the session itself
        comment=f"Diane's operator: an interactive Claude Code session in tmux (examples/operator-session.sh), written\n"
                f"by `diane operator setup`; run it again rather than edit this file. Attach: tmux -L {TMUX} attach\n"
                f"The way back: diane operator setup --form hosted (the two never run on one folder).\n"
                f"On Linux restarts are bounded: at most 5 starts in 10 minutes, then it stays down until somebody\n"
                f"looks (the fallback answers meanwhile, and three unanswered items in a row are said in Diane's log).")


def hosted_service() -> service.Service:
    return service.Service(
        service.HOSTED, "Diane's session: one lasting Claude Code session (diane session run)",
        [*diane_cmd(), "session", "run"], cwd=config.HOME, env={} if WINDOWS else {"PATH": service.path_env()},
        restart_s=60,
        conflicts=service.CONSOLE, mixed=True, stop_s=60,
        comment="Diane's session: Claude Code in print mode, fed by `diane session run`, written by `diane operator\n"
                "setup`; run it again rather than edit this file. Its log: diane session screen\n"
                "The host owns Claude Code's process, apart from the watcher: a restart of the watcher does not end\n"
                "the session. It ends by itself only when Claude Code does (a fresh one starts a minute later).\n"
                "The way back: diane operator setup --form console")


def hosted_by_hand() -> bool:
    """A hosted session runs that the service did not start (`diane session start`): it holds the session's lock,
    and the service's own could not start beside it."""
    return session.Session().alive() and not service.active(service.HOSTED)


def restart_watcher(dry: bool) -> str:
    if service.exists(service.WATCHER):
        if dry:
            return f"would restart {service.WATCHER}"
        service.restart(service.WATCHER)
        return f"{service.WATCHER} restarted: it reads the new [session]"
    return "restart the watcher (stop `diane run` and start it again): it reads [session] only at its start"


def install_watcher(dry: bool = False) -> list[str]:
    """`diane service install`: the watcher as a service that starts by itself."""
    if service.manager() is None:
        raise SetupError("no service manager answers here (systemd's user manager on Linux, launchd on macOS, Task "
                         "Scheduler on Windows): run `diane run` in a terminal, or in the background as "
                         "docs/INSTALL.md says")
    from .read import lock_held
    by_hand = lock_held("run.lock") and not service.active(service.WATCHER)
    try:
        out = service.install(watcher_service(), dry)
    except service.ServiceError as e:
        raise SetupError(str(e)) from None
    if by_hand:
        out.append("a `diane run` started by hand runs now, and only one watcher runs at a time: end that one (its "
                   "terminal, or its process); the service's own takes over within half a minute")
    return ([DRY] if dry else []) + out


# -- the whole step
def setup(form: str | None = None, model: str | None = None, effort: str | None = None, remote_control: str = "",
          wake: list[str] | None = None, restart: bool = True, dry: bool = False, wait_s: float = WAIT_S) -> list[str]:
    """Set the operator's form up, then check it; the lines say what was done, what to do, and whose it is."""
    s = config.current()
    chosen = not form                       # setup's own choice: its reason is said where it is not the usual one
    form = form or default_form()
    if form not in FORMS:
        raise SetupError(f"form is one of {', '.join(FORMS)}")
    folder = Path(os.path.expanduser(s.session_folder))
    why = "" if form != default_form() else " (this system's default)"
    if chosen and form == "hosted" and not WINDOWS and not tmux() and service.manager() is not None:
        # a fresh agent on a Linux PC without tmux got the hosted form and could not tell why (12-19)
        why = (" (chosen because tmux is not installed here: with tmux, this system's default is the console, which "
               "the owner can open and reach by Remote Control. For the console: install tmux (Linux: apt install "
               "tmux or dnf install tmux; macOS: sudo port install tmux or brew install tmux) and run this again)")
    out = [f"form: {form}{why}"]
    if form in ("console", "hosted"):
        path, signed = claude_state(s.session_command)
        if not path:
            raise SetupError("Claude Code is not installed: the owner installs it (https://claude.com/claude-code) "
                             "and signs in, then run this again")
        if signed is False and sys.platform == "darwin":
            # On a Mac the sign-in is in the login keychain: a terminal over ssh often cannot open it, and Claude
            # Code says "not signed in" there while the owner's login session, where the service runs, is signed in.
            out.append("Claude Code's sign-in cannot be read from this terminal (on a Mac it is in the login "
                       "keychain, which the owner's login session opens): if the operator asks for a sign-in, "
                       "that is the owner's to do, at the Mac")
        elif signed is False:
            raise SetupError("Claude Code is not signed in: the owner runs `claude` once and signs in (theirs to do)")
    if form == "console":
        if not (config.HOME / "examples" / "operator-session.sh").exists():
            raise SetupError("examples/operator-session.sh is not in Diane's checkout: install Diane from a checkout "
                             "(docs/INSTALL.md, `pip install -e .`), or use --form hosted")
        if WINDOWS:
            raise SetupError("on Windows the operator is the hosted session (--form hosted): Diane runs natively "
                             "beside Sara, not inside WSL, and tmux is not there")
        if not tmux():
            raise SetupError("tmux is missing: install it (Linux: apt install tmux or dnf install tmux; macOS: "
                             "sudo port install tmux or brew install tmux), or use --form hosted")
        if service.manager() is None:
            raise SetupError("no service manager answers here to keep the console running (systemd's user manager "
                             "on Linux, launchd on macOS): use --form hosted")
    if form == "wake" and not wake:
        raise SetupError("--wake COMMAND...: the command that hands a wake to the agent (docs/WAKE.md)")
    if remote_control and form != "console":
        raise SetupError("Remote Control needs the console form (Claude Code in print mode cannot take it)")
    if remote_control and not re.fullmatch(r"[A-Za-z0-9_-]+|1", remote_control):
        raise SetupError("--remote-control NAME: letters, digits, - and _")

    values = {"enabled": form == "hosted", "listen": form in ("console", "listen"),
              "wake": wake if form == "wake" else None}
    if model is not None:                       # asked for here: kept in [session], where both forms read them
        values["model"] = model
    if effort is not None:
        values["effort"] = effort
    changed, copy, said = write_settings(values, dry)
    if changed and not dry:
        s = config.reload()
    out.append(f"diane.toml [session]: {said}" + (f" (the file before: {copy})" if copy else ""))
    if form in ("console", "hosted"):
        out += prepare_folder(folder, form, dry)
    try:
        if form == "console":
            kept = keep_conversation(folder, dry)
            if kept:
                out.append(kept)
            if trusted(folder) is False:
                out.append(f"the owner answers Claude Code's trust question once: tmux -L {TMUX} attach, then "
                           f"'Yes, I trust this folder': the arrow down first, then Enter (Enter alone takes the "
                           f"first line, 'No, exit', and Claude Code ends; setup answers no dialog)")
            out += service.install(console_service(folder, model if model is not None else s.session_model,
                                                   effort if effort is not None else s.session_effort,
                                                   remote_control), dry)
        elif form == "hosted":
            if service.manager():
                if hosted_by_hand():
                    out.append("a hosted session started by hand runs: " + (
                        "it would be stopped (the service runs it from now on)" if dry else
                        f"{session.Session().stop()} (the service runs it from now on)"))
                out += service.install(hosted_service(), dry)
            elif dry:
                out.append("would start the hosted session in the background (diane session start)")
            else:
                out.append(f"the hosted session: {session.Session().start()}")
                out.append("it does not start by itself after a login on this system yet: `diane session start` then")
        else:                                   # another agent is the operator: Diane's own session ends
            for own in (service.CONSOLE, service.HOSTED):
                if service.manager() and service.file(own).exists():
                    out += service.remove(own, dry)
            if session.Session().alive():
                out.append("the hosted session would be stopped" if dry else
                           f"the hosted session: {session.Session().stop()}")
        if restart and changed:
            out.append(restart_watcher(dry))
        elif restart:
            out.append("the watcher is left running: its [session] is as it was")
    except service.ServiceError as e:
        raise SetupError(str(e)) from None
    if dry:
        return [DRY] + out
    if form != "wake":
        out.append(check(form, wait_s))
    return out


# What Claude Code asks a person on the console's screen: the folder's trust, the sign-in, and at its first start in
# a terminal on a machine the look of the text ("... to navigate · enter to continue"; seen on a Linux PC whose owner
# had signed in with `claude auth login` and never opened it, 12-19).
QUESTION = re.compile(r"rust this folder|Do you trust the files|Please run /login|Select login method|"
                      r"to navigate|[Ee]nter to continue")


def waiting_now() -> bool:
    """A `diane wait` runs at this moment. Stricter than the watcher's own `listening`, which also counts one that
    ended lately: after a restart that would be the session before."""
    from . import wake
    from .read import lock_held
    return lock_held(wake.WAIT_LOCK)


def check(form: str, wait_s: float) -> str:
    """Wait until the operator listens (console), or its host runs (hosted); what is missing if not."""
    if form == "listen":
        return "now start `diane wait` in the background in the agent (the skill file says how)"
    if form == "console" and sys.platform == "darwin" and not service.loaded(service.CONSOLE):
        return "not started yet: it starts when the owner logs in at this Mac; then `diane operator status`"
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if form == "hosted" and session.Session().alive():
            return "checked: the hosted session runs"
        if form == "console":
            screen = run([tmux() or "tmux", "-L", TMUX, "capture-pane", "-p", "-t", "operator"]).stdout
            foot = "\n".join([ln for ln in screen.splitlines() if ln.strip()][-12:])      # the launcher's words
            if QUESTION.search(foot):
                return (f"waiting for the owner: a question on the console's screen (tmux -L {TMUX} attach). It is "
                        "Claude Code's own, and theirs to answer: at its first start on a machine the look of the "
                        "text, then whether it trusts the folder (its first line is 'No, exit': the arrow down, "
                        "then Enter), or the sign-in. `diane session screen` shows it; after their answer: "
                        "`diane operator status`")
            if waiting_now():
                return "checked: the operator listens (diane wait runs)"
        time.sleep(2)
    return (f"not yet listening after {wait_s:.0f} s: `diane operator status`, and the screen (`diane session "
            f"screen`; attached: tmux -L {TMUX} attach)" if form == "console" else
            f"not yet running after {wait_s:.0f} s: `diane session status` and `diane session screen`")


def status() -> dict:
    """Which form is set, whether its parts run, and what is open."""
    from . import asks, wake as wake_mod
    from .ledger import Ledger
    s = config.reload()
    folder = Path(os.path.expanduser(s.session_folder))
    console = service.file(service.CONSOLE).exists()
    if s.session_wake:
        form = "wake"
    elif s.session_listen:
        form = "console" if console else "listen"
    elif s.session:
        form = "hosted"
    else:
        form = "none"
    names = (service.HOSTED, service.WATCHER) if WINDOWS else (service.CONSOLE, service.HOSTED, service.WATCHER)
    services = {n: service.active(n) for n in names} if service.manager() else {}
    try:
        open_n = len(asks.pending(Ledger(), time.time())["open"])
    except Exception:           # no ledger yet
        open_n = None
    return {"ok": True, "form": form, "folder": str(folder), "manager": service.manager(), "services": services,
            "listening": wake_mod.listening() if form in ("console", "listen") else None,
            "hosted_runs": session.Session().alive() if form == "hosted" else None,
            "trusted": trusted(folder) if form == "console" else None,
            "remote_control": service.says(service.CONSOLE, "DIANE_REMOTE_CONTROL") if console else None,
            "open": open_n}
