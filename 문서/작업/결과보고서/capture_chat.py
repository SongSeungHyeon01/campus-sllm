"""실행 중인 서버(localhost:8000)의 웹 채팅 화면 3장을 Edge로 찍는다.

사용: PYTHONPATH=../pwlib python capture_chat.py <out_dir>
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
URL = "http://localhost:8000/"
VIEW = {"width": 390, "height": 660}


def page_for(browser):
    ctx = browser.new_context(viewport=VIEW, device_scale_factor=2, locale="ko-KR")
    ctx.add_init_script("try { localStorage.setItem('campus', '아산'); } catch (e) {}")
    p = ctx.new_page()
    p.goto(URL, wait_until="networkidle")
    p.wait_for_selector("#suggest .chip")
    p.wait_for_timeout(1500)          # 시작 화면(약 1초)이 사라질 때까지
    return p


def ask(p, text):
    n = p.locator("#log .row.bot").count()
    p.fill("#q", text)
    p.click("#send")
    p.wait_for_function(f"document.querySelectorAll('#log .row.bot').length > {n} "
                        "&& !document.querySelector('#log .loading')", timeout=120000)
    p.wait_for_timeout(600)


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=True)

    p = page_for(b)
    p.screenshot(path=str(OUT / "chat_home.png"))

    p = page_for(b)
    ask(p, "2학기 기말고사 언제야")
    p.screenshot(path=str(OUT / "chat_answer.png"))

    p = page_for(b)
    ask(p, "다음 버스 언제야?")
    p.screenshot(path=str(OUT / "chat_clarify.png"))
    b.close()
print("saved")
