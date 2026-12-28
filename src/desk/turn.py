"""Reglas de un turno del modelo que comparten el loop a mano y el grafo. Funciones puras, sin efectos.

Los cortes y su orden no están acá: los tiene cada agente a la vista.
"""

from collections.abc import Collection

from desk.llm import ToolCall
from desk.result import ONE_TICKET_PER_TURN
from desk.tools import SENSITIVE_TOOLS, Toolbox, ToolResult, call_key


def has_repeated_call(calls: list[ToolCall], seen: Collection[str]) -> bool:
    """Si alguna llamada ya se hizo en un turno anterior o está dos veces en este."""
    keys = [call_key(call) for call in calls]
    return len(set(keys)) < len(keys) or any(key in seen for key in keys)


def review_calls(
    calls: list[ToolCall], toolbox: Toolbox
) -> tuple[dict[str, ToolResult], ToolCall | None]:
    """Las llamadas que no se van a ejecutar, con el resultado que recibe el modelo, y el ticket a confirmar.

    Lo inválido se rechaza antes de preguntarle al empleado. Se confirma un solo ticket por turno: el
    primero válido.
    """
    skipped: dict[str, ToolResult] = {}
    ticket = None
    for call in calls:
        if rejection := toolbox.precheck(call):
            skipped[call.id] = rejection
        elif call.name in SENSITIVE_TOOLS:
            if ticket:
                skipped[call.id] = ToolResult(ONE_TICKET_PER_TURN, "correctable")
            else:
                ticket = call
    return skipped, ticket


def seen_keys(calls: list[ToolCall], skipped: dict[str, ToolResult]) -> list[str]:
    """Las claves del turno que cuentan para detectar repeticiones.

    Un pedido que quedó afuera por "Un ticket por vez" no corrió: pedirlo de nuevo no es repetir.
    """
    return [
        call_key(call) for call in calls
        if call.id not in skipped or skipped[call.id].content != ONE_TICKET_PER_TURN
    ]


def tool_result_block(call: ToolCall, result: ToolResult) -> dict:
    return {
        "type": "tool_result", "tool_use_id": call.id, "content": result.content,
        "is_error": result.status == "correctable",
    }
