"""Memoria: convierte una pregunta que sigue una charla en una que se entiende sola.

Corre solo al continuar una conversación, antes del router. El resto del grafo recibe la pregunta completa y no
se entera de la charla: así no cambia nada en las consultas sueltas.
"""

import json

from desk.budget import Budget
from desk.deps import Deps
from desk.llm import call_llm
from desk.mcp_client import clean_text
from desk.prompts import load_prompt

PROMPT_VERSION = "rewrite_v1"

_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}


class RewriteError(Exception):
    """El modelo no devolvió una pregunta que se pueda usar."""


async def rewrite(query: str, turns: list[dict], deps: Deps, budget: Budget) -> str:
    """La consulta completa. `turns`: los turnos anteriores, del más viejo al más nuevo.

    BudgetExceeded y los errores del LLM se propagan: los maneja el grafo. Si la salida no sirve no se sigue con la
    consulta original: sin la charla se entendería otra cosa.
    """
    content = {"turnos_anteriores": turns, "consulta_nueva": query}
    response = await call_llm(
        deps.llm, budget, deps.settings, model=deps.settings.router_model,
        system=load_prompt(PROMPT_VERSION).system,
        messages=[{"role": "user", "content": json.dumps(content, ensure_ascii=False)}],
        json_schema=_SCHEMA, tracer=deps.tracer,
    )
    if response.truncated:
        raise RewriteError("la pregunta completa quedó cortada")
    try:
        full = json.loads(response.text)["query"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise RewriteError("la salida no tiene la pregunta completa") from None
    if not isinstance(full, str) or not full.strip():
        raise RewriteError("la pregunta completa no es un texto")
    return clean_text(full.strip())
