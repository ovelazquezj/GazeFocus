# ADR-M6-001 — Arranque del proceso (DPI Per-Monitor-V2 vía `ctypes`, `sys.path` en runtime), lazo síncrono con reloj lógico, dispatch calibrate-vs-normal y seams aditivos

| Campo | Valor |
|---|---|
| Módulo | M6 / orchestrator |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-25 |
| Fuente de verdad | `spec/SRS-06-orchestrator.md` (v1.0), `spec/LAUNCH.md` |
| SDD relacionado | `docs/sdd/SDD-M6.md` |
| Decide sobre | (D-dpi) declarar DPI Per-Monitor-V2 al arrancar; (D-path) resolver `sys.path` en runtime + imports perezosos; (D-loop) lazo síncrono con reloj lógico, de-dup por `ts`, mapeo 1:1; (D-dispatch) CLI y dispatch calibrate-vs-normal con fail-fast; (D-seams) seams aditivos opcionales con centinela `None` |

---

## 1. Contexto

M6 es el **último** módulo: el único proceso que **ensambla** M1→M3→M4→M5 sobre la
topología de M2 (SRS-06 §1). El SRS-06 fija el contrato de E/S (entry point
`src/main.py`, CLI `--cam-index/--fps/--debounce-ms/--dead-band/--calibrate`, §3) y
los RF (M6-RF-001..005), pero **deja abiertas** varias decisiones de **nivel de
proceso** y de orquestación que ningún módulo individual puede tomar:

- **DPI-awareness.** M5 (SDD-M5 §7.4, ADR-M5-001 §4 "Neutras/seguimiento") y M2
  **asumen** que `get_monitors()` y `GetWindowRect` comparten un **mismo espacio
  físico de coordenadas**, lo que exige declarar el proceso **Per-Monitor-V2 DPI
  aware al arrancar**. SRS-06 **no** tiene un RF para ello → **laguna a cubrir en
  M6** (señalada por M5 para este checkpoint).
- **Resolución de imports.** Los módulos usan imports absolutos por nombre de
  paquete (SDD-M3 §1.6, SDD-M4 §1.6). Bajo pytest, `pyproject.toml`
  (`pythonpath=["src"]`) pone `src/` en el path; pero al lanzarse como **programa**
  (`python src/main.py`) hay que garantizar `src/` en `sys.path` en runtime.
- **El lazo.** El SRS describe `read → update → focus` pero no fija la **cadencia**,
  el manejo de **samples repetidos**, ni el cierre.
- **La testabilidad.** SRS-06 §6 exige tres AC **mockeando** todos los módulos: hace
  falta una forma de inyección coherente con el resto del proyecto.

Restricciones duras (SRS-06 §2/§5, LAUNCH §stack): Python 3.11, **un solo proceso**,
**loop síncrono**, conda `gazefocus`, **sin dependencias nuevas**. `ctypes`,
`argparse` y `logging` son **stdlib** (permitidos). M6 **no reimplementa** lógica de
otros módulos; el único hilo del sistema es el de captura de M1 (ADR-M1-001 D1).
Varias decisiones son **arquitectónicas y acopladas**, por lo que se agrupan en un
único ADR (mismo criterio que ADR-M1-001 / ADR-M3-001 / ADR-M4-001 / ADR-M5-001).

---

## 2. Decisión

### D-dpi — Declarar **Per-Monitor-V2** vía `ctypes` como **primera línea** de `main()`, en **ambos** modos

> **Ratificado por el orquestador (checkpoint 2026-06-25):** M6 cubre la laguna de
> SRS-06 declarando PMv2 al arrancar. No es un requisito inventado: es la contraparte
> de la dependencia que M5 ya documentó (SDD-M5 §7.4) y dejó señalada.

- La **primera** acción de `main()` (antes de cualquier llamada Win32 de
  monitor/ventana de M2/M5) declara el awareness por `ctypes`:
  ```python
  ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
  ```
  con **fallback** documentado para Windows más antiguos:
  ```python
  ctypes.windll.shcore.SetProcessDpiAwareness(2)                            # PROCESS_PER_MONITOR_DPI_AWARE
  ```
  y guarda `try/except (AttributeError, OSError)` para no romper en entornos sin esos
  símbolos (p.ej. CI no-Windows con el seam real).
- **Ambos modos** lo aplican: `--calibrate` consulta M2; el modo normal consulta
  M2+M5. La declaración debe ser **lo primero** porque tras la primera consulta de
  monitores/ventanas el SO ya habría fijado el modo del proceso.
- **`ctypes` es stdlib** → **sin** dependencia nueva en `environment.yml`.
- Se expone como seam `set_dpi` (default = la función real) para inyectar un **no-op**
  en test (M6-AC-001..003 OS-agnósticos).
- Es exactamente la declaración que `docs/manual_acceptance.md` (Prerrequisito 2) y
  SDD-M5 §7.4 esperan de M6. La **aceptación manual de foco real de M5 se lanza a
  través del entry point de M6** (que ya fija PMv2), no en un proceso crudo (SDD-M6
  §5.3).

### D-path — Resolver `sys.path` en runtime y hacer **perezosos** los imports de los paquetes hermanos

- `main()`, tras D-dpi y antes de importar los paquetes, inserta el directorio que
  **contiene** los paquetes (`src/`, calculado desde `__file__`:
  `Path(__file__).resolve().parent`) en `sys.path` si no está. Idempotente y robusto
  al `cwd`; no hay rutas absolutas hardcodeadas.
- Los imports de M1–M5 son **perezosos** (dentro de las factorías de producción de
  los seams), de modo que: (a) la declaración DPI es genuinamente la primera acción
  Win32; (b) el `sys.path` ya está resuelto cuando se importan los paquetes; (c) un
  test con todos los seams inyectados **no importa** `cv2`/`mediapipe`/`pywin32`
  (wiring hermético).
- Bajo pytest, `pyproject.toml` ya pone `src/` en el path; la inserción de M6 es
  idempotente y no interfiere.

### D-loop — Lazo **síncrono** (hilo principal), reloj **lógico** de M4, **de-dup por `ts`** (ratificado), mapeo **1:1** `FocusEvent`→`focus_monitor`, cierre **unificado** Ctrl+C + SIGTERM/SIGBREAK por `finally`

- **Un solo proceso, lazo síncrono** en el hilo principal; el único hilo del sistema
  sigue siendo el de captura de M1 (interno a `PoseEstimator`). M6 **no** añade hilos
  (SRS-06 §2, LAUNCH §prohibido microservicios/hilos como arquitectura).
- **Reloj lógico:** M4 decide con `sample["ts"]` (ADR-M4-001 D-clock), así que la
  **corrección** del debounce es independiente de la cadencia del lazo. M6 **no**
  necesita reloj de pared para decidir; solo `sleep_fn` para la cadencia (inyectable).
- **De-dup por `ts` (ratificado 2026-06-25):** `M1.read()` devuelve siempre el último
  sample; si el lazo sondea más rápido que M1, M6 solo pasa al `Decider` samples con
  `ts` **nuevo**, evitando contaminar el buffer de suavizado con lecturas repetidas.
  Cadencia ratificada: `sleep ≈ 1/fps`.
- **Mapeo 1:1:** cada `FocusEvent` no nulo → **exactamente una** llamada a
  `focus_monitor(event["target_order"])` (M6-AC-001). M4 ya evita eventos
  redundantes (idempotencia, M4-RF-006).
- **Cierre limpio (M6-RF-003 + extensión ratificada 2026-06-25):** Ctrl+C
  (`KeyboardInterrupt`) **y** SIGTERM/SIGBREAK (Ctrl+Break) convergen en el **mismo**
  `try/except KeyboardInterrupt` + `finally: pose.stop()` (idempotente: join del hilo,
  release de cámara, close del detector). `main()` registra los manejadores de señal
  desde el **hilo principal** vía el seam `install_signals` (default = registro real;
  no-op en test); el manejador relanza `KeyboardInterrupt` (o marca una bandera que el
  lazo consulta) para reutilizar la **misma** ruta de cierre. **Salvedad honesta
  (Win11):** la entrega de **SIGTERM** en Windows es **best-effort** (fiable solo vía
  `os.kill(pid, SIGTERM)` dentro de Python; Windows no entrega SIGTERM POSIX ante
  terminación externa arbitraria); **SIGBREAK** y **Ctrl+C** son las rutas fiables en
  consola. `signal` es stdlib (sin dependencia nueva). Exit code `0` al cierre limpio.
  Es **extensión ratificada del dueño**, no requisito inventado.

### D-dispatch — CLI `argparse` y dispatch **calibrate-vs-normal**, con **fail-fast** en calibración ausente

- `argparse` con los cinco flags del SRS-06 §3 **más** el flag **`--log-level`**
  (DEBUG/INFO/WARNING/ERROR, default INFO) — **extensión ratificada del dueño
  2026-06-25** que amplía la CLI, no requisito inventado; defaults que **espejan** los
  de cada módulo (cam 0, fps 15, debounce 500, dead-band None ⇒ usar el del mapa).
  Cualquier OTRO flag no especificado/no ratificado sigue fuera de alcance.
- `--calibrate` → `run_calibration()` (M3) y **termina** (M6-RF-001); el modo normal
  hace `load_calibration → Decider → PoseEstimator.start → lazo`.
- **Fail-fast:** en modo normal se **carga la calibración antes** de construir/arrancar
  la cámara. Si falta o es inválida (`CalibrationError` de M3, que cubre archivo
  ausente **y** esquema corrupto), M6 imprime un mensaje claro instando a
  `--calibrate` y sale con exit code ≠ 0 (M6-RF-005), **sin** abrir la webcam.
- `--cam-index`/`--fps` se reenvían a calibración construyendo el `PoseEstimator` en
  M6 e inyectándolo en `run_calibration` (su default construye uno sin args).

### D-seams — Seams **aditivos opcionales** con **centinela `None`** y default de producción

- M6 expone los componentes inyectables (`set_dpi`, `ensure_path`, `install_signals`,
  `pose_estimator`, `get_monitors_fn`, `load_calibration_fn`, `run_calibration_fn`,
  `decider`, `focus_fn`, `sleep_fn`, `max_iterations`) como **kwargs opcionales** de
  `main()`, con default **`None`** (→ producción) salvo `sleep_fn`/`max_iterations`.
- Patrón **centinela `None`** (como M1 `frame_source=None`, M3 `pose_estimator=None`):
  la implementación de producción se construye/importa **dentro** de `main()` tras
  D-dpi y D-path, manteniendo los imports perezosos.
- Hace **M6-AC-001..003 ejecutables sin webcam ni monitores** (wiring 1:1, exit≠0 sin
  calibración, `stop()` ante interrupción). Coherente con la inyección aditiva de
  M1/M2/M3/M4/M5.

---

## 3. Alternativas consideradas

### Para D-dpi (DPI-awareness)
- **A1. PMv2 vía `ctypes` al arrancar, en M6 (ELEGIDA).** Stdlib, sin dependencia
  nueva; es el nivel correcto (proceso, no módulo); cubre la laguna que M5 dejó
  señalada.
- **A2. Manifiesto de aplicación (DPI aware en el `.exe`/manifest).** *Rechazada:* el
  proyecto se lanza como `python src/main.py` (no hay `.exe` propio); el manifiesto
  sería el del intérprete, no controlable de forma portable.
- **A3. Que M5 declare el DPI por su cuenta.** *Rechazada (y ya rechazada por M5):*
  declarar el awareness afecta a **todo el proceso**; es decisión de nivel de
  aplicación, no de módulo (SDD-M5 §1.4, §7.4). M5 es DPI-free por diseño.
- **A4. No declarar DPI (system-DPI aware por defecto).** *Rechazada:* en máquinas con
  escalado per-monitor mixto, la selección por centro de M5 fallaría
  **silenciosamente** (SDD-M5 §7.4). Inaceptable.

### Para D-path (`sys.path`)
- **B1. Insertar `src/` desde `__file__` + imports perezosos (ELEGIDA).** Robusto al
  `cwd` y al modo de lanzamiento; mantiene el wiring hermético en test.
- **B2. Confiar en que `python src/main.py` ya pone `src/` en `sys.path[0]`.**
  *Rechazada como única garantía:* es cierto para ese invocación concreta, pero frágil
  ante `python -m`, `cwd` distinto, empaquetado o ejecución embebida; el SRS pide
  robustez de runtime.
- **B3. Convertir el proyecto en paquete instalable (`pip install -e .`).**
  *Rechazada:* añade un paso de instalación y se sale del flujo "conda + `python
  src/main.py`" del SRS-06 §2; no se quiere cambiar el modelo de despliegue.
- **B4. Imports relativos / reestructurar a un paquete raíz.** *Rechazada:* obligaría a
  tocar M1–M5 (imports absolutos ya establecidos); M6 no debe modificar otros módulos.

### Para D-loop (lazo)
- **C1. Lazo síncrono, reloj lógico, de-dup por `ts`, 1:1, `finally` (ELEGIDA).**
  Cumple "un proceso, loop síncrono"; determinismo heredado de M4; evita contaminar
  el suavizado; cierre garantizado.
- **C2. Sin de-dup (alimentar cada `read()` al `Decider`).** *Rechazada:* sondear más
  rápido que M1 inyectaría yaws duplicados en el buffer de suavizado, sesgando la
  media móvil; el reloj lógico no lo corrige (es espacial, no temporal).
- **C3. Lazo dirigido por eventos / callback desde el hilo de M1.** *Rechazada:*
  introduciría acoplamiento de hilos y callbacks (más allá del hilo de captura de M1);
  contradice "loop síncrono" del SRS-06 §2.
- **C4. Reloj de pared inyectable para la cadencia y la decisión.** *Rechazada para la
  decisión:* M4 ya usa reloj lógico (`ts`); una segunda fuente de tiempo rompería el
  determinismo (ADR-M4-001 D-clock). Solo se inyecta `sleep_fn` para la **cadencia**.
- **C5. Solo Ctrl+C, sin manejo de SIGTERM/SIGBREAK.** *Superada por ratificación
  (2026-06-25):* era el diseño mínimo (cubre el "Ctrl+C" literal de M6-RF-003); el
  dueño ratificó **extenderlo** a SIGTERM/SIGBREAK por el **mismo** `finally`, con la
  salvedad best-effort de SIGTERM en Windows. La sub-alternativa "registrar señales
  sin seam" (perturbaría el manejo de señales de pytest) se descarta a favor del seam
  `install_signals` (no-op en test).

### Para D-dispatch (CLI y dispatch)
- **D1. `argparse` con los 5 flags del SRS + fail-fast (ELEGIDA).** Honra la CLI
  literal; fail-fast evita abrir la cámara para abortar.
- **D2. Añadir flags extra (`--log-level`, `--config-path`, etc.).** *Parcialmente
  adoptada:* la CLI del SRS-06 §3 es cerrada, por lo que añadir superficie **no
  ratificada** sería inventar requisitos (LAUNCH §"no inventar requisitos"). El dueño
  **ratificó (2026-06-25)** añadir **`--log-level`** como extensión; `--config-path` y
  cualquier otro flag **siguen rechazados** salvo ratificación (SDD-M6 §7.7).
- **D3. Cargar calibración después de abrir la cámara.** *Rechazada:* abriría la
  webcam para luego abortar si falta el JSON; peor UX y recursos. Fail-fast es
  superior y cumple M6-RF-005 igual.

### Para D-seams (inyección)
- **E1. Kwargs opcionales con centinela `None` y default de producción (ELEGIDA).**
  Coherente con M1/M3 (centinela `None`) y con la "additive optional param"
  ratificada del proyecto; mantiene imports perezosos; hace los AC headless.
- **E2. Defaults = funciones reales en la firma (estilo M4/M5
  `get_monitors=get_monitors`).** *Considerada:* válida, pero forzaría importar los
  paquetes en el **top-level** de `main.py`, rompiendo el orden DPI→`sys.path`→imports
  y el wiring hermético. Por eso se prefiere el centinela `None`.
- **E3. Monkeypatch de los módulos en los tests.** *Rechazada (igual que en los ADR
  previos):* frágil, parchea globals, acopla los tests a rutas de import.
- **E4. Contenedor de inyección de dependencias / framework.** *Rechazada:*
  sobreingeniería para un único entry point; añadiría conceptos no necesarios.

---

## 4. Consecuencias

### Positivas
- **Espacio de coordenadas consistente para M2/M5** garantizado por la declaración
  PMv2 al arranque (D-dpi); cierra la dependencia que M5 dejó abierta (SDD-M5 §7.4).
- **Robustez de lanzamiento:** los imports absolutos funcionan como programa y bajo
  pytest (D-path), sin instalar el proyecto ni depender del `cwd`.
- **Determinismo y estabilidad del lazo:** reloj lógico de M4 + de-dup por `ts` +
  mapeo 1:1; cierre de recursos garantizado por `finally` (D-loop, M6-RF-003).
- **Testabilidad total sin hardware:** M6-AC-001..003 corren con seams en memoria;
  ni webcam, ni Win32, ni disco, ni `ctypes` reales (D-seams). Wiring hermético (no
  importa `cv2`/`mediapipe`/`pywin32`).
- **Sin dependencias nuevas:** todo con stdlib (`ctypes`/`argparse`/`logging`) + los
  cinco módulos (SRS-06 §2/§5 respetado).
- **Coherencia inter-módulo:** misma filosofía de seams aditivos que M1–M5.

### Negativas / costes
- **Decisiones no presentes en el SRS-06:** la declaración DPI (D-dpi) y la
  resolución de `sys.path` (D-path) cubren **lagunas** del SRS; quedan **a ratificar**
  como tales (SDD-M6 §7.1, §7.2). Si el dueño del SRS las define de otro modo, este
  ADR debe revisarse.
- **Acoplamiento al modo de lanzamiento `python src/main.py`:** D-path asume esa
  invocación como principal; otros modos (embebido) requerirían revisar el cálculo de
  `__file__`.
- **Cadencia del lazo** (`≈ 1/fps`) y la **de-dup por `ts`** quedan **ratificadas**
  (2026-06-25, SDD-M6 §7.3). Los **valores de exit code** siguen siendo [decisión de
  diseño] (SDD-M6 §7.8), no requisito; a ratificar (menor).
- **`ctypes` directo es de bajo nivel:** la constante `-4` y el fallback deben
  documentarse (hecho, §D-dpi); un cambio de API de Windows obligaría a revisar la
  llamada.

### Neutras / seguimiento
- **Foco real (M5) sigue siendo manual:** M6 es el vehículo de lanzamiento de la
  prueba (declara PMv2), pero el éxito del cambio de foco no se auto-PASS-ea; vive en
  `docs/manual_acceptance.md` (SDD-M6 §6.2).
- **Logging:** el nivel se fija con el flag **`--log-level`** (default INFO; extensión
  ratificada del dueño 2026-06-25, SDD-M6 §7.7). `False` de foco a WARNING.
- **Distinción "monitor sin ventana" vs. "monitor inexistente"** en el log requeriría
  ampliar el contrato de M5 (SDD-M5 §7.5); fuera de alcance de M6 (SDD-M6 §7.10).
- **Cierre por señales:** Ctrl+C + SIGTERM/SIGBREAK convergen en el mismo `finally`
  (extensión ratificada del dueño 2026-06-25, SDD-M6 §2.5/§7.6); SIGTERM es
  **best-effort** en Win11. Registro vía seam `install_signals` (no-op en test).

---

## 5. Resumen de decisiones

| ID | Decisión | Alternativa principal rechazada |
|---|---|---|
| D-dpi | PMv2 vía `ctypes` (`SetProcessDpiAwarenessContext(c_void_p(-4))`, fallback `shcore.SetProcessDpiAwareness(2)`) como **primera línea** de `main()`, ambos modos. **(cubre laguna SRS-06, ratificado)** | Manifiesto / que M5 lo declare / no declarar (falla silenciosa con DPI mixto). |
| D-path | Insertar `src/` (desde `__file__`) en `sys.path` en runtime + imports perezosos de los paquetes. | Confiar en `sys.path[0]` de `python src/main.py` / instalar el proyecto / imports relativos. |
| D-loop | Lazo síncrono (hilo principal), reloj lógico de M4, de-dup por `ts` (ratif.), mapeo 1:1; cierre unificado Ctrl+C + SIGTERM/SIGBREAK (ratif.) por `finally`, seam `install_signals`. | Sin de-dup / lazo por eventos con hilos / reloj de pared para decidir / solo Ctrl+C sin señales. |
| D-dispatch | `argparse` con los 5 flags del SRS-06 §3 + `--log-level` (ratif.); dispatch calibrate-vs-normal; fail-fast en calibración ausente. | Más flags no ratificados (inventar superficie) / cargar calibración tras abrir la cámara. |
| D-seams | Kwargs opcionales aditivos con centinela `None` y default de producción (imports perezosos). | Defaults = funciones reales en la firma / monkeypatch / contenedor DI. |

---

## 6. Pendiente de confirmación del orquestador

> **Actualización 2026-06-25 (checkpoint humano):** ratificados (a) la **cadencia del
> lazo + de-dup por `ts`** (D-loop), (b) la extensión del **cierre a SIGTERM/SIGBREAK**
> además de Ctrl+C (D-loop), y (c) la **adición del flag `--log-level`** (D-dispatch).
> Quedan abiertos solo los puntos marcados abajo.

- **D-dpi (PRINCIPAL):** ratificar que M6 cubre la **laguna de DPI de SRS-06**
  declarando PMv2 vía `ctypes` (`-4`, fallback `shcore(2)`) como primera línea de
  `main()` en ambos modos (SDD-M6 §7.1).
- **D-path:** ratificar la inserción de `src/` en `sys.path` en runtime + imports
  perezosos (SDD-M6 §7.2). *(Resolución ya ratificada en el encargo; se confirma.)*
- **D-loop:** ✅ **ratificado 2026-06-25** — cadencia `≈ 1/fps`, de-dup por `ts`, mapeo
  1:1, y cierre unificado Ctrl+C + SIGTERM/SIGBREAK (best-effort en Win11) (SDD-M6
  §7.3, §7.4, §7.6).
- **D-dispatch:** el **fail-fast** y los **valores de exit code** (`0/1/2`) siguen como
  decisión de diseño a ratificar (SDD-M6 §3.8, §7.9); el flag **`--log-level`** quedó
  ✅ **ratificado 2026-06-25** (SDD-M6 §7.7).
