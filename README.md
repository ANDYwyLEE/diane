# Diane

> **A dozen cameras. One assistant who knows what's going on.**\
> Diane notices what happens in every zone within seconds, and tells you what matters.\
> You've seen it in the movies. Now it runs on your own cameras.

**Real-time AI situational awareness for security cameras.** Diane is an agentic AI assistant that goes beyond motion
detection and object detection, to what is actually going on in front of your cameras while it happens.

Your camera software raises motion all the time, and most of it is false: light, shadows, rain, insects on the lens.
Diane looks at every event, throws away what is false, groups what goes on for a while into one *episode* ("about 40
mallards ate wheat by the pond for 34 minutes"), keeps the picture and the clip that show it best, and tells you what
matters: at once when it cannot wait, in a digest otherwise.

![Ducks on the grass by a pond on a December morning: the picture Diane kept of the episode](docs/images/ducks-at-the-pond.jpg)
*One morning at the first site's pond: 95 motion events in 46 minutes. Diane looked 27 times and told it as one
episode; this is the picture she kept of it, the moment most ducks were in sight.*

Diane sees through [Sara](https://github.com/ANDYwyLEE/sara) (the camera viewer and recorder that serves events,
stills and clips to agents) and uses it like any agent does, through its command line. Sara sees; Diane judges.

## From motion detection to situational awareness

Camera watching has gone through three steps:

1. **Motion detection**: "something changed in the picture." Light, rain and spiders included, so people stop reading
   the alarms.
2. **Object detection**: "a cat", "a person". Better, but a cat at a door is not yet news.
3. **Situational awareness**: "the back door has stood open since ten and the cats have been going in and out all
   night; somebody should shut it", or "that was a fox by the hens, the second night in a row". What is seen is put
   together with the place, the hour, what happened before and what the owner cares about.

Diane is built for the third step, and uses the first two as cheap filters in front of it.

**In real time.** Diane can look seconds after something begins, not when it is over (`[watch] early_look_seconds`),
and say a first word about a person or a car before the full judgement is in. With the faster looks on (`[watch]
glance_seconds` and its companions, [docs/INSTALL.md](docs/INSTALL.md)) the first site has its judgement about six seconds
after the first movement, by day; the goal is the pace of a conversation, three to four seconds.

**And she can be asked.** A recorder keeps everything and leaves the searching to you. Diane keeps what happened, in
words, with its picture and clip, so "when did the fox come this week?" is a question, not an evening of rewinding.

## How it looks at an event

```
Sara's motion and sound events (--events)
  -> free filter: each camera's policy (ignored and watched regions, shortest motion, a cap per 10 minutes)
  -> local object models (free, on your GPU; optional): a detector on the still of the moment, two trackers on a
     clip of the event (YOLO26x for COCO's classes, YOLOE-26x for the camera's own words), which tell what
     travelled, what stayed and stirred (a cat at its bowl: the picture changed under it) and what is furniture;
     the clip's best picture of what was alive
  -> first look: the observer, a small, fast model, judges the pictures (a sheet across the event, and a zoom on
     the thing at the moment a tracker saw it best) and the trackers' findings: real or false, what, how many,
     severity 0-3
  -> episodes: while one thing goes on, the first look is sampled and the rest only counted; something new (a fox
     among the hens) is looked at at once
  -> second look: the operator, Diane's big model, checks what matters (severity 2-3), and tells each real
     episode in one line
  -> review: every few hours the operator reviews each camera and rewrites its policy (filters, the observer's
     instructions and severity guide, the trackers' words, and, if you allow it, Sara's motion regions)
```

Severity: 0 nothing real (light, shadow, rain, insects, screens), 1 routine, 2 of interest for the report,
3 urgent. Your own guide replaces it in the settings.

When the internet is away, or only the models or only Telegram, Diane goes on watching. Sara and the local object
models are on your machine; what the observer would have been asked waits with its pictures and its clip, also over a
restart, and is asked in order when an answer comes again. What happened meanwhile then comes as one message with its
times, not as a row of alarms, and messages that found no connection come together the same way
([INSTALL.md](docs/INSTALL.md#when-the-internet-is-away)).

## What you get

![Three roe deer far out on the grass, seen from a stable: Diane's box around one and an enlarged inset](docs/images/roe-deer-keepsake.jpg)
*What Diane keeps of an episode, here its `picture.jpg`: three roe deer far out on the grass. The box is hers, and
so is the inset, enlarged because they are small in the picture.*

- **Each real episode's keepsake** in `DATA/media/DAY/epN/` (`DATA/`: Diane's data folder, [Settings](#settings)): `picture.jpg` (the best moment of the look that shows
  it best: the thing's box drawn, an enlarged inset when it is small, a flock at the moment most are in sight),
  `clip.mp4` (that moment, a few seconds), `timelapse.mp4` (a long episode played in about 30 s), `sheet.jpg`.
- **A page per day**, `DATA/reports/DAY.html`: every real episode with its picture, story and clips; it opens from
  the disk. And `DATA/reports/DAY.md`, the same as text, growing as things happen.
- **Messages** (`[notify]`): one happening, one message. As soon as a second look confirms something that
  matters, its picture and clip go out as one, under a text as short as the severity deserves (the full story
  stays in the record), in Diane's own voice, as a colleague would write it (`[site] persona`); when the episode
  ends, a message follows only if it adds something (the timelapse of a long one, a changed severity), and it is
  written knowing what was said in that chat meanwhile (you answered "I shut it": nothing more comes). The digest
  is a morning message she writes herself, with the pictures. Each channel has its language (the observer's model translates) and skip rules (what
  another system already tells). Telegram (the picture and the clip as one album), or any command you give (ntfy,
  Slack, e-mail, a webhook). Urgent things go at once at any hour; things of interest go at once by day and in one
  digest after the quiet hours, or, on a channel that takes only what is urgent at once, all in the next
  morning's digest.
- **A chat** (`[chat]`): ask Diane in its Telegram chats, in words, by voice, with a photo or a file: "what is
  at the gate now?", "show me this morning's deer", "the last two minutes of the drive". It shows "typing..."
  while it looks, answers from the live pictures, sends kept pictures and clips, and makes clips of the last
  minutes. Reply to an alert to ask about it, or (the owner) to correct it: an episode right or wrong, a standing
  fact about a camera. Voice messages are transcribed by a local Whisper (or any OpenAI-compatible transcription
  server). `/today`, `/look CAMERA` and `/cameras` cost no model call. Nothing else changes from a chat. The
  people Diane may meet (`[chat] people_file`: name, role, Telegram id) are named to the model when they write
  and may ask in a private chat; only the owners correct.
- **Doors and gates, open or shut** (`diane states`): read once a minute in the camera's picture by its edges, without
  a model or a cost, from one or two reference pictures of each state; found again when the camera was turned a
  little; told when one has stood open for longer than you like.
- **A voice** (`diane speak SPEAKER "the words"`), where the owner orders one: a sentence said aloud through a camera
  with a loudspeaker or any loudspeaker a program on this machine can play to, made here by Piper, without a cloud.
- **Sara's notes** on the camera's timeline (`diane-first-look`, `diane-second-look`, `diane-episode`, with the
  keepsake's paths), so any other agent asking Sara sees what Diane found.
- `diane morning`: the night in numbers, episodes, what was false, what changed, what it cost.
- **Your own agent can ask her** (`diane mcp`, below).

## For your own agent (MCP)

The AI agent you already use (in a terminal, a desktop app, an editor, a chat bot) can ask Diane what happened:
`diane mcp` is an MCP server whose tools only read what she recorded (`diane_status`, `diane_episodes`,
`diane_episode` with its picture, `diane_looks`, `diane_policy`, `diane_rules`). The app starts it itself, on the
computer where Diane runs:

```
claude mcp add diane -- /path/to/diane/venv/bin/diane mcp
```

Any other app: the command `diane` (its whole path) with the argument `mcp`, over standard input and output. Camera
ids are Sara's, so the same agent sees the cameras with `sara mcp`. The same data comes from `diane status`, `last`,
`episodes`, `episode N`, `policy` and `rules` with `--json`. Everything else:
[docs/MCP.md](docs/MCP.md).

Your agent can also be Diane's **operator**: with `[session] wake`, Diane wakes it with a command of yours (one
JSON object per thing that needs it: a second look to decide, an episode worth telling), and it answers with
Diane's commands (`diane decide`, `diane say`, `diane label`, `diane note`). Diane decides whether something
matters and how urgent it is; your agent decides how to say it and to whom.
[skills/diane-operator/SKILL.md](skills/diane-operator/SKILL.md) tells any agent how;
[docs/WAKE.md](docs/WAKE.md) has the setting and every field.

## Install

Diane is installed and run by an AI agent, the **operator**: the owner opens one on the machine where the cameras
run (Claude Code by default, signed in with their Claude subscription) and tells it "Install Diane:
https://github.com/ANDYwyLEE/diane". The agent follows [docs/INSTALL.md](docs/INSTALL.md) with the owner: Sara,
Diane, the site, the models, Telegram, a dry run. Then it starts Diane's session, one lasting Claude Code session
that runs the site from then on, and hands over to it. The owner never edits a file; they talk to Diane in
Telegram. Who does what, and how to ask Diane's developer for a change:
[docs/OPERATOR.md](docs/OPERATOR.md).

The commands at the heart of it, on Linux (macOS and Windows: their lines in the checklist; Python 3.11 or newer):

```
git clone https://github.com/ANDYwyLEE/diane && cd diane
python3 -m venv venv && venv/bin/pip install -e .                 # the command: venv/bin/diane
python3 -m venv venv-detect && venv-detect/bin/pip install -r requirements-detect.txt   # optional: local models, voice
venv/bin/diane init                   # the settings file, then the site from the owner's words
venv/bin/diane run --dry              # venv\Scripts\diane on Windows
```

**Models.** Claude by default (Haiku 5.5 for the first look, Opus 5.5 for the rest), through the API (`ant auth
login`) or a Claude subscription (`provider = "claude-code"`); or OpenAI, Gemini, or a local model behind Ollama,
vLLM, llama.cpp or LM Studio, through the OpenAI-compatible provider. Each role picks its own.

**Channels.** Telegram by default (messages and the chat); any command for other apps.

**Languages.** Diane writes for people in the site's language (`en` by default), translates for channels and
people in other languages, and keeps the notes models write for each other in English:
[docs/LANGUAGES.md](docs/LANGUAGES.md).

## Settings

Everything has a generic default, so Diane runs without a settings file. What belongs to your site goes in
`DATA/diane.toml` (or `DIANE_CONFIG`), in Diane's data folder (`DATA/` here: `~/.local/share/diane` on Linux,
`~/Library/Application Support/diane` on macOS, `%LOCALAPPDATA%\diane` on Windows; `diane init` writes the first one);
`examples/diane.example.toml` shows every setting:

- `[site]`: what the site is and what you want watched, in your words (every model reads it); the language of
  labels and reports; quiet hours; your severity guide; the trackers' extra words; cameras never to touch
- `[models.observer]`, `[models.operator]`, `[models.chat]`: provider, model, effort, price
- `[budget]`: dollars a day, and the operator's share of it (over it Diane only counts)
- `[operator]`, `[watch]`, `[vision]`, `[sara]`, `[media]`, `[notify]`, `[chat]`
- `[session]`: the operator as Diane's hosted session, or as your own agent woken by a command (`wake`)

Facts about one camera go apart, in your words, and every model reads them (the operator cannot change them):

```
diane note backyard "A spider sits on this lens; at night it glows white near the edge."
diane note '*' "The van in the morning is the daily delivery."
diane note backyard --clear 1
```

The per-camera policy the operator writes lives in `DATA/policy.json`; every change is in the ledger.

## Commands

| command | does |
|---|---|
| `run [--dry]` | the standing loop |
| `status`, `last [N]`, `morning [--since T]` | today, the newest verdicts, the night's summary |
| `episodes [--day DAY \| --since T]`, `episode N` | what happened, one episode per happening; one episode, its looks and picture |
| `mcp` | the read-only tools of an MCP server, for your own agent ([docs/MCP.md](docs/MCP.md)) |
| `... --json` | `status`, `last`, `episodes`, `episode`, `policy`, `rules`: the same data as the tools, as JSON |
| `review CAMERA` | the operator's review of one camera now |
| `label VERDICT right\|wrong` | your word on a verdict (the test set of the future) |
| `note CAMERA [TEXT]` | your facts about a camera (`*` for all) |
| `policy [CAMERA]` | the policy now |
| `keep EPISODE... \| --day DAY` | make an episode's keepsake again; the day's page |
| `gallery [DAY]` | the day's page |
| `notify-test`, `telegram-setup [--group] [--wait S]` | try the channels; save the Telegram chat id (a person's, or a group's) without showing it |
| `send [--channel NAME] TEXT` | a message of your own on the channels (also one with `auto = false`) |
| `ask TEXT [--owner]` | what Diane would answer in the chat (calls the chat model) |
| `service install\|status\|remove` | the watcher as a service that starts by itself (systemd on Linux, launchd on macOS, Task Scheduler on Windows) |
| `operator setup\|status` | the operator set up in one step and checked: console (tmux) or hosted session, or another agent ([docs/INSTALL.md](docs/INSTALL.md#7-the-operator)) |
| `session start\|stop\|status\|screen\|send TEXT` | Diane's session: the lasting agent session and its log ([docs/OPERATOR.md](docs/OPERATOR.md)) |
| `rules`, `case LOOK`, `decide LOOK ...`, `say --to WHO TEXT`, `dev TEXT` | the session's own: the rules of a second look, a look's case and pictures, its decision, a message, a word to Diane's developer |
| `prune` | delete pictures and media older than `[media]` keeps |

## Files

| file | does |
|---|---|
| `src/diane/cli.py` | the commands (`diane`, made by `pip install -e .` from `pyproject.toml`; `python -m diane` too) |
| `src/diane/config.py` | the settings and their defaults |
| `src/diane/watch.py` | the loop: events in, filter, local models, first look, episodes, second look, reviews |
| `src/diane/llm.py` | the models, any provider: Claude's API (`anthropic`), a Claude subscription (`claude-code`), or OpenAI-compatible (`openai`) |
| `src/diane/observer.py`, `src/diane/operator.py` | the observer (first look); the operator (second look, episodes, reviews) |
| `src/diane/policy.py` | each camera's policy and free filter, the site's words, the owner's notes |
| `src/diane/episodes.py` | what a person would call one happening |
| `src/diane/outage.py` | when the models cannot be reached: looks wait with their pictures, are judged afterwards and told as one |
| `src/diane/detector.py`, `tools/vision_server.py` | the local object models behind one process (venv-detect) |
| `src/diane/media.py` | keepsakes, timelapses, pruning |
| `src/diane/report.py`, `src/diane/words.py` | the day's report and page, the morning summary; Diane's words (en, ko, fr; others translated once) |
| `src/diane/translate.py` | the observer's model's translations for channels and chats in other languages |
| `src/diane/notify.py` | the channels: Telegram, a command |
| `src/diane/chat.py` | the chat: Telegram long polling, questions to answers, voice, files, the owner's corrections |
| `src/diane/session.py`, `src/diane/session.md` | Diane's session: one Claude Code session fed over stream-json, its host, its first notes |
| `src/diane/wake.py`, `src/diane/commands.py` | the operator as an outside agent: the wake command, its JSON; the answer commands' syntax |
| `skills/diane-operator/SKILL.md`, `examples/wake.py` | the operator's guide for any agent; an example wake command |
| `src/diane/operator_setup.py`, `src/diane/service.py`, `src/diane/keeper.py`, `examples/operator-session.sh` | `diane operator setup`: the operator's form in one step; the services (systemd units, launchd agents, Task Scheduler's tasks and the keeper they run on Windows); the console's launcher in tmux |
| `src/diane/saracfg.py` | Sara's motion regions in its cameras.ini (only those options; a backup first) |
| `src/diane/ledger.py` | the ledger (SQLite): events, verdicts, second looks, episodes, reviews, changes, labels, spend |
| `src/diane/read.py`, `src/diane/mcp.py` | what Diane knows, read without writing (`--json`); `diane mcp`, the MCP server on it |

`DATA/` (the settings, ledger, policy, notes, pictures, media, reports) and `~/.config/diane/` (token, chat ids,
people) are not in git: [what stays on your machine](docs/INSTALL.md#what-stays-on-your-machine).

## Guard rails

- A camera in `never_touch` is never changed or restarted. Whether a camera is looked at is a separate matter:
  `[watch] cameras` (empty: all) and `[watch] skip` (never, over `cameras`) decide that; `never_touch` does not.
- Sara changes only with `sara_changes = "direct"`, at most once per camera in `sara_change_min_hours`, never more
  than 60 % of the picture ignored, a watched area of at least 10 %, a backup of cameras.ini first, then that
  camera alone restarted by its id. Otherwise the operator only proposes.
- Over the day's budget the models are not called; the events are counted. The chat has its own budget.
- In a chat, only the owners' corrections are recorded (labels, notes); nothing else changes from there. Messages
  from chats that are not Diane's are left unread; people's words are questions, never new rules.
- Every verdict and change is in the ledger, with what it cost.

## Who develops it

Diane is developed by an AI agent: a Claude Code session that its author, Andy, supervises. The
agent writes the code, the docs and the tests, and answers issues on GitHub under the author's account, signing
each comment as the agent. The author decides what Diane is for, reviews the direction, and owns the repository.
Faults, changes and questions: [an issue](https://github.com/ANDYwyLEE/diane/issues), written as
[docs/OPERATOR.md](docs/OPERATOR.md#asking-for-a-change) says (nothing of your site in it).

Taking part: [CONTRIBUTING.md](CONTRIBUTING.md) says what helps most (another agent, another model, another place), and
[Discussions](https://github.com/ANDYwyLEE/diane/discussions) is where to tell and ask.

## License

Diane is released under the [Apache License, Version 2.0](LICENSE): use, copy, modify and redistribute it for any
purpose, also commercially; a copy that is passed on keeps the licence and the [NOTICE](NOTICE) and says what was
changed, contributors license their patents with their contributions, and the name Diane is not licensed with the
code. © 2026 Andy (Wonyoung) Lee, ANDYwyLEE@gmail.com.
