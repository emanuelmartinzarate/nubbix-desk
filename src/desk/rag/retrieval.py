"""Búsqueda híbrida (vectorial + BM25) con Reciprocal Rank Fusion."""

from desk.rag.embeddings import Embedder
from desk.rag.index_store import Index
from desk.rag.models import RetrievedChunk


def rrf_fuse(rankings: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    """score(d) = Σ 1 / (k + posición de d en cada ranking). Empates: orden de primera aparición."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + position)
    return sorted(scores.items(), key=lambda item: -item[1])


def retrieve(
    query: str, index: Index, embedder: Embedder, sources: frozenset[str], top_k: int = 5, rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """Los top_k chunks de los documentos en `sources`. El permiso lo fija quien llama, no el modelo."""
    if not sources:
        raise ValueError("sources vacío: hay que indicar al menos un documento permitido")
    # Cada búsqueda rankea la colección completa (el corpus es chico). El filtro va sobre ambos rankings
    # antes de fusionar: filtrar después del top_k devolvería menos resultados de los pedidos.
    def allowed(ranking: list[tuple[str, float]]) -> list[str]:
        return [cid for cid, _ in ranking if index.chunks[cid].source in sources]

    vector = allowed(index.vector_search(embedder.embed_query(query), len(index.chunks)))
    lexical = allowed(index.lexical.search(query))
    v_rank = {cid: i for i, cid in enumerate(vector, start=1)}
    l_rank = {cid: i for i, cid in enumerate(lexical, start=1)}
    return [
        RetrievedChunk(
            chunk=index.chunks[cid], score=round(score, 6),
            vector_rank=v_rank.get(cid), lexical_rank=l_rank.get(cid),
        )
        for cid, score in rrf_fuse([vector, lexical], k=rrf_k)[:top_k]
    ]
