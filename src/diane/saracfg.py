"""Sara's own motion settings for one camera (--motion-ignore, --motion-area in cameras.ini), changed on the
operator's word when the owner allows it (settings.sara_changes == "direct"). The file holds camera addresses
and passwords: it is read and written here and never printed or logged; only the motion options are."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import time
from pathlib import Path

from . import config
from .policy import parse_region, region_text, union_area, valid_region

MOTION_FLAGS = ("--motion-ignore", "--motion-area")
_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_OPTS = re.compile(r"^(\s*opts\s*[=:]\s*)(.*)$")
_MOTION_TOKEN = re.compile(r"\s*--motion-(?:ignore|area)(?:=|\s+)\S+")


def _section_bounds(lines: list[str], camera: str) -> tuple[int, int]:
    start = None
    for i, line in enumerate(lines):
        m = _SECTION.match(line)
        if m:
            if start is not None:
                return start, i
            if m.group(1).strip() == camera:
                start = i
    if start is None:
        raise KeyError(f"no section [{camera}] in cameras.ini")
    return start, len(lines)


def split_motion(opts: str) -> tuple[list[str], dict[str, list[str]]]:
    """The other options, and the motion options' values by flag."""
    toks = shlex.split(opts)
    rest, motion = [], {f: [] for f in MOTION_FLAGS}
    i = 0
    while i < len(toks):
        t = toks[i]
        flag, _, val = t.partition("=")
        if flag in MOTION_FLAGS:
            if not val and i + 1 < len(toks):
                val = toks[i + 1]
                i += 1
            motion[flag].append(val)
        else:
            rest.append(t)
        i += 1
    return rest, motion


def read_motion(camera: str, ini: str | None = None) -> dict[str, list[str]]:
    lines = Path(ini or config.current().ini_path).read_text(encoding="utf-8").splitlines(keepends=True)
    a, b = _section_bounds(lines, camera)
    for line in lines[a + 1:b]:
        m = _OPTS.match(line.rstrip("\n"))
        if m:
            return split_motion(m.group(2))[1]
    return {f: [] for f in MOTION_FLAGS}


def check(ignore: list, area: list) -> str | None:
    """Why a change is refused, or None."""
    for r in ignore + area:
        if not valid_region(parse_region(r)):
            return f"region out of bounds or too small: {r}"
    if union_area([parse_region(r) for r in ignore]) > 0.6:
        return "the ignored regions would cover more than 60 % of the picture"
    if area and union_area([parse_region(r) for r in area]) < 0.1:
        return "the watched area would be less than 10 % of the picture"
    return None


def write_motion(camera: str, ignore: list, area: list, ini: str | None = None) -> tuple[dict, dict, Path]:
    """Sets the camera's motion options to exactly these regions; the rest of the file stays byte for byte.
    Returns (before, after, backup file)."""
    if camera in config.never():
        raise PermissionError(f"{camera} is never changed by Diane")
    why = check(ignore, area)
    if why:
        raise ValueError(why)
    path = Path(ini or config.current().ini_path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    a, b = _section_bounds(lines, camera)
    new_motion = {"--motion-ignore": [region_text(parse_region(r)) for r in ignore],
                  "--motion-area": [region_text(parse_region(r)) for r in area]}
    before = {f: [] for f in MOTION_FLAGS}
    tail = "".join(f" {f} {v}" for f in MOTION_FLAGS for v in new_motion[f])
    for i in range(a + 1, b):
        m = _OPTS.match(lines[i].rstrip("\n"))
        if m:
            before = split_motion(m.group(2))[1]
            nl = "\n" if lines[i].endswith("\n") else ""
            rest = _MOTION_TOKEN.sub("", m.group(2)).rstrip()   # the other options as written, quotes and all
            lines[i] = m.group(1) + (rest + tail).strip() + nl
            break
    else:
        if not tail:
            return before, new_motion, None  # type: ignore[return-value]
        j = a + 1
        while j < b and lines[j].strip() and not lines[j].lstrip().startswith(("#", ";")):
            j += 1
        lines.insert(j, f"opts = {tail.strip()}\n")
    backups = config.secrets_dir() / "backups"      # beside the secrets: the copy holds camera passwords
    fresh = not backups.parent.exists()
    backups.mkdir(parents=True, exist_ok=True)
    if fresh:
        os.chmod(backups.parent, 0o700)
    os.chmod(backups, 0o700)
    backup = backups / f"cameras.ini.{time.strftime('%Y%m%d-%H%M%S')}.{camera}"
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)
    tmp = path.with_name(path.name + ".diane-tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.chmod(tmp, os.stat(path).st_mode & 0o777)
    tmp.replace(path)
    return before, new_motion, backup
