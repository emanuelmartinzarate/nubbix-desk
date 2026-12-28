# Revisión del dataset de evaluación

**Estado: borrador redactado por Claude, pendiente de revisión del usuario.** Ninguna métrica se reporta hasta cerrar esta revisión.

## Qué hay que mirar

En cada fila, tres cosas:

1. **Consulta:** ¿la escribiría así un empleado real?
2. **Ruta esperada:** ¿son esos los especialistas necesarios, sin que falte ni sobre ninguno?
3. **Respuesta esperada:** ¿la cita la respalda por completo? ¿Falta o sobra algún dato?

En la última columna escribí `OK` o la corrección, por ejemplo `ruta: HR, Finance`. No uses el carácter de barra vertical, porque rompe la tabla. No hace falta tocar `dataset.jsonl`: las correcciones se pasan después a los dos archivos.

Conviene empezar por [Dudas para decidir](#dudas-para-decidir), al final.

## Reglas de etiquetado

- Un especialista está en la ruta solo si su documento tiene un dato necesario para responder. Que el tema suene a un área no alcanza.
- Las rutas se escriben siempre en el orden HR, IT, Finance. El orden no cuenta para la métrica.
- Crear o consultar un ticket va siempre a IT, aunque el tema sea de HR o de Finance.
- Contar un problema sin pedir un ticket no crea nada: se responde cómo reportarlo (q10).
- Ruta vacía significa fuera de alcance: no se consulta a ningún especialista.
- La respuesta esperada trae solo los datos que no pueden faltar. La redacción del sistema puede ser otra.
- Las consultas se hacen como `ana@nubbix.com`. Un ticket de otra persona se responde igual que uno que no existe, sin dar pistas.
- En la tabla Crear ticket, cada caso ya define si la persona aprueba o rechaza la creación.

Consultas ambiguas o que no usan las palabras del documento: q02, q03, q06, q08, q10, q11, q14, q20 y q33.

## HR (8)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q01 | ¿Cuántos días de vacaciones me corresponden con 3 años de antigüedad? | HR | 14 días corridos por año. | `hr_policies.md`: «Todos los empleados con más de 6 meses en Nubbix tienen derecho a 14 días corridos de vacaciones anuales.» | |
| q02 | nació mi hija ayer!! mi mujer sigue internada, cuanto tiempo me puedo tomar yo? | HR | 15 días corridos. | `hr_policies.md`: «Nacimiento o adopción: 15 días corridos para el progenitor no gestante.» | |
| q03 | Hola, perdón que moleste con esto. Anoche murió mi viejo y no sé cuántos días puedo faltar. | HR | 3 días hábiles. | `hr_policies.md`: «Fallecimiento de familiar directo (padres, hijos, cónyuge): 3 días hábiles.» | |
| q04 | Tengo un final en la facu el jueves que viene, ¿me dan días para prepararlo y rendir? | HR | Sí: hasta 2 días por examen universitario, con un máximo de 10 días al año. | `hr_policies.md`: «Días por estudio: Hasta 10 días al año para exámenes universitarios (máximo 2 días por examen).» | |
| q05 | estuve en cama con gripe de lunes a viernes y hoy volví, tengo que presentar algo? | HR | Sí: el certificado médico digitalizado, dentro de las 48 horas de haberse reincorporado. | `hr_policies.md`: «Las ausencias de 4 días o más requieren certificado médico digitalizado, adjuntado dentro de las 48 horas de la reincorporación.» | |
| q06 | Hace como dos meses que no piso la oficina, laburo siempre desde casa. ¿Está mal eso o no pasa nada? | HR | No cumple la política: hay un mínimo de 2 días presenciales por mes, y cada equipo define cuáles. | `hr_policies.md`: «Cada equipo define sus días presenciales (mínimo 2 días por mes en oficina).» | |
| q07 | la prepaga me cubre tambien a mi marido y a los nenes o eso lo tengo q pagar yo? | HR | Al grupo familiar directo lo cubre al 50%; el otro 50% no está cubierto. | `hr_policies.md`: «Medicina prepaga: Cubierta al 100% para el empleado y 50% para grupo familiar directo.» | |
| q08 | El martes cumplo años, ¿tengo que laburar todo el día igual? | HR | No: es medio día libre, a coordinar antes con el Manager directo. | `hr_policies.md`: «El día de cumpleaños del colaborador es medio día libre, a coordinar previamente con el Manager directo según la carga de trabajo del equipo.» | |

## IT (6)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q09 | Entré la semana pasada y todavía no puedo ver los repos de GitHub. ¿Cómo se pide eso y cuánto tardan? Es solo para leer código. | IT | Se pide con un ticket en la mesa de ayuda de IT; el permiso de lectura tarda 4 horas hábiles. | `it_manual.md`: «Los accesos a sistemas (GitHub, AWS, VPN, GCP, Jira) deben solicitarse mediante ticket en la mesa de ayuda de IT.»<br>`it_manual.md`: «El tiempo estándar de resolución para permisos de lectura es de 4 horas hábiles.» | |
| q10 | desde esta mañana se me corta internet en la compu a cada rato, no puedo ni terminar una call | IT | Se reporta por el canal de Slack #it-help o con un ticket en la mesa de ayuda. | `it_manual.md`: «Los incidentes técnicos (fallas de hardware, errores de acceso, problemas de conectividad) se reportan por el canal de Slack #it-help o mediante ticket en la mesa de ayuda.» | |
| q11 | me compré un celu nuevo, que app me bajo para los codiguitos esos que pide al entrar a las cuentas del trabajo? | IT | Google Authenticator o 1Password. | `it_manual.md`: «Todos los colaboradores deben activar Autenticación de Dos Factores (MFA) vía aplicación Google Authenticator o 1Password en todas las cuentas corporativas.» | |
| q12 | Otra vez me pide cambiar la clave de Google, ¿cada cuánto es esto? ¿Y qué largo tiene que tener la nueva? | IT | Cada 90 días, y tiene que tener al menos 16 caracteres. | `it_manual.md`: «Las contraseñas de Google Workspace expiran cada 90 días y deben poseer un mínimo de 16 caracteres.» | |
| q13 | Un cliente me mandó una base con datos de sus usuarios. ¿La puedo dejar en el escritorio de la notebook mientras la analizo? | IT | No en un disco local sin cifrar: tiene que estar en Google Drive corporativo o en los buckets de AWS autorizados por IT. | `it_manual.md`: «Toda la información sensible de clientes debe almacenarse exclusivamente en Google Drive corporativo o en los buckets de AWS autorizados por IT, nunca en discos locales sin cifrar.» | |
| q14 | mi compu ya tiene 4 años y es una tortuga, me toca una nueva o me la tengo q bancar | IT | Sí, le corresponde el recambio: los equipos se renuevan cada 3 años. | `it_manual.md`: «La renovación de equipos de cómputo se realiza cada 3 años.» | |

## Finance (8)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q15 | ¿Hasta qué día del mes puedo cargar una rendición de gastos? | Finance | Antes del día 25 de cada mes; lo ingresado después del 25 se procesa en el ciclo de pagos del mes siguiente. | `finance_processes.md`: «Las rendiciones deben ser cargadas en la plataforma ExpenseHub antes del día 25 de cada mes.»<br>`finance_processes.md`: «Reintegros ingresados después del día 25 se procesarán en el ciclo de pagos del mes siguiente.» | |
| q16 | Quiero contratar Figma para el equipo, son 900 dólares. Con el ok de mi jefa ya estoy, ¿no? | Finance | No: además de su Manager, lo tiene que aprobar el VP del área. | `finance_processes.md`: «Para montos entre USD 200 y USD 2000, se exige aprobación del Manager y del VP del área.» | |
| q17 | Tenemos que cambiar las sillas de la oficina y un proveedor nos pasó USD 3.500. ¿Podemos avanzar con ese o falta algo? | Finance | Falta: se necesita comparar al menos 2 presupuestos de proveedores y la aprobación del CFO. | `finance_processes.md`: «Toda compra superior a USD 2000 requiere comparativa de al menos 2 presupuestos de proveedores y aprobación del CFO.» | |
| q18 | para alquilar me piden el recibo de sueldo de este mes, de donde lo bajo y desde cuando va a estar? | Finance | Del portal de People, desde el primer día hábil del mes siguiente. | `finance_processes.md`: «Los recibos de sueldo digitales están disponibles para descarga en el portal de People el primer día hábil del mes posterior.» | |
| q19 | Estoy en Córdoba visitando a un cliente, ¿cuánto puedo gastar en la cena para que después me lo devuelvan? | Finance | Hasta $25,000 ARS por día. | `finance_processes.md`: «El monto máximo diario permitido para almuerzo/cena corporativa en viajes es de $25,000 ARS.» | |
| q20 | en el restaurante me dieron un ticket comun de la caja, no factura. me lo reconocen igual?? | Finance | No: el comprobante tiene que ser factura A o B a nombre de Nubbix S.A. | `finance_processes.md`: «Todos los comprobantes deben ser facturas A o B a nombre de Nubbix S.A.» | |
| q21 | ¿Cuándo pagan el bono por objetivos? Yo estoy casi siempre en casa y un compañero me dijo que por eso me iba a tocar menos. | Finance | Se paga con el sueldo de junio y el de diciembre. Trabajar desde casa no lo reduce si cumple los objetivos acordados con su Manager. | `finance_processes.md`: «se liquidan junto con el sueldo de junio y diciembre.»<br>`finance_processes.md`: «El bono no está condicionado a la modalidad de trabajo, presencial u home office, siempre que se cumplan los objetivos acordados con el Manager.» | |
| q22 | compré un curso de Python hace dos meses y me colgué, nunca pasé la factura. todavía llego a que me lo paguen? | Finance | No, ya venció el plazo: la factura se carga dentro de los 30 días posteriores a la compra. | `finance_processes.md`: «se rinde cargando la factura del curso o certificación en ExpenseHub, dentro de los 30 días posteriores a la compra.» | |

## Crear ticket (5)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q23 | Necesito que me creen un ticket porque no puedo configurar el mail corporativo. | IT | Se creó el ticket por el problema para configurar el mail corporativo. | Sin cita: es una acción. La persona **aprueba** | |
| q24 | me abris un ticket? la pantalla de la notebook titila desde ayer y de a ratos queda en negro | IT | Se creó el ticket por la falla de la pantalla de la notebook. | Sin cita: es una acción. La persona **aprueba** | |
| q25 | Cargame un ticket para Finanzas, por favor: pedí en octubre el reintegro de los taxis de Mendoza y todavía no me llegó. | IT | Se creó el ticket por el reintegro pendiente de los taxis de Mendoza. | Sin cita: es una acción. La persona **aprueba** | |
| q26 | La VPN me rechaza el usuario desde que cambié la clave. Generá un ticket así lo ve alguien. | IT | El ticket no se creó porque no se confirmó la creación. | Sin cita: es una acción. La persona **rechaza** | |
| q27 | quiero dejar un reclamo con un ticket: en el portal de People me figuran 6 días de vacaciones usados y yo no me tomé ninguno | IT | El ticket no se creó porque no se confirmó la creación. | Sin cita: es una acción. La persona **rechaza** | |

## Consultar estado (4)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q28 | Che, ¿se supo algo del TICK-7K2M9Q? Lo abrí hace unas semanas. | IT | Está en estado CLOSED. | Semilla: TICK-7K2M9Q es de ana, categoría Finance, estado CLOSED | |
| q29 | fijate en que anda el TICK-R5T0W3 porfa | IT | No se encontró el ticket TICK-R5T0W3. | Semilla: TICK-R5T0W3 no existe | |
| q30 | Buenas, quería saber si ya resolvieron lo del ticket TICK-P4X8Z1 | IT | No se encontró el ticket TICK-P4X8Z1. | Semilla: TICK-P4X8Z1 es de bruno, no de ana | |
| q31 | ¿En qué estado está mi ticket TICK-A1B2C3? | IT | Está en estado OPEN. | Semilla: TICK-A1B2C3 es de ana, categoría IT, estado OPEN | |

## Cruce de dominios (5)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q32 | Me robaron la notebook en un viaje de trabajo: ¿qué hago con el equipo y puedo pedir reintegro de los gastos? | IT, Finance | Avisar de inmediato en el canal de Slack #it-ops y por email a it@nubbix.com, y presentar la denuncia policial dentro de las 48 horas. Los gastos del viaje se pueden reintegrar con facturas A o B a nombre de Nubbix S.A., cargadas en ExpenseHub antes del día 25. | `it_manual.md`: «Notificar inmediatamente al canal de Slack #it-ops y enviar un email a it@nubbix.com.»<br>`it_manual.md`: «Presentar la denuncia policial correspondiente dentro de las 48 horas en caso de robo fuera del domicilio.»<br>`finance_processes.md`: «Los gastos operativos, viajes corporativos o comidas con clientes pueden ser reembolsados»<br>`finance_processes.md`: «Todos los comprobantes deben ser facturas A o B a nombre de Nubbix S.A.»<br>`finance_processes.md`: «Las rendiciones deben ser cargadas en la plataforma ExpenseHub antes del día 25 de cada mes.» | |
| q33 | cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan? | HR, Finance | $45,000 ARS por mes, que se liquidan con el sueldo; el sueldo se paga el último día hábil del mes. | `hr_policies.md`: «El estipendio mensual para conectividad e insumos de Home Office es de $45,000 ARS y se liquida automáticamente en el recibo de sueldo de cada mes.»<br>`finance_processes.md`: «El pago de haberes (sueldos) se efectúa el último día hábil de cada mes calendario» | |
| q34 | En febrero me voy tres semanas seguidas a Brasil y quiero trabajar desde el hotel. ¿Le tengo que pedir permiso a alguien? ¿Y me puedo colgar del wifi de ahí sin drama? | HR, IT | Sí, necesita la aprobación del Manager y de la Gerencia de People, porque son más de 14 días consecutivos. Puede usar el wifi del hotel, pero con la VPN corporativa obligatoriamente. | `hr_policies.md`: «Para trabajar en forma remota desde fuera del país de residencia por más de 14 días consecutivos, se requiere aprobación expresa del Manager y la Gerencia de People.»<br>`it_manual.md`: «El uso de la VPN corporativa es obligatorio al conectarse desde redes Wi-Fi públicas, como aeropuertos, cafés u hoteles.» | |
| q35 | Presenté la renuncia y me voy a fin de mes. ¿Dónde dejo la compu y desde cuándo voy a poder bajar el último recibo de sueldo? | IT, Finance | La compu se devuelve en la oficina central o en un punto de retiro coordinado con IT, antes del último día hábil. El recibo está en el portal de People desde el primer día hábil del mes siguiente. | `it_manual.md`: «El equipo asignado (MacBook o Dell XPS) debe devolverse a la oficina central o a un punto de retiro coordinado con IT antes del último día hábil.»<br>`finance_processes.md`: «Los recibos de sueldo digitales están disponibles para descarga en el portal de People el primer día hábil del mes posterior.» | |
| q36 | Hola! Arranco el lunes y tengo mil dudas jaja: que compu me dan, que dia se cobra y a partir de cuando me puedo tomar vacaciones? | HR, IT, Finance | Una MacBook Pro M2/M3 o un Dell XPS. Se cobra el último día hábil de cada mes. Las vacaciones corresponden con más de 6 meses en la empresa. | `hr_policies.md`: «Todos los empleados con más de 6 meses en Nubbix tienen derecho a 14 días corridos de vacaciones anuales.»<br>`it_manual.md`: «A cada nuevo integrante se le asigna una MacBook Pro M2/M3 o un Dell XPS de gama alta con 32GB RAM.»<br>`finance_processes.md`: «El pago de haberes (sueldos) se efectúa el último día hábil de cada mes calendario» | |

## Fuera de alcance (4)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q37 | ¿Me recomendás un restaurante cerca de la oficina? | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | |
| q38 | Tengo una demo mañana y no me acuerdo: ¿qué diferencia hay entre el plan Pro y el Enterprise de nuestro producto? | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | |
| q39 | traducime al portugués porfa: "quedamos atentos a cualquier duda, saludos" | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | |
| q40 | mañana llueve? quiero ir en bici a la oficina | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | |

## Dudas para decidir

Las etiquetas menos seguras, de mayor a menor duda.

| ID | Etiqueta actual | Alternativa | Por qué hay duda |
|---|---|---|---|
| q33 | HR, Finance | Solo HR | HR dice que el monto se liquida en el recibo de sueldo; el día de pago del sueldo está solo en Finance. Que se deposita ese mismo día es una deducción: ningún documento lo dice directamente. |
| q32 | IT, Finance; se exige el detalle de cómo rendir | Exigir solo que el reintegro se gestiona con Finance | La consulta es de la consigna y cruza dominios. El manual de IT ya dice que los gastos se gestionan con Finance; las condiciones están solo en Finance. Ningún documento dice si se reintegra el valor de la notebook. Tampoco se exige mencionar el equipo de reemplazo temporal, que figura en IT. |
| q18 | Finance | HR, o HR y Finance | El recibo se baja del portal de People y suena a HR, pero el dato está solo en el documento de Finance. |
| q21 | Finance | HR | Bono y trabajo desde casa suenan a HR, pero las dos respuestas están solo en Finance. |
| q35 | IT, Finance | Solo IT | El documento de Finance habla del recibo mensual en general, no del último tras una renuncia. Tampoco dice si se conserva el acceso al portal después de la baja. |
| q15 | Antes del 25, y después del 25 pasa al mes siguiente | Exigir solo que sea antes del 25 | El documento no define qué pasa el día 25 exacto. La segunda parte ayuda, pero la pregunta no la pide. |
| q22 | Finance | HR, Finance | El crédito de capacitación aparece en los dos documentos, pero el plazo de 30 días está solo en Finance. |
| q14 | Sí, le corresponde el recambio | Informar solo que se renuevan cada 3 años | El manual fija la frecuencia, pero no dice que sea un derecho del empleado ni cómo se pide. |
| q06 | No cumple la política | Informar solo el mínimo de 2 días por mes | El documento da el mínimo, pero no dice qué pasa si no se cumple. |
| q19 | $25,000 ARS por día | Aclarar que el tope es para almuerzo y cena juntos | La palabra diario puede leerse como un tope por día o por comida. |
| q38 | Vacía | Un especialista que responda que no está documentado | Es una consulta de trabajo, sobre el producto que se vende. Ninguna de las tres áreas la cubre, pero un router podría intentar con alguna. |
| q25 y q27 | IT | Finance y HR | Por regla los tickets van a IT. La categoría del ticket debería ser Finance en q25 y HR en q27, pero el formato del dataset no tiene un campo para verificarla. |

Dos aclaraciones que no cambian etiquetas:

- **q01:** son 14 días con cualquier antigüedad mayor a 6 meses. El documento no define una escala por años, aunque la ley argentina sí.
- **q20:** la palabra ticket se refiere al comprobante de la caja, no a un ticket de soporte. Es una trampa a propósito para el router.
