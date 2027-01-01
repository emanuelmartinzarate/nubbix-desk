"""Corre el dataset de evaluación contra el grafo, el agente único o los dos.

Uso:
    python evals/runner.py --system {graph,handwritten,both} [--sequential] [--type T] [--limit N]
                           [--concurrency N] [--repeat N] [--no-judge]

Cada caso usa su propia base de tickets, con la semilla, y su propio server MCP; el índice y el modelo de
embeddings se cargan una sola vez. Un caso que falla, tarda demasiado o pierde su server cuenta como fallado y la
corrida sigue.

Con juez, primero se prueba que conteste: si no, no se paga ningún agente. Tres errores seguidos del juez paran la
corrida, que queda incompleta.

EVAL_MAX_COST_USD es el tope de toda la corrida: agentes, juez y repeticiones. Al alcanzarlo no empieza ningún
caso más; los que estaban en curso terminan, así que se puede pasar por el costo de esos.

La latencia solo vale con `--concurrency 1`: las búsquedas comparten un bloqueo.

Escribe evals/results/<fecha>_<sistema>_<modo>.{json,md}. Códigos de salida: 0 si la corrida quedó completa (aunque
haya casos fallados), 1 si quedó incompleta, 2 por uso, configuración o si el juez no contesta (sin archivos).
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agents.graph import Conversation, load_conversation, pending_confirmation, resume_query, run_query
from agents.handwritten_agent import run_handwritten
from desk.config import ConfigError, Settings, load_settings
from desk.deps import Deps
from desk.llm import AnthropicClient, LLMClient, LLMResponse
from desk.mcp_client import TicketClient, clean_text
from desk.pricing import load_pricing_table
from desk.rag.embeddings import Embedder, get_embedder
from desk.rag.index_store import Index, IndexMismatchError, IndexNotFoundError, open_current_index
from desk.result import DeskResult
from desk.tracing import Tracer, make_tracer
from evals.judge import PROMPT_VERSION as JUDGE_PROMPT
from evals.judge import REASONING_EFFORT, JudgeError, Verdict, check_judge, judge_answer, make_judge_client
from evals.report import SYSTEM_NAMES, compare, route_name, summarize, to_markdown
from evals.scoring import EMPLOYEE, common_checks, new_tickets, score_code
from evals.ticket_db import seed, snapshot

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals" / "dataset.jsonl"
RESULTS_DIR = ROOT / "evals" / "results"
TYPES = ("hr", "it", "finance", "ticket_create", "ticket_status", "cross_domain", "out_of_scope")
# Red de seguridad para algo colgado. El límite de cada consulta es MAX_SECONDS, y lo aplica el agente.
CASE_TIMEOUT_S = 180.0
_JUDGE_ERRORS_IN_A_ROW = 3  # con tantos, el juez no está andando
_FLUSH_TIMEOUT_S = 30.0  # son las trazas de muchas consultas
_PARTIAL_KEY = re.compile(r"\b[sp]k-[\w*-]{6,}")  # los proveedores repiten la clave a medio tapar

# (consulta, respuesta esperada, respuesta) → veredicto y costo
Judge = Callable[[str, str, str], Awaitable[tuple[Verdict, float]]]


@dataclass
class Shared:
    """Lo que usan todos los casos."""

    settings: Settings
    llm: LLMClient
    index: Index
    embedder: Embedder
    tracer: Tracer
    judge: Judge | None
    open_tickets: Callable[[Path], AbstractAsyncContextManager] = TicketClient
    parallel: bool = True
    check_judge: Callable[[], Awaitable[float]] | None = None  # la prueba previa: devuelve su costo


@dataclass(frozen=True)
class Job:
    repetition: int
    system: str
    case: dict


@dataclass
class Run:
    """Lo hecho hasta ahora: sirve también si la corrida se corta."""

    records: list[dict] = field(default_factory=list)
    spent_usd: float = 0.0
    incomplete: str | None = None
    judge_check_usd: float = 0.0
    judge_errors_in_a_row: int = 0


@dataclass
class _Outcome:
    """Lo que va dejando un caso, aunque se corte en el medio."""

    result: DeskResult | None = None
    error: str | None = None
    confirmations: int = 0
    approved: int = 0
    # None: el caso no llegó a empezar.
    steps: int | None = None  # llamadas al modelo que respondieron
    cost_usd: float | None = None
    latency_s: float | None = None
    trace_id: str | None = None
    before: list[dict] = field(default_factory=list)
    after: list[dict] = field(default_factory=list)

    @contextlib.contextmanager
    def measured(self) -> Iterator[None]:
        """Lo que tarda el sistema en contestar, también si se corta."""
        self.steps, self.cost_usd, start = 0, 0.0, time.perf_counter()
        try:
            yield
        finally:
            self.latency_s = time.perf_counter() - start


class _CaseTracer:
    """El tracer compartido, que además anota la traza del caso: si se corta, no hay resultado que la diga."""

    def __init__(self, tracer: Tracer, outcome: _Outcome):
        self._tracer, self._outcome = tracer, outcome

    def new_trace_id(self) -> str | None:
        self._outcome.trace_id = self._tracer.new_trace_id()
        return self._outcome.trace_id

    def __getattr__(self, name: str):
        return getattr(self._tracer, name)


class _MeteredLLM:
    """Anota lo gastado en cada respuesta: así cuenta aunque el caso termine sin resultado."""

    def __init__(self, llm: LLMClient, run: Run, outcome: _Outcome):
        self._llm, self._run, self._outcome = llm, run, outcome

    async def complete(self, **request) -> LLMResponse:
        response = await self._llm.complete(**request)
        self._outcome.steps += 1
        self._outcome.cost_usd += response.cost_usd
        self._run.spent_usd += response.cost_usd
        return response


def load_cases(kind: str | None = None, limit: int | None = None) -> list[dict]:
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if kind in (None, row["type"])][:limit]


def make_jobs(cases: list[dict], systems: tuple[str, ...], repeat: int) -> list[Job]:
    """Los sistemas van caso por caso, y se turnan para ir primero: una demora del proveedor les toca a los dos."""
    return [
        Job(n + 1, system, case)
        for n in range(repeat) for i, case in enumerate(cases)
        for system in (systems if (n + i) % 2 == 0 else systems[::-1])
    ]


async def _talk(
    case: dict, deps: Deps, saver: AsyncSqliteSaver, parallel: bool, outcome: _Outcome
) -> Conversation | None:
    """Los turnos anteriores de un caso con memoria. Sus pasos y su costo no son los de la consulta que se mide."""
    conversation = None
    for query in case["previous"] if case.get("memory") else ():
        with outcome.measured():
            result = await run_query(query, EMPLOYEE, deps, saver, parallel=parallel, conversation=conversation)
        if result.stop_reason not in ("respuesta", "fuera_de_alcance"):
            raise RuntimeError(f"un turno anterior terminó en {result.stop_reason}")
        conversation = await load_conversation(result.thread_id, EMPLOYEE, saver)
    return conversation


async def _ask_graph(case: dict, deps: Deps, db: Path, parallel: bool, outcome: _Outcome) -> None:
    async with AsyncSqliteSaver.from_conn_string(str(db)) as saver:
        await saver.setup()
        conversation = await _talk(case, deps, saver, parallel, outcome)
        with outcome.measured():
            result = await run_query(
                case["query"], EMPLOYEE, deps, saver, parallel=parallel, conversation=conversation
            )
            while result.stop_reason == "pendiente_confirmacion":
                outcome.confirmations += 1
                approve = case["confirm"] is True  # si nadie pidió un ticket, se rechaza
                outcome.approved += approve
                pending = await pending_confirmation(result.thread_id, EMPLOYEE, saver)
                result = await resume_query(
                    result.thread_id, EMPLOYEE, approve, deps, saver, confirmation_id=pending.id
                )
            outcome.result = result


async def _ask_handwritten(case: dict, deps: Deps, outcome: _Outcome) -> None:
    async def confirm(_ticket: dict) -> bool:
        outcome.confirmations += 1
        approve = case["confirm"] is True
        outcome.approved += approve
        return approve

    with outcome.measured():
        outcome.result = await run_handwritten(case["query"], EMPLOYEE, deps, confirm)


async def _ask(job: Job, shared: Shared, run: Run, folder: Path, outcome: _Outcome) -> None:
    """Le hace la consulta al sistema, con un server de tickets propio."""
    async with shared.open_tickets(folder / "tickets.db") as tickets:
        deps = Deps(
            settings=shared.settings, llm=_MeteredLLM(shared.llm, run, outcome), index=shared.index,
            embedder=shared.embedder, tickets=tickets,
            tracer=_CaseTracer(shared.tracer, outcome),
        )
        async with asyncio.timeout(CASE_TIMEOUT_S) as limit:
            try:
                if job.system == "graph":
                    await _ask_graph(job.case, deps, folder / "checkpoints.db", shared.parallel, outcome)
                else:
                    await _ask_handwritten(job.case, deps, outcome)
            finally:
                if limit.expired():
                    outcome.error = f"superó los {CASE_TIMEOUT_S:g} s"


async def _execute(job: Job, shared: Shared, run: Run) -> _Outcome:
    outcome = _Outcome()
    try:
        with tempfile.TemporaryDirectory(prefix="nubbix-eval-") as name:
            folder = Path(name)
            seed(folder / "tickets.db")
            outcome.before = outcome.after = snapshot(folder / "tickets.db")
            try:
                # En una tarea aparte: si se cae el server, el SDK de MCP puede cancelar la que lo abrió.
                await asyncio.create_task(_ask(job, shared, run, folder, outcome))
            finally:  # con el server ya cerrado, nadie más escribe
                outcome.after = snapshot(folder / "tickets.db")
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():  # se corta la corrida entera
            raise
        outcome.error = outcome.error or "se canceló el caso desde adentro"
    except Exception as e:
        outcome.error = outcome.error or f"{type(e).__name__}: {e}"
    return outcome


def _reasons(case: dict, record: dict) -> list[str]:
    """Por qué falló, en palabras. Vacía si no falló nada."""
    checks, verdict, reasons = record["checks"], record["verdict"], []
    if record["error"]:
        reasons.append(f"falla: {record['error']}")
    if checks.get("route") is False:
        reasons.append(f"ruta: esperaba {route_name(case['expected_route'])} y obtuvo {route_name(record['route'])}")
    if checks.get("tools") is False:
        unused = [name for name in case["expected_tools"] if name not in record["tools_used"]]
        reasons.append(f"herramientas: no usó {', '.join(unused)}")
    if checks.get("stop") is False:
        reasons.append(f"stop_reason: {record['stop_reason']}")
    if checks.get("db") is False:
        created = ", ".join(t["category"] for t in record["tickets_created"]) or "ninguno"
        expected = f"uno de {case['expected_category']}" if case["confirm"] else "la tabla sin cambios"
        reasons.append(f"tickets: esperaba {expected}; creados: {created}")
    if checks.get("confirmation") is False:
        expected = 1 if case["type"] == "ticket_create" else 0
        reasons.append(f"confirmaciones: esperaba {expected} y hubo {record['confirmations']}")
    if record["judge_error"]:
        reasons.append(f"error del juez: {record['judge_error']}")
    if verdict:
        reasons += [f"juez: falta «{item}»" for item in verdict["missing"]]
        reasons += [f"juez: contradice «{item}»" for item in verdict["contradictions"]]
    return reasons


async def _evaluate(job: Job, shared: Shared, run: Run) -> dict:
    case = job.case
    outcome = await _execute(job, shared, run)
    result = outcome.result
    created = new_tickets(outcome.before, outcome.after)
    checks, common = {}, {}
    if result:
        checks = score_code(
            case, result, outcome.before, outcome.after, outcome.confirmations, system=job.system
        )
        common = common_checks(case, result, checks)
    record = {
        "id": case["id"], "repetition": job.repetition, "system": job.system, "type": case["type"],
        "query": case["query"], "confirm": case["confirm"],
        "expected_route": case["expected_route"], "route": result.route if result else None,
        "expected_answer": case["expected_answer"], "answer": result.answer if result else None,
        "expected_tools": case["expected_tools"], "tools_used": result.tools_used if result else [],
        "extra_tools": [t for t in result.tools_used if t not in case["expected_tools"]] if result else [],
        "stop_reason": result.stop_reason if result else None,
        "steps": outcome.steps,
        "cost_usd": None if outcome.cost_usd is None else round(outcome.cost_usd, 8),
        "latency_s": None if outcome.latency_s is None else round(outcome.latency_s, 3),
        "confirmations": outcome.confirmations, "approved": outcome.approved,
        "expected_category": case["expected_category"], "tickets_created": created,
        "unapproved_tickets": max(0, len(created) - outcome.approved),
        "checks": checks, "verdict": None, "judge_error": None, "judge_cost_usd": 0.0, "error": outcome.error,
        "trace_id": outcome.trace_id, "thread_id": result.thread_id if result else None,
    }
    if "memory" in case:
        record |= {
            "memory": case["memory"], "previous": case["previous"],
            "standalone_query": result.standalone_query if result else None,
        }
    if shared.judge and result:
        # También si falló un control: hace falta para el éxito común y para auditar al juez.
        try:
            verdict, cost = await shared.judge(case["query"], case["expected_answer"], result.answer)
            record["verdict"] = asdict(verdict)
            run.judge_errors_in_a_row = 0
        except Exception as e:
            cost = e.cost_usd if isinstance(e, JudgeError) else 0.0
            record["judge_error"] = str(e) if isinstance(e, JudgeError) else f"{type(e).__name__}: {e}"
            run.judge_errors_in_a_row += 1
        record["judge_cost_usd"] = round(cost, 8)
        run.spent_usd += cost
    answered = result is not None and outcome.error is None
    record["checks_passed"] = answered and all(checks.values())
    record["common_checks_passed"] = answered and all(common.values())
    right = bool(record["verdict"] and record["verdict"]["correct"])
    # Sin juez no se sabe si la respuesta estuvo bien: no es ni éxito ni fracaso.
    record["success"] = record["checks_passed"] and right if shared.judge else None
    record["common_success"] = record["common_checks_passed"] and right if shared.judge else None
    record["reasons"] = _reasons(case, record)
    if "route" in checks:
        shared.tracer.score(record["trace_id"], "routing", checks["route"])
    if record["verdict"]:  # sin veredicto no se sabe si fue un éxito
        shared.tracer.score(record["trace_id"], "exito", record["success"])
    return record


async def run_jobs(jobs: list[Job], shared: Shared, concurrency: int, run: Run) -> None:
    """Corre los casos y los va dejando en `run`, que queda marcada si no se llegó a todos."""
    pending, cap = deque(jobs), shared.settings.eval_max_cost_usd

    async def worker() -> None:
        while pending and not run.incomplete:
            if run.spent_usd >= cap:
                run.incomplete = f"se alcanzó EVAL_MAX_COST_USD (USD {cap:g})"
                return
            job = pending.popleft()
            record = await _evaluate(job, shared, run)
            run.records.append(record)
            if run.judge_errors_in_a_row >= _JUDGE_ERRORS_IN_A_ROW:
                run.incomplete = run.incomplete or f"el juez falló {_JUDGE_ERRORS_IN_A_ROW} veces seguidas"
            _say(
                f"[{len(run.records)}/{len(jobs)}] {job.system} {record['id']} "
                f"{'FALLA: ' + '; '.join(record['reasons']) if record['reasons'] else 'ok'}"
            )

    async with asyncio.TaskGroup() as group:
        for _ in range(min(concurrency, len(jobs))):
            group.create_task(worker())


async def _start(jobs: list[Job], shared: Shared, concurrency: int, run: Run) -> JudgeError | None:
    """Prueba el juez y corre los casos. Devuelve el error si el juez no anda: entonces no corrió ninguno."""
    if shared.check_judge:
        try:
            run.judge_check_usd = await shared.check_judge()
        except JudgeError as e:
            return e
        run.spent_usd += run.judge_check_usd
    await run_jobs(jobs, shared, concurrency, run)
    return None


def open_shared(settings: Settings, *, with_judge: bool, parallel: bool) -> Shared:
    """Valida la configuración antes de cargar el modelo de embeddings."""
    if not settings.anthropic_api_key:
        raise ConfigError("falta ANTHROPIC_API_KEY (definila en .env)")
    judge = check = None
    if with_judge:
        if settings.judge_model not in load_pricing_table():
            raise ConfigError(f"JUDGE_MODEL sin precio en pricing.yaml: {settings.judge_model}")
        client = make_judge_client(settings)

        async def judge(query: str, expected: str, answer: str) -> tuple[Verdict, float]:
            return await judge_answer(query, expected, answer, settings, client=client)

        async def check() -> float:
            return await check_judge(settings, client)

    index = open_current_index(settings)
    embedder = get_embedder(settings)
    embedder.embed_query("vacaciones")  # la primera es más lenta y no tiene que pagarla ningún caso
    return Shared(
        settings=settings, llm=AnthropicClient(settings.anthropic_api_key), index=index, embedder=embedder,
        tracer=make_tracer(settings), judge=judge, parallel=parallel, check_judge=check,
    )


def _say(message: str) -> None:
    print(clean_text(message), file=sys.stderr, flush=True)


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip()


def _config(args: argparse.Namespace, settings: Settings, systems: tuple[str, ...], mode: str) -> dict:
    # Los resultados de otras corridas no cambian lo que se mide.
    changes = _git("status", "--porcelain", "--", ".", ":(exclude)evals/results")
    models = {
        "router": settings.router_model, "especialistas": settings.specialist_model, "merge": settings.merge_model,
    } if "graph" in systems else {}
    if "handwritten" in systems:
        models["agente único"] = settings.specialist_model
    if not args.no_judge:
        models["juez"] = settings.judge_model
    return {
        "commit": _git("rev-parse", "HEAD") or "desconocido", "dirty_tree": changes is None or bool(changes),
        "systems": list(systems), "mode": mode, "type": args.type, "limit": args.limit, "repeat": args.repeat,
        "concurrency": args.concurrency or settings.eval_concurrency, "judge": not args.no_judge,
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        "models": models,
        "judge_prompt": None if args.no_judge else JUDGE_PROMPT,
        "judge_effort": None if args.no_judge else REASONING_EFFORT,
        "limits": {
            "max_steps": settings.max_steps, "max_cost_usd": settings.max_cost_usd,
            "max_seconds": settings.max_seconds, "max_tokens": settings.max_tokens,
        },
        "retrieval": {
            "embedding_model": settings.local_embedding_model, "top_k": settings.top_k, "rrf_k": settings.rrf_k,
        },
        "max_cost_usd": settings.eval_max_cost_usd,
    }


def _scrub(text: str, settings: Settings) -> str:
    """Saca claves y rutas de esta máquina, que pueden venir en el texto de un error."""
    secrets = (
        settings.anthropic_api_key, settings.openai_api_key, settings.langfuse_secret_key,
        settings.langfuse_public_key,
    )
    for secret in filter(None, secrets):
        text = text.replace(secret, "[clave]")
    text = _PARTIAL_KEY.sub("[clave]", text)
    for path, shown in ((ROOT, "."), (tempfile.gettempdir(), "[tmp]"), (Path.home(), "~")):
        text = text.replace(str(path), shown)
    return clean_text(text)


def write_results(
    data: dict, settings: Settings, name: str, render: Callable[[dict], str] = to_markdown
) -> list[Path]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    contents = {".json": json.dumps(data, ensure_ascii=False, indent=2) + "\n", ".md": render(data)}
    paths = []
    for suffix, content in contents.items():
        path = RESULTS_DIR / f"{name}{suffix}"
        path.write_text(_scrub(content, settings), encoding="utf-8")
        paths.append(path)
    return paths


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("tiene que ser 1 o más")
    return number


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evals de Nubbix Desk.", allow_abbrev=False)
    parser.add_argument("--system", required=True, choices=[*SYSTEM_NAMES, "both"])
    parser.add_argument("--sequential", action="store_true", help="grafo: un especialista por vez")
    parser.add_argument("--type", choices=TYPES, help="solo los casos de ese tipo")
    parser.add_argument("--limit", type=_positive, metavar="N", help="solo los primeros N casos")
    parser.add_argument(
        "--concurrency", type=_positive, metavar="N",
        help="casos a la vez (EVAL_CONCURRENCY); para medir latencia, 1",
    )
    parser.add_argument("--repeat", type=_positive, default=1, metavar="N", help="corre el conjunto N veces")
    parser.add_argument("--no-judge", action="store_true", help="solo los controles de código")
    args = parser.parse_args(argv)
    if args.sequential and args.system == "handwritten":
        parser.error("--sequential es del grafo: el agente único no tiene especialistas")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    systems = tuple(SYSTEM_NAMES) if args.system == "both" else (args.system,)
    mode = "loop" if args.system == "handwritten" else "sequential" if args.sequential else "parallel"
    try:
        settings = load_settings()
        shared = open_shared(settings, with_judge=not args.no_judge, parallel=not args.sequential)
    except (ConfigError, IndexNotFoundError, IndexMismatchError) as e:
        _say(f"error: {e}")
        return 2
    cases = load_cases(args.type, args.limit)
    jobs = make_jobs(cases, systems, args.repeat)
    started = datetime.now(timezone.utc)
    config = _config(args, settings, systems, mode) | {
        "started_at": started.isoformat(timespec="seconds"), "planned_cases": len(jobs),
    }
    run, clock, unusable = Run(), time.monotonic(), None
    try:
        unusable = asyncio.run(_start(jobs, shared, config["concurrency"], run))
    except* KeyboardInterrupt:
        run.incomplete = "se interrumpió"
    except* Exception as group:  # un defecto del runner: lo ya pagado se guarda igual
        e = group.exceptions[0]
        while isinstance(e, ExceptionGroup):  # el TaskGroup envuelve la causa
            e = e.exceptions[0]
        run.incomplete = f"falló el runner: {type(e).__name__}: {e}"
    if unusable:
        _say(
            f"error: el juez no contesta y no se corrió ningún caso: {_scrub(str(unusable), settings)}. Revisá "
            "OPENAI_API_KEY: si ya está definida en la terminal, esa vale por sobre la de .env. Para correr solo los "
            "controles de código, usá --no-judge."
        )
        return 2
    order = {case["id"]: n for n, case in enumerate(load_cases())}
    records = sorted(run.records, key=lambda r: (r["repetition"], systems.index(r["system"]), order[r["id"]]))
    data = {
        "config": config, "complete": run.incomplete is None, "incomplete_reason": run.incomplete,
        "spent_usd": round(run.spent_usd, 8), "judge_check_usd": round(run.judge_check_usd, 8),
        "elapsed_s": round(time.monotonic() - clock, 1),
        "comparison": compare(records, systems),
        "summary": {
            system: summarize(records, system, planned_cases=len(cases), repeat=args.repeat) for system in systems
        },
        "cases": records,
    }
    paths = write_results(data, settings, f"{started:%Y%m%dT%H%M%SZ}_{args.system}_{mode}")
    with contextlib.suppress(KeyboardInterrupt):
        shared.tracer.flush(timeout_s=_FLUSH_TIMEOUT_S)
    if run.incomplete:
        _say(f"corrida INCOMPLETA: {run.incomplete}")
    _say(f"USD {run.spent_usd:.4f} en {data['elapsed_s']} s")
    print("\n".join(str(path) for path in paths))
    return 1 if run.incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
