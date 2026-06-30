# SDD-M7 — Typing-Activity Focus Lock (módulo M7 / activity)

| Campo | Valor |
|---|---|
| Documento | SDD (Software Design Description) |
| Módulo | M7 / activity |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-07-activity.md` (v1.0, DRAFT) |
| Dependencias DONE | Ninguna de cómputo. Reutiliza el patrón de seam Win32 de M5. |
| Integrado por | M6 (orquestador) — ver `docs/sdd/SDD-M6-activity-addendum.md` (M6-RF-007) |
| ADR relacionado | `docs/adr/ADR-M7-001-deteccion-por-sondeo-ancla-y-gate-en-m6.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción; describe
> el contrato, la arquitectura, los seams de prueba y las decisiones de
> `src/activity/focus_lock.py`. El artefacto de software lo produce el agente de
> implementación. Firmas, nombres y estructuras son **contrato de diseño**.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el componente que decide, en cada tick del lazo de M6, si el foco debe
quedar **bloqueado** (`locked: bool`) porque el usuario está **tecleando** sobre la
ventana actualmente en primer plano. M6 usa ese booleano para **suprimir** la
decisión de cambio de foco de M4 mientras está activo (SRS-07 §1, §3).

M7 **solo emite el candado**: no da foco (M5), no decide `target_order` (M4), no
conoce monitores (M2) ni calibración (M3), no escribe a disco. Toda llamada Win32
vive detrás de un seam inyectable (§4); el reloj es inyectable (§3.3).

### 1.2 Alcance — trazabilidad a requisitos funcionales (SRS-07 §4)

| Requisito (SRS-07 §4) | Cubierto por (sección) |
|---|---|
| **M7-RF-001** Detección de teclado por sondeo (bit alto `GetAsyncKeyState`), solo teclado (excluye ratón `0x01–0x06`), sin hilos/message-pump. | §2.1 (Capa K), §3.4, §5, ADR D-detect |
| **M7-RF-002** Ventana de inactividad configurable (default 2000 ms) con reloj monotónico inyectable. | §2.2 (Capa T), §3.2, §3.3 |
| **M7-RF-003** Anclar foreground en idle→typing; `locked` mientras teclea y `foreground == ancla`. | §2.3 (Capa A), §3.5 |
| **M7-RF-004** Liberar por inactividad **o** por `foreground != ancla` (clic); re-anclar luego. | §2.3 (Capa A), §3.5, §7.2 |
| **M7-RF-005** Seams Win32 + reloj inyectables; import perezoso (headless). | §4 |
| **M7-RF-006** Sin efectos sobre ventanas; estado mínimo; determinista. | §2.4, §3.1, §7.4 |

### 1.3 Alcance — trazabilidad a criterios de aceptación (SRS-07 §6)
Construido para verificarse **sin teclado, ratón ni ventanas reales**, gracias al
seam Win32 y al reloj inyectable (§4.3).

| Criterio | Habilitado por | Mocks |
|---|---|---|
| **M7-AC-001** ventana de inactividad | §2.2, §3.2 | `clock`, `any_key_down` |
| **M7-AC-002** ancla sostenida | §2.3, §3.5 | `clock`, `any_key_down`, `get_foreground_window` |
| **M7-AC-003** liberar por clic | §2.3, §3.5, §7.2 | `clock`, `any_key_down`, `get_foreground_window` |
| **M7-AC-004** solo teclado | §2.1, §3.4 | `any_key_down` (solo códigos de ratón) |
| **M7-AC-005** determinismo/headless | §3.1, §4.3 | todos en memoria |

### 1.4 Fuera de alcance (restricciones, SRS-07 §5)
- M7 **no** modifica M4: la congelación de la decisión la hace M6 reteniendo el
  sample (no llamando `decider.update`) mientras `locked` (§6, SDD-M6 addendum).
- M7 **no** introduce hilos ni message-pump; detección por sondeo (§2.1, ADR D-detect).
- M7 **no** mira el ratón; solo teclado (§2.1).
- M7 **no** mapea el `hwnd` a monitor: el candado es por **identidad de ventana**
  (`hwnd`), no por monitor (§7.1). No necesita M2.

---

## 2. Vista de componentes

`FocusLock.poll()` se descompone en cuatro capas con responsabilidades disjuntas.
Solo la **Capa K** y la lectura de foreground tocan Win32 (vía el seam, §4); el
resto es lógica pura.

```
                         FocusLock.poll() -> bool (locked)
                                   │
   ┌────────────┐  key_down?  ┌────────────┐  typing?   ┌──────────────┐
   │ Capa K     │ ──────────► │ Capa T     │ ─────────► │ Capa A       │ ─► locked
   │ Teclado    │   bool      │ Ventana de │   bool     │ Ancla +      │   (bool)
   │ [Win32]    │             │ inactividad│            │ foreground   │
   │ any_key_   │             │ (reloj)    │            │ [Win32:      │
   │ down()     │             │ (puro)     │            │  get_fg]     │
   └────────────┘             └────────────┘            └──────────────┘
        ▲                          ▲                          ▲
   se MOCKEA                  reloj inyectado            se MOCKEA
   (any_key_down)             (clock)                    (get_foreground_window)
```

### 2.1 Capa K — Detección de teclado (M7-RF-001) **[Win32]**
**Responsabilidad única:** preguntar al seam si **alguna** tecla del conjunto
`key_codes` está pulsada *ahora* (`any_key_down(key_codes) -> bool`). En producción,
esto consulta `GetAsyncKeyState(vk) & 0x8000` (bit alto = tecla abajo) por cada
código. Se usa **solo el bit alto** (estado actual), **no** el bit bajo `0x0001`
("pulsada desde la última consulta"), porque MS documenta que ese bit es poco
fiable (otro proceso que consulte la misma tecla puede "robar" el flag). El sondeo
a la cadencia del lazo (~`fps`) basta para detectar tecleo dentro de la ventana de
inactividad (justificación cuantitativa en ADR D-detect). El conjunto por defecto
**excluye** los códigos de botón de ratón `0x01–0x06` (solo teclado).

### 2.2 Capa T — Ventana de inactividad (M7-RF-002) — LÓGICA PURA (con reloj)
**Responsabilidad única:** mantener `last_key_ts`. En cada tick lee `now = clock()`;
si la Capa K reporta tecla abajo, `last_key_ts = now`. Devuelve
`typing = last_key_ts is not None and (now - last_key_ts) <= inactivity_s`, con
`inactivity_s = inactivity_ms / 1000.0`. El reloj es **monotónico inyectable**
(§3.3): mide recencia **real** de tecleo (no número de ticks), correcto aunque el
`fps` fluctúe; en test se inyecta una secuencia determinista.

### 2.3 Capa A — Ancla y foreground (M7-RF-003/004) **[Win32: get_foreground_window]**
**Responsabilidad única:** combinar `typing` (Capa T) con la identidad de la
ventana en primer plano para decidir `locked`. Máquina de estados (§3.5):

- `typing == False` → `anchor = None`; **return False** (sin consultar foreground:
  ahorra una llamada Win32 cuando no hay tecleo).
- `typing == True`:
  - `anchor is None` (transición idle→typing) → `anchor = get_foreground_window()`;
    **return True** (se ancla a la ventana donde empieza a teclear).
  - `anchor is not None`:
    - `get_foreground_window() == anchor` → **return True** (sigue tecleando ahí).
    - `get_foreground_window() != anchor` → el usuario cambió de ventana (clic):
      `anchor = None`; **return False** (liberación, M7-RF-004b). El siguiente tick,
      si sigue tecleando, re-ancla a la nueva ventana.

### 2.4 Orquestación interna — `poll()`
`poll()` = `K → T → A` en ese orden, devuelve `bool`. Es **idempotente respecto al
estado del SO** (no lo modifica): solo lee teclas y foreground. Su único efecto es
actualizar el estado interno mínimo (`last_key_ts`, `anchor`). Determinista: dados
los mismos `(clock, any_key_down, get_foreground_window)` produce la misma secuencia
de `locked` (M7-AC-005).

---

## 3. Contrato de E/S exacto

### 3.1 Clase pública (SRS-07 §3)
```python
class FocusLock:
    def __init__(self, inactivity_ms: float = 2000.0, *, win32=PROD_WIN32,
                 clock=None, key_codes=None) -> None: ...
    def poll(self) -> bool:
        # True  => foco BLOQUEADO: M6 debe suprimir la decisión de cambio de foco.
        # False => sin candado: M6 procede normal (decider.update -> focus_monitor).
```
- `poll()` **no lanza** ante condiciones normales. Una excepción Win32 puntual
  (p.ej. foreground transitorio) degrada a **`False`** (sin candado): ante la duda,
  **no** bloquear el sistema (fail-open, §7.3). No se silencian errores de
  programación, solo condiciones de carrera esperables.
- `poll()` es la **única** función pública. No hay setters de estado externos.

### 3.2 Parámetros del constructor
- `inactivity_ms: float = 2000.0` — ventana de inactividad (SRS-07 §4, §9). Se
  convierte a segundos para comparar con el reloj. `<= 0` ⇒ desactiva el candado
  (siempre `typing=False` ⇒ `poll()` siempre `False`); permite "apagar" M7 sin
  ramas especiales (ver `--inactivity-ms 0` en SDD-M6 addendum §3).
- `win32 = PROD_WIN32` — frontera Win32 inyectable (§4). Default de producción.
- `clock = None` — centinela ⇒ reloj monotónico de producción (`time.monotonic`,
  importado perezosamente). Un callable `() -> float` en test.
- `key_codes = None` — centinela ⇒ `DEFAULT_TYPING_KEYS` (§3.4). Una secuencia de
  enteros (VK) en test/config.

### 3.3 Reloj inyectable (determinismo)
El reloj de M7 es **independiente** del reloj lógico de M4 (= `sample["ts"]`): mide
recencia real de tecleo, no tiempo de decisión. Default `time.monotonic` (monótono,
inmune a ajustes de hora del sistema). En test se inyecta un callable que devuelve
una secuencia controlada (p.ej. iterador sobre `[0.0, 0.5, 1.0, 2.5, ...]`), lo que
hace M7-AC-001/005 totalmente deterministas sin esperar tiempo real.

### 3.4 `DEFAULT_TYPING_KEYS` (conjunto por defecto, M7-RF-001)
Conjunto de códigos de tecla virtual (VK) que cuentan como "tecleo". **Excluye** los
códigos de botón de ratón `VK_LBUTTON=0x01`, `VK_RBUTTON=0x02`, `VK_CANCEL=0x03`,
`VK_MBUTTON=0x04`, `VK_XBUTTON1=0x05`, `VK_XBUTTON2=0x06` (solo teclado, SRS-07 §2).
Default propuesto (configurable): letras `A–Z` (`0x41–0x5A`), dígitos `0–9`
(`0x30–0x39`) y teclado numérico, `SPACE` (`0x20`), `RETURN` (`0x0D`),
`BACK` (`0x08`), `TAB` (`0x09`), y teclas OEM de puntuación (`0xBA–0xC0`,
`0xDB–0xDF`). Modificadores en solitario (Shift/Ctrl/Alt) **no** se incluyen por
defecto (evita falso tecleo por un atajo o un modificador retenido); decisión
revisable (§7.5). El conjunto exacto es **contrato configurable**, no inventado:
el SRS deja el conjunto abierto y aquí se propone una base razonable.

### 3.5 Máquina de estados de `poll()` (determinista)
```
poll():
    now = clock()
    if win32.any_key_down(key_codes):
        last_key_ts = now
    typing = (last_key_ts is not None) and (now - last_key_ts) <= inactivity_s
    if not typing:
        anchor = None
        return False
    fg = win32.get_foreground_window()
    if anchor is None:
        anchor = fg
        return True
    if fg == anchor:
        return True
    anchor = None          # fg != anchor: clic del usuario -> liberar (re-ancla luego)
    return False
```
Para el mismo `(now_i, key_down_i, fg_i)` por tick, la salida `locked_i` es siempre
la misma (M7-AC-005).

---

## 4. Seam inyectable para test SIN hardware

### 4.1 Definición del seam
Como M5, M7 confina la dependencia del SO detrás de una **frontera Win32 inyectable**
(`Win32Facade`) con un **default de producción** (`PROD_WIN32`) y un parámetro
inyectable en el constructor. Construir `FocusLock()` y/o importar el módulo **no**
toca pywin32 (imports perezosos en cada método). El reloj se inyecta aparte.

### 4.2 Superficie de la frontera Win32 (`Win32Facade`)
| Método | Primitiva productiva | Usado por |
|---|---|---|
| `any_key_down(key_codes) -> bool` | `any((GetAsyncKeyState(vk) & 0x8000) for vk in key_codes)` (vía `win32api` o `ctypes.windll.user32`) | Capa K (§2.1) |
| `get_foreground_window() -> int` | `win32gui.GetForegroundWindow()` (devuelve hwnd; `0` si ninguna) | Capa A (§2.3) |

> Nota de fidelidad (§2.1): se usa el **bit alto** (`0x8000`, tecla abajo ahora), no
> el bit bajo. `any_key_down` colapsa el escaneo de N teclas en **una sola llamada
> del seam**, trivial de mockear.

### 4.3 Mapeo de criterios de aceptación a mocks
Cada AC inyecta un `clock` (callable determinista) y un `Win32Facade` falso:

- **M7-AC-001 (ventana de inactividad).** `clock` → `[0.0, 1.0, 1.9, 2.0, 2.1]`
  (s); `any_key_down` → `True` solo en el primer tick, luego `False`. Con
  `inactivity_ms=2000`: `poll()` → `True, True, True, True, False`
  (en `t=2.1 > 2.0` libera). Verifica el borde `<=` (en `t=2.0` aún `True`).
- **M7-AC-002 (ancla sostenida).** `any_key_down` → `True` en todos los ticks;
  `get_foreground_window` → `100` constante. `poll()` → `True` en todos. El ancla se
  fija a `100` en el primer tick y se mantiene.
- **M7-AC-003 (liberar por clic).** `any_key_down` → `True` siempre;
  `get_foreground_window` → `100, 100, 200, 200`. `poll()` → `True, True, False,
  True`: en el 3er tick `fg=200 != ancla=100` libera (`False`); en el 4º re-ancla a
  `200` y vuelve a `True`.
- **M7-AC-004 (solo teclado).** `any_key_down(key_codes)` se construye para devolver
  `True` solo si `key_codes` contiene algún VK ∉ `{0x01..0x06}`. El test pasa un
  `FocusLock` cuyo `key_codes` son solo códigos de ratón → `any_key_down` → `False`
  siempre → `poll()` → `False`. (Refuerza que el ratón nunca activa el candado.)
- **M7-AC-005 (determinismo/headless).** Dos `FocusLock` con la **misma** secuencia
  inyectada producen la misma lista de `locked`. Un sub-test verifica (delta de
  `sys.modules`) que construir y usar `FocusLock` **no** importa `pywin32`.

> Resultado: M7-AC-001..005 corren sin teclado, ratón ni ventanas físicas. La parte
> **no** cubierta en CI es que el candado realmente suprima el cambio de foco en
> Windows 11 con un usuario tecleando: **prueba manual** (§6).

---

## 5. Detección por sondeo, no por hook (M7-RF-001) — decisión central

### 5.1 Por qué sondeo
Un hook de bajo nivel `WH_KEYBOARD_LL` (o Raw Input) capturaría cada pulsación con
fidelidad, pero **exige un message-pump** (`GetMessage`/`PeekMessage`) en el hilo
que instala el hook → un **segundo hilo de background** con su propio bucle de
mensajes. El proyecto fija "un proceso, lazo síncrono, sin hilos nuevos"
(ADR-M6-001 D-loop; el único hilo es el de captura de M1). Por eso M7 detecta por
**sondeo** en el tick del lazo (`GetAsyncKeyState`), sin message-pump ni hilo extra.

### 5.2 Por qué el sondeo basta aquí
No hacemos *keystroke dynamics* (no medimos IKI ni dwell): solo queremos saber si
hubo **alguna** actividad de teclado dentro de la ventana de inactividad (2000 ms).
A `fps≈15` el periodo de sondeo es ~66 ms, dos órdenes de magnitud menor que la
ventana. Durante una ráfaga de tecleo real las teclas están abajo con frecuencia
(IKI ~120–240 ms, dwell ~100 ms), de modo que el escaneo del **bit alto** ve tecla
abajo en múltiples ticks dentro de cualquier ventana de 2 s; la probabilidad de no
ver **ninguna** tecla en 2 s de tecleo activo es despreciable. Detalle y números:
ADR-M7-001 D-detect.

---

## 6. Integración con M6 (gate por `locked`) — resumen

El detalle vive en `docs/sdd/SDD-M6-activity-addendum.md` (M6-RF-007, M6-AC-005).
Resumen del contrato de integración:
- M6 construye `FocusLock` (seam `focus_lock=None` ⇒ producción) y **lo sondea una
  vez por iteración** del lazo, antes de la de-dup por `ts`.
- Mientras `locked == True`, M6 **no** llama a `decider.update(sample)` ni a
  `focus_monitor`: el sample se **descarta** (no contamina el suavizado de M4, igual
  que un `valid=False`). M4 queda intacto, sin flag nuevo (ADR-M7-001 D-gate).
- Mientras `locked == False`, el lazo procede como hoy (de-dup por `ts` → `update` →
  `focus_monitor`, mapeo 1:1).
- M7 se sondea **siempre** (incluso en ticks con `ts` repetido) para que el
  cronómetro de inactividad refleje el tiempo real.

---

## 7. Riesgos / cuestiones abiertas

> Las lagunas del SRS **no se resuelven inventando requisitos**; se documentan. Las
> decisiones de diseño se marcan **[decisión de diseño]** y se trazan a ADR-M7-001.

### 7.1 [DECISIÓN] El candado es por ventana (`hwnd`), no por monitor
El candado defiende "no muevas el foco mientras tecleas en *esta ventana*". Basta
comparar el `hwnd` en primer plano contra el ancla; **no** hace falta mapear a
monitor ni consultar M2. Simplifica M7 (sin dependencia de M2) y es correcto: si el
usuario teclea, el foreground es su ventana de trabajo, esté en el monitor que esté.

### 7.2 [DECISIÓN] Semántica de "liberar por clic" = liberar + re-anclar
M7-RF-004b pide liberar cuando el foreground cambia por clic. Diseño: en el tick del
cambio `poll()` devuelve `False` (liberación literal) y limpia el ancla; si el
usuario sigue tecleando, el siguiente tick re-ancla a la nueva ventana (vuelve a
`True`). Así se honra "liberar al clic" **y** se re-protege la nueva ventana de
trabajo. Alternativa considerada (re-anclar en el **mismo** tick sin pasar por
`False`): se descarta para respetar la palabra "liberar" del dueño y para dejar un
tick donde la mirada podría actuar si el usuario realmente quiso cambiar (el debounce
de M4, ≥500 ms, evita un cambio espurio en ese único tick). Ver ADR-M7-001 D-anchor.

### 7.3 [DECISIÓN] Fail-open ante error Win32
Si `get_foreground_window`/`any_key_down` lanzan en un tick (condición de carrera),
`poll()` degrada a `False` (sin candado). Criterio: ante la duda, **no** secuestrar
el foco del usuario (un candado pegado sería peor que un cambio de foco perdido). El
sistema degrada con gracia, igual que M5 (SDD-M5 §5.4).

### 7.4 [RIESGO preexistente — NO introducido por M7] Desincronización M4↔foreground
M4 recuerda `target_actual` (su **creencia** de dónde está el foco) para idempotencia
y banda muerta. Si el usuario mueve el foco con el **ratón** (clic), esa creencia
puede divergir del foreground real — **esto ya ocurre hoy** sin M7 (M4 no observa
clics del usuario). Con M7 el síntoma puede notarse tras "liberar por clic": si el
usuario clica a la ventana B y luego mira A, M4 (que cree estar en A) podría no
re-emitir A. **Decisión v1.0:** **no** resolverlo dentro de M7 (fuera de alcance;
preexistente y ortogonal). Se documenta como cuestión abierta para el checkpoint:
una posible mejora futura es que M6 **resincronice** la creencia de M4 con el
monitor del foreground real al detectar un cambio externo de foco (requeriría un
seam aditivo de "resync" en M4, decisión sobre el módulo crítico). **No inventado:**
se anota, no se implementa.

### 7.5 [LAGUNA del SRS] Conjunto exacto de teclas que cuentan como "tecleo"
SRS-07 §4 fija "solo teclado, excluye ratón", pero no enumera el conjunto. Diseño:
`DEFAULT_TYPING_KEYS` (§3.4) como base razonable (caracteres + edición; sin
modificadores en solitario), **configurable** vía `key_codes`. **Cuestión abierta**
para el dueño: ¿incluir modificadores/atajos (Ctrl+C cuenta como "trabajo en la
ventana") o solo producción de caracteres? Se propone caracteres+edición y se deja
configurable; no se inventa el conjunto definitivo.

### 7.6 [RIESGO] `GetAsyncKeyState` y sesión/escritorio
`GetAsyncKeyState` reporta el estado físico de teclas a nivel de sesión interactiva.
En escritorios seguros (UAC, pantalla de bloqueo) puede no reportar; aceptable: en
esos contextos no hay tecleo en ventanas de aplicación y el candado simplemente no
se activa (degradación segura, coherente con §7.3).

---

## 8. Decisiones de diseño significativas → ADR-M7-001

- **D-detect — Detección por sondeo (`GetAsyncKeyState`, bit alto), no hook.** Evita
  message-pump y un segundo hilo; el sondeo a `fps` basta para la ventana de 2 s. §5.
- **D-anchor — Ancla por `hwnd` + liberar/re-anclar al clic.** §2.3, §7.1, §7.2.
- **D-gate — La congelación de M4 se hace en M6 reteniendo el sample, sin modificar
  M4.** M4 (crítico) queda intacto. §6, §1.4.
- **D-clock — Reloj monotónico inyectable, independiente del reloj lógico de M4.**
  §3.3.
- **D-default — `inactivity_ms = 2000` (rango 1500–3000), sesgo al alto por la
  asimetría de error.** SRS-07 §9. Refinamiento adaptativo opcional (4× mediana IKI)
  fuera de alcance v1.0.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Capa K (detección teclado, solo teclado) | M7-RF-001, M7-AC-004 | §2.1, §3.4, §5 |
| Capa T (ventana de inactividad, reloj) | M7-RF-002, M7-AC-001 | §2.2, §3.2, §3.3 |
| Capa A (ancla + foreground) | M7-RF-003/004, M7-AC-002/003 | §2.3, §3.5, §7.2 |
| Seam Win32 + reloj inyectables | M7-RF-005, M7-AC-005 | §4 |
| Sin efectos / determinista | M7-RF-006, M7-AC-005 | §2.4, §3.1 |
| Gate en M6 por `locked` | M6-RF-007 (addendum) | §6, ADR D-gate |
| Desync M4↔foreground (preexistente) | (cuestión abierta) | §7.4 |
