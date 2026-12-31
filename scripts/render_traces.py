"""Arma docs/traces/README.md: el árbol de cada traza exportada, para leerla sin levantar Langfuse.

Uso: python scripts/render_traces.py

Todo sale de los JSON de docs/traces/; no llama a Langfuse ni a ningún modelo.
"""

import json
from datetime import datetime
from pathlib import Path

TRACES = Path(__file__).resolve().parent.parent / "docs" / "traces"
CASES = [
    ("574ad5a331ac9fdfc3b57ecc04589938", "Cruce de tres áreas (q36)"),
    ("e4e8cbdd0c0009213ea6c26707d18902", "Crear ticket, aprobado (q25)"),
    ("6ec2ca59edb9850dbfb26cf0d4672a23", "Una falla (q33)"),
    ("52d62e4a9ab03137cee01f63e67bfeb2", "Estado de ticket (q31)"),
    ("dc14f1303e6aa4ab91eab6c424e32549", "HR (q07)"),
    ("243dbf5bc55f7a025675d86cdf0ac512", "IT (q13)"),
    ("006cbe52bbf63a0f5cfb69c70c65261c", "Finance (q17)"),
    ("0951a27583a470bff221dba2323b382d", "Fuera de alcance (q39)"),
]
INTRO = """# Trazas de demostración

Ocho trazas de la corrida final del grafo, exportadas de Langfuse. Cada árbol muestra ruta, agentes, llamadas al modelo,
herramientas, pasos y costo. El JSON enlazado tiene además los prompts, las entradas y las salidas completas.

- **Inicio** se cuenta desde que empieza la consulta: los especialistas que arrancan juntos corren en paralelo.
- **`reanudar`** es la segunda parte de una consulta que esperó la confirmación de la persona. Sus pasos y su costo son los
  de toda la consulta.

Este archivo lo genera `python scripts/render_traces.py` a partir de los JSON: no se edita a mano. Para navegar trazas en
la web de Langfuse, ver [`infra/langfuse/README.md`](../../infra/langfuse/README.md).
"""


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _short(value: object, limit: int = 90) -> str:
    text = " ".join((value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _detail(obs: dict) -> str:
    meta = obs.get("metadata") or {}
    parts = []
    if obs["type"] == "GENERATION":
        usage = obs["usageDetails"]
        parts.append(f"{usage['input']} + {usage['output']} tokens, USD {obs['totalCost']:.6f}")
    elif obs["type"] in ("TOOL", "RETRIEVER") or obs["name"] == "confirmacion":
        parts.append(_short(obs.get("input") or ""))
    elif obs["name"] == "router":
        parts.append(f"ruta {_short(obs['output'])}")
    if "steps" in meta:
        parts.append(f"{meta['steps']} {'paso' if meta['steps'] == 1 else 'pasos'}, USD {meta['cost_usd']:.6f}, {meta['stop_reason']}")
    if obs["name"] == "confirmacion" and obs.get("output"):
        parts.append("aprobado" if obs["output"]["approved"] else "rechazado")
    if meta.get("paused"):
        parts.append("en pausa")
    return " · ".join(parts)


def _tree(observations: list[dict]) -> list[str]:
    start = min(_time(o["startTime"]) for o in observations)
    lines = []

    def add(parent: str | None, prefix: str) -> None:
        children = sorted(
            (o for o in observations if o.get("parentObservationId") == parent), key=lambda o: o["startTime"]
        )
        for i, obs in enumerate(children):
            last = i == len(children) - 1
            branch = "" if parent is None else ("└── " if last else "├── ")
            begin = (_time(obs["startTime"]) - start).total_seconds()
            took = (_time(obs["endTime"]) - _time(obs["startTime"])).total_seconds()
            lines.append(f"{begin:5.2f}s {took:5.2f}s  {prefix}{branch}{obs['name']}  {_detail(obs)}".rstrip())
            add(obs["id"], prefix if parent is None else prefix + ("    " if last else "│   "))

    add(None, "")
    if len(lines) != len(observations):
        raise SystemExit("hay observaciones sin padre en la traza")
    return lines


def main() -> None:
    parts = [INTRO]
    for trace_id, title in CASES:
        observations = json.loads((TRACES / f"{trace_id}.json").read_text(encoding="utf-8"))["observations"]
        roots = sorted((o for o in observations if not o.get("parentObservationId")), key=lambda o: o["startTime"])
        answer = "\n".join(f"> {line}".rstrip() for line in str(roots[-1]["output"]).strip().splitlines())
        tree = "\n".join(_tree(observations))
        parts.append(
            f"## {title}\n\n**Consulta:** {roots[0]['input']}\n\n"
            f"```text\ninicio  duró  observación\n{tree}\n```\n\n"
            f"**Respuesta:**\n\n{answer}\n\nTraza completa: [`{trace_id}.json`]({trace_id}.json)\n"
        )
    (TRACES / "README.md").write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    main()
