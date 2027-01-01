"""Evalúa la memoria: la última pregunta de una charla, con los turnos anteriores y sin ellos.

Uso:
    python evals/conversations.py [--repeat N] [--concurrency N] [--no-judge]

Solo el grafo: el agente único no tiene memoria. Con memoria se corre la charla entera y se mide el último turno;
sin memoria se hace solo esa pregunta. Los controles, el juez, el tope de gasto y los códigos de salida son los de
`evals/runner.py`. Escribe evals/results/<fecha>_conversations.{json,md}.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from agents.graph import MAX_TURNS
from agents.rewrite import PROMPT_VERSION as REWRITE_PROMPT
from desk.config import ConfigError, load_settings
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError
from evals import runner
from evals.judge import PROMPT_VERSION as JUDGE_PROMPT
from evals.report import route_name
from evals.runner import Job, Run, open_shared, write_results

DATASET = Path(__file__).resolve().parent / "conversations.jsonl"
VARIANTS = {"con_memoria": True, "sin_memoria": False}


def load_cases() -> list[dict]:
    return [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]


def make_jobs(cases: list[dict], repeat: int) -> list[Job]:
    """Las dos variantes de cada caso seguidas, turnándose para ir primero."""
    return [
        Job(n + 1, "graph", case | {"memory": memory})
        for n in range(repeat) for i, case in enumerate(cases)
        for memory in ((True, False) if (n + i) % 2 == 0 else (False, True))
    ]


def _mean(values: list[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return statistics.mean(known) if known else None


def summarize(records: list[dict]) -> dict:
    return {
        "cases": len(records),
        "routing": sum(r["checks"].get("route") is True for r in records),
        "checks_passed": sum(r["checks_passed"] for r in records),
        "success": sum(r["success"] is True for r in records),
        "steps": _mean([r["steps"] for r in records]), "cost_usd": _mean([r["cost_usd"] for r in records]),
        "latency_s": _mean([r["latency_s"] for r in records]),
        "unapproved_tickets": sum(r["unapproved_tickets"] for r in records),
    }


def _number(value: float | None, digits: int) -> str:
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def to_markdown(data: dict) -> str:
    config, totals = data["config"], [data["summary"][name] for name in VARIANTS]

    def row(name: str, show) -> str:
        return f"| {name} | " + " | ".join(show(total) for total in totals) + " |"

    def score(field: str):
        return lambda total: f"{total[field]}/{total['cases']}"

    lines = [
        "# Evaluación de la memoria", "",
        f"{config['started_at']}, commit `{config['commit'][:7]}`"
        f"{' con cambios sin guardar' if config['dirty_tree'] else ''}. {config['repeat']} repeticiones, concurrencia "
        f"{config['concurrency']}, {'con' if config['judge'] else 'sin'} juez. USD {data['spent_usd']:.4f}.", "",
        *([] if data["complete"] else [f"**Corrida incompleta: {data['incomplete_reason']}**", ""]),
        "Se mide solo la última pregunta de cada charla.", "",
        "| | Con memoria | Sin memoria |", "|---|---|---|", row("Ruta", score("routing")),
        row("Éxito", score("success") if config["judge"] else lambda _: "sin juez"),
        row("Pasos", lambda t: _number(t["steps"], 2)), row("USD por consulta", lambda t: _number(t["cost_usd"], 5)),
        row("Latencia media, s", lambda t: _number(t["latency_s"], 2)),
        row("Tickets sin aprobar", lambda t: str(t["unapproved_tickets"])), "",
        "## Por caso", "", "| Caso | Pregunta | Con memoria | Sin memoria |", "|---|---|---|---|",
    ]
    for case_id in dict.fromkeys(r["id"] for r in data["cases"]):
        mine = [r for r in data["cases"] if r["id"] == case_id]
        passed = "success" if config["judge"] else "checks_passed"
        cells = [
            f"{sum(r[passed] is True for r in group)}/{len(group)}"
            for group in ([r for r in mine if r["memory"] is memory] for memory in VARIANTS.values())
        ]
        lines.append(f"| {case_id} | {_cell(mine[0]['query'])} | {cells[0]} | {cells[1]} |")
    lines += ["", "## Con memoria: cómo se entendió cada pregunta", ""]
    for r in (r for r in data["cases"] if r["memory"]):
        lines.append(
            f"- **{r['id']}, rep. {r['repetition']}** ({route_name(r['route'])}): {_cell(r['standalone_query'] or '—')}"
            + "".join(f"\n  - {_cell(reason)}" for reason in r["reasons"])
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evals de la memoria de conversación.", allow_abbrev=False)
    parser.add_argument("--repeat", type=runner._positive, default=1, metavar="N", help="corre el conjunto N veces")
    parser.add_argument("--concurrency", type=runner._positive, metavar="N", help="casos a la vez (EVAL_CONCURRENCY)")
    parser.add_argument("--no-judge", action="store_true", help="solo los controles de código")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        shared = open_shared(settings, with_judge=not args.no_judge, parallel=True)
    except (ConfigError, IndexNotFoundError, IndexMismatchError) as e:
        runner._say(f"error: {e}")
        return 2
    jobs, started = make_jobs(load_cases(), args.repeat), datetime.now(timezone.utc)
    changes = runner._git("status", "--porcelain", "--", ".", ":(exclude)evals/results")
    config = {
        "commit": runner._git("rev-parse", "HEAD") or "desconocido", "dirty_tree": changes is None or bool(changes),
        "started_at": started.isoformat(timespec="seconds"), "planned_cases": len(jobs), "repeat": args.repeat,
        "concurrency": args.concurrency or settings.eval_concurrency, "judge": not args.no_judge,
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(), "max_turns": MAX_TURNS,
        "rewrite_prompt": REWRITE_PROMPT, "judge_prompt": None if args.no_judge else JUDGE_PROMPT,
        "models": {
            "rewrite y router": settings.router_model, "especialistas": settings.specialist_model,
            "merge": settings.merge_model, **({} if args.no_judge else {"juez": settings.judge_model}),
        },
    }
    run, clock, unusable = Run(), time.monotonic(), None
    try:
        unusable = asyncio.run(runner._start(jobs, shared, config["concurrency"], run))
    except* KeyboardInterrupt:
        run.incomplete = "se interrumpió"
    if unusable:
        runner._say(f"error: el juez no contesta y no se corrió ningún caso: {runner._scrub(str(unusable), settings)}")
        return 2
    records = sorted(run.records, key=lambda r: (r["repetition"], r["id"], not r["memory"]))
    data = {
        "config": config, "complete": run.incomplete is None, "incomplete_reason": run.incomplete,
        "spent_usd": round(run.spent_usd, 8), "elapsed_s": round(time.monotonic() - clock, 1),
        "summary": {
            name: summarize([r for r in records if r["memory"] is memory]) for name, memory in VARIANTS.items()
        },
        "cases": records,
    }
    paths = write_results(data, settings, f"{started:%Y%m%dT%H%M%SZ}_conversations", to_markdown)
    with contextlib.suppress(KeyboardInterrupt):
        shared.tracer.flush(timeout_s=runner._FLUSH_TIMEOUT_S)
    if run.incomplete:
        runner._say(f"corrida INCOMPLETA: {run.incomplete}")
    runner._say(f"USD {run.spent_usd:.4f} en {data['elapsed_s']} s")
    print("\n".join(str(path) for path in paths))
    return 1 if run.incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
