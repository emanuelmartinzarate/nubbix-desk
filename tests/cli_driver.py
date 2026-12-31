"""Corre la CLI en procesos aparte, con el LLM guionado y el server de tickets de verdad. No es un test.

Importar las librerías lleva varios segundos. Se importan una sola vez, en un proceso del que se copian (fork)
los demás: cada uno tiene igual su memoria, sus señales, su entorno y sus stdin, stdout y stderr.
"""

import asyncio
import contextlib
import multiprocessing
import os
import select
import sys
from multiprocessing import forkserver
from multiprocessing.connection import Connection
from unittest import mock

from desk import cli
from desk.deps import Deps
from desk.mcp_client import TicketClient
from fakes import RoleLLM, create, routed, text

# Solo corta un cuelgue: con la máquina cargada, arrancar un proceso puede tardar mucho.
CEILING_S = 300.0


class HangingLLM(RoleLLM):
    """Contesta el guion y después se queda pensando hasta que lo corten."""

    async def complete(self, **request):
        try:
            return await super().complete(**request)
        except IndexError:
            print("PENSANDO", file=sys.stderr, flush=True)
            await asyncio.sleep(3600)


SCRIPTS = {
    # Pregunta recién cuando ya hay algo tecleado, que no lee.
    "adelantado": lambda: RoleLLM(router=[routed("IT")], IT=[create(), text("Listo")]),
    "reanudar": lambda: RoleLLM(IT=[text("Listo")]),
    "colgado": lambda: HangingLLM(router=[routed("IT")], IT=[create()]),
}


def _child(script: str, argv: list[str], env: dict, cwd: str, streams: list[Connection]) -> None:
    for fd, stream in enumerate(streams):
        os.dup2(stream.fileno(), fd)
    sys.stdin, sys.stdout, sys.stderr = open(0), open(1, "w"), open(2, "w", buffering=1)
    os.chdir(cwd)  # así no lee el .env del usuario
    os.environ.clear()
    os.environ.update(env)

    @contextlib.asynccontextmanager
    async def fake_open_deps(settings):
        print("esto lo escribe una librería")  # no tiene que llegar a stdout
        if script == "adelantado":
            select.select([sys.stdin], [], [])
        async with TicketClient(settings.tickets_db, timeout_s=CEILING_S) as tickets:
            yield Deps(settings, SCRIPTS[script](), index=None, embedder=None, tickets=tickets)

    cli.open_deps = fake_open_deps
    sys.exit(cli.main(argv))


def start(script: str, argv: list[str], *, env: dict, cwd, stdin: int, stdout: int, stderr: int):
    """Arranca la CLI con esos descriptores, que siguen siendo de quien llama."""
    context = multiprocessing.get_context("forkserver")
    context.set_forkserver_preload(["cli_driver"])
    # El proceso base no recibe sys.path, y si no encuentra el módulo sigue sin avisar.
    with mock.patch.dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)):
        forkserver.ensure_running()
    streams = [Connection(os.dup(fd)) for fd in (stdin, stdout, stderr)]
    process = context.Process(target=_child, args=(script, argv, env, str(cwd), streams))
    process.start()
    for stream in streams:
        stream.close()
    return process
