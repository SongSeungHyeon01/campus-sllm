"""재학생 질문셋(eval/student_questions.json) 검사.

사용 (ask-campus 폴더에서): .venv/Scripts/python scripts/check_questions.py [질문 파일]

1) evidence_quote가 수집 자료(data/chunks*.jsonl, 백업 파일 제외)에 실제로 있는지 (공백 차이 무시).
   evidence_url이 있으면 그 주소의 조각 안에 있어야 맞는 것으로 본다.
2) 분류·style·route·campus별 개수, 같은 질문 수
3) 질문에 전화번호(010-)·학번 형태(숫자 8~10자리)가 있는지
근거 확인 실패가 하나라도 있으면 종료 코드 1.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STYLES = ("표준", "구어체", "개인상황", "시점의존", "캠퍼스미지정", "답없음")
NO_EVIDENCE_OK = ("답없음", "개인상황")          # 이 style은 근거가 없어야 한다
NO_EVIDENCE_ROUTE = ("학식", "FAQ")               # 코드·관리자 답이라 수집 조각 근거가 없어도 되는 경로
_WS = re.compile(r"\s+")
_PHONE = re.compile(r"01[016789][-\s]?\d{3,4}[-\s]?\d{4}|010-")
_STUDENT_NO = re.compile(r"(?<!\d)\d{8,10}(?!\d)")


def norm(s: str) -> str:
    return _WS.sub("", s)


def load_chunks() -> dict[str, list[str]]:
    """source_url → 본문(공백 제거) 목록. '_before_' 백업 파일은 지금 쓰는 자료가 아니라서 뺀다."""
    by_url: dict[str, list[str]] = {}
    for f in sorted(DATA.glob("chunks*.jsonl")):
        if "_before_" in f.name:
            continue
        for line in f.open(encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                by_url.setdefault(r["source_url"], []).append(norm(r["content"]))
    return by_url


def table(title: str, counter: Counter, order=None):
    print(f"\n{title}")
    keys = order or sorted(counter)
    for k in keys:
        print(f"  {str(k):10} {counter.get(k, 0)}")
    print(f"  {'합계':10} {sum(counter.values())}")


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "eval" / "student_questions.json"
    items = json.loads(path.read_text(encoding="utf-8"))
    by_url = load_chunks()
    every = [c for cs in by_url.values() for c in cs]

    fail, warn = [], []
    for it in items:
        q, url, quote, style = it.get("evidence_quote"), it.get("evidence_url"), it.get("evidence_quote"), it["style"]
        if style not in STYLES:
            fail.append((it["id"], f"style 값이 이상함: {style}"))
        if style in NO_EVIDENCE_OK:
            if url or quote:
                fail.append((it["id"], f"{style} 질문인데 근거가 적혀 있음"))
            continue
        if not quote:
            if it["route"] not in NO_EVIDENCE_ROUTE:
                fail.append((it["id"], "근거 문장 없음"))
            continue
        if len(quote) > 40:
            warn.append((it["id"], f"근거 문장이 40자 넘음 ({len(quote)}자)"))
        n = norm(quote)
        if url:
            if url not in by_url:
                fail.append((it["id"], f"evidence_url이 수집 자료에 없음: {url}"))
            elif not any(n in c for c in by_url[url]):
                where = "다른 주소에는 있음" if any(n in c for c in every) else "자료 어디에도 없음"
                fail.append((it["id"], f"근거 문장이 그 주소 조각에 없음 ({where}): {quote}"))
        elif not any(n in c for c in every):
            fail.append((it["id"], f"근거 문장이 자료에 없음: {quote}"))

    dup = [q for q, c in Counter(norm(it["q"]) for it in items).items() if c > 1]
    pii = [(it["id"], it["q"]) for it in items if _PHONE.search(it["q"]) or _STUDENT_NO.search(it["q"])]

    print(f"질문 {len(items)}개 ({path.name})")
    table("분류별", Counter(it["category"] for it in items), list(range(1, 16)))
    table("style별", Counter(it["style"] for it in items), list(STYLES))
    table("route별", Counter(it["route"] for it in items))
    table("campus별", Counter(it["campus"] for it in items))
    st = Counter(it["style"] for it in items)
    print(f"\n비율: 답없음 {st['답없음'] / len(items):.1%}, 개인상황 {st['개인상황'] / len(items):.1%}")
    print(f"\n같은 질문: {len(dup)}개 {dup if dup else ''}")
    print(f"전화번호·학번 형태가 든 질문: {len(pii)}개 {pii if pii else ''}")
    for i, m in warn:
        print(f"  경고 {i}: {m}")
    print(f"\n근거 확인 실패: {len(fail)}개")
    for i, m in fail:
        print(f"  {i}: {m}")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
