# SDD-M3 — Yaw-to-Monitor Calibration (módulo M3 / calibration)

| Campo | Valor |
|---|---|
| Documento | SDD (Software Design Description) |
| Módulo | M3 / calibration |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-03-calibration.md` (v1.0, DRAFT) |
| Dependencias DONE | M1 (`PoseEstimator`, SDD-M1), M2 (`get_monitors()`, SDD-M2) |
| Consumido por | M4 (decision) |
| ADR relacionado | `docs/adr/ADR-M3-001-seams-de-calibracion-y-orden-de-computo.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción ni
> describe la implementación final de `src/calibration/calibrate.py`, únicamente
> su contrato, arquitectura, seams de prueba y decisiones. El artefacto de
> software lo produce el agente de implementación, no este SDD. Las firmas,
> nombres de claves y estructuras que aparecen son **contrato de diseño**.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el componente que, consumiendo el flujo de yaw de M1 (`PoseEstimator`) y
la topología de monitores de M2 (`get_monitors()`), produce un **mapa
yaw→monitor**: por cada monitor un ancla `yaw_mean`, y entre monitores adyacentes
una **frontera** angular con su **banda muerta** (`dead_band`). El mapa se
persiste en `config/calibration.json` y se recupera/valida con
`load_calibration()`. Trazado directo al SRS-03 §1 y §3.

El artefacto producido por M3 es **datos** (el JSON); M4 (decision) consume ese
mapa para clasificar hacia qué monitor mira el usuario. M3 **no** clasifica en
tiempo real, **no** da foco a ventanas (eso es M5), y **no** modifica la
topología de M2 (SRS-03 §5).

### 1.2 Requisitos funcionales cubiertos (trazabilidad a SRS-03 §4)

| ID | Requisito | Dónde se diseña |
|---|---|---|
| **M3-RF-001** | Por cada monitor (orden izq→der de M2), guiar al usuario a mirarlo y registrar yaw sobre ventana de muestras válidas (descartar `valid=False`). | §2 capa (a), §4.3 (prompt inyectable), §5.1 |
| **M3-RF-002** | Calcular `yaw_mean` por monitor (media; descartar outliers fuera de ±2σ). | §2 capa (b), §5.2 |
| **M3-RF-003** | Frontera = punto medio entre `yaw_mean` adyacentes; `dead_band` configurable (default 4.0°). | §2 capa (c), §5.3 |
| **M3-RF-004** | Validar monotonicidad (`yaw_mean` crece con `order`); si no, abortar con mensaje claro. | §2 capa (d), §5.5 |
| **M3-RF-005** | Persistir en `config/calibration.json`; `load_calibration()` lee y valida esquema. | §2 capa (e), §3, §5.6 |
| **M3-RF-006** | Soportar N=1: sin fronteras, todo yaw mapea al único monitor. | §3.4, §5.4 |

### 1.3 Criterios de aceptación cubiertos (trazabilidad a SRS-03 §6)
El diseño existe para que estos tests pasen **sin webcam ni multi-monitor
físico**, inyectando mocks de M1/M2 y controlando la interacción de usuario de
forma headless (ver §4):

| ID | Criterio | Mecanismo de diseño que lo habilita |
|---|---|---|
| **M3-AC-001** | Mock de `PoseEstimator` con yaw fijo por monitor (2 monitores): `anchors` y `boundary` correctos; frontera = punto medio. | Seam M1 (§4.1) + seam M2 (§4.2) + prompt/avance inyectable (§4.3) + cálculo §5.2/§5.3. |
| **M3-AC-002** | No-monotonicidad (derecho < izquierdo) → aborta con error. | Seams §4.1–§4.3 + validación de monotonicidad §5.5. |
| **M3-AC-003** | Muestras insuficientes (<K válidas) → error explícito, **no** escribe archivo. | Seam M1 que emite pocas válidas (§4.1) + guarda K §5.1, política "no escribir" §5.6. |
| **M3-AC-004** | Round-trip: `run_calibration()` escribe JSON y `load_calibration()` lo recupera con esquema válido. | Seams §4 + ruta de config parametrizable (§4.4) + validación de esquema §5.6. |
| **M3-AC-005** | N=1: sin `boundaries`, mapa válido. | Seam M2 con 1 monitor (§4.2) + manejo N=1 §5.4. |

> **Nota de trazabilidad (laguna detectada).** El encargo menciona un
> "**M3-AC-006**" asociado a N=1. El SRS-03 §6 **solo define M3-AC-001..005**; no
> existe M3-AC-006. Este SDD traza el caso N=1 a **M3-AC-005** (el único AC de N=1
> en el SRS) y a **M3-RF-006**. Se señala como cuestión abierta en §6 (G-7); no se
> inventa un AC-006.

### 1.4 Fuera de alcance (no diseñar aquí)
- Clasificación yaw→monitor en tiempo real (eso es M4; M3 solo produce el mapa).
- Dar/quitar foco a ventanas o moverlas (eso es M5; SRS-03 §5).
- Modificar o reordenar la topología de M2 (SRS-03 §5). M3 **lee** `get_monitors()`.
- Suavizado/filtrado del yaw de M1 (M3 consume `PoseSample` tal cual; descarta
  `valid=False`).
- Recalibración automática, UI gráfica, o feedback visual al usuario (el SRS solo
  pide "guiar a mirar cada monitor"; el medio de guía se abstrae, §4.3).
- El report `artifacts/reports/m3_check.json` (SRS-03 §7/§8): es artefacto de la
  fase de validación, no del componente; fuera del contrato de `calibrate.py`.

### 1.5 Restricciones de diseño (SRS-03 §2 y §5 — restricciones duras)
- Stack: Python 3.11, NumPy. Entorno conda `gazefocus` (`environment.yml` raíz,
  confirmado: `python=3.11`, `numpy`). M3 **no** introduce dependencias nuevas.
- Consume `PoseEstimator` (M1) y `get_monitors()` (M2); no reimplementa visión ni
  enumeración de monitores.
- Persistencia: **JSON** en `config/calibration.json` (única escritura a disco de
  M3).
- No dar foco a ventanas; no modificar la topología de M2.
- Fallar de forma **explícita** ante datos insuficientes (<K muestras válidas por
  monitor; K default 30) y ante no-monotonicidad.

### 1.6 Convención de imports (fijada por el proyecto)
Los módulos se importan por **nombre de paquete** con `src/` en el `pythonpath`
(vía `pyproject.toml` para tests; en producción el orquestador **M6** añade `src/`
a `sys.path`). En consecuencia, `src/calibration/calibrate.py` usa **imports
absolutos** de los módulos hermanos:

```python
from vision.pose_estimator import PoseEstimator   # M1 (SDD-M1)
from monitors.topology import get_monitors         # M2 (SDD-M2)
```

> No se usan imports relativos (`from ..vision import ...`) ni manipulación de
> `sys.path` dentro de `calibrate.py`. El módulo asume que `src/` ya está en el
> path (responsabilidad del entorno de test y de M6). Este es el mismo contrato de
> import que el resto del proyecto.

---

## 2. Vista de componentes

`src/calibration/calibrate.py` expone **dos funciones públicas** (SRS-03 §3):

```
run_calibration()  -> dict     # ejecuta la calibración, persiste y devuelve el mapa
load_calibration() -> dict     # lee config/calibration.json y valida esquema
```

`run_calibration()` se descompone en **cinco capas** con responsabilidades
disjuntas. La frontera de cada dependencia externa (M1, M2, interacción de
usuario, ruta de disco) es exactamente un **seam inyectable** (§4).

```
                      run_calibration() -> dict
                                │
   ┌────────────────────────────┼─────────────────────────────────────────┐
   │   get_monitors() (M2, seam §4.2) ──► list[Monitor] ordenada izq→der   │
   │                                │                                        │
   │   ┌────────────────────────────┴──────────────────────────────────┐    │
   │   │ (a) Recolección de muestras por monitor                       │    │
   │   │     - prompt "mira al monitor k" (seam §4.3, headless en test)│    │
   │   │     - consume PoseEstimator (M1, seam §4.1); descarta valid=False│ │
   │   │     - acumula yaws válidos hasta K (guarda); si <K → error    │    │
   │   │        │ por monitor: list[float] de yaws válidos             │    │
   │   │        ▼                                                       │    │
   │   │ (b) Cálculo de yaw_mean por monitor (lógica pura)             │    │
   │   │     - descartar outliers fuera de ±2σ, luego media           │    │
   │   │        │ por monitor: yaw_mean: float                         │    │
   │   │        ▼                                                       │    │
   │   │ (c) Cálculo de fronteras + dead_band (lógica pura)            │    │
   │   │     - boundary.yaw = (yaw_mean[i] + yaw_mean[i+1]) / 2        │    │
   │   │     - dead_band = parámetro (default 4.0)                     │    │
   │   │        │ list[boundary]                                       │    │
   │   │        ▼                                                       │    │
   │   │ (d) Validación de monotonicidad (lógica pura)                │    │
   │   │     - yaw_mean estrictamente creciente con order             │    │
   │   │     - si no → aborta con error claro (NO persiste)           │    │
   │   │        │ mapa en memoria (dict)                              │    │
   │   │        ▼                                                       │    │
   │   │ (e) Persistencia JSON (frontera de disco, ruta seam §4.4)    │    │
   │   │     - escribe config/calibration.json                        │    │
   │   └────────────────────────────────────────────────────────────────┘    │
   │                                                                          │
   │   load_calibration(): lee la ruta (seam §4.4) + valida esquema (e')      │
   └──────────────────────────────────────────────────────────────────────────┘
```

Las capas **(b), (c), (d)** son **lógica pura** (sin I/O, sin M1/M2, sin disco):
entran `list[float]` / `list[yaw_mean]`, salen estructuras de datos. Esto las hace
directamente testeables de forma determinista, igual que la Capa B de M2.

### 2.1 (a) Recolección de muestras por monitor — M3-RF-001
- **Responsabilidad:** por cada monitor en orden izq→der (campo `order` de M2),
  (1) **señalar al usuario** que mire ese monitor mediante el seam de prompt
  (§4.3), (2) consumir `PoseEstimator.read()` repetidamente, (3) **descartar**
  todo `PoseSample` con `valid is False`, (4) acumular los `yaw_deg` válidos en una
  ventana hasta reunir **K** muestras válidas (guarda, default 30, §5.1).
- Si para algún monitor **no** se alcanzan K muestras válidas dentro de la ventana
  (§5.1 define el límite), se aborta con **error explícito** y **no** se escribe el
  archivo (M3-AC-003, §5.6).
- Es la **única** capa que toca `PoseEstimator` (M1) y la interacción de usuario.
  Ambos viven detrás de seams (§4.1, §4.3), por lo que en test no hay webcam ni
  interacción humana real.
- M3 **no** arranca la cámara real en test: el ciclo de vida de `PoseEstimator`
  (`start()/read()/stop()`) opera sobre el objeto inyectado (mock) en pruebas y
  sobre el real en producción (§4.1).

### 2.2 (b) Cálculo de `yaw_mean` por monitor — M3-RF-002
- **Responsabilidad:** dado el `list[float]` de yaws válidos de un monitor,
  calcular `yaw_mean` (lógica pura con NumPy):
  1. Calcular media y desviación estándar σ del conjunto.
  2. **Descartar outliers** fuera de `[media − 2σ, media + 2σ]`.
  3. Calcular la **media** del conjunto restante → `yaw_mean: float`.
- El **orden** (outliers primero, media después) es una decisión de diseño
  significativa (§5.2, ADR-M3-001 D3): se descarta y **luego** se promedia, una
  sola pasada de descarte.
- Pura y sin estado: entra `list[float]`, sale `float`. Directamente testeable.

### 2.3 (c) Cálculo de fronteras y `dead_band` — M3-RF-003
- **Responsabilidad:** dada la lista de `yaw_mean` ordenada por `order`, producir
  una frontera entre cada par adyacente `(i, i+1)`:
  - `boundary.yaw = (yaw_mean[i] + yaw_mean[i+1]) / 2` (**punto medio**).
  - `boundary.between = [i, j]` donde `i, j` son los `order` de los monitores
    adyacentes (`j = i + 1`).
  - `boundary.dead_band = dead_band` (parámetro, default **4.0**, §5.3).
- Para **N** monitores produce **N−1** fronteras. Para **N=1** produce **0**
  (lista vacía, §5.4). Pura y sin estado.

### 2.4 (d) Validación de monotonicidad — M3-RF-004
- **Responsabilidad:** verificar que `yaw_mean` es **estrictamente creciente** con
  `order` (`yaw_mean[i] < yaw_mean[i+1]` para todo `i`). Si la secuencia no es
  creciente (p.ej. el monitor derecho tiene yaw menor que el izquierdo), **aborta**
  con un error claro que nombre los monitores/órdenes implicados y la causa
  probable (setup físico/cámara inconsistente) — §5.5.
- Se ejecuta **antes** de persistir; si falla, **no** se escribe el archivo
  (consistencia con M3-AC-003 y M3-AC-002). Pura y sin estado.
- Para N=1 la validación es trivialmente satisfecha (un solo elemento, §5.4).

### 2.5 (e) Persistencia y (e') carga JSON — M3-RF-005
- **(e) Persistencia (en `run_calibration`):** serializa el mapa en memoria al
  esquema de §3 y lo escribe en la ruta de config (seam §4.4, default
  `config/calibration.json`). Crea el directorio padre si no existe. Escribe
  `created_at` en formato ISO-8601 (§5.7). Es la **única** frontera de escritura a
  disco de M3.
- **(e') Carga (`load_calibration`):** lee el JSON de la misma ruta (seam §4.4),
  **valida el esquema** (claves, tipos, invariantes de §3.5) y devuelve el `dict`.
  Si el archivo no existe o el esquema es inválido, lanza un error explícito (§5.6).
  Es la **única** frontera de lectura de disco de M3.

### 2.6 Orquestación — `run_calibration()`
En cada invocación: (1) llama `get_monitors()` a través del seam (§4.2) para la
topología vigente; (2) ejecuta (a)→(b)→(c)→(d) en orden; (3) si todo valida,
ejecuta (e) y **devuelve** el mapa (`dict`) que también persistió. Si cualquier
etapa falla (datos insuficientes, no-monotonicidad), aborta con error **sin
escribir** el archivo. `run_calibration()` y `load_calibration()` devuelven el
**mismo esquema** de `dict` (§3), de modo que el round-trip (M3-AC-004) es una
igualdad estructural.

---

## 3. Contrato de E/S exacto

### 3.1 Artefacto persistido: `config/calibration.json`
Forma exacta (SRS-03 §3), con dos anclas y una frontera de ejemplo:

```json
{
  "created_at": "2026-06-23T10:15:30+00:00",
  "anchors": [
    {"order": 0, "yaw_mean": -25.0},
    {"order": 1, "yaw_mean": 20.0}
  ],
  "boundaries": [
    {"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}
  ]
}
```

### 3.2 Esquema y tipos
```python
Calibration = {
    "created_at": str,            # ISO-8601 (§5.7)
    "anchors":    list[Anchor],   # uno por monitor, ordenado por 'order' ascendente
    "boundaries": list[Boundary], # N-1 elementos (vacía si N==1)
}

Anchor = {
    "order":    int,              # = Monitor.order de M2 (izq→der, base 0)
    "yaw_mean": float,            # grados; media tras descartar outliers ±2σ
}

Boundary = {
    "between":   [int, int],      # [order_i, order_j] con j == i+1 (lista JSON de 2 ints)
    "yaw":       float,           # punto medio (yaw_mean[i] + yaw_mean[j]) / 2
    "dead_band": float,           # default 4.0
}
```

- Todos los `float` son `float` de Python nativos (no `numpy.float64`): el
  implementador debe castear el resultado de NumPy a `float()` para que la
  serialización JSON y la validación de tipos del round-trip (M3-AC-004) funcionen.
- `order` e ints de `between` son `int` de Python nativos.
- `between` se serializa como **lista JSON de 2 enteros** `[i, j]` (JSON no tiene
  tuplas). En memoria, tras `load_calibration()`, vuelve como `list` (no `tuple`).
  El contrato fija `list`; los consumidores (M4) no deben asumir `tuple`. (Mismo
  cuidado que SDD-M2 §6.7 con `rect`.)

### 3.3 Firmas (contrato de diseño)
SRS-03 §3 fija las firmas públicas como `run_calibration() -> dict` y
`load_calibration() -> dict` (sin parámetros). Para habilitar los tests sin
hardware/multi-monitor y el round-trip parametrizable (SRS-03 §6), este SDD añade
**parámetros opcionales aditivos con default de producción** que preservan el
contrato público (decisión en ADR-M3-001 D1; contradicción C-1 en §6):

```python
def run_calibration(
    pose_estimator=None,          # M1; None -> PoseEstimator() (seam §4.1)
    get_monitors_fn=get_monitors, # M2; default = la real (seam §4.2)
    prompt=None,                  # interacción usuario; None -> prompt real (seam §4.3)
    config_path=DEFAULT_CONFIG_PATH,   # ruta JSON (seam §4.4)
    samples_per_monitor=30,       # K mínimo de muestras válidas (§5.1)
    dead_band=4.0,                # §5.3
    # parámetros de ventana/timeout de recolección: ver §5.1
) -> dict: ...

def load_calibration(
    config_path=DEFAULT_CONFIG_PATH,   # ruta JSON (seam §4.4)
) -> dict: ...
```

- Todos los parámetros tienen **default que reproduce el comportamiento de
  producción**: un consumidor que llame `run_calibration()` / `load_calibration()`
  sin argumentos obtiene el comportamiento contractual del SRS. Los parámetros son
  los **puntos de inyección** de los tests (§4).
- `DEFAULT_CONFIG_PATH` es una constante del módulo apuntando a
  `config/calibration.json` (resuelta de forma robusta, §4.4).
- `run_calibration()` **devuelve el mismo dict** que persistió (esquema §3.2).

### 3.4 N=1 (M3-RF-006 / M3-AC-005)
Con un solo monitor:
```json
{
  "created_at": "...",
  "anchors": [{"order": 0, "yaw_mean": 3.7}],
  "boundaries": []
}
```
- `anchors` tiene **1** elemento; `boundaries` es la **lista vacía** `[]` (no se
  omite la clave; siempre presente, §5.4).
- La semántica "todo yaw mapea al único monitor" es una regla del **consumidor
  M4** (sin fronteras, no hay nada que clasificar). M3 solo garantiza el artefacto
  válido (anclas=1, fronteras=0). Ver §6 (G-7) sobre el solapamiento del enunciado
  con M4.

### 3.5 Invariantes (post-condiciones del mapa válido)
Para todo mapa que `run_calibration()` persiste o `load_calibration()` acepta:
1. `len(anchors) == N >= 1`.
2. `anchors` ordenada por `order` ascendente; el conjunto de `order` es exactamente
   `{0..N-1}` (sin huecos ni duplicados; alineado con M2, SDD-M2 §3.3).
3. `len(boundaries) == max(N - 1, 0)`.
4. Para cada `boundaries[k]`: `between == [k, k+1]`,
   `yaw == (anchors[k].yaw_mean + anchors[k+1].yaw_mean)/2` (salvo redondeo
   documentado, §5.7), `dead_band` es `float`.
5. Monotonicidad: `anchors[i].yaw_mean < anchors[i+1].yaw_mean` para todo `i`
   (M3-RF-004).
6. Tipos exactamente como §3.2 (verificado por el round-trip M3-AC-004).

> `load_calibration()` valida (1)–(3) y (6) como mínimo (esquema estructural);
> (4)–(5) son invariantes que `run_calibration()` garantiza al construir. Qué
> subconjunto re-valida `load_calibration()` se fija en §5.6.

---

## 4. Seams inyectables para test SIN hardware ni multi-monitor

Objetivo (regla dura del encargo y SRS-03 §6, nota): los tests M3-AC-001..005
deben correr **sin webcam y sin multi-monitor físico**, y **sin interacción humana
real** (headless, determinista). Para ello, las cuatro fronteras de M3 viven
detrás de seams inyectables: M1, M2, la interacción de usuario y la ruta de disco.

### 4.1 Seam M1: `pose_estimator` (frontera de la webcam/visión)
- **Frontera:** el objeto `PoseEstimator` de M1. M3 lo consume solo vía
  `start()/read()/stop()` y el contrato `PoseSample` (`{yaw_deg, ts, valid}`,
  SDD-M1 §3.1).
- **Inyección:** parámetro `pose_estimator=None` en `run_calibration()`. Si es
  `None`, M3 construye `PoseEstimator()` (producción). Si se pasa, se usa tal cual.
- **Mock de test (`FakePoseEstimator`):** objeto que implementa
  `start()/read()/stop()` y cuyo `read()` **emite una secuencia de yaw fija por
  monitor**. Como `read()` de M1 es no bloqueante y devuelve "el último sample"
  (SDD-M1 §3.4), el mock devuelve el siguiente `PoseSample` programado en cada
  llamada (o repite el último de la secuencia del monitor actual).
  - Para emitir distinto yaw por monitor, el mock se coordina con el **avance de
    prompt** (§4.3): el seam de prompt notifica al mock qué monitor está activo, o
    el mock expone un método (`set_active_monitor(k)`) que el callback de prompt
    invoca. La estrategia concreta se fija en ADR-M3-001 D2; el SDD exige que el
    mock pueda **mapear monitor→secuencia de yaw** de forma determinista.
  - El mock puede emitir muestras con `valid=False` intercaladas para verificar el
    descarte (M3-RF-001) y para forzar el caso de **insuficientes** (M3-AC-003):
    una secuencia con <K válidas para un monitor.

### 4.2 Seam M2: `get_monitors_fn` (frontera de la topología)
- **Frontera:** la función `get_monitors()` de M2, que devuelve `list[Monitor]`
  con `{id, rect, is_primary, order}` (SDD-M2 §3.1).
- **Inyección:** parámetro `get_monitors_fn=get_monitors` en `run_calibration()`,
  con default = la función real de M2 (patrón idéntico a SDD-M2 §4.1 `_enumerator`).
- **Mock de test:** una función (o `lambda`) que devuelve una `list[Monitor]` en
  memoria de **N** monitores con `order` 0..N-1. M3 solo usa de cada `Monitor` su
  campo **`order`** (y la cardinalidad N); no necesita `rect` real (ver §5.8 / G-3).
  - **M3-AC-001 (2 monitores):** `[{order:0,...},{order:1,...}]`.
  - **M3-AC-005 (N=1):** `[{order:0,...}]`.
- M3 **no** mockea pywin32: reusa el seam ya provisto por M2. Esto mantiene a M3
  desacoplado del SO.

### 4.3 Seam de interacción de usuario: `prompt` (control headless del "mira al monitor k")
Este es el seam **arquitectónicamente significativo** de M3 (ADR-M3-001 D2): es lo
que convierte la interacción humana ("mira a cada monitor a indicación", SRS-03 §3)
en algo **headless y determinista** para los tests.

- **Frontera:** la acción de (1) **indicar** al usuario que mire al monitor `k` y
  (2) **esperar/avanzar** hasta que esté listo para recolectar. Se modela como un
  **callback inyectable**:
  ```python
  prompt(monitor_order: int, monitor: Monitor) -> None
  ```
  M3 llama `prompt(k, monitor_k)` **antes** de recolectar las muestras del monitor
  `k`. La recolección (capa (a)) procede tras el retorno del callback.
- **Producción (`prompt=None`):** M3 usa un prompt por defecto (p.ej. mensaje por
  consola "Mira al monitor k y pulsa Enter", o el medio que M6 decida). El SRS no
  fija el medio de guía (laguna G-4); el default es mínimo y reemplazable.
- **Test (headless):** se inyecta un `prompt` que **no** interactúa con un humano:
  - **No-op determinista:** `lambda k, m: None` (avanza inmediatamente). Suficiente
    para M3-AC-001/002/004/005 si el mock de M1 ya conoce el monitor activo por su
    secuencia indexada.
  - **Coordinador con el mock de M1:** el `prompt` de test invoca
    `fake_pose.set_active_monitor(k)` para que el `FakePoseEstimator` empiece a
    emitir la secuencia de yaw de ese monitor. Así el binomio (prompt, mock M1)
    reproduce de forma determinista "el usuario miró al monitor k y se leyó su yaw".
- **Por qué un callback y no un `input()` directo:** un `input()` embebido haría la
  recolección **no testeable headless** (bloquearía esperando teclado) y acoplaría
  M3 a un medio concreto de UI. El callback inyectable mantiene M3 agnóstico del
  medio y 100% determinista en test. Decisión y alternativas en ADR-M3-001 D2.

### 4.4 Seam de ruta de disco: `config_path` (round-trip sin tocar el config real)
- **Frontera:** la ruta del archivo JSON. Parámetro `config_path=DEFAULT_CONFIG_PATH`
  en **ambas** funciones (`run_calibration` y `load_calibration`).
- **Producción:** `DEFAULT_CONFIG_PATH` resuelve a `config/calibration.json` de
  forma robusta respecto a la raíz del proyecto (no relativa al cwd volátil; p.ej.
  anclada a la raíz del repo/paquete). El implementador documenta el anclaje exacto.
- **Test (M3-AC-004 round-trip):** se pasa una **ruta temporal** (`tmp_path` de
  pytest, p.ej. `tmp_path / "calibration.json"`) a `run_calibration()` y la **misma
  ruta** a `load_calibration()`. Así el round-trip **no toca** `config/calibration.json`
  real ni el estado del usuario. Decisión en ADR-M3-001 D4.
- Pasar la ruta como parámetro (en vez de constante global o variable de entorno)
  evita estado global oculto y permite que cada test tenga su propio archivo aislado
  (mismo principio anti-estado-global que ADR-M1-001 B3 y ADR-M2-001 A4).

### 4.5 Mapa AC → seam (qué seam habilita cada criterio)

| Test (SRS-03 §6) | Seams usados | Cómo se hace headless/determinista |
|---|---|---|
| **M3-AC-001** (2 monitores, frontera) | M1 mock (yaw fijo por monitor) + M2 mock (2) + `prompt` no-op/coordinador + `config_path=tmp` | El mock M1 emite K yaws fijos por monitor; `prompt` avanza; se verifica `anchors` y `boundary=punto medio`. |
| **M3-AC-002** (no-monotónico) | M1 mock (yaw der < izq) + M2 mock (2) + `prompt` + `config_path=tmp` | Mock emite yaws que violan monotonicidad → §5.5 aborta; se verifica el tipo/mensaje de error y que **no** se escribió archivo. |
| **M3-AC-003** (insuficientes) | M1 mock (<K válidas para un monitor) + M2 mock + `prompt` + `config_path=tmp` | Mock agota su secuencia/ventana con <K válidas → §5.1 aborta; se verifica error explícito y **archivo ausente**. |
| **M3-AC-004** (round-trip) | seams completos + `config_path=tmp_path` (misma ruta para run y load) | `run_calibration()` escribe en tmp; `load_calibration()` lo lee; se compara esquema/igualdad estructural. No toca el config real. |
| **M3-AC-005** (N=1) | M1 mock (1 secuencia) + M2 mock (1 monitor) + `prompt` + `config_path=tmp` | `anchors` len 1, `boundaries == []`; mapa válido. |

> Resultado: M3-AC-001..005 corren con cero webcams, un solo (o ningún) monitor
> físico y sin interacción humana, porque las cuatro fronteras (M1, M2, prompt,
> disco) están detrás de seams inyectables con default de producción.

---

## 5. Decisiones de diseño

### 5.1 Ventana de muestras y K mínimo por monitor — M3-RF-001, M3-AC-003
- **K (`samples_per_monitor`)**: número **mínimo de muestras VÁLIDAS** (`valid is
  True`) requeridas por monitor. **Default 30** (SRS-03 §5). Parámetro de
  `run_calibration()`.
- **Política de recolección:** M3 lee `PoseEstimator.read()` y acumula solo los
  `yaw_deg` de samples con `valid is True`, descartando `valid is False`
  (M3-RF-001). La recolección de un monitor termina cuando se reúnen K muestras
  válidas.
- **Límite de la ventana (terminación ante datos pobres):** se necesita un tope
  para no esperar indefinidamente si M1 nunca produce K válidas (cara no detectada,
  cámara degradada). El SRS **no especifica** este tope (laguna G-1). Diseño
  propuesto (parametrizable, documentado): un **límite de intentos/tiempo** de
  recolección por monitor (p.ej. `max_reads` o `timeout_s`). Si se alcanza el
  límite con `<K` válidas → **abortar con error explícito** y **no escribir**
  archivo (M3-AC-003).
  - En **test**, el límite es determinista: el `FakePoseEstimator` emite una
    secuencia finita; si entrega `<K` válidas, M3 aborta sin colgarse (no se
    depende de tiempo de reloj para el test de insuficientes; se usa un tope por
    número de lecturas). El implementador elige `max_reads` (recomendado, evita
    flakiness de reloj) y lo documenta. Ver G-1.
- **Descarte de `valid=False`:** no cuenta para K y no entra en el cálculo de
  `yaw_mean`. Coherente con SDD-M1 §3.3 (frescura por `valid`).
- **Fallo → no archivo:** si **cualquier** monitor no alcanza K, se aborta **antes**
  de la capa (e); el archivo de config no se crea ni se modifica (M3-AC-003).

### 5.2 Descarte de outliers ±2σ y luego media — M3-RF-002
- Sobre el `list[float]` de K (o más) yaws válidos de un monitor:
  1. `mu = mean(yaws)`, `sigma = std(yaws)` (NumPy; `std` poblacional por defecto,
     el implementador documenta `ddof`).
  2. Conservar solo los `y` con `mu - 2*sigma <= y <= mu + 2*sigma` (descartar
     outliers fuera de ±2σ).
  3. `yaw_mean = mean(conjunto_filtrado)` → castear a `float`.
- **Orden = outliers primero, media después** (decisión, ADR-M3-001 D3): se calcula
  σ una vez sobre el conjunto bruto, se descarta, y se promedia el resto. **Una
  sola pasada** de descarte (no iterativo). Justificación y alternativas (iterar
  hasta convergencia, sin descarte, mediana) en ADR-M3-001 D3.
- **Caso degenerado σ=0** (todas las muestras iguales, típico de mocks como
  M3-AC-001): el intervalo ±2σ tiene anchura 0 pero **todas** las muestras lo
  cumplen (`y == mu`), así que ninguna se descarta y `yaw_mean == mu`. El diseño
  debe usar `<=`/`>=` (no estricto) para que σ=0 no vacíe el conjunto. (Importante
  para que el mock de yaw fijo de M3-AC-001 dé exactamente el valor esperado.)
- **Si el descarte vaciara el conjunto** (no debería con σ=0 por el punto
  anterior): es un estado degenerado; el diseño cae de vuelta a la media bruta o
  aborta — laguna G-2; se documenta la elección.

### 5.3 Cálculo de frontera = punto medio; `dead_band` configurable — M3-RF-003
- `boundary.yaw = (yaw_mean[i] + yaw_mean[i+1]) / 2` (media aritmética de las dos
  anclas adyacentes; literal del SRS).
- `dead_band`: parámetro de `run_calibration()`, **default 4.0** (SRS-03 §3/§5).
  Se copia tal cual a cada `boundary.dead_band`. M3 **no** interpreta la semántica
  de la banda muerta (¿anchura total?, ¿semi-anchura a cada lado de `yaw`?): eso es
  competencia de M4. El SRS no define la semántica (laguna G-5); M3 solo la
  **persiste** como dato. Se señala en §6.

### 5.4 Manejo N=1 — M3-RF-006, M3-AC-005
- Con `len(monitors) == 1`: `anchors` = 1 ancla; capa (c) produce **0** fronteras;
  capa (d) (monotonicidad) es trivial (un solo punto). El mapa persistido tiene
  `"boundaries": []` (clave presente, lista vacía, §3.4).
- "Todo yaw mapea al único monitor" es regla del consumidor **M4**; M3 no añade
  campo extra para expresarlo (el SRS no lo pide). Ver G-7.
- N=0 (lista de monitores vacía) es un estado que M2 declara imposible en sesión
  interactiva (SDD-M2 §3.2/§6.4). M3 no lo espera; si ocurriera, debería abortar
  con error (sin anclas no hay mapa). El SRS no lo especifica → laguna G-6.

### 5.5 Validación de monotonicidad y mensaje de error — M3-RF-004, M3-AC-002
- Se exige **estrictamente creciente**: `yaw_mean[i] < yaw_mean[i+1]` para todo
  `i` (izq→der ⇒ yaw creciente, por la convención de signo de M1: negativo=izq,
  positivo=der, SDD-M1 §3.2). Igualdad (`==`) se trata como fallo (dos monitores
  con el mismo yaw_mean ⇒ frontera ambigua / setup degenerado).
- **Si falla:** lanzar un error explícito (excepción dedicada del módulo, p.ej.
  `CalibrationError`, o `ValueError` con mensaje claro — el implementador fija el
  tipo y lo documenta; ver G-8) cuyo mensaje **nombre** el par de `order`
  implicados y sus `yaw_mean`, e indique la causa probable ("yaw no crece con el
  orden izq→der; revise la disposición física de monitores o la orientación de la
  cámara"). **No** se escribe el archivo.
- **Estrictamente creciente vs. no decreciente** es una decisión: el SRS dice
  "deben crecer con `order`"; se interpreta como **estricto** porque un empate
  genera una frontera = punto medio = ambos yaw_mean (degenerada). Se documenta como
  interpretación (G-8) por si el dueño del SRS prefiere `<=`.

### 5.6 Validación de esquema en `load_calibration()` y política de "no escribir" — M3-RF-005
- **`load_calibration(config_path)`:**
  - Si el archivo **no existe** → error explícito (p.ej. `FileNotFoundError` o
    `CalibrationError`, documentado).
  - Si el JSON no parsea o le faltan claves/tipos → error de **esquema** explícito.
  - Validación mínima (§3.5): presencia y tipo de `created_at:str`, `anchors:list`
    (cada uno con `order:int`, `yaw_mean: número`), `boundaries:list` (cada uno con
    `between:[int,int]`, `yaw:número`, `dead_band:número`); cardinalidades (2),(3);
    tipos (6). El alcance exacto de la re-validación de invariantes (4)/(5) lo fija
    el implementador, **como mínimo** la validación estructural de §3.2/§3.5.
  - Devuelve el `dict` (esquema §3.2). Nota de round-trip: tras cargar, `between`
    es `list` y los números son `float`/`int` de Python (JSON ya los entrega así);
    no hay `numpy.*` en disco.
- **Política "no escribir ante fallo" (M3-AC-003):** la escritura (capa (e)) es la
  **última** acción y solo se ejecuta si (a)–(d) tuvieron éxito. Cualquier abort
  previo (insuficientes, no-monotónico) deja el sistema **sin crear/modificar** el
  archivo. La escritura debe ser, idealmente, **atómica** (escribir a temporal +
  `os.replace`) para no dejar un JSON corrupto si el proceso muere a mitad — mejora
  recomendada, no exigida por el SRS.

### 5.7 Formato de `created_at` (ISO-8601) y determinismo del round-trip
- `created_at` se escribe en **ISO-8601**. El SRS no fija zona horaria ni
  precisión (laguna G-9). Diseño: usar **UTC con offset explícito** (p.ej.
  `datetime.now(timezone.utc).isoformat()` → `"...+00:00"`) para evitar ambigüedad
  de zona y que el campo sea no-ambiguo para M4/diagnóstico.
- **Impacto en round-trip (M3-AC-004):** `created_at` es **no determinista** (cambia
  por ejecución). El test de round-trip debe comparar el resto del mapa (`anchors`,
  `boundaries`) y validar que `created_at` es un ISO-8601 **parseable**, no su valor
  exacto. Se señala para que el implementador del test no compare `created_at` por
  igualdad. (Alternativa testable: inyectar un reloj — no se exige; basta con no
  comparar el valor exacto.)
- **Redondeo de `yaw`/`yaw_mean`:** el SRS no pide redondeo. Diseño: **no** redondear
  (persistir el `float` completo) para mantener la invariante (4) exacta en
  round-trip. Si se desea legibilidad, cualquier redondeo debe aplicarse de forma
  consistente en (b)/(c) **antes** de validar (4), no solo al serializar; se
  documenta. Default recomendado: sin redondeo.

### 5.8 Qué campos de `Monitor` usa M3
- M3 usa de cada `Monitor` **solo** `order` (para iterar izq→der y etiquetar
  anclas/fronteras) y la **cardinalidad** N de la lista. No usa `rect`, `id` ni
  `is_primary` para el cómputo del mapa. Esto simplifica el mock de M2 (§4.2) y
  desacopla M3 de detalles de geometría de pantalla. (Si M4 necesitara correlacionar
  `order`↔`id`/`rect`, lo hace consultando M2, no el JSON de M3.) Ver G-3.

---

## 6. Riesgos / cuestiones abiertas

> Conforme a las reglas duras del encargo: las lagunas/contradicciones del SRS
> **no se resuelven inventando requisitos**; se documentan aquí y se señalan al
> orquestador. Donde el diseño decide para poder avanzar, se marca **[decisión de
> diseño, no requisito]** y se traza al ADR.

### Contradicciones del SRS

- **C-1 (contradicción — seams de inyección no contractualizados).** SRS-03 §3 fija
  las firmas como `run_calibration() -> dict` y `load_calibration() -> dict`
  **sin parámetros**, pero §6 exige tests que **inyectan** mocks de M1/M2,
  **parametrizan la ruta** del JSON (round-trip sin tocar el config real) y
  **controlan la interacción de usuario** de forma headless. No existe en el
  contrato ningún punto de inyección. *Resolución de diseño (no inventa requisito;
  extiende las firmas de forma aditiva con defaults de producción):* parámetros
  opcionales `pose_estimator`, `get_monitors_fn`, `prompt`, `config_path`,
  `samples_per_monitor`, `dead_band` (§3.3, §4; ADR-M3-001 D1). **Señalado al
  orquestador:** si se exige mantener las firmas estrictamente sin parámetros, hay
  que decidir un mecanismo alternativo (monkeypatch de `PoseEstimator`,
  `get_monitors`, `input()` y de la ruta). Es el mismo patrón ya aceptado en
  ADR-M1-001 (D2) y ADR-M2-001 (D1) para sus seams; se recomienda la coherencia.

### Lagunas del SRS (requieren decisión del dueño del requisito)

- **G-1 (laguna — tamaño/terminación de la ventana de recolección).** §4 dice
  "ventana de muestras válidas" pero **no define** su tamaño, duración, ni el tope
  para terminar cuando M1 no produce K válidas (cara no detectada). Sin tope, la
  recolección podría colgarse. *[decisión de diseño]:* tope por número de lecturas
  (`max_reads`) y/o `timeout_s`, abortando con error si `<K` válidas (§5.1). **Se
  pide:** confirmar el criterio de terminación y sus valores por defecto.

- **G-2 (laguna — conjunto vacío tras descartar outliers).** No definido qué hacer
  si el descarte ±2σ dejara 0 muestras (no ocurre con σ=0 por el uso de `<=`/`>=`,
  pero sí teóricamente con distribuciones patológicas). *[decisión de diseño]:*
  caer a media bruta o abortar; se documenta. **Se pide:** preferencia.

- **G-3 (laguna — vínculo `order`↔monitor y campos usados).** §4 dice "orden izq→der
  de M2". El diseño usa el campo `Monitor.order` de M2 (SDD-M2) directamente como
  `order` de las anclas. El SRS no afirma explícitamente que el `order` del JSON sea
  el `order` de M2 (aunque es la lectura natural). *[decisión de diseño]:*
  `anchor.order == Monitor.order`. **Se pide:** confirmar el contrato de
  correlación `order` entre M2, M3 y M4.

- **G-4 (laguna — medio de la "guía al usuario").** §3/§4 piden "guiar al usuario a
  mirar cada monitor" pero **no fijan el medio** (consola, overlay, voz). El diseño
  lo abstrae tras el seam `prompt` (§4.3) con un default mínimo; el medio real lo
  decide M6/orquestador. **Se pide:** definir el medio de guía para producción (no
  bloquea M3, sí su UX).

- **G-5 (laguna — semántica de `dead_band`).** El SRS fija `dead_band` como dato
  (default 4.0) pero **no define** su significado operativo (¿anchura total de la
  banda?, ¿semi-anchura a cada lado de `yaw`?, ¿en qué unidades exactas se aplica en
  M4?). M3 solo lo **persiste**; M4 lo interpreta. **Se pide:** especificar la
  semántica para alinear M3↔M4 (afecta a M4, no al cómputo de M3).

- **G-6 (laguna — N=0).** El SRS exige N≥1 (M3-RF-006 cubre N=1) pero no define
  N=0. M2 lo declara imposible en sesión interactiva (SDD-M2 §6.4). *[decisión de
  diseño]:* abortar con error (sin anclas no hay mapa). **Se pide:** confirmar.

- **G-7 (laguna/solapamiento de responsabilidad — "todo yaw mapea al único monitor"
  y M3-AC-006 inexistente).** (a) La frase de M3-RF-006 ("todo yaw mapea al único
  monitor") describe comportamiento del **clasificador M4**, no del artefacto de M3;
  M3 solo emite `anchors:1, boundaries:[]`. (b) El enunciado del encargo cita un
  "**M3-AC-006**" que **no existe** en SRS-03 §6 (solo hay AC-001..005). Este SDD
  traza N=1 a **M3-AC-005**. **Se pide:** (i) confirmar que la verificación de "todo
  yaw→único monitor" es responsabilidad de M4 (test de M4) y no de M3; (ii) aclarar
  el origen de "M3-AC-006" (¿error de numeración?, ¿AC nuevo a añadir al SRS?).

- **G-8 (laguna — tipo de error y monotonicidad estricta vs. no estricta).** El SRS
  pide "abortar con mensaje de error claro" (M3-RF-004) y "error explícito"
  (M3-AC-003) pero **no fija el tipo de excepción** ni si la monotonicidad es
  estricta (`<`) o no estricta (`<=`). *[decisión de diseño]:* excepción dedicada
  del módulo con mensaje descriptivo; monotonicidad **estricta** (empate = fallo,
  §5.5). **Se pide:** confirmar el tipo de error esperado por los tests y el
  criterio estricto/no estricto.

- **G-9 (laguna — formato exacto de `created_at` y determinismo).** "ISO-8601" sin
  zona ni precisión. *[decisión de diseño]:* UTC con offset (`+00:00`). Implica que
  el round-trip (M3-AC-004) **no** puede comparar `created_at` por igualdad (§5.7).
  **Se pide:** confirmar zona/precisión o aceptar el criterio "parseable, no
  igualdad".

### Riesgos técnicos (no son lagunas del SRS)

- **T-1 (coordinación mock-M1 ↔ prompt).** El mock de M1 debe emitir el yaw del
  monitor **activo**; esto exige una coordinación determinista con el seam `prompt`
  (§4.1/§4.3). Mitigación: el mock expone `set_active_monitor(k)` invocado por el
  `prompt` de test, o programa secuencias indexadas por orden de llamada. Decidido
  en ADR-M3-001 D2.

- **T-2 (no-determinismo de `created_at`).** Riesgo de test flaky si se compara el
  campo por igualdad. Mitigación: §5.7 (no comparar valor exacto).

- **T-3 (estado residual en disco entre tests).** Si un test usara la ruta real en
  vez de `tmp_path`, contaminaría `config/calibration.json` y haría tests
  dependientes del orden. Mitigación: ruta `tmp_path` por test (§4.4, ADR-M3-001 D4);
  **ningún** test escribe en la ruta real.

- **T-4 (escritura no atómica).** Si el proceso muere durante la escritura, el JSON
  podría quedar corrupto. Mitigación recomendada (no exigida): escritura atómica
  (temporal + `os.replace`) en capa (e) (§5.6).

- **T-5 (consistencia de tipos NumPy→JSON).** `numpy.float64`/`numpy.bool_` no
  serializan limpio ni cumplen el contrato de tipos del round-trip. Mitigación:
  castear a `float`/`int` de Python antes de serializar (§3.2). Mismo cuidado que
  SDD-M1 §3.1 con `numpy.bool_`.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Capa (a) recolección + descarte `valid=False` | M3-RF-001 | §2.1, §5.1 |
| Capa (b) `yaw_mean` con outliers ±2σ | M3-RF-002 | §2.2, §5.2 |
| Capa (c) frontera = punto medio + `dead_band` | M3-RF-003 | §2.3, §5.3 |
| Capa (d) validación de monotonicidad | M3-RF-004 | §2.4, §5.5 |
| Capa (e)/(e') persistencia y carga JSON | M3-RF-005 | §2.5, §3, §5.6 |
| Manejo N=1 (`boundaries: []`) | M3-RF-006 | §3.4, §5.4 |
| Seam M1 (`pose_estimator`) | M3-AC-001..005 | §4.1 |
| Seam M2 (`get_monitors_fn`) | M3-AC-001, M3-AC-005 | §4.2 |
| Seam interacción usuario (`prompt`, headless) | M3-AC-001..005 | §4.3, ADR-M3-001 D2 |
| Seam ruta de disco (`config_path`, `tmp_path`) | M3-AC-004 | §4.4, ADR-M3-001 D4 |
| K mínimo (default 30) + "no archivo" | M3-AC-003 | §5.1, §5.6 |
| Error de monotonicidad | M3-AC-002 | §5.5 |
| Round-trip esquema válido | M3-AC-004 | §3, §5.6, §5.7 |
