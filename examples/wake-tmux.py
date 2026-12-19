#!/usr/bin/env python3
"""A wake command ([session] wake) for an operator agent that runs in a tmux pane: it types one line,
`[Diane] <kind> <file>`, and Enter, into the pane it is told. The agent reads the file (the item, kept whole by Diane
in DATA/items, 0600) and answers with Diane's commands.

    [session]
    wake = ["python3", "/path/to/wake-tmux.py", "--socket", "diane-operator", "--target", "operator"]

It guarantees nothing about the line being read: a person may be using the pane, the agent may be busy or gone.
Diane's ledger keeps the promise instead: what is not answered in its time is answered by the fallback, and a late
answer is refused. So this command only declines when typing would surely go wrong, and then types nothing and exits
non-zero, which tells Diane that nobody was reached (the fallback answers at once):
  3  the pane does not exist (no tmux server, no such target)
  4  the pane is in a mode (copy mode, a scroll back): keys would go to that mode
  5  the input box is not empty (a person is typing: the line would be added to the half-typed text and sent
     with it), or no input box is seen (a dialog, another program)
  2  the item is not one Diane kept (no file)
It reads no screen beyond that one look at the input box. Standard library only.
"""
import argparse
import json
import os
import re
import subprocess
import sys

PROMPT = "❯"                      # Claude Code's input box starts with it


def tmux(sock: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["tmux", "-L", sock, *args], capture_output=True, text=True, timeout=10)


def box_text(screen: str) -> str | None:
    """What stands in the input box (the last line that begins with the prompt), or None when none is seen."""
    for line in reversed(screen.splitlines()):
        s = line.strip()
        if s.startswith(PROMPT):
            return s[len(PROMPT):].strip()
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--socket", required=True, help="the tmux server's socket name (tmux -L)")
    ap.add_argument("--target", required=True, help="the pane: session, session:window.pane, or %%id")
    ap.add_argument("--anyway", action="store_true", help="type even when the input box holds text")
    a = ap.parse_args()
    item = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    kind = re.sub(r"[^a-z_]", "", str(item.get("kind") or "note"))[:40] or "note"
    path = str(item.get("file") or "")
    if not (os.path.isabs(path) and re.fullmatch(r"[\w./-]+\.json", path) and os.path.isfile(path)):
        print("wake-tmux: the item names no file Diane kept", file=sys.stderr)
        return 2
    try:
        r = tmux(a.socket, "display-message", "-p", "-t", a.target, "#{pane_id} #{pane_in_mode}")
    except (OSError, subprocess.SubprocessError) as e:
        print(f"wake-tmux: tmux: {e}", file=sys.stderr)
        return 3
    if r.returncode or not r.stdout.strip():
        print(f"wake-tmux: no pane {a.target} on tmux -L {a.socket}", file=sys.stderr)
        return 3
    pane, mode = r.stdout.split()
    if mode != "0":
        print(f"wake-tmux: pane {pane} is in a mode (copy mode?): nothing typed", file=sys.stderr)
        return 4
    if not a.anyway:
        box = box_text(tmux(a.socket, "capture-pane", "-p", "-t", pane).stdout)
        if box is None or box:              # no input box seen (a dialog, another program): no better
            print("wake-tmux: the input box holds text or is not seen: nothing typed", file=sys.stderr)
            return 5
    line = f"[Diane] {kind} {path}"
    if tmux(a.socket, "send-keys", "-t", pane, "-l", "--", line).returncode or \
            tmux(a.socket, "send-keys", "-t", pane, "Enter").returncode:
        print(f"wake-tmux: could not type into {pane}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
