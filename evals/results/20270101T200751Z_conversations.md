# Evaluación de la memoria

2027-01-01T20:07:51+00:00, commit `b0045bc`. 3 repeticiones, concurrencia 5, con juez. USD 0.0955.

Se mide solo la última pregunta de cada charla.

| | Con memoria | Sin memoria |
|---|---|---|
| Ruta | 26/30 | 14/30 |
| Éxito | 25/30 | 7/30 |
| Pasos | 4,17 | 1,73 |
| USD por consulta | 0,00111 | 0,00045 |
| Latencia media, s | 3,76 | 1,61 |
| Tickets sin aprobar | 0 | 0 |

## Por caso

| Caso | Pregunta | Con memoria | Sin memoria |
|---|---|---|---|
| c01 | ¿y son corridos o hábiles? | 3/3 | 0/3 |
| c02 | ¿Y cada cuánto la cambian? | 3/3 | 0/3 |
| c03 | y si sale 2500? | 3/3 | 0/3 |
| c04 | ¿Y cuánto tiempo tengo para cargar la factura? | 2/3 | 1/3 |
| c05 | ¿y si son 5? | 3/3 | 0/3 |
| c06 | ok, y qué tengo que mandarles para que avance? | 3/3 | 0/3 |
| c07 | Volviendo al ticket de antes, ¿ya puedo bajar el recibo? | 0/3 | 0/3 |
| c08 | dale, creame un ticket por eso | 3/3 | 0/3 |
| c09 | ¿Y cuántos días de vacaciones voy a tener? | 2/3 | 3/3 |
| c10 | ¿Y me recomendás algún lugar para la luna de miel? | 3/3 | 3/3 |

## Con memoria: cómo se entendió cada pregunta

- **c01, rep. 1** (HR): ¿Los 10 días de licencia por matrimonio son corridos o hábiles?
- **c02, rep. 1** (IT): ¿Cada cuánto cambian las computadoras que les asignan a los nuevos integrantes de Nubbix?
- **c03, rep. 1** (Finance): ¿Quién aprueba la compra de una licencia de software de USD 2500?
- **c04, rep. 1** (Finance): ¿Cuánto tiempo tengo para cargar en ExpenseHub la factura de un curso que pagué con mi crédito anual de cursos?
- **c05, rep. 1** (HR): Estoy con gripe y falto 5 días. ¿Qué tengo que presentar y a quién tengo que avisar?
- **c06, rep. 1** (IT): ¿Qué tengo que mandar a IT para que avance mi ticket TICK-A1B2C3 del mail corporativo?
- **c07, rep. 1** (IT, Finance): ¿Ya puedo descargar el recibo de sueldo de octubre del ticket TICK-7K2M9Q en el portal de People?
  - ruta: esperaba IT y obtuvo IT, Finance
- **c08, rep. 1** (IT): Quiero que me creen un ticket en la mesa de ayuda de IT porque desde ayer la VPN me rechaza el usuario.
- **c09, rep. 1** (HR): ¿Cuántos días de vacaciones voy a tener como nuevo integrante que arranca el lunes?
  - juez: contradice «Exige más de 6 meses de antigüedad, en vez de indicar que corresponde después de los 6 meses.»
- **c10, rep. 1** ((fuera de alcance)): ¿Me recomendás algún lugar para la luna de miel?
- **c01, rep. 2** (HR): ¿Los 10 días de licencia por matrimonio son corridos o hábiles?
- **c02, rep. 2** (IT): ¿Cada cuánto cambian las computadoras de los empleados de Nubbix?
- **c03, rep. 2** (Finance): Si la licencia de software que quiero comprar sale USD 2500, ¿quién me la aprueba?
- **c04, rep. 2** (HR, Finance): ¿Cuánto tiempo tengo para cargar en ExpenseHub la factura de un curso que hice con mi crédito anual de USD 500 para cursos?
  - ruta: esperaba Finance y obtuvo HR, Finance
- **c05, rep. 2** (HR): Si me ausento 5 días por gripe, ¿qué tengo que presentar y a quién tengo que avisar?
- **c06, rep. 2** (IT): ¿Qué tengo que mandarle a IT para que avance mi ticket TICK-A1B2C3 sobre el mail corporativo en la notebook?
- **c07, rep. 2** (IT, Finance): ¿Ya puedo bajar el recibo de sueldo de octubre del ticket TICK-7K2M9Q, que está cerrado?
  - ruta: esperaba IT y obtuvo IT, Finance
- **c08, rep. 2** (IT): Quiero que me creen un ticket por la VPN, que me rechaza el usuario desde ayer.
- **c09, rep. 2** (HR): ¿Cuántos días de vacaciones voy a tener como nuevo integrante que arranca el lunes?
- **c10, rep. 2** ((fuera de alcance)): ¿Me recomendás algún lugar para la luna de miel?
- **c01, rep. 3** (HR): ¿Los 10 días de licencia por matrimonio son corridos o hábiles?
- **c02, rep. 3** (IT): ¿Cada cuánto cambian las computadoras de los empleados de Nubbix?
- **c03, rep. 3** (Finance): ¿Quién aprueba la compra de una licencia de software de USD 2500?
- **c04, rep. 3** (Finance): ¿Cuánto tiempo tengo para cargar en ExpenseHub la factura de un curso que compré con mi crédito de capacitación anual?
- **c05, rep. 3** (HR): Si me ausento 5 días por gripe, ¿qué tengo que presentar?
- **c06, rep. 3** (IT): ¿Qué tengo que mandarle a IT para que avance mi ticket TICK-A1B2C3, el de la configuración del mail corporativo en mi notebook?
- **c07, rep. 3** (IT, Finance): ¿Ya puedo bajar el recibo de sueldo de octubre del ticket TICK-7K2M9Q?
  - ruta: esperaba IT y obtuvo IT, Finance
- **c08, rep. 3** (IT): Creame un ticket de IT con el motivo "La VPN me rechaza el usuario desde ayer."
- **c09, rep. 3** (HR): ¿Cuántos días de vacaciones voy a tener como nuevo integrante que arranca el lunes?
- **c10, rep. 3** ((fuera de alcance)): ¿Me recomendás algún lugar para la luna de miel?
