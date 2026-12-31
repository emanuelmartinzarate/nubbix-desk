"""Fixtures compartidas: sin red, sin keys y sin leer el .env del usuario."""

import dataclasses
import hashlib
import math
from pathlib import Path

import pytest

from desk.config import Settings, load_settings
from desk.deps import Deps
from desk.rag.corpus import corpus_hash, load_corpus
from desk.rag.index_store import open_index, write_index
from fakes import FakeLLM, FakeTickets
from ingest.chunking import chunk_corpus


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Saca del entorno toda variable que lea Settings, para que manden los defaults."""
    for field in dataclasses.fields(Settings):
        monkeypatch.delenv(field.name.upper(), raising=False)


class FakeEmbedder:
    """Embedder determinístico: bolsa de palabras hasheadas, normalizada. Sin red ni modelo."""

    name = "local"
    dims = 64

    def __init__(self, model: str = "fake-model"):
        self.model = model

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dims
        for word in text.lower().split():
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dims] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


@pytest.fixture
def embedder():
    return FakeEmbedder()


@pytest.fixture
def headers_chunks():
    return chunk_corpus(load_corpus(Path("data/corpus")), load_settings(env_file=None))


@pytest.fixture
def index_dir(tmp_path, headers_chunks, embedder):
    """Índice del corpus real construido con el embedder falso en tmp."""
    path = tmp_path / "index"
    sha = corpus_hash(load_corpus(Path("data/corpus")))
    write_index(headers_chunks, embedder, {"max_chars": 1200}, sha, path)
    return path


_shared_index: list = []


@pytest.fixture
def index(tmp_path_factory, headers_chunks, embedder):
    """El mismo índice para toda la corrida: es de solo lectura y armarlo en cada test es lento.

    No es scope="session" porque se armaría antes de que `clean_env` limpie el entorno.
    """
    if not _shared_index:
        path = tmp_path_factory.mktemp("shared") / "index"
        write_index(headers_chunks, embedder, {"max_chars": 1200}, "sha-test", path)
        _shared_index.append(open_index(path, embedder.model))
    return _shared_index[0]


@pytest.fixture
def settings():
    return load_settings(env_file=None)


@pytest.fixture
def deps_with(settings, index, embedder):
    """Arma las dependencias con un LLM guionado; los keyword args pisan campos de Settings."""

    def make(responses, *, tickets=None, search_embedder=None, **overrides):
        return Deps(
            settings=dataclasses.replace(settings, **overrides), llm=FakeLLM(responses), index=index,
            embedder=search_embedder or embedder, tickets=tickets or FakeTickets(),
        )

    return make
