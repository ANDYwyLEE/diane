# The operator agent

Diane is run by three models and one person. The owner never edits a file: they say what they want, and a model
writes it down.

| who | model (default) | does | how often |
|---|---|---|---|
| **the owner** | | says what the site is and what matters, what Diane got right or wrong; decides models, budget, channels and who may talk to Diane; signs in and pays | now and then, in the chat or to the operator agent |
| **the observer** (first look) | a small vision model: Claude Haiku 5.5 (`[models.triage]`) | judges every event that passes the free filters: real or false, what, how many, how serious | thousands of times a day |
| **Diane** (the reviewer) | a big model: Claude Opus 5.5 (`[models.supervisor]`) | looks again at what matters, tells each episode, reviews each camera every few hours and rewrites its policy, answers the chat | hundreds of times a day |
| **the operator agent** | a coding agent with a shell on Diane's machine: Claude Code (or another such agent) | installs, sets up, tunes, mends and upgrades Diane; talks with the owner at the console | every day at first, then when something changes |

Why the third one: Diane tunes each camera's filter herself, but she cannot install herself, read her own log,
choose her models, add a camera to Sara, mend her code, or judge whether her rules still serve the owner. Without
an operator agent, setting her up and adjusting her is in practice not possible; once she runs well, it is
needed less and less.

## What only the owner does

- **Decides**: what to watch, which models and what budget, which channels and languages, who may talk to Diane,
  whether Diane may change Sara's motion regions (`sara_changes`).
- **Signs in and pays**: the model provider's console or subscription, in the owner's own terminal. A login code
  or a key never goes through a chat with an agent.
- **On the phone**: makes the Telegram bot with @BotFather and pastes its token into the file the agent prepared
  (`~/.config/diane/telegram.token`, chmod 600, opened in an editor); writes to the bot once; adds it to groups;
  turns its privacy mode off if people should call it by name without @.

## Installing

[INSTALL.md](INSTALL.md) is the checklist. In order:

1. Read the README, INSTALL.md and [LANGUAGES.md](LANGUAGES.md).
2. Sara: each camera to watch runs with `--events` and `--recent`. Ask before restarting a camera; never one the
   owner names as streaming or untouchable (it goes into `never_touch`).
3. Install Diane (and `venv-detect` when there is a GPU or the owner wants voice); run the tests
   (`venv/bin/python -m pytest -q tests`).
4. Ask the owner about the site, in their words, and write `[site]`: `about`, `language`, `quiet_hours`,
   `never_touch`.
5. Models: count a day of Sara's events, estimate what each choice would cost, let the owner choose; the owner
   signs in.
6. Telegram: prepare the token file, let the owner fill it, `diane.py telegram-setup` (ids are saved without being
   shown), channels with their languages and skip rules, the people list from the owner's word.
7. `diane.py run --dry` for an hour, then live, then the service.

## The first weeks

- Every morning: `diane.py morning`, the day's page (`data/reports/DAY.html`), `diane.py status` (spend, and the
  subscription's state), the log for errors.
- Ask the owner what Diane got wrong; record their words as notes (`diane.py note`) or labels (`diane.py label`),
  or let them correct Diane in the chat.
- Follow the reviewer's policy changes (`diane.py policy CAMERA`, the ledger's `changes`); `diane.py review
  CAMERA` after a large change at a camera.
- Move a role to another model only after `tools/try_triage.py` on the site's own past events.
- Keep a site log in `data/operator.md` (not in git): each decision with the owner's words and the date, what was
  tried and what it showed, what is open. A new session starts by reading it.

## Later

Diane's reviewer keeps the cameras tuned. The operator agent comes back for a new or moved camera, an upgrade of
Diane or Sara, a model or budget change, a fault in the log, a new person or group, or a question about how Diane
works.

## Rules

- **Secrets**: tokens, keys, chat and user ids, camera addresses, licence plates and the people list's names are
  never printed, written into notes or commits, or sent anywhere. Save an id into its file without showing it;
  report counts and shapes, not contents.
- **Nothing of the site in git**: settings, policy, notes, people, ledger and media stay in `data/` and
  `~/.config/diane/` ([what stays on your machine](INSTALL.md#what-stays-on-your-machine)).
- **Cameras**: change or restart one only by its id, never one in `never_touch`.
- **Tests never touch the site**: point `DIANE_DATA` and `DIANE_CONFIG` at a scratch folder.
- **The owner's word first** for what costs money or reaches people: a bigger budget, a new channel, a message
  to a group, a change to the people list.
- Say plainly what was tried and what was not.
