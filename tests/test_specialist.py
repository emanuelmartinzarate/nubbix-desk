"""Especialista como subgrafo: mismos resultados que el loop a mano, más la pausa y la reanudación."""

import asyncio
import contextlib
import dataclasses
import json
import operator
import sqlite3
import time
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from agents.handwritten_agent import run_handwritten
from agents.specialist import PROMPT_VERSIONS, build_specialist
from desk.budget import Budget, Limits
from desk.llm import FatalLLMError, TransientLLMError
from desk.mcp_client import TicketClient, ToolBackendError
from desk.prompts import load_prompt
from desk.result import ONE_TICKET_PER_TURN, STOP_MESSAGES, TICKET_REJECTED, stop_answer
from desk.tools import Toolbox
from fakes import DESC, SCENARIOS, USER, FakeTickets, RoleLLM, create, text, tool, turn

THREAD = "hilo-1"
CONFIG = {"configurable": {"thread_id": THREAD}}


def request(deps, domain: str = "IT") -> dict:
    s = deps.settings
    return {
        "query": "¿Vacaciones?", "domain": domain, "user_email": USER, "thread_id": THREAD,
        "budget": Budget(Limits(s.max_steps, s.max_cost_usd, s.max_seconds)).to_dict(),
    }


async def run(deps, approve: bool | None = None, *, domain: str = "IT", asked: list | None = None) -> dict:
    """Corre hasta el final contestando cada confirmación. `approve=None`: no se tiene que preguntar."""
    graph = build_specialist(deps, InMemorySaver())
    state = await graph.ainvoke(request(deps, domain), CONFIG)
    while pauses := state.get("__interrupt__"):
        assert approve is not None, "no se tenía que pedir confirmación"
        assert len(pauses) == 1
        if asked is not None:
            asked.append(pauses[0].value)
        state = await graph.ainvoke(Command(resume=approve), CONFIG)
    json.dumps(state)  # solo tipos simples: es lo que sobrevive a un checkpoint
    return state


def tool_results(deps, call: int = -1) -> list[dict]:
    return deps.llm.calls[call]["messages"][-1]["content"]


# La migración: con el mismo guion, el grafo termina igual que el loop a mano.


@pytest.mark.parametrize("name", SCENARIOS)
async def test_escenarios(name, deps_with):
    scenario, asked = SCENARIOS[name], []
    deps = deps_with(scenario.script())
    s = await run(deps, scenario.approve, asked=asked)
    created = [name for name, _ in deps.tickets.calls if name == "create_ticket"]
    assert scenario.expected() == {
        "stop_reason": s["stop_reason"], "answer": s["answer"], "steps": s["budget"]["steps"],
        "tools_used": s["tools_used"], "confirmations": len(asked), "tickets": len(created),
    }
    assert len(s["created_tickets"]) == scenario.tickets


@pytest.mark.parametrize("name", SCENARIOS)
async def test_el_modelo_recibe_los_mismos_mensajes_que_en_el_loop_a_mano(name, deps_with, monkeypatch):
    # Cada uno busca en documentos distintos: es la única diferencia esperada.
    monkeypatch.setattr(Toolbox, "_search", lambda self, query: f"fragmentos de {query}")
    scenario = SCENARIOS[name]
    script = scenario.script()
    by_hand, graph = deps_with(script), deps_with(script)

    async def confirm(_ticket):
        return scenario.approve

    await run_handwritten("¿Vacaciones?", USER, by_hand, confirm)
    await run(graph, scenario.approve)
    assert [c["messages"] for c in graph.llm.calls] == [c["messages"] for c in by_hand.llm.calls]


# Estado final y pedido al modelo.


async def test_el_estado_final_siempre_trae_lo_que_necesita_el_padre(deps_with):
    s = await run(deps_with([text(" 14 días ", cost_usd=0.001)]), domain="HR")
    assert {k: s[k] for k in ("domain", "answer", "stop_reason", "tools_used", "created_tickets")} == {
        "domain": "HR", "answer": "14 días", "stop_reason": "respuesta", "tools_used": [],
        "created_tickets": [],
    }
    assert s["unconfirmed_ticket"] is False
    assert (s["budget"]["steps"], s["budget"]["cost_usd"]) == (1, 0.001)


@pytest.mark.parametrize("domain,tools", [
    ("HR", {"search_docs"}), ("Finance", {"search_docs"}),
    ("IT", {"search_docs", "create_ticket", "get_ticket_status"}),
])
async def test_cada_dominio_usa_su_prompt_y_sus_herramientas(domain, tools, deps_with):
    deps = deps_with([text("ok")])
    await run(deps, domain=domain)
    [call] = deps.llm.calls
    assert call["system"] == load_prompt(f"specialist_{domain.lower()}_v1").system
    assert call["model"] == deps.settings.specialist_model
    assert {t["name"] for t in call["tools"]} == tools


@pytest.mark.parametrize("domain", ["HR", "Finance"])
def test_los_prompts_sin_tickets_no_nombran_esas_herramientas(domain):
    system = load_prompt(PROMPT_VERSIONS[domain]).system
    assert "search_docs" in system
    assert "create_ticket" not in system and "get_ticket_status" not in system


async def test_pedir_una_herramienta_de_otro_dominio_no_pregunta_ni_crea(deps_with):
    deps = deps_with([create(), text("No puedo")])
    s = await run(deps, domain="HR")
    assert (s["stop_reason"], s["tools_used"], deps.tickets.calls) == ("respuesta", [], [])
    assert tool_results(deps)[0]["is_error"]


# Confirmación.


async def test_confirma_lo_que_se_guarda_y_con_la_clave_del_hilo(deps_with):
    step, asked = create(description=f"  {DESC} \udcff\n"), []
    deps = deps_with([step, text("Creado")])
    await run(deps, True, asked=asked)
    assert asked == [{"category": "IT", "description": f"{DESC} ?"}]
    assert deps.tickets.calls == [("create_ticket", {
        **asked[0], "employee_email": USER, "idempotency_key": f"{THREAD}:{step.tool_calls[0].id}",
    })]


async def test_rechazar_no_crea_y_el_modelo_se_entera(deps_with):
    deps = deps_with([create(), text("Entendido")])
    s = await run(deps, False)
    assert (deps.tickets.calls, s["tools_used"], s["created_tickets"]) == ([], [], [])
    assert tool_results(deps)[0]["content"] == TICKET_REJECTED == "El empleado rechazó la creación del ticket"


@pytest.mark.parametrize("answer", ["no", "false", 1, {"approve": False}])
async def test_solo_true_aprueba(answer, deps_with):
    deps = deps_with([create(), text("No se creó")])
    await run(deps, answer)
    assert deps.tickets.calls == []


async def test_sin_descripcion_no_interrumpe_y_el_modelo_recibe_el_error(deps_with):
    deps = deps_with([create(description=""), text("¿Cuál es el problema?")])
    s = await run(deps)
    assert (s["answer"], deps.tickets.calls) == ("¿Cuál es el problema?", [])
    [result] = tool_results(deps)
    assert result["is_error"] and "descripción" in result["content"]


async def test_dos_tickets_en_un_turno_confirma_solo_el_primero(deps_with):
    asked = []
    deps = deps_with([turn(create(), create(category="HR")), text("Creado uno")])
    await run(deps, True, asked=asked)
    assert [t["category"] for t in asked] == ["IT"]
    assert len(deps.tickets.calls) == 1
    second = tool_results(deps)[1]
    assert (second["content"], second["is_error"]) == (ONE_TICKET_PER_TURN, True)


async def test_un_pedido_invalido_no_gasta_el_cupo_del_turno(deps_with):
    asked = []
    deps = deps_with([turn(create(description=""), create()), text("Creado")])
    await run(deps, True, asked=asked)
    assert len(asked) == len(deps.tickets.calls) == 1


async def test_no_ejecuta_nada_antes_de_confirmar(deps_with):
    deps = deps_with([turn(tool("search_docs", query="mail"), create())])
    graph = build_specialist(deps, InMemorySaver())
    s = await graph.ainvoke(request(deps), CONFIG)
    assert s["__interrupt__"] and s["tools_used"] == [] and deps.tickets.calls == []


@pytest.mark.parametrize("approve", [True, False])
async def test_repetir_un_ticket_ya_resuelto_corta(approve, deps_with):
    s = await run(deps_with([create(), create()]), approve)
    assert s["stop_reason"] == "llamada_repetida"


async def test_repetida_no_ejecuta_ni_pregunta_nada_del_turno(deps_with):
    deps = deps_with([tool("search_docs", query="x"), turn(create(), tool("search_docs", query="x"))])
    s = await run(deps)
    assert (s["stop_reason"], deps.tickets.calls) == ("llamada_repetida", [])


# Presupuesto y errores.


@pytest.mark.parametrize("reason,overrides", [
    ("max_pasos", {"max_steps": 1}), ("max_costo", {"max_cost_usd": 0.001}),
])
async def test_cortes_de_presupuesto(reason, overrides, deps_with):
    first = dataclasses.replace(tool("search_docs", query="x"), cost_usd=0.002)
    deps = deps_with([first, text("no llega")], **overrides)
    s = await run(deps)
    assert (s["stop_reason"], s["answer"], s["budget"]["steps"]) == (reason, STOP_MESSAGES[reason], 1)
    assert len(deps.llm.calls) == 1


async def test_el_corte_nombra_el_ticket_creado(deps_with):
    s = await run(deps_with([create()], max_steps=1), True)
    assert s["answer"] == stop_answer("max_pasos", ["TICK-A1B2C3"], reasons={"TICK-A1B2C3": DESC})


async def test_el_tiempo_de_las_herramientas_cuenta(deps_with, embedder):
    class Slow:
        def embed_query(self, query):
            time.sleep(0.06)
            return embedder.embed_query(query)

    deps = deps_with([tool("search_docs", query="x")], search_embedder=Slow(), max_seconds=0.05)
    s = await run(deps)
    assert s["stop_reason"] == "max_tiempo" and s["budget"]["elapsed_s"] >= 0.06


async def test_la_espera_de_la_confirmacion_no_cuenta(deps_with):
    deps = deps_with([create(), text("Creado")], max_seconds=0.2)
    graph = build_specialist(deps, InMemorySaver())
    await graph.ainvoke(request(deps), CONFIG)
    await asyncio.sleep(0.3)
    s = await graph.ainvoke(Command(resume=True), CONFIG)
    assert s["stop_reason"] == "respuesta" and s["budget"]["elapsed_s"] < 0.2


@pytest.mark.parametrize("error", [
    TransientLLMError("detalle interno"), FatalLLMError("detalle interno"), RuntimeError("detalle interno"),
])
async def test_un_error_del_llm_corta_y_cobra_el_tiempo(error, deps_with, caplog):
    deps = deps_with([], api_max_retries=0)

    async def fail(**_request):
        await asyncio.sleep(0.02)
        raise error

    deps.llm.complete = fail
    s = await run(deps)
    assert (s["stop_reason"], s["answer"]) == ("error", STOP_MESSAGES["error"])
    assert s["budget"]["elapsed_s"] >= 0.015 and s["budget"]["steps"] == 0
    assert "detalle interno" in caplog.text


async def test_una_espera_del_proveedor_que_no_entra_es_error_y_no_falta_de_tiempo(deps_with):
    s = await run(deps_with([TransientLLMError("429", retry_after_s=3600)]))
    assert (s["stop_reason"], s["answer"]) == ("error", STOP_MESSAGES["error"])


async def test_falla_inesperada_de_la_busqueda_es_error_sin_detalles(deps_with, caplog):
    class Broken:
        def embed_query(self, query):
            raise RuntimeError("detalle interno")

    s = await run(deps_with([tool("search_docs", query="x")], search_embedder=Broken()))
    assert (s["stop_reason"], s["answer"], s["tools_used"]) == (
        "error", STOP_MESSAGES["error"], ["search_docs"],
    )
    assert s["unconfirmed_ticket"] is False
    assert "detalle interno" in caplog.text


@pytest.mark.parametrize("reply", [
    ToolBackendError("timeout"), RuntimeError("inesperado"),
    {"ok": False, "error": {"code": "INTERNAL", "message": "No se pudo."}},
], ids=["server", "excepcion", "internal"])
async def test_un_alta_sin_confirmar_se_avisa(reply, deps_with):
    tickets = FakeTickets()
    tickets.reply = reply
    s = await run(deps_with([create()], tickets=tickets), True)
    assert (s["stop_reason"], s["tools_used"], s["unconfirmed_ticket"]) == ("error", ["create_ticket"], True)
    assert s["answer"] == stop_answer("error", [], unconfirmed_ticket=True)


async def test_el_alta_corre_primero_y_el_modelo_recibe_los_resultados_en_su_orden(deps_with):
    step = turn(
        tool("search_docs", query="mail"), create(), tool("get_ticket_status", ticket_id="TICK-A1B2C3"),
    )
    deps = deps_with([step, text("Listo")])
    s = await run(deps, True)
    assert [name for name, _ in deps.tickets.calls] == ["create_ticket", "get_ticket_status"]
    assert s["tools_used"][0] == "create_ticket"
    results = deps.llm.calls[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == [c.id for c in step.tool_calls]
    assert results[0]["content"].startswith("[") and "TICK-A1B2C3" in results[1]["content"]


async def test_un_fatal_despues_de_crear_corta_y_nombra_el_ticket(deps_with):
    class FailsAfterCreate(FakeTickets):
        async def call(self, tool, arguments):
            if tool != "create_ticket":
                raise ToolBackendError("server caído")
            return await super().call(tool, arguments)

    step = turn(create(), tool("get_ticket_status", ticket_id="TICK-A1B2C3"), tool("search_docs", query="x"))
    s = await run(deps_with([step], tickets=FailsAfterCreate()), True)
    assert s["tools_used"] == ["create_ticket", "get_ticket_status"]
    assert (s["created_tickets"], s["unconfirmed_ticket"]) == (["TICK-A1B2C3"], False)
    assert s["answer"] == stop_answer("error", ["TICK-A1B2C3"], reasons={"TICK-A1B2C3": DESC})


# Durabilidad.


async def test_si_se_corta_despues_de_crear_reanudar_devuelve_el_mismo_ticket(deps_with, tmp_path):
    class Killed(BaseException):
        """El proceso muere: no es un error que el nodo pueda manejar."""

    db = tmp_path / "tickets.db"
    async with TicketClient(db) as client:

        class DiesAfterCreate:
            async def call(self, tool, arguments):
                await client.call(tool, arguments)
                raise Killed

        saver = InMemorySaver()
        deps = deps_with([create()], tickets=DiesAfterCreate())
        graph = build_specialist(deps, saver)
        await graph.ainvoke(request(deps), CONFIG)
        with pytest.raises(Killed):
            await graph.ainvoke(Command(resume=True), CONFIG)

        again = deps_with([text("Creado")], tickets=client)
        s = await build_specialist(again, saver).ainvoke(None, CONFIG)
    with contextlib.closing(sqlite3.connect(db)) as conn:
        ids = [row[0] for row in conn.execute("SELECT ticket_id FROM tickets")]
    assert s["stop_reason"] == "respuesta" and s["created_tickets"] == ids and len(ids) == 1


@pytest.mark.parametrize("first", [
    lambda: [create(), FatalLLMError("clave inválida")],  # terminó cortada, con un ticket creado
    lambda: [create()],  # quedó en pausa, sin contestar
], ids=["terminada", "en_pausa"])
async def test_reusar_el_hilo_empieza_de_cero(first, deps_with, tmp_path):
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db")) as saver:
        script = first()
        deps = deps_with(script)
        graph = build_specialist(deps, saver)
        await graph.ainvoke(request(deps), CONFIG)
        if len(script) > 1:
            assert (await graph.ainvoke(Command(resume=True), CONFIG))["stop_reason"] == "error"

        again = deps_with([tool("search_docs", query="x"), text("14 días")])
        s = await build_specialist(again, saver).ainvoke(request(again), CONFIG)
    assert again.llm.calls[0]["messages"] == [{"role": "user", "content": "¿Vacaciones?"}]
    assert (s["stop_reason"], s["answer"]) == ("respuesta", "14 días")
    assert (s["tools_used"], s["created_tickets"], s["decisions"]) == (["search_docs"], [], {})
    assert s["budget"]["steps"] == 2


async def test_reusar_el_hilo_no_hereda_las_otras_areas(deps_with):
    saver, base = InMemorySaver(), load_prompt(PROMPT_VERSIONS["IT"]).system
    deps = deps_with([text("a"), text("b")])
    graph = build_specialist(deps, saver)
    await graph.ainvoke({**request(deps), "other_domains": ["HR"]}, CONFIG)
    await graph.ainvoke(request(deps), CONFIG)
    first, second = (call["system"] for call in deps.llm.calls)
    assert first.startswith(base) and "Recursos Humanos" in first.removeprefix(base)
    assert second == base


class ParentState(TypedDict, total=False):
    outputs: Annotated[list[dict], operator.add]


def parent_graph(deps, saver):
    """Como lo va a usar el grafo principal: una rama por dominio, cada una invoca el subgrafo."""
    specialist = build_specialist(deps)

    async def branch(payload):
        return {"outputs": [await specialist.ainvoke(payload)]}

    graph = StateGraph(ParentState)
    graph.add_node("branch", branch)
    graph.add_conditional_edges(
        START, lambda _state: [Send("branch", request(deps, d)) for d in ("HR", "IT")], ["branch"]
    )
    graph.add_edge("branch", END)
    return graph.compile(checkpointer=saver)


async def test_ramas_en_paralelo_con_pausa_y_reanudacion_desde_disco(deps_with, tmp_path):
    db = str(tmp_path / "checkpoints.db")
    deps = deps_with([])
    deps.llm = RoleLLM(HR=[text("14 días")], IT=[create()])
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        paused = await parent_graph(deps, saver).ainvoke({}, CONFIG)
    assert [p.value for p in paused["__interrupt__"]] == [{"category": "IT", "description": DESC}]
    assert deps.tickets.calls == []

    # Otro proceso: grafo, dependencias y conexión nuevos. HR no tiene guion: si se repite, falla.
    later = deps_with([])
    later.llm = RoleLLM(HR=[], IT=[text("Creado")])
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        s = await parent_graph(later, saver).ainvoke(Command(resume=True), CONFIG)
    assert [(o["domain"], o["stop_reason"], o["answer"]) for o in s["outputs"]] == [
        ("HR", "respuesta", "14 días"), ("IT", "respuesta", "Creado"),
    ]
    assert len(later.tickets.calls) == 1
    assert s["outputs"][1]["budget"]["steps"] == 2
