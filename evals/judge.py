"""Juez de las evals: compara la respuesta con la esperada, sin saber qué sistema la dio.

El modelo solo enumera lo que falta, lo que contradice y lo que agrega. Si es correcta lo decide el código: no
falta ni contradice nada. Así un veredicto nunca es incoherente con sus motivos.
"""

import json
from dataclasses import dataclass, field

from openai import APIStatusError, AsyncOpenAI

from desk.config import ConfigError, Settings
from desk.pricing import estimate_cost
from desk.prompts import load_prompt

PROMPT_VERSION = "judge_v1"
_ATTEMPTS = 2  # el intento y un reintento si la salida no sirve
_MAX_OUTPUT_TOKENS = 4000  # incluye lo que razona
REASONING_EFFORT = "medium"

_LISTS = ("missing", "contradictions", "unsupported")
_SCHEMA = {
    "type": "object",
    "properties": {name: {"type": "array", "items": {"type": "string"}} for name in _LISTS},
    "required": list(_LISTS),
    "additionalProperties": False,
}


@dataclass
class Verdict:
    correct: bool
    missing: list[str]
    contradictions: list[str]
    unsupported: list[str] = field(default_factory=list)  # para auditar a mano: no cambia `correct`


class JudgeError(Exception):
    """No hay veredicto. `cost_usd` es lo que se gastó igual."""

    def __init__(self, message: str, cost_usd: float = 0.0):
        super().__init__(message)
        self.cost_usd = cost_usd


def make_judge_client(settings: Settings) -> AsyncOpenAI:
    if not settings.openai_api_key:
        raise ConfigError("falta OPENAI_API_KEY para el juez (definila en .env, o usá --no-judge)")
    # Los errores transitorios los reintenta el SDK, con backoff.
    return AsyncOpenAI(
        api_key=settings.openai_api_key, max_retries=settings.api_max_retries,
        timeout=settings.request_timeout_s,
    )


def _parse(response) -> Verdict:
    """El veredicto. ValueError dice qué está mal."""
    if response.status != "completed":
        raise ValueError(f"la respuesta quedó en estado {response.status}")
    try:
        data = json.loads(response.output_text)
    except json.JSONDecodeError:  # también si el modelo se negó: no hay texto
        raise ValueError("la salida no es JSON") from None
    if not isinstance(data, dict) or set(data) != set(_LISTS):
        raise ValueError("el JSON no tiene las claves pedidas")
    for name in _LISTS:
        if not isinstance(data[name], list) or not all(isinstance(item, str) for item in data[name]):
            raise ValueError(f"{name} no es una lista de textos")
    # Un texto en blanco no señala nada.
    lists = {name: [item.strip() for item in data[name] if item.strip()] for name in _LISTS}
    return Verdict(correct=not lists["missing"] and not lists["contradictions"], **lists)


async def judge_answer(
    query: str, expected_answer: str, answer: str, settings: Settings, *, client: AsyncOpenAI | None = None,
) -> tuple[Verdict, float]:
    """El veredicto y su costo en USD, con los reintentos. Lanza JudgeError si no se pudo obtener."""
    client = client or make_judge_client(settings)
    content = {"consulta": query, "respuesta_esperada": expected_answer, "respuesta": answer}
    cost_usd, error = 0.0, ""
    for _ in range(_ATTEMPTS):
        try:
            response = await client.responses.create(
                model=settings.judge_model, instructions=load_prompt(PROMPT_VERSION).system,
                input=json.dumps(content, ensure_ascii=False), reasoning={"effort": REASONING_EFFORT},
                max_output_tokens=_MAX_OUTPUT_TOKENS, store=False,
                text={"format": {"type": "json_schema", "name": "veredicto", "schema": _SCHEMA, "strict": True}},
            )
            if response.usage:
                cost_usd += estimate_cost(
                    settings.judge_model, response.usage.input_tokens, response.usage.output_tokens
                )
        except Exception as e:
            # Sin el mensaje del proveedor: el de una clave inválida trae parte de la clave.
            status = f" (HTTP {e.status_code})" if isinstance(e, APIStatusError) else ""
            raise JudgeError(f"falló la llamada al juez: {type(e).__name__}{status}", cost_usd) from e
        try:
            return _parse(response), cost_usd
        except ValueError as e:
            error = str(e)
    raise JudgeError(f"salida inválida del juez: {error}", cost_usd)
