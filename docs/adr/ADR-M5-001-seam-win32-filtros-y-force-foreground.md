# ADR-M5-001 — Seam Win32 inyectable, criterio de filtros de ventana y estrategia de `_force_foreground`

| Campo | Valor |
|---|---|
| Módulo | M5 / actuator |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-23 |
| Fuente de verdad | `spec/SRS-05-actuator.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M5.md` |
| Decide sobre | (D1) forma del seam Win32 inyectable; (D2) criterio exacto de filtros de ventana; (D3) estrategia de `_force_foreground` |

---

## 1. Contexto

El SRS-05 fija el contrato (`focus_monitor`, `pick_window_for_monitor`), exige que
"toda llamada Win32 [esté] detrás de una capa inyectable para permitir mocks"
(§5) y que la mitigación de la restricción de background quede "aislada en una
función única documentada" `_force_foreground` (M5-RF-006). Pero **no define**:

- **La forma del seam Win32.** M2 resolvió su seam con **una** función
  (`_enumerate_raw_monitors`, ADR-M2-001 D1), pero M5 necesita **varias**
  primitivas Win32 relacionadas (`EnumWindows`, `GetWindowRect`,
  `GetWindowPlacement`, `GetWindowText`, `GetWindowLong`, `SetForegroundWindow`,
  `GetForegroundWindow`, `AttachThreadInput`). La forma del seam condiciona toda la
  testabilidad de M5-AC-001..005.
- **Qué cuenta como "ventana de sistema/herramienta"** a excluir (M5-RF-002). El
  SRS lo nombra pero no da criterio operativo (laguna; SDD-M5 §7.1).
- **La técnica concreta de mitigación** del foreground-lock de Windows 11. El SRS
  sugiere `AttachThreadInput` o "secuencia de tecla de sistema" pero deja la
  estrategia abierta; es la **parte frágil** del sistema (SRS-05 §2).

Restricciones duras: Python 3.11, `pywin32`, un solo proceso, entorno conda
`gazefocus`. M5 **solo activa** ventanas (no minimiza/mueve/cierra), **solo ejecuta**
`FocusEvent` (no decide), y consume `get_monitors()` (M2) en el **mismo espacio de
coordenadas** (dependencia de DPI-awareness hacia M6; SDD-M5 §7.4).

---

## 2. Decisión

### D1 — Seam: un objeto/colección de funciones Win32 inyectable (`Win32Facade`) con default de producción

- Toda la dependencia del SO se confina en una **frontera Win32** —un objeto (o
  namespace de funciones) `Win32Facade`— que expone **exactamente** las primitivas
  que M5 usa (lista en SDD-M5 §4.2), mapeadas 1:1 a `pywin32` en la implementación
  productiva.
- Las funciones públicas reciben la frontera como **parámetro inyectable con
  default de producción**, y `get_monitors` (M2) se inyecta por separado:
  ```python
  def focus_monitor(target_order, *, win32=PROD_WIN32, get_monitors=get_monitors) -> bool: ...
  def pick_window_for_monitor(target_order, *, win32=PROD_WIN32, get_monitors=get_monitors) -> "hwnd|None": ...
  ```
- `force_foreground(hwnd)` se expone **dentro** de la misma frontera para poder
  sustituirlo por un **stub no-op** en CI (M5-AC-004) sin ejecutar la mitigación
  real. La implementación productiva de ese método **es** `_force_foreground` (D3).
- Los tests inyectan una `Win32Facade` falsa (datos en memoria) y un `get_monitors`
  falso. **Ningún test importa pywin32 ni requiere ventanas/monitores reales.**
- Es el **mismo patrón** Win32-detrás-de-seam que M2/ADR-M2-001 D1, escalado de
  "una función" a "una fachada" por la cardinalidad de primitivas de M5.

### D2 — Filtros de ventana: base obligatoria + recomendados, conjunto configurable tras la Capa E

> **Ratificado 2026-06-25 (checkpoint del orquestador):** conjunto de exclusión =
> `WS_EX_TOOLWINDOW` + cloaked (DWM) + owner (`GW_OWNER`) + `WS_EX_NOACTIVATE`. La
> discusión de alternativas que sigue queda como justificación histórica.

- **Filtros obligatorios** (Capa E, SDD-M5 §2.2), todos vía la frontera:
  1. `is_window_visible(hwnd)` verdadero.
  2. `get_window_placement(hwnd).showCmd != SW_SHOWMINIMIZED` (no minimizada;
     se usa `GetWindowPlacement` por exigencia del stack SRS-05 §2 y M5-AC-005).
  3. `get_window_text(hwnd)` no vacío tras `strip` (título no vacío).
  4. **No** `WS_EX_TOOLWINDOW` (`get_window_ex_style(hwnd) & WS_EX_TOOLWINDOW == 0`):
     define la base de "ventana de herramienta" a excluir.
- **Filtro recomendado** (configurable, on por defecto si el entorno lo permite):
  excluir ventanas **cloaked** (`is_cloaked(hwnd)` vía `DWMWA_CLOAKED`) para
  descartar ventanas UWP fantasma/suspendidas que `EnumWindows` reporta como
  visibles. Conlleva ampliar la superficie Win32 con `DwmGetWindowAttribute` (no
  listado explícitamente en SRS-05 §2 → anotado como ampliación menor).
- El **conjunto exacto** de exclusiones queda **detrás de la Capa E como criterio
  configurable**, precisamente porque el SRS no lo cierra (laguna, SDD-M5 §7.1).
  Esto permite ajustarlo sin tocar la selección (Capa S) ni el seam.

### D3 — `_force_foreground` aislado: `AttachThreadInput` primario, refuerzos de z-order, tecla como último recurso

- **Toda** la mitigación vive en **una única** función `_force_foreground(hwnd)`
  (M5-RF-006), expuesta vía la frontera para stubbearla en CI.
- **Técnica primaria — `AttachThreadInput`:** adjuntar la cola de entrada del hilo
  de M5 a la del hilo de la ventana en primer plano
  (`GetWindowThreadProcessId(GetForegroundWindow())`), llamar
  `SetForegroundWindow(hwnd)` mientras están adjuntos, y **desadjuntar siempre** en
  un `finally`.
- **Refuerzo de z-order:** `BringWindowToTop(hwnd)` y/o
  `SetWindowPos(hwnd, HWND_TOP, …, SWP_NOMOVE | SWP_NOSIZE)` (solo reordena z; **no
  mueve ni redimensiona**, respeta SRS-05 §5).
- **Variante de último recurso (desactivada por defecto):** secuencia de tecla
  neutra de sistema (p.ej. `ALT` down/up) inmediatamente antes de
  `SetForegroundWindow`, para desbloquear el foreground-lock. Más intrusiva y
  frágil; se habilita solo si las anteriores no bastan en la máquina objetivo.
- **El éxito NO se asume:** la Capa V (`GetForegroundWindow == hwnd`) es el árbitro
  final; si la mitigación no logra el foco, `focus_monitor` devuelve `False`
  limpiamente (M5-RF-005). El sistema degrada con gracia.
- **Validación real = PRUEBA MANUAL** (SDD-M5 §6, `docs/manual_acceptance.md`). **No
  hay PASS automático** para esta función; se ajusta empíricamente sin tocar el
  resto del módulo (justificación del aislamiento).

---

## 3. Alternativas consideradas

### Para D1 (forma del seam)
- **A1. Una sola función seam (estilo M2).** Rechazada: M5 usa ~10 primitivas Win32
  heterogéneas (enumeración, consulta por-ventana, activación, verificación,
  mitigación). Forzarlas en una función las haría artificiales o devolvería un
  blob; la fachada agrupa primitivas cohesivas con nombres claros.
- **A2. Monkeypatch directo de `win32gui.*`.** Rechazada (igual que ADR-M2-001 A1):
  acopla los tests a la forma cruda de pywin32 (handles, estructuras de placement),
  filtra detalles del SO a la suite y es frágil/verbosa.
- **A3. Objeto/colección de funciones inyectable `Win32Facade` (ELEGIDA).**
  Superficie explícita y mínima, sin pywin32 en test, contrato de primitivas
  estable, y `force_foreground` stubbeable de forma natural. Consistente con el
  patrón Win32-detrás-de-seam de M2.
- **A4. Flag global de "modo test".** Rechazada: estado global oculto, anti-patrón
  de testabilidad, contamina producción (igual que ADR-M2-001 A4).

### Para D2 (filtros de ventana)
- **B1. Solo `visible + título + no-minimizada`, sin estilos.** Rechazada: deja
  pasar tool-windows y UWP fantasma, contradiciendo "no ventanas de
  sistema/herramienta" (M5-RF-002) y arriesgando falsos positivos en la selección.
- **B2. `WS_EX_TOOLWINDOW` base + `cloaked` recomendado, configurable (ELEGIDA).**
  Cubre la intención del SRS con un criterio operativo defendible, dejando lo no
  especificado como configurable detrás de la Capa E (porque es laguna del SRS, no
  decisión cerrada).
- **B3. Lista blanca por nombre de clase/proceso.** Rechazada: frágil, acopla a
  apps concretas, no generaliza; contradice el espíritu "no hardcodear" del
  proyecto.
- **B4. Excluir también ventanas con owner y `WS_EX_NOACTIVATE` por defecto.**
  Pospuesta: razonable pero el SRS no lo pide y podría descartar diálogos legítimos;
  se deja como opción configurable, no como default, hasta aclaración del dueño del
  SRS (SDD-M5 §7.1).

### Para D3 (`_force_foreground`)
- **C1. Solo `SetForegroundWindow`, confiando en su retorno.** Rechazada: en
  Windows 11 background, "tiene éxito" sin activar (solo parpadea taskbar). No
  cumple M5-RF-005 (foco efectivo).
- **C2. `AttachThreadInput` + refuerzos de z-order (ELEGIDA como primaria).** Es la
  técnica estándar documentada para sortear el foreground-lock; respeta "solo
  activar". Verificada siempre por la Capa V.
- **C3. Inyección de tecla (`SendInput`/`keybd_event`) como técnica primaria.**
  Rechazada como primaria: la más intrusiva y frágil (introduce input sintético en
  la sesión); se conserva **solo** como variante de último recurso desactivada por
  defecto (C2+C3 combinables empíricamente).
- **C4. `ITaskbarList`/`SetWindowPos(HWND_TOPMOST)` permanente.** Rechazada:
  `HWND_TOPMOST` cambiaría el comportamiento de la ventana (siempre encima), lo que
  excede "solo activar" y altera la ventana del usuario (viola SRS-05 §5).
- **C5. No aislar; distribuir la mitigación en la Capa A.** Rechazada por
  contradecir M5-RF-006 directamente; impediría iterar la heurística frágil sin
  arriesgar el resto.

---

## 4. Consecuencias

### Positivas
- **Testabilidad total sin hardware gráfico:** M5-AC-001..005 corren con datos en
  memoria; CI no necesita ventanas ni monitores físicos (toda la frontera Win32 y
  `get_monitors` se mockean; `force_foreground` se stubbea).
- **Aislamiento de la fragilidad:** la única parte no determinista (mitigación del
  foreground-lock) está confinada en `_force_foreground` y se ajusta empíricamente
  sin tocar selección ni verificación (M5-RF-006 satisfecho de forma estructural).
- **Degradación con gracia:** la verificación por `GetForegroundWindow` convierte un
  foco que no pega en un `False` registrable (M6), no en un crash.
- **Consistencia inter-módulo:** mismo patrón Win32-detrás-de-seam que M2, con
  contrato de primitivas explícito.
- **Filtros desacoplados:** el criterio de exclusión vive detrás de la Capa E y es
  configurable, absorbiendo la laguna del SRS sin recompilar la lógica de selección.

### Negativas / costes
- **Decisiones no presentes en el SRS:** el criterio exacto de filtros (D2) y la
  estrategia de mitigación (D3) son decisiones de diseño, no requisitos; quedan como
  **cuestiones abiertas** para el dueño del SRS (SDD-M5 §7.1, §7.2). Si el SRS las
  define de otro modo, este ADR debe revisarse.
- **Ampliación de superficie Win32:** excluir `cloaked` añade `DwmGetWindowAttribute`,
  no listado explícitamente en SRS-05 §2. Es menor pero debe declararse.
- **Fragilidad residual irreductible:** D3 no garantiza el foco real en toda build
  de Windows 11; solo la prueba manual (SDD-M5 §6) lo confirma. El `m5_check.json`
  automático **no** prueba el foco real.
- **Fachada más amplia que una función:** `Win32Facade` tiene ~10 métodos; el mock
  debe implementarlos (aunque cada AC solo usa un subconjunto, SDD-M5 §4.3).

### Neutras / seguimiento
- **DPI-awareness (SDD-M5 §7.4):** **no** lo resuelve este ADR. El proceso debe
  declararse **Per-Monitor-V2 DPI aware en el arranque**, responsabilidad de **M6 /
  orquestador**, para que `get_monitors` (M2) y `GetWindowRect` (M5) compartan el
  espacio de coordenadas físicas. M5 lo **documenta y asume**; **no** lo fija por su
  cuenta. SRS-06 hoy no tiene un RF para ello → **laguna a cubrir en M6**, señalada
  para el checkpoint.
- **`target_order` inexistente** y **manejo de excepciones de Win32 por handle
  muerto** (SDD-M5 §7.5, §7.6) son decisiones de diseño documentadas, no cerradas
  por el SRS; este ADR no las decide formalmente (las deja al SDD).
- **Z-order vía `EnumWindows`** (SDD-M5 §7.2): si la prueba manual revela
  inestabilidad, conmutar a `GetTopWindow` + `GetWindow(GW_HWNDNEXT)` es un cambio
  acotado a la Capa E; no invalida este ADR.
