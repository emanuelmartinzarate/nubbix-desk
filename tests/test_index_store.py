import json

import pytest

from desk.config import ConfigError
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError, _client, open_index, write_index


def test_write_and_open_roundtrip(index, embedder, headers_chunks):
    assert len(index.chunks) == len(headers_chunks) == 18
    original = headers_chunks[3]
    assert index.chunks[original.chunk_id] == original
    hits = index.vector_search(embedder.embed_query("vacaciones portal de People"), 5)
    assert len(hits) == 5 and all(cid in index.chunks for cid, _ in hits)
    assert hits[0][1] >= hits[-1][1]
    assert index.lexical.search("vacaciones")[0][0] in index.chunks


def test_reingest_replaces_collection(index_dir, embedder, headers_chunks):
    write_index(headers_chunks[:5], embedder, {}, "sha2", index_dir)
    index = open_index(index_dir, embedder.model)
    assert len(index.chunks) == 5 and index.manifest.chunk_count == 5
    assert len(index.vector_search(embedder.embed_query("x"), 18)) == 5


def test_open_missing_index_raises_not_found_with_command(tmp_path):
    with pytest.raises(IndexNotFoundError, match=r"Construilo con: python -m ingest\.ingest$"):
        open_index(tmp_path / "nada", "m")


def test_open_with_other_model_raises_mismatch(index_dir):
    with pytest.raises(IndexMismatchError, match=r"fake-model.*python -m ingest\.ingest$"):
        open_index(index_dir, "otro-modelo")


def test_manifest_records_params_and_hash(index_dir):
    data = json.loads((index_dir / "manifests" / "headers__local.json").read_text(encoding="utf-8"))
    assert data["strategy_params"] == {"max_chars": 1200} and data["corpus_sha256"] == "sha-test"
    assert data["embedding_model"] == "fake-model" and data["dims"] == 64 and data["distance"] == "cosine"
    assert data["chunk_count"] == 18 and data["created_at"]


def test_failed_reingest_keeps_previous_index(index_dir, embedder, headers_chunks):
    class Boom(type(embedder)):
        def embed_documents(self, texts):
            raise RuntimeError("embedding caído")

    with pytest.raises(RuntimeError):
        write_index(headers_chunks, Boom(), {}, "sha", index_dir)
    assert len(open_index(index_dir, embedder.model).chunks) == 18


def test_missing_collection_is_index_not_found(index_dir, embedder):
    _client(index_dir).delete_collection("headers__local")
    with pytest.raises(IndexNotFoundError, match="python -m ingest.ingest"):
        open_index(index_dir, embedder.model)


def test_empty_chunks_refused_before_touching_index(index_dir, embedder):
    with pytest.raises(ConfigError):
        write_index([], embedder, {}, "sha", index_dir)
    assert len(open_index(index_dir, embedder.model).chunks) == 18
