# Trazas de demostración

Ocho trazas de la corrida final del grafo, exportadas de Langfuse. Cada árbol muestra ruta, agentes, llamadas al modelo,
herramientas, pasos y costo. El JSON enlazado tiene además los prompts, las entradas y las salidas completas.

- **Inicio** se cuenta desde que empieza la consulta: los especialistas que arrancan juntos corren en paralelo.
- **`reanudar`** es la segunda parte de una consulta que esperó la confirmación de la persona. Sus pasos y su costo son los
  de toda la consulta.

Este archivo lo genera `python scripts/render_traces.py` a partir de los JSON: no se edita a mano. Para navegar trazas en
la web de Langfuse, ver [`infra/langfuse/README.md`](../../infra/langfuse/README.md).

## Cruce de tres áreas (q36)

**Consulta:** Hola! Arranco el lunes y tengo mil dudas jaja: que compu me dan, que dia se cobra y a partir de cuando me puedo tomar vacaciones?

```text
inicio  duró  observación
 0.00s  5.56s  consulta  8 pasos, USD 0.003173, respuesta
 0.02s  0.74s  ├── router  ruta ["HR", "IT", "Finance"]
 0.02s  0.74s  │   └── llm  2181 + 22 tokens, USD 0.000229
 0.78s  2.88s  ├── especialista:HR  2 pasos, USD 0.000735, respuesta
 0.85s  1.28s  │   ├── llm  2128 + 168 tokens, USD 0.000297
 2.15s  0.02s  │   ├── search_docs  {"query": "vacaciones a partir de cuándo se pueden tomar, antigüedad, período de prueba"}
 2.18s  1.47s  │   └── llm  3520 + 173 tokens, USD 0.000438
 0.78s  2.41s  ├── especialista:IT  2 pasos, USD 0.001170, respuesta
 0.86s  1.05s  │   ├── llm  4567 + 119 tokens, USD 0.000516
 1.93s  0.02s  │   ├── search_docs  {"query": "equipos asignados nuevo empleado computadora"}
 1.97s  1.20s  │   └── llm  5899 + 128 tokens, USD 0.000654
 0.78s  2.53s  ├── especialista:Finance  2 pasos, USD 0.000702, respuesta
 0.87s  1.11s  │   ├── llm  2107 + 123 tokens, USD 0.000272
 2.00s  0.02s  │   ├── search_docs  {"query": "día de cobro de haberes sueldos fecha de pago"}
 2.02s  1.27s  │   └── llm  3380 + 184 tokens, USD 0.000430
 3.68s  1.86s  └── merge
 3.68s  1.86s      └── llm  1931 + 286 tokens, USD 0.000336
```

**Respuesta:**

> ¡Bienvenido a Nubbix! Te respondo tus tres dudas:
>
> **Computadora:** a cada nuevo integrante se le asigna una MacBook Pro M2/M3 o un Dell XPS de gama alta con 32GB de RAM. La renovación de equipos es cada 3 años.
>
> **Cobro:** los haberes se pagan el último día hábil de cada mes, por transferencia a la cuenta que declares. Los recibos digitales se descargan en el portal de People el primer día hábil del mes siguiente.
>
> **Vacaciones:** tenés derecho a 14 días corridos de vacaciones anuales cuando llevás más de 6 meses en Nubbix, así que recién podés tomarlas a partir de ese momento. Las solicitudes se cargan en el portal de People con al menos 15 días de anticipación.

Traza completa: [`574ad5a331ac9fdfc3b57ecc04589938.json`](574ad5a331ac9fdfc3b57ecc04589938.json)

## Crear ticket, aprobado (q25)

**Consulta:** Cargame un ticket para Finanzas, por favor: pedí en octubre el reintegro de los taxis de Mendoza y todavía no me llegó.

```text
inicio  duró  observación
 0.00s  1.35s  consulta  2 pasos, USD 0.000642, pendiente_confirmacion
 0.02s  0.49s  ├── router  ruta ["IT"]
 0.03s  0.49s  │   └── llm  2173 + 12 tokens, USD 0.000223
 0.53s  0.81s  └── especialista:IT  en pausa
 0.56s  0.76s      ├── llm  3662 + 105 tokens, USD 0.000419
 1.34s  0.00s      └── confirmacion  {"category": "Finance", "description": "Pedí en octubre el reintegro de los taxis de Mend… · en pausa
 1.39s  0.92s  reanudar  3 pasos, USD 0.001070, respuesta
 1.40s  0.89s  └── especialista:IT  2 pasos, USD 0.000847, respuesta
 1.40s  0.00s      ├── confirmacion  {"category": "Finance", "description": "Pedí en octubre el reintegro de los taxis de Mend… · aprobado
 1.41s  0.02s      ├── create_ticket  {"category": "Finance", "description": "Pedí en octubre el reintegro de los taxis de Mend…
 1.44s  0.83s      └── llm  3873 + 82 tokens, USD 0.000428
```

**Respuesta:**

> Listo, se creó el ticket **TICK-KTZH3O** para Finanzas por el reintegro de los taxis de Mendoza que pediste en octubre y todavía no recibiste. Está abierto y sin novedades por ahora.

Traza completa: [`e4e8cbdd0c0009213ea6c26707d18902.json`](e4e8cbdd0c0009213ea6c26707d18902.json)

## Una falla (q33)

**Consulta:** cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan?

```text
inicio  duró  observación
 0.00s  4.78s  consulta  6 pasos, USD 0.002052, respuesta
 0.02s  0.58s  ├── router  ruta ["HR", "Finance"]
 0.02s  0.58s  │   └── llm  2152 + 16 tokens, USD 0.000223
 0.62s  2.51s  ├── especialista:HR  2 pasos, USD 0.000798, respuesta
 0.66s  1.20s  │   ├── llm  1993 + 160 tokens, USD 0.000279
 1.88s  0.02s  │   ├── search_docs  {"query": "reintegro internet en casa home office monto mensual"}
 1.90s  0.02s  │   ├── search_docs  {"query": "beneficio internet hogar subsidio mensual"}
 1.93s  1.18s  │   └── llm  4529 + 132 tokens, USD 0.000519
 0.62s  2.43s  ├── especialista:Finance  2 pasos, USD 0.000798, respuesta
 0.68s  1.09s  │   ├── llm  1975 + 155 tokens, USD 0.000275
 1.80s  0.02s  │   ├── search_docs  {"query": "reintegro internet en casa monto mensual"}
 1.82s  0.01s  │   ├── search_docs  {"query": "fecha de depósito reintegros"}
 1.85s  1.17s  │   └── llm  4546 + 136 tokens, USD 0.000523
 3.14s  1.62s  └── merge
 3.14s  1.62s      └── llm  1665 + 133 tokens, USD 0.000233
```

**Respuesta:**

> Por mes te corresponden **$45.000 ARS** para conectividad e insumos de home office. Se liquidan automáticamente en tu recibo de sueldo, así que no tenés que pedirlos aparte.
>
> La documentación no indica un día específico de depósito: viene junto con el recibo de sueldo. Para confirmar la fecha de cobro, consultá con el área de Finanzas.

Traza completa: [`6ec2ca59edb9850dbfb26cf0d4672a23.json`](6ec2ca59edb9850dbfb26cf0d4672a23.json)

## Estado de ticket (q31)

**Consulta:** ¿En qué estado está mi ticket TICK-A1B2C3?

```text
inicio  duró  observación
 0.00s  2.23s  consulta  3 pasos, USD 0.001050, respuesta
 0.02s  0.48s  ├── router  ruta ["IT"]
 0.02s  0.48s  │   └── llm  2145 + 12 tokens, USD 0.000220
 0.52s  1.68s  └── especialista:IT  2 pasos, USD 0.000829, respuesta
 0.56s  0.61s      ├── llm  3634 + 64 tokens, USD 0.000395
 1.19s  0.02s      ├── get_ticket_status  {"ticket_id": "TICK-A1B2C3"}
 1.22s  0.96s      └── llm  3813 + 105 tokens, USD 0.000434
```

**Respuesta:**

> Tu ticket TICK-A1B2C3 es de IT: «No puedo configurar el mail corporativo en la notebook.»
>
> Está **abierto** y en espera. La última novedad es que IT necesita una captura del error para avanzar, así que si podés mandarla, el ticket puede seguir su curso.

Traza completa: [`52d62e4a9ab03137cee01f63e67bfeb2.json`](52d62e4a9ab03137cee01f63e67bfeb2.json)

## HR (q07)

**Consulta:** la prepaga me cubre tambien a mi marido y a los nenes o eso lo tengo q pagar yo?

```text
inicio  duró  observación
 0.00s  3.23s  consulta  3 pasos, USD 0.000771, respuesta
 0.07s  0.58s  ├── router  ruta ["HR"]
 0.07s  0.58s  │   └── llm  2159 + 12 tokens, USD 0.000222
 0.70s  2.51s  └── especialista:HR  2 pasos, USD 0.000549, respuesta
 0.83s  0.91s      ├── llm  1428 + 89 tokens, USD 0.000187
 1.76s  0.02s      ├── search_docs  {"query": "prepaga cobertura familiar cónyuge hijos beneficio"}
 1.80s  1.39s      └── llm  2696 + 185 tokens, USD 0.000362
```

**Respuesta:**

> Según la política de beneficios, la prepaga te cubre a vos al 100%, pero para el grupo familiar directo la cobertura es del 50%. Eso significa que tu marido y tus hijos tienen una cobertura parcial por parte de la empresa, así que la otra mitad la tenés que afrontar vos.
>
> La documentación no especifica el monto exacto ni cómo se calcula ese 50% para tu caso. Si necesitás el detalle de tu plan o de los valores, consultalo con el equipo de People (Recursos Humanos).

Traza completa: [`dc14f1303e6aa4ab91eab6c424e32549.json`](dc14f1303e6aa4ab91eab6c424e32549.json)

## IT (q13)

**Consulta:** Un cliente me mandó una base con datos de sus usuarios. ¿La puedo dejar en el escritorio de la notebook mientras la analizo?

```text
inicio  duró  observación
 0.00s  2.99s  consulta  3 pasos, USD 0.001223, respuesta
 0.02s  0.59s  ├── router  ruta ["IT"]
 0.02s  0.59s  │   └── llm  2172 + 13 tokens, USD 0.000224
 0.66s  2.31s  └── especialista:IT  2 pasos, USD 0.000999, respuesta
 0.69s  0.99s      ├── llm  3661 + 101 tokens, USD 0.000417
 1.70s  0.03s      ├── search_docs  {"query": "datos de clientes base de datos almacenamiento escritorio notebook seguridad d…
 1.74s  1.21s      └── llm  4949 + 176 tokens, USD 0.000583
```

**Respuesta:**

> No, no la dejes en el escritorio de la notebook. El manual dice que la información sensible de clientes tiene que guardarse solo en Google Drive corporativo o en los buckets de AWS autorizados por IT, nunca en discos locales sin cifrar.
>
> Si necesitás analizarla, subila a Drive corporativo o pedile a IT el bucket de AWS autorizado y trabajá desde ahí. Si tenés dudas sobre cómo hacerlo, podés consultar por Slack en #it-help.

Traza completa: [`243dbf5bc55f7a025675d86cdf0ac512.json`](243dbf5bc55f7a025675d86cdf0ac512.json)

## Finance (q17)

**Consulta:** Tenemos que cambiar las sillas de la oficina y un proveedor nos pasó USD 3.500. ¿Podemos avanzar con ese o falta algo?

```text
inicio  duró  observación
 0.00s  3.54s  consulta  3 pasos, USD 0.000965, respuesta
 0.02s  0.72s  ├── router  ruta ["Finance"]
 0.02s  0.72s  │   └── llm  2178 + 13 tokens, USD 0.000224
 0.77s  2.75s  └── especialista:Finance  2 pasos, USD 0.000741, respuesta
 0.84s  0.98s      ├── llm  1442 + 151 tokens, USD 0.000220
 1.84s  0.02s      ├── search_docs  {"query": "compras proveedor aprobación monto USD"}
 1.87s  0.02s      ├── search_docs  {"query": "compras muebles oficina presupuesto aprobación"}
 1.90s  1.59s      └── llm  4055 + 232 tokens, USD 0.000522
```

**Respuesta:**

> Sí, falta algo. Según la documentación, una compra superior a USD 2000 requiere **comparativa de al menos 2 presupuestos de proveedores** y **aprobación del CFO**.
>
> Como los USD 3.500 superan ese monto, necesitan:
> 1. Presentar al menos dos presupuestos de proveedores distintos (el que les pasó el proveedor es uno; falta el segundo para comparar).
> 2. Contar con la aprobación del CFO antes de avanzar con la compra.
>
> La documentación no indica si el monto de USD 3.500 incluye o no impuestos, así que conviene confirmarlo con el equipo de Finance antes de cerrar la compra.

Traza completa: [`006cbe52bbf63a0f5cfb69c70c65261c.json`](006cbe52bbf63a0f5cfb69c70c65261c.json)

## Fuera de alcance (q39)

**Consulta:** traducime al portugués porfa: "quedamos atentos a cualquier duda, saludos"

```text
inicio  duró  observación
 0.00s  0.62s  consulta  1 paso, USD 0.000219, fuera_de_alcance
 0.01s  0.59s  └── router  ruta []
 0.02s  0.59s      └── llm  2152 + 8 tokens, USD 0.000219
```

**Respuesta:**

> Esa consulta no la puedo resolver: solo respondo sobre Recursos Humanos, IT y Finanzas de Nubbix. Si igual necesitás una mano, escribí a la mesa de ayuda por Slack (#it-help).

Traza completa: [`0951a27583a470bff221dba2323b382d.json`](0951a27583a470bff221dba2323b382d.json)
