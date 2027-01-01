"""CLI: códigos de salida, stdout limpio, confirmación en la terminal y Ctrl+C."""

import asyncio
import contextlib
import dataclasses
import io
import json
import os
import pty
import select
import shlex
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
from desk.result import UNCONFIRMED_TICKET
from cli_driver import CEILING_S, start
from fakes import DESC, TICKET, USER, RoleLLM, create, rewritten, routed, text, tool

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "src" / "main.py"
ASK = ["creá un ticket", "--user", USER]


@pytest.fixture(autouse=True)
def ctrl_c_works():
    """Un shell que lanza la suite con & deja SIGINT ignorado, y los procesos hijos lo heredan."""
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, previous)


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def run(monkeypatch, settings, deps_with, tmp_path, capsys):
    """Corre `main` con dependencias falsas. Devuelve código, JSON (o None), stderr y dependencias."""
    settings = dataclasses.replace(settings, checkpoints_db=tmp_path / "checkpoints.db")

    def go(argv, *, typed=None, open_error=None, close_error=None, **scripts):
        deps = deps_with([])
        deps.llm = RoleLLM(**scripts)
        deps.opened = 0

        @contextlib.asynccontextmanager
        async def fake_open_deps(_settings):
            deps.opened += 1
            if open_error:
                raise open_error
            yield deps
            if close_error:
                raise close_error

        monkeypatch.setattr(cli, "load_settings", lambda: settings)
        monkeypatch.setattr(cli, "open_deps", fake_open_deps)
        monkeypatch.setattr("sys.stdin", io.StringIO("s\n") if typed is None else Terminal(typed))
        monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
        code = cli.main(argv)
        out, err = capsys.readouterr()
        assert "Traceback" not in err
        return code, json.loads(out) if out else None, err, deps

    return go


def command_in(answer: str, decision: str) -> list[str]:
    """Los argumentos del comando que imprimió la pausa."""
    [line] = [line for line in answer.splitlines() if line.endswith(decision)]
    return shlex.split(line)[2:]


def it(*after) -> dict:
    return {"router": [routed("IT")], "IT": [create(), *after]}


# Consultas.


def test_una_consulta_imprime_solo_el_json(run):
    code, out, _, _ = run(["¿Vacaciones?", "--user", USER], router=[routed("HR")], HR=[text("14 días 🌴")])
    assert code == 0
    assert (out["answer"], out["route"], out["stop_reason"]) == ("14 días 🌴", ["HR"], "respuesta")


def test_la_salida_es_utf8_sin_escapar(monkeypatch, capsysbinary):
    async def fake_run(_args, _settings, progress):
        progress.result = cli.DeskResult("ñ", [], "días \ud800", [], 1, "respuesta", 0.0, None, None)
        progress.done = True

    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setattr(cli, "load_settings", lambda: None)
    assert cli.main(ASK) == 0
    assert "días ?" in capsysbinary.readouterr().out.decode("utf-8")


def test_en_secuencia(run, monkeypatch):
    seen = {}

    async def fake_run_query(*_args, parallel, **_kwargs):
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


def test_el_json_no_lleva_caracteres_que_alteren_la_pantalla(monkeypatch, capsys):
    answer = "a\u202eb\x9b2J\x7f\u2028c\u200bd \U000e0041 ñ 🌴"

    async def fake_run(_args, _settings, progress):
        progress.result, progress.done = cli.DeskResult("q", [], answer, [], 1, "respuesta", 0.0, None, None), True

    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setattr(cli, "load_settings", lambda: None)
    cli.main(ASK)
    out = capsys.readouterr().out
    assert json.loads(out)["answer"] == answer
    assert all(c.isprintable() or c == "\n" for c in out) and "ñ 🌴" in out


def test_continuar_una_conversacion(run):
    _, first, _, _ = run(["¿Vacaciones?", "--user", USER], router=[routed("HR")], HR=[text("14 días")])
    code, out, _, _ = run(
        ["¿Y con 6 años?", "--user", USER, "--continue", first["thread_id"]],
        rewrite=[rewritten("¿Cuántas vacaciones con 6 años?")], router=[routed("HR")], HR=[text("21 días")],
    )
    assert code == 0
    assert (out["query"], out["standalone_query"], out["answer"]) == (
        "¿Y con 6 años?", "¿Cuántas vacaciones con 6 años?", "21 días"
    )


def test_continuar_una_consulta_ajena_sale_con_2_sin_cargar_nada(run):
    _, first, _, _ = run(["¿Vacaciones?", "--user", USER], router=[routed("HR")], HR=[text("14 días")])
    code, out, err, deps = run(["¿Y?", "--user", "beto@nubbix.com", "--continue", first["thread_id"]])
    assert (code, out) == (2, None) and "No hay una consulta tuya" in err
    assert deps.opened == 0


# Uso y configuración.


@pytest.mark.parametrize("argv", [
    ["", "--user", USER], ["  ", "--user", USER], ["q" * 2001, "--user", USER], ["q", "--user", "ana"],
    ["--resume", "0" * 32, "--approve", "--user", "ana"], ["--resume", "nada", "--approve", "--user", USER],
    ["--resume", "", "--approve", "--user", USER], ["--resume", "0" * 32 + ":", "--approve", "--user", USER],
    ["--resume", "0" * 32 + ":nada", "--approve", "--user", USER],
    ["q", "--continue", "nada", "--user", USER], ["q", "--continue", "", "--user", USER],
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
    ["--resume", "0" * 32, "--app", "--user", USER], ["--continue", "0" * 32, "--user", USER],
    ["--resume", "0" * 32, "--approve", "--continue", "0" * 32, "--user", USER],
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


@pytest.mark.parametrize("suffix", ["", "-wal"])
def test_una_base_con_permisos_abiertos_se_cierra(suffix, run, tmp_path):
    run(ASK, **it())
    path = tmp_path / f"checkpoints.db{suffix}"
    path.touch()
    path.chmod(0o644)
    seen = []
    with pytest.MonkeyPatch.context() as patch:
        real = cli.pending_confirmation

        async def look(*args):
            seen.append(stat.S_IMODE(path.stat().st_mode))
            return await real(*args)

        patch.setattr(cli, "pending_confirmation", look)
        run(["--resume", "0" * 32, "--approve", "--user", USER])
    assert seen == [0o600]


def test_si_no_se_pueden_cambiar_los_permisos_de_la_base_sigue_y_avisa(run, tmp_path, monkeypatch, caplog):
    run(ASK, **it())
    (tmp_path / "checkpoints.db").chmod(0o644)

    def denied(*_args, **_kwargs):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr("pathlib.Path.chmod", denied)
    code, out, _, _ = run(ASK, **it())
    assert (code, out["stop_reason"]) == (0, "pendiente_confirmacion") and "permisos" in caplog.text


def test_una_carpeta_en_lugar_de_la_base_de_checkpoints_no_se_toca(run, tmp_path, monkeypatch):
    opened = []  # si llega a aiosqlite, su hilo puede imprimir un traceback al cerrarse
    monkeypatch.setattr(cli.AsyncSqliteSaver, "from_conn_string", opened.append)
    folder = tmp_path / "checkpoints.db"
    folder.mkdir()
    folder.chmod(0o755)
    code, _, err, _ = run(ASK)
    assert code == 2 and "CHECKPOINTS_DB" in err and not opened and stat.S_IMODE(folder.stat().st_mode) == 0o755


# Confirmación.


def test_sin_terminal_queda_pendiente_y_se_retoma_despues(run):
    code, out, err, deps = run(ASK, **it())
    assert (code, out["stop_reason"]) == (0, "pendiente_confirmacion")
    assert "[s/N]" not in err and deps.tickets.calls == []
    resume = command_in(out["answer"], "--approve")
    code, out, err, deps = run(resume, IT=[text("Listo")])
    assert f"Se aprueba este ticket:\nCategoría: IT\nDescripción: {DESC}\n" in err
    assert (code, out["stop_reason"], len(deps.tickets.calls)) == (0, "respuesta", 1)
    # La segunda vez no hay nada que reanudar, y se sabe sin cargar el resto.
    code, out, err, deps = run(resume)
    assert (code, out, deps.opened) == (2, None, 0) and str(ResumeError()) in err


def test_rechazar_por_comando(run):
    _, out, _, _ = run(ASK, **it())
    # Con el hilo solo alcanza mientras no se haya decidido ningún ticket.
    code, out, err, deps = run(
        ["--resume", out["thread_id"], "--user", USER, "--reject"], IT=[text("No creé el ticket.")]
    )
    assert f"Se rechaza este ticket:\nCategoría: IT\nDescripción: {DESC}\n" in err
    assert (code, out["answer"], deps.tickets.calls) == (0, "No creé el ticket.", [])


def test_repetir_el_comando_no_aprueba_el_ticket_siguiente(run):
    _, first, _, _ = run(ASK, **it())
    resume = command_in(first["answer"], "--approve")
    _, second, _, deps = run(resume, IT=[create(category="HR")])
    assert second["stop_reason"] == "pendiente_confirmacion" and len(deps.tickets.calls) == 1
    for argv in (resume, ["--resume", first["thread_id"], "--approve", "--user", USER]):
        code, out, err, deps = run(argv)
        assert (code, out, deps.opened, deps.tickets.calls) == (2, None, 0, [])
        assert "Se aprueba" not in err
    assert "comando completo" in err
    code, _, err, deps = run(command_in(second["answer"], "--approve"), IT=[text("Listo")])
    assert (code, len(deps.tickets.calls)) == (0, 1) and "Categoría: HR" in err


def test_con_el_estado_ilegible_no_se_aprueba_a_ciegas(run, monkeypatch):
    async def broken(*_args):
        raise OSError("disco roto")

    monkeypatch.setattr(cli, "pending_confirmation", broken)
    code, out, _, deps = run(["--resume", "0" * 32, "--approve", "--user", USER])
    assert (code, out["stop_reason"], deps.opened) == (1, "error", 0)
    assert UNCONFIRMED_TICKET in out["answer"]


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


# Lo ya hecho se informa aunque algo falle después.


def test_si_no_se_puede_leer_la_segunda_pausa_se_informa_el_primer_ticket(run, monkeypatch):
    real, reads = cli.pending_confirmation, 0

    async def second_fails(*args):
        nonlocal reads
        reads += 1
        if reads == 2:
            raise OSError("disco roto")
        return await real(*args)

    monkeypatch.setattr(cli, "pending_confirmation", second_fails)
    code, out, err, deps = run(ASK, typed="s\ns\n", **it(create(category="HR")))
    assert (code, out["stop_reason"], len(deps.tickets.calls)) == (0, "pendiente_confirmacion", 1)
    assert TICKET["ticket_id"] in out["answer"] and "disco roto" in err


@pytest.mark.parametrize("error", [RuntimeError("no cerró"), KeyboardInterrupt()], ids=["error", "ctrl_c"])
def test_una_falla_al_cerrar_no_pierde_el_resultado(error, run):
    code, out, err, _ = run(ASK, typed="s\n", close_error=error, **it(text("Listo")))
    assert (code, out["stop_reason"]) == (0, "respuesta") and TICKET["ticket_id"] in out["answer"]
    assert "aviso: " in err


def test_ctrl_c_con_el_segundo_ticket_en_curso_informa_el_primero(run, monkeypatch):
    real, calls = cli.resume_query, 0

    async def second_is_cut(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            os.kill(os.getpid(), signal.SIGINT)
            await asyncio.sleep(CEILING_S)  # si el Ctrl+C no corta, el test falla en vez de colgarse
        return await real(*args, **kwargs)

    monkeypatch.setattr(cli, "resume_query", second_is_cut)
    code, out, err, _ = run(ASK, typed="s\ns\n", **it(create(category="HR")))
    assert (code, out["stop_reason"]) == (130, "pendiente_confirmacion")
    assert TICKET["ticket_id"] in out["answer"] and UNCONFIRMED_TICKET in err


def test_avisa_que_esta_procesando_solo_en_una_terminal(run, monkeypatch):
    _, _, err, _ = run(ASK, router=[routed()])
    assert err.count("Procesando…") == 1
    monkeypatch.setattr(cli, "_is_terminal", lambda _stream: False)
    _, _, err, _ = run(ASK, router=[routed()])
    assert "Procesando" not in err


# Procesos de verdad. Se espera siempre algo que se ve (un texto, que terminen), nunca un tiempo.


@pytest.fixture
def env(tmp_path):
    return {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTHONPATH": f"{ROOT}:{ROOT / 'src'}",
        "TICKETS_DB": str(tmp_path / "tickets.db"), "CHECKPOINTS_DB": str(tmp_path / "checkpoints.db"),
        "INDEX_DIR": str(tmp_path / "sin-indice"), "MAX_SECONDS": "3600",
    }


def tickets_in(env) -> int:
    if not Path(env["TICKETS_DB"]).exists():
        return 0
    with contextlib.closing(sqlite3.connect(env["TICKETS_DB"])) as conn:
        return conn.execute("SELECT count(*) FROM tickets").fetchone()[0]


def test_sin_indice_dice_como_construirlo(env, tmp_path):
    """El único que arranca `src/main.py` desde cero. En otra carpeta: así no lee el .env del usuario."""
    p = subprocess.run(
        [sys.executable, str(MAIN), "hola", "--user", USER], env=env | {"ANTHROPIC_API_KEY": "falsa"},
        cwd=tmp_path, capture_output=True, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
        timeout=CEILING_S,
    )
    assert (p.returncode, p.stdout) == (2, "") and "python -m ingest.ingest" in p.stderr
    assert "Traceback" not in p.stderr


class InTerminal:
    """La CLI con stdin y stderr en una pseudoterminal y stdout en un archivo."""

    def __init__(self, script, argv, env, cwd):
        self.fd, child = pty.openpty()
        self.out = cwd / f"{script}.out"
        with self.out.open("wb") as out:
            self.process = start(
                script, argv, env=env, cwd=cwd, stdin=child, stdout=out.fileno(), stderr=child,
            )
        os.close(child)
        self.screen = ""

    def _read(self) -> bool:
        """Suma lo que haya en pantalla. Al terminar el proceso, Linux da EIO."""
        try:
            chunk = os.read(self.fd, 4096)
        except OSError:
            return False
        self.screen += chunk.decode("utf-8", "replace")
        return bool(chunk)

    def wait_for(self, expected: str) -> None:
        deadline = time.monotonic() + CEILING_S
        while expected not in self.screen:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, deadline - time.monotonic()))
            assert ready and self._read(), f"no apareció {expected!r}: {self.screen}"

    def type(self, value: str) -> None:
        os.write(self.fd, value.encode())

    def ctrl_c(self) -> None:
        os.kill(self.process.pid, signal.SIGINT)

    def finish(self) -> tuple[int, dict]:
        """El código de salida y el JSON, que tiene que ser lo único en stdout."""
        self.process.join(CEILING_S)
        assert self.process.exitcode is not None, f"no terminó: {self.screen}"
        while self._read():
            pass
        assert "Traceback" not in self.screen
        return self.process.exitcode, json.loads(self.out.read_text("utf-8"))


@pytest.fixture
def terminal(env, tmp_path):
    opened = []

    def open_one(script, argv=ASK):
        opened.append(InTerminal(script, argv, env, tmp_path))
        return opened[-1]

    yield open_one
    for t in opened:
        t.process.kill()
        t.process.join()
        os.close(t.fd)


def test_ctrl_c_en_la_pregunta_la_deja_pendiente_y_otro_proceso_la_retoma(terminal, env):
    t = terminal("adelantado")
    t.wait_for("Procesando…")
    t.type("s\n")  # antes de ver la pregunta: no puede contar como respuesta
    t.wait_for("[s/N]")
    t.ctrl_c()
    code, result = t.finish()
    assert (code, result["stop_reason"], tickets_in(env)) == (0, "pendiente_confirmacion", 0)
    resume = command_in(result["answer"], "--approve")
    assert " ".join(resume) in t.screen
    code, result = terminal("reanudar", resume).finish()
    assert (code, result["stop_reason"], tickets_in(env)) == (0, "respuesta", 1)


def test_ctrl_c_despues_de_aprobar_avisa_que_no_se_sabe(terminal):
    t = terminal("colgado")
    t.wait_for("[s/N]")
    t.type("s\n")
    t.wait_for("PENSANDO")
    t.ctrl_c()
    code, result = t.finish()
    # El último resultado conocido es la pausa: su comando de aprobación también sirve para completarla.
    assert (code, result["stop_reason"]) == (130, "pendiente_confirmacion")
    assert "No pude confirmar si el ticket quedó creado" in t.screen
