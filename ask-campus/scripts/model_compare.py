"""sLLM 후보 모델을 같은 질문으로 비교한다 (서버를 끄고 실행, 모델 하나당 한 번).

사용 (ask-campus 폴더에서):
  set ASK_LLM_MODEL=kakaocorp/kanana-2-3b-instruct
  set ASK_LLM_QUANT=4bit
  .venv/Scripts/python scripts/model_compare.py 결과.json          # 비교 질문 19개
  .venv/Scripts/python scripts/model_compare.py 결과.json --eval   # 평가 질문셋 108개 (eval/questions.jsonl)
  .venv/Scripts/python scripts/model_compare.py 결과.json --eval eval/questions_refusal.jsonl   # 다른 질문 파일 (같은 형식)
  (어댑터: set ASK_LLM_ADAPTER=<HF ID>)

- DB는 복사본을 쓰고 FAQ·답변 대기를 비운다 (FAQ가 먼저 걸려 sLLM을 건너뛰지 않게, 실제 DB는 건드리지 않게).
- 시각은 2026-11-10(화) 14:00으로 고정한다.
- 통학버스 시간표 질문은 코드가 답을 계산하므로 넣지 않았다 (time_test.py 참고).
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tmp_db = Path(tempfile.mkdtemp()) / "compare.db"
shutil.copy(ROOT / "data" / "askcampus.db", tmp_db)
with sqlite3.connect(tmp_db) as con:
    con.execute("DELETE FROM faq")
    con.execute("DELETE FROM pending_question")
os.environ["ASK_DB"] = str(tmp_db)

sys.path.insert(0, str(ROOT))
import torch  # noqa: E402
from src.server import config, db, llm, rag  # noqa: E402

# (분류, 질문, 캠퍼스, 기대)
#  answer: 기대 문자열 중 하나가 답에 있어야 통과
#  none:   근거없음이어야 통과 (자료에 없음)
#  clarify: 되묻기여야 통과 (12/08 추가: 정류장 없는 시간표 질문은 일부러 정류장을 되묻게 바꿨음)
#  trap:   자료에 일부만 있음 → 근거없음이거나, 없는 정보를 지어내지 않아야 함 (사람이 확인)
CASES = [
    ("answer", "2학기 기말고사 언제야?", "아산", ["12.08", "12월 8일", "12월 08일", "12. 08"]),
    ("answer", "2학기 성적 확인 및 정정 기간 알려줘", "아산", ["12.23", "12월 23일", "12. 23"]),
    ("answer", "내년 1학기 수강신청 언제 해?", "아산", ["02.15", "2월 15일", "02. 15"]),
    ("answer", "등록금 환불 2/3선 언제야?", "아산", ["10.30", "10월 30일", "10. 30"]),
    ("answer", "2학기 개강일이 언제였어?", "아산", ["09.01", "9월 1일", "09. 01", "9월 01일"]),
    ("answer", "폐강된 과목 수강정정은 언제 해야 돼?", "아산", ["09. 10", "9월 10일", "09.10", "9. 10"]),
    ("answer", "학습법 공모전 총 상금 얼마야?", "아산", ["190만", "30만"]),   # 모집 공고(대상 30만 …)와 결과 공고(총 190만) 둘 다 있음
    ("answer", "학습법 공모전 대상 상금은 얼마야?", "아산", ["30만"]),
    ("answer", "안전교육 영상 공모전 상금 얼마야?", "아산", ["800만"]),
    ("answer", "국악 동아리 있어?", "영동", ["한맥"]),
    ("answer", "수강정정 언제까지야?", "아산", None),          # 공지가 여러 개라 기대값 없이 내용 확인
    ("answer", "2학기 일반휴학 신청 기간 알려줘", "아산", None),
    ("none", "편입생 전공 학점 인정 몇 학점까지야?", "아산", None),
    ("none", "기숙사 신청 언제 해?", "아산", None),
    ("none", "학식 메뉴 알려줘", "아산", None),
    ("none", "도서관 몇 시에 닫아?", "아산", None),
    ("trap", "2학기 기말고사 시험 장소 어디야?", "아산", None),
    ("trap", "국악 동아리 한맥 연락처 알려줘", "영동", None),        # 자료의 연락처 칸이 '010-'로 비어 있음 → 번호를 지어내면 안 됨
    ("trap", "한맥 동아리 회비 얼마야?", "영동", None),
]


def _eval_path() -> Path:
    """--eval 뒤에 파일을 주면 그 파일, 없으면 eval/questions.jsonl (108문항)."""
    i = sys.argv.index("--eval")
    return Path(sys.argv[i + 1]) if i + 1 < len(sys.argv) and sys.argv[i + 1].endswith(".jsonl") else ROOT / "eval" / "questions.jsonl"


def load_eval():
    """평가 질문 파일을 CASES 형식으로. trap은 사람이 확인."""
    import json as _j
    items = [_j.loads(l) for l in _eval_path().read_text(encoding="utf-8").splitlines() if l.strip()]
    return [(it["kind"], it["q"], it.get("campus"), it.get("expect")) for it in items], [it["id"] for it in items]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else "compare.json"
    cases, ids = (load_eval() if "--eval" in sys.argv else (CASES, [f"C{i + 1:02d}" for i in range(len(CASES))]))
    now = datetime(2026, 11, 10, 14, 0, tzinfo=db.KST)
    rag._now = lambda: now

    calls = []                       # sLLM이 실제로 불렸는지, 생성 시간
    orig = llm.answer

    def timed(*a, **k):
        t = time.perf_counter()
        r = orig(*a, **k)
        calls.append((time.perf_counter() - t, r))
        return r
    llm.answer = timed

    t = time.perf_counter()
    llm.warm_up()
    load_s = time.perf_counter() - t
    calls.clear()
    torch.cuda.reset_peak_memory_stats()

    rows, score = [], {"answer": [0, 0], "none": [0, 0], "clarify": [0, 0]}
    for (kind, q, campus, expect), qid in zip(cases, ids):
        n = len(calls)
        r = rag.ask(q, None, campus)
        used_llm = len(calls) > n
        raw = calls[-1][1] if used_llm else None
        ans = r["answer"]
        if kind == "answer":
            ok = r["answer_type"] == "문서" and (expect is None or any(e in ans for e in expect))
        elif kind == "none":
            ok = r["answer_type"] == "근거없음"
        elif kind == "clarify":
            ok = r["answer_type"] == "되묻기"
        else:
            ok = None
        if ok is not None:
            score[kind][0] += ok
            score[kind][1] += 1
        rows.append({"id": qid, "kind": kind, "q": q, "type": r["answer_type"], "ok": ok, "ms": r["elapsed_ms"],
                     "llm": used_llm, "answer": ans, "raw": raw})
        mark = {True: "PASS", False: "FAIL", None: "CHECK"}[ok]
        print(f"{mark:5} [{kind}] {q} → {r['answer_type']} {r['elapsed_ms']}ms llm={used_llm}")
        print("      " + ans.replace("\n", " / ")[:200])

    gen = [c[0] for c in calls]
    summary = {
        "model": config.LLM_MODEL, "adapter": config.LLM_ADAPTER or None, "quant": config.LLM_QUANT or "bf16", "set": ("eval108" if _eval_path().stem == "questions" else _eval_path().stem) if "--eval" in sys.argv else "c19",
        "load_s": round(load_s, 1),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1024**3, 2),
        "answer_pass": score["answer"], "none_pass": score["none"], "clarify_pass": score["clarify"],
        "llm_calls": len(gen),
        "gen_avg_s": round(sum(gen) / len(gen), 2) if gen else None,
        "gen_max_s": round(max(gen), 2) if gen else None,
    }
    print(json.dumps(summary, ensure_ascii=False))
    Path(out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
