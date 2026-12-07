"""검색 측정: 자료 조각에 적힌 사실로 질문을 만들고, 그 사실이 근거(앞 CONTEXT_K개)에 들어가는지 잰다.

모델이 답을 잘 쓰는지가 아니라, 답에 필요한 근거를 찾아 모델에게 넘기는지를 본다.
(12/07 원인 분석: '정보 없음'의 원인은 대부분 검색·근거 고르기 단계였다.)

사용 (ask-campus 폴더에서)
  1) 질문 만들기 (서버를 켜 두고. 서버에 올라간 모델로 만든다):
     .venv/Scripts/python scripts/retrieval_probe.py make --n 300
     → eval/retrieval_probe.jsonl (이미 있는 조각은 건너뛰고 더한다)
  2) 재기:
     .venv/Scripts/python scripts/retrieval_probe.py run            # dev(고치는 용)만
     .venv/Scripts/python scripts/retrieval_probe.py run --split test   # 최종 확인용 (고칠 때 보지 않는다)

질문 하나 = 조각 하나. 모델이 만든 '정답 구절'이 조각 원문에 그대로 있을 때만 남긴다 (지어낸 질문 거르기).
dev/test는 조각 번호로 반씩 나눈다. 고칠 때는 dev만 보고, test는 고친 뒤 확인할 때만 돌린다.
"""
import argparse
import hashlib
import json
import random
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.server import config, db  # noqa: E402

OUT = ROOT / "eval" / "retrieval_probe.jsonl"
SERVER = "http://127.0.0.1:8000"
# 학생이 물을 일이 거의 없는 문서 (예산·결산·정관·회의록·채용·입찰). 측정에서 뺀다
_SKIP_TITLE = re.compile(r"예산|결산|회계|정관|회의록|감사\s*보고|채용|초빙|입찰|용역|규격|공시|투고규정|신청서\.|동의서|서약서")

PROMPT = (
    "다음은 대학교 홈페이지 자료의 한 부분입니다. 이 대학 학생이 이 자료만 보고 답을 알 수 있는 질문을 하나 만드세요.\n"
    "- 질문은 학생이 채팅에 실제로 쓸 법한 짧은 말로 씁니다.\n"
    "- 정답은 자료에 적힌 글자 그대로의 짧은 구절(날짜·기간·금액·장소·전화번호·기관명·숫자 등, 25자 이내)입니다.\n"
    "- 질문만 읽어도 무엇에 대한 것인지 알 수 있게, 자료 제목의 공지·행사·장학금·과목 이름을 질문에 넣습니다.\n"
    "  (나쁜 예: '점검 일시는 언제야?' / 좋은 예: '전산 시스템 점검 언제야?')\n"
    "- 질문에 정답을 쓰지 않습니다.\n"
    "- 학생이 물을 만한 내용이 없으면 '없음'이라고만 씁니다.\n"
    "형식:\n질문: ...\n정답: ...\n\n[자료]\n{doc}"
)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _loose(answer: str, doc: str) -> bool:
    """'2026. 08. 18(화)'와 '2026.08.18'처럼 형식만 다른 경우: 정답의 숫자(앞 0 제외)와 두 글자 이상 낱말이 모두 근거에 있나"""
    toks = re.findall(r"\d+|[가-힣A-Za-z]{2,}", answer)
    have = {t.lstrip("0") or "0" if t.isdigit() else t for t in re.findall(r"\d+|[가-힣A-Za-z]{2,}", doc)}
    return bool(toks) and all((t.lstrip("0") or "0") in have if t.isdigit() else any(t in w for w in have) for t in toks)


def _kind(title: str, url: str) -> str:
    if "(첨부:" in title:
        return "첨부"
    if "housing.u1.ac.kr" in url:
        return "생활관"
    if title.startswith("학사일정:"):
        return "학사일정"
    return "사이트·학과" if ":" in title.split("(")[0] else "공지본문"


def _split(chunk_id: str) -> str:
    return "dev" if int(hashlib.md5(chunk_id.encode()).hexdigest(), 16) % 2 == 0 else "test"


def _post(path: str, body: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Reindex-Token"] = token
    req = urllib.request.Request(SERVER + path, data=json.dumps(body).encode(), headers=headers)
    return json.load(urllib.request.urlopen(req, timeout=300))


def make(n: int, seed: int):
    token = (ROOT / "data" / ".reindex_token").read_text(encoding="utf-8")
    done = {json.loads(l)["chunk_id"] for l in OUT.open(encoding="utf-8")} if OUT.exists() else set()
    with db.connect() as con:
        rows = con.execute("SELECT chunk_id, category, campus, title, content, source_url, posted_at FROM chunk "
                           "WHERE category NOT IN ('Q&A', '통학버스') AND length(content) > 200").fetchall()
    pool = defaultdict(list)
    for r in rows:
        if r["chunk_id"] in done or _SKIP_TITLE.search(r["title"]) or r["title"].startswith("학사일정:"):
            continue
        pool[_kind(r["title"], r["source_url"])].append(r)
    rng = random.Random(seed)
    # 종류마다 고르게 (첨부가 전체의 65%라 그대로 뽑으면 첨부만 재게 된다)
    per = max(1, n // len(pool))
    picked = [r for k in sorted(pool) for r in rng.sample(pool[k], min(per, len(pool[k])))]
    kept = 0
    with OUT.open("a", encoding="utf-8") as fp:
        for i, r in enumerate(picked, 1):
            doc = r["content"][:1500]
            try:
                text = _post("/internal/generate", {"messages": [{"role": "user", "content": PROMPT.format(doc=doc)}],
                                                    "max_new_tokens": 120}, token)["text"]
            except Exception as e:                     # 서버가 바쁘거나 꺼졌으면 그 조각만 건너뛴다
                print(f"[{i}] 실패 {type(e).__name__}")
                continue
            q = re.search(r"질문\s*[:：]\s*(.+)", text)
            a = re.search(r"정답\s*[:：]\s*(.+)", text)
            if not q or not a:
                continue
            q, a = q[1].strip(), a[1].strip().strip("'\"“”‘’.")
            # 정답 구절이 원문에 그대로 있어야 하고, 질문에 정답이 들어 있으면 안 된다
            body = r["content"].split("\n", 1)[-1]          # 첫 줄(게시판·제목·게시일)에만 있는 답은 쓰지 않는다
            if not (2 <= len(_norm(a)) <= 40 and _norm(a) in _norm(body) and _norm(a) not in _norm(q)
                    and 6 <= len(q) <= 90) or re.search(r"년\s*월\s*일|^\W*$", a):   # '2026 년 월 일' 같은 빈 양식
                continue
            item = {"chunk_id": r["chunk_id"], "split": _split(r["chunk_id"]), "kind": _kind(r["title"], r["source_url"]),
                    "category": r["category"], "campus": r["campus"] if r["campus"] in ("아산", "영동") else "아산",
                    "title": r["title"], "question": q, "answer": a}
            fp.write(json.dumps(item, ensure_ascii=False) + "\n")
            fp.flush()
            kept += 1
            print(f"[{i}/{len(picked)}] 남김 {kept} | {q} → {a}")
    print(f"질문 {kept}개 추가 → {OUT}")


def run(split: str, show: int):
    from src.server import index, rag
    items = [json.loads(l) for l in OUT.open(encoding="utf-8")]
    items = [x for x in items if split == "all" or x["split"] == split]
    res = []
    for x in items:
        q = rag._normalize(x["question"])
        qvec = index.embed([q])[0]
        where = rag._campus_filter(x["campus"])
        top = rag._search_hits(q, qvec, where)[:config.CONTEXT_K]
        hit = any(_norm(x["answer"]) in _norm(h["document"]) for h in top)
        loose = hit or any(_loose(x["answer"], h["document"]) for h in top)
        stage = "근거에 있음"
        if not hit:
            raw = index.search("chunks", qvec, 50, where)
            ids = [h["id"] for h in raw]
            if x["chunk_id"] in ids:
                stage = f"검색 {ids.index(x['chunk_id']) + 1}위인데 근거에서 밀림"
            else:
                stage = "검색 50위 밖"
        res.append({**x, "hit": hit, "loose": loose, "stage": stage, "top": [h["meta"]["title"][:50] for h in top]})
    n = len(res)
    print(f"\n[{split}] 정답이 근거 {config.CONTEXT_K}개 안에 든 질문: {sum(r['hit'] for r in res)}/{n}"
          f" ({sum(r['hit'] for r in res) / max(n, 1):.0%})")
    print(f"  (느슨한 기준: 정답의 숫자·낱말이 모두 한 근거에 있음) {sum(r['loose'] for r in res)}/{n}")
    by = defaultdict(list)
    for r in res:
        by[r["kind"]].append(r["hit"])
    for k, v in sorted(by.items()):
        print(f"  {k}: {sum(v)}/{len(v)}")
    miss = [r for r in res if not r["hit"]]
    stages = Counter("밀림" if "밀림" in r["stage"] else r["stage"] for r in miss)
    print("못 넣은 이유:", dict(stages))
    for r in miss[:show]:
        print(f"\n  X [{r['kind']}] {r['question']} → {r['answer']}\n    정답 조각: {r['title'][:60]}\n    {r['stage']} | 근거: {r['top']}")
    out = ROOT / "eval" / "results" / f"retrieval_probe_{split}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n결과 → {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--n", type=int, default=300)
    m.add_argument("--seed", type=int, default=1207)
    r = sub.add_parser("run")
    r.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    r.add_argument("--show", type=int, default=15)
    a = ap.parse_args()
    make(a.n, a.seed) if a.cmd == "make" else run(a.split, a.show)
