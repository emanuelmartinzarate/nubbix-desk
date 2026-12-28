# Contexto y Objetivos

Sos un/a AI Engineer de **Nubbix**, el SaaS de gestión para pymes de LATAM para el que construiste el servicio de triage de tickets en el Módulo 1 y el asistente de conocimiento interno, **Nubbix Assist**, en el Módulo 2. El asistente funcionó: ahora la empresa quiere la mesa de ayuda interna completa. Las consultas de los empleados ya no son solo preguntas de documentación: piden acciones (crear un ticket de IT, consultar el estado de un pedido) y muchas veces cruzan dominios. Hoy una persona lee cada consulta, la clasifica y la deriva a mano.

Tu misión: construir **Nubbix Desk**, la mesa de ayuda multi-agente de la empresa: un orquestador que clasifica la intención de cada consulta y la enruta a agentes especialistas por dominio (HR, IT y Finance), que responden usando el conocimiento construido en M2 y herramientas externas. La base de tickets la creás vos a partir del esquema de referencia de la sección [📄 Insumos provistos](#-insumos-provistos).

Construís sobre lo entregado en M2: los índices RAG por dominio son la base de conocimiento de los especialistas. Si tu proyecto de M2 quedó incompleto, podés partir del corpus provisto y armar un índice simple: el foco de este módulo está en los agentes, no en el retrieval.

## 🎯 Objetivos (qué vas a entregar y por qué importa)

- Escribir un loop de agente a mano (sin framework), con stopping rules, triage de errores e iteración acotada. Es la forma de entender qué hace el framework por vos.
- Migrar el agente a LangGraph: grafo, estado tipado y checkpoints.
- Diseñar el sistema orquestador-workers con routing por intención, y justificar por qué el grafo se justifica en este caso.
- Construir un server MCP propio y conectarlo como herramienta de los agentes.
- Instrumentar todo con Langfuse y evaluar trayectorias: routing accuracy y tasa de éxito end-to-end.

**¿Por qué esto es importante?** Un agente que actúa sobre sistemas reales puede equivocarse de especialista, ejecutar una acción que no debía o dar vueltas sin parar, y a veces igual devuelve una respuesta convincente. Evaluar solo la respuesta final no alcanza: hay que saber por dónde pasó, con qué herramientas, en cuántos pasos y a qué costo. Construir un sistema multi-agente controlado, trazable y medido es lo que separa una demo de una mesa de ayuda en la que una empresa puede confiar.

## 📢 Consigna

Construir un sistema multi-agente que recibe consultas de empleados, las enruta al especialista correcto y responde usando conocimiento y herramientas, con trazabilidad completa.

Un orquestador clasifica la intención (HR / IT / Finance) y deriva a tres agentes RAG especializados que reutilizan los índices construidos en M2. Al menos una herramienta externa entra por un server MCP construido por vos sobre la base de tickets (crear ticket, consultar estado). Todo el sistema corre sobre LangGraph, y cada ejecución queda trazada en Langfuse.

La evaluación es de trayectorias, no solo de respuestas: ¿el orquestador ruteó bien?, ¿el agente correcto resolvió?, ¿en cuántos pasos y a qué costo? Se entrega con un dataset de al menos 25 consultas de prueba etiquetadas con su ruta esperada.

**Bonus/opcional dentro de la consigna: human-in-the-loop.** Las acciones sensibles (crear un ticket) requieren la confirmación explícita del usuario antes de ejecutarse, implementada con los mecanismos de interrupción del grafo.

## 📄 Insumos provistos

| Insumo | Contenido |
| --- | --- |
| `data/corpus/` | Los tres documentos de M2: `hr_policies.md`, `it_manual.md` y `finance_processes.md`. Son la base de conocimiento de los especialistas. Si no los tenés, descargalos [desde aquí](https://drive.google.com/drive/folders/17MHS0-3GFXaIFFEnI1uTKZifmChrqHT6). |
| Base de tickets (SQLite) | Una tabla `tickets` sobre la que trabaja tu server MCP. Podés crearla vacía con el esquema de abajo. |

Esquema de referencia de la base de tickets:

```sql
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id      TEXT PRIMARY KEY,   -- ej. TICK-A1B2C3
    employee_email TEXT NOT NULL,
    category       TEXT NOT NULL,      -- ej. IT, HR, Finance
    description    TEXT NOT NULL,
    status         TEXT NOT NULL       -- ej. OPEN, IN_PROGRESS, CLOSED
);
```

Podés extender el esquema si tu diseño lo necesita; documentá los cambios en el README. Para inspeccionar la base podés usar Python (`sqlite3`) o una herramienta visual como DBeaver.
