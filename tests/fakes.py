"""Dobles de prueba: LLM guionado, tickets en memoria y los guiones por escenario.

Los guiones (`SCENARIOS`) los comparten el loop a mano y el grafo: con las mismas respuestas del modelo
tienen que terminar igual.
"""

import copy
import dataclasses
import itertools
from collections.abc import Callable

from desk.llm import FatalLLMError, LLMResponse, ToolCall
from desk.result import stop_answer

_ids = itertools.count(1)

USER = "ana@nubbix.com"
DESC = "No puedo configurar el mail"
TICKET = {
    "ticket_id": "TICK-A1B2C3",
    "employee_email": USER,
    "category": "IT",
    "description": DESC,
    "status": "OPEN",
    "created_at": "2026-12-28T10:00:00+00:00",
    "last_update": None,
    "last_update_at": None,
}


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


def turn(*responses: LLMResponse) -> LLMResponse:
    """Varias llamadas a herramientas en un mismo turno del modelo."""
    return dataclasses.replace(
        responses[0],
        tool_calls=[c for r in responses for c in r.tool_calls],
        content=[b for r in responses for b in r.content],
    )


def create(**overrides) -> LLMResponse:
    return tool("create_ticket", **{"category": "IT", "description": DESC, **overrides})


class FakeTickets:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.reply: dict | Exception = {"ok": True, "ticket": TICKET}

    async def call(self, tool: str, arguments: dict) -> dict:
        self.calls.append((tool, arguments))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@dataclasses.dataclass(frozen=True)
class Scenario:
    """Un guion del modelo y cómo tiene que terminar la consulta."""

    script: Callable[[], list[LLMResponse | Exception]]  # función: cada corrida recibe respuestas nuevas
    stop_reason: str
    steps: int
    tools_used: tuple[str, ...] = ()
    approve: bool | None = None  # lo que contesta el empleado; None: no se le tiene que preguntar
    confirmations: int = 0  # cuántas veces se le pregunta
    tickets: int = 0  # cuántos tickets quedan creados

    def expected(self) -> dict:
        """El resultado que tienen que dar los dos agentes."""
        if self.stop_reason == "respuesta":
            answer = self.script()[-1].text
        else:
            answer = stop_answer(self.stop_reason, [TICKET["ticket_id"]] * self.tickets)
        return {
            "stop_reason": self.stop_reason, "answer": answer, "steps": self.steps,
            "tools_used": list(self.tools_used), "confirmations": self.confirmations, "tickets": self.tickets,
        }


SCENARIOS = {
    "busca_y_responde": Scenario(
        lambda: [tool("search_docs", query="vacaciones"), text("14 días corridos")],
        "respuesta", 2, ("search_docs",),
    ),
    "respuesta_directa": Scenario(lambda: [text("Eso no lo puedo resolver.")], "respuesta", 1),
    "llamada_repetida": Scenario(
        lambda: [tool("search_docs", query="x"), tool("search_docs", query="x")],
        "llamada_repetida", 2, ("search_docs",),
    ),
    "repetida_en_el_mismo_turno": Scenario(
        lambda: [turn(tool("search_docs", query="x"), tool("search_docs", query="x"))],
        "llamada_repetida", 1,
    ),
    "respuesta_vacia": Scenario(lambda: [text("")], "error", 1),
    "respuesta_en_blanco": Scenario(lambda: [text("  \n ")], "error", 1),
    "respuesta_truncada": Scenario(lambda: [text("Los días son", truncated=True)], "error", 1),
    "herramienta_truncada": Scenario(
        lambda: [dataclasses.replace(tool("search_docs", query="x"), truncated=True)], "error", 1,
    ),
    "error_fatal_del_llm": Scenario(lambda: [FatalLLMError("clave inválida")], "error", 0),
    "error_inesperado_del_llm": Scenario(lambda: [RuntimeError("detalle interno")], "error", 0),
    "argumentos_corregibles": Scenario(
        lambda: [tool("search_docs"), tool("search_docs", query="vpn"), text("Listo")],
        "respuesta", 3, ("search_docs",),
    ),
    "ticket_aprobado": Scenario(
        lambda: [create(), text("Creé el ticket TICK-A1B2C3.")],
        "respuesta", 2, ("create_ticket",), approve=True, confirmations=1, tickets=1,
    ),
    "ticket_rechazado": Scenario(
        lambda: [create(), text("No creé el ticket.")], "respuesta", 2, approve=False, confirmations=1,
    ),
    # El corte llega después de crear: el mensaje fijo tiene que nombrar el ticket.
    "ticket_creado_y_falla_el_llm": Scenario(
        lambda: [create(), FatalLLMError("clave inválida")], "error", 1, ("create_ticket",), approve=True, confirmations=1, tickets=1,
    ),
    # El que se rechazó por "Un ticket por vez" no corrió: pedirlo de nuevo no es repetir.
    "segundo_ticket_reintentado": Scenario(
        lambda: [turn(create(), create(category="HR")), create(category="HR"), text("Creé los dos.")],
        "respuesta", 3, ("create_ticket",), approve=True, confirmations=2, tickets=2,
    ),
    "ticket_sin_descripcion": Scenario(
        lambda: [create(description=""), text("¿Cuál es el problema?")], "respuesta", 2,
    ),
}
