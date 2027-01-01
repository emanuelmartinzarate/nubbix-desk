"""Línea de comandos de Nubbix Desk.

Uso:
    python src/main.py "consulta" --user ana@nubbix.com [--continue HILO] [--sequential] [--verbose]
    python src/main.py --resume HILO:CONFIRMACION --user ana@nubbix.com (--approve | --reject) [--verbose]

`--continue` lleva el `thread_id` de una respuesta anterior: la consulta se entiende como parte de esa charla.

El segundo comando sale completo en la respuesta que pide la confirmación. Con el HILO solo alcanza mientras
no se haya decidido ningún ticket de esa consulta.

stdout lleva solo el JSON del resultado; preguntas, avisos y errores van a stderr. Códigos de salida:
    0    consulta procesada, cortada por un límite o en pausa
    1    `stop_reason: error`, o una falla del programa
    2    uso o configuración (sin JSON)
    130  Ctrl+C mientras trabajaba. En la pregunta por un ticket solo la deja pendiente.
Si algo falla o se corta después de tener un resultado (por ejemplo, un ticket ya creado y otro en curso), se
imprime igual el JSON del último. Sin ninguno, no hay JSON.

El estado de cada consulta se guarda en CHECKPOINTS_DB para poder retomarla. Ese archivo contiene consultas y
emails de empleados: queda con permisos 600, si se pueden cambiar, y está en .gitignore. No se
borra solo.
"""

import argparse
import asyncio
import contextlib
import json
import re
import signal
import sqlite3
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

try:
    import termios
except ImportError:  # Windows
    termios = None

from agents.graph import (
    Confirmation,
    ContinueError,
    ResumeError,
    load_conversation,
    pending_confirmation,
    resume_query,
    run_query,
    unreadable_result,
    validate_continue,
    validate_resume,
)
from desk.config import ConfigError, Settings, load_settings
from desk.deps import Deps, open_deps
from desk.inputs import is_yes, validate_input
from desk.mcp_client import clean_text
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError
from desk.result import UNCONFIRMED_TICKET, DeskResult, one_line, resume_command
from desk.tracing import NO_TRACES, Tracer, nodes_to_stderr
from mcp_server.private import make_private
from mcp_server.validation import InvalidInput


@dataclass
class _Progress:
    """Lo último que se sabe de la consulta: se imprime aunque algo falle después."""

    result: DeskResult | None = None
    done: bool = False  # ya no falta nada más que cerrar
    tracer: Tracer = NO_TRACES


def _say(message: str, end: str = "\n") -> None:
    print(message, end=end, file=sys.stderr, flush=True)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mesa de ayuda de Nubbix: responde consultas de HR, IT y Finance.", allow_abbrev=False,
    )
    parser.add_argument("query", nargs="?", help="la consulta, entre comillas")
    parser.add_argument("--user", required=True, metavar="EMAIL", help="email del empleado")
    parser.add_argument(
        "--continue", dest="previous", metavar="HILO", help="sigue la charla de esa respuesta (su thread_id)"
    )
    parser.add_argument("--sequential", action="store_true", help="un especialista por vez, sin paralelo")
    parser.add_argument("--resume", metavar="HILO:CONFIRMACION", help="responde a un ticket pendiente")
    parser.add_argument("--verbose", action="store_true", help="una línea JSON por nodo del grafo, en stderr")
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument("--approve", action="store_true", help="con --resume: crea el ticket")
    decision.add_argument("--reject", action="store_true", help="con --resume: no crea el ticket")
    args = parser.parse_args(argv)
    decided = args.approve or args.reject
    if args.resume is None:
        if args.query is None:
            parser.error("falta la consulta, o --resume HILO:CONFIRMACION para retomar una")
        if decided:
            parser.error("--approve y --reject van con --resume")
    elif args.query is not None or args.sequential or args.previous is not None:
        parser.error("--resume no lleva consulta, --continue ni --sequential: retoma la original")
    elif not decided:
        parser.error("--resume necesita --approve o --reject")
    return args


@contextlib.asynccontextmanager
async def _open_checkpointer(path: Path) -> AsyncIterator[AsyncSqliteSaver]:
    async with contextlib.AsyncExitStack() as stack:
        try:
            make_private(path)
            # Una ruta que no sirve se descubre acá: si falla aiosqlite, su hilo puede imprimir un traceback.
            sqlite3.connect(path).close()
            saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(path)))
            await saver.setup()
        except (OSError, sqlite3.Error) as e:
            raise ConfigError(f"no se pudo abrir la base de CHECKPOINTS_DB: {e}") from e
        yield saver


def _is_terminal(stream) -> bool:
    return stream is not None and stream.isatty()


def _show(ticket: dict) -> None:
    _say(f"Categoría: {one_line(ticket['category'])}\nDescripción: {one_line(ticket['description'])}")


def _say_working() -> None:
    if _is_terminal(sys.stderr):
        _say("Procesando…")


def _discard_typed() -> None:
    """Lo que se tecleó antes de ver la pregunta no la contesta."""
    if termios:
        with contextlib.suppress(OSError, ValueError, termios.error):  # no es una terminal de verdad
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def _ask(ticket: dict, user_email: str) -> bool | None:
    """Pregunta por el ticket. None es Ctrl+C: ni sí ni no.

    Bloquea el loop de asyncio a propósito: no hay nada más corriendo, y un hilo esperando el teclado no se
    podría cortar.
    """
    # El Ctrl+C de asyncio cancela la tarea, pero no despierta a readline: hace falta el de siempre.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        _discard_typed()
        _say(f"\nEmpleado: {one_line(user_email)}")
        _show(ticket)
        _say("¿Crear el ticket? [s/N] ", end="")
        typed = sys.stdin.readline()
    except KeyboardInterrupt:
        _say("")
        return None
    except UnicodeDecodeError:
        typed = ""
    finally:
        signal.signal(signal.SIGINT, previous)
    return is_yes(typed)


async def _resume(
    confirmation: Confirmation, thread_id: str, user_email: str, approve: bool, deps: Deps,
    saver: AsyncSqliteSaver,
) -> DeskResult:
    try:
        return await resume_query(
            thread_id, user_email, approve, deps, saver, confirmation_id=confirmation.id
        )
    except asyncio.CancelledError:  # Ctrl+C con el ticket ya aprobado
        if approve:
            _say(UNCONFIRMED_TICKET)
        raise


async def _ask_while_pending(
    progress: _Progress, user_email: str, deps: Deps, saver: AsyncSqliteSaver
) -> None:
    """Con una persona en la terminal, pregunta y sigue acá mismo. Puede haber más de un ticket."""
    while progress.result.stop_reason == "pendiente_confirmacion":
        thread_id = progress.result.thread_id
        try:
            confirmation = await pending_confirmation(thread_id, user_email, saver)
        except Exception as e:  # queda pendiente: el resultado dice cómo seguir
            _say(f"aviso: no se pudo leer la confirmación pendiente: {e}")
            return
        if confirmation.ticket is None or confirmation.decided is not None:
            _say("aviso: esa confirmación ya se respondió desde otro lado")
            return
        approve = _ask(confirmation.ticket, user_email)
        if approve is None:
            command = resume_command(thread_id, confirmation.id, user_email)
            _say(f"El ticket queda pendiente. Para seguir:\n{command} --approve\n{command} --reject")
            return
        _say_working()
        try:
            progress.result = await _resume(confirmation, thread_id, user_email, approve, deps, saver)
        except ResumeError as e:  # la contestaron desde otra terminal mientras preguntaba
            _say(f"aviso: {e}")
            return


async def _run(args: argparse.Namespace, settings: Settings, progress: _Progress) -> None:
    # Lo que está mal escrito se avisa antes de abrir la base, cargar el modelo o llamar al LLM.
    if args.resume is None:
        validate_input(args.query, args.user, settings.max_query_chars)
        if args.previous is not None:
            validate_continue(args.previous)
    else:
        thread_id, separator, confirmation_id = args.resume.partition(":")
        confirmation_id = confirmation_id if separator else None
        validate_resume(thread_id, args.user, confirmation_id)
    conversation = None
    async with _open_checkpointer(settings.checkpoints_db) as saver:
        if args.previous is not None:
            conversation = await load_conversation(args.previous, args.user, saver)
        if args.resume is not None:
            try:
                confirmation = await pending_confirmation(thread_id, args.user, saver)
            except ResumeError:
                raise
            except Exception as e:  # no se decide a ciegas sobre un ticket que no se puede mostrar
                progress.result, progress.done = unreadable_result(thread_id, args.approve, e), True
                return
            confirmation.require(confirmation_id, args.approve)
            if confirmation.ticket:
                _say(f"Se {'aprueba' if args.approve else 'rechaza'} este ticket:")
                _show(confirmation.ticket)
            else:
                _say("El ticket ya estaba resuelto: se termina la consulta.")
        _say_working()
        async with open_deps(settings) as deps:
            progress.tracer = deps.tracer
            if args.resume is None:
                progress.result = await run_query(
                    args.query, args.user, deps, saver, parallel=not args.sequential, conversation=conversation,
                )
            else:
                progress.result = await _resume(
                    confirmation, thread_id, args.user, args.approve, deps, saver
                )
            if _is_terminal(sys.stdin) and _is_terminal(sys.stderr):
                await _ask_while_pending(progress, args.user, deps, saver)
            progress.done = True


def _to_json(result: DeskResult) -> str:
    """JSON legible, con los caracteres de control y de dirección escapados: no alteran la terminal."""
    text = clean_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    # Fuera de los strings todo es ASCII visible: lo que se escapa siempre está adentro de uno.
    return re.sub(r"[^\n -~]", lambda m: m[0] if m[0].isprintable() else json.dumps(m[0])[1:-1], text)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parse_args(argv)
    progress, code = _Progress(), 0
    try:
        # Lo que imprima una librería no puede mezclarse con el JSON.
        verbose = nodes_to_stderr() if args.verbose else contextlib.nullcontext()
        with contextlib.redirect_stdout(sys.stderr), verbose:
            asyncio.run(_run(args, load_settings(), progress))
    except KeyboardInterrupt:
        if progress.done:
            _say("\naviso: se interrumpió el cierre; el resultado está completo")
        else:
            _say("\nInterrumpido.")
            code = 130
    except (ConfigError, InvalidInput, ContinueError, ResumeError, IndexNotFoundError, IndexMismatchError) as e:
        _say(f"error: {e}")
        code = 2
    except Exception as e:
        if progress.done:
            _say(f"aviso: falló el cierre: {type(e).__name__}: {e}")
        else:
            _say(f"error: {type(e).__name__}: {e}")
            code = 1
    if progress.result:
        print(_to_json(progress.result), flush=True)
        if code == 0 and progress.result.stop_reason == "error":
            code = 1
    # Después del resultado: si Langfuse no responde, no lo demora.
    with contextlib.suppress(KeyboardInterrupt):
        progress.tracer.flush()
    return code
