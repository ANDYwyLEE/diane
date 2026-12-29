# The operator's interface: items in, commands out

How an AI agent you already run becomes Diane's operator, and every field of what it is handed. (For the steps:
[INSTALL.md, 7b](INSTALL.md#7b-the-agent-you-already-have). The commands it answers with, in words for the agent:
[SKILL.md](../skills/diane-operator/SKILL.md).)

- [The setting](#the-setting) · [Listening instead of a wake](#listening-instead-of-a-wake-diane-wait) ·
  [How it runs](#how-it-runs)
- [The kinds](#the-kinds) of item, and [what each holds](#what-a-wake-holds)

Diane's operator takes the second looks and decides what people are told. It can be Diane's own hosted session
([OPERATOR.md](OPERATOR.md)), or an agent you already run: one in a terminal, a desk bot on a message bus, an
agent's one-shot command. With `[session] wake` set, Diane wakes that agent with a command of yours whenever
something needs it. The small model's first look stays inside Diane. **The
observer raises it; the operator decides whether it is real, how serious it is, and in what words; Diane's commands
keep who hears it, and when.**

The agent needs no plugin and no connection to Diane: it reads one JSON object, looks with Diane's and Sara's
commands, and answers with Diane's commands. [skills/diane-operator/SKILL.md](../skills/diane-operator/SKILL.md)
tells any agent how; give it that file.

## The setting

In `DATA/diane.toml`:

```
[session]
wake = ["python3", "/path/to/diane/examples/wake.py", "--append", "/path/to/inbox.jsonl"]
wake_timeout = 30           # seconds; a wake still running then is ended, with what it started
wake_min_severity = 2       # an episode is told to the agent from this severity, or when it is urgent
answer_seconds = 240        # how long a second look waits for the agent's decision
urgent_answer_seconds = 90  # the same for a first look of severity 3 (never longer than answer_seconds); an agent
                            # woken over a message bus may need 30 s to 2 minutes: give it room
```

`wake` is a list (the program and its arguments, run as they are) or one string (split as a POSIX shell splits it; on
Windows handed to Windows whole, which splits it by its own rules: a path with spaces goes in double quotes). No shell
runs it, so nothing in a wake becomes a command. The program is found on the `PATH` or in the folders installers use
(`~/.local/bin`, `/opt/local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`). [examples/wake.py](../examples/wake.py)
appends each wake to a file for an agent that polls it, or runs a command line with the wake's fields put into its
arguments (your message bus, an agent's one-shot command); write your own in any language.

With `wake` set, the wake command takes the place of the hosted session for the watcher (`enabled` is then not
needed; `diane session ...` still drives the hosted session by hand). Without it, nothing changes.

`routes` says what goes to the agent: `second_looks`, `chat` (the messages of Diane's own Telegram chat, when
`[chat]` is on), and `episodes`. Unset, a wake gets all three; the hosted session gets the first two.

## Listening instead of a wake: `diane wait`

An agent that can run a command in the background (Claude Code can) needs no wake command at all:

```
[session]
listen = true
```

The agent runs `diane wait` as a background command. It blocks until an item for the operator is there, prints one
line, `[Diane] <kind> <file>`, and ends; the end of a background command wakes the agent, which reads the file (the
item, the same JSON as a wake), answers, and runs `diane wait` again. Nothing is typed into a screen a person uses.
`diane wait --json` prints the item itself; `--timeout S` (default 6600) ends it with "nothing in S s", and the
agent simply starts it again. Only one runs at a time. While the models cannot be
reached it hands on nothing and does not end either: an agent woken then would lose its turn, and listen no more.
`diane wait --check` only says, by its exit code, whether somebody listens or need not now (0), or nobody does (1).

While `diane wait` runs, or ended in the last five minutes (its agent is at an item), Diane knows somebody listens.
When nobody listens and no wake command is set, the fallback answers at once instead of waiting the whole time. A
wake command, if one is set too, runs only while nobody listens: it is the second way.

Each item handed to an outside agent is kept whole in `DATA/items/` (files 0600 in a 0700 folder, a week) before
anybody is woken; a wake's JSON names its file in `file`. A `diane wait` whose agent crashed ends by itself.

An operator with no model of its own, the agent alone:

```
[models.operator]
provider = "none"
```

Diane then calls no model for second looks, episodes, reviews or the morning message (the observer's first looks
and translations go on; the chat needs `[models.chat]`, or route `chat` to the agent); see
[without an answer](#without-an-answer).

## How it runs

One run per item: the JSON object on the command's standard input (UTF-8, one line), then end of input. Runs go
one at a time, in order, apart from the watcher. The command should hand the wake on and end: its output is not
read, and something it starts and leaves running is left alone when it exits. A run still going after
`wake_timeout` seconds is ended with its process group and logged; a run that fails (an exit code other than 0) is
logged with the last line of its error output. Neither stops Diane, and a wake is not tried again: a second look
that got no answer goes [its usual way](#without-an-answer). What each run did (kind, ids, whether it worked, how
long it took; never its content) is one line in `DATA/wakes.jsonl`.

A command that is not there is no agent: Diane does then what it does without one. A run that fails, or says by
its exit code (anything but 0) that nobody is there, leaves its second look or message to the fallback at once.

[examples/wake-tmux.py](../examples/wake-tmux.py) types `[Diane] <kind> <file>` and Enter into an agent's tmux
pane. It guarantees nothing about the line being read, and it types nothing (exit 3, 4 or 5) when the pane is
missing, in copy mode, or its input box holds text: a line typed onto a person's half-typed words is sent with them.

## The kinds

- **`second_look`**: a first look Diane wants checked (`[operator]` in the settings: severity 3,
  severity 2 with a confidence of `verify_min_confidence` (0.6) or with local evidence; at most
  `verify_per_camera_per_hour` (4) and `verify_per_hour` (8)).
  Answer with `diane decide`. Another look of the same episode comes only when its severity rose; it names the
  earlier wake in `update_of`. Where you decided that a cat or dog matters little (severity 1 or 0), that holds for
  `decision_stands_min` (30 minutes): as many of them, or fewer, at the same place are not asked about again, and
  weigh what you said. A person, another animal, one more, or another place always comes.
- **`decided_without_you`**: no `diane decide` came in time; `outcome` says what stands. Nothing is asked.
- **`episode`**: an episode is over and weighs `wake_min_severity` or more, or is urgent, and the agent has not
  heard of it yet. Nothing is asked: tell it, or not.
- **`episode_update`**: an episode the agent heard of (a second look, an earlier episode wake) ended differently:
  another severity than the one that stood, other kinds of thing seen, or now urgent (`why.text` says what). Sent
  only when something changed, never one per event.
- **`episode_end`** (only with `[notify] through_operator = true`): an episode is over and its end would go to people
  now; `message` is what they would read. `diane end EPISODE --send`, with `--say "..."` for other words, or `--drop
  --why "..."`. Without a word in `answer_within_s` it goes as written. It stands in for the `episode` item.
- **`morning`** (the same setting): `morning_minutes` (15) before the morning summary goes, its material. `diane
  morning --say "..." [--picture P]` keeps the agent's text; it goes at `goes_at` in the automatic one's place.
  Written again before then, the newer text goes. Without one the automatic summary goes.
- **`message`**: a message in Diane's own Telegram chat (route `chat`): answer with `diane say`.
- **`first_word`**: a person or a vehicle at a camera, now, where a `[[notify.first_word]]` rule of the site names
  `operator` among its channels ([SITE.md](SITE.md#a-first-word)). `by: "local models"`: the object models followed it
  in the event's clip and the observer has not looked yet (about 6 s after the event's start with the early look); a
  second wake with `update_of` then brings the observer's `verdict` (`real: false`: it was not so). `by: "observer"`
  without `update_of`: the local models were not sure and the observer's verdict is the first word; with `weak: true`
  they saw no person at all, neither in the still nor in the clip: such a word is often wrong, so look at the picture
  before acting on it (the people's channels get none until a later look has the local models' person too). Either may
  have come from the early look, while the event went on: when the look at the whole event then says that it was not so,
  one more wake with `update_of` says that (`by: "observer"`, `real: false` or another `what`). With `late: true` the
  looks were behind and the pictures ended two minutes ago or more: no news, and the people's channels got none. Once
  per kind in a real episode. Nothing is asked: what to do is the agent's, by the owner's standing orders ("tell me when
  the guests come down in the morning"); `picture` is the moment, `sara look ID` the scene now.
- **`site_event`**: something another eye of the site saw, told by a feed of the site's own (a detector at the gate, a
  door bell: `[feeds.NAME]` in the site folder's `site.toml`,
  [SITE.md](SITE.md#the-sites-own-tools-feeds-and-contexts)). It comes as it happens, with the feed's line in `text` and
  its source's fields in `data`; `camera` is the camera the feed belongs to, so `diane quiet`, a pace and `diane expect`
  of that camera hold for it too. The feed `states` is Diane's own: a thing whose state she reads (a door: `diane
  states`) has been in a state for as long as you asked (`moment` `start`), is not any more (`end`), has moved and
  stays so though its state reads the same (`data.state` `change`; `data.before` is a picture of how it stood), or
  cannot be read since half an hour (`data.state` `unknown`); `data` has `thing`, `state` and `since`, `picture` the
  thing at that look. A feed's event whose `data.picture` is a file of this machine has it as `picture` too. Nothing
  is asked. An event older than ten minutes (a feed that tells what it missed) is kept and not told; `diane now` shows
  the last ones.
- **`note`**: any other word of Diane's. That the looks are behind (events wait three minutes or more for theirs,
  mostly because another program keeps the computer or its GPU busy), and that they are in time again: until then
  silence from the cameras means nothing. A camera without a picture (`camera_state`: `gone`) or giving pictures
  again (`back`) is a note with `camera_state`, `since` and `cameras` (`[{"camera", "place", "since", "minutes"}]`;
  several gone within two minutes of each other come in one); `camera` is set when there is one. A note with
  `outage` comes once, after a time without the models: all that happened in it, judged now, with nothing told to
  people yet. None of it is now: whether and how people hear of it, in one message, is the agent's. First words and
  site events of that time that nobody was given are not handed on any more (`passed_over`: how many). A note with
  `standstill` is the same after a time in which Diane herself did not run or hung; it holds the feeds' events that
  nobody was given (`from_feeds`), since nothing else will tell them.

## What a wake holds

One JSON object. Every wake has `v` (1: fields are only ever added), `kind`, `id` (this wake's, e.g.
`w1797648727-12`), `update_of`, `ts`, `at`, `utc_offset`, `text` (the same as one line, as the hosted session would
get it), `skill` (the path of the skill file, when the checkout has it), `needs_answer` and `answer`.

| field | in | what |
|---|---|---|
| `kind` | all | `second_look` (a decision is asked), `decided_without_you`, `episode`, `episode_update`, `message`, `note`, `first_word`, `site_event`, `episode_end` (a decision is asked), `morning` (a text is asked) |
| `id`, `update_of` | all | this wake's id; the id of the earlier wake on the same episode, when this is a later word |
| `episode_id`, `look_id` | looks, episodes | the episode and the first look (`diane episode N`, `diane case N`) |
| `camera`, `place` | looks, episodes | Sara's camera id; the owner's line on where it is (`description` in Sara), else its name. Never an address |
| `ts` | all | ISO 8601 with the UTC offset: `2026-12-19T03:15:02+01:00` (the event's start, the episode's start, or now) |
| `at`, `until` | all; looks, episodes | `{"t": seconds since 1970, "time": "2026-12-19 03:15:02.4"}`, as Diane's `--json` and Sara give moments |
| `utc_offset` | all | the offset of the local `time` from UTC now, e.g. `"+01:00"` (also in each `--json` reply) |
| `what` | looks, episodes | a short class and count: `person×1`, `vehicle`, `animal, person` |
| `severity` | looks, episodes | 0 nothing real, 1 routine, 2 of interest, 3 urgent: the first look's, the episode's, or what stands |
| `confidence`, `verdict` | `second_look` | the first look's confidence; its `real`, `what`, `count`, `label`, `reason` |
| `label`, `report`, `message`, `urgent` | episodes | what Diane recorded; `message` is the words Diane would say (may be empty) |
| `seconds`, `events`, `looks` | episodes | how long it went on; Sara's events in it; first looks taken |
| `why` | all but `note` | `{"rule", "text", "also": [{"rule", "text"}]}`: why Diane woke the agent (below) |
| `picture` | looks, episodes, `site_event` | the original: for a look the full still of the moment, for an episode its keepsake picture |
| `picture_small` | looks, episodes | the same at most 960 px on its long side (JPEG), made beside the original and pruned with it |
| `sheet` | looks, episodes | stills across the event or the episode, each with its time (when there is one) |
| `zoom`, `clip` | looks; looks, episodes | the changed region; the event's clip, an episode's clip or timelapse |
| `suppressed` | looks, episodes | `{"count", "since", "counted_in_episode", "over_rate"}`: events held back by pacing at that camera since its last wake (or since Diane started): only counted inside an episode, or over the camera's `max_per_10min` |
| `needs_answer`, `answer` | all | whether a command is expected; the exact command line(s), e.g. `/path/diane decide 2566 --confirmed\|--rejected --severity 0-3 ...` |
| `channels`, `goes_at`, `since`, `night`, `numbers`, `episodes`, `said` | `morning` | where and when the summary goes; the last one's time and the quiet hours; the real episodes counted (`since` and `night`: how many, by severity, by what was seen, each with the first and the last time); those to choose from (all of the night, and of severity 2 and up since the last summary), each with `by` (`you`, `the operator's model`, `the observer alone`: nobody checked it), `held` (the automatic summary would tell it) and `told` (when people heard of it), a routine one without report and picture (`diane episode N --json` has them); what the agent said to people itself meanwhile |
| `ask` | `message`, `episode_end`, `morning` | the number of the question (`diane say --answer ASK`, `diane take ASK`, `diane close ASK`) |
| `answer_within_s`, `if_no_answer` | `second_look`, `episode_end`, `morning` | how long Diane waits for this look (`answer_seconds`, 240 s; `urgent_answer_seconds`, 90 s, for severity 3); what happens then, in a sentence |
| `outcome`, `waited_s`, `if_you_disagree` | `decided_without_you` | what stands (`by`: the operator's model or the first look; `confirmed`, `severity`, `label`, `notify_now`); how long Diane waited; the commands to say otherwise |
| `teach`, `more` | episodes; all | commands to teach Diane (`diane label`, `diane note`) and to look further (`diane case N`, `diane episode N --json`, `sara look ID`) |
| `feed`, `what`, `moment`, `text`, `data`, `seconds_ago` | `site_event` | which feed of the site's own told it (`diane site` lists them; `states`: a door or another thing whose state Diane reads, `diane states`); the kind of thing (person, vehicle, animal, bird, cat_or_dog, other); `start` or `end`; the feed's own line; what its source gave beside it (an object, the feed's own fields); how old it was when handed on |
| `site` | `first_word`, `site_event` | what the site knows at that moment, by the contexts of the site's own that are set for the camera (`[context.NAME]` in the site folder's `site.toml`, [SITE.md](SITE.md#the-sites-own-tools-feeds-and-contexts)): `{"NAME": {...}}`, each the program's own object (at a house: whether it is dark, the room's lamps), or `{"error": "..."}` when it could not say; absent where no context is set, and in an item with `update_of` |
| `asked`, `expected`, `held` | `first_word`, `episode`, `site_event` | the agent's own rules that asked for this item (`[{"id", "mode", "why"}]`: `diane hear`, `diane expect`); whether it had said this would happen; how many like it its pace held back before this one |
| `usual` | `first_word` | `{"days", "of_days", "usually_at", "usually_seconds"}`: on how many of the days the ledger knows (at most 14) such a thing began at this camera within half an hour of this time of day; `days` 0: never; null: no earlier day is known |
| `attention` | `note` | a rule of the agent's own whose time is over: `{"id", "mode", "outcome", "cameras", "what", "moments", "held", "last", "from", "until", "why"}`; `outcome` `over` (a quiet or a pace that held `held` items back) or `missed` (an expectation that did not happen) |
| `back` | `first_word` | `null` for an episode's first; else somebody came back while the episode is open, and the agent's own rule asked for it (`diane hear --back`): `{"last_seen", "nobody_s", "pictures", "seen_in"}`, when a look last saw one there and for how long none did; how many pictures of the rule's time before were asked for one, and in how many one was (0, or 1 that may be a mistake). Not seen is not the same as not there: whoever sits hidden behind a desk is in no picture |
| `reminder` | `note` | the moment of a `diane remind`: `{"id", "outcome", "there", "what", "for", "set", "why"}`; `outcome` `there` (`there`: what the local models see now, `[{"what", "conf"}]`), `nobody`, or `unknown` (the camera or the models gave nothing); with a `picture` of that moment |
| `doubt` | `note` | an episode was told as the agent decided one of its looks, although the stills across it speak against that: `{"decided", "against"}` (the decision's label; what the operator's model sees), with `episode_id`, `look_id` and `if_you_disagree` |
| `outage` | `note` | the models could not be reached and what waited is judged now: `{"from", "until", "minutes", "why", "looks": {"judged", "counted", "lost", "over_budget"}, "real", "site_events", "passed_over", "episodes": [{"episode_id", "camera", "place", "at", "until", "severity", "events", "looks", "label", "report", "picture", "clip"}]}` (the 30 that weigh most, by time) |
| `standstill` | `note` | Diane herself stood still (the machine, or the watcher) and is back: `{"from", "until", "minutes", "real", "episodes": [as in `outage`], "site_events", "from_feeds": [{"feed", "camera", "at", "what", "moment", "text"}], "not_looked_at", "without_pictures": [{"camera", "at"}]}`: what happened in that time and was told to nobody, and how many events could not be looked at any more |
| `by`, `weak`, `late`, `seconds_after_start`, `event`, `verdict` | `first_word` | who says it (`local models`, `observer`); a person the observer alone saw, the local models nobody at all; whether the pictures ended two minutes ago or more; how long after the event's start; Diane's number of the event; the observer's `real`, `what`, `label`, `reason`, `severity` (null until it has looked) |
| `from`, `where`, `mention`, `voice`, `files` | `message` | who wrote (as Diane's people list names them), the channel or `private`, whether Diane was addressed, a transcribed voice message, the pictures' paths |

Paths are absolute, on Diane's computer. A wake holds no camera address, token, chat id, or anything from
`~/.config/diane`.

**`why.rule`**, a stable word: `severity` (the first look gave 3), `confident` (severity 2 at or above
`verify_min_confidence`), `local_evidence` (unsure, but the local object models found a thing in the event's region),
`escalate` (the first look asked for a second one at a low severity), `rose` (severity rose inside an episode),
`first_after_quiet` (a new episode), `night` (in the quiet hours), `watch_region` (the camera has watched regions, and
this is inside one), `episode_end`, `dwell` (it went on a minute or more), `urgent`, `changed` (what changed since the
last word on the episode), `no_answer`, `chat`, `first_word` (a first-word rule names the camera, the kind and the
agent), `asked` (the agent's own rule asked for it), `site_feed` (a feed of the site's own reported it), `would_go` (an
episode's end would go to people now), `morning` (the summary is due). The first is the rule that made the wake; `also`
holds the others that were true.

## What the agent sets itself to hear

The site's settings say where a first word goes at all. From one situation to the next the agent turns its own
attention, without a restart (the rules live in the ledger; `diane hear` alone lists them, `diane now` shows them
with the situation):

- `diane hear CAMERA[,CAMERA|*] [--what person,vehicle,animal,bird,cat_or_dog,other] [--end | --only-end]
  [--back 2m] [--every 10m] [--follow always|changes|never] [--for 2h | --until 18:00] [--from 16:00] [--why "..."]`: hear of
  that kind at that camera when it appears (a first word; for kinds only the observer names, its first real verdict
  in the episode) and, with `--end`, when its episode is over (an `episode` item, whatever it weighs). `--every`: at
  most one item per that long from a camera; the others are counted and the next item says how many (`held`).
  `--follow`: whether the observer's verdict comes after a first word. `--back`: an episode of a room stays open while
  people come and go, and only its first person is a first word; with it, one who appears after nobody was there for
  that long is told too (`back`; persons and vehicles, by the local models). Whoever sat still and moves again is not,
  nor who was there while an event waited for its look: the picture 3 s before the event and one every 15 s through
  that time are asked. On a camera the site's rule names already,
  such a rule sets the pace. `diane hear --drop N` ends rule N.
- `diane quiet CAMERA [--what ...] [--for 40m | --until 10:00] [--keep-end] [--why "..."]`: nothing of that from
  that camera reaches the agent for that long (people's channels are not touched); what was held back is counted,
  and a `note` says the count when the quiet is over.
- `diane expect CAMERA [--what ...] [--end] --within 10m [--why "..."]`: something the agent thinks will happen. It
  is told when it happens (`expected: true`, with its `why`), whatever is quiet or paced, once; and a `note` with
  `attention.outcome: "missed"` tells when the time passed without it. One who comes back while an episode is still
  open has appeared too, when nobody was there for a minute (persons and vehicles; the item has `back`).
- `diane remind CAMERA --in 9m | --at 23:30 [--what person] [--always] [--why "..."]`: at that moment the local models
  look at the camera, and the agent is told when somebody is there (with `--always` either way): before a lamp with a
  timer of its own goes off, before a door is locked. The same camera and `--why` once more takes the place of the
  one before. For an agent this takes the place of sleeping and looking.
- `diane now [--minutes 30] [--json]`: the situation in one reply. `going_on` (the open real episodes of every
  camera: since when, what kinds of thing, the newest look's label, seconds since its last motion), `ended` (lately),
  `usual` (what usually begins within the next hour at this time of day: camera, kind, on how many of the known
  days, about when and for how long), `hearing` (the site's rules that name the agent, and its own).

## How answers come back

As from the hosted session, through Diane's commands, run by the agent on Diane's computer (or over ssh):

```
diane decide N --confirmed|--rejected --severity 0-3 --label "..." --report "..." --message "..." [--notify-now] [--ongoing] [--best sheet|zoom|around|now]
diane say --answer ASK "text"        (a chat message's answer; ASK is the message wake's `ask`)
diane say --to owner|CHANNEL|PERSON "text" [--picture P] [--video V] [--owner-asked] [--free]
diane say --correct ASK "text"       (after it was answered, by the fallback or by you)
diane label N right|wrong [--what W] [--severity S] [--text T]
diane note CAMERA "fact" [--until WHEN]
diane take ASK | diane take --look N [--minutes M]
diane pending [--json]
```

`diane decide` records the second look; the watcher sees it within a second and goes on as with the hosted
session: a confirmed look is announced on Diane's own channels by their rules (who hears what, quiet hours, what
was told lately). If your agent tells people itself, leave `[notify]` without automatic channels, or let each tell
different people, so that nobody hears the same thing twice. `diane case N`, `diane episode N --json`,
`diane last --json` and `sara look ID` show more.

## One answer per look and per message

Each second look and each chat message meant for Diane is a row of the ledger (`asks`) before anybody is woken; a
Telegram message is stored before Telegram is told it arrived. Whoever answers holds the row first, in one database
step that succeeds only when nobody holds it: `diane decide`, `diane say --answer` and the fallback alike. So
people get one answer or announcement per look and per message, never two, and the fallback answers what nobody
took in time.

- A second or late answer is **refused**, exit code 3, with one line on standard error: what was decided or said, by
  whom, to whom, when. It is kept in the row for review, and nobody is told again. To say otherwise after the fallback
  answered: `diane label N wrong ...` for a look (it counts: an episode of which nothing real stands is a false cause
  from then on, also one that is over, and what waited of it for the morning is not sent), `diane say --correct ASK ...`
  for a message (kept with it as a correction).
- `diane say --free` is your own word, never refused. A plain `diane say --to X` answers the oldest open message
  from X; when the chat model answered X in your place lately and you said nothing there since, it is refused and
  names `--correct` and `--free`, so that you say which it is.
- In a private chat, an answer also answers that person's other open messages written before it (three lines, one
  reply; the command names them: "also closed with it: ..."); in a group each question stays open on its own.
- `diane close ASK [--why "..."]` ends a message that needs no answer ("merci") without a word, so that the chat
  model does not answer it later. `diane take ASK --say "Un instant, je vérifie."` holds it and says that word at once
  (not the answer). `--owner-asked` is your own word too, like `--free`.
- A send that failed is no answer: exit code 4 and a line in capitals. When it surely did not go out (Telegram
  refused it, no connection) the message is open again; when it may have arrived it is never answered again and is
  closed as unknown after a few minutes (say it once more with `--free`).
- `diane take ASK` (or `--look N`) holds an item some minutes more (5 by default, 15 at most): the fallback waits
  and the chat shows "typing..."; answer by then, or take it again, or it goes back to the fallback.
- What you decide a thing was stands in what is told of its episode: the summary at the episode's end may add to it,
  not turn it into another kind of thing. When the stills across the episode speak against you, a `note` with `doubt`
  says so. `diane sent [N] [--since -12h] [--json]` shows what people read, word for word.
- `diane pending` says what is open now, the items no `diane wait` gave out yet, and what was answered without you
  (or refused) since you last asked. Run it at each start, after a compaction and at each wake: a lost wake then
  costs time, never a message.
- An answer whose process dies before it is sent lets the row go when its hold is over (2 minutes), and the
  fallback answers it. A chat answer dies after it was marked as going out: it is not answered again (it may have
  arrived) and Diane's log says so.
- Three items in a row left to the fallback are said in Diane's log, once: is the agent there?

## Without an answer

A second look undecided after `[session] answer_seconds` (240 s; for a first look of severity 3,
`[session] urgent_answer_seconds`, 90 s, never longer than `answer_seconds`), or one that
could not be handed over (the wake command is not there), goes the way it went before wakes:

- **with an operator model** (`[models.operator]`): Diane asks it the one-shot way, records its decision, announces
  it by the channels' rules, and wakes the agent with `decided_without_you` (`outcome.by`: the operator's model).
- **with `provider = "none"`**: the first look's judgement under the rules stands. The look is recorded as
  unverified (with the reason) and no second look is invented; the agent gets `decided_without_you`
  (`outcome.by`: the first look). The episode is told from its first looks when it is over: on Diane's channels by
  their rules, and to the agent as an `episode` wake if it weighs enough. Nothing is announced earlier, not even
  at severity 3: whoever must hear at once should hear it from the agent, which had the wake.

A chat message handed to the agent and not answered within `[session] chat_answer_seconds` (300 s) is answered by
the chat model (`[models.chat]`, or the operator's), once; you see it in `diane pending`. A wake that fails or hangs
counts as no answer, and so does a time when nobody listens.
