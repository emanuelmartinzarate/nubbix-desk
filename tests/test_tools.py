"""Caja de herramientas con permisos y cliente MCP de tickets."""

import asyncio
import json
import threading
import time

import pytest

from desk import mcp_client, tools
from desk.llm import ToolCall
from desk.mcp_client import TicketClient, ToolBackendError
from desk.tools import SENSITIVE_TOOLS, call_key, toolbox_for
from fakes import DESC, TICKET, USER, FakeTickets


@pytest.fixture
def tickets():
    return FakeTickets()


@pytest.fixture
def make_toolbox(index, embedder, tickets, settings):
    def make(role, *, user=USER, client=None, search_embedder=None):
        return toolbox_for(
            role, index=index, embedder=search_embedder or embedder, tickets=client or tickets,
            user_email=user, settings=settings,
        )

    return make


def _call(name, **arguments):
    return ToolCall("1", name, arguments)


def _create(**overrides):
    return _call("create_ticket", **{"category": "IT", "description": DESC, **overrides})


@pytest.mark.parametrize("role,names", [
    ("HR", {"search_docs"}), ("Finance", {"search_docs"}),
    ("IT", {"search_docs", "create_ticket", "get_ticket_status"}),
    ("single", {"search_docs", "create_ticket", "get_ticket_status"}),
])
def test_permisos_por_rol(role, names, make_toolbox):
    assert {t["name"] for t in make_toolbox(role).model_tools()} == names


def test_rol_desconocido(make_toolbox):
    with pytest.raises(ValueError):
        make_toolbox("Legal")


def test_el_modelo_no_ve_email_ni_clave(make_toolbox):
    schema = json.dumps(make_toolbox("IT").model_tools())
    assert "email" not in schema and "idempotency" not in schema


def test_esquemas_para_el_modelo(make_toolbox):
    schemas = {t["name"]: t["input_schema"] for t in make_toolbox("IT").model_tools()}
    assert {name: s["required"] for name, s in schemas.items()} == {
        "search_docs": ["query"],
        "create_ticket": ["category", "description"],
        "get_ticket_status": ["ticket_id"],
    }
    assert schemas["create_ticket"]["properties"]["category"]["enum"] == ["IT", "HR", "Finance"]
    assert SENSITIVE_TOOLS == {"create_ticket"}


@pytest.mark.parametrize("role", ["HR", "IT", "Finance"])
def test_search_docs_nombra_su_dominio(role, make_toolbox):
    search = next(t for t in make_toolbox(role).model_tools() if t["name"] == "search_docs")
    assert ("reembolsos educativos" in search["description"]) == (role == "Finance")
    assert {"HR": "Recursos Humanos", "IT": "IT", "Finance": "Finanzas"}[role] in search["description"]


@pytest.mark.parametrize("role,sources", [
    ("HR", {"hr_policies.md"}),
    ("IT", {"it_manual.md"}),
    ("Finance", {"finance_processes.md"}),
    ("single", {"hr_policies.md", "it_manual.md", "finance_processes.md"}),
])
async def test_search_docs_solo_ve_sus_documentos(role, sources, make_toolbox, index, settings):
    result = await make_toolbox(role).execute(_call("search_docs", query="licencias y accesos"))
    assert result.status == "ok"
    ids = [cid for cid in index.chunks if f"[{cid}]" in result.content]
    assert len(ids) == settings.top_k
    assert {index.chunks[i].source for i in ids} <= sources
    first = index.chunks[ids[0]]
    assert f"[{first.chunk_id}] ({first.section})\n{first.text}" in result.content


async def test_search_docs_sin_resultados(make_toolbox, monkeypatch):
    monkeypatch.setattr(tools, "retrieve", lambda *a, **k: [])
    result = await make_toolbox("HR").execute(_call("search_docs", query="x"))
    assert result.status == "ok"
    assert "No se encontraron" in result.content


async def test_busquedas_en_paralelo_no_se_pisan(make_toolbox, embedder):
    # El stemmer de BM25 guarda estado: dos búsquedas a la vez no pueden entrar juntas.
    class SlowEmbedder:
        active = peak = 0
        lock = threading.Lock()

        def embed_query(self, text):
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
            time.sleep(0.02)
            with self.lock:
                self.active -= 1
            return embedder.embed_query(text)

    slow = SlowEmbedder()
    boxes = [make_toolbox(role, search_embedder=slow) for role in ("HR", "IT", "Finance")]
    await asyncio.gather(*(box.execute(_call("search_docs", query="x")) for box in boxes))
    assert slow.peak == 1


async def test_hr_no_puede_crear(make_toolbox, tickets):
    r = await make_toolbox("HR").execute(ToolCall("1", "create_ticket", {}), approved=True)
    assert r.status == "correctable" and tickets.calls == []
    assert "create_ticket" in r.content


async def test_email_inyectado_pisa_al_del_modelo(make_toolbox, tickets):
    args = {"ticket_id": "TICK-A1B2C3", "employee_email": "otro@nubbix.com"}
    await make_toolbox("IT", user=USER).execute(ToolCall("1", "get_ticket_status", args))
    assert tickets.calls[0][1]["employee_email"] == USER


async def test_crear_sin_aprobacion_no_llega_al_server(make_toolbox, tickets):
    with pytest.raises(PermissionError):
        await make_toolbox("IT").execute(_create())
    assert tickets.calls == []


async def test_crear_sin_clave_es_error_de_programacion(make_toolbox, tickets):
    with pytest.raises(ValueError):
        await make_toolbox("IT").execute(_create(), approved=True)
    assert tickets.calls == []


async def test_crear_manda_solo_lo_declarado_mas_email_y_clave(make_toolbox, tickets):
    call = _create(employee_email="otro@nubbix.com", idempotency_key="del-modelo", status="CLOSED")
    await make_toolbox("IT").execute(call, approved=True, idempotency_key="k-1")
    assert tickets.calls == [("create_ticket", {
        "category": "IT", "description": DESC, "employee_email": USER, "idempotency_key": "k-1",
    })]


async def test_crear_informa_el_ticket_que_devolvio_el_server(make_toolbox, tickets):
    tickets.reply = {"ok": True, "ticket": {**TICKET, "description": "La que ya estaba guardada"}}
    result = await make_toolbox("IT").execute(_create(), approved=True, idempotency_key="k-1")
    assert result.status == "ok"
    assert json.loads(result.content) == {
        "ticket_id": "TICK-A1B2C3", "category": "IT",
        "description": "La que ya estaba guardada", "status": "OPEN",
        "last_update": "Todavía sin novedades", "last_update_at": None,
    }


async def test_consultar_informa_la_ultima_novedad(make_toolbox, tickets):
    update = {"last_update": "Falta una captura.", "last_update_at": "2026-12-28T10:00:00+00:00"}
    box = make_toolbox("IT")
    call = _call("get_ticket_status", ticket_id="TICK-A1B2C3")
    without = json.loads((await box.execute(call)).content)
    assert (without["last_update"], without["last_update_at"]) == ("Todavía sin novedades", None)
    tickets.reply = {"ok": True, "ticket": {**TICKET, **update}}
    content = json.loads((await box.execute(call)).content)
    assert update.items() <= content.items()


def test_los_dos_sistemas_leen_las_mismas_reglas_para_responder(make_toolbox):
    """Límites, conclusiones y motivo del ticket: el agente único y los especialistas, con el mismo texto."""
    def described(role, name):
        return next(t["description"] for t in make_toolbox(role).model_tools() if t["name"] == name)

    rules = described("single", "search_docs").split("Usala antes", 1)[1]
    assert "límite" in rules and "conclusión" in rules
    for role in ("HR", "IT", "Finance"):
        assert described(role, "search_docs").endswith(rules)
    assert described("IT", "create_ticket") == described("single", "create_ticket")
    for part in ("ID", "para qué es"):
        assert part in described("IT", "create_ticket")


def test_consultar_pide_contar_tema_estado_y_novedad(make_toolbox):
    status = next(t for t in make_toolbox("IT").model_tools() if t["name"] == "get_ticket_status")
    for part in ("tema", "estado", "última novedad", "qué falta"):
        assert part in status["description"]


@pytest.mark.parametrize("name,arguments,missing", [
    ("search_docs", {}, "query"),
    ("search_docs", {"query": 3}, "query"),
    ("get_ticket_status", {"id": "TICK-A1B2C3"}, "ticket_id"),
    ("create_ticket", {"category": "IT"}, "description"),
    ("create_ticket", {"category": None, "description": DESC}, "category"),
])
async def test_argumentos_invalidos_son_corregibles(name, arguments, missing, make_toolbox, tickets):
    result = await make_toolbox("IT").execute(
        ToolCall("1", name, arguments), approved=True, idempotency_key="k-1"
    )
    assert result.status == "correctable"
    assert missing in result.content
    assert tickets.calls == []


@pytest.mark.parametrize("code,status", [
    ("INVALID_INPUT", "correctable"), ("NOT_FOUND", "not_found"), ("INTERNAL", "fatal"), ("OTRO", "fatal"),
])
async def test_errores_del_server(code, status, make_toolbox, tickets):
    tickets.reply = {"ok": False, "error": {"code": code, "message": "mensaje del server"}}
    result = await make_toolbox("IT").execute(_call("get_ticket_status", ticket_id="TICK-A1B2C3"))
    assert (result.status, result.content) == (status, "mensaje del server")


async def test_server_caido_es_fatal_sin_detalles(make_toolbox, tickets):
    tickets.reply = ToolBackendError("detalle interno")
    result = await make_toolbox("IT").execute(_call("get_ticket_status", ticket_id="TICK-A1B2C3"))
    assert result.status == "fatal"
    assert "detalle interno" not in result.content


def test_call_key_no_depende_del_orden_de_los_argumentos():
    a = ToolCall("1", "create_ticket", {"category": "IT", "description": DESC})
    b = ToolCall("2", "create_ticket", {"description": DESC, "category": "IT"})
    assert call_key(a) == call_key(b)
    assert call_key(a) != call_key(ToolCall("1", "create_ticket", {**a.arguments, "category": "HR"}))
    assert call_key(a) != call_key(ToolCall("1", "search_docs", a.arguments))


# Cliente MCP contra procesos reales.


async def test_integracion_crear_aprobado_y_consultar(make_toolbox, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # ruta relativa y otro directorio: el cliente tiene que andar igual
    async with TicketClient("tickets.db") as client:
        box = make_toolbox("IT", client=client)
        # Un surrogate suelto rompería la sesión MCP.
        created = await box.execute(
            _create(description=f"{DESC} \udcff"), approved=True, idempotency_key="k-real"
        )
        assert created.status == "ok", created.content
        ticket = json.loads(created.content)
        assert ticket["description"] == f"{DESC} ?"
        got, missing = await asyncio.gather(
            box.execute(_call("get_ticket_status", ticket_id=ticket["ticket_id"])),
            box.execute(_call("get_ticket_status", ticket_id="TICK-1")),
        )
    assert json.loads(got.content) == ticket
    assert missing.status == "correctable"
    assert (tmp_path / "tickets.db").exists()


# Server de mentira, para las fallas que el server real no produce a pedido.
_STUB = """
import asyncio, json, os
from mcp.server import MCPServer

server = MCPServer("stub", log_level="CRITICAL")

@server.tool()
def env() -> dict:
    return {"ok": True, "ticket": {"names": sorted(os.environ), "db": os.environ["TICKETS_DB"]}}

@server.tool()
def die() -> dict:
    os._exit(1)

@server.tool()
async def hang() -> dict:
    await asyncio.sleep(30)

@server.tool()
def garbage() -> str:
    return "esto no es JSON"

@server.tool()
def shapeless() -> dict:
    return {"ok": True}

@server.tool()
def boom() -> dict:
    raise RuntimeError("falla inesperada")

server.run(transport="stdio")
"""


@pytest.fixture
def stub_server(tmp_path, monkeypatch):
    path = tmp_path / "stub.py"
    path.write_text(_STUB, encoding="utf-8")
    monkeypatch.setattr(mcp_client, "_SERVER_ARGS", [str(path)])


async def test_el_server_no_recibe_las_claves(stub_server, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secreta")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "secreta")
    monkeypatch.chdir(tmp_path)
    async with TicketClient("t.db") as client:
        seen = (await client.call("env", {}))["ticket"]
    assert seen["db"] == str(tmp_path / "t.db")
    assert "PATH" in seen["names"]
    assert not {"ANTHROPIC_API_KEY", "LANGFUSE_SECRET_KEY"} & set(seen["names"])


@pytest.mark.parametrize("tool", ["garbage", "shapeless", "boom", "die", "hang"])
async def test_falla_del_server_es_tool_backend_error(tool, stub_server, tmp_path):
    async with TicketClient(tmp_path / "t.db", timeout_s=2.0) as client:
        with pytest.raises(ToolBackendError):
            await client.call(tool, {})


async def test_server_que_no_arranca(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "_SERVER_ARGS", ["-c", "raise SystemExit(1)"])
    with pytest.raises(ToolBackendError):
        async with TicketClient(tmp_path / "t.db"):
            pass


async def test_al_cerrar_no_se_envuelve_la_excepcion_de_quien_lo_usa(tmp_path):
    with pytest.raises(KeyError):  # el SDK la devolvería dentro de un ExceptionGroup
        async with TicketClient(tmp_path / "t.db"):
            raise KeyError("x")


async def test_cliente_cerrado(tmp_path):
    with pytest.raises(ToolBackendError):
        await TicketClient(tmp_path / "t.db").call("get_ticket_status", {})


# Chequeo previo: lo usa el loop antes de pedirle confirmación al empleado.


async def test_categoria_fuera_del_enum_no_llega_al_server(make_toolbox, tickets):
    result = await make_toolbox("IT").execute(
        _create(category="Legal"), approved=True, idempotency_key="k-1"
    )
    assert result.status == "correctable"
    assert "IT, HR, Finance" in result.content
    assert tickets.calls == []


@pytest.mark.parametrize("call", [
    _create(),
    _call("search_docs", query="vpn"),
    _call("get_ticket_status", ticket_id="TICK-A1B2C3"),
], ids=["crear", "buscar", "consultar"])
def test_precheck_deja_pasar_una_llamada_valida(call, make_toolbox, tickets):
    assert make_toolbox("IT").precheck(call) is None
    assert tickets.calls == []


@pytest.mark.parametrize("role,call,hint", [
    ("IT", _create(description=""), "descripción"),
    ("IT", _create(description="corta"), "descripción"),
    ("IT", _create(category="Legal"), "IT, HR, Finance"),
    ("IT", _call("create_ticket", category="IT"), "description"),
    ("HR", _create(), "no está disponible"),
], ids=["vacia", "corta", "categoria", "falta", "hr"])
def test_precheck_rechaza_sin_llamar_al_server(role, call, hint, make_toolbox, tickets):
    result = make_toolbox(role).precheck(call)
    assert result.status == "correctable"
    assert hint in result.content
    assert tickets.calls == []
