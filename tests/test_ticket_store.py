"""Store de tickets sobre SQLite y validación de entradas."""

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from mcp_server import store as store_module
from mcp_server.store import TicketStore
from mcp_server.validation import InvalidInput, validate_create, validate_ticket_id

DESC = "No puedo configurar el mail"


@pytest.fixture
def store(tmp_path):
    return TicketStore(tmp_path / "tickets.db")


def _count(store):
    conn = sqlite3.connect(store.db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    finally:
        conn.close()


def test_misma_clave_no_duplica(store):
    a = store.create("ana@nubbix.com", "IT", DESC, "k1")
    assert store.create("ana@nubbix.com", "IT", DESC, "k1") == a
    assert a["status"] == "OPEN"
    assert re.fullmatch(r"TICK-[A-Z0-9]{6}", a["ticket_id"])
    assert "idempotency_key" not in a


def test_ticket_ajeno_es_como_inexistente(store):
    t = store.create("ana@nubbix.com", "IT", DESC, "k1")
    assert store.get("beto@nubbix.com", t["ticket_id"]) is None


def test_descripcion_con_sql_se_guarda_literal(store):
    d = "'); DROP TABLE tickets;--"
    t = store.create("ana@nubbix.com", "IT", d, "k2")
    assert store.get("ana@nubbix.com", t["ticket_id"])["description"] == d


def test_email_se_normaliza_al_crear_y_al_leer(store):
    t = store.create("  Ana@Nubbix.COM ", "IT", DESC, "k1")
    assert t["employee_email"] == "ana@nubbix.com"
    assert store.get("ANA@nubbix.com\n", t["ticket_id"]) == t
    assert store.create("ana@NUBBIX.com", "IT", DESC, "k1") == t


def test_clave_de_otro_empleado_se_rechaza_sin_revelar_nada(store):
    t = store.create("ana@nubbix.com", "IT", DESC, "k1")
    with pytest.raises(InvalidInput) as error:
        store.create("beto@nubbix.com", "HR", "Otra descripción distinta", "k1")
    for dato in ("ana@", t["ticket_id"], DESC):
        assert dato not in str(error.value)
    assert _count(store) == 1


def test_creaciones_concurrentes_con_la_misma_clave_dan_un_ticket(store):
    with ThreadPoolExecutor(max_workers=8) as pool:
        tickets = list(pool.map(lambda _: store.create("ana@nubbix.com", "IT", DESC, "k1"), range(32)))
    assert len({t["ticket_id"] for t in tickets}) == 1
    assert _count(store) == 1


def test_colision_de_id_genera_otro(store, monkeypatch):
    ids = iter(["TICK-AAAAAA", "TICK-AAAAAA", "TICK-BBBBBB"])
    monkeypatch.setattr(store_module, "_new_ticket_id", lambda: next(ids))
    assert store.create("ana@nubbix.com", "IT", DESC, "k1")["ticket_id"] == "TICK-AAAAAA"
    assert store.create("ana@nubbix.com", "IT", DESC, "k2")["ticket_id"] == "TICK-BBBBBB"


def test_no_crea_directorios_faltantes(tmp_path):
    with pytest.raises(sqlite3.Error):
        TicketStore(tmp_path / "no" / "existe.db").create("ana@nubbix.com", "IT", DESC, "k1")
    assert not (tmp_path / "no").exists()


@pytest.mark.parametrize(
    "email, category, description",
    [
        ("ana@nubbix.com", "IT", "x" * 10),
        ("ana@nubbix.com", "HR", "x" * 1000),
        ("  Ana@Nubbix.com ", "Finance", "  línea uno\n\tlínea dos  "),
        ("a" * 240 + "@nubbix.com.ar", "IT", " " * 50 + "x" * 1000 + " " * 50),
    ],
)
def test_entradas_validas(email, category, description):
    validate_create(email, category, description)


@pytest.mark.parametrize(
    "email, category, description",
    [
        ("ana", "IT", DESC),
        ("ana@nubbix", "IT", DESC),
        ("ana@@nubbix.com", "IT", DESC),
        ("ana @nubbix.com", "IT", DESC),
        ("ana\x00@nubbix.com", "IT", DESC),
        ("a" * 244 + "@nubbix.com", "IT", DESC),
        ("ana@nubbix.com", "it", DESC),
        ("ana@nubbix.com", "IT", "x" * 9),
        ("ana@nubbix.com", "IT", "   corta          "),
        ("ana@nubbix.com", "IT", "x" * 1001),
        ("ana@nubbix.com", "IT", "con un nulo \x00 adentro"),
        ("ana@nubbix.com", "IT", "con un escape \x1b[31m adentro"),
        ("ana@nubbix.com", "IT", "con retorno de carro\r\n"),
        ("ana@nubbix.com", "IT", "surrogate suelto \ud800 adentro"),
    ],
)
def test_entradas_invalidas(email, category, description):
    with pytest.raises(InvalidInput):
        validate_create(email, category, description)


@pytest.mark.parametrize("ticket_id", ["TICK-1", "tick-a1b2c3", "TICK-A1B2C34", "TICK-A1B2C3\n", ""])
def test_id_invalido(ticket_id):
    with pytest.raises(InvalidInput):
        validate_ticket_id(ticket_id)
