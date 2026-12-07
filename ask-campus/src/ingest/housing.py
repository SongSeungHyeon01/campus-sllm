"""생활관 사이트(housing.u1.ac.kr) 수집: 세칙·수칙·입퇴관 안내 페이지 + 공지사항(첨부 포함).

12/06 추가. 학교 메인 사이트와 다른 ASP.NET 사이트라 따로 읽는다. robots.txt는 없다(404).
- 신청·합격자조회·고지서·납부·외박·벌점 메뉴는 로그인한 개인 정보라 읽지 않는다.
- 건의사항은 '본인만 열람' 게시판이라 읽지 않는다.
- 공지 글쓴이는 사감 이름이라 본문에 나오면 가린다 (다른 공지 게시판과 같은 규칙).
"""
import re

from . import attachments
from .fetch import Fetcher
from .html_utils import clean, soup_of, text_lines
from .schema import Chunk, now_kst, pack
from .sources import _id

BASE = "https://housing.u1.ac.kr"
PAGES = [
    ("/intro/Rule01.aspx", "생활관 세칙"),
    ("/intro/Rule02.aspx", "생활관 수칙"),
    ("/intro/Notice01.aspx", "입관 및 퇴관 안내"),
]
MENU = "생활관"
NUM = re.compile(r"num=(\d+)")
DATE = re.compile(r"20\d{2}-\d{2}-\d{2}")


def _campus(title: str) -> str:
    return "영동" if "영동" in title else "아산" if "아산" in title else "공통"


def pages(f: Fetcher) -> list[Chunk]:
    from .site_sources import scrub_names
    out = []
    for path, name in PAGES:
        url = BASE + path
        page = soup_of(f.get(url))
        body = page.select_one("#contentIn") or page.select_one("#content")
        lines = [scrub_names(x) for x in text_lines(body)] if body else []
        header = f"[생활관] {name}"
        for i, text in enumerate(pack(header, lines or [name])):
            out.append(Chunk(_id(url, i), "대학생활", f"생활관: {name}", text, url, now_kst(),
                             {"campus": "공통", "posted_at": None, "menu_path": f"{MENU} > 생활관 안내 > {name}"}))
    return out


def notices(f: Fetcher, since: str, max_pages: int) -> list[Chunk]:
    """공지 목록(최신순)을 쪽마다 넘기며 since 이후 글의 본문과 첨부를 청크로 만든다."""
    from .site_sources import scrub_names
    out, seen = [], set()
    for page in range(1, max_pages + 1):
        listing = soup_of(f.get(f"{BASE}/Notices.aspx?page={page}"))
        new = old = 0
        for row in listing.select("table tr"):
            a = row.select_one("a[href*='NoticeDetail.aspx']")
            if not a:
                continue
            no = NUM.search(a["href"]).group(1)
            if no in seen:
                continue
            seen.add(no)
            d = DATE.search(row.get_text(" "))            # 이 사이트는 '2026-11-27' 꼴
            posted = d.group(0) if d else None
            if posted and posted < since:
                old += 1
                continue
            new += 1
            url = f"{BASE}/NoticeDetail.aspx?num={no}"
            try:
                view = soup_of(f.get(url))
            except Exception:
                continue
            title_tag = view.select_one("#ctl00_Container_LblTitle")
            body = view.select_one("#ctl00_Container_LblContent")
            writer = view.select_one("#ctl00_Container_LblWriter")
            title = clean(title_tag.get_text(" ")) if title_tag else clean(a.get_text(" "))
            names = re.findall(r"[가-힣]{2,4}(?=\()", writer.get_text()) if writer else []

            def hide(x: str) -> str:
                for n in names:
                    x = x.replace(n, "○○○")
                return scrub_names(x)

            lines = [hide(x) for x in (text_lines(body) if body else [])] or [title]
            files = [(clean(x.get_text(" ")), x["href"] if x["href"].startswith("http") else BASE + "/" + x["href"].lstrip("/"))
                     for x in view.select("li.file a[href]") if clean(x.get_text(" "))]
            if files:
                lines.append("첨부파일: " + ", ".join(n for n, _ in files))
            title = hide(title)
            header = f"[생활관 공지] {title} (게시일 {posted or '미상'})"
            meta = {"campus": _campus(title), "posted_at": posted, "menu_path": f"{MENU} > 게시판 > 공지사항"}
            for i, text in enumerate(pack(header, lines)):
                out.append(Chunk(_id(url, i), "대학생활", f"생활관: {title}", text, url, now_kst(), meta))
            out += attachments.file_chunks(f, files, url, header, f"생활관: {title}", "대학생활", meta, _id)
        if new == 0 and old:
            break
    return out


def collect(f: Fetcher, since: str, max_pages: int) -> list[Chunk]:
    part = pages(f)
    print(f"  생활관 안내: 청크 {len(part)}개")
    news = notices(f, since, max_pages)
    print(f"  생활관 공지: 청크 {len(news)}개")
    return part + news
