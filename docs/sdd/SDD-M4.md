# SDD-M4 — Focus Decision Logic (módulo M4 / decision)

| Campo | Valor |
|---|---|
| Documento | SDD (Software Design Description) |
| Módulo | M4 / decision |
| Versión | 1.0 |
| Fuente de verdad | `spec/SRS-04-decision.md` (v1.0, DRAFT) |
| Dependencias DONE | M1 (`PoseEstimator` / `PoseSample`, SDD-M1), M3 (`load_calibration()`, SDD-M3) |
| Consumido por | M5 (actuator) |
| ADR relacionado | `docs/adr/ADR-M4-001-reloj-logico-orden-banda-muerta-debounce-y-pesos.md` |
| Estado | DRAFT |

> Este documento es **solo de diseño**. No contiene código de producción ni
> describe la implementación final de `src/decision/decider.py`, únicamente su
> contrato, arquitectura, seams de prueba y decisiones. El artefacto de software
> lo produce el agente de implementación, no este SDD. Las firmas, nombres de
> claves y estructuras que aparecen son **contrato de diseño** para el agente
> implementador, no implementación.

> **Nota crítica del módulo.** M4 es el módulo **crítico** del sistema (SRS-04
> §1). Su corrección (suavizado, banda muerta, histéresis temporal) determina la
> estabilidad del foco percibido por el usuario. El diseño prioriza
> **determinismo reproducible** (M4-AC-006) sobre cualquier otra propiedad.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el componente que convierte el flujo de **yaw** de M1 (`PoseSample`) en
una decisión **estable** de "monitor objetivo" (`target_order`), aplicando
**suavizado**, **banda muerta** e **histéresis temporal (debounce)** para evitar
cambios de foco espurios. Expone `class Decider` con
`update(sample) -> FocusEvent | None`. Trazado directo al SRS-04 §1 y §3.

M4 **solo decide y emite eventos** (`FocusEvent`); **no** da foco a ventanas
(eso es M5), **no** llama a Win32, **no** conoce ventanas ni geometría de
pantallas, **no** escribe a disco. Trabaja **únicamente** con el `order` de
monitor (SRS-04 §5).

### 1.2 Requisitos funcionales cubiertos (trazabilidad a SRS-04 §4)

| ID | Requisito | Dónde se diseña |
|---|---|---|
| **M4-RF-001** | Yaw suavizado por media móvil ponderada de los últimos K samples válidos, mayor peso a recientes (K y pesos configurables; K default 5). | §2 capa (a), §5.1 |
| **M4-RF-002** | Descartar `valid=False` sin alterar el estado suavizado (no degradar hacia 0). | §2 capa (b), §5.6 |
| **M4-RF-003** | Mapear yaw suavizado → `target_order` usando fronteras de M3. | §2 capa (c), §5.2 |
| **M4-RF-004** | Banda muerta: si el yaw cae dentro de `dead_band` alrededor de una frontera, no cambiar el target. | §2 capa (d), §5.3 (semántica G-5) |
| **M4-RF-005** | Debounce temporal: emitir `FocusEvent` solo si el candidato (distinto del actual) se mantiene ≥ T ms (T default 500, configurable). | §2 capa (e), §5.4 |
| **M4-RF-006** | Idempotencia: sin cambio confirmado → `None` (no re-emitir el monitor activo). | §2 capa (f), §5.5 |
| **M4-RF-007** | Estado inicial: el primer target confirmado se emite tras cumplir el debounce; antes, `update` devuelve `None`. | §2 capa (f), §5.5 |

### 1.3 Criterios de aceptación cubiertos (trazabilidad a SRS-04 §6)
El diseño existe para que estos tests pasen **sin hardware**, con secuencias
sintéticas de yaw + timestamps inyectados (SRS-04 §6, nota; ver §4):

| ID | Criterio | Mecanismo de diseño que lo habilita |
|---|---|---|
| **M4-AC-001** | Cruce de frontera sostenido > T: emite **exactamente un** `FocusEvent` con el `target_order` correcto. | Mapeo §5.2 + debounce §5.4 + idempotencia §5.5. Mapa inyectado §4.1, ts inyectado §4.2. |
| **M4-AC-002** | Cruce breve (< T) y retorno: **no** emite evento (anti-glance). | Debounce §5.4 (el candidato no alcanza T → no se confirma). |
| **M4-AC-003** | Oscilación dentro de la banda muerta: **no** emite eventos. | Banda muerta §5.3 (mantiene el target actual). |
| **M4-AC-004** | Ráfaga de `valid=False` intercalados: el suavizado no colapsa a 0 ni emite eventos espurios. | Descarte §5.6 (no toca el suavizado ni el reloj de debounce). |
| **M4-AC-005** | Permanencia en el mismo monitor: `update` siempre devuelve `None`. | Idempotencia §5.5. |
| **M4-AC-006** | Determinismo: misma secuencia de (sample, ts) → misma secuencia de eventos en dos corridas. | Tiempo **inyectable** vía `sample["ts"]` (§3.4, §5.7); sin estado global, sin reloj de pared, sin azar. ADR-M4-001 D-clock. |

### 1.4 Fuera de alcance (no diseñar aquí)
- Dar/quitar foco a ventanas o llamar a Win32 (eso es M5; SRS-04 §2/§5).
- Conocimiento de ventanas, geometría o `rect` de monitores. M4 solo usa `order`
  (SRS-04 §5).
- Producción del mapa de calibración (eso es M3; M4 lo **consume** vía
  `load_calibration()`).
- Estimación de yaw (eso es M1; M4 consume `PoseSample` tal cual).
- Escritura a disco (SRS-04 §5).
- El report `artifacts/reports/m4_check.json` (SRS-04 §7/§8): artefacto de la
  fase de validación, no del componente; fuera del contrato de `decider.py`.

### 1.5 Restricciones de diseño (SRS-04 §2 y §5 — restricciones duras)
- Stack: Python 3.11, NumPy. Entorno conda `gazefocus` (`environment.yml` raíz:
  `python=3.11`, `numpy`). M4 **no** introduce dependencias nuevas.
- **Prohibido** llamar a M5 o a Win32 directamente; M4 solo decide y emite
  eventos (SRS-04 §2).
- M4 **no conoce ventanas ni Win32**; solo trabaja con `order` de monitor
  (SRS-04 §5).
- **Determinista** respecto a la secuencia de entrada y los timestamps; testeable
  con tiempo inyectado (SRS-04 §5, M4-AC-006).
- **Sin escritura a disco** (SRS-04 §5).
- Sin estado global mutable fuera del objeto `Decider` (coherencia con SDD-M1 §5
  / SDD-M3 §1.5).

### 1.6 Convención de imports (fijada por el proyecto)
Imports **absolutos** con `src/` en el `pythonpath` (vía `pyproject.toml` para
tests; en producción M6 añade `src/` a `sys.path`), igual que SDD-M3 §1.6.

```python
from vision.pose_estimator import PoseSample      # M1 — solo el contrato/tipo (SDD-M1 §3.1)
from calibration.calibrate import load_calibration  # M3 — productor del mapa (SDD-M3 §2)
```

> **Cómo se inyectan las entradas (aclaración pedida por el encargo).** El SRS-04
> §3 dice que M4 recibe "stream de `PoseSample`" y "mapa de `load_calibration()`",
> pero **no** documenta el mecanismo de inyección. Decisión de diseño (aditiva,
> sin inventar requisito; ver §6 C-1 y ADR-M4-001 D-inject):
> - **El mapa de calibración se inyecta en el constructor** como un `dict` en
>   memoria (el resultado de `load_calibration()`), **no** lo lee `Decider` del
>   disco. M4 **no toca disco** (SRS-04 §5): es M6 (orquestador) quien llama
>   `load_calibration()` una vez y pasa el `dict` a `Decider(...)`. En test, se
>   pasa un `dict` literal en memoria (§4.1).
> - **El stream de `PoseSample` se consume sample-a-sample** vía
>   `update(sample)`: no hay un bucle de lectura dentro de `Decider`. Quien posee
>   el `PoseEstimator` (M6) llama `pose.read()` y pasa cada `PoseSample` a
>   `Decider.update(...)`. Así `Decider` no acopla a M1 ni arranca cámara; es una
>   función de estado puro sobre la secuencia de samples. En test, se pasa una
>   secuencia sintética de dicts (§4.2). Esto preserva el contrato de §3
>   (`update(sample) -> FocusEvent | None`) y mantiene M4 desacoplado de M1.
> - Convención de `order`: el `target_order` que M4 emite es el mismo `order` de
>   monitor de M2/M3 (`anchor.order`, `boundary.between`), base 0, izq→der. M4 lo
>   propaga sin traducción (no conoce `id`/`rect`). Ver §6 G-3.

---

## 2. Vista de componentes

### 2.1 Componente público
`class Decider` (en `src/decision/decider.py`) con interfaz pública exacta del
SRS-04 §3:

```
Decider(calibration: dict, ...)            # ver §3.3 para la firma completa
  update(sample: PoseSample) -> FocusEvent | None   # None si no hay cambio confirmado
```

`update(...)` es **la única superficie pública** del flujo de decisión (más el
constructor). Las seis capas internas (a)–(f) son detalle de implementación
encapsulado dentro de la clase. `Decider` mantiene **todo** su estado interno
(buffer de samples, target actual, candidato y su marca de tiempo); no hay
estado global mutable.

### 2.2 Diagrama de capas internas

```
                          Decider  (objeto público, único estado mutable)
   ┌────────────────────────────────────────────────────────────────────────┐
   │  update(sample) ──►                                                      │
   │     │                                                                    │
   │     ▼                                                                    │
   │  (b) Filtro de validez  ── sample["valid"] is False ─► descartar:        │
   │     │                       NO toca suavizado, NO toca reloj de debounce │
   │     │                       (M4-RF-002) ─────────────────────► return None
   │     ▼  (valid is True)                                                   │
   │  (a) Suavizado: media móvil ponderada de los últimos K válidos          │
   │     │   buffer de K (default 5), pesos con mayor peso a recientes        │
   │     │   ──► yaw_suavizado : float                                        │
   │     ▼                                                                    │
   │  (c) Mapeo yaw_suavizado ──► target_order  (fronteras de M3)            │
   │     │   ──► order_geometrico : int   (en qué banda cae el yaw)          │
   │     ▼                                                                    │
   │  (d) Banda muerta (histéresis espacial) — M4-RF-004 / G-5              │
   │     │   si |yaw_suavizado − b.yaw| <= b.dead_band para la frontera      │
   │     │   que se cruzaría ► MANTENER target actual (candidato := actual)  │
   │     │   ──► target_candidato : int                                      │
   │     ▼                                                                    │
   │  (e) Debounce temporal (histéresis temporal) — M4-RF-005              │
   │     │   reloj lógico = sample["ts"]                                     │
   │     │   si candidato != target_actual y estable >= T ► CONFIRMAR        │
   │     ▼                                                                    │
   │  (f) Idempotencia + estado inicial — M4-RF-006 / M4-RF-007            │
   │         confirmado y distinto del actual ► emitir FocusEvent            │
   │         sin cambio ► return None ; actualizar target_actual            │
   └────────────────────────────────────────────────────────────────────────┘
```

> **Orden de evaluación (decisión arquitectónica, ADR-M4-001 D-order):**
> `(b) validez → (a) suavizado → (c) mapeo → (d) banda muerta → (e) debounce →
> (f) idempotencia`. La banda muerta se evalúa **antes** del debounce: primero se
> decide el *candidato geométrico* respetando la histéresis espacial (la banda
> muerta puede forzar `candidato := target_actual`), y **luego** el debounce
> aplica la histéresis temporal sobre ese candidato. Justificación en §5.8 y
> ADR-M4-001.

### 2.3 (a) Suavizado — media móvil ponderada (M4-RF-001)
- **Responsabilidad:** mantener un buffer de los **últimos K samples válidos**
  (`yaw_deg` de samples con `valid is True`), default **K=5**, y calcular una
  **media móvil ponderada** con **mayor peso a los más recientes**. K y los pesos
  son **configurables** por constructor (§3.3).
- Es **lógica pura** sobre el buffer: entra el buffer de yaws válidos, sale
  `yaw_suavizado: float`. No hace I/O.
- El buffer es FIFO de tamaño K: al llegar un válido nuevo, se inserta y se
  descarta el más viejo si se supera K.
- Con **menos de K** válidos acumulados (arranque), se promedia sobre los que
  haya (los pesos se renormalizan al subconjunto presente; ver §5.1).
- **`valid=False` no entra aquí** (lo filtra (b)): el buffer **no** se rellena
  con ceros ni se altera (M4-RF-002, §5.6).
- Forma exacta de los pesos por defecto y normalización: **§5.1** (decisión
  arquitectónica en ADR-M4-001 D-weights).

### 2.4 (b) Filtro de validez — descarte de `valid=False` (M4-RF-002)
- **Responsabilidad:** si `sample["valid"] is False`, **descartar** el sample
  **sin alterar ningún estado**: ni el buffer de suavizado, ni el `target_actual`,
  ni el candidato, ni el **reloj de debounce** (el `ts` del sample inválido no se
  usa como avance temporal del debounce, §5.6). `update` devuelve `None`.
- **No** se degrada el yaw suavizado hacia 0 (M4-RF-002): el último
  `yaw_suavizado` sigue siendo el de los últimos válidos. Esto es lo que evita el
  colapso a 0 de M4-AC-004.
- Es el **primer** paso de `update` (gate de entrada). Detalle en §5.6.

### 2.5 (c) Mapeo yaw→`target_order` — fronteras de M3 (M4-RF-003)
- **Responsabilidad:** dado `yaw_suavizado` y las `boundaries` del mapa de M3,
  determinar a **qué banda (monitor)** pertenece geométricamente el yaw: el
  `order` del monitor cuya banda contiene el yaw, usando las fronteras ordenadas.
- Con `boundaries` ordenadas por `yaw` ascendente (invariante de M3, SDD-M3
  §3.5), el `order` geométrico se obtiene contando cuántas fronteras quedan a la
  izquierda del yaw (§5.2). Para **N=1** (sin fronteras) el resultado es siempre
  `order=0` (§5.2, §6 G-7).
- Lógica pura: entra `(yaw_suavizado, boundaries/anchors)`, sale `int`.
- **Importante:** esta capa produce el *order geométrico crudo*; la decisión de
  **cambiar o no** el target la modula la banda muerta (d) y el debounce (e). El
  mapeo por sí solo **no** emite eventos.

### 2.6 (d) Banda muerta — histéresis espacial (M4-RF-004, G-5)
- **Responsabilidad:** evitar cambios de target cuando el yaw está **cerca de una
  frontera** (zona de incertidumbre). Si el `order` geométrico (c) **difiere** del
  `target_actual`, se examina la(s) frontera(s) que se cruzaría(n); si
  `|yaw_suavizado − b.yaw| <= b.dead_band` para esa frontera, **se mantiene el
  target actual** (`candidato := target_actual`, no se propone cambio).
- Si el yaw está **fuera** de la banda muerta de la frontera, el candidato es el
  `order` geométrico (c) (se propone cambio, que aún debe pasar el debounce (e)).
- **Semántica de `dead_band` (resolución G-5, ratificar en checkpoint):**
  `dead_band` es el **RADIO** (semi-anchura) de la zona muerta alrededor de la
  frontera. La zona muerta de la frontera `b` es el intervalo
  `[b.yaw − b.dead_band, b.yaw + b.dead_band]` (anchura total `= 2·dead_band`).
  "El yaw cae dentro de `dead_band` alrededor de la frontera" (M4-RF-004) ⇔
  `|yaw_suavizado − b.yaw| <= b.dead_band` ⇒ mantener el target actual.
  Alternativa documentada (radio = `dead_band/2`) en §5.3 y ADR-M4-001 D-g5.
- Detalle del cruce con múltiples fronteras y de la histéresis en §5.3 y §5.8.

### 2.7 (e) Debounce temporal — histéresis temporal (M4-RF-005)
- **Responsabilidad:** confirmar un cambio de target solo si el `target_candidato`
  (distinto del `target_actual`) se mantiene **estable** durante **≥ T ms** (T
  default **500**, configurable). El tiempo se mide con el **reloj lógico**
  `sample["ts"]` (§3.4, §5.7), no con reloj de pared.
- Mantiene `_candidate_order` y `_candidate_since_ts`: cuando aparece un candidato
  nuevo distinto del actual, se registra `_candidate_since_ts = sample["ts"]`.
  Mientras el candidato se repita, si `sample["ts"] − _candidate_since_ts >= T`
  (en las mismas unidades; ver §5.4 sobre ms vs s) → **confirmar**. Si el
  candidato cambia (vuelve al actual o salta a otro), se **reinicia** la ventana.
- Esto implementa el **anti-glance** (M4-AC-002): un cruce más breve que T nunca
  se confirma. Detalle en §5.4.

### 2.8 (f) Idempotencia y estado inicial (M4-RF-006, M4-RF-007)
- **Responsabilidad:** decidir el **retorno** de `update`:
  - Si se **confirma** (e) un target **distinto** del `target_actual`: actualizar
    `target_actual` y **emitir** `FocusEvent{target_order, ts}` (con
    `ts = sample["ts"]` del sample que confirmó; §5.4).
  - En cualquier otro caso (sin candidato, candidato == actual, candidato aún no
    confirmado, sample inválido): devolver **`None`** (M4-RF-006).
- **Estado inicial (M4-RF-007):** `target_actual` arranca **indefinido** (`None`).
  El **primer** target confirmado se emite **tras cumplir el debounce** sobre el
  candidato inicial; antes de eso `update` devuelve `None`. Detalle y el caso
  borde "yaw en zona muerta al inicio" en §5.5.

---

## 3. Contrato de E/S exacto

### 3.1 Entrada: `PoseSample` (de M1, SDD-M1 §3.1)
M4 consume el contrato de M1 **tal cual**, sin reinterpretarlo:

```python
PoseSample = {
    "yaw_deg": float,   # grados; convención de signo SDD-M1 §3.2 (neg=izq, pos=der)
    "ts": float,        # timestamp en segundos (p.ej. time.monotonic()); SDD-M1 §3.1
    "valid": bool,      # False si no hay cara o frame inutilizable
}
```

- M4 lee **exactamente** estas tres claves. Cuando `valid is False`, `yaw_deg`
  puede ser `0.0` (valor de relleno de M1, SDD-M1 §3.1/§3.3); M4 **lo ignora**
  (no entra al suavizado), por eso no colapsa a 0 (M4-RF-002).
- `ts` es **segundos** (`float`) según SDD-M1 §3.1. **Implicación para T:** ver
  §5.4 (T se especifica en **ms** por el SRS pero los `ts` están en **s**:
  conversión documentada). Laguna G-2.

### 3.2 Entrada: mapa de calibración (de M3, `load_calibration()`, SDD-M3 §3.2)
M4 consume el `dict` de M3 **tal cual** (esquema SDD-M3 §3.2):

```python
Calibration = {
    "created_at": str,
    "anchors":    [ {"order": int, "yaw_mean": float}, ... ],   # ordenado por order asc
    "boundaries": [ {"between": [int, int], "yaw": float, "dead_band": float}, ... ],
}
```

- M4 usa de `anchors` los `order` (para el caso N=1 y para validar cobertura de
  `order`) y de `boundaries` los campos `yaw` y `dead_band` (para mapeo §5.2 y
  banda muerta §5.3). `created_at` se ignora.
- `between` llega como **`list` de 2 ints** (no `tuple`; SDD-M3 §3.2). M4 **no**
  asume `tuple`.
- M4 asume las **invariantes** de M3 (SDD-M3 §3.5): `boundaries` ordenadas por
  `yaw` ascendente, `len(boundaries) == max(N−1, 0)`, `between == [k, k+1]`. M4
  **no** recalibra; confía en el mapa. (Si el mapa fuera inválido, es un error de
  contrato del productor; ver §6 G-5b sobre validación defensiva opcional.)

### 3.3 Salida y firmas (contrato de diseño)
SRS-04 §3 fija el contrato como:

```python
FocusEvent = { "target_order": int, "ts": float }
class Decider:
    def update(sample: PoseSample) -> FocusEvent | None   # None si no hay cambio confirmado
```

Este SDD precisa el **constructor** (el SRS no lo detalla) con parámetros
**aditivos con default**, manteniendo el contrato de `update` literal (decisión
ADR-M4-001 D-inject; contradicción C-1 en §6):

```python
class Decider:
    def __init__(
        self,
        calibration: dict,            # mapa de load_calibration() en memoria (§3.2, §4.1)
        k: int = 5,                   # tamaño de ventana del suavizado (M4-RF-001)
        weights=None,                 # pesos del suavizado; None -> default §5.1 (M4-RF-001)
        debounce_ms: float = 500.0,   # T del debounce en ms (M4-RF-005)
        dead_band_override=None,      # None -> usar dead_band por frontera del mapa; ver §3.3.1
        # (sin parámetro de reloj: el reloj es sample["ts"]; ver §3.4 y ADR-M4-001 D-clock)
    ) -> None: ...

    def update(self, sample: dict) -> dict | None: ...
```

- **`FocusEvent`** tiene **exactamente** dos claves: `target_order` (`int` de
  Python) y `ts` (`float` de Python). El implementador castea a tipos nativos
  (no `numpy.*`) por coherencia con SDD-M1 §3.1 / SDD-M3 §3.2 (riesgo T-5 de M3).
- `update(sample)` devuelve un `FocusEvent` (dict) **solo** cuando se confirma un
  cambio de monitor distinto al actual; en cualquier otro caso devuelve `None`
  (M4-RF-006, M4-RF-007). El `ts` del evento es el `sample["ts"]` del sample que
  **confirmó** el cambio (§5.4).
- Todos los parámetros del constructor (salvo `calibration`, obligatorio) tienen
  **default** que reproduce el comportamiento contractual del SRS (K=5, T=500ms,
  pesos default §5.1, `dead_band` del mapa). Son los **puntos de configuración**
  pedidos por M4-RF-001/004/005.

#### 3.3.1 `dead_band_override` (override opcional, decisión documentada)
- El SRS-04 §4 (M4-RF-004) usa `dead_band` pero **no** dice si M4 puede
  sobreescribir el del mapa. El mapa de M3 ya trae `dead_band` por frontera
  (SDD-M3 §3.2). **Decisión de diseño (default = usar el del mapa):** si
  `dead_band_override is None`, M4 usa `boundary.dead_band` de cada frontera (la
  fuente normativa es M3). Si se pasa un valor, M4 lo aplica a **todas** las
  fronteras (útil para tests de banda muerta M4-AC-003 con valor controlado). Es
  un parámetro **aditivo**; el comportamiento por defecto respeta el mapa de M3.
  Se señala como cuestión menor en §6 (G-5b).

### 3.4 Convención de tiempo — reloj lógico inyectable (M4-AC-006)
**Decisión arquitectónica (ADR-M4-001 D-clock):** M4 es **determinista respecto
a `(sample, ts)`**. El **reloj es lógico**: M4 usa **`sample["ts"]`** como única
fuente de tiempo para el debounce (§5.4). M4 **no** llama a `time.time()`,
`time.monotonic()` ni a ningún reloj de pared.

- Consecuencia: **la misma secuencia de `(yaw, ts, valid)` produce siempre la
  misma secuencia de eventos** (M4-AC-006), porque el tiempo viene **dentro** de
  cada sample. El tiempo es "inyectado" de forma natural: el test fabrica los
  `ts` que quiera.
- Esto satisface el requisito del SRS-04 §5 ("testeable con tiempo inyectado")
  **sin** necesidad de un parámetro `clock` adicional. Se documenta la alternativa
  (clock callable inyectable) en §5.7 y ADR-M4-001 D-clock; se descarta por
  innecesaria y menos determinista.
- Unidades: `ts` está en **segundos** (SDD-M1 §3.1); `debounce_ms` está en **ms**
  (SRS-04 §4). M4 convierte (`T_s = debounce_ms / 1000.0`) y compara en segundos.
  Ver §5.4 y §6 G-2 (la mezcla de unidades es una laguna señalada).

---

## 4. Seams inyectables para test SIN hardware

Objetivo (regla dura del encargo y SRS-04 §6, nota): M4 es **100% testeable** con
**secuencias sintéticas de yaw + timestamps inyectados**; **no hay hardware en
M4**. Las dos entradas (mapa de calibración y stream de samples) y el tiempo son
todos inyectables por construcción, sin tocar disco ni reloj de pared.

### 4.1 Seam del mapa de calibración: `calibration` (dict en memoria)
- **Frontera:** el `dict` de `load_calibration()` (M3). M4 **no** lo lee del
  disco; lo recibe **en el constructor** (§3.3). Esto cumple "sin escritura a
  disco" y desacopla M4 de M3/disco.
- **Producción:** M6 llama `load_calibration()` una vez y pasa el `dict` a
  `Decider(calibration=...)`.
- **Test:** se construye un `dict` **literal en memoria** con el esquema de M3
  (SDD-M3 §3.2). No se invoca `load_calibration()` real ni se toca
  `config/calibration.json`. Ejemplos:
  - 2 monitores (M4-AC-001/002/003):
    ```python
    calib = {
        "created_at": "2026-06-23T00:00:00+00:00",
        "anchors": [{"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0}],
        "boundaries": [{"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}],
    }
    ```
  - 1 monitor (caso N=1): `anchors` con 1 elemento, `boundaries: []`.

### 4.2 Seam del stream: secuencia sintética pasada a `update(sample)`
- **Frontera:** cada `PoseSample` se pasa a `update(...)`. No hay bucle de lectura
  ni `PoseEstimator` dentro de `Decider` (§1.6). El "stream" es, en test, una
  **lista de dicts** que el test itera y entrega uno a uno.
- **Test:** el test construye `PoseSample` literales con `yaw_deg`, `ts`, `valid`
  controlados y llama `decider.update(s)` por cada uno, acumulando los retornos
  no-`None`. Ejemplo de helper (diseño, no implementación):
  ```python
  def feed(decider, samples):
      return [ev for s in samples if (ev := decider.update(s)) is not None]
  ```
- **Timestamps inyectados:** el test fija `ts` explícitos (p.ej. 0.0, 0.1, 0.2,
  … en segundos) para controlar exactamente cuándo se cumple T (§5.4). No se usa
  reloj de pared (§3.4).

### 4.3 Seam de tiempo: `sample["ts"]` como reloj lógico
- **Frontera:** el tiempo. M4 lo toma **de cada sample** (§3.4). No hay otra
  fuente de tiempo. Por tanto el "seam de reloj" **es el propio `ts`**: el test lo
  controla al 100% al fabricar los samples. No se necesita inyectar un objeto
  reloj (alternativa documentada en §5.7).

### 4.4 Mapa AC → construcción de test

| Test (SRS-04 §6) | Construcción del test | Cómo se hace headless/determinista |
|---|---|---|
| **M4-AC-001** (cruce sostenido > T) | `calib` 2 monitores (§4.1) + secuencia de yaws que pasan de banda 0 a banda 1 y se **mantienen** con `ts` que cubren ≥ T tras el cruce. | El debounce (§5.4) confirma tras T → **un solo** `FocusEvent{target_order:1}`. Verifica conteo == 1 y `target_order` correcto. |
| **M4-AC-002** (glance < T) | `calib` 2 monitores + yaws que cruzan a banda 1 brevemente (`ts` que **no** alcanzan T) y **vuelven** a banda 0. | El candidato no acumula T antes de revertir → ventana reiniciada → **0** eventos (anti-glance). |
| **M4-AC-003** (oscilación en banda muerta) | `calib` con `dead_band` que cubra la oscilación (o `dead_band_override`) + yaws que oscilan **alrededor de la frontera** dentro de `±dead_band`. | La banda muerta (§5.3) mantiene el target actual → candidato == actual → **0** eventos, aun con `ts` largos. |
| **M4-AC-004** (ráfaga `valid=False`) | Secuencia de válidos estables intercalados con **muchos** `valid=False` (con `yaw_deg=0.0`). | (b) descarta los inválidos sin tocar suavizado ni reloj (§5.6) → suavizado **no** colapsa a 0, **0** eventos espurios. |
| **M4-AC-005** (permanencia) | yaws que se mantienen **dentro de la misma banda** con `ts` crecientes. | El candidato == `target_actual` siempre → idempotencia (§5.5) → `update` siempre `None`. |
| **M4-AC-006** (determinismo) | **La misma** lista de `(yaw, ts, valid)` se alimenta a **dos** `Decider` recién construidos. | Reloj lógico (§3.4) + sin estado global + sin azar ⇒ ambas corridas producen la **misma** lista de eventos. Comparación por igualdad. |

> Resultado: M4-AC-001..006 corren con cero webcams, cero monitores físicos, cero
> disco y cero reloj de pared, porque las dos entradas (mapa, stream) y el tiempo
> (`ts`) son inyectables por construcción.

---

## 5. Decisiones de diseño

### 5.1 Forma de la media móvil ponderada (M4-RF-001) — pesos por defecto y K
**Decisión (ADR-M4-001 D-weights): pesos lineales crecientes, K=5, normalizados.**

- **K (`k`)**: tamaño de la ventana de **muestras válidas** más recientes. Default
  **5** (SRS-04 §4). Buffer FIFO; `valid=False` no entra (§5.6).
- **Pesos por defecto:** **lineales crecientes** sobre las posiciones del buffer,
  del más viejo al más reciente. Para K=5 el patrón de pesos (antes de
  normalizar) es `[1, 2, 3, 4, 5]` (el más reciente pesa 5, el más viejo 1). El
  yaw suavizado es:
  ```
  yaw_suavizado = Σ_i (w_i · yaw_i) / Σ_i w_i      # i recorre el buffer presente
  ```
  con `w` alineado de modo que el peso mayor corresponda al sample **más
  reciente** (M4-RF-001: "mayor peso a los recientes").
- **Renormalización con buffer parcial (arranque):** si hay `m < K` válidos, se
  usan los **m** pesos correspondientes a las **m** posiciones más recientes y se
  **renormaliza** dividiendo por `Σ` de esos m pesos. Así un solo sample da
  `yaw_suavizado == yaw_0` (clave para que el arranque sea predecible).
- **Pesos configurables:** el parámetro `weights` permite inyectar una secuencia
  de longitud K (p.ej. exponenciales `[1, 2, 4, 8, 16]`, o uniformes para media
  simple). Si `len(weights) != K` o `weights is None`, política documentada:
  `None` → lineales por defecto; longitud incorrecta → error explícito (§6 G-1).
  El implementador puede usar `numpy` para el producto punto; el resultado se
  castea a `float` nativo.
- **Por qué lineales y no exponenciales por defecto:** lineal es la lectura más
  simple y predecible de "mayor peso a recientes", fácil de verificar a mano en
  los tests, y suficiente para la estabilidad pedida. La forma exacta es una
  **decisión arquitectónica** (no la fija el SRS): se elige lineal, se documenta
  la alternativa exponencial, y queda `weights` para overridearla. Ver
  ADR-M4-001 D-weights y §6 G-1.

### 5.2 Mapeo yaw→`target_order` con fronteras de M3 (M4-RF-003)
- Las `boundaries` están **ordenadas por `yaw` ascendente** (invariante M3,
  SDD-M3 §3.5) y `between == [k, k+1]`. El **order geométrico** del yaw es el
  número de fronteras cuyo `yaw` es **menor** que el `yaw_suavizado`:
  ```
  order_geom = count( b in boundaries : yaw_suavizado > b.yaw )
  ```
  Es decir: a la izquierda de la primera frontera → `order 0`; entre la frontera
  0 y la 1 → `order 1`; …; a la derecha de la última → `order N−1`. Esto mapea
  exactamente porque hay N−1 fronteras para N bandas y los `order` son `0..N−1`.
- **Comparación estricta `>` en la frontera exacta:** un yaw **exactamente igual**
  a `b.yaw` se asigna a la banda **izquierda** (`order` menor). Es una elección
  documentada; en la práctica la **banda muerta** (§5.3) domina alrededor de la
  frontera (cualquier yaw a distancia `<= dead_band` mantiene el target actual),
  por lo que el empate exacto rara vez decide. Ver §6 G-4.
- **N=1 (sin fronteras):** `boundaries == []` ⇒ `order_geom == 0` para todo yaw
  (todo mapea al único monitor; coherente con SDD-M3 §3.4 / M3-RF-006). Ver §6
  G-7.

### 5.3 Banda muerta — semántica G-5 e histéresis espacial (M4-RF-004)
**Resolución G-5 (D-principal, a ratificar en checkpoint):** `dead_band` es el
**RADIO** (semi-anchura) de la zona muerta alrededor de la frontera.

- Zona muerta de la frontera `b`: `[b.yaw − b.dead_band, b.yaw + b.dead_band]`
  (anchura total `= 2·dead_band`).
- Regla operativa (M4-RF-004): cuando el `order_geom` (§5.2) **difiere** del
  `target_actual`, se identifica la frontera relevante (la que separa la banda
  actual de la geométrica). Si
  ```
  |yaw_suavizado − b.yaw| <= b.dead_band
  ```
  entonces el yaw está **dentro** de la banda muerta ⇒ **mantener** el target
  actual (`candidato := target_actual`, **no** se propone cambio). Si está
  **fuera**, el candidato es `order_geom` (cambio propuesto, sujeto a debounce).
- **Histéresis espacial:** como la banda muerta solo bloquea el cambio cuando el
  *order geométrico difiere del actual*, el sistema exhibe histéresis: para
  **salir** de la banda actual el yaw debe superar la frontera **más** el
  `dead_band` (radio); mientras esté dentro de `±dead_band` no cambia. Esto es lo
  que cancela la oscilación de M4-AC-003.
- **Frontera relevante con N>2 bandas:** si `order_geom` salta más de una banda
  respecto al actual, se evalúa la **primera frontera en la dirección del
  movimiento** (la adyacente a la banda actual); si el yaw está fuera de su banda
  muerta, el candidato pasa a `order_geom`. (El debounce (e) exige además
  estabilidad temporal antes de confirmar.) Se documenta como decisión de diseño;
  ver §6 G-6.
- **`dead_band_override`:** si se pasó (§3.3.1), se usa ese valor en lugar de
  `b.dead_band` para todas las fronteras.

**Alternativa de G-5 (a ratificar):** `dead_band = anchura total` de la zona
muerta ⇒ el radio efectivo sería `dead_band/2`, y la condición de "dentro" sería
`|yaw_suavizado − b.yaw| <= b.dead_band / 2`. Esta interpretación está **documentada
y trazada a M4-RF-003/004** en ADR-M4-001 D-g5; el diseño implementa la
**D-principal (radio)** pero deja la alternativa lista para que el orquestador la
ratifique. **Impacto de elegir mal:** un factor ×2 en la anchura efectiva de la
zona muerta (más/menos sensible a cambios cerca de la frontera).

### 5.4 Debounce temporal con `ts` (M4-RF-005) — anti-glance
- **Estado:** `_candidate_order` (último candidato propuesto por (d)) y
  `_candidate_since_ts` (el `ts` del primer sample válido en que apareció ese
  candidato distinto del actual).
- **Algoritmo (sobre cada sample válido, tras (d)):**
  1. Si `candidato == target_actual`: no hay cambio pendiente; se limpia el
     candidato (`_candidate_order = None`). (Idempotencia, §5.5.)
  2. Si `candidato != target_actual` y `candidato != _candidate_order`: empieza
     una **nueva** ventana: `_candidate_order = candidato`,
     `_candidate_since_ts = sample["ts"]`. (No se confirma todavía.)
  3. Si `candidato != target_actual` y `candidato == _candidate_order` (se
     repite): si `sample["ts"] − _candidate_since_ts >= T_s` ⇒ **confirmar**:
     `target_actual = candidato`, emitir `FocusEvent{target_order: candidato,
     ts: sample["ts"]}`, limpiar candidato. Si aún no se alcanza T_s, devolver
     `None` (sigue acumulando).
- **`T_s = debounce_ms / 1000.0`** (conversión ms→s, §3.4; el `ts` está en
  segundos, SDD-M1 §3.1). Ver §6 G-2.
- **Comparación `>=`** (no estricta) con T_s: un candidato que alcanza
  **exactamente** T se confirma. Documentado; el implementador puede ajustar a
  `>` si el orquestador lo prefiere (impacto: 1 sample de diferencia). Ver §6 G-2.
- **Anti-glance (M4-AC-002):** si el candidato revierte (vuelve al actual u otra
  banda) **antes** de acumular T_s, la regla (1)/(2) reinicia la ventana y nunca
  se confirma ⇒ 0 eventos. Correcto.
- **El `ts` del evento** es el del sample que confirmó (el primero que cumple
  `>= T_s`), no el del inicio de la ventana. Decisión documentada (§6 G-2b).

### 5.5 Idempotencia, estado inicial y primer evento (M4-RF-006, M4-RF-007)
- **`target_actual` inicial = `None`** (indefinido). En el primer sample válido,
  `order_geom` define un candidato; como `target_actual is None`, **cualquier**
  order geométrico es "distinto del actual" y arranca la ventana de debounce. El
  **primer** `FocusEvent` se emite **tras** acumular T_s sobre ese candidato
  inicial (M4-RF-007). Antes de eso, `update` devuelve `None`.
- **Idempotencia (M4-RF-006):** una vez `target_actual = X`, mientras el candidato
  siga siendo `X` (o esté en banda muerta), `update` devuelve **`None`**
  (M4-AC-005). Solo un candidato **distinto** confirmado por debounce emite
  evento. Nunca se re-emite el monitor activo.
- **Caso borde: yaw en zona muerta justo al inicio (`target_actual is None`).**
  La banda muerta (§5.3) solo bloquea cuando `order_geom != target_actual`. Con
  `target_actual is None` **no hay banda actual** que defender, así que la banda
  muerta **no aplica** al primer establecimiento: el candidato inicial es el
  `order_geom` crudo (§5.2) y procede al debounce. **Decisión de diseño:** al
  inicio no hay histéresis (no hay nada de qué hacer histéresis); el primer target
  se fija por mapeo geométrico + debounce. Esto evita un deadlock donde el sistema
  nunca fijaría target inicial por estar "cerca de una frontera". Se señala como
  laguna del SRS (no especifica el caso) en §6 G-5c. **A ratificar** junto con G-5.
- **Estado inicial alternativo (descartado):** arrancar `target_actual = 0` (o el
  order del primer yaw sin debounce). Descartado porque M4-RF-007 dice que el
  primer target se emite **tras** el debounce; arrancar con un target fijo emitiría
  (o asumiría) un foco sin confirmación. Ver ADR-M4-001 D-order.

### 5.6 `valid=False`: no toca suavizado ni reloj de debounce (M4-RF-002, M4-AC-004)
- Un sample con `valid is False` se **descarta al entrar** (capa (b), §2.4):
  - **No** entra al buffer de suavizado ⇒ `yaw_suavizado` conserva su último
    valor (no colapsa a 0 pese a `yaw_deg=0.0` de relleno de M1). Esto es lo que
    pasa M4-AC-004.
  - **No** avanza el reloj de debounce: su `ts` **no** se usa para evaluar
    `ts − _candidate_since_ts`. Decisión de diseño: el debounce se mide solo con
    `ts` de **samples válidos**, porque una ráfaga de inválidos no debe "consumir"
    tiempo de estabilidad ni confirmar un cambio sin evidencia de yaw. (El SRS no
    lo especifica; ver §6 G-5d.)
  - `update` devuelve **`None`** para el inválido.
- **Consecuencia:** una ráfaga de inválidos es transparente al estado de decisión;
  al volver los válidos, el suavizado continúa desde donde estaba.

### 5.7 Reloj lógico vs. clock inyectable (M4-AC-006) — determinismo
- **Elegido: reloj lógico = `sample["ts"]`** (§3.4). El tiempo viaja **dentro** de
  cada sample; M4 no consulta ningún reloj. Determinismo trivial y total: misma
  secuencia de `(yaw, ts, valid)` → misma secuencia de eventos (M4-AC-006), en
  cualquier máquina, en cualquier orden de ejecución de tests, sin mocks de
  tiempo.
- **Alternativa documentada (descartada): `clock` callable inyectable**
  (`clock() -> float` con default `time.monotonic`). Se descarta porque (a) los
  `PoseSample` **ya** traen `ts` (SDD-M1 §3.1) — habría dos fuentes de tiempo en
  conflicto; (b) un `clock` de pared rompería el determinismo salvo que el test
  lo mockee, añadiendo complejidad innecesaria; (c) el debounce conceptualmente
  mide tiempo **entre samples**, que es exactamente lo que `ts` codifica.
  Registrada en ADR-M4-001 D-clock por si el orquestador prefiriese desacoplar el
  tiempo de decisión del `ts` de captura (no recomendado).

### 5.8 Interacción banda muerta + debounce + histéresis — orden de evaluación
**Decisión (ADR-M4-001 D-order):** `validez → suavizado → mapeo → banda muerta →
debounce → idempotencia`. Razones:

1. **Suavizado antes de mapear:** el mapeo y la banda muerta deben operar sobre el
   yaw **estable**, no sobre el crudo (que cruzaría la frontera por ruido). Suavizar
   primero reduce los falsos candidatos.
2. **Banda muerta antes de debounce:** la banda muerta decide el *candidato*
   (histéresis **espacial**): si el yaw está cerca de la frontera, el candidato se
   fuerza al actual y **nunca** llega a iniciar una ventana de debounce. Si se
   invirtiera (debounce sobre el order geométrico crudo y banda muerta después),
   un yaw oscilando justo sobre la frontera podría acumular T en un order y
   confirmarlo antes de que la banda muerta lo cancele — exactamente el bug que
   M4-AC-003 prohíbe.
3. **Debounce sobre el candidato ya filtrado por banda muerta:** así la histéresis
   **temporal** se aplica solo a candidatos que la banda muerta **ya** aprobó como
   "fuera de la zona de incertidumbre". Banda muerta y debounce son **complementarios**:
   la primera filtra por **espacio** (cercanía a frontera), el segundo por **tiempo**
   (persistencia). Juntos producen estabilidad: un cambio requiere alejarse de la
   frontera **más de `dead_band`** (radio) **y** mantenerse `>= T`.
4. **Idempotencia al final:** decide el retorno (`None` vs. evento) una vez que
   banda muerta y debounce han resuelto si hay un cambio confirmado.

> Resumen de la "triple barrera" anti-espurio: **suavizado** (atenúa ruido de
> medida) → **banda muerta** (histéresis espacial cerca de fronteras) → **debounce**
> (histéresis temporal). Un evento solo se emite si el yaw suavizado supera una
> frontera por más de `dead_band` y se sostiene ≥ T.

---

## 6. Riesgos / cuestiones abiertas

> Conforme a las reglas duras del encargo: las lagunas/contradicciones del SRS
> **no se resuelven inventando requisitos**; se documentan aquí y se señalan al
> orquestador. Donde el diseño decide para poder avanzar, se marca **[decisión de
> diseño, no requisito]** y se traza al ADR.

### Contradicciones del SRS

- **C-1 (contradicción — constructor / inyección no contractualizados).** SRS-04
  §3 fija solo `FocusEvent`, `class Decider` y `update(sample) -> FocusEvent|None`,
  pero **no** documenta cómo recibe el **mapa de calibración** ni el **stream de
  samples** (§3 dice "inputs: stream de PoseSample, mapa de load_calibration()"
  sin firma de constructor), pese a exigir tests con mapa y stream inyectados (§6).
  *Resolución de diseño (no inventa requisito; extiende el constructor de forma
  aditiva con defaults):* `Decider(calibration: dict, k=5, weights=None,
  debounce_ms=500, dead_band_override=None)` (§3.3); el stream se consume
  sample-a-sample por `update` (§1.6, §4.2). **Señalado al orquestador:** confirmar
  que el mapa entra por constructor (recomendado, mantiene M4 sin tocar disco) y
  que el stream se empuja por `update`. Mismo patrón aditivo aceptado en
  ADR-M1-001 / ADR-M2-001 / ADR-M3-001.

### Lagunas del SRS (requieren decisión del dueño del requisito)

- **G-5 (laguna — semántica de `dead_band`). [RESOLUCIÓN DEL ORQUESTADOR
  INCORPORADA, A RATIFICAR EN CHECKPOINT].** El SRS-04 (M4-RF-004) dice "dentro de
  `dead_band` alrededor de una frontera" pero **no** define si `dead_band` es el
  **radio** (semi-anchura) o la **anchura total**. *Resolución incorporada
  (D-principal):* `dead_band` = **RADIO**; zona muerta `= [b.yaw ± b.dead_band]`,
  condición `|yaw_suavizado − b.yaw| <= b.dead_band` (§5.3). *Alternativa
  documentada (a ratificar):* `dead_band` = **anchura total** ⇒ radio efectivo
  `= dead_band/2`, condición `<= dead_band/2`. Trazado a **M4-RF-003/004**.
  Decisión y alternativa en **ADR-M4-001 D-g5**. **Impacto:** factor ×2 en la
  anchura efectiva. **Se pide:** ratificar radio vs. anchura total. (Nota: M3 ya
  señaló esta misma laguna G-5 en SDD-M3 §6, delegando la semántica a M4; aquí se
  resuelve y se pide ratificación.)

- **G-2 (laguna — unidades de T y semántica de la comparación de debounce).** El
  SRS expresa T en **ms** (`default 500`), pero los `ts` de M1 están en
  **segundos** (SDD-M1 §3.1). *[decisión de diseño]:* `T_s = debounce_ms/1000.0`,
  comparar en segundos (§5.4). Además el SRS no dice si la condición es `>= T` o
  `> T`: se elige **`>=`** (§5.4). **(G-2b)** El SRS no dice qué `ts` lleva el
  evento (inicio de ventana vs. confirmación): se elige el `ts` del sample que
  **confirma** (§5.4). **Se pide:** confirmar unidades/conversión, `>=` vs `>`, y
  el `ts` del evento.

- **G-1 (laguna — forma exacta de los pesos del suavizado).** M4-RF-001 pide
  "mayor peso a recientes" y "pesos configurables" pero **no** fija la forma
  (lineal, exponencial, …) ni la política con buffer parcial o `weights` de
  longitud incorrecta. *[decisión de diseño]:* pesos **lineales** `[1..K]` por
  defecto, renormalización con buffer parcial, `weights` override; longitud
  inválida → error explícito (§5.1, ADR-M4-001 D-weights). **Se pide:** confirmar
  la forma por defecto (lineal vs. exponencial) y la política de validación de
  `weights`.

- **G-3 (laguna — vínculo `order` M2↔M3↔M4).** El SRS dice que M4 trabaja con
  `order` y emite `target_order`, pero no afirma explícitamente que sea el mismo
  `order` de M2/M3. *[decisión de diseño]:* `target_order == anchor.order ==
  Monitor.order` (base 0, izq→der); M4 lo propaga sin traducir (§1.6). Es la misma
  laguna G-3 ya señalada en SDD-M3 §6. **Se pide:** confirmar el contrato de
  correlación `order` entre M2/M3/M4 (también lo consume M5).

- **G-4 (laguna — yaw exactamente en la frontera / empate).** El SRS no define a
  qué banda pertenece un yaw **igual** a `b.yaw`. *[decisión de diseño]:* a la
  banda **izquierda** (`>` estricto, §5.2); en la práctica la banda muerta domina
  el entorno de la frontera. **Se pide:** confirmar (impacto mínimo dada la banda
  muerta).

- **G-6 (laguna — salto de más de una banda).** Con N>2, el SRS no define el
  comportamiento si el yaw suavizado salta más de una banda entre samples.
  *[decisión de diseño]:* evaluar la frontera adyacente a la banda actual en la
  dirección del movimiento; el candidato pasa al `order_geom` si está fuera de su
  banda muerta, y el debounce exige estabilidad (§5.3). **Se pide:** confirmar (caso
  raro con yaw suavizado).

- **G-7 (caso N=1).** Con `boundaries == []`, `order_geom` es siempre 0; el primer
  target confirmado (tras debounce) será `target_order=0` y luego idempotencia ⇒
  `None`. El SRS-04 no tiene un AC explícito de N=1, pero el comportamiento se
  deriva de M4-RF-003/006/007. *[decisión de diseño]:* soportado sin código
  especial (el mapeo con 0 fronteras ya da 0). Es coherente con la frase de
  M3-RF-006 "todo yaw mapea al único monitor", cuya **verificación** corresponde a
  M4 (cerrando el solapamiento G-7 señalado en SDD-M3 §6). **Se pide:** confirmar
  si se desea un AC explícito de N=1 para M4.

- **G-5b (laguna menor — `dead_band` override y validación del mapa).** El SRS no
  dice si M4 puede sobreescribir el `dead_band` del mapa ni si M4 debe **validar**
  el mapa de M3. *[decisión de diseño]:* `dead_band_override` opcional (default =
  usar el del mapa, §3.3.1); M4 **confía** en las invariantes de M3 (no
  re-valida), con validación defensiva mínima opcional (que `anchors`/`boundaries`
  existan y `boundaries` esté ordenada). **Se pide:** confirmar si M4 debe validar
  defensivamente el mapa o asumirlo correcto (productor M3).

- **G-5c (laguna — yaw en zona muerta al inicio, `target_actual is None`).** El
  SRS no define qué pasa si el primer yaw cae en una zona muerta. *[decisión de
  diseño]:* al inicio **no** hay histéresis (no hay banda actual que defender); el
  candidato inicial es el `order_geom` crudo y se confirma por debounce (§5.5).
  Evita un deadlock de establecimiento inicial. **Se pide:** ratificar junto con
  G-5.

- **G-5d (laguna — debounce y `ts` de samples inválidos).** El SRS no dice si el
  tiempo de los samples `valid=False` cuenta para el debounce. *[decisión de
  diseño]:* **no** cuenta; el debounce se mide solo con `ts` de samples válidos
  (§5.6), para que una ráfaga de inválidos no consuma tiempo de estabilidad ni
  confirme cambios sin evidencia. **Se pide:** confirmar.

### Riesgos técnicos (no son lagunas del SRS)

- **T-1 (acoplamiento ms↔s).** Si el implementador no convierte `debounce_ms` a
  segundos (o si M1 cambiara `ts` a otra unidad), el debounce fallaría
  silenciosamente. Mitigación: conversión explícita y documentada (§5.4);
  test M4-AC-001/002 con `ts` en segundos lo detecta.

- **T-2 (tipos NumPy→contrato).** Si el suavizado usa NumPy, `yaw_suavizado` o el
  `FocusEvent` podrían quedar como `numpy.float64`/`numpy.intp`. Mitigación:
  castear a `float`/`int` nativos antes de retornar (§3.3), igual que SDD-M1 §3.1
  / SDD-M3 T-5.

- **T-3 (mapa inconsistente de M3).** Si `boundaries` no estuviera ordenada o
  `between` no fuera `[k,k+1]`, el mapeo (§5.2) daría un `order` erróneo.
  Mitigación: M4 asume las invariantes de M3 (SDD-M3 §3.5); validación defensiva
  opcional (G-5b). El productor (M3) garantiza el orden.

- **T-4 (sensibilidad a la elección de G-5).** Elegir mal radio vs. anchura total
  cambia ×2 la zona muerta efectiva, afectando M4-AC-003 (oscilación) y la
  sensibilidad general. Mitigación: parametrizado (`dead_band_override`) y
  ratificación explícita en checkpoint (G-5).

- **T-5 (orden de capas mal implementado).** Si banda muerta y debounce se
  evaluaran en orden inverso (§5.8), M4-AC-003 podría emitir eventos espurios.
  Mitigación: orden fijado en ADR-M4-001 D-order y verificado por M4-AC-003.

---

## Apéndice A — Resumen de trazabilidad

| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Capa (a) suavizado media móvil ponderada (K=5, pesos lineales) | M4-RF-001 | §2.3, §5.1 |
| Capa (b) descarte `valid=False` sin tocar suavizado/reloj | M4-RF-002 | §2.4, §5.6 |
| Capa (c) mapeo yaw→`target_order` con fronteras | M4-RF-003 | §2.5, §5.2 |
| Capa (d) banda muerta (radio, G-5) | M4-RF-004 | §2.6, §5.3 |
| Capa (e) debounce temporal con `ts` | M4-RF-005 | §2.7, §5.4 |
| Capa (f) idempotencia (`None` sin cambio) | M4-RF-006 | §2.8, §5.5 |
| Estado inicial / primer evento tras debounce | M4-RF-007 | §2.8, §5.5 |
| Mapa inyectado en constructor (dict en memoria) | C-1, M4-AC-001..006 | §3.3, §4.1 |
| Stream por `update(sample)` | C-1 | §1.6, §4.2 |
| Reloj lógico `sample["ts"]` (determinismo) | M4-AC-006 | §3.4, §4.3, §5.7 |
| Cruce sostenido > T → 1 evento | M4-AC-001 | §4.4, §5.4 |
| Glance < T → 0 eventos | M4-AC-002 | §4.4, §5.4 |
| Oscilación en banda muerta → 0 eventos | M4-AC-003 | §4.4, §5.3 |
| Ráfaga `valid=False` → suavizado no colapsa | M4-AC-004 | §4.4, §5.6 |
| Permanencia → siempre `None` | M4-AC-005 | §4.4, §5.5 |
| Determinismo (2 corridas iguales) | M4-AC-006 | §4.4, §3.4, §5.7 |
| Orden de capas (banda muerta antes de debounce) | M4-RF-004/005 | §2.2, §5.8 |
| Semántica G-5 (radio) + alternativa (anchura total) | M4-RF-003/004 | §5.3, §6 G-5, ADR-M4-001 D-g5 |
