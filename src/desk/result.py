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


_UNCONFIRMED_TICKET = (
    "No pude confirmar si el ticket quedó creado: verificalo en #it-help antes de pedirlo de nuevo."
)
_REJECTED_TICKET = "El ticket que rechazaste no se creó."


def ticket_notes(
    created_tickets: list[str], unconfirmed_ticket: bool, rejected_ticket: bool = False
) -> list[str]:
    """Las frases que cuentan qué altas se hicieron, pudieron haberse hecho o se rechazaron."""
    notes = []
    if len(created_tickets) == 1:
        notes.append(f"El ticket {created_tickets[0]} sí quedó creado.")
    elif created_tickets:
        listed = f"{', '.join(created_tickets[:-1])} y {created_tickets[-1]}"
        notes.append(f"Los tickets {listed} sí quedaron creados.")
    if unconfirmed_ticket:
        notes.append(_UNCONFIRMED_TICKET)
    if rejected_ticket:
        notes.append(_REJECTED_TICKET)
    return notes


def stop_answer(
    reason: str, created_tickets: list[str], *, unconfirmed_ticket: bool = False,
    rejected_ticket: bool = False,
) -> str:
    """El mensaje de un corte. Lo que sí se hizo, o pudo haberse hecho, no se oculta.

    `unconfirmed_ticket`: un alta aprobada falló sin saberse si el server llegó a guardar el ticket.
    """
    notes = ticket_notes(created_tickets, unconfirmed_ticket, rejected_ticket)
    return " ".join([STOP_MESSAGES[reason], *notes])


def missing_part(domain: str) -> str:
    return f"No pude completar la parte de {domain}."


def pending_answer(ticket: dict, created_tickets: list[str], unconfirmed_ticket: bool) -> str:
    """Lo que tiene que decidir el empleado, con los argumentos tal como se van a guardar."""
    ask = (
        "Necesito tu confirmación para crear este ticket.\n"
        f"Categoría: {ticket['category']}\nDescripción: {ticket['description']}"
    )
    return "\n\n".join([ask, *ticket_notes(created_tickets, unconfirmed_ticket)])


@dataclass
class DeskResult:
    query: str
    route: list[str] | None  # None: el agente único no rutea, o el router falló
    answer: str
    tools_used: list[str]  # herramientas que se arrancaron, sin repetir, en orden de primer uso
    steps: int  # llamadas al LLM que respondieron
    stop_reason: str
    cost_usd: float
    trace_id: str | None
    thread_id: str | None

    def to_dict(self) -> dict:
        return asdict(self)
