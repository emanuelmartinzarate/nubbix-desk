import dataclasses
import json
import shutil
from pathlib import Path

import chromadb
import chromadb.api.client
import pytest

from desk.config import ConfigError
from desk.rag import index_store
from desk.rag.corpus import corpus_hash, load_corpus
from desk.rag.index_store import (
    IndexMismatchError,
    IndexNotFoundError,
    _client,
    open_current_index,
    open_index,
    write_index,
)
from desk.rag.lexical import LexicalIndex
from desk.rag.models import DOMAIN_SOURCES


CORPUS = Path("data/corpus")


def test_write_and_open_roundtrip(index, embedder, headers_chunks):
    assert len(index.chunks) == len(headers_chunks) == 18
    original = headers_chunks[3]
    assert index.chunks[original.chunk_id] == original
    hits = index.vector_search(embedder.embed_query("vacaciones portal de People"), 5)
    assert len(hits) == 5 and all(cid in index.chunks for cid, _ in hits)
    assert hits[0][1] >= hits[-1][1]
    assert index.lexical.search("vacaciones")[0][0] in index.chunks


def test_reingest_replaces_collection(index_dir, embedder, headers_chunks):
    first = [c for c in headers_chunks if c.chunk_index == 0]  # uno por documento
    write_index(first, embedder, {}, "sha2", index_dir)
    index = open_index(index_dir, embedder.model)
    assert len(index.chunks) == 3 and index.manifest.chunk_count == 3
    assert len(index.vector_search(embedder.embed_query("x"), 18)) == 3


def test_open_missing_index_raises_not_found_with_command(tmp_path):
    with pytest.raises(IndexNotFoundError, match=r"Construilo con: python -m ingest\.ingest$"):
        open_index(tmp_path / "nada", "m")


def test_open_with_other_model_raises_mismatch(index_dir):
    with pytest.raises(IndexMismatchError, match=r"fake-model.*python -m ingest\.ingest$"):
        open_index(index_dir, "otro-modelo")


def test_manifest_records_params_and_hash(index_dir):
    data = json.loads((index_dir / "manifests" / "headers__local.json").read_text(encoding="utf-8"))
    assert data["strategy_params"] == {"max_chars": 1200} and data["corpus_sha256"] == corpus_hash(load_corpus(CORPUS))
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


@pytest.mark.parametrize("step", ["borrar", "vectores", "lexico"])
def test_una_reingesta_cortada_no_deja_un_indice_que_abre(step, index_dir, embedder, headers_chunks, monkeypatch):
    """Muera donde muera después de empezar a reemplazar, hay que volver a ingestar."""
    class Killed(BaseException):
        pass

    def killed(*_args, **_kwargs):
        raise Killed

    target, name = {
        "borrar": (chromadb.api.client.Client, "delete_collection"),
        "vectores": (chromadb.Collection, "add"),
        "lexico": (LexicalIndex, "save"),
    }[step]
    with monkeypatch.context() as patch:
        patch.setattr(target, name, killed)
        with pytest.raises(Killed):
            write_index(headers_chunks, embedder, {}, "sha", index_dir)
    with pytest.raises(IndexNotFoundError, match=r"python -m ingest\.ingest$"):
        open_index(index_dir, embedder.model)
    write_index(headers_chunks, embedder, {}, "sha", index_dir)
    assert len(open_index(index_dir, embedder.model).chunks) == 18


def test_una_coleccion_con_fragmentos_de_menos_no_abre(index_dir, embedder, headers_chunks):
    _client(index_dir).get_collection("headers__local").delete(ids=[headers_chunks[0].chunk_id])
    with pytest.raises(IndexMismatchError, match=r"incompleto: tiene 17 .* 18.*python -m ingest\.ingest$"):
        open_index(index_dir, embedder.model)


def test_no_se_indexa_sin_el_documento_de_un_area(index_dir, embedder, headers_chunks):
    partial = [c for c in headers_chunks if c.source != DOMAIN_SOURCES["IT"]]
    with pytest.raises(ConfigError, match=r"it_manual\.md.*CORPUS_DIR"):
        write_index(partial, embedder, {}, "sha", index_dir)
    assert len(open_index(index_dir, embedder.model).chunks) == 18  # el anterior sigue


def test_un_indice_viejo_sin_el_documento_de_un_area_no_abre(index_dir, embedder, headers_chunks, monkeypatch):
    partial = [c for c in headers_chunks if c.source != DOMAIN_SOURCES["IT"]]
    with monkeypatch.context() as patch:
        patch.setattr(index_store, "DOMAIN_SOURCES", {})  # como lo dejaba la versión anterior
        write_index(partial, embedder, {}, "sha", index_dir)
    with pytest.raises(IndexMismatchError, match=r"it_manual\.md.*python -m ingest\.ingest$"):
        open_index(index_dir, embedder.model)


# El índice contra el corpus y la configuración de ahora.


@pytest.fixture
def current(settings, index_dir, embedder, tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(CORPUS, corpus)
    return dataclasses.replace(
        settings, index_dir=index_dir, corpus_dir=corpus, local_embedding_model=embedder.model
    )


def test_el_indice_al_dia_abre(current):
    assert len(open_current_index(current).chunks) == 18


@pytest.mark.parametrize("change", ["editado", "agregado", "borrado"])
def test_si_cambio_el_corpus_hay_que_reingestar(change, current):
    manual = current.corpus_dir / "it_manual.md"
    if change == "editado":
        manual.write_text(manual.read_text(encoding="utf-8") + "\nNuevo.", encoding="utf-8")
    elif change == "agregado":
        (current.corpus_dir / "otro.md").write_text("# Otro\nTexto", encoding="utf-8")
    else:
        manual.unlink()
    with pytest.raises(IndexMismatchError, match=r"documentos.*python -m ingest\.ingest$"):
        open_current_index(current)


def test_si_cambio_el_corte_de_secciones_hay_que_reingestar(current):
    with pytest.raises(IndexMismatchError, match=r"HEADERS_MAX_CHARS.*python -m ingest\.ingest$"):
        open_current_index(dataclasses.replace(current, headers_max_chars=500))


def test_sin_la_carpeta_del_corpus_el_indice_abre_igual(current):
    shutil.rmtree(current.corpus_dir)
    assert len(open_current_index(current).chunks) == 18
