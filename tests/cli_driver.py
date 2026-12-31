"""Corre la CLI real en otro proceso, con el LLM guionado y el server de tickets de verdad.

Uso: python cli_driver.py GUION [argumentos de la CLI]. No es un test: lo lanza `test_cli.py`.
"""

import asyncio
import contextlib
import sys

from desk import cli
from desk.deps import Deps
from desk.mcp_client import TicketClient
from fakes import RoleLLM, create, routed, text


class HangingLLM(RoleLLM):
    """Contesta el guion y después se queda pensando."""

    async def complete(self, **request):
        try:
            return await super().complete(**request)
        except IndexError:
            print("PENSANDO", file=sys.stderr, flush=True)
            await asyncio.sleep(60)


SCRIPTS = {
    "ticket": lambda: RoleLLM(router=[routed("IT")], IT=[create(), text("Listo")]),
    "reanudar": lambda: RoleLLM(IT=[text("Listo")]),
    "colgado": lambda: HangingLLM(router=[routed("IT")], IT=[create()]),
}


@contextlib.asynccontextmanager
async def fake_open_deps(settings):
    print("esto lo escribe una librería")  # no tiene que llegar a stdout
    async with TicketClient(settings.tickets_db) as tickets:
        yield Deps(settings, SCRIPTS[sys.argv[1]](), index=None, embedder=None, tickets=tickets)


cli.open_deps = fake_open_deps
sys.exit(cli.main(sys.argv[2:]))
