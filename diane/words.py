"""Diane's own words in the reports and the gallery, in the site's language ([site] language: en or ko; any other
falls back to English). The models write their labels and reports in the site's language themselves."""
from __future__ import annotations

from . import config

WORDS = {
    "en": {
        "severity": "severity {n}", "confirmed": "confirmed", "rejected": "rejected", "ongoing": "ongoing",
        "notify_now": "told at once", "minutes": "{n} min", "seconds": "{n} s", "events": "{n} events",
        "looks": "{n} first looks", "plain": "{label} ({span}, {events})",
        "review": "supervisor's review: {camera}", "why": "why", "review_line":
            "Diane's ignore regions {ignore}, watch regions {watch}, vision gate {gate}, vocabulary {vocab} words",
        "sara_line": "asked to change Sara's motion regions: ignore {ignore}, area {area}",
        "table": "| camera | motion events | looked at | real | main verdicts |",
        "episodes": "Episodes: {n} (real ones, what went on as one)",
        "false_runs": "Stretches of false motion (light, wind, rain, noise)",
        "false_run": "{camera}: {n} times, {events} events ({a}~{b})",
        "of_interest": "Of interest: {n}", "unverified": "First looks not verified: {n} (severity 2 or more, "
        "the big model not called)", "more": "and {n} more", "changes": "Settings changed",
        "applied": "applied", "not_applied": "not applied", "cost": "Cost", "calls": "{model}: {n} calls, ${cost:.3f}",
        "gallery": "Diane: {day}", "gallery_none": "No real episode yet today.", "clip": "clip",
        "timelapse": "timelapse", "picture": "picture",
        "chat_no_model": "Diane runs without a model (dry run): only /today, /cameras and /look work.",
        "chat_budget": "Today's chat budget is used up; /today, /cameras and /look still work.",
        "chat_clip_failed": "(The clip of {camera} could not be made.)",
        "chat_marked": "episode {episode} marked {word}", "chat_right": "right", "chat_wrong": "wrong (severity 0)",
        "chat_noted": "noted for {camera}: {note}",
        "chat_today": "Today: {n} real episodes (the {shown} that matter most):", "chat_today_none":
            "No real episode yet today.",
        "chat_error": "Something went wrong while answering; it is in Diane's log.",
        "chat_look_which": "Which camera? {cameras}",
        "chat_voice_off": "Voice messages are not set up on this Diane ([chat] voice).",
        "chat_voice_failed": "The voice message could not be heard (Diane's log says why).",
        "chat_help": "I am Diane, I watch the cameras. Ask me in words (in a group: start with {names}, mention me "
            "or reply to one of my messages), by voice, or with a photo. Reply to an alert to ask about it or to "
            "correct me.\n/today  today's real episodes\n/look CAMERA  a picture now\n/cameras  the cameras",
    },
    "ko": {
        "severity": "경중 {n}", "confirmed": "확인", "rejected": "기각", "ongoing": "진행 중",
        "notify_now": "즉시 알림", "minutes": "{n}분", "seconds": "{n}초", "events": "이벤트 {n}건",
        "looks": "첫눈 {n}번", "plain": "{label} ({span}, {events})",
        "review": "감독 검토: {camera}", "why": "변경 이유", "review_line":
            "Diane 무시 영역 {ignore}개, 감시 영역 {watch}개, 탐지기 관문 {gate}, 어휘 {vocab}개",
        "sara_line": "Sara 동작 영역 변경 요청: 무시 {ignore}개, 감시 {area}개",
        "table": "| 카메라 | 동작 이벤트 | 모델이 본 것 | 진짜 | 주요 판단 |",
        "episodes": "사건 {n}건 (진짜인 것, 이어진 이벤트를 하나로)",
        "false_runs": "오탐이 이어진 때 (빛, 바람, 비, 잡음)",
        "false_run": "{camera}: {n}번, 이벤트 {events}건 ({a}~{b})",
        "of_interest": "관심 사건 {n}건", "unverified": "확인 안 된 첫눈 판단 {n}건 (첫눈이 경중 2 이상으로 봤으나 "
        "큰 모델을 부르지 않음)", "more": "외 {n}건", "changes": "바뀐 설정",
        "applied": "적용", "not_applied": "미적용", "cost": "비용", "calls": "{model}: {n}회, ${cost:.3f}",
        "gallery": "Diane: {day}", "gallery_none": "오늘은 아직 진짜 사건이 없습니다.", "clip": "영상",
        "timelapse": "타임랩스", "picture": "사진",
        "chat_no_model": "Diane이 모델 없이 돌고 있습니다(시험 실행): /today, /cameras, /look만 됩니다.",
        "chat_budget": "오늘의 대화 예산을 다 썼습니다. /today, /cameras, /look은 됩니다.",
        "chat_clip_failed": "({camera} 영상을 만들지 못했습니다.)",
        "chat_marked": "사건 {episode} 기록: {word}", "chat_right": "맞음", "chat_wrong": "틀림(경중 0)",
        "chat_noted": "{camera} 메모로 기록: {note}",
        "chat_today": "오늘 진짜 사건 {n}건 (중요한 {shown}건):", "chat_today_none": "오늘은 아직 진짜 사건이 없습니다.",
        "chat_error": "답하는 중에 문제가 생겼습니다. Diane 로그에 남겼습니다.",
        "chat_look_which": "어느 카메라요? {cameras}",
        "chat_voice_off": "이 Diane에는 음성 메시지가 설정되어 있지 않습니다([chat] voice).",
        "chat_voice_failed": "음성 메시지를 알아듣지 못했습니다(이유는 Diane 로그에).",
        "chat_help": "저는 카메라를 지켜보는 Diane입니다. 글, 음성, 사진으로 물어보세요(그룹에서는 {names}(으)로 "
            "시작하거나, 저를 멘션하거나, 제 메시지에 답장). 알림에 답장하면 그 사건에 대해 묻거나 바로잡을 수 "
            "있습니다.\n/today  오늘의 진짜 사건\n/look 카메라  지금 사진\n/cameras  카메라 목록",
    },
}


def w(key: str, **kw) -> str:
    table = WORDS.get(config.current().lang, WORDS["en"])
    return (table.get(key) or WORDS["en"][key]).format(**kw)


def span(seconds: float) -> str:
    return w("minutes", n=f"{seconds / 60:.0f}") if seconds >= 60 else w("seconds", n=f"{seconds:.0f}")
