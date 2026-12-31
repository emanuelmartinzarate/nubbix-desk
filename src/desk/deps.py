"""Dependencias que necesita una consulta: se arman una vez y se comparten."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from desk.config import ConfigError, Settings
from desk.llm import AnthropicClient, LLMClient
from desk.mcp_client import TicketClient
from desk.rag.embeddings import Embedder, get_embedder
from desk.rag.index_store import Index, open_index
from desk.tracing import NO_TRACES, Tracer, make_tracer


@dataclass
class Deps:
    settings: Settings
    llm: LLMClient
    index: Index
    embedder: Embedder
    tickets: TicketClient
    tracer: Tracer = NO_TRACES


@asynccontextmanager
async def open_deps(settings: Settings, tickets_db: Path | None = None) -> AsyncIterator[Deps]:
    """Valida la clave y el índice antes de cargar el modelo y lanzar el server de tickets.

    Quien llama tiene que cerrar con `deps.tracer.flush()`, después de mostrar el resultado.
    """
    if not settings.anthropic_api_key:
        raise ConfigError("falta ANTHROPIC_API_KEY (definila en .env)")
    index = open_index(settings.index_dir, settings.local_embedding_model)
    llm = AnthropicClient(settings.anthropic_api_key)
    embedder = get_embedder(settings)
    tracer = make_tracer(settings)
    async with TicketClient(tickets_db or settings.tickets_db) as tickets:
        yield Deps(
            settings=settings, llm=llm, index=index, embedder=embedder, tickets=tickets, tracer=tracer
        )
