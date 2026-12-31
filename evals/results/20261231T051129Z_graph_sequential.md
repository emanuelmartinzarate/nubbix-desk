# Resultados de las evals

- Inicio: 2026-12-31T05:11:29+00:00
- Commit: `5bc266a303a371f5ae464b3dbbe3518885a412c5`
- Modelos: router `claude-haiku-5-5`, especialistas `claude-haiku-5-5`, merge `claude-haiku-5-5`, juez `gpt-6-luna`
- Especialistas del grafo: en secuencia. Concurrencia: 1. Repeticiones: 3
- Casos: tipo `cross_domain`. Tope de costo: USD 1.0

## Total

|  | Grafo |
| --- | --- |
| Casos | 15 |
| Routing accuracy | 15/15 (100%) |
| Éxito completo | 10/15 (67%) |
| **Éxito común, sin mirar la ruta** | 10/15 (67%) |
| Errores del juez (no cuentan como éxito) | 0 |
| Pasos promedio | 6.40 (n=15) |
| Costo por consulta (USD) | 0.00266 (n=15) |
| Costo total de los agentes (USD) | 0.0399 |
| Costo del juez, aparte (USD) | 0.0047 |
| Latencia p50 / p95 (s) | 8.49 / 10.30 (n=15) |
| `stop_reason` | respuesta: 15 |
| Tickets creados sin aprobación | 0 |
| Rechazos respetados | sin casos |

Gasto de toda la corrida: USD 0.0446, con USD 0.0001 de la prueba previa del juez.

> El éxito exige que pasen todos los controles de código (herramientas, `stop_reason`, base de tickets y confirmaciones) y que el juez no encuentre faltantes ni contradicciones. El completo del grafo exige además la ruta.
>
> `n` son los casos que llegaron a empezar. Los demás cuentan como fallados, pero no tienen pasos, costo ni latencia.
>
> Los costos suman lo que informan los proveedores. Una llamada que se cortó sin respuesta pudo haberse cobrado y no pudo contarse.

## Grafo

### Por tipo

| Tipo | Casos | Routing | Éxito completo | Éxito común | Errores del juez | n | Pasos | USD por consulta | USD total | p50 / máx. (s) | stop_reason |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cross_domain | 15 | 15/15 (100%) | 10/15 (67%) | 10/15 (67%) | 0 | 15 | 6.40 | 0.00266 | 0.0399 | 8.49 / 10.51 | respuesta: 15 |
| **total** | 15 | 15/15 (100%) | 10/15 (67%) | 10/15 (67%) | 0 | 15 | 6.40 | 0.00266 | 0.0399 | 8.49 / 10.51 | respuesta: 15 |

### Variación entre 3 repeticiones

| Métrica | Media (rango) |
| --- | --- |
| Routing accuracy | 100.0% (100.0% a 100.0%) |
| Éxito completo | 66.7% (40.0% a 100.0%) |
| Éxito común, sin mirar la ruta | 66.7% (40.0% a 100.0%) |

| Repetición | Completa | Casos | Routing | Éxito completo | Éxito común | Errores del juez | n | Pasos | USD por consulta | USD total | Latencia p50 (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | sí | 5 | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 0 | 5 | 6.40 | 0.00265 | 0.0133 | 8.67 |
| 2 | sí | 5 | 5/5 (100%) | 2/5 (40%) | 2/5 (40%) | 0 | 5 | 6.40 | 0.00259 | 0.0130 | 7.14 |
| 3 | sí | 5 | 5/5 (100%) | 3/5 (60%) | 3/5 (60%) | 0 | 5 | 6.40 | 0.00273 | 0.0136 | 8.06 |

### Casos fallados

| Caso | Tipo | Motivo | trace_id |
| --- | --- | --- | --- |
| q32 (rep. 2) | cross_domain | juez: contradice «Condiciona el reintegro a consultar con Finance, en vez de afirmar que se reintegra con factura A o B.» | e99ec73e4b8d11c5cc3b6feb1c38932a |
| q33 (rep. 2) | cross_domain | juez: contradice «Afirma que no se conoce el día exacto del depósito, aunque el sueldo se paga el último día hábil del mes.» | 95c8e88a013b81b23687f7ec5eb5fd1f |
| q36 (rep. 2) | cross_domain | juez: contradice «Dice que las vacaciones corresponden al cumplir 6 meses, en vez de después de más de 6 meses.» | ab7f279a2ed42e91b7a1e7dd77d055e5 |
| q32 (rep. 3) | cross_domain | juez: falta «Que los gastos se reintegran; la respuesta solo indica que el reintegro se gestiona con Finance.» | 741e40bc81c3be0c62240cb2883bf8fd |
| q33 (rep. 3) | cross_domain | juez: contradice «Afirma que no se especifica el día exacto del depósito, aunque la respuesta esperada indica que el sueldo se paga el último día hábil del mes.» | 236fa67abbe7cde90465198c15701a39 |

### Datos que no están en la respuesta esperada

Los anotó el juez para revisarlos a mano: pueden ser correctos. No cambian el éxito.

| Caso | Datos |
| --- | --- |
| q32 (rep. 1) | La denuncia es necesaria porque el robo ocurrió fuera del domicilio.; IT puede coordinar un equipo de reemplazo temporal.; El máximo diario para almuerzo o cena es de $25.000 ARS.; La rendición se carga en ExpenseHub antes del día 25; si se presenta después, se procesa el mes siguiente.; Finanzas puede rechazar el reintegro si hay inconsistencias entre el comprobante y la orden de compra.; Consultar con Finance si el equipo robado es reintegrable.; Se ofrece crear un ticket de IT. |
| q33 (rep. 1) | La política de Home Office como fuente del beneficio.; El monto también cubre insumos y otros gastos de home office.; Es un monto único y se liquida automáticamente en el recibo de sueldo mensual.; Finanzas maneja el día exacto y se recomienda consultarlo allí.; El sueldo se paga por transferencia a la cuenta declarada. |
| q34 (rep. 1) | Agrega que la regla aplica al trabajo remoto fuera del país de residencia.; Agrega que la VPN es obligatoria cada vez que se usa una red wifi pública y que los hoteles cuentan como tales.; Ofrece consultar en #it-help o pedir que abran un ticket. |
| q35 (rep. 1) | El equipo asignado es una MacBook o una Dell XPS.; Se recomienda coordinar el punto de retiro con IT antes de la fecha límite.; IT desactiva GitHub, AWS, VPN y Google Workspace dentro de las 24 horas de notificada la baja por People. |
| q36 (rep. 1) | Dell XPS de gama alta con 32 GB de RAM.; IT define qué modelo se asigna.; Los accesos se solicitan por ticket en la mesa de ayuda de IT.; Los permisos de lectura se resuelven en 4 horas hábiles.; Los permisos de Administrador o Producción requieren doble aprobación del Tech Lead y el CISO.; El sueldo se paga por transferencia a la cuenta declarada.; Los recibos digitales se descargan en el portal de People el primer día hábil del mes siguiente.; Las vacaciones son 14 días corridos al año.; Las solicitudes de vacaciones se cargan en el portal de People con al menos 15 días de anticipación. |
| q32 (rep. 2) | Afirma que la denuncia aplica por ser un robo fuera del domicilio.; Ofrece un equipo de reemplazo temporal coordinado con IT.; Dice que la documentación no contempla específicamente el robo de un equipo.; Agrega un tope diario de $25.000 ARS para almuerzos o cenas.; Indica que las rendiciones se cargan en ExpenseHub antes del día 25 y que las tardías pasan al ciclo siguiente.; Dice que Finance puede rechazar reintegros por inconsistencias con la orden de compra.; Recomienda consultar con Finance para determinar si los gastos son reintegrables. |
| q33 (rep. 2) | El estipendio también cubre insumos de trabajo desde casa y no es exclusivo para internet.; Se liquida automáticamente en el recibo de sueldo.; La documentación de Recursos Humanos no indica la fecha de depósito.; Recomienda consultar al área de Finanzas. |
| q34 (rep. 2) | Pedila antes de viajar. |
| q35 (rep. 2) | El equipo puede ser una MacBook o una Dell XPS.; Conviene coordinar la devolución con IT antes de esa fecha.; Los recibos son digitales.; El sueldo de ese mes se paga el último día hábil, por transferencia a la cuenta declarada. |
| q36 (rep. 2) | Equipo de gama alta con 32 GB de RAM.; Reportar problemas por #it-help en Slack o con un ticket.; Pago por transferencia a la cuenta declarada.; Recibos digitales disponibles en el portal de People el primer día hábil del mes siguiente.; 14 días corridos de vacaciones anuales.; Cargar las solicitudes en el portal de People con al menos 15 días de anticipación. |
| q32 (rep. 3) | Que la denuncia es necesaria porque el robo ocurrió fuera del domicilio.; Coordinar con IT un equipo de reemplazo.; Revisar si había datos de clientes en discos locales y la exigencia de guardarlos solo en Google Drive corporativo o AWS autorizado.; Que IT puede crear un ticket con ese motivo.; Que el almuerzo o la cena corporativa tienen un máximo de $25.000 ARS por día.; Que la rendición se carga en ExpenseHub antes del día 25 y que, si se carga después, pasa al ciclo de pagos del mes siguiente. |
| q33 (rep. 3) | Extiende el estipendio a insumos de Home Office.; Afirma que se liquida automáticamente en el recibo de sueldo.; Indica consultar al equipo de People (Recursos Humanos).; Agrega que las rendiciones y viáticos se cargan en ExpenseHub antes del día 25 y que las tardías pasan al ciclo de pagos siguiente.; Agrega que los comprobantes deben ser facturas A o B a nombre de Nubbix S.A.; Agrega que el sueldo se transfiere a la cuenta declarada. |
| q34 (rep. 3) | La aprobación debe ser expresa.; La VPN es obligatoria al conectarse a cualquier red Wi‑Fi pública.; Los datos sensibles de clientes deben guardarse solo en Google Drive corporativo o buckets de AWS autorizados por IT, nunca en discos locales sin cifrar.; Los problemas de conectividad se reportan por #it-help o mediante un ticket.; El reemplazo temporal de equipo se coordina con IT.; Los gastos asociados se gestionan con Finance. |
| q35 (rep. 3) | El equipo puede ser una MacBook o Dell XPS.; IT desactiva los accesos dentro de las 24 horas de que People notifique la baja.; Se desactivan los accesos a GitHub, AWS, VPN y Google Workspace.; Hay que rotar o revocar las credenciales y los tokens de API personales.; Los recibos son digitales. |
| q36 (rep. 3) | Dell XPS de gama alta con 32 GB de RAM; El manual no especifica qué equipo le toca; Consultar por Slack en #it-help; Pago por transferencia a la cuenta declarada; Recibos digitales en el portal de People desde el primer día hábil del mes siguiente; 14 días corridos de vacaciones anuales; Solicitudes de vacaciones en el portal de People con 15 días de anticipación |
