"""Acceso a la base de tickets. Una conexión SQLite por operación y SQL siempre parametrizado."""

import contextlib
import os
import secrets
import sqlite3
import string
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from mcp_server.validation import InvalidInput, normalize_email

# La última novedad la carga el equipo que atiende el ticket, fuera de este sistema: acá solo se lee.
# Van las dos columnas o ninguna. En este orden, porque la restricción de la segunda nombra a la primera.
_UPDATE_COLUMNS = {
    "last_update": "TEXT",
    "last_update_at": "TEXT CHECK ((last_update IS NULL) = (last_update_at IS NULL))",
}
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    employee_email TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    {", ".join(f"{name} {spec}" for name, spec in _UPDATE_COLUMNS.items())}
)
"""
# La clave de idempotencia es interna: no sale en las respuestas.
_COLUMNS = (
    "ticket_id", "employee_email", "category", "description", "status", "created_at", *_UPDATE_COLUMNS,
)
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM tickets"
_ID_ALPHABET = string.ascii_uppercase + string.digits
_ID_ATTEMPTS = 5
_PRIVATE_LOCK = threading.Lock()


def _make_private(path: Path) -> None:
    """Deja la base legible solo por su dueño: tiene emails y reclamos. SQLite copia los permisos a sus auxiliares.

    Si ya existe no se la abre: al cerrarla, POSIX suelta los bloqueos de SQLite de todo el proceso. Por eso
    tampoco se la crea mientras otro hilo podría estar abriéndola.
    """
    with _PRIVATE_LOCK:
        # Si falta el directorio, el error lo da SQLite.
        with contextlib.suppress(FileExistsError, FileNotFoundError):
            os.close(os.open(path, os.O_CREAT | os.O_EXCL, 0o600))
        for file in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
            with contextlib.suppress(FileNotFoundError):
                if file.stat().st_mode & 0o077:
                    file.chmod(0o600)


def _new_ticket_id() -> str:
    return "TICK-" + "".join(secrets.choice(_ID_ALPHABET) for _ in range(6))


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Actualiza una base creada antes de que existieran las novedades."""

    def missing() -> list[str]:
        present = {row[1] for row in conn.execute("PRAGMA table_info(tickets)")}
        return [name for name in _UPDATE_COLUMNS if name not in present]

    if not missing():
        return
    with conn:
        # Con el bloqueo tomado se mira de nuevo: otro proceso pudo haberlas agregado.
        conn.execute("BEGIN IMMEDIATE")
        for name in missing():
            conn.execute(f"ALTER TABLE tickets ADD COLUMN {name} {_UPDATE_COLUMNS[name]}")


class TicketStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        _make_private(self.db_path)
        # No se crean directorios: una ruta mal configurada tiene que fallar.
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(_SCHEMA)
            _add_missing_columns(conn)
            with conn:
                yield conn

    def create(self, employee_email: str, category: str, description: str, idempotency_key: str) -> dict:
        """Crea el ticket, o devuelve el que este mismo empleado ya creó con esa clave."""
        email = normalize_email(employee_email)
        with self._connect() as conn:
            for attempt in range(1, _ID_ATTEMPTS + 1):
                row = (
                    _new_ticket_id(),
                    email,
                    category,
                    description.strip(),
                    "OPEN",
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    None,  # last_update
                    None,  # last_update_at
                )
                try:
                    conn.execute(
                        f"INSERT INTO tickets ({', '.join(_COLUMNS)}, idempotency_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (*row, idempotency_key),
                    )
                    return dict(zip(_COLUMNS, row))
                except sqlite3.IntegrityError:
                    # La restricción UNIQUE decide: así dos altas simultáneas no duplican.
                    previous = conn.execute(
                        f"{_SELECT} WHERE idempotency_key = ?", (idempotency_key,)
                    ).fetchone()
                    if previous:
                        ticket = dict(zip(_COLUMNS, previous))
                        if ticket["employee_email"] != email:
                            raise InvalidInput("La clave de idempotencia no es válida.") from None
                        return ticket
                    # Chocó el ID: se prueba con otro.
                    if attempt == _ID_ATTEMPTS:
                        raise

    def get(self, employee_email: str, ticket_id: str) -> dict | None:
        """El ticket, solo si es de este empleado."""
        with self._connect() as conn:
            row = conn.execute(
                f"{_SELECT} WHERE ticket_id = ? AND employee_email = ?",
                (ticket_id, normalize_email(employee_email)),
            ).fetchone()
        return dict(zip(_COLUMNS, row)) if row else None
