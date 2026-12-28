"""Tipos de datos compartidos entre ingesta y consulta."""

from dataclasses import dataclass

# Qué documento puede leer cada especialista.
DOMAIN_SOURCES: dict[str, str] = {
    "HR": "hr_policies.md",
    "IT": "it_manual.md",
    "Finance": "finance_processes.md",
}


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # "<archivo>_<n>", n correlativo por documento
    source: str
    section: str
    strategy: str
    chunk_index: int
    char_start: int  # offsets sobre el texto original del documento
    char_end: int
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: Chunk
    score: float  # score RRF (no está en escala 0-1)
    vector_rank: int | None  # posición 1-based en el ranking vectorial, ya filtrado por fuente
    lexical_rank: int | None  # posición 1-based en el ranking BM25 filtrado (None si no comparte términos)
