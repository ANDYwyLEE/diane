"""Windows: what Task Scheduler starts for one of Diane's services (service.py writes the task).

    pythonw -m diane.keeper NAME [--always] [--every S] [--env K=V]... -- COMMAND ARG...

Runs COMMAND without a console window, its output appended to DATA/logs/NAME.log, and starts it again S seconds
after it failed (after any end with --always; a clean end ends the keeper otherwise). While it runs it holds
DATA/service-NAME.lock and its pid is in DATA/service-NAME.pid: that is how `diane service status` knows it runs,
and how a stop finds it. What it starts ends with it, however the keeper ends (a job object: Task Scheduler's own
"End" stops the keeper alone). systemd and launchd do all of this themselves; Task Scheduler starts a program when
the owner logs in, and nothing more.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from . import config

NO_WINDOW = 0x08000000          # CREATE_NO_WINDOW: a console nobody sees, which the command's own children share
LOG_MAX = 5_000_000             # a log larger than this at a start becomes NAME.log.1
sleep = time.sleep


def lock_name(name: str) -> str:
    return f"service-{name}.lock"


def pid_file(name: str) -> Path:
    return config.DATA / f"service-{name}.pid"


def log_file(name: str) -> Path:
    return config.DATA / "logs" / f"{name}.log"


def pid(name: str) -> int | None:
    """The running keeper's process id as it wrote it, or None."""
    try:
        return int(pid_file(name).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def own_job() -> str:
    """Windows: this process in a job that ends when its last handle closes, which is when the keeper ends: every
    process it starts is in the job with it (one that asks to leave a job may: a camera started to outlive the
    operator's session). The handle is kept for the keeper's life. "" when done, else why not."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0800     # KILL_ON_JOB_CLOSE | BREAKAWAY_OK
    if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) \
            or not k.AssignProcessToJobObject(job, k.GetCurrentProcess()):
        return f"Windows error {ctypes.get_last_error()}"
    own_job.handle = job
    return ""


def _say(out, text: str) -> None:
    out.write(f"{time.strftime('%m-%d %H:%M:%S')} keeper: {text}\n".encode("utf-8"))
    out.flush()


def keep(name: str, command: list[str], always: bool = False, every: float = 30.0, env: dict | None = None) -> int:
    held = config.hold(lock_name(name))
    if held is None:
        return 0                # this service's keeper runs already: a second start is not a failure
    log = log_file(name)
    log.parent.mkdir(parents=True, exist_ok=True)
    pid_file(name).write_text(str(os.getpid()), encoding="ascii")
    no_job = own_job() if os.name == "nt" else ""
    try:
        while True:
            try:
                if log.stat().st_size > LOG_MAX:
                    os.replace(log, log.with_name(log.name + ".1"))
            except OSError:
                pass
            with open(log, "ab") as out:
                if no_job:
                    _say(out, f"no job object ({no_job}): if the keeper is ended alone, what it started runs on")
                    no_job = ""
                _say(out, "starts " + subprocess.list2cmdline(command))
                try:
                    rc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                          env={**os.environ, **(env or {})},
                                          creationflags=NO_WINDOW if os.name == "nt" else 0).wait()
                except OSError as e:
                    _say(out, f"could not start it: {e}")
                    rc = 127
                if rc == 0 and not always:
                    _say(out, "it ended by itself (0): the service ends with it")
                    return 0
                _say(out, f"it ended ({rc}): again in {every:g} s")
            sleep(every)
    finally:
        pid_file(name).unlink(missing_ok=True)
        held.close()


def main(argv: list[str] | None = None) -> int:
    for stream in ("stdout", "stderr"):         # pythonw has neither
        if getattr(sys, stream) is None:
            setattr(sys, stream, open(os.devnull, "w"))
    argv = list(sys.argv[1:] if argv is None else argv)
    cut = argv.index("--") if "--" in argv else len(argv)          # the command's own options are not the keeper's
    p = argparse.ArgumentParser(prog="python -m diane.keeper", description=__doc__.split("\n\n")[0])
    p.add_argument("name")
    p.add_argument("--always", action="store_true")
    p.add_argument("--every", type=float, default=30.0)
    p.add_argument("--env", action="append", default=[], metavar="K=V")
    a = p.parse_args(argv[:cut])
    command = argv[cut + 1:]
    if not command:
        p.error("a command after --")
    return keep(a.name, command, a.always, a.every, dict(e.split("=", 1) for e in a.env))


if __name__ == "__main__":
    raise SystemExit(main())
