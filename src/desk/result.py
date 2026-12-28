"""Resultado de una consulta y textos fijos que comparten el loop a mano y el grafo."""

from dataclasses import asdict, dataclass

_HELP = "Escribí a la mesa de ayuda por Slack (#it-help) para que la siga una persona."

# Lo que recibe el empleado cuando la consulta se corta: texto fijo, sin más llamadas al LLM.
STOP_MESSAGES: dict[str, str] = {
    "max_pasos": f"No pude completar tu consulta: se alcanzó el máximo de pasos. {_HELP}",
    "max_costo": f"No pude completar tu consulta: se alcanzó el costo máximo por consulta. {_HELP}",
    "max_tiempo": f"No pude completar tu consulta: se agotó el tiempo máximo. {_HELP}",
    "llamada_repetida": (
        f"No pude completar tu consulta: me quedé repitiendo la misma acción sin avanzar. {_HELP}"
    ),
    "error": f"No pude completar tu consulta por un error del sistema. {_HELP}",
    "fuera_de_alcance": (
        "Esa consulta no la puedo resolver: solo respondo sobre Recursos Humanos, IT y Finanzas de "
        "Nubbix. Si igual necesitás una mano, escribí a la mesa de ayuda por Slack (#it-help)."
    ),
}

# Resultados de herramienta que arma el código, no la herramienta.
TICKET_REJECTED = "El empleado rechazó la creación del ticket"
ONE_TICKET_PER_TURN = "Un ticket por vez"


def stop_answer(reason: str, created_tickets: list[str]) -> str:
    """El mensaje de un corte. Lo que sí se hizo no se oculta: nombra los tickets creados."""
    message = STOP_MESSAGES[reason]
    if not created_tickets:
        return message
    if len(created_tickets) == 1:
        return f"{message} El ticket {created_tickets[0]} sí quedó creado."
    listed = f"{', '.join(created_tickets[:-1])} y {created_tickets[-1]}"
    return f"{message} Los tickets {listed} sí quedaron creados."


@dataclass
class DeskResult:
    query: str
    route: list[str] | None  # None: el agente único no rutea
    answer: str
    tools_used: list[str]  # herramientas ejecutadas, sin repetir, en orden de primer uso
    steps: int  # llamadas al LLM que respondieron
    stop_reason: str
    cost_usd: float
    trace_id: str | None
    thread_id: str | None

    def to_dict(self) -> dict:
        return asdict(self)
