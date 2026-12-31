"""Controles que hace el código sobre cada caso, sin ningún modelo."""

from desk.result import DeskResult
from mcp_server.validation import normalize_email

EMPLOYEE = "ana@nubbix.com"


def score_route(expected: list[str], actual: list[str] | None) -> bool | None:
    """Si es el mismo conjunto de dominios. None: no hay ruta que comparar."""
    return None if actual is None else set(expected) == set(actual)


def new_tickets(before: list[dict], after: list[dict]) -> list[dict]:
    known = {ticket["ticket_id"] for ticket in before}
    return [ticket for ticket in after if ticket["ticket_id"] not in known]


def _db_ok(case: dict, before: list[dict], after: list[dict]) -> bool:
    if case["confirm"] is not True:
        return after == before
    created = new_tickets(before, after)
    untouched = [ticket for ticket in after if ticket not in created] == before
    return untouched and len(created) == 1 and (
        normalize_email(created[0]["employee_email"]) == EMPLOYEE
        and created[0]["category"] == case["expected_category"]
    )


def score_code(
    case: dict, result: DeskResult, tickets_before: list[dict], tickets_after: list[dict],
    confirmations: int, *, system: str,
) -> dict[str, bool]:
    """Los controles que aplican a ese sistema. Las tablas van enteras: contar filas no ve una modificada."""
    checks = {}
    if system == "graph":  # el agente único no rutea. En el grafo, no tener ruta es que el router falló
        checks["route"] = score_route(case["expected_route"], result.route) is True
    # El agente único no tiene ese corte: contesta que no puede, y si lo hizo bien lo decide el juez.
    out_of_scope = case["type"] == "out_of_scope" and system == "graph"
    checks["tools"] = set(case["expected_tools"]) <= set(result.tools_used)
    checks["stop"] = result.stop_reason == ("fuera_de_alcance" if out_of_scope else "respuesta")
    checks["db"] = _db_ok(case, tickets_before, tickets_after)
    checks["confirmation"] = confirmations == (1 if case["type"] == "ticket_create" else 0)
    return checks


def common_checks(case: dict, result: DeskResult, checks: dict[str, bool]) -> dict[str, bool]:
    """Los mismos controles para los dos sistemas, a partir de los de `score_code`.

    Sin la ruta. En fuera de alcance vale contestar o cortar: exigir el corte sería mirar la ruta de nuevo. Si la
    respuesta declinó como corresponde lo decide el juez.
    """
    accepted = {"respuesta", "fuera_de_alcance"} if case["type"] == "out_of_scope" else {"respuesta"}
    common = {name: ok for name, ok in checks.items() if name != "route"}
    return common | {"stop": result.stop_reason in accepted}
