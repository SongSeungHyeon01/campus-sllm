"""게시글 첨부파일(pdf·hwp·hwpx·docx·pptx·xlsx·그림)의 본문을 뽑아 청크로 만든다.

12/06: 공지의 중요한 내용이 첨부에만 있는 경우가 많았다 (예: 국가근로장학생 안내사항 PDF의 출근부·부정근로 규정).
그전에는 첨부파일 이름만 넣었다.

- 학생이 글을 쓰는 게시판의 첨부는 받지 않는다 (개인 서류일 수 있음).
- 명단·합격자 같은 파일 이름이거나, 학번·휴대폰 번호·이름 목록이 여러 개 보이는 파일은 넣지 않는다.
- 넣는 파일도 휴대폰 번호·학번·주민번호 형태는 '***', 사람 이름 꼴은 scrub_names로 가린다. 부서 유선번호는 남긴다.
- 그림(jpg·png)과 글자가 없는 스캔 PDF는 글자 인식(OCR)으로 읽는다. 확신이 낮은 줄은 버리지만 오타가 섞일 수 있다.
- zip, 옛 xls, 암호·배포용 hwp는 읽지 않는다.
- 한 번 읽은 첨부는 data/attachments.jsonl에 결과(가린 뒤의 글)를 남겨 다음 수집 때 다시 받지 않는다.
"""
import io
import json
import re
import struct
import threading
import zipfile
import zlib
from pathlib import Path
from urllib.parse import urljoin

from lxml import etree

from .html_utils import clean
from .schema import Chunk, now_kst, pack

CACHE = Path(__file__).resolve().parents[2] / "data" / "attachments.jsonl"
MAX_BYTES = 30 * 1024 * 1024
MAX_CHARS = 60_000             # 파일 하나에서 넣는 글자 수 (편람 같은 큰 파일이 색인을 다 차지하지 않게)
READABLE = (".pdf", ".hwp", ".hwpx", ".docx", ".pptx", ".xlsx", ".jpg", ".jpeg", ".png")

# 이름 목록일 가능성이 큰 파일 이름
_PRIVATE_NAME = re.compile(r"명단|합격자|당첨자|수상자|선발\s*결과|최종\s*선발|배정표|좌석|출석부|성적|대상자\s*(목록|현황)"
                           r"|합격\.|초빙\s*결과")
_PART_MOBILE = re.compile(r"01[016789]-?\d{3,4}\*-?\d{3,4}\*?")
_PART_BIRTH = re.compile(r"(?:19|20)\d{2}\.\d{2}\.\d\*")
# 학번: 우리 학교는 8자리('22026018'). 20YYMMDD 꼴 날짜는 학번으로 세지 않는다 (_is_date)
_STUDENT_NO = re.compile(r"(?<![\d,.])\d{8}(?![\d,])")


def _is_date(s: str) -> bool:
    return s[:2] in ("19", "20") and 1 <= int(s[4:6]) <= 12 and 1 <= int(s[6:8]) <= 31


def _student_nos(text: str) -> list[str]:
    return [s for s in _STUDENT_NO.findall(text) if not _is_date(s)]
_MOBILE = re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)")
_RRN = re.compile(r"(?<!\d)\d{6}\s?-\s?\d{7}(?!\d)")

_SURROGATE = re.compile(r"[\ud800-\udfff]")

_lock = threading.Lock()
_cache: dict[str, dict] | None = None


def _load() -> dict[str, dict]:
    global _cache
    if _cache is None:
        _cache = {}
        if CACHE.exists():
            for line in CACHE.open(encoding="utf-8"):
                if line.strip():
                    r = json.loads(line)
                    _cache[r["url"]] = r
    return _cache


def _save(rec: dict) -> None:
    with _lock:
        _load()[rec["url"]] = rec
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with CACHE.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ---------- 형식별 글자 뽑기 ----------

def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        reader.decrypt("")
    return "\n".join((p.extract_text() or "") for p in reader.pages)


_HWP_ONE = {0, 10, 13, *range(24, 32)}     # 1글자짜리 제어 문자. 나머지 32 미만은 8글자(16바이트)를 차지한다


def _hwp_para(buf: bytes) -> str:
    """12/06: 글자를 chr()로 하나씩 만들면 2칸짜리 문자(한자 확장·기호, UTF-16 surrogate 쌍)가 깨져
    파일 저장에서 UnicodeEncodeError가 났다 → 보통 글자는 바이트로 모았다가 utf-16le로 한 번에 푼다."""
    out, i, n = [], 0, len(buf) // 2
    while i < n:
        c = struct.unpack_from("<H", buf, i * 2)[0]
        if c >= 32:
            j = i
            while j < n and struct.unpack_from("<H", buf, j * 2)[0] >= 32:
                j += 1
            out.append(buf[i * 2:j * 2].decode("utf-16le", errors="ignore"))
            i = j
        elif c in _HWP_ONE:
            if c in (10, 13):
                out.append("\n")
            i += 1
        else:
            if c == 9:
                out.append("\t")
            i += 8
    return "".join(out)


def _hwp(data: bytes) -> str:
    """HWP 5.0: BodyText/Section* 스트림의 문단 글(HWPTAG_PARA_TEXT=67)을 순서대로 읽는다."""
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))
    flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
    if flags & 0b110:                      # 암호 걸린 문서·배포용 문서
        return ""
    sections = sorted((s for s in ole.listdir() if s[0] == "BodyText"), key=lambda s: int(s[1][7:] or 0))
    texts = []
    for s in sections:
        raw = ole.openstream(s).read()
        if flags & 1:
            raw = zlib.decompress(raw, -15)
        pos = 0
        while pos + 4 <= len(raw):
            head = struct.unpack_from("<I", raw, pos)[0]
            tag, size = head & 0x3FF, (head >> 20) & 0xFFF
            pos += 4
            if size == 0xFFF:
                size = struct.unpack_from("<I", raw, pos)[0]
                pos += 4
            if tag == 67:
                texts.append(_hwp_para(raw[pos:pos + size]))
            pos += size
    return "\n".join(texts)


def _xml_paras(xml: bytes, para: str, text: str) -> list[str]:
    """XML에서 문단(para) 단위로 글(text 요소)을 모은다. 표 안 문단이 바깥 문단과 겹치지 않게 가장 가까운 문단에 붙인다."""
    root = etree.fromstring(xml)
    paras: dict = {}
    for t in root.iter(text):
        p = next((a for a in t.iterancestors() if a.tag == para), None)
        paras.setdefault(p, []).append(t.text or "")
    return ["".join(v) for v in paras.values()]


def _zip_xml(data: bytes, pattern: str, para: str, text: str) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    names = sorted((n for n in z.namelist() if re.fullmatch(pattern, n)),
                   key=lambda n: int(re.sub(r"\D", "", n) or 0))
    return "\n".join(line for n in names for line in _xml_paras(z.read(n), para, text))


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    lines = []
    for ws in wb.worksheets:
        lines.append(f"[{ws.title}]")
        for row in ws.iter_rows(values_only=True):
            cells = [clean(str(v)) for v in row if v not in (None, "")]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines)


HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


_ocr_engine = None
OCR_PAGES = 20                 # 스캔 PDF에서 글자 인식할 최대 쪽 수
OCR_MIN_SCORE = 0.7            # 이보다 확신이 낮은 줄은 버린다 (포스터 장식 글자가 깨져 나옴)


def _ocr_images(images) -> str:
    """그림 속 글자 인식: RapidOCR(Apache-2.0) + PP-OCRv5 한국어 모델 (Knowledge Hub에서 검증한 조합)."""
    global _ocr_engine
    if _ocr_engine is None:
        import logging
        from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        _ocr_engine = RapidOCR(params={"Rec.lang_type": LangRec.KOREAN, "Rec.ocr_version": OCRVersion.PPOCRV5,
                                       "Rec.model_type": ModelType.MOBILE, "Global.log_level": "warning"})
    lines = []
    for img in images:
        res = _ocr_engine(img)
        lines += [t for t, s in zip(res.txts or (), res.scores or ()) if s >= OCR_MIN_SCORE]
    return "\n".join(lines)


def _pdf_ocr(data: bytes) -> str:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    return _ocr_images(pdf[i].render(scale=2).to_pil() for i in range(min(len(pdf), OCR_PAGES)))


def _image_ocr(data: bytes) -> str:
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    if max(img.size) > 4000:                 # 아주 긴 포스터는 줄여서 (인식 시간)
        img.thumbnail((4000, 4000))
    return _ocr_images([img])


def extract(name: str, data: bytes) -> str:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        text = _pdf(data)
        return text if len(clean(text)) >= 30 else _pdf_ocr(data)
    if ext in ("jpg", "jpeg", "png"):
        return _image_ocr(data)
    if ext == "hwp":
        return _hwp(data)
    if ext == "hwpx":
        return _zip_xml(data, r"Contents/section\d+\.xml", HP + "p", HP + "t")
    if ext == "docx":
        return _zip_xml(data, r"word/document\.xml", W + "p", W + "t")
    if ext == "pptx":
        return _zip_xml(data, r"ppt/slides/slide\d+\.xml", A + "p", A + "t")
    if ext == "xlsx":
        return _xlsx(data)
    return ""


# ---------- 개인정보 ----------

def private_reason(name: str, text: str) -> str | None:
    """넣으면 안 되는 파일이면 이유를, 아니면 None."""
    from .site_sources import _NAME
    if _PRIVATE_NAME.search(name):
        return "파일 이름(명단류)"
    if len(_student_nos(text)) >= 3:
        return "학번 여러 개"
    # 학교가 일부만 가려서 올린 명단 ('홍X찬', '221XXX38')
    if len(re.findall(r"(?<![가-힣])[가-힣][X×*○◯][가-힣](?![가-힣])|\d{2,3}[X*]{2,4}\d{2,3}", text)) >= 3:
        return "가린 명단"
    # 12/07: 끝자리만 가린 연락처·생년월일('010-525*-163*', '1958.07.1*')이 든 채용 결과·생활관 합격 명단이 들어갔다
    if len(_PART_MOBILE.findall(text)) >= 3 or len(_PART_BIRTH.findall(text)) >= 3:
        return "일부 가린 연락처·생년월일 여러 개"
    # 신청서 작성 예시('홍희망', 0으로 채운 번호)는 번호만 가리고 넣는다. 연락처가 줄줄이 있으면 명부로 본다
    if len(_MOBILE.findall(text)) + len(_RRN.findall(text)) >= 5:
        return "휴대폰·주민번호 여러 개"
    # 한 줄에 이름꼴 세 글자만 있는 줄이 서로 다른 것으로 10개 이상 (장학금·제조업 같은 낱말 줄이 8개쯤은 흔했다)
    if len({clean(x) for x in text.splitlines() if re.fullmatch(_NAME, clean(x))}) >= 10:
        return "이름 목록"
    return None


def _scrub(text: str) -> str:
    from .site_sources import scrub_names
    text = _STUDENT_NO.sub(lambda m: m[0] if _is_date(m[0]) else "***", text)
    text = _RRN.sub("***", _MOBILE.sub("***", text))
    return "\n".join(scrub_names(x) for x in text.splitlines())


# ---------- 청크 ----------

def _read(f, url: str, name: str) -> dict:
    rec = _load().get(url)
    # 라이브러리가 없어서 못 읽은 파일(DependencyError)은 설치 뒤 다시 읽는다
    if rec is not None and rec["status"] != "error: DependencyError":
        return rec
    rec = {"url": url, "name": name, "status": "", "text": ""}
    try:
        data = f.get_bytes(url, MAX_BYTES)
        if data is None:
            rec["status"] = "too_big"
        else:
            text = _SURROGATE.sub("", extract(name, data))    # 어느 형식이든 짝 없는 surrogate는 저장할 수 없다
            lines = [clean(x) for x in text.splitlines()]
            text = "\n".join(x for x in lines if x)
            if len(text) < 30:
                rec["status"] = "no_text"            # 스캔 PDF·그림만 있는 문서
            elif (why := private_reason(name, text)):
                rec["status"] = "private: " + why
            else:
                rec["status"] = "ok"
                rec["text"] = _scrub(text)[:MAX_CHARS]
    except Exception as e:                           # 깨진 파일·지원하지 않는 변형
        rec["status"] = f"error: {type(e).__name__}"
    _save(rec)
    return rec


def chunks(f, view, view_url: str, header: str, title: str, category: str, meta: dict, make_id) -> list[Chunk]:
    """학교 CMS 게시글 보기 화면(view)의 첨부 중 읽을 수 있는 파일을 청크로 만든다. header는 글 머리말([게시판] 제목 (게시일))."""
    files = [(clean(a.get_text(" ")), urljoin(view_url, a["href"]))
             for a in view.select(".b-file-box a[href*='mode=download']")]
    return file_chunks(f, files, view_url, header, title, category, meta, make_id)


def file_chunks(f, files, view_url: str, header: str, title: str, category: str, meta: dict, make_id) -> list[Chunk]:
    """files: (파일 이름, 내려받을 주소) 목록. 다른 형식의 게시판(생활관 등)도 이 함수로 첨부를 넣는다."""
    out = []
    for name, url in files:
        if not name.lower().endswith(READABLE):
            continue
        rec = _read(f, url, name)
        if rec["status"] != "ok":
            continue
        head = f"{header} 첨부 '{name}'"
        for i, text in enumerate(pack(head, rec["text"].splitlines())):
            out.append(Chunk(make_id(view_url, "att", url, i), category, f"{title} (첨부: {name})", text, view_url,
                             now_kst(), {**meta, "attachment": name}))
    return out


def status_counts() -> dict[str, int]:
    from collections import Counter
    return dict(Counter(r["status"].split(":")[0] for r in _load().values()))
