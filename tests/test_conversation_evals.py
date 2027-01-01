"""La evaluación de la memoria: los casos, y el mismo caso con la charla y sin ella."""

import dataclasses
import json
from pathlib import Path

import pytest

from desk.prompts import load_prompt
from agents.rewrite import PROMPT_VERSION as REWRITE_PROMPT
from agents.router import PROMPT_VERSION as ROUTER_PROMPT
from desk.tracing import NO_TRACES
from evals import conversations, runner
from evals.runner import TYPES, Run, Shared, run_jobs
from fakes import rewritten, routed, text, tool
from test_runner import approve_all, local_tickets

CASES = conversations.load_cases()
BY_ID = {case["id"]: case for case in CASES}


class TalkLLM:
    """Con la charla reescribe la pregunta; cada consulta va a HR y se contesta con una búsqueda."""

    def __init__(self):
        self.asked = []  # lo que recibió el router
        self.rewrite, self.router = (load_prompt(v).system for v in (REWRITE_PROMPT, ROUTER_PROMPT))

    async def complete(self, *, system, messages, **_):
        if system == self.rewrite:
            return dataclasses.replace(rewritten("completa"), cost_usd=0.001)
        if system == self.router:
            self.asked.append(messages[0]["content"])
            return dataclasses.replace(routed("HR"), cost_usd=0.001)
        response = tool("search_docs", query="x") if len(messages) == 1 else text("Corridos.")
        return dataclasses.replace(response, cost_usd=0.001)


@pytest.fixture
def shared(settings, index, embedder):
    return Shared(
        settings=settings, llm=TalkLLM(), index=index, embedder=embedder, tracer=NO_TRACES, judge=approve_all,
        open_tickets=local_tickets,
    )


def test_los_casos_estan_completos():
    assert [case["id"] for case in CASES] == [f"c{n:02}" for n in range(1, 11)]
    for case in CASES:
        assert case["type"] in TYPES and case["expected_answer"] and 1 <= len(case["previous"]) <= 3
        assert (case["type"] == "ticket_create") == (case["confirm"] is not None)


def test_los_casos_figuran_en_la_tabla_de_revision():
    review = Path("evals/conversations-review.md").read_text(encoding="utf-8")
    for case in CASES:
        for value in (case["id"], case["query"], case["expected_answer"], *case["previous"]):
            assert value in review, (case["id"], value)


async def test_con_memoria_se_corre_la_charla_y_se_mide_solo_la_ultima(shared):
    run = Run()
    [job] = [job for job in conversations.make_jobs([BY_ID["c05"]], 1) if job.case["memory"]]
    await run_jobs([job], shared, 1, run)
    [record] = run.records
    assert shared.llm.asked == [BY_ID["c05"]["previous"][0], "completa", "completa"]
    assert record["memory"] is True and record["standalone_query"] == "completa" and record["success"]
    assert record["steps"] == 4 and record["cost_usd"] == pytest.approx(0.004)
    assert run.spent_usd == pytest.approx(0.011 + 0.0001)  # también se pagan los turnos anteriores, y el juez


async def test_sin_memoria_se_hace_solo_la_ultima_pregunta(shared):
    run = Run()
    [job] = [job for job in conversations.make_jobs([BY_ID["c05"]], 1) if not job.case["memory"]]
    await run_jobs([job], shared, 1, run)
    assert shared.llm.asked == [BY_ID["c05"]["query"]]
    assert run.records[0]["memory"] is False and run.records[0]["standalone_query"] is None


async def test_un_turno_anterior_que_falla_es_un_caso_fallado(shared):
    class Broken(TalkLLM):
        async def complete(self, **request):
            raise RuntimeError("caído")

    shared.llm, run = Broken(), Run()
    [job] = [job for job in conversations.make_jobs([BY_ID["c01"]], 1) if job.case["memory"]]
    await run_jobs([job], shared, 1, run)
    assert not run.records[0]["success"] and "turno anterior" in run.records[0]["reasons"][0]


def test_main_escribe_la_comparacion(shared, settings, monkeypatch, tmp_path):
    ready = dataclasses.replace(settings, anthropic_api_key="sk-ant-secreta")
    monkeypatch.setattr(conversations, "load_settings", lambda: ready)
    monkeypatch.setattr(conversations, "open_shared", lambda *_args, **_kwargs: shared)
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path)
    assert conversations.main(["--repeat", "2"]) == 0
    [data, table] = sorted(tmp_path.glob("*_conversations.*"))
    data = json.loads(data.read_text(encoding="utf-8"))
    assert data["complete"] and len(data["cases"]) == 40
    assert data["summary"]["con_memoria"]["cases"] == data["summary"]["sin_memoria"]["cases"] == 20
    assert "| Éxito |" in table.read_text(encoding="utf-8")
