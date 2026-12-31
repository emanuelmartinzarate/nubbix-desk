"""Resultado de una consulta y textos fijos que comparten el loop a mano y el grafo."""

import shlex
from dataclasses import asdict, dataclass

from mcp_server.validation import normalize_email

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


UNCONFIRMED_TICKET = (
    "No pude confirmar si el ticket quedó creado: verificalo en #it-help antes de pedirlo de nuevo."
)
_REJECTED_TICKET = "El ticket que rechazaste no se creó."


def ticket_notes(
    created_tickets: list[str], unconfirmed_ticket: bool, rejected_tickets: int = 0, *,
    reasons: dict[str, str] | None = None,
) -> list[str]:
    """Las frases que cuentan qué altas se hicieron, pudieron haberse hecho o se rechazaron.

    `reasons`: para qué es cada ticket creado, si además hay que decirlo.
    """
    reasons = reasons or {}
    named = [f"{t} («{one_line(reasons[t])}»)" if reasons.get(t) else t for t in created_tickets]
    notes = []
    if len(named) == 1:
        notes.append(f"El ticket {named[0]} sí quedó creado.")
    elif named:
        listed = f"{', '.join(named[:-1])} y {named[-1]}"
        notes.append(f"Los tickets {listed} sí quedaron creados.")
    if unconfirmed_ticket:
        notes.append(UNCONFIRMED_TICKET)
    if rejected_tickets == 1:
        notes.append(_REJECTED_TICKET)
    elif rejected_tickets:
        notes.append(f"Los {rejected_tickets} tickets que rechazaste no se crearon.")
    return notes


def stop_answer(
    reason: str, created_tickets: list[str], *, unconfirmed_ticket: bool = False,
    rejected_tickets: int = 0,
) -> str:
    """El mensaje de un corte. Lo que sí se hizo, o pudo haberse hecho, no se oculta.

    `unconfirmed_ticket`: un alta aprobada falló sin saberse si el server llegó a guardar el ticket.
    """
    notes = ticket_notes(created_tickets, unconfirmed_ticket, rejected_tickets)
    return " ".join([STOP_MESSAGES[reason], *notes])


def missing_part(domain: str) -> str:
    return f"No pude completar la parte de {domain}."


def one_line(text: str) -> str:
    """Sin saltos ni caracteres invisibles: el texto lo escribió un modelo y no puede imitar otra pantalla."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def resume_command(thread_id: str, confirmation_id: str, user_email: str) -> str:
    """El comando que responde a ese ticket, al que le falta la decisión. Se puede pegar en una terminal."""
    user = shlex.quote(normalize_email(user_email))
    return f"python src/main.py --resume {thread_id}:{confirmation_id} --user {user}"


def pending_answer(
    ticket: dict, created_tickets: list[str], unconfirmed_ticket: bool, command: str
) -> str:
    """Lo que tiene que decidir el empleado y cómo hacerlo. `command` es el de `resume_command`."""
    ask = (
        "Necesito tu confirmación para crear este ticket.\n"
        f"Categoría: {ticket['category']}\nDescripción: {one_line(ticket['description'])}"
    )
    how = f"Para crearlo:\n{command} --approve\nPara rechazarlo:\n{command} --reject"
    return "\n\n".join([ask, *ticket_notes(created_tickets, unconfirmed_ticket), how])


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
