# Languages

Diane works in one language, writes for people in another, and can speak a third and a fourth in a group or a
private chat. A language is always named by its code (ISO 639-1: `en`, `ko`, `fr`, `de`, ...); the default
everywhere is `en`.

## The five layers

| layer | what is in it | in which language | set by |
|---|---|---|---|
| **Working language** | Diane's prompts; what one model writes for another (a camera's instructions, its severity guide, the trackers' words); the fields code reads (`what`, `severity`, `real`, camera ids) | English, always | fixed |
| **Site language** | everything the models write for people: first-look labels and reasons, episode labels and reports, reviews' summaries, the daily page, the morning summary, Sara's notes, the ledger | `[site] language` | the owner |
| **Channel language** | what one channel receives, when it is not the site's: the label and the short text of each message | `[[notify.channels]] language` | the owner, per channel |
| **Chat language** | a group: its channel's language, for everyone in it; a private chat: the person's `language` in the people list, else the language they write in (the site's when unsure) | channel or people list | the owner |
| **Diane's own words** | the fixed words around what the models write: `[severity 2]`, `/today`'s heading, the chat's help, the page's titles | follows the layer it appears in | see below |

The **observer** (first look, a small model) and the **operator** (Diane: second look, episodes, reviews, chat) both
write their human text in the site language and their notes for each other in English. Every translation (a
channel's message, `/today` in a group, a shown episode's caption, Diane's own words in a new language) is made by
the observer's model: on the API about $0.0002 a message with Claude Haiku; through a Claude subscription, nothing.

## Why English in the middle

Prompts are English, and the instructions the operator writes for the observer are read again thousands of
times a day. The observer may be a local model (Ollama, vLLM) that reads English best. The open-vocabulary tracker
(YOLOE) understands only English words. So what models write for models is English whatever the site's language,
and what people read is in their language.

## The owner's words

`[site] about`, `[site] severity`, the owner's notes (`diane note`, or a correction in the chat) and what the
people say in the chat are kept as written, in any language: the models read them as they are. With a small
local model as the observer, write `[site] about` and the notes in English, or check its verdicts first with
`tools/try_observer.py`.

## Diane's own words

English, Korean and French come with Diane (`src/diane/words.py`, `src/diane/notify.py`). For any other language in use
(the site's, a channel's, a person's), Diane asks the observer's model once, at start, to translate the English words,
and keeps them in `data/words/<code>.json`. That file is yours: correct a word there and Diane keeps it. A word
whose `{places}` the translation changed stays English. Until a translation works, the words are English.

## Settings, by example

A Korean owner, a French staff group, one English-speaking guest helper:

```toml
[site]
language = "ko"                   # labels, reports, the daily page, the owner's private chat

[[notify.channels]]
name = "staff"
type = "telegram"
language = "fr"                   # messages, the group's chat, its /today, all in French
```

```json
{"tom": {"name": "Tom", "role": "guest helper", "language": "en", "telegram": {"chat_id": "..."}}}
```

## What happens when a translation fails

The message goes out in the site language rather than late or not at all, and the log says why. A small model
sometimes hands a text back untranslated: Diane asks once more before it gives up.

## Changing the site language later

New labels and reports come in the new language; what is in the ledger stays as it was written. The daily pages
of past days are not rewritten.

## Voice messages

Whisper detects the language of each voice message (`[chat] voice_language` forces one). When it is unsure, it
takes the chat's language.
