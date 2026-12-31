"""Cliente del server MCP de tickets: lo lanza como proceso aparte y le habla por stdio."""

import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

import mcp_server

_SERVER_ARGS = ["-m", "mcp_server.server"]
# El server arranca parado acá: así `-m` lo encuentra sin depender del directorio de quien llama.
_ROOT = Path(mcp_server.__file__).resolve().parents[1]


class ToolBackendError(Exception):
    """El server de tickets no respondió algo usable: no arrancó, se cayó, tardó o contestó mal."""


def clean_text(text: str) -> str:
    """Cambia por "?" los surrogates sueltos, que rompen la sesión MCP al serializar."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _parse(result) -> dict:
    """El cuerpo `{"ok": ..., "ticket" | "error": ...}` que devuelven las tools del server."""
    # is_error son argumentos mal armados o una excepción del server: con args ya validados, es un bug.
    if result.is_error:
        raise ToolBackendError("el server de tickets rechazó la llamada")
    try:
        body = json.loads(result.content[0].text)
        if body["ok"]:
            valid = isinstance(body["ticket"], dict)
        else:
            valid = {"code", "message"} <= body["error"].keys()
    except (ValueError, LookupError, TypeError, AttributeError) as e:
        raise ToolBackendError("respuesta ilegible del server de tickets") from e
    if not valid:
        raise ToolBackendError("respuesta ilegible del server de tickets")
    return body


class TicketClient:
    """Una sesión con el server, compartida por todos los especialistas.

    `async with` tiene que abrirse y cerrarse en la misma tarea; `call` se puede usar desde otras.
    """

    def __init__(self, db_path: Path, timeout_s: float = 10.0):
        self._db_path = Path(db_path).resolve()
        self._timeout_s = timeout_s
        self._client: Client | None = None

    async def __aenter__(self) -> "TicketClient":
        # El SDK suma `env` a un mínimo seguro (PATH, HOME...): las API keys no llegan al server.
        params = StdioServerParameters(
            command=sys.executable, args=_SERVER_ARGS, env={"TICKETS_DB": str(self._db_path)}, cwd=_ROOT,
        )
        client = Client(params, read_timeout_seconds=self._timeout_s)
        try:
            await client.__aenter__()
        except Exception as e:
            raise ToolBackendError("no se pudo iniciar el server de tickets") from e
        self._client = client
        return self

    async def __aexit__(self, *exc_info) -> None:
        client, self._client = self._client, None
        if client:
            # El cierre es el mismo haya o no una excepción. Si se la pasara, el SDK la devolvería envuelta en
            # un ExceptionGroup y quien llama ya no la reconocería.
            await client.__aexit__(None, None, None)

    async def call(self, tool: str, arguments: dict) -> dict:
        if self._client is None:
            raise ToolBackendError("el cliente de tickets no está abierto")
        arguments = {k: clean_text(v) if isinstance(v, str) else v for k, v in arguments.items()}
        try:
            result = await self._client.call_tool(tool, arguments)
        except Exception as e:
            raise ToolBackendError(f"falló la llamada al server de tickets: {type(e).__name__}") from e
        return _parse(result)
