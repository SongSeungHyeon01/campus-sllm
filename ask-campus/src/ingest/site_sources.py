"""학교 사이트 전체 수집: 메인 사이트(/u1) 메뉴 페이지 + 학과·대학원 사이트.

- 메뉴 페이지는 두 종류로 나눈다.
  - 게시판(목록에 articleNo 링크가 있음): since 이후 글만 본문까지 읽는다.
  - 일반 페이지: 본문 글을 그대로 청크로 만든다.
- 다른 수집기(sources.py, login_sources.py)가 이미 넣는 페이지는 건너뛴다.
- 학생이 쓰는 게시판(자유게시판·Q&A 류)은 전화번호·학번·이메일을 가린다. 학교가 올린 안내 페이지의 부서 전화번호는 그대로 둔다.
- 로그인한 세션을 받으면 www.u1.ac.kr의 로그인 전용 게시판도 읽는다.
"""
import re
from urllib.parse import urljoin, urlparse

from . import attachments
from .fetch import BASE_URL, Fetcher
from .html_utils import clean, cms_content, page_title, soup_of, text_lines
from .login_sources import mask
from .schema import Chunk, now_kst, pack
from .sources import _id, _iso

# (이름, 시작 주소, 캠퍼스)
DEPARTMENTS = [
    ("사회복지학부", "https://www.u1.ac.kr/social/index.do", "영동"),
    ("산업안전보건학과", "https://www.u1.ac.kr/safety/index.do", "영동"),
    ("스마트평생교육학부", "https://www.u1.ac.kr/slife/index.do", "영동"),
    ("스마트팜학과", "https://www.u1.ac.kr/smartfarm/index.do", "영동"),
    ("자율설계학부", "https://www.u1.ac.kr/autonomy/index.do", "영동"),
    ("한국어문화학과", "https://www.u1.ac.kr/korean/index.do", "영동"),
    ("호텔조리베이커리학과", "https://ipsi.u1.ac.kr/bakery/index.do", "영동"),
    ("와인사이언스학과", "https://www.u1.ac.kr/wine/index.do", "영동"),
    ("치위생학과", "https://www.u1.ac.kr/dental/index.do", "영동"),
    ("물리치료학과", "https://www.u1.ac.kr/physical/index.do", "영동"),
    ("응급구조학과", "https://www.u1.ac.kr/emt119/index.do", "영동"),
    ("간호학과", "https://www.u1.ac.kr/nursing/index.do", "영동"),
    ("스포츠학부", "https://www.u1.ac.kr/sports/index.do", "영동"),
    ("미디어콘텐츠학과", "https://amc.u1.ac.kr/amc/index.do", "아산"),
    ("미래자동차학과", "https://www.u1.ac.kr/autocar/index.do", "아산"),
    ("AI소프트웨어학과", "https://www.u1.ac.kr/computer/index.do", "아산"),
    ("드론로봇응용학과", "https://www.u1.ac.kr/dr/index.do", "아산"),
    ("뷰티케어학과", "https://www.u1.ac.kr/beautycare/index.do", "아산"),
    ("작업치료학과", "https://www.u1.ac.kr/occup/index.do", "아산"),
    ("경찰소방행정학부", "https://www.u1.ac.kr/police/index.do", "아산"),
    ("문화복지융합학부", "https://www.u1.ac.kr/cultural/index.do", "아산"),
    ("국방인재개발학과", "https://www.u1.ac.kr/army/index.do", "아산"),
    ("초등특수교육과", "https://www.u1.ac.kr/elem/index.do", "아산"),
    ("중등특수교육과", "https://www.u1.ac.kr/sse/index.do", "아산"),
    ("유아교육과", "https://www.u1.ac.kr/ece2/index.do", "아산"),
    ("미래라이프융합학부", "https://www.u1.ac.kr/flife/index.do", "아산"),
    ("창의설계학부", "https://www.u1.ac.kr/creative/index.do", "아산"),
    ("글로벌K-컬처학과", "https://www.u1.ac.kr/k-culture/index.do", "아산"),
    ("파크골프지도학과", "https://www.u1.ac.kr/parkgolf/index.do", "아산"),
    ("교양융합학부", "https://www.u1.ac.kr/humanities/index.do", "공통"),
    ("대학원", "https://graduate.u1.ac.kr/graduate/index.do", "공통"),
]

# 12/06: 메인 첫 화면에 연결된 부속 기관 사이트 (학과 사이트와 같은 CMS). 학과는 위 목록으로 모두 수집하고 있었다.
# 로그인 시스템(학사정보·LMS·역량관리·인트라넷), robots.txt가 막은 강의계획서(spview), 형식이 다른 생활관·도서관은 넣지 않았다.
INSTITUTES = [
    ("입학안내", "https://ipsi.u1.ac.kr/ipsi/main.do", "공통"),
    ("취창업지원센터", "https://ipsi.u1.ac.kr/u1job/index.do", "공통"),
    ("학생생활상담센터", "https://ipsi.u1.ac.kr/counsel/index.do", "공통"),
    ("교수학습개발센터", "https://ipsi.u1.ac.kr/ctl/index.do", "공통"),
    ("장애학생지원센터", "https://ipsi.u1.ac.kr/supporter/index.do", "공통"),
    ("사회봉사센터", "https://ipsi.u1.ac.kr/volunteer/index.do", "공통"),
    ("총동문회", "https://ipsi.u1.ac.kr/alumni/index.do", "공통"),
    ("IR센터", "https://ipsi.u1.ac.kr/ircenter/ir-center.do", "공통"),
    ("충북ANCHOR사업단", "https://www.u1.ac.kr/cbrise/index.do", "영동"),
    ("충남ANCHOR사업단", "https://www.u1.ac.kr/cnrise/index.do", "아산"),
]

# 다른 수집기가 이미 넣는 페이지
COVERED = ("/u1/academic/academic-calendar.do", "/u1/life/bus01.do", "/u1/life/bus01-01.do", "/u1/life/bus02.do",
           "/u1/life/bus02-01.do", "/u1/life/status.do", "/u1/community/academic.do", "/u1/community/common.do",
           "/u1/community/scholarship.do", "/u1/community/faq.do", "/u1/community/qna.do")
# 글이 거의 없는 페이지 (사진·영상·로고·교가·시험 페이지 등)
SKIP = re.compile(r"(gallery|photo|movie|video|promotional-video|logo|color|signature|symbol|song|test\d|sitemap|"
                  r"privacy|email\.do|policy\.do|academic-calendar-past|bidding)", re.I)
SKIP_TITLE = re.compile(r"^test\b", re.I)               # 'test 공지사항' 같은 시험용 글
# 학생이 글을 쓰는 게시판: 수집하되 글쓴이 이름·학번·전화번호·이메일을 가린다.
# 11/20: 처음엔 복학 신청·칭찬합니다·자랑스러운 동문('학번 이름' 제목)·입학상담을 가림 없이 모았다가 빼었고,
#        사용자 결정으로 다시 수집하되 가리는 쪽으로 바꿨다 (오류보고서 2026-11-20_student-posts-crawled.md)
STUDENT_BOARDS = re.compile(r"(free|qna|q-a|board|communication|compliment|report|counsel|reinstatement|"
                            r"proud-alumni|admissions|modification|open\.do|suggest|petition)", re.I)


def is_student_board(url: str) -> bool:
    """사이트 이름 칸(/counsel/ 같은 첫 칸)은 빼고 본다. 12/06: 학생생활상담센터(/counsel/) 사이트 전체가
    학생 게시판으로 잡혀 안내 페이지의 상담 전화번호까지 가려질 뻔했다."""
    return bool(STUDENT_BOARDS.search(urlparse(url).path.split("/", 2)[-1]))
# 11/21: 열린 총장 게시판(open.do) 목록의 '비밀글 이름 26.10.16', 학과 자료실 글의 '1학년 이름 입니다',
#        홈페이지 수정 요청(modification.do) 글이 가려지지 않고 들어갔다 → 아래 규칙을 모든 페이지·게시판에 적용
_LIST_NAME = re.compile(r"(?<![가-힣])([가-힣]{2,4})(?=\s+\d{2}\.\d{2}\.\d{2}(?!\d)\s+(?:조회|\d))")
_SELF_INTRO = re.compile(r"((?:\d학년|\d{2}학번|학생)\s+)([가-힣]{2,3})(?=\s?(?:입니다|이라고|라고))")


_GRADE_NAMES = re.compile(r"((?:(?<![가-힣])[가-힣]{3}\s*,\s*)*(?<![가-힣])[가-힣]{3}\s*)(\(\s*\d\s*학년\s*\))")
# 흔한 성씨로 시작하는 세 글자만 이름으로 본다 ('참여한 학생'의 '참여한'을 이름으로 잘못 가리지 않게)
_SURNAME = "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경사부복태목형피두감호"
_NAME = f"[{_SURNAME}][가-힣]{{2}}"
_NOT_NAME = {"유원대", "유학생", "재학생", "신입생", "신편입", "한국어", "전공생", "이번에", "우수한", "성실한", "선발된", "참가한",
             "지원한", "모든", "해당", "본교생", "남학생", "여학생", "고학년", "저학년", "졸업생", "교환", "기존", "일반",
             "도우미", "전환기", "선택교", "공통교", "전국대", "장애대", "신규장"}
# 이름과 '학생' 사이에 띄어쓰기가 있을 때만 ('장애대학생', '신규장학생'을 '장애대'·'신규장' 이름으로 잘못 봤음)
_NAME_STUDENT = re.compile(rf"(?<![가-힣])({_NAME})(?=\s+(?:학생|군|양)(?=[은는이가의을를과와도께,\s.)]|$))")
_AWARD_NAMES = re.compile(rf"((?:상|작품|수상)\s*:?\s*\()({_NAME}(?:\s*,\s*{_NAME})*)(\))")
_MOBILE = re.compile(r"(?<!\d)01[016789][-.\s]\d{3,4}[-.\s]\d{4}(?!\d)")


def scrub_names(text: str, board_list: bool = False) -> str:
    """사람 이름으로 보이는 곳을 '○○○'로. 자기소개('1학년 홍길동 입니다')는 어디서든,
    목록의 '이름 날짜 조회수'(board_list=True, 학생이 쓰는 게시판 목록)는 그 페이지에서만."""
    text = _SELF_INTRO.sub(lambda m: m[1] + "○○○", text)
    # 개인 휴대폰 번호는 어느 페이지든 가린다 (교수 소개·채용 담당자 010 번호). 사무실 유선번호(043-740-…)는 그대로
    text = _MOBILE.sub("***", text)
    # 학과 소식의 학생 이름 나열 ('홍길동, 김철수(4학년), …'): '(N학년)' 앞의 이름 묶음을 가린다
    text = _NAME_STUDENT.sub(lambda m: m[0] if m[1] in _NOT_NAME else "○○○", text)
    text = _AWARD_NAMES.sub(lambda m: m[1] + re.sub(_NAME, "○○○", m[2]) + m[3], text)
    text = _GRADE_NAMES.sub(lambda m: re.sub(r"[가-힣]{2,4}", "○○○", m[1]) + m[2], text)
    if board_list:
        text = _LIST_NAME.sub("○○○", text)
    return text
# 학번을 가린 뒤 바로 붙은 이름 ('*** 홍길동' → '*** ○○○'). 이름 뒤가 공백·쉼표·끝일 때만 ('연락주세요'는 이름이 아님)
_NO_THEN_NAME = re.compile(r"\*\*\*\s+([가-힣]{2,4})(?=[\s,)]|$)")
MAIN_CATEGORY = {"academic": "학사정보", "life": "대학생활", "community": "공지", "administration": "대학행정",
                 "introduction": "대학소개", "guide": "안내"}
ARTICLE = re.compile(r"articleNo=(\d+)")


def _page_kind(content) -> str:
    """본문에 글 번호(articleNo) 링크가 있으면 게시판, 없으면 일반 안내 페이지로 본다."""
    return "board" if content.select("a[href*='articleNo']") else "page"


def _menu_links(f: Fetcher, start: str, prefix: str) -> list[str]:
    """시작 페이지의 메뉴에서 같은 사이트(prefix) 안의 페이지 주소를 모은다."""
    html = f.get(start)
    out = []
    for a in soup_of(html).select("a[href]"):
        url = urljoin(start, a["href"]).split("#")[0]
        path = urlparse(url).path
        if (urlparse(url).netloc == urlparse(start).netloc and path.startswith(prefix) and path.endswith(".do")
                and "mode=" not in url and not path.endswith(("/index.do", "/main.do"))):
            out.append(url.split("?")[0])
    return list(dict.fromkeys(out))


def _static(url: str, html: str, title_prefix: str, category: str, campus: str, menu: str) -> list[Chunk]:
    """일반 안내 페이지 본문을 청크로 만든다. 제목은 브라우저 탭 제목('졸업 | 유원대학교' → '졸업')을 쓴다."""
    content = cms_content(html)
    lines = text_lines(content)
    if sum(len(x) for x in lines) < 40:          # 거의 빈 페이지
        return []
    private = is_student_board(url)
    lines = [scrub_names(mask(x) if private else x, board_list=private) for x in lines]
    name = page_title(html) or menu.split(" > ")[-1]
    header = f"[{title_prefix}] {name}"
    return [Chunk(_id(url, i), category, f"{title_prefix}: {name}", text, url, now_kst(),
                  {"campus": campus, "posted_at": None, "menu_path": menu})
            for i, text in enumerate(pack(header, lines))]


def _board(f: Fetcher, url: str, first_html: str, title_prefix: str, category: str, campus: str, menu: str,
           since: str, max_pages: int) -> list[Chunk]:
    """게시판 목록을 쪽마다 넘기며 since 이후 글의 본문(답변 포함)과 첨부파일 이름을 청크로 만든다.

    한 쪽 안에 새 글이 하나도 없고 오래된 글만 있으면 멈춘다 (목록은 최신순).
    학생이 쓰는 게시판이면 전화번호·학번·이메일을 가린다.
    """
    out, seen = [], set()
    private = is_student_board(url)
    html = first_html
    for page in range(max_pages):
        if page:
            html = f.get(f"{url}?mode=list&articleLimit=10&article.offset={page * 10}")
        listing = cms_content(html)
        rows = listing.select("table tbody tr") or listing.select("li")
        new, old = 0, 0
        for row in rows:
            a = row.select_one("a[href*='articleNo']")
            if not a:
                continue
            no = ARTICLE.search(a["href"]).group(1)
            if no in seen:
                continue
            seen.add(no)
            posted = _iso(clean(row.get_text(" ")))
            if posted and posted < since:
                old += 1
                continue
            new += 1
            view_url = f"{url}?mode=view&articleNo={no}"
            try:
                view = cms_content(f.get(view_url))
            except Exception:                    # 비밀글·삭제된 글
                continue
            titles = [clean(t.get_text(" ")) for t in view.select(".b-title-box")]
            bodies = view.select(".b-content-box")
            title = titles[0] if titles else clean(a.get_text(" "))
            if SKIP_TITLE.search(title):
                continue
            lines = [ln for b in bodies for ln in text_lines(b)] or [title]
            files = [clean(x.get_text(" ")) for x in view.select(".b-file-box a")]
            if files:
                lines.append("첨부파일: " + ", ".join(files))
            # 목록의 글쓴이 이름은 어느 게시판이든 본문·제목에서 가린다 (학과 자료실에 학생 글이 올라온 경우가 있었음)
            writer = clean(row.select_one(".b-writer").get_text(" ")) if row.select_one(".b-writer") else ""
            names = tuple(n for n in writer.split() if re.fullmatch(r"[가-힣]{2,4}", n))
            if private:
                def hide(x: str) -> str:
                    return scrub_names(_NO_THEN_NAME.sub("*** ○○○", mask(x, names)))
            else:
                # 공지 게시판은 글쓴이 칸이 대개 부서 이름('학생처', '교무팀')이라 사람 이름처럼 생긴 것만 가린다.
                # 부서 전화번호는 공지에 필요한 정보라 가리지 않는다
                people = [n for n in names if len(n) == 3 and not re.search(r"(처|팀|과|부|원|실|단|회|소|관|센터|본부)$", n)]

                def hide(x: str) -> str:
                    for n in people:
                        x = x.replace(n, "○○○")
                    return scrub_names(x)
            lines, title = [hide(x) for x in lines], hide(title)
            header = f"[{title_prefix}] {title} (게시일 {posted or '미상'})"
            meta = {"campus": campus, "posted_at": posted, "menu_path": menu}
            for i, text in enumerate(pack(header, lines)):
                out.append(Chunk(_id(view_url, i), category, f"{title_prefix}: {title}", text, view_url, now_kst(),
                                 meta))
            if not private:                      # 학생 게시판 첨부는 개인 서류일 수 있어 받지 않는다
                out += attachments.chunks(f, view, view_url, header, f"{title_prefix}: {title}", category, meta, _id)
        if new == 0 and (old or not rows):           # 이 쪽부터는 오래된 글뿐
            break
    return out


def _crawl(f: Fetcher, url: str, title_prefix: str, category: str, campus: str, menu: str,
           since: str, max_pages: int) -> list[Chunk]:
    """페이지 하나를 읽어 게시판이면 _board, 아니면 _static으로 넘긴다. 실패한 페이지는 건너뛰고 수집을 이어간다."""
    try:
        html = f.get(url)
    except Exception as e:                       # 없는 페이지·권한 없음은 건너뜀
        print(f"    건너뜀 {url}: {type(e).__name__}")
        return []
    if "member_pw" in html:
        print(f"    로그인 필요 {url}")
        return []
    try:
        if _page_kind(cms_content(html)) == "board":
            return _board(f, url, html, title_prefix, category, campus, menu, since, max_pages)
        return _static(url, html, title_prefix, category, campus, menu)
    except Exception as e:                       # 본문 영역이 없는 페이지(외부 연결·팝업 등)나 글 하나의 오류
        print(f"    건너뜀 {url}: {type(e).__name__}")
        return []


def main_site(f: Fetcher, since: str, max_pages: int) -> list[Chunk]:
    """메인 사이트 첫 화면의 전체 메뉴(/u1/...)를 수집한다. 분류는 주소 두 번째 칸(academic, life …)으로 정한다."""
    out = []
    links = [u for u in _menu_links(f, BASE_URL + "/u1/main.do", "/u1/")
             if urlparse(u).path not in COVERED and not SKIP.search(u)]
    print(f"  메인 사이트 메뉴 {len(links)}개")
    for url in links:
        seg = urlparse(url).path.split("/")[2]
        category = MAIN_CATEGORY.get(seg, "학교안내")
        part = _crawl(f, url, "유원대", category, "공통", f"홈 > {seg} > {urlparse(url).path}", since, max_pages)
        out += part
    return out


def departments(f: Fetcher, since: str, max_pages: int, sites=None, category: str = "학과",
                menu_root: str = "대학·대학원") -> list[Chunk]:
    """학과·대학원(또는 sites로 받은 기관) 사이트마다 첫 화면 메뉴를 따라 수집한다. 캠퍼스는 소속 캠퍼스로 붙인다."""
    out = []
    for name, start, campus in sites or DEPARTMENTS:
        prefix = "/" + urlparse(start).path.split("/")[1] + "/"
        try:
            links = [u for u in _menu_links(f, start, prefix) if not SKIP.search(u)]
        except Exception as e:
            print(f"  {name}: 시작 페이지 실패 {type(e).__name__}")
            continue
        n = len(out)
        for url in links:
            out += _crawl(f, url, name, category, campus, f"{menu_root} > {name} > {urlparse(url).path}", since, max_pages)
        print(f"  {name}: 페이지 {len(links)}개, 청크 {len(out) - n}개")
    return out


def institutes(f: Fetcher, since: str, max_pages: int) -> list[Chunk]:
    """INSTITUTES(입학·취창업·상담·교수학습·장애학생지원·봉사·동문회·IR·사업단) 사이트를 학과와 같은 방법으로 수집한다."""
    return departments(f, since, max_pages, INSTITUTES, "기관", "부속기관")
