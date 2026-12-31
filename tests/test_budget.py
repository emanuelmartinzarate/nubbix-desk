import json

import pytest

from desk.budget import Budget, BudgetExceeded, Limits


@pytest.mark.parametrize(
    "budget, reason",
    [
        (Budget(Limits(2, 1.0, 60), steps=2), "max_pasos"),
        (Budget(Limits(2, 1.0, 60), cost_usd=1.0), "max_costo"),
        (Budget(Limits(2, 1.0, 60), elapsed_s=60), "max_tiempo"),
        # Con varios límites agotados manda el orden: pasos, costo, tiempo.
        (Budget(Limits(2, 1.0, 60), steps=2, cost_usd=2.0, elapsed_s=90), "max_pasos"),
        (Budget(Limits(2, 1.0, 60), cost_usd=2.0, elapsed_s=90), "max_costo"),
    ],
)
def test_check_corta_al_llegar_al_limite(budget, reason):
    with pytest.raises(BudgetExceeded) as e:
        budget.check()
    assert e.value.reason == reason


def test_check_no_corta_por_debajo_del_limite():
    Budget(Limits(2, 1.0, 60), steps=1, cost_usd=0.99, elapsed_s=59.9).check()


def test_add_acumula_y_un_intento_fallido_no_suma_paso():
    b = Budget(Limits(12, 0.02, 60))
    b.add(0.001, 1.5)
    b.add(0.0, 2.0, steps=0)
    assert (b.steps, b.cost_usd, b.elapsed_s, b.remaining_s) == (1, 0.001, 3.5, 56.5)


def test_split_reserva_el_merge():
    b = Budget(Limits(12, 0.02, 60), steps=1, cost_usd=0.002, elapsed_s=2)
    assert b.split(2) == Limits(5, pytest.approx(0.006), 48)  # (12-1-1)//2 pasos; 0.018/3 USD; 58-10 s
    assert b.split(3).max_steps == 3


def test_split_en_secuencia_reparte_el_tiempo():
    b = Budget(Limits(12, 0.02, 60), steps=1, cost_usd=0.002, elapsed_s=2)
    assert b.split(2, parallel=False) == Limits(5, pytest.approx(0.006), 24)  # (58-10)/2 s


@pytest.mark.parametrize("parallel, seconds", [(True, 6), (False, 3)])
def test_split_con_poco_tiempo_el_merge_no_se_lleva_mas_que_una_rama(parallel, seconds):
    assert Budget(Limits(12, 0.02, 9)).split(2, parallel=parallel).max_seconds == pytest.approx(seconds)


def test_remaining_es_todo_lo_que_queda():
    b = Budget(Limits(12, 0.02, 60), steps=1, cost_usd=0.002, elapsed_s=2)
    assert b.remaining() == Limits(11, pytest.approx(0.018), 58)
    assert Budget(Limits(2, 0.01, 10), steps=3, cost_usd=0.02, elapsed_s=11).remaining() == Limits(0, 0.0, 0.0)


def test_split_de_un_presupuesto_agotado_no_da_negativos():
    b = Budget(Limits(2, 0.01, 10), steps=3, cost_usd=0.02, elapsed_s=11)
    assert b.split(2) == Limits(0, 0.0, 0.0)


def test_ida_y_vuelta_por_json():
    b = Budget(Limits(12, 0.02, 60), steps=3, cost_usd=0.004, elapsed_s=7.5)
    other = Budget.from_dict(json.loads(json.dumps(b.to_dict())))
    assert (other.limits, other.steps, other.cost_usd, other.elapsed_s) == (b.limits, 3, 0.004, 7.5)
