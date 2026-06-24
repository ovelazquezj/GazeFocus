# ADR-M2-001 — Forma del seam inyectable sobre pywin32 y desempate de `left`

| Campo | Valor |
|---|---|
| Módulo | M2 / monitors |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-23 |
| Fuente de verdad | `spec/SRS-02-monitors.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M2.md` |
| Decide sobre | (D1) forma exacta del seam inyectable sobre pywin32; (D2) desempate en el ordenamiento por `left`; (D3, derivada) fuente de `id` |

---

## 1. Contexto

El SRS-02 (§6, nota) exige aislar `EnumDisplayMonitors`/`GetMonitorInfo` "tras una
función inyectable para permitir el mock", de modo que **M2-AC-001..004** se
ejecuten sin múltiples monitores físicos. Además, el SRS-02 §3 ordena la lista por
`left` ascendente y asigna `order` 0..N-1, pero:

- **No define la forma del seam** (qué se inyecta, con qué firma, qué tipo de dato
  cruza la frontera). Es una decisión arquitectónica que condiciona toda la
  testabilidad del módulo y la consistencia con el patrón Win32-detrás-de-capa que
  M5 también usa (SRS-05 §5, M5-RF-006).
- **No define el desempate** cuando dos monitores comparten `left` (topología
  apilada verticalmente). Sin desempate, `order` sería no determinista, violando la
  invariante de orden total que los consumidores (M3, M5) asumen.
- **No define la fuente de `id`** (§3 lo declara `int` sin especificar origen ni
  estabilidad).

Restricciones duras del proyecto: Python 3.11, `pywin32`, un solo proceso, entorno
conda `gazefocus`. Prohibido hardcodear cantidad/posición de monitores y asumir
laptop=izquierda/externo=derecha.

---

## 2. Decisión

### D1 — Seam: una única función `_enumerate_raw_monitors()` inyectada por parámetro con default de producción

- La **única** función que importa y usa `pywin32` es
  `_enumerate_raw_monitors() -> list[RawMonitor]`. Encapsula
  `EnumDisplayMonitors` + `GetMonitorInfo` y devuelve registros **ya
  normalizados a una forma mínima propia del módulo** (no la forma cruda de
  pywin32).
- `get_monitors()` recibe el enumerador como **parámetro inyectable con default
  de producción**:
  ```python
  def get_monitors(_enumerator=_enumerate_raw_monitors) -> list[Monitor]:
      ...
  ```
- `RawMonitor` es la **frontera de datos** y tiene contenido fijo (la
  representación concreta —dict o tupla— la elige el implementador):
  `rect=(left,top,right,bottom)`, `is_primary: bool`, `device: str`.
- Los tests inyectan su propio `_enumerator` (o monkeypatchean la función). **Ningún
  test toca pywin32 ni requiere pantallas físicas.**

### D2 — Desempate del ordenamiento: clave compuesta `(left, top, device)` ascendente, con sort estable

- Clave de orden = `(rect.left, rect.top, device)` ascendente.
- Primario: `left`. Empate en `left` (apilados): gana menor `top` (más arriba).
  Empate en `(left, top)`: desempata `device` (cadena estable del SO).
- Se usa el sort estable de Python (Timsort) como red de seguridad determinista.
- `order` se asigna por posición tras ordenar (`enumerate` → 0..N-1).

### D3 — Fuente de `id`: derivado del `"Device"` de `GetMonitorInfo`, mapeado a `int` determinista

- `id` se deriva de la cadena `"Device"` (p.ej. `\\.\DISPLAY1`) mediante un mapeo
  determinista a `int` (p.ej. parseo del índice del device o hash estable
  documentado).
- **No** se usa `order` como `id` (cambiaría al reconfigurar) ni el `hMonitor` crudo
  (handle volátil entre sesiones).

---

## 3. Alternativas consideradas

### Para D1 (forma del seam)
- **A1. Monkeypatch del símbolo `win32api.EnumDisplayMonitors` directamente.**
  Rechazada: acopla los tests a la API cruda de pywin32 (handles, dc, tuplas
  anidadas), obliga a también mockear `GetMonitorInfo` con su dict de Flags, y
  filtra detalles del SO a la suite de tests. Frágil y verboso.
- **A2. Inyección por parámetro con default de producción (ELEGIDA).** El test pasa
  una función que devuelve `list[RawMonitor]`. Mínima superficie, sin pywin32 en
  test, contrato de datos explícito y estable.
- **A3. Inyección por clase/estrategia (objeto `MonitorSource` con interfaz).**
  Rechazada por ahora: sobre-ingeniería para una sola función pura; añade jerarquía
  sin beneficio. El parámetro-función cubre el caso. (Reevaluable si M5 quisiera
  compartir una capa Win32 común.)
- **A4. Variable de entorno / flag global de "modo test".** Rechazada: estado global
  oculto, anti-patrón de testabilidad, contamina producción.

### Para D2 (desempate)
- **B1. Solo `left`, dejar el resto al orden de enumeración del SO.** Rechazada:
  `EnumDisplayMonitors` no garantiza orden estable; rompe determinismo y la
  invariante `order` reproducible (M2-AC-003 podría volverse no determinista en
  apilados).
- **B2. `(left, top, device)` con sort estable (ELEGIDA).** Orden total,
  determinista, reproducible entre llamadas e independiente del orden del SO.
- **B3. `(left, top)` sin `device`.** Casi suficiente, pero deja un empate residual
  teórico (dos monitores con idéntico `(left, top)` — patológico pero posible con
  clonado/duplicado). `device` cierra el caso a coste cero.
- **B4. Ordenar por centro X del rect en vez de `left`.** Rechazada: contradice el
  texto literal del SRS §3 ("por `left` ascendente"). No se cambia el requisito.

### Para D3 (`id`)
- **C1. `id = order`.** Rechazada: no estable ante reconfiguración; confunde dos
  conceptos (posición lógica vs. identidad de pantalla).
- **C2. `id = hMonitor` (handle crudo).** Rechazada: volátil entre sesiones y
  arranques; no apto como identidad persistente.
- **C3. `id` derivado de `"Device"` (ELEGIDA).** Estable dentro de la sesión y, en
  la práctica, entre sesiones para la misma configuración física.

---

## 4. Consecuencias

### Positivas
- **Testabilidad total sin hardware:** M2-AC-001..004 corren con datos en memoria;
  CI no-Windows puede ejecutar toda la lógica de la Capa B (el seam se mockea).
- **Determinismo:** orden total y `order` reproducibles ante cualquier orden de
  enumeración y ante apilados verticales.
- **Aislamiento del SO:** una sola función toca pywin32; el resto es lógica pura,
  fácil de razonar y de portar/mockear.
- **Contrato de datos explícito** (`RawMonitor`) que desacopla la suite de tests de
  la forma cruda de pywin32.
- **Consistencia con M5:** mismo patrón Win32-detrás-de-seam-inyectable (SRS-05
  M5-RF-006), facilitando una eventual capa Win32 común.

### Negativas / costes
- El desempate `(left, top, device)` introduce una **decisión no presente en el
  SRS**; queda como **cuestión abierta** para el dueño del requisito (ver SDD §6.1).
  Si el SRS luego define otra semántica para apilados, este ADR debe revisarse.
- `RawMonitor` añade una pequeña capa de normalización en la Capa A (mapear el dict
  de `GetMonitorInfo` a la forma mínima). Coste marginal, justificado por el
  desacople.
- El parámetro `_enumerator` con prefijo `_` señala "uso interno/test"; debe quedar
  fuera de la documentación pública para no inducir a consumidores a inyectarlo en
  producción.
- `id` derivado de `"Device"` asume que `GetMonitorInfo` expone `"Device"`
  fiablemente; si algún backend no lo hiciera, se requiere un fallback documentado
  (riesgo menor, anotado en SDD §6.2).

### Neutras / seguimiento
- DPI-awareness (SDD §6.5) **no** lo resuelve este ADR; debe fijarse a nivel de
  proceso (M0/orquestador) para que M2 y M5 compartan espacio de coordenadas.
- El caso N=0 (enumeración vacía) y el de 0/>1 primarios (SDD §6.3, §6.4) quedan
  como cuestiones abiertas del SRS; este ADR no las cierra.
