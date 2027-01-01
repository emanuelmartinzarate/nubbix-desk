# Nubbix Desk

Mesa de ayuda interna multi-agente: un router deriva cada consulta a especialistas de HR, IT y Finance, que responden con
la documentación de la empresa y operan tickets por un server MCP propio.

**Resultado:** 120/120 rutas correctas y 111/120 consultas resueltas, a USD 0,00110 por consulta. Un agente único, sin
grafo, resuelve 103/120 a USD 0,00089. Son 40 casos por 3 repeticiones
([`20261231T050336Z_both_parallel`](evals/results/20261231T050336Z_both_parallel.md)). Leé el número con
[estas salvedades](#cómo-leer-la-comparación).

## Para evaluar en 15 minutos

Hay cuatro formas de verlo, de menor a mayor preparación:

| Opción | Qué hace falta | Qué se ve |
|---|---|---|
| Solo leer | Nada | [Resultados](#resultados), [ejemplos](docs/examples/) y [ocho trazas](docs/traces/README.md) |
| Correr los tests | Python 3.12. Pasos 1 y 6 | La suite completa, sin red ni claves |
| Usar el sistema | Además, una clave de Anthropic. Pasos 1 a 5 | Consultas y tickets reales, a unos USD 0,001 cada uno |
| Completo | Además, Docker y una clave de OpenAI | [Trazas en la web de Langfuse](#con-trazas-langfuse) y [evals](#evals) con el juez |

Docker se usa solo para Langfuse: la aplicación corre con Python y arranca sola el server MCP. Se probó en Linux (WSL2). En
Windows conviene usar WSL; en Windows nativo y en macOS no se probó.

Todo se corre desde la raíz del repo. En Debian o Ubuntu, el paso 1 necesita el paquete `python3.12-venv`. Con `uv` alcanza `uv venv --seed -p 3.12 .venv`.

```bash
# 1. Clonar e instalar
git clone https://github.com/emanuelmartinzarate/nubbix-desk.git
cd nubbix-desk
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Configurar: completar ANTHROPIC_API_KEY en .env
cp .env.example .env

# 3. Armar el índice. La primera vez descarga el modelo de embeddings (unos 465 MB)
# Hay que repetirlo si cambian los documentos
python -m ingest.ingest

# 4. Una consulta de un área y una de dos
python src/main.py "¿Cuántos días me dan si me caso?" --user ana@nubbix.com
python src/main.py "Trabajo desde un café: ¿tengo que usar la VPN? ¿Y qué día se cobra el sueldo?" --user ana@nubbix.com

# 5. Un ticket, por el server MCP. En una terminal pregunta si lo crea [s/N]
python src/main.py "Necesito un ticket para pedir un teclado nuevo, al mío se le traban las teclas." --user ana@nubbix.com

# 6. Tests, sin red ni claves (unos 3 minutos)
python -m pytest -q
```

Después, para mirar: [resultados](#resultados), [un caso que falla](#un-caso-que-falla-explicado-con-su-traza) y
[dónde está cada requisito](#dónde-está-cada-requisito).

### Con trazas (Langfuse)

Es opcional. Sin claves el sistema funciona igual: avisa por stderr y `trace_id` sale en `null`.

```bash
docker compose -f infra/langfuse/docker-compose.yml up -d --wait
```

En `.env`, las claves de demo, que valen solo en local:

```bash
LANGFUSE_HOST=http://localhost:3000
LANGFUSE_PUBLIC_KEY=pk-lf-nubbix-demo
LANGFUSE_SECRET_KEY=sk-lf-nubbix-demo
```

La web está en <http://localhost:3000>: usuario `demo@nubbix.com`, contraseña `demo-solo-local`, solo para esta instancia
local. Arranca vacía y muestra las consultas que se hagan desde ahí. Cómo pararlo y qué trae cada traza:
[`infra/langfuse/README.md`](infra/langfuse/README.md).

### Evals

```bash
python evals/runner.py --system both --type cross_domain --limit 1   # prueba corta, menos de USD 0,01
python evals/runner.py --system both --repeat 3 --concurrency 6      # la corrida publicada: USD 0,28 y unos 5 minutos
python evals/runner.py --system both --concurrency 1 --no-judge      # latencia
python evals/conversations.py --repeat 3                             # memoria: USD 0,10 y unos 2 minutos
python scripts/check_readme.py                                       # los números de este README contra los JSON
```

El juez usa `OPENAI_API_KEY`. Con `--no-judge` no hace falta, pero solo corren los controles de código.

## Uso

```text
python src/main.py "consulta" --user EMAIL [--continue THREAD_ID] [--sequential] [--verbose]
python src/main.py --resume HILO:CONFIRMACION --user EMAIL (--approve | --reject) [--verbose]
python -m agents.handwritten_agent "consulta" --user EMAIL
```

`stdout` lleva solo el JSON; avisos y preguntas van a `stderr`. `--sequential` corre un especialista por vez y
`--verbose` muestra una línea por nodo. El tercer comando es el agente único.

Las salidas que siguen son reales, recortadas; están completas en [`docs/examples/`](docs/examples/). Se generaron con la
versión final y Langfuse activo. La redacción puede variar de una corrida a otra.

### Seguir una conversación

Cada respuesta trae su `thread_id`. Con `--continue`, la consulta siguiente se entiende como parte de esa charla:

```bash
python src/main.py "¿Cuántos días me tocan por el nacimiento de mi hijo?" --user ana@nubbix.com
python src/main.py "¿y si en vez de eso es adopción?" --user ana@nubbix.com --continue THREAD_ID
```

La salida suma `standalone_query`, con lo que se entendió: «¿Cuántos días de licencia me corresponden si es por adopción de
un hijo?». Sin `--continue`, cada consulta empieza de cero.

### Aprobar un ticket

Sin terminal interactiva, la consulta queda en pausa y devuelve los dos comandos para seguir:

```json
{
  "query": "Abrime un ticket, porfa: el monitor de mi escritorio parpadea desde ayer.",
  "route": ["IT"],
  "answer": "Necesito tu confirmación para crear este ticket.\nCategoría: IT\nDescripción: El monitor de mi escritorio parpadea desde ayer. […]",
  "tools_used": [],
  "steps": 2,
  "stop_reason": "pendiente_confirmacion",
  "cost_usd": 0.0006314,
  "trace_id": "ebd11bdd942b615b228a7304396a6aec"
}
```

Se retoma con el comando que vino en la respuesta, incluso desde otro proceso:

```bash
python src/main.py --resume HILO:CONFIRMACION --user ana@nubbix.com --approve
```

```json
{
  "answer": "Listo, creé el ticket **TICK-NY1JLL** de IT por el monitor de tu escritorio que parpadea desde ayer. Está abierto y todavía sin novedades.",
  "tools_used": ["create_ticket"],
  "steps": 3,
  "stop_reason": "respuesta",
  "cost_usd": 0.0010466,
  "trace_id": "ebd11bdd942b615b228a7304396a6aec"
}
```

### Rechazar un ticket

Mismo comando con `--reject`. El server MCP no recibe ninguna llamada y `tools_used` queda vacío:

```json
{
  "answer": "No se creó el ticket: lo rechazaste antes de que se generara. Si querés, puedo volver a proponerlo cuando quieras.",
  "tools_used": [],
  "steps": 3,
  "stop_reason": "respuesta",
  "cost_usd": 0.0010346,
  "trace_id": "ac4281f5c4a242c88775f47b892c2c86"
}
```

### Salida

| Campo | Qué es |
|---|---|
| `route` | Áreas elegidas. `[]` es fuera de alcance; `null`, que el router falló, o que contestó el agente único |
| `steps` | Llamadas al LLM que respondieron, sumando router, especialistas y merge |
| `stop_reason` | `respuesta`, `fuera_de_alcance`, `pendiente_confirmacion`, `max_pasos`, `max_costo`, `max_tiempo`, `llamada_repetida` o `error` |
| `trace_id` | La traza en Langfuse. Se conserva al reanudar |
| `thread_id` | La consulta guardada, para retomarla o seguir la charla |
| `standalone_query` | Solo con `--continue`: la consulta completa, tal como se entendió |

Códigos de salida: 0, consulta procesada, cortada por un límite o en pausa; 1, error; 2, uso o configuración; 130, Ctrl+C.

## Arquitectura

```mermaid
flowchart TD
    Q["consulta + --user"] --> R["router<br/>elige áreas, el código valida"]
    Q -- "con --continue" --> W["rewrite<br/>completa la pregunta con la charla"] --> R
    R -- "ninguna área, error o corte" --> X["texto fijo"]
    R -- "HR" --> HR["especialista HR"]
    R -- "IT" --> IT["especialista IT"]
    R -- "Finance" --> FI["especialista Finance"]
    HR --> M["merge<br/>llama al LLM solo si hay 2 o más partes"]
    IT --> M
    FI --> M
    M --> O["JSON"]
    X --> O
```

Los tres especialistas son el mismo subgrafo, con otro prompt, otro documento y otras herramientas:

```mermaid
flowchart LR
    S[start] --> MO["model"]
    MO -- "respuesta o corte" --> F([fin])
    MO -- "pide herramientas" --> T["tools"]
    MO -- "pide crear un ticket" --> C{{"confirm: pausa hasta<br/>aprobar o rechazar"}}
    C --> T
    T -- "resultados" --> MO
    T -- "error fatal" --> F
    T <-. "search_docs" .-> I[("índice, filtrado por área")]
    T <-. "tickets, solo IT, por stdio" .-> P["server MCP"] --- DB[("SQLite")]
```

| Carpeta | Contenido |
|---|---|
| `agents/` | Loop a mano, memoria, router, especialista, merge y grafo |
| `src/desk/` | Cliente LLM, presupuesto, herramientas, cliente MCP, trazas, CLI y RAG de M2 |
| `mcp_server/` | Server de tickets, validación y acceso a SQLite |
| `ingest/`, `data/corpus/` | Ingesta y los tres documentos |
| `prompts/` | Un YAML por rol, con versión |
| `evals/` | Dataset, runner, juez y resultados |

## Decisiones

### Router: un LLM con salida validada

- **Por qué:** los cruces y los pedidos de acción no se separan bien con palabras clave. El prompt del router está aparte de
  los de respuesta y se mide solo.
- **Control:** el código valida la salida, reintenta una vez y, si sigue mal, corta con `error`. Un área inventada nunca
  llega al grafo.
- **Costo:** una llamada más por consulta. A cambio, lo que está fuera de alcance termina en 1 paso.
- **Descartado:** reglas más LLM, por ser dos mecanismos para evaluar; embeddings, por débiles con cruces y acciones.

### Cortes: los decide el código

| Regla | Valor | Qué evita |
|---|---|---|
| Llamadas al LLM | 12 | Un loop que no termina |
| Costo | USD 0,02 | Una consulta cara |
| Tiempo | 60 s | Un proveedor que no responde. La espera de la persona no cuenta |
| Llamada repetida | Misma herramienta y mismos argumentos | Dar vueltas sin avanzar |
| Error fatal | Clave inválida, server caído | Insistir en lo que no se arregla |

Se controla antes de cada llamada. Con varias áreas se reservan una llamada y hasta 10 s para el merge, y el resto se
reparte. Los errores pasajeros (408, 409, 429, 5xx, timeout) se reintentan, con la espera que pida el proveedor; si no entra
en el tiempo que queda, termina en `error`. Los argumentos inválidos vuelven al modelo; un «no encontrado» es un resultado,
no un error. Un corte da un mensaje fijo que cuenta también los tickets que sí se crearon.

**Los límites están holgados a propósito.** En la corrida final lo máximo fue 8 llamadas, USD 0,0033 y 7,0 s, y ninguna
consulta se cortó. El detalle está en [`docs/iteration-log.md`](docs/iteration-log.md#límites-por-consulta-se-mantienen).

### Por qué un grafo y no el agente único

El loop a mano ([`agents/handwritten_agent.py`](agents/handwritten_agent.py)) es la línea de base. Usa el mismo cliente,
las mismas herramientas y los mismos límites que el grafo, así que la comparación mide la arquitectura.

**Conviene el grafo cuando:**
- importa que cada agente vea solo lo suyo. HR no puede leer el documento de Finance ni tocar tickets, y eso está en el
  código, no en el prompt;
- hay que frenar lo que está fuera de alcance: 12/12 contra 6/12, y a menor costo, USD 0,00022 contra USD 0,00040;
- hay que saber si falló la ruta o la respuesta, y mejorar un área sin tocar las otras.

**No conviene cuando** el corpus es chico y entra en un solo contexto. Con estos tres documentos, el agente único cuesta
menos, tarda menos y resuelve un poco mejor los cruces, 13 contra 11 de 15, porque ve todos los fragmentos juntos. Si
solo importara contestar preguntas de documentación, elegiría el agente único.

### Server MCP

Proceso aparte, por stdio ([`mcp_server/server.py`](mcp_server/server.py)), con `create_ticket` y `get_ticket_status`.
No confía en el cliente:

- Valida email, categoría, largo de la descripción, caracteres de control y formato `TICK-` más 6 letras o números. El
  SQL es parametrizado.
- Devuelve errores tipados: `INVALID_INPUT`, `NOT_FOUND` e `INTERNAL`, este último sin detalles internos.
- Un ticket ajeno da `NOT_FOUND`, igual que uno que no existe.
- El email lo pone el código desde `--user`: el modelo no lo ve ni lo puede cambiar. El server no recibe las claves de API.

**Cambios al esquema de referencia:**

| Columna | Para qué |
|---|---|
| `created_at` | Fecha de alta |
| `idempotency_key`, única | Reintentar o reanudar dos veces no duplica un ticket |
| `last_update` y `last_update_at` | La última novedad. Van las dos o ninguna. La carga quien atiende el ticket: ninguna herramienta la escribe |

stdio no necesita levantar un servicio ni autenticarlo; a cambio, cada consulta arranca su propio proceso.

### Confirmación humana (bonus)

El grafo se interrumpe con `interrupt` antes de crear el ticket y guarda el estado en SQLite. Solo puede responder el
mismo `--user`, vale la primera decisión aunque lleguen dos a la vez, y cada respuesta queda atada al ticket que se mostró.
Si la respuesta del modelo no dice que un ticket rechazado no se creó, lo agrega el código.

En la corrida final hubo **0 tickets creados sin aprobación y 6 de 6 rechazos respetados** en cada sistema. El costo es
que la consulta queda guardada en disco hasta que alguien la responda.

### Especialistas en paralelo (extra credit)

Los 5 cruces, 3 repeticiones, concurrencia 1 ([paralelo](evals/results/20261231T050843Z_graph_parallel.md),
[secuencia](evals/results/20261231T051129Z_graph_sequential.md)):

| | Paralelo | Secuencia |
|---|---|---|
| Latencia p50 | 5,33 s | 8,49 s |
| Latencia p95 | 7,00 s | 10,30 s |
| USD por consulta | 0,00263 | 0,00266 |
| Éxito común | 13/15 | 10/15 |

Baja la mediana un 37 % sin costar más. La diferencia de éxito no se le atribuye al paralelo: las ramas reciben lo mismo en
los dos modos, y son 5 consultas. A cambio, una rama no ve el gasto de las otras; por eso el presupuesto se reparte antes.

### Memoria entre consultas (extra credit)

Con `--continue`, un paso previo al router reescribe la pregunta con los últimos tres turnos y el resto del grafo recibe la
pregunta completa.

- **Por qué así:** el router y los especialistas no cambian, y una consulta suelta no paga nada. Pasarles la charla a todos
  costaba más y obligaba a medir todo de nuevo.
- **Control:** solo la sigue el mismo `--user`; una charla ajena da el mismo error que una que no existe. La reescritura gasta
  del mismo presupuesto y, si falla, la consulta termina en `error` en vez de contestar otra cosa.
- **Costo:** una llamada más al LLM. En Langfuse, la charla es una sesión con una traza por turno.

Medido con 10 charlas y 3 repeticiones, mirando solo la última pregunta
([`20270101T200751Z_conversations`](evals/results/20270101T200751Z_conversations.md)):

| | Con memoria | Sin memoria |
|---|---|---|
| Ruta correcta | 26/30 | 14/30 |
| Éxito, con la ruta | 25/30 | 7/30 |
| USD de la última consulta | 0,00111 | 0,00045 |

- **«Sin memoria» es un piso:** ocho de las diez preguntas están elegidas para que no se entiendan solas. Cuesta menos porque
  suele terminar en fuera de alcance.
- **Las otras dos cambian de tema,** para ver que la charla no se mezcle: 5/6 con memoria y 6/6 sin ella.
- **De las 5 fallas, 4 son de ruta con la respuesta bien.** En c07 pregunta por un ticket sobre un recibo: la pregunta completa
  nombra el recibo y el router suma Finance, las 3 veces.
- Son pocos casos, y los escribió la misma IA que hizo el código; una persona los
  [revisó](evals/conversations-review.md) antes de correrlos. No se ajustó nada después de ver los resultados.

Las 40 consultas de siempre, una pasada con este código: 38/40 y 40/40 rutas
([`20270101T200751Z_graph_parallel`](evals/results/20270101T200751Z_graph_parallel.md)). Fallaron q06 y q07.

## Resultados

El dataset tiene 40 casos en 7 tipos, con las etiquetas revisadas una por una por una persona. El **éxito** exige que
pasen los controles de código (herramientas, corte, base de tickets y confirmaciones) y que un juez (`gpt-6-luna`) no
encuentre faltantes ni contradicciones. El **éxito común** no mira la ruta, para poder comparar con el agente único.

Antes: [`20261231T035555Z_both_parallel`](evals/results/20261231T035555Z_both_parallel.md), commit e938ac3.
Final: [`20261231T050336Z_both_parallel`](evals/results/20261231T050336Z_both_parallel.md), commit 5bc266a.

| | Grafo, antes | Grafo, final | Agente único, antes | Agente único, final |
|---|---|---|---|---|
| Routing accuracy | 114/120 | 120/120 | no aplica | no aplica |
| Éxito completo, con la ruta | 96/120 | 111/120 | no aplica | no aplica |
| **Éxito común** | **98/120** | **111/120** | **101/120** | **103/120** |
| Pasos por consulta | 3,23 | 3,23 | 1,88 | 1,88 |
| USD por consulta | 0,00096 | 0,00110 | 0,00082 | 0,00089 |

Éxito común por tipo:

| Tipo | Grafo, antes | Grafo, final | Agente único, antes | Agente único, final |
|---|---|---|---|---|
| HR | 21/24 | 21/24 | 19/24 | 18/24 |
| IT | 15/18 | 18/18 | 18/18 | 18/18 |
| Finance | 17/24 | 22/24 | 19/24 | 21/24 |
| Crear ticket | 12/15 | 15/15 | 15/15 | 15/15 |
| Estado de ticket | 12/12 | 12/12 | 12/12 | 12/12 |
| Cruce de áreas | 10/15 | 11/15 | 12/15 | 13/15 |
| Fuera de alcance | 11/12 | 12/12 | 6/12 | 6/12 |

Ruta, pasos y costo por tipo en la corrida final:

| Tipo | Routing | Pasos, grafo | USD, grafo | Pasos, agente único | USD, agente único |
|---|---|---|---|---|---|
| HR | 24/24 | 3,00 | 0,00080 | 1,88 | 0,00090 |
| IT | 18/18 | 3,00 | 0,00121 | 2,00 | 0,00098 |
| Finance | 24/24 | 3,00 | 0,00082 | 2,00 | 0,00098 |
| Crear ticket | 15/15 | 3,00 | 0,00106 | 2,00 | 0,00079 |
| Estado de ticket | 12/12 | 3,00 | 0,00104 | 2,00 | 0,00078 |
| Cruce de áreas | 15/15 | 6,40 | 0,00265 | 2,00 | 0,00118 |
| Fuera de alcance | 12/12 | 1,00 | 0,00022 | 1,00 | 0,00040 |

Latencia, 40 casos con concurrencia 1
([`20261231T051505Z_both_parallel`](evals/results/20261231T051505Z_both_parallel.md)):

| | Grafo | Agente único |
|---|---|---|
| p50 | 2,90 s | 2,38 s |
| p95 | 5,77 s | 3,16 s |

**Verificación de una pasada, después de los arreglos de la revisión final**
([`20261231T065505Z_both_parallel`](evals/results/20261231T065505Z_both_parallel.md), commit 1f82447): el grafo resolvió 39/40
y el agente único 34/40, con 40/40 rutas correctas y 0 tickets creados sin aprobación. Sirve para ver que los arreglos no
rompieron nada. **El resultado que vale sigue siendo 111/120:** una pasada no se compara con tres repeticiones. Lo que se
corrigió después de esa pasada actúa cuando algo falla.

### Cómo leer la comparación

- **6 de los 8 puntos de diferencia vienen de fuera de alcance.** En lo demás los dos están casi iguales, y el agente único
  sigue adelante en los cruces, 13 contra 11.
- **Antes del ajuste ganaba el agente único,** 101 contra 98.
- **El ajuste favoreció al grafo.** Se cambiaron el router y el merge, que el agente único no tiene. Su prompt propio no se
  tocó; recibió solo las mejoras de las herramientas compartidas.
- **El resultado final puede ser optimista.** Las causas se encontraron mirando fallas de estas mismas 40 consultas.
  En 22 consultas nuevas, con controles de código y no con el juez, el grafo pasó de 53/88 a 66/88. Dos de ellas
  guiaron el último cambio.
- **Hay parecidos con el dataset.** Tres consultas de desarrollo se parecen a q13, q14 y q15. La nota del router de que los
  bonos son de Finance, sea cual sea la modalidad, sale del documento, pero coincide con q21. El primer prompt del
  router tenía ejemplos cercanos al dataset, que se quitaron antes de medir.
- **Son 40 consultas, no 120.** Las repeticiones de un caso no son muestras independientes.
- **El juez tiene casos discutibles.** Tres, según la auditoría: aceptarlos da 112 y 105. Una segunda lectura suma q38 del
  agente único, tres veces: 112 y 108. Detalle en [`docs/judge-audit.md`](docs/judge-audit.md).

Qué se cambió, por qué y qué empeoró en el camino: [`docs/iteration-log.md`](docs/iteration-log.md).

### Un caso que falla, explicado con su traza

**q33:** «cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan?». El grafo falla las 3 veces en
la corrida final. Hay que unir un dato de HR (son $45.000 y se cobran con el sueldo) con uno de Finance (el sueldo se paga
el último día hábil).

Lo que muestra [la traza de la repetición 2](docs/traces/6ec2ca59edb9850dbfb26cf0d4672a23.json):

1. **Router:** `["HR", "Finance"]`. Correcto.
2. **HR** encuentra el monto, dice que se liquida en el recibo de sueldo y que la fecha la tiene Finanzas. Correcto.
3. **Finance** busca «reintegro internet en casa monto mensual» y «fecha de depósito reintegros». Recibe la sección con la
   fecha de cobro. Contesta que los haberes se pagan el último día hábil, «pero eso no es un reintegro por internet».
4. **Merge** recibe las dos mitades, descarta la fecha y responde que «la documentación no indica un día específico».

**Causa:** los especialistas no ven lo que encontró el otro. Finance no sabe que ese dinero se cobra con el sueldo, así que
presenta la fecha como algo ajeno, y el merge le cree en vez de unir los datos. No falló la ruta ni la búsqueda. En la
repetición 1 es peor: Finance ni siquiera menciona la fecha.

No falla siempre: con el mismo código acertó 4 de 9 veces, contando las corridas de cruces. Las otras trazas y un posible
arreglo, sin medir, están en [`docs/iteration-log.md`](docs/iteration-log.md#un-caso-que-falla-q33).

**Para reproducirlo en Langfuse.** Es una falla conocida que quedó sin corregir. Con [Langfuse levantado](#con-trazas-langfuse) y
`OPENAI_API_KEY` para el juez:

```bash
python evals/runner.py --system graph --type cross_domain --limit 2 --repeat 5   # q32 y q33, unos USD 0,03
```

La salida marca cada repetición con `ok` o `FALLA`. En Langfuse, las que fallan tienen los scores `routing: True` y
`exito: False`: la ruta estuvo bien y la respuesta no. En una de q33, compará la salida de `especialista:Finance` con la de
`merge`. La respuesta correcta une los dos datos: $45.000, que se cobran con el sueldo el último día hábil del mes.

Como no falla siempre, puede hacer falta repetir el comando. Cada corrida deja dos archivos nuevos en `evals/results/`. Sin clave
de OpenAI se puede hacer la consulta suelta, que deja la traza pero no los scores:

```bash
python src/main.py "cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan?" --user ana@nubbix.com
```

## Trazas

Cada consulta es una traza: router, especialistas, llamadas al LLM con tokens y costo, herramientas, confirmación y
merge. Al reanudar un ticket se sigue en la misma.

Se pueden ver de dos maneras, sin crear ninguna cuenta:

- **En el repo:** [`docs/traces/README.md`](docs/traces/README.md) muestra el árbol de ocho trazas exportadas, con ruta,
  agentes, herramientas, pasos, tiempos y costo.
- **En la web de Langfuse:** se levanta en local con un comando y un usuario de demo, como explica
  [Con trazas](#con-trazas-langfuse). Arranca vacía: muestra las consultas que hagas desde ahí, no estas ocho.

Las ocho salen de la corrida final del grafo:

| Tipo | Caso | Archivo |
|---|---|---|
| HR | q07 | [`dc14f130…`](docs/traces/dc14f1303e6aa4ab91eab6c424e32549.json) |
| IT | q13 | [`243dbf5b…`](docs/traces/243dbf5bc55f7a025675d86cdf0ac512.json) |
| Finance | q17 | [`006cbe52…`](docs/traces/006cbe52bbf63a0f5cfb69c70c65261c.json) |
| Crear ticket, aprobado | q25 | [`e4e8cbdd…`](docs/traces/e4e8cbdd0c0009213ea6c26707d18902.json) |
| Estado de ticket | q31 | [`52d62e4a…`](docs/traces/52d62e4a9ab03137cee01f63e67bfeb2.json) |
| Cruce de tres áreas | q36 | [`574ad5a3…`](docs/traces/574ad5a331ac9fdfc3b57ecc04589938.json) |
| Fuera de alcance | q39 | [`0951a275…`](docs/traces/0951a27583a470bff221dba2323b382d.json) |
| **Falla** | q33 | [`6ec2ca59…`](docs/traces/6ec2ca59edb9850dbfb26cf0d4672a23.json) |

Para leerlas: `observations` está en orden de inicio y `parentObservationId` arma el árbol; la raíz (`consulta`) trae ruta,
`stop_reason`, pasos y costo en `metadata`. Se exportan con
`python scripts/export_traces.py --trace-id ID --out docs/traces/`. Los árboles los arma
`python scripts/render_traces.py`, que tiene la lista de las ocho.

## Limitaciones

**Calidad**
- Las conclusiones de sí o no todavía fallan a veces: q06 abre diciendo que no hay problema cuando sí lo hay.
- Los límites exactos también: q15 dice «hasta el 25» en lugar de «antes del 25» en 2 de 3.
- Los cruces que dependen de un dato de la otra área fallan seguido, como q33.
- A veces da las condiciones sin contestar la pregunta: q32 enumera los requisitos del reintegro, pero no dice que los gastos
  se reintegran. Pasó en 1 de 3, y es uno de los casos discutibles de [la auditoría](docs/judge-audit.md).
- A veces agrega algo que no está en el dato: «Quien lo atiende aún no lo tomó o no dejó ningún comentario», en
  [`ticket_estado.json`](docs/examples/ticket_estado.json).
- El dataset tiene 40 casos: cada uno vale 2,5 puntos en una repetición. El corpus es chico, 18 fragmentos.

- La memoria es solo del grafo, llega a tres turnos y hay que pasar el `thread_id` a mano.

**Seguridad y datos**
- `--user` simula una sesión: no autentica a nadie.
- A Langfuse llegan el texto de la consulta y el de la respuesta. Se tapan emails y claves, no otros datos personales.
- Las consultas guardadas para reanudar no se borran nunca. Quedan en `CHECKPOINTS_DB`. Esa base y la de tickets, que
  guardan emails y reclamos sin cifrar, quedan con permisos 600; si no se pueden cambiar, avisa y sigue.

**Costo y tiempo**
- El costo puede pasarse del límite por las llamadas en curso, porque se controla antes de cada una.
- Una llamada que se corta sin respuesta puede haberse cobrado, y no se cuenta. Un rechazo del modelo se cuenta siempre,
  aunque algunos no se facturan.
- En secuencia, el tiempo disponible se divide entre las áreas: una rama puede cortarse antes que en paralelo.

**Operación**
- Si cambian los documentos, o si la ingesta se corta, el programa sale con 2 y pide repetirla: `python -m ingest.ingest`. No
  se actualiza sola.
- Si algo falla al arrancar, por ejemplo el server de tickets, el programa sale con 1 y sin JSON.
- `trace_id` es `null` sin claves de Langfuse. Si Langfuse no responde, el ID sale igual, pero la traza puede no existir o
  estar incompleta. Una consulta que empezó sin claves y se reanuda con ellas tiene traza solo desde ahí.

## Uso de IA

El proyecto se hizo con Claude Code. La IA escribió el código, los tests, los prompts y esta documentación, y propuso el
dataset. Una persona eligió el alcance y las decisiones principales, y revisó las 40 etiquetas. El registro de pedidos, decisiones y
quién decidió cada una está en [`docs/ai-log.md`](docs/ai-log.md); el diseño aprobado, en
[`docs/superpowers/specs/`](docs/superpowers/specs/2026-12-28-nubbix-desk-design.md). La auditoría del juez también la hizo
la IA; una persona revisó un resumen de los cuatro casos discutibles y decidió dejarlos como fallas.

## Variables de entorno

Van en `.env`. Una variable ya definida en la terminal vale por sobre la del archivo. La única obligatoria es
`ANTHROPIC_API_KEY`.

| Variable | Por defecto | Para qué |
|---|---|---|
| `ANTHROPIC_API_KEY` | | Router, especialistas y merge |
| `OPENAI_API_KEY` | | Solo el juez de las evals |
| `ROUTER_MODEL`, `SPECIALIST_MODEL`, `MERGE_MODEL` | `claude-haiku-5-5` | Modelo de cada rol. El del router también reescribe las preguntas de una charla. Si falta `MERGE_MODEL`, usa el de los especialistas |
| `JUDGE_MODEL` | `gpt-6-luna` | Juez |
| `MAX_TOKENS` | 800 | Largo máximo de cada respuesta del modelo |
| `API_MAX_RETRIES`, `REQUEST_TIMEOUT_S` | 3, 30 | Reintentos y espera por llamada |
| `MAX_STEPS`, `MAX_COST_USD`, `MAX_SECONDS` | 12, 0.02, 60 | Límites por consulta |
| `MAX_QUERY_CHARS` | 2000 | Largo máximo de la consulta |
| `TICKETS_DB`, `CHECKPOINTS_DB` | `data/tickets.db`, `data/checkpoints.db` | Bases SQLite |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | | Trazas. Sin ellas no hay trazas |
| `LANGFUSE_HOST` | `http://localhost:3000` | Dirección de Langfuse, local o en la nube |
| `LOCAL_EMBEDDING_MODEL`, `HEADERS_MAX_CHARS` | `intfloat/multilingual-e5-small`, 1200 | Embeddings y corte de secciones. Si cambian, hay que repetir la ingesta |
| `TOP_K`, `RRF_K` | 5, 60 | Fragmentos por búsqueda y fusión de rankings |
| `CORPUS_DIR`, `INDEX_DIR` | `data/corpus`, `data/index` | Documentos e índice |
| `EVAL_MAX_COST_USD`, `EVAL_CONCURRENCY` | 1.0, 4 | Tope por corrida y casos a la vez |

## Dónde está cada requisito

| Requisito | Dónde |
|---|---|
| Agente a mano, con cortes y triage de errores | [`agents/handwritten_agent.py`](agents/handwritten_agent.py) |
| Grafo con estado tipado, checkpointer y 3 especialistas | [`agents/graph.py`](agents/graph.py), [`agents/specialist.py`](agents/specialist.py) |
| Routing por intención, validado | [`agents/router.py`](agents/router.py), [`prompts/router.yaml`](prompts/router.yaml) |
| Presupuesto de pasos y costo, con corte explícito | [`src/desk/budget.py`](src/desk/budget.py), [Cortes](#cortes-los-decide-el-código) |
| Server MCP propio, en proceso separado y con validación | [`mcp_server/`](mcp_server/), [`tests/test_mcp_server.py`](tests/test_mcp_server.py) |
| Trazabilidad en Langfuse | [`src/desk/tracing.py`](src/desk/tracing.py), [Trazas](#trazas) |
| Dataset de 25 casos o más, con ruta esperada | [`evals/dataset.jsonl`](evals/dataset.jsonl): 40 |
| Evals por comando: routing, éxito, pasos y costo | [`evals/runner.py`](evals/runner.py), [Resultados](#resultados) |
| Prompts separados | [`prompts/`](prompts/) |
| Por qué un grafo, con datos | [Decisiones](#por-qué-un-grafo-y-no-el-agente-único), [Cómo leer la comparación](#cómo-leer-la-comparación) |
| Un caso que falla, con su traza | [q33](#un-caso-que-falla-explicado-con-su-traza) |
| Configuración y dependencias | [`.env.example`](.env.example), [`requirements.txt`](requirements.txt) |
| Bonus: confirmación humana, con aprobación y rechazo | [Decisión](#confirmación-humana-bonus), [ejemplos](#aprobar-un-ticket) |
| Extra credit: paralelo con merge, medido | [Paralelo](#especialistas-en-paralelo-extra-credit) |
| Extra credit: memoria entre consultas, medida | [Memoria](#memoria-entre-consultas-extra-credit), [`agents/rewrite.py`](agents/rewrite.py) |
