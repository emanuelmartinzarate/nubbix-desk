"""Trazas en Langfuse y log por nodo. Nada de acá puede cortar, demorar ni ensuciar una consulta.

    consulta → router → llm
             → especialista:IT → llm, search_docs, create_ticket, confirmacion
             → merge → llm
    reanudar → especialista:IT → …          (misma traza, después de la pausa)

Es el único módulo que le habla al SDK. Todo lo que sale pasa por `Mask`, que saca emails y claves; las
consultas, los fragmentos y las respuestas sí se mandan. Un error del SDK se ignora; si Langfuse no recibe
algo, cada `flush` lo avisa con una línea por stderr.
"""

import atexit
import contextlib
import functools
import json
import logging
import re
import shlex
import sys
import threading
from collections.abc import Awaitable, Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any

from langgraph.errors import GraphBubbleUp

from desk.budget import BudgetExceeded
from desk.config import Settings
from desk.mcp_client import clean_text
from mcp_server.validation import normalize_email

if TYPE_CHECKING:  # importar el SDK tarda: solo se hace si hay claves
    from opentelemetry.sdk.trace.export import SpanExporter

    from desk.result import DeskResult

logger = logging.getLogger("nubbix.tracing")
nodes_logger = logging.getLogger("nubbix.nodes")

_EXPORT_TIMEOUT_S = 3  # cada envío, con sus reintentos
_FLUSH_TIMEOUT_S = 4.0  # lo máximo que se espera al terminar
_FLUSH_AFTER_LOSS_S = 1.0  # si ya falló un envío, no se insiste

_WORD = r"[^\s@<>()\[\]{}\"'`,;:\\|=*]"
# El lookbehind evita reintentar desde cada letra de una palabra larga.
EMAIL = re.compile(rf"(?<!{_WORD}){_WORD}+@(?:(?!\.){_WORD})+(?:\.(?:(?!\.){_WORD})+)+")
_API_KEY = re.compile(r"\b[sp]k-[A-Za-z0-9_-]{8,}")


class Mask:
    """Saca emails y claves de cualquier valor, también anidado.

    Se tapa todo lo que parezca un email, no solo el del empleado: una consulta puede nombrar a otra persona.
    `hide` cubre además un --user con una forma rara, que la expresión general no reconoce entera.
    """

    def __init__(self, secrets: Iterable[str | None] = ()):
        self._secrets = [s for s in secrets if s and len(s) >= 8]
        self._emails: dict[str, re.Pattern] = {}

    def hide(self, email: str) -> None:
        email = normalize_email(email)
        # También como sale en el comando para reanudar y adentro de un JSON.
        forms = {email, shlex.quote(email), json.dumps(email)[1:-1], json.dumps(email, ensure_ascii=False)[1:-1]}
        longest_first = sorted(forms, key=len, reverse=True)
        self._emails[email] = re.compile("|".join(map(re.escape, longest_first)), re.IGNORECASE)

    def text(self, value: str) -> str:
        value = clean_text(value)
        for secret in self._secrets:
            value = value.replace(secret, "[clave]")
        for pattern in list(self._emails.values()):
            value = pattern.sub("[email]", value)
        return _API_KEY.sub("[clave]", EMAIL.sub("[email]", value))

    def __call__(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, dict):
            return {self.text(str(k)): self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [self(v) for v in value]
        return self.text(str(value))


class Observation:
    """Una observación abierta. Sin SDK (`None`) no hace nada."""

    def __init__(self, sdk: Any | None = None, mask: Mask | None = None):
        self._sdk = sdk
        self._mask = mask

    def update(self, **fields) -> None:
        """Campos de Langfuse: output, metadata (se suma a la anterior), level, status_message…"""
        if self._sdk is None:
            return
        try:
            self._sdk.update(**self._mask(fields))
        except Exception as e:
            logger.debug("no se pudo actualizar una observación: %s", type(e).__name__)


def _failure(error: BaseException) -> dict:
    """Cómo se ve en la traza algo que terminó lanzando una excepción."""
    if isinstance(error, GraphBubbleUp):  # `interrupt` funciona lanzando: es una pausa, no un error
        return {"status_message": "en pausa: espera la confirmación", "metadata": {"paused": True}}
    if isinstance(error, BudgetExceeded):
        return {"level": "WARNING", "status_message": error.reason}
    if not isinstance(error, Exception):  # Ctrl+C o cancelación
        return {"level": "WARNING", "status_message": "interrumpido"}
    return {"level": "ERROR", "status_message": f"{type(error).__name__}: {error}"}


def outcome(stop_reason: str) -> dict:
    """Nivel y estado de una consulta, o de la parte de un especialista, según cómo terminó."""
    if stop_reason == "respuesta":
        return {}
    if stop_reason == "error":
        return {"level": "ERROR", "status_message": stop_reason}
    if stop_reason in ("pendiente_confirmacion", "fuera_de_alcance"):
        return {"status_message": stop_reason}
    return {"level": "WARNING", "status_message": stop_reason}  # la cortó un límite


class _SdkLog(logging.Handler):
    """Recibe lo que loguean los SDK, que no llega a la terminal, y anota si se perdió algún envío."""

    def __init__(self):
        super().__init__(logging.ERROR)  # un WARNING es un reintento
        self.lost = False
        self.status = ""

    def emit(self, record: logging.LogRecord) -> None:
        self.lost = True
        if found := re.search(r"\b[45]\d\d\b", record.getMessage()):
            self.status = found[0]

    def take(self) -> tuple[bool, str]:
        """Si se perdió algo desde la última vez, y con qué respuesta HTTP. Empieza a contar de nuevo."""
        with self.lock:  # el mismo que toma `handle`: los envíos loguean desde otro hilo
            taken = self.lost, self.status
            self.lost, self.status = False, ""
        return taken


class Tracer:
    """Sin `client` es un no-op: las consultas funcionan igual y `trace_id` es None."""

    _scored = False  # si hay notas para mandar

    def __init__(self, client: Any | None = None, mask: Mask | None = None, host: str = ""):
        self._client = client
        self._mask = mask or Mask()
        self._host = host
        if client is None:
            return
        # Lo que registra el SDK para el cierre espera a Langfuse sin límite de tiempo: lo reemplaza `flush`.
        self._provider = client._resources.tracer_provider
        atexit.unregister(client._resources.shutdown)
        self._sdk_log = _SdkLog()
        for name in ("langfuse", "opentelemetry"):
            sdk_logger = logging.getLogger(name)
            sdk_logger.handlers[:] = [self._sdk_log]
            sdk_logger.propagate = False

    def new_trace_id(self) -> str | None:
        return self._client.create_trace_id() if self._client else None

    @contextlib.contextmanager
    def span(
        self, name: str, as_type: str = "span", *, trace_id: str | None = None, input: Any = None,
        session_id: str | None = None, tags: Iterable[str] = (), **fields,
    ) -> Iterator[Observation]:
        """Abre una observación adentro de la que esté abierta, o una raíz si lleva `trace_id`.

        `session_id` y `tags` los heredan las de adentro. Lo que se lance pasa siempre, y queda anotado.
        """
        if self._client is None:
            yield Observation()
            return
        opened, sdk = [], None
        try:
            if session_id:
                from langfuse import propagate_attributes

                attributes = propagate_attributes(session_id=session_id, tags=list(tags), trace_name="consulta")
                attributes.__enter__()
                opened.append(attributes)
            current = self._client.start_as_current_observation(
                name=self._mask.text(name), as_type=as_type, trace_context={"trace_id": trace_id} if trace_id else None,
                **self._mask({"input": input, **fields}),
            )
            sdk = current.__enter__()
            opened.append(current)
        except Exception as e:
            logger.debug("no se pudo abrir una observación: %s", type(e).__name__)
        observation = Observation(sdk, self._mask)
        try:
            yield observation
        except BaseException as e:
            observation.update(**_failure(e))
            raise
        finally:
            for manager in reversed(opened):
                with contextlib.suppress(Exception):
                    # Sin la excepción: el SDK la guardaría con su traceback, sin pasar por `Mask`.
                    manager.__exit__(None, None, None)

    def score(self, trace_id: str | None, name: str, value: bool) -> None:
        """Le pone una nota de sí o no a una traza ya terminada. La usan las evals."""
        if self._client is None or trace_id is None:
            return
        try:
            self._client.create_score(trace_id=trace_id, name=name, value=value, data_type="BOOLEAN")
            self._scored = True
        except Exception as e:
            logger.debug("no se pudo cargar una nota: %s", type(e).__name__)

    @contextlib.contextmanager
    def query(
        self, name: str, *, trace_id: str | None, thread_id: str, user_email: str, architecture: str,
        mode: str | None = None, input: Any = None, **metadata,
    ) -> Iterator[Observation]:
        """La raíz de una consulta o de su reanudación. `architecture`: graph | handwritten."""
        self._mask.hide(user_email)
        labels = {"architecture": architecture, **({"mode": mode} if mode else {})}
        with self.span(
            name, "agent", trace_id=trace_id, session_id=thread_id, tags=labels.values(), input=input,
            metadata={**labels, **metadata},
        ) as root:
            yield root

    def flush(self, timeout_s: float | None = None) -> None:
        """Manda lo que falte, con un tope de tiempo, y avisa si algo no llegó desde el `flush` anterior.

        Sin `timeout_s`, el tope es el de una consulta: pocos segundos. Un lote puede esperar más.
        """
        if self._client is None:
            return
        if timeout_s is None:
            timeout_s = _FLUSH_AFTER_LOSS_S if self._sdk_log.lost else _FLUSH_TIMEOUT_S

        def send():
            with contextlib.suppress(Exception):  # en un hilo, imprimiría su traceback
                self._provider.force_flush()
                if self._scored:  # las notas van por otra cola
                    self._client.flush()

        # El tope lo pone el join: `force_flush` del SDK no respeta el suyo.
        sender = threading.Thread(target=send, daemon=True)
        try:
            sender.start()
            sender.join(timeout_s)
        except RuntimeError as e:  # no se pudo crear el hilo
            logger.debug("no se pudo mandar la traza: %s", e)
        lost, code = self._sdk_log.take()
        if sender.is_alive() or lost:
            status = f", respondió HTTP {code}" if code else ""
            _notice(
                f"la traza puede haber quedado incompleta: falló el envío a Langfuse ({self._host}{status}). "
                "Revisá que esté levantado y que las claves sean de ese servidor. La respuesta no cambia."
            )


NO_TRACES = Tracer()


def _notice(message: str) -> None:
    print(f"aviso: {message}", file=sys.stderr, flush=True)


def make_tracer(settings: Settings, span_exporter: "SpanExporter | None" = None) -> Tracer:
    """El tracer de la configuración. Sin claves, o si el SDK no arranca, uno que no hace nada, y avisa.

    El mismo código sirve para el Langfuse local y el de la nube: solo cambian LANGFUSE_HOST y las claves.
    """
    public_key, secret_key = settings.langfuse_public_key, settings.langfuse_secret_key
    if not public_key or not secret_key:
        _notice("sin trazas: faltan LANGFUSE_PUBLIC_KEY y LANGFUSE_SECRET_KEY (ver infra/langfuse/README.md)")
        return NO_TRACES
    try:
        from langfuse import Langfuse
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider

        client = Langfuse(
            public_key=public_key, secret_key=secret_key, base_url=settings.langfuse_host,
            timeout=_EXPORT_TIMEOUT_S, span_exporter=span_exporter,
            # Propio y no el global: así no salen las trazas de otras librerías.
            tracer_provider=TracerProvider(
                resource=Resource({"service.name": "nubbix-desk"}), shutdown_on_exit=False
            ),
        )
        if client._resources.tracer_provider is None:
            _notice("sin trazas: LANGFUSE_TRACING_ENABLED las apaga")
            return NO_TRACES
        mask = Mask([settings.anthropic_api_key, settings.openai_api_key, public_key, secret_key])
        return Tracer(client, mask, settings.langfuse_host)
    except Exception as e:
        _notice(f"sin trazas: no se pudo iniciar Langfuse ({type(e).__name__})")
        return NO_TRACES


def result_fields(result: "DeskResult") -> dict:
    """Lo que lleva la raíz al terminar. Pasos y costo son los de toda la consulta, con lo previo a la pausa."""
    return {
        "output": result.answer, **outcome(result.stop_reason),
        "metadata": {
            "route": result.route, "stop_reason": result.stop_reason, "steps": result.steps,
            "cost_usd": result.cost_usd,
        },
    }


def _log_node(node: str, state: dict, budget: dict, **extra) -> None:
    if not nodes_logger.isEnabledFor(logging.INFO):
        return
    line = {"node": node, **({"domain": state["domain"]} if "domain" in state else {})}
    line |= {
        "thread_id": state.get("thread_id"), "steps": budget["steps"], "cost_usd": round(budget["cost_usd"], 8),
    }
    nodes_logger.info(json.dumps(line | extra, ensure_ascii=False))


def logged(node: Callable[[Any], Awaitable[dict]]) -> Callable[[Any], Awaitable[dict]]:
    """Un nodo del grafo que además deja una línea JSON al terminar o pausar (`--verbose`).

    En un especialista, pasos y costo son los de su rama; en el router y el merge, los de la consulta.
    """

    @functools.wraps(node)  # LangGraph lee las anotaciones del nodo
    async def run(state):
        try:
            update = await node(state)
        except GraphBubbleUp:
            _log_node(node.__name__, state, state["budget"], paused=True)
            raise
        _log_node(node.__name__, state, update.get("budget") or state["budget"])
        return update

    return run


@contextlib.contextmanager
def nodes_to_stderr() -> Iterator[None]:
    """Mientras dura, el log por nodo sale por stderr."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    nodes_logger.addHandler(handler)
    previous = nodes_logger.level, nodes_logger.propagate
    nodes_logger.setLevel(logging.INFO)
    nodes_logger.propagate = False
    try:
        yield
    finally:
        nodes_logger.removeHandler(handler)
        nodes_logger.setLevel(previous[0])
        nodes_logger.propagate = previous[1]
