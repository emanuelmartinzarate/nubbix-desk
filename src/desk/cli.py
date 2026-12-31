"""Línea de comandos de Nubbix Desk.

Uso:
    python src/main.py "consulta" --user ana@nubbix.com [--sequential]
    python src/main.py --resume ID --user ana@nubbix.com (--approve | --reject)

stdout lleva solo el JSON del resultado; preguntas, avisos y errores van a stderr. Códigos de salida:
    0    consulta procesada, cortada por un límite o en pausa
    1    `stop_reason: error`, o no se pudo empezar por una falla (sin JSON)
    2    uso o configuración (sin JSON)
    130  Ctrl+C mientras trabajaba (sin JSON). En la pregunta por un ticket solo la deja pendiente.

El estado de cada consulta se guarda en CHECKPOINTS_DB para poder retomarla. Ese archivo contiene consultas y
emails de empleados: se crea con permisos 600 y está en .gitignore. No se borra solo.
"""

import argparse
import asyncio
import contextlib
import json
import os
import signal
import sqlite3
import sys
import unicodedata
from collections.abc import AsyncIterator
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agents.graph import (
    Confirmation,
    ResumeError,
    pending_confirmation,
    resume_query,
    run_query,
    validate_resume,
)
from desk.config import ConfigError, Settings, load_settings
from desk.deps import Deps, open_deps
from desk.inputs import validate_input
from desk.mcp_client import clean_text
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError
from desk.result import UNCONFIRMED_TICKET, DeskResult, resume_command
from mcp_server.validation import InvalidInput

_YES = {"s", "si", "sí"}


def _say(message: str, end: str = "\n") -> None:
    print(message, end=end, file=sys.stderr, flush=True)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mesa de ayuda de Nubbix: responde consultas de HR, IT y Finance.", allow_abbrev=False,
    )
    parser.add_argument("query", nargs="?", help="la consulta, entre comillas")
    parser.add_argument("--user", required=True, metavar="EMAIL", help="email del empleado")
    parser.add_argument("--sequential", action="store_true", help="un especialista por vez, sin paralelo")
    parser.add_argument("--resume", metavar="ID", help="retoma una consulta que espera una confirmación")
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument("--approve", action="store_true", help="con --resume: crea el ticket")
    decision.add_argument("--reject", action="store_true", help="con --resume: no crea el ticket")
    args = parser.parse_args(argv)
    decided = args.approve or args.reject
    if args.resume is None:
        if args.query is None:
            parser.error("falta la consulta, o --resume ID para retomar una")
        if decided:
            parser.error("--approve y --reject van con --resume")
    elif args.query is not None or args.sequential:
        parser.error("--resume no lleva consulta ni --sequential: retoma la original")
    elif not decided:
        parser.error("--resume necesita --approve o --reject")
    return args


@contextlib.asynccontextmanager
async def _open_checkpointer(path: Path) -> AsyncIterator[AsyncSqliteSaver]:
    async with contextlib.AsyncExitStack() as stack:
        try:
            # Se crea acá para fijar los permisos; SQLite se los copia a sus archivos auxiliares.
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
            saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(path)))
            await saver.setup()
        except (OSError, sqlite3.Error) as e:
            raise ConfigError(f"no se pudo abrir la base de CHECKPOINTS_DB: {e}") from e
        yield saver


def _is_terminal(stream) -> bool:
    return stream is not None and stream.isatty()


def _one_line(text: str) -> str:
    """Sin saltos ni caracteres invisibles: el texto lo escribió un modelo y no puede imitar otra pantalla."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _ask(ticket: dict, user_email: str) -> bool | None:
    """Pregunta por el ticket. None es Ctrl+C: ni sí ni no.

    Bloquea el loop de asyncio a propósito: no hay nada más corriendo, y un hilo esperando el teclado no se
    podría cortar.
    """
    # El Ctrl+C de asyncio cancela la tarea, pero no despierta a readline: hace falta el de siempre.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        _say(f"\nEmpleado: {_one_line(user_email)}")
        _say(f"Categoría: {_one_line(ticket['category'])}")
        _say(f"Descripción: {_one_line(ticket['description'])}")
        _say("¿Crear el ticket? [s/N] ", end="")
        typed = sys.stdin.readline()
    except KeyboardInterrupt:
        _say("")
        return None
    except UnicodeDecodeError:
        typed = ""
    finally:
        signal.signal(signal.SIGINT, previous)
    # NFC: algunas terminales mandan la tilde como un carácter aparte.
    return unicodedata.normalize("NFC", typed).strip().lower() in _YES


async def _resume(
    thread_id: str, user_email: str, approve: bool, deps: Deps, saver: AsyncSqliteSaver,
    confirmation: Confirmation | None = None,
) -> DeskResult:
    try:
        return await resume_query(
            thread_id, user_email, approve, deps, saver,
            confirmation_id=confirmation.id if confirmation else None,
        )
    except asyncio.CancelledError:  # Ctrl+C con el ticket ya aprobado
        if approve:
            _say(UNCONFIRMED_TICKET)
        raise


async def _ask_while_pending(
    result: DeskResult, user_email: str, deps: Deps, saver: AsyncSqliteSaver
) -> DeskResult:
    """Con una persona en la terminal, pregunta y sigue acá mismo. Puede haber más de un ticket."""
    while result.stop_reason == "pendiente_confirmacion":
        try:
            confirmation = await pending_confirmation(result.thread_id, user_email, saver)
            approve = _ask(confirmation.ticket, user_email)
            if approve is None:
                command = resume_command(result.thread_id, user_email)
                _say(f"El ticket queda pendiente. Para seguir:\n{command} --approve\n{command} --reject")
                return result
            result = await _resume(result.thread_id, user_email, approve, deps, saver, confirmation)
        except ResumeError as e:  # la contestaron desde otra terminal: lo hecho hasta acá se informa igual
            _say(f"aviso: {e}")
            return result
    return result


async def _run(args: argparse.Namespace, settings: Settings) -> DeskResult:
    # Lo que está mal escrito se avisa antes de abrir la base, cargar el modelo o llamar al LLM.
    if args.resume is None:
        validate_input(args.query, args.user, settings.max_query_chars)
    else:
        validate_resume(args.resume, args.user)
    async with _open_checkpointer(settings.checkpoints_db) as saver:
        if args.resume is not None:
            try:
                await pending_confirmation(args.resume, args.user, saver)
            except ResumeError:
                raise
            except Exception:  # estado ilegible: lo informa `resume_query`
                pass
        async with open_deps(settings) as deps:
            if args.resume is None:
                result = await run_query(args.query, args.user, deps, saver, parallel=not args.sequential)
            else:
                result = await _resume(args.resume, args.user, args.approve, deps, saver)
            if _is_terminal(sys.stdin) and _is_terminal(sys.stderr):
                result = await _ask_while_pending(result, args.user, deps, saver)
            return result


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parse_args(argv)
    try:
        # Lo que imprima una librería no puede mezclarse con el JSON.
        with contextlib.redirect_stdout(sys.stderr):
            result = asyncio.run(_run(args, load_settings()))
    except KeyboardInterrupt:
        _say("\nInterrumpido.")
        return 130
    except (ConfigError, InvalidInput, ResumeError, IndexNotFoundError, IndexMismatchError) as e:
        _say(f"error: {e}")
        return 2
    except Exception as e:
        _say(f"error: {type(e).__name__}: {e}")
        return 1
    print(clean_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2)))
    return 1 if result.stop_reason == "error" else 0
