"""Resumen y tabla en Markdown de una corrida de evals."""

from collections import Counter, defaultdict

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
    cost = sum(r["cost_usd"] for r in records)
    return {
        "cases": len(records),
        "routing": sum(r["checks"].get("route") is True for r in records) if system == "graph" else None,
        "success": sum(r["success"] for r in records),
        "common_success": sum(r["common_success"] for r in records),
        "judge_errors": sum(r["judge_error"] is not None for r in records),
        "steps_mean": _mean([r["steps"] for r in records]),
        "cost_mean_usd": cost / len(records) if records else None,
        "cost_total_usd": cost,
        "judge_cost_usd": sum(r["judge_cost_usd"] for r in records),
        "latency_p50_s": percentile([r["latency_s"] for r in records], 50),
        "latency_p95_s": percentile([r["latency_s"] for r in records], 95),
        "stop_reasons": dict(Counter(r["stop_reason"] or _FAILED for r in records).most_common()),
        "unapproved_tickets": sum(r["unapproved_tickets"] for r in records),
        "rejections": {
            "expected": len(rejections), "asked": len(asked),
            "respected": sum(not r["tickets_created"] for r in asked),
        },
    }


def _repetitions(records: list[dict], system: str) -> dict:
    """Media y rango de cada tasa entre repeticiones."""
    groups = defaultdict(list)
    for record in records:
        groups[record["repetition"]].append(record)
    runs = [_metrics(group, system) for group in groups.values()]
    names = ["success", "common_success", *(["routing"] if system == "graph" else [])]
    summary: dict = {"count": len(runs)}
    for name in names if runs else []:
        rates = [run[name] / run["cases"] for run in runs]
        summary[name] = {"mean": _mean(rates), "min": min(rates), "max": max(rates)}
    return summary


def summarize(records: list[dict], system: str) -> dict:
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
        "repetitions": _repetitions(records, system),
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
        return "no aplica"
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


def _comparison(summary: dict[str, dict], judged: bool) -> list[str]:
    totals = {name: s["total"] for name, s in summary.items()}

    def row(label: str, value) -> list:
        return [label, *(value(name, total) for name, total in totals.items())]

    full = "Éxito completo" if judged else "Controles de código, con la ruta"
    common = "Éxito común, sin mirar la ruta" if judged else "Controles de código, sin la ruta"
    rows = [
        row("Casos ejecutados", lambda _, t: t["cases"]),
        row("Routing accuracy", lambda _, t: _rate(t["routing"], t["cases"])),
        row(full, lambda name, t: _rate(t["success"] if name == "graph" else None, t["cases"])),
        row(f"**{common}**", lambda _, t: _rate(t["common_success"], t["cases"])),
        row("Errores del juez (no cuentan como éxito)", lambda _, t: t["judge_errors"] if judged else "sin juez"),
        row("Pasos promedio", lambda _, t: _number(t["steps_mean"])),
        row("Costo por consulta (USD)", lambda _, t: _number(t["cost_mean_usd"], 5)),
        row("Costo total de los agentes (USD)", lambda _, t: _number(t["cost_total_usd"], 4)),
        row("Costo del juez, aparte (USD)", lambda _, t: _number(t["judge_cost_usd"], 4)),
        row("Latencia p50 / p95 (s)", lambda _, t: _latency(t)),
        row("`stop_reason`", lambda _, t: _counts(t["stop_reasons"])),
        row("Tickets creados sin aprobación", lambda _, t: t["unapproved_tickets"]),
        row("Rechazos respetados", lambda _, t: _rejections(t["rejections"])),
    ]
    return ["## Total", "", *_table(["", *(SYSTEM_NAMES[name] for name in totals)], rows)]


def _latency(metrics: dict) -> str:
    return f"{_number(metrics['latency_p50_s'])} / {_number(metrics['latency_p95_s'])}"


def _rejections(counts: dict) -> str:
    if not counts["expected"]:
        return "sin casos"
    unasked = counts["expected"] - counts["asked"]
    return f"{counts['respected']} de {counts['asked']}" + (
        f"; en {unasked} no se llegó a preguntar" if unasked else ""
    )


def _notes(config: dict, systems: list[str]) -> list[str]:
    notes = []
    if config["judge"]:
        notes.append(
            "El éxito exige que pasen todos los controles de código (herramientas, `stop_reason`, base de tickets y "
            "confirmaciones) y que el juez no encuentre faltantes ni contradicciones."
        )
    else:
        notes.append("Corrida sin juez: no se revisó el contenido de las respuestas, así que no hay tasa de éxito.")
    if "handwritten" in systems:
        notes.append(
            "El agente único no rutea. Para comparar los dos sistemas vale solo la fila sin la ruta. En fuera de "
            "alcance, el grafo tiene que cortar con `fuera_de_alcance` y del agente único se acepta `respuesta`: "
            "si estuvo bien lo decide el juez."
        )
    if config["concurrency"] > 1:
        notes.append(
            f"**Las latencias no valen como medición:** se corrió con concurrencia {config['concurrency']} y las "
            "búsquedas de casos distintos se esperan entre sí. Para medirlas, usar `--concurrency 1`."
        )
    return [f"> {note}\n>" for note in notes[:-1]] + [f"> {notes[-1]}", ""]


def _rate_names(judged: bool) -> tuple[str, str]:
    """Cómo se llaman las dos tasas: sin juez no son un éxito, solo los controles de código."""
    return ("Éxito", "Éxito común, sin la ruta") if judged else ("Controles", "Controles, sin la ruta")


def _by_type(name: str, summary: dict, judged: bool) -> list[str]:
    rows = [
        [
            kind, m["cases"], _rate(m["routing"], m["cases"]), _rate(m["success"], m["cases"]),
            _rate(m["common_success"], m["cases"]), _number(m["steps_mean"]), _number(m["cost_mean_usd"], 5),
            _number(m["cost_total_usd"], 4), _latency(m), _counts(m["stop_reasons"]),
        ]
        for kind, m in [*summary["by_type"].items(), ("**total**", summary["total"])]
    ]
    header = [
        "Tipo", "Casos", "Routing", *_rate_names(judged), "Pasos", "USD por consulta", "USD total",
        "p50 / p95 (s)", "stop_reason",
    ]
    if name != "graph":  # sin ruta, el completo y el común son lo mismo
        header.pop(3), header.pop(2)
        rows = [row[:2] + row[4:] for row in rows]
    return ["### Por tipo", "", *_table(header, rows)]


def _case_name(record: dict, repeat: int) -> str:
    return f"{record['id']} (rep. {record['repetition']})" if repeat > 1 else record["id"]


def _system_section(name: str, summary: dict, records: list[dict], repeat: int, judged: bool) -> list[str]:
    records = [r for r in records if r["system"] == name]
    lines = [f"## {SYSTEM_NAMES[name]}", "", *_by_type(name, summary, judged)]
    if repeat > 1:
        stats, (full, common) = summary["repetitions"], _rate_names(judged)
        lines += [f"### Variación entre {stats['count']} repeticiones", ""]
        lines += _table(["Métrica", "Media (rango)"], [
            ["Routing accuracy", _range(stats.get("routing"))],
            *([[full, _range(stats.get("success"))]] if name == "graph" else []),
            [common, _range(stats.get("common_success"))],
        ])
    if summary["routing_misses"]:
        lines += ["### Errores de ruta", ""]
        lines += _table(["Esperada", "Obtenida", "Veces", "Casos"], [
            [m["expected"], m["obtained"], m["count"], ", ".join(m["ids"])] for m in summary["routing_misses"]
        ])
    lines += ["### Casos fallados", ""]
    failed = [r for r in records if not r["success"]]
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


def to_markdown(data: dict) -> str:
    config, summary = data["config"], data["summary"]
    lines = ["# Resultados de las evals", ""]
    if not data["complete"]:
        lines += [
            f"**CORRIDA INCOMPLETA:** {data['incomplete_reason']}. Se ejecutaron {len(data['cases'])} de "
            f"{config['planned_cases']} casos: las tasas son solo de esos.", "",
        ]
    lines += _config_lines(config) + _comparison(summary, config["judge"]) + _notes(config, config["systems"])
    for name, one in summary.items():
        lines += _system_section(name, one, data["cases"], config["repeat"], config["judge"])
    return "\n".join(lines).rstrip() + "\n"
