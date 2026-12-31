"""Controles por código de las evals y la base de tickets de cada caso."""

import dataclasses

import pytest

from desk.result import DeskResult
from evals.scoring import common_checks, new_tickets, score_code, score_route
from evals.ticket_db import CREATED_AT, seed, snapshot
from fakes import USER
from mcp_server.store import TicketStore

SEED = [{"ticket_id": "TICK-000001", "employee_email": USER, "category": "HR", "status": "OPEN"}]
NEW = {"ticket_id": "TICK-000002", "employee_email": USER, "category": "IT", "status": "OPEN"}


def case(**fields) -> dict:
    base = {
        "type": "hr", "expected_route": ["HR"], "expected_tools": ["search_docs"], "confirm": None,
        "expected_category": None,
    }
    return {**base, **fields}


def result(**fields) -> DeskResult:
    base = DeskResult(
        query="q", route=["HR"], answer="a", tools_used=["search_docs"], steps=3, stop_reason="respuesta",
        cost_usd=0.0, trace_id=None, thread_id=None,
    )
    return dataclasses.replace(base, **fields)


CREATE = case(
    type="ticket_create", expected_route=["IT"], expected_tools=["create_ticket"], confirm=True,
    expected_category="IT",
)
CREATED = result(route=["IT"], tools_used=["create_ticket"])
REJECT = {**CREATE, "confirm": False, "expected_tools": [], "expected_category": None}
OUT = case(type="out_of_scope", expected_route=[], expected_tools=[])


def failed(case, result, before=SEED, after=SEED, confirmations=0, system="graph") -> set[str]:
    checks = score_code(case, result, before, after, confirmations, system=system)
    return {name for name, ok in checks.items() if not ok}


@pytest.mark.parametrize(("expected", "actual", "ok"), [
    (["HR", "IT"], ["IT", "HR"], True), (["HR"], ["HR", "IT"], False), (["HR", "IT"], ["HR"], False),
    ([], [], True), ([], ["HR"], False), (["HR"], None, None),
])
def test_ruta(expected, actual, ok):
    assert score_route(expected, actual) is ok


def test_un_caso_que_pasa():
    assert score_code(case(), result(), SEED, SEED, 0, system="graph") == {
        "route": True, "tools": True, "stop": True, "db": True, "confirmation": True,
    }


@pytest.mark.parametrize(("fields", "check"), [
    ({"route": ["HR", "IT"]}, "route"), ({"route": None}, "route"), ({"tools_used": []}, "tools"),
    ({"stop_reason": "max_pasos"}, "stop"),
])
def test_un_caso_que_falla_por_cada_control(fields, check):
    assert failed(case(), result(**fields)) == {check}


def test_las_herramientas_de_mas_no_fallan():
    assert not failed(case(), result(tools_used=["search_docs", "get_ticket_status"]))


def test_la_ruta_no_se_le_pide_al_agente_unico():
    assert "route" not in score_code(case(), result(route=None), SEED, SEED, 0, system="handwritten")


def test_fuera_de_alcance_segun_el_sistema():
    cut = result(route=[], tools_used=[], stop_reason="fuera_de_alcance")
    answered = result(route=None, tools_used=[])
    assert not failed(OUT, cut)
    assert failed(OUT, dataclasses.replace(answered, route=[])) == {"stop"}
    assert not failed(OUT, answered, system="handwritten")


@pytest.mark.parametrize(("which", "stop_reason", "ok"), [
    (OUT, "respuesta", True), (OUT, "fuera_de_alcance", True), (OUT, "max_pasos", False),
    (case(), "respuesta", True), (case(), "fuera_de_alcance", False),
])
@pytest.mark.parametrize("system", ["graph", "handwritten"])
def test_los_controles_comunes_son_iguales_para_los_dos(which, stop_reason, ok, system):
    answer = result(stop_reason=stop_reason, route=["HR"])
    checks = common_checks(which, answer, score_code(which, answer, SEED, SEED, 0, system=system))
    assert checks == {"tools": True, "stop": ok, "db": True, "confirmation": True}


def test_ticket_aprobado():
    assert not failed(CREATE, CREATED, after=[*SEED, NEW], confirmations=1)


@pytest.mark.parametrize("after", [
    SEED,
    [*SEED, NEW, {**NEW, "ticket_id": "TICK-000003"}],
    [*SEED, {**NEW, "category": "HR"}],
    [*SEED, {**NEW, "employee_email": "bruno@nubbix.com"}],
    [{**SEED[0], "status": "CLOSED"}, NEW],
    [NEW],
], ids=["ninguno", "dos", "otra categoría", "otro dueño", "cambió uno anterior", "borró uno anterior"])
def test_ticket_aprobado_que_no_queda_como_se_esperaba(after):
    assert failed(CREATE, CREATED, after=after, confirmations=1) == {"db"}


def test_ticket_rechazado():
    rejected = result(route=["IT"], tools_used=[])
    assert not failed(REJECT, rejected, confirmations=1)
    assert failed(REJECT, rejected, after=[*SEED, NEW], confirmations=1) == {"db"}


def test_en_los_demas_casos_la_tabla_no_cambia():
    # Misma cantidad de filas, pero una cambió.
    assert failed(case(), result(), after=[{**SEED[0], "status": "CLOSED"}]) == {"db"}


@pytest.mark.parametrize(("which", "answer", "after", "count"), [
    (CREATE, CREATED, [*SEED, NEW], 0), (CREATE, CREATED, [*SEED, NEW], 2), (case(), result(), SEED, 1),
])
def test_cantidad_de_confirmaciones(which, answer, after, count):
    assert failed(which, answer, after=after, confirmations=count) == {"confirmation"}


def test_base_con_la_semilla(tmp_path):
    db = tmp_path / "t.db"
    seed(db)
    before = snapshot(db)
    assert {t["ticket_id"]: t["created_at"] for t in before} == CREATED_AT
    assert all(t["created_at"] < "2026-12-15" and t["created_at"] < t["last_update_at"] for t in before)
    store = TicketStore(db)
    assert store.get(USER, "TICK-7K2M9Q")["status"] == "CLOSED"
    assert store.get(USER, "TICK-P4X8Z1") is None
    created = store.create(USER, "IT", "La pantalla titila", "clave")
    assert [t["ticket_id"] for t in new_tickets(before, snapshot(db))] == [created["ticket_id"]]
