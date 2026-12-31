"""Registro de lo que decidió el empleado sobre cada ticket, en la misma base que el estado de las consultas.

La primera decisión vale. La clave única la resuelve SQLite, así que también vale entre procesos: si uno
aprueba y otro rechaza a la vez, uno solo sigue. No alcanza con el estado del grafo, que cada proceso lee antes
de que el otro escriba.
"""

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ticket_decisions (
    thread_id TEXT NOT NULL,
    confirmation_id TEXT NOT NULL,
    approved INTEGER NOT NULL,
    PRIMARY KEY (thread_id, confirmation_id)
)
"""


async def read_decisions(saver: AsyncSqliteSaver, thread_id: str) -> dict[str, bool]:
    """Lo decidido en ese hilo, en orden: id de la confirmación → aprobada."""
    async with saver.lock:
        await saver.conn.execute(_SCHEMA)
        rows = await saver.conn.execute_fetchall(
            "SELECT confirmation_id, approved FROM ticket_decisions WHERE thread_id = ? ORDER BY rowid",
            (thread_id,),
        )
    return {confirmation_id: bool(approved) for confirmation_id, approved in rows}


async def record_decision(
    saver: AsyncSqliteSaver, thread_id: str, confirmation_id: str, approved: bool
) -> bool:
    """Anota la decisión si no había una y devuelve la que vale, que puede ser otra."""
    async with saver.lock:
        await saver.conn.execute(_SCHEMA)
        await saver.conn.execute(
            "INSERT INTO ticket_decisions VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (thread_id, confirmation_id, approved),
        )
        await saver.conn.commit()
    return (await read_decisions(saver, thread_id))[confirmation_id]
