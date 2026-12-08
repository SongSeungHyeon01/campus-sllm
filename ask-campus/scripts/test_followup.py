"""이어서 묻는 질문, 계절학기 환불 근거, 학식 캠퍼스 시험 (12/07 답변 피드백·질문 기록에서 찾은 문제).

사용 (ask-campus 폴더에서): .venv/Scripts/python -m pytest scripts/test_followup.py -q
계절학기·학식 시험은 수집해 둔 자료(data/)를 쓴다. 자료가 없으면 건너뛴다.
"""
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.server import cafeteria  # noqa: E402
from src.server.rag import (_club_list, _refund_answer, _season_refund_answer,  # noqa: E402
                            _season_refund_hits, with_previous)

KST = datetime.fromisoformat("2026-12-03T22:45:00+09:00")


def test_followup_joins_previous_question():
    assert with_previous("AI 소프트웨어학과에서 찾아줘", "캡스톤 디자인 과목에 대해 설명해줘") == \
        "캡스톤 디자인 과목에 대해 설명해줘 AI 소프트웨어학과에서 찾아줘"


def test_followup_other_campus_replaces_previous_campus():
    assert with_previous("영동은요?", "오늘 아산 학식 메뉴") == "오늘 학식 메뉴 영동은요?"


def test_standalone_question_is_kept():
    assert with_previous("국가장학금 신청 기간 알려줘", "휴학 신청 방법") == "국가장학금 신청 기간 알려줘"
    assert with_previous("그럼 계절학기 등록금 전액 환불이 가능한 수강 취소 마감 기한은 언제까지인가요", "x") \
        == "그럼 계절학기 등록금 전액 환불이 가능한 수강 취소 마감 기한은 언제까지인가요"     # 길면 혼자서도 뜻이 통한다
    assert with_previous("그거 뭐야", None) == "그거 뭐야"


def test_season_refund_uses_season_guide_not_semester_refund():
    q = "계절학기 등록금 전액 환불이 가능한 수강 취소(환불 신청) 마감 기한이 언제까지인가요?"
    assert _refund_answer(q, KST) is None                    # 정규학기 환불선 계산으로 답하지 않는다
    hits = _season_refund_hits(q)
    if not hits:
        pytest.skip("계절학기 수강 안내 자료가 없음")
    text = " ".join(h["document"] for h in hits)
    assert "수업개시일 전" in text and "반환하지" in text and "수업 진행" in text
    assert all("학사일정" not in h["meta"]["title"] for h in hits)
    assert _season_refund_hits("등록금 환불 언제까지?") == []    # 계절학기가 아니면 손대지 않는다


def test_season_refund_answer_quotes_rules():
    out = _season_refund_answer("계절학기 등록금 전액 환불이 가능한 수강 취소 마감 기한이 언제까지인가요?")
    if out is None:
        pytest.skip("계절학기 수강 안내 자료가 없음")
    text = out[0]
    assert "· 수업개시일 전: 납부한 납입금 전액" in text      # 전액은 '수업개시일 전'까지 (1/3 경과 전은 2/3)
    assert "반환하지 아니함" in text and "수업 시작일(" in text


def test_more_followup_with_own_topic_is_not_joined():
    assert with_previous("동아리가 그거밖에 없니", "C.C.C, S.F.C가 뭐지") == "동아리가 그거밖에 없니"
    assert with_previous("그거밖에 없어?", "종교 동아리 뭐 있어") == "종교 동아리 뭐 있어 그거밖에 없어?"
    out = _club_list("동아리가 그거밖에 없니")
    if out is None:
        pytest.skip("동아리현황 자료가 없음")
    assert "모두 19개" in out[0] or out[0].count("분과") >= 5


def test_cafeteria_follows_campus_named_in_question():
    days = [d for d, meals in cafeteria._load()[1].items() if any(c == "영동" for c, _ in meals)]
    if not days:
        pytest.skip("영동 식단 자료가 없음")
    out = cafeteria.answer("오늘 날짜로 영동 학식 메뉴 좀 알려줘", "아산", datetime.fromisoformat(f"{days[0]}T11:00:00+09:00"))
    if out is None or not out[1]:
        pytest.skip("그 날짜 식단 자료가 없음")
    assert "영동" in out[0].splitlines()[0] and "아산" not in out[0]


def test_faq_not_used_when_asked_event_differs():
    from src.server.rag import _faq_conflicts
    assert _faq_conflicts("국가장학금 신청 기간 알려줘", "국가장학금 심사 중인데 언제 입금되나요?")
    assert not _faq_conflicts("국가장학금 심사중이라고 뜨는데 언제 입금돼요?", "국가장학금 심사 중인데 언제 입금되나요?")
    assert not _faq_conflicts("장학금 신청했는데 언제 입금돼요?", "국가장학금 심사 중인데 언제 입금되나요?")


def test_dorm_questions():
    from src.server.rag import _dorm_site, _normalize, _this_semester
    assert _this_semester(datetime(2026, 12, 7)) == "2026학년도 2학기"
    assert _this_semester(datetime(2027, 1, 10)) == "2026학년도 2학기"
    assert _this_semester(datetime(2026, 4, 1)) == "2026학년도 1학기"
    assert "생활관(기숙사)" in _normalize("기숙사 언제 입관해?")
    assert _normalize("생활관 기숙사비 얼마") == "생활관 기숙사비 얼마"      # 이미 생활관이 있으면 그대로
    assert _dorm_site("기숙사 주소 어디야") is None                          # 위치를 묻는 말
    out = _dorm_site("기숙사 홈페이지 링크좀 알려줘봐")
    if out is None:
        pytest.skip("생활관 자료가 없음")
    assert "https://housing.u1.ac.kr/" in out[0]


def test_change_question_does_not_use_unrelated_faq():
    from src.server.rag import _faq_conflicts, _grounded
    assert _faq_conflicts("국가장학금 1차 신청한 사람이 2차 기간에 신청서 수정할 수 있어?", "국가장학금 1차를 놓치면 2차로 신청해도 되나요?")
    assert not _faq_conflicts("수강정정 기간 지났는데 바꿀 수 있어?", "수강정정 기간이 지났는데 바꿀 수 있나요?")
    # 금액은 숫자 전체가 근거에 있어야 한다 ('0원'이 '590,000원'에 걸리면 안 됨)
    assert not _grounded("식대는 0원입니다.", ["명인관 590,000원 - 20,000원"])
    assert _grounded("보증금은 20,000원입니다.", ["명인관 590,000원 - 20,000원"])


def test_sources_of_same_notice_are_merged():
    from src.server.rag import _sources_from_chunks

    def h(title, url, score):
        return {"score": score, "meta": {"title": title, "source_url": url, "menu_path": "", "collected_at": ""}}
    t = "[공지] [한국장학재단] 2027년 1학기 국가장학금 1차 신청 안내"
    out = _sources_from_chunks([h(t + " (첨부: 붙임2 매뉴얼(모바일).pdf)", "u/77", 0.76),
                                h(t + " (첨부: 붙임1 매뉴얼(홈페이지).pdf)", "u/77", 0.75),
                                h("경찰소방행정학부: " + t, "d/12", 0.74),
                                h("학사일정: 2027학년도 제 1학기 등록", "c/1", 0.74)])
    assert [s["title"] for s in out] == [t, "학사일정: 2027학년도 제 1학기 등록"]


def test_generic_link_keeps_url():
    from src.ingest.html_utils import soup_of, text_lines
    s = soup_of('<div>브로슈어 : [<a href="https://example.com/b.pdf">보기</a>] '
                '<a href="https://example.com/n">학사공지 안내</a></div>')
    lines = text_lines(s.div)
    assert "보기 https://example.com/b.pdf" in lines        # 뜻 없는 링크 글자에는 주소를 붙인다
    assert "학사공지 안내" in lines                           # 뜻 있는 링크 글자는 그대로


def test_sources_only_what_the_answer_used():
    from src.server.rag import _cited
    link = {"document": "[AI소프트웨어학과] AI소프트웨어학과 관련링크\n1. AI소프트웨어학과 홍보 브로슈어 : [보기]\n"
                        "2. AI소프트웨어학과 유튜브 : [보기]\n3. AI소프트웨어학과 인스타그램 : [보기]\n4. AI소프트웨어학과 블로그 : [보기]"}
    job = {"document": "[AI소프트웨어학과] (주) 다우기술\n관련 링크 : https://www.jobkorea.co.kr/Recruit/GI_Read/47339771"}
    home = {"document": "[AI소프트웨어학과] 우와!! 새로운 학과 홈페이지 메인\n멋진 홈페이지 메인을 소개합니다."}
    answer = "AI소프트웨어학과 관련 링크는 다음과 같습니다:\n- 홍보 브로슈어: [보기]\n- 유튜브: [보기]\n- 인스타그램: [보기]\n- 블로그: [보기]"
    assert _cited("AI 소프트웨어 학과 링크좀", answer, [link, job, home]) == [link]
    # 두 근거를 섞어 쓴 답이면 둘 다 남는다
    a = {"document": "국가근로 교내근로 시급은 10,320원입니다."}
    b = {"document": "근로 가능 시간은 일일 최대 8시간, 주간 최대 20시간입니다."}
    assert _cited("근로장학 시급이랑 시간", "교내근로 시급은 10,320원이고 일일 최대 8시간, 주간 최대 20시간입니다.", [a, b]) == [a, b]


def test_school_term_for_sibling_scholarship():
    from src.server.rag import _with_school_term
    assert "한 가정 두 학생" in _with_school_term("동생이랑 같은 학교 다니면 받는 장학금 있어?")
    assert "한 가정 두 학생" in _with_school_term("언니랑 둘 다 재학 중인데 장학금 있나요")
    assert _with_school_term("동생 생일 선물 추천") is None
    assert _with_school_term("한 가정 두 학생 장학금 언제 신청해?") is None     # 이미 학교 말로 물으면 그대로


def test_contact_line_needs_phone_right_after_topic():
    from src.server.rag import _contact_line
    assert _contact_line("7. 문의사항 : 가. 일반복수전공, 다전공, 부전공 및 조기졸업 : 043-740-1053", ["조기졸업"])
    # 주제 낱말과 대표번호가 멀리 떨어져 있으면 그 일의 번호로 보지 않는다
    assert not _contact_line("조기졸업 신청후평균성적이 4.1이 넘지 않으면 자동탈락됩니다\n대표번호\n043-740-1114", ["조기졸업"])


def test_refund_ratio_question_answers_that_line():
    # 12/08 A17: '반 돌려받을 마지막 날'은 학사일정의 1/2선 날짜로 답한다. '반환'의 '반'은 비율이 아니다
    from src.server.rag import _REFUND_RATIO
    pick = lambda q: next((r for p, r in _REFUND_RATIO if p.search(q.replace(" ", ""))), None)
    assert pick("등록금 반 돌려받을 수 있는 마지막 날 언제야") == "2분의 1"
    assert pick("등록금 2/3 환불 언제까지") == "3분의 2"
    assert pick("등록금 반환 언제 해줘") is None


def test_foreign_only_terms_detected():
    from src.server.rag import _FOREIGN
    assert _FOREIGN.search("평균평점 3.5 이상 (TOPIK 4급 이상)")
    assert not _FOREIGN.search("성적장학금 받으려면 평점 몇 점 넘어야 해?")


def test_faq_must_cover_what_was_asked():
    from src.server.rag import _faq_conflicts
    assert _faq_conflicts("계절학기 기간과 신청 방법을 알려줘.", "계절학기 과목은 어떻게 개설되나요?")
    assert _faq_conflicts("재수강 조건과 횟수 제한이 있어?", "재수강은 몇 번까지 할 수 있나요?")
    assert not _faq_conflicts("수업계획서 어떻게 봐?", "수업계획서는 어떻게 확인해요?")
