"""La base de tickets de cada caso: se arma con la semilla y se compara antes y después."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from mcp_server.store import TicketStore

SEED_FILE = Path(__file__).with_name("seed_tickets.json")

# La semilla no trae la fecha de alta, que la base exige. Son anteriores a la última novedad de cada ticket, y
# la de TICK-7K2M9Q coincide con lo que dice q28: "Lo abrí hace unas semanas".
CREATED_AT = {
    "TICK-7K2M9Q": "2026-12-02T12:20:00+00:00",
    "TICK-P4X8Z1": "2026-12-09T11:05:00+00:00",
    "TICK-A1B2C3": "2026-12-11T09:40:00+00:00",
}


def seed(db_path: Path) -> None:
    """Crea la base con los tickets de la semilla. La tabla la arma el propio store."""
    TicketStore(db_path).get("", "")
    tickets = [
        {**ticket, "created_at": CREATED_AT[ticket["ticket_id"]]}
        for ticket in json.loads(SEED_FILE.read_text(encoding="utf-8"))
    ]
    names = list(tickets[0])
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executemany(
            f"INSERT INTO tickets ({', '.join(names)}) VALUES ({', '.join(f':{n}' for n in names)})", tickets
        )


def snapshot(db_path: Path) -> list[dict]:
    """La tabla entera, por ID."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM tickets ORDER BY ticket_id")]
