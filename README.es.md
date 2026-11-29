[English](README.md) · **Español**

# Transfer Decision Agent

Un club describe una necesidad de fichaje con sus propias palabras ("necesitamos un lateral izquierdo por menos de 3M EUR que encaje en LaLiga"). El agente la convierte en una optimización formal y la resuelve con un modelo de valor entrenado y un MILP, sobre los datos disponibles a la fecha de la decisión. Explica la elección con una confianza calibrada y una fuente para cada cifra.

**Resultado principal.** Sobre 6511 fichajes reales de verano (2020 a 2023), los elegidos por el agente crearon 0.38 EUR de valor de mercado por euro de presupuesto en dos años; los fichajes reales de los clubes, 0.12 EUR. La diferencia es de 0.26 (intervalo del 95% de 0.18 a 0.35; [reports/backtest.md](reports/backtest.md), "Value per budget euro", snapshot 2026-06-12, generado 2026-11-26). Esa métrica se parece al propio objetivo del solver, y jugador contra jugador es cara o cruz (50.8%): ver [Resultados](#resultados-sin-adornos).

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
- **Tiempo.** Unos 3.6 min desde un clon limpio (2026-11-28); una conexión lenta alarga sobre todo `uv sync` ([detalles](docs/details.md#quickstart-10-minute-target)).

Después, en el panel (páginas en la barra lateral izquierda: Ask, Approvals, Track record, Replay, Activity):

1. Abre el menú del reloj al pie de la barra lateral, elige `1 July 2022` en el selector de fecha y pulsa **Save**. Aparece la franja SIMULATED CLOCK y se entrenan los modelos de ese mes (de 40 a 100 s, `backend/api/warm.py`).
2. En **Ask**, escribe `we need a left back under 3M EUR who fits LaLiga`. Obtienes la Spec interpretada, el problema formal, la elección y la alternativa, la confianza y las fuentes. Pulsa **Change this pick** para abrir el Transfer Agent y preguntar "¿y si el presupuesto es 5M?" o "¿por qué no X?".
3. Pulsa **Reveal what happened by 2024-07-01** para ver el valor real del elegido 24 meses después.
4. La elección de lateral izquierdo se mantiene, así que pregunta `we need a left winger under 6M EUR who fits LaLiga`, pulsa **Watch this problem** y luego **+30 d** en el menú del reloj. Con Claude leyéndola, su elección cambió en la demo en vivo (comprobado el 2026-11-29). Cuando cambia una elección, llega un borrador a **Approvals** y **Activity** muestra el coste y la traza. Sin clave, usa otra pregunta: [Seeing a watch change](docs/details.md#seeing-a-watch-change).

## Resultados, sin adornos

Fuente, salvo que una línea diga otra cosa: [reports/backtest.md](reports/backtest.md), secciones "Headline" y "What the agent is and is not better at", snapshot `2026-06-12-c629edba`, ventanas a 1 de julio de 2020 a 2023, resultados 24 meses después, generado 2026-11-26. Un solo modelo de traspasos fija los precios de ambos lados; el presupuesto es el precio del fichaje real. El crecimiento es neto de la mediana de la temporada y deja fuera a los elegidos que salieron, que cuenta la última columna.

| Estrategia (6511 preguntas) | Valor por EUR de presupuesto | Crecimiento mediano a 2 años | Cuota de minutos | Salió de las ligas cubiertas |
|---|---:|---:|---:|---:|
| Agente | 0.384 | +53.8% | 39.3% | 11.3% |
| Fichaje real del club | 0.121 | +33.3% | 38.7% | 8.6% |
| Jugador asequible más joven | 0.082 | +87.5% | 31.3% | 15.6% |
| Jugador asequible al azar | no calculado | +1.0% | 31.5% | 29.9% |

El valor por EUR de presupuesto es la suma de (valor 24 meses después menos precio) dividida por la suma de presupuestos; un elegido que salió cuenta como cero (sección "Value per budget euro"). Se parece al objetivo del solver, así que la cuota de minutos es la comprobación externa. El objetivo es la estimación colectiva de Transfermarkt, no la calidad sobre el campo.

- **Jugador contra jugador es cara o cruz.** El elegido por el agente creció más que el fichaje real en el 50.8% de las preguntas (48.4 a 53.1), contando un empate como pérdida ([reparto de empates](docs/details.md#backtest)).
- **En los fichajes con traspaso pagado queda por detrás.** Cuando el fichaje real pagó traspaso (2046 preguntas), el elegido lo supera solo en el 46.7% (43.6 a 49.9). Cualquier ventaja viene de llegadas libres, cesiones y traspasos no revelados ([What failed](docs/details.md#what-failed)).
- **La regla del jugador más joven gana en crecimiento porcentual.** El agente queda 33.7 pp por detrás en crecimiento mediano (-73.4 a -8.4), y por delante en valor por euro de presupuesto y en cuota de minutos (+8.0 pp, +3.4 a +12.0).
- **Sus elegidos salen de las ligas cubiertas más a menudo**: 11.3% frente a 8.6% (+2.7 pp, +0.5 a +5.2), en parte por cómo se eligieron las preguntas.

**Calibración y parseo.** Los intervalos del 80% sobre el crecimiento cubren el 80.3% del grupo y el 78.7% de los elegidos por el agente (sección "Coverage"). En 30 peticiones reservadas, no del todo a ciegas ([Parsing eval](docs/details.md#parsing-eval)), Claude leyó bien 224/224 campos y el lector sin clave 185/224 ([eval_blind_v2.md](reports/eval_blind_v2.md), [eval_offline.md](reports/eval_offline.md), ejecución 2026-11-26).

Squad fill, tablas completas e intervalos: [Results](docs/details.md#results).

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

Una petición real (interpretación más explicación) costó de $0.0450 a $0.0697 en las tres ejecuciones guardadas en `demo/demo_state.db` (registradas el 2026-11-26, `runs.cost_usd`). Interpretar una petición cuesta unos $0.009 a $0.010 (derivado de [eval.md](reports/eval.md) y los dos informes reservados, ejecución 2026-11-26). El backtest, el Reveal, las llamadas MCP y el modo sin clave cuestan $0. Precios de lista y cómo se mide el coste: [Cost per run](docs/details.md#cost-per-run).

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

- **Grupo de candidatos:** jugadores con 900+ minutos de liga en el año anterior a la decisión. Falla con canteranos y fichajes de ligas no cubiertas, donde peor le va al agente.
- **Precio:** valor de mercado por un ratio traspaso/valor ajustado. Falla con cláusulas de rescisión, contratos a punto de vencer o pujas.
- **Valor:** la mediana prevista del valor en Transfermarkt a 24 meses, menos el precio. Falla si el club valora más el rendimiento deportivo que la reventa, o mantiene al jugador otro plazo.
- **Encaje:** P(900+ minutos de liga la temporada siguiente). Falla si la profundidad de plantilla del club difiere de la de un club típico de esa liga.
- **14 ligas:** el backtest evalúa las 14 primeras divisiones con partidos desde 2012. Las otras 17 del snapshot empiezan en 2024, y faltan las segundas divisiones. Falla si al agente le va mejor o peor en ellas.
- **No se modelan:** salarios, comisiones de agentes, duración del contrato y lesiones. Un elegido sin valoración a los 24 meses cuenta como salida.

Los recuentos detrás de estos supuestos, la ventana tardía de 2020, los fichajes reales valorados como una venta del comprador a sí mismo y qué hace fallar cada uno: [Assumptions](docs/details.md#assumptions-and-what-breaks-them), [preguntas abiertas](docs/details.md#open-questions).

## Cómo lo construí

Construido del 24 al 28 de noviembre de 2026 con Claude Code como compañero de programación. Lo que lo mantuvo honesto:

1. **Diseño antes que código.** Cada cambio grande empezó como un diseño escrito en [docs/specs/](docs/specs/) (el agente, la mejora de datos, el umbral de batir, las salidas y la calibración, el encaje táctico) y después un plan de tareas.
2. **Primero los contratos, después trabajo en paralelo.** El modelo Spec, el esquema SQLite y las firmas de las herramientas (todas reciben `as_of`) se escribieron uno a uno. Después, agentes en paralelo tuvieron cada uno sus propios archivos, así que dos nunca editaron el mismo código. Yo ejecuté la batería completa de tests e hice cada commit, cada uno con What, Why, Verified y Limits.
3. **La fuga de datos como regla, no como deseo.** [.claude/rules/data-leakage.md](.claude/rules/data-leakage.md) fija la disciplina de fecha de corte y [test_leaks.py](tests/data/test_leaks.py) la comprueba, porque una sola fila del futuro en el entrenamiento invalidaría el backtest.
4. **Tests primero, sin llamadas a la API.** 2.395 tests pasan sin claves, en unos 12 minutos (`uv run pytest -q`, ejecución del 2026-11-30).
5. **Cifras sacadas de informes.** Cada cifra de este README nombra el informe generado del que sale; agentes revisores leyeron los cambios grandes antes del commit.

Lo que no funcionó también está escrito: [Qué falló](docs/details.md#what-failed).

## Enlaces

- Documento técnico completo: [docs/details.md](docs/details.md)
- Informes: [reports/](reports/)
- Especificación de diseño: [docs/specs/2026-11-24-transfer-decision-agent-design.md](docs/specs/2026-11-24-transfer-decision-agent-design.md)

El documento técnico completo (docs/details.md) y los informes están en inglés.
