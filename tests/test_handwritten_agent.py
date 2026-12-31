"""Loop de agente a mano: cada salida del loop, sin red ni claves."""

import asyncio
import contextlib
import dataclasses
import io
import json
import sqlite3
import time

import pytest

from agents import handwritten_agent
from agents.handwritten_agent import main, run_handwritten
from desk import deps as deps_module
from desk.config import ConfigError
from desk.inputs import validate_input
from desk.llm import FatalLLMError, TransientLLMError
from desk.mcp_client import TicketClient, ToolBackendError
from desk.rag.index_store import IndexNotFoundError
from desk.result import STOP_MESSAGES, stop_answer
from desk.tracing import NO_TRACES, Tracer
from fakes import DESC, SCENARIOS, TICKET, USER, FakeTickets, create, text, tool, turn
from mcp_server.validation import InvalidInput

REJECTED = "El empleado rechazó la creación del ticket"


async def never(_ticket):
    raise AssertionError("no se tenía que pedir confirmación")


def answering(value: bool, seen: list | None = None):
    async def confirm(ticket):
        if seen is not None:
            seen.append(ticket)
        return value

    return confirm


async def run(deps, confirm=never):
    return await run_handwritten("¿Vacaciones?", USER, deps, confirm)


def tool_results(deps, request: int = -1) -> list[dict]:
    """Los tool_result del último mensaje que recibió el modelo en ese pedido."""
    return deps.llm.calls[request]["messages"][-1]["content"]


@pytest.mark.parametrize("name", SCENARIOS)
async def test_escenarios(name, deps_with):
    scenario = SCENARIOS[name]
    asked = []
    confirm = never if scenario.approve is None else answering(scenario.approve, asked)
    deps = deps_with(scenario.script())
    r = await run(deps, confirm)
    created = [name for name, _ in deps.tickets.calls if name == "create_ticket"]
    assert scenario.expected() == {
        "stop_reason": r.stop_reason, "answer": r.answer, "steps": r.steps, "tools_used": r.tools_used,
        "confirmations": len(asked), "tickets": len(created),
    }


def test_hay_mensaje_para_cada_corte():
    cuts = {"max_pasos", "max_costo", "max_tiempo", "llamada_repetida", "error", "fuera_de_alcance"}
    assert set(STOP_MESSAGES) == cuts
    assert all("#it-help" in message for message in STOP_MESSAGES.values())


async def test_resultado_y_pedido_al_modelo(deps_with):
    deps = deps_with([tool("search_docs", query="vacaciones"), text(" 14 días ", cost_usd=0.001)])
    r = await run(deps)
    assert list(r.to_dict()) == [
        "query", "route", "answer", "tools_used", "steps", "stop_reason", "cost_usd", "trace_id",
        "thread_id",
    ]
    assert (r.query, r.route, r.answer, r.cost_usd, r.trace_id) == (
        "¿Vacaciones?", None, "14 días", 0.001, None,
    )
    assert len(r.thread_id) == 32
    first = deps.llm.calls[0]
    assert first["model"] == deps.settings.specialist_model
    assert first["messages"] == [{"role": "user", "content": "¿Vacaciones?"}]
    assert {t["name"] for t in first["tools"]} == {"search_docs", "create_ticket", "get_ticket_status"}
    assert "search_docs" in first["system"]


async def test_un_solo_mensaje_con_todos_los_resultados(deps_with):
    step = turn(tool("search_docs", query="vpn"), tool("search_docs"))
    deps = deps_with([step, text("ok")])
    await run(deps)
    messages = deps.llm.calls[1]["messages"]
    assert messages[1] == {"role": "assistant", "content": step.content}
    results = tool_results(deps)
    assert [b["tool_use_id"] for b in results] == [c.id for c in step.tool_calls]
    assert [b["is_error"] for b in results] == [False, True]
    assert all(b["type"] == "tool_result" for b in results)


@pytest.mark.parametrize("reason,overrides", [
    ("max_pasos", {"max_steps": 1}),
    ("max_costo", {"max_cost_usd": 0.001}),
])
async def test_cortes_de_presupuesto(reason, overrides, deps_with):
    first = dataclasses.replace(tool("search_docs", query="x"), cost_usd=0.002)
    deps = deps_with([first, text("no llega")], **overrides)
    r = await run(deps)
    assert (r.stop_reason, r.answer, r.steps) == (reason, STOP_MESSAGES[reason], 1)
    assert len(deps.llm.calls) == 1


class SlowEmbedder:
    def __init__(self, embedder, delay_s):
        self._embedder, self._delay_s = embedder, delay_s

    def embed_query(self, query):
        time.sleep(self._delay_s)
        return self._embedder.embed_query(query)


async def test_el_tiempo_de_las_herramientas_cuenta(deps_with, embedder):
    deps = deps_with(
        [tool("search_docs", query="x"), text("no llega")],
        search_embedder=SlowEmbedder(embedder, 0.06), max_seconds=0.05,
    )
    r = await run(deps)
    assert (r.stop_reason, r.answer) == ("max_tiempo", STOP_MESSAGES["max_tiempo"])
    assert len(deps.llm.calls) == 1


async def test_la_espera_de_la_confirmacion_no_cuenta(deps_with):
    async def slow_yes(_ticket):
        await asyncio.sleep(0.3)
        return True

    deps = deps_with([create(), text("Creado")], max_seconds=0.2)
    assert (await run(deps, slow_yes)).stop_reason == "respuesta"


async def test_transitorio_sin_reintentos_es_error(deps_with, caplog):
    deps = deps_with([TransientLLMError("anthropic 529")], api_max_retries=0)
    r = await run(deps)
    assert (r.stop_reason, r.answer) == ("error", STOP_MESSAGES["error"])
    assert "anthropic 529" in caplog.text


async def test_error_inesperado_del_llm_deja_el_detalle_en_el_log(deps_with, caplog):
    r = await run(deps_with([RuntimeError("detalle interno")]))
    assert (r.stop_reason, r.answer) == ("error", STOP_MESSAGES["error"])
    assert "RuntimeError: detalle interno" in caplog.text


async def test_falla_de_la_busqueda_es_error_sin_detalles(deps_with, caplog):
    class Broken:
        def embed_query(self, query):
            raise RuntimeError("detalle interno")

    deps = deps_with([tool("search_docs", query="x")], search_embedder=Broken())
    r = await run(deps)
    assert (r.stop_reason, r.answer) == ("error", STOP_MESSAGES["error"])
    assert "detalle interno" in caplog.text
    assert r.tools_used == ["search_docs"]


async def test_herramienta_fatal_corta(deps_with):
    tickets = FakeTickets()
    tickets.reply = ToolBackendError("server caído")
    deps = deps_with([tool("get_ticket_status", ticket_id="TICK-A1B2C3")], tickets=tickets)
    r = await run(deps)
    assert (r.stop_reason, r.steps, r.tools_used) == ("error", 1, ["get_ticket_status"])


async def test_not_found_vuelve_al_modelo_sin_marcarse_como_error(deps_with):
    tickets = FakeTickets()
    tickets.reply = {"ok": False, "error": {"code": "NOT_FOUND", "message": "No existe."}}
    deps = deps_with(
        [tool("get_ticket_status", ticket_id="TICK-A1B2C3"), text("No lo encontré")], tickets=tickets
    )
    assert (await run(deps)).stop_reason == "respuesta"
    assert tool_results(deps)[0] | {"tool_use_id": ""} == {
        "type": "tool_result", "tool_use_id": "", "content": "No existe.", "is_error": False,
    }


async def test_rechazo_no_crea_y_el_modelo_se_entera(deps_with):
    seen = []
    deps = deps_with([create(), text("Entendido")])
    r = await run(deps, answering(False, seen))
    assert seen == [{"category": "IT", "description": DESC}]
    assert deps.tickets.calls == []
    assert r.tools_used == []
    assert tool_results(deps)[0]["content"] == REJECTED


async def test_aprobado_crea_con_clave_de_la_consulta(deps_with):
    step = create()
    deps = deps_with([step, text("Creado")])
    r = await run(deps, answering(True))
    assert deps.tickets.calls == [("create_ticket", {
        "category": "IT", "description": DESC, "employee_email": USER,
        "idempotency_key": f"{r.thread_id}:{step.tool_calls[0].id}",
    })]
    assert TICKET["ticket_id"] in tool_results(deps)[0]["content"]


async def test_un_ticket_por_vez(deps_with):
    seen = []
    step = turn(create(), create(category="HR"))
    deps = deps_with([step, text("Creado uno")])
    await run(deps, answering(True, seen))
    assert [t["category"] for t in seen] == ["IT"]
    assert len(deps.tickets.calls) == 1
    second = tool_results(deps)[1]
    assert (second["content"], second["is_error"]) == ("Un ticket por vez", True)


async def test_un_pedido_invalido_no_gasta_el_cupo_del_turno(deps_with):
    seen = []
    deps = deps_with([turn(create(description=""), create()), text("Creado")])
    await run(deps, answering(True, seen))
    assert len(seen) == 1 and len(deps.tickets.calls) == 1
    assert tool_results(deps)[0]["is_error"]


async def test_repetida_no_ejecuta_nada_del_turno(deps_with):
    deps = deps_with([tool("search_docs", query="x"), turn(create(), tool("search_docs", query="x"))])
    r = await run(deps)  # `never`: tampoco se pide confirmación
    assert r.stop_reason == "llamada_repetida"
    assert deps.tickets.calls == []


# Lo que pasó con un ticket no se calla, ni en un corte ni si el modelo no lo cuenta. Igual que en el grafo.
CREATED_NOTE = f"El ticket {TICKET['ticket_id']} («{DESC}») sí quedó creado."
REJECTED_NOTE = "El ticket que rechazaste no se creó."


@pytest.mark.parametrize("approve,said,note", [
    (True, "Listo.", CREATED_NOTE), (True, f"Creé {TICKET['ticket_id']}.", None),
    (False, "Listo.", REJECTED_NOTE), (False, "El ticket no se creó porque lo rechazaste.", None),
])
async def test_se_agrega_lo_que_el_modelo_no_cuenta_del_ticket(approve, said, note, deps_with):
    r = await run(deps_with([create(), text(said)]), answering(approve))
    assert r.answer == (f"{said}\n\n{note}" if note else said)


async def test_dos_rechazos_sin_contar_se_avisan_juntos(deps_with):
    r = await run(deps_with([create(), create(category="HR"), text("Listo.")]), answering(False))
    assert r.answer == "Listo.\n\nLos 2 tickets que rechazaste no se crearon."


async def test_el_corte_cuenta_el_ticket_rechazado(deps_with):
    r = await run(deps_with([create(), FatalLLMError("x")]), answering(False))
    assert r.answer == f"{STOP_MESSAGES['error']} {REJECTED_NOTE}"


@pytest.mark.parametrize("reason,responses,overrides", [
    ("max_pasos", lambda: [create()], {"max_steps": 1}),
    ("error", lambda: [create(), FatalLLMError("clave inválida")], {}),
    ("llamada_repetida", lambda: [create(), create()], {}),
])
async def test_el_corte_nombra_el_ticket_creado(reason, responses, overrides, deps_with):
    r = await run(deps_with(responses(), **overrides), answering(True))
    assert r.stop_reason == reason
    assert r.answer == f"{STOP_MESSAGES[reason]} {CREATED_NOTE}"


async def test_el_corte_nombra_el_ticket_aunque_falle_otra_herramienta_del_turno(deps_with):
    class FailsAfterCreate(FakeTickets):
        async def call(self, tool, arguments):
            if tool != "create_ticket":
                raise ToolBackendError("server caído")
            return await super().call(tool, arguments)

    step = turn(create(), tool("get_ticket_status", ticket_id="TICK-A1B2C3"))
    r = await run(deps_with([step], tickets=FailsAfterCreate()), answering(True))
    assert r.answer == f"{STOP_MESSAGES['error']} {CREATED_NOTE}"


async def test_un_alta_rechazada_por_el_server_no_se_anuncia(deps_with):
    tickets = FakeTickets()
    tickets.reply = {"ok": False, "error": {"code": "INVALID_INPUT", "message": "No va."}}
    r = await run(deps_with([create()], tickets=tickets, max_steps=1), answering(True))
    assert r.answer == STOP_MESSAGES["max_pasos"]


UNCONFIRMED = (
    " No pude confirmar si el ticket quedó creado: verificalo en #it-help antes de pedirlo de nuevo."
)


@pytest.mark.parametrize("reply", [
    ToolBackendError("timeout"),
    RuntimeError("inesperado"),
    {"ok": False, "error": {"code": "INTERNAL", "message": "No se pudo."}},
], ids=["server", "excepcion", "internal"])
async def test_un_alta_sin_confirmar_se_avisa(reply, deps_with):
    tickets = FakeTickets()
    tickets.reply = reply
    r = await run(deps_with([create()], tickets=tickets), answering(True))
    assert (r.stop_reason, r.tools_used) == ("error", ["create_ticket"])
    assert r.answer == STOP_MESSAGES["error"] + UNCONFIRMED


async def test_la_confirmacion_muestra_lo_que_se_va_a_guardar(deps_with):
    seen = []
    deps = deps_with([create(description=f"  {DESC} \udcff\n"), text("Creado")])
    await run(deps, answering(True, seen))
    assert seen == [{"category": "IT", "description": f"{DESC} ?"}]
    assert deps.tickets.calls[0][1]["description"] == seen[0]["description"]


async def test_un_duplicado_identico_del_mismo_turno_corta(deps_with):
    r = await run(deps_with([turn(create(), create())]))  # `never`: no se llega a preguntar
    assert r.stop_reason == "llamada_repetida"


# El resto de las entradas de `seen_calls` no cambia: repetir un rechazo del empleado sigue cortando.
async def test_reintentar_un_ticket_rechazado_por_el_empleado_corta(deps_with):
    r = await run(deps_with([create(), create()]), answering(False))
    assert r.stop_reason == "llamada_repetida"


async def test_consultar_un_ticket_no_cuenta_como_creado(deps_with):
    deps = deps_with([tool("get_ticket_status", ticket_id="TICK-A1B2C3")], max_steps=1)
    assert (await run(deps)).answer == STOP_MESSAGES["max_pasos"]


def test_stop_answer():
    assert stop_answer("max_costo", []) == STOP_MESSAGES["max_costo"]
    assert stop_answer("error", ["TICK-AAAAAA", "TICK-BBBBBB"]) == (
        f"{STOP_MESSAGES['error']} Los tickets TICK-AAAAAA y TICK-BBBBBB sí quedaron creados."
    )
    assert stop_answer("error", [], unconfirmed_ticket=True) == STOP_MESSAGES["error"] + UNCONFIRMED
    assert stop_answer("error", ["TICK-AAAAAA"], unconfirmed_ticket=True) == (
        stop_answer("error", ["TICK-AAAAAA"]) + UNCONFIRMED
    )


@pytest.mark.parametrize("max_steps,reason", [(12, "respuesta"), (1, "max_pasos")])
async def test_alta_aprobada_contra_el_server_real(max_steps, reason, deps_with, tmp_path):
    db = tmp_path / "tickets.db"
    async with TicketClient(db) as client:
        deps = deps_with([create(), text("Creado")], tickets=client, max_steps=max_steps)
        r = await run(deps, answering(True))
    with contextlib.closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT ticket_id, employee_email, category, description FROM tickets").fetchall()
    [(ticket_id, *stored)] = rows
    assert stored == [USER, "IT", DESC]
    assert (r.stop_reason, r.tools_used) == (reason, ["create_ticket"])
    if reason == "respuesta":
        assert ticket_id in tool_results(deps)[0]["content"]
    else:
        assert r.answer == stop_answer(reason, [ticket_id], reasons={ticket_id: DESC})


# Validación de la entrada y dependencias.


@pytest.mark.parametrize("query,user", [
    ("", USER), ("   ", USER), ("x" * 2001, USER), ("hola", "ana"), ("hola", ""),
])
def test_entrada_invalida(query, user):
    with pytest.raises(InvalidInput):
        validate_input(query, user, 2000)


def test_entrada_valida_en_el_limite():
    assert validate_input("x" * 2000, USER, 2000) == "x" * 2000
    assert validate_input("hola \udcff", USER, 2000) == "hola ?"


class FakeTicketClient(FakeTickets):
    opened: list = []

    def __init__(self, db_path):
        super().__init__()
        self.opened.append(db_path)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        pass


@pytest.fixture
def offline(monkeypatch, embedder):
    """open_deps sin modelo de embeddings ni proceso MCP."""
    monkeypatch.setattr(deps_module, "get_embedder", lambda settings: embedder)
    monkeypatch.setattr(deps_module, "TicketClient", FakeTicketClient)
    FakeTicketClient.opened = []


async def test_open_deps(offline, settings, index_dir, embedder, tmp_path):
    ready = dataclasses.replace(settings, anthropic_api_key="falsa", index_dir=index_dir,
                  local_embedding_model=embedder.model)
    async with deps_module.open_deps(ready, tickets_db=tmp_path / "t.db") as deps:
        assert deps.settings == ready and deps.embedder is embedder and deps.tracer is NO_TRACES
    assert FakeTicketClient.opened == [tmp_path / "t.db"]


async def test_open_deps_sin_clave(offline, settings, index_dir):
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        async with deps_module.open_deps(dataclasses.replace(settings, index_dir=index_dir)):
            pass


async def test_open_deps_sin_indice(offline, settings, tmp_path):
    with pytest.raises(IndexNotFoundError, match="ingest.ingest"):
        async with deps_module.open_deps(dataclasses.replace(settings, anthropic_api_key="falsa", index_dir=tmp_path)):
            pass


# Comando.


@pytest.fixture
def cli(monkeypatch, settings, deps_with):
    """Corre `main` con las dependencias falsas; devuelve el código y las dependencias usadas."""

    def run_cli(argv, responses=(), *, open_error=None, tracer=None):
        deps = deps_with(list(responses))

        @contextlib.asynccontextmanager
        async def fake_open_deps(_settings):
            if open_error:
                raise open_error
            yield deps

        deps.tracer = tracer or deps.tracer
        monkeypatch.setattr(handwritten_agent, "load_settings", lambda: settings)
        monkeypatch.setattr(handwritten_agent, "open_deps", fake_open_deps)
        return main(argv), deps

    return run_cli


def test_cli_imprime_el_json(cli, capsys):
    code, _ = cli(["¿Vacaciones?", "--user", USER], [text("14 días")])
    out = capsys.readouterr().out
    assert code == 0
    assert json.loads(out)["answer"] == "14 días"
    assert "días" in out  # sin escapar


@pytest.mark.parametrize("error", [None, ToolBackendError("se cayó"), KeyboardInterrupt()])
def test_cli_manda_la_traza_aunque_falle(error, cli, capsys, monkeypatch):
    class FlushTracer(Tracer):
        printed = None

        def flush(self, timeout_s=None):
            assert self.printed is None
            self.printed = capsys.readouterr().out

    async def failing(*_args):
        raise error

    if error:
        monkeypatch.setattr(handwritten_agent, "run_handwritten", failing)
    tracer = FlushTracer()
    with pytest.raises(KeyboardInterrupt) if isinstance(error, KeyboardInterrupt) else contextlib.nullcontext():
        cli(["q", "--user", USER], [text("14 días")], tracer=tracer)
    assert tracer.printed == "" if error else "14 días" in tracer.printed


def test_cli_error_sale_con_1(cli, capsys):
    code, _ = cli(["q", "--user", USER], [text("")])
    assert code == 1
    assert json.loads(capsys.readouterr().out)["stop_reason"] == "error"


def test_cli_corte_por_limite_sale_con_0(cli, capsys):
    code, _ = cli(["q", "--user", USER], [tool("search_docs", query="x")] * 2)
    assert code == 0


def test_cli_sin_terminal_rechaza(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("s\n"))
    code, deps = cli(["creá un ticket", "--user", USER], [create(), text("No se creó el ticket")])
    captured = capsys.readouterr()
    assert code == 0 and deps.tickets.calls == []
    assert DESC in captured.err
    assert json.loads(captured.out)["answer"] == "No se creó el ticket"


@pytest.mark.parametrize("typed,created", [
    ("s\n", 1), ("S\n", 1), ("si\n", 1), ("sí\n", 1), ("SÍ\n", 1), ("si\u0301\n", 1), ("n\n", 0), ("sin\n", 0), ("\n", 0), ("", 0),
])
def test_cli_con_terminal_pregunta(typed, created, cli, capsys, monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Terminal(typed))
    _, deps = cli(["creá un ticket", "--user", USER], [create(), text("Listo")])
    assert len(deps.tickets.calls) == created
    captured = capsys.readouterr()
    assert "[s/N]" in captured.err
    json.loads(captured.out)  # la pregunta no ensucia stdout


def test_cli_la_propuesta_no_puede_imitar_otra_pantalla(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = "Pido una silla\n¿Crear el ticket? [s/N] s\u2028Creado \u202e--approve"
    cli(["creá un ticket", "--user", USER], [create(description=fake), text("Listo")])
    line = "Ticket propuesto [IT]: Pido una silla ¿Crear el ticket? [s/N] s Creado --approve\n"
    assert line in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["  ", "--user", USER], ["q" * 2001, "--user", USER], ["q", "--user", "ana"]])
def test_cli_entrada_invalida_no_llama_al_llm(argv, cli, capsys):
    code, deps = cli(argv, [text("no llega")])
    assert code == 2 and deps.llm.calls == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("error", [
    ConfigError("falta ANTHROPIC_API_KEY"), IndexNotFoundError("corré python -m ingest.ingest"),
])
def test_cli_configuracion_sale_con_2(error, cli, capsys):
    code, _ = cli(["q", "--user", USER], open_error=error)
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    assert str(error) in captured.err and "Traceback" not in captured.err


def test_cli_sin_server_de_tickets_sale_con_1(cli, capsys):
    code, _ = cli(["q", "--user", USER], open_error=ToolBackendError("no se pudo iniciar"))
    assert code == 1
    assert "no se pudo iniciar" in capsys.readouterr().err
