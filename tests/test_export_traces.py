"""Export de trazas: espera, trazas incompletas, orden estable y privacidad. Sin red."""

import copy
import dataclasses
import json

import httpx
import pytest
from langfuse.api.core import ApiError

from desk.tracing import Mask
from scripts import export_traces
from scripts.export_traces import ExportError, build, main, wait_for

TRACE = "a" * 32


def observation(id, parent, type="SPAN", *, at=0, root=False, **fields):
    return {
        "id": id, "parentObservationId": parent, "type": type, "name": id, "isRootObservation": root,
        "startTime": f"2026-12-31T10:00:0{at}.000Z", "endTime": "2026-12-31T10:00:09.000Z", "level": "DEFAULT",
        "metadata": {"scope.attributes.public_key": "pk-lf-de-prueba", "resourceAttributes.service.name": "x"},
        "projectId": "p", "createdAt": "2026-12-31T10:01:00.000Z", "sessionId": "hilo", "tags": ["parallel", "graph"],
        **fields,
    }


@pytest.fixture
def full():
    return [
        observation("llm", "router", "GENERATION", at=2, input='[{"role": "user"}]', output="[no es json"),
        observation("router", "consulta", at=1),
        observation("consulta", "inventado", "AGENT", root=True, metadata={"steps": 1, "stop_reason": "respuesta"}),
    ]


def reader(*readings):
    """Lo que Langfuse va mostrando; la última lectura se repite."""
    left = list(readings)
    return lambda _id: left.pop(0) if len(left) > 1 else left[0]


def test_espera_hasta_que_este_completa(full):
    slept = []
    read = reader([], full[1:2], full[1:], full, full)
    assert wait_for(read, TRACE, 60, slept.append) == full
    assert len(slept) == 4


@pytest.mark.parametrize("keep,message", [
    ([], "no existe"), ([0, 1], "faltan observaciones"), ([0, 2], "faltan observaciones"), ([1, 2], "0 de 1"),
])
def test_incompleta_se_dice_y_la_espera_tiene_tope(keep, message, full):
    slept = []
    with pytest.raises(ExportError, match=message):
        wait_for(reader([full[i] for i in keep]), TRACE, 9, slept.append)
    assert len(slept) == 4


def test_una_llamada_fallida_no_cuenta_como_paso(full):
    full[0]["level"] = "ERROR"
    with pytest.raises(ExportError, match="0 de 1"):
        wait_for(reader(full), TRACE, 0, lambda _s: None)


def test_una_consulta_que_empezo_sin_claves_descuenta_esos_pasos(full):
    full[2]["name"], full[2]["metadata"] = "reanudar", {"steps": 3, "untraced_steps": 2}
    assert wait_for(reader(full), TRACE, 0, lambda _s: None) == full
    del full[2]["metadata"]["untraced_steps"]  # empezó con claves: la primera parte todavía no llegó
    with pytest.raises(ExportError, match="1 de 3"):
        wait_for(reader(full), TRACE, 0, lambda _s: None)


def test_salida_ordenada_y_estable(full):
    trace = build(TRACE, full, Mask())
    assert trace == build(TRACE, copy.deepcopy(full)[::-1], Mask())
    assert [o["id"] for o in trace["observations"]] == ["consulta", "router", "llm"]
    root, _, llm = trace["observations"]
    assert root["parentObservationId"] is None and llm["parentObservationId"] == "router"
    assert (llm["input"], llm["output"], llm["metadata"]) == ([{"role": "user"}], "[no es json", {})
    assert trace["tags"] == ["graph", "parallel"] and trace["sessionId"] == "hilo"
    assert "createdAt" not in root and "projectId" not in root


def test_los_emails_de_demo_se_tapan_y_otro_frena_el_export(full):
    full[0]["output"] = "Hola Ana@nubbix.com, de bruno@nubbix.com"
    assert build(TRACE, full, Mask())["observations"][2]["output"] == "Hola [email], de [email]"
    # Pegado a un salto de línea, también adentro de un JSON guardado como texto.
    full[0]["output"] = "Hola\nana@nubbix.com"
    full[0]["input"] = json.dumps([{"content": json.dumps({"texto": "Hola\nbruno@nubbix.com"})}])
    build(TRACE, full, Mask())
    full[1]["metadata"] = {"nota": {"x": ["carla@otra.com"]}}
    with pytest.raises(ExportError, match="email"):
        build(TRACE, full, Mask())


@pytest.fixture
def run(monkeypatch, settings, tmp_path, capsys):
    def go(read, *extra, keys=True):
        secret = "sk-lf-de-prueba" if keys else None
        ready = dataclasses.replace(settings, langfuse_public_key="pk-lf-de-prueba", langfuse_secret_key=secret)
        monkeypatch.setattr(export_traces, "load_settings", lambda: ready)
        monkeypatch.setattr(export_traces, "Langfuse", lambda **_: None)
        monkeypatch.setattr(export_traces, "read_trace", lambda _client, trace_id: read(trace_id))
        monkeypatch.setattr(export_traces, "_POLL_S", 0.001)
        code = main(["--trace-id", TRACE, *extra, "--out", str(tmp_path / "salida"), "--wait", "0"])
        return code, sorted((tmp_path / "salida").glob("*")), capsys.readouterr().err

    return go


def test_escribe_un_archivo_por_traza_y_sigue_si_una_falla(run, full):
    full[0]["output"] = "sk-lf-de-prueba"
    code, files, err = run(lambda t: full if t == TRACE else [], "--trace-id", "b" * 32)
    assert code == 1 and "b" * 32 in err and "no existe" in err
    [file] = files
    assert file.name == f"{TRACE}.json"
    raw = file.read_text(encoding="utf-8")
    assert json.loads(raw)["traceId"] == TRACE and "de-prueba" not in raw


def test_no_escribe_una_traza_con_otro_email(run, full):
    full[0]["output"] = "carla@otra.com"
    code, files, err = run(lambda _t: full)
    assert (code, files) == (1, []) and "carla" not in err


def test_avisa_si_quedo_en_pausa(run, full):
    full[2]["metadata"]["stop_reason"] = "pendiente_confirmacion"
    code, files, err = run(lambda _t: full)
    assert code == 0 and len(files) == 1 and "en pausa" in err


@pytest.mark.parametrize("error,message", [
    (ApiError(status_code=401, body="detalle"), "HTTP 401"), (httpx.ConnectError("x"), "ConnectError"),
])
def test_langfuse_no_responde(error, message, run):
    def read(_trace_id):
        raise error

    code, files, err = run(read)
    assert (code, files) == (1, []) and message in err and len(err.splitlines()) == 1


def test_sin_claves_o_con_un_id_mal_escrito(run, full):
    assert run(lambda _t: full, keys=False)[0] == 2
    with pytest.raises(SystemExit):
        run(lambda _t: full, "--trace-id", "../otro")
