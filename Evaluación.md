# Evaluación

La corrección se realiza mediante rúbrica, con niveles **Excelente / Satisfactorio / Insuficiente** por categoría. El puntaje mínimo de aprobación es **70/100**; un puntaje de 81 a 100 se considera que supera lo esperado.

Categorías evaluadas:

- **Routing accuracy** — medida contra el dataset etiquetado de al menos 25 casos.
- **Éxito end-to-end y control del loop** — tasa de éxito, pasos, costo y cortes explícitos por stopping rules.
- **Server MCP propio** — calidad y seguridad: tools bien definidas, validación de entradas y manejo de errores.
- **Trazabilidad** — cada consulta completa y navegable en Langfuse.
- **Justificación de la arquitectura** — por qué un grafo multi-agente y no una alternativa más simple, con datos.
- **Código y README** — modularidad (`/src`, `/agents`, `/mcp_server`, `/evals`) y un README con setup, diagrama, decisiones y resultados.

El bonus (human-in-the-loop) y los extra credits no son requisito de aprobación. Si los abordás, documentalos con su efecto medido.

## ⭐ Extra credit (opcional)

- Ejecución en paralelo de especialistas cuando la consulta cruza dominios, con merge de respuestas.
- Memoria de conversación entre consultas del mismo empleado.
- Un cuarto agente "escalador" que detecta cuándo derivar a un humano y arma el resumen del caso.
