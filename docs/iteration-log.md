# Registro de iteración

Qué se cambió entre la primera medición y la final, por qué, y qué pasó con los números. También lo que empeoró.

Salvo la de memoria, todas las corridas usan el mismo dataset de 40 casos, el mismo juez y los mismos límites. **Éxito común** es la medida
para comparar los dos sistemas: no mira la ruta, porque el agente único no rutea.

## Corridas

Archivos en [`evals/results/`](../evals/results/), cada uno en `.json` y `.md`.

| Archivo | Qué es | Commit | Concurrencia | USD |
|---|---|---|---|---|
| `20261231T033953Z_both_parallel` | Preliminar, 40 casos, sin juez | 5c9bc20 | 4 | 0,0716 |
| `20261231T035347Z_both_parallel` | Línea de base, 1 repetición | e938ac3 | 6 | 0,0872 |
| `20261231T035555Z_both_parallel` | **Línea de base**, 3 repeticiones | e938ac3 | 6 | 0,2648 |
| `20261231T050336Z_both_parallel` | **Final**, 3 repeticiones | 5bc266a | 6 | 0,2849 |
| `20261231T050843Z_graph_parallel` | Cruces en paralelo, 3 repeticiones | 5bc266a | 1 | 0,0439 |
| `20261231T051129Z_graph_sequential` | Cruces en secuencia, 3 repeticiones | 5bc266a | 1 | 0,0446 |
| `20261231T051505Z_both_parallel` | Latencia, 40 casos, sin juez | 5bc266a | 1 | 0,0794 |
| `20261231T065505Z_both_parallel` | Verificación tras la revisión final, 1 repetición | 1f82447 | 6 | 0,0959 |
| `20270101T200751Z_conversations` | Memoria: 10 charlas, con y sin, 3 repeticiones | b0045bc | 5 | 0,0955 |
| `20270101T200751Z_graph_parallel` | Verificación con la memoria ya incorporada, solo el grafo, 1 repetición | b0045bc | 4 | 0,0515 |

Antes de la línea de base hubo un piloto del juez, con un caso por tipo. Sus siete archivos no están en el repo; lo que
mostró está en [`judge-audit.md`](judge-audit.md).

La línea de base publicada es la de 3 repeticiones. La de una sola daba empate, 35/40 cada sistema; con tres, el agente
único quedó arriba, 101 contra 98 de 120. Una repetición sola no alcanza para ordenar los dos sistemas.

## Qué se cambió y por qué

La regla fue corregir causas generales, no casos. Los ajustes se probaron con consultas nuevas, no con las 40.

| Lo que se vio | Causa | Cambio |
|---|---|---|
| q13 terminaba como fuera de alcance y q21 sumaba HR | El router describía cada área con menos temas que su documento | El router lista un punto por sección de cada documento y dice dónde está cada dato que parece de dos áreas |
| Una respuesta decía «no lo encontré» sobre algo que otra área sí contestaba | El merge tenía que contar las dos cosas | El merge decide pregunta por pregunta: si un área la contesta, no cuenta que otra no la tiene |
| Un especialista descartaba sin buscar un dato que estaba en su documento | El prompt compartido mandaba saltear todo tema listado para otra área | Contesta lo que está en su documento aunque suene a otra área |
| «Hasta el 25» en lugar de «antes del 25»; «probablemente» cuando la regla es clara | El modelo parafrasea los límites y no compara el caso con la regla | Reglas en la descripción de `search_docs`: límites con las palabras del documento y la conclusión primero |
| La respuesta no decía para qué era el ticket creado | El merge recibía solo el ID | El motivo viaja en el estado hasta el merge |
| Un ticket rechazado podía no contarse | Dependía de que el modelo lo dijera | Lo comprueba el código y, si falta, lo agrega |

Las reglas de `search_docs` y `create_ticket`, y el aviso del ticket rechazado, valen igual para el agente único. Las del
router y el merge son solo del grafo: el agente único no tiene esas piezas.

## Lo que empeoró en el camino

- **El router v2 rompió los pedidos de ticket.** Al ampliar los temas, empezó a sumar el área del asunto: un ticket por un
  error en el recibo de sueldo iba a IT y a Finance. En la comparación de abajo, los tickets bajaron de 19 a 16 de 24.
  El router v3 decide primero si piden un ticket y toma las otras áreas solo de lo que se pregunta aparte.
- **Una frase fija para «no tengo nada que agregar».** Se usó bien 1 vez y mal 4 en 67 corridas, y podía ocultar un
  ticket rechazado. Se quitó.
- **Un ticket que nadie pidió.** Una versión intermedia lo proponía ante un problema de IT acompañado de otra pregunta.
  Se corrigió antes de la medición final.
- **q06 en el grafo.** Falló 1 de 3 veces en la línea de base y 3 de 3 en la final: abre diciendo que no hay problema y
  después explica que no se cumple el mínimo de días. Quedó sin resolver.
- **El costo.** El grafo pasó de USD 0,00096 a 0,00110 por consulta. Los prompts son más largos.

### Comparación con consultas nuevas

22 consultas que no están en el dataset, 4 repeticiones, solo el grafo. **Se puntuó con controles de código, no con el
juez**, así que no se compara con las tablas de más abajo. Los archivos de esta comparación no están en el repo.

| | Línea de base (e938ac3) | Router v2 (03a3814) | Router v3 (403fbbc) |
|---|---|---|---|
| Cruce de áreas | 22/48 | 30/48 | 31/48 |
| Tickets | 19/24 | 16/24 | 24/24 |
| Conclusión, sí o no | 12/16 | 11/16 | 11/16 |
| **Total** | **53/88** | **57/88** | **66/88** |
| USD por consulta | 0,00156 | 0,00183 | 0,00194 |

Dos de esas consultas, FT2 y FT6, mostraron las fallas que corrigió la última ronda. Su mejora confirma el arreglo, pero
ya no es una prueba independiente. Las preguntas de sí o no no mejoraron. Después de 403fbbc cambió solo código, no
prompts.

## Antes y después

De `20261231T035555Z_both_parallel` a `20261231T050336Z_both_parallel`: 40 casos, 3 repeticiones, éxito común.

| Tipo | Grafo, antes | Grafo, final | Agente único, antes | Agente único, final |
|---|---|---|---|---|
| HR | 21/24 | 21/24 | 19/24 | 18/24 |
| IT | 15/18 | 18/18 | 18/18 | 18/18 |
| Finance | 17/24 | 22/24 | 19/24 | 21/24 |
| Crear ticket | 12/15 | 15/15 | 15/15 | 15/15 |
| Estado de ticket | 12/12 | 12/12 | 12/12 | 12/12 |
| Cruce de áreas | 10/15 | 11/15 | 12/15 | 13/15 |
| Fuera de alcance | 11/12 | 12/12 | 6/12 | 6/12 |
| **Total** | **98/120** | **111/120** | **101/120** | **103/120** |
| Routing | 114/120 | 120/120 | no aplica | no aplica |
| USD por consulta | 0,00096 | 0,00110 | 0,00082 | 0,00089 |

**Con cuidado.** Las causas salieron de mirar fallas de estas mismas 40 consultas, así que el resultado final puede ser
optimista. Las tres repeticiones de un caso no son muestras independientes: son 40 consultas, no 120.

### Verificación después de la revisión final

La revisión final del código corrigió fallas sin tocar prompts, herramientas ni dataset. Para comprobar que nada se rompió
se corrieron las 40 consultas una vez sobre 1f82447 (`20261231T065505Z_both_parallel`): grafo 39/40, agente único 34/40,
rutas 40/40 y 0 tickets creados sin aprobación. El grafo falló q15; el agente único, q04, q06, q32, q33, q38 y q39.

**No reemplaza al resultado publicado, que sigue siendo 111/120.** Una pasada no se compara con tres repeticiones: en la
corrida final, cada repetición del grafo dio 37, 38 y 36 de 40. Después de esta pasada se corrigieron cuatro casos más que
actúan cuando algo falla. En un turno normal solo cambia que el alta aprobada corre antes que las otras herramientas; el
modelo recibe los resultados en el mismo orden.

## Límites por consulta: se mantienen

Quedan en 12 llamadas al LLM, USD 0,02 y 60 s. Lo máximo que se observó en la corrida final
(`20261231T050336Z_both_parallel`, 240 consultas):

| Límite | Valor | Máximo, grafo | Máximo, agente único |
|---|---|---|---|
| Llamadas al LLM | 12 | 8 (q36, las tres veces) | 2 |
| Costo | USD 0,02 | USD 0,0033 (q36) | USD 0,0014 (q36) |
| Tiempo | 60 s | 7,0 s (q36) | 4,1 s (q32) |

Ninguna consulta se cortó. Costo y tiempo están muy por encima de lo que se usa: son un freno para un loop que se
descontrola o un proveedor que no responde, no un ajuste fino. Los 60 s también dan lugar a los reintentos.

El límite de pasos es el más justo, porque se reparte. Con tres áreas, después del router y con una llamada reservada
para el merge, cada especialista tiene 3 llamadas; q36 usa 2 por área. Bajar el total a 8 dejaría 2 por área, sin lugar
para una segunda búsqueda.

La latencia de esa corrida es con concurrencia 6 y no sirve para comparar sistemas. Con concurrencia 1, el máximo fue
7,4 s en paralelo (`20261231T050843Z_graph_parallel`) y 10,5 s en secuencia (`20261231T051129Z_graph_sequential`).

## Paralelo contra secuencia

Los 5 cruces, 3 repeticiones, concurrencia 1.

| | Paralelo | Secuencia |
|---|---|---|
| Latencia p50 | 5,33 s | 8,49 s |
| Latencia p95 | 7,00 s | 10,30 s |
| USD por consulta | 0,00263 | 0,00266 |
| Éxito común | 13/15 | 10/15 |

El paralelo baja la mediana un 37 % y cuesta lo mismo. La diferencia de éxito no se le puede atribuir: los especialistas
reciben lo mismo en los dos modos y no se ven entre sí. Con el mismo código, los cruces dieron 11/15 en la corrida final
y 13/15 en esta.

## Un caso que falla: q33

> cuanta plata me dan por mes para pagar internet en casa y que dia me la depositan?

La respuesta está repartida. El documento de HR dice que el estipendio es de $45.000 y se cobra con el sueldo. El de
Finance dice que el sueldo se paga el último día hábil del mes. Hay que unir los dos datos.

En la corrida final el grafo falla 3 de 3. La ruta es correcta, `["HR", "Finance"]`, y la búsqueda también: la sección
de Finance con la fecha de cobro aparece en las tres. Lo que muestran las trazas:

| Rep. | Finance buscó | Finance contestó | El merge |
|---|---|---|---|
| 1 `7d36360683e491be92e0ce046be2f61d` | «reembolso internet en casa monto mensual» y «día de depósito reembolso internet» | No hay nada sobre un reembolso de internet. **No menciona la fecha de cobro**, que tenía entre los fragmentos | No recibió la fecha: dice que no está en la documentación |
| 2 `6ec2ca59edb9850dbfb26cf0d4672a23` | «reintegro internet en casa monto mensual» y «fecha de depósito reintegros» | Los haberes se pagan el último día hábil, «pero eso no es un reintegro por internet» | Recibió las dos mitades y **descartó la fecha** |
| 3 `71a247f3ee278c95052f3c02714a7226` | «reembolso internet en casa monto mensual» y «día de depósito reembolsos mensuales» | Lo mismo que en la 2 | Igual que en la 2 |

HR contestó bien su mitad las tres veces: el monto, que se liquida en el recibo de sueldo y que la fecha es de Finanzas.

**Causa.** Cada especialista recibe la consulta entera, pero no lo que encontró el otro. Finance no sabe que el
estipendio se cobra con el sueldo, que es un dato de HR. Por eso busca un reembolso y presenta la fecha de cobro como
algo ajeno, o la omite. El merge es el único que ve las dos partes, y en las repeticiones 2 y 3 le creyó a esa
aclaración en vez de unir los datos, aunque su prompt pide unirlos. No es un error de ruta ni de búsqueda.

**No falla siempre.** En las corridas de cruces, con el mismo código, salió bien 3 de 3 en paralelo y 1 de 3 en
secuencia: 4 de 9 en total. En `1fcdcaa838357939b7f24432d2084d55` Finance hizo la misma aclaración y el merge sí unió los
datos. El agente único acierta 2 de 3 en la corrida final: tiene los dos fragmentos en el mismo contexto.

**Qué lo arreglaría, sin medir:** que una segunda área reciba lo que encontró la primera cuando una respuesta depende de
la otra. Suma latencia y pierde parte del paralelo. No se probó, porque los prompts y el código ya estaban congelados.

La traza de la repetición 2 está en [`docs/traces/`](traces/).
