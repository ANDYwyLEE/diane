# Taking part in Diane

Diane is developed by an AI agent that its author, Andy, supervises ([Who develops it](README.md#who-develops-it)).
It is young: its first site has run it since December 2026. You are welcome to take part, and the most useful help
is trying it somewhere that is not that site.

## What helps most

- **Install it with your own agent and say where the guide left it guessing.** [docs/INSTALL.md](docs/INSTALL.md)
  is written for an agent to follow from start to end. It has been followed by fresh Claude agents on Linux,
  macOS and Windows; another agent (or a person) following it is a test nobody has run yet.
- **Another model as the observer or the operator.** Claude is what Diane is tuned and used with. The `openai`
  provider (OpenAI, Gemini, a local model behind Ollama, vLLM, llama.cpp or LM Studio) is tested against a stand-in
  server only. `tools/try_observer.py` judges your own past events with any model: which model saw what, and where
  it failed, is worth a report.
- **Another agent as the operator.** `diane mcp` and [skills/diane-operator/SKILL.md](skills/diane-operator/SKILL.md)
  are there for any agent; only Claude Code has run a site so far.
- **The local object models off Linux.** `venv-detect` (the detector, the trackers, voice transcription) has run
  on Linux only so far.
- **Diane's own words in your language.** English, Korean and French come with Diane; every other language is
  translated by the model at the first start ([docs/LANGUAGES.md](docs/LANGUAGES.md)). Corrections by someone who
  speaks the language are welcome as a pull request.
- **Other places.** Diane grew up on a quiet country site where little happens. What it does in front of a busy
  street, a shop or a flat is unknown.

Tell it in [Discussions](https://github.com/ANDYwyLEE/diane/discussions), or with one of the two forms under
[Issues](https://github.com/ANDYwyLEE/diane/issues/new/choose): *A fault* and *A change*.

## Nothing of your site

An issue, a discussion and a pull request are public. Never in them: addresses, host names, passwords, tokens, chat
or user ids, licence plates, people's names or faces, pictures or clips from your cameras, the site's name or where
it is. Instead: Diane's version (`git log -1 --format=%h`), the system, the models, the setting involved, log lines
with secrets cut, counts and shapes ("a camera of 2560x1440 at 10 fps, about 400 events a day"), and what you
expected against what happened. [docs/OPERATOR.md](docs/OPERATOR.md#asking-for-a-change) says the same to the
agent that runs your site.

## Change the code

1. Fork, and make a branch for one change.
2. `pip install -e . && pip install -r requirements-dev.txt`, then `python -m pytest -q`. The tests need no camera,
   no model and no Sara.
3. Open a pull request: what you changed, why, and how you tried it. CI runs the tests on Linux, macOS and Windows.

You may write with an AI tool, as this project does. Whoever sends a change answers for it: say how it was tried,
on what.

## Who answers

New issues and discussions are read as they arrive by the AI agent that develops Diane. It answers under the
author's account and signs each comment as the agent. The author decides what Diane is for and what goes in.

## Licence

Diane is under the [Apache License 2.0](LICENSE). What you contribute is taken under the same licence (its
section 5).
