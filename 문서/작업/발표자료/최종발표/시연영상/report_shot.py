"""오류 보고서 md를 문서 화면처럼 그려 캡처한다. 제목·상태·증상 앞부분 + '근본 원인' 절(노란 강조)."""
import re
import sys
import time
from pathlib import Path

import markdown
from playwright.sync_api import sync_playwright

REP = Path(r"C:\dev\Campus sLLM\문서\보고서\개발문서\오류보고서")
OUT = Path(sys.argv[1])
ITEMS = [("s10_report.png", "2026-10-12_bus-next-departure-wrong.md"), ("s11_report.png", "2026-12-07_attachment-questions-not-answered.md")]
CSS = """
body{margin:0;background:#f3f5f8;font-family:'Noto Sans KR',sans-serif;color:#16181d}
.doc{width:1500px;margin:30px auto;background:#fff;border:1px solid #d9dde3;border-radius:10px;padding:34px 48px;box-shadow:0 6px 24px rgba(20,30,60,.08)}
.path{color:#9aa0a8;font-size:17px;margin-bottom:10px}
h1{font-size:29px;margin:0 0 12px} h2{font-size:23px;margin:22px 0 8px;border-bottom:1px solid #e3e6eb;padding-bottom:6px}
p,li{font-size:19px;line-height:1.65;margin:4px 0} ul{margin:4px 0;padding-left:24px}
.root{background:#fff4c2;border-left:6px solid #f0b400;padding:6px 18px 10px;border-radius:6px}
.cut{color:#9aa0a8;font-size:17px;margin:10px 0}
"""


def section(md, name):
    m = re.search(r"^## " + name + r".*?$(.*?)(?=^## |\Z)", md, re.S | re.M)
    return m.group(1).strip() if m else ""


with sync_playwright() as p:
    br = p.chromium.launch(channel="msedge", headless=True)
    pg = br.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=1.5).new_page()
    for out, name in ITEMS:
        md = (REP / name).read_text(encoding="utf-8")
        title = md.splitlines()[0].lstrip("# ").strip()
        meta = "\n".join(l for l in md.splitlines()[1:8] if l.startswith("- **"))
        sym = section(md, "증상")
        sym = "\n".join(sym.splitlines()[:3])
        root = re.sub(r"(?<!\n)\n- ", "\n\n- ", section(md, "근본 원인"), count=1)
        html = (f"<div class='doc'><div class='path'>문서/보고서/개발문서/오류보고서/{name}</div><h1>{title}</h1>"
                + markdown.markdown(meta) + "<h2>증상</h2>" + markdown.markdown(sym)
                + "<div class='cut'>… (원인 조사 생략) …</div><h2>근본 원인</h2><div class='root'>" + markdown.markdown(root) + "</div></div>")
        pg.set_content(f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{html}</body></html>")
        time.sleep(0.8)
        pg.locator(".doc").screenshot(path=str(OUT / out))
        # 발표 장(가로로 긴 자리)용: 파일 경로 · 제목 · 근본 원인만
        short = (f"<div class='doc' style='width:2100px'><div class='path'>오류 보고서  ·  {name}</div><h1>{title}</h1>"
                 "<h2>근본 원인</h2><div class='root'>" + markdown.markdown(root) + "</div></div>")
        pg.set_viewport_size({"width": 2300, "height": 900})
        pg.set_content(f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{short}</body></html>")
        time.sleep(0.6)
        pg.locator(".doc").screenshot(path=str(OUT / out.replace(".png", "_short.png")))
        pg.set_viewport_size({"width": 1600, "height": 900})
        print("ok", out)
    br.close()
