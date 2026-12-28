# Diseño — Nubbix Desk, mesa de ayuda multi-agente (Proyecto Integrador M3)

Fecha: 2026-12-28 · Entrega: **2027-01-04 09:00** · Estado: aprobado el 2026-12-28

Documentos fuente (raíz del repo): `Contexto y objetivos.md`, `Entregables del proyecto y requisitos de entrega.md`, `Evaluación.md`, `Guía para el desarrollo del proyecto integrador.md`, `Ejemplos ilustrativos de consultas.md`. Ante una contradicción, mandan esos documentos.

Marcas: **[U]** decisión del usuario · **[P]** propuesta de Claude, a revisar al aprobar este documento.

## 1. Intención

Hoy una persona de Nubbix lee, clasifica y deriva a mano cada consulta interna. Nubbix Desk recibe la consulta por CLI, la rutea a los especialistas de HR, IT y/o Finance, responde con la documentación oficial o actúa sobre tickets, y deja a la vista ruta, pasos y costo.

El proyecto se aprueba demostrando **con números** que rutea bien, resuelve, está controlado y que el grafo se justifica.

## 2. Alcance

**Objetivos**
- Todo lo obligatorio: loop a mano, grafo LangGraph con 3 especialistas, server MCP, Langfuse, dataset, evals y README.
- Bonus: confirmación humana antes de crear un ticket. **[U]**
- Extra credit: especialistas en paralelo con merge de respuestas. **[U]**

**No-objetivos:** memoria de conversación, agente escalador, API web o UI, segundo proveedor para los agentes, login real, consulta de "pedidos" (la consigna no provee esos datos; se interpreta como tickets).

**Anti-objetivos (fracaso aunque "funcione")**
- Crear un ticket sin confirmación, o mostrar el de otra persona.
- Límites o permisos que dependan del prompt y no del código.
- Presentar como resuelta una consulta que se cortó.
- Números del README que no coincidan con el runner.
- Etiquetas del dataset sin revisión del usuario.
- Credenciales en el repo.

## 3. Alternativas consideradas

| Decisión | Elegida | Descartadas y por qué |
|---|---|---|
| Routing **[U]** | LLM con salida estructurada validada | Reglas + LLM: dos mecanismos para evaluar. Embeddings: débil con cruces y acciones |
| Especialista **[U]** | Subgrafo propio modelo ↔ herramientas | Agente prearmado: menos control de los cortes. Pipeline fijo: no decide herramientas |
| RAG **[U]** | Copiar M2, un índice con filtro por dominio | Tres índices: más cambios. Dependencia externa: frágil para quien evalúa |
| Modelo **[U]** | Claude Haiku 5.5 en ambos roles, configurable por rol | Sonnet en agentes: más caro sin evidencia de que haga falta |
| MCP **[U]** | stdio | HTTP: hay que levantarlo aparte y requiere autenticación |

## 4. Arquitectura

```mermaid
flowchart TD
    Q[Consulta + --user] --> R[router]
    R -- "sin dominio" --> F[respuesta fija: fuera de alcance]
    R -- "1 a 3 dominios, en paralelo" --> HR[especialista HR]
    R --> IT[especialista IT]
    R --> FI[especialista Finance]
    IT -- crear ticket --> H{{confirmación humana}}
    H --> IT
    IT <-. stdio .-> M[(server MCP → SQLite)]
    HR --> J[merge]
    IT --> J
    FI --> J
    J --> O[respuesta JSON]
    F --> O
```

| Carpeta | Contenido |
|---|---|
| `agents/` | `handwritten_agent.py`, router, especialista (subgrafo), grafo principal |
| `src/desk/` | config, cliente LLM, precios, presupuesto, trazas, cliente MCP, CLI, RAG copiado de M2 |
| `mcp_server/` | server y acceso a SQLite |
| `ingest/` | ingesta copiada de M2 |
| `evals/` | `dataset.jsonl`, `runner.py`, juez, `results/` |
| `prompts/` | `router`, `specialist_hr`, `specialist_it`, `specialist_finance`, `merge`, `single_agent`, `judge` |
| `infra/langfuse/` | `docker-compose.yml` |

**Un solo cliente LLM** (el de M2, extendido con herramientas) lo usan el loop a mano y el grafo. Así costo y reintentos se calculan igual, y la comparación mide la arquitectura. **[P]**

## 5. Componentes

### 5.1 Loop a mano
Agente único sin framework, con acceso a los tres documentos y a tickets. Es entregable, referencia para la migración y **línea base** de la comparación **[U]**. Comparte con el grafo herramientas, límites y confirmación.

### 5.2 Router
- Devuelve `{"domains": [...]}` con valores `HR`, `IT`, `Finance`, sin repetidos. Lista vacía = fuera de alcance.
- El código valida la salida y reintenta **una vez**; si sigue inválida, corta con `error`. **[P]**
- No responde la consulta.

### 5.3 Especialistas

| Especialista | Documento | Herramientas |
|---|---|---|
| HR | `hr_policies.md` | `search_docs` |
| Finance | `finance_processes.md` | `search_docs` |
| IT | `it_manual.md` | `search_docs`, `create_ticket`, `get_ticket_status` |

- Solo IT opera tickets, de cualquier categoría. **[U]**
- El dominio de `search_docs` lo fija el código; no es un argumento del modelo. Pedir una herramienta no permitida devuelve un error.
- Si el documento no tiene la respuesta, lo dice. No completa con conocimiento general.
- Un problema técnico sin pedido explícito de ticket se responde con la documentación y se sugiere crear uno; no se crea. **[P]**

### 5.4 Merge
Con dos o tres especialistas, una llamada integra las partes sin agregar datos **[U]**. Con uno solo, su respuesta pasa directo. Si un especialista falla, se responde con lo obtenido y se declara qué parte falta; la consulta no cuenta como éxito. **[P]**

### 5.5 Server MCP
- `create_ticket(employee_email, category, description, idempotency_key)`
- `get_ticket_status(employee_email, ticket_id)`

Valida email, categoría (`IT`, `HR`, `Finance`), largo de la descripción y formato `TICK-` + 6 caracteres `A-Z0-9`. Usa SQL parametrizado. Errores tipados: `INVALID_INPUT`, `NOT_FOUND`, `INTERNAL` (sin detalles internos).

**Identidad [U]:** el email viene de `--user`. El código lo agrega a cada llamada y no aparece en el esquema que ve el modelo. Un ticket ajeno devuelve `NOT_FOUND`, igual que uno inexistente. Es una sesión simulada, no autenticación, y se documenta como limitación.

**Cambios al esquema [P]:** `created_at`, y `idempotency_key` único para que reanudar dos veces no duplique un ticket.

**Última novedad [U], agregado el 2026-12-28 al revisar el dataset:** `last_update` y `last_update_at`, opcionales. Consultar un ticket informa en qué se avanzó o qué falta, no solo el estado. **[P]** Ninguna herramienta los escribe: los cargaría el equipo de IT.

### 5.6 Confirmación humana
- El grafo se interrumpe en un nodo previo a la creación y guarda el checkpoint en SQLite.
- Con terminal: muestra categoría y descripción, y pregunta s/n. Sin terminal: devuelve `pendiente_confirmacion` con un `thread_id`, que se retoma con `--resume <id> --approve` o `--reject`. **[U]**
- Solo puede reanudar el mismo `--user` que inició la consulta. **[P]**
- Al rechazar no se llama al server y la respuesta dice que el ticket no se creó.

## 6. Control del loop

Límites por consulta completa **[U]**: **12 llamadas al LLM, USD 0,02 y 60 s**, configurables. Se ajustan una sola vez con las primeras mediciones y se documenta por qué.

- **Paso** = una llamada al LLM (router, especialista o merge). **[P]**
- El control ocurre antes de cada llamada. El costo puede pasarse, como máximo, por las llamadas en curso; se acota con `max_tokens`.
- **Paralelo [P]:** las ramas no ven el gasto de las otras mientras corren. Por eso se reserva una llamada para el merge y el resto del presupuesto se reparte en partes iguales.
- El tiempo de espera de la confirmación humana no cuenta. **[P]**
- Repetir la misma herramienta con los mismos argumentos corta el loop.
- Al cortar: mensaje fijo con el motivo y a quién contactar, sin más llamadas. **[U]**

`stop_reason`: `respuesta`, `fuera_de_alcance`, `pendiente_confirmacion`, `max_pasos`, `max_costo`, `max_tiempo`, `llamada_repetida`, `error`.

**Triage de errores**

| Tipo | Ejemplos | Acción |
|---|---|---|
| Transitorio | 429, 5xx, timeout | Reintento con backoff, dentro del límite de tiempo |
| Corregible por el modelo | `INVALID_INPUT`, herramienta no permitida | Vuelve al modelo como resultado; consume pasos |
| Resultado válido | `NOT_FOUND` | Se informa al empleado |
| Fatal | clave inválida, server caído | Corta con `error` |

Crear un ticket solo se reintenta con la misma `idempotency_key`.

## 7. Salida

El JSON de la consigna: `query`, `route`, `answer`, `tools_used`, `steps`, `stop_reason`, `cost_usd`, `trace_id`, más `thread_id`.

## 8. Trazabilidad

- Una traza por consulta: router, cada especialista, llamadas al LLM (tokens y costo), herramientas, confirmación y merge. Al reanudar se conserva el mismo `trace_id`.
- Sin claves de Langfuse el sistema funciona, avisa y devuelve `trace_id` nulo. **[P]**
- **Entrega [U]:** compose local en el repo como camino principal, export JSON y capturas de trazas de demo, y corrida final también en un proyecto cloud con invitación.
- El compose parte del oficial (v4), sin el gateway de IA, con telemetría desactivada, puertos solo en localhost y proyecto creado automáticamente con claves de demo. **[P]**

## 9. Evaluación

**Dataset [U]: 40 casos**

| Tipo | Casos | Ruta esperada |
|---|---|---|
| HR | 8 | `[HR]` |
| IT | 6 | `[IT]` |
| Finance | 8 | `[Finance]` |
| Crear ticket | 5 (3 aprobados, 2 rechazados **[P]**) | `[IT]` |
| Consultar estado | 4 (incluye inexistente y ajeno **[P]**) | `[IT]` |
| Cruce de dominios | 5 | dos o más |
| Fuera de alcance | 4 | `[]` |

Campos: `id`, `query`, `type`, `expected_route`, `requires_ticket_action`, `expected_tools`, `expected_answer`, `confirm`, `expected_category` (categoría con la que debe guardarse el ticket aprobado **[U]**). Claude propone los casos y **el usuario revisa las 40 etiquetas el 30/12** **[U]**. Cada caso corre con una base de tickets temporal con datos conocidos.

**Métricas**
- **Routing accuracy:** coincidencia exacta del conjunto de dominios, total y por tipo.
- **Éxito end-to-end [U]:** el código verifica ruta, herramientas, `stop_reason` y estado final de la base; además, un juez (`gpt-6-luna`) confirma que la respuesta contiene lo esperado y no lo contradice. Tienen que pasar ambos. Se auditan a mano los veredictos del juez, como en M2.
- Pasos, costo y latencia por consulta y por tipo. El costo del juez se informa aparte.

**Comparaciones**
1. Grafo contra loop a mano, mismo dataset. La ruta no aplica al agente único: se comparan los criterios restantes en ambos y se aclara en la tabla. Si gana la variante simple, se reporta.
2. Paralelo contra secuencial en los casos de cruce: latencia y costo.
3. Confirmación humana: tickets creados sin aprobación (objetivo: 0) y rechazos respetados.

El runner tiene un tope de USD 1 por corrida **[P]**. El README explica al menos un caso que falla usando su traza.

## 10. Pruebas

Tests unitarios sin red ni claves, con LLM simulado: cada `stop_reason`, validación del router, permisos por especialista, filtro por dominio, validaciones del server, ticket ajeno, aprobación, rechazo, doble reanudación y reparto del presupuesto. El server MCP se prueba también como proceso real. Antes de entregar, instalación desde un clon limpio.

## 11. Repositorio y forma de trabajo

- `nubbix-desk`, **público desde el inicio**, commits chicos a `main` **[U]**. `.gitignore` en el primer commit y revisión de credenciales antes de cada push.
- Python 3.12, `requirements.txt`, `.env.example`.
- Registro de uso de IA (`docs/ai-log.md`): prompts y decisiones, desde el primer día. **[P]**

## 12. Calendario [P]

| Fecha | Resultado |
|---|---|
| 28–29/12 | Repo, RAG de M2 con filtro, cliente LLM con herramientas, loop a mano, borrador del dataset |
| 30/12 | **Revisión del dataset (usuario)**; grafo, router y especialistas |
| 31/12 | Server MCP y confirmación humana |
| 01/01 | Langfuse, paralelo y merge |
| 02/01 | Runner, juez, primeras corridas y ajuste |
| 03/01 | Corridas finales, cloud, export, README y clon limpio |
| 04/01 | Margen; entrega antes de las 09:00 |

Si hay atraso, se recorta primero el paralelo: los especialistas corren en secuencia sobre el mismo grafo.

**Depende del usuario:** revisar el dataset (30/12), tener claves de Anthropic y OpenAI, y crear la cuenta de Langfuse cloud e invitar a quien evalúa (antes del 03/01).

## 13. A verificar al escribir el plan

- Versiones y APIs actuales de LangGraph, SDK de MCP y SDK de Langfuse.
- Interrupción dentro de un subgrafo mientras otra rama corre en paralelo.
- Precio vigente de los modelos en `pricing.yaml`.
