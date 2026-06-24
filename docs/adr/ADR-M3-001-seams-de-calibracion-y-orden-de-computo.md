# ADR-M3-001 — Seams de calibración (M1/M2/interacción/ruta), control headless de la interacción de usuario y orden outliers-then-mean

| Campo | Valor |
|---|---|
| Módulo | M3 / calibration |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-23 |
| Fuente de verdad | `spec/SRS-03-calibration.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M3.md` |
| Decide sobre | (D1) forma de los seams de inyección y firmas; (D2) mecanismo headless de la interacción de usuario ("mira al monitor k"); (D3) orden exacto del cómputo de `yaw_mean` (outliers-then-mean); (D4) parametrización de la ruta del JSON |

---

## 1. Contexto

El SRS-03 fija el contrato público como dos funciones **sin parámetros**:
`run_calibration() -> dict` y `load_calibration() -> dict` (§3). Al mismo tiempo,
sus criterios de aceptación (§6) exigen comportamientos que **no son posibles** con
esas firmas literales y sin puntos de inyección:

- **M3-AC-001/002/003/005** requieren **inyectar** un `PoseEstimator` mock (yaw
  fijo por monitor, secuencias con `valid=False`, secuencias cortas) y un
  `get_monitors()` mock (N monitores en memoria), **sin webcam ni multi-monitor**.
- La calibración real implica **interacción de usuario** ("mira a cada monitor a
  indicación", §3). Los tests deben ejecutarse **headless** y de forma
  **determinista**, sin teclado humano ni pantallas físicas.
- **M3-AC-004** (round-trip) exige escribir y releer el JSON **sin tocar** el
  `config/calibration.json` real del usuario.
- **M3-RF-002** exige "media; descartar outliers fuera de ±2σ", pero **no fija el
  orden** de las dos operaciones (¿descartar y luego promediar?, ¿iterar?), lo que
  cambia el `yaw_mean` resultante y por tanto las fronteras y la monotonicidad.

Restricciones duras: Python 3.11, NumPy, entorno conda `gazefocus`; persistencia
JSON; M3 no da foco a ventanas ni modifica la topología de M2; debe fallar de forma
explícita ante datos insuficientes y no-monotonicidad.

Estas decisiones son **arquitectónicas y acopladas**: la forma del seam de M1 (D1)
condiciona cómo el mock emite yaw por monitor, lo cual depende de cómo se modele la
interacción de usuario (D2); y el orden de cómputo (D3) determina los valores que
las demás capas validan. Por eso se agrupan en un único ADR (igual criterio que
ADR-M1-001).

---

## 2. Decisión

### D1 — Seams como parámetros opcionales aditivos con default de producción

Las firmas se extienden con **parámetros keyword opcionales** cuyo default
reproduce el comportamiento contractual del SRS:

```python
def run_calibration(
    pose_estimator=None,                 # None -> PoseEstimator()  (seam M1)
    get_monitors_fn=get_monitors,        # default = real de M2     (seam M2)
    prompt=None,                         # None -> prompt real      (seam interacción)
    config_path=DEFAULT_CONFIG_PATH,     # ruta JSON                (seam disco)
    samples_per_monitor=30,              # K mínimo de válidas
    dead_band=4.0,
) -> dict: ...

def load_calibration(config_path=DEFAULT_CONFIG_PATH) -> dict: ...
```

- Un consumidor que llame `run_calibration()` / `load_calibration()` **sin
  argumentos** obtiene el comportamiento de producción del SRS §3. El contrato
  público se **preserva** (extensión aditiva).
- Los seams de M1 y M2 reusan los contratos ya DONE: `PoseEstimator`
  (`start()/read()/stop()`, `PoseSample{yaw_deg,ts,valid}`, SDD-M1) y
  `get_monitors() -> list[Monitor]{id,rect,is_primary,order}` (SDD-M2). M3 **no**
  mockea webcam ni pywin32: inyecta los objetos/funciones de M1/M2.
- Es el **mismo patrón** ya adoptado por ADR-M1-001 (D2, `frame_source`) y
  ADR-M2-001 (D1, `_enumerator`): inyección por parámetro con default de
  producción. Coherencia inter-módulo.

### D2 — Interacción de usuario modelada como **callback `prompt` inyectable** (control headless)

La acción "indicar al usuario que mire al monitor `k` y esperar a que esté listo"
se modela como un **callback** que M3 invoca **antes** de recolectar las muestras
de cada monitor:

```python
prompt(monitor_order: int, monitor: Monitor) -> None
```

- **Producción (`prompt=None`):** M3 usa un prompt por defecto mínimo (p.ej.
  consola "Mira al monitor k…"); el medio definitivo lo fija M6 (el SRS no lo
  especifica — laguna SDD §6 G-4).
- **Test (headless, determinista):** se inyecta un `prompt` que **no** bloquea ni
  requiere humano:
  - *No-op* `lambda k, m: None` cuando el mock de M1 ya conoce el monitor activo por
    índice de llamada, **o**
  - *Coordinador* que invoca `fake_pose.set_active_monitor(k)` para que el
    `FakePoseEstimator` emita la secuencia de yaw del monitor `k`. El binomio
    (prompt, mock M1) reproduce de forma determinista "el usuario miró al monitor k
    y se leyó su yaw".
- Así, M3 queda **agnóstico del medio** de interacción y **100% testeable headless**.
  La capa de recolección (SDD §2.1) llama `prompt(k, monitor_k)` y, tras el retorno,
  lee `PoseEstimator.read()` hasta reunir K válidas.

### D3 — Orden de cómputo de `yaw_mean`: **outliers-then-mean** en una sola pasada

```
mu, sigma = mean(yaws), std(yaws)
filtrados = [y for y in yaws if mu - 2*sigma <= y <= mu + 2*sigma]   # ±2σ, no estricto
yaw_mean  = float(mean(filtrados))
```

- **Una sola pasada** de descarte (no iterativo): se calcula σ una vez sobre el
  bruto, se descartan outliers fuera de ±2σ, y se promedia el resto.
- **Desigualdades no estrictas (`<=`/`>=`)** para que el caso σ=0 (todas las
  muestras iguales, típico del mock de yaw fijo de M3-AC-001) **no** vacíe el
  conjunto: con σ=0 todo `y == mu` cae dentro y `yaw_mean == mu`. Esto garantiza que
  M3-AC-001 dé exactamente el valor esperado y que la frontera sea el punto medio
  exacto.

### D4 — Ruta del JSON parametrizada por argumento (`config_path`), sin estado global

- Ambas funciones aceptan `config_path` con default `DEFAULT_CONFIG_PATH`
  (constante del módulo que resuelve `config/calibration.json` de forma robusta
  respecto a la raíz del proyecto, **no** al cwd volátil).
- **Test (round-trip M3-AC-004):** se pasa la **misma ruta temporal** (`tmp_path`
  de pytest) a `run_calibration()` y a `load_calibration()`. El round-trip **no**
  toca el config real ni el estado del usuario, y cada test queda aislado.
- Pasar la ruta por argumento (en vez de variable de entorno o constante global
  mutable) evita estado global oculto y dependencias entre tests.

---

## 3. Alternativas consideradas

### Para D1 (forma de los seams / firmas)
- **A1. Mantener firmas literales sin parámetros + `monkeypatch`** de
  `PoseEstimator`, `get_monitors`, `input()` y de la constante de ruta en cada test.
  *Considerada y viable*; ventaja: respeta el literal del SRS §3. Desventaja: acopla
  los tests a nombres/símbolos internos, es frágil, y **no** ofrece un punto limpio
  para controlar la interacción de usuario ni la ruta sin parchear globals.
  Documentada como **fallback** si el orquestador exige firmas estrictas.
- **A2. Parámetros opcionales aditivos con default de producción (ELEGIDA).**
  Mínima superficie, sin parches globales, contrato de datos explícito, coherente
  con ADR-M1-001/ADR-M2-001. Extiende la firma respecto al literal del SRS
  (contradicción C-1, pendiente de confirmación).
- **A3. Inyección por objeto de configuración/estrategia** (una clase
  `Calibrator` con dependencias en el constructor). *Rechazada por ahora:*
  sobre-ingeniería para dos funciones; el SRS contrata funciones, no una clase.
  Reevaluable si M3 creciera.
- **A4. Variable de entorno / flag global de "modo test".** *Rechazada:* estado
  global oculto, anti-patrón de testabilidad (mismo rechazo que ADR-M1-001 B3 y
  ADR-M2-001 A4).

### Para D2 (interacción de usuario)
- **B1. `input()`/UI embebida directamente en la recolección.** *Rechazada:*
  bloquea esperando teclado humano → recolección **no testeable headless**; acopla
  M3 a un medio de UI concreto.
- **B2. Callback `prompt` inyectable (ELEGIDA).** Headless, determinista, agnóstico
  del medio; permite coordinar el mock de M1 con el monitor activo.
- **B3. Estrategia de recolección parametrizada como objeto** (`CollectionStrategy`
  con `before_monitor(k)` / `collect()`). *Considerada*; más potente (permite
  encapsular también la política de ventana), pero más pesada que un callback para
  el alcance actual. Si G-1 (terminación de ventana) creciera en complejidad, se
  reevalúa migrar de `prompt` (callback) a una estrategia objeto. Por ahora, el
  callback simple basta.
- **B4. Cola/evento externo (productor-consumidor) para señalar "listo".**
  *Rechazada:* añade concurrencia innecesaria; M3 no necesita asincronía (a
  diferencia de M1, que sí la justifica en ADR-M1-001 D1).

### Para D3 (orden de cómputo)
- **C1. Media simple sin descarte de outliers.** *Rechazada:* contradice
  M3-RF-002 ("descartar outliers fuera de ±2σ").
- **C2. Outliers-then-mean, una pasada (ELEGIDA).** Lectura literal y mínima de
  M3-RF-002; determinista; estable con σ=0 (no estricto).
- **C3. Descarte iterativo (recalcular μ/σ y re-descartar hasta converger).**
  *Rechazada:* el SRS no pide iteración; introduce no-determinismo de número de
  pasadas y complejidad sin requisito. Anotado como posible mejora futura si la
  calidad lo exigiera (no ahora).
- **C4. Mediana en vez de media tras descarte.** *Rechazada:* el SRS dice "media".
  No se cambia el requisito.
- **C5. Desigualdad estricta (`<`/`>`) en el filtro ±2σ.** *Rechazada:* con σ=0
  vaciaría el conjunto (μ no es `< μ`), rompiendo M3-AC-001 (mock de yaw fijo). Se
  usa **no estricta**.

### Para D4 (ruta del JSON)
- **D-a. Constante global de ruta + monkeypatch en test.** *Rechazada:* parche
  global, dependencias entre tests, riesgo de tocar el config real.
- **D-b. `config_path` por argumento con default (ELEGIDA).** Aislamiento por
  `tmp_path`, sin estado global, round-trip limpio.
- **D-c. Variable de entorno `GAZEFOCUS_CONFIG`.** *Rechazada:* estado global
  oculto; complica el aislamiento por test (mismo rechazo que A4).

---

## 4. Consecuencias

### Positivas
- **Testabilidad total sin hardware ni multi-monitor ni humano:** M3-AC-001..005
  corren con mocks de M1/M2, `prompt` headless y `tmp_path`. Cero webcams, cero
  pantallas físicas, cero teclado.
- **Coherencia inter-módulo:** mismo patrón de inyección por parámetro con default
  de producción que M1 (ADR-M1-001 D2) y M2 (ADR-M2-001 D1).
- **Determinismo del cómputo:** outliers-then-mean en una pasada con desigualdad no
  estricta da resultados exactos y reproducibles (clave para M3-AC-001).
- **Aislamiento de disco:** `config_path` por argumento evita tocar el config real
  y elimina dependencias entre tests.
- **M3 agnóstico del medio de UI:** el callback `prompt` desacopla la guía al
  usuario del cómputo; M6 fija el medio sin tocar M3.

### Negativas / costes
- **Extiende las firmas respecto al literal del SRS §3** (contradicción C-1).
  **Pendiente de confirmación del orquestador:** aceptar la extensión aditiva
  (recomendado, coherente con M1/M2) **o** imponer A1 (monkeypatch) para preservar
  literalmente las firmas sin parámetros.
- El callback `prompt` debe coordinarse con el mock de M1 para emitir el yaw del
  monitor activo (riesgo T-1 del SDD); se mitiga con `set_active_monitor(k)` o
  secuencias indexadas.
- La política de **terminación de ventana** (G-1) no la cierra este ADR; queda como
  parámetro documentado (`max_reads`/`timeout_s`) pendiente de confirmar el SRS.
- El default de `prompt` en producción es **mínimo** (consola); el medio real de
  guía (G-4) lo decide M6.

### Neutras / seguimiento
- La **semántica de `dead_band`** (G-5) y el **vínculo `order` M2↔M3↔M4** (G-3) no
  los resuelve este ADR; afectan a M4 y se documentan como cuestiones abiertas en el
  SDD §6.
- El **tipo de excepción** y **estricta vs. no estricta** en monotonicidad (G-8) se
  fijan en el SDD §5.5 como decisión de diseño, pendientes de confirmación del dueño
  del SRS.

---

## 5. Resumen de decisiones

| ID | Decisión | Alternativa principal rechazada |
|---|---|---|
| D1 | Seams como parámetros opcionales aditivos con default de producción (`pose_estimator`, `get_monitors_fn`, `prompt`, `config_path`, `samples_per_monitor`, `dead_band`). | Firmas literales sin parámetros + monkeypatch global (frágil; fallback si se exige firma estricta). |
| D2 | Interacción de usuario como callback `prompt(monitor_order, monitor)` inyectable → headless y determinista. | `input()`/UI embebida (bloquea, no testeable headless). |
| D3 | `yaw_mean` = outliers-then-mean en una pasada, filtro ±2σ con desigualdad **no estricta**. | Descarte iterativo / media sin descarte / mediana / filtro estricto (rompe σ=0). |
| D4 | Ruta del JSON por argumento `config_path` con default; test usa `tmp_path`. | Constante/variable de entorno global + monkeypatch (estado global, tests acoplados). |

---

## 6. Pendiente de confirmación del orquestador
- **C-1:** aceptar la extensión aditiva de las firmas (`run_calibration` /
  `load_calibration` con parámetros opcionales, recomendado) **o** imponer A1
  (monkeypatch) para preservar literalmente las firmas sin parámetros del SRS §3.
- **G-1:** criterio y valores por defecto de terminación de la ventana de
  recolección (`max_reads`/`timeout_s`) — ver SDD §5.1.
- **G-8:** tipo de excepción esperado por los tests y monotonicidad estricta vs.
  no estricta — ver SDD §5.5.
- **G-3 / G-5 / G-7:** contrato de `order` entre M2/M3/M4, semántica de `dead_band`
  y origen del "M3-AC-006" inexistente / responsabilidad de "todo yaw→único monitor"
  — ver SDD §6.
