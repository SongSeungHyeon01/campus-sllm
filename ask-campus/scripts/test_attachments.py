"""첨부파일 수집의 개인정보 규칙과 HWP 글자 읽기 시험.

사용 (ask-campus 폴더에서): .venv/Scripts/python -m pytest scripts/test_attachments.py -q
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.ingest.attachments import _hwp_para, _scrub, private_reason  # noqa: E402


def test_roster_by_file_name():
    assert private_reason("2026학년도 2학기 국가근로장학생 최종선발 명단.pdf", "순번 근로지명") is not None


def test_school_masked_roster():
    text = "1 교수학습개발센터 교내 221XXX38 홍X찬\n2 취창업지원센터 224XXX09 김X희\n3 상담센터 225XXX27 이X인"
    assert private_reason("붙임1.pdf", text) == "가린 명단"


def test_student_numbers_but_not_dates():
    assert private_reason("a.xlsx", "22026018 | 22126008 | 22526001") == "학번 여러 개"
    # 20260315 같은 날짜는 학번이 아니다 (주거안정장학금 매뉴얼에서 잘못 걸렸던 경우)
    assert private_reason("manual.pdf", "20260315 제출\n20260401 마감\n20261231 종료") is None


def test_form_example_is_kept_but_masked():
    # 신청서 작성 예시(홍희망, 0으로 채운 번호)는 넣되 번호를 가린다
    text = "성명 홍희망 주민등록번호 000000-0000000 연락처 010-0000-0000 주소 서울"  # privacy-allow: 0으로 채운 시험용 가짜 번호
    assert private_reason("선발안내.pdf", text) is None
    out = _scrub(text)
    assert "000000-0000000" not in out and "010-0000-0000" not in out  # privacy-allow


def test_common_words_are_not_a_name_list():
    words = ["장학금", "제조업", "소매업", "기부처", "지출처", "임차료", "연료비", "기숙사"]
    assert private_reason("guide.pdf", "\n".join(words)) is None


def test_office_phone_kept():
    assert "041-536-5822" in _scrub("문의: 학생처 041-536-5822")


def test_hwp_para_surrogate_pair():
    # 2칸짜리 문자(𠀀, U+20000)는 surrogate 쌍으로 들어온다. 깨지지 않고 저장할 수 있어야 한다
    buf = "가𠀀나".encode("utf-16le") + struct.pack("<H", 13)
    out = _hwp_para(buf)
    assert out == "가𠀀나\n"
    out.encode("utf-8")


def test_hwp_para_controls():
    # '가' + 탭(인라인 제어, 8글자 차지) + '나' + 문단 끝
    tab = [9] + [0] * 6 + [9]
    buf = struct.pack(f"<{1 + len(tab) + 2}H", 0xAC00, *tab, 0xB098, 13)
    assert _hwp_para(buf) == "가\t나\n"


def test_partly_masked_contacts_are_private():
    # 채용 결과·생활관 합격 명단: 학교가 끝자리만 가려서 올린 연락처·생년월일 (12/07)
    text = "\n".join(f"{i} 아산 협력교수 김가* 1975.03.1* 010-52{i}*-16{i}*" for i in range(3))  # privacy-allow: 가린 예시
    assert private_reason("결과통보.pdf", text) is not None
    assert private_reason("[1335]합격.pdf", "1 명인관") is not None
    assert private_reason("2026 동계 안내.pdf", "문의 043-740-1265") is None
