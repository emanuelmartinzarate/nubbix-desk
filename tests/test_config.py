from pathlib import Path

import pytest

from desk.config import ConfigError, load_settings


def test_defaults_de_rag():
    s = load_settings(env_file=None)
    assert s.local_embedding_model == "intfloat/multilingual-e5-small" and s.headers_max_chars == 1200
    assert (s.top_k, s.rrf_k) == (5, 60)
    assert s.corpus_dir == Path("data/corpus") and s.index_dir == Path("data/index")


def test_defaults_de_agentes_y_limites():
    s = load_settings(env_file=None)
    assert s.router_model == s.specialist_model == "claude-haiku-5-5" and s.judge_model == "gpt-6-luna"
    assert (s.max_tokens, s.api_max_retries, s.request_timeout_s) == (800, 3, 30.0)
    assert (s.max_steps, s.max_cost_usd, s.max_seconds, s.max_query_chars) == (12, 0.02, 60.0, 2000)
    assert (s.eval_max_cost_usd, s.eval_concurrency) == (1.0, 4)
    assert s.tickets_db == Path("data/tickets.db") and s.checkpoints_db == Path("data/checkpoints.db")


def test_defaults_de_credenciales_y_langfuse():
    s = load_settings(env_file=None)
    assert s.anthropic_api_key is None and s.openai_api_key is None
    assert s.langfuse_public_key is None and s.langfuse_secret_key is None
    assert s.langfuse_host == "http://localhost:3000"


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("MAX_COST_USD", "0.5")
    monkeypatch.setenv("ROUTER_MODEL", "otro")
    monkeypatch.setenv("TICKETS_DB", "/tmp/t.db")
    monkeypatch.setenv("TOP_K", "3")
    s = load_settings(env_file=None)
    assert (s.max_cost_usd, s.router_model, s.tickets_db, s.top_k) == (0.5, "otro", Path("/tmp/t.db"), 3)


def test_el_merge_usa_el_modelo_de_los_especialistas_salvo_que_tenga_el_suyo(monkeypatch):
    monkeypatch.setenv("SPECIALIST_MODEL", "otro")
    assert load_settings(env_file=None).merge_model == "otro"
    monkeypatch.setenv("MERGE_MODEL", "propio")
    assert load_settings(env_file=None).merge_model == "propio"


def test_env_file_se_lee_sin_pisar_el_entorno(tmp_path, monkeypatch):
    # load_dotenv escribe en os.environ: setenv + delenv hace que monkeypatch lo restaure al salir.
    monkeypatch.setenv("MAX_STEPS", "")
    monkeypatch.delenv("MAX_STEPS")
    monkeypatch.setenv("TOP_K", "7")
    env = tmp_path / ".env"
    env.write_text("MAX_STEPS=4\nTOP_K=2\n", encoding="utf-8")
    s = load_settings(env_file=str(env))
    assert (s.max_steps, s.top_k) == (4, 7)


def test_invalid_number_raises_config_error(monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "muchos")
    with pytest.raises(ConfigError, match="MAX_STEPS"):
        load_settings(env_file=None)


def test_env_example_documenta_todos_los_campos_con_su_default():
    import dataclasses

    from dotenv import dotenv_values

    values = dotenv_values(".env.example")
    names = {f.name.upper() for f in dataclasses.fields(load_settings(env_file=None))}
    assert set(values) == names
    defaults = load_settings(env_file=None)
    for name in names:
        default = getattr(defaults, name.lower())
        raw = values[name]
        assert (raw == "") if default is None else (type(default)(raw) == default), name


@pytest.mark.parametrize(
    "name, value",
    [
        ("MAX_COST_USD", "nan"), ("MAX_COST_USD", "inf"), ("MAX_SECONDS", "-inf"), ("REQUEST_TIMEOUT_S", "0"),
        ("EVAL_MAX_COST_USD", "-0.5"), ("TOP_K", "-1"), ("TOP_K", "0"), ("RRF_K", "0"),
        ("HEADERS_MAX_CHARS", "0"), ("MAX_TOKENS", "0"), ("MAX_STEPS", "0"), ("MAX_QUERY_CHARS", "-1"),
        ("EVAL_CONCURRENCY", "0"), ("API_MAX_RETRIES", "-1"),
    ],
)
def test_numero_fuera_de_rango_raises_config_error(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        load_settings(env_file=None)


def test_cero_reintentos_es_valido(monkeypatch):
    monkeypatch.setenv("API_MAX_RETRIES", "0")
    assert load_settings(env_file=None).api_max_retries == 0
