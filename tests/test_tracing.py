"""Trazas: jerarquía, costos, pausa y reanudación, privacidad y fallas de Langfuse. Sin red ni claves reales."""

import asyncio
import contextlib
import dataclasses
import http.server
import itertools
import json
import logging
import socket
import threading
import time

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agents.graph import load_conversation, pending_confirmation, resume_query, run_query
from agents.handwritten_agent import run_handwritten
from desk import cli
from desk.budget import Budget, Limits
from desk.llm import FatalLLMError, TransientLLMError, call_llm
from desk.mcp_client import ToolBackendError
from desk.tracing import NO_TRACES, Mask, Tracer, make_tracer
from fakes import DESC, USER, FakeLLM, FakeTickets, RoleLLM, create, no_sleep, rewritten, routed, text, tool, turn

_keys = itertools.count(1)
OTEL = "langfuse.observation."


@pytest.fixture(autouse=True)
def sdk_loggers():
    """El tracer se queda con los loggers de los SDK: se los devuelve como estaban."""
    loggers = [logging.getLogger(name) for name in ("langfuse", "opentelemetry")]
    before = [(list(log.handlers), log.propagate) for log in loggers]
    yield
    for log, (handlers, propagate) in zip(loggers, before):
        log.handlers[:], log.propagate = handlers, propagate


def with_keys(settings, **overrides):
    # El SDK guarda un cliente por clave pública: cada test usa la suya.
    n = next(_keys)
    keys = {"langfuse_public_key": f"pk-lf-prueba-{n:04}", "langfuse_secret_key": f"sk-lf-secreta-{n:04}"}
    return dataclasses.replace(settings, **{**keys, **overrides})


@dataclasses.dataclass
class Span:
    raw: object
    path: str = ""

    def __getattr__(self, name):
        return self.raw.attributes.get(OTEL + name)

    @property
    def metadata(self) -> dict:
        prefix = f"{OTEL}metadata."
        return {k[len(prefix):]: json.loads(v) for k, v in self.raw.attributes.items() if k.startswith(prefix)}

    @property
    def cost(self) -> float:
        return json.loads(self.raw.attributes[f"{OTEL}cost_details"])["total"]

    @property
    def trace_id(self) -> str:
        return f"{self.raw.context.trace_id:032x}"


class Recorder:
    def __init__(self, settings):
        self.exporter = InMemorySpanExporter()
        self.settings = with_keys(settings, anthropic_api_key="sk-ant-clave-secreta")
        self.tracer = make_tracer(self.settings, self.exporter)

    def spans(self) -> list[Span]:
        """Todas las observaciones por orden de inicio, cada una con su camino desde la raíz."""
        self.tracer.flush()
        raw = {s.context.span_id: s for s in self.exporter.get_finished_spans()}

        def path(span) -> str:
            parent = raw.get(span.parent.span_id) if span.parent else None
            return f"{path(parent)}/{span.name}" if parent else span.name

        return [Span(s, path(s)) for s in sorted(raw.values(), key=lambda s: s.start_time)]

    def one(self, path: str) -> Span:
        [span] = [s for s in self.spans() if s.path == path]
        return span

    def dump(self) -> str:
        """Todo lo que sale hacia Langfuse, incluidos nombres, eventos y estados."""
        return "\n".join(s.raw.to_json() + repr(s.raw.events) + repr(s.raw.status) for s in self.spans())


@pytest.fixture
def recorder(settings):
    return Recorder(settings)


@pytest.fixture
def desk(recorder, deps_with, tmp_path):
    """Consultas y reanudaciones trazadas en memoria, con el estado en disco."""

    class Desk:
        db = str(tmp_path / "checkpoints.db")

        def deps(self, tickets=None, delay_s=0.0, tracer=None, overrides=None, **scripts):
            deps = deps_with([], tickets=tickets, **(overrides or {}))
            deps.llm, deps.tracer = RoleLLM(delay_s=delay_s, **scripts), tracer or recorder.tracer
            return deps

        async def ask(self, query="Tengo dos dudas", user=USER, *, parallel=True, **kwargs):
            async with AsyncSqliteSaver.from_conn_string(self.db) as saver:
                return await run_query(query, user, self.deps(**kwargs), saver, parallel=parallel)

        async def resume(self, thread_id, approve, user=USER, **kwargs):
            async with AsyncSqliteSaver.from_conn_string(self.db) as saver:
                return await resume_query(thread_id, user, approve, self.deps(**kwargs), saver)

    return Desk()


def crossed(**kwargs) -> dict:
    return {
        "router": [routed("HR", "Finance", cost_usd=0.001)],
        "HR": [tool("search_docs", query="vacaciones"), text("Parte HR", cost_usd=0.002)],
        "Finance": [tool("search_docs", query="viáticos"), text("Parte Finance", cost_usd=0.003)],
        "merge": [text("Todo junto", cost_usd=0.004)], **kwargs,
    }


# Jerarquía y contenido.


@pytest.mark.parametrize("parallel", [True, False])
async def test_jerarquia_de_una_consulta_cruzada(parallel, desk, recorder):
    r = await desk.ask(parallel=parallel, delay_s=0.02, **crossed())
    spans = recorder.spans()
    assert sorted(s.path for s in spans) == sorted([
        "consulta", "consulta/router", "consulta/router/llm",
        "consulta/especialista:HR", "consulta/especialista:HR/llm", "consulta/especialista:HR/search_docs",
        "consulta/especialista:HR/llm", "consulta/especialista:Finance", "consulta/especialista:Finance/llm",
        "consulta/especialista:Finance/search_docs", "consulta/especialista:Finance/llm",
        "consulta/merge", "consulta/merge/llm",
    ])
    assert {s.trace_id for s in spans} == {r.trace_id}
    assert {s.raw.attributes["session.id"] for s in spans} == {r.thread_id}
    kinds = {s.raw.name: s.type for s in spans}
    assert kinds == {
        "consulta": "agent", "router": "span", "llm": "generation", "especialista:HR": "agent",
        "especialista:Finance": "agent", "search_docs": "retriever", "merge": "span",
    }


async def test_la_raiz_lleva_con_que_filtrar(desk, recorder):
    r = await desk.ask(parallel=False, **crossed())
    root = recorder.one("consulta")
    assert (root.input, root.output) == ("Tengo dos dudas", "Todo junto")
    assert root.metadata == {
        "route": ["HR", "Finance"], "stop_reason": "respuesta", "steps": 6, "cost_usd": r.cost_usd,
        "mode": "sequential", "architecture": "graph",
    }
    assert set(root.raw.attributes["langfuse.trace.tags"]) == {"graph", "sequential"}


async def test_generaciones_con_modelo_tokens_y_el_costo_del_presupuesto(desk, recorder):
    r = await desk.ask(**crossed())
    generations = [s for s in recorder.spans() if s.type == "generation"]
    assert len(generations) == r.steps
    assert sum(g.cost for g in generations) == pytest.approx(r.cost_usd) == pytest.approx(0.010)
    for g in generations:
        assert g.raw.attributes[f"{OTEL}model.name"] == "fake"
        assert json.loads(g.usage_details) == {"input": 10, "output": 5}


async def test_reintentos_y_fallas_del_llm_se_ven(recorder, settings):
    llm = FakeLLM([TransientLLMError("anthropic 529"), text("listo", cost_usd=0.001), FatalLLMError("clave")])
    budget = Budget(Limits(12, 0.02, 60))

    async def ask():
        await call_llm(
            llm, budget, settings, model="m", system="s", messages=[], sleep=no_sleep, tracer=recorder.tracer
        )

    await ask()
    with pytest.raises(FatalLLMError):
        await ask()
    first, second, third = recorder.spans()
    assert (first.level, first.status_message) == ("ERROR", "TransientLLMError: anthropic 529")
    assert (second.level, second.output, second.metadata["attempt"]) == (None, "listo", 2)
    assert (third.level, third.metadata["attempt"]) == ("ERROR", 1)
    # En cero y no ausente: si falta, Langfuse estima tokens y costo.
    assert (first.cost, json.loads(first.usage_details)) == (0.0, {"input": 0, "output": 0})
    assert sum(s.cost for s in (first, second, third)) == budget.cost_usd


async def test_un_rechazo_del_modelo_lleva_su_consumo(desk, recorder):
    refused = dataclasses.replace(text("", cost_usd=0.002), refused=True)
    r = await desk.ask(router=[routed("HR", cost_usd=0.001)], HR=[refused])
    span = recorder.one("consulta/especialista:HR/llm")
    assert (r.stop_reason, r.steps, r.cost_usd) == ("error", 2, pytest.approx(0.003))
    assert span.level == "ERROR" and span.cost == pytest.approx(0.002)


async def test_una_rama_que_falla_se_ve_como_error(desk, recorder):
    r = await desk.ask(**crossed(HR=[FatalLLMError("x")], merge=[]))
    assert r.stop_reason == "error"
    failed, ok = recorder.one("consulta/especialista:HR"), recorder.one("consulta/especialista:Finance")
    assert (failed.level, failed.metadata["stop_reason"], ok.level) == ("ERROR", "error", None)
    assert recorder.one("consulta").level == "ERROR"


async def test_un_corte_por_presupuesto_es_una_advertencia(desk, recorder):
    await desk.ask(router=[text("no es json", cost_usd=0.03)])
    for path in ("consulta", "consulta/router"):
        span = recorder.one(path)
        assert (span.level, span.status_message) == ("WARNING", "max_costo")


@pytest.mark.parametrize("reply,level", [
    ({"ok": False, "error": {"code": "NOT_FOUND", "message": "No existe"}}, "DEFAULT"),
    (ToolBackendError(f"caído con {USER}"), "ERROR"),
])
async def test_herramienta_de_tickets(reply, level, desk, recorder):
    tickets = FakeTickets()
    tickets.reply = reply
    await desk.ask(
        tickets=tickets, router=[routed("IT")],
        IT=[tool("get_ticket_status", ticket_id="TICK-A1B2C3"), text("No está")],
    )
    span = recorder.one("consulta/especialista:IT/get_ticket_status")
    assert (span.type, span.level) == ("tool", level)
    assert span.status_message == ("not_found" if level == "DEFAULT" else "ToolBackendError: caído con [email]")
    assert json.loads(span.input) == {"ticket_id": "TICK-A1B2C3"}


REJECTED_CALLS = [
    ("search_docs", "WARNING", "no se ejecutó: Faltan argumentos"),
    ("[email]", "WARNING", "no se ejecutó: La herramienta '[email]' no está disponible"),
    ("create_ticket", "WARNING", "no se ejecutó: El empleado rechazó la creación del ticket"),
    ("create_ticket", "WARNING", "no se ejecutó: Un ticket por vez"),
]


def rejected_turn():
    """Sin argumentos, con un nombre inventado, el que rechaza el empleado y uno de más."""
    return turn(tool("search_docs"), tool("ana@nubbix.com"), create(), create(category="HR"))


def assert_rejected(spans):
    tools = [s for s in spans if s.type == "tool"]
    assert len(tools) == len(REJECTED_CALLS)
    for span, (name, level, status) in zip(tools, REJECTED_CALLS):
        assert (span.raw.name, span.level) == (name, level) and span.status_message.startswith(status)


async def test_lo_rechazado_sin_ejecutar_se_ve_en_el_grafo(desk, recorder):
    first = await desk.ask(router=[routed("IT")], IT=[rejected_turn()])
    await desk.resume(first.thread_id, False, IT=[text("Listo")])
    assert_rejected(recorder.spans())


async def test_lo_rechazado_sin_ejecutar_se_ve_en_el_loop_a_mano(recorder, deps_with):
    async def confirm(_ticket):
        return False

    deps = deps_with([rejected_turn(), text("Listo")])
    deps.tracer = recorder.tracer
    await run_handwritten("creá un ticket", USER, deps, confirm)
    assert deps.tickets.calls == []
    assert_rejected(recorder.spans())


# Pausa y reanudación.


async def paused(desk, **kwargs):
    return await desk.ask(router=[routed("IT", cost_usd=0.001)], IT=[create()], **kwargs)


@pytest.mark.parametrize("approve", [True, False])
async def test_la_pausa_y_su_reanudacion_son_una_sola_traza(approve, desk, recorder):
    first = await paused(desk)
    before = recorder.spans()
    assert first.stop_reason == "pendiente_confirmacion"
    # Pausar no es un error en ningún nivel, y no queda registrada la excepción con la que pausa LangGraph.
    assert all(s.level in (None, "DEFAULT") and s.raw.status.is_unset and not s.raw.events for s in before)
    assert recorder.one("consulta/especialista:IT/confirmacion").metadata["paused"] is True
    assert recorder.one("consulta/especialista:IT").metadata["paused"] is True
    assert recorder.one("consulta").metadata["stop_reason"] == "pendiente_confirmacion"

    await asyncio.sleep(0.2)
    second = await desk.resume(first.thread_id, approve, IT=[text("Listo", cost_usd=0.002)])
    spans = recorder.spans()
    assert second.trace_id == first.trace_id and {s.trace_id for s in spans} == {first.trace_id}
    assert {s.raw.attributes["session.id"] for s in spans} == {first.thread_id}
    after = [s.path for s in spans[len(before):]]
    assert after == [
        "reanudar", "reanudar/especialista:IT", "reanudar/especialista:IT/confirmacion",
        "reanudar/especialista:IT/create_ticket",
        "reanudar/especialista:IT/llm",
    ]
    assert json.loads(recorder.one("reanudar/especialista:IT/confirmacion").output) == {"approved": approve}
    assert sum(s.cost for s in spans if s.type == "generation") == pytest.approx(second.cost_usd)
    # La espera queda entre las dos raíces: ninguna observación la incluye, y la segunda dice cuánto fue.
    root = recorder.one("reanudar")
    assert "untraced_steps" not in root.metadata
    assert root.raw.start_time - before[0].raw.end_time > 0.15e9
    assert 0.2 <= root.metadata["human_wait_s"] < 60


async def test_empezo_sin_claves_y_se_reanuda_con_claves(desk, recorder):
    first = await paused(desk, tracer=NO_TRACES)
    # Vuelve a pausar: el trace_id nuevo tiene que quedar guardado para la segunda reanudación.
    second = await desk.resume(first.thread_id, True, IT=[create(category="HR")])
    async with AsyncSqliteSaver.from_conn_string(desk.db) as saver:
        pending = await pending_confirmation(first.thread_id, USER, saver)
        third = await resume_query(
            first.thread_id, USER, True, desk.deps(IT=[text("Listo")]), saver, confirmation_id=pending.id
        )
    assert first.trace_id is None and second.stop_reason == "pendiente_confirmacion"
    assert (third.stop_reason, third.steps, third.trace_id) == ("respuesta", 4, second.trace_id)
    assert {s.trace_id for s in recorder.spans()} == {second.trace_id}
    roots = [s.metadata for s in recorder.spans() if s.path == "reanudar"]
    # Los pasos de antes no están en la traza: el export los descuenta.
    assert [(m.get("untraced_steps"), m["steps"]) for m in roots] == [(2, 3), (None, 4)]


async def test_empezo_con_claves_y_se_reanuda_sin_claves(desk):
    first = await paused(desk)
    second = await desk.resume(first.thread_id, True, tracer=NO_TRACES, IT=[text("Listo")])
    assert second.trace_id == first.trace_id and second.stop_reason == "respuesta"


async def test_consulta_cancelada_queda_cerrada(desk, recorder):
    task = asyncio.create_task(desk.ask(delay_s=30, **crossed()))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    root = recorder.one("consulta")
    assert (root.level, root.status_message) == ("WARNING", "interrumpido")


# Loop a mano.


async def test_loop_a_mano(recorder, deps_with):
    async def confirm(_ticket):
        await asyncio.sleep(0.1)
        return True

    deps = deps_with([turn(tool("search_docs", query="mail"), create()), text("Listo", cost_usd=0.002)])
    deps.tracer = recorder.tracer
    r = await run_handwritten("creá un ticket", USER, deps, confirm)
    assert [s.path for s in recorder.spans()] == [
        "consulta", "consulta/llm", "consulta/confirmacion", "consulta/search_docs", "consulta/create_ticket",
        "consulta/llm",
    ]
    root = recorder.one("consulta")
    assert root.trace_id == r.trace_id and root.metadata["architecture"] == "handwritten"
    assert "route" not in root.metadata and "mode" not in root.metadata
    assert recorder.one("consulta/confirmacion").metadata["human_wait_s"] >= 0.1


# Privacidad.


@pytest.mark.parametrize("user", ["Ana@Nubbix.com", "o'brien,x@nubbix.com", "josé@nubbix.com"])
async def test_ni_el_email_ni_las_claves_salen(user, desk, recorder):
    query = f"Soy {user.upper()} y también {user.lower()}, mi clave es sk-ant-clave-secreta"
    tickets = FakeTickets()
    tickets.reply = {"ok": False, "error": {"code": "INTERNAL", "message": f"falló {user}"}}
    first = await desk.ask(
        query, user, router=[routed("HR", "IT")], HR=[text(f"Hola {user.title()}")],
        IT=[create(description=f"No anda el mail de {user}")],
    )
    assert user.lower().split("@")[0][:4] in first.answer.lower()  # el comando para reanudar lo lleva
    await desk.resume(first.thread_id, True, user, tickets=tickets, IT=[])
    with pytest.raises(RuntimeError), recorder.tracer.span("falla", input={user: [user]}):
        raise RuntimeError(f"detalle con {user.upper()} y sk-ant-clave-secreta")
    assert len(recorder.spans()) > 10
    sent = recorder.dump().lower()
    assert "[email]" in sent and "[clave]" in sent
    for leak in (user.lower(), "@nubbix.com", "@nubbix", "o'brien", "clave-secreta", recorder.settings.langfuse_secret_key):
        assert leak not in sent


def test_la_mascara_conserva_lo_demas():
    mask = Mask(["una-clave-larga", None, ""])
    value = {"n": 3, "x": None, "ok": True, "t": ("a@b.co.", "14 días (ana@x.com)", "precio @ 3 por 2.5")}
    assert mask(value) == {
        "n": 3, "x": None, "ok": True, "t": ["[email].", "14 días ([email])", "precio @ 3 por 2.5"],
    }
    assert mask("va una-clave-larga y sk-proj-abcdef123456") == "va [clave] y [clave]"
    start = time.perf_counter()
    mask("a" * 200_000)
    assert time.perf_counter() - start < 1


# Sin Langfuse, o con Langfuse roto.


async def test_sin_claves_no_hay_traza_y_la_consulta_funciona(desk, settings, capsys):
    tracer = make_tracer(settings)
    notice = capsys.readouterr()
    assert notice.out == "" and len(notice.err.splitlines()) == 1 and "LANGFUSE_PUBLIC_KEY" in notice.err
    r = await desk.ask(tracer=tracer, **crossed())
    tracer.flush()
    assert (r.trace_id, r.stop_reason, r.answer) == (None, "respuesta", "Todo junto")
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("variable,value", [
    ("LANGFUSE_TRACING_ENABLED", "false"), ("LANGFUSE_SAMPLE_RATE", "no es un número"),
])
def test_si_el_sdk_esta_apagado_o_no_arranca_no_hay_trazas(variable, value, settings, monkeypatch, capsys):
    monkeypatch.setenv(variable, value)
    assert make_tracer(with_keys(settings)) is NO_TRACES
    [notice] = capsys.readouterr().err.splitlines()
    assert notice.startswith("aviso: sin trazas")


class BrokenClient:
    """Un SDK que falla en todo lo que se le pide durante la consulta."""

    def __init__(self, real):
        self._resources = real._resources

    def create_trace_id(self):
        return "a" * 32

    def start_as_current_observation(self, **_):
        raise RuntimeError("SDK roto")


async def test_un_sdk_que_falla_no_cambia_el_resultado(desk, recorder):
    r = await desk.ask(tracer=Tracer(BrokenClient(recorder.tracer._client)), **crossed())
    assert (r.stop_reason, r.answer, r.steps) == ("respuesta", "Todo junto", 6)


@contextlib.contextmanager
def server(reply: bytes | None):
    """Un puerto que contesta siempre lo mismo, o que acepta y no contesta nunca."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        connections = []

        def serve():
            with contextlib.suppress(OSError):
                while True:
                    connection, _ = listener.accept()
                    connections.append(connection)
                    if reply:
                        connection.recv(65536)
                        connection.sendall(reply)
                        connection.close()

        threading.Thread(target=serve, daemon=True).start()
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        for connection in connections:
            connection.close()


@pytest.fixture
def flaky_server():
    """Rechaza el primer envío y acepta los demás, después de 1,5 s."""
    replies = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            replies.append(400 if not replies else 200)
            if replies[-1] == 200:
                time.sleep(1.5)
            with contextlib.suppress(OSError):
                self.send_response(replies[-1])
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *_args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{httpd.server_port}", replies
        httpd.shutdown()


def test_una_falla_no_afecta_los_envios_siguientes(flaky_server, settings, capsys):
    host, replies = flaky_server
    tracer = make_tracer(with_keys(settings, langfuse_host=host))

    def send(**kwargs) -> str:
        with tracer.span("prueba"):
            pass
        tracer.flush(**kwargs)
        return capsys.readouterr().err

    assert "HTTP 400" in send()
    assert send() == ""  # espera la respuesta lenta en vez de darla por perdida
    assert replies == [400, 200]
    assert "HTTP" not in (late := send(timeout_s=0.2)) and "incompleta" in late  # otra pérdida se avisa igual
    assert send(timeout_s=10) == ""


UNAUTHORIZED = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


@pytest.mark.parametrize("case", ["apagado", "colgado", "claves_mal", "url_mal"])
def test_langfuse_no_disponible(case, settings, deps_with, monkeypatch, tmp_path, capsys):
    reply = UNAUTHORIZED if case == "claves_mal" else None
    with server(reply) as url:
        host = {"apagado": "http://127.0.0.1:9", "url_mal": "localhost:3000"}.get(case, url)
        ready = with_keys(settings, langfuse_host=host, checkpoints_db=tmp_path / "c.db")

        @contextlib.asynccontextmanager
        async def fake_open_deps(_settings):
            deps = deps_with([])
            deps.llm, deps.tracer = RoleLLM(router=[routed("HR")], HR=[text("14 días")]), make_tracer(ready)
            yield deps

        monkeypatch.setattr(cli, "load_settings", lambda: ready)
        monkeypatch.setattr(cli, "open_deps", fake_open_deps)
        start = time.monotonic()
        code = cli.main(["¿Vacaciones?", "--user", USER])
        elapsed = time.monotonic() - start
    out, err = capsys.readouterr()
    assert code == 0 and json.loads(out)["answer"] == "14 días" and json.loads(out)["trace_id"]
    assert elapsed < 6
    [notice] = err.splitlines()
    assert notice.startswith("aviso: la traza") and host in notice
    assert ("HTTP 401" in notice) == (case == "claves_mal")


# Log por nodo.


def test_verbose_escribe_una_linea_json_por_nodo(settings, deps_with, monkeypatch, tmp_path, capsys):
    ready = dataclasses.replace(settings, checkpoints_db=tmp_path / "c.db")

    def ask(*flags):
        @contextlib.asynccontextmanager
        async def fake_open_deps(_settings):
            deps = deps_with([])
            deps.llm = RoleLLM(
                router=[routed("HR", "IT", cost_usd=0.001)], HR=[text("14 días")], IT=[create(description=DESC)]
            )
            yield deps

        monkeypatch.setattr(cli, "load_settings", lambda: ready)
        monkeypatch.setattr(cli, "open_deps", fake_open_deps)
        assert cli.main(["Soy ana@nubbix.com", "--user", USER, *flags]) == 0
        out, err = capsys.readouterr()
        return json.loads(out), err

    out, err = ask("--verbose")
    lines = [json.loads(line) for line in err.splitlines()]
    assert lines[0] == {"node": "router", "thread_id": out["thread_id"], "steps": 1, "cost_usd": 0.001}
    assert {(line["node"], line.get("domain"), line.get("paused")) for line in lines} == {
        ("router", None, None), ("model", "HR", None), ("model", "IT", None), ("confirm", "IT", True),
    }
    assert "@" not in err
    assert ask()[1] == ""


# Notas de las evals.


def test_las_notas_salen_con_el_flush(settings, monkeypatch):
    received = []
    recorder = Recorder(settings)
    monkeypatch.setattr(recorder.tracer._client, "create_score", lambda **score: received.append(score))
    flushed = []
    monkeypatch.setattr(recorder.tracer._client, "flush", lambda: flushed.append(True))
    recorder.tracer.flush()
    assert not flushed
    recorder.tracer.score("a" * 32, "exito", False)
    recorder.tracer.score(None, "exito", True)  # una consulta sin traza no tiene dónde
    recorder.tracer.flush()
    assert flushed and received == [
        {"trace_id": "a" * 32, "name": "exito", "value": False, "data_type": "BOOLEAN"}
    ]


def test_una_nota_que_falla_o_sin_claves_no_molesta(recorder):
    NO_TRACES.score("a" * 32, "exito", True)
    Tracer(BrokenClient(recorder.tracer._client)).score("a" * 32, "exito", True)


async def test_una_conversacion_es_una_sola_sesion_con_una_traza_por_turno(desk, recorder):
    first = await desk.ask(router=[routed("HR")], HR=[text("14 días")])
    async with AsyncSqliteSaver.from_conn_string(desk.db) as saver:
        conversation = await load_conversation(first.thread_id, USER, saver)
        deps = desk.deps(rewrite=[rewritten("¿Cuántas con 6 años?")], router=[routed("HR")], HR=[text("21 días")])
        second = await run_query("¿Y con 6 años?", USER, deps, saver, conversation=conversation)
    roots = [s for s in recorder.spans() if s.path == "consulta"]
    assert [s.trace_id for s in roots] == [first.trace_id, second.trace_id] and first.trace_id != second.trace_id
    assert {s.raw.attributes["session.id"] for s in roots} == {first.thread_id}
    assert recorder.one("consulta/rewrite/llm")
