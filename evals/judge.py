"""Juez de las evals: compara la respuesta con la esperada, sin saber qué sistema la dio.

El modelo solo enumera lo que falta, lo que contradice y lo que agrega. Si es correcta lo decide el código: no
falta ni contradice nada. Así un veredicto nunca es incoherente con sus motivos.
"""

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from desk.config import ConfigError, Settings
from desk.pricing import estimate_cost
from desk.prompts import load_prompt

PROMPT_VERSION = "judge_v1"
_OUTPUT_ATTEMPTS = 2  # el intento y un reintento si la salida no sirve
_CALL_ATTEMPTS = 3  # por cada uno, si el proveedor falla con algo pasajero
_BASE_DELAY_S = 1.0
JUDGE_TIMEOUT_S = 120.0  # razona antes de contestar: no usa el límite de los agentes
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
    # max_retries=0: los reintentos del SDK no se ven y su costo no se podría contar.
    return AsyncOpenAI(api_key=settings.openai_api_key, max_retries=0, timeout=JUDGE_TIMEOUT_S)


def _is_transient(error: Exception) -> bool:
    if isinstance(error, APIStatusError):
        return error.status_code == 429 or error.status_code >= 500
    return isinstance(error, APIConnectionError)  # incluye el timeout


async def _create(client: AsyncOpenAI, request: dict, sleep) -> Any:
    """Una respuesta del proveedor. Si se corta sin respuesta, pudo cobrarse igual y no hay cómo saberlo."""
    for attempt in range(1, _CALL_ATTEMPTS + 1):
        try:
            return await client.responses.create(**request)
        except Exception as e:
            if not _is_transient(e) or attempt == _CALL_ATTEMPTS:
                raise
        await sleep(_BASE_DELAY_S * 2 ** (attempt - 1) + random.uniform(0, _BASE_DELAY_S))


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
    sleep=asyncio.sleep,
) -> tuple[Verdict, float]:
    """El veredicto y su costo en USD, con los reintentos. Lanza JudgeError si no se pudo obtener."""
    client = client or make_judge_client(settings)
    content = {"consulta": query, "respuesta_esperada": expected_answer, "respuesta": answer}
    request = {
        "model": settings.judge_model, "instructions": load_prompt(PROMPT_VERSION).system,
        "input": json.dumps(content, ensure_ascii=False), "reasoning": {"effort": REASONING_EFFORT},
        "max_output_tokens": _MAX_OUTPUT_TOKENS, "store": False,
        "text": {"format": {"type": "json_schema", "name": "veredicto", "schema": _SCHEMA, "strict": True}},
    }
    cost_usd, error = 0.0, ""
    for _ in range(_OUTPUT_ATTEMPTS):
        try:
            response = await _create(client, request, sleep)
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


async def check_judge(settings: Settings, client: AsyncOpenAI) -> float:
    """Prueba que el juez conteste, con el mismo pedido que en los casos. Devuelve el costo o lanza JudgeError."""
    _, cost_usd = await judge_answer("¿Abre hoy?", "Sí.", "Sí.", settings, client=client)
    return cost_usd
