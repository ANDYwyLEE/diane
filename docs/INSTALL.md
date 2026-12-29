# Installing Diane

This checklist is for the AI agent the owner chose to run Diane: you, if you read it at their request. You
install Diane with the owner, set her up from their words, start her lasting session, and hand over to it. From
then on you are Diane, the operator. [OPERATOR.md](OPERATOR.md) says who does what (the owner, the observer, the
operator, the developer) and the rules. The owner never edits a file: the commands below are yours, except the
sign-ins and the bot's token, which are theirs.

The owner starts it by opening the agent on the machine where the cameras run (Claude Code: `claude`, or
`~/.local/bin/claude` when its installer's folder is not on the `PATH`, signed in with their Claude subscription)
and saying, in their own words: "Install Diane: https://github.com/ANDYwyLEE/diane".

1. [Sara](#1-sara) · 2. [Diane](#2-diane) · 3. [Describe your site](#3-describe-your-site) ·
4. [Choose the models](#4-choose-the-models) · 5. [Messages and the chat](#5-messages-and-the-chat-telegram-by-default) ·
6. [Run](#6-run) · 7. [The operator](#7-the-operator) · 8. [Handing over](#8-handing-over)

Afterwards: [fitting Diane to the place](SITE.md) (faster looks, doors, a voice, the site's own tools) ·
[When something is away](#when-something-is-away) · [What stays on your machine](#what-stays-on-your-machine)

## Before you start

Diane runs beside [Sara](https://github.com/ANDYwyLEE/sara) on Linux, macOS or Windows, on a machine that stays on.
It needs Python 3.11 or newer, one vision model for the observer (first look) and one for the operator (the rest),
and, for messages and the chat, a Telegram bot. **Claude and Telegram are the defaults, not requirements**: every
model role takes any provider below, and messages can go to any command.

**A small board will do** when the models run elsewhere (Claude, or a server of yours). Sara with the cameras' memory
and Diane's dry run together took 0.5 GB on a Raspberry Pi 3 B+ (two cameras), 0.8 GB on a Pi 4 (four) and 1 GB on an
Orange Pi 5 Plus (five), and less than one of its cores; each call through Claude Code takes about 170 MB more while
it lasts.

Ask the owner for these at the start, so that nothing waits in the middle:

| from the owner | for |
|---|---|
| which cameras to watch, and whether one must never be changed or restarted (one that streams live) | steps 1 and 3 |
| what the place is, what they want to hear of, the quiet hours, the language | step 3 |
| how the models are paid: a Claude subscription, API credits, or a local model | step 4 |
| their phone with Telegram, to make a bot (five minutes; it can wait) | step 5 |
| whether you may set up a service and a lasting Claude Code session | steps 6 and 7 |

## 1. Sara

Install Sara first ([its guide](https://github.com/ANDYwyLEE/sara/blob/main/docs/install.md)) and see one camera play.

Each camera Diane watches must run in Sara with `--events` (event files) and `--recent` (memory for stills and
clips). For the cameras to keep them across restarts, add them to the camera's `opts` line in Sara's `cameras.ini`
(`sara paths` says where it is; or to `[defaults] opts` for every camera): `opts = --events --recent 30m`. Edit that
line alone, without printing the file: its `url` lines hold the cameras' passwords. Then start the camera by its id
(`sara stop ID` first when it runs: a running camera keeps the options it was started with), never all of them and
never one the owner names as live or untouchable:

```
~/sara/sara start ID --headless          # Windows: sara\sara.bat start ID --headless
```

`--headless` runs it without a window (leave it out when the owner wants to see the camera on the screen). For
a trial, the options can go on that line instead: `sara start ID --headless --events --recent 30m`. `sara
status` shows each camera with its event count; `sara cameras --json` lists them.

Diane finds Sara on the `PATH` (its `venv/bin/sara`, linked from `~/.local/bin`), else where Sara's install page puts
it (`~/sara/sara`, on Windows `~/sara/sara.bat`), and reads the `cameras.ini` that `sara paths` names. Elsewhere:
`[sara] command` and `[sara] ini` in Diane's settings.

**A memory of 30 minutes** is a good length. A look's pictures and clip are taken from it, so an event still waiting
when its moment has left memory is not looked at (`expired`); an episode's timelapse is made from it after the episode
has been quiet for five minutes; and the chat's clips reach back no further.

## 2. Diane

A venv of its own, made with Python 3.11 or newer (`python3 --version` says which one `python3` is).

Linux:

```
git clone https://github.com/ANDYwyLEE/diane && cd diane
python3 -m venv venv && venv/bin/pip install -e .
venv/bin/diane init
```

macOS, with the Python 3.12 of MacPorts that Sara's install puts in `/opt/local/bin` (Apple's own `python3` is 3.9:
there `pip` finds no `anthropic` it can install):

```
export PATH=/opt/local/bin:$PATH
git clone https://github.com/ANDYwyLEE/diane && cd diane
python3.12 -m venv venv && venv/bin/pip install -e .
venv/bin/diane init
```

Windows, in a Command Prompt (`cmd`; PowerShell 5 does not take `&&`: over ssh Windows opens PowerShell unless the
PC is set otherwise, so type `cmd` first), with the Python 3.13 of Sara's install (`python3` is only a shortcut to
the Microsoft Store there):

```
git clone https://github.com/ANDYwyLEE/diane && cd diane
py -3.13 -m venv venv && venv\Scripts\pip install -e .
venv\Scripts\diane init
```

`pip install -e .` installs Diane in the venv as the command `diane`, with the venv's Python: `venv/bin/diane`
(Windows: `venv\Scripts\diane`, in cmd and PowerShell alike). Every `diane ...` below means that command. The code
stays in this folder (in `src/diane/`), so a `git pull` updates it.

`diane init` writes the settings file, `diane.toml`, from the example into Diane's data folder, where everything Diane
writes goes (written `DATA/` below): `~/.local/share/diane` on Linux, `~/Library/Application Support/diane` on macOS,
`%LOCALAPPDATA%\diane` on Windows.

To call it as `diane` from anywhere, put a link in `~/.local/bin`, the folder for one's own commands (Linux puts it on
the `PATH` at login when it exists; macOS needs it added): `ln -s "$PWD/venv/bin/diane" ~/.local/bin/diane`. Or, in place
of the venv lines, `uv tool install -e .` (or `pipx install -e .`): that makes a venv of its own and puts `diane` in
`~/.local/bin` (Windows: `%USERPROFILE%\.local\bin`; `uv tool update-shell` puts it on the `PATH`).

The tests check the install without a camera or a model: `pip install -r requirements-dev.txt` (pytest), then `python -m
pytest -q tests` (both with the venv's `pip` and `python`). On Windows those whose stand-ins are Unix scripts are
skipped.

Optional, the free local object models and voice transcription (about 6 GB with torch; a GPU helps, about 1.2 GB of
its memory and a few more while they look; weights download into `models/` on first use; run on Linux only so far):

```
python3 -m venv venv-detect && venv-detect/bin/pip install -r requirements-detect.txt
```

Without it, set `[vision] enabled = false` in `DATA/diane.toml` in the next step (the example has it on, and every
command then warns that venv-detect's Python is missing); the models judge from the pictures alone. The faster looks
and the first word of [SITE.md](SITE.md) need the local models.

**Without an NVIDIA card leave the object models out** (`enabled = false`). Two of them follow every clip at ten
pictures a second, and the CPU is far from that: on an Orange Pi 5 Plus one picture took 5.8 s, and 0.8 s with the small
`yolo26s.pt`, so that a clip of ten seconds would hold up the looks for minutes. For the voice transcription alone,
torch without NVIDIA's libraries is enough (1.3 GB in place of 6), installed before the line above:

```
python3 -m venv venv-detect && venv-detect/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
```

`No space left on device` while `pip` runs, on a disk with room: it unpacks in `/tmp`, which many systems keep in
memory. `TMPDIR=~/tmp` (a folder that exists) in front of the line gives it the disk.

## 3. Describe your site

Ask the owner, and write their answers, in their words, into `DATA/diane.toml`: edit the file with your own file
tools (there is no command for it; it is TOML with a comment at each setting, and `diane status` reads it back or
says what is wrong). What every site needs:

- `[site] about`: what the place is and what they want watched, in their words; every model reads it.
- `language`: the language the owner reads (`en` by default; [LANGUAGES.md](LANGUAGES.md)).
- `quiet_hours`: only what is urgent is told at once in these hours.
- `never_touch`: cameras Diane must never change or restart, e.g. one that streams live: ask the owner whether there
  is one, and name its id. She still watches it: whether a camera is looked at is decided by the next line.
- `[watch] cameras`: the cameras to watch (empty: every camera that writes event files); `[watch] skip`: cameras
  never to look at, even when `cameras` names them. To leave one camera out, name it in `skip` and keep `cameras`
  empty: a camera added later is then watched, not forgotten. When the owner names the few cameras to watch, name
  those in `cameras`.
- `[sara] recent_minutes`: the cameras' `--recent` in minutes, never more (30 with step 1's line; the example has 10).

What an owner may want to say, and can also say later:

- `severity`: their own guide in place of the generic one (0 nothing real, 1 routine, 2 for the report, 3 urgent).
- `persona`: how Diane speaks to people, a character in the owner's words; empty, she is a calm, attentive colleague
  of the team who writes whole natural sentences, never like a machine.
- `vocab`: words of the site the open object model should look for (`["heron", "tractor"]`).

Everything else has a default that is good for the first weeks. What makes Diane faster, and what a gate, a door or a
dark camera needs, is in [SITE.md](SITE.md): come back to it when Diane has run for some days.

## 4. Choose the models

Two roles. The **observer** gives the first look at every event that passes the free filters: many calls, it must
be fast and see pictures. The **operator** (Diane) checks what matters, tells each episode in one line, reviews
each camera every few hours and answers the chat. `[models.observer]` and `[models.operator]` (and
`[models.chat]`, the operator's by default) each name a provider; the operator's lasting session takes its own
model at step 7:

| provider | observer | operator | how it is paid | set up |
|---|---|---|---|---|
| `anthropic` (default) | Claude Haiku 5.5 | Claude Opus 5.5 | per token, from API credits | `ant auth login` (Anthropic's CLI), or `ANTHROPIC_API_KEY` |
| `claude-code` | Claude Haiku 5.5 | Claude Opus 5.5 | a Claude subscription: its limits, shared with your other Claude use | Claude Code installed (`curl -fsSL https://claude.ai/install.sh \| bash`; on Windows `powershell -NoProfile -Command "irm https://claude.ai/install.ps1 \| iex"`, from cmd or PowerShell alike) and signed in by the owner on that machine (a Mac needs macOS 13 or newer for it); optional: an API `fallback` for when the subscription is near its limits |
| `openai` with OpenAI | a vision model | a vision model | per token | `api_key_env = "OPENAI_API_KEY"`; newer models: `max_tokens_field = "max_completion_tokens"` |
| `openai` with Gemini | a vision model | a vision model | per token | `base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"`, `api_key_env = "GEMINI_API_KEY"` |
| `openai` with a local server | e.g. `qwen2.5vl:7b` on Ollama | possible, slow for reviews | free, your GPU | `base_url = "http://localhost:11434/v1"` |

**A key and the service.** Diane as a service (step 6) sees no variable of the owner's shell. `ant auth login` works
there as it is; a key goes into a file only the owner can read, named in the role: `api_key_file =
"~/.config/diane/openai.key"` (the owner pastes it there, as the bot's token in step 5).

**With a Claude subscription alone, set `provider = "claude-code"` for both roles** (the example has a block for it);
no API key is needed then.

The owner signs in to Claude Code on the machine itself: `claude auth login`. The installer puts `claude` in
`~/.local/bin`, which may not be on the `PATH` (Diane looks there): then `~/.local/bin/claude auth login`, and on
Windows, from the home folder where a terminal or ssh starts, `cd .local\bin` and `.\claude auth login` (in cmd and
PowerShell alike). Over ssh it prints a link to open in any browser and asks for the code that page shows: the owner
types it there, never into a chat with an agent (whoever holds the code holds the subscription). Do not check it with
`claude auth status`: it prints account ids, which go nowhere.

Claude is what Diane is tuned and used with. The `openai` provider is tested against a stand-in server, not against
each service: before you switch a role, try the model on your own past events (`venv/bin/python tools/try_observer.py
--provider openai --base-url URL --model ID EVENT_ID ...`).

**What it may cost.** `[budget] usd_per_day` (5) caps both models together; over it Diane only counts events. The
chat has a budget of its own. For a service with a price, give `price = [input, output]` (USD per million tokens) so
that the budget counts it. Through a subscription the models cost nothing per call: what limits them is the
subscription itself, and `diane status` shows how full it is. Past `quota_stop` of its fullest window (or when it
refuses), a role with a `fallback` asks that model; a role without one keeps asking the subscription, and what it
refuses waits until it answers again ([below](#when-the-internet-is-away)). (`fallbacks = true` is another thing, for the
`anthropic` provider only: Anthropic's server answers a refusal with another Claude model.)

## 5. Messages and the chat (Telegram by default)

1. Make a bot with @BotFather; put its token in a file only you can read. Linux and macOS:
   `mkdir -p ~/.config/diane && install -m 600 /dev/null ~/.config/diane/telegram.token`, then paste the token
   into it with an editor. Windows, from the home folder where a terminal or ssh starts: `mkdir .config\diane`,
   then, at the PC itself (over ssh Notepad opens no window), `notepad .config\diane\telegram.token` and paste the
   token there. Both lines work in cmd and PowerShell alike; a Windows home folder is open only to its user and the
   administrators, so the files in it need no chmod.
2. In `DATA/diane.toml` take the comment marks off the owner's `[[notify.channels]]` block (`name = "owner"`) and off
   `[chat]`.
3. The owner writes to the bot once; then `venv/bin/diane telegram-setup` (on Windows `venv\Scripts\diane
   telegram-setup`; so for every `diane` line) saves the id of that private chat, without showing it, and with it who
   the owner is. `diane notify-test` tries every channel: it must be the owner's phone that gets it.
4. For a group: the block `events` too, with its `language` and `skip` rules (and `auto = false` in the owner's, when the
   events are to go to the group alone); add the bot to the group, `diane telegram-setup --group --wait 600`, write in
   the group. If people should call the bot by name without @, turn its privacy mode off in @BotFather (`/setprivacy`).
   A Diane already running on the same bot takes its messages first: telegram-setup then reads the chats it met.
5. What decides when a message goes:
   - `min_severity` and up goes at once by day, and waits for the digest in the quiet hours; what is `urgent` goes at
     any hour. With `digest_min_severity` below it, the band between waits for the next digest (`digest_at`, the
     morning message).
   - `through_operator = true` in `[notify]` gives the operator's agent the first word on what people hear without
     having asked: it writes the morning summary itself, also after a night with nothing to tell, and is asked before
     an episode's end goes out ([WAKE.md](WAKE.md), `morning` and `episode_end`). What it leaves goes as it would
     without the setting.
   - `video` sends the clip with the picture as one album. What follows an earlier message comes as a new message;
     `replies = true` on a channel and `group_replies = true` in `[chat]` quote it instead, which helps only a busy
     group.
6. The people Diane may meet go in a private file (`[chat] people_file`, chmod 600 on Linux and macOS): name, role,
   language, Telegram id. Only the owners (`[chat] owners_file`) may correct Diane from a chat.

Telegram can wait: without a channel, what would be sent goes to `DATA/alerts.jsonl` only (the run's first line
says "channels none"), and there is no chat.

Another app: a `type = "command"` channel runs any program with the message (ntfy, Slack's webhook, e-mail). The
chat itself is Telegram's; another chat app is a new listener beside `src/diane/chat.py`.

## 6. Run

**A dry run** shows the install whole without a model: Diane follows Sara's events, takes their pictures, runs the
local models and fills the ledger.

```
venv/bin/diane run --dry     # Windows: venv\Scripts\diane run --dry
```

In the background, for an agent: `nohup venv/bin/diane run --dry > DATA/run.log 2>&1 &` (stop it by its pid; in Git
Bash, which is Claude Code's shell on Windows, the same line with `venv/Scripts/diane`).

A good dry run: events arrive as something moves (`diane status`: "dry run" counts above zero after a few
minutes of motion), pictures appear under `DATA/pictures/DAY/CAMERA/`, and nothing is looked at (`diane last` is
empty: no model was asked).

**Then the models.** To check that they answer: `venv/bin/diane ask "What does camera ID show now?"` (it needs a chat
model: `[models.chat]`, else the operator's). With `provider = "none"` for the operator
([below](#7b-the-agent-you-already-have)), check the observer on an event of the dry run instead: `venv/bin/python
tools/try_observer.py EVENT_ID`, with the id of the newest event the dry run kept: `venv/bin/python -c "from
diane.ledger import Ledger; print(Ledger().q(\"SELECT MAX(id) FROM events WHERE status='dry'\")[0][0])"`.

**As a service** that starts by itself: `venv/bin/diane service install` (Linux: a systemd user unit; macOS: a
launchd agent, its output in `~/Library/Logs/diane/diane.log`; Windows: a task of Task Scheduler, without a
window, its output in `DATA\logs\diane.log`). `diane service status` shows it, `diane service remove` takes it
away. End a `diane run` started by hand first: only one watcher runs at a time.

- **Linux**: the units start at the owner's login, and at boot without a login only after `loginctl enable-linger`
  (the install says when that is not set; ask the owner whether the machine should run Diane with nobody logged in).
- **macOS and Windows**: the services belong to the owner's login session and start when the owner logs in, not at
  boot. A machine that should run Diane without a person logs in by itself (the owner's setting).

**After a change of the settings** restart her: `diane service restart` (without the service: end `diane run` and start it
again). She reads `DATA/diane.toml` at her start alone.

Diane starts no camera; whether Sara's cameras start with the machine is set up with Sara.

## 7. The operator

Two ways: a lasting Claude Code session of Diane's own (7a), or an agent the owner already runs (7b). An owner with
neither (API credits or a local model alone) skips this step and the next: the model of `[models.operator]` then takes
the second looks, the reviews and the chat, one question at a time.

### 7a. A session of Diane's own

One lasting Claude Code session ([why](OPERATOR.md#why-one-lasting-session)), with
`--permission-mode auto` (Claude Code's own judgement allows or refuses each action; deny rules keep it out of the
secrets, Sara's `cameras.ini` and Diane's code). Tell the owner before they say yes. It needs Claude Code installed
and signed in by the owner (if you are Claude Code, the sign-in you run on is that one). One command sets it up and
checks it:

```
venv/bin/diane operator setup --dry-run      # what it would do
venv/bin/diane operator setup                # Windows: venv\Scripts\diane operator setup
```

It chooses this system's form, and says which:

- **console** on Linux and macOS with tmux. Where tmux is missing, setup chooses the hosted form there too and
  says so: for the console install tmux first (Linux: `sudo apt install tmux` or `sudo dnf install tmux`; macOS:
  `sudo port install tmux` or `brew install tmux`), and ask the owner when they did not say which. It is an
  interactive session in a tmux server of its own, kept running by the system (a systemd user unit; on macOS a
  launchd agent of the owner's login session, like the watcher's). The owner can attach to it as their console
  (`tmux -L diane-operator attach`), and with `--remote-control NAME` reach it from the Claude app as NAME. It
  listens with `diane wait`.
- **hosted** on Windows, where there is no tmux, and with `--form hosted`: Claude Code in print mode, fed one line
  at a time by Diane; its log is `diane session screen`. It runs as a service like the watcher (on Windows a task
  that starts at the owner's login). Diane and Claude Code run natively beside Sara there, not inside WSL.

The session has a model of its own, apart from `[models.operator]` (the one-shot model that answers when the session
does not): Claude Opus 5.5 at high effort unless you say otherwise, `venv/bin/diane operator setup --model ID --effort
LEVEL` (kept in `[session]`).

Setup writes `[session]` in `DATA/diane.toml` (a copy of the file first), Claude Code's deny rules in the session's
folder (added, never taken away), a short `CLAUDE.md` there when there is none, and the service; it restarts the
watcher and waits until the operator listens. What it cannot do it says, with whose it is:

- **the folder's trust question** is answered once by the owner: `tmux -L diane-operator attach`, then the arrow down
  and Enter for "Yes, I trust this folder" (the question's first line is "No, exit": Enter alone ends Claude Code, and
  the service asks again half a minute later);
- **a missing sign-in**, and Claude Code's first-start questions (the look of the text) on a machine where it was
  never opened in a terminal, are the owner's too; `diane session screen` shows what the console asks.

Run it again after that: it changes only what is not yet so. `diane operator status` shows the form
and what runs; the way back is the same command with the other `--form` (the two never run together: setting one
up ends the other).

### 7b. The agent you already have

Instead of the console or the hosted session, the operator can be an agent the owner already runs: you, if you stay
on this machine, or a desk bot, or another agent's one-shot command. Diane then wakes it when something needs it, and
it answers with Diane's commands. Nothing of the hosted session is needed ([WAKE.md](WAKE.md) has every detail).

1. **The wake command.** Something that takes one JSON object on its standard input and hands it to the agent:
   [examples/wake.py](../examples/wake.py) appends it to a file the agent reads (`--append FILE`), or runs a
   command line with the wake's fields in its arguments (`--run ...`: a message bus, an agent's one-shot
   command). Try it by hand first: `echo '{"kind":"note","text":"test"}' | python3 examples/wake.py --append /tmp/t.jsonl`.
2. **The setting**: `venv/bin/diane operator setup --form wake --wake python3 /path/to/diane/examples/wake.py
   --append /path/to/inbox.jsonl` (`--wake` last: all that follows is the command) writes it in `[session]` and
   restarts the watcher.

   With the owner's word, `provider = "none"` in `[models.operator]`: then no operator model is asked in the
   agent's place, and a second look nobody decides leaves the first look standing ([WAKE.md](WAKE.md#without-an-answer)).
3. **The skill file**: give the agent [skills/diane-operator/SKILL.md](../skills/diane-operator/SKILL.md) the way it
   takes skills or standing instructions (each wake names its path in `skill`). It says what a wake holds, how to
   look further, how to answer and teach, and the rules that hold.
4. **The JSON commands**, for the agent to look on its own: `diane status --json`, `diane episodes --json`,
   `diane episode N --json`, `diane last --json`, `diane policy --json`, `diane rules --json`, or the same as the
   tools of `diane mcp` ([MCP.md](MCP.md)).
5. Restart Diane (`diane service restart`). `DATA/wakes.jsonl` shows each wake that went, whether it worked and how long
   it took; Diane's log says when one failed or hung.

An agent that runs background commands needs no wake command: `diane operator setup --form listen`, and the agent
runs `diane wait` in the background ([WAKE.md](WAKE.md#listening-instead-of-a-wake-diane-wait)); after a
compaction or a restart the skill has it run `diane pending` and start `diane wait` again. Give it Claude Code's
deny rules or the like of them (`diane session deny` prints them: secrets, Sara's `cameras.ini` and the copies
beside it, Diane's code, `git push`, `sudo`).

If the agent tells people itself, leave `[notify]` without automatic channels (or give each different people), so
that nobody hears the same thing twice.

## 8. Handing over

The session that installed Diane is the operator's first shift. Diane's session is the next one, and it remembers
nothing of yours. Write what you learned into its folder (`DATA/session`), in `handover.md`:

- who the owner is and how they like to be spoken to;
- what the site is, and the cameras with what to watch at each;
- each decision, with the owner's own words and the date;
- the channels and who reads them;
- what is still open.

Then tell it:

```
venv/bin/diane session send "Read handover.md in your folder and fold what matters into your CLAUDE.md."
```

Read its answer (`diane session screen`: the hosted session's log, or the console's screen). From then on the owner talks
to Diane in Telegram; where Telegram waits, on the machine: `diane session send "..."`, with the answer in the same
place. Your session can end.

**Next**, on the first days: [SITE.md](SITE.md). How Diane learns what the owner says, and what can be set for a
gate, a door, a dark camera.

## When something is away

Nothing has to be set for any of these.

### When the internet is away

Diane notices it by a question that gets no answer: within about 5 seconds when connections fail, after 45 seconds when
they open and nothing comes back (`timeout` of `[models.observer]` changes that).

- **The models out of reach** (no network, that one destination, the service full, the subscription at its limit with
  no fallback that answers): the looks wait, `waiting` in `diane status`, with their pictures and clips. The oldest is
  asked again once a minute. With the first answer the others follow in the order they happened; what happened is
  entered in the report under its own time, and one message tells the whole: to the operator's agent as a note
  ([WAKE.md](WAKE.md#what-a-wake-holds), `outage`), without one to the channels, by their own rules. A look that has
  waited a day is not judged any more; its pictures stay. A first word still goes out if Telegram is there; what
  follows it says that the closer look comes later.
- **Telegram out of reach**: a message that found no connection is kept, tried again once a minute, and all of them go
  as one that says when each thing was. First words are not kept: they tell of a moment. (Telegram's side closes a
  connection now and then while the line is fine: a call cut before it was out is sent once more at once.)
- **The operator's agent** mostly runs on the same line as the observer: `diane wait` hands it nothing while that is
  away. (When only the observer stopped, at its part of the subscription, `quota_stop`, the agent goes on and is told
  that looks wait.) A console session whose turn failed all the same, so that nobody listens any more, is told so in
  one line by its launcher after ten minutes.

To see it work without pulling a cable, start a test Diane (its own `DIANE_DATA`) with
`HTTPS_PROXY=http://127.0.0.1:9`: every call to the models is refused.

### When Diane herself stood still

When the machine froze or lost its power, or the watcher was stopped or hung for two minutes and more, the next start
makes good what it can: what Sara wrote meanwhile and Diane never took is looked at now as long as a camera still holds
its pictures (they are in the memory of the camera's own process, so a reboot ends them), the happenings that are over
are closed into the report under their own time, and one message tells the whole: to the operator's agent as a note
([WAKE.md](WAKE.md#what-a-wake-holds), `standstill`), without one to the channels, by their own rules. It names the
site's own events that nobody was given, and says how many events could not be looked at any more. No first word goes
out for a moment that is over. The minutes in which no camera ran are lost.

### When a camera is away

A watched camera that Sara runs but that gives no picture, or whose process ended after it played, for `[watch]
camera_gone_after_s` (300; 0: off) is told to the operator in one line (cameras gone together in one), and once more
when it gives pictures again; the operator decides who else hears it ([WAKE.md](WAKE.md)). When the machine starts
again and (nearly) none of the cameras runs, the line comes after about a minute.

## What stays on your machine

Nothing that names your place, its people, an address, an id or a token goes into git. The repository holds the
program and its generic defaults; your site lives in Diane's data folder (`DATA/`) and `~/.config/diane/`, both outside it.

| where | what | in git |
|---|---|---|
| this repository | the code, the generic defaults (`src/diane/config.py`), the prompts, Diane's words in English, Korean and French, the example settings, the docs, tests with made-up cameras | yes |
| `DATA/diane.toml` (or `DIANE_CONFIG`) | your settings: the site's description and language, severity guide, cameras never to touch, models, budget, channels, chat | no |
| `DATA/policy.json` | each camera's policy (regions, instructions, severity guide, trackers' words), written by the operator (Diane) | no |
| `DATA/owner.json` | the owner's facts about cameras (`diane note`) | no |
| `DATA/ledger.sqlite3` | events, verdicts, episodes, reviews, changes, labels, spend | no |
| `DATA/pictures/`, `DATA/media/`, `DATA/reports/` | every look's pictures (30 days), each real episode's keepsake (a year; `[media] keep_media_days_by_camera` gives a camera its own time, a month where people are seen, say), the daily pages | no |
| `DATA/words/` | Diane's words in your other languages (yours to correct) | no |
| `DATA/states/` | the doors and gates that are read, with their reference pictures | no |
| `DATA/session/` | the operator's session: its notes, journal and settings | no |
| `DATA/site/` | the site's own tools and feeds (`site.toml`), unless `[site] tools` names another folder | no |
| `DATA/chat*`, `DATA/notify-sent.jsonl`, `DATA/alerts.jsonl`, `DATA/quota.json`, `DATA/cameras-played.json` | the chat's state, sent messages' references, alerts, the subscription's state, the cameras that played at the watcher's last look | no |
| `DATA/wakes.jsonl`, `DATA/site-tools.jsonl`, `DATA/spoken.jsonl` | what was handed to the operator's agent, each run of a site's tool, what was said aloud and what was asked (a month) | no |
| `DATA/voices/` | the speech program's voices | no |
| `~/.config/diane/` (chmod 600) | the bot's token, chat ids, owners, the people list; `backups/`: the copy of Sara's `cameras.ini` Diane keeps before each change it makes (camera passwords: 0600 in a 0700 folder) | no |
| Sara's `cameras.ini` | the cameras and their addresses: Sara's file; Diane edits only motion regions, with your leave | no |
| `DATA/items/` | each item handed to an outside operator agent, kept whole for a week (0600 in a 0700 folder) | no |
| `models/`, `venv/`, `venv-detect/`, `venv-speech/` | downloaded weights, environments | no |

`DIANE_DATA` names another data folder. The secrets stay apart from it on purpose: Diane's session writes in its
data folder (the settings, the policy) and never reads `~/.config/diane/`. A fork of Diane for another site needs no
change in the code: only its own `DATA/diane.toml` and files.

**From a Diane before 2026-12-19**, which kept the site in the checkout's `data/`, its session in
`~/.local/share/diane/session` and its copies of `cameras.ini` in `DATA/backups/`: with Diane and its session stopped,
move what `data/` holds into `DATA/` (`diane status --json` names it), on macOS and Windows that session folder to
`DATA/session`, and the old copies of `cameras.ini` (they hold passwords) into `~/.config/diane/backups/`. Then run
`diane operator setup` again: it adds the deny rules that are new.
