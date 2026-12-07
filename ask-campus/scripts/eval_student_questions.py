"""재학생 질문셋(eval/student_questions.json) 검색 평가. sLLM은 쓰지 않는다.

사용 (ask-campus 폴더에서): .venv/Scripts/python scripts/eval_student_questions.py
  → eval/results/student_questions_retrieval.json (질문별 결과), 화면에 요약

- 서버 rag.ask()와 같은 순서로 실제 경로를 정한다: 되묻기 → FAQ → 학식 → 동아리·공모전·기숙사 주소(코드답)
  → 검색 → 시간표(버스계산)·학사일정/환불/졸업(코드답) → sLLM. DB에는 아무것도 쓰지 않는다 (FAQ 조회수도 안 올림).
- 답 있는 질문: evidence_url이 서버가 sLLM에 넘기는 근거 3개(CONTEXT_K) 안에 드는지, 임베딩 검색만 한 상위 5개(TOP_K)
  안에 드는지, 근거 문장이 근거 3개 본문에 있는지.
- 답없음 질문: 임베딩 검색 1위 점수가 기준값(0.60, 현재 서버 값) 아래라서 걸러지는지, 서버 검색(_search_hits)이 빈 결과를
  돌려주는지(= sLLM에 가기 전에 '근거없음').
"""
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.server import cafeteria, clarifier, config, db, index, rag  # noqa: E402

_WS = re.compile(r"\s+")


def norm(s: str) -> str:
    return _WS.sub("", s or "")


def route_and_hits(q: str, campus: str | None, qvec):
    """ask()와 같은 순서로 (실제 경로, 근거 3개 후보 hits) 를 돌려준다."""
    if clarifier.check(q, campus, None):
        return "되묻기", []
    with db.connect() as con:
        faq, score = rag._nearest(con, "SELECT * FROM faq", qvec)
    if faq is not None and score >= config.FAQ_SCORE and not rag._faq_conflicts(q, faq["question"]):
        return "FAQ", []
    if cafeteria.is_menu_question(q):
        return "학식", []
    if not any(w in q for w in rag._CONTEST_WORDS) and rag._club_list(q):
        return "코드답", []
    if rag._contest_intent(q):
        return "코드답(공모전)", []
    if rag._dorm_site(q):
        return "코드답", []
    if "동아리" in q and rag._ALL_CLUBS.search(q) and rag._club_list(q):
        return "코드답", []
    where = rag._campus_filter(campus)
    hits = rag._search_hits(q, qvec, where)
    now = rag._now()
    if (not hits or hits[0]["meta"].get("category") != "통학버스") and rag._bus_intent(q):
        cond = {"category": "통학버스"}
        bus_where = {"$and": [rag._campus_filter(campus), cond]} if rag._campus_filter(campus) else cond
        bus_hits = index.search("chunks", qvec, config.TOP_K, bus_where)
        table = rag._bus_table(bus_hits, q, now) if bus_hits else None
        if table and rag._timetable_query(q, table[0][0], now):
            hits = bus_hits
    if not hits:
        return "근거없음", []
    table = rag._bus_table(hits, q, now)
    if table and rag._timetable_query(q, table[0][0], now):
        return "버스계산", hits
    if (rag._season_refund_answer(q) or rag._refund_answer(q, now) or rag._graduation_answer(q)
            or rag._calendar_answer(q, hits, now)):
        return "코드답", hits
    return "sllm", hits


def pct(a, b):
    return f"{a}/{b} ({a / b:.0%})" if b else "-"


def main():
    items = json.loads((ROOT / "eval" / "student_questions.json").read_text(encoding="utf-8"))
    rows = []
    for it in items:
        campus = it["campus"] if it["campus"] in ("영동", "아산") else None
        q = rag._normalize(it["q"])
        qvec = index.embed([q])[0]
        route, hits = route_and_hits(q, campus, qvec)
        raw = index.search("chunks", qvec, config.TOP_K, rag._campus_filter(campus))
        top3 = hits[:config.CONTEXT_K]
        url, quote = it.get("evidence_url"), it.get("evidence_quote")
        rows.append({
            "id": it["id"], "q": it["q"], "category": it["category"], "style": it["style"], "campus": it["campus"],
            "route_label": it["route"], "route": route, "evidence_url": url,
            "in_top3": bool(url) and any(h["meta"].get("source_url") == url for h in top3),
            "quote_in_top3": bool(quote) and any(norm(quote) in norm(h["document"]) for h in top3),
            "in_raw_top5": bool(url) and any(h["meta"].get("source_url") == url for h in raw),
            "raw_top_score": round(raw[0]["score"], 4) if raw else 0.0,
            "server_hits": len(hits),
            "top3": [h["meta"].get("title") for h in top3] or [h["meta"].get("title") for h in raw[:3]],
        })

    answer = [r for r in rows if r["style"] not in ("답없음", "개인상황") and r["evidence_url"]]
    searched = [r for r in answer if r["route"] not in ("되묻기", "FAQ", "학식", "코드답(공모전)")]
    nones = [r for r in rows if r["style"] == "답없음"]
    print(f"질문 {len(rows)}개 · 근거 있는 질문 {len(answer)}개 (그중 검색을 거치는 것 {len(searched)}개) · 답없음 {len(nones)}개")

    print("\n[경로] 질문셋에 적은 route → 실제 경로")
    pairs = defaultdict(int)
    for r in rows:
        pairs[(r["route_label"], r["route"])] += 1
    for (a, b), n in sorted(pairs.items()):
        print(f"  {a:6} → {b:12} {n}{'' if a == b or (a == 'sllm' and b == '근거없음') else '  ← 다름'}")

    print("\n[답 있는 질문] 근거 주소가 서버 근거 3개 안 / 근거 문장이 근거 3개 본문 안 / 임베딩 상위 5 안")
    by = defaultdict(list)
    for r in searched:
        by[r["category"]].append(r)
    for c in sorted(by):
        rs = by[c]
        print(f"  분류 {c:2}: {pct(sum(r['in_top3'] for r in rs), len(rs)):12} {pct(sum(r['quote_in_top3'] for r in rs), len(rs)):12} "
              f"{pct(sum(r['in_raw_top5'] for r in rs), len(rs))}")
    print(f"  전체   : {pct(sum(r['in_top3'] for r in searched), len(searched)):12} "
          f"{pct(sum(r['quote_in_top3'] for r in searched), len(searched)):12} {pct(sum(r['in_raw_top5'] for r in searched), len(searched))}")

    print("\n[답없음 질문] 임베딩 1위 점수 기준으로 걸러지는 비율 / 서버 검색이 빈 결과(sLLM 전에 근거없음)")
    for t in (0.60, config.MIN_SCORE):
        print(f"  기준값 {t:.2f}: {pct(sum(r['raw_top_score'] < t for r in nones), len(nones))}")
    print(f"  서버 검색 빈 결과: {pct(sum(r['server_hits'] == 0 for r in nones if r['route'] in ('sllm', '근거없음')), len(nones))}"
          f" (되묻기·FAQ 등 다른 경로로 간 것 {sum(r['route'] not in ('sllm', '근거없음') for r in nones)}개)")

    miss = [r for r in searched if not r["in_top3"]]
    print(f"\n[검색 실패] 근거 주소가 근거 3개에 없는 질문 {len(miss)}개")
    for r in miss:
        print(f"  {r['id']} [{r['route']}] {r['q']}\n     기대: {r['evidence_url']}\n     실제: {r['top3']}")

    out = ROOT / "eval" / "results" / "student_questions_retrieval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"date": datetime.now().isoformat(timespec="seconds"), "min_score": config.MIN_SCORE,
                               "context_k": config.CONTEXT_K, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n저장: {out}")


if __name__ == "__main__":
    main()
