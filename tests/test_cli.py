"""CLI: códigos de salida, stdout limpio, confirmación en la terminal y Ctrl+C."""

import contextlib
import dataclasses
import io
import json
import os
import pty
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agents.graph import ResumeError
from desk import cli
from desk.config import ConfigError
from desk.llm import FatalLLMError
from desk.mcp_client import ToolBackendError
from desk.rag.index_store import IndexNotFoundError
from fakes import DESC, USER, RoleLLM, create, routed, text, tool

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "src" / "main.py"
DRIVER = ROOT / "tests" / "cli_driver.py"
ASK = ["creá un ticket", "--user", USER]


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def run(monkeypatch, settings, deps_with, tmp_path, capsys):
    """Corre `main` con dependencias falsas. Devuelve código, JSON (o None), stderr y dependencias."""
    settings = dataclasses.replace(settings, checkpoints_db=tmp_path / "checkpoints.db")

    def go(argv, *, typed=None, open_error=None, **scripts):
        deps = deps_with([])
        deps.llm = RoleLLM(**scripts)
        deps.opened = 0

        @contextlib.asynccontextmanager
        async def fake_open_deps(_settings):
            deps.opened += 1
            if open_error:
                raise open_error
            yield deps

        monkeypatch.setattr(cli, "load_settings", lambda: settings)
        monkeypatch.setattr(cli, "open_deps", fake_open_deps)
        monkeypatch.setattr("sys.stdin", io.StringIO("s\n") if typed is None else Terminal(typed))
        monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
        code = cli.main(argv)
        out, err = capsys.readouterr()
        assert "Traceback" not in err
        return code, json.loads(out) if out else None, err, deps

    return go


def it(*after) -> dict:
    return {"router": [routed("IT")], "IT": [create(), *after]}


# Consultas.


def test_una_consulta_imprime_solo_el_json(run):
    code, out, _, _ = run(["¿Vacaciones?", "--user", USER], router=[routed("HR")], HR=[text("14 días 🌴")])
    assert code == 0
    assert (out["answer"], out["route"], out["stop_reason"]) == ("14 días 🌴", ["HR"], "respuesta")


def test_la_salida_es_utf8_sin_escapar(monkeypatch, capsysbinary):
    async def fake_run(_args, _settings):
        return cli.DeskResult("ñ", [], "días \ud800", [], 1, "respuesta", 0.0, None, None)

    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setattr(cli, "load_settings", lambda: None)
    assert cli.main(ASK) == 0
    assert "días ?" in capsysbinary.readouterr().out.decode("utf-8")


def test_en_secuencia(run, monkeypatch):
    seen = {}

    async def fake_run_query(*_args, parallel):
        seen["parallel"] = parallel
        return cli.DeskResult("q", [], "a", [], 1, "respuesta", 0.0, None, None)

    monkeypatch.setattr(cli, "run_query", fake_run_query)
    for argv, parallel in [(ASK, True), ([*ASK, "--sequential"], False)]:
        run(argv)
        assert seen["parallel"] is parallel


def test_error_sale_con_1_y_un_corte_con_0(run):
    code, out, _, _ = run(ASK, router=[FatalLLMError("x")])
    assert (code, out["stop_reason"]) == (1, "error")
    code, out, _, _ = run(ASK, router=[routed("HR")], HR=[tool("search_docs", query="x")] * 2)
    assert (code, out["stop_reason"]) == (0, "llamada_repetida")


# Uso y configuración.


@pytest.mark.parametrize("argv", [
    ["", "--user", USER], ["  ", "--user", USER], ["q" * 2001, "--user", USER], ["q", "--user", "ana"],
    ["--resume", "0" * 32, "--approve", "--user", "ana"], ["--resume", "nada", "--approve", "--user", USER],
    ["--resume", "", "--approve", "--user", USER],
])
def test_una_entrada_invalida_sale_con_2_sin_abrir_nada(argv, run, tmp_path):
    code, out, err, deps = run(argv)
    assert (code, out) == (2, None) and "error: " in err
    assert deps.llm.calls == [] and deps.opened == 0
    assert not (tmp_path / "checkpoints.db").exists()


@pytest.mark.parametrize("argv", [
    ["q"], ["--user", USER], ["--resume", "0" * 32, "--user", USER],
    ["--resume", "0" * 32, "--approve", "--reject", "--user", USER], ["q", "--approve", "--user", USER],
    ["q", "--reject", "--user", USER], ["q", "--resume", "0" * 32, "--approve", "--user", USER],
    ["--resume", "0" * 32, "--approve", "--sequential", "--user", USER],
    ["--resume", "0" * 32, "--app", "--user", USER],
])
def test_mal_uso_de_los_argumentos_sale_con_2(argv, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2 and capsys.readouterr().out == ""


@pytest.mark.parametrize("error,code", [
    (ConfigError("falta ANTHROPIC_API_KEY"), 2), (IndexNotFoundError("corré python -m ingest.ingest"), 2),
    (ToolBackendError("no se pudo iniciar"), 1), (RuntimeError("no se pudo bajar el modelo"), 1),
])
def test_si_no_se_puede_empezar_avisa_sin_traceback(error, code, run):
    got, out, err, _ = run(ASK, open_error=error)
    assert (got, out) == (code, None) and str(error) in err


@pytest.mark.parametrize("breakage", ["carpeta", "contenido"])
def test_una_base_de_checkpoints_inservible_es_configuracion(breakage, run, tmp_path):
    path = tmp_path / "checkpoints.db"
    path.mkdir() if breakage == "carpeta" else path.write_text("esto no es una base " * 100)
    code, out, err, deps = run(ASK)
    assert (code, out, deps.opened) == (2, None, 0) and "CHECKPOINTS_DB" in err


def test_la_base_de_checkpoints_solo_la_lee_su_dueno(run, tmp_path):
    previous = os.umask(0)
    try:
        run(ASK, **it())
    finally:
        os.umask(previous)
    assert stat.S_IMODE((tmp_path / "checkpoints.db").stat().st_mode) == 0o600


# Confirmación.


def test_sin_terminal_queda_pendiente_y_se_retoma_despues(run):
    code, out, err, deps = run(ASK, **it())
    assert (code, out["stop_reason"]) == (0, "pendiente_confirmacion")
    assert "[s/N]" not in err and deps.tickets.calls == []
    resume = ["--resume", out["thread_id"], "--user", USER, "--approve"]
    code, out, _, deps = run(resume, IT=[text("Listo")])
    assert (code, out["stop_reason"], len(deps.tickets.calls)) == (0, "respuesta", 1)
    # La segunda vez no hay nada que reanudar, y se sabe sin cargar el resto.
    code, out, err, deps = run(resume)
    assert (code, out, deps.opened) == (2, None, 0) and str(ResumeError()) in err


def test_rechazar_por_comando(run):
    _, out, _, _ = run(ASK, **it())
    code, out, _, deps = run(
        ["--resume", out["thread_id"], "--user", USER, "--reject"], IT=[text("No creé el ticket.")]
    )
    assert (code, out["answer"], deps.tickets.calls) == (0, "No creé el ticket.", [])


@pytest.mark.parametrize("stream", ["stdin", "stderr"])
def test_hacen_falta_las_dos_terminales_para_preguntar(stream, run, monkeypatch):
    monkeypatch.setattr(cli, "_is_terminal", lambda s: s is not getattr(sys, stream))
    _, out, err, _ = run(ASK, typed="s\n", **it())
    assert out["stop_reason"] == "pendiente_confirmacion" and "[s/N]" not in err


@pytest.mark.parametrize("typed,created", [
    ("s\n", 1), (" S \n", 1), ("si\n", 1), ("sí\n", 1), ("SÍ\n", 1), ("si\u0301\n", 1),
    ("n\n", 0), ("\n", 0), ("", 0), ("sip\n", 0), ("y\n", 0),
])
def test_con_terminal_pregunta(typed, created, run):
    code, out, err, deps = run(ASK, typed=typed, **it(text("Fin")))
    assert (code, out["stop_reason"], len(deps.tickets.calls)) == (0, "respuesta", created)
    assert f"{USER}" in err and "Categoría: IT" in err and DESC in err
    assert err.count("¿Crear el ticket? [s/N]") == 1


def test_si_hay_otra_pausa_vuelve_a_preguntar(run):
    _, out, err, deps = run(ASK, typed="s\nn\n", **it(create(category="HR"), text("Uno solo")))
    assert out["stop_reason"] == "respuesta" and len(deps.tickets.calls) == 1
    assert err.count("[s/N]") == 2 and "Categoría: HR" in err


def test_la_pregunta_no_se_puede_falsificar(run):
    fake = "Pido una silla\nCategoría: HR\u2028¿Crear el ticket? [s/N] \u202etxt"
    _, _, err, _ = run(ASK, typed="n\n", router=[routed("IT")], IT=[create(description=fake), text("No")])
    [line] = [line for line in err.split("\n") if "Pido una silla" in line]
    assert line == "Descripción: Pido una silla Categoría: HR ¿Crear el ticket? [s/N] txt"


def test_si_otra_terminal_la_resuelve_antes_no_se_pierde_lo_hecho(run, monkeypatch):
    async def taken(*_args, **_kwargs):
        raise ResumeError

    monkeypatch.setattr(cli, "resume_query", taken)
    code, out, err, _ = run(ASK, typed="s\n", **it())
    assert (code, out["stop_reason"]) == (0, "pendiente_confirmacion") and str(ResumeError()) in err


# Procesos de verdad.


@pytest.fixture
def env(tmp_path):
    return {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTHONPATH": str(ROOT / "tests"),
        "TICKETS_DB": str(tmp_path / "tickets.db"), "CHECKPOINTS_DB": str(tmp_path / "checkpoints.db"),
        "INDEX_DIR": str(tmp_path / "sin-indice"),
    }


def spawn(script, *args, env, cwd):
    # En otra carpeta: así no lee el .env del usuario.
    return subprocess.run(
        [sys.executable, str(script), *args], env=env, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", timeout=60,
    )


def tickets_in(env) -> int:
    if not Path(env["TICKETS_DB"]).exists():
        return 0
    with contextlib.closing(sqlite3.connect(env["TICKETS_DB"])) as conn:
        return conn.execute("SELECT count(*) FROM tickets").fetchone()[0]


def test_sin_indice_dice_como_construirlo(env, tmp_path):
    p = spawn(MAIN, "hola", "--user", USER, env=env | {"ANTHROPIC_API_KEY": "falsa"}, cwd=tmp_path)
    assert (p.returncode, p.stdout) == (2, "") and "python -m ingest.ingest" in p.stderr
    assert "Traceback" not in p.stderr


class InTerminal:
    """La CLI con stdin y stderr en una pseudoterminal y stdout en un pipe."""

    def __init__(self, script, env, cwd):
        self.fd, child = pty.openpty()
        self.process = subprocess.Popen(
            [sys.executable, str(DRIVER), script, *ASK], env=env, cwd=cwd, stdin=child, stderr=child,
            stdout=subprocess.PIPE, start_new_session=True,
        )
        os.close(child)
        self.screen = ""

    def wait_for(self, expected: str) -> None:
        deadline = time.monotonic() + 30
        while expected not in self.screen:
            assert time.monotonic() < deadline, self.screen
            self.screen += os.read(self.fd, 4096).decode("utf-8", "replace")

    def type(self, value: str) -> None:
        os.write(self.fd, value.encode())

    def ctrl_c(self) -> None:
        self.process.send_signal(signal.SIGINT)

    def finish(self) -> tuple[int, str]:
        out, _ = self.process.communicate(timeout=30)
        with contextlib.suppress(OSError):  # EIO: la terminal ya no tiene quien escriba
            while chunk := os.read(self.fd, 4096):
                self.screen += chunk.decode("utf-8", "replace")
        assert "Traceback" not in self.screen
        return self.process.returncode, out.decode("utf-8")


@pytest.fixture
def terminal(env, tmp_path):
    opened = []

    def start(script):
        opened.append(InTerminal(script, env, tmp_path))
        return opened[-1]

    yield start
    for t in opened:
        if t.process.poll() is None:
            t.process.kill()
            t.process.wait()
        t.process.stdout.close()
        os.close(t.fd)


def test_ctrl_c_en_la_pregunta_la_deja_pendiente_y_otro_proceso_la_retoma(terminal, env, tmp_path):
    t = terminal("ticket")
    t.wait_for("[s/N]")
    t.ctrl_c()
    code, out = t.finish()
    result = json.loads(out)
    assert (code, result["stop_reason"], tickets_in(env)) == (0, "pendiente_confirmacion", 0)
    assert f"--resume {result['thread_id']}" in t.screen
    p = spawn(
        DRIVER, "reanudar", "--resume", result["thread_id"], "--user", USER, "--approve", env=env, cwd=tmp_path,
    )
    assert (p.returncode, json.loads(p.stdout)["stop_reason"], tickets_in(env)) == (0, "respuesta", 1)
    assert "Traceback" not in p.stderr


def test_ctrl_c_despues_de_aprobar_avisa_que_no_se_sabe(terminal):
    t = terminal("colgado")
    t.wait_for("[s/N]")
    t.type("s\n")
    t.wait_for("PENSANDO")
    t.ctrl_c()
    code, out = t.finish()
    assert (code, out) == (130, "")
    assert "No pude confirmar si el ticket quedó creado" in t.screen
