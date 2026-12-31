"""Merge: integra las respuestas de dos o más especialistas en una sola, con una llamada al LLM."""

import json

from desk.budget import Budget
from desk.deps import Deps
from desk.llm import call_llm
from desk.prompts import load_prompt

PROMPT_VERSION = "merge_v3"


class MergeError(Exception):
    """El modelo devolvió un texto vacío o cortado, que no se puede usar."""


async def merge_parts(
    query: str, parts: dict[str, str], ticket_facts: list[dict], cut: list[str], deps: Deps, budget: Budget
) -> str:
    """Una respuesta con lo que dicen las partes (dominio → texto).

    `ticket_facts`: lo que pasó con cada alta, según el estado y no según lo que escribió un modelo.
    `cut`: las áreas que no llegaron a contestar. De esas avisa el código; de lo que nadie contestó, el merge.

    BudgetExceeded y los errores del LLM se propagan: los maneja el grafo.
    """
    # En JSON, ningún texto puede hacerse pasar por otra parte ni por una instrucción.
    content = {
        "consulta": query, "partes": [{"area": d, "texto": t} for d, t in parts.items()],
        "hechos_tickets": ticket_facts, "areas_cortadas": cut,
    }
    response = await call_llm(
        deps.llm, budget, deps.settings, model=deps.settings.merge_model,
        system=load_prompt(PROMPT_VERSION).system,
        messages=[{"role": "user", "content": json.dumps(content, ensure_ascii=False)}], tracer=deps.tracer,
    )
    answer = response.text.strip()
    if response.truncated or not answer:
        raise MergeError("el merge devolvió un texto cortado" if answer else "el merge no devolvió texto")
    return answer


def join_parts(parts: dict[str, str]) -> str:
    """El reemplazo sin LLM: las partes tal cual, cada una bajo el nombre de su área."""
    return "\n\n".join([
        "No pude integrar las respuestas en una sola, así que van por separado.",
        *(f"{domain}:\n{answer}" for domain, answer in parts.items()),
    ])
