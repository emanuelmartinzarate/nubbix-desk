# Registro de uso de IA

Qué se le pidió a la IA (Claude Code), qué se decidió y quién lo decidió. Se actualiza al cerrar cada tarea.

**Quién decidió:** «Usuario» = lo eligió el usuario (marca [U] del diseño). «Claude, aprobado» = propuesta de
Claude que el usuario aprobó junto con el diseño (marca [P]). «Claude (implementación)» = decisión tomada al
implementar, que el usuario no revisó.

Diseño completo: [`superpowers/specs/2026-12-28-nubbix-desk-design.md`](superpowers/specs/2026-12-28-nubbix-desk-design.md).

| Fecha | Pedido | Decisión | Quién decidió |
|---|---|---|---|
| 2026-12-28 | Definir el alcance | Todo lo obligatorio, más confirmación humana antes de crear un ticket (bonus) y especialistas en paralelo con merge (extra credit) | Usuario |
| 2026-12-28 | Elegir cómo rutear | LLM con salida estructurada validada, en vez de reglas + LLM o embeddings | Usuario |
| 2026-12-28 | Elegir la forma del especialista | Subgrafo propio modelo ↔ herramientas, en vez de un agente prearmado o un pipeline fijo | Usuario |
| 2026-12-28 | Reusar el RAG de M2 | Copiarlo al repo, con un solo índice y filtro por dominio | Usuario |
| 2026-12-28 | Elegir modelos | Claude Haiku 5.5 para router y especialistas, configurable por rol | Usuario |
| 2026-12-28 | Elegir transporte del server MCP | stdio, en vez de HTTP | Usuario |
| 2026-12-28 | Comparar arquitecturas | Un solo cliente LLM para el loop a mano y el grafo, para que la comparación mida la arquitectura | Claude, aprobado |
| 2026-12-28 | Definir la línea base | El loop a mano (agente único) es entregable, referencia de la migración y línea base | Usuario |
| 2026-12-28 | Validar la salida del router | El código valida y reintenta una vez; si sigue inválida, corta con `error` | Claude, aprobado |
| 2026-12-28 | Permisos de tickets | Solo el especialista de IT opera tickets, de cualquier categoría | Usuario |
| 2026-12-28 | Problema técnico sin pedido de ticket | Se responde con la documentación y se sugiere crear uno; no se crea | Claude, aprobado |
| 2026-12-28 | Unir respuestas de varios especialistas | Una llamada de merge que integra las partes sin agregar datos | Usuario |
| 2026-12-28 | Falla de un especialista | Se responde con lo obtenido y se declara qué falta; no cuenta como éxito | Claude, aprobado |
| 2026-12-28 | Identidad del empleado | El email viene de `--user`, lo agrega el código y el modelo no lo ve; un ticket ajeno da `NOT_FOUND` | Usuario |
| 2026-12-28 | Esquema de tickets | Agregar `created_at` e `idempotency_key` única para no duplicar al reanudar | Claude, aprobado |
| 2026-12-28 | Forma de la confirmación humana | Pregunta s/n en terminal; sin terminal, `pendiente_confirmacion` y `--resume <id> --approve/--reject` | Usuario |
| 2026-12-28 | Quién puede reanudar | Solo el mismo `--user` que inició la consulta | Claude, aprobado |
| 2026-12-28 | Límites por consulta | 12 llamadas al LLM, USD 0,02 y 60 s, configurables | Usuario |
| 2026-12-28 | Definir «paso» | Un paso es una llamada al LLM (router, especialista o merge) | Claude, aprobado |
| 2026-12-28 | Presupuesto en paralelo | Se reserva una llamada para el merge y el resto se reparte en partes iguales entre las ramas | Claude, aprobado |
| 2026-12-28 | Tiempo de la confirmación | La espera de la persona no cuenta en el límite de tiempo | Claude, aprobado |
| 2026-12-28 | Qué hacer al cortar por límite | Mensaje fijo con el motivo y a quién contactar, sin más llamadas | Usuario |
| 2026-12-28 | Funcionar sin Langfuse | Sin claves el sistema funciona, avisa y devuelve `trace_id` nulo | Claude, aprobado |
| 2026-12-28 | Cómo entregar las trazas | Compose local en el repo, export JSON y capturas, y corrida final en un proyecto cloud con invitación | Usuario |
| 2026-12-28 | Armar el compose de Langfuse | Partir del oficial (v4), sin gateway de IA, sin telemetría, puertos en localhost y proyecto con claves de demo | Claude, aprobado |
| 2026-12-28 | Tamaño del dataset | 40 casos | Usuario |
| 2026-12-28 | Casos de tickets en el dataset | 5 de creación (3 aprobados, 2 rechazados) y 4 de consulta (incluye inexistente y ajeno) | Claude, aprobado |
| 2026-12-28 | Revisar las etiquetas | Claude propone los casos y el usuario revisa las 40 etiquetas el 30/12 | Usuario |
| 2026-12-28 | Medir el éxito end-to-end | Verificación por código (ruta, herramientas, `stop_reason`, base) y juez `gpt-6-luna`; tienen que pasar ambos | Usuario |
| 2026-12-28 | Tope de costo de evals | USD 1 por corrida | Claude, aprobado |
| 2026-12-28 | Repositorio | `nubbix-desk`, público desde el inicio, commits chicos a `main` | Usuario |
| 2026-12-28 | Registrar el uso de IA | Este archivo, desde el primer día | Claude, aprobado |
| 2026-12-28 | Planificar los días | Calendario del diseño (§12); si hay atraso se recorta primero el paralelo | Claude, aprobado |
| 2026-12-28 | Cliente LLM y presupuesto | `call_llm` como única puerta al LLM; effort bajo y sin razonamiento previo, con el valor de `thinking` propio de cada modelo (verificado en la documentación); `API_MAX_RETRIES` cuenta reintentos, sin el primer intento; los números de configuración fuera de rango se rechazan | Claude (implementación) |
| 2026-12-28 | Server MCP de tickets | El server valida todo y no confía en el cliente; la clave de idempotencia de otro empleado da `INVALID_INPUT`; el email se compara sin mayúsculas ni espacios de los bordes; la descripción se guarda sin espacios de los bordes y sin caracteres de control (salvo salto de línea y tabulación); el server no crea el directorio de la base y ante un fallo responde `INTERNAL` sin detalles | Claude (implementación) |
| 2026-12-28 | Caja de herramientas y cliente MCP | El server arranca desde la raíz del repo, con la ruta absoluta de la base y sin las API keys, y corta a los 10 s; el cliente reemplaza por `?` los surrogates sueltos; los argumentos se validan antes de llamar; un código de error desconocido es `fatal`; las búsquedas van de a una porque el stemmer guarda estado; la creación informa el ticket que devolvió el server | Claude (implementación) |
| 2026-12-28 | Loop de agente a mano | Primero se revisan las llamadas del turno (rechazos y confirmación) y después se ejecutan en orden; el cupo de un ticket por turno lo usa el primer pedido válido; un pedido rechazado sin ejecutarse no figura en `tools_used`; un error de herramienta `fatal` corta sin ejecutar el resto; sin terminal (o sin escribir `s`) la confirmación es un no; si el server de tickets no arranca, sale con código 1; los bytes inválidos de la consulta se reemplazan por `?` | Claude (implementación) |
| 2026-12-28 | Corte después de crear un ticket | Un corte no oculta lo que sí se hizo: el código agrega al mensaje fijo «El ticket TICK-XXXXXX sí quedó creado.», con el ID de la respuesta del server; `stop_reason` no cambia | Claude (implementación) |
| 2026-12-28 | Semántica del turno (revisión del loop) | Un pedido rechazado por «Un ticket por vez» no cuenta como llamada repetida al reintentarlo (un duplicado idéntico en el mismo turno sí corta); una herramienta que arrancó figura en `tools_used` aunque falle; la confirmación muestra los argumentos ya limpios, los que se guardan; si un alta aprobada falla, el mensaje avisa que no se sabe si el ticket quedó creado | Claude (implementación) |
| 2026-12-28 | Borrador del dataset de evaluación | Claude redactó las 40 consultas y sus etiquetas a partir de los tres documentos, sin mirar respuestas del sistema; las dudas están en `evals/dataset-review.md`. **Pendiente de la revisión del usuario** | Claude (implementación) |
| 2026-12-28 | Router | Prompt `router_v1` con los temas de cada documento; la salida se rechaza también si está cortada o trae claves de más; el reintento devuelve el texto inválido (si no está en blanco) con el error y el formato válido, sin una lista de ejemplo. La primera versión de la regla de fuera de alcance traía ejemplos, tomados de las instrucciones del coordinador, que se superponían con temas de la evaluación (contaminación); se quitaron antes de cualquier medición y el alcance se define solo por los temas de los especialistas. Pruebas reales (no son métrica): con el primer prompt, 5 de 6 como se esperaba; en la revisión, 4 de 6 (dos pedidos de ticket sobre reintegros sumaron Finance). La regla de tickets cubre ahora crear y consultar; prueba con 6 consultas inventadas, 3 corridas cada una: 5 bien 3/3 y **una sigue fallando 0/3** (un pedido de ticket sobre un feriado suma HR además de IT); no se siguió ajustando | Claude (implementación) |
| 2026-12-28 | Revisión del dataset | El usuario revisó las 40 filas en conversación con Claude. Objetó q10 y q38 (se reemplazó la consulta) y q28 y q31 (la respuesta decía solo el estado del ticket). Claude recomendó respuestas más cortas o precisas en q06, q13, q14, q15, q26, q27 y q32, y el usuario las aceptó. La redacción nueva de q28 y q31 es de Claude, a partir de ese pedido | Usuario |
| 2026-12-28 | Última novedad del ticket | La tabla guarda `last_update` y `last_update_at` para que una consulta de estado cuente en qué se avanzó o qué falta. Que ninguna herramienta los escriba (los cargaría el equipo que atiende el ticket) lo definió Claude al diseñarlo | Usuario (informar el avance y guardar la última novedad); Claude (que ninguna herramienta los escriba) |
| 2026-12-28 | Cómo se guarda la novedad | Las dos columnas van juntas o ninguna (restricción en la base); una base anterior se actualiza sola al abrirla; sin novedad, el modelo recibe «Todavía sin novedades» | Claude (implementación) |
| 2026-12-28 | Especialista como subgrafo | Un solo subgrafo para los tres dominios, con los mismos cortes que el loop a mano; las reglas puras del turno se comparten en `desk/turn.py` y el `while` con sus cortes queda en el loop. Los mismos guiones corren contra los dos agentes y se comparan también los mensajes que recibe el modelo. Solo un `true` explícito aprueba un ticket. Un error inesperado queda en `stop_reason: error` y no corta las otras ramas. Prompts `specialist_*_v1`: las reglas del agente único más responder solo la parte del dominio. Claude tuvo a la vista consultas del dataset (llegaron en el contexto y en las notas de avance) y no las usó en prompts ni en tests. Prueba real (no es métrica): un ticket de IT inventado, pausado, reanudado con otra conexión y aprobado; 2 llamadas, USD 0,0005 | Claude (implementación) |
| 2026-12-28 | Ajustes del especialista y del loop a mano (revisión) | La descripción de un ticket lleva solo lo que contó el empleado; si falta un dato, se nombra el área (People o Finance) sin inventar canales, y `#it-help` queda para IT; se pide el ID que falta y se dice si el ticket no se encontró o no se creó. Un error inesperado del LLM es `error` también en el loop a mano. Un hilo aislado es para una sola consulta: si se reusa, empieza de cero. Prueba real (no es métrica), 7 consultas inventadas, 14 llamadas, USD 0,0036: 6 de 7 bien a la primera; en la otra el modelo pedía permiso en el texto en vez de llamar a la herramienta, se corrigió el prompt una vez y pasó. El prompt del agente único recibió las mismas reglas y no se probó con el modelo real | Claude (implementación) |
