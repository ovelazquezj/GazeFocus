# ADR-M1-001 — Mecanismo de no-bloqueo, seam de inyección de frames y set de landmarks

| Campo | Valor |
|---|---|
| Estado | Propuesto |
| Fecha | 2026-06-23 |
| Módulo | M1 / vision |
| Fuente de verdad | `spec/SRS-01-vision.md` (v1.0) |
| SDD asociado | `docs/sdd/SDD-M1.md` |
| Decide | (D1) productor de samples, (D2) frontera inyectable de hardware, (D3) set de landmarks 3D-2D |

Este ADR agrupa tres decisiones arquitectónicas significativas de M1 porque están
acopladas: el mecanismo de no-bloqueo (D1) condiciona la forma del seam (D2), y el
seam determina cómo los tests sin hardware ejercen el set de landmarks (D3).

---

## Contexto

El SRS-01 impone tres restricciones que entran en tensión:

1. **M1-RF-006** — `read()` no debe bloquear; devuelve el último sample disponible.
2. **M1-RF-005** — el procesamiento se submuestrea (default 15 fps) de forma
   **independiente** de la tasa de captura del dispositivo.
3. **M1-AC-001..004** — los tests deben correr **sin webcam física**, inyectando
   frames estáticos (cara frontal / frame negro), y `start()/stop()` no deben
   lanzar sin cámara.

Restricciones duras adicionales: un solo proceso (SRS §2); sin estado global
mutable fuera de `PoseEstimator` (SRS §5); CPU, sin GPU obligatoria; stack fijo
MediaPipe + `cv2.solvePnP`.

La interfaz pública contractual es exactamente `start()/read()/stop()` con
`camera_index` configurable (SRS §3). El SRS **no** documenta ningún punto de
inyección de frames, pese a exigir tests sin hardware → contradicción C-1 del SDD.

---

## D1 — Mecanismo que mantiene "el último sample" (no-bloqueo)

### Decisión
Usar un **hilo de captura/procesamiento en background**, propiedad del objeto
`PoseEstimator`, que actualiza `_last_sample` bajo un lock corto. `read()` adquiere
el lock brevemente, copia el `PoseSample` y lo devuelve — sin I/O, sin esperar
frame nuevo.

### Justificación
- **Independencia captura/procesamiento (M1-RF-005):** sólo con un productor
  asíncrono la tasa de procesamiento (15 fps) puede desacoplarse de la cadencia de
  llamadas a `read()` del consumidor M4. Con lectura perezosa, la cadencia de
  procesamiento quedaría atada a la frecuencia con que M4 llama a `read()`.
- **No bloqueo real (M1-RF-006):** `read()` no toca la cámara; el coste de capturar
  un frame (que puede ser de decenas de ms) queda fuera del camino de `read()`.
- **Un solo proceso (SRS §2):** un hilo no viola "un solo proceso". El hilo vive
  **dentro** del objeto, sin estado global (cumple SRS §5).

### Alternativas consideradas
- **A1. Lectura perezosa en `read()`** (capturar+procesar dentro de `read()` con
  cache por tiempo). *Rechazada:* hace que `read()` realice I/O de cámara →
  bloqueo de duración variable (viola el espíritu de M1-RF-006) y ata el
  submuestreo a la frecuencia de `read()` (tensiona M1-RF-005). Ventaja: más
  simple, sin concurrencia.
- **A2. Multiproceso / cola entre procesos.** *Rechazada:* viola "un solo proceso"
  (SRS §2) y es sobre-ingeniería para CPU de laptop.
- **A3. asyncio.** *Rechazada:* MediaPipe y `cv2.VideoCapture` son síncronos y
  bloqueantes; envolverlos en asyncio no elimina el bloqueo sin un executor de
  hilos, así que no aporta sobre D1.

### Consecuencias
- (+) `read()` O(1) y no bloqueante; submuestreo real independiente de la captura.
- (−) Introduce concurrencia: hay que proteger `_last_sample` con lock y devolver
  copia (mitiga riesgo T-4 del SDD). `start()` arranca el hilo, `stop()` lo une
  (join) y libera recursos; ambos idempotentes.
- (−) `stop()` debe garantizar cierre limpio del hilo, `release()` de la cámara y
  `close()` de MediaPipe. El SRS no especifica estas garantías (riesgo R-6 del SDD).
- En **modo degradado** (sin cámara) el hilo arranca igual pero produce
  `valid=False`; o bien `start()` detecta cámara cerrada y no arranca el hilo y
  deja el sample inicial inválido. Ambas cumplen M1-AC-004; el implementador elige
  y documenta.

---

## D2 — Frontera inyectable de hardware (seam de frames)

### Decisión
Introducir una abstracción **`FrameSource`** (interfaz: `is_opened()`,
`read()->(ok, frame)`, `release()`) detrás de la cual vive `cv2.VideoCapture`.
`PoseEstimator` acepta un parámetro **opcional aditivo** `frame_source=None` en el
constructor; si es `None`, se construye `CameraFrameSource(camera_index)` en
`start()`. Los tests inyectan `StaticFrameSource(frame_estatico)`.

Adicionalmente se ofrece un seam **opcional** `LandmarkDetector` (parámetro
`landmark_detector=None`) para aislar MediaPipe cuando convenga; no es obligatorio
para M1-AC-001/002, que pueden usar el detector real sobre la imagen estática.

### Justificación
- Es el seam **mínimo** que permite ejecutar el pipeline completo (captura→
  landmarks→solvePnP→sample) con frames inyectados, sin webcam (resuelve C-1).
- Mantiene el contrato público del SRS: el parámetro es opcional con default que
  reproduce producción; un consumidor que sólo conoce `start()/read()/stop()` y
  `camera_index` no se ve afectado.

### Alternativas consideradas
- **B1. `monkeypatch` de `cv2.VideoCapture` en los tests** (sin tocar el
  constructor). *Considerada y viable*; ventaja: no extiende la firma del SRS.
  Desventaja: acopla los tests a detalles internos (nombre/llamada exacta de
  `cv2.VideoCapture`), más frágil, y no permite inyectar un detector de landmarks
  determinista con limpieza. Se documenta como fallback si el orquestador exige
  firma estricta (ver "Pendiente").
- **B2. Subclasear `PoseEstimator` en tests para sobrescribir la captura.**
  *Rechazada:* más invasiva y frágil que la inyección por constructor.
- **B3. Variable de entorno / archivo de config para una "fuente fake".**
  *Rechazada:* introduce estado/config global, roza la prohibición del SRS §5 y
  complica los tests.

### Consecuencias
- (+) M1-AC-001..004 corren sin hardware con código de test mínimo y estable.
- (+) La capa (c) (yaw desde landmarks) queda testeable en aislamiento vía el seam
  opcional de detector.
- (−) Extiende la firma del constructor respecto al literal del SRS §3
  (contradicción C-1). **Pendiente de confirmación del orquestador**: aceptar la
  extensión aditiva (recomendado) o exigir el enfoque B1 (monkeypatch).

---

## D3 — Subconjunto fijo de landmarks 3D-2D para solvePnP

### Decisión
Fijar un set de **6 landmarks** de MediaPipe Face Mesh, por índice estable, como
constante documentada en el código (M1-RF-003):

| Punto | Índice |
|---|---|
| Punta de nariz | 1 |
| Mentón | 152 |
| Ojo izquierdo (externo) | 33 |
| Ojo derecho (externo) | 263 |
| Comisura boca izq. | 61 |
| Comisura boca der. | 291 |

con un modelo 3D de cabeza simétrico en X (detallado en SDD §5.2), en el mismo
orden.

### Justificación
- Son puntos **rígidos** (poco sensibles a expresión facial) → pose estable.
- Índices **válidos con y sin `refine_landmarks`**, evitando dependencia de esa
  opción de MediaPipe.
- 6 puntos son suficientes y numéricamente más estables que el mínimo de 4 para
  `SOLVEPNP_ITERATIVE`.
- La simetría en X del modelo 3D garantiza yaw ≈ 0 para cara frontal → habilita
  M1-AC-001 ([-10,+10]).

### Alternativas consideradas
- **C-a. Set mínimo de 4 puntos.** *Rechazada:* más sensible al ruido y a
  configuraciones casi degeneradas (riesgo T-2).
- **C-b. Set amplio (>30 puntos) o todos los 468/478.** *Rechazada:* incluye
  puntos no rígidos (afectados por expresión/boca), añade coste y no mejora yaw;
  contradice "subconjunto" del SRS.
- **C-c. Usar la malla canónica 3D de MediaPipe + `solvePnP` con muchos puntos.**
  *Rechazada para M1:* mayor complejidad sin beneficio para el contrato (sólo yaw,
  rango cualitativo).

### Consecuencias
- (+) Pipeline estable, documentado y trazable a M1-RF-003.
- (+) Determinismo del set facilita tests y revisión.
- (−) El **signo final del yaw** depende de la convención de ejes del modelo 3D y
  del posible espejado de la webcam; debe fijarse empíricamente contra la fixture
  frontal y documentarse (SDD §5.3, riesgo R-3).
- (−) Si una versión futura de MediaPipe renumerara índices (improbable; el set
  Face Mesh es estable), habría que revisar el set.

---

## Resumen de decisiones

| ID | Decisión | Alternativa principal rechazada |
|---|---|---|
| D1 | Hilo de captura en background dentro de `PoseEstimator`; `read()` copia bajo lock. | Lectura perezosa en `read()` (ata submuestreo a `read()`, hace I/O en `read()`). |
| D2 | Seam `FrameSource` (+ `LandmarkDetector` opcional) inyectable por constructor con default de producción. | Monkeypatch de `cv2.VideoCapture` (frágil; fallback si se exige firma estricta). |
| D3 | 6 landmarks rígidos por índice (1,152,33,263,61,291) + modelo 3D simétrico. | Set de 4 puntos / set amplio / malla canónica completa. |

## Pendiente de confirmación del orquestador
- **C-1:** aceptar la extensión aditiva del constructor (`frame_source` /
  `landmark_detector`, recomendado) **o** imponer el enfoque B1 (monkeypatch) para
  preservar literalmente la firma del SRS §3.
