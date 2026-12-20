"""A site's own tools: commands that belong to one place alone (its lights through the house's own controller, its
door bell, its heating), kept in a folder outside Diane's repository and run through `diane site`.

Diane's code is the same everywhere and public; what one site can do beyond watching is that site's own and stays
on its machine. The folder ([site] tools in the settings; default DATA/site) holds `site.toml`:

    [tools.switch]
    run = ["python3", "switch.py"]      # a program and its first arguments; a relative path is inside the folder
    about = "a light or plug of the house: switch DEVICE on|off [--for 10m] --why TEXT"
    timeout = 20                        # seconds (default 30)

`diane site` lists the tools with their `about`; `diane site NAME ARGS...` runs one in that folder with the
arguments, passes its output and exit code on, and keeps one line in DATA/site-tools.jsonl (when, which tool, its
arguments, the exit code, how long it took): what a site's tool was asked to do can be read afterwards. Diane knows
nothing of what a tool does; the operator's agent decides when to use one, by the owner's standing orders."""
from __future__ import annotations

import json
import os
import subprocess
import time
import tomllib
from pathlib import Path

from . import config

LOG = "site-tools.jsonl"
TIMEOUT_S = 30.0


def folder() -> Path:
    told = getattr(config.current(), "site_tools", "")
    return Path(told).expanduser() if told else config.DATA / "site"


def tools() -> dict[str, dict]:
    """The site's tools by name: {"run": [...], "about": "...", "timeout": seconds}; {} when the site has none. A
    file that cannot be read raises ValueError with the reason."""
    f = folder() / "site.toml"
    if not f.is_file():
        return {}
    try:
        raw = tomllib.loads(f.read_text(encoding="utf-8")).get("tools") or {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{f}: {e}") from e
    out = {}
    for name, t in raw.items():
        run = t.get("run") if isinstance(t, dict) else None
        run = [run] if isinstance(run, str) else run
        if not run or not all(isinstance(x, str) for x in run):
            raise ValueError(f"{f}: [tools.{name}] needs run = [\"program\", \"argument\", ...]")
        out[str(name)] = {"run": list(run), "about": str(t.get("about") or "").strip(),
                          "timeout": float(t.get("timeout") or TIMEOUT_S)}
    return out


def none_because() -> str:
    """Why the site has no tools, in a few words: no file, or a file that names none yet."""
    f = folder() / "site.toml"
    return f"{f} names none yet" if f.is_file() else f"no site.toml in {folder()}"


def run(name: str, args: list[str]) -> int:
    """One tool with these arguments, in the site's folder; its output goes where ours goes. The exit code (124: it
    did not end in its time; 127: its program is not there)."""
    known = tools()
    if name not in known:
        raise ValueError(f"this site has no tool {name!r}" + (f": it has {', '.join(sorted(known))}" if known
                                                               else f" ({none_because()})"))
    t, t0 = known[name], time.time()
    try:
        code = subprocess.run([*t["run"], *args], cwd=folder(), timeout=t["timeout"]).returncode
    except subprocess.TimeoutExpired:
        code = 124
    except OSError:
        code = 127
    try:
        config.DATA.mkdir(parents=True, exist_ok=True)
        fd = os.open(config.DATA / LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(t0, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)),
                                "tool": name, "args": list(args), "exit": code,
                                "seconds": round(time.time() - t0, 2)}, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return code
