"""Where Diane keeps things, and its settings.

Everything has a generic default here, so a fresh install runs as it is. What belongs to one site (what the site is
and what its owner wants watched, its severity guide, its animals, the cameras never to touch, which models to use,
where messages go) lives in the owner's settings file, `data/diane.toml` (or DIANE_CONFIG), which is not in git.
`examples/diane.example.toml` shows every setting.
"""
from __future__ import annotations

import logging
import os
import shutil
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DIANE_DATA", HOME / "data"))

log = logging.getLogger("diane")

LANG_NAMES = {"en": "English", "ko": "Korean", "fr": "French", "de": "German", "es": "Spanish", "it": "Italian",
              "ja": "Japanese", "zh": "Chinese", "nl": "Dutch", "pt": "Portuguese"}


def _sara_default() -> str:
    return shutil.which("sara") or str(Path.home() / "sara" / "sara")


@dataclass
class Settings:
    # [site]: what this site is; the owner's words, read by every model
    site_about: str = ""                    # the site and what the owner wants watched; empty: a generic watch
    language: str = "en"                    # labels, reports and messages (a code: en, ko, fr, ...)
    severity: str = ""                      # the site's severity guide; empty: policy.GENERIC_SEVERITY
    vocab: list[str] = field(default_factory=list)        # words the open model looks for besides the generic ones
    never_touch: list[str] = field(default_factory=list)  # cameras Diane never changes or restarts
    quiet_hours: str = "23:00-07:00"        # only what is urgent is told at once in these hours
    # [models]: one table per role; provider anthropic (default) or openai (any OpenAI-compatible server)
    triage: dict = field(default_factory=lambda: {"provider": "anthropic", "model": "claude-haiku-5-5",
                                                  "effort": "low"})
    supervisor: dict = field(default_factory=lambda: {"provider": "anthropic", "model": "claude-opus-5-5",
                                                      "effort": "medium", "fallbacks": True})
    # [budget]
    budget_usd_per_day: float = 5.0         # both models together; over it Diane only counts
    supervisor_share: float = 0.7           # the big model stops at this part of the day's budget; the small goes on
    # [supervisor]
    review_every_hours: float = 8.0         # the big model's regular look at each camera
    review_min_events: int = 5              # a camera with fewer first looks since its last review is skipped
    verify_min_severity: int = 2            # first-look severity from which the big model looks again
    verify_per_camera_per_hour: int = 4
    verify_per_hour: int = 8                # all cameras together
    verify_min_confidence: float = 0.6      # below it a severity-2 first look is verified only with local evidence
    sara_changes: str = "propose"           # direct: the supervisor edits Sara's motion regions and restarts the
                                            # camera; propose: it only reports what it would change
    sara_change_min_hours: float = 6.0      # at most one Sara change per camera in this time
    # [watch]
    cameras: list[str] = field(default_factory=list)  # empty: every camera that writes event files
    workers: int = 4
    settle_seconds: float = 3.0             # wait this long after an event for its neighbours, to look at them as one
    # [vision]: the free local object models (tools/vision_server.py in venv-detect)
    vision: bool = True                     # off, or venv-detect missing: the models judge from pictures alone
    vision_python: str = ""                 # empty: venv-detect/bin/python beside this file
    vision_device: str = "auto"             # auto (the first GPU, else the CPU), cpu, 0, 1, ...
    vision_conf: float = 0.20
    general_model: str = "yolo26x.pt"       # tracks COCO's 80 classes
    open_model: str = "yoloe-26x-seg.pt"    # open vocabulary: tracks the words of each camera
    site_model: str = ""                    # an optional detector trained for this site, run on the full still
    site_model_about: str = ""              # what it knows, for the supervisor ("COCO plus fox, badger, ...")
    # [sara]
    sara_command: str = field(default_factory=_sara_default)
    sara_ini: str = ""                      # empty: cameras.ini beside the sara command
    # [media]: what is kept to show an event
    keep_pictures_days: int = 30            # every first look's pictures (sheets, stills, tracks)
    keep_media_days: int = 365              # each real episode's picture and clips (data/media)
    keep_false_clips: bool = False          # keep the tracking clip of a first look that found nothing real
    timelapse_from_s: float = 180.0         # an episode at least this long gets a timelapse
    timelapse_seconds: float = 30.0         # how long the timelapse plays
    # [notify]: the owner's channels (diane/notify.py); none: messages go only to data/alerts.jsonl
    notify: dict = field(default_factory=dict)

    @property
    def language_name(self) -> str:
        return LANG_NAMES.get(self.language, self.language)

    @property
    def lang(self) -> str:
        """The language of Diane's own words (reports, messages): those it has, else English."""
        return self.language if self.language in ("en", "ko") else "en"

    @property
    def ini_path(self) -> str:
        return self.sara_ini or str(Path(self.sara_command).expanduser().resolve().parent / "cameras.ini")

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        p = Path(path or os.environ.get("DIANE_CONFIG") or DATA / "diane.toml")
        s = cls()
        if not p.exists():
            return s
        with open(p, "rb") as f:
            raw = tomllib.load(f)
        known = {f.name for f in fields(cls)}
        for section, values in raw.items():
            if not isinstance(values, dict):
                log.warning("settings: %s outside a [section] is not read", section)
                continue
            if section == "notify":
                s.notify = values
                continue
            for key, value in values.items():
                if section == "models" and key in ("triage", "supervisor") and isinstance(value, dict):
                    default = getattr(s, key)
                    # the same provider: the owner's keys over the default's; another provider: the owner's alone
                    same = value.get("provider", "anthropic") == default["provider"] and "model" not in value
                    setattr(s, key, {**default, **value} if same else {"provider": "anthropic", **value})
                    continue
                name = SECTIONS.get(section, {}).get(key)
                if name is None or name not in known:
                    log.warning("settings: [%s] %s is not a setting (left out)", section, key)
                    continue
                setattr(s, name, value)
        for name in ("sara_command", "sara_ini", "vision_python", "site_model"):
            v = getattr(s, name)
            if v:
                setattr(s, name, str(Path(v).expanduser()))
        return s


# The settings file's sections and their keys -> the field above.
SECTIONS = {
    "site": {"about": "site_about", "language": "language", "severity": "severity", "vocab": "vocab",
             "never_touch": "never_touch", "quiet_hours": "quiet_hours"},
    "budget": {"usd_per_day": "budget_usd_per_day", "supervisor_share": "supervisor_share"},
    "supervisor": {k: k for k in ("review_every_hours", "review_min_events", "verify_min_severity",
                                  "verify_per_camera_per_hour", "verify_per_hour", "verify_min_confidence",
                                  "sara_changes", "sara_change_min_hours")},
    "watch": {k: k for k in ("cameras", "workers", "settle_seconds")},
    "vision": {"enabled": "vision", "python": "vision_python", "device": "vision_device", "conf": "vision_conf",
               "general_model": "general_model", "open_model": "open_model", "site_model": "site_model",
               "site_model_about": "site_model_about"},
    "sara": {"command": "sara_command", "ini": "sara_ini"},
    "media": {k: k for k in ("keep_pictures_days", "keep_media_days", "keep_false_clips", "timelapse_from_s",
                             "timelapse_seconds")},
}

_current: list[Settings] = []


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
