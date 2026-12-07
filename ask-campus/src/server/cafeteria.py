"""학식(구내식당) 메뉴는 코드가 날짜로 골라 답한다 (sLLM을 쓰지 않음).

11/20: '학식 오늘 메뉴'를 물었더니(금요일) sLLM이 한 주 식단 중 화요일 메뉴를 골라 답했다.
식단은 날짜별로 나뉜 정해진 형식이라 통학버스 시간표처럼 코드가 오늘·내일·요일을 계산해서 고른다.

원문 형식 (사이트 수집 'cafeteria.do', 매일 다시 수집. 수집 자료에 그 날짜가 없으면 페이지를 바로 읽음):
  2026.11.16 ~ 2026.11.22 / 11.16 / 월 / [아산 중식] / : 백미밥 / /돈육김치찌개 … / [영동 석식] … / 11.17 / 화 / …
"""
import re
import time
from datetime import datetime, timedelta

import requests

from . import db
from ..ingest.fetch import USER_AGENT
from ..ingest.html_utils import cms_content, text_lines

LIVE_URL = "https://www.u1.ac.kr/u1/life/cafeteria.do"
LIVE_TTL = 30 * 60      # 학교 페이지를 다시 읽는 간격 (초)
LIVE_FAIL_TTL = 5 * 60  # 읽기에 실패했을 때 다시 시도하기까지
_live_cache: dict = {"at": 0.0, "ttl": 0, "data": None}

INTENT = ("학식", "식단", "구내식당", "중식", "석식", "급식")
MEAL_WORDS = ("메뉴", "점심", "저녁", "밥")
_WEEKDAYS = "월화수목금토일"
_RANGE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})\s*~\s*(\d{4})\.(\d{2})\.(\d{2})")
_DAY = re.compile(r"^(\d{2})\.(\d{2})$")
_SECTION = re.compile(r"^\[(아산|영동) (중식|석식)\]$")
_DAY_WORD = re.compile(r"([월화수목금토일])(?:요일|욜)")


def is_menu_question(question: str) -> bool:
    """학식 질문인가. '오늘 점심 뭐 나와?'처럼 '학식·메뉴'라는 말이 없어도 끼니 + '뭐 나와·뭐 먹·뭐야'면 학식으로 본다."""
    q = question.replace(" ", "")
    if any(w in q for w in INTENT):
        return True
    meal = any(w in q for w in ("점심", "저녁", "아침"))
    asks_food = any(w in q for w in ("메뉴", "뭐나와", "뭐나오", "뭐먹", "뭐야", "뭐임", "반찬", "식사"))
    return ("메뉴" in q and any(w in q for w in ("오늘", "내일", "요일"))) or (meal and asks_food)


def _load() -> tuple[tuple[str, str] | None, dict[str, dict[tuple[str, str], list[str]]]]:
    """수집해 둔 식단. (주간 시작·끝, {날짜: {(캠퍼스, 끼니): [메뉴…]}})"""
    with db.connect() as con:
        rows = con.execute("SELECT content FROM chunk WHERE source_url LIKE '%cafeteria%' ORDER BY rowid").fetchall()
    lines = []
    for r in rows:
        lines += [ln.strip() for ln in r["content"].split("\n")[1:] if ln.strip()]   # 첫 줄은 '[유원대] 학교 구내식당'
    return _parse(lines)


def _live() -> tuple[tuple[str, str] | None, dict] | None:
    """학교 구내식당 페이지를 지금 읽은 식단. 실패하면 None.

    12/01: 수집이 11/25에 멈춰 있어서, 학교 페이지에 이번 주 식단이 올라와 있는데도
    "아직 올라오지 않았습니다"라고 답했다. 수집한 식단이 물은 날짜를 포함하지 않으면 페이지를 직접 확인한다.
    """
    now = time.monotonic()
    if _live_cache["at"] and now - _live_cache["at"] < _live_cache["ttl"]:
        return _live_cache["data"]
    data = None
    try:
        resp = requests.get(LIVE_URL, headers={"User-Agent": USER_AGENT}, timeout=5)
        resp.raise_for_status()
        parsed = _parse(text_lines(cms_content(resp.content.decode("utf-8", errors="replace"))))
        if parsed[1]:
            data = parsed
    except Exception:
        data = None
    _live_cache.update(at=now, ttl=LIVE_TTL if data else LIVE_FAIL_TTL, data=data)
    return data


def _parse(lines: list[str]) -> tuple[tuple[str, str] | None, dict[str, dict[tuple[str, str], list[str]]]]:
    text = "\n".join(lines)
    m = _RANGE.search(text)
    week = (f"{m[1]}-{m[2]}-{m[3]}", f"{m[4]}-{m[5]}-{m[6]}") if m else None
    year = m[1] if m else str(datetime.now().year)
    days: dict[str, dict] = {}
    day, sec = None, None
    for ln in lines:
        if d := _DAY.match(ln):
            day, sec = f"{year}-{d[1]}-{d[2]}", None
            days[day] = {}
        elif day and (s := _SECTION.match(ln)):
            sec = (s[1], s[2])
            days[day][sec] = []
        elif day and sec and not ln.startswith("상기") and ln not in _WEEKDAYS:
            # 한 줄이 한 음식이다 (': 백미밥', '/야채샐러드*드레싱/음료'). 줄 안의 '/'는 음식 이름의 일부라 자르지 않는다
            item = re.sub(r"^[:/]\s*", "", ln).strip()
            if item:
                days[day][sec].append(item)
    return week, days


def _target(question: str, now: datetime) -> tuple[list[datetime], str]:
    """물은 날짜들과 설명. 이번 주면 그 주 평일 전체."""
    q = question.replace(" ", "")
    shift = 7 if ("다음주" in q or "담주" in q) else -7 if "지난주" in q else 0
    monday = now - timedelta(days=now.weekday()) + timedelta(days=shift)
    if m := _DAY_WORD.search(q):
        return [monday + timedelta(days=_WEEKDAYS.index(m[1]))], f"{m[1]}요일"
    if shift or "이번주" in q or "일주일" in q or "한주" in q:
        return [monday + timedelta(days=i) for i in range(5)], "그 주"
    if "모레" in q:
        return [now + timedelta(days=2)], "모레"
    if "내일" in q:
        return [now + timedelta(days=1)], "내일"
    if "어제" in q:
        return [now - timedelta(days=1)], "어제"
    return [now], "오늘"


def answer(question: str, campus: str | None, now: datetime) -> tuple[str, bool] | None:
    """학식 질문이면 (답 문장, 그날 식단을 찾았나). 식단 자료가 아예 없으면 None (일반 검색으로)."""
    week, days = _load()
    dates, label = _target(question, now)
    keys = [d.strftime("%Y-%m-%d") for d in dates]
    checked_live = False
    if not days or any(k not in days and (week is None or not week[0] <= k <= week[1]) for k in keys):
        live = _live()
        if live:
            week, days, checked_live = live[0], live[1], True
    if not days:
        return None
    q = question.replace(" ", "")
    meals = ["중식"] if ("점심" in q or "중식" in q) else ["석식"] if ("저녁" in q or "석식" in q) else ["중식", "석식"]
    # 12/03 피드백: 앱에서 아산을 골라 두고 '영동 학식'을 물으면 아산 식단이 나왔다. 질문에 캠퍼스 이름이 하나 있으면 그것을 따른다
    named = [c for c in ("아산", "영동") if c in q]
    if len(named) == 1:
        campus = named[0]
    campuses = [campus] if campus in ("아산", "영동") else ["아산", "영동"]
    out, found = [], False
    for d in dates:
        key = d.strftime("%Y-%m-%d")
        head = f"{d.month}월 {d.day}일({_WEEKDAYS[d.weekday()]})"
        if key not in days:
            if week and week[0] <= key <= week[1]:
                out.append(f"{head}에는 구내식당 식단이 없습니다.")
            elif week:
                span = f"{week[0][5:].replace('-', '.')}~{week[1][5:].replace('-', '.')}"
                if not checked_live:
                    # 학교 페이지를 확인하지 못했으면 '안 올라왔다'고 단정하지 않는다
                    out.append(f"{head} 식단을 확인하지 못했습니다. 저장된 식단은 {span} 주간입니다. "
                               f"학교 구내식당 페이지에서 확인해 주세요.")
                else:
                    out.append(f"{head} 식단은 아직 올라오지 않았습니다. 학교 페이지의 식단은 {span} 주간입니다."
                               if key > week[1] else f"{head} 식단은 학교 페이지에 남아 있지 않습니다. 지금 식단은 {span} 주간입니다.")
            continue
        # 11/21 사용자 요청: 한 줄에 날짜·캠퍼스·메뉴가 다 붙어 읽기 어려움 → 날짜를 제목으로, 끼니마다 한 줄
        block = [head + (f" {campuses[0]}" if len(campuses) == 1 else "")]
        for c in campuses:
            for meal in meals:
                items = days[key].get((c, meal))
                if items:
                    found = True
                    label = meal if len(campuses) == 1 else f"{c} {meal}"
                    block.append(f"· {label}: {', '.join(items)}")
        if len(block) > 1:
            out.append("\n".join(block))
    if not out:
        return None
    tail = "\n\n식단은 시장 수급 상황에 따라 달라질 수 있습니다." if found else ""
    return "\n\n".join(out) + tail, found
