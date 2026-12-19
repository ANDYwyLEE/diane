# Diane for your own agent (MCP)

Diane can be asked by the AI agent you already use (an agent in a terminal, a desktop chat app, an editor's
assistant, a chat bot): what happened at the cameras, one happening at a time, with its picture. `diane mcp` is an
MCP server (Model Context Protocol) whose tools only read what Diane recorded. Diane's first look at each event
stays inside Diane; your agent reads the result. The same data comes from `diane COMMAND --json` for an agent that
works with a shell.

## Connect it

An app starts `diane mcp` as its own process, on the computer where Diane runs, whenever it needs it: nothing to
keep running, no port, no token (only the app that started it talks to it, with the rights of your user). Give the
app the whole path of the `diane` command and the argument `mcp` (transport: standard input and output, "stdio").

Claude Code:

```
claude mcp add diane -- /path/to/diane/venv/bin/diane mcp
```

An app with JSON settings:

```
{"mcpServers": {"diane": {"command": "/path/to/diane/venv/bin/diane", "args": ["mcp"]}}}
```

On Windows the command is `venv\Scripts\diane.exe`. Another app: its own page on adding a local (stdio) MCP server,
with the same command and argument. From another machine that signs in to this one with ssh and a key, the app's
command is `ssh HOST /path/to/diane/venv/bin/diane mcp`; a picture then comes as the image in the reply, and its
`path` is a file on Diane's computer.

`diane mcp --help` prints the same. It reads Diane's data folder (`DIANE_DATA`, or the system's place: [the
README](../README.md#settings)); started by an app, it sees the environment the app gives it.

## The tools

| tool | arguments | gives |
|---|---|---|
| `diane_status` | | today: whether the watcher (`diane run`) and the session run, events by status, first looks and real ones per camera, episodes, second looks, money against the day's budget, `watched`: the camera ids `[watch] cameras` names less those in `[watch] skip`, or `"all"`: every camera that writes event files, `skipped`: the ids `[watch] skip` names (never looked at, also within `"all"`) (`cameras` lists those with events today) |
| `diane_episodes` | `day` (YYYY-MM-DD, today, yesterday; default today) or `since` (WHEN), `camera`, `min_severity` (0-3), `family` (real, false), `limit` (default 20, at most 200) | what happened, one episode per happening, oldest first: id, camera, family, status (open, closed), `start`, `last`, seconds, events, looks, severity, label, the first looks' labels, report, verified, files, `picture` (the newest sheet: the episode's own, else its newest look's; null when there is none) |
| `diane_episode` | `id` | one episode with all its fields, its first looks (at most 30: the first and the last) with the operator's second looks, and its picture as an image (the sheet of stills across it; else the keepsake picture; else a look's own) |
| `diane_looks` | `camera`, `since` (WHEN), `real_only`, `limit` (default 20, at most 100) | the newest first looks, oldest first: real, what, label, count, severity, confidence, reason, the second look, picture paths |
| `diane_policy` | `camera` | a camera's policy and the owner's notes about it and about every camera; without `camera`, every camera in short |
| `diane_rules` | | how a second look and a message are weighed: the operator's rules, the site in its owner's words, quiet hours, the language |

A WHEN is `now`, a time ago (`-30m`, `-2h`, `-3d`), a time of day today (`14:03`), `2026-12-12 02:13:20`, or
seconds since 1970 (a reply's `t`).

Replies are written as Sara's: `{"ok": true, ...}`, or `{"ok": false, "error": CODE, "message": ..., "hint": ...}`
(codes `bad_parameter`, `not_found`, `no_ledger`, `ledger_unreadable`), a tool result with `isError` then. A camera
is `camera`, Sara's id; a moment is `{"t": seconds since 1970, "time": "2026-12-12 02:13:20.4"}` (local time).
Each reply has `utc_offset`, e.g. `"+01:00"`: the offset of that local time from UTC now.
A list says how many there were in `found` and what it left out in `notes`. Picture paths are absolute and point
where the file is now (a path the ledger wrote before the data folder moved is found in the new one); a file that
was pruned is named in `files_gone` or `pictures_gone`. A picture larger than 1,000,000 bytes is not sent as an
image (the reply says so).

Severity: 0 nothing real, 1 routine, 2 of interest, 3 urgent ([the README](../README.md#how-it-looks-at-an-event)).
An episode of the family `false` is a run of false causes (rain, wind, light) that Diane counted without looking at
each event again.

## With Sara

Camera ids are Sara's. Diane tells what she judged; Sara shows the cameras: a still of now or of a moment
(`sara look ID`, `--at` an episode's `start`), a clip, the events themselves. Give the agent both servers:
`sara mcp` beside `diane mcp` ([Sara's README](https://github.com/ANDYwyLEE/sara#connect-an-ai-app-mcp)).

## The commands

| command | the same as |
|---|---|
| `diane status --json` | `diane_status` |
| `diane episodes [--day DAY \| --since WHEN] [--camera C] [--min-severity N] [--family real\|false] [--limit N] --json` | `diane_episodes` |
| `diane episode N --json` | `diane_episode` (the picture's path, not the picture) |
| `diane last [N] [--camera C] [--since WHEN] [--real] --json` | `diane_looks` |
| `diane policy [CAMERA] --json` | `diane_policy` |
| `diane rules --json` | `diane_rules` |

One JSON object on one line; the exit code is 0 when it was answered, 1 when not, 2 when the question was wrong.
Without `--json`, `diane episodes` and `diane episode N` print the same for a person, and the other commands print
what they always did.

## Read-only

Neither the server nor `--json` writes anything: the ledger is opened by SQLite as read-only (as immutable when no
`diane run` has it open, so that no `-wal` or `-shm` file is made beside it), no folder or file is made, no model or
Sara is called, and a running `diane run` is neither held up nor disturbed. Whether the watcher and the session run
is read from their lock files (on Linux from `/proc/locks`, without taking a lock). In a data folder without a ledger
the tools say so. Nothing from `~/.config/diane` (tokens, chat ids, people) is read, and no camera address appears
in a reply.

What is not here yet: tools that write (the owner's labels and notes) and an HTTP door for an app on another
machine.

## Waking your agent

The tools above wait to be asked. For your agent to hear of what matters as it happens, and to take the second
looks and decide what people are told, Diane can wake it with a command of yours: one JSON object per item on its
standard input, answered with Diane's commands (`diane decide`, `diane say`, `diane label`, `diane note`).
An agent that runs background commands can instead listen with `diane wait`, which ends when an item is there
(`[session] listen = true`). [WAKE.md](WAKE.md) has the settings, every field of the JSON, how answers come back,
the promise of one answer per look and message (`diane take`, `diane pending`) and what happens without one;
[skills/diane-operator/SKILL.md](../skills/diane-operator/SKILL.md) is the skill file to give the agent.
