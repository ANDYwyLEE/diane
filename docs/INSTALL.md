# Installing Diane

This checklist is for the AI agent the owner chose to run Diane: you, if you read it at their request. You
install Diane with the owner, set her up from their words, start her lasting session, and hand over to it. From
then on you are Diane, the operator. [OPERATOR.md](OPERATOR.md) says who does what (the owner, the observer, the
operator, the developer) and the rules. The owner never edits a file: the commands below are yours, except the
sign-ins and the bot's token, which are theirs.

The owner starts it by opening the agent on the machine where the cameras run (Claude Code: `claude`, or
`~/.local/bin/claude` when its installer's folder is not on the `PATH`, signed in with their Claude subscription)
and saying, in their own words: "Install Diane: https://github.com/ANDYwyLEE/diane".

Diane runs beside [Sara](https://github.com/ANDYwyLEE/sara) on Linux, macOS or Windows. It needs Python 3.11 or newer, one
vision model for the observer (first look) and one for the operator (the rest), and, for messages and the chat, a
Telegram bot. **Claude and Telegram are the defaults, not requirements**: every model role takes any provider below,
and messages can go to any command.

## 1. Sara

Each camera Diane watches must run in Sara with `--events` (event files) and `--recent` (memory for stills and
clips). For the cameras to keep them across restarts, add them to the camera's `opts` line in Sara's
`cameras.ini` (`sara paths` says where it is; or to `[defaults] opts` for every camera): `opts = --events --recent 30m`. Edit that line alone,
without printing the file: its `url` lines hold the cameras' passwords. Then start the camera by its id, never
all of them and never one the owner names as live or untouchable:

```
~/sara/sara start ID --headless          # Windows: sara\sara.bat start ID --headless
```

`--headless` runs it without a window (leave it out when the owner wants to see the camera on the screen). For
a trial, the options can go on that line instead: `sara start ID --headless --events --recent 30m`. `sara
status` shows each camera with its event count; `sara cameras --json` lists them. Diane finds Sara on the
`PATH` (its `venv/bin/sara`, linked from `~/.local/bin`), else where Sara's install page puts it (`~/sara/sara`, on
Windows `~/sara/sara.bat`); elsewhere: `[sara] command`. It reads the `cameras.ini` that `sara paths` names (with a
Sara before 2026-12-19, the one in Sara's folder); elsewhere: `[sara] ini`. `[sara] recent_minutes` in Diane's settings must not exceed the cameras' `--recent` (in minutes).
A memory much shorter than 30 minutes loses things: a look's pictures and clip are taken from it, so an event
still waiting when its moment has left memory is not looked at (`expired`); an episode's timelapse is made from it
once the episode has been quiet for a while (5 minutes by default; only the last minutes still held, none when
nothing of the episode is left, as with 2 minutes); and the chat's clips reach back `recent_minutes` at most.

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

`pip install -e .` installs Diane in the venv as the command `diane`, with the venv's Python:
`venv/bin/diane` (Windows: `venv\Scripts\diane`, in cmd and PowerShell alike). The code stays in this folder (in `src/diane/`),
so a `git pull` updates it. `diane init` writes the settings file, `diane.toml`, from the example into Diane's data
folder, where everything Diane writes goes: `~/.local/share/diane` on Linux, `~/Library/Application Support/diane` on
macOS, `%LOCALAPPDATA%\diane` on Windows (written `DATA/` below). Every `diane ...` below means that command.
To call it as `diane` from anywhere, put a link in `~/.local/bin`, the folder for one's own commands (Linux puts it on
the `PATH` at login when it exists; macOS needs it added): `ln -s "$PWD/venv/bin/diane" ~/.local/bin/diane`. Or, in place
of the venv lines, `uv tool install -e .` (or `pipx install -e .`): that makes a venv of its own and puts `diane` in
`~/.local/bin` (Windows: `%USERPROFILE%\.local\bin`; `uv tool update-shell` puts it on the `PATH`).

The tests check the install without a camera or a model: `pip install -r requirements-dev.txt` (pytest), then `python -m
pytest -q tests` (both with the venv's `pip` and `python`). The lines above were run as written, with the tests, on
an Intel iMac (macOS 15.8, MacPorts' Python 3.12) and a Windows 11 PC (Python 3.13) beside one camera in Sara
(2026-12-17), and again on 2026-12-19 with nothing of Diane left on the machine, there and on an iMac of 2012 with
macOS 10.15; on Windows the tests whose stand-in `claude` or `sara` is a Unix script are skipped, and those of tmux, systemd and
launchd.

Optional, the free local object models and voice transcription (about 6 GB with torch; a GPU helps; weights
download into `models/` on first use; run on Linux only so far):

```
python3 -m venv venv-detect && venv-detect/bin/pip install -r requirements-detect.txt
```

Without it, set `[vision] enabled = false` in `DATA/diane.toml` when you write the settings in the next step (the
example has it on, and every command then warns that venv-detect's Python is missing); the models judge from the
pictures alone.

The models run in one process beside Diane (about 1.2 GB of GPU memory for the two trackers, more with a model of
your own and with voice; up to a few GB while it looks, given back after 20 s without a request). A second one
starts with the first event of 30 s or more and takes the clips of such events, so that a long clip does not keep
every other camera's look waiting; where the GPU has no memory left for it, the first takes them as before.

The model that sees each event's full still is YOLO26x (COCO's 80 classes) unless you have weights of your own
(any Ultralytics detector): `[vision] site_model` gives one to every camera, `[vision.models.NAME]` gives one to
the cameras it lists and leaves the rest as they were. A model trained for one view is for that view: one
trained on a gate at night called a couch "car" in a lounge, and over every camera of its site it found the animal
on a fifth as many stills as the general model. A model given to cameras by name also follows the clips of their
events, beside the two general trackers (by night that gate's model followed headlights down the drive where the
other two had no track).

```
[vision.models.gate]
path = "~/models/gate.pt"
about = "vehicles, tractors and the wood's animals at a gate, day and night"
cameras = ["gate"]
```

## 3. Describe your site

Ask the owner, and write their answers, in their words, into `DATA/diane.toml`: edit the file with your own file
tools (there is no command for it; it is TOML with a comment at each setting, and `diane status` reads it back or
says what is wrong). `[watch]` says which cameras, `[site]` holds the rest:

- `[watch] cameras`: the cameras to watch (empty: every camera that writes event files); `[watch] skip`: cameras
  never to look at, even when `cameras` names them. To leave one camera out, name it in `skip` and keep `cameras`
  empty: a camera added later is then watched, not forgotten. When the owner names the few cameras to watch, name
  those in `cameras`. A watched camera that Sara runs but that gives no
  picture, or whose process ended after it played, for `[watch] camera_gone_after_s` (300; 0: off) is told to the
  operator in one line (cameras gone together in one), and once more when it gives pictures again; the operator
  decides who else hears it. Diane keeps which cameras played over a restart of its own: when the machine starts
  again and (nearly) none of them runs, the line comes after about a minute. Diane starts no camera; whether Sara's
  cameras start with the machine is set up with Sara.
- `[watch] early_look_seconds` (0: off) and `early_look_cameras` (empty: all): where the owner wants the first word
  fast (a gate, a front door). Diane judges an event by its end record, which Sara writes 5 s after the last motion:
  the verdict on a person who stays a minute comes after that minute. With `early_look_seconds = 3` the event is
  looked at 3 s after it began, as far as it went; one that goes on is looked at again, whole, at its end, and a
  severity that rose goes to the second look. Each event that goes on costs one more first look: name the cameras
  where it matters.
  An event that Sara found by the pictures' sizes has no region when it begins (a car's lights, a door): where the
  camera's rule drops what sizes alone found, its early look waits until Sara's seconds say that a key picture
  showed it (asked 3 s after the begin and then every 2 s for as long as the event goes on; every 5 s once it is
  30 s old, every 15 s after two minutes, ten minutes at most), and when that look finds nothing real while the
  event goes on, the stretch so far is looked at once more (by night a car is a light at first). A camera with
  ignored or watched regions gets no look without a region (it could fall on what was left out there): its early
  look waits until Sara says where the event is so far (`so_far` in the answer of `sara events`, asked at the same
  moments) and is then judged by that region like any other. That needs a Sara of 2026-12-20 or later, and cameras
  started with it; with an older one such an event is judged at its end, as before.
  An event that goes on after an early look that found nothing real is looked at again while it goes on: 5 s after
  the early look, then each time it is twice as old (8, 16, 32 s ... after its begin), until a look finds the thing
  or the event ends. A person who switches the light on and walks in a few seconds later is a light change at 3 s
  and a person at 8 s. These looks are the local models' alone and cost nothing: the observer is asked only when
  they have something that the event's looks before had not (a thing that moved, a person or a vehicle followed
  surely). While a look of the event is under way, another goes beside it only when the local models had nothing in
  that one, and none goes while cameras wait for their look (a busy computer), except at a camera whose looks go
  before the others' (one with a `[watch.ground]`, or one the operator asked to hear of: `diane hear`). The ledger
  keeps each as an event row with `"look_again": N` in its record; one with nothing new has the status `same` and is
  not counted among a camera's events. It needs the local models, and for the event's place by now the same Sara as
  above.
- **Faster looks** (all off by default; they need the local models on a GPU, and an early look): four settings that
  shorten the time from the first movement to the judgement. At the first site (an RTX 4090, the observer through a
  Claude subscription) an afternoon's 28 real events had their first verdict after 5.7 s instead of 11.4 in the
  middle, nine of ten within 11.9 s instead of 27.9, with the same verdicts but for one unsure look; measured by day only.
  - `[watch] glance_seconds = 0.5`: the local models alone look half a second after the begin, and again as soon as
    they are done, until the early look's time. When they have something the observer is asked at once, and that is the
    event's early look; a glance that had nothing costs nothing and leaves only its event row (status `same`). An
    event that began by the pictures' sizes, whose place Sara cannot tell yet, is asked about at once only when a person
    or a vehicle is followed surely outside the ignored regions. The observer is asked a little more often (60 times
    instead of 53 in that comparison).
  - `[watch] verdict_at_once = true`: Diane acts on the judgement while its reason is still being written, and asks the
    observer to think briefly. The reason follows into the ledger half a second later. What is urgent (severity 3) goes to
    the second look with its reason, as before. Only the `claude-code` provider hands its answer on in parts; with
    another one the whole answer is waited for, and the brief thinking alone remains.
  - `[vision] side_by_side = true`: a look's still, sheet, clip and two trackers are made at the same time, on two vision
    servers that load every camera's words when Diane starts: about 14.5 GB of the GPU's memory at the first site, where
    it was 10. Where the second server finds no memory the first does the work alone.
  - `[vision] at_a_time = 8`: that many pictures of a clip go to the GPU together. The tracks are the same and take about
    half the time; with too little memory choose fewer.
- `[watch] night_lamps = ["gate"]` (off by default; with an early look): for a camera that sees next to nothing by
  night but the lamps of what comes. A car begins there as a far glow, and its lamps show 6 to 10 s later: while a
  motion event of these cameras goes on in the dark, Diane takes a small still every half second, and the moment a
  strong light shines in two of them the observer is asked, beside any question that still runs. Off by day by itself.
  What was measured of the light goes with the question (two lamps side by side, how much of the picture they light,
  how the glow grew), and a "vehicle" whose light shows nothing of a vehicle's lamps is entered as a light that
  somebody carries: a person on foot with a torch is no car. Measured at one gate only (18 cars that came or left;
  torches only painted into its pictures): look at the first nights of yours.
- `[watch.ground]`: for a camera that looks out through an entrance onto a road. Where Sara's motion is left out for
  the road's sake (`--motion-ignore`), a car that has come in and waits just inside is left out as well: the two lie
  in the same part of the picture. Name the ground inside by its corners (`gate = "0.66,0.30 0.98,0.30 0.98,0.40
  0.66,0.40"`, parts of the picture's width and height from its top left): every 3 s the general model looks at that
  part of the picture, and a person or a vehicle that stands on it in two pictures running (feet or wheels: the
  middle of its box's lower edge) is an event, looked at at once and once more as a whole when it is gone. A cyclist
  or a car on the road outside is none, and is taken out of what the local models tell of the camera's other events.
  A vehicle that a look of 3 s or less had on the road alone is entered as one that passed by, not real, whatever the
  observer made of it.
  Find the border from pictures: a still of someone passing outside (`sara look gate --at ...`) shows how low their
  wheels come; set the upper edge a little below that (0.006 of the height at the first site, whose camera moved by
  0.001 in two months), and the lower edge where Sara's motion begins, or a little under it. It needs the local
  models, costs about 0.2 s of a processor core for each look, and sees what the camera sees: a black night picture
  shows nobody. People and vehicles can have a border each: `gate = { person = "...", vehicle = "..." }`. Beside a
  gate post a wall or a hedge hides the feet of whoever is outside, so a person seen down to the feet there is inside,
  also where the wheels of the road's cars show at the same height.
- `[sara] recent_minutes`: the cameras' `--recent` in minutes (30 with step 1's line; the example has 10).
- `[site] vocab`: words of the site the open object model should look for (`["heron", "tractor"]`).
- `about`: what the place is and what they want watched; every model reads it.
- `language`: the language the owner reads (`en` by default; [LANGUAGES.md](LANGUAGES.md)).
- `quiet_hours`, `never_touch` (cameras Diane must never change or restart, e.g. one that streams live: ask the
  owner whether there is one, and name its id; she still watches them: `[watch] cameras` and `skip` decide that), `severity` (the owner's own guide; the generic one: 0 nothing
  real, 1 routine, 2 for the report, 3 urgent).
- `persona`: how Diane speaks to people (messages, the morning message, answers in the chat), a character in the
  owner's words; empty, she is a calm, attentive colleague of the team who writes whole natural sentences, never like a
  machine.

## 4. Choose the models

Two roles. The **observer** gives the first look at every event that passes the free filters: many calls, it must
be fast and see pictures. The **operator** (Diane) checks what matters, tells each episode in one line, reviews
each camera every few hours and answers the chat. `[models.observer]` and `[models.operator]` (and
`[models.chat]`, the operator's by default) each name a provider; the operator's lasting session takes its own
model at step 7:

| provider | observer | operator | how it is paid | set up |
|---|---|---|---|---|
| `anthropic` (default) | Claude Haiku 5.5 | Claude Opus 5.5 | per token, from API credits | `ant auth login` (Anthropic's CLI), or `ANTHROPIC_API_KEY` |
| `claude-code` | Claude Haiku 5.5 | Claude Opus 5.5 | a Claude subscription: its limits, shared with your other Claude use | Claude Code installed (`curl -fsSL https://claude.ai/install.sh \| bash`; on Windows `powershell -NoProfile -Command "irm https://claude.ai/install.ps1 \| iex"`, from cmd or PowerShell alike) and signed in by the owner on that machine; optional: an API `fallback` for when the subscription is near its limits |
| `openai` with OpenAI | a vision model | a vision model | per token | `OPENAI_API_KEY`; newer models: `max_tokens_field = "max_completion_tokens"` |
| `openai` with Gemini | a vision model | a vision model | per token | `base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"`, `api_key_env = "GEMINI_API_KEY"` |
| `openai` with a local server | e.g. `qwen2.5vl:7b` on Ollama | possible, slow for reviews | free, your GPU | `base_url = "http://localhost:11434/v1"` |

The owner signs in to Claude Code on the machine itself: `claude auth login`. The installer puts `claude` in
`~/.local/bin`, which may not be on the `PATH` (Diane looks there): then `~/.local/bin/claude auth login`, and on
Windows, from the home folder where a terminal or ssh starts, `cd .local\bin` and `.\claude auth login` (these two
lines work in cmd and PowerShell alike; `$HOME` and `&` are PowerShell's, `%USERPROFILE%` is cmd's). Over ssh it prints a link to open in any browser
and asks for the code that page shows: the owner types it there, never into a chat with an agent (whoever holds the
code holds the subscription). The example settings show each provider. Claude is what Diane is tuned and used with; the `openai` provider is tested
against a stand-in server, not against each service: before you switch a role, try the model on your own past
events (`venv/bin/python tools/try_observer.py --provider openai --base-url URL --model ID EVENT_ID ...`). For a
service with a price, give `price = [input, output]` (USD per million tokens) so the daily budget counts it.

`[budget] usd_per_day` caps both models together; over it Diane only counts events. The chat has its own budget.
Through a subscription the models cost nothing per call, so the budget caps only a fallback's spend: what limits
a `claude-code` role is the subscription itself. `diane status` shows how full it is. Past `quota_stop` of its
fullest window (or when it refuses), a role with a `fallback` asks that model; a role without one keeps asking the
subscription, and a refused question leaves that event unlooked (`failed` in `diane status`). `fallbacks =
true` is another thing, for the `anthropic` provider only: Anthropic's server answers a refusal with another
Claude model.

To check that the subscription answers: `venv/bin/diane ask "What does camera ID show now?"` (it needs a chat
model: `[models.chat]`, else the operator's). With an agent you already have as the operator and `provider =
"none"` ([below](#with-the-agent-you-already-have)), check the observer's sign-in on an event of a dry run instead:
`venv/bin/python tools/try_observer.py EVENT_ID`, with the id of the newest event the dry run kept:
`venv/bin/python -c "from diane.ledger import Ledger; print(Ledger().q(\"SELECT MAX(id) FROM events WHERE status='dry'\")[0][0])"`. Not
`claude auth status`: it prints account ids, which go nowhere.

## 5. Messages and the chat (Telegram by default)

1. Make a bot with @BotFather; put its token in a file only you can read. Linux and macOS:
   `mkdir -p ~/.config/diane && install -m 600 /dev/null ~/.config/diane/telegram.token`, then paste the token
   into it with an editor. Windows, from the home folder where a terminal or ssh starts: `mkdir .config\diane`,
   then, at the PC itself (over ssh Notepad opens no window), `notepad .config\diane\telegram.token` and paste the
   token there. Both lines work in cmd and PowerShell alike; a Windows home folder is open only to its user and the
   administrators, so the files in it need no chmod.
2. Write to the bot once, then `venv/bin/diane telegram-setup` (on Windows `venv\Scripts\diane telegram-setup`; so for
   every `diane` line): it saves your private chat's id without showing it. For a group:
   add the bot, `diane telegram-setup --group --wait 600`, write in the group. If people should call the bot by
   name without @, turn its privacy mode off in @BotFather (`/setprivacy`). A Diane already running on the same bot
   takes its messages first: telegram-setup then reads the chats it met.
3. Uncomment a `[[notify.channels]]` block (`type = "telegram"`, with its `language` and `skip` rules) and
   `[chat]`; `diane notify-test` tries every channel. What goes at once is `min_severity` and up (and what is
   `urgent`); with `digest_min_severity` below it, the band between waits for the next digest (`digest_at`, the
   morning message) instead. `through_operator = true` in `[notify]` gives the operator's agent the first word on what
   people hear without having asked: some minutes before `digest_at` it gets the night's material and writes the summary
   itself, and an episode's end that would go at once is asked of it first ([WAKE.md](WAKE.md), `morning` and
   `episode_end`); what it leaves goes as it would without the setting. There is then a summary every morning, also
   after a night with nothing to tell. `video` sends the clip with the picture as one album. What follows an earlier message
   (an episode's end, an answer in a group) comes as a new message, not as a reply quoting it: `replies = true` on a
   channel and `group_replies = true` in `[chat]` quote, which helps only a busy group.
   **A first word** (`[[notify.first_word]]`, off until a rule names a camera): where the owner wants to hear at
   once that someone is there, a short line with the picture goes out as soon as the local object models followed a
   living person or vehicle in the event's clip, before the observer has looked; the observer's line follows some
   seconds later, or says that it was not so (then that camera gets no first word for ten minutes). Where the local
   models were not sure, the observer's first real verdict of that kind is the first word; a person of whom they saw
   nothing at all goes to the operator's agent alone until they see one too. When the look at the whole
   event does not bear out what the early look said, that follows too. A rule names `cameras`,
   and may name `what` (`person`, `vehicle`), `hours` and `channels`; a channel's `min_severity`, the quiet hours
   and `skip` do not apply to a first word, so ask the owner for which cameras and hours they want it. `operator`
   among the `channels` is the operator's agent itself: it gets the first word as an item that asks nothing
   ([WAKE.md](WAKE.md), `first_word`) and the observer's verdict after it, so that it knows at once and can act on
   the owner's standing orders; a rule for the agent at every hour beside one for people with `hours` keeps the
   phones quiet at night. What reaches the agent beyond that, and how often, the agent sets itself by the situation
   (`diane hear`, `diane quiet`, `diane expect`, `diane remind`, `diane now`: [WAKE.md](WAKE.md)). One first word per kind in a real episode. Set `[watch] early_look_seconds` for those
   cameras too, or the first word waits for the event's end.
4. The people Diane may meet go in a private file (`[chat] people_file`, chmod 600 on Linux and macOS): name, role,
   language, Telegram id. Only the owners (`[chat] owners_file`) may correct Diane from a chat.

Steps 1 to 3 were run on the Windows PC above (2026-12-18): the lines in cmd and in PowerShell, then the test
message and a picture with its clip as one album to the owner's private chat; step 1's macOS line on the iMac.

Telegram can wait: without a channel, what would be sent goes to `DATA/alerts.jsonl` only (the run's first line
says "channels none"), and there is no chat.

Another app: a `type = "command"` channel runs any program with the message (ntfy, Slack's webhook, e-mail). The
chat itself is Telegram's; another chat app is a new listener beside `src/diane/chat.py`.

## 6. Run

```
venv/bin/diane run --dry     # pictures, local models and the ledger, no model calls
venv/bin/diane run
```

On Windows: `venv\Scripts\diane run --dry`. In the background, for an agent:
`nohup venv/bin/diane run --dry > DATA/run.log 2>&1 &` (stop it by its pid; in Git Bash, which is Claude Code's
shell on Windows, the same line with `venv/Scripts/diane`). A dry run shows the install whole without a model: Diane
follows Sara's events, takes their pictures and fills the ledger (`diane status`), and calls no model; it ran so,
with the example settings as they are, on the iMac and the Windows PC above. With both roles on `claude-code` (signed in there by the owner) the same machines answered `diane ask` on a camera's still through Opus in 4 to 5 seconds and gave Haiku's first look to live events.

A good dry run: events arrive as something moves (`diane status`: "dry run" counts above zero after a few
minutes of motion), pictures appear under `DATA/pictures/DAY/CAMERA/`, and nothing is looked at (`diane last` is
empty: no model was asked). Without venv-detect every command warns that its Python is missing: set `[vision]
enabled = false`, or install it.

As a service that starts by itself: `venv/bin/diane service install` (Linux: a systemd user unit; macOS: a
launchd agent, its output in `~/Library/Logs/diane/diane.log`; Windows: a task of Task Scheduler, without a
window, its output in `DATA\logs\diane.log`). `diane service status` shows it, `diane service remove` takes it
away. End a `diane run` started by hand first: only one watcher runs at a time. On Linux the units are the
owner's: they start at the owner's login, and at boot without a login only after `loginctl enable-linger` (the
install says when that is not set; ask the owner whether the machine should run Diane with nobody logged in). On macOS and Windows Diane's
services belong to the owner's login session: they start when the owner logs in, not at boot (on a Mac Claude
Code's sign-in is in the login keychain, which only that session opens; on Windows the task runs in the owner's
session with their own rights), so a machine that should run Diane without a person logs in by itself (the
owner's setting).

### When Diane herself stood still

Nothing has to be set. When the machine froze or lost its power, or the watcher was stopped or hung for two minutes
and more, the next start makes good what it can: what Sara wrote meanwhile and Diane never took is looked at now as
long as a camera still holds its pictures (they are in the memory of the camera's own process, so a reboot ends them),
the happenings that are over are closed into the report under their own time, and one message tells the whole: to the
operator's agent as a note ([WAKE.md](WAKE.md#what-a-wake-holds), `standstill`), without one to the channels, by their
own rules. It names the site's own events that nobody was given, and says how many events could not be looked at any
more. No first word goes out for a moment that is over. The minutes in which no camera ran are lost.

### When the internet is away

Nothing has to be set. Diane notices it by a question that gets no answer: within about 5 seconds when connections
fail, after 45 seconds when they open and nothing comes back (`timeout` of `[models.observer]` changes that).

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
  that looks wait.) A console session whose turn failed all the same, so that nobody listens any more, is told so in one line by
  its launcher after ten minutes.

To see it work without pulling a cable, start a test Diane (its own `DIANE_DATA`) with
`HTTPS_PROXY=http://127.0.0.1:9`: every call to the models is refused.

## 7. The operator

The operator as one lasting Claude Code session ([why](OPERATOR.md#why-one-lasting-session)), with
`--permission-mode auto` (Claude Code's own judgement allows or refuses each action; deny rules keep it out of the
secrets, Sara's `cameras.ini` and Diane's code). Tell the owner before they say yes. It needs Claude Code installed
and signed in by the owner (if you are Claude Code, the sign-in you run on is that one). One command sets it up and
checks it:

```
venv/bin/diane operator setup --dry-run      # what it would do
venv/bin/diane operator setup                # Windows: venv\Scripts\diane operator setup
```

The lasting session has a model of its own, apart from `[models.operator]` (the one-shot model that answers when
the session does not): Claude Opus 5.5 at high effort unless you say otherwise, `venv/bin/diane operator setup
--model ID --effort LEVEL` (kept in `[session]`).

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
  that starts at the owner's login).
  On Windows this is the form: Diane and Claude Code run natively beside Sara, not inside WSL (Sara's paths, its
  files and its command would all have to cross that boundary), so there is no tmux to hold a console.

It writes `[session]` in `DATA/diane.toml` (a copy of the file first), Claude Code's deny rules in the session's
folder (added, never taken away), a short `CLAUDE.md` there when there is none, the service, restarts the watcher
and waits until the operator listens (the console) or its host runs (the hosted session). What it cannot do it says, with whose it is: the folder's trust question
is answered once by the owner (`tmux -L diane-operator attach`; the question's first line is "No, exit", so the
arrow down and then Enter for "Yes, I trust this folder"; Enter alone ends Claude Code and the service starts it
again at the same question half a minute later; setup answers no dialog), a missing sign-in is
theirs too, and so are Claude Code's first-start questions (the look of the text) on a machine where it was never
opened in a terminal; `diane session screen` shows what the console asks. Run it again after that: it changes only what is not yet so. `diane operator status` shows the form
and what runs; the way back is the same command with the other `--form` (the two never run together: setting one
up ends the other).

## With the agent you already have

Instead of the console or the hosted session, the operator can be an agent the owner already runs: you, if you stay on this machine,
or a desk bot, or another agent's one-shot command. Diane then wakes it when something needs it, and it answers
with Diane's commands. Nothing of the hosted session is needed ([WAKE.md](WAKE.md) has every detail).

1. **The wake command.** Something that takes one JSON object on its standard input and hands it to the agent:
   [examples/wake.py](../examples/wake.py) appends it to a file the agent reads (`--append FILE`), or runs a
   command line with the wake's fields in its arguments (`--run ...`: a message bus, an agent's one-shot
   command). Try it by hand first: `echo '{"kind":"note","text":"test"}' | python3 examples/wake.py --append /tmp/t.jsonl`.
2. **The setting**: `venv/bin/diane operator setup --form wake --wake python3 /path/to/diane/examples/wake.py
   --append /path/to/inbox.jsonl` writes it in `[session]` and restarts the watcher.

   With the owner's word, `provider = "none"` in `[models.operator]`: then no operator model is asked in the
   agent's place, and a second look nobody decides leaves the first look standing ([WAKE.md](WAKE.md#without-an-answer)).
3. **The skill file**: give the agent [skills/diane-operator/SKILL.md](../skills/diane-operator/SKILL.md) the way it
   takes skills or standing instructions (each wake names its path in `skill`). It says what a wake holds, how to
   look further, how to answer and teach, and the rules that hold.
4. **The JSON commands**, for the agent to look on its own: `diane status --json`, `diane episodes --json`,
   `diane episode N --json`, `diane last --json`, `diane policy --json`, `diane rules --json`, or the same as the
   tools of `diane mcp` ([MCP.md](MCP.md)).
5. Restart Diane. `DATA/wakes.jsonl` shows each wake that went, whether it worked and how long it took; Diane's log
   says when one failed or hung.

An agent that runs background commands needs no wake command: `diane operator setup --form listen`, and the agent
runs `diane wait` in the background ([WAKE.md](WAKE.md#listening-instead-of-a-wake-diane-wait)); after a
compaction or a restart the skill has it run `diane pending` and start `diane wait` again. Give it Claude Code's
deny rules or the like of them (`diane session deny` prints them: secrets, Sara's `cameras.ini` and the copies
beside it, Diane's code, `git push`, `sudo`).

If the agent tells people itself, leave `[notify]` without automatic channels (or give each different people), so
that nobody hears the same thing twice.

## 8. Handing over

The session that installed Diane is the operator's first shift. Diane's session is the next one, and it remembers
nothing of yours. Write what you learned into its folder, in `handover.md`:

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

## 9. Teaching it the site

The owner says it in the chat; a model writes it down:

- **Facts** in the owner's words, read by every model and never changed by the per-camera reviews: Diane records
  what the owner tells her (`diane note CAMERA "..."`, `diane note '*' "..."` for the whole site).
- **Right or wrong**: the owner replies to a message in the chat, or tells Diane
  (`diane label VERDICT right|wrong`).
- **Each camera's policy** is the operator's: ignore and watch regions, the observer's instructions and severity
  guide, the trackers' words. It rewrites them every `review_every_hours` from what it saw; every change is in the
  ledger (`diane policy CAMERA`, `diane review CAMERA`). Sara's own motion regions change only with
  `sara_changes = "direct"`.
- **What another system already tells**: a channel's `skip` rules, set by Diane on the owner's word.
- **What this place can do beyond watching** (switch a light through the house's own controller, ring a bell): the
  site's own tools, a folder on this machine that is never in Diane's repository (`[site] tools`, default
  `DATA/site`) with a `site.toml`:

  ```
  [tools.switch]
  run = ["python3", "switch.py"]        # a program and its first arguments; a relative path is inside the folder
  about = "a light or plug of the house: switch DEVICE on|off [--for 10m] --why TEXT"
  timeout = 20                          # seconds (default 30)
  ```

  `diane site` lists them, `diane site switch hall on --why "a guest came down"` runs one with its arguments, and
  every run is a line in `DATA/site-tools.jsonl`. Diane knows nothing of what a tool does: whoever installs the
  site writes it, and the operator uses it by the owner's standing orders. `diane now` names the tools.
- **Other eyes than the cameras** (a detector of the site's own at the gate, a door bell, an alarm panel): a feed
  in the same folder brings what they see to the operator as it happens:

  ```
  [feeds.gate]
  run = ["python3", "gate_feed.py"]     # runs for as long as Diane runs; started again when it ends
  about = "the gate's own detector: vehicles and people with their direction"
  camera = "gate"                       # the camera its events belong to (default: the feed's name)
  keep_days = 7                         # what its events say is forgotten after so many days (default: kept)
  ```

  The program prints one JSON object per line: `{"text": "a car came in", "what": "vehicle", "t": 1766275200.5,
  "id": "a17", "data": {...}}` (`text` is needed; an object without it is a heartbeat; an `id` the ledger already
  holds from this feed is dropped; `DIANE_FEED_SINCE` and `DIANE_FEED_LAST_ID` in its environment are the moment
  and the id of the newest event Diane holds from it). Each event is kept in the ledger and reaches the operator's agent at once as an item of kind
  `site_event` ([WAKE.md](WAKE.md)), under the agent's own rules of that camera (`diane quiet`, a pace,
  `diane expect`). `diane site` lists the feeds; `diane now` shows what they told lately. Give a feed that brings
  people's words or names a `keep_days`: after it Diane empties the event's text and data in the ledger and deletes
  its item's file. Two places are not Diane's and keep what was told longer: the agent's own conversation record
  (Claude Code's, in `~/.claude/projects`) and the backups of the machine.
- **A door, a gate, a shutter that one of the cameras sees** needs no program of the site's: the operator sets it with
  `diane states add NAME CAMERA X,Y,W,H --are shut,open --tell open=10m` and one reference picture of each state
  (`diane states is NAME shut`). Diane compares the edges there once a minute, without a model, finds the thing again
  when the camera was turned a little, and tells the operator when it has stood open for so long. How:
  [the operator's guide](../skills/diane-operator/SKILL.md). The references are pictures of your place and lie in
  `DATA/states`.
- **A voice** (`diane speak hall "Could you please close the door?"`): words said aloud, on the owner's orders alone.
  The speech program is [Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0, a program of its own beside Diane), in a
  venv beside Diane's; it runs on the processor, a sentence takes it under a second:

  ```bash
  python3 -m venv venv-speech && venv-speech/bin/pip install piper-tts        # Windows: venv-speech\Scripts\pip
  venv-speech/bin/python -m piper.download_voices --download-dir DATA/voices en_GB-cori-high fr_FR-siwis-medium
  ```

  (`DATA` is Diane's data folder; `python -m piper.download_voices` alone lists the voices. Each has a licence of
  its own, in its `MODEL_CARD`: some are not for a business.) Then the settings:

  ```toml
  [speech]
  voices = {en = "en_GB-cori-high", fr = "fr_FR-siwis-medium"}
  per_hour = 20                         # sentences through one loudspeaker within an hour, at most (the default)
  # command = ["say", "-o", "{file}", "--data-format=LEI16@22050"]    # another speech program: words on its standard input

  [speech.speakers.hall]
  about = "the entrance hall, by the door"
  camera = "hall"                       # a camera of Sara's that has ONVIF's way to its loudspeaker: `sara speak hall` says so

  [speech.speakers.desk]
  about = "the reception desk"
  language = "fr"                       # its language when none is named (default: the site's)
  command = ["pw-play", "{file}"]       # any program that plays a sound file: aplay, afplay (macOS), ...
  ```

  `diane speak` alone lists them; `diane speak --file x.wav "..."` writes the sound and says nothing, to hear the voice first.
  Few cameras have ONVIF's way, also among those with a loudspeaker; a small loudspeaker at the machine, or one on the
  network that a program can play to, does as well. What was said is kept in `DATA/spoken.jsonl`.
- **What the site knows at the moment of an item** (is it dark, is the room's lamp on): where the operator's next
  step depends on it, a context puts it into the item, and the operator does not have to ask first:

  ```
  [context.room]
  run = ["python3", "room.py"]          # run with the camera as its last argument; prints one JSON object
  about = "whether it is dark outside, and the room's lamps"
  cameras = ["door", "hall"]            # the cameras whose items get it
  items = ["first_word"]                # of these kinds (default: first_word and site_event)
  timeout = 5                           # seconds (default 5): the item waits no longer for it
  ```

  Diane runs the program when a first word or a site event of one of these cameras is made for the operator's
  agent, never on a timer, and puts its object into the item (`site`: `{"room": {...}}`) and into the item's line.
  A program that fails, takes too long or prints something else is said in its place (`{"error": "..."}`); the item
  goes all the same. Each run is a line in `DATA/site-tools.jsonl` (`context.room`); `diane site` lists the contexts.

## What stays on your machine

Nothing that names your place, its people, an address, an id or a token goes into git. The repository holds the
program and its generic defaults; your site lives in Diane's data folder (`DATA/`) and `~/.config/diane/`, both outside it.

| where | what | in git |
|---|---|---|
| this repository | the code, the generic defaults (`src/diane/config.py`), the prompts, Diane's words in English, Korean and French, the example settings, the docs, tests with made-up cameras | yes |
| `DATA/diane.toml` (or `DIANE_CONFIG`) | your settings: the site's description and language, severity guide, cameras never to touch, models, budget, channels, chat | no |
| `DATA/policy.json` | each camera's policy (regions, instructions, severity guide, trackers' words), written by the operator (Diane) | no |
| `DATA/owner.json` | your notes | no |
| `DATA/ledger.sqlite3` | events, verdicts, episodes, reviews, changes, labels, spend | no |
| `DATA/pictures/`, `DATA/media/`, `DATA/reports/` | every look's pictures (30 days), each real episode's keepsake (a year; `[media] keep_media_days_by_camera` gives a camera its own time, a month where people are seen, say), the daily pages | no |
| `DATA/words/` | Diane's words in your other languages (yours to correct) | no |
| `DATA/chat*`, `DATA/notify-sent.jsonl`, `DATA/alerts.jsonl`, `DATA/quota.json`, `DATA/cameras-played.json` | the chat's state, sent messages' references, alerts, the subscription's state, the cameras that played at the watcher's last look | no |
| `~/.config/diane/` (chmod 600) | the bot's token, chat ids, owners, the people list; `backups/`: the copy of Sara's `cameras.ini` Diane keeps before each change it makes (camera passwords: 0600 in a 0700 folder) | no |
| Sara's `cameras.ini` | the cameras and their addresses: Sara's file; Diane edits only motion regions, with your leave | no |
| `DATA/items/` | each item handed to an outside operator agent, kept whole for a week (0600 in a 0700 folder) | no |
| `models/`, `venv/`, `venv-detect/` | downloaded weights, environments | no |

Diane before 2026-12-19 kept its copies of `cameras.ini` in `DATA/backups/`, where an operator agent can read them;
the hosted session's deny rules now name that folder and Sara's own `cameras.ini` (passwords; the watcher and
`sara` read it, the session never needs to), but its `.claude/settings.json` is written only once: add
`Read(//path/to/DATA/backups/cameras.ini*)`, `Read(//path/to/sara/cameras.ini*)` and
`Read(//path/to/sara/backups/**)` there by hand, and move the old copies into `~/.config/diane/backups/` (or delete
them) yourself.

`DIANE_DATA` names another data folder. The secrets stay apart from it on purpose: Diane's session writes in its
data folder (the settings, the policy) and never reads `~/.config/diane/`. Diane before 2026-12-19 kept the site in
the checkout's `data/` and its session in `~/.local/share/diane/session`; Diane reads neither now: with Diane and its
session stopped, move what `data/` holds into `DATA/` (`diane status --json` names it) and, on macOS and Windows, that
session folder to `DATA/session`. A fork of Diane for another site needs no change in the code:
only its own `DATA/diane.toml` and files.
