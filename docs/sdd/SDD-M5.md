# SDD-M5 — Win32 Focus Actuator (módulo M5 / actuator)

| Campo | Valor |
|---|---|
| Documento | SDD (Software Design Description) |
| Módulo | M5 / actuator |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-05-actuator.md` (v1.0, DRAFT) |
| Dependencias DONE | M2 (`get_monitors()`, SDD-M2). Consume `FocusEvent` de M4 (SRS-04). |
| Dependencia de arranque | M6 / orquestador (DPI-awareness Per-Monitor-V2, ver §7.4) |
| Consumido por | M6 (orquestador) |
| ADR relacionado | `docs/adr/ADR-M5-001-seam-win32-filtros-y-force-foreground.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción ni
> describe la implementación final de `src/actuator/focus.py`, únicamente su
> contrato, arquitectura, seams de prueba y decisiones. El artefacto de software
> lo produce el agente de implementación, no este SDD. Las firmas, nombres y
> estructuras que aparecen son **contrato de diseño**.
>
> M5 es la **parte frágil** del sistema: Windows 11 restringe
> `SetForegroundWindow` desde procesos en background. La mitigación de esa
> restricción se aísla en una única función (`_force_foreground`, §5) y su
> validación real es **manual** (§6), no automatizable en CI.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el componente que, dado un `FocusEvent` ya decidido por M4 (que contiene
un `target_order: int`), **identifica la ventana de aplicación desplegada en ese
monitor** y le **da el foco de entrada** del usuario, manejando la restricción de
Windows 11 sobre `SetForegroundWindow` desde background (SRS-05 §1, §2).

M5 **solo ejecuta** `FocusEvent` recibidos: **no decide cuándo** cambiar el foco
(eso es M4), **no minimiza, no mueve, no cierra** ventanas; **solo activa**
(SRS-05 §5). Toda llamada Win32 vive detrás de una capa inyectable (§4).

### 1.2 Alcance — trazabilidad a requisitos funcionales (SRS-05 §4)

| Requisito (SRS-05 §4) | Cubierto por (sección de este SDD) |
|---|---|
| **M5-RF-001** Resolver el `rect` del monitor `target_order` desde `get_monitors()`. | §2.1 (Capa R), §3.2, §3.4 |
| **M5-RF-002** Enumerar ventanas top-level visibles (filtros: visible, no minimizada, título no vacío, no sistema/herramienta). | §2.2 (Capa E), §3.5, §7.1 |
| **M5-RF-003** Seleccionar la ventana del monitor: mayor z-order cuyo **centro** cae en el rect (primario); empate → mayor área de intersección. | §2.3 (Capa S), §3.3, §3.6 |
| **M5-RF-004** Si no hay candidata, `focus_monitor` devuelve `False` sin error. | §2.5, §3.1, §7.5 |
| **M5-RF-005** Dar foco con `SetForegroundWindow` + mitigación; devolver `True` solo si la ventana objetivo quedó efectivamente en primer plano (verificar con `GetForegroundWindow`). | §2.4 (Capa A/V), §3.1, §5 |
| **M5-RF-006** Aislar la mitigación en una función única documentada `_force_foreground(hwnd)`. | §5, ADR-M5-001 (D3) |

### 1.3 Alcance — trazabilidad a criterios de aceptación (SRS-05 §6)
El diseño está construido para que estos criterios sean verificables **sin
hardware gráfico ni múltiples monitores**, gracias al seam Win32 de §4. La capa
Win32 completa se mockea; lo único no cubierto por CI es la mitigación real
(§5, §6).

| Criterio (SRS-05 §6) | Habilitado por | Mocks que usa (§4.3) |
|---|---|---|
| **M5-AC-001** `pick_window_for_monitor(1)` devuelve la hwnd con centro en monitor 1. | §2.3, §3.3 | `get_monitors`, `enum_windows`, `get_window_rect` |
| **M5-AC-002** Sin ventanas en el monitor objetivo → `focus_monitor` devuelve `False`. | §2.5, §3.1 | `get_monitors`, `enum_windows`, `get_window_rect` |
| **M5-AC-003** Dos ventanas solapando el monitor → gana la de mayor z-order. | §2.3, §3.3, §3.6 | `enum_windows` (orden), `get_window_rect` |
| **M5-AC-004** `SetForegroundWindow`/`GetForegroundWindow` mockeados: éxito → `True`, fallo → `False`. | §2.4, §3.1 | `set_foreground_window`, `get_foreground_window`; `_force_foreground` stub |
| **M5-AC-005** Ventana sin título / minimizada es excluida de candidatos. | §2.2, §3.5 | `enum_windows`, `get_window_placement`, `get_window_text` |

### 1.4 Fuera de alcance (restricciones, SRS-05 §5)
- M5 **no decide** cuándo cambiar de foco; consume `FocusEvent` de M4 ya emitidos.
- M5 **no** minimiza, mueve ni cierra ventanas; solo **activa**.
- M5 **no** declara el DPI-awareness del proceso (afectaría a todo el proceso):
  lo **documenta como requisito** y lo delega a M6 (§7.4). Asume coordenadas
  consistentes con M2.
- M5 **no** persiste estado ni escribe a disco; es una acción idempotente sobre
  el estado actual del SO.

---

## 2. Vista de componentes

`focus_monitor(target_order)` se descompone en una tubería de **cinco capas** con
responsabilidades disjuntas. Solo las capas marcadas **[Win32]** tocan pywin32 /
M2; el resto es lógica pura. La frontera **[Win32]** es exactamente el **seam
inyectable** (§4).

```
                  focus_monitor(target_order: int) -> bool
                                 │
   ┌──────────────┐    rect      ┌──────────────┐  raw windows   ┌──────────────┐
   │ Capa R       │ ───────────► │ Capa E       │ ─────────────► │ Capa S       │
   │ Resolver     │  (l,t,r,b)   │ Enumerar +   │  list[WinCand] │ Seleccionar  │
   │ monitor      │   o None     │ filtrar      │                │ por z-order  │
   │ [Win32→M2]   │              │ [Win32]      │                │ y centro     │
   │ get_monitors │              │ EnumWindows  │                │ (puro)       │
   └──────────────┘              │ +Placement   │                └──────┬───────┘
        ▲                        │ +Rect +Text  │                       │ hwnd|None
   se MOCKEA                     │ +ExStyle     │                       ▼
   (get_monitors)               └──────────────┘             pick_window_for_monitor()
                                      ▲                                  │
                                 se MOCKEA                               │ hwnd|None
                                 (capa Win32)                            ▼
                          ┌───────────────────────────────────────────────────┐
                          │ Capa A — Activar foco        Capa V — Verificar     │
                          │ SetForegroundWindow +        GetForegroundWindow == │
                          │ _force_foreground(hwnd)  ──► hwnd objetivo ? True   │
                          │ [Win32, FRÁGIL §5]           [Win32]      : False   │
                          └───────────────────────────────────────────────────┘
```

`pick_window_for_monitor(target_order)` es exactamente la composición **R → E → S**
(devuelve `hwnd | None`). `focus_monitor(target_order)` añade **A → V** sobre el
resultado de `pick_window_for_monitor`.

### 2.1 Capa R — Resolver rect del monitor objetivo (M5-RF-001)
**Responsabilidad única:** llamar `get_monitors()` (M2, §4.2) y localizar el
`Monitor` cuyo `order == target_order`. Devuelve su `rect = (l, t, r, b)`
(coords del escritorio virtual, `right`/`bottom` exclusivos, idéntico espacio que
M2 — SDD-M2 §3.1, §5.1). Si **no existe** un monitor con ese `order`, devuelve
`None` (la tubería corta en seco → `pick` = `None`, `focus_monitor` = `False`;
ver §7.5). No ordena ni normaliza: confía en las invariantes de M2
(`lista[i]["order"] == i`, SDD-M2 §3.3).

### 2.2 Capa E — Enumerar y filtrar ventanas top-level visibles (M5-RF-002)
**Responsabilidad única:** invocar `EnumWindows` a través del seam y, por cada
`hwnd` top-level, aplicar los **filtros de candidatura** consultando la capa Win32:

- **visible:** `IsWindowVisible(hwnd)` verdadero.
- **no minimizada:** `GetWindowPlacement(hwnd).showCmd != SW_SHOWMINIMIZED`
  (valor `2`). (Se usa `GetWindowPlacement`, no `IsIconic`, por exigencia
  explícita del stack en SRS-05 §2 y M5-AC-005.)
- **título no vacío:** `GetWindowText(hwnd)` no vacío tras `strip`.
- **no ventana de sistema/herramienta:** se excluye `WS_EX_TOOLWINDOW`
  (`GetWindowLong(hwnd, GWL_EXSTYLE)`), y opcionalmente ventanas **cloaked**
  (UWP fantasma) vía `DwmGetWindowAttribute(DWMWA_CLOAKED)`. El criterio exacto
  es una **decisión arquitectónica** (ver ADR-M5-001 D2 y §7.1, que documenta la
  laguna del SRS sobre qué cuenta como "sistema/herramienta").

Cada ventana superviviente se materializa como un **`WinCand`** (forma en §3.5),
que incluye su `hwnd`, su `rect` (`GetWindowRect`), su **centro** ya calculado y su
**índice de z-order** (posición en el orden de `EnumWindows`, ver §3.6). Esta capa
es **[Win32]**: toca pywin32 a través del seam y nada más decide. Devuelve
`list[WinCand]`.

### 2.3 Capa S — Seleccionar la ventana (M5-RF-003)
**Responsabilidad única (lógica pura, sin Win32):** dado el `rect` del monitor
(Capa R) y la `list[WinCand]` (Capa E), elegir la ventana objetivo:

1. **Criterio primario:** entre las candidatas cuyo **centro** cae dentro del rect
   del monitor (test de pertenencia con semántica Win32 RECT: `left <= cx < right`
   y `top <= cy < bottom`, `right`/`bottom` exclusivos), elegir la de **mayor
   z-order** (la más al frente; ver §3.6 para la dirección del orden).
2. **Desempate** (empate por z-order es teóricamente imposible porque el z-order
   es un orden total estricto, pero el SRS lo nombra como criterio): mayor **área
   de intersección** del rect de la ventana con el rect del monitor. Se aplica de
   forma general como criterio de robustez (§3.3).
3. Si ninguna candidata tiene su centro en el rect → no hay ventana (devuelve
   `None`). **No** se cae a "mayor intersección" como criterio primario: el centro
   es el criterio primario que fija el SRS-05 §4 (M5-RF-003).

Es **lógica pura y determinista**: dados los mismos `WinCand` y rect, produce
siempre la misma `hwnd`. Devuelve `hwnd | None`.

### 2.4 Capa A — Activar y Capa V — Verificar (M5-RF-005)
- **Capa A (activar):** sobre la `hwnd` elegida, intenta el cambio de foco:
  `SetForegroundWindow(hwnd)` y, envuelto, la mitigación de la restricción de
  background `_force_foreground(hwnd)` (§5). **[Win32, FRÁGIL.]**
- **Capa V (verificar):** lee `GetForegroundWindow()` y compara con la `hwnd`
  objetivo. **Devuelve `True` solo si coinciden**; en cualquier otro caso `False`
  (M5-RF-005). Esta verificación es el contrato de éxito: el valor de retorno de
  `SetForegroundWindow` **no** se considera suficiente prueba de éxito (en Windows
  11 puede "tener éxito" sin traer la ventana al frente).

### 2.5 Orquestación interna — `focus_monitor` y `pick_window_for_monitor`
- `pick_window_for_monitor(target_order)` = `R → E → S`. Devuelve `hwnd | None`.
  No activa nada (sin efectos sobre el foco). Esto la hace **testeable de forma
  totalmente determinista** (M5-AC-001, 003, 005) inyectando `get_monitors` y la
  capa Win32 de lectura.
- `focus_monitor(target_order)`:
  1. `hwnd = pick_window_for_monitor(target_order)`.
  2. Si `hwnd is None` → **`return False`** sin error (M5-RF-004, M5-AC-002).
  3. Si no, ejecutar Capa A (`SetForegroundWindow` + `_force_foreground`) y Capa V
     (verificación con `GetForegroundWindow`); devolver el resultado booleano de V
     (M5-RF-005, M5-AC-004).

---

## 3. Contrato de E/S exacto

### 3.1 Funciones públicas (SRS-05 §3)
```python
focus_monitor(target_order: int) -> bool
# True   si y solo si la ventana objetivo quedó efectivamente en primer plano
#        (GetForegroundWindow == hwnd objetivo) tras la activación.
# False  si no hay ventana candidata en el monitor (M5-RF-004, sin lanzar error),
#        o si la activación no logró traer la ventana al frente (M5-RF-005),
#        o si target_order no existe en get_monitors() (§7.5, sin lanzar error).

pick_window_for_monitor(target_order: int) -> "hwnd | None"
# hwnd   handle (int / PyHANDLE) de la ventana seleccionada (mayor z-order con
#        centro en el rect; desempate por intersección).
# None   si no existe monitor con ese order, o no hay ninguna ventana candidata
#        cuyo centro caiga en el rect del monitor.
```
- Ambas funciones **no lanzan** ante "no hay candidata" ni ante "order
  inexistente": esos son resultados normales (`None` / `False`), no errores
  (M5-RF-004). Errores genuinos de Win32 (excepciones de pywin32) **no** se
  silencian arbitrariamente; ver §7.6.
- `focus_monitor` es la **única** función con efecto secundario (cambia el foco
  del SO). `pick_window_for_monitor` es **pura de efectos** (solo lee estado).

### 3.2 Consumo del contrato de M2
M5 llama `get_monitors() -> list[Monitor]` (SDD-M2 §3). Usa exclusivamente:
- `Monitor["order"]` para localizar el monitor objetivo (consumidor canónico
  por `order`, SDD-M2 §5.4).
- `Monitor["rect"] = (left, top, right, bottom)` como rect de pertenencia. **Mismo
  espacio de coordenadas** que `GetWindowRect` (escritorio virtual, `right`/`bottom`
  exclusivos), garantizado únicamente si el DPI-awareness es compartido (§7.4).
- No usa `id` ni `is_primary`.

### 3.3 Algoritmo de selección (Capa S), determinista
Dado `rect = (L, T, R, B)` del monitor y `cands: list[WinCand]`:
```
in_monitor = [w for w in cands if L <= w.center_x < R and T <= w.center_y < B]
if not in_monitor:
    return None
# orden total por (z_front, area_interseccion) descendente; z_front es la clave
# primaria (M5-RF-003), area solo desempata.
best = max(in_monitor, key=lambda w: (w.z_front, intersection_area(w.rect, rect)))
return best.hwnd
```
- `z_front` es un valor monótono donde **mayor = más al frente** (§3.6).
- `intersection_area` es el área del solape de los dos RECT (0 si no solapan, con
  semántica `right`/`bottom` exclusivos).
- Determinismo: para los mismos `cands` y `rect`, siempre la misma `hwnd`.

### 3.4 Pertenencia del centro al rect
Centro de la ventana: `center_x = (w.left + w.right) // 2`,
`center_y = (w.top + w.bottom) // 2` (RECT Win32, `right`/`bottom` exclusivos).
Pertenencia: `L <= center_x < R and T <= center_y < B` (mismo criterio
half-open que evita doble pertenencia en bordes entre monitores adyacentes; un
centro exactamente en `R` pertenece al monitor de la derecha, consistente con la
convención de SDD-M2 §5.1).

### 3.5 Forma de `WinCand` (contrato interno Capa E → Capa S)
Estructura mínima que la Capa E produce y el mock reproduce trivialmente:
```python
WinCand = {
    "hwnd":     int,                          # handle de la ventana
    "rect":     (left, top, right, bottom),   # GetWindowRect, coords escritorio virtual
    "center_x": int,                          # (left + right)//2
    "center_y": int,                          # (top + bottom)//2
    "z_front":  int,                          # clave de z-order; mayor = más al frente (§3.6)
}
```
El `title` y los flags de filtro se consumen **dentro** de la Capa E (para
incluir/excluir) y **no** se propagan a la Capa S: cuando un `WinCand` llega a la
Capa S, ya pasó todos los filtros.

### 3.6 Obtención del z-order y su dirección
`EnumWindows` enumera las ventanas top-level **en orden de z-order, de la más al
frente (top) a la más al fondo** (documentado por Microsoft: el callback recibe
primero la ventana superior del z-order). Por tanto:
- El **índice de enumeración** `i` (0 = primera entregada = más al frente) es un
  z-order donde **menor índice = más al frente**.
- Para que "mayor = más al frente" en la clave de selección (§3.3), se define
  `z_front = -i` (o, equivalentemente, `N - 1 - i`). La Capa E asigna `z_front`
  según el **orden en que `EnumWindows` entregó** cada ventana superviviente.
- **No** se usa `GetWindow(GWL_HWNDPREV/NEXT)` ni `SetWindowPos` para inferir
  z-order: el orden de `EnumWindows` es la fuente, lo que mantiene una sola
  primitiva Win32 para la enumeración y el z-order (ver §7.2, riesgo: fiabilidad
  del orden de `EnumWindows`).

---

## 4. Seam inyectable para test SIN hardware gráfico

### 4.1 Definición del seam
Toda la dependencia del SO (pywin32 y M2) se confina detrás de **una frontera
Win32 inyectable**. A diferencia de M2 (una sola función `_enumerate_raw_monitors`),
M5 necesita **varias** primitivas Win32 relacionadas, por lo que el seam se modela
como un **objeto/colección de funciones Win32 inyectable** (`Win32Facade`), con un
**default de producción** y un parámetro inyectable en las funciones públicas
(decisión: ADR-M5-001 D1):

```python
def focus_monitor(target_order: int, *, win32=PROD_WIN32, get_monitors=get_monitors) -> bool: ...
def pick_window_for_monitor(target_order: int, *, win32=PROD_WIN32, get_monitors=get_monitors) -> "hwnd|None": ...
```

`win32` es la **frontera Win32**: un objeto (o namespace de funciones) que expone
exactamente las primitivas que M5 usa. `get_monitors` se inyecta por separado
(es M2, ya con su propio seam). **Ningún test importa pywin32 ni requiere
pantallas/ventanas reales.** El prefijo de inyección queda fuera de la API pública
documentada (uso interno/test, igual que M2; SDD-M2 §4.1).

### 4.2 Superficie de la frontera Win32 (`Win32Facade`)
Métodos que la frontera expone (los nombres son contrato de diseño; la
implementación productiva los mapea 1:1 a pywin32):

| Método de la frontera | Primitiva pywin32 productiva | Usado por |
|---|---|---|
| `enum_windows() -> list[hwnd]` | `win32gui.EnumWindows` (acumulando hwnds en orden de z-order) | Capa E (§2.2) |
| `is_window_visible(hwnd) -> bool` | `win32gui.IsWindowVisible` | Capa E filtro visible |
| `get_window_placement(hwnd) -> placement` | `win32gui.GetWindowPlacement` (`showCmd`) | Capa E filtro no-minimizada |
| `get_window_text(hwnd) -> str` | `win32gui.GetWindowText` | Capa E filtro título |
| `get_window_ex_style(hwnd) -> int` | `win32gui.GetWindowLong(hwnd, GWL_EXSTYLE)` | Capa E filtro tool-window |
| `is_cloaked(hwnd) -> bool` *(opcional)* | `DwmGetWindowAttribute(DWMWA_CLOAKED)` | Capa E filtro cloaked (§7.1) |
| `get_window_rect(hwnd) -> (l,t,r,b)` | `win32gui.GetWindowRect` | Capa E centro/rect |
| `set_foreground_window(hwnd) -> bool` | `win32gui.SetForegroundWindow` | Capa A |
| `get_foreground_window() -> hwnd` | `win32gui.GetForegroundWindow` | Capa V |
| `force_foreground(hwnd) -> None` | `_force_foreground` (§5; usa `AttachThreadInput`, etc.) | Capa A (mitigación) |

> Nota de aislamiento: `force_foreground` se expone en la frontera **para poder
> sustituirlo por un stub no-op en los tests** (M5-AC-004), de modo que la
> verificación de foco se pruebe con `set_foreground_window`/`get_foreground_window`
> mockeados sin ejecutar la mitigación real. La mitigación real (§5) **no** se
> prueba en CI.

### 4.3 Mapeo de criterios de aceptación a mocks
Cada AC se ejecuta inyectando una `Win32Facade` falsa (datos en memoria) y un
`get_monitors` falso. Ningún AC toca hardware:

- **M5-AC-001 (pick por centro).** `get_monitors` → 2 monitores
  (p.ej. `order=0: (0,0,1920,1080)`, `order=1: (1920,0,3840,1080)`).
  `enum_windows` → 2 hwnds; `get_window_rect` → ventana A centrada en monitor 0,
  ventana B centrada en monitor 1; filtros todos pasan.
  Esperado: `pick_window_for_monitor(1)` devuelve la hwnd de B.
- **M5-AC-002 (sin candidata).** `get_monitors` con el monitor objetivo;
  `enum_windows`/`get_window_rect` con cero ventanas cuyo centro caiga en ese
  rect (o lista vacía). Esperado: `focus_monitor` → `False` (sin error). Aquí
  `set_foreground_window` **no** debe ser llamado (la tubería corta en `pick`).
- **M5-AC-003 (z-order).** Dos ventanas, ambas con centro en el mismo monitor;
  `enum_windows` las entrega en un orden conocido (la primera entregada = más al
  frente, §3.6). Esperado: gana la de **mayor z-order** (la primera de
  `enum_windows`). Variante de robustez: invertir el orden de entrega cambia el
  ganador, probando que la dirección del z-order es la correcta.
- **M5-AC-004 (verificación de foco).** `pick` devuelve una hwnd fija;
  `force_foreground` = stub no-op; `set_foreground_window` mockeado.
  - Caso éxito: `get_foreground_window` devuelve la hwnd objetivo →
    `focus_monitor` = `True`.
  - Caso fallo: `get_foreground_window` devuelve **otra** hwnd (o 0) →
    `focus_monitor` = `False`. Esto modela exactamente la restricción de
    Windows 11 (la activación "no pegó") sin necesitar el SO real.
- **M5-AC-005 (filtros).** `enum_windows` entrega varias hwnds; los mocks de
  `get_window_text` (una con título vacío), `get_window_placement` (una con
  `showCmd == SW_SHOWMINIMIZED`), `is_window_visible` (una oculta) y
  `get_window_ex_style` (una con `WS_EX_TOOLWINDOW`) hacen que esas queden
  **excluidas** de candidatos. Esperado: solo la ventana "limpia" sobrevive y es
  la elegida; las filtradas nunca aparecen como `WinCand`.

> Resultado: **M5-AC-001..005 corren sin ventanas ni monitores físicos**, porque
> toda dependencia del SO vive detrás de `Win32Facade` y `get_monitors`, ambos
> sustituidos por datos en memoria. La parte que **no** se cubre en CI es la
> mitigación real de `_force_foreground` (§5), validada manualmente (§6).

---

## 5. `_force_foreground(hwnd)` — la parte frágil, AISLADA (M5-RF-006)

### 5.1 Por qué existe
Windows 11 **bloquea** que un proceso en background traiga una ventana al primer
plano con `SetForegroundWindow`: la llamada puede devolver "éxito" pero el SO solo
**parpadea** el botón de la barra de tareas en lugar de activar la ventana
(`SetForegroundWindow` queda "neutralizado" salvo que el proceso cumpla
condiciones de foreground-lock). GazeFocus corre como proceso de fondo
reaccionando a la pose de la cabeza, así que cae **siempre** en el caso
restringido. Esta es, por diseño y por SRS-05 §2, **la parte frágil del sistema**.

### 5.2 Aislamiento (M5-RF-006)
Toda la mitigación vive en **una única función** `_force_foreground(hwnd) -> None`,
expuesta también a través de la frontera Win32 (`force_foreground`, §4.2) para
poder stubbearla en CI. El resto del módulo (Capas R/E/S/V) **no contiene** ni una
línea de mitigación: si la heurística debe ajustarse empíricamente en una máquina
real, **solo se toca esta función**, sin riesgo de romper la selección de ventana
ni la verificación. Decisión y alternativas: ADR-M5-001 (D3).

### 5.3 Estrategia documentada (a ajustar empíricamente)
La función intenta, **en secuencia**, las técnicas conocidas para sortear el
foreground-lock; la combinación exacta y el orden son empíricos y se calibran en
la prueba manual (§6). Variantes documentadas (no se inventan requisitos: son
técnicas Win32 conocidas que el SRS-05 §2 explícitamente sugiere):

1. **AttachThreadInput.** Adjuntar la cola de entrada del **hilo de M5** a la del
   **hilo de la ventana que está en primer plano** (`GetWindowThreadProcessId(
   GetForegroundWindow())`) con `AttachThreadInput(ours, fg, True)`. Mientras están
   adjuntos, `SetForegroundWindow(hwnd)` (y opcionalmente `BringWindowToTop(hwnd)`)
   es aceptado por el SO; luego se **desadjunta** con `AttachThreadInput(ours, fg,
   False)` en un `finally` (siempre, aunque falle). Es la técnica primaria.
2. **`BringWindowToTop` / `SetWindowPos(HWND_TOP)`** como refuerzo del orden z una
   vez la entrada está adjunta. (No mueve ni redimensiona: `SWP_NOMOVE|SWP_NOSIZE`;
   no viola "no mover ventanas", SRS-05 §5.)
3. **Secuencia de tecla de sistema** (último recurso, variante alternativa):
   inyectar una pulsación neutra (p.ej. `ALT` down/up vía `keybd_event`/`SendInput`)
   para desbloquear el foreground-lock del SO inmediatamente antes de
   `SetForegroundWindow`. Es la más intrusiva y la más frágil; queda documentada
   como variante a evaluar, **desactivada por defecto** salvo que (1) y (2) no
   basten en la máquina objetivo.

> **Restricción dura respetada:** ninguna de estas técnicas minimiza, mueve, cierra
> ni redimensiona ventanas (solo activa y reordena z); cumple SRS-05 §5.

### 5.4 Por qué es frágil y por qué se aísla
- El comportamiento depende de la **build de Windows 11**, de políticas de
  foreground-lock (`SystemParametersInfo SPI_GETFOREGROUNDLOCKTIMEOUT`), del estado
  de la sesión y de si la app objetivo coopera. **No es determinista** entre
  máquinas.
- Por eso (a) se **aísla** en una sola función para iterar sin tocar el resto, y
  (b) su éxito **no se asume**: la Capa V (`GetForegroundWindow`) es el árbitro
  final; si la mitigación no logró el foco, `focus_monitor` devuelve `False`
  limpiamente (M5-RF-005). El sistema **degrada con gracia**: un foco que no pega
  no es un crash, es un `False` registrado por M6 (SRS-06 M6-RF-004).
- `_force_foreground` y su validación real son la **PRUEBA MANUAL** de aceptación
  (§6). **No** existe un PASS automático para ella en CI.

---

## 6. Validación

### 6.1 Cubierto en CI (mocks) — M5-AC-001..005
Como detalla §4.3, los cinco criterios de aceptación del SRS-05 §6 se verifican con
la `Win32Facade` y `get_monitors` mockeados: selección por centro (AC-001),
ausencia de candidata → `False` (AC-002), z-order (AC-003), verificación de foco
con `SetForegroundWindow`/`GetForegroundWindow` mockeados (AC-004) y filtros de
candidatura (AC-005). La lógica de selección (Capa S) es pura y se prueba de forma
totalmente determinista. **La mitigación real (`_force_foreground`) se sustituye por
un stub no-op en estos tests.**

### 6.2 NO cubierto en CI — validación MANUAL en Windows 11
Que el foco **efectivamente cambie** en Windows 11 (que `_force_foreground` venza
el foreground-lock real) **no es automatizable** sin entorno gráfico interactivo
(SRS-05 §6, nota). Es una **prueba manual de aceptación** que se documenta en
`docs/manual_acceptance.md`. **Ese documento lo produce el doc agent, no este
SDD.** Procedimiento que el doc agent debe documentar (insumo de diseño):

1. **Preparación.** Activar `conda activate gazefocus`. Asegurar que el proceso
   arranca **Per-Monitor-V2 DPI aware** (responsabilidad de M6, §7.4) para que los
   rects de M2 y `GetWindowRect` coincidan.
2. **Escenario base (1 monitor).** Abrir 2 ventanas de aplicaciones reales (p.ej.
   Bloc de notas y un navegador), una al frente. Disparar `focus_monitor(0)` desde
   un script/REPL de prueba mientras el proceso de M5 está en background. Verificar
   visualmente que la ventana esperada queda activa y que `focus_monitor` devolvió
   `True`.
3. **Escenario multi-monitor.** Con ≥2 monitores, colocar una ventana distinta
   (centrada) en cada uno. Disparar `focus_monitor(order)` para cada `order` y
   verificar que se activa la ventana del monitor correcto (valida la coincidencia
   de espacios de coordenadas M2↔M5).
4. **Escenario de fallo controlado.** Disparar `focus_monitor(order)` para un
   monitor **sin** ventanas → debe devolver `False` sin excepción ni cambio de foco.
5. **Iteración de la mitigación.** Si en (2)/(3) el foco no pega, ajustar **solo**
   `_force_foreground` (§5.3) y repetir; registrar qué variante funcionó en la
   máquina objetivo. Este es el bucle empírico que justifica el aislamiento (§5.4).
6. **Registro.** Anotar build de Windows, resultado por escenario y la variante de
   `_force_foreground` validada. Este registro es el "PASS manual" que la DoD
   (SRS-05 §7) exige en `docs/manual_acceptance.md`.

> El report automático `artifacts/reports/m5_check.json` (SRS-05 §7, §8) refleja
> **únicamente** el estado de M5-AC-001..005 (la parte mockeada). El éxito real del
> cambio de foco vive en el registro manual, no en ese JSON.

---

## 7. Riesgos / cuestiones abiertas

> Conforme a las reglas duras: las lagunas/contradicciones del SRS **no se
> resuelven inventando requisitos**; se documentan aquí. Donde el diseño toma una
> decisión para avanzar, se marca **[decisión de diseño, no requisito]** y se traza
> al ADR-M5-001.

### 7.1 [LAGUNA del SRS] Qué cuenta como "ventana de sistema/herramienta" a excluir
> **Ratificado 2026-06-25 (checkpoint del orquestador):** conjunto de exclusión =
> `WS_EX_TOOLWINDOW` + cloaked (DWM) + owner (`GW_OWNER`) + `WS_EX_NOACTIVATE`.
> Laguna resuelta; la discusión siguiente se conserva como justificación histórica.

M5-RF-002 exige excluir "ventanas de sistema/herramienta" pero **no define el
criterio operativo**. Decisiones candidatas (ADR-M5-001 D2):
- **`WS_EX_TOOLWINDOW`** (extended style): excluye barras de herramientas
  flotantes, palettes, etc. Inclusión: razonablemente segura.
- **Ventanas "cloaked"** (UWP): en Windows 10/11, apps UWP suspendidas o ventanas
  fantasma siguen visibles para `EnumWindows`/`IsWindowVisible` pero están
  **cloaked** (`DWMWA_CLOAKED`). Si no se excluyen, `pick_window_for_monitor`
  podría elegir una ventana fantasma sin UI real. **Riesgo de falso positivo.**
  Excluirlas requiere `DwmGetWindowAttribute` (no listado explícitamente en el
  stack de SRS-05 §2 → **posible ampliación de superficie Win32**, anotada).
- **Ventanas con owner** (`GetWindow(GW_OWNER) != 0`): diálogos/popups propiedad de
  otra ventana. ¿Excluirlas o tratarlas como candidatas? El SRS no lo dice.
- **Ventanas sin botón en taskbar / `WS_EX_NOACTIVATE`**: candidatas a exclusión
  porque no son activables por el usuario.
**Cuestión abierta para el dueño del SRS:** fijar el conjunto exacto de exclusiones.
El diseño propone `WS_EX_TOOLWINDOW` como base obligatoria y `cloaked` como
exclusión recomendada (con la salvedad de la dependencia DWM). **No se inventa
requisito**: se pide aclaración y se deja el criterio configurable detrás de la
Capa E.

### 7.2 [RIESGO de fiabilidad] Z-order vía orden de `EnumWindows`
M5-RF-003 exige seleccionar por "mayor z-order" pero **no especifica cómo
obtenerlo**. Decisión [decisión de diseño]: usar el **orden de entrega de
`EnumWindows`** (más al frente primero, §3.6). Riesgos:
- Microsoft documenta que `EnumWindows` recorre en z-order de arriba a abajo, pero
  **no lo garantiza contractualmente como estable** ante cambios concurrentes del
  z-order durante la enumeración. En la práctica es fiable para una foto
  instantánea. Alternativa más explícita (más costosa): recorrer con
  `GetTopWindow` + `GetWindow(GW_HWNDNEXT)`. **Cuestión abierta:** si la prueba
  manual revela inestabilidad, conmutar a la cadena `GetWindow` (cambio acotado a
  la Capa E, no afecta a Capa S). Anotado, no inventado.

### 7.3 [DECISIÓN] Centro como clave primaria, intersección solo desempate
M5-RF-003 fija "centro" como criterio primario y "mayor intersección" como
desempate. El diseño respeta esa jerarquía literal (§3.3): una ventana cuyo centro
**no** está en el monitor **no** es candidata aunque tenga gran intersección. Esto
es deliberado (no inventado): es exactamente lo que dice el SRS. Riesgo residual:
una ventana maximizada que abarca dos monitores tiene su centro en uno solo; será
candidata solo para ese. Aceptado como comportamiento especificado.

### 7.4 [DEPENDENCIA hacia M6 — DPI-awareness] (a ratificar en checkpoint)
M5 compara **centros de ventana** (`GetWindowRect`) contra **rects de monitor**
(`get_monitors`, M2). En sistemas con escalado per-monitor, **ambos** deben estar
en el **mismo espacio de coordenadas físicas**; de lo contrario, la selección por
centro falla silenciosamente (SDD-M2 §6.5 dejó esto como cuestión abierta).

**Resolución del orquestador (incorporada al diseño, a ratificar):**
- El proceso debe declararse **Per-Monitor-V2 DPI aware en el ARRANQUE**. Esto es
  **responsabilidad de M6 / orquestador**, no de M5 (declararlo afectaría a todo el
  proceso y es una decisión de nivel de aplicación, no de módulo).
- **M5 NO fija el DPI-awareness por su cuenta.** M5 **documenta el requisito** y
  **asume** que M2 (`get_monitors`) y M5 (`GetWindowRect`) operan en el mismo
  espacio físico porque M6 lo garantizó al arrancar.
- **Dependencia explícita de M6:** si M6 no declara Per-Monitor-V2 al inicio, M5
  puede elegir la ventana equivocada en máquinas con DPI mixto. SRS-06 (orquestador)
  **no** contiene hoy un RF que exija esta declaración → **laguna a cubrir en M6**
  (señalada para el checkpoint). Mientras tanto, M5 queda correcto **por contrato**
  asumiendo el espacio compartido.

### 7.5 [DECISIÓN] `target_order` inexistente en `get_monitors()`
El SRS-05 no especifica el comportamiento si el `FocusEvent` trae un `target_order`
que **no corresponde** a ningún monitor vigente (p.ej. se desconectó un monitor
entre la decisión de M4 y la actuación de M5 — `get_monitors` re-consulta en cada
llamada, SDD-M2 §5.5). [decisión de diseño]: tratarlo como "sin candidata" →
`pick_window_for_monitor` devuelve `None` y `focus_monitor` devuelve `False` sin
error (coherente con M5-RF-004: ausencia de objeto válido ⇒ `False`, no excepción).
**Cuestión abierta:** ¿debería loggearse como anomalía distinta de "monitor sin
ventanas"? M6 (logging, M6-RF-004) podría querer distinguir ambos. Anotado.

### 7.6 [RIESGO] Manejo de excepciones genuinas de Win32
Distinto de los `None`/`False` de contrato: una `hwnd` puede volverse inválida
entre `EnumWindows` y `GetWindowRect`/`SetForegroundWindow` (la ventana se cerró).
[decisión de diseño]: las primitivas por-ventana de la Capa E que fallen sobre una
`hwnd` concreta **descartan esa ventana** (la tratan como no-candidata) en vez de
abortar toda la actuación. En la Capa A, una excepción de `SetForegroundWindow`
sobre una `hwnd` ya muerta degrada a `False` (verificación V fallará igualmente).
El SRS no especifica este manejo; se documenta como decisión. **No** se silencian
errores de programación, solo condiciones de carrera esperables sobre handles.

### 7.7 [Coste de pruebas / fuera de alcance de CI]
La verificación real del cambio de foco solo es comprobable en una máquina Windows
11 con sesión interactiva (§6.2). El SRS-05 §6 **sí** pide esta prueba manual (a
diferencia de M2), de modo que no es un gap del SRS sino un coste asumido y
trazado a `docs/manual_acceptance.md`.

---

## 8. Decisiones de diseño significativas → ADR-M5-001

Las siguientes decisiones, por su impacto arquitectónico, se registran en
`docs/adr/ADR-M5-001-seam-win32-filtros-y-force-foreground.md`:

- **D1 — Forma del seam Win32:** objeto/colección de funciones inyectable
  (`Win32Facade`) con default de producción, frente a la única función de M2 (que
  no basta porque M5 usa muchas primitivas). §4.
- **D2 — Criterio exacto de filtros de ventana:** base obligatoria
  `WS_EX_TOOLWINDOW` + recomendación de excluir `cloaked`, con conjunto configurable
  por la laguna del SRS. §7.1.
- **D3 — Estrategia de `_force_foreground` aislada:** `AttachThreadInput` como
  técnica primaria, refuerzo con `BringWindowToTop`/`SetWindowPos(HWND_TOP)`, y
  secuencia de tecla como variante de último recurso desactivada por defecto; toda
  la mitigación en una sola función ajustable. §5.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Capa R (resolver rect por `order`) | M5-RF-001, M5-AC-001/002 | §2.1, §3.2 |
| Capa E (enumerar + filtrar) | M5-RF-002, M5-AC-005 | §2.2, §3.5, §7.1 |
| Capa S (selección centro + z-order) | M5-RF-003, M5-AC-001/003 | §2.3, §3.3, §3.6 |
| `focus_monitor` → `False` sin candidata | M5-RF-004, M5-AC-002 | §2.5, §3.1, §7.5 |
| Capa A/V (activar + verificar foco) | M5-RF-005, M5-AC-004 | §2.4, §3.1 |
| `_force_foreground` aislado | M5-RF-006 | §5, ADR-M5-001 D3 |
| `Win32Facade` (seam inyectable) | M5-AC-001..005 | §4, ADR-M5-001 D1 |
| Filtros de ventana (criterio) | M5-RF-002 (refuerzo) | §7.1, ADR-M5-001 D2 |
| DPI-awareness compartido | (dependencia M6) | §7.4 |
| Validación manual del foco real | SRS-05 §6 nota, DoD | §6.2 |
