"""Server MCP de tickets por stdio: `python -m mcp_server.server`.

No confía en el cliente: valida todo acá. stdout es del protocolo, así que los logs van a stderr.
"""

import logging
import os
import sqlite3
from collections.abc import Callable

from mcp.server import MCPServer

from mcp_server.store import TicketStore
from mcp_server.validation import (
    InvalidInput,
    validate_create,
    validate_email,
    validate_idempotency_key,
    validate_ticket_id,
)

logger = logging.getLogger("nubbix.tickets")
server = MCPServer("nubbix-tickets", log_level="WARNING")


def _store() -> TicketStore:
    return TicketStore(os.environ.get("TICKETS_DB", "").strip() or "data/tickets.db")


def _error(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def _respond(operation: Callable[[], dict | None]) -> dict:
    try:
        ticket = operation()
    except InvalidInput as e:
        return _error("INVALID_INPUT", str(e))
    except (sqlite3.Error, OSError) as e:
        # El detalle queda en stderr, sin datos del empleado ni del ticket.
        logger.error("Falló la base de tickets: %s: %s", type(e).__name__, e)
        return _error("INTERNAL", "No se pudo acceder al sistema de tickets.")
    if ticket is None:
        return _error("NOT_FOUND", "No se encontró un ticket con ese ID.")
    return {"ok": True, "ticket": ticket}


@server.tool()
def create_ticket(employee_email: str, category: str, description: str, idempotency_key: str) -> dict:
    """Crea un ticket de soporte a nombre de un empleado y devuelve el ticket creado, en estado OPEN.

    Usala solo cuando el empleado pide abrir un ticket.

    Args:
        employee_email: email del empleado que pide el ticket.
        category: "IT", "HR" o "Finance", tal cual.
        description: el problema o pedido, de 10 a 1000 caracteres.
        idempotency_key: identificador del pedido, de 1 a 200 caracteres. Repetirlo al reintentar
            devuelve el mismo ticket en vez de crear otro.
    """

    def operation():
        validate_create(employee_email, category, description)
        validate_idempotency_key(idempotency_key)
        return _store().create(employee_email, category, description, idempotency_key)

    return _respond(operation)


@server.tool()
def get_ticket_status(employee_email: str, ticket_id: str) -> dict:
    """Consulta un ticket del empleado: estado, categoría, descripción, fecha de creación y última novedad.

    La última novedad (last_update y last_update_at) cuenta en qué se avanzó o qué falta. La carga el
    equipo que lo atiende, fuera de este sistema: ninguna tool la escribe y es nula si todavía no hay.

    Solo encuentra tickets de ese empleado; los de otra persona dan NOT_FOUND.

    Args:
        employee_email: email del empleado que consulta.
        ticket_id: ID con formato TICK- y 6 letras mayúsculas o números, por ejemplo TICK-A1B2C3.
    """

    def operation():
        validate_email(employee_email)
        validate_ticket_id(ticket_id)
        return _store().get(employee_email, ticket_id)

    return _respond(operation)


if __name__ == "__main__":
    server.run(transport="stdio")
