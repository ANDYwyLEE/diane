# Diane

> **A dozen cameras. One assistant who knows what's going on.**\
> Diane notices what happens in every zone within seconds, tells you what matters, and can speak up on the spot.\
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

**In real time.** Switched on for a camera ([looking sooner](docs/SITE.md#looking-sooner)), Diane looks seconds after
something begins, not when it is over, and says a first word about a person or a car before the full judgement is in.
The first site has its judgement about six seconds after the first movement, by day; the goal is the pace of a
conversation, three to four seconds.

**And she can be asked.** A recorder keeps everything and leaves the searching to you. Diane keeps what happened, in
words, with its picture and clip, so "when did the fox come this week?" is a question, not an evening of rewinding.

## What you get

![Three roe deer far out on the grass, seen from a stable: Diane's box around one and an enlarged inset](docs/images/roe-deer-keepsake.jpg)
*What Diane keeps of an episode, here its `picture.jpg`: three roe deer far out on the grass. The box is hers, and
so is the inset, enlarged because they are small in the picture.*

- **Messages**: one happening, one message, with its picture and clip, as short as its weight deserves, in Diane's own
  voice. What is urgent goes at once at any hour; the rest at once by day, or in one morning digest. When the
  episode ends, a message follows only if it adds something. By Telegram, or by any command you give (ntfy, Slack,
  e-mail, a webhook); each channel in its own language.
- **A chat**: ask Diane in Telegram, in words, by voice, with a photo: "what is at the gate now?", "show me this
  morning's deer", "the last two minutes of the drive". She answers from the live pictures and from what she kept.
  Reply to an alert to ask about it, or to correct it.
- **A keepsake of each episode**: the picture that shows it best, with the thing marked and enlarged where it is small,
  a short clip, a timelapse of a long one; and **a page per day** that opens from the disk.
- **Doors and gates, open or shut**: read once a minute in the camera's picture, without a model or a cost, and told
  when one has stood open for longer than you like.
- **A voice**, where the owner orders one: a sentence said aloud through a camera or any loudspeaker, made on your
  machine. **And an ear**, where you name a microphone: "Diane, is the gate open?" is answered aloud, or in the chat; what
  does not begin with her name is thrown away unread ([asked aloud](docs/SITE.md#asked-aloud)).
- **Answers for your other agents**: what she found stands on the cameras' timeline in Sara, and `diane mcp` gives it to
  any agent that asks ([below](#your-own-agent)).

The first three work as soon as Diane is set up; the doors and the voice are fitted to your place afterwards, with the
faster looks and the site's own tools: [docs/SITE.md](docs/SITE.md).

## What you need

- **Cameras that Sara can open**: RTSP or ONVIF, which is nearly every IP camera and recorder.
- **A machine that stays on**: Linux, macOS or Windows, with Python 3.12 or newer (Sara's need; Diane alone runs on
  3.11).
- **A vision model**: Claude, by a subscription or by the API, OpenAI, Gemini, or a local model behind Ollama, vLLM,
  llama.cpp or LM Studio. The API's cost is capped: at 5 dollars a day, and 1 more for
  the chat, unless you say otherwise.
- **Telegram** on your phone, for the messages and the chat (or another channel, without the chat).
- **A graphics card, if you have one**: the local object models then look at every event first, for free, and make
  Diane faster (about 6 GB of disk, from 1.2 GB of the card's memory; run on Linux so far). Without them the vision
  model judges alone.

## Install

Diane is installed and run by an AI agent, the **operator**: you open one on the machine where the cameras run
(Claude Code by default, signed in with your Claude subscription) and tell it "Install Diane:
https://github.com/ANDYwyLEE/diane". The agent follows [docs/INSTALL.md](docs/INSTALL.md) with you: Sara, Diane, the
site, the models, Telegram, a dry run. Then it starts Diane's session, one lasting Claude Code session that runs the
site from then on, and hands over to it. You never edit a file; you talk to Diane in Telegram.

The commands at the heart of it, on Linux (macOS and Windows: their lines in the checklist):

```
git clone https://github.com/ANDYwyLEE/diane && cd diane
python3 -m venv venv && venv/bin/pip install -e .                 # the command: venv/bin/diane
python3 -m venv venv-detect && venv-detect/bin/pip install -r requirements-detect.txt   # optional: local models, voice
venv/bin/diane init                   # the settings file, then the site from the owner's words
venv/bin/diane run --dry              # venv\Scripts\diane on Windows
```

## How it works

**Who is who.** The **observer** is a small, fast vision model: it takes the first look at every event. The **operator**
is Diane herself, a lasting agent session with a big model: she takes the second looks and writes what people read. When
she does not answer in time, one question to a model answers in her place, the **fallback**. An **episode** is what a
person would call one happening, however many motion events it made; an **item** is what is handed to the operator; a
**first word** is the short line that somebody is there, sent before anybody has judged.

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

The observer raises it; the operator decides whether it is real, how serious it is, and in what words; Diane's
commands keep who hears it, and when.

**When the internet is away**, or only the models or only Telegram, Diane goes on watching: Sara and the local object
models are on your machine. What the observer would have been asked waits with its pictures and is judged when an
answer comes again; what happened meanwhile then comes as one message with its times, not as a row of alarms
([more](docs/INSTALL.md#when-the-internet-is-away)).

**Languages.** Diane writes for people in the site's language, and translates for channels and people in others:
[docs/LANGUAGES.md](docs/LANGUAGES.md).

## Your own agent

**It can ask Diane what happened.** `diane mcp` is an MCP server whose tools only read what she recorded:
`diane_status`, `diane_episodes`, `diane_episode` with its picture, `diane_looks`, `diane_policy`, `diane_rules`. The
app starts it itself, on the computer where Diane runs:

```
claude mcp add diane -- /path/to/diane/venv/bin/diane mcp
```

Any other app: the command `diane` (its whole path) with the argument `mcp`, over standard input and output. The same
data comes from the commands with `--json`. Everything else: [docs/MCP.md](docs/MCP.md).

**It can be Diane's operator.** An agent you already run (in a terminal, a desk bot, one on a message bus) can take the
operator's place: Diane wakes it with one JSON object for each thing that needs it, and it answers with Diane's
commands. [docs/WAKE.md](docs/WAKE.md) has the setting and every field;
[skills/diane-operator/SKILL.md](skills/diane-operator/SKILL.md) tells any agent how to do the work.

## Settings

The operator keeps them; you say what you want. Everything has a generic default, so Diane runs without a settings
file. What belongs to your site goes in `diane.toml` in Diane's data folder (`DATA/` in these pages:
`~/.local/share/diane` on Linux, `~/Library/Application Support/diane` on macOS, `%LOCALAPPDATA%\diane` on Windows);
`diane init` writes the first one, and [examples/diane.example.toml](examples/diane.example.toml) shows every setting:

- `[site]`: what the site is and what you want watched, in your words; the language; quiet hours; your severity
  guide; cameras never to touch
- `[models.observer]`, `[models.operator]`, `[models.chat]`: provider, model, effort, price; `[budget]`: dollars a day
- `[notify]`, `[chat]`: the channels, the first word, who may talk to Diane
- `[watch]`, `[vision]`, `[speech]`, `[site] tools`: which cameras, how soon, with which local models, and what is fitted to
  the place ([docs/SITE.md](docs/SITE.md))
- `[session]`: the operator; `[operator]`: when a second look is asked for; `[media]`: how long pictures and clips stay,
  also by camera; `[sara]`

Facts about one camera go apart, in your words, and every model reads them:

```
diane note backyard "A spider sits on this lens; at night it glows white near the edge."
diane note '*' "The van in the morning is the daily delivery."
diane note lounge "A party tonight, about thirty guests." --until 02:00
```

## Commands

**To look and to ask** (add `--json` to `status`, `last`, `episodes`, `episode`, `policy`, `rules` for a program)

| command | does |
|---|---|
| `status`, `last [N]` | today's figures; the newest looks |
| `now` | what goes on at every camera, what ended lately, what usually begins about now |
| `episodes [--day DAY \| --since T]`, `episode N` | what happened, one episode per happening; one episode with its looks and picture |
| `morning [--since T]` | the night in numbers, episodes, what was false, what changed, what it cost |
| `states`, `gallery [DAY]` | doors and gates, open or shut; the day's page |
| `sent [N]` | what people read from Diane, word for word |
| `ask TEXT` | what Diane would answer in the chat |
| `mcp` | the read-only tools of an MCP server, for your own agent |

**To teach**

| command | does |
|---|---|
| `note CAMERA [TEXT]` | the owner's facts about a camera (`*` for all; `--clear N` takes one away) |
| `label LOOK right\|wrong` | the owner's word on a look |
| `policy [CAMERA]`, `review CAMERA` | what holds at a camera now; the operator's review of it, now |

**The operator's own** ([SKILL.md](skills/diane-operator/SKILL.md) says when)

| command | does |
|---|---|
| `wait`, `pending`, `take`, `close` | listen for the next item; what is open; more time for one; one that needs no answer |
| `rules`, `case LOOK`, `decide LOOK ...` | how a second look is weighed here; a look with its pictures; the decision |
| `say --to WHO TEXT`, `send [--channel NAME] TEXT`, `end EPISODE ...`, `morning --say TEXT` | an answer or a message; whether an episode's end is told; the morning summary in her words |
| `hear`, `quiet`, `expect`, `remind` | what reaches her, from one situation to the next |
| `speak SPEAKER TEXT`, `listen [--try]`, `site [NAME ...]` | a sentence said aloud; who is heard, and what was asked; the site's own tools |
| `dev TEXT` | a word to Diane's developer |

**To set up and run**

| command | does |
|---|---|
| `init`, `run [--dry]` | the first settings file; the standing loop |
| `service install\|restart\|status\|remove` | the loop as a service that starts by itself (systemd, launchd, Task Scheduler) |
| `operator setup\|status`, `session status\|screen\|send TEXT` | the operator, set up in one step and checked; its session and its log |
| `telegram-setup [--group]`, `notify-test` | save a Telegram chat's id without showing it; try the channels |
| `keep EPISODE...`, `prune` | make a keepsake again; delete what is older than `[media]` keeps |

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

## The documents

| for | |
|---|---|
| installing, with your agent | [docs/INSTALL.md](docs/INSTALL.md), the checklist; [docs/OPERATOR.md](docs/OPERATOR.md), who does what and the rules |
| the weeks after | [docs/SITE.md](docs/SITE.md): faster looks, a first word, gates and doors, a voice, the site's own tools; [docs/LANGUAGES.md](docs/LANGUAGES.md) |
| your own agent | [docs/MCP.md](docs/MCP.md), to ask Diane; [docs/WAKE.md](docs/WAKE.md) and [the operator's guide](skills/diane-operator/SKILL.md), to be her operator |
| taking part | [CONTRIBUTING.md](CONTRIBUTING.md) |

Nothing that names your place goes into git: [what stays on your machine](docs/INSTALL.md#what-stays-on-your-machine).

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
