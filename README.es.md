[English](README.md) · **Español**

# Transfer Decision Agent

Un club describe una necesidad de fichaje con sus propias palabras ("necesitamos un lateral izquierdo por menos de 3M EUR que encaje en LaLiga"); el agente la convierte en una optimización formal, la resuelve con un modelo de valor entrenado y un MILP sobre los datos disponibles a la fecha de la decisión, y explica la elección con una confianza calibrada y una fuente para cada cifra.

**Resultado principal.** Por cada euro de presupuesto, los jugadores elegidos por el agente crearon 0.38 EUR de valor de mercado en dos años; los que los clubes ficharon de verdad, 0.12 EUR. Es sobre 6511 fichajes reales de verano de 2020 a 2023, con el mismo presupuesto y el mismo modelo de precio en los dos lados, y un elegido que salió de las ligas cubiertas cuenta como valor cero (el agente gana por 0.26 EUR por euro de presupuesto, intervalo del 95% de 0.18 a 0.35; [reports/backtest.md](reports/backtest.md), sección "Value per budget euro", snapshot 2026-06-12, generado 2026-11-26). Se parece a lo que maximiza el solver (valor previsto menos precio), así que el agente se evalúa en parte con su propio objetivo, y los clubes también fichan por otras razones; la comprobación externa es la cuota de minutos, donde los elegidos del agente juegan tanto como los fichajes reales (39.3% frente a 38.7%) y más que la regla del jugador más joven (+8.0 puntos). En crecimiento porcentual la ventaja es más estrecha, y jugador contra jugador está cerca de cara o cruz: en [Resultados](#resultados-sin-adornos) se ve dónde se mantiene y dónde es un empate.

**Preparado para xTV.** El solver ordena a los jugadores según una previsión de valor (`ev_i` y `downside_i` en [milp.py](backend/solver/milp.py)) que lee como simples entradas. Usar el Expected Transfer Value de SoccerSolver es sustituir ese único modelo ([value.py](backend/models/value.py)); el solver, el backtest y el panel no cambian, y las mismas 6511 preguntas puntuarían las elecciones hechas con xTV.

Entrega para el reto "AI Engineer, Agents" de SoccerSolver, opción 4.

## Demo en vivo

Pruébalo sin instalar nada: **https://transferdesk.aiwithtalha.com**

| Acceso | |
|---|---|
| Usuario | `soccersolver` |
| Contraseña | `LtGYAppg8WnLHqrz20l15rMB` |

- Ejecuta el código de este repositorio sobre los mismos datos fijados, con una clave de Anthropic activa, así que Claude lee y explica cada pregunta (unos 5 a 7 céntimos de dólar cada una, visibles en **Activity**).
- El reloj está en el 1 de julio de 2022: cada respuesta usa solo datos anteriores a esa fecha y **Reveal what happened** puede mostrar los dos años siguientes.
- Los visitantes comparten un reloj, un historial de ejecuciones y una cola de Approvals: lo que preguntes, apruebes o reproduzcas lo verá el siguiente visitante.
- Sigue los cuatro pasos de [Inicio rápido](#inicio-rápido) desde "Después, en el panel", empezando por el paso 2.

## Qué pedía el reto y dónde está

| Petición | Cómo se cumple | Dónde |
|---|---|---|
| Formalizar | Claude convierte la petición en una Spec tipada (objetivo, restricciones, variables). Un validador determinista comprueba cada campo contra los datos y pregunta cuando la petición es vaga. | [spec.py](backend/agent/spec.py), [validator.py](backend/agent/validator.py) |
| Resolver | Modelo de valor por cuantiles más un MILP con PuLP/HiGHS. El LLM nunca elige jugadores ni produce cifras; cualquier cifra de su explicación que no esté en la salida del solver se rechaza. | [value.py](backend/models/value.py), [milp.py](backend/solver/milp.py), [llm.py](backend/agent/llm.py) (`ungrounded_numbers`) |
| Backtest | Walk-forward, ventanas a 1 de julio de 2018 a 2023, modelos reentrenados en cada ventana con filas fechadas antes de ella. Las columnas del presente quedan fuera de la base de datos; los tests lo comprueban. | [backend/backtest/](backend/backtest/), [test_leaks.py](tests/data/test_leaks.py), [backtest.md](reports/backtest.md) |
| Confianza calibrada | P(supera al grupo de su posición) calibrada con regresión isotónica y un intervalo conformal del 80% sobre el crecimiento, con tablas de fiabilidad. | [beat.py](backend/models/beat.py), [Calibration](reports/backtest.md#calibration) |
| Diagrama de arquitectura | Más abajo, con un párrafo por componente en el documento de arquitectura. | [docs/architecture.md](docs/architecture.md) |
| Proactividad | Una tarea cada 6 horas revisa el dataset de origen y vuelve a resolver los problemas vigilados; el reloj de repetición (+30 d) reproduce filas reales fechadas. Solo se encola una propuesta cuando cambia la elección. | [backend/scheduler/](backend/scheduler/) |
| Persona en el bucle | Aprobar, editar o rechazar solo en la página Approvals. "Send" escribe `outbox/<id>.md`; no sale nada. El servidor MCP no tiene herramienta de aprobación. | [approvals.py](backend/approvals/approvals.py), [server.py](backend/mcp_server/server.py) |
| Observabilidad, coste por ejecución | Cada ejecución guarda el disparador, los tokens, el coste, la latencia y la traza completa de llamadas a herramientas; la página Activity los muestra. | [schema.sql](backend/store/schema.sql), [runs.html](frontend/templates/runs.html) |
| Evaluación | Evaluación del parseo en tres conjuntos de peticiones, una evaluación de preguntas de seguimiento, una del lector sin conexión y el backtest. | [evals/](evals/), [reports/](reports/) |
| Datos públicos citados | Snapshot fijado y comprobado con sha256. Cada cifra lleva tabla, clave de fila, fecha de referencia y versión de datos. | [citation.py](backend/data/citation.py), [manifest.json](data/manifest.json) |

## Inicio rápido

Necesitas [uv](https://docs.astral.sh/uv/) y conexión a internet. uv instala Python 3.12 si falta.

```sh
git clone https://github.com/MuhammadTalhaMT/transfer-desk.git transfer-decision-agent && cd transfer-decision-agent
uv sync                              # pinned dependencies
uv run tda fetch                     # pinned data, sha256-checked, builds the DuckDB
export ANTHROPIC_API_KEY="<your key>"  # optional, see below
uv run tda serve                     # panel at http://localhost:8000
```

- **Sin clave**, sáltate el `export`. Todo el panel funciona: el lector sin conexión interpreta la petición con patrones y la explicación pasa a ser un resumen hecho con las cifras. Revisa sus etiquetas "Understood as", porque acierta menos (ver Resultados).
- `uv run tda serve --demo` (después de `tda fetch`) abre una copia desechable de tres ejecuciones reales guardadas, con sus explicaciones, sin clave. Tu propio estado no se toca.
- La clave se lee solo del shell; la app nunca carga un archivo `.env`. `uv run pytest -q` ejecuta los tests sin llamadas a la API.
- **Tiempo.** El objetivo son 10 minutos. Desde un clon limpio con la caché de uv vacía (2026-11-28), la instalación, los modelos de 2022 y una primera respuesta del lector sin conexión tardaron unos 3.6 minutos. La pregunta en vivo con clave no se cronometró, y una conexión más lenta alarga sobre todo `uv sync`, que tardó 7 min 10 s el 2026-11-24 ([detalles](docs/details.md#quickstart-10-minute-target)).

Después, en el panel (páginas en la barra lateral izquierda: Ask, Approvals, Track record, Replay, Activity):

1. Abre el menú del reloj al pie de la barra lateral, elige `1 July 2022` en el selector de fecha y pulsa **Save**. Aparece la franja SIMULATED CLOCK y se entrenan los modelos de ese mes (de 40 a 100 s, `backend/api/warm.py`).
2. En **Ask**, escribe `we need a left back under 3M EUR who fits LaLiga`. Obtienes la Spec interpretada, el problema formal, la elección y la alternativa, la confianza y las fuentes. Pulsa **Change this pick** para abrir el Transfer Agent y preguntar "¿y si el presupuesto es 5M?" o "¿por qué no X?".
3. Pulsa **Reveal what happened by 2024-07-01** para ver el valor real del elegido 24 meses después.
4. Pulsa **Watch this problem** y luego **+30 d** en el menú del reloj. Cuando cambia la elección, llega un borrador a **Approvals** para aprobarlo, editarlo o rechazarlo. **Activity** muestra los tokens, el coste y la traza. La elección de lateral izquierdo de arriba se mantiene 90 días, así que no aparece nada nuevo para ella. Para ver un cambio en la demo en vivo (Claude lee la pregunta), pregunta `we need a left winger under 6M EUR who fits LaLiga` y vigila esa: su elección cambió a +30 d al comprobarlo allí el 2026-11-29. Sin clave, pregunta `we need a striker under 10M EUR who fits Serie A`: con el lector sin clave, 5 de 8 preguntas de prueba, esta incluida, cambiaron en 30 días en macOS y en el servidor Linux (7 en macOS). Claude y el lector sin clave pueden convertir las mismas palabras en restricciones algo distintas, así que una pregunta que cambia con uno puede mantenerse con el otro. El jugador que entra puede variar entre máquinas: las decisiones ajustadas pueden depender de diferencias numéricas mínimas, así que aquí no se dan nombres.

## Resultados, sin adornos

Fuente de esta sección, salvo que una línea diga otra cosa: [reports/backtest.md](reports/backtest.md), secciones "Headline" y "What the agent is and is not better at", snapshot `2026-06-12-c629edba`, ventanas a 1 de julio de 2020 a 2023, resultados 24 meses después, generado 2026-11-26. Los precios de ambos lados salen del mismo modelo de traspasos; el presupuesto del agente es el precio del fichaje real. El crecimiento es neto de la mediana de la temporada; los elegidos que salieron de las ligas cubiertas no cuentan en el crecimiento y figuran en la última columna.

| Estrategia (6511 preguntas) | Valor por EUR de presupuesto | Crecimiento mediano a 2 años | Cuota de minutos | Salió de las ligas cubiertas |
|---|---:|---:|---:|---:|
| Agente | 0.384 | +53.8% | 39.3% | 11.3% |
| Fichaje real del club | 0.121 | +33.3% | 38.7% | 8.6% |
| Jugador asequible más joven | 0.082 | +87.5% | 31.3% | 15.6% |
| Jugador asequible al azar | no calculado | +1.0% | 31.5% | 29.9% |

El valor por EUR de presupuesto es la suma de (valor 24 meses después menos precio) dividida por la suma de presupuestos; un elegido que salió cuenta como valor cero (sección "Value per budget euro"). Se parece a lo que maximiza el solver, así que el agente se evalúa en parte con su propio objetivo; la cuota de minutos es la comprobación externa.

- **La ventaja sobre los clubes es estrecha.** Pregunta a pregunta, el elegido por el agente creció más que el fichaje real en el 50.8% de los casos (48.4 a 53.1): lo mismo que lanzar una moneda. Repartido en tres sobre las 5361 preguntas en que ambos jugadores tienen valor a 24 meses, el elegido quedó por delante en 2721 (50.8%), empatado en 361 (6.7%) y por detrás en 2279 (42.5%); 285 de los empates son el agente eligiendo al propio fichaje real. La tasa cuenta un empate como pérdida, lo que la sesga en contra del agente ([reports/backtest_cases.parquet](reports/backtest_cases.parquet), generado 2026-11-26, sign_one, preguntas resueltas, contado el 2026-11-28). Si los elegidos que salieron cuentan como pérdidas, el crecimiento mediano es un empate (+8.3 pp, intervalo del 95% +0.0 a +25.0).
- **En los fichajes con traspaso pagado el agente queda por detrás.** En las 2046 de estas preguntas cuyo fichaje real pagó traspaso, el crecimiento mediano es un empate (+4.4 pp, -12.4 a +22.2), pero el elegido supera al fichaje real solo en el 46.7% (43.6 a 49.9) y sale de las ligas cubiertas más a menudo (7.0% frente a 2.7%). Repartido en tres sobre las 1858 de ellas en que ambos jugadores tienen valor a 24 meses: por delante en 867 (46.7%), empatado en 190 (10.2%), por detrás en 801 (43.1%); 166 de los empates son el agente eligiendo al propio fichaje real, y contar los empates como pérdidas sesga el 46.7% en contra del agente (mismo parquet, contado el 2026-11-28). Así que cualquier ventaja viene de los movimientos sin traspaso registrado: llegadas libres, cesiones y traspasos no revelados. Un backtest aparte de 3365 fichajes con traspaso pagado, de cualquier comprador, coincide: empate en crecimiento, 47.0% frente al fichaje real, 10.7% frente a 3.1% de salidas (secciones "Headline questions whose real signing paid a fee" y "Fee-paid questions only"). Ese 47.0% usa la misma regla de empates; sus empates no se contaron.
- **Una regla de una línea gana en crecimiento porcentual.** "Ficha al jugador asequible más joven" supera al agente en crecimiento mediano (el agente queda 33.7 pp por detrás, -73.4 a -8.4). El agente gana en euros creados por euro de presupuesto (0.384 frente a 0.082; sección "Value per budget euro") y en cuota de minutos (+8.0 pp, +3.4 a +12.0).
- **Sus elegidos salen de las ligas cubiertas más a menudo** que los fichajes reales: 11.3% frente a 8.6% (+2.7 pp, +0.5 a +5.2). Parte de esa diferencia se debe a cómo se eligieron las preguntas (sección "Caveats").
- **Cubrir varias plazas con un solo presupuesto (squad_fill) es un empate** con las plantillas reales de los clubes (+34.3 pp, -19.4 a +88.9, 771 club-ventanas), y las plantillas del agente pierden más jugadores (16.1% frente a 2.7%).
- **Mide valor de mercado, no calidad sobre el campo.** El objetivo es la estimación colectiva de Transfermarkt; la cuota de minutos es la única comprobación de juego, y no hay datos de eventos, así que "encaja en LaLiga" significa "probablemente jugará 900+ minutos de liga", no estilo de juego.

**Calibración.** Los intervalos del 80% sobre el crecimiento cubren el 80.3% del grupo y el 78.7% de los elegidos por el agente (sección "Coverage", mismas ventanas). **Parseo.** En un conjunto reservado de 30 peticiones (escrito a ciegas, pero una de sus frases ya estaba en el prompt del parser cuando se evaluó y otras han llegado después al código del parser; ver [Parsing eval](docs/details.md#parsing-eval)), Claude leyó bien 224/224 campos y el lector sin conexión, sin clave, 185/224 (82.6%) ([eval_blind_v2.md](reports/eval_blind_v2.md), [eval_offline.md](reports/eval_offline.md), ejecución 2026-11-26, fecha de decisión 2022-07-01).

Tablas completas, intervalos y lo que falló: [docs/details.md, Results](docs/details.md#results) y [What failed](docs/details.md#what-failed).

## Arquitectura

```mermaid
flowchart LR
    ui["Panel de control<br/>backend/api"] --> orch["Orquestador<br/>backend/agent/orchestrator.py"]
    mcp["Servidor MCP<br/>backend/mcp_server"] --> tools
    orch --> llm["LLM: interpretar y explicar<br/>backend/agent/llm.py"]
    orch --> tools["Registro de herramientas<br/>backend/tools/registry.py"]
    tools --> models["Modelos<br/>backend/models"]
    tools --> solver["MILP<br/>backend/solver"]
    tools --> duck[("DuckDB, snapshot fijado<br/>backend/data")]
    orch --> db[("SQLite: estado y memoria<br/>backend/store")]
    sched["Planificador, reloj de repetición<br/>backend/scheduler"] --> orch
    orch --> queue["Cola de aprobación<br/>backend/approvals"] --> outbox["outbox/"]
```

## Coste por ejecución

Una petición real (interpretación más explicación) costó de $0.0450 a $0.0697 en las tres ejecuciones guardadas en `demo/demo_state.db` (registradas el 2026-11-26, `runs.cost_usd`), a precios de lista de `backend/config.py` (USD por millón de tokens: entrada 4.00, salida 20.00, lectura de caché 0.20, escritura de caché 5.00; precios de Anthropic, noviembre de 2026). Interpretar una petición cuesta unos $0.009 a $0.010 (derivado de [eval.md](reports/eval.md) y los dos informes reservados, ejecución 2026-11-26). El backtest, el Reveal, las llamadas MCP y el modo sin clave cuestan $0. Detalles: [Cost per run](docs/details.md#cost-per-run).

## Fuentes de datos

- Transfermarkt vía [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), CC0-1.0. Snapshot `2026-06-12-c629edba`, nueve tablas fijadas por sha256 en `data/manifest.json`.
- Valoraciones de EA FC (FIFA 15 a 23) de [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23): MIT solo sobre la recopilación, las valoraciones son de EA. Solo para el filtro "plays like" y la ficha del jugador.
- Historial de lesiones de [salimt/football-datasets](https://github.com/salimt/football-datasets): sin licencia declarada. Solo en la ficha, nunca como entrada de un modelo (sesgo de supervivencia).
- Nacionalidad de [Wikidata](https://www.wikidata.org/wiki/Property:P2446), CC0. Solo para el cupo de extracomunitarios.
- Cuotas de [football-data.co.uk](https://www.football-data.co.uk/data.php): solo uso privado. Probadas como variable, no adoptadas.
- Listas Football Manager Wonderkids de [FMScout](https://www.fmscout.com), leídas en capturas de la [Wayback Machine](https://web.archive.org) anteriores a cada fecha de decisión. Probadas como variable, no adoptadas ([reports/fm.md](reports/fm.md)).
- Fotos de jugadores y escudos de clubes del servidor de imágenes de [API-Football](https://www.api-football.com/documentation-v3), cargados por id. Solo para mostrar.
- Opcional: la API de API-Football, con tu propia clave y sus condiciones. Solo para mostrar.

Archivos externos fijados el 26 de noviembre de 2026. Fuentes descartadas y por qué: [Data sources](docs/details.md#data-sources).

## Supuestos y límites

- **Grupo de candidatos**: jugadores con 900+ minutos de liga en el año anterior a la decisión, unos 10 partidos completos; los análisis públicos usan cortes de unos 500 a 1000 minutos ([Sportmonks](https://www.sportmonks.com/glossary/goals-per-90-minutes/), [DataMB](https://datamb.football/glossary), consultado el 2026-11-28). El barrido probó de 450 a 1800 y la tasa de acierto se movió menos de 2 puntos ([sweep.md](reports/sweep.md)). Falla con canteranos y fichajes de ligas que los datos no cubren, que es donde el agente pierde frente a los fichajes reales (45.6% frente a 56.6% dentro del grupo; [backtest.md](reports/backtest.md), Subsets).
- **Precio**: valor de mercado por un ratio traspaso/valor ajustado. Falla con cláusulas de rescisión, contratos a punto de vencer o pujas.
- **Valor**: la mediana prevista del valor en Transfermarkt a 24 meses, menos el precio. Falla si al club le importa más el rendimiento deportivo que la reventa, o si mantiene al jugador otro plazo.
- **Encaje**: P(900+ minutos de liga la temporada siguiente). Falla si la profundidad de plantilla del club difiere de la de un club típico de esa liga.
- **Sin valoración a los 24 meses** se interpreta como salida de las ligas cubiertas. Falla si la fuente simplemente actualizó valores con menos frecuencia; esta proporción subió al 24.1% del grupo de 2023, causa no verificada (reports/backtest.md, Caveats).
- **El backtest cubre 14 ligas.** El snapshot tiene 31 primeras divisiones, pero 17 de ellas (entre otras Brasil, MLS, Arabia Saudí y Austria) solo tienen partidos desde la temporada 2024, así que ninguna de sus ventanas tiene todavía un resultado a 24 meses; se evalúan las 14 con partidos desde 2012 (tabla `games`, snapshot `2026-06-12-c629edba`, contado el 2026-11-27). Las segundas divisiones no están en el dataset. Falla si al agente le va mejor o peor en esas ligas que en las 14 europeas.
- **Salarios, comisiones de agentes, duración del contrato y lesiones** no se modelan. Falla siempre que uno de ellos decida el fichaje.
- **Las preguntas de verano toman fichajes fechados de junio a septiembre**, pero la ventana de 2020 se alargó hasta octubre. 224 filas de `transfers` fechadas del 1 al 6 de octubre de 2020 (221 jugadores) llevan a un jugador a un club con partidos de liga de 2020, 68 de ellas con traspaso (510 M EUR en total), y hasta 177 de esos jugadores faltan en las preguntas de la ventana de 2020; en 2019 y 2021 la misma comprobación encuentra 3 filas cada año, ninguna con traspaso (tablas `transfers` y `games`, snapshot `2026-06-12-c629edba`, contado el 2026-11-28). Esto debilita la ventana de 2020 como muestra de ese verano, sobre todo en sus grandes traspasos pagados. El efecto en los resultados no está medido.
- **Un fichaje real cuyo club a 1 de julio ya es el comprador se valora como una venta del comprador a sí mismo** (movimientos fechados en junio, o fechados después cuando ya pertenecía al comprador en los datos a esa fecha). En la ventana de 2022 son 190 de 1874 preguntas (187 de las 1840 resueltas): 157 movimientos fechados en junio, 32 fechados el 1 de julio o después y 1 cesión convertida en definitiva. Frente a valorarlo con su club vendedor real, el ratio traspaso/valor, que fija el presupuesto de la pregunta y el precio del fichaje real, cambia una media de +14% (rango intercuartílico -4% a +23%) y más de un 10% en 110 de ellas (`_buyer_prices` en `backend/backtest/run.py`, snapshot `2026-06-12-c629edba`, contado el 2026-11-28). Las demás ventanas no se contaron, y el efecto en el crecimiento y en la tasa de acierto no está medido.

Todos los supuestos y las preguntas abiertas: [detalles](docs/details.md#assumptions-and-what-breaks-them), [preguntas abiertas](docs/details.md#open-questions).

## Cómo lo construí

Construido del 24 al 28 de noviembre de 2026 con Claude Code como compañero de programación. Lo que lo mantuvo honesto:

1. **Diseño antes que código.** Cada cambio grande empezó como un diseño escrito en [docs/specs/](docs/specs/) (el agente, la mejora de datos, el umbral de batir, las salidas y la calibración, el encaje táctico) y después un plan de tareas.
2. **Primero los contratos, después trabajo en paralelo.** El modelo Spec, el esquema SQLite y las firmas de las herramientas (todas reciben `as_of`) se escribieron uno a uno. Después, agentes en paralelo tuvieron cada uno sus propios archivos, así que dos nunca editaron el mismo código. Yo ejecuté la batería completa de tests e hice cada commit, cada uno con What, Why, Verified y Limits.
3. **La fuga de datos como regla, no como deseo.** [.claude/rules/data-leakage.md](.claude/rules/data-leakage.md) fija la disciplina de fecha de corte y [test_leaks.py](tests/data/test_leaks.py) la comprueba, porque una sola fila del futuro en el entrenamiento invalidaría el backtest.
4. **Tests primero, sin llamadas a la API.** 2.363 tests (562 en `tests/api`, 1.801 en el resto) pasan sin claves, en unos 12 minutos (ejecución del 2026-11-28).
5. **Cifras sacadas de informes.** Cada cifra de este README nombra el informe generado del que sale; agentes revisores leyeron los cambios grandes antes del commit.

Lo que no funcionó también está escrito: [Qué falló](docs/details.md#what-failed).

## Enlaces

- Documento técnico completo: [docs/details.md](docs/details.md)
- Informes: [reports/](reports/)
- Especificación de diseño: [docs/specs/2026-11-24-transfer-decision-agent-design.md](docs/specs/2026-11-24-transfer-decision-agent-design.md)

El documento técnico completo (docs/details.md) y los informes están en inglés.
