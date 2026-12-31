"""Herramientas que ve el modelo, con permisos fijados en código según el rol.

El modelo solo elige la herramienta y sus argumentos. El documento que puede leer, el email del
empleado y la clave de idempotencia los pone el código.
"""

import asyncio
import copy
import json
import threading
from dataclasses import dataclass

from desk.config import Settings
from desk.llm import ToolCall
from desk.mcp_client import TicketClient, ToolBackendError, clean_text
from desk.rag.embeddings import Embedder
from desk.rag.index_store import Index
from desk.rag.models import DOMAIN_SOURCES
from desk.rag.retrieval import retrieve
from desk.tracing import NO_TRACES, Tracer
from mcp_server.validation import CATEGORIES, InvalidInput, validate_create

SENSITIVE_TOOLS = frozenset({"create_ticket"})

_TICKET_FIELDS = ("ticket_id", "category", "description", "status", "last_update", "last_update_at")
_NO_UPDATE = "Todavía sin novedades"
# Los errores del server que no están acá cortan la consulta.
_ERROR_STATUS = {"INVALID_INPUT": "correctable", "NOT_FOUND": "not_found"}
# El stemmer de BM25 guarda estado y los especialistas en paralelo buscan desde hilos distintos.
_SEARCH_LOCK = threading.Lock()


@dataclass(frozen=True)
class ToolResult:
    content: str
    status: str  # ok | not_found | correctable | fatal
    ticket_id: str | None = None  # solo cuando se creó un ticket
    detail: str = ""  # la excepción de una falla: solo para la traza, nunca para el modelo ni el empleado


def call_key(call: ToolCall) -> str:
    """Identifica una llamada por lo que pide, no por su id: sirve para detectar repeticiones."""
    return json.dumps([call.name, call.arguments], sort_keys=True, ensure_ascii=False)


def _tool(name: str, description: str, /, **properties: dict) -> dict:
    """Definición en el formato de la API. Todos los argumentos son strings obligatorios."""
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": {key: {"type": "string", **spec} for key, spec in properties.items()},
            "required": list(properties),
            "additionalProperties": False,
        },
    }


# Va en la herramienta y no en los prompts: así vale igual para los especialistas y para el agente único.
_HOW_TO_ANSWER = (
    "Al responder con los fragmentos: 1) Escribí cada límite que nombres, también los que sumes como contexto, "
    "con las palabras del documento («antes de», «menos de», «más de», «hasta»), aunque la pregunta use otras: "
    "«más de 5» no es «a partir de 5» ni «desde 5», y «antes del 5» no es «hasta el 5». 2) Si preguntan si "
    "pueden, si les corresponde o si llegan a tiempo, compará primero lo que contaron con la regla. Si la regla "
    "lo define, la primera frase es esa conclusión, sí o no, sin «probablemente» y con lo que implica para el "
    "empleado: que no figure una excepción no la pone en duda. Si no lo define, decí que no está en la "
    "documentación, sin suponer un sí ni un no. 3) No avises que falta algo que no preguntaron, ni pongas en "
    "duda lo que ya contestaste."
)


def _search_tool(scope: str) -> dict:
    return _tool(
        "search_docs",
        f"Busca en {scope} de Nubbix y devuelve los fragmentos más relevantes. Usala antes de "
        f"responder cualquier pregunta sobre reglas, plazos, montos o procedimientos. {_HOW_TO_ANSWER}",
        query={"description": "Qué buscar, en español, con las palabras clave del tema."},
    )


_SEARCH_SCOPES = {
    "HR": "las políticas de Recursos Humanos (licencias, vacaciones, home office, feriados y beneficios)",
    "IT": "el manual de IT y Seguridad (accesos, equipos, contraseñas, backups, soporte y bajas)",
    "Finance": (
        "los procesos de Finanzas (reintegros, viáticos, compras, sueldos, reembolsos educativos, "
        "bonos por desempeño y facturación)"
    ),
    "single": "la documentación interna (Recursos Humanos, IT y Finanzas)",
}

_CREATE_TICKET = _tool(
    "create_ticket",
    "Propone un ticket a nombre del empleado, para cualquier área de la empresa. El sistema se lo muestra y "
    "lo crea solo si lo aprueba. Usala apenas pide un ticket o registrar un reclamo o pedido, como orden o "
    "como pregunta, y el mensaje trae algún motivo, aunque sean dos palabras: no hacen falta más detalles ni "
    "buscar antes en la documentación. "
    "Ante una consulta o un problema sin ese pedido, no la uses. Si devuelve un ID, el empleado ya lo aprobó y "
    "el ticket está creado: contale el ID y, en pocas palabras, para qué es.",
    category={"enum": list(CATEGORIES), "description": "Área que tiene que atenderlo."},
    description={
        "description": "El motivo con las palabras del empleado, en una oración de 10 a 1000 caracteres. Sin "
        "causas, fechas, pedidos ni detalles que no haya escrito.",
    },
)
_GET_TICKET_STATUS = _tool(
    "get_ticket_status",
    "Consulta un ticket del empleado. Usala cuando pregunta por un ticket y da su ID. Al responder, contá "
    "el tema, el estado en palabras simples y la última novedad o qué falta para avanzar.",
    ticket_id={"description": "ID del ticket, por ejemplo TICK-A1B2C3."},
)

_ROLE_TICKET_TOOLS = {"HR": (), "Finance": (), "IT": (_CREATE_TICKET, _GET_TICKET_STATUS)}
_ROLE_TICKET_TOOLS["single"] = _ROLE_TICKET_TOOLS["IT"]


def _check_arguments(arguments: dict, schema: dict) -> tuple[dict, str | None]:
    """Los argumentos declarados en el esquema (el resto se descarta) y, si hay uno mal, el problema."""
    clean, bad = {}, []
    for name in schema["properties"]:
        value = arguments.get(name)
        if isinstance(value, str):
            clean[name] = clean_text(value)
        else:
            bad.append(name)
    if bad:
        return clean, f"Faltan argumentos o no son texto: {', '.join(bad)}. Volvé a llamar la herramienta."
    for name, spec in schema["properties"].items():
        if "enum" in spec and clean[name] not in spec["enum"]:
            return clean, f"El argumento {name} tiene que ser uno de: {', '.join(spec['enum'])}."
    return clean, None


class Toolbox:
    def __init__(
        self, definitions: list[dict], *, sources: frozenset[str], index: Index, embedder: Embedder,
        tickets: TicketClient, user_email: str, settings: Settings, tracer: Tracer = NO_TRACES,
    ):
        self._definitions = {d["name"]: d for d in definitions}
        self._sources = sources
        self._index = index
        self._embedder = embedder
        self._tickets = tickets
        self._user_email = user_email
        self._settings = settings
        self._tracer = tracer

    def model_tools(self) -> list[dict]:
        return copy.deepcopy(list(self._definitions.values()))

    def precheck(self, call: ToolCall) -> ToolResult | None:
        """El rechazo que daría `execute`, o None si la llamada puede seguir. No tiene efectos.

        Sirve para no pedirle al empleado que confirme algo que después se va a rechazar.
        """
        return self._check_permission(call) or self._check_call(call)[1]

    def clean_arguments(self, call: ToolCall) -> dict:
        """Los argumentos tal como los va a usar `execute`: lo que hay que mostrar al confirmar.

        Solo para llamadas que pasaron `precheck`.
        """
        return self._check_call(call)[0]

    def _check_permission(self, call: ToolCall) -> ToolResult | None:
        if call.name in self._definitions:
            return None
        return ToolResult(
            f"La herramienta {call.name!r} no está disponible. "
            f"Podés usar: {', '.join(self._definitions)}.",
            "correctable",
        )

    def _check_call(self, call: ToolCall) -> tuple[dict, ToolResult | None]:
        """Los argumentos limpios de una herramienta permitida y, si no sirven, el rechazo."""
        arguments, problem = _check_arguments(call.arguments, self._definitions[call.name]["input_schema"])
        if not problem and call.name == "create_ticket":
            # El server la guarda sin espacios de los bordes.
            arguments["description"] = arguments["description"].strip()
            try:
                validate_create(self._user_email, arguments["category"], arguments["description"])
            except InvalidInput as e:
                problem = str(e)
        return arguments, ToolResult(problem, "correctable") if problem else None

    async def execute(
        self, call: ToolCall, *, idempotency_key: str | None = None, approved: bool = False,
    ) -> ToolResult:
        as_type = "retriever" if call.name == "search_docs" else "tool"
        with self._tracer.span(call.name, as_type, input=call.arguments) as span:
            result = await self._execute(call, idempotency_key, approved)
            level = {"correctable": "WARNING", "fatal": "ERROR"}.get(result.status, "DEFAULT")
            span.update(output=result.content, level=level, status_message=result.detail or result.status)
            return result

    def trace_skipped(self, calls: list[ToolCall], skipped: dict[str, ToolResult]) -> None:
        """Deja en la traza las llamadas que no se van a ejecutar, con el motivo."""
        for call in calls:
            if result := skipped.get(call.id):
                with self._tracer.span(call.name, "tool", input=call.arguments) as span:
                    span.update(
                        output=result.content, level="WARNING", status_message=f"no se ejecutó: {result.content}"
                    )

    async def _execute(self, call: ToolCall, idempotency_key: str | None, approved: bool) -> ToolResult:
        if rejection := self._check_permission(call):
            return rejection
        # Errores de quien programa el loop, no del modelo: por eso son excepciones.
        if call.name in SENSITIVE_TOOLS:
            if not approved:
                raise PermissionError(f"{call.name} necesita la aprobación del empleado")
            if not idempotency_key:
                raise ValueError(f"{call.name} necesita idempotency_key")

        arguments, rejection = self._check_call(call)
        if rejection:
            return rejection
        if call.name == "search_docs":
            return ToolResult(await asyncio.to_thread(self._search, arguments["query"]), "ok")

        arguments["employee_email"] = self._user_email
        if call.name in SENSITIVE_TOOLS:
            arguments["idempotency_key"] = idempotency_key
        return await self._ticket(call.name, arguments)

    def _search(self, query: str) -> str:
        with _SEARCH_LOCK:
            found = retrieve(
                query, self._index, self._embedder, self._sources,
                top_k=self._settings.top_k, rrf_k=self._settings.rrf_k,
            )
        if not found:
            return "No se encontraron fragmentos en la documentación para esa búsqueda."
        return "\n\n".join(f"[{r.chunk.chunk_id}] ({r.chunk.section})\n{r.chunk.text}" for r in found)

    async def _ticket(self, name: str, arguments: dict) -> ToolResult:
        try:
            body = await self._tickets.call(name, arguments)
        except ToolBackendError as e:
            return ToolResult(
                "El sistema de tickets no está disponible en este momento.", "fatal",
                detail=f"{type(e).__name__}: {e}",
            )
        if not body["ok"]:
            error = body["error"]
            return ToolResult(error["message"], _ERROR_STATUS.get(error["code"], "fatal"))
        ticket = {field: body["ticket"].get(field) for field in _TICKET_FIELDS}
        ticket["last_update"] = ticket["last_update"] or _NO_UPDATE
        created = ticket["ticket_id"] if name == "create_ticket" else None
        return ToolResult(json.dumps(ticket, ensure_ascii=False), "ok", created)


def toolbox_for(
    role: str, *, index: Index, embedder: Embedder, tickets: TicketClient, user_email: str,
    settings: Settings, tracer: Tracer = NO_TRACES,
) -> Toolbox:
    """Las herramientas de un especialista (HR, IT, Finance) o del agente único (`single`)."""
    if role not in _SEARCH_SCOPES:
        raise ValueError(f"rol desconocido: {role!r}")
    sources = DOMAIN_SOURCES.values() if role == "single" else [DOMAIN_SOURCES[role]]
    return Toolbox(
        [_search_tool(_SEARCH_SCOPES[role]), *_ROLE_TICKET_TOOLS[role]],
        sources=frozenset(sources), index=index, embedder=embedder, tickets=tickets,
        user_email=user_email, settings=settings, tracer=tracer,
    )
