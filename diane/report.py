"""What Diane tells the owner: a report file per day (data/reports/DAY.md) that grows as things happen, the
morning summary of the night, and alerts that cannot wait (data/alerts.jsonl, for a channel to pick up)."""
from __future__ import annotations

import json
import time
from collections import Counter

from . import config
from .ledger import day_of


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
    mark = "확인" if inc["confirmed"] else "기각"
    _append(f"### {hm(inc['t_from'])} {inc['camera']}: {inc['label']} (경중 {inc['severity']}, {mark}"
            f"{', 진행 중' if inc['ongoing'] else ''}{', 즉시 알림' if inc['notify_now'] else ''})\n"
            f"{inc['report']}\n\n" + (f"![{inc['camera']}]({pics.get('best')})" if pics.get("best") else ""),
            inc["t_from"])
    if inc["confirmed"] and inc["notify_now"]:
        with open(config.DATA / "alerts.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": inc["t_from"], "time": hm(inc["t_from"]), "camera": inc["camera"],
                                "severity": inc["severity"], "label": inc["label"], "report": inc["report"],
                                "picture": pics.get("best"), "incident": inc["id"]}, ensure_ascii=False) + "\n")


def episode(ep: dict, label: str, report: str, severity: int, notify_now: bool, sheet: str | None) -> None:
    mins = max(0.0, ep["t_last"] - ep["t_start"]) / 60
    _append(f"### {hm(ep['t_start'])}~{hm(ep['t_last'])[:5]} {ep['camera']}: {label} (경중 {severity}, {mins:.0f}분, "
            f"이벤트 {ep['events']}건, 첫눈 {ep['looks']}번{', 즉시 알림' if notify_now else ''})\n{report}\n\n"
            + (f"![{ep['camera']}]({sheet})" if sheet else ""), ep["t_start"])
    if notify_now:
        with open(config.DATA / "alerts.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": ep["t_start"], "time": hm(ep["t_start"]), "camera": ep["camera"],
                                "severity": severity, "label": label, "report": report, "picture": sheet,
                                "episode": ep["id"]}, ensure_ascii=False) + "\n")


def review(ledger, cam: str, out: dict) -> None:
    _append(f"### {hm(time.time())} 감독 검토: {cam}\n{out['summary']}\n\n"
            f"- 변경 이유: {out['reason']}\n"
            f"- Diane 무시 영역 {len(out['ignore'])}개, 감시 영역 {len(out['watch'])}개, 탐지기 관문 {out.get('vision_gate')}, 어휘 {len(out.get('vocab') or [])}개"
            + (f"\n- Sara 동작 영역 변경 요청: 무시 {len(out['sara_motion_ignore'])}개, 감시 {len(out['sara_motion_area'])}개"
               if out.get("change_sara") else ""))


def morning(ledger, t_from: float, t_to: float) -> str:
    """The summary of a stretch (the night) from the ledger alone: no model call."""
    lines = [f"# Diane: {time.strftime('%m-%d %H:%M', time.localtime(t_from))} ~ "
             f"{time.strftime('%m-%d %H:%M', time.localtime(t_to))}", ""]
    evs = ledger.q("SELECT camera, status FROM events WHERE received BETWEEN ? AND ? AND kind='motion'", (t_from, t_to))
    vs = ledger.q("SELECT * FROM verdicts WHERE created BETWEEN ? AND ?", (t_from, t_to))
    incs = ledger.q("SELECT * FROM incidents WHERE created BETWEEN ? AND ? ORDER BY t_from", (t_from, t_to))
    spend = ledger.q("SELECT model, SUM(cost), COUNT(*) FROM spend WHERE created BETWEEN ? AND ? GROUP BY model",
                     (t_from, t_to))
    by_cam = Counter(e["camera"] for e in evs)
    looked = Counter(v["camera"] for v in vs)
    real = Counter(v["camera"] for v in vs if v["real"])
    lines.append("| 카메라 | 동작 이벤트 | 모델이 본 것 | 진짜 | 주요 판단 |")
    lines.append("|---|---|---|---|---|")
    for cam, n in by_cam.most_common():
        top = Counter(v["label"] for v in vs if v["camera"] == cam and v["real"]).most_common(3)
        lines.append(f"| {cam} | {n} | {looked[cam]} | {real[cam]} | {', '.join(f'{k} {c}' for k, c in top)} |")
    lines.append("")
    eps = ledger.q("SELECT * FROM episodes WHERE status='closed' AND family='real' AND t_start BETWEEN ? AND ? "
                   "ORDER BY t_start", (t_from, t_to))
    lines.append(f"## 사건 {len(eps)}건 (진짜인 것, 이어진 이벤트를 하나로)")
    for e in eps:
        mins = max(0.0, e["t_last"] - e["t_start"]) / 60
        lines.append(f"- {hm(e['t_start'])[:5]}~{hm(e['t_last'])[:5]} **{e['camera']}** {e['label']} "
                     f"(경중 {e['severity']}, {mins:.0f}분, 이벤트 {e['events']}건)")
    conds = ledger.q("SELECT camera, COUNT(*), SUM(events), MIN(t_start), MAX(t_last) FROM episodes WHERE "
                     "status='closed' AND family='false' AND t_start BETWEEN ? AND ? GROUP BY camera ORDER BY 3 DESC",
                     (t_from, t_to))
    if conds:
        lines.append("")
        lines.append("## 오탐이 이어진 때 (빛, 바람, 비, 잡음)")
        for cam, n, evn, a, b in conds:
            lines.append(f"- {cam}: {n}번, 이벤트 {evn}건 ({hm(a)[:5]}~{hm(b)[:5]})")
    lines.append("")
    important = [i for i in incs if i["confirmed"] and i["severity"] >= 2]
    lines.append(f"## 관심 사건 {len(important)}건")
    for i in important:
        pics = json.loads(i["pictures"] or "{}")
        lines.append(f"- {hm(i['t_from'])} **{i['camera']}** {i['label']} (경중 {i['severity']}): {i['report']}")
        if pics.get("best"):
            lines.append(f"  ![]({pics['best']})")
    unv = [v for v in vs if v["unverified"]]
    if unv:
        lines += ["", f"## 확인 안 된 첫눈 판단 {len(unv)}건 (Haiku가 경중 2 이상으로 봤으나 Opus를 부르지 않음)"]
        for v in unv[:30]:
            lines.append(f"- {hm(v['t_from'])} {v['camera']} {v['label']} (경중 {v['severity']}, 확신 {v['confidence']:.1f}): "
                         f"{v['unverified']}" + (f" [{v['zoom'] or v['sheet']}]" if (v['zoom'] or v['sheet']) else ""))
        if len(unv) > 30:
            lines.append(f"- 외 {len(unv) - 30}건")
    ch = ledger.q("SELECT * FROM changes WHERE created BETWEEN ? AND ?", (t_from, t_to))
    if ch:
        lines += ["", "## 바뀐 설정"]
        for c in ch:
            lines.append(f"- {hm(c['created'])} {c['camera']} {c['what']}: {'적용' if c['applied'] else '미적용'} "
                         f"{c['error'] or ''} ({c['reason']})")
    lines += ["", "## 비용"]
    for model, cost, n in spend:
        lines.append(f"- {model}: {n}회, ${cost:.3f}")
    return "\n".join(lines) + "\n"
