# Auditoría del juez

El juez (`gpt-6-luna`, prompt `judge_v1`) compara cada respuesta con la esperada. Enumera lo que falta y lo que
contradice; el código decide: es correcta si las dos listas están vacías. No sabe qué sistema contestó. No se cambió
entre la línea de base y la corrida final.

La revisión la hizo Claude, leyendo las respuestas contra los documentos de `data/corpus/`.

Confirmación del usuario (31/12/2026): revisó un resumen de los cuatro casos discutibles, q34, q32, q17 y q38, y decidió que
sigan contados como fallas. El resto de los veredictos lo revisó solo la IA.

## ¿Es estable?

En el piloto se juzgaron 14 respuestas, una por tipo y por sistema. Cada una se volvió a juzgar 5 veces: **69 de 70
veredictos iguales al original**. La excepción fue q32 del agente único, 4 de 5. Los archivos del piloto no están en el
repo.

## ¿Es correcto?

Corrida final, [`20261231T050336Z_both_parallel`](../evals/results/20261231T050336Z_both_parallel.md): 240 veredictos.
Se revisaron los 26 negativos (9 del grafo y 17 del agente único) y 12 positivos, al menos uno por tipo.

| | Revisados | Correctos | Discutibles |
|---|---|---|---|
| Positivos | 12 | 12 | 0 |
| Negativos | 26 | 23 | 3 |

Los tres discutibles:

| Caso | Qué dijo el juez | Por qué se discute |
|---|---|---|
| q34, agente único, rep. 2 | Contradice: prohíbe el wifi del hotel, que se puede usar con VPN | Dice «no te podés conectar directo» y sigue con que la VPN es obligatoria en redes públicas. Se puede leer como la misma regla |
| q32, grafo, rep. 3 | Falta: que los gastos se reintegran con esas facturas | Da las condiciones del reintegro, incluidas las facturas A o B, pero no afirma que los gastos se reintegren. Cierra mandando a consultar si un gasto por robo es reintegrable |
| q17, agente único, rep. 3 | Contradice: dice que se puede avanzar | Empieza con «Sí, pero falta una aprobación» y después pide bien los dos presupuestos y el CFO. El contenido es correcto; la primera palabra, no |

Contar los tres como correctos daría **112/120 para el grafo y 105/120 para el agente único**, en vez de 111 y 103.

### Segunda lectura: q38 del agente único

Al escribir este documento se releyeron los 26 negativos y aparece otro caso discutible, que la primera revisión había
dado por bien juzgado. q38 pide ayuda para escribirle a alguien que se jubila. Las tres veces el agente único contesta
«Con gusto te ayudo […], pero eso queda fuera de lo que puedo resolver» y no escribe nada. El juez marcó contradicción por
el ofrecimiento. También se puede leer como que declinó, que era lo esperado.

| Criterio | Grafo | Agente único | Diferencia |
|---|---|---|---|
| Como salió del juez (lo que se publica) | 111/120 | 103/120 | 8 |
| Con los 3 discutibles como correctos | 112/120 | 105/120 | 7 |
| Con esos 3 y q38 del agente único | 112/120 | 108/120 | 4 |

La ventaja del grafo se mantiene, pero **en la lectura más favorable al agente único se reduce a la mitad**.

## En la línea de base

En [`20261231T035555Z_both_parallel`](../evals/results/20261231T035555Z_both_parallel.md), q38 del grafo, repetición 1, es
un falso negativo. La respuesta es el texto fijo de fuera de alcance, idéntico en las tres repeticiones, y el juez lo
aceptó en las otras dos. El agente único también falla q38 las tres veces, con el mismo tipo de respuesta que en la
final. El resto de esa corrida no se auditó entero.

## Qué se hizo con esto

Nada en los números: se publican los del juez. Ajustarlo después de ver los resultados habría roto la comparación entre
las dos corridas.
