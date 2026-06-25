# ADR-M4-001 — Reloj lógico (`ts`), orden banda-muerta→debounce, forma de los pesos del suavizado, semántica de `dead_band` (G-5) y forma de inyección

| Campo | Valor |
|---|---|
| Módulo | M4 / decision |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-23 |
| Fuente de verdad | `spec/SRS-04-decision.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M4.md` |
| Decide sobre | (D-clock) reloj lógico vía `sample["ts"]` vs. clock inyectable; (D-order) orden de evaluación banda-muerta→debounce→idempotencia; (D-weights) forma de los pesos del suavizado (lineal, K=5); (D-g5) semántica de `dead_band` (radio vs. anchura total) — **resolución del orquestador, a ratificar**; (D-inject) forma de inyección del mapa y del stream |

---

## 1. Contexto

M4 es el **módulo crítico** del sistema (SRS-04 §1): convierte el flujo de yaw en
una decisión **estable** de monitor objetivo, con suavizado, banda muerta y
debounce. El SRS-04 §3 fija el contrato de salida como:

```python
FocusEvent = { "target_order": int, "ts": float }
class Decider:
    def update(sample: PoseSample) -> FocusEvent | None   # None si no hay cambio confirmado
```

y exige (SRS-04 §5, M4-AC-006) **determinismo reproducible** con **tiempo
inyectado**, y (SRS-04 §6) tests **100% sin hardware** con secuencias sintéticas
de yaw + timestamps. Varias decisiones son **arquitectónicas y acopladas**, por lo
que se agrupan en un único ADR (mismo criterio que ADR-M1-001 / ADR-M3-001):

- **El tiempo:** el debounce mide intervalos temporales; ¿de dónde sale el tiempo?
  ¿`sample["ts"]` (reloj lógico) o un `clock()` de pared inyectable? Esto decide el
  determinismo (D-clock, M4-AC-006).
- **El orden de las histéresis:** banda muerta (espacial) y debounce (temporal)
  pueden evaluarse en distinto orden, y el orden **cambia el resultado**
  (M4-AC-003 vs. M4-AC-002). (D-order.)
- **La forma del suavizado:** el SRS pide "media móvil ponderada, mayor peso a
  recientes, K default 5, pesos configurables" pero **no fija la forma** de los
  pesos; la forma cambia el `yaw_suavizado` y por tanto los cruces de frontera
  (D-weights).
- **La semántica de `dead_band` (G-5):** el SRS no define si `dead_band` es radio
  o anchura total; el orquestador ha emitido una **resolución recomendada (radio)**
  que se incorpora aquí y se deja **a ratificar** (D-g5).
- **La inyección:** el SRS no documenta cómo entran el mapa de M3 ni el stream de
  M1 pese a exigir tests que los inyectan (D-inject; contradicción C-1 del SDD).

Restricciones duras (SRS-04 §2/§5): Python 3.11, NumPy, conda `gazefocus`; M4
**no** llama a M5 ni a Win32; M4 **no** conoce ventanas, solo `order`; **sin
escritura a disco**; determinista y testeable con tiempo inyectado.

---

## 2. Decisión

### D-clock — Reloj **lógico** = `sample["ts"]` (no clock de pared)

M4 usa **`sample["ts"]`** como **única** fuente de tiempo para el debounce. **No**
llama a `time.time()` / `time.monotonic()` ni recibe un parámetro `clock`.

- El tiempo viaja **dentro** de cada `PoseSample` (`ts` en segundos, SDD-M1 §3.1).
  El debounce compara `sample["ts"] − _candidate_since_ts >= T_s`.
- **Determinismo trivial y total (M4-AC-006):** la misma secuencia de
  `(yaw, ts, valid)` produce **siempre** la misma secuencia de eventos, en
  cualquier máquina y orden de ejecución, **sin** mockear el reloj. El "tiempo
  inyectado" que pide el SRS-04 §5 es, simplemente, el `ts` que el test fabrica.
- No hay parámetro `clock`: evita dos fuentes de tiempo en conflicto (el `ts` del
  sample ya **es** el tiempo de captura del yaW que se está decidiendo).

### D-order — Orden de evaluación: validez → suavizado → mapeo → **banda muerta → debounce** → idempotencia

`update(sample)` evalúa, en este orden fijo:

```
(b) validez  →  (a) suavizado  →  (c) mapeo yaw→order_geom
            →  (d) BANDA MUERTA (histéresis espacial: candidato := actual si cerca de frontera)
            →  (e) DEBOUNCE (histéresis temporal: confirmar si candidato estable >= T)
            →  (f) idempotencia (None si no hay cambio confirmado; actualizar target_actual)
```

- **Banda muerta ANTES que debounce.** La banda muerta decide el *candidato*: si el
  yaw está a distancia `<= dead_band` de la frontera, fuerza `candidato :=
  target_actual` y **nunca** inicia ventana de debounce. Esto cancela la oscilación
  de **M4-AC-003** de raíz.
- **Debounce sobre el candidato ya filtrado.** La histéresis temporal solo se
  aplica a candidatos que la banda muerta **ya** aprobó como "fuera de la zona de
  incertidumbre". Banda muerta (espacio) y debounce (tiempo) son **complementarios**:
  un cambio exige alejarse de la frontera **más de `dead_band`** *y* sostenerse
  **≥ T**.
- **Suavizado antes de mapear:** mapeo y banda muerta operan sobre el yaw estable,
  no sobre el crudo (que cruzaría por ruido).

### D-weights — Suavizado: media móvil ponderada **lineal**, **K=5**, normalizada, `weights` override

- Buffer FIFO de los **últimos K samples válidos**, K default **5** (SRS-04 §4).
- **Pesos por defecto LINEALES crecientes**: para K=5, `[1, 2, 3, 4, 5]` (mayor
  peso al más reciente), normalizados:
  `yaw_suavizado = Σ w_i·yaw_i / Σ w_i`.
- **Buffer parcial (arranque):** con `m < K` válidos, se usan los m pesos de las m
  posiciones más recientes y se **renormaliza** por su suma (un solo válido ⇒
  `yaw_suavizado == yaw_0`).
- **`weights` configurable:** secuencia de longitud K inyectable (p.ej.
  exponencial `[1,2,4,8,16]`, o uniforme = media simple). `None` ⇒ lineal por
  defecto; longitud ≠ K ⇒ **error explícito**.
- Lineal es la lectura más simple y verificable a mano de "mayor peso a recientes";
  exponencial queda como override documentado.

### D-g5 — Semántica de `dead_band`: **RADIO** (semi-anchura) — resolución del orquestador, **a ratificar**

**D-principal (incorporada):** `dead_band` es el **RADIO** (semi-anchura) de la
zona muerta alrededor de la frontera.

- Zona muerta de la frontera `b`: `[b.yaw − b.dead_band, b.yaw + b.dead_band]`
  (anchura total `= 2·dead_band`).
- "El yaw cae dentro de `dead_band` alrededor de la frontera" (**M4-RF-004**) ⇔
  `|yaw_suavizado − b.yaw| <= b.dead_band` ⇒ **mantener** el target actual.
- Trazado a **M4-RF-003** (mapeo) y **M4-RF-004** (banda muerta).

**Alternativa (documentada, a ratificar):** `dead_band` = **anchura total** de la
zona muerta ⇒ radio efectivo `= dead_band/2`, condición de "dentro"
`|yaw_suavizado − b.yaw| <= b.dead_band / 2`. **Impacto:** factor **×2** en la
anchura efectiva de la zona muerta (sensibilidad cerca de la frontera).

> Esta decisión **incorpora la resolución recomendada del orquestador** (radio) y
> la deja **explícita para ratificar en el checkpoint**. M3 ya había señalado esta
> laguna (SDD-M3 §6 G-5) delegando la semántica a M4; aquí se resuelve.

### D-inject — Inyección: mapa por **constructor** (dict en memoria), stream por **`update`**

- **Mapa de calibración:** se pasa al **constructor**
  `Decider(calibration: dict, ...)` como el `dict` de `load_calibration()` **en
  memoria**. M4 **no** lee disco (SRS-04 §5): M6 llama `load_calibration()` y
  entrega el `dict`. En test, `dict` literal (SDD-M4 §4.1).
- **Stream de `PoseSample`:** se consume **sample-a-sample** por `update(sample)`;
  **no** hay bucle de lectura ni `PoseEstimator` dentro de `Decider`. Quien posee
  la cámara (M6) hace `pose.read()` y empuja cada sample. En test, lista sintética
  (SDD-M4 §4.2).
- **Constructor aditivo con defaults de producción:**
  ```python
  Decider(calibration, k=5, weights=None, debounce_ms=500.0, dead_band_override=None)
  ```
  preserva el contrato literal de `update` (SRS-04 §3) y expone los parámetros de
  configuración pedidos (K, pesos, T, dead_band). `dead_band_override=None` ⇒ usar
  el `dead_band` por frontera del mapa de M3.

---

## 3. Alternativas consideradas

### Para D-clock (fuente de tiempo)
- **A1. Reloj lógico `sample["ts"]` (ELEGIDA).** Determinismo total sin mocks; una
  sola fuente de tiempo; el `ts` ya viene en el contrato de M1.
- **A2. `clock` callable inyectable** (`clock() -> float`, default
  `time.monotonic`). *Rechazada:* introduce una **segunda** fuente de tiempo en
  conflicto con `ts`; rompe el determinismo salvo mock; el debounce conceptualmente
  mide tiempo **entre samples**, que es exactamente lo que `ts` codifica. Registrada
  por si el orquestador quisiera desacoplar el tiempo de decisión del `ts` de
  captura (no recomendado).
- **A3. Contador de samples (debounce por nº de samples, no por tiempo).**
  *Rechazada:* el SRS pide **T en ms** (M4-RF-005), no "N samples"; el nº de
  samples depende del FPS de M1 (variable). No cumple el requisito.

### Para D-order (orden de histéresis)
- **B1. validez → suavizado → mapeo → banda muerta → debounce → idempotencia
  (ELEGIDA).** Banda muerta filtra el candidato **antes** del debounce ⇒ M4-AC-003
  imposible de violar.
- **B2. Debounce sobre el order geométrico crudo, banda muerta después.**
  *Rechazada:* un yaw oscilando justo sobre la frontera podría **acumular T** en un
  order y confirmarlo antes de que la banda muerta lo cancele — viola M4-AC-003
  (oscilación en banda muerta no debe emitir).
- **B3. Banda muerta y debounce fusionados en una sola condición.** *Rechazada:*
  mezcla histéresis espacial y temporal en un predicado difícil de testear por
  separado; reduce la trazabilidad a M4-RF-004 vs. M4-RF-005.
- **B4. Suavizar después de mapear (mapear el crudo).** *Rechazada:* el ruido de
  medida cruzaría fronteras espurias antes de suavizar; contradice el propósito del
  suavizado (M4-RF-001).

### Para D-weights (forma de los pesos)
- **C1. Lineal `[1..K]`, K=5 (ELEGIDA).** Lectura simple y verificable a mano de
  "mayor peso a recientes"; suficiente para la estabilidad pedida; `weights`
  override para exponencial/uniforme.
- **C2. Exponencial (EMA-like) por defecto** (`w_i = α^(K-1-i)`). *Considerada:*
  más usada en filtrado de señal; **rechazada como default** por ser menos obvia de
  verificar en los tests y por requerir elegir `α` sin guía del SRS. Disponible vía
  `weights`.
- **C3. Media simple (pesos uniformes).** *Rechazada como default:* contradice
  "mayor peso a recientes" (M4-RF-001). Disponible vía `weights` (uniforme).
- **C4. Filtro IIR/EMA recursivo (sin buffer de K).** *Rechazada:* el SRS dice
  explícitamente "últimos **K** samples" (ventana finita), no un filtro recursivo
  infinito; cambiaría la semántica de K.

### Para D-g5 (semántica de `dead_band`)
- **G5-a. RADIO (semi-anchura) (ELEGIDA, resolución del orquestador).**
  `|yaw − b.yaw| <= dead_band`; anchura total `2·dead_band`. Recomendada por el
  orquestador; lectura natural de "dentro de dead_band alrededor de la frontera".
- **G5-b. Anchura total.** `|yaw − b.yaw| <= dead_band/2`; radio `dead_band/2`.
  *Documentada como alternativa a ratificar* (no elegida). Impacto ×2.
- **G5-c. `dead_band` asimétrico / por dirección de cruce.** *Rechazada:* el mapa
  de M3 trae un único `dead_band` escalar por frontera (SDD-M3 §3.2); no hay datos
  para asimetría. Fuera de alcance sin cambiar M3.

### Para D-inject (forma de inyección)
- **I1. Mapa por constructor + stream por `update` (ELEGIDA).** M4 sin disco
  (SRS-04 §5), desacoplado de M1/M3, contrato de `update` literal preservado.
- **I2. `Decider` lee `load_calibration()` internamente.** *Rechazada:* obligaría a
  M4 a **tocar disco** (viola SRS-04 §5) y a acoplarse a la ruta de M3; rompe la
  testabilidad sin disco.
- **I3. `Decider` posee un `PoseEstimator` y hace su propio bucle de lectura.**
  *Rechazada:* acopla M4 a M1 y a hardware/hilos; el contrato del SRS es
  `update(sample)` (push), no pull. M6 orquesta la lectura.
- **I4. Firmas estrictas sin constructor parametrizado + monkeypatch.**
  *Rechazada (fallback):* frágil, parchea globals; el SRS ni siquiera fija el
  constructor, así que la extensión aditiva es la opción limpia. Coherente con
  ADR-M1-001/ADR-M2-001/ADR-M3-001.

---

## 4. Consecuencias

### Positivas
- **Determinismo total (M4-AC-006)** sin mocks de tiempo: el reloj lógico `ts`
  hace que dos corridas de la misma secuencia den eventos idénticos.
- **M4-AC-003 garantizado por construcción:** banda muerta antes del debounce ⇒ la
  oscilación en zona muerta nunca confirma un cambio.
- **Estabilidad "triple barrera":** suavizado (ruido) → banda muerta (espacio) →
  debounce (tiempo). Un evento exige superar la frontera por más de `dead_band` y
  sostenerse ≥ T.
- **Testabilidad 100% sin hardware/disco/reloj:** mapa (dict) y stream (lista) y
  tiempo (`ts`) inyectables por construcción (SDD-M4 §4).
- **Coherencia inter-módulo:** inyección aditiva con defaults de producción, igual
  que M1/M2/M3.
- **Suavizado verificable a mano:** pesos lineales `[1..K]` permiten calcular el
  `yaw_suavizado` esperado en los tests sin ambigüedad.

### Negativas / costes
- **Extiende el contrato del SRS §3 con un constructor parametrizado** (C-1 del
  SDD). **Pendiente de confirmación del orquestador.**
- **Mezcla de unidades ms (T) ↔ s (`ts`)** requiere conversión explícita
  (`T_s = debounce_ms/1000`); riesgo de bug si se omite (SDD-M4 T-1, G-2).
- **La semántica de `dead_band` (D-g5)** queda **a ratificar**: elegir mal cambia
  ×2 la zona muerta efectiva (SDD-M4 T-4).
- **Pesos lineales por defecto** son una elección sin respaldo explícito del SRS
  (G-1); mitigado por el override `weights`.

### Neutras / seguimiento
- El **debounce ignora el `ts` de samples inválidos** (SDD-M4 §5.6, G-5d): decisión
  de diseño, a confirmar.
- El **`ts` del evento** es el del sample que confirma (no el del inicio de la
  ventana) (SDD-M4 §5.4, G-2b): a confirmar.
- El **caso N=1** se soporta sin código especial (0 fronteras ⇒ order 0); cierra el
  solapamiento G-7 que M3 delegaba a M4 (SDD-M4 §6 G-7).
- El **yaw en zona muerta al inicio** (`target_actual is None`) no aplica histéresis
  (SDD-M4 §5.5, G-5c): a ratificar junto con G-5.

---

## 5. Resumen de decisiones

| ID | Decisión | Alternativa principal rechazada |
|---|---|---|
| D-clock | Reloj **lógico** = `sample["ts"]`; sin clock de pared ni parámetro `clock`. | `clock()` inyectable de pared (dos fuentes de tiempo, rompe determinismo) / contador de samples (no es ms). |
| D-order | validez → suavizado → mapeo → **banda muerta → debounce** → idempotencia. | Debounce sobre order crudo y banda muerta después (viola M4-AC-003). |
| D-weights | Media móvil ponderada **lineal** `[1..K]`, K=5, renormalizada; `weights` override. | Exponencial/uniforme por defecto (menos verificable / contradice "mayor peso a recientes"). |
| D-g5 | `dead_band` = **RADIO** (semi-anchura); `\|yaw−b.yaw\| <= dead_band`. **(resolución del orquestador, a ratificar)** | `dead_band` = anchura total (radio = `dead_band/2`); impacto ×2. |
| D-inject | Mapa por **constructor** (dict en memoria), stream por **`update`**; constructor aditivo con defaults. | M4 lee disco / posee `PoseEstimator` / firmas estrictas + monkeypatch. |

---

## 6. Pendiente de confirmación del orquestador
- **D-g5 / G-5 (PRINCIPAL):** ratificar `dead_band` = **RADIO** (D-principal,
  `|yaw−b.yaw| <= dead_band`) **vs.** **anchura total** (radio = `dead_band/2`).
  Impacto ×2 en la zona muerta efectiva. Trazado a M4-RF-003/004.
- **C-1:** aceptar la extensión aditiva del **constructor**
  `Decider(calibration, k, weights, debounce_ms, dead_band_override)` y el modelo
  **push** del stream (`update(sample)`), o imponer un mecanismo alternativo.
- **G-1:** forma de los pesos por defecto (**lineal** recomendado vs. exponencial)
  y política ante `weights` de longitud incorrecta — ver SDD-M4 §5.1.
- **G-2:** unidades/conversión de T (ms↔s), comparación `>=` vs `>`, y el `ts` que
  lleva el `FocusEvent` (confirmación vs. inicio de ventana) — ver SDD-M4 §5.4.
- **G-3:** contrato de correlación `order` entre M2/M3/M4 (y M5) — ver SDD-M4 §6.
- **G-5c / G-5d:** comportamiento con yaw en zona muerta al inicio
  (`target_actual is None`) y si el `ts` de samples inválidos cuenta para el
  debounce — ver SDD-M4 §5.5/§5.6.
- **G-7:** si se desea un AC explícito de N=1 para M4 — ver SDD-M4 §6.
