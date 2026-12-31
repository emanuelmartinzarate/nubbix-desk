"""El juez con un cliente falso: qué se le manda, cómo se lee y qué pasa cuando falla."""

import json
from types import SimpleNamespace

import httpx2
import openai
import pytest

from desk.config import ConfigError
from evals.judge import JudgeError, judge_answer, make_judge_client

CLEAN = {"missing": [], "contradictions": [], "unsupported": []}


class FakeOpenAI:
    """Contesta lo guionado: un dict sale como JSON, un texto tal cual y una excepción se lanza."""

    def __init__(self, *replies, status="completed"):
        self.replies, self.status, self.calls = list(replies), status, []
        self.responses = self

    async def create(self, **request):
        self.calls.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(
            status=self.status, output_text=reply if isinstance(reply, str) else json.dumps(reply),
            usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0),
        )


async def ask(client, settings):
    return await judge_answer("¿Cuántos días?", "10 días.", "Son 10 días.", settings, client=client)


async def test_veredicto_correcto_y_su_costo(settings):
    verdict, cost = await ask(FakeOpenAI(CLEAN), settings)
    assert verdict.correct and cost == pytest.approx(0.10)


@pytest.mark.parametrize(("field", "correct"), [
    ("missing", False), ("contradictions", False), ("unsupported", True),
])
async def test_solo_lo_que_falta_o_contradice_lo_hace_incorrecto(field, correct, settings):
    verdict, _ = await ask(FakeOpenAI({**CLEAN, field: ["algo", " "]}), settings)
    assert verdict.correct is correct
    assert getattr(verdict, field) == ["algo"]


async def test_lo_que_recibe_el_juez(settings):
    client = FakeOpenAI(CLEAN)
    await ask(client, settings)
    [request] = client.calls
    assert request["model"] == "gpt-6-luna" and request["text"]["format"]["strict"] is True
    # Solo estos tres datos: nada dice qué sistema contestó.
    assert json.loads(request["input"]) == {
        "consulta": "¿Cuántos días?", "respuesta_esperada": "10 días.", "respuesta": "Son 10 días.",
    }


@pytest.mark.parametrize("invalid", [
    "no es json", "", "[]", {"missing": []}, {**CLEAN, "missing": "x"}, {**CLEAN, "missing": [1]},
])
async def test_una_salida_invalida_se_reintenta_una_vez(invalid, settings):
    client = FakeOpenAI(invalid, CLEAN)
    verdict, cost = await ask(client, settings)
    assert verdict.correct and len(client.calls) == 2 and cost == pytest.approx(0.20)


async def test_dos_salidas_invalidas_son_un_error_que_tambien_cuesta(settings):
    client = FakeOpenAI("x", "y")
    with pytest.raises(JudgeError, match="no es JSON") as error:
        await ask(client, settings)
    assert len(client.calls) == 2 and error.value.cost_usd == pytest.approx(0.20)


async def test_una_respuesta_cortada_no_es_un_veredicto(settings):
    with pytest.raises(JudgeError, match="incomplete"):
        await ask(FakeOpenAI(CLEAN, CLEAN, status="incomplete"), settings)


async def test_si_falla_la_llamada_no_se_pierde_lo_gastado(settings):
    with pytest.raises(JudgeError, match="RuntimeError") as error:
        await ask(FakeOpenAI("x", RuntimeError("caído")), settings)
    assert error.value.cost_usd == pytest.approx(0.10)


async def test_el_error_del_proveedor_no_arrastra_su_mensaje(settings):
    """El de una clave inválida trae los últimos caracteres de la clave."""
    response = httpx2.Response(401, request=httpx2.Request("POST", "https://api.openai.com/v1/responses"))
    denied = openai.AuthenticationError("Incorrect API key: sk-proj-****R8", response=response, body=None)
    with pytest.raises(JudgeError) as error:
        await ask(FakeOpenAI(denied), settings)
    assert str(error.value) == "falló la llamada al juez: AuthenticationError (HTTP 401)"


def test_sin_clave_se_avisa(settings):
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        make_judge_client(settings)
