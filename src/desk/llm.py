"""Cliente LLM con herramientas. `call_llm` es la única puerta al LLM: presupuesto y reintentos."""

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic

from desk.budget import Budget, BudgetExceeded
from desk.config import Settings
from desk.pricing import estimate_cost, load_pricing_table
from desk.tracing import NO_TRACES, Tracer

_BASE_DELAY_S = 1.0

# Cómo pedir "sin razonar antes de responder" en cada modelo: cada uno rechaza (400) el valor del otro.
# https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration
_THINKING = {
    "claude-haiku-5-5": {"type": "disabled"},
    "claude-sonnet-5-5": {"type": "between_tools"},
}


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    content: list[dict]  # bloques para reenviar como turno assistant
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    model: str
    truncated: bool
    refused: bool = False  # el modelo rechazó la solicitud: no hay respuesta, pero sí consumo


class LLMClient(Protocol):
    async def complete(
        self, *, model: str, system: str, messages: list[dict], tools: list[dict] | None = None,
        json_schema: dict | None = None, max_tokens: int, timeout_s: float,
    ) -> LLMResponse: ...


class TransientLLMError(Exception):
    """Error recuperable (408, 409, 429, 5xx, timeout, red): se reintenta con backoff.

    `retry_after_s`: lo que el proveedor pidió esperar, si lo dijo.
    """

    def __init__(self, message: str, retry_after_s: float | None = None):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class FatalLLMError(Exception):
    """Error no recuperable (auth, request inválido, rechazo del modelo): falla rápido."""


# Las mismas reglas que el SDK, que acá no reintenta: https://platform.claude.com/docs/en/api/errors#retries


def _is_transient(error: anthropic.APIStatusError) -> bool:
    advice = error.response.headers.get("x-should-retry")
    if advice in ("true", "false"):
        return advice == "true"
    return error.status_code in (408, 409, 429) or error.status_code >= 500


def _retry_after(error: anthropic.APIStatusError) -> float | None:
    try:
        seconds = float(error.response.headers.get("retry-after", ""))
    except ValueError:
        return None
    return seconds if seconds > 0 else None


class AnthropicClient:
    def __init__(self, api_key: str | None, client: Any | None = None):
        if client is None and not api_key:
            raise FatalLLMError("falta ANTHROPIC_API_KEY (definila en .env)")
        # max_retries=0: los reintentos los maneja call_llm, que además los cobra al presupuesto.
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, max_retries=0)

    async def complete(
        self, *, model: str, system: str, messages: list[dict], tools: list[dict] | None = None,
        json_schema: dict | None = None, max_tokens: int, timeout_s: float,
    ) -> LLMResponse:
        # Se valida antes de llamar: sin precio no se puede controlar el costo.
        if model not in load_pricing_table():
            raise FatalLLMError(f"modelo sin precio en pricing.yaml: {model}")
        if model not in _THINKING:
            raise FatalLLMError(f"modelo sin configuración de thinking en desk/llm.py: {model}")

        # Sin temperature/top_p/top_k (la API los rechaza); sin razonamiento previo y effort bajo
        # para controlar costo y latencia.
        output_config: dict = {"effort": "low"}
        if json_schema:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        request: dict = {
            "model": model, "max_tokens": max_tokens, "system": system, "messages": messages,
            "thinking": _THINKING[model], "output_config": output_config, "timeout": timeout_s,
        }
        if tools:
            request["tools"] = tools

        start = time.perf_counter()
        try:
            response = await self._client.messages.create(**request)
        except anthropic.APIConnectionError as e:  # incluye APITimeoutError
            raise TransientLLMError(f"anthropic: {e.__class__.__name__}") from e
        except anthropic.APIStatusError as e:
            message = f"anthropic {e.status_code}: {e.message}"
            if _is_transient(e):
                raise TransientLLMError(message, _retry_after(e)) from e
            raise FatalLLMError(message) from e
        latency = time.perf_counter() - start

        texts, tool_calls, content = [], [], []
        for block in response.content:
            # Los bloques de thinking no son parte de la respuesta, pero se reenvían sin cambios.
            if block.type == "thinking":
                content.append({"type": "thinking", "thinking": block.thinking, "signature": block.signature})
            elif block.type == "redacted_thinking":
                content.append({"type": "redacted_thinking", "data": block.data})
            elif block.type == "text" and block.text:  # la API rechaza reenviar bloques de texto vacíos
                texts.append(block.text)
                content.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(block.id, block.name, block.input))
                content.append({"type": "tool_use", "id": block.id, "name": block.name, "input": block.input})

        usage = response.usage
        return LLMResponse(
            text="".join(texts),
            tool_calls=tool_calls,
            content=content,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=estimate_cost(model, usage.input_tokens, usage.output_tokens),
            latency_s=round(latency, 4),
            model=model,
            truncated=response.stop_reason in ("max_tokens", "model_context_window_exceeded"),
            refused=response.stop_reason == "refusal",
        )


def _usage(model: str, input_tokens: int = 0, output_tokens: int = 0, cost_usd: float = 0.0) -> dict:
    """Consumo de una generación. Va siempre, también en cero: si falta, Langfuse lo estima por su cuenta."""
    return {
        "model": model, "usage_details": {"input": input_tokens, "output": output_tokens},
        "cost_details": {"total": cost_usd},
    }


async def call_llm(
    client: LLMClient, budget: Budget, settings: Settings, *, model: str, system: str,
    messages: list[dict], tools: list[dict] | None = None, json_schema: dict | None = None,
    sleep=asyncio.sleep, tracer: Tracer = NO_TRACES,
) -> LLMResponse:
    """Llama al LLM dentro del presupuesto, reintentando los errores transitorios.

    Cobra el tiempo de todos los intentos y esperas; solo una respuesta suma paso y costo. Un rechazo del modelo
    también los suma, y después lanza FatalLLMError: algunos no se facturan, pero la API no dice cuáles y para
    un límite conviene contar de más. En la traza, cada intento es una generación.
    """
    budget.check()
    spent_s = cost_usd = 0.0
    steps = 0
    try:
        for attempt in range(settings.api_max_retries + 1):
            start = time.monotonic()
            try:
                with tracer.span(
                    "llm", "generation", input=[{"role": "system", "content": system}, *messages],
                    metadata={"attempt": attempt + 1, "tools": [t["name"] for t in tools or []]},
                    **_usage(model),
                ) as generation:
                    response = await client.complete(
                        model=model, system=system, messages=messages, tools=tools, json_schema=json_schema,
                        max_tokens=settings.max_tokens,
                        timeout_s=min(settings.request_timeout_s, budget.remaining_s - spent_s),
                    )
                    cost_usd, steps = response.cost_usd, 1
                    generation.update(
                        output=response.content if response.tool_calls else response.text,
                        **_usage(response.model, response.input_tokens, response.output_tokens, response.cost_usd),
                    )
                    if response.refused:
                        raise FatalLLMError("el modelo rechazó la solicitud (refusal)")
                    if response.truncated:
                        generation.update(level="WARNING", status_message="respuesta cortada por largo")
            except TransientLLMError as e:
                spent_s += time.monotonic() - start
                if attempt == settings.api_max_retries:
                    raise
                delay = _BASE_DELAY_S * 2**attempt + random.uniform(0, _BASE_DELAY_S)
                remaining = max(0.0, budget.remaining_s - spent_s)
                if e.retry_after_s is not None:
                    delay = e.retry_after_s
                    if delay >= remaining:  # antes no va a contestar: no tiene sentido esperar
                        raise BudgetExceeded("max_tiempo") from e
                await sleep(min(delay, remaining))
                spent_s += min(delay, remaining)
                if delay >= remaining:
                    raise BudgetExceeded("max_tiempo")
            except BaseException:
                spent_s += time.monotonic() - start
                raise
            else:
                spent_s += time.monotonic() - start
                return response
    finally:
        budget.add(cost_usd, spent_s, steps)
