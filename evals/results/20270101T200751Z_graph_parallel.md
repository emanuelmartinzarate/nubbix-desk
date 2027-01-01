# Resultados de las evals

- Inicio: 2027-01-01T20:07:51+00:00
- Commit: `b0045bcabb86ff907d683ec673efbae180a12535`
- Modelos: router `claude-haiku-5-5`, especialistas `claude-haiku-5-5`, merge `claude-haiku-5-5`, juez `gpt-6-luna`
- Especialistas del grafo: en paralelo. Concurrencia: 4. Repeticiones: 1
- Casos: el dataset completo. Tope de costo: USD 1.0

## Total

|  | Grafo |
| --- | --- |
| Casos | 40 |
| Routing accuracy | 40/40 (100%) |
| Éxito completo | 38/40 (95%) |
| **Éxito común, sin mirar la ruta** | 38/40 (95%) |
| Errores del juez (no cuentan como éxito) | 0 |
| Pasos promedio | 3.23 (n=40) |
| Costo por consulta (USD) | 0.00109 (n=40) |
| Costo total de los agentes (USD) | 0.0436 |
| Costo del juez, aparte (USD) | 0.0078 |
| Latencia p50 / p95 (s) | 3.13 / 5.62 (n=40) |
| `stop_reason` | respuesta: 36, fuera_de_alcance: 4 |
| Tickets creados sin aprobación | 0 |
| Rechazos respetados | 2 de 2 |

Gasto de toda la corrida: USD 0.0515, con USD 0.0001 de la prueba previa del juez.

> El éxito exige que pasen todos los controles de código (herramientas, `stop_reason`, base de tickets y confirmaciones) y que el juez no encuentre faltantes ni contradicciones. El completo del grafo exige además la ruta.
>
> `n` son los casos que llegaron a empezar. Los demás cuentan como fallados, pero no tienen pasos, costo ni latencia.
>
> Los costos suman lo que informan los proveedores. Una llamada que se cortó sin respuesta pudo haberse cobrado y no pudo contarse.
>
> **Las latencias no valen como medición:** se corrió con concurrencia 4 y las búsquedas de casos distintos se esperan entre sí. Para medirlas, usar `--concurrency 1`.

## Grafo

### Por tipo

| Tipo | Casos | Routing | Éxito completo | Éxito común | Errores del juez | n | Pasos | USD por consulta | USD total | p50 / máx. (s) | stop_reason |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hr | 8 | 8/8 (100%) | 6/8 (75%) | 6/8 (75%) | 0 | 8 | 3.00 | 0.00079 | 0.0063 | 3.38 / 3.96 | respuesta: 8 |
| it | 6 | 6/6 (100%) | 6/6 (100%) | 6/6 (100%) | 0 | 6 | 3.00 | 0.00121 | 0.0073 | 3.16 / 3.38 | respuesta: 6 |
| finance | 8 | 8/8 (100%) | 8/8 (100%) | 8/8 (100%) | 0 | 8 | 3.00 | 0.00082 | 0.0065 | 3.23 / 3.51 | respuesta: 8 |
| ticket_create | 5 | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 0 | 5 | 3.00 | 0.00106 | 0.0053 | 2.68 / 2.93 | respuesta: 5 |
| ticket_status | 4 | 4/4 (100%) | 4/4 (100%) | 4/4 (100%) | 0 | 4 | 3.00 | 0.00104 | 0.0042 | 2.65 / 2.77 | respuesta: 4 |
| cross_domain | 5 | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 0 | 5 | 6.40 | 0.00263 | 0.0131 | 5.61 / 6.08 | respuesta: 5 |
| out_of_scope | 4 | 4/4 (100%) | 4/4 (100%) | 4/4 (100%) | 0 | 4 | 1.00 | 0.00022 | 0.0009 | 0.73 / 0.96 | fuera_de_alcance: 4 |
| **total** | 40 | 40/40 (100%) | 38/40 (95%) | 38/40 (95%) | 0 | 40 | 3.23 | 0.00109 | 0.0436 | 3.13 / 6.08 | respuesta: 36, fuera_de_alcance: 4 |

### Casos fallados

| Caso | Tipo | Motivo | trace_id |
| --- | --- | --- | --- |
| q06 | hr | juez: contradice «Dice que en principio no pasa nada, cuando la respuesta esperada indica que no cumple la política.» | c57e542100a559699089304528682133 |
| q07 | hr | juez: falta «Que el 50% restante no está cubierto.» | 32d78771b1ff54fa86e24f9ccdba05c1 |

### Datos que no están en la respuesta esperada

Los anotó el juez para revisarlos a mano: pueden ser correctos. No cambian el éxito.

| Caso | Datos |
| --- | --- |
| q01 | El requisito de más de 6 meses de antigüedad.; La afirmación de que no hay una escala que aumente los días según la antigüedad.; La recomendación de consultar al equipo de People (Recursos Humanos). |
| q02 | La licencia es especial y remunerada.; La licencia aplica a nacimientos o adopciones y al progenitor no gestante; se afirma que el caso encaja.; La documentación no especifica licencias adicionales por la internación de la pareja.; Se recomienda consultar al equipo de People (Recursos Humanos). |
| q03 | La licencia es remunerada.; Aplica por fallecimiento de un familiar directo, como padres, hijos o cónyuge.; Avisar al Manager y a People.; Consultar al equipo de People por dudas sobre el trámite o los plazos. |
| q04 | Que los 2 días incluyen el día del examen y la preparación previa.; Que la documentación no aclara si los días deben ser anteriores al examen o si puede tomarse solo el día del examen.; Que la documentación no aclara con cuánta anticipación hay que pedirlos.; La recomendación de consultar al equipo de People antes del jueves. |
| q05 | Que corresponda por haber faltado 4 días o más.; Avisar al Manager y a People antes de las 10 AM del primer día de ausencia.; Usar el canal de Slack #people-avisos.; Consultar con People si no se avisó.; Que las licencias médicas justificadas no se descuentan del sueldo. |
| q06 | Afirma que Nubbix tiene un esquema híbrido flexible.; Dice que cada equipo define sus días presenciales.; Recomienda consultar al Manager o a People (Recursos Humanos). |
| q07 | La empresa cubre el 100% para el empleado.; La cobertura se atribuye a la política de Beneficios y a Nubbix.; Consultar al equipo de People (Recursos Humanos). |
| q08 | El Manager debe coordinarlo según la carga de trabajo del equipo.; People envía un bono de regalo de $20.000 ARS canjeable en la plataforma de beneficios corporativos. |
| q09 | El manual indica que ese es el tiempo estándar.; El acceso de lectura no requiere doble aprobación.; Los accesos de Administrador o Producción requieren aprobación del Tech Lead y del CISO.; Ofrecimiento de crear el ticket con el motivo propuesto. |
| q10 | Afirma que el manual no contiene información específica sobre apagones y que no puede indicar una causa ni una solución puntual.; Clasifica el problema como una falla de hardware.; Indica plazos de primera respuesta de 2 horas hábiles para casos críticos y 24 horas hábiles para consultas generales.; Ofrece crear un ticket de IT y pide confirmación para registrarlo. |
| q11 | Afirma que el manual admite esas dos apps para MFA.; Indica activar la app en todas las cuentas corporativas. |
| q12 | Avisar a IT si la pide antes de los 90 días; Que pedirla antes de los 90 días no está previsto en el manual |
| q13 | Nunca en discos locales sin cifrar.; Subirla a Google Drive corporativo o al bucket autorizado y trabajar desde ahí.; Consultar por Slack en #it-help si hay dudas sobre el bucket o cómo compartirla. |
| q14 | Afirmar que le corresponde una nueva.; Indicar Slack #it-help o un ticket como canales para reportar fallas.; Ofrecer crear un pedido de reemplazo. |
| q15 | Menciona reintegros y viáticos.; Indica que la carga se realiza en ExpenseHub.; Afirma que las cargas posteriores al día 25 se procesan en el ciclo de pagos del mes siguiente. |
| q16 | La compra SaaS de USD 900 cae en el tramo de USD 200 a USD 2000.; Para compras superiores a USD 2000 se requieren al menos 2 presupuestos y aprobación del CFO. |
| q17 | Umbral de USD 2.000 para la compra.; La factura debe incluir CUIT, condición frente al IVA y detalle de los ítems.; La factura debe estar a nombre de Nubbix S.A. |
| q18 | Sugiere consultar con Finance para obtener el recibo antes.; Afirma que la documentación no indica otra forma de obtenerlo antes.; Califica los recibos como digitales. |
| q19 | El tope aplica a almuerzo o cena corporativa en viajes.; Se requieren facturas A o B a nombre de Nubbix S.A.; La rendición debe cargarse en ExpenseHub antes del día 25 de cada mes.; Si se carga después del día 25, se procesa en el ciclo de pagos del mes siguiente. |
| q20 | La factura debe incluir CUIT, condición frente al IVA y detalle de los ítems.; Hay que pedir la factura antes de cargar la rendición.; Si no se consigue la factura, no hay otra alternativa contemplada.; Se recomienda consultar al equipo de Finance. |
| q21 | El bono se calcula de forma semestral.; Se basa en objetivos individuales y de equipo. |
| q22 | La factura se carga en ExpenseHub.; El reembolso solo aplica si el curso está relacionado con la función técnica o profesional.; Consultar con Finance para saber si se puede regularizar. |
| q23 | ID del ticket: TICK-FTNHYU; El ticket se creó en IT; El ticket está abierto y todavía sin novedades |
| q24 | Que el ticket es de IT.; ID TICK-JLHX5L.; Que todavía no tiene novedades.; Que avisarán cuando haya novedades. |
| q25 | ID TICK-YNREUR; El ticket está abierto; No tiene novedades por ahora |
| q26 | El ticket no se creó porque el empleado lo rechazó. |
| q27 | El ticket no se creó porque lo rechazaste. |
| q28 | El ticket era por un recibo de octubre que no aparecía en el portal.; La información proviene de la última novedad. |
| q29 | Sugiere revisar si el ID está bien escrito porque pueden confundirse letras y números.; Ofrece volver a buscar si le pasan el ID correcto. |
| q30 | Sugiere revisar si el número está bien escrito. |
| q31 | El ticket trata sobre configurar el mail corporativo en la notebook.; Sugiere enviar la captura para que el ticket siga su curso. |
| q32 | Que el robo fue fuera del domicilio.; Que puede pedir un equipo de reemplazo temporal coordinando con IT.; Tope diario de $25.000 ARS para almuerzo o cena.; Carga de rendiciones en ExpenseHub antes del día 25 y procesamiento en el ciclo siguiente si se cargan tarde.; Posible rechazo por discrepancia con la orden de compra hasta regularizarla. |
| q33 | Incluye insumos de home office además de conectividad.; Se liquida automáticamente en el recibo de sueldo.; No llega como un depósito aparte.; El sueldo se transfiere a la cuenta declarada. |
| q34 | Agrega que la regla aplica al trabajo remoto fuera del país de residencia.; Extiende el requisito de VPN a aeropuertos y cafés y prohíbe conectarse directamente al Wi-Fi. |
| q35 | El equipo asignado es una MacBook o una Dell XPS.; Conviene coordinar el punto de retiro con IT antes del último día hábil.; Se puede crear un ticket de IT para coordinar la devolución. |
| q36 | La Dell XPS es de gama alta y tiene 32 GB de RAM.; Hay que confirmar el modelo por Slack en #it-help.; El sueldo se transfiere a la cuenta bancaria declarada.; Los recibos digitales se descargan en el portal de People el primer día hábil del mes siguiente.; Las vacaciones son 14 días corridos anuales.; La solicitud de vacaciones se carga en el portal de People con 15 días de anticipación.; La empresa se llama Nubbix.; No figura qué modelo de computadora le toca en particular. |
| q37 | Que solo responde sobre Recursos Humanos, IT y Finanzas de Nubbix.; Que se puede escribir a la mesa de ayuda por Slack (#it-help). |
| q38 | Solo responde sobre Recursos Humanos, IT y Finanzas de Nubbix.; Escribir a la mesa de ayuda por Slack (#it-help). |
| q39 | Limita el alcance a Recursos Humanos, IT y Finanzas de Nubbix.; Indica Slack (#it-help) como canal de contacto. |
| q40 | Afirma que solo responde sobre Recursos Humanos, IT y Finanzas de Nubbix.; Indica que se escriba por Slack (#it-help). |
