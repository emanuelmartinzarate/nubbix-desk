"""Router: salida validada en código y un solo reintento, sin red ni claves."""

import json
import re
from pathlib import Path

import pytest

from agents.router import DOMAINS, PROMPT_VERSION, RouterError, route
from desk.budget import Budget, BudgetExceeded, Limits
from desk.llm import FatalLLMError, TransientLLMError
from desk.prompts import load_prompt
from desk.rag.models import DOMAIN_SOURCES
from fakes import text, tool


@pytest.fixture
def budget():
    return Budget(Limits(max_steps=12, max_cost_usd=0.02, max_seconds=60.0))


def test_dominios():
    assert DOMAINS == ("HR", "IT", "Finance")


@pytest.mark.parametrize("raw,expected", [
    ('{"domains": ["HR"]}', ["HR"]), ('{"domains": []}', []),
    ('{"domains": ["Finance", "IT", "IT"]}', ["IT", "Finance"]),
])
async def test_ruta_valida(raw, expected, deps_with, budget):
    assert await route("q", deps_with([text(raw)]), budget) == expected


@pytest.mark.parametrize("bad", [
    '{"domains": ["Legal"]}', "HR", '{"domains": "HR"}', "", "  \n", '["HR"]', "{}",
    '{"domains": ["hr"]}', '{"domains": [["HR"]]}', '{"domains": ["HR", "Legal"]}',
    '{"domains": ["HR"], "answer": "14 días"}',
])
async def test_invalida_reintenta_una_vez(bad, deps_with, budget):
    assert await route("q", deps_with([text(bad), text('{"domains": ["HR"]}')]), budget) == ["HR"]
    deps = deps_with([text(bad), text(bad), text('{"domains": ["HR"]}')])
    with pytest.raises(RouterError):
        await route("q", deps, budget)
    assert len(deps.llm.calls) == 2


async def test_truncada_es_invalida(deps_with, budget):
    cut = text('{"domains": ["HR"]}', truncated=True)
    assert await route("q", deps_with([cut, text('{"domains": ["IT"]}')]), budget) == ["IT"]
    with pytest.raises(RouterError, match="cortada"):
        await route("q", deps_with([cut, cut]), budget)


async def test_llamada_sin_texto_es_invalida(deps_with, budget):
    deps = deps_with([tool("search_docs", query="x"), text('{"domains": []}')])
    assert await route("q", deps, budget) == []


def test_el_router_conoce_todas_las_secciones_de_cada_documento():
    """El mismo criterio para las tres áreas: un tema por cada sección del documento, en su orden."""
    system = load_prompt(PROMPT_VERSION).system
    for domain, source in DOMAIN_SOURCES.items():
        sections = re.findall(r"^## (.+)$", Path("data/corpus", source).read_text(encoding="utf-8"), re.M)
        block = re.search(rf"^{domain} \(.+\):\n((?:(?:- |  ).+\n)+)", system, re.M)[1]
        assert re.findall(r"^- (.+?):", block, re.M) == sections


async def test_pedido_al_modelo(deps_with, budget):
    deps = deps_with([text('{"domains": ["HR"]}', cost_usd=0.001)], router_model="modelo-router")
    await route("¿Vacaciones?", deps, budget)
    [request] = deps.llm.calls
    assert request["model"] == "modelo-router"
    assert request["system"] == load_prompt(PROMPT_VERSION).system
    assert request["messages"] == [{"role": "user", "content": "¿Vacaciones?"}]
    assert request["tools"] is None
    schema = request["json_schema"]
    assert schema["additionalProperties"] is False and schema["required"] == ["domains"]
    assert schema["properties"]["domains"]["items"]["enum"] == list(DOMAINS)
    assert (budget.steps, budget.cost_usd) == (1, 0.001)


async def test_reintento_devuelve_lo_invalido_y_explica_el_error(deps_with, budget):
    bad = '{"domains": ["Legal"]}'
    deps = deps_with([text(bad), text('{"domains": ["HR"]}')])
    await route("q", deps, budget)
    first, second = deps.llm.calls
    assert second["messages"][:2] == [*first["messages"], {"role": "assistant", "content": bad}]
    correction = second["messages"][2]
    assert correction["role"] == "user"
    assert "Legal" in correction["content"] and '{"domains": [...]}' in correction["content"]
    assert all(f'"{domain}"' in correction["content"] for domain in DOMAINS)
    # Sin una lista completa de ejemplo, que el modelo podría copiar tal cual.
    assert json.dumps({"domains": list(DOMAINS)}) not in correction["content"]
    assert second["json_schema"] == first["json_schema"]
    assert budget.steps == 2


async def test_reintento_no_reenvia_texto_en_blanco(deps_with, budget):
    deps = deps_with([text("  \n"), text('{"domains": []}')])
    await route("q", deps, budget)
    assert [m["role"] for m in deps.llm.calls[1]["messages"]] == ["user", "user"]


@pytest.mark.parametrize("error", [FatalLLMError("clave inválida"), TransientLLMError("529")])
async def test_error_del_llm_se_propaga(error, deps_with, budget):
    deps = deps_with([error], api_max_retries=0)
    with pytest.raises(type(error)):
        await route("q", deps, budget)


async def test_sin_presupuesto_no_reintenta(deps_with):
    budget = Budget(Limits(max_steps=1, max_cost_usd=0.02, max_seconds=60.0))
    deps = deps_with([text("HR"), text('{"domains": ["HR"]}')])
    with pytest.raises(BudgetExceeded):
        await route("q", deps, budget)
    assert len(deps.llm.calls) == 1
