"""Resultado de una consulta y textos fijos que comparten el loop a mano y el grafo."""

import re
import shlex
import unicodedata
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


# Lo que dice con claridad que un ticket no se creó, en singular y en plural. Sin acentos ni mayúsculas.
_NOT_CREATED = r"(se creo|se genero|se registro|se abrio|quedo creado|quedo registrado|fue creado|cree)"
_DECIDED = r"(rechazaste|cancelaste|no aprobaste|no autorizaste|no confirmaste)"
_OF_IT = r"( por [^,;:]{1,80}(?<! que)| que (rechazaste|pediste))?"  # entre «ticket» y su verbo: nada con otro sujeto
_TOLD_ONE = re.compile(
    rf"\bno {_NOT_CREATED} (el|el otro|ese|este|tu|ningun) ticket\b"
    rf"|\bticket{_OF_IT},? no {_NOT_CREATED}\b"
    r"|\bno (pude|pudimos|se pudo) (crear|generar|registrar|abrir) (el|ese|este|tu|ningun) ticket\b"
    rf"|\b{_DECIDED} (el|ese|este|la creacion del|la creacion de ese|la creacion de este) ticket\b"
    rf"|\bticket{_OF_IT} (fue|quedo) (rechazado|cancelado)\b(?! por )"
)
_TOLD_ALL = re.compile(
    r"\bno se crearon (los|esos|estos)( dos| \d+)? tickets\b"
    r"|\btickets( que rechazaste)?,? no se crearon\b"
    r"|\bno se creo ninguno de los( dos| \d+)? tickets\b"
    rf"|\b{_DECIDED} (los|esos|estos)( dos| \d+)? tickets\b"
)
# Antes de la frase, la vuelven condicional o una duda.
_IN_DOUBT = re.compile(r"\b(si|cuando|aunque|hasta|quizas?|tal vez|parece|puede|para que)\b|\bno\b.*\bque\b")

_NOT_YET = re.compile(r"\b(todavia|aun|por ahora|por el momento)\b")  # en cualquier lugar: todavía puede pasar


def tells_rejection(text: str, count: int = 1) -> bool:
    """Si el texto ya cuenta que los `count` tickets rechazados no se crearon.

    Ante la duda es que no: avisarlo dos veces molesta, callarlo engaña. Por eso no cuentan una pregunta,
    una condición, una frase con el ID de un ticket (habla de uno que existe) ni un singular si fueron varios.
    """
    flat = re.sub(r"\bsí\b", "afirmativo", text.lower())  # sin el acento se confundiría con la condición
    flat = "".join(c for c in unicodedata.normalize("NFKD", flat) if not unicodedata.combining(c))
    told = _TOLD_ALL if count > 1 else re.compile(f"{_TOLD_ONE.pattern}|{_TOLD_ALL.pattern}")
    for sentence in re.findall(r"[^.!?\n]+[.!?]?", re.sub(r"[*_`]", "", flat)):
        if sentence.endswith("?") or "tick-" in sentence or _NOT_YET.search(sentence):
            continue
        if any(not _IN_DOUBT.search(sentence[:match.start()]) for match in told.finditer(sentence)):
            return True
    return False


def ticket_notes(
    created_tickets: list[str], unconfirmed_ticket: bool, rejected_tickets: int = 0, *,
    reasons: dict[str, str] | None = None,
) -> list[str]:
    """Las frases que cuentan qué altas se hicieron, pudieron haberse hecho o se rechazaron.

    `reasons`: para qué es cada ticket creado, por ID. Puede faltar alguno.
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
    rejected_tickets: int = 0, reasons: dict[str, str] | None = None,
) -> str:
    """El mensaje de un corte. Lo que sí se hizo, o pudo haberse hecho, no se oculta.

    `unconfirmed_ticket`: un alta aprobada falló sin saberse si el server llegó a guardar el ticket.
    """
    notes = ticket_notes(created_tickets, unconfirmed_ticket, rejected_tickets, reasons=reasons)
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
    ticket: dict, created_tickets: list[str], unconfirmed_ticket: bool, command: str, *,
    reasons: dict[str, str] | None = None,
) -> str:
    """Lo que tiene que decidir el empleado y cómo hacerlo. `command` es el de `resume_command`."""
    ask = (
        "Necesito tu confirmación para crear este ticket.\n"
        f"Categoría: {ticket['category']}\nDescripción: {one_line(ticket['description'])}"
    )
    how = f"Para crearlo:\n{command} --approve\nPara rechazarlo:\n{command} --reject"
    return "\n\n".join([ask, *ticket_notes(created_tickets, unconfirmed_ticket, reasons=reasons), how])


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
    standalone_query: str | None = None  # al continuar una charla, cómo se entendió la consulta

    def to_dict(self) -> dict:
        fields = asdict(self)
        if self.standalone_query is None:  # una consulta suelta no lo lleva
            del fields["standalone_query"]
        return fields
