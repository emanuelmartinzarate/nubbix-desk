from pathlib import Path

import pytest

from desk.config import load_settings
from desk.rag.corpus import Document, load_corpus
from ingest.chunking import chunk_corpus, chunk_headers

CORPUS = Path("data/corpus")


@pytest.fixture(scope="module")
def docs():
    return load_corpus(CORPUS)


def _doc(docs, source):
    return next(d for d in docs if d.source == source)


def test_headers_one_chunk_per_section(docs):
    chunks = [c for d in docs for c in chunk_headers(d)]
    assert len(chunks) == 18
    hr = chunk_headers(_doc(docs, "hr_policies.md"))
    assert [c.chunk_id for c in hr] == [f"hr_policies.md_{i}" for i in range(6)]
    assert hr[0].text.startswith("# Políticas de Recursos Humanos - Nubbix\n## Licencias y Vacaciones\n")
    assert hr[0].section == "Licencias y Vacaciones"
    assert all(c.strategy == "headers" and not c.section.startswith("#") for c in chunks)


def test_headers_body_offsets_point_to_original_text(docs):
    doc = _doc(docs, "it_manual.md")
    for c in chunk_headers(doc):
        body = doc.text[c.char_start:c.char_end].strip()
        assert body and c.text.endswith(body)


def test_headers_splits_only_above_max():
    lines = "\n".join(f"Regla número {i}: " + "texto " * 15 for i in range(25))
    doc = Document("x.md", "Doc X", f"# Doc X\n\n## Larga\n{lines}\n\n## Corta\nUna línea.\n")
    chunks = chunk_headers(doc, max_chars=1200)
    larga = [c for c in chunks if c.section == "Larga"]
    assert len(larga) > 1
    assert all(c.text.startswith("# Doc X\n## Larga\n") for c in larga)
    assert all(len(c.text) <= 1200 for c in larga)
    assert [c.section for c in chunks].count("Corta") == 1


def test_chunk_ids_unique_and_numbered_per_document(docs):
    chunks = chunk_corpus(docs, load_settings(env_file=None))
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids)) == 18
    for d in docs:
        own = [c for c in chunks if c.source == d.source]
        assert [c.chunk_id for c in own] == [f"{d.source}_{i}" for i in range(len(own))]
        assert [c.chunk_index for c in own] == list(range(len(own)))


def test_headers_keeps_preamble_before_first_section():
    doc = Document(source="x.md", title="Doc", text="# Doc\nIntro con un dato clave.\n\n## A\nCuerpo A.\n")
    chunks = chunk_headers(doc)
    assert [c.section for c in chunks] == ["Doc", "A"]
    assert "Intro con un dato clave." in chunks[0].text and chunks[0].chunk_id == "x.md_0"


def test_headers_document_without_sections_is_one_chunk():
    doc = Document(source="y.md", title="Doc", text="# Doc\nTexto sin secciones.\n### Sub\nMás texto.\n")
    chunks = chunk_headers(doc)
    assert len(chunks) == 1 and "Más texto." in chunks[0].text
