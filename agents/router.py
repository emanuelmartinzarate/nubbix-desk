"""Router: decide qué especialistas necesita una consulta. No la responde ni usa herramientas.

El modelo devuelve JSON con un esquema, y el código lo valida igual: un dominio inválido nunca llega al
grafo. Si la salida no sirve se reintenta una sola vez.
"""

import json

from desk.budget import Budget
from desk.deps import Deps
from desk.llm import LLMResponse, call_llm
from desk.prompts import load_prompt
from desk.rag.models import DOMAIN_SOURCES

PROMPT_VERSION = "router_v3"
DOMAINS = tuple(DOMAIN_SOURCES)  # ("HR", "IT", "Finance"): el orden en el que sale la ruta

_SCHEMA = {
    "type": "object",
    "properties": {"domains": {"type": "array", "items": {"type": "string", "enum": list(DOMAINS)}}},
    "required": ["domains"],
    "additionalProperties": False,
}
_VALID_FORMAT = (
    'Respondé solo con un JSON con la forma {"domains": [...]}. La lista lleva únicamente los dominios '
    f'que hagan falta, con los valores permitidos {", ".join(json.dumps(d) for d in DOMAINS)}, y va vacía '
    'si ninguno puede ayudar.'
)


class RouterError(Exception):
    """La salida del router siguió siendo inválida después del reintento."""


def _parse(response: LLMResponse) -> list[str]:
    """Los dominios de la respuesta, sin repetidos y en orden. ValueError dice qué está mal."""
    if response.truncated:
        raise ValueError("la respuesta quedó cortada por largo")
    try:
        data = json.loads(response.text)
    except json.JSONDecodeError:
        raise ValueError("la respuesta no es JSON") from None
    if not isinstance(data, dict) or set(data) != {"domains"} or not isinstance(data["domains"], list):
        raise ValueError('el JSON tiene que ser un objeto con una sola clave, "domains", con una lista')
    unknown = [d for d in data["domains"] if d not in DOMAINS]
    if unknown:
        raise ValueError(f"dominios que no existen: {json.dumps(unknown, ensure_ascii=False)}")
    return [d for d in DOMAINS if d in data["domains"]]


async def route(query: str, deps: Deps, budget: Budget) -> list[str]:
    """Dominios que necesita la consulta; lista vacía si ningún especialista puede ayudar.

    Cada intento es un paso del presupuesto. BudgetExceeded y los errores del LLM se propagan: los
    maneja el grafo.
    """
    system = load_prompt(PROMPT_VERSION).system
    messages: list[dict] = [{"role": "user", "content": query}]
    for _ in range(2):  # el intento y un reintento
        response = await call_llm(
            deps.llm, budget, deps.settings, model=deps.settings.router_model, system=system,
            messages=messages, json_schema=_SCHEMA, tracer=deps.tracer,
        )
        try:
            return _parse(response)
        except ValueError as e:
            error = str(e)
        if response.text.strip():  # la API rechaza un turno assistant vacío
            messages.append({"role": "assistant", "content": response.text})
        messages.append({"role": "user", "content": f"Esa salida no es válida: {error}. {_VALID_FORMAT}"})
    raise RouterError(f"salida inválida del router: {error}")
