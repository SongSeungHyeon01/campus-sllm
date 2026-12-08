"""임베딩(KURE-v1)과 벡터 DB(Chroma). 컬렉션 3개: 청크, FAQ, 답변 대기 질문."""
from functools import lru_cache

import chromadb
from sentence_transformers import SentenceTransformer

from . import config


@lru_cache(maxsize=1)
def embedder() -> SentenceTransformer:
    if _cuda() and config.EMBED_DEVICE != "cpu":    # cpu: 큰 sLLM을 bf16으로 시험할 때 GPU 자리 확보
        import torch
        # fp16으로 올려 VRAM을 아낀다 (sLLM과 같은 8GB GPU를 나눠 씀)
        return SentenceTransformer(config.EMBED_MODEL, device="cuda", model_kwargs={"dtype": torch.float16})
    return SentenceTransformer(config.EMBED_MODEL, device="cpu")


def _cuda() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except ImportError:
        return False


def embed(texts: list[str]) -> list[list[float]]:
    return embedder().encode(texts, normalize_embeddings=True, batch_size=16).tolist()


@lru_cache(maxsize=1)
def _client():
    config.CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(config.CHROMA_DIR))


# HNSW 검색 폭. Chroma 기본값 100에서는 가장 가까운 조각을 통째로 놓치는 질문이 있었다.
# 12/08: '다문화가족 프로젝트 귀화과정 교육은 몇 년 만에 합격했어?'에 유사도 0.778인 기사 조각이 결과 100개 안에도 없었다.
# 질문 409개(검색 측정 + 평가셋)를 정확한 계산과 비교: 100 → 재현율 0.976(못 찾은 질문 2개), 200 → 0.993, 400 → 0.995(0개)
EF_SEARCH = 400
_tuned: set[str] = set()


def collection(name: str):
    """name: chunks / faq / pending. 코사인 유사도 사용."""
    col = _client().get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
    if name not in _tuned:
        if (col.configuration_json.get("hnsw") or {}).get("ef_search", 0) < EF_SEARCH:
            col.modify(configuration={"hnsw": {"ef_search": EF_SEARCH}})
            col = _client().get_collection(name)
        _tuned.add(name)
    return col


def search(name: str, query_vec: list[float], k: int, where: dict | None = None,
           contains: str | None = None) -> list[dict]:
    col = collection(name)
    if col.count() == 0:
        return []
    res = col.query(query_embeddings=[query_vec], n_results=min(k, col.count()), where=where,
                    where_document={"$contains": contains} if contains else None)
    hits = []
    for i, doc_id in enumerate(res["ids"][0]):
        hits.append({"id": doc_id, "score": 1 - res["distances"][0][i],
                     "document": res["documents"][0][i], "meta": res["metadatas"][0][i]})
    return hits
