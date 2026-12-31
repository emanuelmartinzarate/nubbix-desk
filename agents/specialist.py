"""Especialista de un dominio (HR, IT o Finance) como subgrafo: el loop a mano, migrado a LangGraph.

    start → model → (confirm si hay un ticket para aprobar) → tools → model …

Los cortes son los mismos que los de `run_handwritten` y también los decide el código. Todo corte queda
en `stop_reason`: ningún error de una rama tira abajo el grafo padre.
"""

import logging
import operator
import time
from typing import Annotated, Literal, TypedDict

from langgraph.channels import EphemeralValue
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Overwrite, interrupt

from desk.budget import Budget, BudgetExceeded
from desk.deps import Deps
from desk.llm import ToolCall, call_llm
from desk.prompts import load_prompt, render
from desk.result import TICKET_REJECTED, stop_answer
from desk.tools import SENSITIVE_TOOLS, Toolbox, ToolResult, toolbox_for
from desk.tracing import logged
from desk.turn import has_repeated_call, review_calls, seen_keys, tool_result_block

PROMPT_VERSIONS = {
    "HR": "specialist_hr_v1",
    "IT": "specialist_it_v1",
    "Finance": "specialist_finance_v1",
}
SHARED_PROMPT_VERSION = "specialist_shared_v2"  # se agrega cuando otras áreas contestan la misma consulta
_AREA_NAMES = {"HR": "Recursos Humanos", "IT": "IT", "Finance": "Finanzas"}
# Un especialista no sabe qué cubren los otros: sin esto toma un tema ajeno como un dato que le falta.
_AREA_TOPICS = {
    "HR": (
        "licencias y vacaciones, modalidad de trabajo y home office, enfermedad y ausencias, cumpleaños y "
        "aniversarios laborales, feriados y beneficios"
    ),
    "IT": "accesos a sistemas, equipos, contraseñas, seguridad de datos, backups y VPN, soporte técnico y bajas",
    "Finance": (
        "reintegros y viáticos, compras y licencias de software, fecha de cobro y recibos de sueldo, reembolsos "
        "educativos, bonos por desempeño y aumentos, y facturación de proveedores"
    ),
}
# Con «solo por IT» a secas, el modelo descarta el motivo de un ticket cuando el tema es de otra área.
_AREA_SCOPES = _AREA_NAMES | {"IT": "IT y por los tickets de toda la empresa"}
# Lo que contesta un especialista al que la ruta sumó de más. El grafo lo saca antes del merge.
NOTHING_TO_ADD = "Nada para agregar."
_TICKETS_ARE_MINE = (
    "La excepción son los tickets: crear un ticket o consultar uno es siempre tuyo, sea cual sea su tema, "
    "incluso uno de los de arriba. Si el mensaje pide un ticket, lo que afirma (una falla, un reclamo o algo "
    "que el empleado quiere o necesita) es el motivo y no se descarta, aunque nombre un tema de otra área: "
    "empezá por la llamada a create_ticket. De esos temas descartá solo lo que pregunta aparte. Por ejemplo, "
    "en «Hola, ¿te puedo pedir un ticket? Resulta que el estipendio vino por la mitad. Ah, y quería saber "
    "cuántos días tengo para estudiar», el motivo es «El estipendio vino por la mitad.» y lo de los días se "
    "descarta. Si el mensaje no pide un ticket, no crees ninguno: contar un problema no es pedirlo. Contestá lo "
    "que dice el manual y ofrecé el ticket."
)
_TICKETS_ARE_ITS = (
    "Los pedidos de crear o consultar un ticket los atiende IT, aunque el tema sea de {area}, y ya los "
    "está atendiendo. Descartalos junto con el problema que cuentan: no digas a quién pedirle el ticket ni "
    "opines sobre ese problema. Contestá solo la pregunta aparte sobre la documentación, si hay una."
)
_NO_ONE_DOES_TICKETS = (
    "Los tickets los crea IT, que no participa en esta consulta. Si el empleado pide uno, decile claramente "
    "que no se creó ningún ticket y que lo puede pedir en una consulta aparte."
)

logger = logging.getLogger("nubbix.specialist")


def is_nothing(answer: str) -> bool:
    """Si es la frase de `NOTHING_TO_ADD`, con otro formato o sin el punto."""
    return answer.strip(" \n*«».").casefold() == NOTHING_TO_ADD.strip(".").casefold()


class SpecialistState(TypedDict, total=False):
    """Solo tipos simples: es lo que se guarda en el checkpoint y vuelve igual en otro proceso."""

    # Entrada. `budget` (Budget.to_dict) trae los límites de esta rama.
    query: str
    domain: str
    user_email: str
    thread_id: str
    budget: dict
    # Opcional: los otros dominios que contestan la misma consulta. Dura solo hasta `start`: así un hilo
    # reusado que no lo manda no hereda el anterior.
    other_domains: Annotated[list[str], EphemeralValue]
    # Trabajo.
    peers: list[str]  # `other_domains`, guardado para toda la consulta
    messages: Annotated[list[dict], operator.add]
    seen_calls: list[str]
    decisions: dict[str, bool]  # id de la llamada → aprobada
    # Salida, junto con `domain` y `budget`.
    answer: str
    stop_reason: str  # vacío mientras la consulta sigue en curso o en pausa
    tools_used: list[str]
    created_tickets: list[str]
    ticket_reasons: dict[str, str]  # ID del ticket creado → la descripción que aprobó el empleado
    unconfirmed_ticket: bool  # un alta que falló sin saberse si se guardó


def _pending_calls(state: SpecialistState) -> list[ToolCall]:
    """Las llamadas del último turno del modelo, que todavía no tienen resultado."""
    return [
        ToolCall(block["id"], block["name"], block["input"])
        for block in state["messages"][-1]["content"] if block["type"] == "tool_use"
    ]


def _stop(state: SpecialistState, budget: Budget, reason: str) -> dict:
    """Corta con el mensaje fijo. `state` tiene que traer ya los tickets de este turno."""
    return {
        "budget": budget.to_dict(), "stop_reason": reason,
        "answer": stop_answer(
            reason, state["created_tickets"], unconfirmed_ticket=state["unconfirmed_ticket"]
        ),
    }


def build_specialist(deps: Deps, checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
    """Un solo subgrafo para los tres dominios: `domain` define el prompt, el documento y las herramientas.

    Sin `checkpointer` usa el del grafo padre; el parámetro es para probarlo aislado. En ese caso cada
    hilo es para una sola consulta: no hay memoria entre consultas, y si se reusa el hilo la nueva
    empieza de cero y descarta la anterior, incluso si esperaba una confirmación.
    """
    # Se cargan al construir: un prompt que falta se descubre antes de atender una consulta.
    systems = {domain: load_prompt(version).system for domain, version in PROMPT_VERSIONS.items()}
    shared = load_prompt(SHARED_PROMPT_VERSION).system

    def system_of(state: SpecialistState) -> str:
        system = systems[state["domain"]]
        if others := state["peers"]:
            listed = "\n".join(f"- {_AREA_NAMES[d]}: {_AREA_TOPICS[d]}." for d in others)
            if state["domain"] == "IT":
                tickets = _TICKETS_ARE_MINE
            else:
                tickets = _TICKETS_ARE_ITS if "IT" in others else _NO_ONE_DOES_TICKETS
            system += render(
                shared, others=listed, nothing=NOTHING_TO_ADD, tickets=tickets,
                scope=_AREA_SCOPES[state["domain"]], area=_AREA_NAMES[state["domain"]],
            )
        return system

    def toolbox_of(state: SpecialistState) -> Toolbox:
        return toolbox_for(
            state["domain"], index=deps.index, embedder=deps.embedder, tickets=deps.tickets,
            user_email=state["user_email"], settings=deps.settings, tracer=deps.tracer,
        )

    async def start(state: SpecialistState) -> dict:
        return {
            # Overwrite y no una suma: en un hilo reusado quedarían los mensajes de la consulta anterior.
            "messages": Overwrite([{"role": "user", "content": state["query"]}]),
            "peers": state.get("other_domains") or [],
            "seen_calls": [], "decisions": {}, "tools_used": [], "created_tickets": [],
            "ticket_reasons": {}, "unconfirmed_ticket": False, "stop_reason": "", "answer": "",
        }

    async def model(state: SpecialistState) -> dict:
        budget = Budget.from_dict(state["budget"])
        try:
            toolbox = toolbox_of(state)
            response = await call_llm(  # controla el presupuesto antes de llamar
                deps.llm, budget, deps.settings, model=deps.settings.specialist_model,
                system=system_of(state), messages=state["messages"], tools=toolbox.model_tools(),
                tracer=deps.tracer,
            )
            # Ni el texto ni las llamadas de una respuesta truncada sirven.
            if response.truncated:
                logger.error("%s: el modelo cortó la respuesta por largo", state["domain"])
                return _stop(state, budget, "error")
            if not response.tool_calls:
                if not (answer := response.text.strip()):
                    return _stop(state, budget, "error")
                return {"budget": budget.to_dict(), "stop_reason": "respuesta", "answer": answer}
            if has_repeated_call(response.tool_calls, state["seen_calls"]):
                return _stop(state, budget, "llamada_repetida")
            skipped, _ = review_calls(response.tool_calls, toolbox)
            return {
                "budget": budget.to_dict(),
                "messages": [{"role": "assistant", "content": response.content}],
                "seen_calls": state["seen_calls"] + seen_keys(response.tool_calls, skipped),
            }
        except BudgetExceeded as e:
            return _stop(state, budget, e.reason)
        except Exception as e:  # LLM caído, o algo inesperado: el detalle va al log, nunca a la respuesta
            logger.error("%s: falló el modelo: %s: %s", state["domain"], type(e).__name__, e)
            return _stop(state, budget, "error")

    def after_model(state: SpecialistState) -> Literal["confirm", "tools", "__end__"]:
        if state.get("stop_reason"):
            return END
        _, ticket = review_calls(_pending_calls(state), toolbox_of(state))
        return "confirm" if ticket else "tools"

    async def confirm(state: SpecialistState) -> dict:
        """Pausa hasta que el empleado conteste. Al reanudar corre de nuevo desde el principio.

        Por eso no tiene efectos. Tampoco lleva `try`: `interrupt` funciona lanzando una excepción.
        """
        toolbox = toolbox_of(state)
        _, ticket = review_calls(_pending_calls(state), toolbox)
        proposal = toolbox.clean_arguments(ticket)
        with deps.tracer.span("confirmacion", input=proposal) as span:
            approved = interrupt(proposal)
            span.update(output={"approved": approved is True})
        return {"decisions": {**state["decisions"], ticket.id: approved is True}}

    async def tools(state: SpecialistState) -> dict:
        """Ejecuta el turno. Si el proceso muere acá, al reanudar se repite entero.

        La clave de idempotencia sale del estado, así que el server devuelve el mismo ticket.
        """
        budget = Budget.from_dict(state["budget"])
        toolbox = toolbox_of(state)
        calls = _pending_calls(state)
        skipped, ticket = review_calls(calls, toolbox)
        if ticket and not state["decisions"][ticket.id]:
            skipped[ticket.id] = ToolResult(TICKET_REJECTED, "ok")
        toolbox.trace_skipped(calls, skipped)

        tools_used, created = list(state["tools_used"]), list(state["created_tickets"])
        reasons = dict(state.get("ticket_reasons", {}))  # falta en una pausa guardada por una versión anterior
        results = []
        for call in calls:
            result = skipped.get(call.id)
            if result is None:
                if call.name not in tools_used:
                    tools_used.append(call.name)  # cuenta como usada aunque falle
                started = time.monotonic()
                try:
                    result = await toolbox.execute(
                        call, idempotency_key=f"{state['thread_id']}:{call.id}",
                        approved=state["decisions"].get(call.id, False),
                    )
                except Exception as e:  # el detalle va al log, nunca a la respuesta
                    logger.error("%s: falló %s: %s: %s", state["domain"], call.name, type(e).__name__, e)
                    result = ToolResult("", "fatal")
                finally:
                    budget.add(0.0, time.monotonic() - started, steps=0)
                if result.ticket_id:
                    created.append(result.ticket_id)
                    reasons[result.ticket_id] = toolbox.clean_arguments(call)["description"]
                if result.status == "fatal":  # el modelo no lo puede corregir: no se ejecuta el resto
                    if result.content:
                        logger.error("%s: falló %s: %s", state["domain"], call.name, result.content)
                    done = {
                        "tools_used": tools_used, "created_tickets": created, "ticket_reasons": reasons,
                        "unconfirmed_ticket": call.name in SENSITIVE_TOOLS,
                    }
                    return done | _stop({**state, **done}, budget, "error")
            results.append(tool_result_block(call, result))
        return {
            "budget": budget.to_dict(), "tools_used": tools_used, "created_tickets": created,
            "ticket_reasons": reasons,
            # Todos los resultados del turno vuelven juntos, en un solo mensaje.
            "messages": [{"role": "user", "content": results}],
        }

    def after_tools(state: SpecialistState) -> Literal["model", "__end__"]:
        return END if state.get("stop_reason") else "model"

    graph = StateGraph(SpecialistState)
    graph.add_node("start", start)
    for node in (model, confirm, tools):
        graph.add_node(node.__name__, logged(node))
    graph.add_edge(START, "start")
    graph.add_edge("start", "model")
    graph.add_conditional_edges("model", after_model)
    graph.add_edge("confirm", "tools")
    graph.add_conditional_edges("tools", after_tools)
    return graph.compile(checkpointer=checkpointer, name="specialist")
