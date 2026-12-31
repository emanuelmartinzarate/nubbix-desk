"""Grafo principal: ruta, especialistas en paralelo, partes faltantes, merge y pausa por confirmación."""

import dataclasses
import json
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from agents import graph as graph_module
from agents.graph import build_graph, resume_query, run_query
from agents.merge import PROMPT_VERSION as MERGE_VERSION
from agents.specialist import PROMPT_VERSIONS
from desk.budget import BudgetExceeded
from desk.llm import FatalLLMError, TransientLLMError
from desk.mcp_client import ToolBackendError
from desk.prompts import load_prompt
from desk.result import STOP_MESSAGES, UNCONFIRMED_TICKET, stop_answer, tells_rejection, ticket_notes
from fakes import DESC, USER, FakeTickets, RoleLLM, create, routed, text, tool, turn
from mcp_server.validation import InvalidInput

QUERY = "Tengo dos dudas distintas"
MISSING_FINANCE = "No pude completar la parte de Finance."
TICKET_ID = "TICK-A1B2C3"
CREATED = f"El ticket {TICKET_ID} sí quedó creado."
CREATED_WHY = f"El ticket {TICKET_ID} («{DESC}») sí quedó creado."
REJECTED = "El ticket que rechazaste no se creó."
SPLIT = "No pude integrar las respuestas en una sola, así que van por separado."


@pytest.fixture
def run(deps_with):
    """Corre una consulta con un guion por rol. Devuelve el resultado y las dependencias."""

    async def go(*, parallel=True, saver=None, tickets=None, delay_s=0.0, overrides=None, **scripts):
        deps = deps_with([], tickets=tickets, **(overrides or {}))
        deps.llm = RoleLLM(delay_s=delay_s, **scripts)
        result = await run_query(QUERY, USER, deps, saver or InMemorySaver(), parallel=parallel)
        json.dumps(result.to_dict())
        return result, deps

    return go


async def resume(deps, saver, thread_id: str, approve: bool) -> dict:
    """Reanuda a mano: el estado final del grafo."""
    config = {"configurable": {"thread_id": thread_id}}
    return await build_graph(deps, saver).ainvoke(Command(resume=approve), config)


# Ruta.


async def test_ruta_vacia_es_fuera_de_alcance(run):
    r, deps = await run(router=[routed()])
    assert (r.stop_reason, r.route, r.steps, r.tools_used) == ("fuera_de_alcance", [], 1, [])
    assert r.answer == STOP_MESSAGES["fuera_de_alcance"]
    assert deps.llm.roles == ["router"]


@pytest.mark.parametrize("script,steps", [
    ([text("no es json"), text("tampoco")], 2),
    ([FatalLLMError("detalle interno")], 0),
    ([TransientLLMError("detalle interno")], 0),
    ([RuntimeError("detalle interno")], 0),
], ids=["salida_invalida", "fatal", "transitorio_agotado", "inesperado"])
async def test_si_falla_el_router_es_error_sin_ruta(script, steps, run, caplog):
    r, deps = await run(router=script, overrides={"api_max_retries": 0})
    assert (r.stop_reason, r.route, r.steps, r.answer) == ("error", None, steps, STOP_MESSAGES["error"])
    assert set(deps.llm.roles) == {"router"}
    assert "router" in caplog.text


async def test_el_router_cortado_por_presupuesto_informa_su_motivo(run):
    r, _ = await run(router=[text("no es json", cost_usd=0.03)])
    assert (r.stop_reason, r.route, r.steps, r.cost_usd) == ("max_costo", None, 1, 0.03)
    assert r.answer == STOP_MESSAGES["max_costo"]


# Un dominio.


async def test_un_dominio_pasa_sin_merge(run):
    r, deps = await run(router=[routed("HR", cost_usd=0.001)], HR=[text("14 días", cost_usd=0.002)])
    assert (r.stop_reason, r.route, r.answer, r.steps) == ("respuesta", ["HR"], "14 días", 2)
    assert (r.query, r.cost_usd, r.trace_id) == (QUERY, pytest.approx(0.003), None)
    assert deps.llm.roles == ["router", "HR"]


async def test_un_dominio_usa_todo_el_presupuesto_restante(run):
    searches = [tool("search_docs", query=f"tema {i}") for i in range(3)]
    r, _ = await run(router=[routed("HR")], HR=[*searches, text("listo")], overrides={"max_steps": 5})
    assert (r.stop_reason, r.steps, r.tools_used) == ("respuesta", 5, ["search_docs"])


async def test_un_dominio_cortado_da_el_mensaje_fijo(run):
    r, _ = await run(router=[routed("Finance")], Finance=[FatalLLMError("x")])
    assert (r.stop_reason, r.answer, r.route) == ("error", STOP_MESSAGES["error"], ["Finance"])


# Dos o tres dominios.


@pytest.mark.parametrize("parallel", [True, False])
async def test_dos_dominios_se_integran(parallel, run):
    r, deps = await run(
        parallel=parallel, router=[routed("Finance", "HR", cost_usd=0.001)],
        HR=[tool("search_docs", query="x"), text("Parte HR", cost_usd=0.002)],
        Finance=[text("Parte Finance", cost_usd=0.003)], merge=[text(" Todo junto ", cost_usd=0.004)],
    )
    assert (r.stop_reason, r.answer, r.route) == ("respuesta", "Todo junto", ["HR", "Finance"])
    assert (r.steps, r.cost_usd) == (5, pytest.approx(0.010))
    [call] = [c for role, c in deps.llm.calls if role == "merge"]
    assert call["system"] == load_prompt(MERGE_VERSION).system
    assert call["model"] == deps.settings.merge_model and not call["tools"]
    assert json.loads(call["messages"][0]["content"]) == {
        "consulta": QUERY,
        "partes": [{"area": "HR", "texto": "Parte HR"}, {"area": "Finance", "texto": "Parte Finance"}],
        "hechos_tickets": [], "areas_cortadas": [],
    }


async def test_herramientas_sin_repetir_en_el_orden_de_los_dominios(run):
    r, _ = await run(
        router=[routed("IT", "Finance")], merge=[text("ok")],
        IT=[tool("get_ticket_status", ticket_id=TICKET_ID), tool("search_docs", query="x"), text("a")],
        Finance=[tool("search_docs", query="x"), text("b")],
    )
    assert r.tools_used == ["get_ticket_status", "search_docs"]


async def test_en_paralelo_las_ramas_corren_a_la_vez(run):
    async def timed(parallel: bool) -> float:
        start = time.monotonic()
        await run(
            delay_s=0.2, parallel=parallel, router=[routed("HR", "Finance")], HR=[text("a")],
            Finance=[text("b")], merge=[text("ab")],
        )
        return time.monotonic() - start

    assert await timed(parallel=True) < 0.35
    assert await timed(parallel=False) >= 0.4


@pytest.mark.parametrize("parallel,low,high", [(True, 0.19, 0.35), (False, 0.39, 10)])
async def test_el_tiempo_cobrado_es_el_maximo_o_la_suma(parallel, low, high, deps_with):
    deps = deps_with([])
    deps.llm = RoleLLM(
        delay_s=0.2, router=[routed("HR", "Finance")], HR=[text("a")], Finance=[text("b")],
        merge=[text("ab")],
    )
    saver = InMemorySaver()
    r = await run_query(QUERY, USER, deps, saver, parallel=parallel)
    s = await build_graph(deps, saver).aget_state({"configurable": {"thread_id": r.thread_id}})
    assert low <= s.values["budget"]["elapsed_s"] < high


@pytest.mark.parametrize("parallel,stop_reason", [(True, "respuesta"), (False, "max_tiempo")])
async def test_en_secuencia_el_tiempo_restante_se_reparte(parallel, stop_reason, run):
    # Finance hace 4 llamadas de 0,2 s: entran en lo que le toca en paralelo (1,5 s menos la reserva
    # del merge), pero no en la mitad que le toca en secuencia. Los argumentos son inválidos a propósito: ninguna llega a buscar.
    finance = [tool("search_docs", otro=str(i)) for i in range(3)] + [text("b")]
    r, _ = await run(
        parallel=parallel, delay_s=0.2, router=[routed("HR", "Finance")], HR=[text("a")], Finance=finance,
        merge=[text("ab")], overrides={"max_seconds": 1.5},
    )
    assert r.stop_reason == stop_reason


@pytest.mark.parametrize("parallel", [True, False])
async def test_una_rama_lenta_no_deja_al_merge_sin_tiempo(parallel, run):
    slow = [tool("search_docs", otro=str(i)) for i in range(20)]  # argumentos inválidos: no busca
    r, deps = await run(
        parallel=parallel, delay_s={"Finance": 0.1}, router=[routed("HR", "IT", "Finance")], HR=[text("a")],
        IT=[text("b")], Finance=slow, merge=[text("a y b")], overrides={"max_seconds": 2, "max_steps": 90},
    )
    assert (r.answer, r.stop_reason) == (f"a y b\n\n{MISSING_FINANCE}", "max_tiempo")
    assert deps.llm.roles[-1] == "merge"


async def test_cada_rama_sabe_que_otras_areas_contestan(run):
    _, deps = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("a")], IT=[text("b")], Finance=[text("c")],
        merge=[text("abc")],
    )
    calls = dict(deps.llm.calls)
    areas = {"HR": "Recursos Humanos", "IT": "IT", "Finance": "Finanzas"}
    scopes = areas | {"IT": "IT y por los tickets de toda la empresa"}
    for domain, area in areas.items():
        base = load_prompt(PROMPT_VERSIONS[domain]).system
        extra = calls[domain]["system"].removeprefix(base)
        flat = " ".join(extra.split())
        assert f"Vos contestás por {scopes[domain]}." in flat  # el alcance de IT suma los tickets
        assert [other for other in areas.values() if f"- {other}: " in extra] == [
            other for other in areas.values() if other != area
        ]
        assert "{" not in extra
        assert calls[domain]["messages"] == [{"role": "user", "content": QUERY}]


async def test_con_varios_dominios_los_tickets_son_siempre_de_it(run):
    _, deps = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("a")], IT=[text("b")], Finance=[text("c")],
        merge=[text("abc")],
    )
    systems = {
        domain: " ".join(call["system"].removeprefix(load_prompt(PROMPT_VERSIONS[domain]).system).split())
        for domain, call in deps.llm.calls if domain in PROMPT_VERSIONS
    }
    mine = "crear un ticket o consultar uno es siempre tuyo, sea cual sea su tema"
    assert mine in systems["IT"] and "Si el mensaje no pide un ticket, no crees ninguno" in systems["IT"]
    for domain, area in [("HR", "Recursos Humanos"), ("Finance", "Finanzas")]:
        assert mine not in systems[domain]
        rule = f"Los pedidos de crear o consultar un ticket los atiende IT, aunque el tema sea de {area}"
        assert rule in systems[domain] and "no se creó ningún ticket" not in systems[domain]


async def test_sin_it_en_la_ruta_no_se_dice_que_it_atiende_el_ticket(run):
    _, deps = await run(
        router=[routed("HR", "Finance")], HR=[text("a")], Finance=[text("b")], merge=[text("ab")],
    )
    for domain in ("HR", "Finance"):
        system = " ".join(dict(deps.llm.calls)[domain]["system"].split())
        assert "los atiende IT" not in system
        assert "no se creó ningún ticket y que lo puede pedir en una consulta aparte" in system


async def test_al_reanudar_el_prompt_es_el_mismo_que_antes_de_la_pausa(run, tmp_path):
    db = str(tmp_path / "checkpoints.db")
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        r, deps = await paused(run, saver)
    before = dict(deps.llm.calls)["IT"]["system"]
    deps.llm = RoleLLM(IT=[text("Creado")], merge=[text("ok")])
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await resume(deps, saver, r.thread_id, True)
    assert dict(deps.llm.calls)["IT"]["system"] == before != load_prompt(PROMPT_VERSIONS["IT"]).system


async def test_con_un_solo_dominio_el_prompt_no_cambia(run):
    _, deps = await run(router=[routed("HR")], HR=[text("a")])
    assert dict(deps.llm.calls)["HR"]["system"] == load_prompt(PROMPT_VERSIONS["HR"]).system


# Partes que faltan.


async def test_una_rama_cortada_deja_la_otra_y_avisa(run):
    r, deps = await run(router=[routed("HR", "Finance")], HR=[text("14 días")], Finance=[FatalLLMError("x")])
    assert r.answer == f"14 días\n\n{MISSING_FINANCE}"
    assert (r.stop_reason, r.steps) == ("error", 2)
    assert "merge" not in deps.llm.roles


async def test_tres_ramas_y_una_cortada_integra_las_otras_dos(run):
    r, _ = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("a")], IT=[text("b")],
        Finance=[tool("search_docs", query="x"), tool("search_docs", query="x")], merge=[text("a y b")],
    )
    assert (r.answer, r.stop_reason) == (f"a y b\n\n{MISSING_FINANCE}", "llamada_repetida")


async def test_dos_cortadas_manda_el_motivo_de_la_primera_segun_domains(run):
    r, _ = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("a")],
        IT=[tool("search_docs", query="x"), tool("search_docs", query="x")], Finance=[FatalLLMError("x")],
    )
    assert r.answer == f"a\n\nNo pude completar la parte de IT. {MISSING_FINANCE}"
    assert r.stop_reason == "llamada_repetida"


async def test_todas_cortadas_da_el_mensaje_fijo_sin_merge(run):
    r, deps = await run(
        router=[routed("HR", "Finance")], Finance=[FatalLLMError("x")],
        HR=[tool("search_docs", query="x"), tool("search_docs", query="x")],
    )
    assert (r.stop_reason, r.answer) == ("llamada_repetida", STOP_MESSAGES["llamada_repetida"])
    assert "merge" not in deps.llm.roles


async def test_un_error_que_escapa_del_especialista_no_tira_la_otra_rama(run, monkeypatch, caplog):
    from agents import specialist

    def broken(calls, toolbox):
        raise RuntimeError("detalle interno")

    # La tercera vez es en el nodo de herramientas, que no espera que falle.
    calls = iter([({}, None)] * 2)
    monkeypatch.setattr(specialist, "review_calls", lambda c, t: next(calls, None) or broken(c, t))
    r, _ = await run(
        router=[routed("HR", "Finance")], HR=[text("14 días")], Finance=[tool("search_docs", query="x")],
    )
    assert (r.answer, r.stop_reason) == (f"14 días\n\n{MISSING_FINANCE}", "error")
    assert r.steps == 3  # lo que gastó la rama antes de fallar también se cobra
    assert "detalle interno" in caplog.text


# Merge que falla.


@pytest.mark.parametrize("merge,stop_reason,steps", [
    ([FatalLLMError("x")], "error", 3), ([TransientLLMError("x")], "error", 3),
    ([RuntimeError("x")], "error", 3),
    ([text(" \n")], "error", 4), ([text("a medi", truncated=True)], "error", 4),
], ids=["fatal", "transitorio", "inesperado", "vacio", "truncado"])
async def test_si_falla_el_merge_el_codigo_junta_las_partes(merge, stop_reason, steps, run):
    r, _ = await run(
        router=[routed("HR", "Finance")], HR=[text("Parte uno")], Finance=[text("Parte dos")], merge=merge,
        overrides={"api_max_retries": 0},
    )
    assert (r.stop_reason, r.steps) == (stop_reason, steps)
    assert "No pude integrar" in r.answer
    assert "HR:\nParte uno" in r.answer and "Finance:\nParte dos" in r.answer


async def test_si_fallan_una_rama_y_el_merge_manda_el_motivo_del_merge(run):
    r, _ = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("Parte uno")], IT=[text("Parte dos")],
        Finance=[tool("search_docs", query="x"), tool("search_docs", query="x")], merge=[FatalLLMError("x")],
    )
    assert r.stop_reason == "error"  # el de la rama es llamada_repetida
    assert "HR:\nParte uno" in r.answer and "IT:\nParte dos" in r.answer
    assert r.answer.endswith(MISSING_FINANCE)


async def test_sin_presupuesto_para_el_merge_se_juntan_las_partes(run):
    r, deps = await run(
        router=[routed("HR", "Finance")], HR=[text("Parte uno", cost_usd=0.03)], Finance=[text("Parte dos")],
        merge=[text("no llega")],
    )
    assert r.stop_reason == "max_costo" and "Parte uno" in r.answer and "Parte dos" in r.answer
    assert "merge" not in deps.llm.roles


# Tickets y confirmación.


async def paused(run, saver, *, it=(), **kw):
    return await run(
        saver=saver, router=[routed("IT", "Finance", cost_usd=0.001)],
        IT=[dataclasses.replace(create(), cost_usd=0.002), *it],
        Finance=[tool("search_docs", query="x"), text("Día 5", cost_usd=0.003)], **kw,
    )


@pytest.mark.parametrize("parallel", [True, False])
async def test_con_una_confirmacion_pendiente_devuelve_lo_que_va_y_no_integra(parallel, run):
    r, deps = await paused(run, InMemorySaver(), parallel=parallel)
    assert (r.stop_reason, r.route) == ("pendiente_confirmacion", ["IT", "Finance"])
    assert "IT" in r.answer and DESC in r.answer and r.thread_id
    # También cuenta la rama que ya terminó.
    assert (r.steps, r.cost_usd, r.tools_used) == (4, pytest.approx(0.006), ["search_docs"])
    assert deps.tickets.calls == [] and "merge" not in deps.llm.roles


async def test_la_pausa_espera_y_cobra_a_la_rama_que_sigue_corriendo(run):
    saver = InMemorySaver()
    # IT queda en pausa enseguida, con Finance todavía en su primera llamada.
    r, deps = await paused(run, saver, delay_s={"Finance": 0.1})
    assert (r.stop_reason, r.steps, r.cost_usd) == ("pendiente_confirmacion", 4, pytest.approx(0.006))
    config = {"configurable": {"thread_id": r.thread_id}}
    [finance] = (await build_graph(deps, saver).aget_state(config)).values["outputs"]
    assert (finance["domain"], finance["answer"]) == ("Finance", "Día 5")
    assert finance["elapsed_s"] >= 0.19


async def test_al_reanudar_no_se_pierde_el_gasto_ni_se_repite_nada(run, tmp_path):
    db = str(tmp_path / "checkpoints.db")
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        r, deps = await paused(run, saver)
    deps.llm = RoleLLM(IT=[text(f"Creé {TICKET_ID}")], merge=[text(f"Creé {TICKET_ID}. Día 5")])
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        s = await resume(deps, saver, r.thread_id, True)
    assert (s["stop_reason"], s["answer"]) == ("respuesta", f"Creé {TICKET_ID}. Día 5")
    assert (s["budget"]["steps"], s["budget"]["cost_usd"]) == (6, pytest.approx(0.006))
    assert deps.llm.roles == ["IT", "merge"] and len(deps.tickets.calls) == 1


CANNOT_CREATE = "Día 5. No puedo crear el ticket desde acá."


def merge_payload(deps) -> dict:
    [call] = [c for role, c in deps.llm.calls if role == "merge"]
    return json.loads(call["messages"][0]["content"])


@pytest.mark.parametrize("approve,it,fact", [
    # El texto de IT no nombra el ID ni el rechazo: los hechos no salen de ahí.
    (True, "Listo", {"estado": "creado", "ticket": TICKET_ID, "motivo": DESC}),
    (False, "Entendido", {"estado": "rechazado"}),
], ids=["creado", "rechazado"])
async def test_el_merge_recibe_lo_que_paso_con_el_ticket(approve, it, fact, run):
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, router=[routed("IT", "Finance")], IT=[create(), text(it)],
        Finance=[text(CANNOT_CREATE)], merge=[text(f"Ticket {TICKET_ID}. Día 5")],
    )
    s = await resume(deps, saver, r.thread_id, approve)
    assert s["stop_reason"] == "respuesta"
    assert merge_payload(deps) == {
        "consulta": QUERY,
        "partes": [{"area": "IT", "texto": it}, {"area": "Finance", "texto": CANNOT_CREATE}],
        "hechos_tickets": [fact], "areas_cortadas": [],
    }


async def three_paused(run, saver, it, **kw):
    """HR y Finance contestan; IT pide un ticket y después sigue con `it`."""
    return await run(
        saver=saver, router=[routed("HR", "IT", "Finance")], HR=[text("14 días")], IT=[create(), *it],
        Finance=[text("Día 5")], merge=[text("14 días. Día 5")], **kw,
    )


async def test_el_merge_se_entera_de_un_alta_sin_confirmar(run):
    tickets, saver = FakeTickets(), InMemorySaver()
    tickets.reply = ToolBackendError("timeout")
    r, deps = await three_paused(run, saver, [], tickets=tickets)
    s = await resume(deps, saver, r.thread_id, True)
    assert merge_payload(deps)["hechos_tickets"] == [{"estado": "sin_confirmar"}]
    assert "No pude confirmar si el ticket quedó creado" in s["answer"]


async def test_el_merge_sabe_que_areas_se_cortaron(run):
    """Lo que no contestó un área cortada lo avisa el código; lo que nadie contestó, el merge."""
    _, deps = await run(
        router=[routed("HR", "IT", "Finance")], HR=[text("a")], IT=[text("b")], Finance=[text("")],
        merge=[text("ab")],
    )
    assert merge_payload(deps)["areas_cortadas"] == ["Finance"]


NOT_MINE = "Eso no es de mi área."


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("approve", [True, False])
async def test_el_merge_recibe_a_it_y_su_ticket_aunque_nadie_conteste_nada(
    approve, parallel, run
):
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, parallel=parallel, router=[routed("IT", "Finance")], IT=[create(), text("Listo, eso es todo.")],
        Finance=[text(NOT_MINE)], merge=[text("Integrado")],
    )
    s = await resume(deps, saver, r.thread_id, approve)
    facts = [{"estado": "creado", "ticket": TICKET_ID, "motivo": DESC}] if approve else [{"estado": "rechazado"}]
    payload = merge_payload(deps)
    assert payload["hechos_tickets"] == facts
    assert [p["area"] for p in payload["partes"]] == ["IT", "Finance"]  # ninguna rama terminada se descarta
    assert (TICKET_ID in s["answer"]) == approve


def test_un_ticket_sin_motivo_guardado_no_manda_la_clave_vacia():
    """Una pausa guardada por una versión anterior no lo tiene."""
    output = {
        "domain": "IT", "stop_reason": "respuesta", "created_tickets": [TICKET_ID], "rejected_tickets": 0,
        "unconfirmed_ticket": False,
    }
    for extra in ({}, {"ticket_reasons": {}}):
        assert graph_module._ticket_facts([output | extra]) == [{"estado": "creado", "ticket": TICKET_ID}]


async def test_dos_tickets_dan_dos_hechos(run):
    saver = InMemorySaver()
    r, deps = await three_paused(run, saver, [create(category="HR"), text("Listo")])
    s = await resume(deps, saver, r.thread_id, True)
    assert s["__interrupt__"]
    await resume(deps, saver, r.thread_id, False)
    assert merge_payload(deps)["hechos_tickets"] == [
        {"estado": "creado", "ticket": TICKET_ID, "motivo": DESC}, {"estado": "rechazado"},
    ]


async def test_un_rechazo_se_avisa_si_it_se_corta_despues(run):
    saver = InMemorySaver()
    r, deps = await three_paused(run, saver, [FatalLLMError("x")])
    s = await resume(deps, saver, r.thread_id, False)
    assert s["answer"] == f"14 días. Día 5\n\nNo pude completar la parte de IT. {REJECTED}"
    # Lo cuenta el código: si además lo supiera el merge, saldría dos veces.
    assert merge_payload(deps)["hechos_tickets"] == []


async def test_un_rechazo_se_avisa_si_it_se_corta_y_falla_el_merge(run):
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, router=[routed("HR", "IT", "Finance")], HR=[text("14 días")],
        IT=[create(), FatalLLMError("x")], Finance=[text("Día 5")], merge=[FatalLLMError("x")],
    )
    s = await resume(deps, saver, r.thread_id, False)
    assert s["answer"].count("no se creó") == 1 and s["answer"].endswith(REJECTED)


async def test_un_rechazo_se_avisa_aunque_se_corten_todas(run):
    saver = InMemorySaver()
    r, deps = await run(saver=saver, router=[routed("IT")], IT=[create(), FatalLLMError("x")])
    s = await resume(deps, saver, r.thread_id, False)
    assert s["answer"] == f"{STOP_MESSAGES['error']} {REJECTED}"


async def test_si_it_contesta_el_rechazo_no_se_agrega(run):
    saver, told = InMemorySaver(), "No se creó el ticket porque lo rechazaste."
    r, deps = await run(saver=saver, router=[routed("IT")], IT=[create(), text(told)])
    assert (await resume(deps, saver, r.thread_id, False))["answer"] == told


TWO_REJECTED = "Los 2 tickets que rechazaste no se crearon."


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("approvals,script,answer", [
    ([False], {"IT": [text("Listo.")]}, f"Listo.\n\n{REJECTED}"),
    ([True], {"IT": [text("Listo.")]}, f"Listo.\n\n{CREATED_WHY}"),
    ([False, False], {"IT": [create(category="HR"), text("Listo.")]}, f"Listo.\n\n{TWO_REJECTED}"),
    ([False, False], {"IT": [create(category="HR"), text("El ticket no se creó.")]},
     f"El ticket no se creó.\n\n{TWO_REJECTED}"),
    ([True, False], {"IT": [create(category="HR"), text(f"Creé {TICKET_ID}.")]},
     f"Creé {TICKET_ID}.\n\n{REJECTED}"),
    ([True], {"IT": [FatalLLMError("x")]}, f"{STOP_MESSAGES['error']} {CREATED_WHY}"),
    ([False], {"IT": [text("Listo.")], "Finance": [text("Día 5")], "merge": [text("Día 5")]},
     f"Día 5\n\n{REJECTED}"),
    ([False], {"IT": [text("Listo.")], "Finance": [text("Día 5")], "merge": [text("El ticket no se creó. Día 5")]},
     "El ticket no se creó. Día 5"),
    ([True], {"IT": [text("Listo.")], "Finance": [text("Día 5")], "merge": [text(f"{TICKET_ID}. Día 5")]},
     f"{TICKET_ID}. Día 5"),
    ([False], {"IT": [FatalLLMError("x")], "Finance": [FatalLLMError("x")]},
     f"{STOP_MESSAGES['error']} {REJECTED}"),
    # Que otra área diga que no se creó ningún ticket no cuenta el rechazo de IT.
    ([False], {"IT": [text("Listo.")], "Finance": [text("No se creó ningún ticket.")], "merge": [FatalLLMError("x")]},
     f"{SPLIT}\n\nIT:\nListo.\n\nFinance:\nNo se creó ningún ticket.\n\n{REJECTED}"),
], ids=[
    "solo_it_rechazo", "solo_it_creado", "dos_rechazos", "dos_rechazos_uno_contado", "creado_y_rechazo", "corte",
    "merge_omite", "merge_cuenta", "merge_nombra_creado", "todas_cortadas", "lo_dice_otra_area",
])
async def test_ningun_resultado_de_un_ticket_se_calla(approvals, script, answer, parallel, run):
    saver, script = InMemorySaver(), {role: list(steps) for role, steps in script.items()}
    script["IT"].insert(0, create())
    route = [domain for domain in ("IT", "Finance") if domain in script]
    r, deps = await run(saver=saver, parallel=parallel, router=[routed(*route)], **script)
    for approve in approvals:
        s = await resume(deps, saver, r.thread_id, approve)
    assert s["answer"] == answer


@pytest.mark.parametrize("told", [
    "El ticket no se creó porque lo rechazaste. Si querés, lo intento de nuevo.",
    "**No se creó el ticket** por el reintegro del hotel, porque lo rechazaste.",
    "Sí: el ticket por el reintegro del hotel no se creó, porque no aprobaste su creación.",
    "Sobre el hotel: no se creó ningún ticket, porque cancelaste la creación.",
    "No creé el ticket.", "No pude crear el ticket porque lo rechazaste.", "Rechazaste el ticket.",
    "No aprobaste la creación del ticket.",
    "El ticket fue rechazado.", "El ticket quedó cancelado.", "El ticket que rechazaste no se creó.",
    f"Creé {TICKET_ID}. El otro ticket no se creó.",
])
def test_reconoce_un_rechazo_ya_contado(told):
    assert tells_rejection(told)
    assert not tells_rejection(told, 2)  # en singular no alcanza para dos


@pytest.mark.parametrize("silent", [
    "Listo.", "", "Lo rechazaste.", "No se creó.", f"El ticket {TICKET_ID} quedó creado.",
    "Finanzas puede rechazar el reintegro.", "El reintegro fue rechazado: abrí un ticket.",
    "Rechazaste la factura, así que hace falta un ticket.", "No se creó el usuario porque falta el ticket.",
    "Si no se creó el ticket, avisá a IT.", "¿No se creó el ticket?", "Todavía no se creó ningún ticket.",
    "No se creó ningún ticket todavía; si querés, lo abro.", "Por ahora no se creó ningún ticket.",
    "No puedo confirmar que no se creó el ticket.", f"El ticket {TICKET_ID} fue rechazado por IT.",
    "El ticket fue rechazado por el proveedor.", "No se creó ningún otro ticket.",
    "El ticket no se crea hasta que lo apruebes.", "El ticket dice que el usuario no se creó.",
    "Abrí un ticket por el usuario que no se creó.", "Hay un ticket por el reintegro que fue rechazado.",
])
def test_ante_la_duda_el_rechazo_no_esta_contado(silent):
    assert not tells_rejection(silent)


@pytest.mark.parametrize("told", [
    "Los 2 tickets que rechazaste no se crearon.", "No se crearon los tickets porque los rechazaste.",
    "No se creó ninguno de los dos tickets.", "Rechazaste los dos tickets.",
])
def test_dos_rechazos_se_cuentan_en_plural(told):
    assert tells_rejection(told, 2)

async def test_si_el_merge_omite_el_ticket_creado_lo_agrega_el_codigo(run):
    saver = InMemorySaver()
    r, deps = await paused(run, saver, it=[text(f"Creé {TICKET_ID}")], merge=[text("Listo. Día 5")])
    s = await resume(deps, saver, r.thread_id, True)
    assert (s["answer"], s["stop_reason"]) == (f"Listo. Día 5\n\n{CREATED_WHY}", "respuesta")


# Sin merge que integre, el código cuenta lo que pasó con cada ticket según el estado. Un creado se da por
# contado si el texto ya trae el ID y el motivo; un rechazo, si su área dice claramente que no se creó.


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("failure", ["error", "max_costo", "max_tiempo"])
@pytest.mark.parametrize("approve,it,note", [
    (True, "Listo.", CREATED_WHY),
    (True, f"Creé {TICKET_ID}.", CREATED_WHY),
    (True, f"Creé {TICKET_ID}: {DESC.upper()}", None),
    (False, "Listo.", REJECTED),
    (False, "Finanzas puede rechazar el reintegro.", REJECTED),
    (False, "No se creó el ticket porque lo rechazaste.", None),
], ids=["creado_omitido", "creado_sin_motivo", "creado_completo", "omitido", "otro_rechazo", "contado"])
async def test_si_falla_el_merge_se_cuenta_lo_que_paso_con_el_ticket(
    approve, it, note, failure, parallel, run, monkeypatch
):
    if failure == "max_tiempo":
        async def late(*_):
            raise BudgetExceeded("max_tiempo")
        monkeypatch.setattr(graph_module, "merge_parts", late)
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, parallel=parallel, router=[routed("IT", "Finance")], IT=[create(), text(it)],
        Finance=[text("Día 5", cost_usd=0.03 if failure == "max_costo" else 0.0)], merge=[FatalLLMError("x")],
    )
    s = await resume(deps, saver, r.thread_id, approve)
    assert s["stop_reason"] == failure
    assert s["answer"] == "\n\n".join([SPLIT, f"IT:\n{it}", "Finance:\nDía 5", *([note] if note else [])])


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("approve,it,note", [
    (True, "Listo.", f" {CREATED_WHY}"), (True, f"Creé {TICKET_ID}: {DESC}", ""),
    (False, "Listo.", f" {REJECTED}"), (False, "Lo rechazaste.", f" {REJECTED}"), (False, "El ticket no se creó.", ""),
])
async def test_si_solo_queda_la_parte_de_it_se_cuenta_lo_que_paso_con_el_ticket(
    approve, it, note, parallel, run
):
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, parallel=parallel, router=[routed("IT", "Finance")], IT=[create(), text(it)],
        Finance=[FatalLLMError("x")],
    )
    s = await resume(deps, saver, r.thread_id, approve)
    assert s["answer"] == f"{it}\n\n{MISSING_FINANCE}{note}"


async def test_si_falla_el_merge_se_cuentan_todos_los_tickets(run):
    """Uno creado y otro rechazado, y además un área cortada."""
    saver = InMemorySaver()
    r, deps = await run(
        saver=saver, router=[routed("HR", "IT", "Finance")], HR=[text("14 días")], Finance=[FatalLLMError("x")],
        IT=[create(), create(category="HR"), text("Listo.")],
        merge=[FatalLLMError("x")],
    )
    for approve in (True, False):
        s = await resume(deps, saver, r.thread_id, approve)
    assert s["answer"].endswith(f"Listo.\n\n{MISSING_FINANCE} {CREATED_WHY} {REJECTED}")


async def test_si_falla_el_merge_un_alta_sin_confirmar_se_dice_una_vez(run):
    tickets, saver = FakeTickets(), InMemorySaver()
    tickets.reply = ToolBackendError("timeout")
    r, deps = await run(
        saver=saver, tickets=tickets, router=[routed("HR", "IT", "Finance")], HR=[text("14 días")],
        IT=[create()], Finance=[text("Día 5")], merge=[FatalLLMError("x")],
    )
    s = await resume(deps, saver, r.thread_id, True)
    assert s["answer"].count(UNCONFIRMED_TICKET) == 1


def test_varios_rechazos_se_cuentan_en_una_frase():
    assert ticket_notes([], False, 2) == ["Los 2 tickets que rechazaste no se crearon."]


def test_el_motivo_del_ticket_va_en_una_linea_y_puede_faltar():
    """Lo escribió un modelo. En una pausa guardada por una versión anterior no está."""
    assert ticket_notes([TICKET_ID], False, reasons={TICKET_ID: "No\nanda"}) == [
        f"El ticket {TICKET_ID} («No anda») sí quedó creado."
    ]
    assert ticket_notes([TICKET_ID], False, reasons={}) == [CREATED]
    assert ticket_notes(["TICK-A", "TICK-B"], False, reasons={"TICK-B": "Mouse"}) == [
        "Los tickets TICK-A y TICK-B («Mouse») sí quedaron creados."
    ]


@pytest.mark.parametrize("answer,note", [(f"Creé {TICKET_ID}", ""), ("Listo", f"\n\n{CREATED_WHY}")])
async def test_un_dominio_que_omite_el_ticket_creado_lo_agrega_el_codigo(answer, note, run):
    saver = InMemorySaver()
    r, deps = await run(saver=saver, router=[routed("IT")], IT=[create(), text(answer)])
    s = await resume(deps, saver, r.thread_id, True)
    assert (s["answer"], s["stop_reason"]) == (f"{answer}{note}", "respuesta")


async def test_un_ticket_creado_en_una_rama_cortada_se_nombra(run):
    saver = InMemorySaver()
    r, deps = await paused(run, saver, it=[FatalLLMError("x")])
    s = await resume(deps, saver, r.thread_id, True)
    assert s["answer"] == f"Día 5\n\nNo pude completar la parte de IT. {CREATED_WHY}"


@pytest.mark.parametrize(
    "finance", [[text("Día 5")], [FatalLLMError("x")]], ids=["otra_bien", "todas_cortadas"]
)
async def test_un_alta_sin_confirmar_se_avisa(finance, run):
    tickets, saver = FakeTickets(), InMemorySaver()
    tickets.reply = ToolBackendError("timeout")
    r, deps = await run(
        saver=saver, tickets=tickets, router=[routed("IT", "Finance")], IT=[create()], Finance=finance,
    )
    s = await resume(deps, saver, r.thread_id, True)
    warning = stop_answer("error", [], unconfirmed_ticket=True).removeprefix(STOP_MESSAGES["error"]).strip()
    assert s["answer"].endswith(warning) and s["stop_reason"] == "error"


async def test_si_la_rama_falla_justo_despues_de_crear_se_avisa(run, monkeypatch):
    from agents import specialist

    def broken(*_args):
        raise RuntimeError("detalle interno")

    saver = InMemorySaver()
    r, deps = await paused(run, saver)
    monkeypatch.setattr(specialist, "tool_result_block", broken)
    s = await resume(deps, saver, r.thread_id, True)
    assert len(deps.tickets.calls) == 1 and s["stop_reason"] == "error"
    assert "No pude completar la parte de IT. No pude confirmar si el ticket quedó creado" in s["answer"]
    assert (s["budget"]["steps"], s["budget"]["cost_usd"]) == (4, pytest.approx(0.006))


class OnlyCreates(FakeTickets):
    """El server cae en todo lo que no sea crear."""

    async def call(self, tool, arguments):
        if tool != "create_ticket":
            raise ToolBackendError("server caído")
        return await super().call(tool, arguments)


@pytest.mark.parametrize("both", [False, True], ids=["solo_it", "dos_areas"])
@pytest.mark.parametrize("create_first", [True, False])
async def test_si_falla_otra_llamada_del_turno_el_ticket_no_queda_en_duda(create_first, both, tmp_path, run):
    """Si el alta terminó, se sabe que está; si la falla fue antes, nunca se mandó."""
    status = tool("get_ticket_status", ticket_id=TICKET_ID)
    calls = turn(create(), status) if create_first else turn(status, create())
    tickets = OnlyCreates()
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db")) as saver:
        r, deps = await run(
            saver=saver, tickets=tickets, router=[routed(*(["IT", "Finance"] if both else ["IT"]))],
            IT=[calls], Finance=[text("Día 5")],
        )
        final = await resume_query(r.thread_id, USER, True, deps, saver)
    assert final.stop_reason == "error" and len(tickets.calls) == create_first
    assert (CREATED_WHY in final.answer) is create_first
    assert UNCONFIRMED_TICKET not in final.answer


# Entrada, hilos y fallas del propio grafo.


@pytest.mark.parametrize("query,email", [("  ", USER), ("x" * 2001, USER), ("hola", "ana")])
async def test_entrada_invalida_no_llama_al_llm(query, email, deps_with):
    deps = deps_with([])
    with pytest.raises(InvalidInput):
        await run_query(query, email, deps, InMemorySaver())
    assert deps.llm.calls == []


async def test_cada_consulta_usa_su_propio_hilo(run):
    saver = InMemorySaver()
    first, _ = await run(saver=saver, router=[routed("HR")], HR=[text("a")])
    second, _ = await run(saver=saver, router=[routed("HR")], HR=[text("b")])
    assert first.thread_id != second.thread_id and (first.answer, second.answer) == ("a", "b")


async def test_si_falla_el_grafo_es_error_con_lo_gastado(run, monkeypatch, caplog):
    def broken(*_args):
        raise RuntimeError("detalle interno")

    monkeypatch.setattr(graph_module, "_assemble", broken)
    r, _ = await run(router=[routed("HR")], HR=[text("a")])
    assert (r.stop_reason, r.answer, r.route, r.steps) == ("error", STOP_MESSAGES["error"], ["HR"], 2)
    assert "detalle interno" in caplog.text


async def test_si_no_se_puede_guardar_el_estado_es_error(run, caplog):
    class Broken(InMemorySaver):
        async def aget_tuple(self, config):
            raise OSError("disco lleno")

    r, _ = await run(saver=Broken(), router=[routed("HR")], HR=[text("a")])
    assert (r.stop_reason, r.answer, r.route) == ("error", STOP_MESSAGES["error"], None)
    assert "disco lleno" in caplog.text
