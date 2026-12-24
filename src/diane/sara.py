"""Sara through its command line, as any agent uses it (`sara api` is the manual). Diane judges; Sara sees."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Iterator

from . import config


class SaraError(Exception):
    def __init__(self, code: str, message: str, held_from: float | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.held_from = held_from              # not_held: the moment the camera's memory begins


def _lines(out: str) -> list[dict]:
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            rows.append(json.loads(line))
    return rows


def run(args: list[str], timeout: float = 60) -> list[dict]:
    """One Sara command with --json; its reply lines. A line with ok false raises SaraError."""
    p = subprocess.run([config.current().sara_command, *args, "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    rows = _lines(p.stdout)
    for r in rows:
        if r.get("ok") is False:
            raise SaraError(r.get("error", "failed"), r.get("message", ""),
                            ((r.get("held") or {}).get("from") or {}).get("t"))
    if p.returncode != 0 and not rows:
        raise SaraError("failed", (p.stderr or p.stdout).strip()[-400:])
    return rows


def cameras() -> dict[str, dict]:
    return {r["camera"]: r for r in run(["cameras"])}


_followers: set[subprocess.Popen] = set()   # live `sara events --follow`, ended by end_followers() at Diane's stop


def follow(kinds: str = "motion,sound,lost") -> Iterator[tuple[str, dict]]:
    """Every new event record of every camera that writes event files, as (camera, record), until Sara's
    follow ends (then the caller starts it again)."""
    p = subprocess.Popen([config.current().sara_command, "events", "--follow", "--kind", kinds, "--json"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1)
    _followers.add(p)
    try:
        for line in p.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            row = json.loads(line)
            if row.get("ok") is False:
                continue
            for ev in row.get("events") or []:
                yield row.get("camera"), ev
    finally:
        _followers.discard(p)
        _end(p)


def end_followers() -> None:
    """At Diane's stop: the follow thread waits in a read while no event comes, and its own finally would never run
    (a daemon thread ends with the process, its child would not)."""
    for p in list(_followers):
        _followers.discard(p)
        _end(p)


def _end(p: subprocess.Popen) -> None:
    """Ends Sara's process. On Windows sara.bat runs Sara's Python under cmd.exe, and a kill ends only cmd.exe:
    taskkill ends the whole tree."""
    if os.name == "nt" and p.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.kill()
    p.wait()


def events(camera: str, t_from: float, t_to: float, kinds: str = "motion", limit: int = 1000) -> list[dict]:
    rows = run(["events", camera, "--from", f"{t_from:.3f}", "--to", f"{t_to:.3f}", "--kind", kinds,
                "--limit", str(limit)])
    return rows[0].get("events", []) if rows else []


# Sara's rule of pictures (its api.PICTURE_CELLS_MIN and PICTURE_CELLS_WHOLE): a key picture shows motion when 1 to
# 72 of its 144 cells changed; more is the light going on, not a thing.
CELLS_SHOW = (1, 72)


def shown(camera: str, t_from: float, t_to: float) -> float | None:
    """The second of the newest key picture from t_from to t_to that showed motion by that rule, or None. An event
    that began by the pictures' sizes has no region in its begin record, and Sara says `found_by` and `region`
    again only in its end record; her seconds (`sara samples`) say meanwhile whether a key picture showed it."""
    rows = run(["samples", camera, "--from", f"{t_from:.3f}", "--to", f"{t_to:.3f}"], timeout=20)
    seconds = [x["t"] for x in ((rows[0].get("samples") or []) if rows else [])
               if x.get("changed_cells") is not None and CELLS_SHOW[0] <= x["changed_cells"] <= CELLS_SHOW[1]]
    return max(seconds) if seconds else None


def so_far(camera: str, t_from: float) -> dict | None:
    """What Sara knows now of the motion event of camera that began at t_from and still goes on: the `so_far` of
    its begin record in a search (`to`, `seconds`, `found_by`, `region`, `region_at`, `peak_ratio`,
    `key_pictures`: what its end record would say if it ended now). None when the event has ended, or when the
    camera runs a Sara of before 2026-12-20, which told an open event's region only at its end."""
    rows = run(["events", camera, "--from", f"{t_from - 1:.3f}", "--kind", "motion"], timeout=20)
    for ev in reversed((rows[0].get("events") or []) if rows else []):
        begin = (ev.get("from") or {}).get("t")
        if ev.get("state") == "begin" and begin is not None and abs(begin - t_from) < 0.01:
            return ev["so_far"] if isinstance(ev.get("so_far"), dict) else None
    return None


def look_sheet(camera: str, t_from: float, t_to: float, path: Path, tiles: int = 6, width: int = 1280) -> dict:
    return run(["look", camera, "--from", f"{t_from:.3f}", "--to", f"{t_to:.3f}", "--tiles", str(tiles),
                "--width", str(width), "-o", str(path)])[0]


def episode_sheet(camera: str, t_from: float, t_to: float, path: Path, tiles: int = 9) -> float:
    """The sheet across a whole episode; the moment it begins. An episode that began before the camera's memory has
    the stills of what the memory still holds (12-23: 12 of 14 episodes longer than it had been told without any)."""
    try:
        look_sheet(camera, t_from, t_to, path, tiles=tiles)
        return t_from
    except SaraError as e:
        begin = (e.held_from or 0) + 5          # the memory moves on while the second call is made
        if e.code != "not_held" or not t_from < begin < t_to - 5:
            raise
    look_sheet(camera, begin, t_to, path, tiles=tiles)
    return begin


def look_still(camera: str, at: float | str, path: Path, zoom: str | None = None, width: int = 1280) -> dict:
    args = ["look", camera, "--at", at if isinstance(at, str) else f"{at:.3f}", "--width", str(width), "-o", str(path)]
    if zoom:
        args += ["--zoom", zoom]
    return run(args)[0]


CLIP_BUSY_S = 20.0           # how long a clip waits for another one of the same camera


def clip(camera: str, t_from: float, t_to: float, path: Path, fps: float = 10, width: int = 1280,
         as_: str = "video", speed: float = 1) -> dict:
    """An MP4 (H.264) of a stretch: every picture at most fps a second (video), or the key pictures alone (keys:
    one every 1 to 4 s, the cheap way to see minutes), played speed times as fast. Sara makes at most 15 minutes,
    and one clip of a camera at a time ("busy"): this one then waits for its turn. Until 2026-12-24 it was given up at
    once, and the look (216 of 11,631 in three days, two looks of one camera at the same time) had no trackers."""
    args = ["clip", camera, "--from", f"{t_from:.3f}", "--to", f"{t_to:.3f}", "--as", as_, "--width", str(width),
            "-o", str(path)]
    if as_ == "video":
        args += ["--fps", str(fps)]
    if speed != 1:
        args += ["--speed", f"{max(1.0, min(1000.0, speed)):.4g}"]
    until = time.monotonic() + CLIP_BUSY_S
    while True:
        try:
            return run(args, timeout=180)[0]
        except SaraError as e:
            if e.code != "busy" or time.monotonic() > until:
                raise
        time.sleep(0.2)


def note(camera: str, kind: str, by: str, t_from: float, t_to: float, text: str, data: dict,
         region: str | None = None) -> None:
    args = ["note", camera, "--kind", kind, "--by", by, "--from", f"{t_from:.3f}", "--to", f"{t_to:.3f}",
            "--text", text, "--data", json.dumps(data, ensure_ascii=False)]
    if region:
        args += ["--region", region]
    run(args)


def restart(camera: str) -> None:
    """Restart one camera by its id, as it was launched (a headless camera stays headless)."""
    if camera in config.never():
        raise SaraError("refused", f"{camera} is never restarted by Diane")
    p = subprocess.run([config.current().sara_command, "restart", camera], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    if p.returncode != 0:
        raise SaraError("failed", (p.stderr or p.stdout).strip()[-400:])
