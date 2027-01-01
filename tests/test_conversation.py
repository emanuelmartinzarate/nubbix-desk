"""Memoria entre consultas: qué turnos se leen, de quién, y cómo llega la pregunta completa al grafo."""

import json

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agents.graph import ContinueError, load_conversation, pending_confirmation, resume_query, run_query
from desk.llm import FatalLLMError
from desk.result import STOP_MESSAGES
from fakes import USER, RoleLLM, create, rewritten, routed, text
from mcp_server.validation import InvalidInput

FIRST = "¿Cuántos días me dan si me caso?"
FOLLOW_UP = "¿Y cuánto antes tengo que avisar?"
FULL = "¿Con cuánta anticipación tengo que avisar la licencia por matrimonio?"


@pytest.fixture
def desk(tmp_path, deps_with):
    """Cada operación abre su propia conexión, como dos ejecuciones del comando."""

    class Desk:
        llm: RoleLLM

        def saver(self):
            return AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db"))

        def deps(self, overrides=None, **scripts):
            deps = deps_with([], **(overrides or {}))
            deps.llm = self.llm = RoleLLM(**scripts)
            return deps

        async def ask(self, query, *, after=None, user=USER, overrides=None, **scripts):
            async with self.saver() as saver:
                conversation = await load_conversation(after, user, saver) if after else None
                return await run_query(
                    query, user, self.deps(overrides, **scripts), saver, conversation=conversation
                )

        async def first(self, query=FIRST, answer="Son 10 días.", **options):
            return await self.ask(query, router=[routed("HR")], HR=[text(answer)], **options)

        async def follow(self, after, query=FOLLOW_UP, full=FULL, answer="Con 15 días.", **options):
            return await self.ask(
                query, after=after, rewrite=[rewritten(full)], router=[routed("HR")], HR=[text(answer)], **options
            )

        async def load(self, thread_id, user=USER):
            async with self.saver() as saver:
                return await load_conversation(thread_id, user, saver)

        def sent_to(self, role) -> str:
            [request] = [request for name, request in self.llm.calls if name == role]
            return request["messages"][0]["content"]

    return Desk()


async def test_sin_continuar_no_hay_reescritura(desk):
    r = await desk.first()
    assert desk.llm.roles == ["router", "HR"] and r.steps == 2
    assert "standalone_query" not in r.to_dict()


async def test_al_continuar_todos_reciben_la_pregunta_completa(desk):
    first = await desk.first()
    r = await desk.ask(
        FOLLOW_UP, after=first.thread_id, rewrite=[rewritten(FULL)], router=[routed("HR", "Finance")],
        HR=[text("Con 15 días.")], Finance=[text("Nada.")], merge=[text("Con 15 días.")],
    )
    assert desk.sent_to("router") == desk.sent_to("HR") == desk.sent_to("Finance") == FULL
    assert json.loads(desk.sent_to("merge"))["consulta"] == FULL
    assert r.query == FOLLOW_UP and r.to_dict()["standalone_query"] == FULL
    assert r.steps == 5 and r.thread_id != first.thread_id


async def test_la_reescritura_recibe_la_charla_y_la_pregunta_nueva(desk):
    first = await desk.first()
    await desk.follow(first.thread_id)
    assert json.loads(desk.sent_to("rewrite")) == {
        "turnos_anteriores": [{"consulta": FIRST, "respuesta": "Son 10 días."}], "consulta_nueva": FOLLOW_UP,
    }


async def test_recuerda_los_ultimos_tres_turnos_en_orden(desk):
    last = await desk.first()
    for n in range(1, 5):
        last = await desk.follow(last.thread_id, full=f"pregunta {n}", answer=f"respuesta {n}")
    conversation = await desk.load(last.thread_id)
    assert conversation.turns == [
        {"consulta": f"pregunta {n}", "respuesta": f"respuesta {n}"} for n in (2, 3, 4)
    ]


async def test_la_conversacion_conserva_su_id(desk):
    first = await desk.first()
    second = await desk.follow(first.thread_id)
    third = await desk.follow(second.thread_id)
    assert (await desk.load(third.thread_id)).id == first.thread_id


async def test_una_consulta_ajena_y_una_que_no_existe_dan_el_mismo_error(desk):
    first = await desk.first()
    messages = []
    for thread_id, user in [(first.thread_id, "beto@nubbix.com"), ("0" * 32, USER), ("../x", USER)]:
        with pytest.raises(ContinueError) as error:
            await desk.load(thread_id, user)
        messages.append(str(error.value))
    assert len(set(messages)) == 1


async def test_el_email_se_compara_sin_mayusculas(desk):
    first = await desk.first()
    assert (await desk.load(first.thread_id, " ANA@nubbix.com ")).id == first.thread_id


async def test_un_email_invalido_no_llega_a_leer(desk):
    with pytest.raises(InvalidInput):
        await desk.load("0" * 32, "ana")


async def test_con_un_ticket_pendiente_hay_que_decidirlo_antes(desk):
    paused = await desk.ask("Abrime un ticket", router=[routed("IT")], IT=[create()])
    with pytest.raises(ContinueError, match="--resume"):
        await desk.load(paused.thread_id)


async def test_despues_de_decidir_el_ticket_se_puede_continuar(desk):
    paused = await desk.ask("Abrime un ticket", router=[routed("IT")], IT=[create()])
    async with desk.saver() as saver:
        pending = await pending_confirmation(paused.thread_id, USER, saver)
        await resume_query(
            paused.thread_id, USER, True, desk.deps(IT=[text("Creé TICK-A1B2C3.")]), saver,
            confirmation_id=pending.id,
        )
    assert (await desk.load(paused.thread_id)).turns[0]["respuesta"] == "Creé TICK-A1B2C3."


async def test_un_ticket_pedido_al_continuar_se_reanuda_con_la_pregunta_original(desk):
    first = await desk.first()
    full = "Abrime un ticket porque no puedo configurar el mail"
    paused = await desk.ask(
        "Abrime un ticket por eso", after=first.thread_id, rewrite=[rewritten(full)], router=[routed("IT")],
        IT=[create()],
    )
    assert paused.stop_reason == "pendiente_confirmacion" and paused.standalone_query == full
    async with desk.saver() as saver:
        pending = await pending_confirmation(paused.thread_id, USER, saver)
        r = await resume_query(
            paused.thread_id, USER, True, desk.deps(IT=[text("Creé TICK-A1B2C3.")]), saver,
            confirmation_id=pending.id,
        )
    assert r.query == "Abrime un ticket por eso" and r.standalone_query == full and r.steps == 4


@pytest.mark.parametrize("bad", [
    text("no es json"), text('{"query": "  "}'), text('{"query": 3}'), text('["x"]'), text("{", truncated=True),
    FatalLLMError("clave inválida"),
], ids=["no_json", "vacia", "no_texto", "lista", "cortada", "llm_caido"])
async def test_si_no_se_puede_reescribir_no_contesta_otra_cosa(bad, desk):
    first = await desk.first()
    r = await desk.ask(FOLLOW_UP, after=first.thread_id, rewrite=[bad])
    assert r.stop_reason == "error" and r.answer == STOP_MESSAGES["error"] and r.route is None
    assert desk.llm.roles == ["rewrite"]


async def test_la_reescritura_gasta_del_presupuesto(desk):
    first = await desk.first()
    r = await desk.ask(
        FOLLOW_UP, after=first.thread_id, overrides={"max_steps": 1}, rewrite=[rewritten(FULL)],
    )
    assert r.stop_reason == "max_pasos" and r.steps == 1
