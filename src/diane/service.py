"""Diane's background services, through the service manager the system has: systemd user units on Linux, launchd
agents on macOS. Windows has none here yet: there Diane and the hosted session are started by hand.

`diane service install` installs the watcher; `diane operator setup` (operator_setup.py) installs the operator's
through the same functions. A service file is written from this machine's paths, and again only when what it says
changes; a service that says the same and runs is left running.

On macOS the services are agents of the owner's login session (~/Library/LaunchAgents, the domain gui/UID): they
start when the owner logs in at the Mac, not at boot. That is on purpose: Claude Code keeps its sign-in in the login
keychain, which only that session opens. A Mac that should run Diane without a person logs in by itself (the
owner's setting).
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

WATCHER, CONSOLE, HOSTED = "diane", "diane-operator", "diane-session"
LABELS = {WATCHER: "diane.watcher", CONSOLE: "diane.operator", HOSTED: "diane.session"}      # launchd's names
sleep = time.sleep


class ServiceError(RuntimeError):
    """The service manager refused: the message carries what it said."""


@dataclass
class Service:
    name: str                                   # WATCHER, CONSOLE or HOSTED
    description: str
    args: list                                  # the program and its arguments
    comment: str = ""                           # lines at the head of the file
    cwd: Path | None = None
    env: dict = field(default_factory=dict)
    always: bool = False                        # started again whenever it ends (else only after a failure)
    restart_s: int = 30
    burst: tuple[int, int] | None = None        # at most N starts in S seconds, then it stays down (systemd)
    conflicts: str | None = None                # the service that never runs beside this one
    stop: list | None = None                    # a command that ends it (systemd; under launchd it ends on TERM)
    stop_s: int | None = None                   # how long it may take to end
    mixed: bool = False                         # systemd: TERM to the main process only, then the rest


def run(cmd: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    """One command of the service manager; tests replace it."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def manager() -> str | None:
    """"systemd" (a user manager answers), "launchd", or None."""
    if sys.platform == "darwin":
        return "launchd" if shutil.which("launchctl") else None
    if sys.platform.startswith("linux") and shutil.which("systemctl"):
        state = run(["systemctl", "--user", "is-system-running"]).stdout.strip()
        return "systemd" if state in ("running", "degraded", "starting", "initializing") else None
    return None


def path_env() -> str:
    """The PATH a service runs with (a service manager's own is short): the owner's commands, MacPorts' and
    Homebrew's on a Mac, the system's; and the folder of the `diane` command when none of those has it."""
    mac = sys.platform == "darwin"
    dirs = [f"{Path.home()}/.local/bin", *(["/opt/local/bin", "/opt/homebrew/bin"] if mac else []),
            "/usr/local/bin", "/usr/bin", "/bin", *(["/usr/sbin", "/sbin"] if mac else [])]
    if not shutil.which("diane", path=os.pathsep.join(dirs)):
        dirs.insert(0, str(Path(sys.executable).parent))
    return ":".join(dirs)


def file(name: str) -> Path:
    if manager_name() == "launchd":
        return Path.home() / "Library" / "LaunchAgents" / f"{LABELS[name]}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / f"{name}.service"


def manager_name() -> str:
    """Which kind of file this system takes, also when no manager answers now."""
    return "launchd" if sys.platform == "darwin" else "systemd"


def log_file(name: str) -> Path:
    """Where a launchd agent's output goes (systemd keeps it in the journal)."""
    return Path.home() / "Library" / "Logs" / "diane" / f"{name}.log"


# -- what a file says
def _home(v) -> str:
    """systemd: the home folder as %h."""
    return str(v).replace(f"{Path.home()}/", "%h/")


def _arg(v) -> str:
    """One argument of a unit's line: quoted when empty or with a space."""
    v = _home(v)
    return v if v and " " not in v else '"' + v.replace('"', '\\"') + '"'


def unit(svc: Service) -> str:
    lines = [f"# {ln}".rstrip() for ln in svc.comment.splitlines()]
    lines += ["[Unit]", f"Description={svc.description}", "After=network-online.target"]
    if svc.conflicts:
        lines.append(f"Conflicts={svc.conflicts}.service")
    if svc.burst:
        lines += [f"StartLimitIntervalSec={svc.burst[1]}", f"StartLimitBurst={svc.burst[0]}"]
    lines += ["", "[Service]", "Type=simple"]
    if svc.cwd:
        lines.append(f"WorkingDirectory={_arg(svc.cwd)}")
    lines += [f"Environment={k}={_home(v)}" for k, v in svc.env.items()]
    lines += [f"ExecStart={' '.join(_arg(a) for a in svc.args)}",
              f"Restart={'always' if svc.always else 'on-failure'}", f"RestartSec={svc.restart_s}"]
    if svc.mixed:
        lines.append("KillMode=mixed")
    if svc.stop_s:
        lines.append(f"TimeoutStopSec={svc.stop_s}")
    if svc.stop:
        lines.append(f"ExecStop={' '.join(_arg(a) for a in svc.stop)}")
    return "\n".join(lines + ["", "[Install]", "WantedBy=default.target"]) + "\n"


def agent(svc: Service) -> dict:
    log = str(log_file(svc.name))
    d = {"Label": LABELS[svc.name], "ProgramArguments": [str(a) for a in svc.args], "RunAtLoad": True,
         "KeepAlive": True if svc.always else {"SuccessfulExit": False}, "ThrottleInterval": int(svc.restart_s),
         "StandardOutPath": log, "StandardErrorPath": log}
    if svc.cwd:
        d["WorkingDirectory"] = str(svc.cwd)
    if svc.env:
        d["EnvironmentVariables"] = {k: str(v) for k, v in svc.env.items()}
    if svc.stop_s:
        d["ExitTimeOut"] = int(svc.stop_s)
    return d


def text(svc: Service) -> str:
    if manager_name() == "systemd":
        return unit(svc)
    body = plistlib.dumps(agent(svc), sort_keys=True).decode("utf-8")
    note = "\n".join(svc.comment.splitlines()).replace("--", "- -")
    return body.replace("<plist ", f"<!--\n{note}\n-->\n<plist ", 1) if note else body


def _meaning(s: str):
    """What the service manager acts on: a unit's lines without comments, blank lines and order; an agent's keys."""
    if s.lstrip().startswith("<?xml"):
        try:
            return plistlib.loads(s.encode("utf-8"))
        except Exception:
            return None
    return sorted(ln.strip() for ln in s.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))


def says(name: str, key: str) -> str | None:
    """One value of the installed service's environment (DIANE_REMOTE_CONTROL), or None."""
    try:
        m = _meaning(file(name).read_text(encoding="utf-8"))
    except OSError:
        return None
    if isinstance(m, dict):
        return (m.get("EnvironmentVariables") or {}).get(key)
    return next((ln.split("=", 2)[2] for ln in m or [] if ln.startswith(f"Environment={key}=")), None)


# -- what runs
def _target(name: str) -> str:
    return f"gui/{os.getuid()}/{LABELS[name]}"


def login_session() -> bool:
    """macOS: the owner is logged in at the Mac (the domain the agents run in is there)."""
    return run(["launchctl", "print", f"gui/{os.getuid()}"]).returncode == 0


def loaded(name: str) -> bool:
    return run(["launchctl", "print", _target(name)]).returncode == 0


def active(name: str) -> bool:
    m = manager()
    if m == "systemd":
        return run(["systemctl", "--user", "is-active", f"{name}.service"]).stdout.strip() == "active"
    if m == "launchd":
        r = run(["launchctl", "print", _target(name)])
        return r.returncode == 0 and "state = running" in r.stdout
    return False


def exists(name: str) -> bool:
    return manager() is not None and file(name).exists()


def restart(name: str) -> None:
    if manager() == "systemd":
        r = run(["systemctl", "--user", "restart", f"{name}.service"])
    else:
        r = run(["launchctl", "kickstart", "-k", _target(name)])
    if r.returncode:
        raise ServiceError(f"{name} did not restart: {(r.stderr or r.stdout).strip()[:300]}")


def _unload(name: str) -> None:
    """launchd: the agent ended and taken out of the session; done when it is no longer there."""
    run(["launchctl", "bootout", _target(name)])
    for _ in range(20):
        if not loaded(name):
            return
        sleep(1)


def remove(name: str, dry: bool = False) -> list[str]:
    """The service stopped and its file taken away."""
    p = file(name)
    if not p.exists():
        return [f"{name}: no service file here"]
    if dry:
        return [f"would stop {name} and remove {p}"]
    if manager() == "systemd":
        run(["systemctl", "--user", "disable", "--now", f"{name}.service"])
        p.unlink()
        run(["systemctl", "--user", "daemon-reload"])
    else:
        _unload(name)
        p.unlink()
    return [f"{name} stopped, {p} removed"]


def install(svc: Service, dry: bool = False) -> list[str]:
    """The service's file written, the one it never runs beside stopped and put out of use, this one in use and
    started; one that already says the same and runs is left running. The lines say what was done."""
    m = manager()
    if m is None:
        raise ServiceError("no service manager answers here (systemd's user manager on Linux, launchd on macOS)")
    name, path, new = svc.name, file(svc.name), text(svc)
    same = path.exists() and _meaning(path.read_text(encoding="utf-8")) == _meaning(new)
    running = active(name)
    other = svc.conflicts if svc.conflicts and file(svc.conflicts).exists() else None
    other_on = bool(other) and (m == "launchd" or active(other))
    if dry:
        return ([] if same else [f"{path} would be written"]) + \
            ([f"would stop {other} and put it out of use"] if other_on else []) + \
            ([f"{name} runs as it is"] if same and running else [f"would put {name} in use and (re)start it"])
    said = []
    if not same:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        said.append(f"{path} written")
    if m == "systemd":
        if not same:
            run(["systemctl", "--user", "daemon-reload"])
        if other:
            run(["systemctl", "--user", "disable", "--now", f"{other}.service"])
            if other_on:
                said.append(f"{other} stopped and disabled")
        r = run(["systemctl", "--user", "enable", f"{name}.service"])
        if same and running:
            return said + [f"{name} runs as it is (left running)"]
        r2 = run(["systemctl", "--user", "restart", f"{name}.service"])
        if r.returncode or r2.returncode:
            raise ServiceError(f"systemctl could not start {name}: {(r.stderr or r2.stderr).strip()[:300]}")
        said.append(f"{name} enabled and (re)started")
        user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        if run(["loginctl", "show-user", user, "-p", "Linger", "--value"]).stdout.strip() == "no":
            said.append("note: without a login it starts after a reboot only with `loginctl enable-linger` "
                        "(the owner's to decide)")
        return said
    if other:                                   # launchd: an agent file that is there starts at every login
        _unload(other)
        file(other).unlink(missing_ok=True)
        said.append(f"{other} stopped, its file removed")
    if not login_session():
        return said + [f"{name} starts when the owner logs in at this Mac: nobody is logged in at its screen now, "
                       f"and launchd runs agents only in that session (Claude Code's sign-in is in its keychain)"]
    if same and running:
        return said + [f"{name} runs as it is (left running)"]
    if loaded(name):
        _unload(name)
    log_file(name).parent.mkdir(parents=True, exist_ok=True)       # launchd does not make the folder
    run(["launchctl", "enable", _target(name)])
    for _ in range(5):                          # a bootout may still be finishing: launchd says error 5 or 37 then
        r = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)])
        if r.returncode == 0:
            break
        sleep(1)
    else:
        raise ServiceError(f"launchctl could not load {name}: {(r.stderr or r.stdout).strip()[:300]}")
    return said + [f"{name} loaded and started (its output: {log_file(name)})"]
