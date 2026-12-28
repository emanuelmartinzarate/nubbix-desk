import pytest

from desk.rag.models import DOMAIN_SOURCES
from desk.rag.retrieval import retrieve, rrf_fuse

TODAS = frozenset(DOMAIN_SOURCES.values())


def test_rrf_sums_reciprocal_ranks():
    fused = dict(rrf_fuse([["a", "b"], ["b", "c"]], k=60))
    assert list(fused)[0] == "b"
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused["a"] == pytest.approx(1 / 61) and fused["c"] == pytest.approx(1 / 62)


def test_rrf_ties_are_stable():
    assert [cid for cid, _ in rrf_fuse([["a", "b"], ["b", "a"]], k=60)] == ["a", "b"]


def test_domain_sources_cubren_el_corpus(index):
    assert {c.source for c in index.chunks.values()} == TODAS
    assert DOMAIN_SOURCES == {"HR": "hr_policies.md", "IT": "it_manual.md", "Finance": "finance_processes.md"}


def test_retrieve_returns_top_k_with_both_ranks(index, embedder):
    query = "vacaciones anticipación portal"
    results = retrieve(query, index, embedder, sources=TODAS, top_k=5)
    assert len(results) == 5
    assert all(r.vector_rank is not None for r in results)
    lexical_ids = {cid for cid, _ in index.lexical.search(query)}
    assert results[0].lexical_rank is not None  # el top tiene coincidencia léxica
    assert all((r.lexical_rank is not None) == (r.chunk.chunk_id in lexical_ids) for r in results)
    assert [r.score for r in results] == sorted((r.score for r in results), reverse=True)


def test_hybrid_rescues_exact_term(index, embedder):
    # El embedder falso no reconoce "¿#it-ops?" como palabra conocida; BM25 sí (tokens it, ops).
    sections = [r.chunk.section for r in retrieve("¿#it-ops?", index, embedder, sources=TODAS, top_k=5)]
    assert "Equipos de Trabajo y Hardware" in sections


def test_bm25_zero_scores_get_no_lexical_rank(index, embedder):
    assert index.lexical.search("zzzxq qwrty") == []
    results = retrieve("zzzxq qwrty", index, embedder, sources=TODAS, top_k=5)
    assert len(results) == 5 and all(r.lexical_rank is None for r in results)
    vector_only = index.vector_search(embedder.embed_query("zzzxq qwrty"), 5)
    assert [r.chunk.chunk_id for r in results] == [cid for cid, _ in vector_only]


def test_retrieve_solo_devuelve_fuentes_permitidas(index, embedder):
    hits = retrieve("días de vacaciones", index, embedder, sources=frozenset({"it_manual.md"}), top_k=5)
    assert len(hits) == 5
    assert {h.chunk.source for h in hits} == {"it_manual.md"}


def test_retrieve_posiciones_se_cuentan_dentro_de_lo_permitido(index, embedder):
    # El filtro va antes de RRF: las posiciones no arrastran huecos de los documentos excluidos.
    allowed = frozenset({"it_manual.md"})
    total = sum(c.source in allowed for c in index.chunks.values())
    hits = retrieve("días de vacaciones en el portal", index, embedder, sources=allowed, top_k=total)
    assert sorted(h.vector_rank for h in hits) == list(range(1, total + 1))
    lexical = sorted(h.lexical_rank for h in hits if h.lexical_rank is not None)
    assert lexical == list(range(1, len(lexical) + 1))


def test_retrieve_sin_fuentes_es_error(index, embedder):
    with pytest.raises(ValueError):
        retrieve("x", index, embedder, sources=frozenset())
