"""시연 영상용 실제 화면 캡처 (웹 채팅 휴대폰 크기 + 관리 웹). Edge를 playwright로 조작한다.

사용: (서버를 켠 상태에서) set ASK_ADMIN_PASSWORD=...  &&  python capture.py <저장 폴더>
끝나면 캡처가 남긴 질문 기록·답변 대기·FAQ를 지운다 (아래 '정리').
장면: 첫 화면 → 버스 → 계절학기 환불(출처 카드) → 되묻기 → 자료에 없는 질문 → 관리자 답 등록 → 같은 질문에 FAQ로 답
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
B = "http://127.0.0.1:8000"
DB = r"C:\dev\Campus sLLM\ask-campus\data\askcampus.db"
PW = os.environ["ASK_ADMIN_PASSWORD"]          # 관리 웹 비밀번호는 환경변수로만 받는다
DEMO_Q = "물어봐 캠퍼스는 누가 만들었어?"
DEMO_A = "물어봐 캠퍼스는 유원대학교 캡스톤디자인 1조(송승현, 이승우)가 졸업작품으로 만들었습니다."


def ask(page, q):
    n = page.locator(".row.bot").count()
    page.fill("#q", q)
    page.click("#send")
    for _ in range(240):
        time.sleep(0.5)
        if page.locator(".row.bot").count() > n and page.locator(".loading").count() == 0:
            break
    time.sleep(1.2)
    page.evaluate("document.getElementById('log').scrollTop = 1e9")
    time.sleep(0.6)


con0 = sqlite3.connect(DB)
START = con0.execute("SELECT max(log_id) FROM query_log").fetchone()[0] or 0
con0.close()

with sync_playwright() as p:
    br = p.chromium.launch(channel="msedge", headless=True)
    phone = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True)
    page = phone.new_page()
    page.goto(B + "/")
    time.sleep(2.5)                                   # 시작 화면 애니메이션
    page.screenshot(path=str(OUT / "00_splash.png"))
    if page.is_visible("#onboard"):
        time.sleep(0.5)
        page.screenshot(path=str(OUT / "01_campus.png"))
        page.click('.campus-card[data-campus="아산"]')
        page.click("#start")
    time.sleep(1.0)
    page.screenshot(path=str(OUT / "02_home.png"))

    ask(page, "두정역 다음 통학버스 언제야?")
    page.screenshot(path=str(OUT / "03_bus.png"))

    page.reload(); time.sleep(2.5)
    ask(page, "계절학기 환불 기준 알려줘")
    page.screenshot(path=str(OUT / "04_refund.png"))

    page.reload(); time.sleep(2.5)
    ask(page, "다음 버스 언제야?")
    page.screenshot(path=str(OUT / "05_clarify.png"))

    page.reload(); time.sleep(2.5)
    ask(page, DEMO_Q)
    page.screenshot(path=str(OUT / "06_notfound.png"))

    con = sqlite3.connect(DB)
    pid = con.execute("SELECT pending_id FROM pending_question WHERE question = ? AND status = '대기' ORDER BY pending_id DESC", (DEMO_Q,)).fetchone()
    con.close()
    print("pending", pid)

    desk = br.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=2)
    ap = desk.new_page()
    ap.goto(B + "/admin/login")
    ap.fill("input[type=password]", PW)
    ap.click("button[type=submit]")
    time.sleep(1)
    if pid:
        ap.goto(f"{B}/admin/pending/{pid[0]}")
        time.sleep(1)
        ap.fill("#a", DEMO_A)
        ap.screenshot(path=str(OUT / "07_admin_answer.png"))
        ap.click("button.btn.primary[type=submit]")
        time.sleep(1.5)
        ap.screenshot(path=str(OUT / "08_admin_faqs.png"))

    page.reload(); time.sleep(2.5)
    ask(page, DEMO_Q)
    page.screenshot(path=str(OUT / "09_faq_answer.png"))
    br.close()
print("done")

# 캡처가 남긴 기록 지우기: 시연 질문은 사용자 질문으로 기록되고, 시연 질문이 답변 대기·FAQ에 들어간다.
# 그대로 두면 발표의 '실제 사용자 질문 수'가 늘어난다
con = sqlite3.connect(DB)
DEMO_QS = ["두정역 다음 통학버스 언제야?", "계절학기 환불 기준 알려줘", "다음 버스 언제야?", DEMO_Q]
# 캡처 중에 실제 학생이 보낸 질문은 지우지 않도록, 캡처가 보낸 질문 문장만 지운다
n1 = con.execute(f"DELETE FROM query_log WHERE log_id > ? AND source = 'user' AND question IN ({','.join('?' * len(DEMO_QS))})",
                 (START, *DEMO_QS)).rowcount
n2 = con.execute("DELETE FROM faq WHERE question = ?", (DEMO_Q,)).rowcount
n3 = con.execute("DELETE FROM pending_question WHERE question = ?", (DEMO_Q,)).rowcount
con.commit()
con.close()
print(f"정리: 질문 기록 {n1}, FAQ {n2}, 답변 대기 {n3}")
