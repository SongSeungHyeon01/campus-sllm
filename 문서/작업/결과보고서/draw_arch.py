"""결과보고서 2.1절 전체 시스템 블록선도 (지금 구현 기준).

상자마다 제목과 줄 수로 높이를 정하고, 화살표는 상자 테두리에서 시작·끝나게 그린다.
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

plt.rcParams["font.family"] = "Malgun Gothic"
NAVY, BLUE, GRAY, ORANGE = "#1F3A5F", "#2F5BD3", "#55606E", "#C8553D"
FILL = {NAVY: "#EEF2F8", BLUE: "#EEF3FE", GRAY: "#F3F4F6", ORANGE: "#FFF4EF"}

W, H = 100, 80
fig, ax = plt.subplots(figsize=(10, 8), dpi=220)
ax.set_xlim(0, W)
ax.set_ylim(0, H)
ax.axis("off")

LINE = 3.4      # 본문 줄 간격
TITLE = 4.6     # 제목 줄 높이
PAD = 2.0


def box(x, top, w, title, lines, color, title_size=11.5, size=9.5):
    """위쪽 y(top)를 기준으로 상자를 그리고 (x, y, w, h)를 돌려준다."""
    h = PAD + TITLE + LINE * len(lines) + PAD
    y = top - h
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.6",
                                fc=FILL[color], ec=color, lw=1.8))
    ax.text(x + w / 2, top - PAD - TITLE / 2, title, ha="center", va="center",
            fontsize=title_size, weight="bold", color=color)
    ax.plot([x + 2, x + w - 2], [top - PAD - TITLE - 0.4] * 2, color=color, lw=0.8, alpha=0.5)
    for i, t in enumerate(lines):
        ax.text(x + w / 2, top - PAD - TITLE - 0.4 - LINE * (i + 0.6), t, ha="center", va="center",
                fontsize=size, color="#222")
    return x, y, w, h


def arrow(p, q, both=True):
    ax.annotate("", xy=q, xytext=p,
                arrowprops=dict(arrowstyle="<|-|>" if both else "-|>", color="#444", lw=1.3,
                                shrinkA=0, shrinkB=0, mutation_scale=12))


def label(x, y, text, ha="center"):
    ax.text(x, y, text, ha=ha, va="center", fontsize=9, color="#333",
            bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="none"))


# 1층: 사용자
stu = box(3, 78, 30, "학생", ["웹 채팅 (서버 첫 화면)", "Android 앱 (Kotlin)"], BLUE)
adm = box(67, 78, 30, "관리자", ["관리 웹 (/admin)", "답변 대기 · FAQ · 평가 결과"], BLUE)
ax.text(50, 71, "Cloudflare 터널로 외부 접속", ha="center", va="center", fontsize=9, color=GRAY, style="italic")

# 2층: 서버
srv = box(22, 55, 56, "FastAPI 서버  (노트북, RTX 5060 Laptop 8GB)", [
    "① 되묻기   ② FAQ (유사도 0.75 이상)",
    "③ 코드로 답: 통학버스 · 학식 · 학사일정 · 동아리",
    "      졸업요건 · 자퇴 환불 · 공모전",
    "④ 검색 (기준값 0.55)   ⑤ sLLM 답변",
    "⑥ 근거에 없는 숫자 검사   ⑦ 출처 최대 3개",
], NAVY, title_size=11, size=9.5)
sx, sy, sw, sh = srv

# 수집기 (서버 왼쪽)
col = box(1, 47, 17, "수집기", ["매일 04:00", "학교·학과 사이트", "FAQ · Q&A"], ORANGE, title_size=10.5, size=9)
arrow((col[0] + col[2], col[1] + col[3] / 2), (sx, col[1] + col[3] / 2), both=False)
label((col[0] + col[2] + sx) / 2, col[1] + col[3] / 2 + 2.6, "색인")

# 사용자 ↔ 서버
arrow((stu[0] + stu[2] / 2 + 4, stu[1]), (sx + 8, sy + sh))
arrow((adm[0] + adm[2] / 2 - 4, adm[1]), (sx + sw - 8, sy + sh))
label(stu[0] + stu[2] / 2 - 1, (stu[1] + sy + sh) / 2, "질문 / 답·출처", ha="right")
label(adm[0] + adm[2] / 2 + 1, (adm[1] + sy + sh) / 2, "답 등록·검토", ha="left")

# 3층: 데이터·모델
bw, gap, top = 22.5, 2, 22
xs = [1 + i * (bw + gap) for i in range(4)]
items = [
    ("SQLite", ["FAQ · 답변 대기", "질문 기록 · 피드백", "평가 · 학습 데이터"]),
    ("Chroma + KURE-v1", ["벡터 검색", "청크 3,176개", "(2026-12-01 색인)"]),
    ("A.X 4.0 Light 7B", ["4bit 양자화", "근거 기반 답변 생성", "노트북 GPU 실행"]),
    ("외부 API", ["충청남도 공모전", "OPEN API", "네이버 뉴스 검색"]),
]
for i, (x, (t, ls)) in enumerate(zip(xs, items)):
    b = box(x, top, bw, t, ls, GRAY, title_size=10.5, size=9)
    cx = x + bw / 2
    arrow((sx + sw * (i + 0.5) / 4, sy), (cx, b[1] + b[3]))

plt.savefig(sys.argv[1], bbox_inches="tight", pad_inches=0.15, facecolor="white")
print("saved", sys.argv[1])
