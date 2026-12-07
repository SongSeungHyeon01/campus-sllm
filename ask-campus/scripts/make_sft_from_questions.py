"""재학생 질문셋(eval/student_questions.json)으로 학습 데이터 후보를 만든다 (관리 웹 '학습 데이터'에서 사람이 승인).

사용 (ask-campus 폴더에서, 서버를 켜고): .venv/Scripts/python scripts/make_sft_from_questions.py [질문 파일]
  질문 파일 기본값 eval/student_questions.json (형식은 같고, 다른 파일도 받음)
  → 화면에 요약, eval/results/sft_from_<질문 파일 이름>.json (질문별 결과)

- 질문을 서버에 평가 표시(test)로 보낸다. 답변 대기에 올라가지 않는다.
- 서버가 실제로 sLLM으로 답한 것(질문 기록의 by == "llm")만 후보로 넣는다. 되묻기·FAQ·코드 답·근거없음은 뺀다.
- make_sft_pool.py와 같은 기준으로 채점용 Q&A 글(holdout)이 근거에 섞이면 넣지 않는다 (서버에도 제외 목록을 보냄).
- 이미 있는 후보·승인·제외는 건드리지 않는다 (같은 질문이면 INSERT OR IGNORE로 건너뜀).
- 후보마다 자동 검사 결과를 hint(관리 웹에 강조색으로 보임)에, 질문셋의 기대 답·근거 문장을 ref(참고, 학습에는 안 들어감)에 적는다.
  추천(advice)은 비워 둔다. 승인 여부는 사람이 정한다.

자동 검사 (표시는 '의심'이다. 사람이 근거와 대조해 판단한다)
  [근거에 없는 숫자]  답의 숫자(날짜·금액·전화번호 조각)가 근거 3개 본문에 없음
  [지어냄 의심]      질문셋에서 자료에 없는 질문(답없음)인데 '찾을 수 없습니다'가 아님
  [놓침]            질문셋의 근거 문장이 근거 3개에 들어왔는데 '찾을 수 없습니다'라고 함
  [개인상황 위반]    개인 처리 상황 질문에 날짜·숫자·결과를 답함
  [대상 불일치]      질문에 없는 지난해(2025년 이하)·다른 캠퍼스·대학원/학부 자료를 씀
  [형식]            마크다운·이모지·맺음말
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from eval_live import post  # noqa: E402
from make_sft_pool import clean_draft, load_posts, no, reserve  # noqa: E402
from src.server import db, llm  # noqa: E402

SOURCE = "재학생 질문셋"
_WS = re.compile(r"\s+")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")
_PERSONAL_GUESS = re.compile(r"\d+\s*(월|일|시)|입금(됩니다|되었|될)|합격(했|입니다|하셨)|처리(되었|됐|완료)|선발(되었|됐)")


def norm(s: str) -> str:
    return _WS.sub("", s or "")


def numbers(text: str) -> set[int]:
    """'10,320원'→10320, '2026.12.08'→{2026,12,8}, '043-740-1114'→{43,740,1114}. 앞자리 0 무시."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    return {int(x) for x in re.findall(r"\d+", text)}


def checks(it: dict, draft: str, contexts: list[str]) -> list[str]:
    out = []
    joined = "\n".join(contexts)
    not_found = draft.startswith(llm.NOT_FOUND) or llm.is_not_found(draft)
    if not not_found:
        missing = sorted(numbers(draft) - numbers(joined))
        if missing:
            out.append(f"[근거에 없는 숫자: {', '.join(map(str, missing[:5]))}]")
    if it["style"] == "답없음" and not not_found:
        out.append("[지어냄 의심]")
    quote = it.get("evidence_quote")
    if quote and not_found and any(norm(quote) in norm(c) for c in contexts):
        out.append("[놓침]")
    if it["style"] == "개인상황" and not not_found and _PERSONAL_GUESS.search(draft):
        out.append("[개인상황 위반]")
    if not not_found:
        why = []
        if any(int(y) <= 2025 for y in re.findall(r"(20\d\d)\s*(?:학년도|년)", draft)) and not re.search(r"20\d\d", it["q"]):
            why.append("지난해")
        other = {"영동": "아산", "아산": "영동"}.get(it["campus"])
        if other and other in draft and it["campus"] not in draft:
            why.append(f"{other} 캠퍼스")
        if ("대학원" in draft) != ("대학원" in it["q"]):
            why.append("대학원/학부")
        if why:
            out.append(f"[대상 불일치: {', '.join(why)}]")
    if re.search(r"\*\*|^#|`", draft, re.M) or _EMOJI.search(draft) or llm._CLOSING.search(draft):
        out.append("[형식]")
    return out


def main():
    db.init()
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "eval" / "student_questions.json"
    items = json.loads(path.read_text(encoding="utf-8"))
    posts = load_posts()
    hold = reserve(posts)                       # 채점용 Q&A 글 번호 (내용은 보지 않고 제외에만 씀)
    hold_text = [c for u, p in posts.items() if no(u) in hold for c in p["chunks"]]
    exclude = [f"articleNo={n}" for n in sorted(hold)]

    rows, added = [], Counter()
    for i, it in enumerate(items, 1):
        campus = it["campus"] if it["campus"] in ("영동", "아산") else None
        r = post("/api/v1/ask", {"question": it["q"], "campus": campus, "test": True, "exclude": exclude})
        with db.connect() as con:
            log = con.execute("SELECT question, campus, contexts, answer, created_at FROM query_log WHERE log_id = ?",
                              (r["log_id"],)).fetchone()
        d = json.loads(log["contexts"] or "{}")
        row = {"id": it["id"], "style": it["style"], "q": it["q"], "answer_type": r.get("answer_type"),
               "by": d.get("by"), "added": False, "marks": []}
        if d.get("by") == "llm" and d.get("contexts"):
            ctx, draft = d["contexts"], clean_draft(log["answer"])
            if any(h in c for c in ctx for h in hold_text):
                row["skip"] = "holdout 글이 근거에 섞임"
            else:
                marks = checks(it, draft, ctx)
                ref = (f"질문셋 {it['id']} ({it['style']}) 기대: {it['expected']}"
                       + (f"\n근거: {it['evidence_url']}\n근거 문장: {it['evidence_quote']}" if it.get("evidence_quote") else ""))
                hint = ("자동 검사 " + " ".join(marks)) if marks else "자동 검사: 표시 없음"
                with db.connect() as con:
                    cur = con.execute(
                        "INSERT OR IGNORE INTO sft_example (question, campus, contexts, draft, answer, source, ref, hint, asked_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (log["question"], log["campus"], json.dumps(ctx, ensure_ascii=False), draft, draft, SOURCE, ref, hint,
                         log["created_at"]))
                row.update(added=bool(cur.rowcount), marks=marks, draft=draft)
                if not cur.rowcount:
                    row["skip"] = "같은 질문이 이미 있음"
        rows.append(row)
        added[(it["style"], row["added"])] += 1
        if i % 20 == 0:
            print(f"{i}/{len(items)}", flush=True)

    out = ROOT / "eval" / "results" / ("sft_from_questions.json" if path.stem == "student_questions" else f"sft_from_{path.stem}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    new = [r for r in rows if r["added"]]
    print(f"\n질문 {len(rows)}개 → sLLM이 답함 {sum(r['by'] == 'llm' for r in rows)}개 → 새 후보 {len(new)}개")
    print("실제 처리:", dict(Counter(r["answer_type"] if r["by"] != "llm" else "sLLM" for r in rows)))
    print("건너뜀:", dict(Counter(r.get("skip") for r in rows if r.get("skip"))))
    print("새 후보 style별:", dict(Counter(r["style"] for r in new)))
    marks = Counter(m.split(":")[0].strip("[]") for r in new for m in r["marks"])
    print("자동 검사 표시별:", dict(marks), f"/ 표시 없음 {sum(not r['marks'] for r in new)}개")
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
