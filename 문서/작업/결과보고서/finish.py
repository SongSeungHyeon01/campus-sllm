"""한글 COM으로 '@@IMG:key:width@@' 자리를 그림으로 바꾸고 HWPX·PDF로 저장, 목차 쪽번호를 찾는다.

사용: python finish.py <in.hwpx> <out.hwpx> <out.pdf> <pages.json>
"""
import json
import os
import re
import sys
from pathlib import Path

import pymupdf
import win32com.client as win32
from PIL import Image

import content as C

HERE = Path(__file__).parent
FIG = Path(r"C:\dev\Campus sLLM\문서\그림")


def image_path(key):
    if "+" in key:   # 여러 장을 가로로 붙인 그림
        ims = [Image.open(image_path(k)).convert("RGB") for k in key.split("+")]
        h = max(i.height for i in ims)
        gap = 40
        out = Image.new("RGB", (sum(i.width for i in ims) + gap * (len(ims) - 1), h), "white")
        x = 0
        for i in ims:
            out.paste(i, (x, 0))
            x += i.width + gap
        path = HERE / f"combo_{key.replace('+', '_')}.png"
        out.save(path)
        return str(path)
    v = C.IMAGES[key]
    return str(HERE / v[1:]) if v.startswith("@") else str(FIG / v)


def find(hwp, text):
    act = hwp.CreateAction("RepeatFind")
    pset = act.CreateSet()
    act.GetDefault(pset)
    pset.SetItem("FindString", text)
    pset.SetItem("Direction", 0)
    pset.SetItem("IgnoreMessage", 1)
    pset.SetItem("FindRegExp", 0)
    return act.Execute(pset)


def find_pages(pdf):
    doc = pymupdf.open(pdf)
    pages = {}
    for title in C.TOC:
        for i in range(2, len(doc)):      # 1쪽 표지, 2쪽 목차는 건너뜀
            if any(line.strip() == title for line in doc[i].get_text().splitlines()):
                pages[title] = i + 1
                break
    return pages, len(doc)


def main(src, out_hwpx, out_pdf, pages_out):
    hwp = win32.Dispatch("HWPFrame.HwpObject")
    hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
    hwp.XHwpWindows.Item(0).Visible = False
    try:
        assert hwp.Open(os.path.abspath(src), "HWPX", "forceopen:true"), "open failed"
        text = hwp.GetTextFile("TEXT", "")
        for key, width in re.findall(r"@@IMG:([\w+]+):(\d+)@@", text):
            path = image_path(key)
            w, h = Image.open(path).size
            width_mm = int(width) if "+" not in key else 150
            height_mm = round(width_mm * h / w)
            hwp.MovePos(2, 0, 0)
            assert find(hwp, f"@@IMG:{key}:{width}@@"), key
            hwp.HAction.Run("Delete")
            ctrl = hwp.InsertPicture(path, True, 1, False, False, 0, width_mm, height_mm)
            assert ctrl is not None, key
            print("inserted", key, f"{width_mm}x{height_mm}mm")
        assert hwp.GetTextFile("TEXT", "").count("@@IMG:") == 0
        print("save hwpx", hwp.SaveAs(os.path.abspath(out_hwpx), "HWPX", ""))
        print("save pdf", hwp.SaveAs(os.path.abspath(out_pdf), "PDF", ""))
    finally:
        hwp.Clear(1)
        hwp.Quit()
    pages, n = find_pages(out_pdf)
    json.dump(pages, open(pages_out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("pages", n, pages, "missing", [t for t in C.TOC if t not in pages])


if __name__ == "__main__":
    main(*sys.argv[1:5])
