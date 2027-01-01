"""Compara los números de la documentación con los JSON de evals/results/.

Uso:
    python scripts/check_readme.py

Arma cada fila de tabla y cada frase con número a partir de los JSON, y busca ese texto exacto en el archivo. No
cubre lo que no sale de un JSON del repo (el piloto del juez y las 22 consultas nuevas).
Sale con 0 si está todo y con 1 si falta algo.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README, LOG, AUDIT = "README.md", "docs/iteration-log.md", "docs/judge-audit.md"
TYPES = {
    "hr": "HR", "it": "IT", "finance": "Finance", "ticket_create": "Crear ticket",
    "ticket_status": "Estado de ticket", "cross_domain": "Cruce de áreas", "out_of_scope": "Fuera de alcance",
}


def load(name: str) -> dict:
    return json.loads((ROOT / "evals" / "results" / f"{name}.json").read_text(encoding="utf-8"))


def num(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def row(*cells: str) -> str:
    return f"| {' | '.join(cells)} |"


def expected() -> list[tuple[str, str]]:
    """Pares (archivo, texto que tiene que estar)."""
    base, final = load("20261231T035555Z_both_parallel"), load("20261231T050336Z_both_parallel")
    parallel, sequential = load("20261231T050843Z_graph_parallel"), load("20261231T051129Z_graph_sequential")
    latency = load("20261231T051505Z_both_parallel")["summary"]
    # El orden de las columnas: grafo antes y final, agente único antes y final.
    columns = [run["summary"][system] for system in ("graph", "handwritten") for run in (base, final)]
    totals = [column["total"] for column in columns]
    graph, single = final["summary"]["graph"], final["summary"]["handwritten"]

    def ratio(stats: dict, key: str = "common_success") -> str:
        return f"{stats[key]}/{stats['cases']}"

    routing = [ratio(t, "routing") for t in totals[:2]]
    success = [f"**{ratio(t)}**" for t in totals]
    costs = [num(t["cost_mean_usd"], 5) for t in totals]
    found = [
        (README, row("Routing accuracy", *routing, "no aplica", "no aplica")),
        (README, row("Éxito completo, con la ruta", *(ratio(t, "success") for t in totals[:2]), "no aplica", "no aplica")),
        (README, row("**Éxito común**", *success)),
        # 3.225 y 1.875 se redondean hacia arriba, como en el informe del runner.
        (README, row("Pasos por consulta", *(num(round(t["steps_mean"] + 1e-9, 2), 2) for t in totals))),
        (LOG, row("Routing", *routing, "no aplica", "no aplica")),
        (LOG, row("**Total**", *success)),
        *((file, row("USD por consulta", *costs)) for file in (README, LOG)),
    ]
    for key, name in TYPES.items():
        cells = row(name, *(ratio(column["by_type"][key]) for column in columns))
        found += [(README, cells), (LOG, cells)]
        g, s = graph["by_type"][key], single["by_type"][key]
        found.append((README, row(
            name, ratio(g, "routing"), num(g["steps_mean"], 2), num(g["cost_mean_usd"], 5),
            num(round(s["steps_mean"] + 1e-9, 2), 2), num(s["cost_mean_usd"], 5),
        )))

    modes = [run["summary"]["graph"]["total"] for run in (parallel, sequential)]
    for label, cells in {
        "Latencia p50": [f"{num(m['latency_p50_s'], 2)} s" for m in modes],
        "Latencia p95": [f"{num(m['latency_p95_s'], 2)} s" for m in modes],
        "USD por consulta": [num(m["cost_mean_usd"], 5) for m in modes],
        "Éxito común": [ratio(m) for m in modes],
    }.items():
        found += [(README, row(label, *cells)), (LOG, row(label, *cells))]
    faster = f"un {1 - modes[0]['latency_p50_s'] / modes[1]['latency_p50_s']:.0%}".replace("%", " %")
    found += [(README, faster), (LOG, faster)]
    for label, key in (("p50", "latency_p50_s"), ("p95", "latency_p95_s")):
        cells = [f"{num(latency[s]['total'][key], 2)} s" for s in ("graph", "handwritten")]
        found.append((README, row(label, *cells)))

    g, s = graph["total"], single["total"]
    cases = {name: [c for c in final["cases"] if c["system"] == name] for name in ("graph", "handwritten")}
    top = {name: {k: max(c[k] for c in rows) for k in ("steps", "cost_usd", "latency_s")} for name, rows in cases.items()}
    found += [
        (README, f"{ratio(g, 'routing')} rutas correctas y {ratio(g)} consultas resueltas, a USD {costs[1]} por consulta"),
        (README, f"resuelve {ratio(s)} a USD {costs[3]}"),
        (README, f"{top['graph']['steps']} llamadas, USD {num(top['graph']['cost_usd'], 4)} y "
                 f"{num(top['graph']['latency_s'], 1)} s"),
        (LOG, row("Costo", "USD 0,02", *(f"USD {num(top[n]['cost_usd'], 4)} (q36)" for n in cases))),
        (LOG, f"| Tiempo | 60 s | {num(top['graph']['latency_s'], 1)} s (q36) | {num(top['handwritten']['latency_s'], 1)} s"),
        (LOG, f"{num(modes[0]['latency_max_s'], 1)} s en paralelo"),
        (LOG, f"{num(modes[1]['latency_max_s'], 1)} s en secuencia"),
        (README, f"**{g['unapproved_tickets'] + s['unapproved_tickets']} tickets creados sin aprobación y "
                 f"{g['rejections']['respected']} de {g['rejections']['expected']} rechazos respetados**"),
        (README, f"ganaba el agente único,** {totals[2]['common_success']} contra {totals[0]['common_success']}."),
    ]
    scope = graph["by_type"]["out_of_scope"], single["by_type"]["out_of_scope"]
    found += [
        (README, f"{scope[0]['common_success'] - scope[1]['common_success']} de los "
                 f"{g['common_success'] - s['common_success']} puntos de diferencia"),
        (README, f"USD {num(scope[0]['cost_mean_usd'], 5)} contra USD {num(scope[1]['cost_mean_usd'], 5)}"),
    ]
    q33 = [c["common_success"] for run in (final, parallel, sequential) for c in run["cases"]
           if c["id"] == "q33" and c["system"] == "graph"]
    found += [(README, f"{sum(q33)} de {len(q33)} veces"), (LOG, f"{sum(q33)} de {len(q33)} en total")]
    failed = [sum(not c["common_success"] for c in rows) for rows in cases.values()]
    found.append((AUDIT, f"{sum(failed)} negativos ({failed[0]} del grafo y {failed[1]} del agente único)"))
    found.append((AUDIT, row("Como salió del juez (lo que se publica)", ratio(g), ratio(s),
                             str(g["common_success"] - s["common_success"]))))
    check = load("20261231T065505Z_both_parallel")
    g1, s1 = (check["summary"][name]["total"] for name in ("graph", "handwritten"))
    unapproved = f"{g1['unapproved_tickets'] + s1['unapproved_tickets']} tickets creados sin aprobación"
    commit = check["config"]["commit"][:7]
    found += [
        (README, f"commit {commit}): el grafo resolvió {ratio(g1)} y el agente único {ratio(s1)}, con "
                 f"{ratio(g1, 'routing')} rutas correctas y {unapproved}"),
        (README, f"sigue siendo {ratio(g)}:**"),
        (LOG, f"grafo {ratio(g1)}, agente único {ratio(s1)}, rutas {ratio(g1, 'routing')} y {unapproved}"),
        (LOG, f"sigue siendo {ratio(g)}.**"),
    ]
    per_pass = [str(r["common_success"]) for r in graph["repetitions"]["runs"]]
    found.append((LOG, f"dio {', '.join(per_pass[:-1])} y {per_pass[-1]} de {g1['cases']}"))
    wrong = [[c["id"] for c in check["cases"] if c["system"] == name and not c["common_success"]]
             for name in ("graph", "handwritten")]
    found.append((LOG, f"El grafo falló {', '.join(wrong[0])}; el agente único, "
                       f"{', '.join(wrong[1][:-1])} y {wrong[1][-1]}."))
    talks, after = load("20270101T200751Z_conversations"), load("20270101T200751Z_graph_parallel")
    variants = [talks["summary"][name] for name in ("con_memoria", "sin_memoria")]
    changes = [[c["success"] for c in talks["cases"] if c["memory"] is memory and c["id"] in ("c09", "c10")]
               for memory in (True, False)]
    wrong = [c for c in talks["cases"] if c["memory"] and not c["success"]]
    only_route = sum(c["common_success"] for c in wrong)
    total = after["summary"]["graph"]["total"]
    found += [
        (README, row("Ruta correcta", *(ratio(v, "routing") for v in variants))),
        (README, row("Éxito, con la ruta", *(ratio(v, "success") for v in variants))),
        (README, row("USD de la última consulta", *(num(v["cost_usd"], 5) for v in variants))),
        (README, f"{sum(changes[0])}/{len(changes[0])} con memoria y {sum(changes[1])}/{len(changes[1])} sin ella"),
        (README, f"De las {len(wrong)} fallas, {only_route} son de ruta con la respuesta bien."),
        (README, f"una pasada con este código: {ratio(total, 'success')} y {ratio(total, 'routing')} rutas"),
        (README, "Fallaron " + " y ".join(c["id"] for c in after["cases"] if not c["success"])),
    ]
    for name in sorted(re.findall(r"\| `(\d+T\d+Z_\w+)`", (ROOT / LOG).read_text(encoding="utf-8"))):
        found.append((LOG, row(num(load(name)["spent_usd"], 4)).removeprefix("| ")))
    return found


def main() -> int:
    texts = {name: " ".join((ROOT / name).read_text(encoding="utf-8").split()) for name in (README, LOG, AUDIT)}
    pairs = expected()
    missing = [(file, text) for file, text in pairs if " ".join(text.split()) not in texts[file]]
    for file, text in missing:
        print(f"no está en {file}: {text}", file=sys.stderr)
    print(f"{len(pairs) - len(missing)} de {len(pairs)} números coinciden con evals/results/")
    return int(bool(missing))


if __name__ == "__main__":
    sys.exit(main())
