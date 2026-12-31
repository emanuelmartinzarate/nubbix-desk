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
from evals import runner
from evals.judge import JudgeError, Verdict
from evals.report import percentile, summarize, to_markdown
from evals.runner import Run, Shared, load_cases, make_jobs, run_jobs
from evals.scoring import EMPLOYEE
from fakes import create, routed, text, tool
from mcp_server.store import TicketStore

OK = Verdict(True, [], [])
CASES = {case["id"]: case for case in load_cases()}
COST = 0.001  # cada llamada al modelo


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
    [record] = (await evaluate(["q01"], judge=None)).records
    assert record["success"] and record["verdict"] is None and record["judge_error"] is None


# Costo, repeticiones y trazas.


async def test_al_llegar_al_tope_la_corrida_para(evaluate):
    # Cada caso gasta 0,0031 entre agente y juez: el segundo supera el tope.
    run = await evaluate(["q01", "q02", "q03"], eval_max_cost_usd=0.0061)
    assert len(run.records) == 2 and "EVAL_MAX_COST_USD" in run.incomplete


async def test_llegar_al_tope_en_el_ultimo_caso_no_la_deja_incompleta(evaluate):
    run = await evaluate(["q01", "q02"], eval_max_cost_usd=0.0061)
    assert len(run.records) == 2 and run.incomplete is None


async def test_lo_gastado_por_un_caso_cortado_tambien_cuenta(evaluate, monkeypatch):
    monkeypatch.setattr(runner, "CASE_TIMEOUT_S", 0.2)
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
    summary = summarize(run.records, "graph")
    assert summary["total"]["cases"] == 2
    assert summary["repetitions"]["success"] == {"mean": 0.5, "min": 0.0, "max": 1.0}
    assert summary["repetitions"]["routing"] == {"mean": 1.0, "min": 1.0, "max": 1.0}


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

    def go(*argv, llm=None, judge=approve_all, **overrides):
        ready = dataclasses.replace(
            settings, **{"anthropic_api_key": "sk-ant-secreta", "openai_api_key": "sk-oai-secreta", **overrides}
        )

        def fake_shared(_settings, *, with_judge, parallel):
            return Shared(
                settings=ready, llm=llm or CaseLLM(), index=index, embedder=embedder, tracer=NO_TRACES,
                judge=judge if with_judge else None, open_tickets=local_tickets, parallel=parallel,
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
    assert "Corrida sin juez" in table and "Controles, sin la ruta" in table and "Éxito" not in table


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
        "checks": {}, "success": False, "common_success": False, "steps": 1, "cost_usd": 0.0, "latency_s": 1.0,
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
        "summary": {"graph": summarize([record], "graph")},
    })
    assert r"a \| b c" in table and r"uno \| dos tres" in table
