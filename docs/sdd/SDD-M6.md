# SDD-M6 — Orchestrator / Main Loop (módulo M6 / orchestrator)

| Campo | Valor |
|---|---|
| Documento | SDD (Software Design Description) |
| Módulo | M6 / orchestrator |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-06-orchestrator.md` (v1.0, DRAFT), `spec/LAUNCH.md` |
| Dependencias DONE | M1 (`PoseEstimator`), M2 (`get_monitors`), M3 (`run_calibration`/`load_calibration`/`CalibrationError`), M4 (`Decider`), M5 (`focus_monitor`) |
| Consumido por | Usuario final (entry point `python src/main.py`) |
| ADR relacionado | `docs/adr/ADR-M6-001-arranque-dpi-syspath-loop-sincrono-y-seams.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción ni
> describe la implementación final de `src/main.py`, únicamente su contrato,
> arquitectura, seams de prueba y decisiones. El artefacto de software lo produce
> el agente de implementación, no este SDD. Las firmas, nombres y estructuras que
> aparecen son **contrato de diseño**.
>
> M6 es el **último** módulo: el único proceso síncrono que **ensambla** M1→M3→M4→M5
> sobre la topología de M2. M6 **no reimplementa** lógica de ningún módulo (SRS-06
> §5): solo **orquesta** por sus contratos de E/S. Además, M6 es el dueño de los
> **concerns de nivel de proceso** que ningún módulo individual puede fijar: el
> **DPI-awareness Per-Monitor-V2** y la **resolución de imports** (`sys.path`) en
> runtime (§5).

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el **punto de entrada ejecutable** del sistema (`src/main.py`): un único
proceso, **loop síncrono**, que:

1. declara el **DPI-awareness Per-Monitor-V2** del proceso al arrancar (§5.1),
2. resuelve el `sys.path` para que los imports absolutos de los paquetes hermanos
   funcionen al lanzarse como programa (§5.2),
3. parsea la CLI y **despacha** a uno de dos modos:
   - **`--calibrate`**: ejecuta `run_calibration()` (M3) y termina (M6-RF-001);
   - **modo normal**: carga la calibración (M3), construye el `Decider` (M4),
     arranca el `PoseEstimator` (M1) y ejecuta el lazo `read → update → focus`
     (M6-RF-002),
4. maneja Ctrl+C con cierre limpio (M6-RF-003), registra los eventos y su
   resultado (M6-RF-004), y falla con mensaje claro y exit code ≠ 0 si falta la
   calibración (M6-RF-005).

M6 **solo orquesta**: no decide (eso es M4), no toca Win32 más allá de declarar el
DPI por `ctypes` al inicio (eso es M5/M2 vía sus seams), no estima yaw (M1), no
calcula topología (M2) ni calibra (M3). No añade dependencias nuevas al
`environment.yml` (SRS-06 §2, §5): `ctypes` y `argparse`/`logging` son **stdlib**.

### 1.2 Alcance — trazabilidad a requisitos funcionales (SRS-06 §4)

| Requisito (SRS-06 §4) | Cubierto por (sección de este SDD) |
|---|---|
| **M6-RF-001** Modo `--calibrate`: ejecuta `run_calibration()` (M3) y termina. | §2.3, §3.3, §3.5 |
| **M6-RF-002** Modo normal: instancia `PoseEstimator`, carga calibración, construye `Decider`, por cada sample llama `decider.update`; ante `FocusEvent` invoca `focus_monitor`. | §2.4, §3.4, §3.6 |
| **M6-RF-003** Ctrl+C: cierre limpio (`stop()` de M1, liberar cámara). + extensión ratificada del dueño: **SIGTERM/SIGBREAK** (2026-06-25). | §2.5, §3.4, §7.6 |
| **M6-RF-004** Logging configurable (INFO por defecto) de eventos de foco y resultado de actuación (True/False). + extensión ratificada del dueño: flag **`--log-level`** (2026-06-25). | §2.6, §3.7, §3.1 |
| **M6-RF-005** Si la calibración no existe en modo normal: mensaje claro y exit code ≠ 0. | §2.4, §3.8, §7.5 |

### 1.3 Alcance — trazabilidad a criterios de aceptación (SRS-06 §6)
El diseño se construye para que los tres AC sean verificables **sin webcam y sin
múltiples monitores físicos**, gracias a los seams de §4. Todo el wiring se ejecuta
con dobles de prueba (fakes) en memoria.

| Criterio (SRS-06 §6) | Habilitado por | Seams que usa (§4.2) |
|---|---|---|
| **M6-AC-001** Wiring: un `FocusEvent` del `Decider` mock produce **exactamente una** llamada a `focus_monitor` con el `target_order` correcto. (`pytest tests/test_orchestrator_wiring.py`) | §2.4, §3.6 | `pose_estimator`, `decider`, `focus_fn`, `load_calibration_fn`, `max_iterations`, `sleep_fn`, `set_dpi` |
| **M6-AC-002** Modo normal sin calibración: exit code ≠ 0 y mensaje. (`pytest tests/test_orchestrator_nocalib.py`) | §2.4, §3.8, §7.5 | `load_calibration_fn` (lanza `CalibrationError`), `set_dpi` |
| **M6-AC-003** Cierre limpio: una señal de interrupción llama `stop()` de M1. (`pytest tests/test_orchestrator_shutdown.py`) | §2.5, §3.4 | `pose_estimator` (fake que provoca `KeyboardInterrupt`), `set_dpi` |

### 1.4 Fuera de alcance (restricciones, SRS-06 §5 y LAUNCH §stack)
- M6 **no reimplementa** lógica de M1–M5; solo los conecta por sus contratos.
- M6 **no añade dependencias**: usa solo stdlib (`ctypes`, `argparse`, `logging`,
  `signal`, `sys`, `pathlib`) más los cinco módulos del proyecto.
- M6 **no introduce hilos nuevos** como arquitectura: el único hilo del sistema es
  el de captura de M1 (interno a `PoseEstimator`, ADR-M1-001 D1). El lazo de M6 es
  **síncrono** en el hilo principal.
- M6 **no produce** el report `artifacts/reports/m6_check.json` (lo genera el agente
  de implementación/test) ni escribe `README.md` (lo escribe el doc agent; este SDD
  diseña su **esquema**, §9).
- **Plataforma:** Windows 11 (la declaración DPI y M2/M5 son Windows-only). Los
  tests, vía el seam `set_dpi`, no dependen del SO.

---

## 2. Vista de componentes

`main()` es una secuencia de arranque seguida de un **dispatch** a uno de dos modos.
Toda dependencia de hardware/SO (cámara M1, Win32 de M2/M5, disco de M3) entra por
**seams inyectables** (§4); el cuerpo de orquestación es lógica pura sobre esos
seams.

```
                         python src/main.py [flags]
                                   │
                                   ▼
                ┌───────────────────────────────────────┐
                │ main(argv) — secuencia de arranque      │
                │  (1) set_dpi()  ← PMv2 PRIMERO (§5.1)    │   [proceso]
                │  (2) ensure_src_on_path() (§5.2)         │   [proceso]
                │  (3) parse_args() (argparse, §3.1)       │
                └───────────────┬───────────────────────┘
                                │ dispatch según --calibrate
                  ┌─────────────┴──────────────┐
                  ▼                             ▼
       ┌────────────────────┐      ┌────────────────────────────────┐
       │ MODO --calibrate   │      │ MODO normal                    │
       │ (M6-RF-001)        │      │ (M6-RF-002..005)               │
       │                    │      │                                │
       │ PoseEstimator(M1)  │      │ load_calibration() (M3) ──┐    │
       │      │ start()     │      │   └ CalibrationError →     │    │
       │      ▼             │      │       msg + exit≠0 (RF-005)│    │
       │ run_calibration()  │      │ Decider(calib) (M4)        │    │
       │  (M3): prompts +   │      │ PoseEstimator(M1).start()  │    │
       │  yaw_mean + write  │      │      │                     │    │
       │      ▼ atómico     │      │      ▼  LAZO SÍNCRONO       │    │
       │ msg + exit 0       │      │  read()→update()→focus()   │    │
       │  (o CalibrationErr  │     │  (M5)  + log (RF-004)      │    │
       │   → msg + exit≠0)   │     │      │ Ctrl+C → finally    │    │
       └────────────────────┘      │      ▼  pose.stop() (RF-003)│   │
                                   └────────────────────────────────┘
```

### 2.1 Secuencia de arranque (orden fijo, ambos modos)
`main()` ejecuta, **en este orden**, antes de cualquier despacho:

1. **`set_dpi()` — declarar Per-Monitor-V2 (PRIMERA acción).** Vía `ctypes`
   (§5.1). Debe ocurrir **antes de cualquier llamada Win32 de monitor/ventana**
   (M2 `get_monitors`, M5 `focus_monitor`), y se aplica a **AMBOS** modos (calibrate
   usa M2; normal usa M2+M5). Es un seam (`set_dpi`) para que los tests inyecten un
   no-op y no dependan del SO.
2. **`ensure_src_on_path()` — resolver `sys.path` (§5.2).** Inserta el directorio
   `src/` (el que contiene los paquetes `vision/monitors/calibration/decision/
   actuator`) en `sys.path` si no está, calculándolo desde `__file__`
   (`Path(__file__).resolve().parent`). Idempotente.
3. **`parse_args(argv)` — CLI (§3.1).** `argparse` con los flags del SRS-06 §3.
4. **Dispatch:** si `args.calibrate` → modo calibrate (§2.3); si no → modo normal
   (§2.4).

> Los imports de los paquetes hermanos (M1–M5) son **perezosos**: se realizan
> dentro de las factorías de producción de los seams (§4.1), **después** de (1) y
> (2). Así (a) la declaración DPI es genuinamente la primera acción Win32, (b) el
> `sys.path` ya está resuelto cuando se importan los paquetes, y (c) un test con
> todos los seams inyectados **no importa** `cv2`/`mediapipe`/`pywin32` (wiring
> hermético, §4.2). Decisión: ADR-M6-001 (D-path).

### 2.2 Esqueleto de `main()` (contrato de diseño, no implementación)
```
main(argv=None, *, <seams §4.1>) -> int   # devuelve exit code del proceso
    set_dpi()                              # (1) PMv2 PRIMERO (§5.1)
    ensure_src_on_path()                   # (2) sys.path (§5.2)
    args = parse_args(argv)                # (3) CLI (§3.1)
    if args.calibrate:
        return _run_calibrate(args, ...)   # MODO calibrate (§2.3) -> exit code
    return _run_normal(args, ...)          # MODO normal (§2.4)   -> exit code
```

### 2.3 Modo `--calibrate` (M6-RF-001)
**Responsabilidad:** lanzar la calibración de M3 y terminar, sin entrar al lazo.

1. Construir `PoseEstimator(camera_index=args.cam_index, target_fps=args.fps)` (seam
   `pose_estimator`; default None → producción). Pasarlo a `run_calibration` para que
   `--cam-index`/`--fps` apliquen también en calibración (§7.7, [decisión de diseño]).
2. Invocar `run_calibration(pose_estimator=pose, get_monitors_fn=get_monitors,
   config_path=DEFAULT_CONFIG_PATH, dead_band=…)` (seam `run_calibration_fn`).
   M3 gestiona internamente `start()/stop()` del estimador, los prompts al usuario
   (`_default_prompt`, consola + `input()`), el cálculo de `yaw_mean` y la
   **escritura atómica** del JSON (SDD-M3 §5). M6 **no** reimplementa nada de eso.
3. **Éxito:** loguear/imprimir la ruta escrita (`DEFAULT_CONFIG_PATH`) y la
   instrucción para ejecutar el modo normal; `return 0`.
4. **`CalibrationError`** (N=0, muestras insuficientes, no-monotonicidad; SDD-M3
   §G-1/G-6/G-8): capturarla, imprimir el mensaje (que ya nombra los `order` y
   `yaw_mean` implicados) **sin traza ni crash**, y `return` con exit code ≠ 0
   (propuesta: `1`, §3.8).

> `--cam-index`/`--fps` se reenvían a calibración construyendo el `PoseEstimator` en
> M6 e inyectándolo en `run_calibration` (cuyo default es construir uno sin
> argumentos). Es la forma de honrar la CLI del SRS-06 §3 en modo calibrate sin
> tocar M3.

### 2.4 Modo normal (M6-RF-002, M6-RF-005)
**Responsabilidad:** ensamblar M3→M4→M1→M5 y correr el lazo. Orden **fail-fast**
(carga la calibración **antes** de tocar la cámara):

1. **Cargar calibración (M3).** `calibration = load_calibration(DEFAULT_CONFIG_PATH)`
   (seam `load_calibration_fn`). Si lanza `CalibrationError` (archivo ausente o
   esquema inválido; SDD-M3 §5.6) → **M6-RF-005**: mensaje claro instando a correr
   `python src/main.py --calibrate`, **sin abrir la cámara**, y `return` exit code
   ≠ 0 (propuesta: `2`, §3.8). Hacerlo **antes** de construir/arrancar M1 evita
   abrir la webcam para luego abortar (§7.5, [decisión de diseño de orden]).
2. **Construir `Decider` (M4).** `Decider(calibration=calibration,
   debounce_ms=args.debounce_ms, dead_band_override=args.dead_band)` (seam
   `decider`; default None → producción). `--dead-band` mapea a
   `dead_band_override` (None ⇒ usar el `dead_band` por frontera del mapa de M3).
3. **Arrancar `PoseEstimator` (M1).** `pose = PoseEstimator(camera_index=
   args.cam_index, target_fps=args.fps)`; `pose.start()`. M1 degrada sin crash si la
   cámara está ausente (M1-AC-004): produce `valid=False` y M4 los descarta.
4. **Lazo síncrono (§3.6)** dentro de `try/except KeyboardInterrupt` con
   `finally: pose.stop()` (M6-RF-003). `return 0` al salir limpio.

### 2.5 Cierre limpio (M6-RF-003 + extensión SIGTERM/SIGBREAK ratificada 2026-06-25)

> **Extensión ratificada por el dueño (checkpoint 2026-06-25):** además del Ctrl+C
> literal de M6-RF-003, el cierre limpio debe atender **SIGTERM** y **SIGBREAK**
> (Ctrl+Break en Windows). Se registra como **extensión ratificada del dueño**, no
> como requisito inventado: amplía el "Ctrl+C" literal de M6-RF-003.

**Camino de cierre único.** Ctrl+C, SIGTERM y SIGBREAK convergen en el **mismo**
`finally: pose.stop()`. `main()` registra (vía el seam `install_signals`, §4.1) un
manejador para `SIGTERM` y `SIGBREAK` que **provoca el cierre** (lanza
`KeyboardInterrupt`, o activa una bandera de parada que el lazo consulta), de modo
que la **misma** ruta `try/except + finally` libera la cámara:

```
install_signals(on_shutdown)    # registra SIGTERM (+ SIGBREAK en Windows) -> on_shutdown
pose.start()
try:
    _run_loop(pose, decider, focus_fn, sleep_fn, max_iterations, log)
except KeyboardInterrupt:        # Ctrl+C, o relanzado por el manejador de señales
    log.info("Cierre solicitado (Ctrl+C/SIGTERM/SIGBREAK); cerrando…")
finally:
    pose.stop()                  # idempotente (SDD-M1): join del hilo + release cámara + close detector
return 0
```

- **Ctrl+C** → `KeyboardInterrupt` directo. **SIGTERM/SIGBREAK** → el manejador
  registrado convierte la señal en el **mismo** cierre (relanza `KeyboardInterrupt` o
  marca la bandera que el lazo comprueba), por lo que el `finally` garantiza
  `pose.stop()` **siempre**, liberando la webcam y el detector MediaPipe (SDD-M1
  §stop). `stop()` es idempotente.
- **`signal.signal` debe llamarse desde el hilo principal**; `main()` corre en el
  hilo principal, así que el registro es válido (el hilo de captura de M1 es interno
  y no registra señales).
- **Salvedad honesta en Windows (Win11):** la entrega de **SIGTERM** a un proceso
  Python en Windows es **limitada / best-effort**: `os.kill(pid, signal.SIGTERM)`
  **dentro de** Python sí lo entrega de forma fiable, pero Windows **no** entrega un
  SIGTERM estilo POSIX ante una terminación arbitraria del proceso desde fuera.
  **SIGBREAK** (Ctrl+Break) sí está cubierto en consola. No se sobrepromete: en Win11
  el manejo de SIGTERM es **best-effort**; **Ctrl+C** y **Ctrl+Break** son las rutas
  fiables. `signal` es stdlib (sin dependencia nueva).
- **Testabilidad:** el registro de señales se hace a través del seam
  `install_signals` (default = registro real; **no-op** en test), para no perturbar
  el manejo de señales de pytest y mantener M6-AC-003 determinista (§4.2).

### 2.6 Logging (M6-RF-004 + flag `--log-level` ratificado 2026-06-25)
`logging` de stdlib. El nivel se fija con `basicConfig(level=…)` a partir del flag
**`--log-level`** (DEBUG/INFO/WARNING/ERROR), con **`INFO` por defecto** (extensión
ratificada por el dueño 2026-06-25, §3.1). Se registra (§3.7):
- **Arranque:** modo, `cam_index`, `fps`, `debounce_ms`, `dead_band`.
- **Cada `FocusEvent` emitido por M4** y el **booleano** de `focus_monitor` (M5):
  `True` (foco efectivo) a INFO; `False` a **WARNING** (foco no pegó / monitor sin
  ventana / monitor desconectado → degradación con gracia, SDD-M5 §5.4). El `False`
  se registra explícitamente porque es la señal observable del único punto frágil
  del sistema (LAUNCH §"inconsistencia conocida").
- **Cierre:** interrupción recibida y `stop()` ejecutado.

---

## 3. Contrato de E/S exacto

### 3.1 CLI (SRS-06 §3 + flag `--log-level` ratificado 2026-06-25)
`argparse` con los cinco flags del SRS más `--log-level` (extensión ratificada):

| Flag | Tipo | Default (propuesto) | Destino |
|---|---|---|---|
| `--cam-index` | int | `0` | `PoseEstimator(camera_index=…)` (M1) — ambos modos |
| `--fps` | int | `15` (`DEFAULT_TARGET_FPS`) | `PoseEstimator(target_fps=…)` (M1) — ambos modos |
| `--debounce-ms` | float | `500.0` (`DEFAULT_DEBOUNCE_MS`) | `Decider(debounce_ms=…)` (M4) — modo normal |
| `--dead-band` | float | `None` (⇒ usar `dead_band` del mapa) | `Decider(dead_band_override=…)` (M4) — modo normal |
| `--calibrate` | flag (store_true) | `False` | Selecciona el modo calibrate |
| `--log-level` | choice `{DEBUG,INFO,WARNING,ERROR}` | `INFO` | `logging.basicConfig(level=…)` — ambos modos |

Los defaults **espejan** los defaults de producción de cada módulo (M1: 0/15; M4:
500/None). No se inventan valores: si el flag no se pasa, el comportamiento es el
del SRS de cada módulo.

> **Extensión ratificada por el dueño (2026-06-25):** `--log-level` **amplía** la CLI
> del SRS-06 §3 (sus cinco flags) con un sexto flag para el nivel de logging
> (DEBUG/INFO/WARNING/ERROR, default INFO). Se registra como **extensión ratificada
> del dueño**, no como requisito inventado. `argparse`/`logging` son stdlib (sin
> dependencia nueva). Cualquier OTRO flag no especificado sigue **fuera** de alcance.

### 3.2 Firma del entry point y de los modos (contrato de diseño)
```python
def main(argv=None, *,                       # seams §4.1 (todos default None/producción)
         set_dpi=None, ensure_path=None, install_signals=None,
         pose_estimator=None, get_monitors_fn=None,
         load_calibration_fn=None, run_calibration_fn=None,
         decider=None, focus_fn=None,
         sleep_fn=None, max_iterations=None) -> int: ...
# Devuelve el exit code del proceso (0 = éxito; ≠0 = error, §3.8).
# Producción: python src/main.py llama main() sin seams → defaults reales.
```
`_run_calibrate(args, …)` y `_run_normal(args, …)` reciben de `main()` los seams ya
resueltos. La superficie pública es `main`; los seams quedan **fuera** de la API
documentada al usuario (uso interno/test, igual que M1–M5).

### 3.3 Contrato del modo calibrate
- **Entrada:** `args` (con `--cam-index`/`--fps`).
- **Efecto:** ejecuta `run_calibration(...)` (M3), que **persiste** `config/
  calibration.json` de forma atómica (M3 §5.6). M6 **no** escribe el archivo.
- **Salida:** `int` exit code — `0` éxito; `≠0` si `CalibrationError`.

### 3.4 Contrato del modo normal y del lazo
- **Entrada:** `args` (`--cam-index`, `--fps`, `--debounce-ms`, `--dead-band`).
- **Efecto:** lee samples de M1, decide con M4, actúa con M5; cambia el foco del SO
  (vía M5) ante cada `FocusEvent`.
- **Salida:** `int` exit code — `0` cierre limpio (Ctrl+C / SIGTERM / SIGBREAK); `≠0`
  si falta/inváli­da la calibración (M6-RF-005).
- **Garantía de recursos:** Ctrl+C, SIGTERM y SIGBREAK convergen en el **mismo**
  `finally: pose.stop()` (M6-RF-003 + extensión ratificada 2026-06-25, §2.5).

### 3.5 Consumo del contrato de M3 (calibración)
```python
run_calibration(pose_estimator=…, get_monitors_fn=get_monitors,
                config_path=DEFAULT_CONFIG_PATH, dead_band=…) -> dict
load_calibration(config_path=DEFAULT_CONFIG_PATH) -> dict      # lanza CalibrationError
```
M6 usa `DEFAULT_CONFIG_PATH` de M3 (anclado a la raíz del repo vía `__file__`, SDD-M3
§DEFAULT_CONFIG_PATH) como **única** fuente de la ruta; **no** define una segunda
ruta de `config/calibration.json` (evita divergencia, §7.8).

### 3.6 Contrato del lazo síncrono (`_run_loop`)
```
_run_loop(pose, decider, focus_fn, sleep_fn, max_iterations, log):
    last_ts = None
    i = 0
    while max_iterations is None or i < max_iterations:
        sample = pose.read()                       # M1: snapshot no bloqueante
        if sample["ts"] != last_ts:                # de-dup por ts (§7.3)
            last_ts = sample["ts"]
            event = decider.update(sample)          # M4: FocusEvent | None
            if event is not None:
                ok = focus_fn(event["target_order"])  # M5: bool
                log.info("FocusEvent order=%s ts=%s", event["target_order"], event["ts"])
                (log.info if ok else log.warning)("focus_monitor -> %s", ok)
        sleep_fn(period)                           # cadencia (§7.3); period = 1/fps
        i += 1
```
- **De-dup por `ts`** (§7.3, **ratificado 2026-06-25**): `M1.read()` devuelve siempre el último sample; si el
  lazo sondea más rápido que la tasa de M1, vería el **mismo** sample varias veces.
  Alimentar el mismo sample a `Decider.update` repetidamente **contaminaría** el
  buffer de suavizado (yaws duplicados) — por eso M6 solo pasa al `Decider`
  **samples nuevos** (`ts` distinto del último procesado). El reloj de M4 es lógico
  (= `sample["ts"]`, ADR-M4-001 D-clock), por lo que la **corrección** del debounce
  es independiente de la cadencia del lazo; la de-dup solo evita re-procesar.
- **Mapeo 1:1** (§7.4): cada `FocusEvent` no nulo produce **exactamente una** llamada
  a `focus_monitor(event["target_order"])`. M4 ya garantiza idempotencia (no emite
  evento si el target no cambia, M4-RF-006), así que no hay actuaciones redundantes.
- **`max_iterations`** acota el lazo en test (None = infinito hasta Ctrl+C); `sleep_fn`
  es la cadencia inyectable (no-op o `KeyboardInterrupt` en test).

### 3.7 Logging (formato de diseño)
Mensajes a `logging`. El nivel arranca según `--log-level` (default **INFO**), vía
`logging.basicConfig(level=getattr(logging, args.log_level))`. Mínimo normativo
(M6-RF-004): el `FocusEvent` (`target_order`, `ts`) y el booleano de `focus_monitor`.
`False` a **WARNING** (se mantiene aunque el nivel base cambie). El flag `--log-level`
es la extensión ratificada del dueño (§3.1, §7.7).

### 3.8 Códigos de salida (propuesta, §7.8)
| Situación | Exit code |
|---|---|
| Éxito (cierre limpio del lazo / calibración OK) | `0` |
| `CalibrationError` en modo calibrate | `1` |
| Calibración ausente/ inválida en modo normal (M6-RF-005) | `2` |

El SRS solo exige `≠0` en el caso de M6-RF-005; los valores concretos son
[decisión de diseño] (§7.8).

---

## 4. Seams inyectables para test SIN hardware

### 4.1 Definición de los seams
M6 sigue el **precedente del proyecto**: parámetros **opcionales aditivos** con
**default de producción** (ADR-M1-001 D2, ADR-M3-001 D1, ADR-M4-001 D-inject,
ADR-M5-001 D1). Para mantener los imports de los paquetes hermanos **perezosos**
(§2.1, §5.2), M6 usa el patrón **centinela `None`** (como M1 `frame_source=None` y
M3 `pose_estimator=None`): el seam por defecto es `None` y la implementación de
producción se construye/importa **dentro** de `main()` tras fijar DPI y `sys.path`.

| Seam (kwarg de `main`) | Tipo | Default `None` resuelve a (producción, import perezoso) | Para qué AC |
|---|---|---|---|
| `set_dpi` | callable `() -> None` | `_set_dpi_awareness` (§5.1) | todos (no-op en test) |
| `ensure_path` | callable `() -> None` | `_ensure_src_on_path` (§5.2) | todos (no-op en test) |
| `install_signals` | callable `(on_shutdown) -> None` | `_install_signal_handlers` (SIGTERM + SIGBREAK, §2.5) | AC-003 (no-op en test) |
| `pose_estimator` | objeto `start()/read()/stop()` | `PoseEstimator(cam_index, fps)` (M1) | AC-001, AC-003 |
| `get_monitors_fn` | `() -> list[Monitor]` | `get_monitors` (M2) | (calibrate) |
| `load_calibration_fn` | `(path) -> dict` | `load_calibration` (M3) | AC-001, AC-002 |
| `run_calibration_fn` | `(...) -> dict` | `run_calibration` (M3) | (calibrate) |
| `decider` | objeto `update(sample)` | `Decider(calib, debounce_ms, dead_band_override)` (M4) | AC-001 |
| `focus_fn` | `(target_order) -> bool` | `focus_monitor` (M5) | AC-001 |
| `sleep_fn` | `(seconds) -> None` | `time.sleep` | AC-001/003 (cadencia/abort) |
| `max_iterations` | `int \| None` | `None` (infinito) | AC-001 (acotar el lazo) |

> El `Decider` necesita la calibración; en wiring (AC-001) se inyecta `decider`
> directamente y `load_calibration_fn` devuelve un dict trivial; en modo normal real
> ambos defaults se encadenan (`load_calibration` → `Decider(calib)`).

### 4.2 Mapeo de criterios de aceptación a seams (headless)
Ningún AC toca hardware: toda dependencia del SO entra por los seams anteriores.

- **M6-AC-001 (wiring 1:1).** `set_dpi`/`ensure_path` = no-op; `load_calibration_fn`
  → `{...}` dict válido cualquiera; `pose_estimator` = fake cuyo `read()` devuelve
  uno o varios samples (con `ts` distintos); `decider` = mock cuyo `update()`
  devuelve **un** `FocusEvent` (p.ej. `{"target_order": 1, "ts": …}`) y luego
  `None`; `focus_fn` = espía que registra llamadas; `sleep_fn` = no-op;
  `max_iterations` = pequeño (p.ej. 3). **Esperado:** `focus_fn` llamado
  **exactamente una vez** con `1`. Verifica §3.6 (mapeo 1:1).
- **M6-AC-002 (sin calibración).** `load_calibration_fn` lanza `CalibrationError`
  (modela archivo ausente). **Esperado:** `main(["…"])` devuelve exit code ≠ 0
  (propuesta `2`) y emite el mensaje de M6-RF-005. La cámara **no** se abre (orden
  fail-fast, §2.4): `pose_estimator` no llega a `start()`.
- **M6-AC-003 (cierre limpio).** `install_signals` = no-op (no toca el manejo de
  señales de pytest); `pose_estimator` = fake cuyo `read()` (o `sleep_fn`) lanza
  `KeyboardInterrupt` tras N iteraciones y que registra si se llamó `stop()`.
  **Esperado:** `main(...)` captura el `KeyboardInterrupt`, ejecuta `pose.stop()` en
  `finally` (M6-RF-003) y devuelve `0`. El test afirma que `stop()` fue llamado. La
  ruta **SIGTERM/SIGBREAK** comparte ese mismo `finally` (§2.5): se cubre de forma
  determinista invocando directamente el `on_shutdown` registrado (que relanza
  `KeyboardInterrupt`), sin depender de la entrega real de señales del SO.

> Resultado: **M6-AC-001..003 corren sin webcam ni monitores físicos**. La parte que
> **no** se cubre en CI es el **foco real** (la mitigación de M5), validada
> manualmente a través del entry point de M6 (§6.2, `docs/manual_acceptance.md`).

---

## 5. Concerns de nivel de proceso: DPI Per-Monitor-V2 y `sys.path`

Estos dos concerns no pueden fijarse en ningún módulo aislado (afectan a **todo el
proceso**); son responsabilidad del orquestador. Decisiones: ADR-M6-001 (D-dpi,
D-path).

### 5.1 DPI Per-Monitor-V2 vía `ctypes` (PRIMERA línea de `main()`, ambos modos)

> **[LAGUNA del SRS-06 — resolución ratificada del orquestador, 2026-06-25]**
> SRS-06 **no** contiene hoy un RF que exija declarar el DPI-awareness. Sin embargo,
> M5 (SDD-M5 §7.4, ADR-M5-001 §4) y M2 **asumen** que `get_monitors()` y
> `GetWindowRect` comparten un **mismo espacio físico de coordenadas**, lo que solo
> se cumple si el proceso se declara **Per-Monitor-V2 DPI aware al arrancar**. Esta
> es una **laguna de SRS-06 que M6 cubre** con la resolución ratificada por el
> orquestador (no es un requisito inventado: es la contraparte de la dependencia que
> M5 ya documentó y dejó señalada para este checkpoint).

**Diseño:** la **primera** acción de `main()` (antes de cualquier llamada Win32 de
monitor/ventana, en **ambos** modos) declara PMv2 por `ctypes` (stdlib, sin
dependencia nueva):

```
def _set_dpi_awareness():
    import ctypes
    try:
        # -4 = DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (Windows 10 1703+ / 11)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            # Fallback para Windows más antiguos: PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass   # entorno sin estos símbolos (p.ej. CI no-Windows): no romper
```

- **Por qué primero:** declarar el awareness tras la primera consulta Win32 de
  monitores/ventanas no surtiría efecto (el SO ya habría fijado el modo del
  proceso). Por eso es la primera línea, antes de `sys.path`, args y dispatch.
- **Ambos modos:** calibrate consulta M2 (`get_monitors`); normal consulta M2 y M5
  (`focus_monitor`). Ambos necesitan el espacio físico consistente.
- **Seam `set_dpi`:** en test se inyecta un no-op, de modo que la suite no depende de
  `ctypes`/Windows (M6-AC-001..003 son OS-agnósticos).
- **`ctypes` es stdlib** (LAUNCH lo permite explícitamente; no se toca
  `environment.yml`).
- **Consistencia con M5:** esto es exactamente la declaración que `docs/
  manual_acceptance.md` (Prerrequisito 2) y SDD-M5 §7.4 esperan que haga M6.

### 5.2 `sys.path` en runtime
Los módulos usan **imports absolutos** por nombre de paquete (`from vision.
pose_estimator import …`, `from monitors.topology import get_monitors`, etc.; SDD-M3
§1.6, SDD-M4 §1.6). Bajo **pytest**, `pyproject.toml` (`pythonpath = ["src"]`) pone
`src/` en el path. Pero al lanzarse como **programa** (`python src/main.py`), debe
garantizarse que el directorio `src/` —el que **contiene** los paquetes— esté en
`sys.path` para que esos imports absolutos resuelvan, sin depender de cómo se invoque
el intérprete ni del `cwd`.

**Diseño** (resolución ratificada de la laguna de imports):

```
def _ensure_src_on_path():
    import sys
    from pathlib import Path
    src_dir = str(Path(__file__).resolve().parent)   # src/  (main.py vive en src/main.py)
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
```

- Se calcula **relativo a `__file__`** (robusto al `cwd`), no por ruta absoluta
  hardcodeada.
- Se ejecuta en `main()` **tras** la declaración DPI y **antes** de importar los
  paquetes hermanos. Por eso esos imports son **perezosos** (dentro de las factorías
  de seam, §4.1): garantizan que el path ya está resuelto cuando se importan.
- **Idempotente** y compatible con pytest (si ya está, no duplica).

### 5.3 La aceptación manual de M5 corre **a través de** M6
Como la declaración PMv2 vive en M6, la **prueba manual de foco real de M5**
(`docs/manual_acceptance.md`, SDD-M5 §6.2) se lanza **a través del entry point de
M6** (que fija PMv2 al arrancar), **no** invocando `focus_monitor` en un proceso
crudo sin PMv2. Este SDD lo confirma: M6 es el **vehículo de lanzamiento** de esa
prueba. El doc agent ya dejó esa dependencia anotada en `manual_acceptance.md`
(Prerrequisitos 2–3); M6 la satisface.

---

## 6. Validación

### 6.1 Cubierto en CI (mocks) — M6-AC-001..003
Como detalla §4.2, los tres AC del SRS-06 §6 se verifican inyectando seams en
memoria: wiring 1:1 (AC-001), exit code ≠ 0 sin calibración (AC-002) y `stop()` de
M1 ante interrupción (AC-003). Toda dependencia de SO/hardware (DPI, cámara, Win32,
disco) se sustituye por dobles. La orquestación (dispatch + lazo) es lógica pura
sobre los seams y se prueba de forma determinista.

### 6.2 NO cubierto en CI — foco real (manual, vía M6)
Que el **foco cambie de verdad** en Windows 11 depende de la mitigación frágil de M5
(`_force_foreground`) y **no es automatizable** (SDD-M5 §6.2). Se valida
**manualmente**, lanzando el proceso por el entry point de M6 (que declara PMv2,
§5.3) y siguiendo `docs/manual_acceptance.md`. El report `artifacts/reports/
m6_check.json` (SRS-06 §7/§8) refleja **solo** M6-AC-001..003 (la parte mockeada);
**no** prueba el foco real. Ese report y el `README.md` los producen el agente de
implementación/test y el doc agent respectivamente (este SDD diseña el esquema del
README en §9).

---

## 7. Riesgos / cuestiones abiertas

> Conforme a las reglas duras (LAUNCH §"reglas duras"): las lagunas/contradicciones
> del SRS **no se resuelven inventando requisitos**; se documentan aquí. Donde el
> diseño decide para avanzar, se marca **[decisión de diseño, no requisito]** y se
> traza al ADR-M6-001. Se señala explícitamente lo que **requiere ratificación** del
> orquestador en el checkpoint.

### 7.1 [LAGUNA del SRS — DPI] SRS-06 no exige declarar DPI-awareness — **RATIFICADO 2026-06-25**
SRS-06 no tiene RF de DPI, pero M2/M5 lo necesitan (§5.1). **Resolución
incorporada (ratificada por el orquestador 2026-06-25):** M6 declara PMv2 vía
`ctypes` (`SetProcessDpiAwarenessContext(c_void_p(-4))`, fallback
`shcore.SetProcessDpiAwareness(2)`) como **primera línea de `main()`**, en **ambos**
modos. Es stdlib (sin dependencia nueva). Se marca como **la resolución
orquestador-ratificada de una laguna de SRS-06**, no como requisito inventado.
**Ratificado 2026-06-25** (checkpoint DPI + checkpoint de diseño de M6) como la
cobertura definitiva de la laguna (ADR-M6-001 D-dpi).

### 7.2 [LAGUNA del SRS — imports/`sys.path`] — resuelta (ratificada)
SRS-06 §3 fija `python src/main.py` pero no el mecanismo de imports. **Resolución
(ratificada):** M6 inserta `src/` (dir de `main.py`, vía `__file__`) en `sys.path`
al arrancar; bajo pytest ya lo hace `pyproject.toml`. Imports de hermanos
**perezosos** tras el setup (§5.2, ADR-M6-001 D-path). **[decisión de diseño
ratificada].**

### 7.3 [Cadencia del lazo y de-dup] — **RATIFICADO 2026-06-25**
SRS-06 no especifica la **tasa del lazo** ni cómo evitar re-procesar el mismo sample.
Como M4 usa reloj lógico (= `sample["ts"]`), la **corrección** es independiente de la
cadencia. **Resolución ratificada (2026-06-25, aprobada tal cual se propuso):** (a)
periodo de sondeo derivado de `--fps` (`sleep ≈ 1/fps`); (b) **de-dup por `ts`**: solo
se pasa al `Decider` samples con `ts` nuevo, para no contaminar el buffer de suavizado
con lecturas repetidas (§3.6). **Diseño final**; el dev lo implementa tal cual.

### 7.4 [DECISIÓN — mapeo 1:1 `FocusEvent`→`focus_monitor`]
SRS-06 §6 (AC-001) implica 1:1. **Diseño:** cada `FocusEvent` no nulo produce
**exactamente una** llamada a `focus_monitor(event["target_order"])`; M4 ya evita
eventos redundantes (idempotencia, M4-RF-006). [decisión de diseño, coherente con el
AC; no es laguna].

### 7.5 [LAGUNA del SRS — comportamiento ante calibración ausente] — resuelta
M3 `load_calibration` lanza **`CalibrationError`** (no `FileNotFoundError`) tanto si
el archivo falta como si el esquema es inválido (SDD-M3 §5.6). **Diseño (M6-RF-005):**
en modo normal, capturar `CalibrationError`, imprimir mensaje claro instando a
`--calibrate`, **no abrir la cámara** (orden fail-fast: cargar calibración antes de
construir/arrancar M1), y devolver exit code ≠ 0 (propuesta `2`). Cubre archivo
ausente **y** corrupto con el mismo camino. [traza directa a M6-RF-005].

### 7.6 [Semántica de cierre — extensión SIGTERM/SIGBREAK RATIFICADA 2026-06-25]
M6-RF-003 nombra **Ctrl+C**. **Extensión ratificada por el dueño (2026-06-25):**
además de Ctrl+C, el cierre limpio atiende **SIGTERM** y **SIGBREAK** (Ctrl+Break en
Windows). Se registra como **extensión ratificada del dueño**, no como requisito
inventado. **Diseño (§2.5):** un único camino de cierre — Ctrl+C
(`KeyboardInterrupt`) y SIGTERM/SIGBREAK (manejador registrado vía el seam
`install_signals`, §4.1) convergen en el **mismo** `try/except + finally:
pose.stop()`. `signal.signal` se llama desde el **hilo principal** (`main()`), que es
lo correcto. **Salvedad honesta (Win11):** la entrega de SIGTERM en Windows es
**best-effort** (fiable solo vía `os.kill(pid, SIGTERM)` dentro de Python; Windows no
entrega SIGTERM POSIX ante terminación externa arbitraria); **SIGBREAK** y **Ctrl+C**
son las rutas fiables en consola. `signal` es stdlib (sin dependencia nueva). El
registro es **inyectable/guardado** (seam `install_signals`, no-op en test) para no
perturbar el manejo de señales de pytest (M6-AC-003 determinista). **Cuestión
resuelta.**

### 7.7 [Qué loguear y nivel configurable — flag `--log-level` RATIFICADO 2026-06-25]
M6-RF-004 pide "logging configurable (INFO por defecto) de eventos de foco y
resultado (True/False)". **Diseño:** INFO por defecto vía `logging.basicConfig`;
`FocusEvent` y booleano de M5 (False a WARNING); arranque/cierre informativos.
**Resolución ratificada por el dueño (2026-06-25):** se **añade** el flag
**`--log-level`** (DEBUG/INFO/WARNING/ERROR, default INFO) que **amplía** la CLI del
SRS-06 §3 más allá de sus cinco flags. Se registra como **extensión ratificada del
dueño**, no como requisito inventado. `argparse`/`logging` son stdlib (sin
dependencia nueva). **Cuestión resuelta.**

### 7.8 [DECISIÓN — valores de exit code y ruta de config]
SRS pide solo `≠0`; los valores `0/1/2` (§3.8) son [decisión de diseño]. La ruta de
`config/calibration.json` es **única** = `DEFAULT_CONFIG_PATH` de M3 (no se duplica
en M6) para evitar divergencia. [decisión de diseño].

### 7.9 [DECISIÓN — `--cam-index`/`--fps` aplican también en calibrate]
SRS-06 §3 lista los flags pero no dice que `--cam-index`/`--fps` apliquen al modo
calibrate. **Diseño:** M6 construye el `PoseEstimator(cam_index, fps)` y lo inyecta en
`run_calibration` (cuyo default es construir uno sin args), de modo que la cámara/FPS
elegidos valen en ambos modos. [decisión de diseño, no requisito]; razonable y sin
tocar M3.

### 7.10 [SEGUIMIENTO — distinguir "monitor sin ventana" de "monitor inexistente"]
SDD-M5 §7.5 dejó abierto si M6 debería loguear de forma distinta un `False` por
"monitor sin ventana" vs. "monitor desconectado". **Diseño actual:** ambos producen
`focus_monitor → False` y se loguean como WARNING genérico; M5 no expone la causa.
Distinguirlos exigiría ampliar el contrato de M5. [seguimiento, fuera de alcance de
M6 sin cambiar M5].

---

## 8. Decisiones de diseño significativas → ADR-M6-001

Las siguientes decisiones, por su impacto arquitectónico (afectan a todo el proceso
o a la testabilidad del sistema completo), se registran en
`docs/adr/ADR-M6-001-arranque-dpi-syspath-loop-sincrono-y-seams.md`:

- **D-dpi — DPI Per-Monitor-V2 vía `ctypes` al arrancar (ambos modos, primera
  línea):** cubre la laguna de SRS-06 con la resolución ratificada del orquestador.
  §5.1, §7.1.
- **D-path — `sys.path` en runtime + imports perezosos de los paquetes hermanos:**
  garantiza imports absolutos al lanzarse como programa, sin acoplar a `cwd`. §5.2,
  §7.2.
- **D-loop — lazo síncrono con reloj lógico de M4, de-dup por `ts` (ratificado) y
  mapeo 1:1 `FocusEvent`→`focus_monitor`; cierre unificado Ctrl+C + SIGTERM/SIGBREAK
  (extensión ratificada) por el mismo `finally: pose.stop()`:** un solo hilo (el de
  M1). §2.5, §3.6, §7.3, §7.4, §7.6.
- **D-dispatch — CLI `argparse` y dispatch calibrate-vs-normal, fail-fast en
  calibración ausente:** honra la CLI del SRS-06 §3 más el flag `--log-level`
  (extensión ratificada del dueño 2026-06-25); orden fail-fast. §2.3, §2.4, §3.1, §7.7.
- **D-seams — seams aditivos opcionales con centinela `None` (precedente
  M1/M3/M4/M5):** hacen M6-AC-001..003 ejecutables sin hardware. §4.

---

## 9. README (esquema de contenido para el doc agent)

La DoD (SRS-06 §7) exige `README.md` en la raíz. **Este SDD diseña su esquema**; el
**doc agent** escribirá el archivo (no este SDD, no el agente de implementación de
código). Outline propuesto:

1. **Qué es GazeFocus** — una línea: cambio automático de foco de ventana entre
   monitores según head pose (yaw), un solo proceso en Windows 11.
2. **Requisitos** — Windows 11, webcam, Conda; stack vía `environment.yml`.
3. **Instalación** — `conda env create -f environment.yml`; `conda activate
   gazefocus`. (Sin dependencias fuera de `environment.yml`.)
4. **Calibración** — `python src/main.py --calibrate` (con `--cam-index`/`--fps`
   opcionales); seguir los prompts (mirar cada monitor de izquierda a derecha,
   pulsar Enter); escribe `config/calibration.json`.
5. **Ejecución (modo normal)** — `python src/main.py` (con `--cam-index`, `--fps`,
   `--debounce-ms`, `--dead-band`); requiere calibración previa (si falta, el
   programa lo indica y sale con código ≠ 0).
6. **Cierre** — Ctrl+C (o Ctrl+Break / SIGTERM, best-effort en Windows) para un
   cierre limpio que libera la cámara.
7. **Logs** — qué se registra (eventos de foco y True/False de actuación); nivel por
   `--log-level` (default INFO); un `False` indica que el foco no pegó (degradación
   con gracia, M5).
8. **Aceptación manual del foco real (M5 vía M6)** — apuntar a
   `docs/manual_acceptance.md`: la prueba se lanza **a través del entry point de M6**
   (que declara PMv2). Resumen de escenarios (base, multi-monitor, fallo controlado).
9. **Notas** — todo corre dentro de `conda activate gazefocus`; el foco efectivo en
   background es el único punto frágil (M5) y se valida manualmente.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito / AC | Sección |
|---|---|---|
| Modo `--calibrate` → `run_calibration()` y termina | M6-RF-001 | §2.3, §3.3, §3.5 |
| Modo normal: M1+M3+M4+M5, lazo `read→update→focus` | M6-RF-002 | §2.4, §3.4, §3.6 |
| Cierre limpio Ctrl+C + SIGTERM/SIGBREAK (extensión ratificada) → mismo `finally: pose.stop()` | M6-RF-003 (+ ext. 2026-06-25) | §2.5, §3.4, §7.6 |
| Cierre unificado por señales (seam `install_signals`, Win11 best-effort) | M6-RF-003 (ext.) | §2.5, §4.1, §4.2 |
| Logging INFO de `FocusEvent` y `focus_monitor` True/False + flag `--log-level` (ratificado) | M6-RF-004 (+ ext. 2026-06-25) | §2.6, §3.7, §3.1 |
| Calibración ausente → mensaje + exit code ≠ 0 (fail-fast) | M6-RF-005 | §2.4, §3.8, §7.5 |
| Wiring 1:1 con módulos mockeados | M6-AC-001 | §3.6, §4.2 |
| Sin calibración → exit ≠ 0 + mensaje | M6-AC-002 | §3.8, §4.2, §7.5 |
| Interrupción → `stop()` de M1 | M6-AC-003 | §2.5, §4.2 |
| Seams aditivos (centinela `None`, imports perezosos) | M6-AC-001..003 | §4.1, ADR-M6-001 D-seams |
| DPI Per-Monitor-V2 vía `ctypes` (1ª línea, ambos modos) | (laguna SRS-06; dep. M2/M5) | §5.1, §7.1, ADR-M6-001 D-dpi |
| `sys.path` en runtime + imports perezosos | (laguna SRS-06; LAUNCH §estructura) | §5.2, §7.2, ADR-M6-001 D-path |
| CLI `argparse` (`--cam-index/--fps/--debounce-ms/--dead-band/--calibrate` + `--log-level` ext.) | SRS-06 §3 (+ ext. 2026-06-25) | §3.1, §2.3, §2.4 |
| Manual de foco real lanzado vía entry point de M6 | SRS-05 §6 nota / DoD M5 | §5.3, §6.2 |
| Esquema de `README.md` | SRS-06 §7 DoD | §9 |
