import numpy as np
import pytest

from desk.config import load_settings
from desk.rag.embeddings import LocalEmbedder, get_embedder


class FakeBackend:
    def __init__(self):
        self.seen = []

    def embed(self, texts):
        self.seen.extend(texts)
        return [np.array([3.0, 4.0]) for _ in texts]


def test_local_applies_e5_prefixes_and_normalizes():
    backend = FakeBackend()
    emb = LocalEmbedder("intfloat/multilingual-e5-small", backend=backend)
    docs = emb.embed_documents(["uno", "dos"])
    q = emb.embed_query("tres")
    assert backend.seen == ["passage: uno", "passage: dos", "query: tres"]
    assert docs[0] == pytest.approx([0.6, 0.8]) and q == pytest.approx([0.6, 0.8])
    assert emb.name == "local"


@pytest.fixture(scope="module")
def local():
    return get_embedder(load_settings(env_file=None))


@pytest.mark.slow
def test_local_embedder_dims_and_determinism(local):
    a = local.embed_query("vacaciones")
    assert len(a) == local.dims == 384 and a == local.embed_query("vacaciones")


@pytest.mark.slow
def test_local_similarity_sanity(local):
    q = np.array(local.embed_query("plata por mes para internet en casa"))
    good, bad = (np.array(v) for v in local.embed_documents(
        ["El estipendio mensual para conectividad e insumos de Home Office", "Los backups se ejecutan cada 6 horas"]
    ))
    assert q @ good > q @ bad
