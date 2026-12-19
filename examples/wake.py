#!/usr/bin/env python3
"""An example wake command for Diane ([session] wake, docs/WAKE.md): reads the one JSON object Diane hands it on
standard input and does one or both of the two usual things with it.

  wake.py --append FILE              add it to FILE as one line (JSON Lines), for an agent that polls the file
  wake.py --run CMD ARG...           run a command line, with {field} in its arguments replaced by the wake's
                                     fields: {kind}, {camera}, {episode_id}, {picture_small}, {why.rule} (a
                                     field inside another), {json} (the whole object on one line), {file} (a
                                     file holding it, left for the command); a missing field is empty
  --only KIND[,KIND]                 only these kinds (second_look, episode, episode_update, ...); others: exit 0
  --min-severity N                   only wakes of this severity or more (a wake without one passes)

Examples, in diane.toml:

  wake = ["python3", "/path/to/diane/examples/wake.py", "--append", "/path/to/inbox.jsonl"]
  wake = ["python3", "/path/to/diane/examples/wake.py", "--only", "second_look,episode,episode_update",
          "--run", "my-bus", "send", "--to", "desk", "--subject", "camera {camera}: {what}", "--body-file", "{file}"]

The command is run without a shell, so no quoting is needed and nothing in a field can become a command. Diane ends
a wake that runs longer than wake_timeout (30 s): hand long work to something that returns at once. Standard
library only; Linux, macOS, Windows.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

FIELD = re.compile(r"\{([A-Za-z_][\w.]*)\}")


def field(obj: dict, name: str, file_of) -> str:
    if name == "json":
        return json.dumps(obj, ensure_ascii=False)
    if name == "file":
        return file_of()
    v = obj
    for part in name.split("."):
        v = v.get(part) if isinstance(v, dict) else None
    if v is None:
        return ""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def main(argv: list[str]) -> int:
    append, run, only, least = None, None, None, None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--run":
            run = argv[i + 1:]
            break
        if a in ("--append", "--only", "--min-severity") and i + 1 < len(argv):
            v = argv[i + 1]
            if a == "--append":
                append = v
            elif a == "--only":
                only = {k.strip() for k in v.split(",") if k.strip()}
            else:
                least = int(v)
            i += 2
            continue
        print(__doc__, file=sys.stderr)
        return 2
    if not append and not run:
        print(__doc__, file=sys.stderr)
        return 2
    obj = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if only and obj.get("kind") not in only:
        return 0
    if least is not None and obj.get("severity") is not None and int(obj["severity"]) < least:
        return 0
    if append:
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(append, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)              # one write of one line: two wakes never mix their lines
        finally:
            os.close(fd)
    if run:
        made: list[str] = []

        def file_of() -> str:
            if not made:
                fd, path = tempfile.mkstemp(prefix=f"diane-wake-{obj.get('id') or 'x'}-", suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
                made.append(path)
            return made[0]
        args = [FIELD.sub(lambda m: field(obj, m.group(1), file_of), a) for a in run]
        return subprocess.run(args).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
