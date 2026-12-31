import json
import shutil

import pytest

from desk.config import load_settings
from ingest import ingest
from tests.conftest import FakeEmbedder


@pytest.fixture(autouse=True)
def aislado(monkeypatch):
    """main() no lee el .env del usuario ni carga el modelo real."""
    monkeypatch.setattr(ingest, "load_settings", lambda: load_settings(env_file=None))
    monkeypatch.setattr(ingest, "get_embedder", lambda settings: FakeEmbedder())


def test_ingest_cli_builds_index(tmp_path, capsys):
    assert ingest.main(["--index-dir", str(tmp_path)]) == 0
    manifest = json.loads((tmp_path / "manifests" / "headers__local.json").read_text(encoding="utf-8"))
    assert manifest["chunk_count"] == 18 and manifest["strategy_params"] == {"max_chars": 1200}
    assert (tmp_path / "bm25" / "headers__local.json").exists()
    assert "18 chunks indexados" in capsys.readouterr().out


def test_ingest_empty_corpus_exit_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CORPUS_DIR", str(tmp_path / "vacio"))
    assert ingest.main(["--index-dir", str(tmp_path / "idx")]) == 2
    assert "corpus" in capsys.readouterr().err.lower()


def test_ingest_embedding_failure_exit_1(tmp_path, monkeypatch, capsys):
    class Boom(FakeEmbedder):
        def embed_documents(self, texts):
            raise RuntimeError("red caída")

    monkeypatch.setattr(ingest, "get_embedder", lambda settings: Boom())
    assert ingest.main(["--index-dir", str(tmp_path)]) == 1
    assert "red caída" in capsys.readouterr().err


def test_ingest_sin_el_documento_de_un_area_falla(tmp_path, monkeypatch, capsys):
    corpus = tmp_path / "corpus"
    shutil.copytree("data/corpus", corpus)
    (corpus / "finance_processes.md").write_text("", encoding="utf-8")
    monkeypatch.setenv("CORPUS_DIR", str(corpus))
    assert ingest.main(["--index-dir", str(tmp_path / "idx")]) == 2
    err = capsys.readouterr().err
    assert "finance_processes.md" in err and "it_manual.md" not in err
    assert not (tmp_path / "idx").exists()
