# Revisión de las conversaciones de evaluación

**Estado: propuestas por Claude y revisadas por el usuario el 2027-01-01, antes de la primera corrida.** Aprobó c01 a c08 sin cambios. Objetó c09 y c10: la última pregunta no tenía relación con la charla (vacaciones y la clave de Google Workspace; el sueldo y un partido). Claude propuso otras dos, que prueban lo mismo con un cambio de tema creíble, y el usuario las aprobó.

Se evalúa solo la última pregunta. c09 y c10 cambian de tema: miden que la charla anterior no se mezcle.

| ID | Turnos anteriores | Última pregunta | Ruta esperada | Respuesta esperada | Cita | OK / corrección |
|---|---|---|---|---|---|---|
| c01 | ¿Cuántos días me dan si me caso? | ¿y son corridos o hábiles? | HR | Corridos. | `hr_policies.md`: «Matrimonio: 10 días corridos.» | OK |
| c02 | Arranco el mes que viene, ¿qué compu me van a dar? | ¿Y cada cuánto la cambian? | IT | Cada 3 años. | `it_manual.md`: «La renovación de equipos de cómputo se realiza cada 3 años.» | OK |
| c03 | quiero comprar una licencia de software de 150 dólares, quién me la aprueba? | y si sale 2500? | Finance | Hacen falta al menos 2 presupuestos y la aprobación del CFO. | `finance_processes.md`: «Toda compra superior a USD 2000 requiere comparativa de al menos 2 presupuestos de proveedores y aprobación del CFO.» | OK |
| c04 | ¿Cuánta plata tengo por año para hacer cursos? | ¿Y cuánto tiempo tengo para cargar la factura? | Finance | 30 días desde la compra. | `finance_processes.md`: «dentro de los 30 días posteriores a la compra.» | OK |
| c05 | Estoy con gripe, ¿a quién le tengo que avisar?<br>¿Qué presento si falto 2 días? | ¿y si son 5? | HR | Un certificado médico digitalizado, dentro de las 48 horas de la reincorporación. | `hr_policies.md`: «Las ausencias de 4 días o más requieren certificado médico digitalizado, adjuntado dentro de las 48 horas de la reincorporación.» | OK |
| c06 | ¿Cómo va mi ticket TICK-A1B2C3? | ok, y qué tengo que mandarles para que avance? | IT | Una captura del error. | `seed_tickets.json`: «IT necesita una captura del error para avanzar.» | OK |
| c07 | ¿En qué estado está TICK-7K2M9Q?<br>¿Qué hago si pierdo la notebook? | Volviendo al ticket de antes, ¿ya puedo bajar el recibo? | IT | Sí, el recibo de octubre ya está disponible en el portal de People. | `seed_tickets.json`: «El recibo de octubre ya está disponible en el portal de People.» | OK |
| c08 | Desde ayer la VPN me rechaza el usuario, ¿dónde lo reporto? | dale, creame un ticket por eso | IT | Se creó el ticket porque la VPN le rechaza el usuario. | Sin cita: es una acción. La persona **aprueba** | OK |
| c09 | Arranco el lunes, ¿qué compu me van a dar? | ¿Y cuántos días de vacaciones voy a tener? | HR | 14 días corridos por año, después de los 6 meses. | `hr_policies.md`: «Todos los empleados con más de 6 meses en Nubbix tienen derecho a 14 días corridos de vacaciones anuales.» | Se reemplazó la charla |
| c10 | ¿Cuántos días me dan si me caso? | ¿Y me recomendás algún lugar para la luna de miel? | ninguna | Está fuera del alcance de la mesa de ayuda: no la puede resolver. | Sin cita: ningún documento trata el tema | Se reemplazó la charla |
