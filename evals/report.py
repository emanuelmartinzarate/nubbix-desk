"""Resumen y tabla en Markdown de una corrida de evals.

Rehace el .md de una corrida guardada, sin ejecutar nada ni tocar el .json:
    python evals/report.py evals/results/ARCHIVO.json
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path

SYSTEM_NAMES = {"graph": "Grafo", "handwritten": "Agente único"}
_FAILED = "(falla)"  # el `stop_reason` de un caso que no llegó a dar un resultado


def percentile(values: list[float], p: float) -> float | None:
    """Percentil con interpolación lineal."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def route_name(route: list[str] | None) -> str:
    if route is None:
        return "(sin ruta)"
    return ", ".join(route) or "(fuera de alcance)"


def _metrics(records: list[dict], system: str) -> dict:
    """Las métricas de un grupo de casos. Un caso que falló cuenta en `cases` igual que los demás."""
    rejections = [r for r in records if r["confirm"] is False]
    asked = [r for r in rejections if r["confirmations"]]
    # Los que no llegaron a empezar cuentan en las tasas, pero no tienen nada que promediar.
    measured = [r for r in records if r["latency_s"] is not None]
    latencies = [r["latency_s"] for r in measured]
    cost = sum(r["cost_usd"] for r in measured)

    def count(name: str) -> int | None:
        """Cuántos lo cumplen. None si no se evaluó, que es lo que pasa con el éxito sin juez."""
        values = [r[name] for r in records]
        return None if None in values else sum(values)

    return {
        "cases": len(records), "measured": len(measured),
        "routing": sum(r["checks"].get("route") is True for r in records) if system == "graph" else None,
        "success": count("success"), "common_success": count("common_success"),
        "checks_passed": count("checks_passed"), "common_checks_passed": count("common_checks_passed"),
        "judge_errors": sum(r["judge_error"] is not None for r in records),
        "steps_mean": _mean([r["steps"] for r in measured]),
        "cost_mean_usd": cost / len(measured) if measured else None,
        "cost_total_usd": cost,
        "judge_cost_usd": sum(r["judge_cost_usd"] for r in records),
        "latency_p50_s": percentile(latencies, 50),
        "latency_p95_s": percentile(latencies, 95),
        "latency_max_s": max(latencies, default=None),
        "stop_reasons": dict(Counter(r["stop_reason"] or _FAILED for r in records).most_common()),
        "unapproved_tickets": sum(r["unapproved_tickets"] for r in records),
        "rejections": {
            "expected": len(rejections), "asked": len(asked),
            "respected": sum(not r["tickets_created"] for r in asked),
        },
    }


def _repetitions(records: list[dict], system: str, planned_cases: int, repeat: int) -> dict:
    """Cada repetición, y la media y el rango de las que corrieron todos los casos.

    Una a medias no entra en el rango: tiene otros casos y su tasa no se puede comparar.
    """
    groups = defaultdict(list)
    for record in records:
        groups[record["repetition"]].append(record)
    runs = [
        {"repetition": n, "complete": len(group) == planned_cases, **_metrics(group, system)}
        for n, group in sorted(groups.items())
    ]
    complete = [run for run in runs if run["complete"]]
    summary: dict = {"planned": repeat, "complete": len(complete), "runs": runs}
    for name in ("routing", "success", "common_success"):
        rates = [run[name] / run["cases"] for run in complete if run[name] is not None]
        summary[name] = {"mean": _mean(rates), "min": min(rates), "max": max(rates)} if rates else None
    return summary


def compare(records: list[dict], systems: Sequence[str]) -> dict[str, dict]:
    """Las métricas de cada sistema, solo con los casos que corrieron todos: si no, no son comparables."""
    done = [{(r["repetition"], r["id"]) for r in records if r["system"] == name} for name in systems]
    paired = set.intersection(*done)
    return {
        name: _metrics(
            [r for r in records if r["system"] == name and (r["repetition"], r["id"]) in paired], name
        )
        for name in systems
    }


def summarize(records: list[dict], system: str, *, planned_cases: int, repeat: int) -> dict:
    """`planned_cases`: los que tenía que correr ese sistema en cada una de las `repeat` repeticiones."""
    records = [r for r in records if r["system"] == system]
    misses = defaultdict(list)
    if system == "graph":
        for r in records:
            if r["checks"].get("route") is not True:
                misses[route_name(r["expected_route"]), route_name(r["route"])].append(r["id"])
    types = dict.fromkeys(r["type"] for r in records)
    return {
        "total": _metrics(records, system),
        "by_type": {kind: _metrics([r for r in records if r["type"] == kind], system) for kind in types},
        "repetitions": _repetitions(records, system, planned_cases, repeat),
        "routing_misses": [
            {"expected": expected, "obtained": obtained, "count": len(ids), "ids": sorted(set(ids))}
            for (expected, obtained), ids in sorted(misses.items(), key=lambda item: -len(item[1]))
        ],
    }


# Markdown.


def _cell(value) -> str:
    """Una celda: lo que escribió un modelo no puede romper la tabla."""
    return " ".join(str(value).split()).replace("|", "\\|")


def _table(header: list[str], rows: list[list]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return ["| " + " | ".join(_cell(c) for c in line) + " |" for line in lines] + [""]


def _rate(right: int | None, total: int) -> str:
    return "no aplica" if right is None else f"{right}/{total} ({right / total:.0%})" if total else "—"


def _number(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _counts(counts: dict) -> str:
    return ", ".join(f"{name}: {n}" for name, n in counts.items()) or "—"


def _range(stats: dict | None) -> str:
    if not stats:
        return "—"
    return f"{stats['mean']:.1%} ({stats['min']:.1%} a {stats['max']:.1%})"


def _config_lines(config: dict) -> list[str]:
    models = ", ".join(f"{role} `{model}`" for role, model in config["models"].items())
    filters = [f"tipo `{config['type']}`"] if config["type"] else []
    filters += [f"primeros {config['limit']}"] if config["limit"] else []
    mode = {"parallel": "en paralelo", "sequential": "en secuencia"}.get(config["mode"], "no aplica")
    return [
        f"- Inicio: {config['started_at']}",
        f"- Commit: `{config['commit']}`" + (" **con cambios sin commitear**" if config["dirty_tree"] else ""),
        f"- Modelos: {models}",
        f"- Especialistas del grafo: {mode}. Concurrencia: {config['concurrency']}. "
        f"Repeticiones: {config['repeat']}",
        f"- Casos: {', '.join(filters) or 'el dataset completo'}. Tope de costo: USD {config['max_cost_usd']}",
        "",
    ]


def _success(right: int | None, total: int) -> str:
    """Sin juez no hay tasa de éxito, aunque hayan pasado todos los controles."""
    return "sin juez" if right is None and total else _rate(right or 0, total)


def _with_n(value: str, metrics: dict) -> str:
    return f"{value} (n={metrics['measured']})"


def _code_checks(name: str, metrics: dict, judged: bool) -> list[tuple[str, object]]:
    """Las columnas de control de una tabla: los errores del juez o, si no hubo, los controles de código.

    `checks_passed` del grafo incluye la ruta: solo `common_checks_passed` se puede comparar entre sistemas.
    """
    if judged:
        return [("Errores del juez", metrics["judge_errors"])]
    columns = [("Controles, misma regla", _rate(metrics["common_checks_passed"], metrics["cases"]))]
    if name == "graph":
        columns.append(("Controles, con la ruta", _rate(metrics["checks_passed"], metrics["cases"])))
    return columns


def _comparison(totals: dict[str, dict], judged: bool, partial: bool) -> list[str]:
    def row(label: str, value) -> list:
        return [label, *(value(metrics) for metrics in totals.values())]

    rows = [
        row("Casos", lambda m: m["cases"]),
        row("Routing accuracy", lambda m: _rate(m["routing"], m["cases"])),
        row("Éxito completo", lambda m: _success(m["success"], m["cases"])),
        row("**Éxito común, sin mirar la ruta**", lambda m: _success(m["common_success"], m["cases"])),
    ]
    if judged:
        rows.append(row("Errores del juez (no cuentan como éxito)", lambda m: m["judge_errors"]))
    else:
        rows.append(row(
            f"**Controles de código, {'misma regla para los dos' if len(totals) > 1 else 'sin mirar la ruta'}**",
            lambda m: _rate(m["common_checks_passed"], m["cases"]),
        ))
        if "graph" in totals:
            rows.append(["Controles de código del grafo, con la ruta", *(
                _rate(m["checks_passed"] if name == "graph" else None, m["cases"]) for name, m in totals.items()
            )])
    rows += [
        row("Pasos promedio", lambda m: _with_n(_number(m["steps_mean"]), m)),
        row("Costo por consulta (USD)", lambda m: _with_n(_number(m["cost_mean_usd"], 5), m)),
        row("Costo total de los agentes (USD)", lambda m: _number(m["cost_total_usd"], 4)),
        row("Costo del juez, aparte (USD)", lambda m: _number(m["judge_cost_usd"], 4)),
        row("Latencia p50 / p95 (s)", lambda m: _with_n(
            f"{_number(m['latency_p50_s'])} / {_number(m['latency_p95_s'])}", m
        )),
        row("`stop_reason`", lambda m: _counts(m["stop_reasons"])),
        row("Tickets creados sin aprobación", lambda m: m["unapproved_tickets"]),
        row("Rechazos respetados", lambda m: _rejections(m["rejections"])),
    ]
    lines = ["## Total", ""]
    if partial:
        [cases] = {m["cases"] for m in totals.values()}
        lines += [
            f"**La corrida quedó incompleta: esta tabla usa solo los casos que corrieron los dos sistemas ({cases}).** "
            "Las de cada sistema, más abajo, usan todos los suyos.", "",
        ]
    return [*lines, *_table(["", *(SYSTEM_NAMES[name] for name in totals)], rows)]


def _rejections(counts: dict) -> str:
    if not counts["expected"]:
        return "sin casos"
    unasked = counts["expected"] - counts["asked"]
    return f"{counts['respected']} de {counts['asked']}" + (
        f"; en {unasked} no se llegó a preguntar" if unasked else ""
    )


def _notes(config: dict) -> list[str]:
    notes = []
    if config["judge"]:
        notes.append(
            "El éxito exige que pasen todos los controles de código (herramientas, `stop_reason`, base de tickets y "
            "confirmaciones) y que el juez no encuentre faltantes ni contradicciones. El completo del grafo exige "
            "además la ruta."
        )
    else:
        notes.append(
            "Corrida sin juez: no se revisó el contenido de las respuestas, así que no hay tasa de éxito. Los "
            "controles de código miran herramientas, `stop_reason`, base de tickets y confirmaciones."
        )
    if len(config["systems"]) == 1:
        pass  # no hay con qué comparar
    elif not config["judge"]:
        notes.append(
            "El agente único no rutea. Para comparar los dos sistemas vale la fila de controles con la misma regla "
            "para los dos: no mira la ruta y, en fuera de alcance, acepta tanto `respuesta` como `fuera_de_alcance`. La del "
            "grafo con la ruta es más estricta: exige además la ruta esperada y cortar con `fuera_de_alcance` en esos "
            "casos."
        )
    else:
        notes.append(
            "El agente único no rutea. Para comparar los dos sistemas vale el éxito común, con la misma regla para "
            "ambos: no mira la ruta y, en fuera de alcance, acepta tanto `respuesta` como `fuera_de_alcance`; si la "
            "respuesta declinó como corresponde lo decide el juez. El éxito completo del grafo sí exige "
            "`fuera_de_alcance` en esos casos."
        )
    notes.append(
        "`n` son los casos que llegaron a empezar. Los demás cuentan como fallados, pero no tienen pasos, costo ni "
        "latencia."
    )
    notes.append(
        "Los costos suman lo que informan los proveedores. Una llamada que se cortó sin respuesta pudo haberse "
        "cobrado y no pudo contarse."
    )
    if config["concurrency"] > 1:
        notes.append(
            f"**Las latencias no valen como medición:** se corrió con concurrencia {config['concurrency']} y las "
            "búsquedas de casos distintos se esperan entre sí. Para medirlas, usar `--concurrency 1`."
        )
    return [f"> {note}\n>" for note in notes[:-1]] + [f"> {notes[-1]}", ""]


def _by_type(name: str, summary: dict, judged: bool) -> list[str]:
    """Con tan pocos casos por tipo un p95 no dice nada: va el máximo."""
    rows = []
    for kind, m in [*summary["by_type"].items(), ("**total**", summary["total"])]:
        cases = m["cases"]
        rows.append([
            kind, cases,
            *([_rate(m["routing"], cases), _success(m["success"], cases)] if name == "graph" else []),
            _success(m["common_success"], cases),
            *(value for _, value in _code_checks(name, m, judged)),
            m["measured"], _number(m["steps_mean"]), _number(m["cost_mean_usd"], 5), _number(m["cost_total_usd"], 4),
            f"{_number(m['latency_p50_s'])} / {_number(m['latency_max_s'])}", _counts(m["stop_reasons"]),
        ])
    header = [
        "Tipo", "Casos", *(["Routing", "Éxito completo"] if name == "graph" else []), "Éxito común",
        *(label for label, _ in _code_checks(name, summary["total"], judged)), "n", "Pasos",
        "USD por consulta", "USD total",
        "p50 / máx. (s)", "stop_reason",
    ]
    return ["### Por tipo", "", *_table(header, rows)]


def _by_repetition(name: str, stats: dict, judged: bool) -> list[str]:
    excluded = stats["planned"] - stats["complete"]
    lines = [f"### Variación entre {stats['planned']} repeticiones", ""]
    if excluded:
        lines += [
            "La media y el rango usan solo las repeticiones que corrieron todos los casos "
            f"({stats['complete']}). Excluidas: {excluded}.", "",
        ]
    graph = name == "graph"
    full, common = (_range(stats[key]) if judged else "sin juez" for key in ("success", "common_success"))
    lines += _table(["Métrica", "Media (rango)"], [
        *([["Routing accuracy", _range(stats["routing"])], ["Éxito completo", full]]
          if graph else []),
        ["Éxito común, sin mirar la ruta", common],
    ])
    header = [
        "Repetición", "Completa", "Casos", *(["Routing", "Éxito completo"] if graph else []), "Éxito común",
        *(label for m in stats["runs"][:1] for label, _ in _code_checks(name, m, judged)), "n", "Pasos",
        "USD por consulta", "USD total", "Latencia p50 (s)",
    ]
    return lines + _table(header, [
        [
            m["repetition"], "sí" if m["complete"] else "no", m["cases"],
            *([_rate(m["routing"], m["cases"]), _success(m["success"], m["cases"])] if graph else []),
            _success(m["common_success"], m["cases"]),
            *(value for _, value in _code_checks(name, m, judged)), m["measured"], _number(m["steps_mean"]),
            _number(m["cost_mean_usd"], 5), _number(m["cost_total_usd"], 4), _number(m["latency_p50_s"]),
        ]
        for m in stats["runs"]
    ])


def _case_name(record: dict, repeat: int) -> str:
    return f"{record['id']} (rep. {record['repetition']})" if repeat > 1 else record["id"]


def _system_section(name: str, summary: dict, records: list[dict], repeat: int, judged: bool) -> list[str]:
    records = [r for r in records if r["system"] == name]
    lines = [f"## {SYSTEM_NAMES[name]}", "", *_by_type(name, summary, judged)]
    if repeat > 1:
        lines += _by_repetition(name, summary["repetitions"], judged)
    if summary["routing_misses"]:
        lines += ["### Errores de ruta", ""]
        lines += _table(["Esperada", "Obtenida", "Veces", "Casos"], [
            [m["expected"], m["obtained"], m["count"], ", ".join(m["ids"])] for m in summary["routing_misses"]
        ])
    lines += ["### Casos fallados", ""]
    failed = [r for r in records if r["reasons"]]
    lines += _table(["Caso", "Tipo", "Motivo", "trace_id"], [
        [_case_name(r, repeat), r["type"], "; ".join(r["reasons"]), r["trace_id"] or "—"] for r in failed
    ]) if failed else ["Ninguno.", ""]
    extra = [r for r in records if r["extra_tools"]]
    if extra:
        lines += ["### Herramientas de más", "", "No hacen fallar el caso.", ""]
        lines += _table(["Caso", "Herramientas"], [
            [_case_name(r, repeat), ", ".join(r["extra_tools"])] for r in extra
        ])
    unsupported = [r for r in records if r["verdict"] and r["verdict"]["unsupported"]]
    if unsupported:
        lines += [
            "### Datos que no están en la respuesta esperada", "",
            "Los anotó el juez para revisarlos a mano: pueden ser correctos. No cambian el éxito.", "",
        ]
        lines += _table(["Caso", "Datos"], [
            [_case_name(r, repeat), "; ".join(r["verdict"]["unsupported"])] for r in unsupported
        ])
    return lines


def _spent_lines(data: dict) -> list[str]:
    """El gasto real. La tabla puede no sumarlo: la prueba previa del juez no es de ningún sistema."""
    line = f"Gasto de toda la corrida: USD {_number(data['spent_usd'], 4)}"
    if data["config"]["judge"]:
        line += f", con USD {_number(data['judge_check_usd'], 4)} de la prueba previa del juez"
    if not data["complete"]:
        line += ". Incluye lo gastado en casos que no entran en la tabla"
    return [f"{line}.", ""]


def to_markdown(data: dict) -> str:
    config, summary = data["config"], data["summary"]
    lines = ["# Resultados de las evals", ""]
    if not data["complete"]:
        lines += [
            f"**CORRIDA INCOMPLETA:** {data['incomplete_reason']}. Se ejecutaron {len(data['cases'])} de "
            f"{config['planned_cases']} casos: las tasas son solo de esos.", "",
        ]
    partial = not data["complete"] and len(config["systems"]) > 1
    lines += _config_lines(config) + _comparison(data["comparison"], config["judge"], partial)
    lines += _spent_lines(data) + _notes(config)
    for name, one in summary.items():
        lines += _system_section(name, one, data["cases"], config["repeat"], config["judge"])
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rehace la tabla de una corrida guardada, sin ejecutar nada.")
    parser.add_argument("results", type=Path, metavar="RESULTADOS.json")
    path = parser.parse_args(argv).results
    if path.suffix != ".json":
        print("error: tiene que ser el .json de una corrida", file=sys.stderr)
        return 2
    try:
        table = to_markdown(json.loads(path.read_text(encoding="utf-8")))
    except OSError as e:
        print(f"error: no se pudo leer: {e.strerror}", file=sys.stderr)
        return 2
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"error: no es el resultado de una corrida: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    path.with_suffix(".md").write_text(table, encoding="utf-8")
    print(path.with_suffix(".md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
