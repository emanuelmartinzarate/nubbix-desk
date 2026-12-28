import pytest

from desk.prompts import PromptNotFoundError, load_prompt, render


def test_carga_por_version_y_no_por_nombre_de_archivo(tmp_path):
    (tmp_path / "cualquiera.yaml").write_text(
        "id: router\nversion: router_v1\ndescription: d\nsystem: Sos el router.\n", encoding="utf-8"
    )
    p = load_prompt("router_v1", tmp_path)
    assert (p.id, p.system, p.user_template) == ("router", "Sos el router.", "")


def test_version_inexistente_lista_las_disponibles(tmp_path):
    (tmp_path / "a.yaml").write_text("id: a\nversion: 1\ndescription: d\nsystem: s\n", encoding="utf-8")
    with pytest.raises(PromptNotFoundError, match="disponibles: 1"):
        load_prompt("2", tmp_path)


def test_render_no_rompe_con_llaves():
    assert render("P: {pregunta} {otra}", pregunta="¿{x}?") == "P: ¿{x}? {otra}"
