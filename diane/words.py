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
    },
}


def w(key: str, **kw) -> str:
    table = WORDS.get(config.current().lang, WORDS["en"])
    return (table.get(key) or WORDS["en"][key]).format(**kw)


def span(seconds: float) -> str:
    return w("minutes", n=f"{seconds / 60:.0f}") if seconds >= 60 else w("seconds", n=f"{seconds:.0f}")
