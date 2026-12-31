import dataclasses
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from desk import llm as llm_module
from desk.budget import Budget, BudgetExceeded, Limits
from desk.llm import AnthropicClient, FatalLLMError, ToolCall, TransientLLMError, call_llm
from tests.fakes import FakeLLM, no_sleep, text

HAIKU = "claude-haiku-5-5"
REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def budget(**used) -> Budget:
    return Budget(Limits(12, 0.02, 60), **used)


async def ask(client, b, settings, **kwargs):
    kwargs.setdefault("sleep", no_sleep)
    return await call_llm(client, b, settings, model="m", system="s", messages=[], **kwargs)


# --- AnthropicClient, con el SDK simulado ---


class FakeSDK:
    def __init__(self, outcome):
        self.outcome = outcome
        self.kwargs = None
        self.messages = self

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def message(*blocks, stop_reason="end_turn"):
    usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage)


def text_block(value):
    return SimpleNamespace(type="text", text=value)


def tool_block(id, name, input):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=input)


def status_error(cls, status, headers=None):
    return cls("falló", response=httpx.Response(status, request=REQUEST, headers=headers), body=None)


async def complete(sdk, **kwargs):
    kwargs = {"model": HAIKU, "system": "s", "messages": [], "max_tokens": 100, "timeout_s": 5.0, **kwargs}
    return await AnthropicClient(None, client=sdk).complete(**kwargs)


async def test_tool_use_se_convierte_en_tool_call():
    sdk = FakeSDK(message(text_block("busco"), tool_block("t1", "search_docs", {"query": "vpn"}), stop_reason="tool_use"))
    r = await complete(sdk)
    assert r.tool_calls == [ToolCall("t1", "search_docs", {"query": "vpn"})]
    assert r.text == "busco" and not r.truncated and r.model == HAIKU
    assert r.content == [
        {"type": "text", "text": "busco"},
        {"type": "tool_use", "id": "t1", "name": "search_docs", "input": {"query": "vpn"}},
    ]
    assert (r.input_tokens, r.output_tokens, r.cost_usd) == (1000, 200, pytest.approx(0.0002))


@pytest.mark.parametrize("model, thinking", [(HAIKU, "disabled"), ("claude-sonnet-5-5", "between_tools")])
async def test_parametros_enviados(model, thinking):
    sdk = FakeSDK(message(text_block("ok")))
    await complete(sdk, model=model)
    assert sdk.kwargs["model"] == model
    assert sdk.kwargs["thinking"] == {"type": thinking} and sdk.kwargs["output_config"] == {"effort": "low"}
    assert sdk.kwargs["timeout"] == 5.0 and sdk.kwargs["max_tokens"] == 100
    assert not {"temperature", "top_p", "top_k", "tools"} & sdk.kwargs.keys()


async def test_los_bloques_de_thinking_se_reenvian_sin_cambios():
    # Con between_tools, Sonnet puede devolver notas entre herramientas como bloques thinking.
    sdk = FakeSDK(message(
        SimpleNamespace(type="thinking", thinking="", signature="firma"),
        SimpleNamespace(type="redacted_thinking", data="cifrado"),
        tool_block("t1", "search_docs", {}),
        stop_reason="tool_use",
    ))
    r = await complete(sdk, model="claude-sonnet-5-5")
    assert r.text == ""
    assert r.content[:2] == [
        {"type": "thinking", "thinking": "", "signature": "firma"},
        {"type": "redacted_thinking", "data": "cifrado"},
    ]


async def test_tools_y_json_schema_se_envian():
    sdk = FakeSDK(message(text_block("{}")))
    tools = [{"name": "search_docs", "input_schema": {"type": "object"}}]
    await complete(sdk, tools=tools, json_schema={"type": "object"})
    assert sdk.kwargs["tools"] == tools
    assert sdk.kwargs["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}


@pytest.mark.parametrize("stop_reason", ["max_tokens", "model_context_window_exceeded"])
async def test_respuesta_cortada_da_truncated(stop_reason):
    r = await complete(FakeSDK(message(text_block("a medi"), stop_reason=stop_reason)))
    assert r.truncated


@pytest.mark.parametrize(
    "error",
    [
        status_error(anthropic.APIStatusError, 408),
        status_error(anthropic.ConflictError, 409),
        status_error(anthropic.BadRequestError, 400, {"x-should-retry": "true"}),
        status_error(anthropic.RateLimitError, 429),
        status_error(anthropic.InternalServerError, 500),
        status_error(anthropic.APIStatusError, 529),
        anthropic.APITimeoutError(request=REQUEST),
        anthropic.APIConnectionError(request=REQUEST),
    ],
)
async def test_errores_transitorios(error):
    with pytest.raises(TransientLLMError):
        await complete(FakeSDK(error))


@pytest.mark.parametrize(
    "outcome",
    [
        status_error(anthropic.AuthenticationError, 401),
        status_error(anthropic.BadRequestError, 400),
        status_error(anthropic.RateLimitError, 429, {"x-should-retry": "false"}),
    ],
)
async def test_errores_fatales(outcome):
    with pytest.raises(FatalLLMError):
        await complete(FakeSDK(outcome))


@pytest.mark.parametrize("value, seconds", [
    ("7", 7.0), ("0.5", 0.5), ("0", None), ("-3", None), ("nan", None), ("pronto", None), (None, None),
])
async def test_lee_retry_after(value, seconds):
    error = status_error(anthropic.RateLimitError, 429, {"retry-after": value} if value else None)
    with pytest.raises(TransientLLMError) as e:
        await complete(FakeSDK(error))
    assert e.value.retry_after_s == seconds


async def test_un_rechazo_del_modelo_trae_su_consumo():
    r = await complete(FakeSDK(message(stop_reason="refusal")))
    assert r.refused and (r.input_tokens, r.output_tokens, r.cost_usd) == (1000, 200, pytest.approx(0.0002))


async def test_modelo_sin_precio_no_llama():
    sdk = FakeSDK(message(text_block("ok")))
    with pytest.raises(FatalLLMError, match="pricing.yaml"):
        await complete(sdk, model="claude-inexistente")
    assert sdk.kwargs is None


async def test_modelo_sin_configuracion_no_llama(monkeypatch):
    prices = {"input_usd_per_mtok": 1.0, "output_usd_per_mtok": 1.0}
    monkeypatch.setattr(llm_module, "load_pricing_table", lambda: {"claude-nuevo": prices})
    sdk = FakeSDK(message(text_block("ok")))
    with pytest.raises(FatalLLMError, match="sin configuración.*claude-nuevo"):
        await complete(sdk, model="claude-nuevo")
    assert sdk.kwargs is None


def test_sin_api_key_falla_con_mensaje_claro():
    with pytest.raises(FatalLLMError, match="ANTHROPIC_API_KEY"):
        AnthropicClient(None)


def test_el_sdk_no_reintenta_por_su_cuenta():
    assert AnthropicClient("clave-falsa")._client.max_retries == 0


# --- call_llm ---


async def test_transitorio_reintenta_y_cuenta_un_paso(settings):
    llm = FakeLLM([TransientLLMError("429"), text("ok", cost_usd=0.001)])
    b = budget()
    assert (await ask(llm, b, settings)).text == "ok"
    assert b.steps == 1 and b.cost_usd == 0.001 and len(llm.calls) == 2


async def test_sin_presupuesto_no_llama(settings):
    llm = FakeLLM([text("ok")])
    with pytest.raises(BudgetExceeded):
        await ask(llm, Budget(Limits(1, 1, 60), steps=1), settings)
    assert llm.calls == []


async def test_pasa_el_pedido_completo_al_cliente(settings):
    llm = FakeLLM([text("ok")])
    await call_llm(llm, budget(), settings, model="m", system="s", messages=[{"role": "user", "content": "hola"}],
                   tools=[{"name": "t"}], json_schema={"type": "object"})
    assert llm.calls == [{
        "model": "m", "system": "s", "messages": [{"role": "user", "content": "hola"}], "tools": [{"name": "t"}],
        "json_schema": {"type": "object"}, "max_tokens": 800, "timeout_s": 30.0,
    }]


async def test_el_timeout_no_supera_el_tiempo_restante(settings):
    llm = FakeLLM([text("ok")])
    await ask(llm, budget(elapsed_s=50), settings)
    assert llm.calls[0]["timeout_s"] == pytest.approx(10)


@pytest.mark.parametrize("retries", [0, 2])
async def test_reintentos_agotados_relanza_y_no_suma_paso(settings, retries):
    settings = dataclasses.replace(settings, api_max_retries=retries)
    llm = FakeLLM([TransientLLMError("429")] * (retries + 1))
    b = budget()
    delays = []

    async def sleep(delay):
        delays.append(delay)

    with pytest.raises(TransientLLMError):
        await ask(llm, b, settings, sleep=sleep)
    assert len(llm.calls) == retries + 1 and len(delays) == retries
    assert all(2**i <= d <= 2**i + 1 for i, d in enumerate(delays))  # backoff exponencial con jitter
    assert b.steps == 0 and b.elapsed_s >= sum(delays)  # la espera cuenta como tiempo


async def test_sin_tiempo_entre_reintentos_corta_sin_dormir_de_mas(settings):
    llm = FakeLLM([TransientLLMError("429"), text("ok")])
    b = budget(elapsed_s=59.5)
    delays = []

    async def sleep(delay):
        delays.append(delay)

    with pytest.raises(BudgetExceeded) as e:
        await ask(llm, b, settings, sleep=sleep)
    assert e.value.reason == "max_tiempo" and len(llm.calls) == 1
    assert delays == [pytest.approx(0.5, abs=0.1)]
    assert b.elapsed_s == pytest.approx(60) and b.steps == 0


async def test_el_tiempo_de_cada_intento_se_cobra(settings, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(llm_module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    class Slow(FakeLLM):
        async def complete(self, **request):
            now[0] += 3
            return await super().complete(**request)

    b = budget()
    await ask(Slow([TransientLLMError("503"), text("ok")]), b, settings)
    assert 7.0 <= b.elapsed_s <= 8.0  # dos intentos de 3 s más la espera de 1 a 2 s


async def test_un_rechazo_del_modelo_corta_y_se_cobra(settings):
    llm, b = FakeLLM([dataclasses.replace(text("", cost_usd=0.001), refused=True), text("ok")]), budget()
    with pytest.raises(FatalLLMError, match="refusal"):
        await ask(llm, b, settings)
    assert (b.steps, b.cost_usd, len(llm.calls)) == (1, 0.001, 1)


async def test_espera_lo_que_pide_retry_after(settings):
    llm, b, delays = FakeLLM([TransientLLMError("429", retry_after_s=20), text("ok")]), budget(), []

    async def sleep(delay):
        delays.append(delay)

    assert (await ask(llm, b, settings, sleep=sleep)).text == "ok"
    assert delays == [20] and b.elapsed_s >= 20


async def test_si_retry_after_no_entra_en_el_tiempo_es_una_falla_del_proveedor(settings):
    """Corta sin esperar, y no dice que se agotó el tiempo: quedaba."""
    llm, b, delays = FakeLLM([TransientLLMError("429", retry_after_s=20), text("ok")]), budget(elapsed_s=45), []

    async def sleep(delay):
        delays.append(delay)

    with pytest.raises(TransientLLMError, match="429"):
        await ask(llm, b, settings, sleep=sleep)
    assert (len(llm.calls), delays) == (1, [])
    assert b.elapsed_s == pytest.approx(45, abs=0.5)  # lo que no se esperó no se cobra


async def test_error_fatal_no_reintenta_y_cobra_el_tiempo(settings, monkeypatch):
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(llm_module, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    llm = FakeLLM([FatalLLMError("401")])
    b = budget()
    with pytest.raises(FatalLLMError):
        await ask(llm, b, settings)
    assert len(llm.calls) == 1 and (b.steps, b.elapsed_s) == (0, 2.0)
