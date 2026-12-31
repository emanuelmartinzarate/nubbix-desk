"""Ingesta de punta a punta: corpus -> chunks -> embeddings -> Chroma + BM25 + ficha.

Uso:
    python -m ingest.ingest
"""

import argparse
import sys
from pathlib import Path

from desk.config import ConfigError, load_settings
from desk.rag.corpus import corpus_hash, load_corpus
from desk.rag.embeddings import get_embedder
from desk.rag.index_store import strategy_params, write_index
from ingest.chunking import chunk_corpus


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Construye el índice de Nubbix Desk.")
    parser.add_argument("--index-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        index_dir = args.index_dir or settings.index_dir
        embedder = get_embedder(settings)
        docs = load_corpus(settings.corpus_dir)
        chunks = chunk_corpus(docs, settings)
        manifest = write_index(
            chunks, embedder, strategy_params(settings), corpus_hash(docs), index_dir
        )
    except ConfigError as e:
        print(f"error de configuración: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        # Si falló el embedder, el índice anterior queda intacto. Si falló después, ya no está y hay que repetir.
        print(f"error durante la ingesta: {e}", file=sys.stderr)
        return 1
    print(
        f"{manifest.chunk_count} chunks indexados en la colección {manifest.collection} "
        f"({manifest.embedding_model}, {manifest.dims} dims). Ficha: {index_dir}/manifests/{manifest.collection}.json"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
