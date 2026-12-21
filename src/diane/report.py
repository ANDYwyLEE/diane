"""What Diane tells the owner: a report file per day (DATA/reports/DAY.md) that grows as things happen, a gallery
page per day (DATA/reports/DAY.html: each real episode's picture and clips, opened straight from the disk), the
morning summary of the night, and alerts that cannot wait (DATA/alerts.jsonl; the channels in src/diane/notify.py)."""
from __future__ import annotations

import json
import time
from collections import Counter
from html import escape
from pathlib import Path

from . import config
from .ledger import day_of
from .words import span, w


def _file(t: float | None = None):
    d = config.DATA / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{day_of(t)}.md"


def _append(text: str, t: float | None = None) -> None:
    with open(_file(t), "a", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n\n")


def hm(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t))


def incident(ledger, inc) -> None:
    pics = json.loads(inc["pictures"] or "{}")
    marks = [w("severity", n=inc["severity"]), w("confirmed") if inc["confirmed"] else w("rejected")]
    marks += [w("ongoing")] if inc["ongoing"] else []
    marks += [w("notify_now")] if inc["notify_now"] else []
    _append(f"### {hm(inc['t_from'])} {inc['camera']}: {inc['label']} ({', '.join(marks)})\n{inc['report']}\n\n"
            + (f"![{inc['camera']}]({pics.get('best')})" if pics.get("best") else ""), inc["t_from"])
    if inc["confirmed"] and inc["notify_now"]:
        with open(config.DATA / "alerts.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": inc["t_from"], "time": hm(inc["t_from"]), "camera": inc["camera"],
                                "severity": inc["severity"], "label": inc["label"], "report": inc["report"],
                                "picture": pics.get("best"), "incident": inc["id"]}, ensure_ascii=False) + "\n")


def episode(ep: dict, label: str, report: str, severity: int, notify_now: bool, media: dict) -> None:
    marks = [w("severity", n=severity), span(max(0.0, ep["t_last"] - ep["t_start"])), w("events", n=ep["events"]),
             w("looks", n=ep["looks"])] + ([w("notify_now")] if notify_now else [])
    links = [f"[{w(k)}]({media[k]})" for k in ("clip", "timelapse") if media.get(k)]
    _append(f"### {hm(ep['t_start'])}~{hm(ep['t_last'])[:5]} {ep['camera']}: {label} ({', '.join(marks)})\n{report}\n\n"
            + (f"![{ep['camera']}]({media['picture']})\n" if media.get("picture") else "")
            + (" · ".join(links) if links else ""), ep["t_start"])
    if notify_now:
        with open(config.DATA / "alerts.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": ep["t_start"], "time": hm(ep["t_start"]), "camera": ep["camera"],
                                "severity": severity, "label": label, "report": report,
                                "picture": media.get("picture"), "video": media.get("clip"),
                                "episode": ep["id"]}, ensure_ascii=False) + "\n")


def review(ledger, cam: str, out: dict) -> None:
    _append(f"### {hm(time.time())} {w('review', camera=cam)}\n{out['summary']}\n\n"
            f"- {w('why')}: {out['reason']}\n"
            f"- {w('review_line', ignore=len(out['ignore']), watch=len(out['watch']), gate=out.get('vision_gate'), vocab=len(out.get('vocab') or []))}"
            + (f"\n- {w('sara_line', ignore=len(out['sara_motion_ignore']), area=len(out['sara_motion_area']))}"
               if out.get("change_sara") else ""))


GALLERY_CSS = """body{font:15px/1.45 system-ui,sans-serif;margin:0;background:#111;color:#eee}
h1{font-size:20px;margin:16px}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px;padding:0 14px 20px}
article{background:#1c1c1c;border-radius:8px;overflow:hidden}
article img{width:100%;aspect-ratio:16/9;object-fit:contain;background:#000;display:block}
.t{padding:10px 12px}.h{font-weight:600}.m{color:#aaa;font-size:13px}.s1{border-top:3px solid #5a5}
.s2{border-top:3px solid #da3}.s3{border-top:3px solid #e44}.v{display:flex;gap:6px;padding:0 12px 12px}
.v a{color:#9cf;font-size:13px}p{margin:6px 0 0}"""


def gallery(ledger, day: str | None = None) -> Path:
    """The day's page of real episodes, newest first: picture, label, report, clips (relative links, so the page
    and DATA/media open from the disk or any static server)."""
    day = day or day_of()
    t0 = time.mktime(time.strptime(day, "%Y-%m-%d"))
    eps = ledger.q("SELECT * FROM episodes WHERE family='real' AND status='closed' AND t_start BETWEEN ? AND ? "
                   "ORDER BY t_start DESC", (t0, t0 + 86400))
    reports = config.DATA / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    def rel(p):
        try:
            return escape(str(Path(p).relative_to(config.DATA).as_posix()), quote=True)
        except ValueError:
            return escape(str(p), quote=True)

    cards = []
    for e in eps:
        m = json.loads(e["media"] or "{}")
        pic = f'<img loading="lazy" src="../{rel(m["picture"])}" alt="">' if m.get("picture") else ""
        vids = " ".join(f'<a href="../{rel(m[k])}">{escape(w(k))}</a>' for k in ("clip", "timelapse") if m.get(k))
        marks = f"{w('severity', n=e['severity'])} · {span(max(0.0, e['t_last'] - e['t_start']))} · {w('events', n=e['events'])}"
        cards.append(f'<article class="s{e["severity"]}">{pic}<div class="t"><div class="h">'
                     f'{hm(e["t_start"])[:5]}~{hm(e["t_last"])[:5]} {escape(e["camera"])}: {escape(e["label"] or "")}</div>'
                     f'<div class="m">{escape(marks)}</div><p>{escape(e["report"] or "")}</p></div>'
                     + (f'<div class="v">{vids}</div>' if vids else "") + "</article>")
    title = escape(w("gallery", day=day))
    page = (f'<!DOCTYPE html><html lang="{config.current().lang}"><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{title}</title><style>{GALLERY_CSS}</style>'
            f'<h1>{title}</h1><main>{"".join(cards) or "<p>" + escape(w("gallery_none")) + "</p>"}</main></html>\n')
    path = reports / f"{day}.html"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(path)
    return path


def morning(ledger, t_from: float, t_to: float) -> str:
    """The summary of a stretch (the night) from the ledger alone: no model call."""
    lines = [f"# Diane: {time.strftime('%m-%d %H:%M', time.localtime(t_from))} ~ "
             f"{time.strftime('%m-%d %H:%M', time.localtime(t_to))}", ""]
    evs = ledger.q("SELECT camera, status FROM events WHERE received BETWEEN ? AND ? AND kind='motion' "
                   "AND status<>'same'", (t_from, t_to))         # (same: Diane's own look again, no event of Sara's)
    vs = ledger.q("SELECT * FROM verdicts WHERE created BETWEEN ? AND ?", (t_from, t_to))
    incs = ledger.q("SELECT * FROM incidents WHERE created BETWEEN ? AND ? ORDER BY t_from", (t_from, t_to))
    spend = ledger.q("SELECT model, SUM(cost), COUNT(*) FROM spend WHERE created BETWEEN ? AND ? GROUP BY model",
                     (t_from, t_to))
    by_cam = Counter(e["camera"] for e in evs)
    looked = Counter(v["camera"] for v in vs)
    real = Counter(v["camera"] for v in vs if v["real"])
    lines.append(w("table"))
    lines.append("|---|---|---|---|---|")
    for cam, n in by_cam.most_common():
        top = Counter(v["label"] for v in vs if v["camera"] == cam and v["real"]).most_common(3)
        lines.append(f"| {cam} | {n} | {looked[cam]} | {real[cam]} | {', '.join(f'{k} {c}' for k, c in top)} |")
    lines.append("")
    eps = ledger.q("SELECT * FROM episodes WHERE status='closed' AND family='real' AND t_start BETWEEN ? AND ? "
                   "ORDER BY t_start", (t_from, t_to))
    lines.append("## " + w("episodes", n=len(eps)))
    for e in eps:
        mins = max(0.0, e["t_last"] - e["t_start"]) / 60
        pic = json.loads(e["media"] or "{}").get("picture")
        lines.append(f"- {hm(e['t_start'])[:5]}~{hm(e['t_last'])[:5]} **{e['camera']}** {e['label']} "
                     f"({w('severity', n=e['severity'])}, {span(mins * 60)}, {w('events', n=e['events'])})"
                     + (f" [{w('picture')}]({pic})" if pic else ""))
    conds = ledger.q("SELECT camera, COUNT(*), SUM(events), MIN(t_start), MAX(t_last) FROM episodes WHERE "
                     "status='closed' AND family='false' AND t_start BETWEEN ? AND ? GROUP BY camera ORDER BY 3 DESC",
                     (t_from, t_to))
    if conds:
        lines.append("")
        lines.append("## " + w("false_runs"))
        for cam, n, evn, a, b in conds:
            lines.append("- " + w("false_run", camera=cam, n=n, events=evn, a=hm(a)[:5], b=hm(b)[:5]))
    lines.append("")
    important = [i for i in incs if i["confirmed"] and i["severity"] >= 2]
    lines.append("## " + w("of_interest", n=len(important)))
    for i in important:
        pics = json.loads(i["pictures"] or "{}")
        lines.append(f"- {hm(i['t_from'])} **{i['camera']}** {i['label']} ({w('severity', n=i['severity'])}): {i['report']}")
        if pics.get("best"):
            lines.append(f"  ![]({pics['best']})")
    unv = [v for v in vs if v["unverified"]]
    if unv:
        lines += ["", "## " + w("unverified", n=len(unv))]
        for v in unv[:30]:
            lines.append(f"- {hm(v['t_from'])} {v['camera']} {v['label']} ({w('severity', n=v['severity'])}, c{v['confidence']:.1f}): "
                         f"{v['unverified']}" + (f" [{v['zoom'] or v['sheet']}]" if (v['zoom'] or v['sheet']) else ""))
        if len(unv) > 30:
            lines.append("- " + w("more", n=len(unv) - 30))
    ch = ledger.q("SELECT * FROM changes WHERE created BETWEEN ? AND ?", (t_from, t_to))
    if ch:
        lines += ["", "## " + w("changes")]
        for c in ch:
            lines.append(f"- {hm(c['created'])} {c['camera']} {c['what']}: {w('applied') if c['applied'] else w('not_applied')} "
                         f"{c['error'] or ''} ({c['reason']})")
    lines += ["", "## " + w("cost")]
    for model, cost, n in spend:
        lines.append("- " + w("calls", model=model, n=n, cost=cost))
    return "\n".join(lines) + "\n"
