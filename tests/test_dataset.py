"""Estructura del dataset de evaluación y su coherencia con la semilla, el corpus y la tabla de revisión."""

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest

from mcp_server.validation import CATEGORIES, validate_create, validate_ticket_id

EVALS = Path("evals")
CORPUS = Path("data/corpus")
TEST_EMPLOYEE = "ana@nubbix.com"

FIELDS = {
    "id", "query", "type", "expected_route", "requires_ticket_action",
    "expected_tools", "expected_answer", "confirm", "expected_category",
}
COUNTS = {
    "hr": 8, "it": 6, "finance": 8, "ticket_create": 5,
    "ticket_status": 4, "cross_domain": 5, "out_of_scope": 4,
}
DOMAINS = ["HR", "IT", "Finance"]
SINGLE_ROUTE = {
    "hr": ["HR"], "it": ["IT"], "finance": ["Finance"],
    "ticket_create": ["IT"], "ticket_status": ["IT"], "out_of_scope": [],
}
SOURCE_DOMAIN = {"hr_policies.md": "HR", "it_manual.md": "IT", "finance_processes.md": "Finance"}
# Cómo se dice cada estado en la respuesta: el código de la base no alcanza.
STATUS_WORDS = {"OPEN": "abierto", "IN_PROGRESS": "en curso", "CLOSED": "cerrado"}
DOC_TYPES = {"hr", "it", "finance", "cross_domain"}

_TICKET_ID = re.compile(r"TICK-\w+")
_REVIEW_ROW = re.compile(r"^\| (q\d{2}) \|", re.MULTILINE)
_QUOTE = re.compile(r"`(\w+\.md)`: «([^»]+)»")


def load_rows() -> list[dict]:
    lines = (EVALS / "dataset.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def load_seed() -> dict[str, dict]:
    tickets = json.loads((EVALS / "seed_tickets.json").read_text(encoding="utf-8"))
    by_id = {t["ticket_id"]: t for t in tickets}
    assert len(by_id) == len(tickets), "IDs de ticket repetidos en la semilla"
    return by_id


def load_review() -> dict[str, dict]:
    """Las filas de las tablas de revisión, por ID."""
    text = (EVALS / "dataset-review.md").read_text(encoding="utf-8")
    tables, _, _ = text.partition("## Decisiones")
    rows = {}
    for line in tables.splitlines():
        if not _REVIEW_ROW.match(line):
            continue
        cells = [c.strip() for c in line.strip().removeprefix("|").removesuffix("|").split("|")]
        assert len(cells) == 6, f"Fila con {len(cells)} columnas: {line}"
        row_id, query, route, answer, citation, verdict = cells
        assert row_id not in rows, f"{row_id} repetido en la revisión"
        rows[row_id] = {
            "query": query, "route": route, "answer": answer, "citation": citation, "verdict": verdict,
        }
    return rows


def review_citations() -> str:
    # Solo la columna de citas: en la de correcciones se puede escribir cualquier cosa.
    return "\n".join(row["citation"] for row in load_review().values())


def rows_of(kind: str) -> list[dict]:
    return [r for r in load_rows() if r["type"] == kind]


def test_forty_rows_with_unique_ids_and_queries():
    rows = load_rows()
    assert [r["id"] for r in rows] == [f"q{n:02d}" for n in range(1, 41)]
    assert len({r["query"].casefold() for r in rows}) == 40


def test_rows_have_the_expected_fields():
    for row in load_rows():
        assert set(row) == FIELDS, row["id"]
        assert row["query"].strip() and row["expected_answer"].strip(), row["id"]


def test_counts_by_type():
    assert Counter(r["type"] for r in load_rows()) == COUNTS


def test_routes():
    for row in load_rows():
        route = row["expected_route"]
        # Sin repetidos, sin valores desconocidos y en el orden fijo.
        assert route == [d for d in DOMAINS if d in route], row["id"]
        if row["type"] == "cross_domain":
            assert len(route) >= 2, row["id"]
        else:
            assert route == SINGLE_ROUTE[row["type"]], row["id"]


def test_tools_and_ticket_action():
    for row in load_rows():
        kind = row["type"]
        if kind == "ticket_create":
            tools = ["create_ticket"] if row["confirm"] else []
        elif kind == "ticket_status":
            tools = ["get_ticket_status"]
        else:
            tools = ["search_docs"] if kind in DOC_TYPES else []
        assert row["expected_tools"] == tools, row["id"]
        assert row["requires_ticket_action"] is kind.startswith("ticket_"), row["id"]


def test_confirm_only_on_ticket_create():
    creates = rows_of("ticket_create")
    assert all(isinstance(r["confirm"], bool) for r in creates)
    assert sum(r["confirm"] for r in creates) == 3
    assert all(r["confirm"] is None for r in load_rows() if r["type"] != "ticket_create")
    assert all(("no se creó" in r["expected_answer"]) is not r["confirm"] for r in creates)


def test_expected_category_only_on_tickets_that_get_stored():
    for row in load_rows():
        if row["type"] == "ticket_create" and row["confirm"]:
            assert row["expected_category"] in CATEGORIES, row["id"]
        else:
            assert row["expected_category"] is None, row["id"]


def test_seed_tickets_are_valid_rows():
    seed = load_seed()
    for ticket_id, ticket in seed.items():
        assert set(ticket) == {
            "ticket_id", "employee_email", "category", "description", "status",
            "last_update", "last_update_at",
        }
        validate_ticket_id(ticket_id)
        validate_create(ticket["employee_email"], ticket["category"], ticket["description"])
        assert ticket["category"] in CATEGORIES
        assert ticket["status"] in STATUS_WORDS
        assert ticket["last_update"].strip()
        updated_at = datetime.fromisoformat(ticket["last_update_at"])
        assert (updated_at.year, updated_at.month) == (2026, 12) and updated_at.tzinfo
    first = seed["TICK-A1B2C3"]
    assert (first["employee_email"], first["category"], first["status"]) == (TEST_EMPLOYEE, "IT", "OPEN")
    assert any(
        t["employee_email"] == TEST_EMPLOYEE and t["category"] != "IT" and t["status"] != "OPEN"
        for t in seed.values()
    )


def test_ticket_status_rows_match_the_seed():
    seed = load_seed()
    kinds = Counter()
    not_found_answers = set()
    for row in rows_of("ticket_status"):
        (ticket_id,) = _TICKET_ID.findall(row["query"])
        validate_ticket_id(ticket_id)
        ticket = seed.get(ticket_id)
        if ticket and ticket["employee_email"] == TEST_EMPLOYEE:
            kinds["own"] += 1
            assert STATUS_WORDS[ticket["status"]] in row["expected_answer"], row["id"]
            # La novedad va tal cual; solo cambia la mayúscula inicial, porque sigue a los dos puntos.
            assert row["expected_answer"].casefold().endswith(f": {ticket['last_update']}".casefold()), row["id"]
        else:
            kinds["foreign" if ticket else "missing"] += 1
            not_found_answers.add(row["expected_answer"].replace(ticket_id, "<ID>"))
    assert kinds == {"own": 2, "missing": 1, "foreign": 1}
    # Un ticket ajeno se responde igual que uno inexistente.
    assert len(not_found_answers) == 1
    assert "No se encontró" in not_found_answers.pop()


def test_assignment_examples_are_included_verbatim():
    text = Path("Ejemplos ilustrativos de consultas.md").read_text(encoding="utf-8")
    examples = re.findall(r'^- \*\*.*?\*\* "(.+)"$', text, re.MULTILINE)
    assert len(examples) == 6
    assert set(examples) <= {r["query"] for r in load_rows()}


def test_review_table_matches_the_dataset():
    review = load_review()
    rows = load_rows()
    assert list(review) == [r["id"] for r in rows]
    for row in rows:
        shown = review[row["id"]]
        assert shown["query"] == row["query"], row["id"]
        assert shown["answer"] == row["expected_answer"], row["id"]
        assert shown["route"] == (", ".join(row["expected_route"]) or "(vacía)"), row["id"]


def test_review_is_filled_in():
    assert all(shown["verdict"] for shown in load_review().values())


def test_review_says_who_approves_like_confirm():
    review = load_review()
    for row in rows_of("ticket_create"):
        action = "aprueba" if row["confirm"] else "rechaza"
        assert review[row["id"]]["citation"].endswith(f"La persona **{action}**"), row["id"]


def test_review_seed_notes_match_the_seed():
    seed, review = load_seed(), load_review()
    for row in rows_of("ticket_status"):
        (ticket_id,) = _TICKET_ID.findall(row["query"])
        ticket = seed.get(ticket_id)
        if ticket is None:
            note = "no existe"
        else:
            owner = ticket["employee_email"].partition("@")[0]
            if ticket["employee_email"] == TEST_EMPLOYEE:
                note = (
                    f"es de {owner}, categoría {ticket['category']}, estado {ticket['status']}. "
                    f"Novedad: {ticket['last_update']}"
                )
            else:
                note = f"es de {owner}, no de ana"
        assert review[row["id"]]["citation"] == f"Semilla: {ticket_id} {note}", row["id"]


@pytest.mark.parametrize("source", SOURCE_DOMAIN)
def test_review_quotes_are_verbatim(source):
    text = (CORPUS / source).read_text(encoding="utf-8")
    quotes = [quote for name, quote in _QUOTE.findall(review_citations()) if name == source]
    assert quotes
    for quote in quotes:
        assert quote in text, quote


def test_every_quote_names_a_corpus_file():
    citations = review_citations()
    quotes = _QUOTE.findall(citations)
    assert citations.count("«") == len(quotes)
    assert {name for name, _ in quotes} <= set(SOURCE_DOMAIN)


def test_each_routed_domain_is_backed_by_a_quote():
    review = load_review()
    for row in load_rows():
        quoted = {SOURCE_DOMAIN[name] for name, _ in _QUOTE.findall(review[row["id"]]["citation"])}
        expected = set(row["expected_route"]) if row["type"] in DOC_TYPES else set()
        assert quoted == expected, row["id"]
