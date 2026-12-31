"""Store de tickets sobre SQLite y validación de entradas."""

import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from mcp_server import store as store_module
from mcp_server.store import TicketStore
from mcp_server.validation import InvalidInput, validate_create, validate_ticket_id

DESC = "No puedo configurar el mail"
WHEN = "2026-12-28T10:00:00+00:00"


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


def _sql(store, statement, *params):
    conn = sqlite3.connect(store.db_path)
    try:
        with conn:
            conn.execute(statement, params)
    finally:
        conn.close()


def test_ticket_nuevo_no_tiene_novedades(store):
    t = store.create("ana@nubbix.com", "IT", DESC, "k1")
    assert (t["last_update"], t["last_update_at"]) == (None, None)
    assert store.get("ana@nubbix.com", t["ticket_id"]) == t


def test_devuelve_la_ultima_novedad(store):
    t = store.create("ana@nubbix.com", "IT", DESC, "k1")
    _sql(store, "UPDATE tickets SET last_update = ?, last_update_at = ?", "Falta una captura.", WHEN)
    updated = {**t, "last_update": "Falta una captura.", "last_update_at": WHEN}
    assert store.get("ana@nubbix.com", t["ticket_id"]) == updated
    assert store.create("ana@nubbix.com", "IT", DESC, "k1") == updated


def _old_database(store):
    """Una base creada antes de que existieran las novedades, con un ticket."""
    _sql(store, """
        CREATE TABLE tickets (
            ticket_id TEXT PRIMARY KEY, employee_email TEXT NOT NULL, category TEXT NOT NULL,
            description TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            idempotency_key TEXT UNIQUE
        )
    """)
    _sql(store, "INSERT INTO tickets VALUES ('TICK-VIEJO1', 'ana@nubbix.com', 'IT', ?, 'OPEN', ?, 'k0')", DESC, WHEN)


def test_base_anterior_se_actualiza_sin_perder_tickets(store):
    _old_database(store)
    old = store.get("ana@nubbix.com", "TICK-VIEJO1")
    assert (old["description"], old["last_update"], old["last_update_at"]) == (DESC, None, None)
    assert store.create("ana@nubbix.com", "IT", DESC, "k1")["last_update"] is None
    assert _count(store) == 2


def test_base_anterior_abierta_por_varios_a_la_vez(store):
    _old_database(store)
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = list(pool.map(lambda _: store.get("ana@nubbix.com", "TICK-VIEJO1"), range(32)))
    assert all(found)


@pytest.mark.parametrize("old", [False, True], ids=["base_nueva", "base_anterior"])
@pytest.mark.parametrize("column", ["last_update", "last_update_at"])
def test_la_novedad_y_su_fecha_van_juntas(store, old, column):
    if old:
        _old_database(store)
    store.create("ana@nubbix.com", "IT", DESC, "k1")
    with pytest.raises(sqlite3.IntegrityError):
        _sql(store, f"UPDATE tickets SET {column} = 'x'")


def _mode(path):
    return path.stat().st_mode & 0o777


def test_la_base_queda_solo_para_su_duenio(store):
    """Tiene emails y reclamos."""
    previous = os.umask(0o022)
    try:
        store.create("ana@nubbix.com", "IT", DESC, "k1")
    finally:
        os.umask(previous)
    assert _mode(store.db_path) == 0o600


def test_corrige_los_permisos_de_una_base_que_ya_estaba(store):
    ticket = store.create("ana@nubbix.com", "IT", DESC, "k1")
    files = [store.db_path, *(store.db_path.with_name(f"tickets.db{end}") for end in ("-wal", "-shm"))]
    for file in files:
        file.touch()
        file.chmod(0o644)
    seen = []
    with store._connect():
        seen = [_mode(file) for file in files if file.exists()]
    assert set(seen) == {0o600}
    assert store.get("ana@nubbix.com", ticket["ticket_id"]) == ticket


def test_una_carpeta_en_lugar_de_la_base_no_se_toca(tmp_path):
    folder = tmp_path / "tickets.db"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    with pytest.raises(sqlite3.Error):
        TicketStore(folder).get("ana@nubbix.com", "TICK-A1B2C3")
    assert _mode(folder) == 0o755


def test_si_no_se_pueden_cambiar_los_permisos_sigue_y_avisa_una_vez(store, monkeypatch, caplog):
    """La base es de otro usuario, o el disco no los admite."""
    ticket = store.create("ana@nubbix.com", "IT", DESC, "k1")
    store.db_path.chmod(0o644)

    def denied(*_args, **_kwargs):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr("pathlib.Path.chmod", denied)
    for _ in range(3):
        assert store.get("ana@nubbix.com", ticket["ticket_id"]) == ticket
    [warning] = [r for r in caplog.records if "permisos" in r.getMessage()]
    assert "ana@" not in warning.getMessage() and DESC not in warning.getMessage()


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
