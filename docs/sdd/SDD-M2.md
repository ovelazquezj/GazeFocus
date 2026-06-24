# SDD-M2 — Dynamic Monitor Topology

| Campo | Valor |
|---|---|
| Módulo | M2 / monitors |
| Documento | SDD (Software Design Description) |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-02-monitors.md` (v1.0, DRAFT) |
| ADR relacionados | `docs/adr/ADR-M2-001-seam-y-empates-left.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción ni
> describe la implementación final de `src/monitors/topology.py`, únicamente su
> contrato y arquitectura. El artefacto de software lo produce el agente de
> implementación, no este SDD.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar la detección en runtime de la topología real de monitores en Windows 11
y su exposición ordenada de izquierda a derecha, **sin hardcodear** número ni
posición de pantallas, y **sin asumir** que el portátil está a la izquierda o el
externo a la derecha (restricción dura, SRS §2 y §1).

### 1.2 Alcance — trazabilidad a requisitos funcionales
Este diseño cubre y traza directamente:

| Requisito (SRS §4) | Cubierto por (sección de este SDD) |
|---|---|
| **M2-RF-001** Enumerar todos los monitores activos vía `EnumDisplayMonitors`. | §2 (capa de enumeración), §4 (seam), §5.1 |
| **M2-RF-002** Para cada monitor obtener `rect` en coordenadas del escritorio virtual e `is_primary` vía `GetMonitorInfo`. | §2, §5.1, §5.2 |
| **M2-RF-003** Ordenar por `left` ascendente y asignar `order` 0..N-1 (izq→der). | §3, §5.3, §5.4 |
| **M2-RF-004** Soportar N≥1; con N=1 lista de un elemento. | §3, §5 |
| **M2-RF-005** `get_monitors()` re-consulta el estado en cada llamada (refleja reconfiguraciones sin reiniciar). | §3, §5.5 |

### 1.3 Alcance — trazabilidad a criterios de aceptación
El diseño está construido para que estos criterios (SRS §6) sean verificables
**sin múltiples monitores físicos**, gracias al seam de §4:

| Criterio (SRS §6) | Habilitado por |
|---|---|
| **M2-AC-001** Mock de 2 monitores horizontales → orden por `left`, `order` 0 y 1. | §4 (seam), §5.3, §5.4 |
| **M2-AC-002** Mock de 1 monitor → lista len 1, `order=0`, `is_primary=True`. | §3, §4, §5 |
| **M2-AC-003** Mock de 3 monitores enumerados desordenados → salida ordenada izq→der. | §4, §5.3 |
| **M2-AC-004** Contrato de tipos: cada `Monitor` tiene `id, rect, is_primary, order` con tipos correctos. | §3, §4 |

### 1.4 Fuera de alcance (restricciones, SRS §5)
- Sin dependencia de M1 ni de visión. M2 **no** conoce yaw/pose ni cámara.
- Sin escritura a disco (módulo puramente de lectura de estado del SO).
- **No** abrir, mover ni manipular ventanas (eso es M5 / actuator).
- M2 no decide foco ni calibra (eso es M4/M3); solo expone topología.

---

## 2. Vista de componentes

`get_monitors()` se descompone en **dos capas** con responsabilidades disjuntas.
La frontera entre ellas es exactamente el **seam inyectable** (§4).

```
                       get_monitors() -> list[Monitor]
                                 │
        ┌────────────────────────┴─────────────────────────┐
        ▼                                                   ▼
 ┌───────────────────────────┐              ┌──────────────────────────────┐
 │ Capa A: Enumeración Win32 │              │ Capa B: Normalización/Orden  │
 │ (frontera con pywin32)    │   raw rects  │ (lógica pura, sin Win32)     │
 │                           │ ───────────► │                              │
 │ EnumDisplayMonitors       │  list[Raw]   │  - construye dicts Monitor   │
 │ + GetMonitorInfo          │              │  - ordena por 'left' asc     │
 │                           │              │  - asigna 'order' 0..N-1     │
 │ = el SEAM inyectable      │              │  - asigna 'id' estable       │
 └───────────────────────────┘              └──────────────────────────────┘
        ▲                                                   ▲
   se MOCKEA en test                            se TESTEA con datos crudos
   (sin hardware)                               inyectados (sin Win32)
```

### 2.1 Capa A — Enumeración Win32 (la frontera con pywin32)
**Responsabilidad única:** invocar `win32api.EnumDisplayMonitors()` y, por cada
handle de monitor devuelto, invocar `win32api.GetMonitorInfo(hmonitor)` para
obtener su rectángulo en el escritorio virtual y su flag de primario. Devuelve
una **lista de registros crudos** (forma definida en §4.2) y **nada más**: no
ordena, no normaliza tipos, no asigna `order`.

Esta capa es la **única** que importa/usa `pywin32`. Todo lo dependiente del
sistema operativo está confinado aquí. Es lo que se sustituye por un mock en los
tests (§4).

> Cumple **M2-RF-001** (enumerar activos) y **M2-RF-002** (rect virtual +
> `is_primary` por monitor).

### 2.2 Capa B — Normalización y ordenamiento (lógica pura)
**Responsabilidad única:** transformar la lista de registros crudos de la Capa A
en la `list[Monitor]` del contrato (§3): normaliza tipos, ordena por `left`
ascendente con desempate determinista (§5.3, ADR-M2-001), y asigna `order`
0..N-1 e `id` estable. **No contiene ninguna llamada a Win32**, por lo que es
testeable de forma totalmente determinista con datos crudos inyectados.

> Cumple **M2-RF-003** (orden + `order`) y **M2-RF-004** (N≥1 incluyendo N=1).

### 2.3 Orquestación — `get_monitors()`
Función pública del módulo. En **cada llamada**: (1) invoca la Capa A a través
del seam para obtener el estado actual; (2) pasa el resultado a la Capa B; (3)
devuelve la `list[Monitor]`. No cachea (§5.5), por lo que refleja
reconfiguraciones del SO sin reiniciar el proceso.

> Cumple **M2-RF-005** (re-consulta en cada llamada).

---

## 3. Contrato de E/S exacto

### 3.1 Tipo `Monitor`
```python
Monitor = {
    "id":         int,                              # identificador estable de la pantalla
    "rect":       (left, top, right, bottom),       # tuple[int, int, int, int], coords escritorio virtual
    "is_primary": bool,                             # True solo en el monitor primario
    "order":      int,                              # índice izq→der, base 0 (0..N-1)
}
```
- `rect` es una **tupla de 4 enteros** `(left, top, right, bottom)` en coordenadas
  del **escritorio virtual** (§5.1). `right`/`bottom` son exclusivos al estilo
  Win32 RECT (ancho = `right - left`). Idéntico al espacio de coordenadas que
  M5 usa con `GetWindowRect` (consistencia inter-módulo, SRS-05 §4).
- `is_primary` es `bool` nativo (no `int` 0/1).
- `order` e `id` son `int`.

### 3.2 `get_monitors() -> list[Monitor]`
```python
get_monitors() -> list[Monitor]   # ordenada por 'left' ascendente; 'order' = índice izq→der, base 0
```
- **Orden de la lista:** estrictamente **ascendente por `rect.left`**. El índice
  de cada elemento en la lista coincide con su campo `order`
  (`lista[i]["order"] == i`).
- **`order`:** índice izquierda→derecha, base 0; el monitor más a la izquierda
  tiene `order = 0`, el más a la derecha `order = N-1`.
- **Cardinalidad:** `N >= 1`. Con **N = 1** se devuelve una lista de **un**
  elemento con `order = 0` (y, en un sistema normal, `is_primary = True`).
  La lista **nunca** es vacía en un sistema Windows con sesión interactiva
  (siempre hay al menos el monitor primario); ver §6 para el caso degenerado de
  enumeración vacía.
- **Frescura:** cada invocación **re-consulta** el estado del SO (§5.5). No hay
  estado compartido ni caché entre llamadas; dos llamadas tras una
  reconfiguración devuelven listas distintas.
- **Pureza de efectos:** la función **no escribe a disco** y **no manipula
  ventanas** (SRS §5). Es una lectura idempotente del estado actual.

### 3.3 Garantías de invariantes (post-condiciones)
Para la lista `L` devuelta:
1. `len(L) >= 1`.
2. `L` está ordenada de forma no decreciente por `left` (con desempate, §5.3).
3. `L[i]["order"] == i` para todo `i`.
4. El conjunto de `order` es exactamente `{0, 1, ..., N-1}` (sin huecos ni
   duplicados).
5. A lo sumo un elemento tiene `is_primary == True` (§5.2; ver §6 para el caso
   de cero primarios reportados por el SO).
6. Todos los campos cumplen los tipos de §3.1 (verificado por **M2-AC-004**).

---

## 4. Seam inyectable para test SIN hardware

### 4.1 Definición del seam
El **seam** es la frontera de la **Capa A** (§2.1): la función única detrás de la
cual se aíslan `EnumDisplayMonitors` y `GetMonitorInfo`. Se nombra de forma
canónica:

```python
def _enumerate_raw_monitors() -> list[RawMonitor]:
    """Única función que toca pywin32. Devuelve registros crudos (§4.2).
       Es el punto de inyección/mock para M2-AC-001..004."""
```

- **Es la frontera que la SRS §6 (nota) exige** aislar tras "una función
  inyectable para permitir el mock".
- La Capa B y `get_monitors()` **dependen de esta función, no de pywin32**. En
  producción `get_monitors()` la llama directamente; en test se sustituye.

**Mecanismo de inyección (decisión, ver ADR-M2-001):** parámetro inyectable con
default de producción, de forma que el test no dependa de detalles de import:

```python
def get_monitors(_enumerator=_enumerate_raw_monitors) -> list[Monitor]:
    raw = _enumerator()          # seam: producción o mock
    return _normalize_and_order(raw)   # Capa B, pura
```

El test pasa su propio `_enumerator` (o, equivalentemente, monkeypatchea
`_enumerate_raw_monitors`). **Ningún test importa ni invoca pywin32.** Esto
satisface directamente la nota de SRS §6: *"los tests mockean la capa pywin32; no
requieren múltiples monitores físicos"*.

### 4.2 Forma de los datos crudos que devuelve la capa pywin32
Esta es la **forma exacta** que el mock debe imitar. Se deriva de la API real de
`pywin32`:

- `win32api.EnumDisplayMonitors()` devuelve una secuencia de tuplas, una por
  monitor activo. Cada tupla es aproximadamente
  `(hMonitor, hdcMonitor, (l, t, r, b))`, donde `hMonitor` es el handle (PyHANDLE)
  y la tercera componente es el rect de intersección.
- `win32api.GetMonitorInfo(hMonitor)` devuelve un `dict` con, entre otras claves:
  - `"Monitor"`: tupla `(left, top, right, bottom)` — **rect completo del
    monitor en coordenadas del escritorio virtual** (este es el `rect` del
    contrato, §5.1).
  - `"Work"`: tupla del área de trabajo (excluye barra de tareas) — **no se usa**
    en M2.
  - `"Flags"`: entero; el bit `MONITORINFOF_PRIMARY` (valor `1`) indica el
    monitor primario (§5.2).
  - `"Device"`: string del dispositivo (p.ej. `\\.\DISPLAY1`) — candidato para
    `id` estable (§5.4).

**`RawMonitor` (contrato interno entre Capa A y Capa B):** para no acoplar la
Capa B a la forma cruda de pywin32, la Capa A **normaliza a una forma mínima y
estable** que el mock reproduce trivialmente. Forma propuesta (tupla o dict
pequeño; la decisión fina es del implementador, pero el SDD fija el **contenido**):

```python
RawMonitor = {
    "rect":       (left, top, right, bottom),   # del campo "Monitor" de GetMonitorInfo
    "is_primary": bool,                          # (Flags & MONITORINFOF_PRIMARY) != 0
    "device":     str,                           # del campo "Device" (para id estable)
}
```

### 4.3 Cómo el mock sustituye los datos
El mock **no necesita handles ni pywin32**: provee directamente la lista de
`RawMonitor`. Ejemplos por criterio de aceptación:

- **M2-AC-001 (2 horizontales):** el mock retorna
  `[{"rect": (0,0,1920,1080), "is_primary": True, "device": r"\\.\DISPLAY1"},
    {"rect": (1920,0,3840,1080), "is_primary": False, "device": r"\\.\DISPLAY2"}]`.
  Esperado: orden por `left` (ya en orden), `order` 0 y 1.
- **M2-AC-002 (1 monitor):** el mock retorna una lista de **un** `RawMonitor` con
  `is_primary=True`. Esperado: `len==1`, `order=0`, `is_primary=True`.
- **M2-AC-003 (3 desordenados):** el mock retorna los `RawMonitor` en orden de
  enumeración **mezclado** (p.ej. `left` = `1920`, `-1920`, `0`). Esperado: la
  Capa B los ordena a `-1920, 0, 1920` con `order` 0,1,2. Cubre topología con
  monitor a la **izquierda del primario** (coordenadas negativas), que es
  precisamente lo que la restricción "no asumir laptop=izquierda" requiere
  manejar.
- **M2-AC-004 (contrato):** sobre cualquier mock, se verifica que cada `Monitor`
  tenga `id:int, rect:tuple[int×4], is_primary:bool, order:int`.

> Resultado: **M2-AC-001..004 se ejecutan con un único monitor físico (o
> ninguno, en CI)**, porque la única dependencia de hardware vive detrás del seam
> y se reemplaza por datos en memoria.

---

## 5. Decisiones de diseño

### 5.1 `rect` en coordenadas del escritorio virtual
Se toma del campo `"Monitor"` del dict de `GetMonitorInfo` (no de `"Work"`). Ese
rect ya viene expresado en el **espacio del escritorio virtual** de Windows: el
monitor primario tiene su origen en `(0,0)` y los demás monitores tienen
coordenadas relativas a él, **pudiendo ser negativas** (un monitor a la izquierda
del primario tiene `left < 0`). Esto es esencial para no asumir posiciones y para
ser consistente con `GetWindowRect` que M5 usará sobre el mismo espacio
(SRS-05 §4). Se conserva la convención Win32 RECT: `right`/`bottom` exclusivos.

### 5.2 Determinación de `is_primary`
Se deriva del campo `"Flags"` de `GetMonitorInfo`:
`is_primary = (flags & MONITORINFOF_PRIMARY) != 0` (constante de valor `1`). No se
infiere de la posición (`left==0` **no** se usa como heurística de primario,
porque acoplaría a una topología concreta). El sistema garantiza normalmente
exactamente un primario; el manejo de 0 ó >1 primarios reportados se trata en §6.

### 5.3 Criterio de ordenamiento estable por `left` y manejo de empates
- **Clave primaria:** `rect.left` ascendente. Implementa el "izq→der" del SRS.
- **Empates:** dos monitores pueden compartir `left` en topologías **apiladas
  verticalmente** (uno encima de otro), caso que el SRS **no especifica**
  (laguna, ver §6). Para garantizar un orden **total y determinista** (invariante
  §3.3.4), se define un desempate explícito (ADR-M2-001):
  **clave de orden = `(left, top, device)`** ascendente. Así, ante igual `left`,
  gana el de menor `top` (más arriba), y ante igual `(left, top)` se desempata por
  `device` (cadena estable del SO). Esto hace el orden **total, estable y
  reproducible** entre llamadas, sin depender del orden de enumeración del SO.
- **Estabilidad adicional:** se usa un sort estable (Timsort de Python) para que
  cualquier resto de empate preserve el orden de entrada de forma determinista.

### 5.4 Asignación de `order` e `id`
- **`order`:** tras ordenar, se asigna `order = i` por posición
  (`enumerate`), garantizando `{0..N-1}` sin huecos y `lista[i]["order"]==i`.
- **`id`:** identificador **estable** de la pantalla, derivado del campo
  `"Device"` (cadena `\\.\DISPLAYk`) mapeado a `int` de forma determinista. **No**
  se usa `order` como `id` (cambiaría al reconfigurar), ni el `hMonitor` crudo (es
  un handle volátil que cambia entre sesiones). La decisión fina del mapeo
  device→int la documenta ADR-M2-001 (alternativas: índice del device, hash
  estable). `id` es informativo/diagnóstico; el consumidor canónico para
  resolución es `order` (SRS-03, SRS-05 usan `order`).

### 5.5 Re-consulta en cada llamada (sin caché) — justificación
**M2-RF-005** exige reflejar reconfiguraciones sin reiniciar el proceso. Windows
permite cambiar la topología en caliente (conectar/desconectar pantallas,
reordenar, cambiar primario). Un caché introduciría **estado obsoleto** tras esos
eventos y rompería a los consumidores: M3 (calibración asume el `order` vigente) y
M5 (resuelve ventanas por `rect` vigente). Coste: `EnumDisplayMonitors` +
`GetMonitorInfo` es una operación local barata (microsegundos–milisegundos), y
`get_monitors()` no está en un lazo de alta frecuencia (se llama en setup de
calibración y en cada `FocusEvent`, no por frame). Por tanto: **sin caché**; cada
llamada es una foto fresca del estado. Esto además mantiene la función **sin
estado**, lo que simplifica los tests (cada test inyecta su propio enumerador).

---

## 6. Riesgos / cuestiones abiertas

> Conforme a las reglas duras: las lagunas/contradicciones del SRS **no se
> resuelven inventando requisitos**; se documentan aquí. Donde el diseño toma una
> decisión para poder avanzar, se marca como **[decisión de diseño, no
> requisito]** y se traza al ADR.

1. **[LAGUNA del SRS] Empates en `left` (topología vertical/apilada).** El SRS §3
   ordena por `left` ascendente pero **no define** qué ocurre cuando dos monitores
   comparten `left` (apilados verticalmente). Sin desempate, el orden y por tanto
   `order` serían no deterministas. **Decisión de diseño (ADR-M2-001):** desempatar
   por `(left, top, device)`. **Cuestión abierta para el dueño del SRS:** ¿es
   correcto que un monitor "arriba" obtenga menor `order` que el de "abajo"? El
   modelo izq→der de M3 (calibración por yaw horizontal) puede no tener semántica
   clara para pantallas apiladas verticalmente. **No se inventa requisito**; se
   pide aclaración.

2. **[LAGUNA del SRS] Definición de `id`.** El contrato (§3) declara `id: int`
   pero el SRS **no especifica** su fuente ni su estabilidad. Riesgo: si `id` se
   derivara de `order`, no sería estable ante reconfiguración; si se derivara del
   `hMonitor`, sería volátil entre sesiones. **Decisión de diseño (ADR-M2-001):**
   derivar `id` del `"Device"` de `GetMonitorInfo`. **Cuestión abierta:**
   confirmar si algún consumidor necesita que `id` sea estable entre sesiones o si
   basta con que sea único dentro de una llamada.

3. **[LAGUNA del SRS] Monitor primario ausente o múltiple.** §3 implica un único
   primario, pero el SRS no especifica el comportamiento si `GetMonitorInfo`
   reportara **cero** primarios (configuración anómala) o **más de uno**. El
   diseño garantiza "a lo sumo uno" como post-condición, pero el manejo del caso
   degenerado (¿error?, ¿elegir uno?, ¿todos `False`?) **no está especificado**.
   **No se inventa**; se documenta como cuestión abierta. Propuesta neutral
   (pendiente de aprobación): no fabricar un primario; exponer tal cual lo reporte
   el SO. En la práctica Windows con sesión interactiva siempre tiene exactamente
   uno.

4. **[LAGUNA del SRS] Enumeración vacía (N=0).** El SRS exige N≥1 (M2-RF-004) y
   asume que siempre hay al menos un monitor. No define el comportamiento si
   `EnumDisplayMonitors` devolviera lista vacía (sesión sin pantalla, RDP en
   ciertos modos, servicio sin escritorio). **Cuestión abierta:** ¿`get_monitors()`
   debe devolver `[]`, lanzar excepción, o es un estado imposible por contrato? El
   contrato actual (§3.2) dice "nunca vacía en sesión interactiva" pero esto es una
   suposición, no un requisito explícito del SRS.

5. **[Ambigüedad de semántica de `rect`] Coordenadas físicas vs. lógicas (DPI).**
   El SRS dice "coordenadas del escritorio virtual" pero **no menciona DPI
   awareness**. En sistemas con escalado por monitor (per-monitor DPI), los rects
   que devuelve Win32 dependen del **DPI-awareness del proceso**. Si M5 (que
   compara contra `GetWindowRect`) y M2 no comparten el mismo DPI-awareness, los
   rects podrían estar en espacios distintos y la selección de ventana por centro
   fallaría. **Cuestión abierta / coordinación inter-módulo:** definir y fijar el
   DPI-awareness del proceso a nivel de M0/orquestador, de modo que M2 y M5 vean
   el mismo espacio de coordenadas. Excede el alcance de M2 pero **lo afecta**.

6. **[Coste de pruebas / fuera de alcance de CI]** Toda la lógica de M2 es
   testeable sin hardware gracias al seam (§4), pero la **verificación real** de
   que los rects coinciden con la topología física solo es comprobable en una
   máquina Windows con la configuración objetivo. El SRS no pide una prueba manual
   para M2 (a diferencia de M5 §6 nota); se anota como riesgo residual, no como
   gap del SRS.

7. **[Consistencia de contrato] `rect` como tupla vs. lista en round-trip.** El
   SRS fija `rect` como tupla `(l,t,r,b)`. Si en algún punto se serializara
   (no en M2, que no escribe a disco, pero sí indirectamente vía consumidores),
   una lista JSON volvería como `list`, no `tuple`, y rompería M2-AC-004 si se
   reusara. M2 **no serializa** (SRS §5: sin escritura a disco), así que el riesgo
   está acotado a no introducir serialización dentro de M2. Anotado para evitar
   regresiones.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Capa A (seam pywin32) | M2-RF-001, M2-RF-002 | §2.1, §4 |
| Capa B (orden/normalización) | M2-RF-003, M2-RF-004 | §2.2, §5.3, §5.4 |
| `get_monitors()` sin caché | M2-RF-005 | §2.3, §5.5 |
| Contrato `Monitor` y lista | M2-AC-004 | §3 |
| Seam inyectable + forma cruda | M2-AC-001..004 | §4 |
| Desempate `(left, top, device)` | M2-RF-003 (refuerzo) | §5.3, ADR-M2-001 |
| Derivación de `id` | (laguna SRS) | §5.4, §6.2, ADR-M2-001 |
