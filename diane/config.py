"""Where Diane keeps things, and the settings an owner may change (data/settings.json)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DIANE_DATA", HOME / "data"))
SARA = os.environ.get("DIANE_SARA", str(Path.home() / "sara" / "sara"))
SARA_INI = os.environ.get("DIANE_SARA_INI", str(Path(SARA).resolve().parent / "cameras.ini"))

# Cameras Diane never touches: cavanon streams to YouTube and is never started or restarted by a program.
NEVER = {"cavanon"}

# Prices per million tokens (input, output), first-party API, prompts up to 100K tokens.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


@dataclass
class Settings:
    triage_model: str = "claude-haiku-5-5"
    triage_effort: str = "low"
    supervisor_model: str = "claude-opus-5-5"
    supervisor_effort: str = "medium"
    budget_usd_per_day: float = 6.0         # both models together; over it Diane only counts (Ultra's $200 a month)
    opus_share: float = 0.7                 # the big model stops at this part of the day's budget; the small goes on
    review_every_hours: float = 8.0         # the supervisor's regular look at each camera (the first after
                                            # review_min_events verdicts)
    review_min_events: int = 5              # a camera with fewer triaged events since its last review is skipped
    verify_min_severity: int = 2            # triage severity from which the supervisor verifies
    verify_per_camera_per_hour: int = 4
    verify_per_hour: int = 8                # all cameras together
    verify_min_confidence: float = 0.6      # below it a severity-2 verdict is verified only with local evidence
    sara_changes: str = "direct"            # direct: the supervisor edits cameras.ini and restarts; propose: report only
    sara_change_min_hours: float = 6.0      # at most one Sara change per camera in this time
    workers: int = 4
    settle_seconds: float = 3.0             # wait this long after an event for its neighbours, to look at them as one
    keep_days: int = 30                     # pictures and ledger rows older than this are deleted
    cameras: list[str] = field(default_factory=list)  # empty: every camera that writes event files, but NEVER

    @classmethod
    def load(cls) -> "Settings":
        p = DATA / "settings.json"
        s = cls()
        if p.exists():
            for k, v in json.loads(p.read_text()).items():
                if hasattr(s, k):
                    setattr(s, k, v)
        return s

    def save(self) -> None:
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "settings.json").write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n")


def cost_usd(model: str, usage) -> float:
    """What a reply cost, from its usage (cache reads at a tenth, writes at 1.25 times the input price)."""
    pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
    inp = getattr(usage, "input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    cr = getattr(usage, "cache_read_input_tokens", 0) or 0
    cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (inp * pin + cr * pin * 0.1 + cw * pin * 1.25 + out * pout) / 1e6
