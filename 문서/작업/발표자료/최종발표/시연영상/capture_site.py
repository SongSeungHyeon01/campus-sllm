"""2장용: 학교 홈페이지 → 생활관 공지 목록 → 입관 안내 글(첨부 PDF) 화면 캡처 (공개 페이지)."""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
PAGES = [("site_1_home.png", "https://www.u1.ac.kr/u1/index.do"),
         ("site_2_list.png", "https://housing.u1.ac.kr/Notices.aspx"),
         ("site_3_notice.png", "https://housing.u1.ac.kr/NoticeDetail.aspx?num=1421")]
with sync_playwright() as p:
    br = p.chromium.launch(channel="msedge", headless=True)
    pg = br.new_context(viewport={"width": 1366, "height": 860}, device_scale_factor=1.5).new_page()
    for name, url in PAGES:
        try:
            pg.goto(url, timeout=30000)
            time.sleep(2.5)
            pg.screenshot(path=str(OUT / name))
            print("ok", name)
        except Exception as e:
            print("fail", name, e)
    br.close()
