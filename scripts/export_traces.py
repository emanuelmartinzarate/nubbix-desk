"""Exporta trazas de Langfuse a JSON: un archivo por traza, con todas sus observaciones.

Uso:
    python scripts/export_traces.py --trace-id ID [--trace-id ID ...] --out docs/traces/

Sirve igual para el Langfuse local y el de la nube: usa LANGFUSE_HOST y las claves de la configuración.
Langfuse tarda en mostrar lo que recibe: se espera hasta que la traza esté completa, con un tope (--wait).
No se escribe una traza incompleta ni una con el email de alguien que no sea de la demo.

Códigos de salida: 0 si se exportaron todas, 1 si alguna no, 2 si falta configuración.
"""

import argparse
import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
from langfuse import Langfuse
from langfuse.api.core import ApiError

from desk.config import ConfigError, load_settings
from desk.tracing import EMAIL, Mask

DEMO_EMAILS = {"ana@nubbix.com", "bruno@nubbix.com"}
_POLL_S = 3.0
_FIELDS = "core,basic,io,metadata,model,usage,metrics,trace_context"
_KEPT = (
    "id", "parentObservationId", "type", "name", "startTime", "endTime", "latency", "level", "statusMessage",
    "input", "output", "metadata", "model", "usageDetails", "costDetails", "totalCost",
)
_SDK_METADATA = ("scope.", "resourceAttributes.")  # las agrega el SDK, con la clave pública entre ellas


class ExportError(Exception):
    """Esa traza no se puede exportar. El mensaje dice por qué."""


def _decoded(value):
    """Langfuse devuelve los JSON como texto."""
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def read_trace(client: Langfuse, trace_id: str) -> list[dict]:
    """Las observaciones que Langfuse muestra ahora, sin repetir."""
    pages = client.iter_observation_pages(
        trace_id=trace_id, limit=1000, fields=_FIELDS, expand_metadata="route,tools"
    )
    found = [json.loads(o.model_dump_json(by_alias=True)) for page in pages for o in page.data]
    return list({o["id"]: o for o in found}.values())


def _roots(observations: list[dict]) -> list[dict]:
    return sorted((o for o in observations if o.get("isRootObservation")), key=_order)


def _order(observation: dict) -> tuple:
    return observation["startTime"], observation["id"]


def missing(observations: list[dict]) -> str | None:
    """Qué le falta a la traza para estar completa, o None."""
    if not observations:
        return "no existe en ese proyecto, o todavía no llegó"
    ids = {o["id"] for o in observations}
    roots = _roots(observations)
    if not roots or any(
        not o.get("isRootObservation") and o.get("parentObservationId") not in ids for o in observations
    ):
        return "está incompleta: faltan observaciones"
    # Los pasos de la última raíz son los de toda la consulta: tiene que haber una respuesta del LLM por paso.
    # `untraced_steps` son los que se dieron antes de tener claves de Langfuse.
    metadata = [root.get("metadata") or {} for root in roots]
    steps = int(metadata[-1].get("steps") or 0) - sum(int(m.get("untraced_steps") or 0) for m in metadata)
    answered = sum(o["type"] == "GENERATION" and o.get("level") != "ERROR" for o in observations)
    if answered < steps:
        return f"está incompleta: tiene {answered} de {steps} llamadas al LLM"
    return None


def wait_for(
    read: Callable[[str], list[dict]], trace_id: str, wait_s: float, sleep: Callable[[float], None] = time.sleep,
) -> list[dict]:
    """Lee hasta que la traza esté completa y dos lecturas seguidas coincidan."""
    previous: set | None = None
    for attempt in range(int(wait_s // _POLL_S) + 2):
        if attempt:
            sleep(_POLL_S)
        observations = read(trace_id)
        ids = {o["id"] for o in observations}
        problem = missing(observations)
        if not problem and ids == previous:
            return observations
        previous = ids
    raise ExportError(problem or "sigue cambiando: probá de nuevo en un rato")


def _texts(value) -> Iterator[str]:
    """Todos los textos de un valor, sin escapar: en un JSON, el \\n anterior a un email parece parte de él."""
    value = _decoded(value)
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def build(trace_id: str, observations: list[dict], mask: Mask) -> dict:
    """El JSON a guardar. Lanza ExportError si hay un email que no es de la demo."""
    kept = []
    for observation in sorted(observations, key=_order):
        item = {key: _decoded(observation.get(key)) for key in _KEPT}
        item["metadata"] = {
            k: _decoded(v) for k, v in (item["metadata"] or {}).items() if not k.startswith(_SDK_METADATA)
        }
        if observation.get("isRootObservation"):
            item["parentObservationId"] = None  # el SDK les inventa un padre que no existe
        kept.append(item)
    first = _roots(observations)[0]
    trace = {
        "traceId": trace_id, "sessionId": first.get("sessionId"), "tags": sorted(first.get("tags") or []),
        "observations": kept,
    }
    emails = {email.lower() for text in _texts(trace) for email in EMAIL.findall(text)}
    if emails - DEMO_EMAILS:
        raise ExportError("tiene un email que no es de la demo: no se escribe")
    return mask(trace)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Exporta trazas de Langfuse a JSON.")
    parser.add_argument("--trace-id", action="append", required=True, metavar="ID", help="se puede repetir")
    parser.add_argument("--out", required=True, type=Path, metavar="DIR")
    parser.add_argument("--wait", type=float, default=60.0, metavar="SEG", help="espera por traza (60)")
    args = parser.parse_args(argv)
    if bad := [t for t in args.trace_id if not re.fullmatch(r"[0-9a-f]{32}", t)]:
        parser.error(f"no es un trace_id: {bad[0]!r}")
    try:
        settings = load_settings()
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    public_key, secret_key = settings.langfuse_public_key, settings.langfuse_secret_key
    if not public_key or not secret_key:
        print("error: faltan LANGFUSE_PUBLIC_KEY y LANGFUSE_SECRET_KEY", file=sys.stderr)
        return 2
    client = Langfuse(
        public_key=public_key, secret_key=secret_key, base_url=settings.langfuse_host, tracing_enabled=False
    )
    mask = Mask([public_key, secret_key, settings.anthropic_api_key, settings.openai_api_key])

    failed = False
    for trace_id in dict.fromkeys(args.trace_id):
        try:
            observations = wait_for(lambda t: read_trace(client, t), trace_id, args.wait)
            trace = build(trace_id, observations, mask)
        except ExportError as e:
            print(f"error: la traza {trace_id} {e}", file=sys.stderr)
            failed = True
            continue
        except ApiError as e:
            print(f"error: {settings.langfuse_host} respondió HTTP {e.status_code}", file=sys.stderr)
            return 1
        except httpx.HTTPError as e:
            print(f"error: no se pudo leer de {settings.langfuse_host}: {type(e).__name__}", file=sys.stderr)
            return 1
        args.out.mkdir(parents=True, exist_ok=True)
        path = args.out / f"{trace_id}.json"
        path.write_text(json.dumps(trace, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{path}: {len(observations)} observaciones")
        if _roots(observations)[-1]["metadata"].get("stop_reason") == "pendiente_confirmacion":
            print(f"aviso: {trace_id} quedó en pausa, sin reanudar", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
