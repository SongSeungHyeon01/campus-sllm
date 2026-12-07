"""리랭커 시험: 검색 측정(dev/test) 질문으로, 지금 방식과 리랭커 방식의 '정답이 근거 3개 안에 드는 비율'을 비교한다.
사용: .venv/Scripts/python scripts/rerank_probe.py dev 20   (split, B 방식 후보 수)
CPU에서 돌린다 (서버가 GPU를 거의 다 쓰고 있어 같이 올리면 서버가 메모리 부족으로 실패할 수 있음)."""
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from retrieval_probe import _loose, _norm  # noqa: E402
from src.server import config, index, rag  # noqa: E402
from sentence_transformers import CrossEncoder  # noqa: E402

split = sys.argv[1] if len(sys.argv) > 1 else "dev"
POOL = int(sys.argv[2]) if len(sys.argv) > 2 else 20
items = [json.loads(l) for l in (ROOT / "eval" / "retrieval_probe.jsonl").open(encoding="utf-8")]
items = [x for x in items if x["split"] == split]
ce = CrossEncoder(str(ROOT / "data" / "models" / "bge-reranker-v2-m3"), max_length=512, device="cpu")
K = config.CONTEXT_K


def doc_key(h):
    return re.sub(r"^[^:]{2,12}:\s*", "", h["meta"].get("title", "")).split(" (첨부")[0]


def pick(hits):
    """같은 문서 최대 2조각 규칙을 지키며 앞에서 K개"""
    seen, out = Counter(), []
    for h in hits:
        if seen[doc_key(h)] >= 2:
            continue
        seen[doc_key(h)] += 1
        out.append(h)
        if len(out) == K:
            break
    return out


def rerank(q, hits):
    if not hits:
        return hits
    scores = ce.predict([(q, h["document"][:1500]) for h in hits], batch_size=16)
    return [h for _, h in sorted(zip(scores, hits), key=lambda x: -x[0])]


res = {"now": [], "A": [], "B": []}
t_a = t_b = 0.0
for n, x in enumerate(items, 1):
    q = rag._normalize(x["question"])
    qvec = index.embed([q])[0]
    where = rag._campus_filter(x["campus"])
    base = rag._search_hits(q, qvec, where)
    raw = [h for h in index.search("chunks", qvec, POOL, where) if h["score"] >= config.MIN_SCORE]
    pool = base + [h for h in raw if h["id"] not in {b["id"] for b in base}]
    t0 = time.perf_counter(); a = pick(rerank(q, base)); t_a += time.perf_counter() - t0
    t0 = time.perf_counter(); b = pick(rerank(q, pool)); t_b += time.perf_counter() - t0
    for name, top in (("now", base[:K]), ("A", a), ("B", b)):
        strict = any(_norm(x["answer"]) in _norm(h["document"]) for h in top)
        loose = strict or any(_loose(x["answer"], h["document"]) for h in top)
        res[name].append((strict, loose, x["kind"], x["question"]))
    if n % 20 == 0:
        print(f"{n}/{len(items)}", flush=True)

print(f"\n[{split}] {len(items)}문항, 후보 B는 검색 {POOL}개까지")
for name, label in (("now", "지금 방식"), ("A", "A: 지금 후보만 리랭크"), ("B", f"B: 상위 {POOL}개 리랭크")):
    r = res[name]
    print(f"  {label}: 엄격 {sum(s for s, *_ in r)}/{len(r)}, 느슨 {sum(l for _, l, *_ in r)}/{len(r)}")
print(f"  리랭크 시간(CPU, 질문당 평균): A {t_a / len(items):.2f}초, B {t_b / len(items):.2f}초")
# 지금 방식과 B가 갈린 질문
won = [r[3] for r, s in zip(res["B"], res["now"]) if r[0] and not s[0]]
lost = [r[3] for r, s in zip(res["B"], res["now"]) if s[0] and not r[0]]
print(f"  B가 새로 맞힌 {len(won)}개, B가 놓친 {len(lost)}개")
for q in lost[:10]:
    print("    놓침:", q)
