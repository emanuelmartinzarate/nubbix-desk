# Langfuse local

Langfuse v4 para ver las trazas de Nubbix Desk sin crear una cuenta. Hace falta Docker con Compose; las imágenes
ocupan alrededor de 1 GB para descargar. Todos los comandos van desde la raíz del repo.

## Arrancar

```bash
docker compose -f infra/langfuse/docker-compose.yml up -d --wait
```

`--wait` vuelve cuando todo responde: menos de un minuto, más la descarga la primera vez. Usa los puertos 3000 (web)
y 9090 (archivos), publicados solo en `127.0.0.1`.

- Web: <http://localhost:3000>
- Usuario: `demo@nubbix.com`, contraseña: `demo-solo-local`
- Proyecto: `nubbix-desk`

En `.env`:

```bash
LANGFUSE_HOST=http://localhost:3000
LANGFUSE_PUBLIC_KEY=pk-lf-nubbix-demo
LANGFUSE_SECRET_KEY=sk-lf-nubbix-demo
```

**Todas las claves y contraseñas de esta carpeta son de demo, están publicadas en el repo y valen solo en local.** No
expongas esta instancia a una red ni la uses con datos reales.

Para usar Langfuse Cloud cambian solo esas tres variables. La web de Langfuse muestra la dirección como
`LANGFUSE_BASE_URL`: acá va en `LANGFUSE_HOST`.

## Parar y borrar

```bash
docker compose -f infra/langfuse/docker-compose.yml stop      # para; los datos quedan
docker compose -f infra/langfuse/docker-compose.yml down      # saca los contenedores; los datos quedan
docker compose -f infra/langfuse/docker-compose.yml down -v   # borra también todas las trazas
```

Los contenedores vuelven a arrancar con Docker, salvo que los pares.

## Qué hay en una traza

Una traza por consulta. `session_id` es el `thread_id`, y el `trace_id` sale en el JSON de la respuesta.

```text
consulta                     ruta, stop_reason, pasos, costo, modo y arquitectura en metadata
├── router → llm
├── especialista:HR → llm, search_docs, llm
├── especialista:IT → llm, confirmacion (en pausa)
└── merge → llm
reanudar                     misma traza, desde otro proceso; human_wait_s es lo que tardó la persona
└── especialista:IT → confirmacion, create_ticket, llm
```

- **Filtrar:** por etiqueta (`graph` o `handwritten`, `parallel` o `sequential`) o por la metadata de la raíz (`route`,
  `stop_reason`, `steps`, `cost_usd`). En `reanudar`, pasos y costo son los de toda la consulta, no solo los de después
  de la pausa.
- **Costo:** el de cada `llm` sale de `src/desk/pricing.yaml`, igual que el del presupuesto. No lo calcula Langfuse.
- **Espera de la persona:** en el grafo queda en el hueco entre `consulta` y `reanudar`, así que la duración total de
  la traza la incluye, pero la de sus observaciones no. En el agente a mano es la duración de `confirmacion`.
- **Errores:** cada intento al LLM es una observación; los que fallan llevan nivel `ERROR` y costo 0. Los cortes por
  límite son `WARNING`. Una pausa no es un error. Una herramienta que no llegó a ejecutarse, por ejemplo porque el
  empleado rechazó el ticket, es `WARNING` y su estado empieza con «no se ejecutó».
- **Consulta que empezó sin claves:** si se reanuda con claves, la traza cubre solo lo que sigue, y `untraced_steps`
  dice cuántos pasos faltan. El export la acepta.

**Privacidad.** Se mandan el texto de la consulta, los prompts, los fragmentos de la documentación, los tickets y las
respuestas. No se mandan emails (el del empleado ni ningún otro: salen como `[email]`) ni las claves de los modelos. Otros
datos personales que alguien escriba en su consulta sí llegan a Langfuse.

Si Langfuse no responde, la consulta termina igual, con el mismo resultado y un aviso por stderr.

## Exportar trazas

```bash
python scripts/export_traces.py --trace-id ID [--trace-id ID ...] --out docs/traces/
```

Escribe un JSON por traza. Espera a que Langfuse la tenga completa y, si falta algo, lo dice y no la escribe.
