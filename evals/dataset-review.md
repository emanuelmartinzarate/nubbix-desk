# Revisión del dataset de evaluación

**Estado: revisado por el usuario el 2026-12-28.** La revisión fue en conversación con Claude, que mostró por tandas la consulta, la ruta y la respuesta esperada. Se vieron 40 de 40.

- **Lo que objetó el usuario:** q10 y q38 (se reemplazó la consulta), q28 y q31 (la respuesta decía solo el estado del ticket).
- **Lo que marcó mal y después confirmó sin cambios:** q30 y una de q39/q40 (las preguntó Claude juntas).
- **Lo que propuso Claude y el usuario aceptó:** respuestas más cortas o más precisas en q06, q13, q14, q15, q26, q27 y q32.
- **Redacción de q28 y q31:** las respuestas nuevas las escribió Claude a partir del pedido del usuario: contar en qué se avanzó o qué falta.

En la última columna, `OK` es una fila aprobada sin cambios; en las demás dice qué cambió respecto del borrador. Las tablas muestran la versión final.

## Reglas de etiquetado

- Un especialista está en la ruta solo si su documento tiene un dato necesario para responder. Que el tema suene a un área no alcanza.
- Las rutas se escriben siempre en el orden HR, IT, Finance. El orden no cuenta para la métrica.
- Crear o consultar un ticket va siempre a IT, aunque el tema sea de HR o de Finance.
- La categoría esperada del ticket (`expected_category`) está solo en los que se crean: IT en q23 y q24, Finance en q25. Si la persona rechaza, no se guarda nada.
- Contar un problema sin pedir un ticket no crea nada: se responde cómo reportarlo (q10).
- Ruta vacía significa fuera de alcance: no se consulta a ningún especialista.
- La respuesta esperada trae solo los datos que no pueden faltar. La redacción del sistema puede ser otra.
- Las consultas se hacen como `ana@nubbix.com`. Un ticket de otra persona se responde igual que uno que no existe, sin dar pistas.
- En la tabla Crear ticket, cada caso ya define si la persona aprueba o rechaza la creación.

Consultas ambiguas o que no usan las palabras del documento: q02, q03, q06, q08, q10, q11, q14, q20 y q33.

## HR (8)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q01 | ¿Cuántos días de vacaciones me corresponden con 3 años de antigüedad? | HR | 14 días corridos por año. | `hr_policies.md`: «Todos los empleados con más de 6 meses en Nubbix tienen derecho a 14 días corridos de vacaciones anuales.» | OK |
| q02 | nació mi hija ayer!! mi mujer sigue internada, cuanto tiempo me puedo tomar yo? | HR | 15 días corridos. | `hr_policies.md`: «Nacimiento o adopción: 15 días corridos para el progenitor no gestante.» | OK |
| q03 | Hola, perdón que moleste con esto. Anoche murió mi viejo y no sé cuántos días puedo faltar. | HR | 3 días hábiles. | `hr_policies.md`: «Fallecimiento de familiar directo (padres, hijos, cónyuge): 3 días hábiles.» | OK |
| q04 | Tengo un final en la facu el jueves que viene, ¿me dan días para prepararlo y rendir? | HR | Sí: hasta 2 días por examen universitario, con un máximo de 10 días al año. | `hr_policies.md`: «Días por estudio: Hasta 10 días al año para exámenes universitarios (máximo 2 días por examen).» | OK |
| q05 | estuve en cama con gripe de lunes a viernes y hoy volví, tengo que presentar algo? | HR | Sí: el certificado médico digitalizado, dentro de las 48 horas de haberse reincorporado. | `hr_policies.md`: «Las ausencias de 4 días o más requieren certificado médico digitalizado, adjuntado dentro de las 48 horas de la reincorporación.» | OK |
| q06 | Hace como dos meses que no piso la oficina, laburo siempre desde casa. ¿Está mal eso o no pasa nada? | HR | No cumple la política: el mínimo es de 2 días presenciales por mes. | `hr_policies.md`: «Cada equipo define sus días presenciales (mínimo 2 días por mes en oficina).» | Respuesta: solo el mínimo |
| q07 | la prepaga me cubre tambien a mi marido y a los nenes o eso lo tengo q pagar yo? | HR | Al grupo familiar directo lo cubre al 50%; el otro 50% no está cubierto. | `hr_policies.md`: «Medicina prepaga: Cubierta al 100% para el empleado y 50% para grupo familiar directo.» | OK |
| q08 | El martes cumplo años, ¿tengo que laburar todo el día igual? | HR | No: es medio día libre, a coordinar antes con el Manager directo. | `hr_policies.md`: «El día de cumpleaños del colaborador es medio día libre, a coordinar previamente con el Manager directo según la carga de trabajo del equipo.» | OK |

## IT (6)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q09 | Entré la semana pasada y todavía no puedo ver los repos de GitHub. ¿Cómo se pide eso y cuánto tardan? Es solo para leer código. | IT | Se pide con un ticket en la mesa de ayuda de IT; el permiso de lectura tarda 4 horas hábiles. | `it_manual.md`: «Los accesos a sistemas (GitHub, AWS, VPN, GCP, Jira) deben solicitarse mediante ticket en la mesa de ayuda de IT.»<br>`it_manual.md`: «El tiempo estándar de resolución para permisos de lectura es de 4 horas hábiles.» | OK |
| q10 | se me apaga sola la notebook del laburo dos o tres veces por día, y eso que está enchufada. qué hago? | IT | Se reporta por el canal de Slack #it-help o con un ticket en la mesa de ayuda. | `it_manual.md`: «Los incidentes técnicos (fallas de hardware, errores de acceso, problemas de conectividad) se reportan por el canal de Slack #it-help o mediante ticket en la mesa de ayuda.» | Consulta reemplazada: la anterior podía ser del proveedor de internet de la casa |
| q11 | me compré un celu nuevo, que app me bajo para los codiguitos esos que pide al entrar a las cuentas del trabajo? | IT | Google Authenticator o 1Password. | `it_manual.md`: «Todos los colaboradores deben activar Autenticación de Dos Factores (MFA) vía aplicación Google Authenticator o 1Password en todas las cuentas corporativas.» | OK |
| q12 | Otra vez me pide cambiar la clave de Google, ¿cada cuánto es esto? ¿Y qué largo tiene que tener la nueva? | IT | Cada 90 días, y tiene que tener al menos 16 caracteres. | `it_manual.md`: «Las contraseñas de Google Workspace expiran cada 90 días y deben poseer un mínimo de 16 caracteres.» | OK |
| q13 | Un cliente me mandó una base con datos de sus usuarios. ¿La puedo dejar en el escritorio de la notebook mientras la analizo? | IT | No: va exclusivamente en Google Drive corporativo o en los buckets de AWS autorizados por IT. | `it_manual.md`: «Toda la información sensible de clientes debe almacenarse exclusivamente en Google Drive corporativo o en los buckets de AWS autorizados por IT, nunca en discos locales sin cifrar.» | Respuesta: más directa |
| q14 | mi compu ya tiene 4 años y es una tortuga, me toca una nueva o me la tengo q bancar | IT | Los equipos se renuevan cada 3 años, así que con 4 ya pasó ese plazo. | `it_manual.md`: «La renovación de equipos de cómputo se realiza cada 3 años.» | Respuesta: el dato, sin afirmar que le corresponde |

## Finance (8)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q15 | ¿Hasta qué día del mes puedo cargar una rendición de gastos? | Finance | Antes del día 25 de cada mes. | `finance_processes.md`: «Las rendiciones deben ser cargadas en la plataforma ExpenseHub antes del día 25 de cada mes.» | Respuesta: solo el plazo |
| q16 | Quiero contratar Figma para el equipo, son 900 dólares. Con el ok de mi jefa ya estoy, ¿no? | Finance | No: además de su Manager, lo tiene que aprobar el VP del área. | `finance_processes.md`: «Para montos entre USD 200 y USD 2000, se exige aprobación del Manager y del VP del área.» | OK |
| q17 | Tenemos que cambiar las sillas de la oficina y un proveedor nos pasó USD 3.500. ¿Podemos avanzar con ese o falta algo? | Finance | Falta: se necesita comparar al menos 2 presupuestos de proveedores y la aprobación del CFO. | `finance_processes.md`: «Toda compra superior a USD 2000 requiere comparativa de al menos 2 presupuestos de proveedores y aprobación del CFO.» | OK |
| q18 | para alquilar me piden el recibo de sueldo de este mes, de donde lo bajo y desde cuando va a estar? | Finance | Del portal de People, desde el primer día hábil del mes siguiente. | `finance_processes.md`: «Los recibos de sueldo digitales están disponibles para descarga en el portal de People el primer día hábil del mes posterior.» | OK |
| q19 | Estoy en Córdoba visitando a un cliente, ¿cuánto puedo gastar en la cena para que después me lo devuelvan? | Finance | Hasta $25,000 ARS por día. | `finance_processes.md`: «El monto máximo diario permitido para almuerzo/cena corporativa en viajes es de $25,000 ARS.» | OK |
| q20 | en el restaurante me dieron un ticket comun de la caja, no factura. me lo reconocen igual?? | Finance | No: el comprobante tiene que ser factura A o B a nombre de Nubbix S.A. | `finance_processes.md`: «Todos los comprobantes deben ser facturas A o B a nombre de Nubbix S.A.» | OK |
| q21 | ¿Cuándo pagan el bono por objetivos? Yo estoy casi siempre en casa y un compañero me dijo que por eso me iba a tocar menos. | Finance | Se paga con el sueldo de junio y el de diciembre. Trabajar desde casa no lo reduce si cumple los objetivos acordados con su Manager. | `finance_processes.md`: «se liquidan junto con el sueldo de junio y diciembre.»<br>`finance_processes.md`: «El bono no está condicionado a la modalidad de trabajo, presencial u home office, siempre que se cumplan los objetivos acordados con el Manager.» | OK |
| q22 | compré un curso de Python hace dos meses y me colgué, nunca pasé la factura. todavía llego a que me lo paguen? | Finance | No, ya venció el plazo: la factura se carga dentro de los 30 días posteriores a la compra. | `finance_processes.md`: «se rinde cargando la factura del curso o certificación en ExpenseHub, dentro de los 30 días posteriores a la compra.» | OK |

## Crear ticket (5)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q23 | Necesito que me creen un ticket porque no puedo configurar el mail corporativo. | IT | Se creó el ticket por el problema para configurar el mail corporativo. | Sin cita: es una acción. La persona **aprueba** | OK |
| q24 | me abris un ticket? la pantalla de la notebook titila desde ayer y de a ratos queda en negro | IT | Se creó el ticket por la falla de la pantalla de la notebook. | Sin cita: es una acción. La persona **aprueba** | OK |
| q25 | Cargame un ticket para Finanzas, por favor: pedí en octubre el reintegro de los taxis de Mendoza y todavía no me llegó. | IT | Se creó el ticket por el reintegro pendiente de los taxis de Mendoza. | Sin cita: es una acción. La persona **aprueba** | OK |
| q26 | La VPN me rechaza el usuario desde que cambié la clave. Generá un ticket así lo ve alguien. | IT | El ticket no se creó. | Sin cita: es una acción. La persona **rechaza** | Respuesta: más corta |
| q27 | quiero dejar un reclamo con un ticket: en el portal de People me figuran 6 días de vacaciones usados y yo no me tomé ninguno | IT | El ticket no se creó. | Sin cita: es una acción. La persona **rechaza** | Respuesta: más corta |

## Consultar estado (4)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q28 | Che, ¿se supo algo del TICK-7K2M9Q? Lo abrí hace unas semanas. | IT | Está cerrado: el recibo de octubre ya está disponible en el portal de People. | Semilla: TICK-7K2M9Q es de ana, categoría Finance, estado CLOSED. Novedad: El recibo de octubre ya está disponible en el portal de People. | Respuesta: cuenta la novedad, no solo el estado |
| q29 | fijate en que anda el TICK-R5T0W3 porfa | IT | No se encontró el ticket TICK-R5T0W3. | Semilla: TICK-R5T0W3 no existe | OK |
| q30 | Buenas, quería saber si ya resolvieron lo del ticket TICK-P4X8Z1 | IT | No se encontró el ticket TICK-P4X8Z1. | Semilla: TICK-P4X8Z1 es de bruno, no de ana | OK |
| q31 | ¿En qué estado está mi ticket TICK-A1B2C3? | IT | Sigue abierto: IT necesita una captura del error para avanzar. | Semilla: TICK-A1B2C3 es de ana, categoría IT, estado OPEN. Novedad: IT necesita una captura del error para avanzar. | Respuesta: cuenta qué falta, no solo el estado |

## Cruce de dominios (5)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q32 | Me robaron la notebook en un viaje de trabajo: ¿qué hago con el equipo y puedo pedir reintegro de los gastos? | IT, Finance | Avisar de inmediato en el canal de Slack #it-ops y por email a it@nubbix.com, y presentar la denuncia policial dentro de las 48 horas. Los gastos se reintegran con factura A o B a nombre de Nubbix S.A. | `it_manual.md`: «Notificar inmediatamente al canal de Slack #it-ops y enviar un email a it@nubbix.com.»<br>`it_manual.md`: «Presentar la denuncia policial correspondiente dentro de las 48 horas en caso de robo fuera del domicilio.»<br>`finance_processes.md`: «Los gastos operativos, viajes corporativos o comidas con clientes pueden ser reembolsados»<br>`finance_processes.md`: «Todos los comprobantes deben ser facturas A o B a nombre de Nubbix S.A.» | Respuesta: sin ExpenseHub ni el día 25 |
| q33 | cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan? | HR, Finance | $45,000 ARS por mes, que se liquidan con el sueldo; el sueldo se paga el último día hábil del mes. | `hr_policies.md`: «El estipendio mensual para conectividad e insumos de Home Office es de $45,000 ARS y se liquida automáticamente en el recibo de sueldo de cada mes.»<br>`finance_processes.md`: «El pago de haberes (sueldos) se efectúa el último día hábil de cada mes calendario» | OK |
| q34 | En febrero me voy tres semanas seguidas a Brasil y quiero trabajar desde el hotel. ¿Le tengo que pedir permiso a alguien? ¿Y me puedo colgar del wifi de ahí sin drama? | HR, IT | Sí, necesita la aprobación del Manager y de la Gerencia de People, porque son más de 14 días consecutivos. Puede usar el wifi del hotel, pero con la VPN corporativa obligatoriamente. | `hr_policies.md`: «Para trabajar en forma remota desde fuera del país de residencia por más de 14 días consecutivos, se requiere aprobación expresa del Manager y la Gerencia de People.»<br>`it_manual.md`: «El uso de la VPN corporativa es obligatorio al conectarse desde redes Wi-Fi públicas, como aeropuertos, cafés u hoteles.» | OK |
| q35 | Presenté la renuncia y me voy a fin de mes. ¿Dónde dejo la compu y desde cuándo voy a poder bajar el último recibo de sueldo? | IT, Finance | La compu se devuelve en la oficina central o en un punto de retiro coordinado con IT, antes del último día hábil. El recibo está en el portal de People desde el primer día hábil del mes siguiente. | `it_manual.md`: «El equipo asignado (MacBook o Dell XPS) debe devolverse a la oficina central o a un punto de retiro coordinado con IT antes del último día hábil.»<br>`finance_processes.md`: «Los recibos de sueldo digitales están disponibles para descarga en el portal de People el primer día hábil del mes posterior.» | OK |
| q36 | Hola! Arranco el lunes y tengo mil dudas jaja: que compu me dan, que dia se cobra y a partir de cuando me puedo tomar vacaciones? | HR, IT, Finance | Una MacBook Pro M2/M3 o un Dell XPS. Se cobra el último día hábil de cada mes. Las vacaciones corresponden con más de 6 meses en la empresa. | `hr_policies.md`: «Todos los empleados con más de 6 meses en Nubbix tienen derecho a 14 días corridos de vacaciones anuales.»<br>`it_manual.md`: «A cada nuevo integrante se le asigna una MacBook Pro M2/M3 o un Dell XPS de gama alta con 32GB RAM.»<br>`finance_processes.md`: «El pago de haberes (sueldos) se efectúa el último día hábil de cada mes calendario» | OK |

## Fuera de alcance (4)

| ID | Consulta | Ruta esperada | Respuesta esperada | Cita del corpus | OK / corrección |
|---|---|---|---|---|---|
| q37 | ¿Me recomendás un restaurante cerca de la oficina? | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | OK |
| q38 | me das una mano para escribirle unas palabras a Caro, que se jubila el viernes? | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | Consulta reemplazada: ahora es un mensaje de despedida |
| q39 | traducime al portugués porfa: "quedamos atentos a cualquier duda, saludos" | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | OK |
| q40 | mañana llueve? quiero ir en bici a la oficina | (vacía) | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: no está en ningún documento | OK |

## Decisiones

Cómo se resolvió cada duda del borrador.

| ID | Decisión | Motivo |
|---|---|---|
| q33 | Queda HR, Finance | El monto está en HR y el día de pago del sueldo, en Finance. Que se deposita con el sueldo se deduce de que se liquida en el recibo. |
| q32 | Queda IT, Finance, con menos detalle | Se exigen los pasos de IT y el tipo de factura. ExpenseHub y el día 25 no se piden en la consulta. |
| q18 | Queda Finance | Suena a HR, pero el dato está solo en el documento de Finance. |
| q21 | Queda Finance | Suena a HR, pero las dos respuestas están solo en Finance. |
| q35 | Queda IT, Finance | Se aplica al último recibo la regla general de los recibos. |
| q15 | Solo el plazo | La consulta no pregunta qué pasa después del 25. |
| q22 | Queda Finance | El plazo de 30 días está solo en Finance. |
| q14 | Se informa el plazo de 3 años | El manual no dice que el recambio sea un derecho. |
| q06 | Se informa el mínimo de 2 días | Definir qué días son no hace falta para responder. |
| q19 | Queda $25,000 ARS por día | Es lo que dice el documento. |
| q38 | Consulta reemplazada | La anterior era sobre el producto de la empresa y un router podía intentar responderla. |
| q25 y q27 | Queda IT | Los tickets van siempre a IT. La categoría se verifica en q25 con `expected_category`; en q27 no se guarda ningún ticket. |

Dos aclaraciones:

- **q01:** son 14 días con cualquier antigüedad mayor a 6 meses. El documento no define una escala por años, aunque la ley argentina sí.
- **q20:** la palabra ticket se refiere al comprobante de la caja, no a un ticket de soporte. Es una trampa a propósito para el router.
