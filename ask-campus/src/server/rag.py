"""질문 하나를 처리한다 (API 명세 1-2 서버 처리 순서).

1) FAQ(관리자가 등록한 답변)에서 거의 같은 질문을 찾으면 그 답변을 그대로 돌려줌
2) 아니면 청크를 검색해 기준 이상이면 sLLM이 근거만으로 답변
3) 근거가 없거나 sLLM이 "찾을 수 없습니다"라고 하면 답변 대기에 자동 등록 (FR-005, FR-028)

청크는 Chroma에서, FAQ·답변 대기는 SQLite vec 열에서 찾는다 (db.py 설명 참고).
"""
import json
import re
import time
import unicodedata
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timedelta

import numpy as np

from . import cafeteria, clarifier, config, db, departments, external, index, llm, readable

SOURCE_GAP = 0.04          # 출처로 보여 줄 근거의 점수 차이 한도

# 11/21 사용자 결정: 조교에게 넘기는 흐름을 없앴다. 못 찾은 질문은 관리 웹 '답변 대기'에 쌓이고 관리자가 답을 등록한다
NOT_FOUND_ANSWER = "해당 정보를 찾을 수 없습니다. 학교 홈페이지나 담당 부서에 문의해 주세요."


def _blob(vec: list[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def _nearest(con, sql: str, qvec: list[float]):
    """sql이 돌려준 행 중 vec이 질문과 가장 비슷한 행과 점수. 임베딩은 정규화돼 있어 내적 = 코사인."""
    rows = [r for r in con.execute(sql).fetchall() if r["vec"]]
    if not rows:
        return None, 0.0
    mat = np.stack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
    scores = mat @ np.asarray(qvec, dtype=np.float32)
    i = int(scores.argmax())
    return rows[i], float(scores[i])


def _campus_filter(campus: str | None) -> dict | None:
    return {"campus": {"$in": [campus, "공통"]}} if campus in ("영동", "아산") else None


def _sources_from_chunks(hits: list[dict]) -> list[dict]:
    """출처는 가장 비슷한 근거와 점수 차이가 작은 것만 보여 준다.
    (예: '등록금 환불 2/3선' 질문에 1/2선·5/6선 일정까지 출처로 나오던 문제)"""
    best = hits[0]["score"] if hits else 0
    hits = [h for h in hits if h["score"] >= best - SOURCE_GAP]
    # 12/07: 같은 공지의 본문·첨부 조각, 학과 게시판 재게시본이 각각 출처로 나와 화면에 같은 글이 세 번 보였다.
    # 첨부 표시와 학과 말머리를 뺀 공지 이름(또는 같은 주소)이 같으면 하나로 묶고, 제목은 첨부 표시 없이 보여 준다
    seen, out = set(), []
    for h in hits:
        m = h["meta"]
        title = (m.get("title") or "").split(" (첨부")[0]
        keys = {re.sub(r"^[^:]{2,12}:\s*", "", title), m.get("source_url") or title}
        if keys & seen:
            continue
        seen |= keys
        out.append({"title": title, "kind": "공지", "source_url": m.get("source_url"),
                    "menu_path": m.get("menu_path"), "collected_at": m.get("collected_at")})
    return out[:config.CONTEXT_K]


_WEEKDAYS = "월화수목금토일"


def _now() -> datetime:
    """현재 시각 (KST). 시험에서는 이 함수를 바꿔 시각을 정한다 (scripts/time_test.py)."""
    return datetime.now(db.KST)


def _now_text(now: datetime) -> str:
    """sLLM에 넘기는 현재 시각 (FR-003: 서버의 현재 날짜·시각을 함께 전달). 예: 2026년 10월 12일 (월요일) 07:37"""
    return f"{now:%Y년 %m월 %d일} ({_WEEKDAYS[now.weekday()]}요일) {now:%H:%M}"


def _day_type(question: str, now: datetime) -> tuple[str, bool]:
    """어느 시간표를 볼지: '평일' / '주말' / '방학'. 질문에 적힌 말을 먼저 보고, 없으면 오늘 요일로 정한다.
    두 번째 값은 질문에 날짜 종류가 직접 적혀 있었는지 (오늘이 아닌 날을 물으면 '다음 차' 계산을 하지 않음)."""
    if "방학" in question:
        return "방학", True
    if any(w in question for w in ("주말", "토요일", "일요일", "공휴일", "휴일")):
        return "주말", True
    if any(w in question for w in ("평일", "월요일", "화요일", "수요일", "목요일", "금요일", "학기 중")):
        return "평일", True
    # 11/21 사용자 요청: 학사일정의 방학 기간(예: '2026학년도 동계방학: 2026.12.16 ~ 2027.02.28')이면 방학 표,
    # 아니면 학기 중(월~금) 표. 토요일에 '(주말·공휴일·방학)' 페이지 표로 답해 방학 시간표처럼 보였다.
    # 학기 중 주말이면 주말/공휴일 표 (같은 사용자 지적: 주말 시간표가 따로 있는데 평일 표를 보여 주면 안 됨)
    if _in_vacation(now):
        return "방학", False
    return ("주말" if now.weekday() >= 5 else "평일"), False


_VACATION = re.compile(r"방학:\s*(\d{4})\.(\d{2})\.(\d{2})\s*~\s*(\d{4})\.(\d{2})\.(\d{2})")


def _in_vacation(now: datetime) -> bool:
    """수집한 학사일정의 '하계방학'·'동계방학' 기간 안인가. 학사일정이 없으면 학기 중으로 본다."""
    today = now.strftime("%Y-%m-%d")
    with db.connect() as con:
        rows = con.execute("SELECT content FROM chunk WHERE source_url LIKE '%academic-calendar%' "
                           "AND content LIKE '%방학:%'").fetchall()
    for r in rows:
        for m in _VACATION.finditer(r["content"]):
            if f"{m[1]}-{m[2]}-{m[3]}" <= today <= f"{m[4]}-{m[5]}-{m[6]}":
                return True
    return False


def _bus_table(hits: list[dict], question: str, now: datetime) -> tuple[list[str], list[dict]] | None:
    """가장 비슷한 근거가 통학버스 시간표면, 그 표의 청크를 모두 순서대로 이어 붙여 넘긴다.

    시간표는 행 단위로 여러 청크에 나뉘는데 청크끼리 점수가 거의 같아서(0.61~0.63), 상위 3개만 넘기면
    이른 시간 행이 빠질 수 있다 (예: 두정역 08:00이 있는 청크가 4위로 밀려 10:15를 답함).
    """
    if hits[0]["meta"].get("category") != "통학버스":
        return None
    # 11/22: '영동 기숙사 겨울방학에도 있을 수 있어요?'에 영동역 버스 시간표로 답했다 ('영동'이 '영동역'에 걸림)
    compact = question.replace(" ", "")
    if not _bus_intent(question) and not any(s in compact for s in clarifier._stops(None)):
        return None
    bus = [h for h in hits if h["meta"].get("category") == "통학버스"]
    day, _ = _day_type(question, now)

    def rank(h):
        header = h["document"].split("\n", 1)[0]
        weekend_page = "주말" in h["meta"].get("title", "")
        page_ok = weekend_page == (day in ("주말", "방학"))
        # 페이지 이름 '(주말·공휴일·방학)' 뒤의 표 이름만 본다. 11/20: 영동 '(방학 기간 …)' 표를 '방학중'이 아니라서
        # 주말 표로 잘못 골라 주말 첫차를 8:00(방학 표)으로 답했다
        table_ok = ("방학" in header.split("] ", 1)[-1]) == (day == "방학")
        return page_ok, table_ok, h["score"]

    best = max(bus, key=rank)
    header = best["document"].split("\n", 1)[0]
    with db.connect() as con:
        rows = con.execute("SELECT content FROM chunk WHERE source_url = ? ORDER BY rowid",
                           (best["meta"].get("source_url"),)).fetchall()
    # 검색에 걸린 표가 오늘에 맞지 않으면, 같은 페이지의 다른 표 중 맞는 표로 바꾼다
    # (11/21 토요일: 검색에 '방학중' 표만 걸려 주말인데 방학 시간표로 답했음)
    if not rank(best)[1]:
        for r in rows:
            h = r["content"].split("\n", 1)[0]
            if ("방학" in h.split("] ", 1)[-1]) == (day == "방학"):
                header = h
                break
    lines = [ln for r in rows if r["content"].split("\n", 1)[0] == header for ln in r["content"].split("\n")[1:]]
    if not lines:
        return None
    return ["\n".join([header] + lines)], [best]


_NEXT_HINTS = ("가장 빠른", "제일 빠른", "빠른 차", "다음", "지금", "방금", "이제", "곧")
_HHMM = re.compile(r"(\d{1,2}):(\d{2})")


# '학교 가는'·'아캠(→아산캠퍼스)'처럼 목적지로도 쓰여서, 다른 정류장이 있으면 무시
_GENERIC_STOPS = ("학교", "아산캠퍼스", "영동캠퍼스")


def _stop_of(key: str, question: str) -> str:
    """시간표 열 이름에서 질문에 나온 정류장 이름을 고른다. 없으면 ''.

    '(등교) 천안터미널 두정역' → '두정역', '아산캠퍼스 출발' → '아산캠퍼스',
    '(등교) 천안터미널 천안 터미널' → '천안터미널' (띄어 쓴 이름은 붙여서도 확인하고 더 긴 쪽을 씀)
    """
    tokens = [t for t in re.sub(r"\(.*?\)", " ", key).split() if t]
    if tokens and tokens[-1] in ("출발", "도착") and len(tokens) > 1:
        tokens = tokens[:-1]
    # '(등교) 천안터미널 천안터미널'처럼 같은 말이 두 번이면 붙이지 않는다 (11/20: '천안터미널천안터미널에서'로 답함)
    joined = "".join(dict.fromkeys(tokens[-2:]))
    names = [n for n in (joined, tokens[-1] if tokens else "") if len(n) >= 2]
    hit = [n for n in names if any(a in question for a in _aliases(n))]
    return max(hit, key=len) if hit else ""


def _aliases(name: str) -> list[str]:
    """'두정역' → ['두정역', '두정'], '천안터미널' → ['천안터미널', '터미널'].

    11/18: '두정에서 가장빠른 통학버스'를 정류장으로 못 알아봐 sLLM이 표를 읽다 운행 종료 칸을 놓쳤다.
    '캠퍼스'는 줄이지 않는다 ('아산'은 캠퍼스 이름으로 거의 모든 질문에 나옴).
    """
    out = [name]
    for suffix in ("역", "아파트", "마트"):
        if name.endswith(suffix) and len(name) - len(suffix) >= 2:
            out.append(name[: -len(suffix)])
    if name.endswith("터미널") and name != "터미널":
        out.append("터미널")
    return out


def _bus_intent(question: str) -> bool:
    # 시내버스는 학교 통학버스가 아니다 (11/22: '영동 시내버스 시간표'에 통학버스 시간을 답함)
    if "시내버스" in question.replace(" ", "") and "통학" not in question:
        return False
    return any(w in question for w in ("버스", "통학", "셔틀", "첫차", "막차", "차 시간", "몇 시 차", "빠른 차", "가는 차"))


def _timetable_query(question: str, table: str, now: datetime) -> dict | None:
    """질문에 정류장 이름이 있으면 그 정류장의 시간을 코드로 골라 답할 거리를 만든다 (sLLM을 쓰지 않음).

    2B 모델은 표에서 '현재 시각 이후 가장 가까운 시간'을 고르지 못했다 (07:37·08:10·10:00·13:00 모두 08:00으로 답함).
    목록을 넘겨도 시간을 빠뜨리거나 '남은 운행 없음'을 '정보 없음'으로 바꿔 말했고, 표 전체를 넘기면 19~40초가 걸렸다.
    시간표 조회는 답이 정해진 계산이라 코드가 한다. 종류: next(가장 빠른·다음), first(첫차), last(막차), all(전체 시간).
    """
    # 정류장에 '도착했다'는 질문은 보통 학교로 가는 차를 찾는다. 하교 표현이 있을 때만 하교 시간을 본다.
    direction = "하교" if any(w in question for w in ("하교", "학교에서", "집에", "집으로")) else "등교"
    found, stops = [], set()
    for row in table.split("\n")[1:]:
        segs = [x.split(": ", 1) for x in row.split(" / ") if ": " in x]
        # 영동 시간표는 회차를 '구분'으로 적고 호차가 등교·하교에 두 번 나온다 → '1회차, 1호차'로 한 번씩
        label = ", ".join(dict.fromkeys((v if v.endswith("호차") else f"{v}호차") if k == "호차" else f"{v}회차"
                                         for k, v in segs if k in ("회차", "구분", "호차")))
        for key, val in segs:
            stop = _stop_of(key, question)
            m = _HHMM.fullmatch(val.strip())
            if not m or not stop:
                continue
            if key.startswith(("(등교)", "(하교)")) and not key.startswith(f"({direction})"):
                continue
            found.append((int(m[1]) * 60 + int(m[2]), val.strip(), label, stop))
    stops = {f[3] for f in found}
    if stops - set(_GENERIC_STOPS):
        stops -= set(_GENERIC_STOPS)
        found = [f for f in found if f[3] in stops]
    if not stops:
        return None                      # 질문에 정류장이 없으면 일반 경로(sLLM)로
    found.sort()
    _, explicit_day = _day_type(question, now)
    compact = question.replace(" ", "")          # '가장빠른'처럼 붙여 써도 알아보게
    if "첫차" in compact and "막차" in compact:        # 되묻기 버튼 '첫차·막차'
        mode = "first_last"
    elif "첫차" in compact:
        mode = "first"
    elif "막차" in compact or "마지막" in compact:
        mode = "last"
    elif any(h.replace(" ", "") in compact for h in _NEXT_HINTS):
        mode = "first" if explicit_day else "next"   # 오늘이 아닌 날을 물으면 지금 시각과 비교하지 않음
    else:
        mode = "all"
    cur = now.hour * 60 + now.minute
    return {"mode": mode, "stops": sorted(stops), "direction": direction, "now": now, "found": found,
            "upcoming": [f for f in found if f[0] >= cur]}


def _table_name(header: str) -> str:
    """'[아산캠퍼스 통학버스 (학기 중)] 1,2호차 학기 중(월~금) 운행노선표 (45인승) (천안시내 …)' → 앞의 두 부분만"""
    name, _, rest = header.strip("[").partition("] ")
    rest = re.sub(r"\s*\([^)]*(운행|도착시간)[^)]*\)\s*$", "", rest)
    # 페이지 이름 '(주말·공휴일·방학)' 때문에 주말 표도 방학 표처럼 보였다 (11/21) → 표 이름에 맞는 말만 남긴다
    name = re.sub(r"\s*\(주말·공휴일·방학\)", "", name)
    return f"{name} {rest}".strip()


def _lab(label: str) -> str:
    """' (2회차, 2호차)'. 회차·호차가 없는 시간표면 괄호를 쓰지 않는다 (예전엔 '8:00 ()'로 나왔음)."""
    return f" ({label})" if label else ""


def _timetable_answer(q: dict, header: str) -> str:
    stop, d, now, found, up = "·".join(q["stops"]), q["direction"], q["now"], q["found"], q["upcoming"]
    if not found:
        text = f"{stop} {d} 시간이 이 시간표에 없습니다."
    # 11/21 사용자 요청: 한 줄에 다 붙어 있어 읽기 어려움 → 첫 줄에 답, 나머지는 한 줄에 하나씩
    elif q["mode"] == "next" and up:
        # 11/18 사용자 요청: '지금(03:13) 기준으로' 같은 현재 시각 표시는 빼고 답만 보여줌
        text = f"{stop}에서 가장 빠른 {d} 버스는 {up[0][1]}{_lab(up[0][2])}입니다."
        if len(up) > 1:
            text += f"\n· 다음 차: {up[1][1]}{_lab(up[1][2])}"
    elif q["mode"] == "next":
        text = (f"오늘({_WEEKDAYS[now.weekday()]}요일) {stop} {d} 버스는 모두 끝났습니다."
                f"\n· 이 시간표의 첫차: {found[0][1]}{_lab(found[0][2])}")
    elif q["mode"] == "first":
        text = f"{stop}에서 {d} 첫차는 {found[0][1]}{_lab(found[0][2])}입니다."
        if len(found) > 1:
            text += f"\n· 그다음 차: {found[1][1]}{_lab(found[1][2])}"
    elif q["mode"] == "last":
        text = f"{stop}에서 {d} 막차는 {found[-1][1]}{_lab(found[-1][2])}입니다."
    elif q["mode"] == "first_last":
        text = (f"{stop} {d} 첫차·막차입니다.\n· 첫차: {found[0][1]}{_lab(found[0][2])}"
                f"\n· 막차: {found[-1][1]}{_lab(found[-1][2])}")
    else:
        times = list(dict.fromkeys(f[1] for f in found))   # 같은 시간이 여러 호차로 나오면 한 번만
        groups = {"오전": [], "오후": [], "저녁": []}
        for t in times:
            h = int(t.split(":")[0])
            groups["오전" if h < 12 else "오후" if h < 18 else "저녁"].append(t)
        text = f"{stop} {d} 버스 시간입니다." + "".join(
            f"\n· {k}: {', '.join(v)}" for k, v in groups.items() if v)
    return text + f"\n\n기준: {_table_name(header)}\n도착 시간은 교통 상황에 따라 달라질 수 있습니다."


def register_pending(question: str, category: str | None, campus: str | None, qvec: list[float]) -> int:
    """비슷한 질문이 이미 대기 중이면 질문 수만 올리고, 아니면 새로 등록한다."""
    masked = db.mask(question)[:200]
    ts = db.now()
    with db.connect() as con:
        row, score = _nearest(con, "SELECT pending_id, vec FROM pending_question WHERE status = '대기'", qvec)
        if row is not None and score >= config.SAME_QUESTION:
            con.execute("UPDATE pending_question SET question_count = question_count + 1, last_asked_at = ? "
                        "WHERE pending_id = ?", (ts, row["pending_id"]))
            return row["pending_id"]
        cur = con.execute(
            "INSERT INTO pending_question (question, category, campus, first_asked_at, last_asked_at, expires_at, vec) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (masked, category, campus, ts, ts, db.expires_from(ts), _blob(qvec)))
        return cur.lastrowid


_DATE = re.compile(r"(20\d{2})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})")
_WHEN = ("언제", "날짜", "기간", "일정", "며칠", "몇 일", "마감", "까지", "시작", "아직", "지금도")
_AMOUNT_UNTIL = re.compile(r"(학점|번|회|명|개|살|시간|점|원|%)\s*까지")


def _asks_when(question: str) -> bool:
    """날짜·기간을 묻는가. '몇 학점까지', '몇 번까지'의 '까지'는 양을 묻는 말이라 빼고 본다.

    12/01 원인 분석: '학고 맞으면 수강신청 몇 학점까지 돼요?'를 날짜 질문으로 읽어
    학사일정(수강신청 기간)이 근거 자리를 차지하고 학사경고 규정(검색 2위)이 빠졌다.
    """
    return any(w in _AMOUNT_UNTIL.sub("", question) for w in _WHEN)


def _dates(text: str) -> list[str]:
    out = []
    for y, m, d in _DATE.findall(text):
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
            out.append(f"{y}-{int(m):02d}-{int(d):02d}")
    return out


def _series(title: str) -> str:
    """'2026학년도 2학기 복수전공 … 신청 공고' → 연도·학기·학과·말머리를 뺀 이름"""
    title = unicodedata.normalize("NFKC", title)       # '２０２５학년도 ２학기'처럼 전각 숫자로 쓴 제목
    t = re.sub(r"^[^:]{2,12}:\s*", "", title)
    # 12/07: 생활관 공지는 같은 모집 안내라도 '아산캠퍼스'·'3차 이용'이 붙었다 빠졌다 해서 2025년 식대(625,500원)가
    # 2026년 안내와 함께 근거로 들어갔다. 캠퍼스는 말머리에서 따로 구분하고, 차수·'이용'은 이름에서 뺀다
    campus = next((c for c in ("아산", "영동") if c in title), "")
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)|20\d{2}\s*(학년도|년도|년)?|[12]\s*학기|(아산|영동)(캠퍼스)?|\d+\s*차|이용"
               r"|[^가-힣A-Za-z]", "", t)
    return campus + "".join(sorted(t))  # '복수전공, 다전공, 부전공'과 '복수전공, 부전공, 다전공'을 같은 공지로


def _newest_of_series(question: str, hits: list[dict]) -> list[dict]:
    """해마다 올라오는 같은 공지는 가장 최근 것만 남긴다. 연도나 지난 일을 물으면 그대로 둔다.

    11/22: '복수전공 신청서 어디에 내요?'의 근거 3개가 2025-2, 2026-1, 2026-2 공고로 모두 같은 공지였다.
    또 묻지 않은 학과 사이트의 글(간호학과 자퇴 안내의 학과 전화번호)이 모든 학생에게 안내됐다 → 조금 내린다.
    """
    if re.search(r"20\d{2}|작년|지난|였|했어", question):
        return _drop_reposts(hits)
    best: dict[str, tuple[str, str, tuple]] = {}
    rare = _rare_title_words(question)

    def posted(h):
        m = re.search(r"게시일 (20\d{2}-\d{2}-\d{2})", h["document"][:300])
        return m[1] if m else ""

    def keys(title):
        # 12/08: 같은 사업인데 제목이 달라서('희망사다리Ⅰ유형(중소기업취업연계) 장학금 신청 안내' / '중소기업 취업연계(희망사다리1유형)
        # 장학 안내') 1학기 공지가 2학기 공지를 밀어냈다. 질문의 드문 낱말 2개 이상이 둘 다 제목에 있으면 같은 공지로 본다
        out = [_series(title)]
        t = unicodedata.normalize("NFKC", title).split(" (첨부")[0].replace(" ", "")
        shared = sorted(w for w in rare if w in t)
        if len(shared) >= 2 and _edition(title):
            out.append("Q:" + "|".join(shared))
        return [k for k in out if len(k) >= 8]
    for h in hits:
        title, d = h["meta"].get("title", ""), posted(h)
        for key in keys(title):
            if d and d > best.get(key, ("", "", ()))[0]:
                best[key] = (d, h["meta"].get("source_url", ""), _edition(title))
    out = []
    for h in hits:
        title, d = h["meta"].get("title", ""), posted(h)
        # 12/07: 학과 게시판에 같은 공지를 나중 날짜로 다시 올린 것(재게시)을 '새 판'으로 보고 본부 원본과 그 첨부를 지웠다
        # ('국가장학금 1차 신청자가 2차에 수정 가능?'의 답이 든 매뉴얼 조각이 1위였는데 빠짐). 연도·학기·차수가 다를 때만 옛 판이다
        if d and any(key in best and d < best[key][0][:10] and d[:7] != best[key][0][:7]
                     and _edition(title) != best[key][2] for key in keys(title)):
            continue
        dept = title.split(":", 1)[0]
        if dept in departments.DEPARTMENTS and dept not in question and departments.find_in(question) != dept:
            h = {**h, "score": h["score"] - 0.03}
        out.append(h)
    return _drop_reposts(sorted(out, key=lambda h: h["score"], reverse=True))


def _rare_title_words(question: str) -> set[str]:
    """질문 낱말 중 공지 제목 20개 이하에만 나오는 것 (사업 이름 같은 말). '장학금'·'신청'처럼 흔한 말은 뺀다."""
    words = {w for w in clarifier._tokens(question) if len(w) >= 2}
    if not words:
        return set()
    with db.connect() as con:
        return {w for w in words if con.execute(
            "SELECT count(DISTINCT source_url) FROM chunk WHERE instr(replace(title, ' ', ''), ?)", (w,)).fetchone()[0] <= 20}


def _edition(title: str) -> tuple:
    """공지의 판: 연도·학기·계절·차수 ('2027년 1학기 … 1차' → ('2027', '1학기', '1차'))"""
    t = unicodedata.normalize("NFKC", title).split(" (첨부")[0]
    return tuple(re.sub(r"\s", "", x) for x in re.findall(r"20\d{2}|[12]\s*학기|하계|동계|\d+\s*차", t))


def _drop_reposts(hits: list[dict]) -> list[dict]:
    """본문이 똑같은 조각(학과 게시판에 그대로 다시 올린 공지)은 한 번만 둔다.

    12/07: '기초학력증진 로그인 아이디?'의 근거 3자리 중 2자리가 본부 공지와 교수학습개발센터 재게시본(같은 본문)이라
    아이디 형식이 든 첨부 조각(3위)이 빠졌다. 첫 줄(게시판 이름·제목)만 다르고 본문은 같다.
    """
    seen, out = set(), []
    for h in hits:
        body = re.sub(r"\s+", "", h["document"].split("\n", 1)[-1])[:300]
        if len(body) >= 50 and body in seen:
            continue
        seen.add(body)
        out.append(h)
    return out


def _rerank(question: str, hits: list[dict], now: datetime) -> list[dict]:
    """날짜를 묻는 질문이면 이미 지난 일정은 내리고 다가오는 일정은 올린다. 대학원 자료는 '대학원'을 물을 때만.

    11/18: 사이트 전체를 넣었더니 '학위수여식 언제?'에 지난 2025학년도 행사 페이지가 1위로 올라오고,
    학부 질문에 대학원 학칙·등록 안내가 근거로 들어갔다.
    """
    if "대학원" not in question:
        hits = [h for h in hits if not h["meta"].get("title", "").startswith("대학원:")]
    hits = _newest_of_series(question, hits)
    if not _asks_when(question):
        return hits
    # 반년 넘게 지난 일정만 내린다. 올해 이미 지난 일정(하계 계절학기, 2학기 수강정정)을 묻는 질문도 있어서
    today, stale = now.strftime("%Y-%m-%d"), (now - timedelta(days=180)).strftime("%Y-%m-%d")
    # 11/21 페르소나 평가: '성적 정정 기간 언제임?'에 1학기(6월) 공지로, '1학기 복학 신청 언제?'에 2학기(7월) 복학 공고로 답했다.
    # 다가오는 학사일정(12.23 성적 정정, 2027.01.06 복학)이 검색은 됐지만 지난 공지와 점수가 비슷했다.
    # 과거형으로 묻지 않으면('언제였어', '했어') 반년 안에 지난 일정도 조금 내린다
    past_q = any(w in question for w in ("였", "었어", "했어", "했지", "지났", "작년", "지난"))
    # '1학기 복학'을 물었는데 제목이 '2학기 복학 공고'면 내린다 (같은 평가에서 2학기 공고로 답함)
    sem = re.search(r"([12])\s*학기", question)

    # 반년 안에 지난 일정은 '같은 종류의 다가오는 일정'이 후보에 있을 때만 내린다.
    # (회귀 평가: '하계 계절학기 기간', '봄내장학생 접수기간'처럼 지난 일정을 묻는 질문까지 내려가서 틀렸다)
    q_words = {t for t in clarifier._tokens(question) if len(t) >= 2}
    qual = [w for w in ("하계", "동계", "여름", "겨울", "1학기", "2학기") if w in question.replace(" ", "")]

    def _upcoming(x):
        ds = _dates(x["meta"].get("title", "") + " " + x["document"][:400])
        return bool(ds) and max(ds) >= today
    newer = [x["meta"].get("title", "") for x in hits if _upcoming(x)]

    def has_newer(title: str) -> bool:
        if any(w in title.replace(" ", "") for w in qual):
            return False                       # 질문이 '하계'·'1학기'처럼 그 일정을 콕 집었으면 내리지 않는다
        shared = {w for w in q_words if w in title}
        return any(shared & {w for w in q_words if w in t} for t in newer)

    def adjusted(h):
        title = h["meta"].get("title", "")
        base = h["score"]
        if sem and re.search(r"[12]\s*학기", title) and not re.search(sem[1] + r"\s*학기", title):
            base -= 0.04
        # '수강신청 기간'에 이미 끝난 동계 계절학기 수강신청으로 답했다 → 계절학기를 묻지 않으면 계절학기 공지는 맨 뒤로
        if "계절" in title and "계절" not in question:
            base -= 1.0
        # '하계'를 물었는데 '동계' 공지면 내린다 (반대도). 회귀 평가 '하계 계절학기 기간'에 동계 공지가 1·2위였음
        for want, other in (("하계", "동계"), ("동계", "하계"), ("여름", "겨울"), ("겨울", "여름")):
            if want in question and other in title and want not in title:
                base -= 0.06
        ds = _dates(title + " " + h["document"][:400])
        if not ds:
            return base
        if max(ds) >= today:
            return base + 0.05
        if max(ds) < stale:
            return base - 0.08
        return base - 0.04 if not past_q and has_newer(title) else base
    return sorted(hits, key=adjusted, reverse=True)


_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_PHONE = re.compile(r"(?<!\d)(\d{2,4})[-)\s]\s*(\d{3,4})-(\d{4})(?!\d)")
_WON = re.compile(r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d+)\s*(만\s*)?원")
_MD_ANS = re.compile(r"(?<!\d)(\d{1,2})월\s*(\d{1,2})일")
_MD_CTX = re.compile(r"(?<!\d)(\d{1,2})\s*(?:[./]|월)\s*(\d{1,2})(?!\d)")


_UNIT = re.compile(r"(\d+(?:\.\d+)?)(주(?!차|말|년|민|간업)|개월|학점|회(?!차|의)|%)")


def _grounded(answer: str, contexts: list[str]) -> bool:
    """답에 나온 시간·전화번호·금액·날짜(월일)가 근거에 모두 있는가.

    11/21 페르소나 평가: '도서관 운영시간?'에 근거(독서인증제 공지, 도서관 회원가입 Q&A)에 없는
    '평일 09:00~22:00, 주말 09:00~17:00'을 지어냈다. 값이 근거에 없으면 그 값을 쓴 문장은 내보내지 않는다.
    """
    ctx = " ".join(contexts)
    flat = re.sub(r"\s+", "", ctx)
    ctx_times = {(int(h), m) for h, m in _TIME.findall(ctx)}
    ctx_times |= {(int(h), "00") for h in re.findall(r"(?<!\d)(\d{1,2})\s*시(?!간)", ctx)}   # 근거 '24시' = 답 '24:00'
    if any((int(h), m) not in ctx_times for h, m in _TIME.findall(answer)):
        return False
    if any(f"{b}-{c}" not in flat for _, b, c in _PHONE.findall(answer)):
        return False
    # 금액은 숫자 전체가 근거에 있어야 한다. 12/07: 식대 칸의 '-'를 '0원'으로 읽었는데 '590,000원'의 0에 걸려 통과했다
    nums = flat.replace(",", "")
    for num, man in _WON.findall(answer):
        if not re.search(rf"(?<!\d){re.escape(num.replace(',', ''))}(?!\d)", nums):
            return False
    # 기간·학점·횟수 (11/22: 국가장학금 입금을 '심사 완료 후 1~2주', 편입생 졸업에 '교양 필수 11학점'을 지어냄)
    if any(f"{n}{u}" not in flat for n, u in _UNIT.findall(re.sub(r"\s+", "", answer))):
        return False
    ctx_md = {(int(m), int(d)) for m, d in _MD_CTX.findall(ctx)}
    # '2026. 09. 10(목) 11:00 ~ 11(금) 24:00'처럼 끝나는 날은 월을 빼고 쓴다 → 같은 달의 '11(' '11일'도 인정
    months = {m for m, _ in ctx_md}
    days = {int(d) for d in re.findall(r"(?<![\d.])(\d{1,2})\s*(?:\(|일)", ctx)}
    return all((int(m), int(d)) in ctx_md or (int(m) in months and int(d) in days) for m, d in _MD_ANS.findall(answer))


# 11/22: '전자출결 비번 까먹었는데'에 옛 Q&A의 초기 비밀번호 규칙을 알려 줬다. 누구나 남의 계정에 들어갈 수 있는 정보라 막는다
# '아이디(학번), 비밀번호 입력' 같은 로그인 순서는 남기고, 비밀번호가 무엇인지 알려 주는 문장만 막는다
_PW_RULE = re.compile(r"(비밀번호|비번|패스워드|password|(?<![a-z])pw(?![a-z])).{0,25}(학번|주민|생년월일|뒷\s*(번호|자리)|동일|같습니다|초기\s*값|기본\s*값|설정되어)"
                      r"|(초기|기본)\s*(비밀번호|비번)", re.I)
PW_ANSWER = "비밀번호를 잊었으면 전산지원센터에 문의해 주세요. 보안을 위해 초기 비밀번호는 안내하지 않습니다."


def _hide_password(answer: str) -> str:
    parts = re.split(r"(?<=[다요]\.)\s+|\n+", answer)
    keep = [p for p in parts if not _PW_RULE.search(p)]
    if len(keep) == len(parts):
        return answer
    return "\n".join([p for p in keep if p.strip() and len(p) > 12] + [PW_ANSWER])


_SENT_END = re.compile(r"(?<=[다요]\.)\s+|\n+")


def _keep_grounded(answer: str, contexts: list[str]) -> str:
    """근거에 없는 값이 든 문장만 뺀다. 남는 게 없으면 빈 문자열 (→ 근거없음).

    회귀 평가: '등록금 반 돌려받을 수 있는 마지막 날'에 '90일 이내' 문장은 맞고 '2027년 2월 28일까지'는 지어낸 값이었다.
    """
    if _grounded(answer, contexts):
        return answer
    keep = [p for p in _SENT_END.split(answer) if p.strip() and _grounded(p, contexts)]
    has_value = [p for p in keep if re.search(r"\d", p)]
    return "\n".join(keep) if has_value else ""


def _stale_note(question: str, answer: str, used: list[dict], now: datetime) -> str:
    """일정을 묻는데 근거가 모두 반년 넘게 지난 자료면, 몇 년도 자료인지 앞에 밝힌다.

    11/21 페르소나 평가: '축제 언제야'에 2025학년도 축제 공지 하나로 '9월 30일 13시부터'라고 올해 일정처럼 답했다.
    """
    qa = [h for h in used if h["meta"].get("category") == "Q&A"]
    if used and used[0]["meta"].get("category") == "Q&A" and len(qa) == len(used):
        year = max((d[:4] for h in qa for d in _dates(h["document"][:300])), default="")
        if year and int(year) < now.year:
            return f"학교 Q&A의 지난 답변({year}년까지)을 바탕으로 한 내용이라 지금과 다를 수 있어요.\n{answer}"
    # '최대 몇 학기까지'처럼 규정을 묻는 말에는 붙이지 않는다 (같은 평가: 휴학 규정 답에 '2023년 자료'가 붙음)
    if not any(w in question for w in ("언제", "날짜", "일정", "며칠", "몇 일")):
        return answer
    each = [_dates(h["meta"].get("title", "") + " " + h["document"][:400]) for h in used]
    if not all(each):          # 날짜 없는 규정·FAQ가 근거에 있으면 '지난 자료'라고 하지 않는다 (11/22: 군휴학 '상시' 규정)
        return answer
    ds = [d for x in each for d in x]
    stale = (now - timedelta(days=180)).strftime("%Y-%m-%d")
    if not ds or max(ds) >= stale:
        return answer
    return f"올해 일정은 아직 올라오지 않았어요. 가장 최근 자료({max(ds)[:4]}년) 기준으로 알려 드려요.\n{answer}"


_CLUB_LIST = ("뭐있", "뭐 있", "뭐가 있", "목록", "종류", "어떤", "알려", "몇 개", "몇개", "있어", "있나", "추천", "신청할",
              "밖에", "다른", "전부", "전체", "모든", "더 있", "또 있")
# 동아리 전체를 묻는 말. 이때는 sLLM보다 먼저 동아리현황으로 답한다
# (11/24 질문 기록: '동아리가 그거밖에 없니'에 sLLM이 종교 분과 둘만 답함. 동아리는 19개)
_ALL_CLUBS = re.compile(r"밖에\s*없|다른\s*(동아리|건|거|것)|더\s*있|또\s*있|전부|전체|모든")
# 분과를 가리키는 말 → 동아리현황의 분과 이름에 들어 있는 말
_CLUB_GROUP = {"운동": "체육", "체육": "체육", "스포츠": "체육", "종교": "종교", "신앙": "종교", "공연": "공연",
               "예술": "공연", "음악": "공연", "밴드": "공연", "학술": "학술", "공부": "학술", "봉사": "봉사"}


def _dorm_site(question: str) -> tuple[str, list[dict]] | None:
    """'기숙사 홈페이지 링크' → 수집한 생활관 사이트 주소. 주소는 각 조각의 출처에만 있고 본문에 없어 sLLM이 답하지 못했다 (12/07)."""
    # '기숙사 주소'는 위치를 묻는 말일 수 있어 '주소'만으로는 답하지 않는다 ('사이트 주소'·'홈페이지 주소'는 위 낱말로 걸린다)
    if not re.search(r"기숙사|생활관", question) or not re.search(r"홈페이지|사이트|링크|url", question, re.I):
        return None
    with db.connect() as con:
        row = con.execute("SELECT collected_at FROM chunk WHERE source_url LIKE 'https://housing.u1.ac.kr/%' "
                          "ORDER BY collected_at DESC LIMIT 1").fetchone()
    if row is None:
        return None
    root = "https://housing.u1.ac.kr/"
    src = [{"title": "유원대학교 생활관", "kind": "학교 홈페이지", "source_url": root, "menu_path": None,
            "collected_at": row["collected_at"], "label": "유원대학교 생활관 홈페이지"}]
    return f"생활관(기숙사) 홈페이지는 {root} 입니다. 영동·아산캠퍼스 생활관 공지와 모집·입관 안내가 올라옵니다.", src


def _club_list(question: str) -> tuple[str, list[dict]] | None:
    """동아리 목록 질문은 동아리현황(분과별 목록)에서 코드로 답한다.

    11/21 페르소나 평가: '학교 동아리 뭐있냐 지금 신청할만한거 아산'에 sLLM이 종교 분과 둘(C.C.C, S.F.C)만 답했다.
    '운동 동아리'처럼 분과를 말하면 그 분과만, 아니면 전체 분과를 보여 준다. 동아리 하나를 물으면(이름이 있으면) 일반 검색으로.
    """
    if "동아리" not in question or not any(w in question for w in (*_CLUB_LIST, *_CLUB_GROUP)):
        return None
    with db.connect() as con:
        row = con.execute("SELECT content, source_url, menu_path, collected_at FROM chunk "
                          "WHERE title = '동아리현황' LIMIT 1").fetchone()
        names = [r["title"].split(": ", 1)[-1] for r in
                 con.execute("SELECT DISTINCT title FROM chunk WHERE title LIKE '동아리: %'").fetchall()]
    if row is None or any(n and n.lower() in question.lower() for n in names):
        return None
    groups = [ln.strip() for ln in row["content"].split("\n") if re.match(r"^\S.*분과:", ln.strip())]
    if not groups:
        return None
    want = {v for k, v in _CLUB_GROUP.items() if k in question}
    total = re.search(r"(\d+)개의 동아리", row["content"])
    if want:
        picked = [g for g in groups if any(w in g.split(":")[0] for w in want)]
        if not picked:
            return None
        text = "\n".join(f"· {g}" for g in picked)
    else:
        head = f"동아리는 모두 {total[1]}개이고, 분과별로 다음과 같습니다." if total else "분과별 동아리입니다."
        text = head + "\n" + "\n".join(f"· {g}" for g in groups)
    src = [{"title": "동아리현황", "kind": "학교 홈페이지", "source_url": row["source_url"], "menu_path": row["menu_path"],
            "collected_at": row["collected_at"], "label": "유원대: 동아리현황"}]
    return text + "\n\n모집 시기와 가입 방법은 총동아리연합회(명현관 2층)에 문의해 주세요.", src


def _with_club_summary(hits: list[dict]) -> list[dict]:
    """동아리 하나하나의 조각이 걸리면, 분과별 동아리 목록(요약 조각)을 맨 앞에 붙인다.

    11/19: '운동 동아리 뭐 있어?'에 동아리 조각 3개만 넘어가 족구동아리가 빠졌다. 목록 질문은 요약이 있어야 다 답한다.
    """
    if not any(h["meta"].get("title", "").startswith("동아리:") for h in hits[:3]):
        return hits
    if any(h["meta"].get("title") == "동아리현황" for h in hits[:3]):
        return hits
    with db.connect() as con:
        row = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, campus, category "
                          "FROM chunk WHERE title = '동아리현황' LIMIT 1").fetchone()
    if row is None:
        return hits
    summary = {"id": row["chunk_id"], "score": hits[0]["score"], "document": row["content"],
               "meta": {"title": row["title"], "category": row["category"], "campus": row["campus"] or "공통",
                        "source_url": row["source_url"], "menu_path": row["menu_path"] or "",
                        "collected_at": row["collected_at"]}}
    return [summary] + [h for h in hits if h["id"] != row["chunk_id"]]


# 검색에서 뺄 말투 (뜻이 없는 말이 붙으면 점수가 기준 0.55 밑으로 떨어진다)
_CHAT_WORDS = set("아직 맞지 맞아 맞나요 받아 받나 받나요 쉬는 날 혹시 그럼 근데 그거 이거 진짜 혹시나 거 건가 건가요 인가요 "
                  "있음 함 하나 하나요 해 해요 돼 되나 되나요 됨 임 야 요".split())
_TWO_Q = re.compile(r"(언제|얼마|몇\s*\S*|어디|누구)(이고|고|이랑|랑|하고)\s+")


# 학생이 쓰는 말 → 학교 자료에 적힌 이름. 맞으면 그 이름을 붙여서 찾는다
# 12/08: '동생이랑 같은 학교 다니면 받는 장학금 있어?'에 '한 가정 두 학생 장학금' 공지가 15위(0.575)라 근거에 못 들어갔다
_SCHOOL_TERMS = [
    (re.compile(r"(동생|형제|자매|남매|누나|언니|오빠|친형).{0,12}(같은\s*학교|같이\s*다니|함께\s*다니|둘\s*다|같이\s*재학|같은\s*대학)"),
     "한 가정 두 학생 장학금"),
]


def _with_school_term(question: str) -> str | None:
    terms = [t for pat, t in _SCHOOL_TERMS if pat.search(question) and t not in question]
    return f"{question} ({', '.join(terms)})" if terms else None


def _search_hits(question: str, qvec: list[float], where: dict | None) -> list[dict]:
    """검색 + 학교 용어 붙이기 + 연락처 질문이면 같은 공지의 전화번호 조각 넣기."""
    expanded = _with_school_term(question)
    if expanded:
        question, qvec = expanded, index.embed([expanded])[0]
    hits = _with_contact_chunk(question, _search_hits_base(question, qvec, where))
    fare = _bus_fare_hits(question)
    if fare:
        ids = {h["id"] for h in fare}
        hits = fare + [h for h in hits if h["id"] not in ids]
    return hits


_FARE = re.compile(r"요금|얼마|무료|유료|공짜|돈\s*(내|받|드)|비용|운임")


def _bus_fare_hits(question: str) -> list[dict]:
    """통학버스 요금을 물으면 '통학버스 … (무료)'가 적힌 가장 최근 학교 안내 조각을 근거 맨 앞에 넣는다.

    12/08: '통학버스 요금은 얼마야?'에 학과 공지의 시내버스(70번) 요금(교통카드 800원)으로 답했다.
    통학버스 시간표 페이지에는 요금이 없고, 무료라는 말은 모집요강·교통편안내에만 있다(검색 9위 이하).
    """
    c = question.replace(" ", "")
    if not (any(w in c for w in ("통학버스", "셔틀", "스쿨버스")) and _FARE.search(question)):
        return []
    with db.connect() as con:
        r = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, category FROM chunk "
                        "WHERE instr(content, '통학버스') AND instr(content, '(무료)') ORDER BY posted_at DESC LIMIT 1").fetchone()
    if not r:
        return []
    return [{"id": r["chunk_id"], "score": 1.0, "document": r["content"],
             "meta": {"title": r["title"], "category": r["category"], "campus": "공통", "source_url": r["source_url"],
                      "menu_path": r["menu_path"] or "", "collected_at": r["collected_at"]}}]


_CONTACT_Q = re.compile(r"전화|연락처|문의처|문의\s*번호|어디(로|에)\s*문의")
_CONTACT_WORDS = {"전화", "전화번호", "번호", "연락처", "문의", "문의처", "신청", "알려줘", "알려", "어디", "어디로", "어디에", "주세요"}


def _contact_line(text: str, words: list[str]) -> bool:
    """질문 낱말 바로 뒤(같은 줄 15자 안)에 전화번호가 있나. '조기졸업 : 043-740-1053'"""
    return any(re.search(re.escape(w) + r"[^\n]{0,15}?" + _PHONE.pattern, text) for w in words)


def _with_contact_chunk(question: str, hits: list[dict]) -> list[dict]:
    """연락처 질문: 그 일의 번호가 적힌 근거를 맨 앞에 두고, 다른 번호만 적힌 근거는 근거 자리에서 뺀다."""
    out = _contact_first(question, hits)
    if out is hits or not _CONTACT_Q.search(question):
        return out
    words = _contact_words(question)
    if not (out and _contact_line(out[0]["document"], words)):
        return out
    # 12/08 A25: 그 일의 번호(043-740-1053) 조각을 맨 앞에 넣어도, 같이 들어간 리플릿 조각의 '대표번호 043-740-1114'로 답했다.
    # A40도 같은 모양(옛 공지 '다른 문의 … 5822'). 그 일과 상관없는 번호만 있는 조각은 근거 자리에서 뒤로 보낸다
    k = config.CONTEXT_K
    keep = [h for h in out if _contact_line(h["document"], words) or not _PHONE.search(h["document"])]
    rest = [h for h in out if h not in keep]
    return keep[:k] + rest + keep[k:]


def _contact_words(question: str) -> list[str]:
    return [w for w in {_JOSA.sub("", t) for t in re.findall(r"[가-힣A-Za-z]{2,}", question)}
            if len(w) >= 2 and w not in _CONTACT_WORDS and w not in _CHAT_WORDS and w not in clarifier.FILLER]


def _contact_first(question: str, hits: list[dict]) -> list[dict]:
    """연락처를 묻는데 근거 자리에 그 일의 전화번호가 없으면, 검색된 공지의 다른 조각 중 그 번호가 적힌 것을 넣는다.

    12/08: '조기졸업 신청 문의 전화번호'에 조기졸업 공고의 첨부(신청서) 조각만 근거로 가서,
    본문 '문의사항: … 조기졸업 : 043-740-1053' 대신 대표번호(1114)로 답했다. 본문 조각은 16위였다.
    """
    if not hits or not _CONTACT_Q.search(question):
        return hits
    words = _contact_words(question)
    k = config.CONTEXT_K
    if not words:
        return hits
    good = [h for h in hits[:k] if _contact_line(h["document"], words)]
    if good:
        # 12/08: '아산캠퍼스 생활관 신청 문의 전화번호'에 1위인 2025 하계 공지('다른 문의 … 041-536-5822')로 답했다.
        # 2·3위 동계 공지에는 '생활관 (☎ 041-536-5823)'처럼 그 일 바로 뒤에 번호가 있었다 → 그런 근거를 앞으로
        return good + [h for h in hits[:k] if h not in good] + hits[k:]
    ids = {h["id"] for h in hits}
    for pos, h in enumerate(hits[:config.TOP_K]):
        url = h["meta"].get("source_url")
        if not url:
            continue
        with db.connect() as con:
            rows = con.execute("SELECT chunk_id, title, content FROM chunk WHERE source_url = ? ORDER BY rowid", (url,)).fetchall()
        sib = next((r for r in rows if r["chunk_id"] not in ids and _contact_line(r["content"], words)), None)
        if sib:
            new = {**h, "id": sib["chunk_id"], "document": sib["content"], "meta": {**h["meta"], "title": sib["title"]}}
            # 그 일의 번호가 적힌 조각이 첫 근거가 되게 한다 (12/08 A40: 2위 공지의 번호 조각을 2위에 넣었더니 1위 옛 공지 번호로 답함)
            at = 0 if not _contact_line(hits[0]["document"], words) else min(pos, k - 1)
            return hits[:at] + [new] + [x for x in hits[at:] if x["id"] != sib["chunk_id"]]
    return hits


def _search_hits_base(question: str, qvec: list[float], where: dict | None) -> list[dict]:
    """검색. 질문 두 개를 한 문장에 물으면 나눠서 찾고, 아무것도 안 걸리면 말투를 뺀 핵심어로 한 번 더 찾는다.

    11/21 페르소나 평가
    - '1학기 수강신청 언제고 등록금 납부는 언제야?': 근거 3개가 모두 수강신청 쪽이라 등록금을 다른 공지로 답했다
    - '선관위 지원 아직 받아?'(0.51), '신정 쉬는 날 맞지?'(0.52): 맞는 자료가 1위인데 기준 0.55에 못 미쳐 근거없음
    """
    if _TWO_Q.search(question):
        first, second = _split_two(question)        # '1학기 … 언제고 등록금은 언제야' → 둘째 질문도 1학기로
        a = _ranked_hits(index.embed([first])[0], where, first)
        b = _ranked_hits(index.embed([second])[0], where, second)
        if a and b:
            # 두 질문의 근거를 번갈아 넣는다 (근거는 앞에서 CONTEXT_K개만 sLLM에 넘어감)
            out, seen = [], set()
            for pair in zip(a + [None] * len(b), b + [None] * len(a)):
                for h in pair:
                    if h and h["id"] not in seen:
                        seen.add(h["id"])
                        out.append(h)
            return out
    hits = _ranked_hits(qvec, where, question)
    core = " ".join(t for t in re.findall(r"[가-힣A-Za-z0-9]+", question) if t not in _CHAT_WORDS
                    and not re.fullmatch(r".+(지|야|어|아|냐|니)", t) or t in clarifier.TOPICS)
    kw = _keyword_hits(core or question, where)
    if not kw:
        return hits
    if not hits:
        return _rerank(question, kw, _now())[:config.TOP_K]
    # 검색 결과에 없던, 드문 핵심어가 제목에 그대로 든 공지를 같은 점수로 후보에 넣고 날짜로 다시 줄 세운다
    # ('선관위 지원 아직 받아?': 검색엔 2025학년도 공고만, 2027학년도 신청 안내는 0.52로 빠졌음)
    ids = {h["id"] for h in hits}
    extra = [{**h, "score": hits[0]["score"]} for h in kw if h["id"] not in ids][:2]
    return _rerank(question, hits + extra, _now())


_CAL = re.compile(r"^\[학사일정\] (.+?): (\d{4})\.(\d{2})\.(\d{2}) ~ (\d{4})\.(\d{2})\.(\d{2})")


def _calendar_answer(question: str, hits: list[dict], now: datetime) -> tuple[str, list[dict]] | None:
    """날짜를 묻는데 1위 근거가 질문과 맞는 학사일정 한 줄이면 sLLM 없이 그 날짜로 답한다.

    11/22 페르소나 평가: '수강신청 기간'에 1위 근거가 '2027학년도 제 1학기 수강신청: 2027.02.15 ~ 02.19'였는데
    sLLM이 2위 일반 안내('학사일정에 명시된 기간')를 보고 '추후 공지'라고 답했다.
    질문의 핵심어가 일정 이름에 절반 이상 들어 있고, 다가오는 일정이거나 과거형으로 물은 경우만 쓴다.
    """
    if not hits or not _asks_when(question) or _TWO_Q.search(question):
        return None
    m = _CAL.match(hits[0]["document"])
    if not m:
        return None
    name = m[1]
    words = [t for t in clarifier._tokens(question) if len(t) >= 2 and not any(w in t for w in _WHEN)]
    flat = name.replace(" ", "")
    # 핵심어가 모두 일정 이름에 있어야 한다 (회귀 평가: '2학기 중간고사'에 '제 2학기 기말고사', '환불 2/3선'에 '1/2선'으로 답함)
    if not words or not all(w in flat for w in words):
        return None
    if any(f not in flat for f in re.findall(r"\d+/\d+", question)):
        return None
    today = now.strftime("%Y-%m-%d")
    start, end = f"{m[2]}-{m[3]}-{m[4]}", f"{m[5]}-{m[6]}-{m[7]}"
    past_q = any(w in question for w in ("였", "었어", "했어", "했지", "지났", "작년", "지난"))
    if end < today and not past_q:
        return None

    def ko(y, mo, d):
        return f"{int(y)}년 {int(mo)}월 {int(d)}일"
    if start == end:
        when = ko(m[2], m[3], m[4])
    else:
        until = ko(m[5], m[6], m[7]) if m[5] != m[2] else f"{int(m[6])}월 {int(m[7])}일"
        when = f"{ko(m[2], m[3], m[4])}부터 {until}까지"
    last = next((c for c in reversed(name) if "가" <= c <= "힣"), "가")
    batchim = (ord(last) - 0xAC00) % 28 != 0
    topic = "은" if batchim else "는"
    if end < today:
        tense = "이었습니다" if when.endswith("일") else "였습니다"
    else:
        tense = "입니다"
    return f"{name}{topic} {when}{tense}.", hits[:1]


_REFUND = re.compile(r"^\[학사일정\] 등록금 환불 (\d)/(\d)선: (\d{4})\.(\d{2})\.(\d{2})")


# '반 돌려받'의 '반'만 고른다 ('반환'의 '반'은 아님)
_REFUND_RATIO = [(re.compile(r"반(?=돌려|만|을|이|정도|환불)|절반|1/2|2분의1|50%"), "2분의 1"),
                 (re.compile(r"2/3|3분의2"), "3분의 2"), (re.compile(r"5/6|6분의5"), "6분의 5")]


def _refund_answer(question: str, now: datetime) -> tuple[str, list[dict]] | None:
    """'지금 자퇴하면 등록금 얼마나 돌려받아요?' → 학사일정의 환불선(5/6, 2/3, 1/2) 중 오늘에 해당하는 것.

    날짜를 비교하는 계산이라 sLLM에 맡기지 않는다 (11/22 평가에서 못 답함). 특정 비율·날짜를 물으면 일반 경로로.
    """
    c = question.replace(" ", "")
    if "계절" in c:          # 계절학기 환불은 정규학기 환불선과 기준이 다르다 (_season_refund_hits)
        return None
    if not (("등록금" in c or "학비" in c) and any(w in c for w in ("환불", "돌려받", "반환"))):
        return None
    with db.connect() as con:
        rows = con.execute("SELECT title, content, source_url, menu_path, collected_at, category, chunk_id FROM chunk "
                           "WHERE title LIKE '학사일정: 등록금 환불%'").fetchall()
    lines = sorted((f"{m[3]}-{m[4]}-{m[5]}", f"{m[2]}분의 {m[1]}", r) for r in rows if (m := _REFUND.match(r["content"])))
    today = now.strftime("%Y-%m-%d")
    sem = [x for x in lines if abs((datetime.strptime(x[0], "%Y-%m-%d") - now.replace(tzinfo=None)).days) <= 100]
    if not sem:
        return None
    ko = lambda d: f"{int(d[5:7])}월 {int(d[8:10])}일"
    ratio = next((r for pat, r in _REFUND_RATIO if pat.search(c)), None)
    if ratio:
        # 12/08: '등록금 반 돌려받을 수 있는 마지막 날 언제야'가 일반 경로로 가서 등록안내 페이지를 보고 '2월 18일'이라 답했다.
        # 비율을 콕 집어 물으면 학사일정의 그 환불선 날짜를 그대로 답한다
        x = next((x for x in sem if x[1] == ratio), None)
        if not x:
            return None
        text = f"등록금의 {ratio}을 돌려받을 수 있는 마지막 날은 {ko(x[0])}입니다."
        text += "\n· 장학금을 받았으면 금액이 달라질 수 있으니 학생처에 확인해 주세요."
        r = x[2]
        return text, [{"id": r["chunk_id"], "score": 1.0, "document": r["content"],
                       "meta": {"title": r["title"], "category": r["category"], "campus": "공통", "source_url": r["source_url"],
                                "menu_path": r["menu_path"] or "", "collected_at": r["collected_at"]}}]
    if not any(w in c for w in ("지금", "오늘", "자퇴하면", "휴학하면", "그만두면")) or re.search(r"\d/\d|마지막", c):
        return None
    nxt = next((x for x in sem if x[0] >= today), None)
    if nxt:
        text = f"오늘 기준으로 자퇴하면 등록금의 {nxt[1]}을 돌려받을 수 있습니다 ({ko(nxt[0])}까지)."
        after = [x for x in sem if x[0] > nxt[0]]
        text += (f"\n· 그 뒤 {ko(after[0][0])}까지: {after[0][1]}" if after else f"\n· {ko(nxt[0])}이 지나면 돌려받지 못합니다.")
    else:
        text = f"이번 학기 환불 기간({ko(sem[-1][0])}까지)이 지나 등록금을 돌려받지 못합니다."
    text += "\n· 장학금을 받았으면 금액이 달라질 수 있으니 학생처에 확인해 주세요."
    r = (nxt or sem[-1])[2]
    hit = {"id": r["chunk_id"], "score": 1.0, "document": r["content"],
           "meta": {"title": r["title"], "category": r["category"], "campus": "공통", "source_url": r["source_url"],
                    "menu_path": r["menu_path"] or "", "collected_at": r["collected_at"]}}
    return text, [hit]


def _graduation_answer(question: str) -> tuple[str, list[dict]] | None:
    """졸업 요건·학점 충족 질문은 '졸업' 규정 페이지의 문장을 그대로 보여 준다.

    11/22 평가: '4학년 1학기에 120학점 채웠는데 졸업 가능?'에 근거(정규학기 8학기)가 있는데도 sLLM이 '가능합니다'라고 답했다.
    졸업을 잘못 안내하면 피해가 커서 판단을 맡기지 않는다. 유예·조기졸업·증명서·논문 질문은 일반 경로로.
    """
    c = question.replace(" ", "")
    if "졸업" not in c or any(w in c for w in ("유예", "조기졸업", "증명서", "논문", "예정", "학위수여", "졸업식", "대학원", "사진", "앨범")):
        return None
    if not (any(w in c for w in ("요건", "조건", "기준", "뭐채", "뭘채", "채워야", "필요한거")) or ("학점" in c and any(
            w in c for w in ("채웠", "채우면", "다들", "가능", "바로졸업")))):
        return None
    with db.connect() as con:
        rows = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, category FROM chunk "
                           "WHERE title = '유원대: 졸업' ORDER BY rowid").fetchall()
    text = re.sub(r"\s+", " ", " ".join(r["content"] for r in rows))
    sem = re.search(r"정규학기 이수\(([^)]*)\)", text)
    gpa = re.search(r"졸업 당시 평점평균 [\d.]+ 이상", text)
    credit = re.search(r"17학번 이후 신ㆍ편입생 120학점 이상", text)
    if not (sem and gpa and credit):
        return None
    out = ["졸업하려면 아래를 모두 갖춰야 합니다. 학점만 채웠다고 바로 졸업되지는 않습니다.",
           f"· 정규학기 이수: {sem[1]}", f"· 졸업 학점: {credit[0]} (학번마다 다름)", "· 학과별 졸업논문 합격", f"· {gpa[0]}"]
    if "편입" in c:
        out.append("· 편입생: 수료학년의 교양과목은 이수한 것으로 인정되고, 전공 최저 이수학점은 편입 학년과 학번에 따라 다릅니다.")
    out.append("\n본인이 충족했는지는 학과 사무실이나 교무처에 확인해 주세요.")
    r = rows[0]
    return "\n".join(out), [{"id": r["chunk_id"], "score": 1.0, "document": r["content"],
                             "meta": {"title": r["title"], "category": r["category"], "campus": "공통",
                                      "source_url": r["source_url"], "menu_path": r["menu_path"] or "",
                                      "collected_at": r["collected_at"]}}]


# 답을 못 찾았을 때 어디에 물을지. 번호는 학교 홈페이지 안내(증명서발급, 국제교류원, 생활관 페이지)에서 확인한 것만 적는다
_CONTACTS = [
    (("기숙사", "생활관"), "생활관 (043-744-4557)"), (("유학생", "비자", "외국인", "TOPIK", "토픽", "교환학생"), "국제교류원 (043-740-1361)"),
    (("장학", "국가근로", "U1STAR", "학자금", "동아리", "축제", "학생증", "봉사"), "학생처 학생감동본부"),
    (("로그인", "비밀번호", "비번", "오피스", "office", "전자출결", "와이파이", "이메일", "LMS", "홈페이지"), "전산지원센터"),
    (("도서관", "열람실"), "도서관"), (("취업", "인턴", "자격증"), "취창업지원센터"),
    (("휴학", "복학", "전과", "자퇴", "제적", "재입학", "졸업", "성적", "학점", "수강", "재수강", "계절", "증명서", "전공", "교양", "편입", "학사"),
     "교무처 (043-740-1053)"),
    (("등록금", "납부", "환불"), "학생처 학생감동본부"),
]


def _not_found_with_contact(question: str) -> str:
    c = question.replace(" ", "").lower()
    who = next((name for words, name in _CONTACTS if any(w.lower() in c for w in words)), None)
    return NOT_FOUND_ANSWER if who is None else f"{NOT_FOUND_ANSWER}\n· 이 내용은 {who}에 문의하면 됩니다."


def _grams(text: str) -> set[str]:
    s = re.sub(r"[^0-9A-Za-z가-힣]", "", text).lower()
    return {s[i:i + 3] for i in range(len(s) - 2)}


_ENDING_GRAMS = set().union(*(_grams(w) for w in (
    "합니다 됩니다 입니다 있습니다 없습니다 했습니다 같습니다 바랍니다 가능합니다 하시면 하세요 해야 합니다 "
    "다음과 같습니다 확인하시기 문의하시기").split()))


def _cited(question: str, answer: str, used: list[dict]) -> list[dict]:
    """sLLM이 실제로 가져다 쓴 근거만 남긴다 (출처 표시용).
    12/07: 'AI 소프트웨어 학과 링크좀'에 답은 '관련링크' 공지만 썼는데, 근거로 같이 넘어간 '(주) 다우기술'
    (본문 '관련 링크')·'새로운 학과 홈페이지 메인'까지 출처로 나왔다.
    답에서 질문에 없는 글자 3개 묶음(흔한 말끝 제외)이 각 근거에 몇 개 들어 있는지 세서,
    3개 이상이거나 가장 많이 겹친 근거의 절반 이상인 것은 남긴다. 확실히 안 쓴 근거만 뺀다는 뜻이다"""
    target = _grams(answer) - _grams(question) - _ENDING_GRAMS
    counts = [len(target & _grams(h["document"])) for h in used]
    best = max(counts, default=0)
    if best == 0:
        return used
    return [h for h, c in zip(used, counts) if c >= 3 or c >= best / 2]


# 말끝(열려·진행돼·걸린·제외되는·확인하나)과 묻는 말(얼마·무엇인가)은 명사가 아니라 고르지 않는다
_REL_TIME = {"내년", "올해", "작년", "이번", "다음", "지난", "금년", "이번주", "다음주", "다음달", "이번달", "오늘", "내일", "어제"}
_VERBISH = re.compile(r"[아어지야요줘함까냐니게고데서면며려돼된린는나]$|인가$|^(얼마|무엇|언제|어디|누구|몇|뭐)")
_FOREIGN = re.compile(r"TOPIK|토픽|TOEFL|IELTS|유학생|외국인")


def _topic_missing(question: str, contexts: list[str], scores: list[float] | None = None) -> str | None:
    """질문의 드문 명사(자료 60조각 이하에 나오는 말)가 근거 3개 어디에도 없으면 그 낱말을 돌려준다.
    단, 그 낱말이 어떤 자료의 제목에 있거나(주제어), 근거가 모두 기준 점수(MIN_SCORE) 아래일 때만.
    (검색 측정·재학생 질문 299개 중 정답이 근거에 있는데 막힌 것: 조건 없이 11개('첫차', '시상금' 등) → 이 조건으로 0개)

    12/08: '학생증 잃어버렸는데 재발급 어디서 함?'에 졸업장 분실 Q&A·증명서 FAQ를 보고 'e증명서 발급 메뉴에서 재발급'을 지어냈고,
    '학교에서 프린트 어디서 뽑아?'에 성적증명서 인쇄 Q&A로 답했다. 근거에 '학생증'·'프린트'가 한 번도 없었다.
    """
    if scores and max(scores) >= 0.8:
        return None      # 학사일정·규정 페이지처럼 확실히 맞는 근거(0.9)가 있으면 말이 달라도 막지 않는다 ('졸업식' ↔ '학위수여식')
    joined = re.sub(r"\s", "", " ".join(contexts))
    for t in clarifier._tokens(question):
        w = _JOSA.sub("", t)
        if len(w) < 2 or w in clarifier.FILLER or w in _CHAT_WORDS or w in _CONTACT_WORDS or w in _WHEN or w in _REL_TIME \
                or _ENDING.search(w) or _VERBISH.search(w) or re.search(r"\d", w) or w in joined:
            continue
        with db.connect() as con:
            n = con.execute("SELECT count(*) FROM chunk WHERE instr(content, ?)", (w,)).fetchone()[0]
            titled = n and con.execute("SELECT 1 FROM chunk WHERE instr(title, ?) LIMIT 1", (w,)).fetchone()
        weak = bool(scores) and max(scores) < config.MIN_SCORE
        if 1 <= n <= 60 and (titled or weak):
            return w
    return None


def _llm_checked(question: str, contexts: list[str], used: list[dict], now: datetime) -> str:
    """sLLM 답 + 근거에 없는 값이면 근거없음 + 지난 자료면 연도 표시."""
    if _topic_missing(question, contexts, [h.get("score", 1.0) for h in used]):
        return NOT_FOUND_ANSWER
    text = llm.answer(question, contexts, _now_text(now))
    if text and not llm.is_not_found(text) and _FOREIGN.search(text) and not _FOREIGN.search(question):
        # 12/08: '성적장학금 받으려면 평점 몇 점?'에 외국인 유학생 성적장학금 조건(평점 3.5, TOPIK 4급)으로 답했다
        return NOT_FOUND_ANSWER
    if text and not llm.is_not_found(text):
        text = _keep_grounded(text, contexts)
        text = _stale_note(question, text, used, now) if text else NOT_FOUND_ANSWER
    return text


# 학사 규정 페이지: 질문에 이 말이 있으면 그 페이지에서 질문과 가장 가까운 조각을 근거 맨 앞에 넣는다.
# 11/22 Q&A 바탕 평가: '지금 자퇴하면 등록금 얼마 돌려받아요?'에 환불 기준(등록안내)이, '120학점 채우면 졸업?'에 졸업 기준이
# 근거에 없었다. 규정 페이지는 길고 여러 내용이 섞여 임베딩 점수가 낮고, 말투가 비슷한 옛 Q&A에 밀린다.
_RULE_PAGES = [
    (("환불", "돌려받", "반환"), "유원대: 등록안내"),
    (("졸업유예", "졸업요건", "졸업", "편입생"), "유원대: 졸업"),
    (("휴학", "복학", "자퇴", "재입학", "전과", "제적"), "유원대: 학적변동"),
    (("학사경고",), "유원대: 학사경고"),
    (("이의신청", "성적이상", "성적정정"), "유원대: 성적열람 및 이의신청"),
    (("상대평가", "성적평가", "학점비율"), "유원대: 성적평가"),
    (("계절학기",), "유원대: 계절학기"),
    (("증명서", "영수증", "납입증명"), "유원대: 증명서발급"),
    (("수강신청", "수강정정"), "유원대: 수강신청안내"),
    (("장학금두개", "장학금중복", "중복수혜", "둘다받", "장학금원칙"), "유원대: 장학금지급원칙"),
    (("등록금납부", "등록금안내"), "유원대: 등록안내"),
]


# 질문에 이 말이 있고 날짜를 물으면, 학사일정에서 그 이름이 든 다가오는 일정을 근거 맨 앞에 넣는다
_EVENTS = [(("복학",), "복학"), (("재입학",), "재입학"), (("수강정정",), "수강정정"), (("수강신청",), "수강신청"),
           (("성적정정", "성적이의", "이의신청", "성적확인"), "성적 확인 및 정정"), (("등록금",), "등록"),
           (("졸업식", "학위수여"), "학위수여"), (("기말",), "기말고사"), (("중간고사",), "중간고사"), (("개강",), "개강"), (("계절학기",), "계절학기")]


def _upcoming_event(question: str) -> list[dict]:
    """11/22: '다음 학기 등록금 언제 내요?', '3월에 복학하려는데 신청 언제?'에 학사일정이 근거에 없어 날짜를 못 알려 줬다."""
    compact = question.replace(" ", "")
    if not _asks_when(question) and not any(w in compact for w in ("이의신청", "성적정정")):
        return []
    if any(w in compact for w in ("환불", "돌려", "반환", "분할", "였", "했어", "지난", "작년")):
        return []
    key = next((k for words, k in _EVENTS if any(w in compact for w in words)), None)
    if key is None:
        return []
    sem = re.search(r"([12])\s*학기", question)
    today = _now().strftime("%Y-%m-%d")
    with db.connect() as con:
        rows = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, category FROM chunk "
                           "WHERE title LIKE '학사일정:%' AND title LIKE ?", (f"%{key}%",)).fetchall()
    best = None
    for r in rows:
        m = _CAL.match(r["content"])
        if not m or "환불" in m[1] or (key == "등록" and not re.search(r"등록$", m[1])):
            continue
        if sem and re.search(r"[12]\s*학기", m[1]) and not re.search(sem[1] + r"\s*학기", m[1]):
            continue
        end = f"{m[5]}-{m[6]}-{m[7]}"
        if end >= today and (best is None or end < best[0]):
            best = (end, r)
    if best is None:
        return []
    r = best[1]
    return [{"id": r["chunk_id"], "score": 0.9, "document": r["content"],
             "meta": {"title": r["title"], "category": r["category"], "campus": "공통", "source_url": r["source_url"],
                      "menu_path": r["menu_path"] or "", "collected_at": r["collected_at"]}}]


_JOSA = re.compile(r"(에서|에게|으로|까지|부터|이랑|하고|은|는|이|가|을|를|에|도|로|의|랑|과|와|요)$")
_ENDING = re.compile(r"(은데|는데|인데|한데|싶어|싶은|해야|하면|해서|했는|하는|나요|까요|어요|아요|해요|돼요|되나|되요|ㄴ데|였는|었는)$|^싶")


def _rare_word_hits(question: str, qvec: list[float], where: dict | None, hits: list[dict]) -> list[dict]:
    """질문의 드문 낱말(강의계획서 등)이 검색된 근거에 하나도 없으면, 그 낱말이 든 조각 중 가장 가까운 것을 넣는다.

    11/22: '강의계획서 어디서 봐요?'의 근거에 강의계획서라는 말이 없는데도 다른 게시판으로 답했다.
    """
    top = " ".join(h["document"] for h in hits[:config.CONTEXT_K])
    for w in sorted({_JOSA.sub("", t) for t in re.findall(r"[가-힣A-Za-z]{3,}", question)}, key=len, reverse=True):
        # 12/01: '조기졸업 하고 싶은데 …'의 '싶은데'를 드문 낱말로 보고 그 말이 든 '취업계 문의' Q&A를 근거로 넣었다.
        # 말끝(…은데·…해야·…나요)은 무엇을 묻는지 나타내지 않으니 고르지 않는다
        if len(w) < 3 or w in clarifier.FILLER or w in _CHAT_WORDS or w in top or _ENDING.search(w):
            continue
        with db.connect() as con:
            n = con.execute("SELECT count(*) FROM chunk WHERE instr(content, ?)", (w,)).fetchone()[0]
        if 1 <= n <= 40:
            found = [h for h in index.search("chunks", qvec, 2, where, contains=w) if h["score"] >= config.MIN_SCORE - 0.03
                     and not any((h["meta"].get("source_url") or "").endswith(x) for x in _EXCLUDE.get())]
            if found:
                return found[:1]
    return []


def _season_refund_hits(question: str) -> list[dict]:
    """계절학기 환불·수강취소 질문이면 가장 최근 계절학기 수강 안내(첨부 PDF)의 일정·환불 조각을 돌려준다.

    환불 기준(학사규정 제57조: 수업개시일 전 전액, 1/3 경과 전 2/3 …)과 수업 시작일이 이 안내에만 있다.
    학과 게시판에 같은 글이 다시 올라오므로 본부 공지를 먼저 쓴다.
    """
    c = question.replace(" ", "")
    if "계절" not in c or not any(w in c for w in ("환불", "돌려받", "반환", "취소")):
        return []
    with db.connect() as con:
        rows = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, category, posted_at "
                           "FROM chunk WHERE title LIKE '%계절학기 시간표 및 수강신청 안내 (첨부:%' "
                           "AND (content LIKE '%수업 진행%' OR content LIKE '%환불%' OR content LIKE '%반환하지%') "
                           "ORDER BY posted_at DESC, rowid").fetchall()
    if not rows:
        return []
    main = [r for r in rows if ": " not in r["title"].split(" (첨부")[0]] or rows   # '초등특수교육과: …' 같은 재게시 제외
    newest = [r for r in main if r["posted_at"] == main[0]["posted_at"]]
    return [{"id": r["chunk_id"], "score": 1.0, "document": r["content"],
             "meta": {"title": r["title"], "category": r["category"], "campus": "공통", "source_url": r["source_url"],
                      "menu_path": r["menu_path"] or "", "collected_at": r["collected_at"]}}
            for r in newest[:config.CONTEXT_K - 1]]


_SEASON_RULE = re.compile(r"^\s*[가나다라]\.\s*(수업개시일[^:：]*?)\s*[:：]\s*(.+?)\s*$")
_SEASON_START = re.compile(r"계절학기 수업 진행\s*:\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})")


def _season_refund_answer(question: str) -> tuple[str, list[dict]] | None:
    """계절학기 환불 기준을 안내문 문장 그대로 보여 준다.

    12/07 확인: 근거(가. 수업개시일 전: 전액 / 나. 1/3 경과 전: 2/3 …)를 넘겨도 sLLM이 '전액 환불은 1/3 경과 전까지'로 잘못 읽었다.
    """
    hits = _season_refund_hits(question)
    if not hits:
        return None
    lines = "\n".join(h["document"] for h in hits).splitlines()
    rules = [m for ln in lines if (m := _SEASON_RULE.match(ln))]
    if not rules:
        return None
    start = next((m for ln in lines if (m := _SEASON_START.search(ln))), None)
    name = re.search(r"\d{4}학년도 [동하]계 계절학기", hits[0]["meta"]["title"])
    law = " 학사 규정 제57조에 따라" if any("제57조" in ln for ln in lines) else ""
    out = [f"{name[0] if name else '계절학기'} 수강을 취소하면{law} 이렇게 환불합니다."]
    out += [f"· {m[1].strip()}: {m[2].strip()}" for m in rules]
    if start:
        out.append(f"전액을 돌려받으려면 수업 시작일({start[1]}. {int(start[2])}. {int(start[3])}.) 전에 수강을 취소해야 합니다.")
    if any("수강취소원 제출일 기준" in ln for ln in lines):
        out.append("환불 기준은 수강취소원을 낸 날로 정합니다.")
    return "\n".join(out), hits


def _rule_hits(question: str, qvec: list[float]) -> list[dict]:
    # 12/01: '조기졸업 언제까지 신청?'에 '졸업' 규정 페이지(0.55)가 앞에 고정되어 신청 공고(검색 2위, 0.70)가 빠졌다.
    # 조기졸업은 '부·복수전공' 페이지와 학기별 공고에 있다
    compact = re.sub("졸업식|졸업앨범|졸업사진|조기졸업", "", question.replace(" ", ""))
    out = []
    for words, title in _RULE_PAGES:
        if any(w in compact for w in words):
            out += index.search("chunks", qvec, 1, {"title": title})
        if len(out) >= 2:
            break
    return out


def _split_two(question: str) -> tuple[str, str]:
    m = _TWO_Q.search(question)
    first, second = question[:m.end(1)], question[m.end():]
    sem = re.search(r"[12]\s*학기|\d{4}학년도", first)
    if sem and not re.search(r"[12]\s*학기|\d{4}학년도", second):
        second = f"{sem[0]} {second}"
    return first, second


def _keyword_hits(core: str, where: dict | None) -> list[dict]:
    """제목 키워드 검색. 임베딩은 짧은 키워드 질문에 점수가 낮다 ('신정' 0.53, '선거관리위원회' 0.54, 기준 0.55).

    제목 10개 이하에만 나오는 드문 핵심어가 모두 제목에 든 조각만, 최근 게시 순.
    자료에 아예 없는 말이 하나라도 있으면 아무것도 돌려주지 않는다 (없는 걸 물었는데 엉뚱한 공지로 답하지 않게).
    """
    conds = where.get("$and", [where]) if where else []
    if any("category" in c for c in conds):
        return []
    campus = next((c["campus"]["$in"] for c in conds if "campus" in c), None)
    words = [w for w in core.split() if len(w) >= 2 and w not in clarifier.FILLER and w not in _WHEN]
    if not words:
        return []
    found: dict[str, dict] = {}
    rare = 0
    with db.connect() as con:
        for w in words:
            rows = con.execute("SELECT chunk_id, title, content, source_url, menu_path, collected_at, campus, category, "
                               "posted_at FROM chunk WHERE title LIKE ? AND category != 'Q&A' LIMIT 11", (f"%{w}%",)).fetchall()
            if not rows:
                return []          # 자료에 한 번도 안 나오는 말('비자', '와이파이')을 물으면 키워드로 찾지 않는다
            if len(rows) > 10:
                continue           # 흔한 말('지원', '신청')은 고르는 데 쓰지 않는다
            rare += 1
            for r in rows:
                if campus and r["campus"] not in (*campus, None, ""):
                    continue
                h = found.setdefault(r["chunk_id"], {"id": r["chunk_id"], "n": 0, "posted": r["posted_at"] or "",
                                                     "score": config.MIN_SCORE, "document": r["content"],
                                                     "meta": {"title": r["title"], "category": r["category"],
                                                              "campus": r["campus"] or "공통", "source_url": r["source_url"],
                                                              "menu_path": r["menu_path"] or "",
                                                              "collected_at": r["collected_at"]}})
                h["n"] += 1
    # 드문 말이 모두 제목에 든 것만
    ranked = sorted((h for h in found.values() if rare and h["n"] == rare), key=lambda h: h["posted"], reverse=True)
    return ranked[:config.TOP_K]


_STUDENT_POST = re.compile(r"/(reinstatement|proud-alumni|compliment|counsel|communication|petition|suggest|modification|open)"
                           r"\.do", re.I)


def _ranked_hits(qvec: list[float], where: dict | None, question: str = "") -> list[dict]:
    """공식 자료(공지·학사일정·통학버스·동아리·FAQ)를 먼저, 학생 Q&A는 최대 1개만 붙인다.

    11/18: Q&A를 넣었더니 질문 모양이 비슷한 Q&A가 상위 1~3위를 다 차지해서,
    날짜가 적힌 학사일정·공지가 sLLM에 못 갔다 (계절학기 기간, 조기졸업 전화번호 등).
    """
    def search(cond):
        w = {"$and": [where, cond]} if where else cond
        # 후보를 넉넉히 받는다: 학생 게시판 글('복학 신청합니다' 여러 개)이 후보를 채워 학사일정이 빠지는 일이 있었음
        hits = [h for h in index.search("chunks", qvec, config.TOP_K * 5, w) if h["score"] >= config.MIN_SCORE
                and not any((h["meta"].get("source_url") or "").endswith(x) for x in _EXCLUDE.get())]
        return _rerank(question, hits, _now())[:config.TOP_K]

    official = search({"category": {"$ne": "Q&A"}})
    # 학생이 쓴 게시판 글(복학 신청·칭찬·상담 등)은 공식 자료가 아니라 Q&A처럼 최대 1개만 쓴다.
    # 11/21: '1학기 복학 신청 언제?'에 학생 글 '복학 신청합니다'가 2위로 들어와 학사일정(2027.01.06)을 밀어냈다
    stop_named = any(s in question.replace(" ", "") for s in clarifier._stops(None))
    if not _bus_intent(question) and not stop_named:      # 버스를 묻지 않았으면 시간표는 근거에서 뺀다
        official = [h for h in official if h["meta"].get("category") != "통학버스"]
    student = [h for h in official if _STUDENT_POST.search(h["meta"].get("source_url", ""))]
    official = _with_club_summary([h for h in official if h not in student])
    qna = sorted(search({"category": "Q&A"}) + student, key=lambda h: h["score"], reverse=True)
    cal_top = any(h["meta"].get("title", "").startswith("학사일정:") for h in official[:2])
    season = _season_refund_hits(question)
    if season:
        # 12/07 피드백: '계절학기 등록금 전액 환불 마감?'에 정규학기 '등록금 환불 5/6선(9/30)'으로 답했다
        official = [h for h in official if not h["meta"].get("title", "").startswith("학사일정: 등록금 환불")]
    front = season or ([] if cal_top and _asks_when(question) else _rule_hits(question, qvec))
    front = (_upcoming_event(question) + front)[:config.CONTEXT_K - 1] or _rare_word_hits(question, qvec, where, official + qna)
    if front:
        ids = {h["id"] for h in front}
        others = [h for h in official if h["id"] not in ids]
        # 앞에 고정하는 근거(다가오는 학사일정, 규정 페이지)는 한 자리만 확실히 준다. 둘째 자리는 고정 근거와
        # 검색 1위 중 점수가 높은 쪽. 12/01 원인 분석: '복학 신청 기간 놓쳤는데 제적되나요?'에 학사일정·학적변동이
        # 두 자리를 다 차지해 검색 1위인 '어떤 경우 제적처리 될 수 있나요?' FAQ(0.74)가 빠졌다.
        # 단, 질문 낱말로 고른 규정 페이지 두 개('복학'+'수강신청' → 학적변동·수강신청안내)는 둘 다 둔다.
        # 같은 날 회귀 확인: '복학 신청 전에 수강신청 먼저 해도 돼요?'의 답('복학처리 후 수강신청')이 둘째 규정 페이지에 있었다
        second = front[1:2]
        event_first = front[0]["meta"].get("title", "").startswith("학사일정:")
        if others and (not second or (event_first and others[0]["score"] > second[0]["score"])):
            official = front[:1] + others[:1] + second + others[1:]
        else:
            official = front + others
    k = config.CONTEXT_K
    # 12/07 검색 측정(scripts/retrieval_probe.py, dev 172문항): 못 넣은 40건 중 37건이 '찾았는데 근거 자리에서 밀림'.
    # ① 한 문서의 첨부 조각들이 자리를 다 차지해 마감일이 적힌 본문 조각이 빠졌다 → 근거 자리 안에서는 한 문서 최대 2조각
    seen: Counter = Counter()
    capped, deferred = [], []
    for h in official:
        doc = re.sub(r"^[^:]{2,12}:\s*", "", h["meta"].get("title", "")).split(" (첨부")[0]
        if len(capped) < k and seen[doc] >= 2:
            deferred.append(h)
            continue
        seen[doc] += 1
        capped.append(h)
    official = capped[:k] + deferred + capped[k:]
    # ② 셋째 자리를 질문과 상관없는 Q&A('복학신청', 'U1 STAR 질문')가 늘 차지했다 → 셋째 공식 자료보다 점수가 낮으면 넣지 않는다
    if qna and (len(official) < k or qna[0]["score"] >= official[k - 1]["score"]):
        return official[:k - 1] + qna[:1] + official[k - 1:] + qna[1:]
    return official[:k] + qna + official[k:]       # 앞에서부터 CONTEXT_K개가 sLLM에 넘어감


_CONTEST_WORDS = ("공모전", "경진대회", "콘테스트", "공모", "해커톤")
_CONTEST_TITLE = ("공모전", "경진대회", "콘테스트", "대회")     # 목록에 넣을 제목 ('기관 공모', '논문 공모'는 학생 공모전이 아님)
_MONTH_DAY = re.compile(r"(?<!\d)(\d{1,2})월\s*(\d{1,2})일")
_LIST_WORDS = ("요즘", "진행", "모집", "지금", "현재", "뭐있", "있어", "있나", "목록", "알려", "종류", "어떤", "마감", "임박", "빠른", "언제",
               "정보", "찾", "추천", "보여")
_CONTEST_STOP = set("공모전 경진대회 콘테스트 공모 요즘 하는 지금 현재 진행 진행중 중인 모집 모집중 뭐 뭐가 있어 있어? 있나 있나요 "
                    "알려줘 알려줘봐 알려 주세요 목록 종류 어떤 거 것 좀 학교 우리 참여 참가 할 수 있는".split())
_ORDER_WORDS = set("가장 제일 빠른 빠른순 날짜 마감 마감일 임박 곧 순서 먼저 언제 언제까지 기간 일정 최근 새로운".split())
_SOONEST = ("가장빠른", "제일빠른", "마감임박", "곧마감", "빠른순", "마감순", "가장먼저", "제일먼저")


def _contest_intent(question: str) -> bool:
    """공모전 목록을 묻는가. '공모전'만 보낸 것(학과를 고른 뒤 다시 오는 질문 포함)도 목록으로 본다."""
    compact = question.replace(" ", "")
    if not any(w in compact for w in _CONTEST_WORDS):
        return False
    toks = clarifier._tokens(question)
    only = all(t in clarifier.FILLER or any(w in t for w in _CONTEST_WORDS) for t in toks)
    # 11/21 페르소나 평가: '대학혁신지원사업 사례영상 경진대회는 언제까지 접수해요?'처럼 특정 공모전을 물으면
    # 목록이 아니라 그 공지로 답한다 (공모전·목록 말이 아닌 내용어가 셋 이상)
    content = [t for t in toks if len(t) >= 2 and t not in _ORDER_WORDS and not any(w in t for w in _CONTEST_WORDS)
               and not any(w in t for w in _LIST_WORDS)]
    if len(content) >= 3:
        return False
    return only or any(w in compact for w in _LIST_WORDS)


def _contest_deadlines(campus: str | None, today: str) -> dict:
    """학교 공지(학과 사이트 포함) 중 날짜가 아직 안 지난 공모전. {이름: (마지막 날짜, 행, 올린 곳 목록)}"""
    cond = " OR ".join("title LIKE ?" for _ in _CONTEST_TITLE)
    with db.connect() as con:
        rows = con.execute(f"SELECT title, content, source_url, menu_path, collected_at, posted_at, campus FROM chunk "
                           f"WHERE ({cond})", [f"%{w}%" for w in _CONTEST_TITLE]).fetchall()
    found = {}
    for r in rows:
        if campus and r["campus"] not in (None, "", "공통", campus):
            continue
        name = r["title"].split(": ", 1)[-1].strip()          # '미래자동차학과: 제목' → '제목' (학과마다 같은 공지)
        other = {"아산": "영동", "영동": "아산"}.get(campus or "")
        if other and (f"({other})" in name or f"{other}캠" in name):   # 제목에 다른 캠퍼스가 적힌 공지는 뺀다
            continue
        year = (r["posted_at"] or today)[:4]                    # '11월 30일(월)까지'처럼 연도가 없으면 게시 연도로 본다
        deadline, exact = _apply_deadline(r["content"][:2000], year)
        if deadline is None:                                    # 접수·기간 줄이 없으면 공지 안의 가장 늦은 날짜 (발표일일 수 있음)
            text = r["title"] + " " + r["content"][:1500]
            deadline = max(_dates(text) + _loose_dates(text, year), default=None)
        if not deadline or deadline < today:
            continue
        site = r["title"].split(": ", 1)[0] if ": " in r["title"] else "학교"
        if name in found:
            found[name][2].append(site)
        else:
            found[name] = (deadline, r, [site], exact)
    return found


_APPLY = re.compile(r"접수|신청|모집|응모")
_PERIOD = re.compile(r"기간")
_MD_DOT = re.compile(r"(?<![\d.])(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*(?=\()")     # '10. 30.(금)', '11.13.(금)'


def _loose_dates(text: str, year: str) -> list[str]:
    """연도 없이 쓴 날짜 ('11월 30일', '10. 30.(금)')를 게시 연도로 읽는다."""
    out = []
    for m, d in _MONTH_DAY.findall(text) + _MD_DOT.findall(text):
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
            out.append(f"{year}-{int(m):02d}-{int(d):02d}")
    return out


def _apply_deadline(content: str, year: str) -> tuple[str | None, bool]:
    """공모전 공지에서 접수 마감일을 찾는다. (날짜, 접수 마감이 맞는가)

    11/21: 공지 안의 가장 늦은 날짜(시상식·결과 발표)를 마감으로 봐서, 접수가 끝난 공모전을 '모집 중'으로 보여 줬다
    (AI시스템트레이딩: 시상식 11.30 / 안산시 숏폼: 접수 10.30, 발표 12.4 / 학습법: 신청 10.23, 최종 제출 11.30).
    1) '접수·신청·모집·응모'가 든 줄의 날짜 ('2026.9.28.~'처럼 끝이 없는 줄은 건너뜀)
    2) 없으면 '기간'이 든 줄 (예: 대회 기간 10.19~11.13)
    """
    for pattern in (_APPLY, _PERIOD):
        ends = []
        lines = content.split("\n")
        for i, line in enumerate(lines):
            if not pattern.search(line):
                continue
            # '3. 접수기간:' 다음 줄에 날짜가 오는 공지가 있어 다음 줄까지 본다
            if not (_dates(line) + _loose_dates(line, year)) and i + 1 < len(lines):
                line = line + " " + lines[i + 1]
            if re.search(r"~\s*$", line.strip()):         # '2026.9.28.~'처럼 끝이 없는 기간
                continue
            ds = _dates(line) + _loose_dates(line, year)
            if ds:
                ends.append(max(ds))
        if ends:
            return min(ends), pattern is _APPLY       # 신청과 제출이 따로 있으면 먼저 오는 신청 마감
    return None, False


def _contest_list(question: str, campus: str | None, now: datetime, dept: str | None) -> tuple[str, list[dict]] | None:
    """공모전 목록 질문에 학과에 맞는 것부터 답한다. 학교 공지 + 충청남도 공모전 API + 네이버 뉴스 (external.py).

    11/19: 이런 질문은 특정 공지와 문장이 닮지 않아 검색 점수가 낮고 근거없음이 됐다 → 코드로 모은다.
    11/20: 학과마다 관련 공모전이 달라서 학과를 받아(되묻기, clarifier.py) 순서를 정한다.
    - 학과 추천: 그 학과 사이트에 올라온 공모전, 제목·본문 앞부분에 학과 키워드(departments.py)가 든 공모전
    - 누구나 참가할 수 있는 다른 공모전: 나머지
    질문에 주제어가 있으면(예: '동아리 공모전') 그 말이 든 것만 고르고, 없으면 그렇다고 말한 뒤 전체를 보여준다.
    """
    today = now.strftime("%Y-%m-%d")
    found = _contest_deadlines(campus, today)
    dept = None if dept in (departments.ALL, departments.MORE) else dept
    kw = departments.keywords(dept)
    # 11/21: '가장 빠른 공모전 날짜좀'의 '가장 빠른 날짜좀'을 주제어로 잘못 보고 '관련 공모전이 없다'고 답했다.
    # 순서·날짜를 묻는 말과 끝에 붙은 '좀'은 주제어에서 뺀다
    # '스마트팜공모전'처럼 붙여 쓴 공모전 말은 떼고 본다
    def _strip(w):
        w = re.sub(r"좀$", "", w)
        cut = re.sub(r"(공모전|경진대회|콘테스트)$", "", w)
        return cut if len(cut) >= 2 else w       # '해커톤'은 그 자체가 주제어라 남긴다
    words = [_strip(w) for w in re.findall(r"[가-힣A-Za-z0-9]+", question)]
    words = [w for w in words if w not in _CONTEST_STOP and not any(w.startswith(o) for o in _ORDER_WORDS) and len(w) >= 2
             and not (dept and (w in dept or dept in w))]
    soonest = any(w in question.replace(" ", "") for w in _SOONEST)
    picked = {k: v for k, v in found.items() if any(w in k for w in words)} if words else found
    # 질문 문장은 보내지 않고 주제어(없으면 학과 키워드 두 개)만 외부 검색에 보낸다
    news = external.contest_news(words or list(kw[:2]), now)
    region = external.chungnam_contests(now)
    sites = external.site_contests(now)          # 위비티·콘테스트코리아 IT·SW·과학 공모전 (11/21)
    if words:
        region = [c for c in region if any(w in c["title"] for w in words)]
        # 영어 제목도 찾게 한다 ('INNO-CODER AI HACKATHON')
        alias = {"해커톤": "hackathon", "인공지능": "ai", "로봇": "robot", "게임": "game"}
        sites = [c for c in sites if any(w.lower() in c["title"].lower() or alias.get(w, "\0") in c["title"].lower()
                                         for w in words)]
    if not found and not news and not region and not sites:
        return None

    def fits(name: str, row=None, sites=()) -> bool:
        # 제목에서만 보고, '[홍보]' 같은 말머리는 뺀다. 본문까지 보면 '대외홍보팀' 같은 부서 이름에 걸렸다
        head = re.sub(r"\[[^\]]*\]", " ", name)
        # 'IT'·'SW'처럼 짧은 영어 키워드는 대소문자를 그대로 본다 ('Digital'의 'it'에 걸리지 않게)
        return bool(dept) and (dept in sites or any(
            (k in head) if (k.isascii() and len(k) <= 3) else (k.lower() in head.lower()) for k in kw))

    parts, sources = [], []
    if words and not picked:
        parts.append(f"'{' '.join(words)}' 관련 공모전은 학교 공지에 없습니다.")
        picked = found
    school = sorted(picked.items(), key=lambda kv: kv[1][0])
    mine = [(n, v) for n, v in school if fits(n, v[1], v[2])]
    rest = [(n, v) for n, v in school if not fits(n, v[1], v[2])]
    region_mine = [c for c in region if fits(c["title"])]
    region_rest = [c for c in region if not fits(c["title"])]

    # 위비티·콘테스트코리아 공모전 (11/21). 학과를 골랐으면 학과 키워드가 제목이나 위비티 분야
    # (주최 측이 공모전마다 고른 '웹/모바일/IT' 등)에 든 것만. 콘테스트코리아 분야는 '요리/뷰티/배우/오디션'처럼
    # 여러 분야를 묶은 큰 갈래라서 쓰지 않는다 (호텔조리에 아이돌 오디션이 걸렸음).
    # 제목과 분야 둘 다 맞는 것 → 제목만 → 분야만 순서, 그 안에서 마감 빠른 순 ('AI 영상 공모전'보다 'AI 해커톤'이 먼저)
    if dept:
        def score(c):
            field = c.get("field", "") if c["site"] == "위비티" else ""
            return fits(c["title"]) * 2 + (bool(field) and fits(field))
        pick = sorted((c for c in sites if score(c)), key=lambda c: (-score(c), c["deadline"]))
    else:
        pick = sites

    def site_line(c):
        # 주최가 여러 곳이면 첫 곳만, 길면 줄인다 ('(재)운당나눔재단, (재)울산창조경제혁신센터' → '(재)운당나눔재단 외')
        host = re.split(r"\s*[,·×]\s*", c["host"])[0] if c["host"] else ""
        host = (host[:14] + "…" if len(host) > 15 else host) + (" 외" if host != c["host"].strip() and host else "")
        return f"· {c['title']} (~{c['deadline'][5:7]}.{c['deadline'][8:10]}{', ' + host if host else ''})"
    ext = ""
    if pick:
        ext = (f"{dept + '에 맞는 외부 공모전' if dept else '외부 공모전'}입니다 (위비티·콘테스트코리아).\n"
               + "\n".join(site_line(c) for c in pick[:20])
               + (f"\n외 {len(pick) - 20}건은 출처의 공모전 목록에서 볼 수 있습니다." if len(pick) > 20 else ""))

    def school_line(n, v):
        # 접수 줄에서 찾은 날짜면 '접수 ~', 아니면(발표일일 수도 있음) '일정 ~'
        return f"· {n} ({'접수' if v[3] else '일정'} ~{v[0][5:7]}.{v[0][8:10]})"

    def region_line(c):
        return (f"· {c['title']} (충청남도, 접수 {c['start'][5:7]}.{c['start'][8:10]}~"
                f"{c['deadline'][5:7]}.{c['deadline'][8:10]})")

    if soonest:                             # '가장 빠른·마감 임박' → 날짜가 가장 가까운 것 하나를 먼저 말한다
        cands = ([(v[0], n) for n, v in school] + [(c["deadline"], c["title"]) for c in region]
                 + [(c["deadline"], c["title"]) for c in sites if not dept or fits(c["title"])])
        if cands:
            d, n = min(cands)
            parts.append(f"마감이 가장 가까운 공모전은 '{n}'입니다 (~{d[5:7]}.{d[8:10]}).")
    if dept:
        lines = [school_line(n, v) for n, v in mine[:5]] + [region_line(c) for c in region_mine]
        if lines:
            parts.append(f"{dept} 추천 공모전입니다.\n" + "\n".join(lines))
        elif not pick:
            parts.append(f"{dept}에 딱 맞는 공모전은 지금 학교 공지와 외부 공모전 목록에 없습니다.")
        if ext:                             # 학과에 맞는 외부 공모전은 학교 추천 바로 다음에
            parts.append(ext)
        others = [school_line(n, v) for n, v in rest[:4]] + [region_line(c) for c in region_rest[:2]]
        if others:
            parts.append("누구나 참가할 수 있는 다른 공모전입니다.\n" + "\n".join(others))
    else:
        lines = [school_line(n, v) for n, v in school[:6]] + [region_line(c) for c in region]
        if lines:
            parts.append("지금 모집 중인 공모전입니다.\n" + "\n".join(lines))
        if ext:
            parts.append(ext)
    sources += [{"title": v[1]["title"], "kind": "공지", "source_url": v[1]["source_url"], "menu_path": v[1]["menu_path"],
                 "collected_at": v[1]["collected_at"], "label": v[1]["title"]} for _, v in (mine + rest)[:2]]
    if region:
        sources.append({"title": "충청남도 공모전 일정", "kind": "외부 API", "source_url": region[0]["url"],
                        "menu_path": None, "collected_at": None, "label": "출처: 충청남도 (공공누리)"})
    if pick:
        sources += [{"title": "위비티 공모전", "kind": "외부 사이트",
                     "source_url": "https://www.wevity.com/?c=find&s=1&gub=1", "menu_path": None,
                     "collected_at": None, "label": "위비티 공모전 목록"},
                    {"title": "콘테스트코리아 공모전", "kind": "외부 사이트",
                     "source_url": "https://www.contestkorea.com/sub/list.php?int_gbn=1",
                     "menu_path": None, "collected_at": None, "label": "콘테스트코리아 공모전 목록"}]
    if news:
        parts.append("외부 공모전 소식 (네이버 뉴스)입니다.\n" +
                     "\n".join(f"· {n['title']} ({n['date']} 기사)" for n in news))
        sources += [{"title": n["title"], "kind": "외부 검색", "source_url": n["url"], "menu_path": None,
                     "collected_at": None, "label": f"네이버 뉴스 · {n['title'][:30]}"} for n in news[:2]]
    parts.append("자세한 접수 기간과 조건은 출처에서 확인해 주세요.")
    return "\n\n".join(parts), sources


# 학생들이 쓰는 줄임말을 풀어서 검색·FAQ·규칙이 알아보게 한다 (11/20: '통버 무료임?'이 통학버스 FAQ에 안 걸림)
_ABBR = [(re.compile(r"통버"), "통학버스"), (re.compile(r"아캠"), "아산캠퍼스"), (re.compile(r"영캠"), "영동캠퍼스"),
         (re.compile(r"셔틀(?!버스)"), "셔틀버스"), (re.compile(r"계절(?!학기)"), "계절학기"),
         # 11/21 페르소나 평가: '국장 1차 신청 시작했어?'가 근거없음 ('국장님'·'국장실'은 그대로)
         (re.compile(r"국장(?![님실])"), "국가장학금"), (re.compile(r"근장"), "국가근로장학금"),
         (re.compile(r"분납"), "분할납부"), (re.compile(r"학고"), "학사경고"), (re.compile(r"군휴학"), "입대휴학"),
         (re.compile(r"오피스(?!텔|\s*365)"), "오피스365"),
         (re.compile(r"유원\s*스타", re.I), "U1 STAR"),
         # 같은 평가: '기말 언제부터'가 근거없음, '선관위 지원 아직 받아?'가 근거없음
         (re.compile(r"기말(?!고사)"), "기말고사"), (re.compile(r"중간(?=\s*(언제|시험|기간))"), "중간고사"),
         (re.compile(r"선관위"), "선거관리위원회")]
# 서로 다른 대상: 질문에 한쪽이 있는데 FAQ 질문에 그 말이 없으면 FAQ를 쓰지 않는다
# (11/20: '시내버스 요금 얼마야?'가 '통학버스 요금은 얼마인가요?' FAQ에 0.82로 걸려 '무료'라고 답할 뻔함)
# 12/07: '국가장학금 신청 기간 알려줘'가 FAQ '국가장학금 심사 중인데 언제 입금되나요?'(0.78)로 답해졌다. 둘 다 '날짜'를 묻지만
# 묻는 일(신청·입금)이 다르다
_DISTINCT = [("시내버스", "통학버스", "셔틀버스", "고속버스"), ("국가장학금", "교내장학금"), ("아산", "영동"),
             ("신청", "입금", "지급", "납부", "환불", "발급")]


def _next_semester(now: datetime) -> str:
    """지금 다음에 오는 정규학기. 9~2월 → 1학기, 3~8월 → 2학기 ('2027학년도 1학기')"""
    if now.month >= 9:
        return f"{now.year + 1}학년도 1학기"
    return f"{now.year}학년도 1학기" if now.month <= 2 else f"{now.year}학년도 2학기"


def _this_semester(now: datetime) -> str:
    """지금 학기. 3~8월 → 1학기, 9~12월 → 2학기, 1~2월 → 전년도 2학기"""
    if now.month <= 2:
        return f"{now.year - 1}학년도 2학기"
    return f"{now.year}학년도 {'1' if now.month <= 8 else '2'}학기"


def _normalize(question: str) -> str:
    # 11/22: '수강신청 다음 학기 거 언제예요?'에 이미 지난 2학기 수강신청으로 답했다
    question = re.sub(r"(다음|담)\s*학기", _next_semester(_now()), question)
    # 12/07: '이번학기 기숙사 언제 입관…'에 작년 2학기 입관 안내가 비슷한 점수로 잡혔다
    question = re.sub(r"(이번|요번|현재)\s*학기", _this_semester(_now()), question)
    # 12/07: 학교 생활관 사이트는 '생활관'이라고 써서 '기숙사'로 물으면 옛 Q&A·입학 FAQ에 밀렸다
    if "생활관" not in question:
        question = question.replace("기숙사", "생활관(기숙사)", 1)
    question = re.sub(r"(?<!\d)3월에?\s*(?=복학)", "1학기 ", question)
    question = re.sub(r"(?<!\d)9월에?\s*(?=복학)", "2학기 ", question)
    for pat, full in _ABBR:
        question = pat.sub(full, question)
    return question


# 무엇을 묻는가. 질문과 FAQ가 서로 다른 것을 물으면 FAQ를 쓰지 않는다
# (11/20: '통학버스 시간표'가 '통학버스 요금은 얼마인가요?' FAQ에 걸려 '무료입니다'로 답함)
_ASPECTS = {
    "요금": ("요금", "무료", "돈", "비용", "얼마", "유료", "가격", "금액", "수수료"),
    "시간": ("시간표", "시간", "몇 시", "몇시", "첫차", "막차", "배차", "운행", "다녀", "다니"),
    "날짜": ("언제", "기간", "날짜", "며칠", "마감", "일정"),
    "장소": ("어디", "장소", "위치", "몇 층", "어느 건물"),
    "연락처": ("전화", "연락처", "번호", "이메일", "문의처"),
    "방법": ("방법", "어떻게", "절차", "서류", "신청서"),
    "자격": ("자격", "대상", "조건", "기준"),
}


def _aspects(text: str) -> set[str]:
    return {name for name, words in _ASPECTS.items() if any(w in text for w in words)}


def _faq_conflicts(question: str, faq_question: str) -> bool:
    # 12/07: '1차 신청자가 2차 기간에 신청서 수정할 수 있어?'에 FAQ '1차를 놓치면 2차로 신청해도 되나요?'(수정 얘기 없음)가 나갔다.
    # 고치기·취소를 묻는데 FAQ에 그런 말이 없으면 FAQ로 답하지 않는다
    change = r"수정|변경|삭제|취소|정정|바꾸|바꿀|바꿔"
    if re.search(change, question) and not re.search(change, faq_question):
        return True
    for group in _DISTINCT:
        asked = {w for w in group if w in question}
        if asked and not asked & {w for w in group if w in faq_question} and any(w in faq_question for w in group):
            return True
    # 12/08: '계절학기 기간과 신청 방법을 알려줘'에 FAQ '계절학기 과목은 어떻게 개설되나요?'(기간 없음)가 나갔다.
    # 질문이 묻는 것(기간·방법·장소·자격 …) 중 FAQ 질문이 다루지 않는 게 있으면 FAQ로 답하지 않는다.
    # FAQ로 답하던 질문 36개에 대 보니 걸린 4개(학생증 재발급 어디서→졸업장 FAQ, 재수강 조건과 횟수→횟수만 등)가 모두 잘못 연결된 것이었다
    return bool(_aspects(question) - _aspects(faq_question))


# 평가할 때 검색에서 뺄 글 (질문의 바탕이 된 Q&A 글을 보고 답하지 않게). 평소에는 비어 있음
_EXCLUDE: ContextVar[tuple[str, ...]] = ContextVar("exclude", default=())


# 앞 질문에 이어서 묻는 말. 11/24 질문 기록: '캡스톤 디자인 과목에 대해 설명해줘' 다음 'AI 소프트웨어학과에서 찾아줘',
# 'C.C.C, S.F.C가 뭐지' 다음 '동아리가 그거밖에 없니'를 앞 질문 없이 따로 찾아 엉뚱하게 답했다
_FOLLOW = re.compile(r"그거|그건|그게|그것|그럼|그러면|거기|이거|이건|그\s*중|그\s*(과목|학과|동아리|장학금|공지|날)"
                     r"|밖에\s*없|더\s*없|또\s*있|다른\s*(건|거|것)|에서\s*(찾아|알려|보여)|에서는|[은는]요\s*\??$")
_MORE = re.compile(r"밖에\s*없|더\s*없|또\s*있|다른\s*(건|거|것)")
_MORE_FILLER = ("그거", "그건", "그게", "그것", "이거", "이건", "밖에", "있", "없", "다른", "뭐", "더", "또", "전부")


def with_previous(question: str, previous: str | None) -> str:
    """짧고 앞 질문을 가리키는 질문이면 앞 질문을 붙여 하나로 찾는다. 혼자서 뜻이 통하는 질문은 그대로 둔다."""
    prev = (previous or "").strip()
    if not prev or prev == question or len(question.replace(" ", "")) > 25 or not _FOLLOW.search(question):
        return question
    if _MORE.search(question):
        # '동아리가 그거밖에 없니'는 '동아리' 전체를 묻는다. 주제어가 있으면 앞 질문(C.C.C 설명)을 붙이지 않는다
        own = [t for t in re.findall(r"[가-힣A-Za-z]{2,}", question) if not t.startswith(_MORE_FILLER)]
        if own:
            return question
    for named, other in (("아산", "영동"), ("영동", "아산")):     # '영동은요?' → 앞 질문의 아산을 뺀다
        if named in question:
            prev = prev.replace(other, "")
    return re.sub(r"\s+", " ", f"{prev} {question}").strip()


def ask(question: str, category: str | None = None, campus: str | None = None,
        department: str | None = None, test: bool = False,
        exclude: tuple[str, ...] = (), previous: str | None = None) -> dict:
    """test=True(평가 스크립트)면 답변 대기에 올리지 않고, 질문 기록에 '평가'로 남긴다.
    previous: 채팅에서 바로 앞에 한 질문. 이어서 묻는 짧은 질문이면 합쳐서 찾는다 (with_previous)."""
    t0 = time.perf_counter()
    _EXCLUDE.set(tuple(exclude) if test else ())
    question = _normalize(with_previous(question.strip(), previous))
    qvec = index.embed([question])[0]
    result = {"answer_type": "근거없음", "answer": NOT_FOUND_ANSWER, "sources": [], "schedule": None,
              "clarify": None, "pending_registered": False, "question": question}   # question: 앞 질문을 붙였으면 합친 질문
    answered_by, contexts = None, []          # 기록용: 누가 답했나(llm·timetable), sLLM에 넘긴 근거

    # 되묻기를 FAQ보다 먼저 본다 (11/20: '통학버스' 한 단어에 요금 FAQ '무료입니다'로 답했음)
    clarify = clarifier.check(question, campus, department)      # 애매한 질문은 먼저 되묻는다 (FR-027)
    if clarify:
        result.update(answer_type="되묻기", answer=clarify["question"], clarify=clarify)
    else:
        with db.connect() as con:
            faq, score = _nearest(con, "SELECT * FROM faq", qvec)
            if faq is not None and score >= config.FAQ_SCORE and not _faq_conflicts(question, faq["question"]):
                con.execute("UPDATE faq SET ask_count = ask_count + 1 WHERE faq_id = ?", (faq["faq_id"],))
                result.update(answer_type="FAQ", answer=faq["answer"], sources=[{
                    "title": faq["question"], "kind": "관리자 등록 답변", "source_url": None, "menu_path": None,
                    "collected_at": faq["created_at"], "label": f"관리자 등록 답변 · {faq['created_at'][:10]}"}])

    # 학식 메뉴는 오늘·내일·요일을 코드가 계산해 고른다 (11/20: 금요일에 화요일 메뉴를 답했음)
    if result["answer_type"] == "근거없음" and cafeteria.is_menu_question(question):
        menu = cafeteria.answer(question, campus, _now())
        if menu:
            answered_by = "cafeteria"
            # 그날 식단이 없으면(주말·아직 안 올라옴) 근거없음으로 알리되, 답변 대기에는 올리지 않는다
            result.update(answer_type="문서" if menu[1] else "근거없음", answer=menu[0], sources=[{
                "title": "학교 구내식당", "kind": "학교 홈페이지", "source_url": "https://www.u1.ac.kr/u1/life/cafeteria.do",
                "menu_path": "홈 > 대학생활 > 학교 구내식당", "collected_at": None, "label": "유원대: 학교 구내식당"}])

    if result["answer_type"] == "근거없음" and not any(w in question for w in _CONTEST_WORDS):
        clubs = _club_list(question)
        if clubs:
            answered_by = "clubs"
            result.update(answer_type="문서", answer=clubs[0], sources=clubs[1])

    if result["answer_type"] == "근거없음" and _contest_intent(question):
        # 질문에 적힌 학과가 우선. 직접 적은 학과는 줄임말도 알아본다 (예: '간호' → 간호학과)
        dept = departments.find_in(question) or (department and departments.find_in(department)) or department
        contest = _contest_list(question, campus, _now(), dept)
        if contest:
            result.update(answer_type="문서", answer=contest[0], sources=contest[1])

    if result["answer_type"] == "근거없음" and answered_by is None:
        dorm = _dorm_site(question)
        if dorm:
            answered_by = "dorm_site"
            result.update(answer_type="문서", answer=dorm[0], sources=dorm[1])

    if result["answer_type"] == "근거없음" and answered_by is None and "동아리" in question and _ALL_CLUBS.search(question):
        clubs = _club_list(question)
        if clubs:
            answered_by = "clubs"
            result.update(answer_type="문서", answer=clubs[0], sources=clubs[1])

    if result["answer_type"] == "근거없음" and answered_by is None:
        where = _campus_filter(campus)
        if category:
            cond = {"category": category}
            where = {"$and": [where, cond]} if where else cond
        hits = _search_hits(question, qvec, where)
        if (not hits or hits[0]["meta"].get("category") != "통학버스") and _bus_intent(question):
            # 버스 질문인데 일반 검색에서 시간표가 기준값을 못 넘으면, 통학버스 청크만 따로 찾는다.
            # 시간표에 실제로 있는 정류장이 질문에 나올 때만 쓴다 (아래 _timetable_query가 확인)
            cond = {"category": "통학버스"}
            bus_where = {"$and": [_campus_filter(campus), cond]} if _campus_filter(campus) else cond
            bus_hits = index.search("chunks", qvec, config.TOP_K, bus_where)
            table = _bus_table(bus_hits, question, _now()) if bus_hits else None
            if table and _timetable_query(question, table[0][0], _now()):
                hits = bus_hits
        if hits:
            now = _now()
            top = hits[:config.CONTEXT_K]
            contexts, used = [h["document"] for h in top], top
            table = _bus_table(hits, question, now)
            tq = None
            if table:
                contexts, used = table
                tq = _timetable_query(question, contexts[0], now)
            cal = None if tq else (_season_refund_answer(question) or _refund_answer(question, now) or _graduation_answer(question)
                                   or _calendar_answer(question, hits, now))
            if tq:
                text = _timetable_answer(tq, contexts[0].split("\n", 1)[0])
                answered_by = "timetable"
            elif cal:
                text, used = cal
                contexts = [h["document"] for h in used]
                answered_by = "calendar"
            elif config.USE_LLM:
                text = _llm_checked(question, contexts, used, now)
                used = _cited(question, text, used)
                answered_by = "llm"
            else:
                text = contexts[0][:400]
            if text and not llm.is_not_found(text):
                result.update(answer_type="문서", answer=text, sources=_sources_from_chunks(used))
        if result["answer_type"] == "근거없음":
            if not test:
                register_pending(question, category, campus, qvec)
                result["pending_registered"] = True

    if result["answer_type"] == "근거없음" and result["answer"] == NOT_FOUND_ANSWER:
        result["answer"] = _not_found_with_contact(question)
    if result["answer_type"] in ("문서", "FAQ"):
        result["answer"] = _hide_password(result["answer"])
    result["answer"] = readable.tidy(result["answer"])     # 모든 답: 목록 기호 통일, 긴 문단 줄 나눔 (11/21)
    result["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    # 답변 피드백(관리 웹 '답변 고치기')과 파인튜닝 데이터에 쓰려고, sLLM이 본 근거와 답을 함께 남긴다.
    # 근거는 학교 공지 원문이고, 질문·답은 전화번호·학번 형태를 가린다.
    log_ctx = json.dumps({"by": answered_by, "contexts": contexts if answered_by == "llm" else []}, ensure_ascii=False)
    with db.connect() as con:
        cur = con.execute("INSERT INTO query_log (question, category, campus, answer_type, response_ms, created_at, "
                          "answer, contexts, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (db.mask(question)[:200], category, campus, result["answer_type"], result["elapsed_ms"],
                           db.now(), db.mask(result["answer"])[:2000], log_ctx, "eval" if test else "user"))
        result["log_id"] = cur.lastrowid
    return result


def add_faq(pending_id: int, question: str, answer: str, category: str, campus: str | None) -> int:
    """관리자 답변을 FAQ로 저장하고 바로 검색에 쓰이게 한다 (FR-029, PER-010). 승인 단계 없음."""
    vec = _blob(index.embed([question])[0])
    ts = db.now()
    with db.connect() as con:
        cur = con.execute("INSERT INTO faq (pending_id, question, answer, category, campus, created_at, indexed_at, vec) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (pending_id, question, answer, category, campus, ts, ts, vec))
        con.execute("UPDATE pending_question SET status = '답변완료', handled_at = ? WHERE pending_id = ?",
                    (ts, pending_id))
        return cur.lastrowid


def mark_not_mine(pending_id: int):
    with db.connect() as con:
        con.execute("UPDATE pending_question SET status = '담당아님', handled_at = ? WHERE pending_id = ?",
                    (db.now(), pending_id))
