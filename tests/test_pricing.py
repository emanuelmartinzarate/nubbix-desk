import pytest

from desk.pricing import PricingError, estimate_cost, load_pricing_table


def test_tabla_con_los_modelos_del_proyecto():
    assert set(load_pricing_table()) == {"claude-haiku-5-5", "claude-sonnet-5-5", "gpt-6-luna"}


def test_costo_por_tokens():
    assert estimate_cost("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)


def test_modelo_sin_precio():
    with pytest.raises(PricingError):
        estimate_cost("otro", 1, 1)
