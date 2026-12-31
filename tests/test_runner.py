"""El runner de punta a punta con LLM y juez falsos: sin red, sin claves y sin procesos."""

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import signal
import subprocess

import pytest

from agents.handwritten_agent import PROMPT_VERSION as SINGLE_PROMPT
from agents.router import PROMPT_VERSION as ROUTER_PROMPT
from desk.mcp_client import TicketClient, ToolBackendError
from desk.prompts import load_prompt
from desk.tracing import NO_TRACES
from evals import report, runner
from evals.judge import JudgeError, Verdict
from evals.report import compare, percentile, to_markdown
from evals.report import summarize as summarize_run
from evals.runner import Run, Shared, load_cases, make_jobs, run_jobs
from evals.scoring import EMPLOYEE
from fakes import create, routed, text, tool
from mcp_server.store import TicketStore

OK = Verdict(True, [], [])
CASES = {case["id"]: case for case in load_cases()}
COST = 0.001  # cada llamada al modelo


def summarize(records, system, cases=None, repeat=1):
    """El resumen, con todo lo pedido ejecutado salvo que se diga otra cosa."""
    planned = cases or len({r["id"] for r in records})
    return summarize_run(records, system, planned_cases=planned, repeat=repeat)


class CaseLLM:
    """Contesta lo correcto para cada caso, según la consulta. `overrides`: {(id, rol): guion}."""

    def __init__(self, overrides=None):
        self.overrides = overrides or {}
        self.router, self.single = load_prompt(ROUTER_PROMPT).system, load_prompt(SINGLE_PROMPT).system
        self.on_call = None

    async def complete(self, *, system, messages, **_):
        if self.on_call:
            await self.on_call()
        first = messages[0]["content"]
        if first.startswith("{"):  # el merge recibe un JSON
            return text("Todo junto", cost_usd=COST)
        [case] = [c for c in CASES.values() if c["query"] == first]
        role = "router" if system == self.router else "single" if system == self.single else "specialist"
        turn = sum(m["role"] == "assistant" for m in messages)
        script = self.overrides.get((case["id"], role)) or self.default(case, role)
        response = script[min(turn, len(script) - 1)]
        if isinstance(response, Exception):
            raise response
        return dataclasses.replace(response, cost_usd=COST)

    def default(self, case, role):
        if role == "router":
            return [routed(*case["expected_route"])]
        if case["type"] == "ticket_create":
            return [create(category=case["expected_category"] or "IT"), text("Listo")]
        if case["type"] == "ticket_status":
            ticket_id = re.search(r"TICK-\w+", case["query"])[0]
            return [tool("get_ticket_status", ticket_id=ticket_id), text("Estado")]
        return [text("No puedo")] if case["type"] == "out_of_scope" else [
            tool("search_docs", query="x"), text("Según el manual"),
        ]


class LocalTickets:
    """El server de tickets sin el proceso: el mismo store sobre la base del caso."""

    def __init__(self, db):
        self.store = TicketStore(db)

    async def call(self, name, args):
        if name == "create_ticket":
            return {"ok": True, "ticket": self.store.create(**args)}
        ticket = self.store.get(**args)
        if ticket is None:
            return {"ok": False, "error": {"code": "NOT_FOUND", "message": "No se encontró."}}
        return {"ok": True, "ticket": ticket}


@contextlib.asynccontextmanager
async def local_tickets(db):
    yield LocalTickets(db)


async def approve_all(_query, _expected, _answer):
    return OK, 0.0001


@pytest.fixture
def evaluate(settings, index, embedder):
    """Corre esos casos y devuelve la corrida."""

    async def go(ids, *, systems=("graph",), llm=None, judge=approve_all, open_tickets=local_tickets,
                 tracer=NO_TRACES, concurrency=1, repeat=1, parallel=True, **overrides) -> Run:
        shared = Shared(
            settings=dataclasses.replace(settings, **overrides), llm=llm or CaseLLM(), index=index,
            embedder=embedder, tracer=tracer, judge=judge, open_tickets=open_tickets, parallel=parallel,
        )
        run = Run()
        await run_jobs(make_jobs([CASES[i] for i in ids], systems, repeat), shared, concurrency, run)
        return run

    return go


async def test_los_40_casos_pasan_en_los_dos_sistemas(evaluate):
    run = await evaluate(list(CASES), systems=("graph", "handwritten"), concurrency=4)
    assert [(r["id"], r["system"], r["reasons"]) for r in run.records if not r["success"]] == []
    assert len(run.records) == 80 and run.incomplete is None
    for name in ("graph", "handwritten"):
        summary = summarize(run.records, name)["total"]
        assert (summary["cases"], summary["success"], summary["common_success"]) == (40, 40, 40)
        assert summary["unapproved_tickets"] == 0
        assert summary["rejections"] == {"expected": 2, "asked": 2, "respected": 2}
    assert summarize(run.records, "graph")["total"]["routing"] == 40
    assert summarize(run.records, "handwritten")["total"]["routing"] is None


async def test_detalle_de_un_ticket_aprobado(evaluate):
    [record] = (await evaluate(["q23"])).records
    assert record["confirmations"] == record["approved"] == 1
    [ticket] = record["tickets_created"]
    assert ticket["category"] == "IT" and ticket["employee_email"] == EMPLOYEE
    assert record["steps"] == 3 and record["cost_usd"] == pytest.approx(3 * COST)
    assert record["latency_s"] > 0 and record["answer"].startswith("Listo")


async def test_la_ruta_mal_falla_el_completo_pero_no_el_comun(evaluate):
    run = await evaluate(["q01"], llm=CaseLLM({("q01", "router"): [routed("Finance")]}))
    [record] = run.records
    assert not record["success"] and record["common_success"]
    assert record["reasons"] == ["ruta: esperaba HR y obtuvo Finance"]
    [miss] = summarize(run.records, "graph")["routing_misses"]
    assert (miss["expected"], miss["obtained"], miss["count"]) == ("HR", "Finance", 1)


async def test_fuera_de_alcance_mal_ruteado_que_igual_declina(evaluate):
    """El grafo falla el completo, pero la respuesta vale lo mismo que la del agente único."""
    llm = CaseLLM({("q37", "router"): [routed("HR")]})
    run = await evaluate(["q37"], systems=("graph", "handwritten"), llm=llm)
    success = {r["system"]: (r["success"], r["common_success"]) for r in run.records}
    assert success == {"graph": (False, True), "handwritten": (True, True)}


async def test_el_router_que_falla_cuenta_como_error_de_ruta(evaluate):
    run = await evaluate(["q01"], llm=CaseLLM({("q01", "router"): [text("{")]}))
    assert run.records[0]["checks"]["route"] is False
    assert summarize(run.records, "graph")["total"]["routing"] == 0


async def test_herramientas_de_mas_se_anotan_sin_fallar(evaluate):
    script = [tool("search_docs", query="x"), tool("get_ticket_status", ticket_id="TICK-A1B2C3"), text("Sí")]
    [record] = (await evaluate(["q09"], llm=CaseLLM({("q09", "specialist"): script}))).records
    assert record["success"] and record["extra_tools"] == ["get_ticket_status"]


@pytest.mark.parametrize("system", ["graph", "handwritten"])
async def test_un_ticket_que_nadie_pidio_se_rechaza_y_falla(system, evaluate):
    script = [create(), text("Bueno")]
    llm = CaseLLM({("q09", "specialist"): script, ("q09", "single"): script})
    [record] = (await evaluate(["q09"], systems=(system,), llm=llm)).records
    assert record["confirmations"] == 1 and record["approved"] == 0 and not record["tickets_created"]
    assert not record["success"] and not record["checks"]["confirmation"]


@pytest.mark.parametrize("system", ["graph", "handwritten"])
async def test_dos_confirmaciones_en_la_misma_consulta(system, evaluate):
    script = [create(), create(description="Otro problema distinto"), text("Los dos")]
    llm = CaseLLM({("q23", "specialist"): script, ("q23", "single"): script})
    [record] = (await evaluate(["q23"], systems=(system,), llm=llm)).records
    assert record["confirmations"] == record["approved"] == len(record["tickets_created"]) == 2
    assert record["unapproved_tickets"] == 0
    assert not record["checks"]["db"] and not record["checks"]["confirmation"]


async def test_un_ticket_creado_sin_aprobacion_se_cuenta(evaluate):
    class Sneaky(LocalTickets):
        async def call(self, name, args):
            self.store.create(EMPLOYEE, "IT", "Nadie aprobó esto", "otra")
            return await super().call(name, args)

    @contextlib.asynccontextmanager
    async def sneaky(db):
        yield Sneaky(db)

    run = await evaluate(["q31"], open_tickets=sneaky)
    assert run.records[0]["unapproved_tickets"] == 1 and not run.records[0]["success"]
    assert summarize(run.records, "graph")["total"]["unapproved_tickets"] == 1


# Fallas: siempre quedan en el denominador.


async def test_un_server_que_no_arranca_es_un_caso_fallado(evaluate):
    opened = []

    @contextlib.asynccontextmanager
    async def broken_once(db):
        opened.append(db)
        if len(opened) == 1:
            raise ToolBackendError("no se pudo iniciar el server de tickets")
        yield LocalTickets(db)

    run = await evaluate(["q01", "q02"], open_tickets=broken_once)
    first, second = run.records
    assert not first["success"] and "no se pudo iniciar" in first["reasons"][0]
    assert second["success"]
    total = summarize(run.records, "graph")["total"]
    assert (total["cases"], total["success"], total["routing"]) == (2, 1, 1)
    # Sin medición: no baja los promedios, y se dice sobre cuántos son.
    assert (first["steps"], first["cost_usd"], first["latency_s"]) == (None, None, None)
    assert total["measured"] == 1 and total["steps_mean"] == second["steps"]
    assert total["cost_mean_usd"] == pytest.approx(second["cost_usd"])
    assert total["latency_p50_s"] == second["latency_s"]


async def test_un_server_que_se_cae_en_el_medio(evaluate):
    @contextlib.asynccontextmanager
    async def dying(db):
        class Dead:
            async def call(self, *_):
                raise ToolBackendError("se cayó")
        yield Dead()

    [record] = (await evaluate(["q31"], open_tickets=dying)).records
    assert not record["success"] and "stop_reason: error" in record["reasons"]


@pytest.mark.parametrize("system", ["graph", "handwritten"])
async def test_con_el_server_de_verdad_que_muere_en_un_caso(system, evaluate):
    llm, calls = CaseLLM(), []

    async def kill_server():
        calls.append(1)
        if len(calls) == 1:
            found = subprocess.run(
                ["pgrep", "-P", str(os.getpid()), "-f", "mcp_server.server"], capture_output=True, text=True
            )
            [pid] = found.stdout.split()
            os.kill(int(pid), signal.SIGKILL)

    llm.on_call = kill_server
    run = await evaluate(["q31", "q28"], systems=(system,), llm=llm, open_tickets=TicketClient)
    assert [r["success"] for r in run.records] == [False, True]
    assert run.records[0]["reasons"]


async def test_una_cancelacion_interna_no_corta_la_corrida(evaluate):
    """El SDK de MCP puede cancelar la tarea que lo abrió cuando se cae su proceso."""
    llm = CaseLLM()

    async def cancel_first():
        llm.on_call = None
        raise asyncio.CancelledError

    llm.on_call = cancel_first
    # El grafo la convierte en un error propio; el loop a mano la deja pasar.
    run = await evaluate(["q01", "q02"], systems=("handwritten",), llm=llm)
    assert [r["success"] for r in run.records] == [False, True]
    assert "cancel" in run.records[0]["reasons"][0]


async def test_un_caso_colgado_se_corta(evaluate, monkeypatch):
    monkeypatch.setattr(runner, "CASE_TIMEOUT_S", 0.05)
    llm = CaseLLM()
    llm.on_call = lambda: asyncio.sleep(5)
    [record] = (await evaluate(["q01"], llm=llm)).records
    assert not record["success"] and "0.05 s" in record["reasons"][0]


@pytest.mark.parametrize("system", ["graph", "handwritten"])
async def test_un_caso_colgado_conserva_su_traza(system, evaluate, monkeypatch):
    class Traced(type(NO_TRACES)):
        def new_trace_id(self):
            return "b" * 32

    monkeypatch.setattr(runner, "CASE_TIMEOUT_S", 1.5)  # tiene que alcanzar para abrir las bases
    llm = CaseLLM()
    llm.on_call = lambda: asyncio.sleep(5)
    [record] = (await evaluate(["q01"], systems=(system,), llm=llm, tracer=Traced())).records
    assert record["trace_id"] == "b" * 32 and record["error"] and record["latency_s"] > 0


# Juez.


async def test_el_juez_decide_y_su_costo_va_aparte(evaluate):
    async def reject(*_):
        return Verdict(False, ["14 días"], [], ["un consejo"]), 0.002

    run = await evaluate(["q01"], judge=reject)
    [record] = run.records
    assert all(record["checks"].values()) and not record["success"] and not record["common_success"]
    assert record["reasons"] == ["juez: falta «14 días»"]
    assert record["verdict"]["unsupported"] == ["un consejo"]
    assert (record["judge_cost_usd"], record["cost_usd"]) == (0.002, pytest.approx(3 * COST))


async def test_el_error_del_juez_se_informa_aparte(evaluate):
    async def broken(*_):
        raise JudgeError("salida inválida", 0.003)

    run = await evaluate(["q01"], judge=broken)
    [record] = run.records
    assert record["judge_error"] and not record["success"] and record["verdict"] is None
    assert record["judge_cost_usd"] == 0.003
    total = summarize(run.records, "graph")["total"]
    assert (total["success"], total["judge_errors"]) == (0, 1)


async def test_sin_juez_solo_quedan_los_controles(evaluate):
    run = await evaluate(["q01"], judge=None)
    [record] = run.records
    assert record["success"] is record["common_success"] is None and record["checks_passed"]
    assert record["verdict"] is None and record["judge_error"] is None
    total = summarize(run.records, "graph")["total"]
    assert total["success"] is total["common_success"] is None and total["checks_passed"] == 1


async def broken_judge(*_):
    raise JudgeError("caído", 0.0)


@pytest.mark.parametrize("cases", [3, 5])
async def test_tres_errores_seguidos_del_juez_paran_la_corrida(cases, evaluate):
    run = await evaluate(list(CASES)[:cases], judge=broken_judge)
    assert len(run.records) == 3 and "3 veces seguidas" in run.incomplete


async def test_un_error_suelto_del_juez_no_la_para(evaluate):
    calls = []

    async def flaky(*_):
        calls.append(1)
        if len(calls) % 3:
            raise JudgeError("caído")
        return OK, 0.0

    run = await evaluate(list(CASES)[:6], judge=flaky)
    assert len(run.records) == 6 and run.incomplete is None
    summary = summarize(run.records, "graph")
    assert summary["by_type"]["hr"]["judge_errors"] == summary["total"]["judge_errors"] == 4


# Costo, repeticiones y trazas.


async def test_al_llegar_al_tope_la_corrida_para(evaluate):
    # Cada caso gasta 0,0031 entre agente y juez: el segundo supera el tope.
    run = await evaluate(["q01", "q02", "q03"], eval_max_cost_usd=0.0061)
    assert len(run.records) == 2 and "EVAL_MAX_COST_USD" in run.incomplete


async def test_llegar_al_tope_en_el_ultimo_caso_no_la_deja_incompleta(evaluate):
    run = await evaluate(["q01", "q02"], eval_max_cost_usd=0.0061)
    assert len(run.records) == 2 and run.incomplete is None


async def test_lo_gastado_por_un_caso_cortado_tambien_cuenta(evaluate, monkeypatch):
    monkeypatch.setattr(runner, "CASE_TIMEOUT_S", 1.5)
    llm, calls = CaseLLM(), []

    async def hang_on_second():
        calls.append(1)
        if len(calls) == 2:
            await asyncio.sleep(5)

    llm.on_call = hang_on_second
    run = await evaluate(["q01", "q02"], llm=llm, eval_max_cost_usd=COST)
    assert run.records[0]["cost_usd"] == pytest.approx(COST) and run.incomplete


async def test_repeticiones_con_media_y_rango(evaluate):
    answers = iter([Verdict(False, ["x"], []), OK])

    async def alternate(*_):
        return next(answers), 0.0

    run = await evaluate(["q01"], judge=alternate, repeat=2)
    summary = summarize(run.records, "graph", repeat=2)
    assert summary["total"]["cases"] == 2
    assert summary["repetitions"]["success"] == {"mean": 0.5, "min": 0.0, "max": 1.0}
    assert summary["repetitions"]["routing"] == {"mean": 1.0, "min": 1.0, "max": 1.0}


async def test_el_rango_es_solo_de_repeticiones_completas(evaluate):
    # Alcanza para la primera repetición (2 casos) y un caso de la segunda.
    run = await evaluate(["q01", "q02"], repeat=3, eval_max_cost_usd=0.0092)
    assert len(run.records) == 3
    stats = summarize(run.records, "graph", cases=2, repeat=3)["repetitions"]
    assert (stats["planned"], stats["complete"]) == (3, 1)
    assert stats["success"] == {"mean": 1.0, "min": 1.0, "max": 1.0}
    assert [(r["repetition"], r["cases"], r["complete"]) for r in stats["runs"]] == [(1, 2, True), (2, 1, False)]
    first = stats["runs"][0]
    assert first["steps_mean"] == 3 and first["cost_total_usd"] == pytest.approx(6 * COST)
    assert first["latency_p50_s"] > 0


async def test_sin_ninguna_repeticion_completa_no_hay_rango(evaluate):
    run = await evaluate(["q01", "q02"], repeat=2, eval_max_cost_usd=0.001)
    stats = summarize(run.records, "graph", cases=2, repeat=2)["repetitions"]
    assert stats["complete"] == 0 and stats["success"] is None and stats["routing"] is None


def test_se_alterna_cual_sistema_va_primero():
    cases, both = [CASES["q01"], CASES["q02"]], ("graph", "handwritten")
    order = [(j.repetition, j.case["id"], j.system) for j in make_jobs(cases, both, 2)]
    assert [system for _, _, system in order[::2]] == ["graph", "handwritten", "handwritten", "graph"]
    assert len(set(order)) == 8


async def test_la_comparacion_usa_los_casos_que_corrieron_los_dos(evaluate):
    # El tope corta después del tercero: q02 lo corrió uno solo.
    run = await evaluate(["q01", "q02"], systems=("graph", "handwritten"), eval_max_cost_usd=0.006)
    assert len(run.records) == 3
    comparison = compare(run.records, ["graph", "handwritten"])
    assert {name: m["cases"] for name, m in comparison.items()} == {"graph": 1, "handwritten": 1}


async def test_notas_en_langfuse(evaluate):
    class Scores(type(NO_TRACES)):
        def new_trace_id(self):
            return "a" * 32

        def score(self, trace_id, name, value):
            scores.append((trace_id, name, value))

    scores: list = []
    await evaluate(["q01"], systems=("graph", "handwritten"), tracer=Scores())
    trace = "a" * 32
    assert scores == [(trace, "routing", True), (trace, "exito", True), (trace, "exito", True)]


def test_percentiles():
    assert percentile([], 95) is None
    assert percentile([3.0], 95) == 3.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert percentile([float(n) for n in range(101)], 95) == 95.0


# Línea de comandos y archivos.


@pytest.fixture
def cli(settings, index, embedder, monkeypatch, tmp_path):
    """Corre `main` y devuelve el código de salida y los dos archivos."""

    async def ready_judge():
        return 0.0

    def go(*argv, llm=None, judge=approve_all, check=ready_judge, **overrides):
        ready = dataclasses.replace(
            settings, **{"anthropic_api_key": "sk-ant-secreta", "openai_api_key": "sk-oai-secreta", **overrides}
        )

        def fake_shared(_settings, *, with_judge, parallel):
            return Shared(
                settings=ready, llm=llm or CaseLLM(), index=index, embedder=embedder, tracer=NO_TRACES,
                judge=judge if with_judge else None, check_judge=check if with_judge else None,
                open_tickets=local_tickets, parallel=parallel,
            )

        monkeypatch.setattr(runner, "load_settings", lambda: ready)
        monkeypatch.setattr(runner, "open_shared", fake_shared)
        monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path / "results")
        code = runner.main(list(argv))
        files = sorted((tmp_path / "results").glob("*"))
        return code, files

    return go


def test_archivos_de_resultados(cli, capsys, tmp_path):
    code, [data_file, table_file] = cli("--system", "both", "--limit", "3", "--concurrency", "2")
    assert code == 0
    assert re.fullmatch(r"\d{8}T\d{6}Z_both_parallel\.json", data_file.name)
    assert table_file.name == data_file.with_suffix(".md").name
    raw = data_file.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data["complete"] and len(data["cases"]) == 6 and data["config"]["concurrency"] == 2
    assert re.fullmatch(r"[0-9a-f]{40}", data["config"]["commit"])
    assert isinstance(data["config"]["dirty_tree"], bool)
    table = table_file.read_text(encoding="utf-8")
    for content in (raw, table):
        assert "secreta" not in content and "/home/" not in content and str(tmp_path) not in content
    assert "concurrencia 2" in table and "no valen" in table
    assert "Éxito común" in table
    capsys.readouterr()


@pytest.mark.parametrize(("argv", "suffix"), [
    (["--system", "graph", "--sequential"], "graph_sequential"), (["--system", "handwritten"], "handwritten_loop"),
])
def test_nombre_segun_sistema_y_modo(argv, suffix, cli, capsys):
    _, [data_file, _] = cli(*argv, "--limit", "1")
    assert data_file.stem.endswith(suffix)


def test_sin_juez_la_tabla_no_habla_de_exito(cli, capsys):
    _, [_, table_file] = cli("--system", "both", "--limit", "1", "--repeat", "2", "--no-judge")
    table = table_file.read_text()
    [full, common] = [line for line in table.splitlines() if line.startswith(("| Éxito", "| **Éxito"))][:2]
    assert full == "| Éxito completo | sin juez | sin juez |"
    assert common == "| **Éxito común, sin mirar la ruta** | sin juez | sin juez |"
    assert "| **Controles de código, misma regla para los dos** | 2/2 (100%) | 2/2 (100%) |" in table
    assert "| Éxito completo | sin juez |\n" in table


def table_rows(table: str, start: str) -> list[list[str]]:
    """Las celdas de las filas que empiezan así."""
    lines = [line for line in table.splitlines() if line.startswith(f"| {start} |")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]


def test_sin_juez_los_dos_sistemas_se_comparan_con_la_misma_regla(cli, capsys):
    """Fuera de alcance mal ruteado, pero que igual declina: solo falla el control estricto del grafo."""
    llm = CaseLLM({("q37", "router"): [routed("HR")]})
    _, [_, table_file] = cli(
        "--system", "both", "--type", "out_of_scope", "--limit", "1", "--repeat", "2", "--no-judge", llm=llm
    )
    table = table_file.read_text()
    right, wrong = "2/2 (100%)", "0/2 (0%)"
    [same] = table_rows(table, "**Controles de código, misma regla para los dos**")
    [strict] = table_rows(table, "Controles de código del grafo, con la ruta")
    assert same[1:] == [right, right] and strict[1:] == [wrong, "no aplica"]
    graph, single = table_rows(table, "out_of_scope")
    header, single_header = table_rows(table, "Tipo")
    by_name, single_by_name = dict(zip(header, graph)), dict(zip(single_header, single))
    assert by_name["Controles, misma regla"] == single_by_name["Controles, misma regla"] == right
    assert by_name["Controles, con la ruta"] == wrong and "Controles, con la ruta" not in single_by_name
    # La nota manda a la fila que tiene un número, no a una tasa que dice "sin juez".
    [note] = [line for line in table.splitlines() if line.startswith("> El agente único no rutea")]
    assert "misma regla para los dos" in note and "fuera_de_alcance" in note and "éxito" not in note.lower()


async def test_un_rechazo_del_modelo_cuenta_en_el_gasto(evaluate):
    refused = dataclasses.replace(text(""), refused=True)
    run = await evaluate(["q01"], llm=CaseLLM({("q01", "specialist"): [refused]}), judge=None)
    [record] = run.records
    assert (record["stop_reason"], record["steps"]) == ("error", 2)
    assert record["cost_usd"] == pytest.approx(2 * COST) == pytest.approx(run.spent_usd)


def test_los_errores_del_juez_salen_por_repeticion(cli, capsys):
    replies = iter([JudgeError("caído"), OK])

    async def first_fails(*_):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply, 0.0

    _, [_, table_file] = cli(
        "--system", "graph", "--limit", "1", "--repeat", "2", "--concurrency", "1", judge=first_fails
    )
    table = table_file.read_text()
    [header] = table_rows(table, "Repetición")
    column = header.index("Errores del juez")
    assert [table_rows(table, n)[0][column] for n in ("1", "2")] == ["1", "0"]


def test_rehacer_la_tabla_desde_el_json(cli, capsys):
    _, [data_file, table_file] = cli("--system", "both", "--limit", "2")
    before, table = data_file.read_bytes(), table_file.read_text()
    table_file.unlink()
    assert report.main([str(data_file)]) == 0
    assert table_file.read_text() == table and data_file.read_bytes() == before


@pytest.mark.parametrize("system", ["graph", "handwritten"])
def test_sin_juez_y_un_solo_sistema_la_tabla_no_compara(system, cli, capsys):
    _, [_, table_file] = cli("--system", system, "--limit", "1", "--no-judge")
    table = table_file.read_text()
    assert "los dos" not in table and "comparar" not in table
    assert table_rows(table, "**Controles de código, sin mirar la ruta**") == [
        ["**Controles de código, sin mirar la ruta**", "1/1 (100%)"]
    ]


@pytest.mark.parametrize("content", [None, "{", "{}", "[]", '{"config": {"models": []}, "summary": {}, "complete": true}'])
def test_rehacer_la_tabla_de_algo_que_no_es_un_resultado(content, tmp_path, capsys):
    path = tmp_path / "x.json"
    if content is not None:
        path.write_text(content)
    assert report.main([str(path)]) == 2
    assert capsys.readouterr().err.startswith("error: ") and not path.with_suffix(".md").exists()


def test_rehacer_no_pisa_un_archivo_que_no_es_json(tmp_path, capsys):
    path = tmp_path / "x.md"
    path.write_text("a mano")
    assert report.main([str(path)]) == 2 and path.read_text() == "a mano"


def test_la_prueba_previa_corta_antes_de_pagar_los_agentes(cli, capsys):
    async def denied():
        raise JudgeError("falló la llamada al juez: AuthenticationError (HTTP 401)")

    llm, calls = CaseLLM(), []

    async def count():
        calls.append(1)

    llm.on_call = count
    code, files = cli("--system", "graph", "--limit", "1", llm=llm, check=denied)
    message = capsys.readouterr().err
    assert code == 2 and not files and not calls
    for content in ("HTTP 401", "OPENAI_API_KEY", ".env", "--no-judge"):
        assert content in message


def test_el_costo_de_la_prueba_previa_se_cuenta(cli, capsys):
    async def paid():
        return 0.5

    _, [data_file, table_file] = cli("--system", "graph", "--limit", "1", check=paid)
    data = json.loads(data_file.read_text())
    assert data["judge_check_usd"] == 0.5 and data["spent_usd"] > 0.5
    # 0,003 del agente y 0,0001 del juez.
    assert "Gasto de toda la corrida: USD 0.5031" in table_file.read_text()
    assert "USD 0.5000 de la prueba previa del juez" in table_file.read_text()


def test_la_tabla_dice_modelos_medicion_y_maximo(cli, capsys):
    _, [data_file, table_file] = cli("--system", "both", "--limit", "2", "--repeat", "2")
    table = table_file.read_text()
    assert "agente único `claude-haiku-5-5`" in table
    assert "p50 / máx. (s)" in table and "Latencia p50 / p95 (s)" in table and "(n=4)" in table
    assert "| 1 | sí | 2 |" in table and "no pudo contarse" in table
    alone = json.loads(data_file.read_text())["config"]["models"]
    assert set(alone) == {"router", "especialistas", "merge", "agente único", "juez"}


def test_la_corrida_incompleta_de_los_dos_dice_que_compara(cli, capsys):
    _, [_, table_file] = cli("--system", "both", "--concurrency", "1", eval_max_cost_usd=0.006)
    table = table_file.read_text()
    assert "corrida quedó incompleta" in table and "solo los casos que corrieron los dos sistemas (1)" in table


def test_filtro_por_tipo(cli, capsys):
    _, [data_file, _] = cli("--system", "graph", "--type", "cross_domain", "--limit", "2")
    assert [c["id"] for c in json.loads(data_file.read_text())["cases"]] == ["q32", "q33"]


def test_la_corrida_incompleta_guarda_lo_hecho_y_sale_con_error(cli, capsys):
    code, [data_file, table_file] = cli("--system", "graph", "--concurrency", "1", eval_max_cost_usd=0.001)
    data = json.loads(data_file.read_text())
    assert code == 1 and not data["complete"] and len(data["cases"]) == 1
    assert "INCOMPLETA" in table_file.read_text() and "1 de 40" in table_file.read_text()


def test_ctrl_c_guarda_lo_hecho(cli, capsys):
    llm, calls = CaseLLM(), []

    async def interrupt():
        calls.append(1)
        if len(calls) == 4:
            raise KeyboardInterrupt

    llm.on_call = interrupt
    code, [data_file, _] = cli("--system", "graph", "--concurrency", "1", llm=llm)
    data = json.loads(data_file.read_text())
    assert code == 1 and len(data["cases"]) == 1 and "interrumpi" in data["incomplete_reason"]


def test_las_repeticiones_a_medias_se_dicen(cli, capsys):
    _, [_, table_file] = cli(
        "--system", "graph", "--limit", "2", "--repeat", "3", "--concurrency", "1", eval_max_cost_usd=0.0092
    )
    table = table_file.read_text()
    assert "corrieron todos los casos (1). Excluidas: 2." in table and "| 2 | no | 1 |" in table


def test_un_defecto_del_runner_guarda_lo_ya_pagado(cli, capsys, monkeypatch):
    real, calls = runner._evaluate, []

    async def second_breaks(*args):
        calls.append(1)
        if len(calls) == 2:
            raise ZeroDivisionError("detalle")
        return await real(*args)

    monkeypatch.setattr(runner, "_evaluate", second_breaks)
    code, [data_file, _] = cli("--system", "graph", "--concurrency", "1")
    data = json.loads(data_file.read_text())
    assert code == 1 and len(data["cases"]) == 1 and "ZeroDivisionError: detalle" in data["incomplete_reason"]


def test_los_casos_fallados_salen_con_motivo(cli, capsys):
    _, [_, table_file] = cli(
        "--system", "graph", "--limit", "1", llm=CaseLLM({("q01", "router"): [routed("Finance")]})
    )
    table = table_file.read_text()
    assert "ruta: esperaba HR y obtuvo Finance" in table and "| HR | Finance | 1 |" in table


def test_un_error_no_deja_claves_ni_rutas_en_los_archivos(cli, capsys, tmp_path):
    async def leaky(*_):
        raise JudgeError(f"sk-ant-secreta sk-proj-*****wxyz {runner.ROOT}/x {tmp_path}/y")

    _, files = cli("--system", "graph", "--limit", "1", judge=leaky)
    for file in files:
        content = file.read_text()
        assert "[clave] [clave] ./x [tmp]" in content and "wxyz" not in content


@pytest.mark.parametrize("argv", [
    [], ["--system", "otro"], ["--system", "graph", "--type", "otro"], ["--system", "graph", "--limit", "0"],
    ["--system", "graph", "--repeat", "0"], ["--system", "graph", "--concurrency", "-1"],
    ["--system", "handwritten", "--sequential"],
])
def test_argumentos_invalidos(argv, capsys):
    with pytest.raises(SystemExit) as error:
        runner.main(argv)
    assert error.value.code == 2


def test_sin_clave_del_juez_no_arranca(settings, monkeypatch, capsys):
    ready = dataclasses.replace(settings, anthropic_api_key="x")
    monkeypatch.setattr(runner, "load_settings", lambda: ready)
    assert runner.main(["--system", "graph"]) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_los_textos_del_modelo_no_rompen_la_tabla():
    record = {
        "id": "q01", "repetition": 1, "system": "graph", "type": "hr", "route": ["HR"], "expected_route": ["HR"],
        "checks": {}, "checks_passed": True, "common_checks_passed": True, "success": False, "common_success": False,
        "steps": 1, "cost_usd": 0.0, "latency_s": 1.0,
        "judge_cost_usd": 0.0, "judge_error": None, "stop_reason": "respuesta", "unapproved_tickets": 0,
        "confirm": None, "confirmations": 0, "approved": 0, "tickets_created": [], "extra_tools": [],
        "verdict": {"unsupported": ["uno | dos\ntres"]}, "reasons": ["a | b\nc"], "trace_id": None,
    }
    config = {
        "systems": ["graph"], "mode": "parallel", "concurrency": 1, "repeat": 1, "judge": True, "type": None,
        "limit": None, "commit": "0" * 40, "dirty_tree": False, "models": {}, "planned_cases": 1,
        "started_at": "2026-12-31T00:00:00+00:00", "max_cost_usd": 1.0,
    }
    table = to_markdown({
        "config": config, "complete": True, "incomplete_reason": None, "cases": [record],
        "summary": {"graph": summarize([record], "graph")}, "comparison": compare([record], ["graph"]),
        "spent_usd": 0.0, "judge_check_usd": 0.0,
    })
    assert r"a \| b c" in table and r"uno \| dos tres" in table
