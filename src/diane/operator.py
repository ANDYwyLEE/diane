"""The operator: Diane herself, the big model. It looks again at what the observer raised, tells each episode in one
line, from time to time reviews each camera and rewrites its policy (and, where the owner allows, Sara's own motion
regions), and answers the chat (src/diane/chat.py). Not to be confused with the supervisor, the coding agent that
installs and tunes Diane (docs/SUPERVISOR.md)."""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import asks, config, llm, sara
from .policy import owner_text, severity_guide, site_orders
from .observer import _image, pictures_dir

OWN_LINES = 12            # what the operator said to the people itself: this many of the newest messages at most
OWN_CHARS = 400           # and this much of each
LOOKS_TOLD = 30           # an episode's end is written from this many of its looks at most


class Region(BaseModel):
    x: float
    y: float
    w: float
    h: float

    def text(self) -> str:
        return f"{self.x:.4g},{self.y:.4g},{self.w:.4g},{self.h:.4g}"


class Verification(BaseModel):
    confirmed: bool       # the first look was right that something real and of this weight happened
    severity: int         # 0 to 3, final
    label: str            # short, in the site's language
    ongoing: bool         # still going on in the newest picture
    notify_now: bool      # tell the owner at once (only for what cannot wait for the morning report)
    report: str           # two or three sentences for the owner: what, when, where, how many, what next
    message: str          # what the people in the chat read under the picture: short, by severity (MESSAGE_RULE)
    best_picture: Literal["sheet", "zoom", "around", "now"]


class EpisodeSummary(BaseModel):
    label: str          # one line, what happened as a person would say it: "about 40 birds fed on the lawn"
    count: int          # how many of the main thing at most (0 when it is not countable)
    severity: int       # 0 to 3 for the episode as a whole, by the guide
    report: str         # two or three sentences: what, how many, from when to when, anything unusual
    message: str        # what the people in the chat read under the picture: short, by severity (MESSAGE_RULE)
    notify_now: bool    # the owner must hear of it now (it is going on, or it was urgent); else the morning report
    adds: bool          # when the people were already told of this episode: its end tells them something new (a
                        # correction of what they were told, what came of it); else nothing more is sent
    best_look: int      # the number of the look that shows the episode best (1 = the first listed; 0: none)
    against: str        # what in the stills speaks against a look marked DECIDED (it is looked at again); else empty


class CameraReview(BaseModel):
    summary: str                          # for the morning report: what the camera saw, what was false
    ignore: list[Region]                  # Diane's free filter: the full new list
    watch: list[Region]                   # empty: everywhere
    min_seconds: float
    sizes_only: Literal["look", "drop"]
    sound: Literal["look", "drop"]
    max_per_10min: int
    episode_gap_s: int                    # quiet (s) that ends an episode at this camera, 60 to 1800
    episode_sample_s: int                 # inside a real episode, one first look this often (s), 15 to 600
    vocab: list[str]                      # words the open model looks for at this camera (English); empty: default
    vision_gate: Literal["on", "off"]     # leave out motion where no local model finds a thing in the region
    vision_min_conf: float
    instructions: str                     # for the observer about this camera (short)
    severity: str                         # this camera's severity guide; empty keeps the default
    change_sara: bool                     # change Sara's own motion regions for this camera
    sara_motion_ignore: list[Region]      # when change_sara: the full new list
    sara_motion_area: list[Region]        # when change_sara: the full new list (empty: the whole picture)
    reason: str                           # why these changes (short)


MESSAGE_RULE = """
The report is the record (the morning report and the gallery keep it). The message is what you say yourself in
the team's chat, sent with the picture and the clip: it is the whole message, nothing is put before it. Say what
happened and where, the place as the people here call it (never the camera's id), and the time when it was not
just now, in your own voice (how Diane speaks, in the site's notes). As long as the severity deserves: severity 0
or 1, one short sentence; 2, one or two; 3 that need not be told at once (no notify_now), two, calm, with what to
check; when it must be told now (notify_now), say first that it is urgent, then what is seen and what to check, in
two or three sentences. No reasoning, coordinates, picture names, severity
numbers or doubts about spiders or lights. Advise something to do only where the pictures show that it is needed; what
they leave open (where a parcel went, whether somebody was served) you say is open, or leave out, and build no advice
on it.
"""

MORNING_SYSTEM = """\
You are Diane, writing the morning message for the team's chat, in {language}: what happened since the last one
that is worth knowing, from the numbered list below (each line: number, time, camera, what the camera sees, what was
told), the way a colleague says it in the morning: a short greeting whose sentence says that this is the summary of the
night, then one short sentence per thing that matters,
alike things together ("a cat went back and forth between the reception and the lounge from 4:30 to 6:30"), the most
important first, what someone should do about it when the list shows that something needs doing (a door to close, a
fence to check; no advice on what it leaves open), the times said simply, at most six sentences. The night's numbers
stand above the list: say from them in one sentence how the rest of the night was, routine things together ("otherwise
only the cats and four guests on their way to bed"); with an empty list that sentence is the summary. Under the list may
stand what you said yourself to the same people meanwhile: they know it and it stands. Contradict none of it, and tell
none of it again as news: a thing they know from there gets a few words at most. Name the places as the team calls them in {language} (the site's notes
may say), never by a camera's id. Plain text: no list marks, brackets, camera ids or severity numbers.
In pictures, give the numbers of the lines whose pictures follow your message: one for each thing you tell that a
picture shows well, the clearest moment, at most three; none when no picture adds anything.
"""


class MorningNote(BaseModel):
    text: str
    pictures: list[int]     # the numbers of the lines whose pictures go under the message (at most three)



NAMES_RULE = """
Who somebody is: give a person a name, or a role that one person has (the owner), only when the pictures themselves
show the marks by which the owner's notes know them, each of them. What a look or the camera's instructions call
somebody is a guess of the fast model's, and clothes alone name nobody. Otherwise say what you see ("a grey-haired
person in a dark coat"). Never write down a mark that you know from the notes and do not see in the pictures (glasses,
a hood).
"""

VERIFY_SYSTEM = """\
You are Diane, the operator of this site's cameras, giving a second look. The observer, a fast small model, looked
at one motion event from a security camera of this site and raised it. You get its verdict, its pictures and a
longer look around the event (a sheet from before the event to now, and a still of now). Decide whether it was
right, how much it matters (severity 0-3, the guide below), whether it is still going on, and whether the owner must
be told at once (notify_now) or it waits for the morning report. Be literal: only what the pictures show. Write
label, report and message in the language the site's notes name.

The event is one moment of an episode: you also get the observer's other looks in it and your own earlier second
looks. They are the same happening, a minute or two apart: stay with what you concluded then unless the pictures
now show what could not be seen then, and say in report what changed your mind.

A person: confirm one, and above all give severity 3 or notify_now for one, only when the pictures show a person
beyond doubt: a face, arms or legs, a body standing, sitting or walking with a person's shape, at a size that fits
the place. A dark rounded shape half hidden behind furniture, a wall or a fence, where an animal was seen in this
episode or lives in this place, is that animal: a cat seen from behind looks like a head of dark hair. When you
cannot tell, say what you see, do not notify now, and let the next looks decide: a person who is really there moves
and shows.

Things on or just in front of the lens fool both models at night: the infrared lamp makes an insect, a spider, its
thread or a raindrop glow white and huge, blurred, often cut by the picture's edge, not standing on the ground; thin
bright straight or diagonal lines are a web's threads. Such a shape is not a person or an animal, however its blobs
look like legs, a body or raised arms.
""" + NAMES_RULE

EPISODE_SYSTEM = """\
You are Diane, the operator of this site's cameras, telling an episode. Sara, the camera software, raises motion
again and again while one thing goes on; such events have been grouped into an episode and the observer, a
fast small model, looked at some of them. You get its looks and a sheet of stills across the whole episode. Say what
happened in one line, the way a person would tell it ("a delivery van stood at the door for 5 minutes", "a guest
waited at the desk for 5 minutes", "about 40 birds fed on the lawn"), with a fair count, and judge the episode as a
whole by the severity guide. Be literal: what the pictures and looks support. If the looks disagree, the pictures
decide: a second look stands over the first look it checked, and a later look that plainly shows what an earlier
one only guessed at (an animal clearly seen where a person was guessed) corrects it. The severity a second look gives
takes the first look's place too: a look it lowered gives the episode no weight above that.
Somebody who is far away in one still and close before the camera in another (large, blurred, dark against the light),
or goes out and comes back, is one person, also where a look counted two: tell of a second only when one still shows
both, or when their clothes or hair plainly differ.

A look marked DECIDED is your own answer, given with larger pictures than these stills: what it says the thing was
stands, and is part of what you tell. You may add to it (how many, how long, what came before and after, what else
there was), never turn it into another kind of thing, in label, report or message, however another look or a small
dark still seems to show it: looks at one animal that name two kinds saw one animal, the decided one. Of two
decisions the later stands. When the stills plainly speak against a decision, tell the episode by the decision all
the same and say in against, in one sentence, what you see and when; it is then looked at again. Else against is
empty.

Name in best_look the look whose moment shows the episode
best (the most of the main thing, clearly seen): its picture and clip are what the owner will see. Write label and
report in the language the site's notes name, and the message too.
""" + NAMES_RULE

REVIEW_SYSTEM = """\
You are Diane, the operator of this site's cameras, reviewing one camera. Every few hours you look at what Sara's
motion rule raised there and what the observer (a fast small model) made of it, and you set that camera's policy so
that real events reach the observer and false ones do not, and so that the observer weighs them right.

What you can set:
1. Diane's free filter (no restart, applies at once): `ignore` regions (motion lying at least 80 % inside one is
   left out), `watch` regions (when set, only motion touching one is looked at), `min_seconds`, `sizes_only`
   (motion found by the pictures' sizes alone has no region: look or drop), `sound` (look or drop; the observer
   cannot hear, it judges a still), `max_per_10min`, and the episode settings: Diane groups what goes on for a
   while (a flock feeding, rain, wind, a guest waiting) into one episode; `episode_gap_s` is the quiet that ends one,
   `episode_sample_s` how often the observer looks again inside a real one (the events between are counted).
2. The local object models (free, on this computer), run on every event before the observer: {site_model} on
   the full picture, and two trackers on a clip of the event: YOLO26x (COCO) and YOLOE-26x, which looks for the
   words in `vocab` (set this camera's subjects, in English: e.g. "deer", "heron", "forklift", "delivery van"). With
   `vision_gate` on, motion where none of them finds a thing in the event's region at `vision_min_conf` (a site
   detection, or a track that moves) is left out without the observer. Turn it on only where the verdicts show
   the local models find this camera's real things (they are weak on small animals in night pictures).
3. The observer's instructions for this camera (what is normal here, known false sources, what to watch for) and
   its severity guide, both in English whatever the site's language (the observer may be a local one, and
   English is what every model reads best); the owner's notes stay in the owner's words.
   Who somebody is, only the owner's notes say. The names in the verdicts (the owner, one of the staff) are the
   observer's guesses, often read out of these very instructions: a guess written down here is a fact to it from then
   on. Never write that a certain person was there at some time, nor how somebody looks or dresses as a mark to know
   them by. Write what people do there and what of it is normal, without who it was ("somebody makes coffee at the
   sideboard in the afternoon"). The observer reads the owner's notes itself, beside your instructions, at every look:
   never copy or retell them there, since a note changes and its copy stays. Take out the lines of both kinds that
   earlier reviews left.
4. Sara's own motion regions (`--motion-ignore`, `--motion-area`), only when the owner allows it and only when the
   cause is steady (a string of lights, a screen, a tree that always moves): Sara then never raises motion there.
   This restarts the camera (it loses its last minutes of memory and relearns its cells for 30 minutes): do it
   rarely, and prefer Diane's own filter while you are unsure.

Regions are fractions of the picture: x, y (left and top edge), w, h. Sara's motion region of an event is the box
around the changed cells (a cell is 1/16 of the width and 1/9 of the height) widened by one cell. Never ignore a
place where the things this site wants watched appear (a road or path people and animals take, a fence animals are
kept behind, a door). An ignore list that would hide real events is worse than false ones. When the numbers are too few to judge,
change nothing (give the current values back) and say so in reason.
Write summary in the language the site's notes name.
"""


def looks_told(looks: list, decided=(), most: int = LOOKS_TOLD) -> list:
    """The looks a long episode's end is written from, in their order: the operator's own decisions, the look with the
    highest severity and the one with the highest count, the first, the last ten, the second looks, and the rest spread
    evenly over the time. The newest thirty alone told a breakfast of an hour, four at the table in its first half, as
    "two or three guests" (12-23)."""
    if len(looks) <= most:
        return list(looks)
    n = range(len(looks))
    first = [i for i in reversed(n) if looks[i]["id"] in decided]
    first += [max(n, key=lambda i: (looks[i]["severity"] or 0, looks[i]["count"] or 0)),
              max(n, key=lambda i: looks[i]["count"] or 0), 0, *reversed(n[-10:])]
    first += [i for i in reversed(n) if looks[i]["i_severity"] is not None]
    keep = set(list(dict.fromkeys(first))[:most])
    rest, room = [i for i in n if i not in keep], most - len(keep)
    keep.update(rest[(2 * k + 1) * len(rest) // (2 * room)] for k in range(room))
    return [looks[i] for i in sorted(keep)]


def own_words(said: list[tuple[float, str]] | None) -> list[str]:
    """What the operator said to the people itself, as lines (the newest OWN_LINES of it)."""
    return [f"- {time.strftime('%H:%M', time.localtime(t))}: \"{' '.join(words.split())[:OWN_CHARS]}\""
            for t, words in (said or [])[-OWN_LINES:]]


def _own(said: list[tuple[float, str]] | None) -> str:
    """The same for the question of an episode's end. A courier stood at a desk: the operator told the owner at once,
    with a picture, that the parcel was probably left behind it; the episode's end was written as if nothing had been
    said, and the next morning's message told him that the courier had just left and to call the carrier (12-22)."""
    if not said:
        return ""
    return ("\nSince it began you said this yourself to the people who read your messages (time, your words):\n"
            + "\n".join(own_words(said)) +
            "\nWhat of it is about this episode they know, and it stands: you had looked at larger pictures then. "
            "Contradict none of it in label, report or message, and leave open what it leaves open. The rest is about "
            "other things: leave it alone.")


def _talk(lines: list[str] | None) -> str:
    """What was said in the chat since the people were told, for the question of an episode's end."""
    if not lines:
        return ""
    return ("\nSince then this was said in the chat where they were told (time, who, their words, your answer):\n"
            + "\n".join(f"- {ln}" for ln in lines) +
            "\nThey know what was said there: say nothing of it again as news, and do not guess at who did what "
            "they told you they did themselves. When the chat already settled what came of it, adds is false.")


class Operator:
    def __init__(self, model: llm.Model, settings, ledger, policy):
        self.model = model
        self.s = settings
        self.ledger = ledger
        self.policy = policy

    def _ask(self, purpose: str, system: str, content: list, fmt):
        """The operator's model (any provider: src/diane/llm.py); what it cost goes to the ledger, also when it fails."""
        try:
            r = self.model.ask(system + "\n" + site_orders(), content, fmt)
        except llm.AskError as e:
            self.ledger.add_spend(e.model or self.model.name, purpose, e.usage, e.cost)
            raise
        self.ledger.add_spend(r.model, purpose, r.usage, r.cost)
        return r.parsed, r.cost

    # -- second look at one raised event
    PICTURES = {"sheet": "The first look's sheet across the event", "zoom": "The first look's still of the changed region",
                "around": "A sheet from 20 s before the event to now", "now": "A still of now"}

    def case(self, verdict_row, cam_info: dict) -> tuple[str, dict[str, str | None]]:
        """What a second look is given, by the one-shot question or by Diane's session (`diane case`): the text,
        and the pictures by name (the first look's sheet and zoom; around: 20 s before the event to now; now)."""
        v = verdict_row
        cam = v["camera"]
        d = pictures_dir(cam, v["t_from"])
        stem = f"v{v['id']}"
        now = time.time()
        pc = self.policy.camera(cam)
        text = "\n".join([
            f"Camera: {cam} ({cam_info.get('name') or ''}); shows: {cam_info.get('description') or 'not given'}",
            f"Event: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(v['t_from']))} to "
            f"{time.strftime('%H:%M:%S', time.localtime(v['t_to']))}; now {time.strftime('%H:%M:%S', time.localtime(now))}",
            f"First look: real={bool(v['real'])}, what={v['what']}, label={v['label']}, count={v['count']}, "
            f"severity={v['severity']}, confidence={v['confidence']}, reason={v['reason']}",
            "", "Severity guide:", severity_guide(pc),
            *([notes] if (notes := owner_text(cam, v["t_from"])) else []),
            *(["What to know about this camera:", pc["instructions"]] if pc.get("instructions") else []),
            *self._episode_so_far(v),
        ])
        pics: dict[str, str | None] = {k: (p if p and Path(p).exists() else None)
                                       for k, p in (("sheet", v["sheet"]), ("zoom", v["zoom"]))}
        around, still = d / f"{stem}-around.jpg", d / f"{stem}-now.jpg"
        if self.ledger.second_look(v["id"]) is not None:    # looked at again: the pictures that look had, kept
            pics.update(around=str(around) if around.exists() else None, now=str(still) if still.exists() else None)
            return text, pics
        try:
            sara.look_sheet(cam, v["t_from"] - 20, now, around, tiles=9)
            pics["around"] = str(around)
        except sara.SaraError:
            pics["around"] = None
        try:
            sara.look_still(cam, "now", still)
            pics["now"] = str(still)
        except sara.SaraError:
            pics["now"] = None
        return text, pics

    def verify(self, verdict_row, cam_info: dict, ask: tuple | None = None) -> int | None:
        text, pics = self.case(verdict_row, cam_info)
        content: list = [{"type": "text", "text": text}]
        for name, p in pics.items():
            if p:
                content += [{"type": "text", "text": self.PICTURES[name] + ":"}, _image(Path(p))]
        out, cost = self._ask("verify", VERIFY_SYSTEM + MESSAGE_RULE, content, Verification)
        return self.record(verdict_row, out, pics, cost, ask)

    def record(self, verdict_row, out: "Verification", pics: dict, cost: float = 0.0,
               ask: tuple | None = None) -> int | None:
        """A second look's answer in the ledger (an incident), whoever gave it. ask: (row, hold, by) of its ask
        (src/diane/asks.py): written with it in one step, or not at all (None) when the hold was lost."""
        v = verdict_row
        out.severity = max(0, min(3, int(out.severity)))
        best = pics.get(out.best_picture) or v["zoom"] or v["sheet"]
        values = dict(camera=v["camera"], verdict_id=v["id"], t_from=v["t_from"], t_last=v["t_to"],
                      confirmed=int(out.confirmed), severity=out.severity, label=out.label, ongoing=int(out.ongoing),
                      notify_now=int(out.notify_now), report=out.report, message=out.message.strip(),
                      pictures=json.dumps({"best": best, **pics}), cost=cost, created=time.time())
        if ask is None:
            return self.ledger.insert("incidents", **values)
        aid, token, by = ask
        return asks.answer_look(self.ledger, aid, token, by, values, {
            "what": f"{'confirmed' if out.confirmed else 'rejected'}, s{out.severity}, «{out.label}»"
                    f"{', told at once' if out.notify_now and out.confirmed else ''}"})

    def _episode_so_far(self, v) -> list[str]:
        """The other looks of the event's episode, with the second looks given to them: the same happening, so that
        a second look a minute later does not overturn the one before without a reason."""
        eid = v["episode_id"] if "episode_id" in v.keys() else None
        if not eid:
            return []
        rows = self.ledger.q("SELECT v.t_from, v.what, v.label, v.severity, i.confirmed AS i_confirmed, "
                             "i.severity AS i_severity, i.label AS i_label, i.report AS i_report FROM verdicts v "
                             "LEFT JOIN incidents i ON i.verdict_id = v.id WHERE v.episode_id=? AND v.id != ? "
                             "ORDER BY v.t_from",
                             (eid, v["id"]))[-12:]
        if not rows:
            return []
        out = ["", "The observer's other looks in this episode (time, what, label, severity), and your own second look "
                   "where you gave one:"]
        for r in rows:
            line = f"{time.strftime('%H:%M:%S', time.localtime(r['t_from']))} {r['what']} {r['label']} s{r['severity']}"
            if r["i_severity"] is not None:
                line += (f" | your second look: {'confirmed' if r['i_confirmed'] else 'rejected'}, s{r['i_severity']}, "
                         f"{r['i_label']}: {r['i_report']}")
            out.append(line)
        return out

    # -- the morning digest in Diane's words
    def morning(self, lines: list[str], language: str, said: list[tuple[float, str]] | None = None) -> MorningNote:
        """The morning message; lines are numbered by the caller (the numbers its pictures refer to). said: what the
        operator said to the same people itself since the first of them (Notifier.own_words)."""
        if said:
            lines = [*lines, "", "What you said to them yourself meanwhile (time, your words):", *own_words(said)]
        out, _ = self._ask("morning", MORNING_SYSTEM.replace("{language}", language),
                           [llm.text("\n".join(lines))], MorningNote)
        out.text = out.text.strip()
        return out

    def decided(self, eid: int) -> dict[int, str]:
        """The episode's looks the operator's agent itself decided (not the one-shot question in its place), each
        with its label: they stand in what is told of the episode."""
        return {r["look"]: r["label"] for r in self.ledger.q(
            "SELECT a.look, i.label, a.holder FROM asks a JOIN verdicts v ON v.id=a.look JOIN incidents i ON "
            "i.verdict_id=v.id WHERE a.kind='look' AND a.done IS NOT NULL AND v.episode_id=? ORDER BY a.done, i.id",
            (eid,)) if asks.role(r["holder"]) in ("operator", "take")}

    # -- one line for an episode that is over
    def tell(self, ep: dict, cam_info: dict, told: dict | None = None,
             said: list[tuple[float, str]] | None = None) -> tuple[EpisodeSummary, float, str | None]:
        """The episode in one line; told: what the people were told of it at its second look (message, urgent, t);
        said: what the operator said to them itself since it began (Notifier.own_words)."""
        cam = ep["camera"]
        pc = self.policy.camera(cam)
        looks = self.ledger.q("SELECT v.id, v.t_from, v.label, v.what, v.count, v.severity, v.confidence, v.reason, v.zoom, "
                              "v.sheet, i.confirmed AS i_confirmed, i.severity AS i_severity, i.label AS i_label, "
                              "i.report AS i_report FROM verdicts v LEFT JOIN incidents i ON i.verdict_id = v.id WHERE v.episode_id=? "
                              "ORDER BY v.t_from", (ep["id"],))
        lines = [
            f"Camera: {cam} ({cam_info.get('name') or ''}); shows: {cam_info.get('description') or 'not given'}",
            f"Episode: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ep['t_start']))} to "
            f"{time.strftime('%H:%M:%S', time.localtime(ep['t_last']))} "
            f"({(ep['t_last'] - ep['t_start']) / 60:.1f} min); {ep['events']} motion events, {ep['looks']} of them "
            f"looked at by the observer (the others were counted while the episode went on); things the local "
            f"models saw moving: {', '.join(sorted(ep['seen'])) or 'none'}.",
            "", "Severity guide:", severity_guide(pc),
            *([notes] if (notes := owner_text(cam, ep["t_start"], mark=False)) else []),
            *(["What to know about this camera:", pc["instructions"]] if pc.get("instructions") else []),
            "", "The observer's looks (number, time, label, what, count, severity, confidence, reason):",
        ]
        mine = self.decided(ep["id"])
        shown = looks_told(looks, mine)
        if len(shown) < len(looks):
            most = max(looks, key=lambda v: v["count"] or 0)
            lines.append(f"({len(shown)} of the {len(looks)} looks, spread over the whole episode; the highest count "
                         f"in one look: {most['count']}, at {time.strftime('%H:%M:%S', time.localtime(most['t_from']))})")
        for n, v in enumerate(shown, 1):
            lines.append(f"{n}. {time.strftime('%H:%M:%S', time.localtime(v['t_from']))} {v['label']} {v['what']} "
                         f"n{v['count']} s{v['severity']} c{v['confidence']:.2f} {v['reason']}"
                         + (f" [{'DECIDED' if v['id'] in mine else 'your second look'}: "
                            f"{'confirmed' if v['i_confirmed'] else 'rejected'}, s{v['i_severity']}, {v['i_label']}"
                            + (f": {v['i_report']}" if v["id"] in mine and v["i_report"] else "") + "]"
                            if v["i_severity"] is not None else ""))
        content: list = [{"type": "text", "text": "\n".join(lines)}]
        sheet = pictures_dir(cam, ep["t_start"]) / f"ep{ep['id']}-sheet.jpg"
        try:
            begin = sara.episode_sheet(cam, ep["t_start"] - 2, ep["t_last"] + 2, sheet)
            what = ("Stills across the whole episode" if begin < ep["t_start"] else
                    f"Stills from {time.strftime('%H:%M', time.localtime(begin))} to the end (the camera's memory goes "
                    "back no further: what was before stands in the looks alone)")
            content += [{"type": "text", "text": f"{what}, row by row, each with its time:"}, _image(sheet)]
        except sara.SaraError:
            sheet = None
        best = max(looks, key=lambda v: (v["severity"], v["count"] or 0), default=None)
        if best is not None and (best["zoom"] or best["sheet"]) and Path(best["zoom"] or best["sheet"]).exists():
            content += [{"type": "text", "text": f"The look with the most at {time.strftime('%H:%M:%S', time.localtime(best['t_from']))}:"},
                        _image(Path(best["zoom"] or best["sheet"]))]
        if told and told.get("waits"):
            content.append({"type": "text", "text": (
                f"Your word on this episode waits for the morning message, nobody has read it yet: "
                f"\"{told.get('message') or ''}\". Set adds to true only when the end tells something they should hear "
                "that is not in it. Then your message takes its place: write it whole, as the first they read of it, "
                "never as a correction of what they have not seen. Otherwise adds is false and it goes as it is.")})
        elif told:
            content.append({"type": "text", "text": (
                f"The people were already told of this episode at {time.strftime('%H:%M', time.localtime(told['t']))}"
                f"{', as urgent' if told.get('urgent') else ''}: \"{told.get('message') or ''}\". Set adds to true only "
                "when its end tells them something they should hear and were not told: above all, when what they were "
                "told was wrong, a correction (say plainly and kindly what it was after all), or what came of something "
                "that mattered. Then the message says only that, without repeating the alarm. Otherwise adds is false "
                "and nothing more is sent." + _talk(told.get("talk")) + _own(said))})
        elif said:
            content.append({"type": "text", "text": (
                "No alert went out on this episode." + _own(said) + " Set adds to false only when those words of yours "
                "told the people of this very episode, and all of it that they should hear; else adds is true.")})
        else:
            content.append({"type": "text", "text": "Nothing of this episode was told to the people yet (adds: false)."})
        content.append({"type": "text", "text": "Tell this episode in one line, as a person would say what happened."})
        out, cost = self._ask("episode", EPISODE_SYSTEM + MESSAGE_RULE, content, EpisodeSummary)
        out.severity = max(0, min(3, int(out.severity)))
        out.best_look = shown[out.best_look - 1]["id"] if 1 <= out.best_look <= len(shown) else 0   # a verdict id
        return out, cost, str(sheet) if sheet else None

    # -- regular review of one camera
    def review(self, cam: str, cam_info: dict, sara_motion: dict) -> dict:
        since = self.ledger.last_review(cam) or (time.time() - self.s.review_every_hours * 3600)
        evs = self.ledger.q("SELECT status, reason, found_by, region, seconds FROM events WHERE camera=? AND "
                            "received>? AND kind='motion'", (cam, since))
        vs = self.ledger.q("SELECT * FROM verdicts WHERE camera=? AND created>? ORDER BY created", (cam, since))
        status = Counter(e["status"] for e in evs)
        dropped = Counter(e["reason"] for e in evs if e["status"] == "dropped")
        whats = Counter((bool(v["real"]), v["what"]) for v in vs)
        sev = Counter(v["severity"] for v in vs)
        false_regions = Counter(v["region"] for v in vs if not v["real"] and v["region"])
        real_regions = Counter(v["region"] for v in vs if v["real"] and v["region"])
        pc = self.policy.camera(cam)
        text = [
            f"Camera: {cam} ({cam_info.get('name') or ''}); shows: {cam_info.get('description') or 'not given'}",
            f"Now: {time.strftime('%Y-%m-%d %H:%M')}. A date you write into the policy is the one of the look it is about.",
            f"Since {time.strftime('%Y-%m-%d %H:%M', time.localtime(since))}: {len(evs)} motion events; "
            f"by Diane's status {dict(status)}; left out by the free filter, why: {dict(dropped.most_common(8))}",
            f"The observer's verdicts: {len(vs)}; by (real, what): "
            f"{ {f'{k[0]}/{k[1]}': n for k, n in whats.most_common(12)} }; by severity {dict(sev)}",
            f"Regions of FALSE verdicts (region: count), most common: {dict(false_regions.most_common(12))}",
            f"Regions of REAL verdicts (region: count), most common: {dict(real_regions.most_common(12))}",
            f"Current policy: {json.dumps(pc, ensure_ascii=False)}",
            (owner_text(cam) + "\n(These are the owner's: keep your instructions consistent with them; you cannot change them. "
             "What holds only until a moment stays out of your instructions.)")
            if owner_text(cam) else "The owner has left no notes about this camera.",
            f"Sara's motion options now: ignore {sara_motion.get('--motion-ignore')}, area {sara_motion.get('--motion-area')}",
            f"The owner {'allows' if self.s.sara_changes == 'direct' else 'does NOT allow'} you to change Sara's regions.",
            "", "The latest verdicts (time, real, what, label, severity, confidence, region, reason):",
        ]
        for v in vs[-40:]:
            text.append(f"- {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(v['t_from']))} {bool(v['real'])} {v['what']} "
                        f"{v['label']} s{v['severity']} c{v['confidence']:.2f} {v['region']} {v['reason']}")
        content: list = [{"type": "text", "text": "\n".join(text)}]
        # A few pictures: the newest false ones from the commonest false regions, and the newest real ones.
        samples = [v for v in reversed(vs) if not v["real"]][:4] + [v for v in reversed(vs) if v["real"]][:3]
        for v in samples:
            p = v["zoom"] or v["sheet"]
            if p and Path(p).exists():
                content += [{"type": "text", "text": f"{'REAL' if v['real'] else 'FALSE'} {v['label']} at "
                                                     f"{time.strftime('%H:%M:%S', time.localtime(v['t_from']))}, region {v['region']}:"},
                            _image(Path(p))]
        try:
            d = pictures_dir(cam, time.time())
            stillnow = d / f"review-{int(time.time())}.jpg"
            sara.look_still(cam, "now", stillnow)
            content += [{"type": "text", "text": "The whole picture now:"}, _image(stillnow)]
        except sara.SaraError:
            pass
        key, words = self.s.still_model(cam)
        site_model = "the general model (YOLO26x, COCO)" if key == "general" else words
        out, cost = self._ask("review", REVIEW_SYSTEM.replace("{site_model}", site_model), content, CameraReview)
        self.ledger.insert("reviews", camera=cam, created=time.time(), since=since, events=len(evs),
                           summary=out.summary, output=out.model_dump_json(), cost=cost)
        return out.model_dump()
