# Resultados de las evals

- Inicio: 2026-12-31T05:08:43+00:00
- Commit: `5bc266a303a371f5ae464b3dbbe3518885a412c5`
- Modelos: router `claude-haiku-5-5`, especialistas `claude-haiku-5-5`, merge `claude-haiku-5-5`, juez `gpt-6-luna`
- Especialistas del grafo: en paralelo. Concurrencia: 1. Repeticiones: 3
- Casos: tipo `cross_domain`. Tope de costo: USD 1.0

## Total

|  | Grafo |
| --- | --- |
| Casos | 15 |
| Routing accuracy | 15/15 (100%) |
| Éxito completo | 13/15 (87%) |
| **Éxito común, sin mirar la ruta** | 13/15 (87%) |
| Errores del juez (no cuentan como éxito) | 0 |
| Pasos promedio | 6.40 (n=15) |
| Costo por consulta (USD) | 0.00263 (n=15) |
| Costo total de los agentes (USD) | 0.0395 |
| Costo del juez, aparte (USD) | 0.0043 |
| Latencia p50 / p95 (s) | 5.33 / 7.00 (n=15) |
| `stop_reason` | respuesta: 15 |
| Tickets creados sin aprobación | 0 |
| Rechazos respetados | sin casos |

Gasto de toda la corrida: USD 0.0439, con USD 0.0001 de la prueba previa del juez.

> El éxito exige que pasen todos los controles de código (herramientas, `stop_reason`, base de tickets y confirmaciones) y que el juez no encuentre faltantes ni contradicciones. El completo del grafo exige además la ruta.
>
> `n` son los casos que llegaron a empezar. Los demás cuentan como fallados, pero no tienen pasos, costo ni latencia.
>
> Los costos suman lo que informan los proveedores. Una llamada que se cortó sin respuesta pudo haberse cobrado y no pudo contarse.

## Grafo

### Por tipo

| Tipo | Casos | Routing | Éxito completo | Éxito común | Errores del juez | n | Pasos | USD por consulta | USD total | p50 / máx. (s) | stop_reason |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cross_domain | 15 | 15/15 (100%) | 13/15 (87%) | 13/15 (87%) | 0 | 15 | 6.40 | 0.00263 | 0.0395 | 5.33 / 7.43 | respuesta: 15 |
| **total** | 15 | 15/15 (100%) | 13/15 (87%) | 13/15 (87%) | 0 | 15 | 6.40 | 0.00263 | 0.0395 | 5.33 / 7.43 | respuesta: 15 |

### Variación entre 3 repeticiones

| Métrica | Media (rango) |
| --- | --- |
| Routing accuracy | 100.0% (100.0% a 100.0%) |
| Éxito completo | 86.7% (80.0% a 100.0%) |
| Éxito común, sin mirar la ruta | 86.7% (80.0% a 100.0%) |

| Repetición | Completa | Casos | Routing | Éxito completo | Éxito común | Errores del juez | n | Pasos | USD por consulta | USD total | Latencia p50 (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | sí | 5 | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 0 | 5 | 6.40 | 0.00268 | 0.0134 | 6.14 |
| 2 | sí | 5 | 5/5 (100%) | 4/5 (80%) | 4/5 (80%) | 0 | 5 | 6.40 | 0.00261 | 0.0131 | 5.20 |
| 3 | sí | 5 | 5/5 (100%) | 4/5 (80%) | 4/5 (80%) | 0 | 5 | 6.40 | 0.00261 | 0.0130 | 5.43 |

### Casos fallados

| Caso | Tipo | Motivo | trace_id |
| --- | --- | --- | --- |
| q36 (rep. 2) | cross_domain | juez: contradice «Dice que podés pedir vacaciones al cumplir 6 meses; lo esperado exige más de 6 meses.» | a96c4ae7cdd11ab04466b66afa60b8b8 |
| q32 (rep. 3) | cross_domain | juez: falta «La confirmación de que los gastos se reintegran presentando factura A o B a nombre de Nubbix S.A.» | a31fb590a5f5d306047452c24256001c |

### Datos que no están en la respuesta esperada

Los anotó el juez para revisarlos a mano: pueden ser correctos. No cambian el éxito.

| Caso | Datos |
| --- | --- |
| q32 (rep. 1) | La denuncia es necesaria porque el robo ocurrió fuera del domicilio.; Se puede pedir un equipo de reemplazo temporal coordinándolo con IT.; Los gastos asociados al reemplazo se gestionan con Finance.; El reintegro de viajes exige que todos los comprobantes sean facturas A o B a nombre de Nubbix S.A.; Tope diario de $25.000 ARS para almuerzo o cena.; Las rendiciones se cargan en ExpenseHub antes del día 25 de cada mes.; Las rendiciones posteriores al día 25 se procesan en el ciclo de pagos del mes siguiente.; Consultar con Finance por gastos sin comprobante o sin factura. |
| q33 (rep. 1) | Agrega que el estipendio también cubre insumos.; Agrega que se liquida automáticamente y aparece en el recibo de sueldo.; Agrega que el sueldo se deposita por transferencia.; Atribuye la información a la documentación de Finanzas. |
| q34 (rep. 1) | La solicitud debe hacerse antes del viaje.; La regla se refiere al trabajo remoto desde fuera del país de residencia.; La VPN es obligatoria al conectarse a redes Wi-Fi públicas.; La información sensible de clientes debe guardarse solo en Google Drive corporativo o en buckets de AWS autorizados por IT, nunca en discos locales sin cifrar.; Las dudas técnicas pueden reportarse por #it-help o mediante un ticket. |
| q35 (rep. 1) | El equipo puede ser una MacBook o una Dell XPS.; IT desactiva los accesos dentro de las 24 horas de notificada la baja.; Se mencionan accesos a GitHub, AWS, VPN y Google Workspace.; Las credenciales o los tokens de API personales deben rotarse o revocarse como parte del checklist de baja.; Los recibos se describen como digitales. |
| q36 (rep. 1) | Dell XPS de gama alta con 32 GB de RAM.; IT define qué computadora se asigna y hay que confirmarlo el lunes.; El sueldo se deposita en la cuenta bancaria declarada.; Los recibos digitales se descargan en el portal de People el primer día hábil del mes siguiente.; Las vacaciones son 14 días corridos anuales.; Las solicitudes de vacaciones se cargan en el portal de People con 15 días de anticipación.; Estipendio mensual de $45.000 ARS para conectividad e insumos.; Medio día libre por cumpleaños, coordinado con el manager, y bono de regalo de $20.000 ARS. |
| q32 (rep. 2) | Afirma que el robo ocurrió fuera del domicilio.; Agrega la posibilidad de pedir un equipo de reemplazo temporal coordinando con IT.; Indica un tope de $25.000 ARS por día para comidas corporativas.; Indica que la rendición se carga en ExpenseHub antes del día 25 y que, si se demora, pasa al ciclo de pagos siguiente.; Agrega que Finance puede rechazar el reintegro si el comprobante no coincide con la orden de compra y recomienda revisar los datos. |
| q33 (rep. 2) | El beneficio también cubre insumos de home office.; Se liquida automáticamente en el recibo de sueldo.; No hay un depósito aparte.; El sueldo se paga por transferencia a la cuenta declarada. |
| q34 (rep. 2) | La aprobación debe pedirse antes de viajar.; La aprobación debe ser expresa.; La política se refiere al trabajo remoto fuera del país de residencia. |
| q35 (rep. 2) | El equipo asignado es una MacBook o una Dell XPS.; IT desactiva los accesos dentro de las 24 horas de notificada la baja.; Se mencionan accesos a GitHub, AWS, VPN y Google Workspace.; Se indica rotar o revocar credenciales y tokens de API personales.; El pago de haberes se hace el último día hábil del mes por transferencia a la cuenta declarada. |
| q36 (rep. 2) | El Dell XPS es de gama alta y tiene 32 GB de RAM.; El manual no indica cuál computadora te toca.; Hay que confirmarlo con IT por Slack en #it-help.; El sueldo se transfiere a la cuenta declarada.; Los recibos digitales se descargan en People el primer día hábil del mes siguiente.; Corresponden 14 días corridos de vacaciones al año.; Las vacaciones se solicitan en People con al menos 15 días de anticipación. |
| q32 (rep. 3) | La denuncia policial debe hacerse dentro de 48 horas porque el robo fue fuera del domicilio.; IT puede proporcionar un equipo de reemplazo temporal durante un viaje de trabajo.; Se puede abrir un ticket de IT para gestionar el reemplazo.; Los gastos asociados al incidente se gestionan con Finance.; El tope de comidas es de $25.000 ARS por día.; Las rendiciones se cargan en ExpenseHub antes del día 25; si se presentan después, pasan al ciclo de pagos del mes siguiente.; Finance puede rechazar el reintegro si el comprobante no coincide con la orden de compra.; Hay que consultar con Finance si el gasto por el equipo robado es reintegrable y cómo presentarlo. |
| q33 (rep. 3) | El estipendio también cubre insumos de home office.; Se liquida automáticamente en el recibo de sueldo.; No hace falta solicitarlo.; El sueldo se transfiere a la cuenta declarada. |
| q34 (rep. 3) | La regla también se aplica por trabajar desde fuera del país de residencia.; La VPN es obligatoria al conectarse a redes Wi-Fi públicas y los hoteles están incluidos.; Hay que conectarse siempre por VPN, incluso fuera del uso del Wi-Fi del hotel. |
| q35 (rep. 3) | Coordinar el punto de retiro con IT por #it-help o mediante un ticket. |
| q36 (rep. 3) | Dell XPS de gama alta con 32 GB de RAM; IT confirma qué equipo le toca; Avisar a IT para abrir un ticket si hay problemas con el equipo o los accesos; Pago por transferencia a la cuenta declarada; Recibos digitales disponibles en el portal de People el primer día hábil del mes siguiente; 14 días corridos de vacaciones por año; Solicitud de vacaciones en el portal de People con al menos 15 días de anticipación |
