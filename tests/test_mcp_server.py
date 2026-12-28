"""Server MCP como proceso real, hablado por stdio.

Las fixtures son síncronas y usan un portal de anyio: así el cliente se abre y se cierra en la misma
tarea y un solo proceso sirve a todo el módulo.
"""

import json
import sqlite3
import sys
from contextlib import closing, contextmanager

import pytest
from anyio.from_thread import start_blocking_portal
from mcp import Client, StdioServerParameters

DESC = "No puedo configurar el mail"


@contextmanager
def _server(db_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        env={"TICKETS_DB": str(db_path)},
    )
    with start_blocking_portal() as portal, portal.wrap_async_context_manager(Client(params)) as client:

        def call(name, **args):
            return portal.call(client.call_tool, name, args)

        call.list_tools = lambda: portal.call(client.list_tools).tools
        yield call


@pytest.fixture(scope="module")
def call(tmp_path_factory):
    with _server(tmp_path_factory.mktemp("mcp") / "tickets.db") as call:
        yield call


def _body(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def _create(call, email="ana@nubbix.com", category="IT", description=DESC, key="k-base"):
    return call(
        "create_ticket",
        employee_email=email,
        category=category,
        description=description,
        idempotency_key=key,
    )


def test_expone_las_dos_tools_con_descripcion(call):
    tools = {t.name: t for t in call.list_tools()}
    assert set(tools) == {"create_ticket", "get_ticket_status"}
    assert all(t.description for t in tools.values())
    assert set(tools["create_ticket"].input_schema["required"]) == {
        "employee_email",
        "category",
        "description",
        "idempotency_key",
    }


def test_crear_y_consultar(call):
    created = _body(_create(call, key="k-ida-vuelta"))
    assert created["ok"] is True
    assert created["ticket"]["status"] == "OPEN"
    got = _body(
        call(
            "get_ticket_status",
            employee_email=" ANA@nubbix.com ",
            ticket_id=created["ticket"]["ticket_id"],
        )
    )
    assert got == created


def test_consultar_trae_la_ultima_novedad(tmp_path):
    path = tmp_path / "tickets.db"
    with _server(path) as call:
        created = _body(_create(call))["ticket"]
        assert (created["last_update"], created["last_update_at"]) == (None, None)
        # Ninguna tool la escribe: la carga el equipo que atiende el ticket.
        update = {"last_update": "Falta una captura.", "last_update_at": "2026-12-28T10:00:00+00:00"}
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE tickets SET last_update = :last_update, last_update_at = :last_update_at", update)
        got = _body(call("get_ticket_status", employee_email="ana@nubbix.com", ticket_id=created["ticket_id"]))
    assert got["ticket"] == {**created, **update}


def test_descripcion_con_forma_de_json_llega_como_texto(call):
    d = '{"pedido": "acceso a la VPN"}'
    assert _body(_create(call, description=d, key="k-json"))["ticket"]["description"] == d


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "ana"},
        {"category": "Legal"},
        {"description": "corta"},
        {"key": ""},
        {"key": "k" * 201},
    ],
    ids=["email", "categoria", "descripcion", "clave_vacia", "clave_larga"],
)
def test_crear_invalido(call, overrides):
    body = _body(_create(call, **overrides))
    assert body["ok"] is False
    assert body["error"]["code"] == "INVALID_INPUT"
    assert body["error"]["message"]


@pytest.mark.parametrize(
    "email, ticket_id",
    [("ana", "TICK-A1B2C3"), ("ana@nubbix.com", "TICK-1"), ("ana@nubbix.com", "tick-a1b2c3")],
)
def test_consultar_invalido(call, email, ticket_id):
    body = _body(call("get_ticket_status", employee_email=email, ticket_id=ticket_id))
    assert body["error"]["code"] == "INVALID_INPUT"


def test_ticket_ajeno_es_igual_que_inexistente(call):
    ticket_id = _body(_create(call, key="k-ajeno"))["ticket"]["ticket_id"]
    inexistente = "TICK-ZZZZZZ" if ticket_id != "TICK-ZZZZZZ" else "TICK-YYYYYY"
    ajeno = _body(call("get_ticket_status", employee_email="beto@nubbix.com", ticket_id=ticket_id))
    nada = _body(call("get_ticket_status", employee_email="beto@nubbix.com", ticket_id=inexistente))
    assert ajeno["error"]["code"] == "NOT_FOUND"
    assert ajeno == nada


def test_clave_de_otro_empleado(call):
    ticket_id = _body(_create(call, key="k-compartida"))["ticket"]["ticket_id"]
    body = _body(_create(call, email="beto@nubbix.com", key="k-compartida"))
    assert body["error"]["code"] == "INVALID_INPUT"
    assert ticket_id not in json.dumps(body) and "ana@" not in json.dumps(body)


def test_falta_un_argumento(call):
    assert call("get_ticket_status", employee_email="ana@nubbix.com").is_error


def test_base_inaccesible_es_internal_sin_detalles(tmp_path):
    path = tmp_path / "no-existe" / "tickets.db"
    with _server(path) as call:
        bodies = [
            _body(_create(call)),
            _body(call("get_ticket_status", employee_email="ana@nubbix.com", ticket_id="TICK-A1B2C3")),
        ]
    for body in bodies:
        assert body["error"]["code"] == "INTERNAL"
        for detalle in ("no-existe", str(tmp_path), "sqlite", "database"):
            assert detalle not in body["error"]["message"]
    assert not path.parent.exists()
