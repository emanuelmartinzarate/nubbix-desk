"""Agente único con el loop escrito a mano, sin framework: la línea base del grafo.

Uso:
    python -m agents.handwritten_agent "consulta" --user ana@nubbix.com

El loop es: llamar al modelo, ejecutar las herramientas que pida, devolverle los resultados y repetir.
Todos los cortes están en el `while` de `run_handwritten`; el modelo no decide cuándo se lo corta.
"""

import argparse
import asyncio
import json
import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable

from desk.budget import Budget, BudgetExceeded, Limits
from desk.config import ConfigError, load_settings
from desk.deps import Deps, open_deps
from desk.inputs import validate_input
from desk.llm import FatalLLMError, ToolCall, TransientLLMError, call_llm
from desk.mcp_client import ToolBackendError
from desk.prompts import load_prompt
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError
from desk.result import ONE_TICKET_PER_TURN, TICKET_REJECTED, DeskResult, stop_answer
from desk.tools import SENSITIVE_TOOLS, Toolbox, ToolResult, call_key, toolbox_for
from mcp_server.validation import InvalidInput

PROMPT_VERSION = "single_agent_v1"

logger = logging.getLogger("nubbix.agent")

# Recibe {"category", "description"} y devuelve si el empleado aprueba crear el ticket.
Confirm = Callable[[dict], Awaitable[bool]]


async def _review_calls(calls: list[ToolCall], toolbox: Toolbox, confirm: Confirm) -> dict[str, ToolResult]:
    """Las llamadas del turno que no se van a ejecutar, con el resultado que recibe el modelo.

    No ejecuta nada: primero se rechaza lo inválido y se pide la confirmación. La espera de la persona
    queda fuera del presupuesto de tiempo.
    """
    skipped: dict[str, ToolResult] = {}
    ticket_seen = False
    for call in calls:
        if rejection := toolbox.precheck(call):
            skipped[call.id] = rejection
        elif call.name in SENSITIVE_TOOLS:
            if ticket_seen:
                skipped[call.id] = ToolResult(ONE_TICKET_PER_TURN, "correctable")
            elif not await confirm(toolbox.clean_arguments(call)):
                skipped[call.id] = ToolResult(TICKET_REJECTED, "ok")
            ticket_seen = True
    return skipped


async def run_handwritten(query: str, user_email: str, deps: Deps, confirm: Confirm) -> DeskResult:
    settings = deps.settings
    thread_id = uuid.uuid4().hex
    system = load_prompt(PROMPT_VERSION).system
    toolbox = toolbox_for(
        "single", index=deps.index, embedder=deps.embedder, tickets=deps.tickets,
        user_email=user_email, settings=settings,
    )
    budget = Budget(Limits(settings.max_steps, settings.max_cost_usd, settings.max_seconds))
    messages: list[dict] = [{"role": "user", "content": query}]
    seen_calls: set[str] = set()
    tools_used: list[str] = []
    created_tickets: list[str] = []
    unconfirmed_ticket = False  # un alta que falló sin saberse si se guardó
    answer = None

    while True:
        # Corte 1: presupuesto (pasos, costo, tiempo), antes de cada llamada al modelo.
        try:
            budget.check()
            response = await call_llm(
                deps.llm, budget, settings, model=settings.specialist_model, system=system,
                messages=messages, tools=toolbox.model_tools(),
            )
        except BudgetExceeded as e:
            stop_reason = e.reason
            break
        # Corte 2: el proveedor falló (reintentos agotados o error que no se arregla reintentando).
        except (TransientLLMError, FatalLLMError) as e:
            logger.error("falló el LLM: %s", e)
            stop_reason = "error"
            break

        # Corte 3: respuesta truncada. Ni el texto ni las llamadas a medias sirven.
        if response.truncated:
            logger.error("el modelo cortó la respuesta por largo")
            stop_reason = "error"
            break

        # Corte 4: sin herramientas, es la respuesta final. Vacía no es una respuesta.
        if not response.tool_calls:
            answer = response.text.strip()
            stop_reason = "respuesta" if answer else "error"
            break

        # Corte 5: llamada repetida (también dentro del mismo turno). No se ejecuta nada del turno.
        keys = [call_key(call) for call in response.tool_calls]
        if len(set(keys)) < len(keys) or seen_calls.intersection(keys):
            stop_reason = "llamada_repetida"
            break

        skipped = await _review_calls(response.tool_calls, toolbox, confirm)
        # Un pedido que quedó afuera por "Un ticket por vez" no corrió: pedirlo de nuevo no es repetir.
        seen_calls.update(
            key for call, key in zip(response.tool_calls, keys)
            if call.id not in skipped or skipped[call.id].content != ONE_TICKET_PER_TURN
        )
        results, failed = [], False
        for call in response.tool_calls:
            result = skipped.get(call.id)
            if result is None:
                if call.name not in tools_used:
                    tools_used.append(call.name)  # cuenta como usada aunque falle
                start = time.monotonic()
                try:
                    result = await toolbox.execute(
                        call, idempotency_key=f"{thread_id}:{call.id}",
                        approved=call.name in SENSITIVE_TOOLS,  # las no aprobadas están en `skipped`
                    )
                except Exception as e:  # el detalle va al log, nunca a la respuesta
                    logger.error("falló %s: %s: %s", call.name, type(e).__name__, e)
                    failed, unconfirmed_ticket = True, call.name in SENSITIVE_TOOLS
                    break
                finally:
                    budget.add(0.0, time.monotonic() - start, steps=0)
                if result.ticket_id:
                    created_tickets.append(result.ticket_id)
                # Corte 6: error de herramienta que el modelo no puede corregir.
                if result.status == "fatal":
                    logger.error("falló %s: %s", call.name, result.content)
                    failed, unconfirmed_ticket = True, call.name in SENSITIVE_TOOLS
                    break
            results.append({
                "type": "tool_result", "tool_use_id": call.id, "content": result.content,
                "is_error": result.status == "correctable",
            })
        if failed:
            stop_reason = "error"
            break
        # Todos los resultados del turno vuelven juntos, en un solo mensaje.
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": results})

    return DeskResult(
        query=query, route=None,
        answer=answer if stop_reason == "respuesta" else stop_answer(
            stop_reason, created_tickets, unconfirmed_ticket=unconfirmed_ticket
        ),
        tools_used=tools_used, steps=budget.steps, stop_reason=stop_reason,
        cost_usd=round(budget.cost_usd, 8), trace_id=None, thread_id=thread_id,
    )


async def _ask_in_terminal(ticket: dict) -> bool:
    """Pregunta por stderr (stdout es para el JSON). Sin terminal interactiva, es un no."""
    print(f"Ticket propuesto [{ticket['category']}]: {ticket['description']}", file=sys.stderr)
    if not sys.stdin.isatty():
        print("Sin terminal interactiva no se puede confirmar: no se crea el ticket.", file=sys.stderr)
        return False
    print("¿Crear el ticket? [s/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() == "s"


async def _run_cli(query: str, user_email: str) -> DeskResult:
    settings = load_settings()
    query = validate_input(query, user_email, settings.max_query_chars)
    async with open_deps(settings) as deps:
        return await run_handwritten(query, user_email, deps, _ask_in_terminal)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mesa de ayuda de Nubbix: agente único con loop a mano.")
    parser.add_argument("query", help="la consulta, entre comillas")
    parser.add_argument("--user", required=True, help="email del empleado")
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run_cli(args.query, args.user))
    except (ConfigError, InvalidInput, IndexNotFoundError, IndexMismatchError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ToolBackendError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 1 if result.stop_reason == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
