# Entregables del proyecto y requisitos de entrega

Enviar mediante un enlace público al repositorio en GitHub, junto con el acceso al proyecto de Langfuse (invitación o export de trazas de demostración). El repositorio tiene que ser autocontenido y poder ejecutarse sin depender de elementos externos no documentados.

## 📂 Estructura de repositorio esperada

| Entregable | Archivo/Formato | Contenido mínimo |
| --- | --- | --- |
| Agente a mano | `agents/` (ej. `agents/handwritten_agent.py`) | El prototipo del loop sin framework, con stopping rules, triage de errores e iteración acotada visibles en el código. |
| Grafo multi-agente | `agents/` + `src/` | Grafo LangGraph con estado tipado y checkpointer: orquestador con routing por intención y al menos 3 especialistas (HR, IT, Finance) funcionando end-to-end. Presupuesto de pasos y de costo por consulta, con corte explícito al excederlo. |
| Server MCP | `mcp_server/` | Server propio con al menos 2 tools (crear ticket y consultar estado) sobre la base de tickets, conectado a los agentes. Valida sus entradas: no supone que el cliente es tu agente bien portado. |
| Trazabilidad | Langfuse | Cada consulta navegable de punta a punta: routing, agente, herramientas, pasos y costo. |
| Dataset de evaluación | `evals/dataset.jsonl` | Al menos 25 consultas etiquetadas con su ruta esperada (dominio o dominios, y si requiere una acción sobre tickets). |
| Suite de evals | `evals/runner.py` | Script ejecutable por comando que mide routing accuracy y tasa de éxito end-to-end, con pasos y costo por consulta. |
| Prompts | `prompts/*.yaml` (recomendado) | El prompt de routing separado de los prompts de respuesta: se evalúan y se iteran por separado. |
| README | `README.md` | Setup, diagrama de arquitectura del grafo, decisiones de diseño (por qué este routing, por qué estas stopping rules, por qué el grafo y no algo más simple) y resultados de los evals de trayectoria. |
| Configuración | `.env.example`, `requirements.txt` | Variables de entorno documentadas (nunca credenciales reales) y dependencias declaradas. |
| Human-in-the-loop (bonus) | Código + sección en el README | Confirmación explícita antes de crear un ticket, con un ejemplo documentado de aprobación y de rechazo. |

## 🧾 Formato de salida esperado

El formato exacto lo definís vos; lo mínimo es que cada respuesta permita ver la ruta que tomó el sistema y cuánto costó.

```json
{
  "query": "¿En qué estado está mi ticket TICK-A1B2C3?",
  "route": ["IT"],
  "answer": "Tu ticket TICK-A1B2C3 (IT: configuración de mail corporativo) está en estado OPEN.",
  "tools_used": ["get_ticket_status"],
  "steps": 2,
  "stop_reason": "respuesta",
  "cost_usd": 0.0012,
  "trace_id": "ff66a2b66a13c75f4d3ea52953c637e1"
}
```

Tené en cuenta lo aprendido en el Módulo 3: anatomía de un agente y loop engineering (Clase 1), LangGraph (Clase 2), sistemas multi-agente (Clase 3), MCP (Clase 4) y trazabilidad y evals de agentes (Clase 5).

## ✅ Checklist de entrega

- [ ] Claves de API (LLM y Langfuse) cargadas por variable de entorno, nunca en el código.
- [ ] El sistema responde por comando al menos una consulta de cada dominio y una que usa el server MCP.
- [ ] El server MCP corre como proceso separado y valida sus entradas.
- [ ] La suite de evals corre por comando y sus resultados están reflejados en el README.
- [ ] Las trazas de demostración están disponibles en Langfuse.
- [ ] README y código consistentes entre sí: alguien que clone el repo debería poder instalarlo y ejecutarlo sin preguntarte nada.
