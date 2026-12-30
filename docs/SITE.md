# Fitting Diane to your place

Diane runs, and people hear from her ([INSTALL.md](INSTALL.md)). This page is for the weeks after: what can be set
for one place, camera by camera. All of it is optional and off until it is set. The operator sets it on the owner's
word, in `DATA/diane.toml` (in Diane's data folder; `diane service restart` after a change), one thing at a time, and
tells the owner what changed.

| the owner wants | go to |
|---|---|
| Diane to know something about a camera, or to be corrected | [Teaching it the site](#teaching-it-the-site) |
| to hear at once that somebody is there | [A first word](#a-first-word) |
| the judgement sooner | [Looking sooner](#looking-sooner) |
| a gate on a road watched, without the road | [The ground inside an entrance](#the-ground-inside-an-entrance) |
| cars seen by night where there is no lamp | [Cameras in the dark](#cameras-in-the-dark) |
| to know whether a door stands open | [Doors and gates, open or shut](#doors-and-gates-open-or-shut) |
| a model of their own to look at some cameras | [A detector of your own](#a-detector-of-your-own) |
| Diane to say something aloud | [A voice](#a-voice) |
| Diane to switch a light, or to hear of a door bell | [The site's own tools, feeds and contexts](#the-sites-own-tools-feeds-and-contexts) |

A first word, the looks that come sooner, the ground and the lamps need the local object models
([INSTALL.md](INSTALL.md#2-diane), venv-detect).

## Teaching it the site

The owner says it in the chat; a model writes it down:

- **Facts** in the owner's words, read by every model and never changed by the per-camera reviews: Diane records
  what the owner tells her (`diane note CAMERA "..."`, `diane note '*' "..."` for the whole site). What holds for a
  while only gets its end: `--until 12:00`, `--until "2027-01-02 09:00"`, `--until 3h`; after it no model reads it.
- **Right or wrong**: the owner replies to a message in the chat, or tells Diane
  (`diane label VERDICT right|wrong`).
- **Each camera's policy** is the operator's: ignore and watch regions, the observer's instructions and severity
  guide, the trackers' words. It rewrites them every `review_every_hours` from what it saw; every change is in the
  ledger (`diane policy CAMERA`, `diane review CAMERA`). Sara's own motion regions change only with
  `sara_changes = "direct"`.
- **What another system already tells**: a channel's `skip` rules (`[[notify.channels]]`), set on the owner's word.

## A first word

`[[notify.first_word]]`, off until a rule names a camera. Where the owner wants to hear at once that someone is there
(a front door, a gate at night), a short line with the picture goes out as soon as the local object models followed a
living person or vehicle in the event's clip, before the observer has looked: "Reception: a person, just now. More in
a moment."

```toml
[[notify.first_word]]
cameras = ["front_door"]
what = ["person"]               # person, vehicle; left out: both
hours = "22:00-07:00"           # left out: at any hour
channels = ["owner"]            # names of your [[notify.channels]]; left out: every one that hears by itself
```

- **What follows it**: the observer's line some seconds later, or that it was not so (then that camera gets no first
  word for ten minutes); and once more when the look at the whole event does not bear out what the early look said.
- **When the local models were not sure**, the observer's first real verdict of that kind is the first word. A person
  of whom they saw nothing at all goes to the operator's agent alone until they see one too.
- **It goes out whatever the channel's rules say**: `min_severity`, the quiet hours and `skip` do not apply. So ask
  the owner for which cameras and hours they want it. One first word per kind in a real episode.
- **For the operator itself**: `operator` among the `channels` gives its agent the first word as an item that asks
  nothing ([WAKE.md](WAKE.md), `first_word`), so that it can act on the owner's standing orders. A rule for the agent
  at every hour, beside one for people with `hours`, keeps the phones quiet at night. What reaches the agent beyond
  that it sets itself, by the situation (`diane hear`, `diane quiet`, `diane expect`, `diane remind`).
- Set the early look (next) for those cameras too, or the first word waits for the event's end.

## Looking sooner

Sara ends an event five seconds after the last motion, and Diane judges it then: the verdict on a person who stays a
minute comes after that minute. Two steps make it sooner. At the first site (an RTX 4090, the observer through a
Claude subscription) an afternoon's 28 real events had their first verdict after 5.7 s in the middle instead of 11.4,
nine of ten within 11.9 s instead of 27.9, with the same verdicts but for one unsure look; measured by day only.

### The early look

`[watch] early_look_seconds = 3` (0: off), for the cameras in `early_look_cameras` (empty: all). An event is looked
at 3 s after it began, as far as it went; one that goes on is looked at again, whole, at its end, and a severity that
rose goes to the second look. Each event that goes on costs one more first look: name the cameras where it matters.

- **While an event goes on after a look that found nothing real**, the local models look again: 5 s after the early
  look, then each time the event is twice as old (8, 16, 32 s ...), until a look finds the thing or the event ends. A
  person who switches the light on and walks in a few seconds later is a light change at 3 s and a person at 8 s.
  This costs nothing: the observer is asked only when they have something new. In the ledger such a look is an event
  row with `"look_again": N`, with the status `same` when it had nothing new.
- **Where the event is** may not be known yet: an event that Sara found by the pictures' sizes has no region when it
  begins. Where a camera has ignored or watched regions, or its rule drops what sizes alone found, the early look
  waits until Sara can say where the event is so far, and is then judged by that region like any other. (It asks after
  3 s, then every 2 s, more seldom as the event grows old. It needs a Sara of 2026-12-20 or later.)
- None of these looks goes while other cameras wait for theirs, except at a camera with a `[watch.ground]` or one the
  operator asked to hear of (`diane hear`).

### Faster looks

Four settings on top of the early look, for a machine with a GPU:

- `[watch] glance_seconds = 0.5`: the local models alone look half a second after the begin, and again as soon as they
  are done, until the early look's time. When they have something the observer is asked at once, and that is the
  event's early look; a glance that had nothing costs nothing. The observer is asked a little more often (60 times
  instead of 53 in that afternoon).
- `[watch] verdict_at_once = true`: Diane acts on the judgement while its reason is still being written, and asks the
  observer to think briefly. The reason follows into the ledger half a second later. Only the `claude-code` provider
  hands its answer on in parts; with another one the brief thinking alone remains.
- `[vision] side_by_side = true`: a look's still, sheet, clip and two trackers are made at the same time, on two vision
  servers: about 14.5 GB of the GPU's memory at the first site, where it was 10. Where the second server finds no
  memory the first does the work alone.
- `[vision] at_a_time = 8`: that many pictures of a clip go to the GPU together. The tracks are the same and take about
  half the time; with too little memory choose fewer.

## Entrances and cameras in the dark

### The ground inside an entrance

`[watch.ground]`, for a camera that looks out through an entrance onto a road. Where Sara's motion is left out for the
road's sake (`--motion-ignore`), a car that has come in and waits just inside is left out as well: the two lie in the
same part of the picture. Name the ground inside by its corners, as parts of the picture's width and height from its
top left:

```toml
[watch.ground]
gate = "0.66,0.30 0.98,0.30 0.98,0.40 0.66,0.40"
# or a border each: gate = { person = "0.66,0.29 ...", vehicle = "0.66,0.30 ..." }
```

- **What it does**: every 3 s the general model looks at that part of the picture. A person or a vehicle that stands on
  it in two pictures running (feet or wheels: the middle of its box's lower edge) is an event, looked at at once and
  once more as a whole when it is gone. A cyclist or a car on the road outside is none, and is taken out of what the
  local models tell of the camera's other events. A vehicle that a short look had on the road alone is entered as one
  that passed by, not real, whatever the observer made of it.
- **Finding the border**: a still of someone passing outside (`sara look gate --at ...`) shows how low their wheels
  come. Set the upper edge a little below that (0.006 of the height at the first site), and the lower edge where
  Sara's motion begins, or a little under it.
- **A border each for people and vehicles** helps beside a gate post, where a wall or a hedge hides the feet of whoever
  is outside: a person seen down to the feet there is inside, also where the wheels of the road's cars show at the same
  height.
- It costs about 0.2 s of a processor core for each look, and sees what the camera sees: a black night picture shows
  nobody.

### Cameras in the dark

`[watch] night_lamps = ["gate"]`, with an early look: for a camera that sees next to nothing by night but the lamps of
what comes. A car begins there as a far glow, and its lamps show 6 to 10 s later. While a motion event of these cameras
goes on in the dark, Diane takes a small still every half second, and the moment a strong light shines in two of them
the observer is asked, beside any question that still runs. It is off by day by itself.

What was measured of the light goes with the question (two lamps side by side, how much of the picture they light, how
the glow grew), and a "vehicle" whose light shows nothing of a vehicle's lamps is entered as a light that somebody
carries: a person on foot with a torch is no car. Tried at one gate only: look at the first nights of yours.

## Doors and gates, open or shut

A door, a gate or a shutter that one of the cameras sees: Diane says whether it is open, and tells the operator when it
has stood open for longer than the owner likes (`open=10m`), or has moved and stays so although it reads the same, as
a leaf that the wind has pushed ajar (`change`). She compares its edges in the picture once a minute, without a model or
a cost, and finds the thing again when the camera was turned a little.

```
diane states add front-door hall 0.05,0.10,0.21,0.80 --are shut,open --tell open=10m,change
diane states is front-door shut         # when it really is: this picture is the reference; later the same for open
diane states                            # front-door: shut since 20:45, sure
```

The four numbers are where it is in the picture (left, top, width, height, as parts of it), with a little of the wall
around. [The operator's guide](../skills/diane-operator/SKILL.md) says how to choose them, which references to take, and
what to do when the camera was turned. The references are pictures of your place and lie in `DATA/states`.

## A detector of your own

The model that sees each event's full still is YOLO26x (COCO's 80 classes) unless you have weights of your own (any
Ultralytics detector). `[vision] site_model` gives one to every camera; `[vision.models.NAME]` gives one to the cameras
it lists and leaves the rest as they were:

```toml
[vision.models.gate]
path = "~/models/gate.pt"
about = "vehicles, tractors and the wood's animals at a gate, day and night"
cameras = ["gate"]
```

A model trained for one view is for that view: one trained on a gate at night called a couch "car" in a lounge. Given
to cameras by name, it also follows the clips of their events, beside the two general trackers.

## A voice

`diane speak hall "Could you please close the door?"` says words aloud, on the owner's orders alone. The speech
program is [Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0, a program of its own beside Diane), in a venv
beside Diane's; it runs on the processor, a sentence takes it under a second:

```bash
python3 -m venv venv-speech && venv-speech/bin/pip install piper-tts        # Windows: venv-speech\Scripts\pip
venv-speech/bin/python -m piper.download_voices --download-dir DATA/voices en_GB-cori-high fr_FR-siwis-medium
```

(`DATA` is Diane's data folder; `python -m piper.download_voices` alone lists the voices. Each has a licence of its
own, in its `MODEL_CARD`: some are not for a business.) Then the settings:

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
computer = true                       # this computer's own loudspeaker

[speech.speakers.cellar]
about = "the wine cellar"
command = ["play-there", "{file}"]    # any program that plays a sound file
```

`diane speak` alone lists them; `diane speak --file x.wav "..."` writes the sound and says nothing, to hear the voice
first. Few cameras have ONVIF's way, also among those with a loudspeaker; the computer's own (`computer = true`), or one on
the network that a program can play to, does as well. What was said is kept in `DATA/spoken.jsonl` for a month.

## Asked aloud

"Diane, is the gate open?", said in a room, is answered: a camera's microphone hears it, or that of the computer she runs
on, and her voice (above), or a line in a chat, gives the answer. Off until one is named:

```toml
[listen]
cameras = ["office", "workshop"]      # whose microphones are heard: Sara's ids (`sara listen office` tells if there is one)
computer = true                       # this computer's own microphone too
answer = ["here"]                     # where the answers go, one or several:
                                      #   "here": the camera that heard it, where it has ONVIF's way to its loudspeaker,
                                      #           or this computer's loudspeaker
                                      #   "desk": a name of [speech.speakers]
                                      #   "owner": a name of [[notify.channels]]: in writing, with the picture she looked at
                                      #   "console": Diane's own log
# names = ["Diane", "Diana", "Dian"]  # what she is called, in each way it may be written down; the default has these
# words = ["Camille", "Minou", "gate"]    # names and words that are said there (people, pets, places; thirty or so at
                                      #   most): a hint for the speech model, which writes down an ordinary word of a
                                      #   like sound without it
# talk_seconds = 10                   # so long after an answer the talk goes on without her name; 0: her name each time
# per_hour = 30                       # questions of one microphone answered within an hour, at most

[listen.mics.cellar]                  # a microphone with words of its own, or one that is no camera's
about = "the wine cellar"             # where somebody stands who is heard there
command = ["hear-there"]              # a program that writes plain samples: 16-bit, mono, 16000 a second
                                      #   (or camera = "cellar", or computer = true)
answer = ["desk", "owner"]
# language = "fr"                     # the one language spoken there (default: heard)
# orders = "the cellar's lamp on and off"   # what anybody there may order aloud (default: nothing), in your words
```

`diane listen --try` hears them now, in the terminal, for five minutes: say her name and the question in one breath, or
her name alone, wait for the two tones, and ask within ten seconds. After her answer simply go on: "and the pond?" needs
no name for ten seconds, and what she did not understand she asks back. `diane listen` alone shows the microphones and what
was asked lately. The service hears them after its next start. A camera whose microphone is off (many come so) sends no
sound or only silence: both are said in the terminal and in the log, and the camera's own settings switch it on.

**The computer's own microphone and loudspeaker** make the desk where Diane runs a place to talk with her, without a camera.
`computer = true` is the system's default microphone and loudspeaker; `computer = "Bose"` is another one by its name.

- Linux: PipeWire's, PulseAudio's or ALSA's programs are used, whichever is there. Another device is named as
  `pw-cli ls Node`, `pactl list short` or `arecord -L` name it. The service needs the sound of your own login, so it runs
  as a user unit (as the installation sets it up).
- macOS: a window asks once whether the program Diane was started from may use the microphone: Python, Terminal, or
  `sshd-keygen-wrapper` over ssh (a yes to that one is for every ssh login). Until somebody allows it there, she hears only
  silence, and says so in the log. It is found later in System Settings, Privacy & Security, Microphone.
- macOS and Windows: `venv-detect/bin/python tools/mic.py --list` (Windows: `venv-detect\Scripts\python`) names the
  microphones, and a part of the name is enough. Answers go to the default loudspeaker there: `computer = true`.

Some more about it all:

- **What it needs**: `venv-detect`, whose faster-whisper writes the words down (for this alone, `pip install
  faster-whisper sounddevice` in it is enough): two gigabytes of a graphics card, or `[listen] model = "small"` on a
  processor; the chat's model; and a voice for each language she is to answer in. At the first site an answer begins five
  to ten seconds after the question; the model's thinking is nearly all of it.
- **Nothing else is kept.** Speech is written down on your machine alone, and what does not begin with her name is
  thrown away where it is written down: its words are in no log and no file, and no sound ever is. A question to her goes
  to the chat's model like a written one, and stays in `DATA/spoken.jsonl` with its answer for a month. The one sentence
  that follows an answer within the ten seconds goes to that model too, name or not (the two tones say that she took
  it): it judges whether she is meant, and what is not for her gets no answer and is kept nowhere. Where that is too
  much, `talk_seconds = 0`.
- **Anybody in the room can ask.** So nobody is the owner by their voice: no correction and no order is taken, and an
  answer said aloud holds no name, no number plate and nothing private about a person.
- **Orders, where you allow them.** `orders` of a microphone says in your words what may be ordered there aloud ("the lamps of
  this floor on and off; whether the gate is open"). The chat's model answers that it sees to it and hands the order to Diane's
  session, which does it with the [site's own tools](#the-sites-own-tools-feeds-and-contexts) and says there how it went, some twenty
  seconds later. It needs the session; whoever stands in the room can give such an order, a guest too: a door or a gate
  belongs there only where everybody who comes in may open it.
- **A camera that hums** (50 or 60 Hz, from its power supply) is heard as well as another: what is lower than a voice is
  taken out first.
- **What several microphones hear is answered once**, and while she speaks none of them hears.
- **A noise is no question.** A chair that is moved or a cough can sound like her name to a speech model that waits for
  it, so what is doubtful is written down once more without that hint. A call now and then goes unheard for it: when no
  two tones come, say her name again, or name and question in one breath.
- **She answers in the language she was asked in**, with that language's voice.
- **The law comes first.** A microphone that waits for a name still hears everybody. Many countries forbid for sound what
  they allow for pictures: in France a security camera in a place open to the public may not record sound, and people at
  work may not be listened to all day. Name only rooms where everybody knows of it and agrees, your own office first. For
  a reception or a dining room ask the authority before (in France the CNIL), not after.

## The site's own tools, feeds and contexts

What this place can do and see beyond Diane's cameras is the site's own: programs of yours in one folder on this
machine that is never in Diane's repository (`[site] tools`, default `DATA/site`), named in its `site.toml`. Diane
knows nothing of what they do: whoever installs the site writes them, and the operator uses them by the owner's
standing orders. `diane site` lists them all.

### A tool: something the operator can do

Switch a light through the house's own controller, ring a bell:

```toml
[tools.switch]
run = ["python3", "switch.py"]        # a program and its first arguments; a relative path is inside the folder
about = "a light or plug of the house: switch DEVICE on|off [--for 10m] --why TEXT"
timeout = 20                          # seconds (default 30)
```

`diane site switch hall on --why "a guest came down"` runs it with its arguments, and every run is a line in
`DATA/site-tools.jsonl`. `diane now` names the tools.

### A feed: another eye of the site

A detector of the site's own at the gate, a door bell, an alarm panel: a feed brings what they see to the operator as
it happens.

```toml
[feeds.gate]
run = ["python3", "gate_feed.py"]     # runs for as long as Diane runs; started again when it ends
about = "the gate's own detector: vehicles and people with their direction"
camera = "gate"                       # the camera its events belong to (default: the feed's name)
keep_days = 7                         # what its events say is forgotten after so many days (default: kept)
chat = true                           # who answers questions knows what it told in the last day (default: false)
```

The program prints one JSON object per line: `{"text": "a car came in", "what": "vehicle", "t": 1766275200.5, "id":
"a17", "data": {...}}`. `text` is needed; an object without it is a heartbeat; an `id` the ledger already holds from
this feed is dropped. `DIANE_FEED_SINCE` and `DIANE_FEED_LAST_ID` in its environment are the moment and the id of the
newest event Diane holds from it.

Each event is kept in the ledger and reaches the operator's agent at once as an item of kind `site_event`
([WAKE.md](WAKE.md)), under the agent's own rules of that camera (`diane quiet`, a pace, `diane expect`). `diane now`
shows what the feeds told lately.

Questions in the chat and aloud are answered by a model that sees the cameras and the episodes, not the feeds: "did
Camille leave?" is then a car that left, whose nobody knows. `chat = true` gives it what this feed told in the last 24
hours (the newest forty lines). Think of who may ask first: everybody in the chat's groups and in a room with a
microphone. Anyone but the owner is told only who came or left and what happened at the site, not the other business in
it, and nobody's name aloud; but that is a model's judgement, not a lock.

**Give a feed that brings people's words or names a `keep_days`**: after it Diane empties the event's text and data in
the ledger and deletes its item's file. Two places are not Diane's and keep what was told longer: the agent's own
conversation record (Claude Code's, in `~/.claude/projects`) and the backups of the machine.

### A context: what the site knows at that moment

Is it dark, is the room's lamp on: where the operator's next step depends on it, a context puts it into the item, and
the operator does not have to ask first.

```toml
[context.room]
run = ["python3", "room.py"]          # run with the camera as its last argument; prints one JSON object
about = "whether it is dark outside, and the room's lamps"
cameras = ["door", "hall"]            # the cameras whose items get it
items = ["first_word"]                # of these kinds (default: first_word and site_event)
timeout = 5                           # seconds (default 5): the item waits no longer for it
```

Diane runs the program when a first word or a site event of one of these cameras is made for the operator's agent,
never on a timer, and puts its object into the item (`site`: `{"room": {...}}`). A program that fails, takes too long
or prints something else is said in its place (`{"error": "..."}`); the item goes all the same.
