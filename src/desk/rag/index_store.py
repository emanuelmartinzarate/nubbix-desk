"""Índices persistidos: colección Chroma (vectorial) + BM25 en JSON (léxico) + ficha por colección.

Layout en index_dir:
  chroma/                         PersistentClient de Chroma
  bm25/<collection>.json          índice léxico
  manifests/<collection>.json     ficha: corpus, parámetros, modelo, dimensiones
"""

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import chromadb
from chromadb.errors import NotFoundError

from desk.config import ConfigError, Settings
from desk.rag.corpus import corpus_hash, load_corpus
from desk.rag.embeddings import Embedder
from desk.rag.lexical import LexicalIndex
from desk.rag.models import DOMAIN_SOURCES, Chunk


class IndexNotFoundError(Exception):
    """No existe el índice pedido: hay que correr la ingesta."""


class IndexMismatchError(Exception):
    """El índice no sirve para la configuración o el corpus de ahora, o está incompleto: hay que re-ingestar."""


COLLECTION = "headers__local"  # chunking por encabezados + embedder local
INGEST_COMMAND = "python -m ingest.ingest"


@dataclass(frozen=True)
class Manifest:
    collection: str
    strategy_params: dict
    embedding_model: str
    dims: int
    corpus_sha256: str
    chunk_count: int
    created_at: str
    distance: str = "cosine"


def _client(index_dir: Path):
    return chromadb.PersistentClient(
        path=str(Path(index_dir) / "chroma"), settings=chromadb.Settings(anonymized_telemetry=False)
    )


def _manifest_path(index_dir: Path, collection: str) -> Path:
    return Path(index_dir) / "manifests" / f"{collection}.json"


def _lexical_path(index_dir: Path, collection: str) -> Path:
    return Path(index_dir) / "bm25" / f"{collection}.json"


def strategy_params(settings: Settings) -> dict:
    """Los parámetros del chunking que van en la ficha."""
    return {"max_chars": settings.headers_max_chars}


def _missing_sources(chunks: Iterable[Chunk]) -> str:
    """Los documentos de alguna área que no tienen ningún fragmento, o vacío."""
    return ", ".join(sorted(set(DOMAIN_SOURCES.values()) - {c.source for c in chunks}))


def write_index(
    chunks: list[Chunk], embedder: Embedder, strategy_params: dict, corpus_sha256: str, index_dir: Path,
) -> Manifest:
    if not chunks:
        raise ConfigError("no hay chunks para indexar: revisá CORPUS_DIR (no se encontraron documentos .md)")
    if missing := _missing_sources(chunks):
        raise ConfigError(f"no hay chunks de {missing}: revisá que esté en CORPUS_DIR y no esté vacío")
    name = COLLECTION
    # Se embebe antes de borrar nada: si el embedder falla, el índice anterior queda intacto.
    vectors = embedder.embed_documents([c.text for c in chunks])
    # La ficha se borra primero y se escribe al final: si la ingesta se corta en el medio, el índice no abre.
    path = _manifest_path(index_dir, name)
    path.unlink(missing_ok=True)
    client = _client(index_dir)
    if name in [c.name if hasattr(c, "name") else c for c in client.list_collections()]:
        client.delete_collection(name)  # idempotente: re-ingestar reemplaza
    collection = client.create_collection(name, metadata={"hnsw:space": "cosine"})
    collection.add(
        ids=[c.chunk_id for c in chunks],
        embeddings=vectors,
        documents=[c.text for c in chunks],
        metadatas=[
            {"source": c.source, "section": c.section, "strategy": c.strategy, "chunk_index": c.chunk_index,
             "char_start": c.char_start, "char_end": c.char_end}
            for c in chunks
        ],
    )
    LexicalIndex.build(chunks).save(_lexical_path(index_dir, name))
    manifest = Manifest(
        collection=name, strategy_params=strategy_params,
        embedding_model=embedder.model, dims=len(vectors[0]) if vectors else embedder.dims,
        corpus_sha256=corpus_sha256, chunk_count=len(chunks),
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(manifest), ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


class Index:
    def __init__(self, manifest: Manifest, collection, chunks: dict[str, Chunk], lexical: LexicalIndex):
        self.manifest = manifest
        self.chunks = chunks
        self.lexical = lexical
        self._collection = collection

    def vector_search(self, query_vec: list[float], n: int) -> list[tuple[str, float]]:
        n = min(n, len(self.chunks))
        result = self._collection.query(query_embeddings=[query_vec], n_results=n, include=["distances"])
        return [(cid, 1.0 - float(d)) for cid, d in zip(result["ids"][0], result["distances"][0])]


def open_index(index_dir: Path, embedder_model: str) -> Index:
    name = COLLECTION
    path = _manifest_path(index_dir, name)
    missing = IndexNotFoundError(
        f"no existe el índice {name!r} en {index_dir}, o su ingesta quedó a medias. Construilo con: {INGEST_COMMAND}"
    )
    if not path.exists() or not _lexical_path(index_dir, name).exists():
        raise missing
    manifest = Manifest(**json.loads(path.read_text(encoding="utf-8")))
    if manifest.embedding_model != embedder_model:
        raise IndexMismatchError(
            f"el índice {name!r} se construyó con {manifest.embedding_model!r} y la consulta usa {embedder_model!r}. "
            f"Re-ingestá con: {INGEST_COMMAND}"
        )
    try:
        collection = _client(index_dir).get_collection(name)
    except (NotFoundError, ValueError) as e:  # ficha sin colección: una ingesta anterior quedó a medias
        raise missing from e
    data = collection.get(include=["documents", "metadatas"])
    chunks = {
        cid: Chunk(chunk_id=cid, source=m["source"], section=m["section"], strategy=m["strategy"],
                   chunk_index=m["chunk_index"], char_start=m["char_start"], char_end=m["char_end"], text=doc)
        for cid, doc, m in zip(data["ids"], data["documents"], data["metadatas"])
    }
    if len(chunks) != manifest.chunk_count:
        raise IndexMismatchError(
            f"el índice {name!r} está incompleto: tiene {len(chunks)} fragmentos y su ficha dice "
            f"{manifest.chunk_count}. Re-ingestá con: {INGEST_COMMAND}"
        )
    if absent := _missing_sources(chunks.values()):
        raise IndexMismatchError(f"el índice {name!r} no tiene nada de {absent}. Re-ingestá con: {INGEST_COMMAND}")
    return Index(manifest, collection, chunks, LexicalIndex.load(_lexical_path(index_dir, name)))


def open_current_index(settings: Settings) -> Index:
    """El índice configurado. Lanza IndexMismatchError si no es el de los documentos de ahora.

    Es un error y no un aviso, igual que con otro modelo de embeddings: contestaría con reglas que ya no valen, y
    re-ingestar tarda segundos. Sin documentos en CORPUS_DIR no hay con qué comparar y el índice se usa igual.
    """
    index = open_index(settings.index_dir, settings.local_embedding_model)
    docs = load_corpus(settings.corpus_dir)
    if not docs:
        return index
    if index.manifest.corpus_sha256 != corpus_hash(docs):
        changed = f"los documentos de {settings.corpus_dir} cambiaron"
    elif index.manifest.strategy_params != strategy_params(settings):
        changed = "HEADERS_MAX_CHARS cambió"
    else:
        return index
    raise IndexMismatchError(f"{changed} desde la última ingesta. Re-ingestá con: {INGEST_COMMAND}")
