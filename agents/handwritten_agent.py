"""Agente único con el loop escrito a mano, sin framework: la línea base del grafo.

Uso:
    python -m agents.handwritten_agent "consulta" --user ana@nubbix.com

El loop es: llamar al modelo, ejecutar las herramientas que pida, devolverle los resultados y repetir.
Todos los cortes están en el `while` de `_loop`; el modelo no decide cuándo se lo corta.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable

from desk.budget import Budget, BudgetExceeded, Limits
from desk.config import ConfigError, load_settings
from desk.deps import Deps, open_deps
from desk.inputs import is_yes, validate_input
from desk.llm import call_llm
from desk.mcp_client import ToolBackendError
from desk.prompts import load_prompt
from desk.rag.index_store import IndexMismatchError, IndexNotFoundError
from desk.result import TICKET_REJECTED, DeskResult, one_line, stop_answer, tells_rejection, ticket_notes
from desk.tools import SENSITIVE_TOOLS, ToolResult, toolbox_for
from desk.tracing import Tracer, result_fields
from desk.turn import has_repeated_call, review_calls, seen_keys, tool_result_block
from mcp_server.validation import InvalidInput

PROMPT_VERSION = "single_agent_v1"

logger = logging.getLogger("nubbix.agent")

# Recibe {"category", "description"} y devuelve si el empleado aprueba crear el ticket.
Confirm = Callable[[dict], Awaitable[bool]]


async def run_handwritten(query: str, user_email: str, deps: Deps, confirm: Confirm) -> DeskResult:
    thread_id, trace_id = uuid.uuid4().hex, deps.tracer.new_trace_id()
    with deps.tracer.query(
        "consulta", trace_id=trace_id, thread_id=thread_id, user_email=user_email, architecture="handwritten",
        input=query,
    ) as root:
        result = await _loop(query, user_email, deps, confirm, thread_id, trace_id)
        root.update(**result_fields(result))
    return result


async def _confirmed(ticket: dict, confirm: Confirm, tracer: Tracer) -> bool:
    """La respuesta del empleado. En la traza, su espera queda separada del trabajo."""
    with tracer.span("confirmacion", input=ticket) as span:
        start = time.monotonic()
        approved = await confirm(ticket)
        span.update(
            output={"approved": approved}, metadata={"human_wait_s": round(time.monotonic() - start, 1)}
        )
    return approved


async def _loop(
    query: str, user_email: str, deps: Deps, confirm: Confirm, thread_id: str, trace_id: str | None
) -> DeskResult:
    settings = deps.settings
    system = load_prompt(PROMPT_VERSION).system
    toolbox = toolbox_for(
        "single", index=deps.index, embedder=deps.embedder, tickets=deps.tickets,
        user_email=user_email, settings=settings, tracer=deps.tracer,
    )
    budget = Budget(Limits(settings.max_steps, settings.max_cost_usd, settings.max_seconds))
    messages: list[dict] = [{"role": "user", "content": query}]
    seen_calls: set[str] = set()
    tools_used: list[str] = []
    created_tickets: list[str] = []
    ticket_reasons: dict[str, str] = {}  # ID del ticket creado → la descripción que aprobó el empleado
    rejected_tickets = 0
    unconfirmed_ticket = False  # un alta que falló sin saberse si se guardó
    answer = None

    while True:
        # Corte 1: presupuesto (pasos, costo, tiempo), antes de cada llamada al modelo.
        try:
            budget.check()
            response = await call_llm(
                deps.llm, budget, settings, model=settings.specialist_model, system=system,
                messages=messages, tools=toolbox.model_tools(), tracer=deps.tracer,
            )
        except BudgetExceeded as e:
            stop_reason = e.reason
            break
        # Corte 2: el LLM falló (reintentos agotados, error que no se arregla reintentando o uno
        # inesperado). El detalle va al log, nunca a la respuesta.
        except Exception as e:
            logger.error("falló el LLM: %s: %s", type(e).__name__, e)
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
        if has_repeated_call(response.tool_calls, seen_calls):
            stop_reason = "llamada_repetida"
            break

        # Primero se rechaza lo inválido y se pide la confirmación; recién después se ejecuta algo. La
        # espera de la persona queda fuera del presupuesto de tiempo.
        skipped, ticket = review_calls(response.tool_calls, toolbox)
        if ticket and not await _confirmed(toolbox.clean_arguments(ticket), confirm, deps.tracer):
            skipped[ticket.id] = ToolResult(TICKET_REJECTED, "ok")
            rejected_tickets += 1
        toolbox.trace_skipped(response.tool_calls, skipped)
        seen_calls.update(seen_keys(response.tool_calls, skipped))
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
                    ticket_reasons[result.ticket_id] = toolbox.clean_arguments(call)["description"]
                # Corte 6: error de herramienta que el modelo no puede corregir.
                if result.status == "fatal":
                    logger.error("falló %s: %s", call.name, result.content)
                    failed, unconfirmed_ticket = True, call.name in SENSITIVE_TOOLS
                    break
            results.append(tool_result_block(call, result))
        if failed:
            stop_reason = "error"
            break
        # Todos los resultados del turno vuelven juntos, en un solo mensaje.
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": results})

    if stop_reason == "respuesta":  # lo que el modelo no contó de un ticket se agrega, igual que en el grafo
        missing = [ticket for ticket in created_tickets if ticket not in answer]
        untold = 0 if tells_rejection(answer, rejected_tickets) else rejected_tickets
        if notes := ticket_notes(missing, False, untold, reasons=ticket_reasons):
            answer = f"{answer}\n\n{' '.join(notes)}"
    else:
        answer = stop_answer(
            stop_reason, created_tickets, unconfirmed_ticket=unconfirmed_ticket,
            rejected_tickets=rejected_tickets, reasons=ticket_reasons,
        )
    return DeskResult(
        query=query, route=None, answer=answer,
        tools_used=tools_used, steps=budget.steps, stop_reason=stop_reason,
        cost_usd=round(budget.cost_usd, 8), trace_id=trace_id, thread_id=thread_id,
    )


async def _ask_in_terminal(ticket: dict) -> bool:
    """Pregunta por stderr (stdout es para el JSON). Sin terminal interactiva, es un no."""
    category, description = one_line(ticket["category"]), one_line(ticket["description"])
    print(f"Ticket propuesto [{category}]: {description}", file=sys.stderr)
    if not sys.stdin.isatty():
        print("Sin terminal interactiva no se puede confirmar: no se crea el ticket.", file=sys.stderr)
        return False
    print("¿Crear el ticket? [s/N] ", end="", file=sys.stderr, flush=True)
    return is_yes(sys.stdin.readline())


async def _run_cli(query: str, user_email: str, tracers: list[Tracer]) -> DeskResult:
    """Deja en `tracers` el que haya que cerrar, también si la consulta falla."""
    settings = load_settings()
    query = validate_input(query, user_email, settings.max_query_chars)
    async with open_deps(settings) as deps:
        tracers.append(deps.tracer)
        return await run_handwritten(query, user_email, deps, _ask_in_terminal)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mesa de ayuda de Nubbix: agente único con loop a mano.")
    parser.add_argument("query", help="la consulta, entre comillas")
    parser.add_argument("--user", required=True, help="email del empleado")
    args = parser.parse_args(argv)
    tracers: list[Tracer] = []
    try:
        result = asyncio.run(_run_cli(args.query, args.user, tracers))
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), flush=True)
        return 1 if result.stop_reason == "error" else 0
    except (ConfigError, InvalidInput, IndexNotFoundError, IndexMismatchError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ToolBackendError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:  # después del resultado: si Langfuse no responde, no lo demora
        with contextlib.suppress(KeyboardInterrupt):
            for tracer in tracers:
                tracer.flush()


if __name__ == "__main__":
    sys.exit(main())
