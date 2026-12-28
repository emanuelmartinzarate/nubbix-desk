"""Configuración de Nubbix Desk, cargada desde .env y variables de entorno."""

import math
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(Exception):
    """Configuración inválida o incompleta (variable faltante o mal formada)."""


@dataclass(frozen=True)
class Settings:
    # RAG
    local_embedding_model: str
    headers_max_chars: int
    top_k: int
    rrf_k: int
    corpus_dir: Path
    index_dir: Path
    # Modelos y llamadas al LLM
    anthropic_api_key: str | None
    openai_api_key: str | None
    router_model: str
    specialist_model: str
    merge_model: str
    judge_model: str
    max_tokens: int
    api_max_retries: int
    request_timeout_s: float
    # Límites por consulta
    max_steps: int
    max_cost_usd: float
    max_seconds: float
    max_query_chars: int
    # Persistencia
    tickets_db: Path
    checkpoints_db: Path
    # Trazas
    langfuse_public_key: str | None
    langfuse_secret_key: str | None
    langfuse_host: str
    # Evals
    eval_max_cost_usd: float
    eval_concurrency: int


def _str(name: str, default: str | None) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or default


def _num(name: str, default, cast, allow_zero: bool = False):
    """Número finito y positivo (o cero, si `allow_zero`)."""
    raw = _str(name, None)
    if raw is None:
        return default
    try:
        value = cast(raw)
    except ValueError as e:
        raise ConfigError(f"{name} debe ser numérico, se recibió {raw!r}") from e
    # nan no es comparable y dejaría sin efecto los límites de gasto y tiempo.
    in_range = value >= 0 if allow_zero else value > 0
    if not in_range or value == math.inf:
        bound = "mayor o igual a 0" if allow_zero else "mayor que 0"
        raise ConfigError(f"{name} debe ser un número finito {bound}, se recibió {raw!r}")
    return value


def load_settings(env_file: str | None = ".env") -> Settings:
    if env_file:
        load_dotenv(env_file, override=False)
    specialist_model = _str("SPECIALIST_MODEL", "claude-haiku-5-5")
    return Settings(
        local_embedding_model=_str("LOCAL_EMBEDDING_MODEL", "intfloat/multilingual-e5-small"),
        headers_max_chars=_num("HEADERS_MAX_CHARS", 1200, int),
        top_k=_num("TOP_K", 5, int),
        rrf_k=_num("RRF_K", 60, int),
        corpus_dir=Path(_str("CORPUS_DIR", "data/corpus")),
        index_dir=Path(_str("INDEX_DIR", "data/index")),
        anthropic_api_key=_str("ANTHROPIC_API_KEY", None),
        openai_api_key=_str("OPENAI_API_KEY", None),
        router_model=_str("ROUTER_MODEL", "claude-haiku-5-5"),
        specialist_model=specialist_model,
        merge_model=_str("MERGE_MODEL", specialist_model),
        judge_model=_str("JUDGE_MODEL", "gpt-6-luna"),
        max_tokens=_num("MAX_TOKENS", 800, int),
        api_max_retries=_num("API_MAX_RETRIES", 3, int, allow_zero=True),
        request_timeout_s=_num("REQUEST_TIMEOUT_S", 30.0, float),
        max_steps=_num("MAX_STEPS", 12, int),
        max_cost_usd=_num("MAX_COST_USD", 0.02, float),
        max_seconds=_num("MAX_SECONDS", 60.0, float),
        max_query_chars=_num("MAX_QUERY_CHARS", 2000, int),
        tickets_db=Path(_str("TICKETS_DB", "data/tickets.db")),
        checkpoints_db=Path(_str("CHECKPOINTS_DB", "data/checkpoints.db")),
        langfuse_public_key=_str("LANGFUSE_PUBLIC_KEY", None),
        langfuse_secret_key=_str("LANGFUSE_SECRET_KEY", None),
        langfuse_host=_str("LANGFUSE_HOST", "http://localhost:3000"),
        eval_max_cost_usd=_num("EVAL_MAX_COST_USD", 1.0, float),
        eval_concurrency=_num("EVAL_CONCURRENCY", 4, int),
    )
