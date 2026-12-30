"""Where Diane keeps things, and its settings.

Everything has a generic default here, so a fresh install runs as it is. What belongs to one site (what the site is
and what its owner wants watched, its severity guide, its animals, the cameras never to touch, which models to use,
where messages go) lives in the site's settings file, `diane.toml` in Diane's data folder (or DIANE_CONFIG).
`examples/diane.example.toml` shows every setting.

Diane's data folder holds everything Diane and its session write, the settings file too (the session tunes it):
~/.local/share/diane on Linux (XDG_DATA_HOME), ~/Library/Application Support/diane on macOS, %LOCALAPPDATA%\\diane
on Windows. Secrets (tokens, chat ids, the people list) stay apart, in ~/.config/diane, which the session never
reads. DIANE_DATA names a folder of one's own for both.
"""
from __future__ import annotations

import json
import logging
import os
import time
import shutil
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

HOME = Path(__file__).resolve().parents[2]      # the checkout (src/diane/ is the code): venv-detect, tools


def data_dir() -> Path:
    """Diane's data folder of this user (above)."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "diane"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "diane"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "diane"
    return Path.home() / ".local" / "share" / "diane"


DATA = Path(os.environ["DIANE_DATA"]) if os.environ.get("DIANE_DATA") else data_dir()


def session_default() -> Path:
    """The session's folder where none is set: session/ in the data folder."""
    return data_dir() / "session"


HOLD_TRIES, HOLD_PAUSE_S = 6, 0.1      # how long a lock is asked for: see hold()


def secrets_dir() -> Path:
    """~/.config/diane: tokens, chat ids, the people list, and the copies of Sara's cameras.ini Diane keeps before it
    changes it (they hold camera passwords). Apart from DATA on purpose: an operator agent reads DATA, never this."""
    return Path.home() / ".config" / "diane"


def hold(name: str):
    """A lock file in the data folder, held for as long as the caller runs (`diane run`: run.lock, the session's
    host: session.lock): the open file, or None while another process holds it.
    Asked for half a second before it gives up: a reader that asks whether Diane runs (`diane status --json`,
    `diane mcp`) holds the lock for an instant on macOS and Windows, and that is not a running Diane."""
    DATA.mkdir(parents=True, exist_ok=True)
    f = open(DATA / name, "a+")
    for left in range(HOLD_TRIES - 1, -1, -1):
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if left:
                time.sleep(HOLD_PAUSE_S)
    f.close()
    return None

log = logging.getLogger("diane")

# A language is named by its code (ISO 639-1) everywhere in the settings; the models get its English name.
LANG_NAMES = {"en": "English", "ko": "Korean", "fr": "French", "de": "German", "es": "Spanish", "it": "Italian",
              "ja": "Japanese", "zh": "Chinese", "nl": "Dutch", "pt": "Portuguese", "pl": "Polish", "sv": "Swedish",
              "da": "Danish", "no": "Norwegian", "fi": "Finnish", "cs": "Czech", "el": "Greek", "ro": "Romanian",
              "hu": "Hungarian", "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian", "ar": "Arabic", "he": "Hebrew",
              "hi": "Hindi", "th": "Thai", "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay", "ca": "Catalan"}


def _sara_default() -> str:
    """The sara command: on PATH, else where Sara's install page puts it (~/sara; on Windows its sara.bat)."""
    return shutil.which("sara") or str(Path.home() / "sara" / ("sara.bat" if os.name == "nt" else "sara"))


_PATHS: dict = {}


def _sara_paths(command: str) -> dict:
    """What `sara paths --json` says (asked once per command), {} where it says nothing."""
    if command not in _PATHS:
        import subprocess
        try:
            p = subprocess.run([command, "paths", "--json"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=60)
            got = json.loads(p.stdout) if p.returncode == 0 else {}
        except (OSError, ValueError, subprocess.SubprocessError):
            got = {}
        _PATHS[command] = got if isinstance(got, dict) and got.get("ok") else {}
    return _PATHS[command]


def venv_python(venv: Path) -> Path:
    """A venv's Python: bin/python, or Scripts\\python.exe on Windows."""
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


@dataclass
class Settings:
    # [site]: what this site is; the owner's words, read by every model
    site_about: str = ""                    # the site and what the owner wants watched; empty: a generic watch
    persona: str = ""                       # how Diane speaks to people; empty: policy.GENERIC_PERSONA
    language: str = "en"                    # the site's language (a code: en, ko, fr, de, ...): what people read is
                                            # written in it (labels, reports, messages); docs/LANGUAGES.md
    severity: str = ""                      # the site's severity guide; empty: policy.GENERIC_SEVERITY
    vocab: list[str] = field(default_factory=list)        # words the open model looks for besides the generic ones
    never_touch: list[str] = field(default_factory=list)  # cameras Diane never changes or restarts
    quiet_hours: str = "23:00-07:00"        # only what is urgent is told at once in these hours
    site_tools: str = ""                    # the folder of this site's own tools (src/diane/sitetools.py); empty:
                                            # DATA/site
    # [models]: one table per role (docs/OPERATOR.md): the observer (first look) and the operator (Diane: second
    # look, episodes, reviews, chat); provider anthropic (default), claude-code or openai (any OpenAI-compatible)
    observer: dict = field(default_factory=lambda: {"provider": "anthropic", "model": "claude-haiku-5-5",
                                                    "effort": "low"})
    operator: dict = field(default_factory=lambda: {"provider": "anthropic", "model": "claude-opus-5-5",
                                                    "effort": "medium", "fallbacks": True})
    chat_model: dict = field(default_factory=dict)     # [models.chat]; empty: the operator's
    # [budget]
    budget_usd_per_day: float = 5.0         # both models together; over it Diane only counts
    operator_share: float = 0.7             # the operator stops at this part of the day's budget; the observer goes on
    # [operator]
    review_every_hours: float = 8.0         # the operator's regular look at each camera
    review_min_events: int = 5              # a camera with fewer first looks since its last review is skipped
    verify_min_severity: int = 2            # first-look severity from which the operator looks again
    verify_per_camera_per_hour: int = 4
    verify_per_hour: int = 8                # all cameras together
    decision_stands_min: float = 30.0       # a second look's "matters little" holds this long for the same pet there
    verify_min_confidence: float = 0.6      # below it a severity-2 first look is verified only with local evidence
    sara_changes: str = "propose"           # direct: the operator edits Sara's motion regions and restarts the
                                            # camera; propose: it only reports what it would change
    sara_change_min_hours: float = 6.0      # at most one Sara change per camera in this time
    # [watch]
    cameras: list[str] = field(default_factory=list)  # empty: every camera that writes event files
    skip: list[str] = field(default_factory=list)     # cameras whose events are never looked at (over cameras)
    workers: int = 8                        # looks at the same time; most of one is waiting for the observer's answer,
                                            # and the local models take one request at a time
    settle_seconds: float = 3.0             # wait this long after an event for its neighbours, to look at them as one
    early_look_seconds: float = 0.0         # look at a motion event this long after it began instead of waiting for
                                            # its end (Sara ends one 5 s after the last motion); 0: at its end only
    early_look_cameras: list[str] = field(default_factory=list)   # the cameras that get it (empty: every watched one)
    glance_seconds: float = 0.0             # with an early look: the local models alone look this long after the begin,
                                            # and when they have something the observer is asked at once; 0: off
    night_lamps: list[str] = field(default_factory=list)    # cameras where a strong light that comes into a dark
                                            # picture is looked at the moment it shows (Diane.lamp_watch)
    verdict_at_once: bool = False           # act on the observer's judgement while its reason is still being written
    ground: dict = field(default_factory=dict)       # [watch.ground]: camera -> the ground just inside an entrance
                                            # that Diane watches herself (src/diane/ground.py): its corners by kind
    camera_gone_after_s: float = 300.0      # a watched camera without a picture this long is told to the operator (0: off)
    # [vision]: the free local object models (tools/vision_server.py in venv-detect)
    vision: bool = True                     # off, or venv-detect missing: the models judge from pictures alone
    vision_python: str = ""                 # empty: venv-detect's Python beside this file
    vision_device: str = "auto"             # auto (the first GPU, else the CPU), cpu, 0, 1, ...
    vision_conf: float = 0.20
    side_by_side: bool = False              # a look's pictures, clip and trackers at the same time, on two servers
    at_a_time: int = 1                      # pictures of a clip that go to the GPU together (8: about half the time)
    general_model: str = "yolo26x.pt"       # tracks COCO's 80 classes
    open_model: str = "yoloe-26x-seg.pt"    # open vocabulary: tracks the words of each camera
    site_model: str = ""                    # an optional detector trained for this site, run on the full still
    site_model_about: str = ""              # what it knows, for the operator ("COCO plus fox, badger, ...")
    # [vision.models.NAME]: a detector of your own for the full stills of some cameras: {"path", "about",
    # "cameras": [...]}; a camera none of them names gets site_model, else the general one
    still_models: dict = field(default_factory=dict)
    # [sara]
    sara_command: str = field(default_factory=_sara_default)
    sara_ini: str = ""                      # empty: the cameras.ini Sara reads (ini_path below)
    sara_recent_minutes: float = 10.0       # what Sara's memory holds (its --recent), for clips of the last minutes
    # [media]: what is kept to show an event
    keep_pictures_days: int = 30            # every first look's pictures (sheets, stills, tracks)
    keep_media_days: int = 365              # each real episode's picture and clips (DATA/media)
    keep_media_days_by_camera: dict = field(default_factory=dict)   # {camera: days} where it is another time
    keep_false_clips: bool = False          # keep the tracking clip of a first look that found nothing real
    timelapse_from_s: float = 180.0         # an episode at least this long gets a timelapse
    timelapse_seconds: float = 30.0         # how long the timelapse plays
    # [notify]: the owner's channels (src/diane/notify.py); none: messages go only to DATA/alerts.jsonl
    notify: dict = field(default_factory=dict)
    # [chat]: Diane answers in its Telegram chats (src/diane/chat.py)
    chat: bool = False
    chat_channel: str = ""                  # the Telegram channel whose bot listens; empty: the first one
    chat_owners: list[str] = field(default_factory=list)  # Telegram user ids who may correct Diane from the chat
    chat_owners_file: str = ""              # the same, one id a line (kept out of the settings file)
    chat_people_file: str = ""              # the people Diane may meet in its chats (JSON, kept out of the
                                            # settings file): {handle: {"name", "role", "telegram": {"chat_id",
                                            # "alias"}}}; they are named to the model when they write, and may ask
                                            # in a private chat (only owners correct)
    chat_names: list[str] = field(default_factory=lambda: ["Diane"])  # in a group, a message starting with one
                                            # of these is for Diane (besides @its_bot, a reply to it, a /command)
    chat_usd_per_day: float = 1.0           # the chat's own model budget
    chat_group_replies: bool = False        # in a group, answer as a reply to the question (quoting it); false: a
                                            # new message (a small group reads it better)
    chat_history: int = 6                   # the earlier exchanges of a chat it keeps in mind
    voice: str = "local"                    # voice messages: local (Whisper in the vision server), openai (any
                                            # OpenAI-compatible /audio/transcriptions), none
    voice_model: str = "large-v3-turbo"     # local: a faster-whisper model; openai: e.g. whisper-1
    voice_language: str = ""                # empty: detected (the site's language when unsure)
    voice_base_url: str = "https://api.openai.com/v1"
    voice_api_key_env: str = "OPENAI_API_KEY"
    # [speech]: words said aloud (src/diane/speak.py, `diane speak`), on the owner's orders alone
    speech_voices: dict = field(default_factory=dict)     # {language: a Piper voice}, {"en": "en_GB-cori-high"}; none: silent
    speech_python: str = ""                 # empty: venv-speech's Python beside the checkout's venv
    speech_command: list[str] = field(default_factory=list)     # another speech program instead of Piper: it reads the
                                            # words on standard input and writes {file}; {voice} {language} are filled in
    speech_per_hour: int = 20               # sentences through one loudspeaker within an hour, at most
    speakers: dict = field(default_factory=dict)          # [speech.speakers.NAME]: {"camera": ID} (`sara speak`),
                                            # {"computer": true} (this one's) or {"command": [..., "{file}"]}, "about" (where it is heard), "language"
    # [listen]: Diane is asked aloud (src/diane/listen.py); off until a microphone is named
    listen_cameras: list[str] = field(default_factory=list)     # the cameras whose microphones are heard (`sara listen`)
    listen_computer: bool | str = False     # this computer's own microphone too: true, or another one by its name
    listen_answer: list[str] = field(default_factory=lambda: ["here"])  # where an answer goes, one or several: "here" (the
                                            # camera or the computer that heard it, where it can speak), a name of [speech.speakers], a name
                                            # of [[notify.channels]] (in writing), "console" (the service's log)
    mics: dict = field(default_factory=dict)              # [listen.mics.NAME]: a microphone with words of its own: {"camera":
                                            # ID}, {"computer": true} or {"command": [...]} (plain samples: 16-bit, mono, 16000 a second),
                                            # "answer", "about" (which room), "language" (empty: detected)
    listen_names: list[str] = field(default_factory=lambda: ["Diane", "Diana", "Dian", "다이안", "다이앤", "디안"])
                                            # what she is called, in every way the speech model may write it
    listen_words: list[str] = field(default_factory=list)       # names and words that are said there, as a hint for the
                                            # speech model: people, pets, places
    listen_talk_s: float = 10.0             # so long after an answer the talk goes on without her name (0: her name each time)
    listen_per_hour: int = 30               # questions of one microphone answered within an hour, at most
    listen_model: str = "large-v3-turbo"    # a faster-whisper model (small: for a computer without a graphics card)
    listen_device: str = ""                 # empty: [vision] device
    # Diane's session (src/diane/session.py): one lasting Claude Code session that takes the second looks and the chat
    session: bool = False                   # off: the one-shot questions only
    session_folder: str = field(default_factory=lambda: str(session_default()))   # its CLAUDE.md, journal, Claude Code settings and the
                                            # host's files in run/ (never inside the repository)
    session_command: str | list[str] = "claude"   # Claude Code; a list for a command with its own arguments
    session_model: str = "claude-opus-5-5"
    session_effort: str = "high"
    session_routes: list[str] = field(default_factory=lambda: ["second_looks", "chat"])   # what goes to it
    session_answer_s: float = 240.0         # a second look not decided by then is asked as a one-shot question
    session_urgent_answer_s: float = 90.0   # the same for a first look of severity 3 (never longer than the above)
    session_chat_answer_s: float = 300.0    # a chat message handed to the operator and not answered by then: the chat model
    session_listen: bool = False            # the operator listens with `diane wait` (items kept in DATA/items)
    session_compact_at: int = 200_000       # context tokens past which /compact is sent (at most every 45 min)
    session_developer: str = ""             # who reads the session's outbox on this machine (Diane's developer:
                                            # `diane dev` keeps a file there); empty: a GitHub issue is the way
    # The operator as an outside agent (src/diane/wake.py, docs/WAKE.md): what would go to the session goes, one JSON
    # object per item, to this command instead; the agent answers with the same commands
    session_wake: str | list[str] = ""      # the wake command; empty: no outside agent (the hosted session, if on)
    session_wake_timeout_s: float = 30.0    # a wake still running after this long is ended (and logged)
    session_wake_min_severity: int = 2      # an episode is told to the agent from this severity (or when urgent)

    @property
    def language_name(self) -> str:
        return LANG_NAMES.get(self.language, self.language)

    @property
    def lang(self) -> str:
        """The language of Diane's own words (reports, messages): the site's when Diane has words in it (shipped, or
        translated once and kept), else English."""
        from . import words
        return self.language if words.has(self.language) else "en"

    @property
    def ini_path(self) -> str:
        """sara_ini, else the cameras.ini Sara reads (`sara paths --json`), else, with a Sara before 2026-12-19
        that has no `paths`, the one in Sara's folder: beside ./sara, or the folder that holds the venv when the
        command is the venv's (venv/bin/sara, venv\\Scripts\\sara.exe, a ~/.local/bin/sara that links it)."""
        if self.sara_ini:
            return self.sara_ini
        told = _sara_paths(self.sara_command).get("config")
        if told:
            return told
        where = Path(self.sara_command).expanduser().resolve().parent
        if (where.parent / "pyvenv.cfg").is_file():
            where = where.parent.parent
        return str(where / "cameras.ini")

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        p = Path(path or os.environ.get("DIANE_CONFIG") or DATA / "diane.toml")
        s = cls()
        if not p.exists():
            return s
        try:
            raw = _renamed(tomllib.loads(Path(p).read_text(encoding="utf-8-sig")))    # a BOM: PowerShell 5's utf8
        except tomllib.TOMLDecodeError as e:
            raise SettingsError(f"{p} is not valid TOML: {e}. Mend that line (the copy beside it, if a command made "
                                f"one, is the file as it was).") from None
        known = {f.name for f in fields(cls)}
        chat_raw = None
        for section, values in raw.items():
            if not isinstance(values, dict):
                log.warning("settings: %s outside a [section] is not read", section)
                continue
            if section == "notify":
                s.notify = values
                continue
            for key, value in values.items():
                if section == "models" and key in ("observer", "operator", "chat") and isinstance(value, dict):
                    if key == "chat":
                        chat_raw = value
                        continue
                    default = getattr(s, key)
                    setattr(s, key, _over(default, value))
                    continue
                name = SECTIONS.get(section, {}).get(key)
                if name is None or name not in known:
                    log.warning("settings: [%s] %s is not a setting (left out)", section, key)
                    continue
                setattr(s, name, value)
        if (s.session_wake or s.session_listen) and "routes" not in (raw.get("session") or {}):
            s.session_routes = [*s.session_routes, "episodes"]     # an outside agent hears of episodes too
        if chat_raw is not None:                    # over the operator's, whichever came first in the file
            s.chat_model = _over(s.operator, chat_raw)
        for name in ("sara_command", "sara_ini", "vision_python", "site_model", "chat_owners_file",
                     "chat_people_file", "site_tools", "speech_python"):
            v = getattr(s, name)
            if v:
                setattr(s, name, str(Path(v).expanduser()))
        s.still_models = _still_models(s.still_models)
        s.ground = _ground(s.ground)
        s.keep_media_days_by_camera = _days_by_camera(s.keep_media_days_by_camera)
        s.speakers = _speakers(s.speakers)
        s.mics = _mics(s.mics, s.listen_cameras, s.listen_answer, s.speakers,
                       [str(c.get("name")) for c in (s.notify or {}).get("channels") or [] if isinstance(c, dict)],
                       s.listen_computer)
        s.listen_names = [str(n).strip() for n in s.listen_names if str(n).strip()] if isinstance(s.listen_names, list) else []
        s.listen_words = [str(n).strip() for n in s.listen_words if str(n).strip()] if isinstance(s.listen_words, list) else []
        if s.mics and not s.listen_names:
            log.warning("settings: [listen] names is empty: nothing would be for her (no microphone is heard)")
            s.mics = {}
        s.speech_voices = {str(k): str(v) for k, v in s.speech_voices.items()} if isinstance(s.speech_voices, dict) else {}
        return s

    def still_model(self, cam: str | None) -> tuple[str, str]:
        """The detector that sees a camera's full still, as (the vision server's name for it, what it is in words
        for the models that read its findings): the model of [vision.models.NAME] that names the camera, else
        site_model, else the general one."""
        for name, m in self.still_models.items():
            if cam in m["cameras"]:
                return name, f"this camera's own model ({m['about'] or 'trained for this site'})"
        if self.site_model:
            return "site", f"site model ({self.site_model_about or 'trained for this site'})"
        return "general", "YOLO26x (COCO)"

    def watches(self, cam: str | None) -> bool:
        """Whether a camera's events are looked at: [watch] cameras (empty: all) without [watch] skip, which wins
        where both name one. `never_touch` only keeps Diane from changing or restarting a camera."""
        return bool(cam) and cam not in self.skip and (not self.cameras or cam in self.cameras)

    def watching(self) -> str:
        """The watched cameras in words, for logs and `diane status`."""
        if self.cameras:
            return ", ".join(c for c in self.cameras if c not in self.skip) or "none"
        return "all cameras" + (f" but {', '.join(self.skip)}" if self.skip else "")

    @property
    def chat_role(self) -> dict:
        return self.chat_model or self.operator

    def owners(self) -> set[str]:
        """The Telegram user ids who may correct Diane from a chat."""
        ids = {str(x).strip() for x in self.chat_owners if str(x).strip()}
        if self.chat_owners_file:
            try:
                ids |= {ln.strip() for ln in Path(self.chat_owners_file).read_text(encoding="utf-8-sig").splitlines()
                        if ln.strip() and not ln.startswith("#")}
            except OSError as e:
                log.warning("settings: cannot read [chat] owners_file: %s", e.strerror or e)
        return ids


_people: dict = {}


def people() -> dict[str, dict]:
    """[chat] people_file as {Telegram user id: {"handle", "name", "role", "alias", "language"}} (read again when it
    changes). A person's language (a code, optional) is the one Diane uses in their private chat."""
    f = current().chat_people_file
    if not f:
        return {}
    try:
        mtime = Path(f).stat().st_mtime
        if _people.get("mtime") != mtime:
            raw = json.loads(Path(f).read_text(encoding="utf-8-sig"))
            out = {}
            for handle, p in (raw or {}).items():
                tg = (p or {}).get("telegram") or {}
                uid = str(tg.get("chat_id") or p.get("telegram_id") or "").strip()
                if uid:
                    out[uid] = {"handle": handle, "name": p.get("name") or handle, "role": p.get("role") or "",
                                "alias": tg.get("alias") or "",
                                "language": str(p.get("language") or "").split("-")[0].lower()}
            _people.update(mtime=mtime, data=out)
    except (OSError, ValueError, AttributeError) as e:
        log.warning("settings: cannot read [chat] people_file: %s", getattr(e, "strerror", None) or e)
        return _people.get("data", {})
    return _people["data"]


# Names before 2026-12-17 (the observer was "triage", the operator "supervisor") and 12-18 (Diane's session was her
# "mind", in tmux): still read, with a word in the log.
_OLD_SECTIONS = {"supervisor": "operator", "mind": "session"}
_OLD_KEYS = {("models", "triage"): "observer", ("models", "supervisor"): "operator",
             ("budget", "supervisor_share"): "operator_share"}
_GONE_KEYS = {("session", "session"): "the session has no tmux session's name now",
              ("session", "remote_control"): "the session runs without Remote Control now"}


def _renamed(raw: dict) -> dict:
    """The settings file with old names read as the new ones; a new name in the same file wins."""
    out: dict = {}
    for section, values in raw.items():
        new = _OLD_SECTIONS.get(section, section)
        if new != section:
            log.warning("settings: [%s] is now [%s] (read as such)", section, new)
        if not isinstance(values, dict):
            out[new] = values
            continue
        dest = out.setdefault(new, {})
        if not isinstance(dest, dict):
            continue
        for key, value in values.items():
            if (new, key) in _GONE_KEYS:
                log.warning("settings: [%s] %s is no longer read: %s", new, key, _GONE_KEYS[(new, key)])
                continue
            name = _OLD_KEYS.get((new, key), key)
            if name != key:
                log.warning("settings: [%s] %s is now %s (read as such)", new, key, name)
            if name != key or new != section:
                dest.setdefault(name, value)
            else:
                dest[name] = value
    return out


def _over(default: dict, value: dict) -> dict:
    """A [models.X] table over its default: the same provider, no model named: the owner's keys over the
    default's; otherwise the owner's alone."""
    same = value.get("provider", "anthropic") == default.get("provider") and "model" not in value
    return {**default, **value} if same else {"provider": "anthropic", **value}


def _still_models(raw) -> dict:
    """[vision.models.NAME] as {NAME: {"path", "about", "cameras"}}; what cannot be used is left out with a line."""
    out = {}
    for name, m in (raw.items() if isinstance(raw, dict) else ()):
        if name in ("site", "general", "open") or not isinstance(m, dict) or not m.get("path"):
            log.warning("settings: [vision.models.%s] needs a name of its own (not site, general, open) and a path "
                        "(left out)", name)
            continue
        cams = m.get("cameras") or []
        path = Path(str(m["path"])).expanduser()
        if len(path.parts) > 1 and not path.exists():       # a bare name is one Ultralytics downloads
            log.warning("settings: [vision.models.%s] path %s is not there (left out: its cameras get the model "
                        "of the others)", name, path)
            continue
        out[str(name)] = {"path": str(path), "about": str(m.get("about") or ""),
                          "cameras": [str(c) for c in (cams if isinstance(cams, list) else [cams])]}
    return out


def _computer(value) -> bool | str:
    """`computer`: this computer's default device (true), another one by its name, or none (False)."""
    return value.strip() if isinstance(value, str) else value is True


def sound_way(m: dict) -> str:
    """Which microphone or loudspeaker this is, in words."""
    here = m.get("computer")
    return f"camera {m['camera']}" if m.get("camera") else m["command"][0] if m.get("command") else \
        "this computer's" + (f": {here}" if isinstance(here, str) else "")


def _speakers(raw) -> dict:
    """[speech.speakers.NAME] as {NAME: {"camera", "computer" or "command", "about", "language"}}; what has no way for a sound, or
    two, is left out with a line."""
    out = {}
    for name, m in (raw.items() if isinstance(raw, dict) else ()):
        m = m if isinstance(m, dict) else {}
        camera, command, computer = m.get("camera"), m.get("command"), _computer(m.get("computer"))
        plays = isinstance(command, list) and command and any("{file}" in str(part) for part in command)
        if sum(map(bool, (camera, command, computer))) != 1 or (command and not plays):
            log.warning("settings: [speech.speakers.%s] needs one of camera = ID, computer = true or command = [\"program\", "
                        "\"{file}\"] (left out)", name)
            continue
        out[str(name)] = {"about": str(m.get("about") or ""), "language": str(m.get("language") or ""),
                          **({"camera": str(camera)} if camera else {"computer": computer} if computer
                             else {"command": [str(part) for part in command]})}
    return out


def _mics(raw, cameras, answer, speakers: dict, channels: list[str], computer=False) -> dict:
    """The microphones as {NAME: {"camera", "computer" or "command", "answer": [...], "about", "language", "orders"}}: those of [listen]
    cameras by their ids, this computer's own ([listen] computer), and [listen.mics.NAME]. "here" becomes the loudspeaker of
    the microphone's camera, or this computer's (added to the speakers where none is named for it). One without a sound, with two, or whose answers would go nowhere is left out with a line."""
    out, raw = {}, dict(raw) if isinstance(raw, dict) else {}
    own = {m.get("camera") for m in raw.values() if isinstance(m, dict)}
    for cam in [cameras] if isinstance(cameras, str) else cameras or []:
        if cam not in own:
            raw.setdefault(str(cam), {"camera": str(cam)})
    if _computer(computer) and not any(isinstance(m, dict) and _computer(m.get("computer")) for m in raw.values()):
        raw.setdefault("computer", {"computer": computer})
    for name, m in raw.items():
        m = m if isinstance(m, dict) else {}
        camera, command, here = m.get("camera"), m.get("command"), _computer(m.get("computer"))
        if sum(map(bool, (camera, command, here))) != 1 or (command and not isinstance(command, list)):
            log.warning("settings: [listen.mics.%s] needs one of camera = ID, computer = true or command = [\"program\", ...] "
                        "(left out)", name)
            continue
        to, about, ways = m.get("answer", answer), str(m.get("about") or ""), []
        for way in [to] if isinstance(to, str) else to or []:
            if way == "here" and (camera or here):
                way = next((n for n, sp in speakers.items() if (sp.get("camera") == camera if camera else sp.get("computer"))), None)
                if way is None:
                    way = str(name) if name not in speakers else f"{name}-{'camera' if camera else 'computer'}"
                    speakers[way] = {**({"camera": str(camera)} if camera else {"computer": True}), "about": about,
                                     "language": str(m.get("language") or "")}
            if way in speakers or way in channels or way == "console":
                ways += [way] if way not in ways else []
            else:
                log.warning("settings: [listen] the answers of %s cannot go to %r: no name of [speech.speakers] or of "
                            "[[notify.channels]], nor here (a camera's or this computer's) or console", name, way)
        if not ways:
            log.warning("settings: [listen] %s has nowhere to answer: it is not heard", name)
            continue
        orders = " ".join(m["orders"].split()) if isinstance(m.get("orders"), str) else ""
        if m.get("orders") and not orders:
            log.warning("settings: [listen.mics.%s] orders is a sentence: what may be ordered there aloud (no order is taken)", name)
        out[str(name)] = {"answer": ways, "about": about, "language": str(m.get("language") or ""), **({"orders": orders} if orders else {}),
                          **({"camera": str(camera)} if camera else {"computer": here} if here
                             else {"command": [str(part) for part in command]})}
    return out


def _days_by_camera(raw) -> dict:
    """[media] keep_media_days_by_camera as {camera: days}; what is no number of days is left out with a line, and
    that camera's media are kept as long as the others' (0: never deleted, as with keep_media_days)."""
    out = {}
    for cam, days in (raw.items() if isinstance(raw, dict) else [(None, raw)] if raw else ()):
        if cam is None or isinstance(days, bool) or not isinstance(days, (int, float)) or days < 0:
            log.warning("settings: [media] keep_media_days_by_camera%s is not a number of days (left out: kept as "
                        "long as keep_media_days says)", f" {cam}" if cam is not None else "")
            continue
        out[str(cam)] = days
    return out


def _ground(raw) -> dict:
    """[watch.ground] as {camera: {"person": [(x, y), ...], "vehicle": [...]}} (one stretch for both, or one for
    each); what is no stretch of ground is left out with a line."""
    from .ground import grounds
    out = {}
    for cam, value in (raw.items() if isinstance(raw, dict) else ()):
        try:
            out[str(cam)] = grounds(value)
        except (ValueError, TypeError) as e:
            log.warning("settings: [watch.ground] %s is not read (left out): %s", cam, e)
    return out


# The settings file's sections and their keys -> the field above.
SECTIONS = {
    "site": {"about": "site_about", "language": "language", "severity": "severity", "vocab": "vocab",
             "never_touch": "never_touch", "quiet_hours": "quiet_hours", "persona": "persona",
             "tools": "site_tools"},
    "budget": {"usd_per_day": "budget_usd_per_day", "operator_share": "operator_share"},
    "operator": {k: k for k in ("review_every_hours", "review_min_events", "verify_min_severity",
                                  "verify_per_camera_per_hour", "verify_per_hour", "verify_min_confidence",
                                  "decision_stands_min", "sara_changes", "sara_change_min_hours")},
    "watch": {k: k for k in ("cameras", "skip", "workers", "settle_seconds", "early_look_seconds",
                             "early_look_cameras", "glance_seconds", "night_lamps", "verdict_at_once", "ground", "camera_gone_after_s")},
    "vision": {"enabled": "vision", "python": "vision_python", "device": "vision_device", "conf": "vision_conf",
               "side_by_side": "side_by_side", "at_a_time": "at_a_time",
               "general_model": "general_model", "open_model": "open_model", "site_model": "site_model",
               "site_model_about": "site_model_about", "models": "still_models"},
    "sara": {"command": "sara_command", "ini": "sara_ini", "recent_minutes": "sara_recent_minutes"},
    "media": {k: k for k in ("keep_pictures_days", "keep_media_days", "keep_media_days_by_camera",
                             "keep_false_clips", "timelapse_from_s", "timelapse_seconds")},
    "chat": {"enabled": "chat", "channel": "chat_channel", "owners": "chat_owners", "owners_file": "chat_owners_file",
             "names": "chat_names", "people_file": "chat_people_file", "usd_per_day": "chat_usd_per_day", "history": "chat_history", "voice": "voice",
             "group_replies": "chat_group_replies",
             "voice_model": "voice_model", "voice_language": "voice_language", "voice_base_url": "voice_base_url",
             "voice_api_key_env": "voice_api_key_env"},
    "speech": {"voices": "speech_voices", "python": "speech_python", "command": "speech_command",
               "per_hour": "speech_per_hour", "speakers": "speakers"},
    "listen": {"cameras": "listen_cameras", "computer": "listen_computer", "answer": "listen_answer",
               "names": "listen_names", "words": "listen_words", "talk_seconds": "listen_talk_s",
               "per_hour": "listen_per_hour", "model": "listen_model", "device": "listen_device", "mics": "mics"},
    "session": {"enabled": "session", "folder": "session_folder", "command": "session_command",
                "model": "session_model", "effort": "session_effort", "routes": "session_routes",
                "answer_seconds": "session_answer_s", "urgent_answer_seconds": "session_urgent_answer_s",
                "chat_answer_seconds": "session_chat_answer_s", "listen": "session_listen",
                "compact_at": "session_compact_at",
                "developer": "session_developer", "wake": "session_wake",
                "wake_timeout": "session_wake_timeout_s", "wake_min_severity": "session_wake_min_severity"},
}

_current: list[Settings] = []


class SettingsError(ValueError):
    """The settings file cannot be read as TOML: the message names the file and the place."""


def current() -> Settings:
    """The settings Diane runs with (read once; `reload()` reads the file again)."""
    if not _current:
        _current.append(Settings.load())
    return _current[0]


def reload() -> Settings:
    _current[:] = [Settings.load()]
    return _current[0]


def never() -> set[str]:
    return set(current().never_touch)
