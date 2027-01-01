"""Grafo principal: router → especialistas (en paralelo o en secuencia) → merge.

    [rewrite →] router → (branch HR | branch IT | branch Finance) → merge
                     ↘ fin, si está fuera de alcance o falló

`rewrite` corre solo al continuar una conversación.

El modelo solo elige la ruta, responde cada parte y las integra. Los cortes, el presupuesto, las partes
que faltan y los tickets creados los agrega el código.

Un ticket pide la confirmación del empleado: el grafo queda en pausa en el checkpointer y `resume_query` lo
retoma, incluso desde otro proceso.
"""

import logging
import operator
import re
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Send, StateSnapshot

from agents.merge import join_parts, merge_parts
from agents.rewrite import rewrite as rewrite_query
from agents.router import DOMAINS, route
from agents.specialist import SpecialistState, build_specialist
from desk.budget import Budget, BudgetExceeded, Limits
from desk.decisions import read_decisions, record_decision
from desk.deps import Deps
from desk.inputs import validate_input
from desk.result import (
    UNCONFIRMED_TICKET,
    DeskResult,
    missing_part,
    one_line,
    pending_answer,
    resume_command,
    stop_answer,
    tells_rejection,
    ticket_notes,
)
from desk.tracing import logged, outcome, result_fields
from mcp_server.validation import InvalidInput, normalize_email, validate_email

logger = logging.getLogger("nubbix.graph")

MAX_TURNS = 3  # los turnos anteriores que se recuerdan: acota el costo de seguir una charla larga
_ID = re.compile(r"[0-9a-f]{32}")  # los de hilo (uuid4().hex) y los de confirmación (los pone LangGraph)


class ResumeError(Exception):
    """No se puede reanudar. Salvo `INCOMPLETE`, el texto no revela si el hilo existe ni de quién es."""

    # Solo le llega al dueño de una consulta que sigue abierta.
    INCOMPLETE = (
        "En esa consulta ya se decidió un ticket. Para seguir hace falta el comando completo, con --resume "
        "HILO:CONFIRMACION, tal como salió al pedirte la confirmación."
    )

    def __init__(
        self,
        message: str = "No hay una confirmación pendiente con ese ID para ese empleado, o ya se respondió "
        "otra cosa. Si aprobaste el ticket, verificá en #it-help si quedó creado antes de pedirlo de nuevo.",
    ):
        super().__init__(message)


class ContinueError(Exception):
    """No se puede continuar esa conversación. Salvo `OPEN`, el texto no revela si existe ni de quién es."""

    # Solo le llega al dueño de la consulta.
    OPEN = (
        "Esa consulta no terminó. Si espera tu respuesta por un ticket, contestala primero con el comando --resume "
        "que salió al pedirte la confirmación."
    )

    def __init__(self, message: str = "No hay una consulta tuya con ese ID para continuar."):
        super().__init__(message)


class DeskState(TypedDict, total=False):
    """Solo tipos simples: es lo que se guarda en el checkpoint y vuelve igual en otro proceso."""

    query: str  # lo que escribió el empleado
    standalone_query: str  # al continuar una conversación, la consulta completa. Es la que se contesta
    history: list[dict]  # los turnos anteriores que recibe `rewrite`. Falta en una consulta suelta
    previous_thread: str  # el hilo del turno anterior
    conversation_id: str  # el hilo del primer turno
    user_email: str
    thread_id: str
    trace_id: str | None
    parallel: bool
    route: list[str] | None  # [] es fuera de alcance; None, que el router falló o fue cortado
    budget: dict  # Budget.to_dict. El gasto de las ramas se suma recién en el merge
    outputs: Annotated[list[dict], operator.add]  # lo que devuelve `_output`, uno por rama terminada
    answer: str
    stop_reason: str  # vacío mientras la consulta sigue en curso o en pausa


def _failure_reason(where: str, error: Exception) -> str:
    """El `stop_reason` de una excepción. El detalle va al log, nunca a la respuesta."""
    if isinstance(error, BudgetExceeded):
        return error.reason
    logger.error("falló %s: %s: %s", where, type(error).__name__, error)
    return "error"


def _ticket_in_doubt(state: SpecialistState) -> bool:
    """Si hay un alta aprobada y la rama falló sin llegar a guardar qué pasó: el ticket pudo crearse.

    Una rama que cortó sola ya lo anotó en `created_tickets` y `unconfirmed_ticket`, aunque la falla haya sido
    de otra llamada del mismo turno.
    """
    if state.get("stop_reason") or not state.get("messages"):
        return False
    last = state["messages"][-1]
    return last["role"] == "assistant" and any(
        state["decisions"].get(block.get("id")) for block in last["content"]
    )


def _question(state: dict) -> str:
    """La consulta que hay que contestar."""
    return state.get("standalone_query") or state["query"]


def _output(state: SpecialistState) -> dict:
    """La salida de una rama a partir del estado de su especialista, que puede no haber terminado."""
    budget = Budget.from_dict(state["budget"])
    return {
        "domain": state["domain"], "answer": state.get("answer", ""),
        "stop_reason": state.get("stop_reason") or "error",
        "finished": bool(state.get("stop_reason")),  # si no, lo de abajo es de su último paso guardado
        "tools_used": state.get("tools_used", []),
        "created_tickets": state.get("created_tickets", []), "ticket_reasons": state.get("ticket_reasons", {}),
        "unconfirmed_ticket": state.get("unconfirmed_ticket", False) or _ticket_in_doubt(state),
        "rejected_tickets": list(state.get("decisions", {}).values()).count(False),
        "steps": budget.steps, "cost_usd": budget.cost_usd, "elapsed_s": budget.elapsed_s,
    }


def _in_order(outputs: list[dict]) -> list[dict]:
    return sorted(outputs, key=lambda o: DOMAINS.index(o["domain"]))


def _with_branches(budget: dict, outputs: list[dict], parallel: bool) -> Budget:
    """El presupuesto del router más el gasto de las ramas. En paralelo cuenta el tiempo de la más lenta."""
    total = Budget.from_dict(budget)
    times = [o["elapsed_s"] for o in outputs]
    total.add(
        sum(o["cost_usd"] for o in outputs), max(times, default=0.0) if parallel else sum(times),
        steps=sum(o["steps"] for o in outputs),
    )
    return total


def _tickets(outputs: list[dict]) -> tuple[list[str], bool, int]:
    """Los tickets creados, si quedó alguno sin confirmar y cuántos se rechazaron."""
    return (
        [ticket for o in outputs for ticket in o["created_tickets"]],
        any(o["unconfirmed_ticket"] for o in outputs),
        sum(o["rejected_tickets"] for o in outputs),
    )


def _ticket_facts(outputs: list[dict]) -> list[dict]:
    """Lo que pasó con cada alta, para el merge. Sale del estado de las ramas, nunca de sus textos.

    El rechazo de una rama cortada no va: lo agrega siempre el código, y contado por los dos saldría repetido.
    """
    facts = []
    for o in outputs:
        reasons = o.get("ticket_reasons", {})  # falta en una pausa guardada por una versión anterior
        for ticket in o["created_tickets"]:
            reason = {"motivo": reasons[ticket]} if reasons.get(ticket) else {}
            facts.append({"estado": "creado", "ticket": ticket, **reason})
        if o["stop_reason"] == "respuesta":
            facts += [{"estado": "rechazado"}] * o["rejected_tickets"]
        facts += [{"estado": "sin_confirmar"}] * o["unconfirmed_ticket"]
    return facts


def _reasons(outputs: list[dict]) -> dict[str, str]:
    """Para qué es cada ticket creado. Falta en una pausa guardada por una versión anterior."""
    return {ticket: reason for o in outputs for ticket, reason in o.get("ticket_reasons", {}).items()}


def _untold(outputs: list[dict], text: str, merged: bool) -> list[str]:
    """Las frases sobre los tickets que le faltan a la respuesta. Salen del estado.

    Un ticket creado está contado si el texto trae su ID; con las partes sueltas, también su motivo tal cual.
    Un rechazo, si lo dice el texto integrado o, con las partes sueltas, la de su propia área. El de una rama
    cortada falta siempre: el merge no se entera.
    """
    created, unconfirmed, _ = _tickets(outputs)
    reasons, flat = _reasons(outputs), one_line(text).lower()
    loose = not merged and len(outputs) > 1
    missing = [
        ticket for ticket in created if ticket not in text
        or loose and one_line(reasons.get(ticket, "")).rstrip(".").lower() not in flat
    ]
    rejected = sum(
        o["rejected_tickets"] for o in outputs if o["stop_reason"] != "respuesta"
        or not tells_rejection(text if merged else o["answer"], o["rejected_tickets"])
    )
    return ticket_notes(missing, unconfirmed, rejected, reasons=reasons)


async def _assemble(query: str, outputs: list[dict], deps: Deps, budget: Budget) -> tuple[str, str]:
    """La respuesta final y su `stop_reason`, a partir de las ramas ya ordenadas."""
    parts = {o["domain"]: o["answer"] for o in outputs if o["stop_reason"] == "respuesta"}
    cut = [o for o in outputs if o["stop_reason"] != "respuesta"]
    if not parts:
        created, unconfirmed, rejected = _tickets(outputs)
        reason = cut[0]["stop_reason"]
        answer = stop_answer(
            reason, created, unconfirmed_ticket=unconfirmed, rejected_tickets=rejected, reasons=_reasons(outputs)
        )
        return answer, reason

    stop_reason = cut[0]["stop_reason"] if cut else "respuesta"
    merged = False
    if len(parts) == 1:  # no hay nada que integrar: pasa tal cual
        [text] = parts.values()
    else:
        try:
            facts = _ticket_facts(outputs)
            missing = [o["domain"] for o in cut]
            with deps.tracer.span("merge", input={"parts": parts, "tickets": facts, "cut": missing}) as span:
                text = await merge_parts(query, parts, facts, missing, deps, budget)
                span.update(output=text)
            merged = True
        except Exception as e:  # si además hay una rama cortada, manda el motivo del merge
            text, stop_reason = join_parts(parts), _failure_reason("el merge", e)
    notes = [missing_part(o["domain"]) for o in cut] + _untold(outputs, text, merged)
    return "\n\n".join([text, " ".join(notes)] if notes else [text]), stop_reason


def build_graph(deps: Deps | None, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """El grafo compilado sirve para muchas consultas: cada una lleva su propio `thread_id`.

    Sin `deps` solo sirve para leer un estado guardado.
    """
    specialist = build_specialist(deps)  # usa el checkpointer de este grafo

    async def rewrite(state: DeskState) -> dict:
        budget = Budget.from_dict(state["budget"])
        full, reason = {}, ""
        try:
            with deps.tracer.span("rewrite", input=state["query"]) as span:
                query = await rewrite_query(state["query"], state["history"], deps, budget)
                span.update(output=query)
            full = {"standalone_query": query}
        except Exception as e:
            reason = _failure_reason("la reescritura de la consulta", e)
        return {
            **full, "budget": budget.to_dict(), "stop_reason": reason,
            "answer": stop_answer(reason, []) if reason else "",
        }

    async def router(state: DeskState) -> dict:
        budget = Budget.from_dict(state["budget"])
        try:
            with deps.tracer.span("router", input=_question(state)) as span:
                domains = await route(_question(state), deps, budget)
                span.update(output=domains)
            reason = "" if domains else "fuera_de_alcance"
        except Exception as e:
            domains, reason = None, _failure_reason("el router", e)
        return {
            "route": domains, "budget": budget.to_dict(), "stop_reason": reason,
            "answer": stop_answer(reason, []) if reason else "",
        }

    def fan_out(state: DeskState) -> list[Send] | str:
        if state["stop_reason"]:
            return END
        budget, domains = Budget.from_dict(state["budget"]), state["route"]
        if len(domains) == 1:
            limits = budget.remaining()
        else:
            limits = budget.split(len(domains), parallel=state["parallel"])
        return [
            Send("branch", {
                "query": _question(state), "domain": domain, "user_email": state["user_email"],
                "thread_id": state["thread_id"], "budget": Budget(limits).to_dict(),
                "other_domains": [other for other in domains if other != domain],
            })
            for domain in domains
        ]

    async def branch(request: SpecialistState) -> dict:
        """Corre un especialista. Con `astream`, si algo inesperado falla, queda el último paso completo."""
        state = request
        with deps.tracer.span(f"especialista:{request['domain']}", "agent", input=request["query"]) as span:
            try:
                async for state in specialist.astream(request, stream_mode="values"):
                    pass
            except GraphBubbleUp:  # la pausa por confirmación funciona lanzando una excepción
                raise
            except Exception as e:
                _failure_reason(f"el especialista de {request['domain']}", e)
            output = _output(state)
            span.update(
                output=output["answer"], **outcome(output["stop_reason"]),
                metadata={
                    "stop_reason": output["stop_reason"], "steps": output["steps"],
                    "cost_usd": round(output["cost_usd"], 8),
                },
            )
        return {"outputs": [output]}

    async def merge(state: DeskState) -> dict:
        """Corre cuando terminaron todas las ramas: con una en pausa, no."""
        outputs = _in_order(state["outputs"])
        budget = _with_branches(state["budget"], outputs, state["parallel"])
        answer, stop_reason = await _assemble(_question(state), outputs, deps, budget)
        return {"answer": answer, "stop_reason": stop_reason, "budget": budget.to_dict()}

    graph = StateGraph(DeskState)
    graph.add_node("rewrite", logged(rewrite))
    graph.add_node("router", logged(router))
    graph.add_node("branch", branch)  # sus pasos los registra el especialista
    graph.add_node("merge", logged(merge))
    graph.add_conditional_edges(
        START, lambda state: "rewrite" if state.get("history") else "router", ["rewrite", "router"]
    )
    graph.add_conditional_edges(
        "rewrite", lambda state: END if state["stop_reason"] else "router", ["router", END]
    )
    graph.add_conditional_edges("router", fan_out, ["branch", END])
    graph.add_edge("branch", "merge")
    graph.add_edge("merge", END)
    return graph.compile(checkpointer=checkpointer, name="desk")


def _result(state: dict, outputs: list[dict], budget: Budget, answer: str, stop_reason: str) -> DeskResult:
    return DeskResult(
        query=state["query"], route=state.get("route"), answer=answer,
        tools_used=list(dict.fromkeys(name for o in outputs for name in o["tools_used"])),
        steps=budget.steps, stop_reason=stop_reason, cost_usd=round(budget.cost_usd, 8),
        trace_id=state.get("trace_id"), thread_id=state["thread_id"],
        standalone_query=state.get("standalone_query"),
    )


def _outputs_so_far(snapshot: StateSnapshot) -> list[dict]:
    """Las salidas de las ramas terminadas y de las que quedaron a medias."""
    unfinished = [t.state.values for t in snapshot.tasks if t.result is None and t.state]
    return _in_order(snapshot.values.get("outputs", []) + [_output(s) for s in unfinished if s])


async def run_graph(
    graph: CompiledStateGraph, graph_input: Any, request: dict, *, decision: bool | None = None,
) -> DeskResult:
    """Corre el grafo hasta que termine o quede en pausa.

    `request` es el estado de la consulta antes de correr: de ahí salen el hilo y el modo, y lo que se
    informa si el estado guardado no se puede leer. `decision` es lo que el empleado acaba de contestar
    sobre un ticket: si el grafo falla, el estado guardado puede no reflejarlo.
    """
    config: dict = {"configurable": {"thread_id": request["thread_id"]}}
    if not request["parallel"]:
        config["max_concurrency"] = 1  # el mismo grafo, una rama por vez y en el orden de la ruta
    before = request.get("outputs", [])

    def approval_unseen(outputs: list[dict]) -> bool:
        """Si aprobó un ticket y no hay uno nuevo a la vista: pudo crearse sin que se guardara el estado.

        Si IT terminó, lo guardó: su salida ya dice qué pasó. `finished` falta en una pausa guardada por una
        versión anterior.
        """
        it_finished = any(o["domain"] == "IT" and o.get("finished", False) for o in outputs)
        return bool(decision) and not it_finished and len(_tickets(outputs)[0]) == len(_tickets(before)[0])

    interrupted = None
    try:
        # "sync" guarda cada paso antes de empezar el siguiente. Por defecto se guarda en paralelo, y un corte
        # podría dejar creado un ticket que según el estado todavía espera respuesta.
        state = await graph.ainvoke(graph_input, config, durability="sync")
        if state.get("stop_reason"):
            outputs, answer = _in_order(state["outputs"]), state["answer"]
            # La rama pudo fallar sin llegar a anotar la decisión: entonces su respuesta no avisa nada.
            it_failed = any(o["domain"] == "IT" and o["stop_reason"] == "error" for o in outputs)
            if it_failed and approval_unseen(outputs) and UNCONFIRMED_TICKET not in answer:
                answer = f"{answer} {UNCONFIRMED_TICKET}"
            return _result(state, outputs, Budget.from_dict(state["budget"]), answer, state["stop_reason"])
        [interrupted] = state["__interrupt__"]
    except Exception as e:
        _failure_reason("el grafo", e)

    # En pausa o con una falla del grafo: se informa lo hecho hasta acá, terminado o a medias.
    state, outputs = request, before
    try:
        snapshot = await graph.aget_state(config, subgraphs=True)
        state, outputs = {**request, **snapshot.values}, _outputs_so_far(snapshot)
    except Exception as e:
        _failure_reason("la lectura del estado guardado", e)
    budget = _with_branches(state["budget"], outputs, state["parallel"])
    created, unconfirmed, rejected = _tickets(outputs)
    if interrupted:
        command = resume_command(state["thread_id"], interrupted.id, state["user_email"])
        answer = pending_answer(interrupted.value, created, unconfirmed, command, reasons=_reasons(outputs))
        return _result(state, outputs, budget, answer, "pendiente_confirmacion")
    # Acá no sale el texto de ninguna rama: se cuentan todos los rechazos, también el que nadie anotó.
    rejected = max(rejected, int(decision is False))
    unconfirmed = unconfirmed or approval_unseen(outputs)
    answer = stop_answer(
        "error", created, unconfirmed_ticket=unconfirmed, rejected_tickets=rejected, reasons=_reasons(outputs)
    )
    return _result(state, outputs, budget, answer, "error")


async def _run_traced(
    name: str, graph: CompiledStateGraph, graph_input: Any, state: dict, deps: Deps, *, trace_input: Any,
    decision: bool | None = None, **metadata,
) -> DeskResult:
    """`run_graph` adentro de la raíz de su traza. La pausa la cierra, y al reanudar se abre otra en la misma."""
    trace_id = state.get("trace_id")
    if not trace_id and (trace_id := deps.tracer.new_trace_id()):
        # Empezó sin claves de Langfuse y se reanuda con ellas: la traza tiene solo lo que siga.
        so_far = _with_branches(state["budget"], state.get("outputs", []), state["parallel"])
        metadata["untraced_steps"] = so_far.steps
        if isinstance(graph_input, Command):  # lo guarda, por si vuelve a pausar
            graph_input = replace(graph_input, update={"trace_id": trace_id})
    with deps.tracer.query(
        name, trace_id=trace_id, thread_id=state.get("conversation_id") or state["thread_id"], user_email=state["user_email"],
        architecture="graph", mode="parallel" if state["parallel"] else "sequential", input=trace_input,
        **metadata,
    ) as root:
        result = await run_graph(graph, graph_input, state, decision=decision)
        root.update(**result_fields(result))
    return replace(result, trace_id=trace_id)


@dataclass(frozen=True)
class Conversation:
    """Lo que hace falta para seguir una charla."""

    id: str  # el hilo del primer turno
    previous: str  # el hilo del último
    turns: list[dict]  # los últimos {"consulta", "respuesta"}, del más viejo al más nuevo


def validate_continue(thread_id: str) -> None:
    """Lo que se puede revisar sin abrir nada. Lanza ContinueError."""
    if not _ID.fullmatch(thread_id):
        raise ContinueError


async def load_conversation(
    thread_id: str, user_email: str, checkpointer: BaseCheckpointSaver
) -> Conversation:
    """La charla que termina en ese hilo. Lanza InvalidInput, o ContinueError si no existe, es ajena o no terminó.

    Cada turno guarda cuál fue el anterior: no hay una copia aparte de la charla.
    """
    validate_email(user_email)
    validate_continue(thread_id)
    graph = build_graph(None, checkpointer)
    turns: list[dict] = []
    conversation_id, current = thread_id, thread_id
    while current and len(turns) < MAX_TURNS:
        snapshot = await graph.aget_state({"configurable": {"thread_id": current}})
        state = snapshot.values
        if not state or normalize_email(state["user_email"]) != normalize_email(user_email):
            raise ContinueError
        if snapshot.tasks or not state.get("stop_reason"):
            raise ContinueError(ContinueError.OPEN)
        if not turns:
            conversation_id = state.get("conversation_id") or thread_id
        # La consulta completa: la original puede no entenderse sin un turno que ya quedó afuera.
        turns.insert(0, {"consulta": _question(state), "respuesta": state["answer"]})
        current = state.get("previous_thread")
    return Conversation(id=conversation_id, previous=thread_id, turns=turns)


async def run_query(
    query: str, user_email: str, deps: Deps, checkpointer: BaseCheckpointSaver, *, parallel: bool = True,
    conversation: Conversation | None = None,
) -> DeskResult:
    """Atiende una consulta nueva, en un hilo propio. Lanza InvalidInput antes de llamar al LLM.

    `conversation`: la de `load_conversation`, leída para este mismo empleado, si la consulta la continúa.
    """
    settings = deps.settings
    limits = Limits(settings.max_steps, settings.max_cost_usd, settings.max_seconds)
    request: DeskState = {
        "query": validate_input(query, user_email, settings.max_query_chars), "user_email": user_email,
        "thread_id": uuid.uuid4().hex, "trace_id": deps.tracer.new_trace_id(), "parallel": parallel,
        "budget": Budget(limits).to_dict(),
    }
    if conversation:
        request |= {
            "history": conversation.turns, "previous_thread": conversation.previous,
            "conversation_id": conversation.id,
        }
    graph = build_graph(deps, checkpointer)
    return await _run_traced("consulta", graph, request, request, deps, trace_input=request["query"])


@dataclass(frozen=True)
class Confirmation:
    """Un ticket que espera la decisión del empleado, o una decisión que un corte dejó a medio aplicar."""

    id: str  # cambia con cada ticket del mismo hilo
    ticket: dict | None  # {"category", "description"}. None: ya se resolvió y falta terminar la consulta
    state: dict  # el de la consulta, con lo que hizo cada rama hasta ahora
    decided: bool | None  # lo que ya se contestó a esta confirmación
    first: bool  # si en este hilo todavía no se decidió ningún ticket
    in_progress: bool  # si el ticket puede haber quedado a medio crear
    asked_at: str | None = None  # cuándo quedó en pausa (ISO 8601)

    def require(self, confirmation_id: str | None, approve: bool) -> None:
        """Lanza ResumeError si esa respuesta no corresponde a esta confirmación.

        Sin `confirmation_id` se acepta solo la primera del hilo: después no se sabe a qué ticket responde.
        """
        if confirmation_id is None and not self.first:
            raise ResumeError(ResumeError.INCOMPLETE)
        if confirmation_id not in (None, self.id) or self.decided not in (None, approve):
            raise ResumeError


def validate_resume(thread_id: str, user_email: str, confirmation_id: str | None = None) -> None:
    """Lo que se puede revisar sin abrir nada. Lanza InvalidInput o ResumeError."""
    validate_email(user_email)
    if not all(_ID.fullmatch(value) for value in (thread_id, confirmation_id) if value is not None):
        raise ResumeError


async def _read_confirmation(
    graph: CompiledStateGraph, checkpointer: AsyncSqliteSaver, thread_id: str, user_email: str
) -> Confirmation:
    validate_resume(thread_id, user_email)
    snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}}, subgraphs=True)
    state = snapshot.values
    # Sin tareas, la consulta terminó. `next` no alcanza: omite el nodo que ya guardó su resultado aunque el
    # proceso haya muerto antes de cerrar ese paso.
    if not snapshot.tasks or normalize_email(state["user_email"]) != normalize_email(user_email):
        raise ResumeError
    state = {**state, "outputs": _outputs_so_far(snapshot)}
    decisions = await read_decisions(checkpointer, thread_id)
    # Solo IT crea tickets, y de a uno: hay a lo sumo una pausa por hilo.
    for task in snapshot.tasks:
        if task.interrupts:
            [interrupted] = task.interrupts
            return Confirmation(
                id=interrupted.id, ticket=interrupted.value, state=state,
                decided=decisions.get(interrupted.id), first=not decisions,
                in_progress=bool({"confirm", "tools"} & set(task.state.next)),
                asked_at=task.state.created_at,
            )
    if not decisions:  # se cortó antes de pedir ninguna confirmación
        raise ResumeError
    last, decided = list(decisions.items())[-1]
    return Confirmation(
        id=last, ticket=None, state=state, decided=decided, first=False, in_progress=False
    )


async def pending_confirmation(
    thread_id: str, user_email: str, checkpointer: AsyncSqliteSaver
) -> Confirmation:
    """El ticket que espera respuesta en ese hilo. Lanza ResumeError si no hay o no es de ese empleado."""
    return await _read_confirmation(build_graph(None, checkpointer), checkpointer, thread_id, user_email)


def unreadable_result(thread_id: str, approve: bool, error: Exception) -> DeskResult:
    """El resultado cuando no se puede leer el estado. Una aprobación anterior pudo haber creado el ticket."""
    _failure_reason("la lectura del estado guardado", error)
    return DeskResult(
        query="", route=None, answer=stop_answer("error", [], unconfirmed_ticket=approve), tools_used=[],
        steps=0, stop_reason="error", cost_usd=0.0, trace_id=None, thread_id=thread_id,
    )


async def resume_query(
    thread_id: str, user_email: str, approve: bool, deps: Deps, checkpointer: AsyncSqliteSaver, *,
    confirmation_id: str | None = None,
) -> DeskResult:
    """Retoma una consulta en pausa con la decisión del empleado. Solo un True literal aprueba.

    Lanza ResumeError si en ese hilo no hay nada pendiente para ese empleado, si `confirmation_id` es de otro
    ticket (o falta y ya se decidió alguno) o si antes se contestó lo contrario: vale la primera respuesta,
    aunque lleguen dos a la vez. Si una reanudación murió a mitad de camino, repetir la misma respuesta la
    completa sin duplicar el ticket, también si murió al integrar las partes.
    """
    approve = approve is True
    graph = build_graph(deps, checkpointer)
    try:
        pending = await _read_confirmation(graph, checkpointer, thread_id, user_email)
    except (InvalidInput, ResumeError):
        raise
    except Exception as e:
        return unreadable_result(thread_id, approve, e)
    pending.require(confirmation_id, approve)
    state = pending.state
    try:
        winner = await record_decision(checkpointer, thread_id, pending.id, approve)
    except Exception as e:  # sin el registro no se sigue: otro proceso podría estar decidiendo lo contrario
        _failure_reason("el registro de la decisión", e)
        budget = _with_branches(state["budget"], state["outputs"], state["parallel"])
        answer = stop_answer(
            "error", _tickets(state["outputs"])[0], unconfirmed_ticket=approve, reasons=_reasons(state["outputs"])
        )
        return _result(state, state["outputs"], budget, answer, "error")
    if winner is not approve:
        raise ResumeError
    # Con el id, una respuesta que llega tarde no aprueba otro ticket del mismo hilo.
    graph_input = Command(resume={pending.id: approve}) if pending.ticket else None
    waited = {}
    if pending.asked_at:  # la espera de la persona no es trabajo: queda entre las dos raíces, y dicha acá
        since = datetime.now(timezone.utc) - datetime.fromisoformat(pending.asked_at)
        waited = {"human_wait_s": round(since.total_seconds(), 1)}
    return await _run_traced(
        "reanudar", graph, graph_input, state, deps, trace_input={"approved": approve},
        decision=approve if pending.in_progress else None, **waited,
    )
