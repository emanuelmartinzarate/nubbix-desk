"""LLM falso para tests: devuelve respuestas guionadas y guarda cada pedido."""

import copy
import itertools

from desk.llm import LLMResponse, ToolCall

_ids = itertools.count(1)


async def no_sleep(_delay: float) -> None:
    pass


def text(
    value: str, /, *, truncated: bool = False, input_tokens: int = 10, output_tokens: int = 5,
    cost_usd: float = 0.0,
) -> LLMResponse:
    return LLMResponse(
        text=value, tool_calls=[], content=[{"type": "text", "text": value}], input_tokens=input_tokens,
        output_tokens=output_tokens, cost_usd=cost_usd, latency_s=0.0, model="fake", truncated=truncated,
    )


def tool(name: str, /, **args) -> LLMResponse:
    call = ToolCall(id=f"toolu_fake_{next(_ids)}", name=name, arguments=args)
    return LLMResponse(
        text="", tool_calls=[call],
        content=[{"type": "tool_use", "id": call.id, "name": name, "input": args}],
        input_tokens=10, output_tokens=5, cost_usd=0.0, latency_s=0.0, model="fake", truncated=False,
    )


class FakeLLM:
    def __init__(self, responses: list[LLMResponse | Exception]):
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def complete(self, **request) -> LLMResponse:
        # Copia: quien llama sigue agregando turnos a la misma lista de mensajes.
        self.calls.append(copy.deepcopy(request))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
