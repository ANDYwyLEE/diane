"""Diane's words in another language: the models write labels and reports in the site's language; a channel or a chat
in another language gets them translated by the observer's model (cheap and fast), its cost kept as "translate"."""
from __future__ import annotations

import logging

from pydantic import BaseModel

from . import config, llm

log = logging.getLogger("diane")

SYSTEM = """Translate each text into {language}. Keep as they are: camera ids (words with underscores), numbers, \
times, '#' numbers, '[...]' marks, '{...}' places (the name inside the braces too), '/commands' and line breaks. Keep the \
writer's voice and tone (a colleague writing in a team's chat: natural, warm, brief) and keep it as short. Return exactly as many \
texts as you were given, in the same order."""


# Languages written in the Latin alphabet: a translation into one of them holds no Hangul, kana or Chinese characters.
LATIN = {"en", "fr", "de", "es", "it", "pt", "nl", "sv", "da", "no", "nb", "fi", "pl", "cs", "sk", "tr", "ro", "hu",
         "ca", "hr", "sl", "et", "lv", "lt", "id", "ms", "vi"}


def _foreign_script(texts: list[str], language: str) -> bool:
    """Whether texts said to be in a Latin-alphabet language still hold Hangul, kana or CJK characters."""
    if language not in LATIN:
        return False
    return any("\uac00" <= c <= "\ud7a3" or "\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff"
               for t in texts for c in t)


class Texts(BaseModel):
    texts: list[str]


def name(code: str) -> str:
    return config.LANG_NAMES.get(code, code)


def translate(model: llm.Model | None, texts: list[str], language: str, ledger=None,
              source: str | None = None) -> list[str] | None:
    """The texts in language (a code), or None when it cannot be done (no model, a refusal, a wrong count, an answer
    that is still the texts or still in their script). source: the texts' language, when known."""
    if model is None or not texts:
        return None
    for attempt in (1, 2):                   # a small model now and then hands the texts back as they were
        out = _once(model, texts, language, ledger, source)
        if out is not None or attempt == 2:
            return out
    return None


def _once(model: llm.Model, texts: list[str], language: str, ledger=None, source: str | None = None) -> list[str] | None:
    whence = f" from {name(source)}" if source and source != language else ""
    body = f"Translate these {len(texts)} texts{whence} into {name(language)}:\n\n" + \
        "\n\n".join(f"<text {k + 1}>\n{t}\n</text {k + 1}>" for k, t in enumerate(texts))
    try:
        r = model.ask(SYSTEM.replace("{language}", name(language)), [llm.text(body)], Texts)
    except llm.AskError as e:
        if ledger is not None and e.usage is not None:
            ledger.add_spend(e.model or model.name, "translate", e.usage, e.cost)
        log.warning("translate to %s: %s", language, str(e)[:160])
        return None
    except Exception as e:
        log.warning("translate to %s: %s", language, str(e)[:160])
        return None
    if ledger is not None:
        ledger.add_spend(r.model, "translate", r.usage, r.cost)
    out = [t.strip() for t in r.parsed.texts]
    if len(out) != len(texts) or (out == [t.strip() for t in texts] and any(t.strip() for t in texts)) \
            or _foreign_script(out, language):
        log.warning("translate to %s: the answer did not translate", language)
        return None
    return out
