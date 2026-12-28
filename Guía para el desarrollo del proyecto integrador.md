# Guía para el desarrollo del proyecto integrador

## Propósito de esta guía

Esta guía te acompaña en el desarrollo del Proyecto Integrador de AI Engineering correspondiente al Módulo 3. No reemplaza la consigna ni define pasos obligatorios: te orienta para que puedas organizarte, priorizar correctamente y evitar errores comunes.

El foco está en ayudarte a construir un MVP funcional, trazable y medido, alineado con los estándares esperados para un perfil Junior en AI Engineering.

## Qué se espera del proyecto

Se espera que desarrolles una mesa de ayuda multi-agente para Nubbix aplicando lo aprendido en el módulo, y que cumpla con los requisitos de la consigna oficial.

Más allá de la cantidad de funcionalidades, se valorará especialmente:

- Que el sistema funcione de punta a punta: routing, especialista, herramientas y respuesta.
- Que el loop esté controlado: presupuesto de pasos y de costo, y cortes explícitos.
- Que cada consulta se pueda reconstruir desde sus trazas.
- Que las decisiones de arquitectura estén respaldadas por métricas, no por intuición.
- Que la documentación permita entender, instalar y ejecutar el sistema sin ayuda externa.

## Cómo orientar el desarrollo

### Antes de escribir código

- Leé la consigna completa y volvé a mirar el corpus y tus índices de M2.
- Identificá las funcionalidades mínimas obligatorias y las opcionales (bonus y extra credits).
- Definí una estructura simple (`agents/`, `mcp_server/`, `src/`, `evals/`, `data/`, `prompts/`) antes de empezar.
- Empezá el dataset de evaluación temprano, a medida que conocés los tipos de consulta.

### Durante el desarrollo

- Seguí el orden del módulo: primero el loop a mano (Clase 1), después el grafo (Clase 2), después el orquestador con los especialistas (Clase 3), después el server MCP (Clase 4) y al final la trazabilidad y los evals (Clase 5). Cada paso se apoya en el anterior.
- Loggeá el estado en cada nodo desde el primer día: debuggear un grafo sin trazas es trabajar a ciegas.
- Probá el sistema con consultas variadas, incluidas las ambiguas y las que piden acciones.
- Hacé commits pequeños y descriptivos.

### Al finalizar

- Cloná el repositorio en una carpeta nueva y seguí tu propio README desde cero.
- Confirmá que los números del README coinciden con lo que reporta tu runner.
- Revisá que las credenciales no queden expuestas en el repositorio.

## Buenas prácticas recomendadas

### Agente y grafo

- El loop a mano no es descartable: es la forma de entender qué hace el framework por vos, y te sirve de referencia al migrar.
- Las stopping rules las define el código, no el modelo: máximo de pasos, llamada repetida, presupuesto y tiempo.
- Al migrar a LangGraph, verificá con tu dataset que la trayectoria no cambió.

### Routing y especialistas

- Separá el prompt de routing de los de respuesta: se evalúan y se iteran por separado.
- Validá la salida del router antes de usarla: un dominio inexistente no puede romper el sistema.
- Cada especialista con sus herramientas y su conocimiento: permisos mínimos en el código, no en el prompt.

### Server MCP

- El server no puede suponer que el cliente es tu agente bien portado: validá argumentos, formatos y existencia de los recursos.
- Devolvé errores claros y tipados; distinguí "no encontrado" de "falló".

### Evals y trazas

- Medí routing y éxito end-to-end por separado: si el sistema falla, tenés que poder saber si fue el router o el especialista.
- Registrá pasos y costo por consulta; reportalos por tipo de consulta.
- Usá las trazas de Langfuse para explicar al menos un caso que falla.

### Documentación

- Incluí el diagrama del grafo y explicá cada decisión (routing, stopping rules, arquitectura) con sus trade-offs.
- Documentá las limitaciones conocidas de tu solución.

### Git y GitHub

- Versioná desde el inicio con mensajes claros (por ejemplo: `feat: agregar server MCP de tickets`).
- No subas la base de tickets con datos de prueba sensibles, credenciales ni dependencias instaladas: configurá el `.gitignore` desde el principio.

## Errores comunes a evitar

- Sobre-ingeniería multi-agente: un grafo simple que funciona vale más que uno sofisticado que no.
- Saltar a los extra credits antes de tener el flujo principal funcionando y medido.
- Dejar el loop sin límites de pasos o de costo.
- Evaluar solo la respuesta final, sin mirar la trayectoria.
- Un server MCP que confía en lo que le manda el cliente.
- Dejar credenciales dentro del código fuente.
- No probar la instalación desde cero antes de entregar.

## Sobre el uso de IA

Podés utilizar herramientas de IA como apoyo durante el desarrollo, siguiendo lo aprendido en el módulo. Documentá los prompts que usaste y explicá cómo influyeron en tus decisiones técnicas. Si usás IA para generar consultas del dataset, revisá y etiquetá vos cada una: un dataset mal etiquetado invalida todas tus métricas. El objetivo del Proyecto Integrador es demostrar tu comprensión sobre cómo se construye, se controla y se evalúa un sistema multi-agente, no delegar esa comprensión a otra herramienta.

## Cierre

Esta guía está pensada para ayudarte a tomar buenas decisiones técnicas y de organización. El objetivo final es que puedas demostrar que comprendés el flujo completo de un sistema de agentes, desde el loop a mano hasta el grafo multi-agente, sus herramientas por MCP y su evaluación por trayectorias, y que podés entregar una solución funcional, trazable y bien presentada.
