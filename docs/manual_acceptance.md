# Aceptacion MANUAL de M5 (actuator) — cambio de foco real en Windows 11

| Campo | Valor |
|---|---|
| Documento | Aceptacion manual (procedimiento + registro) |
| Modulo | M5 / actuator |
| Version | 1.0 |
| Fuente de verdad | `spec/SRS-05-actuator.md` (v1.0), `docs/sdd/SDD-M5.md` §6.2, `docs/adr/ADR-M5-001-...md` (D3) |
| API referida | `src/actuator/focus.py` (`focus_monitor`, `pick_window_for_monitor`, `_force_foreground`, flag `_FORCE_FOREGROUND_USE_ALT_KEY`) |
| Dependencia de arranque | M6 / orquestador (DPI Per-Monitor-V2, ver Prerrequisitos) |
| Estado | Pendiente de ejecucion en maquina objetivo |

---

## 1. Objetivo y proposito

Este documento es la **prueba de aceptacion MANUAL** de M5, dedicada exclusivamente
a verificar que el **cambio de foco real** funciona en una sesion interactiva de
Windows 11; es decir, que la mitigacion aislada `_force_foreground` (SDD-M5 §5,
ADR-M5-001 D3) **vence el foreground-lock real** del sistema operativo y trae
efectivamente la ventana objetivo al primer plano.

Esa verificacion **NO esta cubierta por CI** ni por ninguna prueba automatizada:
requiere ventanas reales, monitores reales y una sesion de escritorio interactiva.
Windows 11 restringe `SetForegroundWindow` desde procesos en background, y si la
mitigacion lo vence o no depende de la build de Windows, de las politicas de
foreground-lock y del estado de la sesion; es **no determinista entre maquinas**
(SDD-M5 §5.4). Por eso su validacion es necesariamente manual.

Este documento es a la vez (a) el **PROCEDIMIENTO** que se ejecuta en la maquina
objetivo y (b) el **REGISTRO** del "PASS manual" que la **Definicion de Hecho del
SRS-05 §7 (DoD)** exige para dar M5 por terminado. Sin este registro relleno y en
PASS, M5 no cumple su DoD aunque el report automatico este verde.

---

## 2. Prerrequisitos

Antes de ejecutar cualquier escenario:

1. **Entorno conda activo.** `conda activate gazefocus` (Python 3.11, pywin32; el
   entorno definido por M0).
2. **DPI Per-Monitor-V2 declarado por M6 en el ARRANQUE.** El proceso DEBE
   ejecutarse **Per-Monitor-V2 DPI aware**. Esta declaracion la realiza **M6 /
   orquestador al iniciar** mediante `ctypes`
   (`SetProcessDpiAwarenessContext(-4)`), **NO M5**: declarar el DPI-awareness
   afecta a todo el proceso y es una decision de nivel de aplicacion, no de modulo
   (SDD-M5 §1.4, §7.4; ADR-M5-001 §4 "Neutras/seguimiento"; ratificado en el
   checkpoint del orquestador 2026-06-25). M5 es DPI-free y **asume** el espacio
   compartido.
3. **La prueba se ejecuta A TRAVES del entry point de M6.** Como la declaracion
   PMv2 vive en M6, esta aceptacion manual se lanza **a traves del punto de entrada
   de M6** (que fija PMv2 al arrancar), no invocando `focus_monitor` en un proceso
   crudo sin PMv2.
   - **Nota temporal:** M6 es el ultimo modulo del proyecto y **aun no existe**.
     Por tanto, esta corrida manual se realiza **una vez M6 exista y se lance por
     su entry point**. Hasta entonces el procedimiento queda documentado y el
     registro (seccion 4) permanece vacio.
4. **Por que importa el DPI.** La consistencia DPI es lo que hace que los `rect`
   de los monitores de M2 (`get_monitors()`) y los `GetWindowRect` de las ventanas
   compartan **un mismo espacio fisico de coordenadas**. Si M6 no declara PMv2 al
   inicio, en maquinas con escalado mixto la seleccion por centro (Capa S) puede
   elegir la ventana equivocada **silenciosamente** (SDD-M5 §7.4). El espacio
   compartido es precondicion de correccion de M5.
5. **Maquina objetivo.** Al menos la laptop Windows 11 objetivo. Para el escenario
   multi-monitor se necesitan **2 o mas monitores** fisicos.
6. **Ventanas elegibles (conjunto de exclusion ratificado).** Conviene saber que
   ventanas pueden recibir foco durante los escenarios. **Ratificado 2026-06-25**
   (checkpoint del orquestador, resuelve la laguna SRS-05/SDD-M5 §7.1, ADR-M5-001
   D2): una ventana candidata DEBE ser **visible**, **no minimizada** y tener
   **titulo no vacio**, y NO debe ser:
   - `WS_EX_TOOLWINDOW` (ventana de herramienta),
   - `WS_EX_NOACTIVATE` (no activable por el usuario),
   - **owned** (`GW_OWNER != 0`: dialogos/popups propiedad de otra ventana),
   - **cloaked** (ventana UWP fantasma/suspendida, via DWM).

   Las ventanas que no cumplan estos criterios **no** aparecen como candidatas y,
   por tanto, no recibiran el foco. Usar aplicaciones normales (Bloc de notas,
   navegador, etc.) para los escenarios garantiza que son elegibles.

---

## 3. Procedimiento

> Adaptado del procedimiento de 6 pasos de SDD-M5 §6.2. La API publica que se
> dispara es `focus_monitor(target_order)` (devuelve `bool`); para inspeccionar la
> seleccion sin activar nada se puede usar `pick_window_for_monitor(target_order)`
> (devuelve `hwnd | None`, sin efecto sobre el foco). Ambas se invocan desde un
> script/REPL de prueba lanzado **dentro del proceso de M6** (PMv2 ya declarado),
> con el proceso de M5 actuando en background.

### Paso 1 — Preparacion

1. `conda activate gazefocus`.
2. Lanzar el proceso a traves del **entry point de M6** (que declara PMv2 al
   arrancar; ver Prerrequisitos 2-3).
3. Confirmar que se dispone del medio para invocar `focus_monitor(...)` /
   `pick_window_for_monitor(...)` (script o REPL de prueba) mientras el proceso
   esta en background.

### Paso 2 — Escenario base (1 monitor)

1. Abrir **2 ventanas de aplicaciones reales** (p.ej. Bloc de notas y un
   navegador), con **una de ellas al frente**.
2. Con el proceso de M5 en **background**, disparar `focus_monitor(0)`.
3. **Verificar visualmente** que la ventana esperada (la que NO estaba al frente,
   si su centro cae en el monitor 0) queda **activa en primer plano**, y que la
   llamada devolvio **`True`**.
4. Anotar resultado en el registro (seccion 4).

### Paso 3 — Escenario multi-monitor

1. Con **2 o mas monitores**, colocar **una ventana distinta (centrada)** en cada
   monitor.
2. Disparar `focus_monitor(order)` para cada `order` (0, 1, ...).
3. Verificar que se activa la ventana del **monitor correcto** en cada caso. Este
   escenario valida la **coincidencia del espacio de coordenadas M2 <-> M5**: si el
   DPI compartido (Prerrequisitos) no estuviera bien, aqui se activaria la ventana
   del monitor equivocado.
4. Anotar cada `order` por separado en el registro.

### Paso 4 — Escenario de fallo controlado

1. Elegir (o dejar) un monitor **sin ninguna ventana elegible** (segun el conjunto
   de exclusion de Prerrequisitos 6).
2. Disparar `focus_monitor(order)` para ese monitor.
3. Verificar que devuelve **`False`**, **sin lanzar excepcion** y **sin ningun
   cambio de foco** (M5-RF-004). Tambien es valido disparar un `order` inexistente
   (monitor desconectado): debe comportarse igual (False limpio, §7.5).
4. Anotar en el registro.

### Paso 5 — Bucle de iteracion de la mitigacion

Aplica **solo si** en los Pasos 2 o 3 el foco **no pega** (la ventana no queda al
frente o `focus_monitor` devuelve `False` pese a haber candidata valida). Este es
el bucle empirico que justifica el aislamiento de la fragilidad (SDD-M5 §5.4):

1. Ajustar **UNICAMENTE** `_force_foreground` en `src/actuator/focus.py` (NUNCA la
   seleccion R/E/S ni la verificacion V). Estrategia por orden (SDD-M5 §5.3,
   ADR-M5-001 D3):
   - **Primero:** confiar en la combinacion por defecto = **(1) `AttachThreadInput`
     + (2) refuerzo de z-order** (`BringWindowToTop` / `SetWindowPos(HWND_TOP)` con
     `SWP_NOMOVE | SWP_NOSIZE`). Es la tecnica primaria y respeta "solo activar".
   - **Solo si lo anterior no basta** en la maquina objetivo: habilitar la variante
     de **ultimo recurso** poniendo el flag de modulo
     `_FORCE_FOREGROUND_USE_ALT_KEY = True` (secuencia de tecla de sistema ALT
     down/up antes de `SetForegroundWindow`). Es la mas intrusiva y fragil; queda
     **desactivada por defecto**.
2. Repetir el escenario afectado tras cada ajuste.
3. **Registrar que variante funciono** finalmente en la maquina objetivo (columna
   correspondiente del registro).

> Restriccion dura respetada por todas las variantes: ninguna minimiza, mueve,
> cierra ni redimensiona ventanas (solo activa y reordena z); cumple SRS-05 §5.

### Paso 6 — Registro

Anotar en la tabla de la seccion 4: build de Windows, resultado por escenario,
valor de retorno de `focus_monitor`, la variante de `_force_foreground` que
funciono, y el veredicto **PASS/FAIL**. Este registro relleno es el **"PASS
manual"** que la DoD del SRS-05 §7 exige.

---

## 4. REGISTRO DE RESULTADOS (rellenar en la corrida real)

> Tabla a completar por quien ejecute la prueba manual en la maquina objetivo.
> Se deja **vacia** (placeholders `<...>`). Anadir tantas filas como escenarios /
> `order` se prueben. La variante de mitigacion sugerida: `AttachThreadInput+zorder`
> (por defecto) o `AttachThreadInput+zorder+ALT` (con `_FORCE_FOREGROUND_USE_ALT_KEY=True`).

| Build de Windows | Escenario | Esperado | Observado | Retorno `focus_monitor` | Variante `_force_foreground` que funciono | PASS/FAIL |
|---|---|---|---|---|---|---|
| `<build, p.ej. 11 23H2 22631.xxxx>` | Base (1 monitor) | Ventana esperada al frente, `True` | `<...>` | `<True/False>` | `<por defecto / +ALT>` | `<PASS/FAIL>` |
| `<build>` | Multi-monitor `order=0` | Ventana del monitor 0 activa | `<...>` | `<True/False>` | `<...>` | `<PASS/FAIL>` |
| `<build>` | Multi-monitor `order=1` | Ventana del monitor 1 activa | `<...>` | `<True/False>` | `<...>` | `<PASS/FAIL>` |
| `<build>` | Fallo controlado (monitor sin ventana) | `False`, sin excepcion, sin cambio de foco | `<...>` | `<False>` | `n/a` | `<PASS/FAIL>` |
| `<build>` | `order` inexistente (monitor desconectado) | `False`, sin excepcion | `<...>` | `<False>` | `n/a` | `<PASS/FAIL>` |

**Veredicto global del PASS manual:** `<PASS / FAIL>` — Fecha: `<YYYY-MM-DD>` —
Responsable: `<nombre>`.

---

## 5. Nota: no hay PASS automatico para el foco real

El report automatico `artifacts/reports/m5_check.json` (SRS-05 §7, §8) refleja
**unicamente** el estado de los criterios **M5-AC-001..005**, que estan
**mockeados** (toda la frontera Win32 y `get_monitors` sustituidos por datos en
memoria; `_force_foreground` reemplazado por un stub no-op). Ese JSON **no prueba**
que el foco cambie de verdad en Windows 11.

El **exito real del cambio de foco** vive **EXCLUSIVAMENTE en el registro manual de
la seccion 4 de ESTE documento**, no en `m5_check.json`. **No existe ningun
auto-PASS** para la mitigacion real `_force_foreground`: su unica evidencia valida
es esta prueba manual, registrada y en PASS, conforme a la DoD del SRS-05 §7.
