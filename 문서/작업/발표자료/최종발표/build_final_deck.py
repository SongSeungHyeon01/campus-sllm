"""최종(졸업작품) 발표 자료(pptx)를 만든다.

- 구성: 최종발표_목차.md 2절의 17장에 목차 장을 더한 18장(목차가 2장이라 목차.md의 n장 = 이 덱의 n+1장) + 맨 뒤 감사 장 (질의응답 대비 부록은 12/08에 뺌)
- 디자인: 트립버짓 해커톤 발표 v9의 틀을 따름 (흰 배경, 왼쪽 위 '절 · 주제', 오른쪽 위 서비스 이름, 가운데 제목의 핵심 구절만 강조색,
  큰 숫자, 01·02·03 번호 목록, 왼쪽 막대가 있는 강조 상자, 아래 출처 줄). 강조색은 물어봐 캠퍼스 앱의 파랑(#2F5BD3)
- 장 제목은 주장 한 문장, 숫자는 장마다 2개 이하이고 분모를 같이 씀 (목차 3절)
- 수치는 목차 1단계에서 출처를 확인한 실제 측정값만 씀. 출처는 장마다 아래 출처 줄에 적음
- 캡처·영상이 들어갈 곳은 점선 '자리' 상자로 비워 둠
- 발표자 노트: 같은 폴더의 최종발표_대본.md에서 장 번호로 가져옴
사용: python build_final_deck.py  →  최종발표_준비/최종발표_자료.pptx
"""
import re
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[4]   # 문서/작업/발표자료/최종발표/이 파일 → 리포 최상위
PREP = ROOT / "문서" / "보고서" / "진행보고서" / "최종발표_준비"
OUT = PREP / "최종발표_자료.pptx"
SCRIPT = PREP / "최종발표_대본.md"
MASCOT = PREP / "그림" / "mascot_outline.png"      # 흰 테두리를 두른 판 (12/08)
from PIL import Image as _Img
MASCOT_RATIO = (lambda im: im.width / im.height)(_Img.open(MASCOT)) if MASCOT.exists() else 0.77   # 그림 비율대로 (12/08 Figma 원본으로 교체)
FIG = PREP / "그림"
VIDEO = PREP / "시연" / "물어봐캠퍼스_시연영상.mp4"

FONT = "Noto Sans KR"
I = Inches
SW, SH = I(13.333), I(7.5)
MX = I(0.65)
EDGE = I(0.3)          # 위쪽 '절 · 주제'와 아래 출처 줄의 여백 (본문 여백 MX보다 바깥)
FULL = SW - 2 * MX


def _e(*vals):
    """위치·크기를 정수 EMU로 (나눗셈으로 생긴 소수가 XML에 들어가면 PowerPoint가 파일을 못 연다)."""
    return [Emu(int(v)) for v in vals]


def rgb(h):
    return RGBColor.from_string(h)


ACC, ACC_D, SOFT = rgb("2F5BD3"), rgb("1E3F9E"), rgb("EEF2FD")
INK, SUB, MUTE, LINE, WHITE = rgb("16181D"), rgb("5F6670"), rgb("9AA0A8"), rgb("D9DDE3"), rgb("FFFFFF")
CORAL, GREEN = rgb("D2553F"), rgb("2E7D5B")
BRAND = "물어봐 캠퍼스"
# 역할 분담: 루트 README '팀원' 표 (프로젝트 계획서 기준)
ROLES = [("송승현", "조장", "백엔드 전체 — 데이터 수집 · RAG 답변 파이프라인 · 모델 선정 · 서버/API · 평가 · 배포"),
         ("이승우", "조원", "프론트엔드 전체 — 웹 채팅 · 관리 웹 화면 · Android 앱 · UI/UX, 문서 · 테스트")]


# ---------- 기본 도형 ----------

def txt(s, x, y, w, h, runs, size=14, color=INK, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, name=None, spacing=None, line=None, bullet=False):
    """runs: 문자열 또는 [문단, ...]. 문단은 문자열 또는 [(글자, {size, color, bold}), ...]"""
    tb = s.shapes.add_textbox(*_e(x, y, w, h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = I(0.02)
    tf.margin_top = tf.margin_bottom = I(0.01)
    tf.vertical_anchor = anchor
    paras = runs if isinstance(runs, list) else [runs]
    if len(paras) > 1:   # 12/08: 여러 문단이면 줄 간격과 문단 간격을 일정하게 (줄바꿈된 줄과 다음 문단이 헷갈리지 않게)
        line = line or 1.15
        spacing = size * 0.45 if spacing is None else spacing
    for i, p in enumerate(paras):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        if bullet:   # 줄바꿈된 줄이 글머리표 뒤에 맞춰지는 목록
            pPr = para._p.get_or_add_pPr()
            pPr.set("marL", str(int(Pt(size * 0.95)))); pPr.set("indent", str(-int(Pt(size * 0.95))))
            bu = etree.SubElement(pPr, "{http://schemas.openxmlformats.org/drawingml/2006/main}buChar"); bu.set("char", "•")
        para.alignment = align
        para._p.get_or_add_pPr().set("eaLnBrk", "0")   # 한글 단어 중간에서 줄을 바꾸지 않음
        if spacing:
            para.space_after = Pt(spacing)
        if line:
            para.line_spacing = line
        for t, o in ([x if isinstance(x, tuple) else (x, {}) for x in p] if isinstance(p, list) else [(p, {})]):
            r = para.add_run()
            r.text = t
            f = r.font
            f.name = FONT
            f.size = Pt(o.get("size", size))
            f.bold = o.get("bold", bold)
            f.color.rgb = o.get("color", color)
            rpr = r._r.get_or_add_rPr()
            rpr.set("lang", "ko-KR")                     # 한글로 알려야 어절 단위 줄바꿈(eaLnBrk=0)이 적용됨
            rpr.set("altLang", "en-US")
            ea = rpr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}ea")
            if ea is None:
                ea = etree.SubElement(rpr, "{http://schemas.openxmlformats.org/drawingml/2006/main}ea")
            ea.set("typeface", FONT)
    return tb


def rect(s, x, y, w, h, fill=None, line=None, lw=1.0, shape=MSO_SHAPE.RECTANGLE, radius=None):
    sh = s.shapes.add_shape(shape, *_e(x, y, w, h))
    if fill is None:
        sh.fill.background()
    else:
        sh.fill.solid()
        sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(lw)
    sh.shadow.inherit = False
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        sh.adjustments[0] = radius
    return sh


def line(s, x1, y1, x2, y2, color=LINE, width=1.0, arrow=False):
    c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *_e(x1, y1, x2, y2))
    st = c._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style")
    if st is not None:
        c._element.remove(st)   # 테마 선 스타일(그림자)을 빼고 색·굵기만 쓴다
    c.line.color.rgb = color
    c.line.width = Pt(width)
    if arrow:
        ln = c.line._get_or_add_ln()
        tail = etree.SubElement(ln, "{http://schemas.openxmlformats.org/drawingml/2006/main}tailEnd")
        tail.set("type", "triangle")
        tail.set("w", "med")
        tail.set("len", "med")
    return c


def circle(s, x, y, d, label, filled=False, size=16):
    sh = rect(s, x, y, d, d, fill=ACC if filled else WHITE, line=ACC, lw=2, shape=MSO_SHAPE.OVAL)
    tf = sh.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name, r.font.size, r.font.bold = FONT, Pt(size), True
    r.font.color.rgb = WHITE if filled else ACC
    return sh


def picture_in(s, path, x, y, w, h, border=True):
    """그림을 상자 안에 비율 그대로 맞춰 가운데 놓는다."""
    from PIL import Image
    with Image.open(path) as im:
        r = im.width / im.height
    pw, ph = (w, int(w / r)) if w / h < r else (int(h * r), h)
    px, py = x + (w - pw) // 2, y + (h - ph) // 2
    pic = s.shapes.add_picture(str(path), *_e(px, py, pw, ph))
    if border:
        pic.line.color.rgb = LINE
        pic.line.width = Pt(0.75)
    return pic


def slot(s, x, y, w, h, label, image=None):
    """캡처·영상이 들어갈 자리. 그림 파일이 있으면 그림을, 없으면 점선 상자를 둔다."""
    if image is not None and Path(image).exists():
        return picture_in(s, image, x, y, w, h)
    b = rect(s, x, y, w, h, fill=rgb("F7F8FA"), line=MUTE, lw=1.25)
    b.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    txt(s, x, y + h / 2 - I(0.35), w, I(0.7), [[("자리", {"bold": True})], label], size=13, color=MUTE, align=PP_ALIGN.CENTER)
    return b


def callout(s, x, y, w, h, runs, size=16):
    """왼쪽 강조 막대가 있는 연한 상자."""
    rect(s, x, y, w, h, fill=SOFT)
    rect(s, x, y, I(0.08), h, fill=ACC)
    txt(s, x + I(0.4), y, w - I(0.6), h, runs, size=size, anchor=MSO_ANCHOR.MIDDLE, line=1.25, spacing=size * 0.35)   # 12/08: 상자 안 줄 간격을 넓힘


def chip(s, x, y, w, label, filled=True, size=12):
    sh = rect(s, x, y, w, I(0.36), fill=ACC if filled else WHITE, line=None if filled else ACC, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    txt(s, x, y, w, I(0.36), label, size=size, bold=True, color=WHITE if filled else ACC, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    return sh


# ---------- 장 틀 ----------

def new(prs, dark=False):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = ACC if dark else WHITE
    return s


def frame(s, crumb, no, source=None):
    """왼쪽 위 '절 · 주제', 오른쪽 위 서비스 이름, 아래 출처 줄과 쪽 번호."""
    # 12/08: 위쪽 '절 · 주제'는 더 왼쪽 위로, 아래 출처 줄은 더 왼쪽 아래로 (본문과 겹쳐 보이지 않게)
    txt(s, EDGE, I(0.2), I(8), I(0.3), crumb, size=11, color=MUTE)
    txt(s, SW - EDGE - I(3), I(0.18), I(3), I(0.35), BRAND, size=13, bold=True, color=ACC, align=PP_ALIGN.RIGHT)
    if source:
        txt(s, EDGE, SH - I(0.4), I(11.5), I(0.3), source, size=9, color=MUTE)
    txt(s, SW - EDGE - I(1), SH - I(0.4), I(1), I(0.3), str(no), size=10, color=MUTE, align=PP_ALIGN.RIGHT, name="PageNo")


def title(s, parts, sub=None, y=I(0.95), size=30):
    """가운데 제목. parts: [글자 또는 (글자, True=강조)]"""
    runs = [(p[0], {"color": ACC}) if isinstance(p, tuple) else (p, {}) for p in parts]
    txt(s, MX, y, FULL, I(0.75), [runs], size=size, bold=True, align=PP_ALIGN.CENTER, name="Title")
    if sub:
        txt(s, MX, y + I(0.72), FULL, I(0.4), sub, size=14, color=SUB, align=PP_ALIGN.CENTER)


def bignum(s, x, y, w, num, unit, labels, color=ACC, size=54, align=PP_ALIGN.LEFT):
    nh = I(max(1.0, size / 56))
    txt(s, x, y, w, nh, [[(num, {"size": size, "bold": True, "color": color}), (unit, {"size": size * 0.42, "bold": True, "color": color})]],
        align=align)
    txt(s, x, y + nh, w, I(0.8), labels, size=14, color=SUB, align=align)


def numlist(s, x, y, w, items, gap=I(0.95), num_size=26, sep=True):
    """items: [(번호, 굵은 제목, 회색 설명)]"""
    for i, (n, t, d) in enumerate(items):
        yy = y + i * gap
        txt(s, x, yy - I(0.05), I(0.8), I(0.6), n, size=num_size, bold=True, color=ACC)
        txt(s, x + I(0.85), yy, w - I(0.85), I(0.45), t, size=17, bold=True)
        if d:
            txt(s, x + I(0.85), yy + I(0.42), w - I(0.85), I(0.5), d, size=12.5, color=SUB)
        if sep and i < len(items) - 1:
            line(s, x + I(0.85), yy + gap - I(0.12), x + w, yy + gap - I(0.12))


def grid(s, x, y, w, header, rows, widths, row_h=I(0.62), size=14, hl=None, first_bold=True, head_h=None):
    """흰 바탕 표: 머리줄 아래 굵은 선, 줄마다 얇은 선. hl: 강조할 열 번호(연한 바탕 + 파란 글자)."""
    head_h = head_h or row_h
    tot = sum(widths)
    xs = [x]
    for wd in widths:
        xs.append(xs[-1] + Emu(int(w * wd / tot)))
    total_h = head_h + row_h * len(rows)
    if hl is not None:
        rect(s, xs[hl], y, xs[hl + 1] - xs[hl], total_h, fill=SOFT)
    for j, hd in enumerate(header):
        txt(s, xs[j] + I(0.12), y, xs[j + 1] - xs[j] - I(0.24), head_h, hd, size=size + 1, bold=True,
            color=ACC if j == hl else INK, align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    line(s, x, y + head_h, x + w, y + head_h, INK, 1.5)
    for i, row in enumerate(rows):
        yy = y + head_h + i * row_h
        for j, v in enumerate(row):
            txt(s, xs[j] + I(0.12), yy, xs[j + 1] - xs[j] - I(0.24), row_h, str(v).split("\n"), size=size, spacing=0, line=1.05,   # 표 칸은 한 문장을 나눈 것이라 붙여 씀
                bold=(j == 0 and first_bold) or j == hl, color=ACC if j == hl else (SUB if j == 0 else INK),
                align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        line(s, x, yy + row_h, x + w, yy + row_h, LINE, 0.75)


# ---------- 01 배경 (1~4) ----------

def s01_cover(prs, no):
    s = new(prs, dark=True)
    txt(s, EDGE, I(0.2), I(9), I(0.4), "2026 유원대학교 캡스톤디자인 2  ·  졸업작품 최종 발표  ·  RAG + sLLM", size=13, color=rgb("DCE4FA"))
    txt(s, MX, I(1.55), I(8.5), I(1.5), BRAND, size=72, bold=True, color=WHITE, name="Title")
    line(s, MX, I(3.25), MX + I(0.9), I(3.25), WHITE, 2)
    txt(s, MX, I(3.5), I(8), I(1.4), ["흩어진 학교 정보를", "근거와 함께 답하는 질의응답 서비스"], size=28, bold=True, color=WHITE, spacing=0, line=1.2)
    qr_card(s, MX - I(0.1), I(4.8), I(5.0), I(1.3))
    txt(s, MX, I(6.5), I(8), I(0.4), "캡스톤디자인 2  ·  1조   송승현  ·  이승우", size=14, color=rgb("DCE4FA"))
    if MASCOT.exists():
        s.shapes.add_picture(str(MASCOT), *_e(SW - MX - I(3.7), I(1.35), int(I(4.9) * MASCOT_RATIO), I(4.9)))
    return s


SITE = "https://askcampus.link"
QR = PREP / "그림" / "qr_askcampus.png"


def qr_card(s, x, y, w, h):
    """12/09: 첫 장 · 마지막 장의 접속 카드 (QR + 주소). 카드 · QR · 주소를 누르면 사이트가 열린다."""
    card = rect(s, x, y, w, h, fill=WHITE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
    card.click_action.hyperlink.address = SITE
    pad = I(0.12)
    q = h - 2 * pad
    if QR.exists():
        pic = s.shapes.add_picture(str(QR), *_e(x + pad, y + pad, q, q))
        pic.click_action.hyperlink.address = SITE
    tx = x + pad + q + I(0.3)
    txt(s, tx, y + h * 0.18, w - (tx - x) - pad, I(0.4), "지금 눌러 보기", size=14, color=SUB)
    t = txt(s, tx, y + h * 0.48, w - (tx - x) - pad, I(0.5), "askcampus.link", size=22, bold=True, color=INK)
    t.click_action.hyperlink.address = SITE
    return card


def s02_hook(prs, no):
    s = new(prs)
    frame(s, "01 배경  ·  공감 질문", no, "유원대학교 홈페이지 · AI소프트웨어학과 · 생활관 사이트 · 학사공지 화면")
    title(s, ["학교 홈페이지에서 원하는 정보, ", ("몇 번 만에", True), " 찾으셨나요?"])
    slot(s, MX, I(2.05), I(6.9), I(4.2), "학교 · 학과 · 생활관 사이트 캡처", FIG / "s03_sites.png")
    x = MX + I(7.4)
    steps = [("40곳 이상의 사이트에 분산", "학교 홈페이지 · 학과 31곳 · 부속기관 10곳 · 생활관"), ("진입 시 팝업 노출", "학교 · 학과 홈페이지 첫 화면"),
             ("사이트마다 메뉴 구조가 상이", "동일한 유형의 정보도 위치가 제각각"), ("핵심 내용은 첨부 파일 안", "공지 본문이 아닌 PDF · HWP에 수록")]
    for i, (t, d) in enumerate(steps):
        yy = I(2.1) + i * I(0.98)
        circle(s, x, yy, I(0.55), str(i + 1), size=15)
        if i < 3:
            line(s, x + I(0.275), yy + I(0.55), x + I(0.275), yy + I(0.98), LINE, 1.5)
        txt(s, x + I(0.8), yy + I(0.02), I(4.4), I(0.4), t, size=16, bold=True)
        txt(s, x + I(0.8), yy + I(0.4), I(4.4), I(0.4), d, size=12, color=SUB)
    txt(s, MX, I(6.4), FULL, I(0.45), [[("문제는 정보의 부재가 아니라 ", {}), ("정보의 분산", {"color": ACC})]], size=18, bold=True, align=PP_ALIGN.CENTER)
    return s


def s03_problem(prs, no):
    s = new(prs)
    frame(s, "01 배경  ·  원인과 기존 방법의 한계", no, "사전 설문 9명 (아산캠퍼스)")
    title(s, [("정보는 분산되어 있고", True), ", 검색은 키워드 일치에 의존한다"])
    rows = [["학교 최신 자료", "여러 사이트에 분산", "미보유", "매일 수집해\n통합 검색"],
            ["자연어 질의", "키워드 일치 필요", "가능", "가능"],
            ["출처 · 원문 확인", "가능", "불가", "출처 · 원문 ·\n메뉴 위치 제시"],
            ["근거가 없을 때", "결과 없음", "환각 가능성", "답변 보류\n+ 관리자 전달"],
            ["질문의 외부 전송", "—", "있음", "없음"]]
    tw = I(7.6)
    grid(s, MX, I(2.0), tw, ["", "학교 포털 검색", "범용 AI", BRAND], rows, [2.2, 1.9, 1.7, 2.4], row_h=I(0.66), size=13, hl=3)
    x = MX + tw + I(0.35)
    w = SW - MX - x
    # 12/08: 구글폼 '응답 → 요약' 화면의 Q2·Q4 원형 그래프 캡처를 합친 그림
    slot(s, x, I(1.9), w, I(3.75), "구글폼 응답 그래프 캡처\n(사전 설문 결과 화면)", FIG / "survey_graph.png")
    txt(s, x, I(5.75), w, I(0.9), [[("사전 설문 9명  ", {"bold": True, "color": ACC})], "7명 검색 · 메뉴 이용 불편", "8명 사용 의향 있음"], spacing=2, line=1.1,
        size=13, color=INK)
    return s


def s04_scope(prs, no):
    s = new(prs)
    frame(s, "01 배경  ·  목표와 범위", no, "요구사항 정의서 v1.11")
    title(s, ["근거 없는 답은 하지 않고, ", ("관리자 답변이 다시 근거", True), "가 된다"])
    txt(s, MX, I(1.95), I(6), I(0.35), "목표", size=13, color=MUTE)
    numlist(s, MX, I(2.4), I(6.3), [("01", "근거 기반 답변", "학교 자료에서 찾은 근거로만 답하고, 출처와 원문을 제시"),
                                    ("02", "근거 부재 시 답변 보류", "추측하지 않고 \"찾을 수 없습니다\"와 담당 부서를 안내"),
                                    ("03", "관리자 답변의 지식화", "미응답 질문에 관리자가 답하면 즉시 FAQ로 반영")], gap=I(1.08))
    x = MX + I(7.0)
    line(s, x - I(0.35), I(2.0), x - I(0.35), I(5.5), LINE, 1)
    txt(s, x, I(1.95), I(5), I(0.35), "구현 기능", size=13, color=MUTE)
    items = ["출처 · 원문 링크를 포함한 답변", "통학버스 · 학식 · 학사일정 · 환불의 규칙 기반 계산", "필수 정보 누락 시 재질문",
             "미응답 질문 → 관리 웹 → FAQ 반영", "학교 자료 일일 자동 수집 (첨부 파일 · OCR 포함)"]
    for i, t in enumerate(items):
        yy = I(2.42) + i * I(0.62)
        txt(s, x, yy, I(0.4), I(0.4), "✓", size=16, bold=True, color=ACC)
        txt(s, x + I(0.45), yy + I(0.02), SW - MX - x - I(0.45), I(0.4), t, size=15, bold=True)
    callout(s, MX, I(5.8), FULL, I(0.75), [[("제외 범위  ", {"bold": True, "color": ACC}),
                                            ("대화 기록 · 마감 일정 화면 · 관심 일정 알림 · 요약 메일 · 이메일 인증 로그인", {})]], size=14)
    return s


# ---------- 02 시연 (5) ----------

def s_chatbot(prs, no):
    """12/08 추가: 학교 챗봇(U&I)과 무엇이 다른가. 학교 챗봇 쪽은 첫 화면 안내 문구와 주소로 확인한 사실만 씀."""
    s = new(prs)
    frame(s, "01 배경  ·  학교 챗봇과의 차이", no, "유원대학교 대표 홈페이지 챗봇 U&I 첫 화면 (u1chat.factchat.bot)")
    title(s, ["기존 학교 챗봇 U&I와의 ", ("차이", True)])
    slot(s, MX, I(1.85), I(2.75), I(4.95), "학교 챗봇 U&I 첫 화면", FIG / "s05_school_chatbot.png")
    rows = [["운영 방식", "외부 업체 챗봇 플랫폼\n(팩트챗)", "자체 구축한 검색 · 모델을\n자체 서버에서 구동"],
            ["지식 출처", "\"관련 기관의 공시 자료\"\n(챗봇 안내 문구)", "홈페이지 공지 · 첨부 · 학과 사이트 ·\n통학버스 · 학식, 매일 갱신"],
            ["질문 처리 위치", "외부 업체 서버", "자체 서버 (외부 전송 없음)"],
            ["답변 검증", "참고용으로 안내\n(담당 부서 확인 권고)", "근거 공지 · 원문 링크 제시,\n미응답은 관리자 답변 → FAQ"],
            ["이용 절차", "보안 인증(사람 확인) 후 질문", "인증 없이 즉시 질문"]]
    gx = MX + I(3.15)
    grid(s, gx, I(1.9), SW - MX - gx, ["", "학교 챗봇 U&I", BRAND], rows, [2.0, 3.4, 4.2], row_h=I(0.82), size=13, hl=2, head_h=I(0.55))
    return s


BOOKMARKS = [("버스", 15700), ("출처", 21100), ("되묻기", 26500), ("모름", 31900), ("관리자", 37300), ("FAQ", 42700)]


def movie_options(s, mv):
    """12/08 요청: 전체 화면으로 재생하고, 장면마다 책갈피를 둔다 (슬라이드 쇼에서 Alt+End로 다음 책갈피, Alt+P 재생/멈춤).
    책갈피 시각은 장면이 다 나타난 뒤(장면 시작 + 1초). 장면 시각은 시연_촬영계획.md 표와 같다."""
    P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
    media = mv._element.find(".//{%s}media" % P14)
    if media is not None:
        lst = etree.SubElement(media, "{%s}bmkLst" % P14)
        for name, ms in BOOKMARKS:
            b = etree.SubElement(lst, "{%s}bmk" % P14)
            b.set("name", name)
            b.set("time", str(ms))
    for v in s._element.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}video"):
        v.set("fullScrn", "1")


def s05_demo(prs, no):
    s = new(prs)
    frame(s, "02 시연  ·  주요 시나리오", no, "실제 서버 화면")
    title(s, [("실제 서비스 화면", True), "으로 보는 주요 기능"])
    if VIDEO.exists():
        vw, vh = I(7.6), int(I(7.6) * 9 / 16)
        mv = s.shapes.add_movie(str(VIDEO), *_e(MX, I(2.0), vw, vh), poster_frame_image=str(FIG / "video_poster.png"), mime_type="video/mp4")
        movie_options(s, mv)
        txt(s, MX, I(2.0) + vh + I(0.08), I(7.6), I(0.3), "클릭하면 전체 화면 재생 · Alt+P 멈춤/재생 · Alt+End 다음 장면 책갈피 · 51.6초", size=10.5, color=MUTE)
    else:
        slot(s, MX, I(2.0), I(7.6), I(4.45), "시연 영상 (장면별 자막 포함)")
    x = MX + I(8.0)
    # 12/08: 영상 장면 번호(8개)와 이 목록 번호(4개)가 달라 헷갈렸다 → 번호 대신 영상에서 그 장면이 나오는 시각
    txt(s, x, I(2.0), I(4.5), I(0.35), "주요 장면 (재생 시각)", size=13, color=MUTE)
    numlist(s, x, I(2.45), SW - MX - x, [("0:15", "\"두정역 다음 통학버스?\"", "현재 시각 기준 다음 차편을 코드로 계산"),
                                         ("0:20", "\"계절학기 환불 기준?\"", "근거 · 출처 · 원문 링크 제시"),
                                         ("0:26", "정류장 없이 질문한 경우", "정류장을 재질문"),
                                         ("0:31", "자료에 없는 질문", "답변 보류 → 관리자 답변 → FAQ로 응답")], gap=I(1.0), num_size=18)
    return s


# ---------- 03 만든 방식 (6~13) ----------

def bar_chart(s, x, y, w, h, cats, vals, fmt, color, vmin=None, vmax=None):
    """가로 막대 그래프 (파워포인트 차트, 막대 끝에 값)."""
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
    cd = CategoryChartData()
    cd.categories = list(reversed(cats))
    cd.add_series("값", list(reversed(vals)))
    gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, *_e(x, y, w, h), cd)
    ch = gf.chart
    ch.has_legend = False
    ch.has_title = False
    ch.font.name, ch.font.size = FONT, Pt(11)
    plot = ch.plots[0]
    plot.gap_width = 60
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.number_format = '0' if "{:.0f}" in fmt else '0.000'
    dl.number_format_is_linked = False
    dl.position = XL_LABEL_POSITION.OUTSIDE_END
    dl.font.size, dl.font.bold, dl.font.color.rgb = Pt(11), True, INK
    ser = plot.series[0]
    ser.format.fill.solid()
    ser.format.fill.fore_color.rgb = color
    va = ch.value_axis
    va.visible = False
    va.has_major_gridlines = False
    if vmin is not None:
        va.minimum_scale = vmin
    if vmax is not None:
        va.maximum_scale = vmax * 1.012
    else:
        va.maximum_scale = max(vals) * 1.3
    ca = ch.category_axis
    ca.tick_labels.font.size = Pt(11)
    ca.tick_labels.font.color.rgb = SUB
    ca.format.line.fill.background()
    return gf


def s06_process(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  개발 프로세스", no, "오류 보고서 · GitHub PR 기록")
    title(s, ["모든 수정은 ", ("정량 검증", True), "을 거쳐 반영했다"])
    nodes = [("설계 문서", "변경 이력 관리", I(2.85), I(2.0)), ("브랜치 → PR", "병합 전 개인정보 검사", I(5.25), I(3.3)),
             ("동일 평가셋으로 측정", "검색 평가 · 108문항", I(2.85), I(4.6)), ("오류 보고서", "증상 → 원인 → 해결 → 재발 방지", I(0.45), I(3.3))]
    w, h = I(2.6), I(1.0)
    for i, (t, d, x, y) in enumerate(nodes):
        rect(s, MX + x - I(0.45), y, w, h, fill=ACC if i == 2 else WHITE, line=ACC, lw=1.5, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.15)
        c = WHITE if i == 2 else INK
        txt(s, MX + x - I(0.45), y + I(0.1), w, I(0.42), t, size=16, bold=True, color=c, align=PP_ALIGN.CENTER)
        txt(s, MX + x - I(0.45), y + I(0.52), w, I(0.4), d, size=11.5, color=WHITE if i == 2 else SUB, align=PP_ALIGN.CENTER)
    ax = MX - I(0.45)
    line(s, ax + I(5.45), I(2.5), ax + I(6.55), I(3.25), ACC, 1.5, True)
    line(s, ax + I(6.55), I(4.35), ax + I(5.45), I(5.05), ACC, 1.5, True)
    line(s, ax + I(2.85), I(5.05), ax + I(1.75), I(4.35), ACC, 1.5, True)
    line(s, ax + I(1.75), I(3.25), ax + I(2.85), I(2.5), ACC, 1.5, True)
    txt(s, ax + I(2.85), I(3.55), I(2.6), I(0.5), "개선 시 반영\n문제 시 기록", size=12, color=SUB, align=PP_ALIGN.CENTER)
    x = MX + I(7.9)
    line(s, x - I(0.3), I(1.95), x - I(0.3), I(5.45), LINE, 1)
    w = SW - MX - x
    txt(s, x, I(2.1), w, I(0.4), [[("오류 보고서 17건", {"bold": True})], ], size=16)
    bar_chart(s, x, I(2.6), w, I(2.6), ["답변 품질", "수집", "개발 환경 · 도구"], [9, 2, 6], "{:.0f}건", ACC)
    callout(s, MX, I(5.75), FULL, I(1.05), [[("기록 활용 사례  ", {"bold": True, "color": ACC}),
                                             ("학생 게시판 글의 수집 문제를 기록 → 이튿날 이를 근거로 '제외' 대신 '이름 · 학번 마스킹 후 수집'으로 개선", {})],
                                            [("PR  ", {"bold": True, "color": ACC}), ("모든 변경에 변경 내용과 사유를 기록", {})],
                                            [("역할  ", {"bold": True, "color": ACC}),
                                             ("송승현(조장) 백엔드 전체   ·   이승우(조원) 프론트엔드 전체 · 문서 · 테스트   →  상호 PR 검토", {})]],
            size=12.5)
    return s


def s07_timeline(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  진행보고서로 본 13주", no, "진행보고서 1차 10/10 · 2차 11/03 · 3차 11/10 · 4차 11/24 · 5차 11/25 · 6차 12/07 (각 보고서 첫 요약 절)")
    title(s, ["진행보고서 6번, ", ("보고서마다 방향을 하나씩", True), " 바꿨다"])
    pts = [("10/10", "학과 조교를\n답변 담당자로,\n채팅 화면 중심"), ("11/03", "MVP 동작,\n버스 시간은 코드가 계산"),
           ("11/10", "108문항 질문셋으로\n측정 시작"), ("11/24", "모델 13개 비교 →\nA.X 4.0 Light,\n관리자 답변 흐름"),
           ("11/25", "Figma 시안으로\n학생 화면 통일"), ("12/07", "첨부까지 매일 수집,\n리랭커는 느려서 미반영")]
    n = len(pts)
    w = FULL / n
    y = I(2.55)
    line(s, MX + w / 2, y + I(0.3), MX + FULL - w / 2, y + I(0.3), LINE, 1.5)
    for i, (d, t) in enumerate(pts):
        cx = MX + i * w + w / 2
        circle(s, cx - I(0.3), y, I(0.6), f"{i + 1}차", filled=(i == n - 1), size=12)
        txt(s, MX + i * w, y + I(0.75), w, I(0.4), d, size=17, bold=True, align=PP_ALIGN.CENTER)
        txt(s, MX + i * w + I(0.05), y + I(1.2), w - I(0.1), I(1.0), t.split("\n"), size=12.5, color=SUB, align=PP_ALIGN.CENTER)
    callout(s, MX, I(5.55), FULL, I(0.85), [[("계획과 다르게 간 것  ", {"bold": True, "color": ACC}),
                                             ("파인튜닝은 계획서 7주차였지만, 효과를 재려면 평가 질문셋이 먼저 있어야 해서 순서를 바꿨다", {})]], size=15)
    return s


def s08_data(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  데이터", no, "README 수집 범위")
    title(s, [("학교 공개 자료만", True), " 수집하고, 매일 갱신한다"])
    numlist(s, MX, I(2.1), I(7.2), [("01", "홈페이지", "메뉴 · 공지(학사·일반·장학) · 학사일정 · 통학버스 · 동아리"),
                                    ("02", "학과 · 대학원 · 부속기관 · 생활관", "학과 사이트, 입학안내 · 취창업지원센터 등 10곳, 생활관 규정 · 공지"),
                                    ("03", "첨부파일 본문", "PDF · HWP · DOCX · XLSX, 그림만 있는 파일은 글자 인식(OCR)"),
                                    ("04", "학교 FAQ · Q&A", "로그인 게시판, 작성자 정보 미저장")], gap=I(0.92), num_size=22)
    x = MX + I(7.9)
    line(s, x - I(0.35), I(2.1), x - I(0.35), I(5.5), LINE, 1)
    bignum(s, x, I(2.05), I(4.4), "14,312", "", ["검색용 문서 청크"], size=50)
    bignum(s, x, I(3.85), I(4.4), "31", "곳", ["학과 · 대학원 사이트"], size=50)
    callout(s, MX, I(5.95), FULL, I(0.7), [[("매일 새벽 전체 재수집 · 답변마다 수집일 표시  ", {"bold": True, "color": ACC}),
                                            ("개인정보 포함 영역은 수집 제외", {})]], size=14)
    return s


def s09_pipeline(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  답변 구조", no, "README 답변 과정  ·  노란 칸 = 해당 단계의 도입 계기")
    title(s, [("환각을 막는", True), " 7단계 답변 파이프라인"])
    steps = [("재질문", "정류장 · 학과\n누락 질문", "정류장 누락 시\n부정확한 답변"), ("FAQ", "관리자 등록\n동일 질문", "동일 질문\n반복 유입"),
             ("코드 계산", "버스 · 학식 ·\n학사일정 · 환불", "모델의 시간\n계산 오류"), ("검색", "유사도가 기준 미만이면\n답변 보류", "근거 없는\n환각 답변"),
             ("sLLM", "상위 근거 3개로\n답변 생성", "8GB GPU\n자원 제약"), ("수치 검증", "근거 밖 수치 ·\n날짜 제거", "근거에 없는\n금액 생성"),
             ("출처", "인용한 근거만\n출처 표기", "미인용 문서의\n출처 표기")]
    n = len(steps)
    w = FULL / n
    y = I(2.15)
    line(s, MX + w / 2, y + I(0.32), MX + FULL - w / 2, y + I(0.32), LINE, 1.5)
    for i, (t, d, rep) in enumerate(steps):
        cx = MX + i * w + w / 2
        circle(s, cx - I(0.32), y, I(0.64), str(i + 1), filled=(i == 4), size=16)
        txt(s, MX + i * w, y + I(0.78), w, I(0.4), t, size=16, bold=True, color=ACC if i == 4 else INK, align=PP_ALIGN.CENTER)
        txt(s, MX + i * w, y + I(1.2), w, I(0.7), d.split("\n"), size=11.5, color=SUB, align=PP_ALIGN.CENTER, spacing=0)
        rect(s, MX + i * w + I(0.1), y + I(1.95), w - I(0.2), I(0.62), fill=rgb("FFF6D8"), shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        txt(s, MX + i * w + I(0.1), y + I(1.95), w - I(0.2), I(0.62), rep.split("\n"), size=10.5, color=INK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, spacing=0)
    half = (FULL - I(0.3)) / 2
    callout(s, MX, I(5.05), half, I(1.4), [[("AI가 하는 일  ", {"bold": True, "color": ACC}), ("⑤ 근거 기반 문장 생성", {})],
                                           [("코드가 하는 일  ", {"bold": True, "color": ACC}), ("계산 · 판정 · 검사 (나머지 6단계)", {})],
                                           [("검색 기준  ", {"bold": True, "color": ACC}), ("평가셋으로 임곗값을 비교해 결정", {})]], size=13)
    callout(s, MX + half + I(0.3), I(5.05), half, I(1.4), [[("근거 부재 시  ", {"bold": True, "color": ACC})],
                                                         "\"찾을 수 없습니다\" + 문의처 → 답변 대기", "→ 관리자 답변 → 이후 ② FAQ로 응답"], size=14)
    return s


def failure(s, cells, result_big, result_label, report=None):
    """실패 사례 틀: 01 증상 → 02 원인 → 03 수정 → 04 재측정 (11·12장 공통)."""
    names = ["증상", "원인", "수정", "재측정"]
    w = FULL / 4
    y = I(2.05)
    for i, (nm, body) in enumerate(zip(names, cells + [None])):
        x = MX + i * w
        txt(s, x + I(0.1), y, I(0.8), I(0.55), f"0{i + 1}", size=26, bold=True, color=ACC)
        txt(s, x + I(0.85), y + I(0.08), w - I(1.0), I(0.45), nm, size=18, bold=True)
        if i < 3:
            line(s, x + w - I(0.05), y + I(0.1), x + w - I(0.05), y + I(2.4), LINE, 1)
        if i == 3:
            txt(s, x + I(0.15), y + I(0.65), w - I(0.3), I(0.8), result_big, size=40, bold=True, color=ACC)
            txt(s, x + I(0.15), y + I(1.45), w - I(0.3), I(1.0), result_label, size=12.5, color=SUB)
        else:
            txt(s, x + I(0.15), y + I(0.65), w - I(0.4), I(1.8), body, size=12.5, color=INK, spacing=7, bullet=True)
    slot(s, MX, I(4.65), FULL, I(1.85), "오류 보고서 캡처 — '근본 원인' 한 줄을 노란 상자로 강조", report)


def s10_fail_bus(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  실패 사례", no, "오류 보고서 · 시간 계산 시험")
    title(s, ["결정적 계산은 모델이 아닌 ", ("코드", True), "로 처리한다"], sub="첫 번째 오류 보고서 · \"최단 버스 시각 오답\"")
    failure(s, [["월요일 07:37 \"두정역 가장 빠른 버스\"", "08:00이 아닌 10:15로 오답"],
                ["시간표가 여러 청크로 분할되어 08:00 청크가 검색에서 누락", "모델에 현재 시각 정보 부재", "전체 표와 시각을 제공해도 소형 모델은 최근접 시각 선택 실패"],
                ["정류장 인식 시 코드가 시간표에서 직접 계산", "평일 · 주말 · 방학 시간표 자동 선택", "모든 답변에 현재 날짜 · 요일 · 시각 제공"]],
            "전부 통과", ["시각별 시나리오 테스트", "모델 호출 없이 즉시 응답"], FIG / "s10_report_short.png")
    return s


def s11_fail_pdf(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  실패 사례 ②  ·  오류 보고서 2026-12-07", no, "오류보고서/2026-12-07_attachment-questions-not-answered.md  ·  PR #18~#22  ·  진행보고서 6차 7-3절")
    title(s, ["PDF를 못 읽은 게 아니라, ", ("근거를 고르는 과정", True), "이 틀렸다"], sub="오류 보고서 (12/07) · \"첨부 PDF에 있는 내용을 물으면 찾을 수 없다고 답한 문제\"")
    failure(s, [["\"이번 학기 기숙사 언제 입관?\"", "답: \"찾을 수 없습니다\"", "입관일은 첨부 PDF에 있었음"],
                ["글자는 제대로 뽑혀 있었음", "결함 7종: '기숙사' ≠ '생활관', 재게시본을 새 판으로 착각, 같은 본문이 근거 자리 차지 등"],
                ["결함마다 고침", "'기숙사' → '생활관(기숙사)'으로 찾기", "옛 판은 연도 · 학기가 다를 때만 제외, 같은 본문은 한 번만"]],
            "13/14", ["원인 찾기에 쓴 질문 (전 11/14)", "처음 보는 질문은 9/10 그대로"], FIG / "s11_report_short.png")
    return s


def s12_measure(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  성능 평가", no, "모델 비교 기록 · 검색 평가 (검증용 질문)  ·  평가셋은 팀 자체 제작")
    title(s, ["수정마다 ", ("동일 평가셋으로 재측정", True), "했다"])
    half = FULL / 2
    bignum(s, MX, I(2.1), half - I(0.4), "62", " / 63", ["답변 모델 A.X 4.0 Light", "한국어 모델 13종 비교 · 공동 1위 중 최고 속도"],
           size=64, align=PP_ALIGN.CENTER)
    line(s, MX + half, I(2.15), MX + half, I(4.4), LINE, 1)
    bignum(s, MX + half + I(0.4), I(2.1), half - I(0.4), "112", " / 129", ["검색 — 정답 근거 검색 성공", "개발에 쓰지 않은 검증용 질문 기준"],
           size=64, align=PP_ALIGN.CENTER)
    callout(s, MX, I(4.95), FULL, I(1.35), [[("평가 질문 생성  ", {"bold": True, "color": ACC}), ("학교 자료 청크로부터 질문을 자동 생성 (메타 프롬프팅)", {})],
                                           [("대표 지표  ", {"bold": True, "color": ACC}), ("개발 과정에 노출되지 않은 검증용 질문 기준", {})]], size=15)
    return s


def s13_dropped(prs, no):
    s = new(prs)
    frame(s, "03 구현  ·  검토 후 미채택", no, "파인튜닝 과정 기록 · 리랭커 정리")
    title(s, ["실험했으나 채택 기준에 미달한 기법은 ", ("제외", True), "했다"])
    txt(s, MX, I(1.85), FULL, I(0.4), [[("채택 기준  ", {"bold": True, "color": ACC}), ("정확도 향상  ·  응답 지연 없음", {"bold": True})]], size=16, align=PP_ALIGN.CENTER)
    half = (FULL - I(0.6)) / 2
    cols = [("파인튜닝 (QLoRA, 2회)", [("방법", "근거와 답변을 사람이 검수 · 승인한 데이터로 학습"),
                                       ("결과", "동일 평가셋으로 전후 비교 → 정확도 개선 없음"),
                                       ("판단", "오답의 절반이 검색 · 데이터 문제 → 검색 개선을 우선")]),
            ("리랭커 (검색 결과 재정렬)", [("방법", "검색 후보를 재정렬하는 리랭킹 모델 적용"),
                                        ("결과", "검색 정확도는 향상, 질문당 20초 이상 지연"),
                                        ("판단", "응답 지연과 GPU 자원 한계로 제외")])]
    for k, (head, rows) in enumerate(cols):
        x = MX + k * (half + I(0.6))
        txt(s, x, I(2.45), half, I(0.45), head, size=19, bold=True)
        chip(s, x + half - I(1.1), I(2.48), I(1.1), "미채택", filled=False)
        line(s, x, I(3.0), x + half, I(3.0), INK, 1.5)
        for i, (lab, body) in enumerate(rows):
            yy = I(3.2) + i * I(0.85)
            txt(s, x, yy, I(1.0), I(0.4), lab, size=14, bold=True, color=ACC)
            txt(s, x + I(1.05), yy, half - I(1.05), I(0.75), body, size=14, color=INK)
            if i < 2:
                line(s, x, yy + I(0.75), x + half, yy + I(0.75))
    callout(s, MX, I(5.95), FULL, I(0.65), [[("원칙  ", {"bold": True, "color": ACC}), ("정량적 개선이 확인된 경우에만 반영", {"bold": True})]], size=15)
    return s


# ---------- 04 마무리 (14~17) ----------

def s14_privacy(prs, no):
    s = new(prs)
    frame(s, "04 마무리  ·  개인정보와 외부 전송", no, "README 개인정보 규칙")
    title(s, ["질문은 외부로 전송되지 않고, ", ("질문자 정보는 남지 않는다", True)])
    rows = [["학생 로그인", "없음. 이름 · 학번 · 기기 ID · IP 미저장"],
            ["질문 저장", "저장 전 전화번호 · 학번 패턴 마스킹"],
            ["외부 AI", "자체 서버에서 모델 구동, 외부 전송 없음"],
            ["수집 자료", "작성자 이름 등 개인정보 영역 수집 제외"],
            ["공개 저장소", "커밋 · 푸시 전 개인정보 검사, 학습 데이터 · DB 비공개"]]
    grid(s, MX, I(2.1), FULL, ["항목", "처리 방식"], rows, [2.5, 9.5], row_h=I(0.72), size=15, hl=None)
    return s


def s15_ops(prs, no):
    s = new(prs)
    frame(s, "04 마무리  ·  운영", no, "관리 웹 실제 화면 (시연용 질문)")
    title(s, ["미응답 질문은 관리자가 답하고, ", ("즉시 FAQ로 반영", True), "된다"])
    flow = ["미응답 질문", "관리 웹 답변 대기", "관리자 답변 등록", "FAQ 즉시 반영"]
    w = (FULL - 3 * I(0.5)) / 4
    for i, t in enumerate(flow):
        x = MX + i * (w + I(0.5))
        rect(s, x, I(1.85), w, I(0.55), fill=ACC if i == 3 else SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.3)
        txt(s, x, I(1.85), w, I(0.55), t, size=14, bold=True, color=WHITE if i == 3 else INK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        if i < 3:
            line(s, x + w + I(0.08), I(2.125), x + w + I(0.42), I(2.125), ACC, 1.5, True)
    half = (FULL - I(0.4)) / 2
    for k, (img, cap) in enumerate([(FIG / "s15_admin_answer.png", "답변 작성 화면"), (FIG / "s15_admin_faqs.png", "FAQ 관리 화면 — 등록 즉시 반영")]):
        x = MX + k * (half + I(0.4))
        slot(s, x, I(2.6), half, I(3.6), cap, img)
        txt(s, x, I(6.3), half, I(0.35), cap, size=12.5, color=SUB, align=PP_ALIGN.CENTER)
    return s


def s16_next(prs, no):
    s = new(prs)
    frame(s, "04 마무리  ·  앞으로", no, "진행보고서 6차 10절 남은 문제  ·  도메인 구매는 예정")
    title(s, ["지금의 한계와 ", ("다음에 할 일", True), "을 정해 두었다"])
    rows = [["그림만 있는 매뉴얼", "글자 인식이 깨져 검색이 잘 안 된다", "자주 묻는 내용은 관리자 FAQ로 보완\n(예: 전자출결 앱 안내 등록)"],
            ["노트북 서버", "꺼져 있으면 서비스와\n매일 수집이 멈춘다", "주소는 askcampus.link로 고정 (완료)\n이후 GPU 서버로 옮기기"],
            ["평가 질문", "지금은 저희가 만든 질문으로 잰다", "실제 학생 질문이 쌓이는 대로\n평가에 넣어 다시 잰다"]]
    grid(s, MX, I(2.05), FULL, ["문제", "지금", "다음"], rows, [3, 4.5, 4.5], row_h=I(1.05), size=15, hl=2, head_h=I(0.6))
    txt(s, MX, I(6.05), FULL, I(0.5), [[("원칙  ", {"bold": True, "color": ACC}), ("맞습니다 → 그래서 이렇게 하겠습니다", {"bold": True})]], size=16, align=PP_ALIGN.CENTER)
    return s


def s17_summary(prs, no):
    s = new(prs)
    frame(s, "04 마무리  ·  정리", no)
    title(s, ["흩어진 학교 정보를 ", ("근거 기반 질의응답", True), "으로 연결했다"])
    w = (FULL - 2 * I(0.4)) / 3
    for k, (h, d) in enumerate([("계산은 코드", ["통학버스 · 학식 · 학사일정 · 환불 등", "결정적 계산은", "규칙 기반 코드로 처리"]),
                                ("문장은 모델", ["상위 근거 3개로 답변 생성", "근거 밖 수치는 제거", "→ 인용한 근거만 출처 표기"]),
                                ("미응답은 관리자", ["근거가 없으면 답변 보류", "관리자가 답변을 등록하면", "→ 이후 질문부터 FAQ로 응답"])]):
        x = MX + k * (w + I(0.4))
        rect(s, x, I(1.95), w, I(2.05), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        txt(s, x + I(0.35), I(2.12), w - I(0.6), I(0.5), h, size=20, bold=True, color=ACC)
        txt(s, x + I(0.35), I(2.7), w - I(0.6), I(1.25), d, size=13.5, color=SUB, spacing=0, line=1.3)
    txt(s, MX, I(4.3), FULL, I(0.4), "시사점", size=14, bold=True, color=MUTE)
    numlist(s, MX, I(4.75), FULL, [("01", "소형 모델의 한계는 모델 확장보다 코드와 검증으로 보완했다",
                                    "오차가 허용되지 않는 시간 · 금액은 코드가, 모델은 근거 기반 문장 생성만"),
                                   ("02", "체계적인 기록으로 같은 문제의 재조사를 줄였다", "문제마다 오류 보고서, 변경마다 PR 설명")], gap=I(0.95), num_size=22)
    return s


def s_thanks(prs, no):
    """맨 마지막 장: 감사 인사와 팀."""
    s = new(prs, dark=True)
    txt(s, EDGE, I(0.2), I(8), I(0.4), "캡스톤디자인 2  ·  1조  ·  물어봐 캠퍼스", size=14, color=rgb("DCE4FA"))
    txt(s, MX, I(1.35), I(8), I(1.3), "감사합니다", size=60, bold=True, color=WHITE, name="Title")
    txt(s, MX, I(2.65), I(8.4), I(0.5), "흩어진 학교 정보를, 근거 기반 질의응답으로", size=20, color=WHITE)
    qr_card(s, MX - I(0.1), I(5.85), I(5.0), I(1.3))
    for k, (n, r, d) in enumerate(ROLES):
        y = I(3.7) + k * I(1.1)
        txt(s, MX, y, I(2.2), I(0.5), [[(n, {"size": 24, "bold": True}), (f"  {r}", {"size": 14})]], color=WHITE)
        txt(s, MX, y + I(0.5), I(8), I(0.4), d, size=14, color=rgb("DCE4FA"))
    if MASCOT.exists():
        s.shapes.add_picture(str(MASCOT), *_e(SW - MX - I(3.75), I(1.5), int(I(4.75) * MASCOT_RATIO), I(4.75)))
    return s


def s02_toc(prs, no):
    s = new(prs)
    frame(s, "목차", no)
    title(s, [("왜 → 무엇을 → 어떻게 → 마무리", True), " 순서로 말씀드립니다"], size=28)
    items = [("01", "배경", "문제 정의 · 기존 챗봇과의 차이 · 목표와 범위", "03~06"),
             ("02", "시연", "실제 서비스 화면으로 주요 기능 시연", "07"),
             ("03", "구현", "개발 프로세스 · 데이터 · 답변 파이프라인 · 실패 사례 · 성능 평가 · 미채택 기법", "08~13"),
             ("04", "마무리", "개인정보 · 운영 · 정리", "14~16")]
    y0, gap = I(2.15), I(1.05)
    for i, (n, t, d, pages) in enumerate(items):
        y = y0 + i * gap
        txt(s, MX, y, I(1.3), I(0.6), n, size=28, bold=True, color=ACC)
        txt(s, MX + I(1.4), y + I(0.04), I(3.0), I(0.55), t, size=22, bold=True)
        txt(s, MX + I(4.4), y + I(0.12), I(6.4), I(0.5), d, size=15, color=SUB)
        txt(s, SW - MX - I(1.5), y + I(0.12), I(1.5), I(0.5), pages, size=14, color=MUTE, align=PP_ALIGN.RIGHT)
        if i < len(items) - 1:
            line(s, MX, y + gap - I(0.18), SW - MX, y + gap - I(0.18))
    return s


# (함수, 장 이름, 초) — 시간은 목차 2절
SLIDES = [   # 12/08: 타임라인 · 실패 사례 ② · 앞으로 장은 뺌(함수는 남겨 둠), 학교 챗봇 비교 장 추가
    (s01_cover, "표지", 20), (s02_toc, "목차", 15), (s02_hook, "훅", 45), (s03_problem, "문제와 원인", 60), (s_chatbot, "학교 챗봇과의 차이", 90),
    (s04_scope, "목표와 범위", 45), (s05_demo, "시연", 75), (s06_process, "작업 방식", 80), (s08_data, "데이터", 45),
    (s09_pipeline, "구조 7단계", 90), (s10_fail_bus, "실패 사례", 60), (s12_measure, "측정 결과", 60),
    (s13_dropped, "해 보고 접은 것", 50), (s14_privacy, "개인정보", 35), (s15_ops, "운영", 45), (s17_summary, "정리", 50),
]
THANKS = (s_thanks, "감사합니다", 10)   # 맨 마지막 장 (12/08: 질의응답 대비 부록은 뺌)


def notes() -> dict[int, str]:
    """대본(최종발표_대본.md)의 '## n. 장 이름 (m:ss)' 절을 발표자 노트로 쓴다. 대본이 없으면 비워 둔다."""
    if not SCRIPT.exists():
        return {}
    body = SCRIPT.read_text(encoding="utf-8").split("## 장별 글자 수")[0]
    out = {}
    for sec in re.split(r"^## ", body, flags=re.M)[1:]:
        head, text = sec.split("\n", 1)
        m = re.match(r"(\d+)\. ", head)
        if m:
            who = head.rsplit("· ", 1)[1].strip() if "· " in head else ""   # 12/08: 장 제목 끝의 발표자
            out[int(m[1])] = (f"[발표: {who}]\n" if who else "") + re.sub(r"\*+", "", text.replace("---", "")).strip()   # 대본의 굵게 · 기울임 기호는 노트에서 뺌
    return out


def main():
    prs = Presentation()
    prs.slide_width, prs.slide_height = SW, SH
    script = notes()
    for i, (fn, _, _) in enumerate(SLIDES, 1):
        s = fn(prs, f"{i:02d}")
        if script.get(i):
            s.notes_slide.notes_text_frame.text = script[i]
    s = THANKS[0](prs, "")
    if script.get(len(SLIDES) + 1):
        s.notes_slide.notes_text_frame.text = script[len(SLIDES) + 1]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUT)
    total = sum(x[2] for x in SLIDES) + THANKS[2]
    print("saved", OUT.name, len(SLIDES), "+ 1 slides;", f"{total // 60}m{total % 60}s")
    for k, slide in enumerate(prs.slides, 1):
        t = next((sh.text_frame.text for sh in slide.shapes if sh.name == "Title"), "")
        print(f"{k:>2}. {t}")


if __name__ == "__main__":
    main()
