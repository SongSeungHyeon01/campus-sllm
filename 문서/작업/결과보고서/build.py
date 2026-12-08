"""06_캡스톤디자인_결과보고(안내)서 양식(HWPX)의 서식2(표지)·목차·본문 틀에 content.py 내용을 채운다.

사용: python build.py <template.hwpx> <out.hwpx> [pages.json]
- 양식의 안내 쪽(작성 체제, 목차 작성방법, 참고문헌 작성방법, 폴더 작성방법)은 뺀다.
- 그림 자리는 '@@IMG:key:width@@' 문단으로 남기고 finish.py(한글 COM)가 그림으로 바꾼다.
"""
import copy
import itertools
import json
import re
import sys
import zipfile
from pathlib import Path

from lxml import etree

import content as C

HERE = Path(__file__).parent
HP_NS = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HH_NS = "http://www.hancom.co.kr/hwpml/2011/head"
HP, HH = "{%s}" % HP_NS, "{%s}" % HH_NS

# 양식에서 확인한 서식 번호
PP_BODY, PP_LIST, PP_PLAIN, PP_CENTER, PP_TBLWRAP = "30", "63", "62", "28", "65"
PP_HEAD = "83"            # 29 + 다음 문단과 함께 (header에 추가)
PP_KEEP_C = "82"          # 28(가운데) + 다음 문단과 함께
PP_LEFT_LIST = "85"       # 63 + 왼쪽 정렬 (참고문헌)
CP_CODE = "85"            # 82 + 영문 Consolas
CP_H1, CP_H2, CP_H3, CP_BODY, CP_CAPTION = "28", "42", "52", "39", "86"   # 86: 47에서 기울임 뺀 캡션
CELL_PAD_LR, CELL_PAD_TB = "400", "200"   # 표 칸 안쪽 여백 (좌우 약 1.4mm)
PP_CELL_C, PP_CELL_L = "61", "84"   # 84: 51을 왼쪽 정렬로
CP_CELL, CP_CELL_HEAD = "3", "57"
BF_HEAD, BF_BODY = "48", "18"
PP_TOC, CP_TOC = "81", "51"          # 81: 오른쪽 점선 탭을 넣은 목차 문단 (header에 추가)
TEXT_WIDTH = 47400

_ids = itertools.count(1943270000)


def strip_layout(el):
    for seg in list(el.iter(HP + "linesegarray")):
        seg.getparent().remove(seg)


def para(text="", pp=PP_BODY, cp=CP_BODY, runs=None):
    p = etree.Element(HP + "p", {"id": "0", "paraPrIDRef": pp, "styleIDRef": "0",
                                 "pageBreak": "0", "columnBreak": "0", "merged": "0"})
    for t, c in (runs or [(text, cp)]):
        r = etree.SubElement(p, HP + "run", {"charPrIDRef": c})
        etree.SubElement(r, HP + "t").text = t
    return p


def set_text(el, text):
    ts = list(el.iter(HP + "t"))
    if not ts:
        run = next(el.iter(HP + "run"))
        ts = [etree.SubElement(run, HP + "t")]
    ts[0].text = text
    for t in ts[1:]:
        t.text = None
        for child in list(t):
            t.remove(child)
    strip_layout(el)
    return el


def cell_of(tbl, r, c):
    for tc in tbl.iter(HP + "tc"):
        a = tc.find(HP + "cellAddr")
        if a.get("rowAddr") == str(r) and a.get("colAddr") == str(c):
            return tc
    raise KeyError((r, c))


def make_table(tpl_tbl, headers, rows, weights, aligns):
    widths = [int(TEXT_WIDTH * w / sum(weights)) for w in weights]
    widths[-1] = TEXT_WIDTH - sum(widths[:-1])
    tbl = copy.deepcopy(tpl_tbl)
    tpl_tc = copy.deepcopy(cell_of(tbl, 0, 1))
    for tr in tbl.findall(HP + "tr"):
        tbl.remove(tr)
    n = len(rows) + 1
    tbl.attrib.update({"id": str(next(_ids)), "rowCnt": str(n), "colCnt": str(len(headers)), "pageBreak": "CELL"})
    tbl.find(HP + "sz").attrib.update({"width": str(TEXT_WIDTH), "height": str(1500 * n)})

    def cell(r, c, text, head):
        tc = copy.deepcopy(tpl_tc)
        tc.attrib.update({"borderFillIDRef": BF_HEAD if head else BF_BODY, "header": "1" if head else "0"})
        sub = tc.find(HP + "subList")
        for p in sub.findall(HP + "p"):
            sub.remove(p)
        pp = PP_CELL_C if head or aligns[c] == "c" else PP_CELL_L
        bold_last = (not head) and rows[r - 1][0] == "합계"
        sub.append(para(text, pp, CP_CELL_HEAD if head or bold_last else CP_CELL))
        tc.find(HP + "cellAddr").attrib.update({"colAddr": str(c), "rowAddr": str(r)})
        tc.find(HP + "cellSpan").attrib.update({"colSpan": "1", "rowSpan": "1"})
        tc.find(HP + "cellSz").attrib.update({"width": str(widths[c]), "height": "1500"})
        return tc

    for r, values in enumerate([headers] + rows):
        tr = etree.SubElement(tbl, HP + "tr")
        for c, text in enumerate(values):
            tr.append(cell(r, c, text, r == 0))
    return wrap(tbl)


def wrap(tbl):
    p = para("", PP_TBLWRAP, CP_BODY)
    run = p.find(HP + "run")
    run.remove(run.find(HP + "t"))
    run.append(tbl)
    etree.SubElement(run, HP + "t")
    return p


def set_cell(tbl, r, c, text, cp=None):
    tc = cell_of(tbl, r, c)
    sub = tc.find(HP + "subList")
    ps = sub.findall(HP + "p")
    for extra in ps[1:]:
        sub.remove(extra)
    set_text(ps[0], text)
    if cp:
        for run in ps[0].iter(HP + "run"):
            run.set("charPrIDRef", cp)


def fill_component_table(holder, title_col_rows, rows):
    """양식의 '설계 구성요소'·'현실적 제한요소' 표: 왼쪽 세로 병합 칸 + (구분, 연관성, 내용) 행."""
    tbl = copy.deepcopy(next(holder.iter(HP + "tbl")))
    trs = tbl.findall(HP + "tr")
    first, body_tpl = title_col_rows, trs[-1]
    # 행 수 맞추기 (마지막 행을 복제하거나 지움)
    while len(tbl.findall(HP + "tr")) - first < len(rows):
        new = copy.deepcopy(body_tpl)
        tbl.append(new)
    while len(tbl.findall(HP + "tr")) - first > len(rows):
        tbl.remove(tbl.findall(HP + "tr")[-1])
    trs = tbl.findall(HP + "tr")
    for i, tr in enumerate(trs):
        for tc in tr.findall(HP + "tc"):
            tc.find(HP + "cellAddr").set("rowAddr", str(i))
    # 세로 병합 칸(첫 본문 행의 0열 또는 0행의 0열)
    merged = next(tc for tc in tbl.iter(HP + "tc") if int(tc.find(HP + "cellSpan").get("rowSpan")) > 1)
    start = int(merged.find(HP + "cellAddr").get("rowAddr"))
    merged.find(HP + "cellSpan").set("rowSpan", str(len(trs) - start))
    for i, (name, rel, text) in enumerate(rows):
        r = first + i
        tr = trs[r]
        cols = {int(tc.find(HP + "cellAddr").get("colAddr")): tc for tc in tr.findall(HP + "tc")}
        for c, v in ((1, name), (2, rel), (3, text)):
            tc = cols[c]
            p = tc.find(HP + "subList").find(HP + "p")
            set_text(p, v)
            if c == 3:
                p.set("paraPrIDRef", PP_CELL_L)
                for run in p.iter(HP + "run"):
                    run.set("charPrIDRef", CP_CELL)
            if c in (1, 2):
                p.set("paraPrIDRef", PP_CELL_C)
    tbl.set("rowCnt", str(len(trs)))
    tbl.set("id", str(next(_ids)))
    strip_layout(tbl)
    return wrap_existing(holder, tbl)


def wrap_existing(holder, tbl):
    p = copy.deepcopy(holder)
    old = next(p.iter(HP + "tbl"))
    old.getparent().replace(old, tbl)
    p.set("paraPrIDRef", PP_TBLWRAP)
    strip_layout(p)
    return p


def member_table(holder):
    p = copy.deepcopy(holder)
    tbl = next(p.iter(HP + "tbl"))
    trs = tbl.findall(HP + "tr")
    for tr in trs[3:]:
        tbl.remove(tr)
    cell_of(tbl, 2, 0).find(HP + "cellSpan").set("rowSpan", "1")
    for tc in tbl.iter(HP + "tc"):
        tc.find(HP + "cellSz").set("height", "2279")
    tbl.find(HP + "sz").set("height", str(2279 * 3))
    tbl.set("rowCnt", "3")
    roles = ["RAG 파이프라인 설계, sLLM 선정·파인튜닝, 데이터 수집·정리",
             "앱 프론트엔드 개발, UI/UX 설계, 문서화 및 테스트"]
    for r, ((sid, name), role) in enumerate(zip([C.LEADER, C.MEMBER], roles), start=1):
        set_cell(tbl, r, 1, sid)
        set_cell(tbl, r, 2, name)
        set_cell(tbl, r, 3, role)
        for q in cell_of(tbl, r, 3).iter(HP + "p"):
            q.set("paraPrIDRef", PP_CELL_L)      # 양쪽 정렬이라 어절 사이가 벌어짐
    tbl.set("id", str(next(_ids)))
    p.set("paraPrIDRef", PP_TBLWRAP)
    strip_layout(p)
    return p


def code_box(tpl_tbl, lines):
    tbl = copy.deepcopy(tpl_tbl)
    tc = copy.deepcopy(cell_of(tbl, 1, 3))
    for tr in tbl.findall(HP + "tr"):
        tbl.remove(tr)
    tbl.attrib.update({"id": str(next(_ids)), "rowCnt": "1", "colCnt": "1", "pageBreak": "CELL"})
    tbl.find(HP + "sz").attrib.update({"width": str(TEXT_WIDTH), "height": "2000"})
    sub = tc.find(HP + "subList")
    for p in sub.findall(HP + "p"):
        sub.remove(p)
    for line in lines:
        sub.append(para(line.replace("\t", "    "), PP_CELL_L, CP_CODE))
    tc.attrib.update({"borderFillIDRef": BF_BODY, "header": "0"})
    tc.find(HP + "cellAddr").attrib.update({"colAddr": "0", "rowAddr": "0"})
    tc.find(HP + "cellSpan").attrib.update({"colSpan": "1", "rowSpan": "1"})
    tc.find(HP + "cellSz").attrib.update({"width": str(TEXT_WIDTH), "height": "2000"})
    etree.SubElement(tbl, HP + "tr").append(tc)
    return wrap(tbl)


def appendix(name):
    src = Path(r"C:\dev\Campus sLLM\ask-campus\src\server")
    if name == "appendix_llm":
        lines = (src / "llm.py").read_text(encoding="utf-8").splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith("SYSTEM = ("))
        end = next(i for i in range(start, len(lines)) if lines[i].startswith(")"))
        return lines[start:end + 1]
    lines = (src / "rag.py").read_text(encoding="utf-8").splitlines()
    out = []
    for fn in ("def _grounded(", "def _keep_grounded("):
        start = next(i for i, l in enumerate(lines) if l.startswith(fn))
        end = next(i for i in range(start + 1, len(lines)) if lines[i] and not lines[i].startswith((" ", "\t")))
        block = lines[start:end]
        while block and not block[-1].strip():
            block.pop()
        out += block + [""]
    return out[:-1]


def toc_para(text, page):
    p = etree.Element(HP + "p", {"id": "0", "paraPrIDRef": PP_TOC, "styleIDRef": "0",
                                 "pageBreak": "0", "columnBreak": "0", "merged": "0"})
    t = etree.SubElement(etree.SubElement(p, HP + "run", {"charPrIDRef": CP_TOC}), HP + "t")
    t.text = "  " + text
    tab = etree.SubElement(t, HP + "tab", {"width": "4000", "leader": "3", "type": "2"})
    tab.tail = str(page) if page else "xx"
    return p


def add_toc_style(header_xml: bytes) -> bytes:
    h = header_xml.decode("utf-8")
    tab = ('<hh:tabPr id="6" autoTabLeft="0" autoTabRight="0"><hp:switch>'
           '<hp:case hp:required-namespace="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar">'
           '<hh:tabItem pos="46000" type="RIGHT" leader="DOT" unit="HWPUNIT"/></hp:case>'
           '<hp:default><hh:tabItem pos="92000" type="RIGHT" leader="DOT"/></hp:default></hp:switch></hh:tabPr>')
    h = h.replace('<hh:tabProperties itemCnt="6">', '<hh:tabProperties itemCnt="7">', 1)
    h = h.replace("</hh:tabProperties>", tab + "</hh:tabProperties>", 1)
    pp4 = re.search(r'<hh:paraPr id="4".*?</hh:paraPr>', h, flags=re.S).group(0)
    pp81 = pp4.replace('id="4"', 'id="81"', 1).replace('tabPrIDRef="0"', 'tabPrIDRef="6"', 1)
    h = h.replace('<hh:paraProperties itemCnt="81">', '<hh:paraProperties itemCnt="82">', 1)
    h = h.replace("</hh:paraProperties>", pp81 + "</hh:paraProperties>", 1)
    h = h.replace('secCnt="3"', 'secCnt="1"', 1)   # 구역을 하나만 남기므로
    # 양식 문단 41개가 한글을 글자 단위로 끊는다('따/로'). 한글 2022에서 시험해 보니
    # BREAK_WORD 쪽이 어절 단위로 줄을 바꿔서 모두 BREAK_WORD로 맞춘다 (2026-12-02)
    h = h.replace('breakNonLatinWord="KEEP_WORD"', 'breakNonLatinWord="BREAK_WORD"')

    def clone_pp(src, new, keep=False, left=False):
        x = re.search(r'<hh:paraPr id="%s".*?</hh:paraPr>' % src, h, flags=re.S).group(0)
        x = x.replace(f'id="{src}"', f'id="{new}"', 1)
        if keep:
            x = x.replace('keepWithNext="0"', 'keepWithNext="1"')
        if left:
            x = re.sub(r'horizontal="\w+"', 'horizontal="LEFT"', x, count=1)
        return x

    extra = (clone_pp("28", "82", keep=True) + clone_pp("29", "83", keep=True)
             + clone_pp("51", "84", left=True) + clone_pp("63", "85", left=True))
    h = h.replace('<hh:paraProperties itemCnt="82">', '<hh:paraProperties itemCnt="86">', 1)
    h = h.replace("</hh:paraProperties>", extra + "</hh:paraProperties>", 1)
    # 코드용 글꼴: 영문만 Consolas (돋움·맑은 고딕은 역슬래시가 ₩로 보임)
    m = re.search(r'<hh:fontface lang="LATIN" fontCnt="(\d+)">', h)
    n = int(m.group(1))
    font = (f'<hh:font id="{n}" face="Consolas" type="TTF" isEmbedded="0"><hh:typeInfo familyType="FCAT_GOTHIC" '
            'weight="5" proportion="9" contrast="0" strokeVariation="1" armStyle="1" letterform="1" midline="1" '
            'xHeight="1"/></hh:font>')
    end = h.index("</hh:fontface>", m.end())
    h = h[:m.start()] + f'<hh:fontface lang="LATIN" fontCnt="{n + 1}">' + h[m.end():end] + font + h[end:]
    cp = re.search(r'<hh:charPr id="82".*?</hh:charPr>', h, flags=re.S).group(0)
    cp85 = re.sub(r'latin="\d+"', f'latin="{n}"', cp.replace('id="82"', 'id="85"', 1), count=1)
    cap = re.search(r'<hh:charPr id="47".*?</hh:charPr>', h, flags=re.S).group(0)
    cp86 = cap.replace('id="47"', 'id="86"', 1).replace("<hh:italic/>", "")
    h = h.replace('<hh:charProperties itemCnt="85">', '<hh:charProperties itemCnt="87">', 1)
    h = h.replace("</hh:charProperties>", cp85 + cp86 + "</hh:charProperties>", 1)
    assert h.count('itemCnt="86">') == 1 and h.count('itemCnt="87">') == 1, "style counts"
    assert 'tabPrIDRef="6"' in h and '<hh:tabPr id="6"' in h and 'secCnt="1"' in h
    return h.encode("utf-8")


def table_with_caption(wrapped, cap):
    """표 아래에 캡션. 표 문단은 '다음 문단과 함께'로 캡션과 같은 쪽에 둔다."""
    wrapped.set("paraPrIDRef", PP_KEEP_C)
    return [wrapped, para(cap, PP_CENTER, CP_CAPTION), para("", PP_PLAIN)]


def render(root, anchor, ctx, pages):
    out = []
    break_next = False
    prev = None
    heads = ("h1", "h2", "h3")
    tables = ("table", "design_table", "constraint_table", "member_table")
    for b in C.BODY:
        kind = b[0]
        if kind == "pb":
            break_next = True
            prev = None
            continue
        # 소제목 앞과 표 캡션 앞에 빈 줄 (바로 앞이 제목이거나 이미 빈 줄이면 넣지 않음)
        last_blank = bool(out) and not "".join(t.text or "" for t in out[-1].iter(HP + "t")).strip()             and next(out[-1].iter(HP + "tbl"), None) is None
        if prev is not None and prev not in heads and not last_blank and (kind in ("h2", "h3") or kind in tables):
            out.append(para("", PP_PLAIN))
        prev = kind
        items = []
        if kind == "h1":
            items = [para(b[1], PP_HEAD, CP_H1)]
        elif kind == "h2":
            items = [para(b[1], PP_HEAD, CP_H2)]
        elif kind == "h3":
            items = [para(b[1], PP_HEAD, CP_H3)]
        elif kind == "p":
            items = [para(b[1], PP_BODY, CP_BODY)]
        elif kind == "li":
            items = [para(b[1], PP_LEFT_LIST, CP_BODY)]
        elif kind == "ref":
            items = [para(b[1], PP_LEFT_LIST, CP_BODY)]
        elif kind == "table":
            cap, head, rows, weights, aligns = b[1:6]
            items = table_with_caption(make_table(ctx["tbl"], head, rows, weights, aligns), cap)
        elif kind == "design_table":
            items = table_with_caption(fill_component_table(ctx["design"], 1, C.DESIGN_ROWS), "[표-2.2] 설계 구성요소")
        elif kind == "constraint_table":
            items = table_with_caption(fill_component_table(ctx["constraint"], 1, C.CONSTRAINT_ROWS), "[표-2.3] 현실적 제한요소")
        elif kind == "member_table":
            items = table_with_caption(member_table(ctx["member"]), "[표-2.4] 조원 편성")
        elif kind == "img":
            items = [para(f"@@IMG:{b[1]}:{b[2]}@@", PP_KEEP_C, CP_BODY), para(b[3], PP_CENTER, CP_CAPTION), para("", PP_PLAIN)]
        elif kind == "img3":
            items = [para(f"@@IMG:{'+'.join(b[1])}:{b[2] * 3}@@", PP_KEEP_C, CP_BODY), para(b[3], PP_CENTER, CP_CAPTION),
                     para("", PP_PLAIN)]
        elif kind == "code":
            items = [code_box(ctx["tbl"], appendix(b[1])), para("", PP_PLAIN)]
        else:
            raise ValueError(kind)
        if break_next:
            items[0].set("pageBreak", "1")
            break_next = False
        for it in items:
            for tbl in it.iter(HP + "tbl"):
                im = tbl.find(HP + "inMargin")
                im.attrib.update({"left": CELL_PAD_LR, "right": CELL_PAD_LR, "top": CELL_PAD_TB, "bottom": CELL_PAD_TB})
                for tc in tbl.iter(HP + "tc"):
                    tc.set("hasMargin", "0")
        out += items
    for p in out:
        anchor.addprevious(p)


def main(src, dst, pages_json=None):
    pages = json.load(open(pages_json, encoding="utf-8")) if pages_json else {}
    # 표 번호: 2.4 조원 편성 표가 [표-2.4]이므로 추진 계획 표를 [표-2.5]로
    zin = zipfile.ZipFile(src)
    root = etree.fromstring(zin.read("Contents/section1.xml"))
    ps = root.findall(HP + "p")
    assert len(ps) == 134, len(ps)

    ctx = {"tbl": next(ps[92].iter(HP + "tbl")), "design": ps[92], "constraint": ps[97], "member": ps[99]}

    # 첫 쪽(표지)에는 쪽번호를 숨긴다
    root.find(".//" + HP + "visibility").set("hideFirstPageNum", "1")

    # --- 표지 (서식2)
    set_text(ps[29], "")
    ps[29].set("pageBreak", "0")
    set_text(ps[37], C.TITLE)
    sub = set_text(copy.deepcopy(ps[38]), C.SUBTITLE)
    ps[37].addnext(sub)
    set_text(ps[38], C.TITLE_EN)
    for r in ps[38].iter(HP + "run"):
        r.set("charPrIDRef", "4")    # 영문 제목은 12pt (한 줄에 들어가게)
    cover = next(ps[42].iter(HP + "tbl"))
    set_cell(cover, 0, 2, C.ADVISOR)
    set_cell(cover, 1, 2, C.SUBMIT_DATE)
    set_cell(cover, 2, 2, C.LEADER[0]); set_cell(cover, 2, 3, C.LEADER[1])
    set_cell(cover, 3, 2, C.MEMBER[0]); set_cell(cover, 3, 3, C.MEMBER[1])
    set_cell(cover, 4, 2, ""); set_cell(cover, 4, 3, "")
    strip_layout(ps[42])
    # 표지에서 빈 줄 하나 빼서 부제목 자리 확보
    root.remove(ps[41])
    root.remove(ps[40])
    root.remove(ps[47])

    # --- 목차
    set_text(ps[48], "")                    # '(예시)' 지움, 쪽 나눔은 유지
    anchor = ps[50]
    for _ in range(2):                      # '목 차' 제목과 첫 항목 사이 빈 줄
        anchor.addprevious(para("", "4", CP_TOC))
    for i, title in enumerate(C.TOC):
        anchor.addprevious(toc_para(title, pages.get(title)))
        anchor.addprevious(para("", "4", CP_TOC))
    # 양식 목차 예시(50~65), 목차 작성방법 안내(66~75) 삭제

    # --- 본문: 양식의 안내 문단(76~133) 대신 content.BODY
    body_anchor = ps[76]
    render(root, body_anchor, ctx, pages)

    for p in ps[1:29] + ps[50:134]:
        if p.getparent() is not None:
            root.remove(p)

    # 표 번호 정리: 조원 편성 [표-2.4] 뒤의 추진 계획 표를 [표-2.5]로
    for t in root.iter(HP + "t"):
        if t.text == "[표-2.4] 추진 계획과 실제 진행":
            t.text = "[표-2.5] 추진 계획과 실제 진행"

    strip_layout(ps[0])
    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    # --- 패키지: section1 → section0 하나만 남김
    with zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            name = info.filename
            if name in ("Contents/section0.xml", "Contents/section2.xml", "BinData/image2.BMP"):
                continue
            data = zin.read(name)
            if name == "Contents/section1.xml":
                name, data = "Contents/section0.xml", xml
            elif name == "Contents/header.xml":
                data = add_toc_style(data)
            elif name == "Contents/content.hpf":
                s = data.decode("utf-8")
                s = re.sub(r'<opf:item id="section0"[^>]*/>', "", s)
                s = re.sub(r'<opf:item id="section2"[^>]*/>', "", s)
                s = re.sub(r'<opf:item id="image2"[^>]*/>', "", s)
                s = s.replace('href="Contents/section1.xml"', 'href="Contents/section0.xml"').replace('id="section1"', 'id="section0"')
                s = s.replace('<opf:itemref idref="section0" linear="yes"/><opf:itemref idref="section1" linear="yes"/>'
                              '<opf:itemref idref="section2" linear="yes"/>', '<opf:itemref idref="section0" linear="yes"/>')
                s = s.replace("<opf:title>1</opf:title>", f"<opf:title>{C.TITLE} 결과보고서</opf:title>")
                assert s.count("itemref") == 2, s
                data = s.encode("utf-8")
            elif name == "META-INF/container.rdf":
                s = data.decode("utf-8")
                for n in ("1", "2"):
                    s = s.replace(f'<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="http://www.hancom.co.kr/hwpml/2016/meta/pkg#" rdf:resource="Contents/section{n}.xml"/></rdf:Description>', "")
                    s = s.replace(f'<rdf:Description rdf:about="Contents/section{n}.xml"><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#SectionFile"/></rdf:Description>', "")
                data = s.encode("utf-8")
            elif name == "settings.xml":
                data = re.sub(rb'<ha:CaretPosition[^>]*/>', b'<ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/>', data)
            zout.writestr(zipfile.ZipInfo(name, date_time=info.date_time), data, compress_type=info.compress_type)
    print("wrote", dst)


if __name__ == "__main__":
    main(*sys.argv[1:4])
