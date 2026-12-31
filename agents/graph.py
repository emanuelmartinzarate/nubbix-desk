"""Grafo principal: router → especialistas (en paralelo o en secuencia) → merge.

    router → (branch HR | branch IT | branch Finance) → merge
          ↘ fin, si está fuera de alcance o falló

El modelo solo elige la ruta, responde cada parte y las integra. Los cortes, el presupuesto, las partes
que faltan y los tickets creados los agrega el código.
"""

import logging
import operator
import uuid
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from agents.merge import join_parts, merge_parts
from agents.router import DOMAINS, route
from agents.specialist import SpecialistState, build_specialist
from desk.budget import Budget, BudgetExceeded, Limits
from desk.deps import Deps
from desk.inputs import validate_input
from desk.result import DeskResult, missing_part, pending_answer, stop_answer, ticket_notes

logger = logging.getLogger("nubbix.graph")


class DeskState(TypedDict, total=False):
    """Solo tipos simples: es lo que se guarda en el checkpoint y vuelve igual en otro proceso."""

    query: str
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
    """Si hay un alta aprobada sin resultado: la rama falló sin saberse si el ticket llegó a crearse."""
    if not state.get("messages"):
        return False
    last = state["messages"][-1]
    return last["role"] == "assistant" and any(
        state["decisions"].get(block.get("id")) for block in last["content"]
    )


def _output(state: SpecialistState) -> dict:
    """La salida de una rama a partir del estado de su especialista, que puede no haber terminado."""
    budget = Budget.from_dict(state["budget"])
    return {
        "domain": state["domain"], "answer": state.get("answer", ""),
        "stop_reason": state.get("stop_reason") or "error", "tools_used": state.get("tools_used", []),
        "created_tickets": state.get("created_tickets", []),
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


def _tickets(outputs: list[dict]) -> tuple[list[str], bool, bool]:
    """Los tickets creados, si quedó alguno sin confirmar y si hay un rechazo que nadie contó.

    El rechazo lo cuenta el propio especialista al contestar: solo falta avisarlo si se cortó después.
    """
    return (
        [ticket for o in outputs for ticket in o["created_tickets"]],
        any(o["unconfirmed_ticket"] for o in outputs),
        any(o["rejected_tickets"] and o["stop_reason"] != "respuesta" for o in outputs),
    )


def _ticket_facts(outputs: list[dict]) -> list[dict]:
    """Lo que pasó con cada alta, para el merge. Sale del estado de las ramas, nunca de sus textos."""
    facts = []
    for o in outputs:
        facts += [{"estado": "creado", "ticket": ticket} for ticket in o["created_tickets"]]
        facts += [{"estado": "rechazado"}] * o["rejected_tickets"]
        facts += [{"estado": "sin_confirmar"}] * o["unconfirmed_ticket"]
    return facts


async def _assemble(query: str, outputs: list[dict], deps: Deps, budget: Budget) -> tuple[str, str]:
    """La respuesta final y su `stop_reason`, a partir de las ramas ya ordenadas."""
    parts = {o["domain"]: o["answer"] for o in outputs if o["stop_reason"] == "respuesta"}
    cut = [o for o in outputs if o["stop_reason"] != "respuesta"]
    created, unconfirmed, rejected = _tickets(outputs)
    if not parts:
        reason = cut[0]["stop_reason"]
        answer = stop_answer(reason, created, unconfirmed_ticket=unconfirmed, rejected_ticket=rejected)
        return answer, reason

    stop_reason = cut[0]["stop_reason"] if cut else "respuesta"
    if len(parts) == 1:  # no hay nada que integrar: pasa tal cual
        [text] = parts.values()
    else:
        try:
            text = await merge_parts(query, parts, _ticket_facts(outputs), deps, budget)
        except Exception as e:  # si además hay una rama cortada, manda el motivo del merge
            text, stop_reason = join_parts(parts), _failure_reason("el merge", e)
    notes = [missing_part(o["domain"]) for o in cut]
    # Los que el texto ya nombra no se repiten.
    notes += ticket_notes([ticket for ticket in created if ticket not in text], unconfirmed, rejected)
    return "\n\n".join([text, " ".join(notes)] if notes else [text]), stop_reason


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """El grafo compilado sirve para muchas consultas: cada una lleva su propio `thread_id`."""
    specialist = build_specialist(deps)  # usa el checkpointer de este grafo

    async def router(state: DeskState) -> dict:
        budget = Budget.from_dict(state["budget"])
        try:
            domains = await route(state["query"], deps, budget)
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
                "query": state["query"], "domain": domain, "user_email": state["user_email"],
                "thread_id": state["thread_id"], "budget": Budget(limits).to_dict(),
                "other_domains": [other for other in domains if other != domain],
            })
            for domain in domains
        ]

    async def branch(request: SpecialistState) -> dict:
        """Corre un especialista. Con `astream`, si algo inesperado falla, queda el último paso completo."""
        state = request
        try:
            async for state in specialist.astream(request, stream_mode="values"):
                pass
        except GraphBubbleUp:  # la pausa por confirmación funciona lanzando una excepción
            raise
        except Exception as e:
            _failure_reason(f"el especialista de {request['domain']}", e)
        return {"outputs": [_output(state)]}

    async def merge(state: DeskState) -> dict:
        """Corre cuando terminaron todas las ramas: con una en pausa, no."""
        outputs = _in_order(state["outputs"])
        budget = _with_branches(state["budget"], outputs, state["parallel"])
        answer, stop_reason = await _assemble(state["query"], outputs, deps, budget)
        return {"answer": answer, "stop_reason": stop_reason, "budget": budget.to_dict()}

    graph = StateGraph(DeskState)
    for node in (router, branch, merge):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "router")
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
    )


async def run_graph(graph: CompiledStateGraph, graph_input: Any, request: dict) -> DeskResult:
    """Corre el grafo hasta que termine o quede en pausa.

    `request` es el estado inicial de la consulta: de ahí salen el hilo y el modo, y lo que se informa
    si el estado guardado no se puede leer.
    """
    config: dict = {"configurable": {"thread_id": request["thread_id"]}}
    if not request["parallel"]:
        config["max_concurrency"] = 1  # el mismo grafo, una rama por vez y en el orden de la ruta
    ticket = None
    try:
        state = await graph.ainvoke(graph_input, config)
        if state.get("stop_reason"):
            return _result(
                state, _in_order(state["outputs"]), Budget.from_dict(state["budget"]), state["answer"],
                state["stop_reason"],
            )
        ticket = state["__interrupt__"][0].value
    except Exception as e:
        _failure_reason("el grafo", e)

    # En pausa o con una falla del grafo: se informa lo hecho hasta acá, terminado o a medias.
    state, outputs = request, []
    try:
        snapshot = await graph.aget_state(config, subgraphs=True)
        state = {**request, **snapshot.values}
        unfinished = [t.state.values for t in snapshot.tasks if t.result is None and t.state]
        outputs = _in_order(state.get("outputs", []) + [_output(s) for s in unfinished if s])
    except Exception as e:
        _failure_reason("la lectura del estado guardado", e)
    budget = _with_branches(state["budget"], outputs, state["parallel"])
    created, unconfirmed, rejected = _tickets(outputs)
    if ticket:
        return _result(
            state, outputs, budget, pending_answer(ticket, created, unconfirmed), "pendiente_confirmacion"
        )
    answer = stop_answer("error", created, unconfirmed_ticket=unconfirmed, rejected_ticket=rejected)
    return _result(state, outputs, budget, answer, "error")


async def run_query(
    query: str, user_email: str, deps: Deps, checkpointer: BaseCheckpointSaver, *, parallel: bool = True,
) -> DeskResult:
    """Atiende una consulta nueva, en un hilo propio. Lanza InvalidInput antes de llamar al LLM."""
    settings = deps.settings
    limits = Limits(settings.max_steps, settings.max_cost_usd, settings.max_seconds)
    request: DeskState = {
        "query": validate_input(query, user_email, settings.max_query_chars), "user_email": user_email,
        "thread_id": uuid.uuid4().hex, "trace_id": None, "parallel": parallel,
        "budget": Budget(limits).to_dict(),
    }
    return await run_graph(build_graph(deps, checkpointer), request, request)
