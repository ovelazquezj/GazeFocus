# SDD-M1 — Head Pose Yaw Estimation (módulo M1 / vision)

| Campo | Valor |
|---|---|
| Documento | SDD-M1 (Software Design Description) |
| Módulo | M1 / vision |
| Fuente de verdad | `spec/SRS-01-vision.md` (v1.0, DRAFT) |
| Estado | DRAFT |
| ADR asociado | `docs/adr/ADR-M1-001-no-bloqueo-y-seam-de-frames.md` |
| Artefacto a implementar | `src/vision/pose_estimator.py` |

> Alcance de este documento: SOLO diseño. No contiene código de producción. Las
> firmas, nombres de atributos y estructuras que aparecen son contrato de diseño
> para el agente implementador, no implementación.

---

## 1. Objetivo y alcance

### 1.1 Objetivo
Diseñar el componente que produce, a partir de la webcam, un flujo continuo del
ángulo **yaw** de la cabeza del usuario con timestamp, expuesto como interfaz de
software (`class PoseEstimator`) consumible por el módulo M4 (decision). Trazado
directo al SRS-01 §1 y §3.

### 1.2 Requisitos funcionales cubiertos (trazabilidad)
Este diseño cubre la totalidad de los requisitos funcionales del SRS-01 §4:

| ID | Requisito | Dónde se diseña |
|---|---|---|
| **M1-RF-001** | Capturar frames al índice configurado; degradar con `valid=False` si la cámara no abre, sin crash. | §2 capa (a), §5.5 (degradado), §2.6 |
| **M1-RF-002** | Detectar landmarks faciales con MediaPipe Face Mesh sobre cada frame procesado. | §2 capa (b), §5.1 |
| **M1-RF-003** | Estimar yaw con `solvePnP` usando subconjunto fijo de landmarks 3D-2D documentado. | §2 capa (c), §5.1, §5.2, §5.3 |
| **M1-RF-004** | Sin cara → `PoseSample(valid=False)`; no propagar el último yaw como fresco. | §3.3, §5.5, §2 capa (e) |
| **M1-RF-005** | Submuestreo configurable de FPS de procesamiento (default 15) independiente de la captura. | §2 capa (d), §5.6, ADR-M1-001 |
| **M1-RF-006** | `read()` no bloqueante devuelve el último sample disponible. | §3.4, §5.7, ADR-M1-001 |

### 1.3 Criterios de aceptación cubiertos (trazabilidad)
Trazado al SRS-01 §6. El diseño existe para que estos tests pasen **sin webcam
física** (ver §4):

| ID | Criterio | Mecanismo de diseño que lo habilita |
|---|---|---|
| **M1-AC-001** | Frame estático de cara frontal → `yaw_deg` ∈ [-10, +10]. | Seam de inyección de frame (§4.1) + pipeline solvePnP (§5). Fixture cara frontal (§4.4). |
| **M1-AC-002** | Frame negro (sin cara) → `read()` devuelve `valid=False`. | Seam de inyección de frame (§4.1) + degradado sin cara (§5.5). Fixture frame negro (§4.4). |
| **M1-AC-003** | Contrato: `PoseSample` tiene exactamente `yaw_deg`, `ts`, `valid` con tipos correctos. | Contrato de §3.1–§3.2. |
| **M1-AC-004** | `PoseEstimator().start()/stop()` sin cámara no lanza excepción (modo degradado). | Degradado de apertura de cámara (§5.5) + diseño de `start()/stop()` (§2.6, §3.4). |

### 1.4 Fuera de alcance (no diseñar aquí)
- Suavizado temporal / filtrado del yaw (no pedido por SRS-01; se deja a M4).
- Pitch y roll (el SRS-01 sólo contrata `yaw_deg`). Ver §6 (riesgo abierto R-4).
- Conocimiento de monitores o de su disposición (SRS-01 §5 lo prohíbe).
- Calibración intrínseca real de la cámara (ver §5.4 y riesgo R-2).

### 1.5 Restricciones de diseño (SRS-01 §2 y §5 — restricciones duras)
- Stack: Python 3.11, `opencv-python`, `mediapipe`, `numpy`. Un solo proceso.
  Confirmado contra `environment.yml` (raíz): `python=3.11`, `numpy`, y en `pip:`
  `opencv-python`, `mediapipe`, `pywin32`, `pytest`.
- Estimación = MediaPipe Face Mesh + `cv2.solvePnP`. **Prohibido**: YOLO,
  frameworks de detección de objetos, GPU obligatoria, descarga de pesos de
  terceros, paquetes fuera de `environment.yml`. Debe correr en CPU.
- Sin estado global mutable fuera de `PoseEstimator` (SRS-01 §5).
- Sin escritura a disco salvo logs opt-in (SRS-01 §5).

---

## 2. Vista de componentes

### 2.1 Componente público
`class PoseEstimator` (en `src/vision/pose_estimator.py`) con interfaz pública
exacta del SRS-01 §3:

```
PoseEstimator(camera_index: int = 0, target_fps: int = 15, ...)
  start() -> None
  read()  -> PoseSample          # PoseSample = dict (ver §3)
  stop()  -> None
```

`start()/read()/stop()` es **la única superficie pública**. Las cinco capas
internas (a)–(e) son detalle de implementación encapsulado dentro de la clase.

### 2.2 Diagrama de capas internas

```
                         PoseEstimator  (objeto público, único estado mutable)
   ┌──────────────────────────────────────────────────────────────────────┐
   │  (e) Estado del último sample  ──────────►  read()  (no bloqueante)   │
   │        ▲  _last_sample : PoseSample                                   │
   │        │  protegido por lock (ver ADR-M1-001)                         │
   │  ┌─────┴──────────── lazo de procesamiento ───────────────────────┐   │
   │  │ (d) Gestión de submuestreo de FPS (gate temporal, target_fps)  │   │
   │  │        │ decide si procesar este frame                         │   │
   │  │        ▼                                                       │   │
   │  │ (a) Captura de webcam ──► FrameSource ──► frame BGR (np.array) │   │
   │  │        │ (cv2.VideoCapture detrás de seam, §4)                 │   │
   │  │        ▼                                                       │   │
   │  │ (b) Detección de landmarks (MediaPipe Face Mesh)              │   │
   │  │        │ frame ──► landmarks normalizados ó None              │   │
   │  │        ▼                                                       │   │
   │  │ (c) Estimación de yaw (cv2.solvePnP)                          │   │
   │  │        │ landmarks subset 3D-2D ──► yaw_deg ó inválido        │   │
   │  │        ▼  produce PoseSample                                  │   │
   │  └────────────────────────────────────────────────────────────────┘   │
   └──────────────────────────────────────────────────────────────────────┘
```

### 2.3 (a) Captura de webcam
- Responsabilidad: entregar el siguiente frame BGR (`numpy.ndarray HxWx3`) o
  señalar "no hay frame".
- Aísla `cv2.VideoCapture(camera_index)` detrás de una abstracción **FrameSource**
  (interfaz de un solo método, ver §4.1). Esta es la frontera de hardware.
- Modo degradado (M1-RF-001): si la cámara no abre, la fuente se marca como no
  disponible y el lazo produce `PoseSample(valid=False)` sin lanzar excepción.

### 2.4 (b) Detección de landmarks (MediaPipe Face Mesh)
- Responsabilidad: dado un frame BGR, devolver los landmarks faciales (478/468
  puntos normalizados a [0,1]) o `None` si no hay cara.
- Aísla la instancia `mediapipe.solutions.face_mesh.FaceMesh` detrás de una
  abstracción **LandmarkDetector** (ver §4.2). El detector real convierte BGR→RGB
  y llama `process()`.
- Configuración propuesta (detalle de implementación, no contrato):
  `static_image_mode` según contexto, `max_num_faces=1`,
  `refine_landmarks=True/False`, `min_detection_confidence`. **El subset de
  landmarks usado por (c) no depende de `refine_landmarks`** (ver §5.1).

### 2.5 (c) Estimación de yaw (cv2.solvePnP)
- Responsabilidad: dado el conjunto de landmarks 2D y el modelo 3D de referencia
  (§5.2), resolver la pose con `cv2.solvePnP`, obtener la matriz de rotación con
  `cv2.Rodrigues`, y extraer **yaw** (§5.3) en grados, con convención de signo de
  §3.2.
- Pura (sin I/O, sin estado): entra `landmarks + tamaño de imagen`, sale
  `yaw_deg: float` o señal de fallo. Esto la hace directamente testeable.

### 2.6 (d) Gestión de submuestreo de FPS
- Responsabilidad: desacoplar la tasa de **procesamiento** (default 15 fps) de la
  tasa de **captura** del dispositivo (M1-RF-005). Implementado como un *gate*
  temporal: el lazo sólo ejecuta (b)+(c) cuando ha transcurrido `1/target_fps`
  desde el último procesamiento; los frames intermedios se descartan.
- El submuestreo es **independiente** de la captura: la capa (a) puede entregar
  frames a la tasa nativa del dispositivo; (d) decide cuáles se procesan.
- `target_fps` configurable por constructor, default 15. Ver §5.6.

### 2.7 (e) Estado del último sample
- Responsabilidad: mantener `_last_sample: PoseSample` con el resultado más
  reciente. `read()` devuelve **una copia/instantánea** de este estado sin
  bloquear (M1-RF-004, M1-RF-006).
- Es el único estado mutable compartido entre el lazo de procesamiento y `read()`.
  Su protección (lock) y el mecanismo productor (hilo vs. perezoso) se decide en
  **ADR-M1-001**.

### 2.8 `start()` / `stop()`
- `start()`: inicializa fuente de frames (a) y detector (b); arranca el productor
  del lazo de procesamiento (mecanismo en ADR-M1-001). Debe ser **idempotente y
  no lanzar** aunque la cámara no exista (M1-AC-004).
- `stop()`: detiene el productor, libera la captura (`release()`) y cierra el
  detector MediaPipe (`close()`). Idempotente. No lanza si nunca se inició.

---

## 3. Contrato de E/S exacto

### 3.1 Estructura `PoseSample`
Exactamente como SRS-01 §3 (M1-AC-003 exige **exactamente** estas tres claves):

```python
PoseSample = {
    "yaw_deg": float,   # ángulo yaw en grados
    "ts": float,        # timestamp (segundos, p.ej. time.monotonic())
    "valid": bool,      # False si no hay cara o frame inutilizable
}
```

- Tipo de retorno de `read()`: un `dict` con esas tres claves y esos tipos.
  `yaw_deg` y `ts` son `float` de Python; `valid` es `bool` de Python (no
  `numpy.bool_`; el implementador debe castear para que M1-AC-003 valide tipos).
- Cuando `valid is False`, `yaw_deg` debe seguir siendo un `float` válido (no
  `None`, no `NaN`) para no romper el contrato de tipos de M1-AC-003. Valor
  recomendado en estado inválido: `0.0` (ver §3.3 sobre semántica de frescura).

### 3.2 Convención de signo del yaw (SRS-01 §3, normativa)
- `0.0` = cara al frente respecto a la cámara.
- **negativo** = giro a la **izquierda del usuario**.
- **positivo** = giro a la **derecha del usuario**.
- Rango útil declarado: **[-60, +60]** grados.
- Diseño: la extracción de yaw (§5.3) debe **saturar/marcar** según política
  (ver R-3): el rango útil es [-60,+60]; valores fuera de ese rango son
  geométricamente posibles pero poco fiables. Decisión de diseño: NO se recorta
  el valor (se devuelve el yaw crudo), pero se documenta el rango útil para el
  consumidor M4. (El SRS no pide clipping; ver §6 R-3.)

### 3.3 Semántica de "no fresco" (M1-RF-004)
- Cuando un frame procesado no tiene cara, el sample emitido lleva `valid=False`.
- El estado (e) **no debe** seguir reportando el último `yaw_deg` válido con
  `valid=True`. Es decir: la frescura la indica `valid`, no se "congela" un yaw
  viejo como si fuera actual.
- `ts` se actualiza en cada sample emitido (incluidos los inválidos) para que el
  consumidor pueda detectar staleness por timestamp además de por `valid`.

### 3.4 `read()` no bloqueante (M1-RF-006)
- `read()` devuelve **inmediatamente** una instantánea del último `PoseSample`
  disponible. No espera frame nuevo, no hace I/O de cámara en la llamada, no
  adquiere locks de larga duración.
- Estado inicial (antes del primer frame procesado, o tras `start()` en modo
  degradado): `read()` devuelve `{"yaw_deg": 0.0, "ts": <ts_actual>,
  "valid": False}`. Esto garantiza M1-AC-004 (start/stop sin cámara, sin
  excepción) y M1-AC-002 coherente.

---

## 4. Seams inyectables para test SIN hardware

Objetivo (regla dura del encargo y nota del SRS-01 §6): los tests M1-AC-001..004
deben correr **sin webcam física**, inyectando frames estáticos. Para ello el
hardware y, si aplica, MediaPipe, viven detrás de fronteras inyectables.

### 4.1 Seam primario: `FrameSource` (frontera de la webcam)
**Frontera detrás de la cual se aísla `cv2.VideoCapture`.** Es el seam mínimo y
suficiente para M1-AC-001..004.

- Contrato (interfaz de diseño):
  ```
  FrameSource:
    is_opened() -> bool
    read() -> (ok: bool, frame: np.ndarray | None)   # estilo cv2.VideoCapture.read()
    release() -> None
  ```
- Implementación de producción: `CameraFrameSource` envuelve
  `cv2.VideoCapture(camera_index)`. Si `isOpened()` es False → `is_opened()`
  devuelve False y `read()` devuelve `(False, None)` (habilita degradado
  M1-RF-001 / M1-AC-004).
- Implementación de test: `StaticFrameSource(frame)` devuelve siempre
  `(True, frame)` para un `np.ndarray` cargado de fixture (cara frontal o frame
  negro). Para M1-AC-002, además, basta un frame negro.
- **Inyección:** el constructor de `PoseEstimator` acepta un parámetro opcional
  `frame_source: FrameSource | None = None`. Si es `None`, en `start()` se
  construye `CameraFrameSource(camera_index)`. Si se pasa, se usa tal cual. Este
  parámetro es el punto de inyección de los tests.
  > Nota de contrato: el SRS-01 §3 fija sólo `start()/read()/stop()` y
  > `camera_index`. El parámetro `frame_source` es una extensión **aditiva y
  > opcional** del constructor con default que preserva el contrato público.
  > Esta extensión es necesaria porque el SRS no documenta ningún punto de
  > inyección de frames pese a exigir tests sin hardware (ver §6, contradicción
  > C-1). Se decide formalmente en ADR-M1-001.

### 4.2 Seam secundario opcional: `LandmarkDetector` (frontera de MediaPipe)
MediaPipe Face Mesh **sí** corre en CPU y es determinista sobre una imagen
estática, por lo que M1-AC-001/002 pueden ejecutarse con el detector **real**
usando sólo el seam de `FrameSource`. No es obligatorio mockear MediaPipe.

Sin embargo, se diseña un seam secundario por dos razones: (1) velocidad y
estabilidad de los unit tests si se desea aislar de MediaPipe; (2) permitir
inyectar landmarks deterministas conocidos para tests de la capa (c) en
aislamiento (yaw a partir de landmarks fijos, sin imagen).

- Contrato:
  ```
  LandmarkDetector:
    detect(frame_bgr: np.ndarray) -> LandmarkResult | None   # None = sin cara
    close() -> None
  ```
  donde `LandmarkResult` expone los puntos necesarios (al menos el subset de
  §5.1) en coordenadas de píxel o normalizadas + tamaño de imagen.
- Producción: `MediaPipeLandmarkDetector` envuelve `FaceMesh`.
- Test (opcional): `StubLandmarkDetector` devuelve landmarks predefinidos o
  `None` (para forzar la rama "sin cara" sin depender de la imagen).
- **Inyección:** parámetro opcional `landmark_detector: LandmarkDetector | None =
  None` en el constructor, con default `None` → MediaPipe real. Aditivo, preserva
  el contrato público.

### 4.3 Qué seam usa cada test (mapa AC → seam)
| Test | Seam usado | Notas |
|---|---|---|
| M1-AC-001 (cara frontal) | `StaticFrameSource(cara_frontal)` + detector **real** | Verifica `yaw_deg ∈ [-10,+10]`. Si MediaPipe resultara inestable en CI, usar `StubLandmarkDetector` con landmarks frontales conocidos. |
| M1-AC-002 (frame negro) | `StaticFrameSource(negro)` + detector real | Detector real devuelve `None` (sin cara) → `valid=False`. |
| M1-AC-003 (contrato) | Cualquiera (p.ej. `StaticFrameSource`) | Sólo valida claves/tipos del dict. |
| M1-AC-004 (sin cámara) | `frame_source=None` y cámara ausente, **o** un `FrameSource` que reporta `is_opened()=False` | `start()/stop()` no lanzan; `read()` da `valid=False`. |

### 4.4 Carga de fixtures desde `tests/fixtures/`
- El agente implementador genera dos fixtures (SRS-01 §6, nota): una **cara
  frontal** (imagen de dominio público o sintética) y un **frame negro**.
- Formato sugerido: `tests/fixtures/frontal_face.png` y
  `tests/fixtures/black_frame.png` (o `.npy` para evitar dependencia de
  decodificación). Para el frame negro, alternativamente generarlo en el test con
  `numpy.zeros((H, W, 3), dtype=uint8)` — no requiere archivo.
- Carga en test: leer con `cv2.imread(path)` (devuelve BGR, el formato que espera
  `FrameSource`) y envolver en `StaticFrameSource`. Resolver la ruta de fixtures
  de forma robusta (relativa al archivo de test, p.ej. `Path(__file__).parent /
  "fixtures" / ...`).
- Restricción: la cara frontal debe ser **de dominio público o sintética** (no
  descargar pesos/datos de terceros prohibidos; SRS-01 §2). Una cara sintética
  generada localmente es la opción más segura.
- Nota de robustez para M1-AC-001: el rango exigido [-10,+10] depende de que la
  fixture sea efectivamente frontal. La generación de la fixture es
  responsabilidad del implementador; el diseño exige que sea verificablemente
  frontal (yaw real ≈ 0). Ver §6 R-1.

---

## 5. Decisiones de diseño

### 5.1 Subconjunto fijo de landmarks 3D-2D para solvePnP (M1-RF-003)
Se fija un subconjunto **documentado y estable** de landmarks de MediaPipe Face
Mesh, escogido por ser puntos rígidos del cráneo/cara (no dependientes de
expresión), lo que da una pose robusta con `solvePnP`. Subset canónico de 6
puntos (índices de Face Mesh, válidos con y sin `refine_landmarks`):

| Punto anatómico | Índice Face Mesh |
|---|---|
| Punta de la nariz (nose tip) | **1** |
| Mentón (chin) | **152** |
| Esquina externa ojo izquierdo (left eye, lado izq. de la imagen) | **33** |
| Esquina externa ojo derecho (right eye, lado der. de la imagen) | **263** |
| Comisura izquierda de la boca | **61** |
| Comisura derecha de la boca | **291** |

> Estos índices son el set "clásico" de 6 puntos para head-pose con Face Mesh.
> El **orden** de la lista 2D debe corresponder uno-a-uno con el orden del modelo
> 3D (§5.2). El set y su orden DEBEN quedar como constante documentada en el
> código (M1-RF-003 exige "documentado en el código"). La elección de este set es
> una decisión arquitectónica significativa registrada en ADR-M1-001.

### 5.2 Modelo 3D de referencia de la cabeza
Se usa un modelo 3D genérico de cabeza (coordenadas en mm o unidades arbitrarias
consistentes), con un punto por cada landmark de §5.1, en el **mismo orden**.
Modelo de referencia propuesto (origen en la punta de la nariz, eje +X a la
derecha de la imagen, +Y hacia abajo o arriba según convención elegida y
documentada, +Z saliendo de la cara):

```
nose_tip   = ( 0.0,    0.0,    0.0)
chin       = ( 0.0,  -63.6,  -12.5)
left_eye   = (-43.3,   32.7,  -26.0)
right_eye  = ( 43.3,   32.7,  -26.0)
mouth_left = (-28.9,  -28.9,  -24.1)
mouth_right= ( 28.9,  -28.9,  -24.1)
```

> Valores indicativos de un modelo canónico de cabeza humana (en mm). El
> implementador puede ajustarlos siempre que (1) sean simétricos en X para los
> pares ojo/boca y (2) la convención de ejes quede documentada y sea coherente
> con la convención de signo del yaw (§3.2). La simetría en X es lo que garantiza
> que una cara frontal produzca yaw ≈ 0 (clave para M1-AC-001).

### 5.3 Cálculo de yaw desde la matriz de rotación
1. `cv2.solvePnP(model_3d, image_points_2d, camera_matrix, dist_coeffs)` →
   `rvec` (recomendado `flags=cv2.SOLVEPNP_ITERATIVE`; con 6 puntos es estable).
2. `cv2.Rodrigues(rvec)` → matriz de rotación `R` (3×3).
3. Descomponer `R` en ángulos de Euler (yaw, pitch, roll). El **yaw** es la
   rotación alrededor del eje vertical (Y). Extracción típica:
   `yaw = atan2(-R[2,0], sqrt(R[0,0]^2 + R[1,0]^2))` o vía
   `cv2.decomposeProjectionMatrix`/`RQDecomp3x3` sobre `R`, tomando el ángulo del
   eje vertical. Convertir a grados.
4. Ajustar **signo y offset** para cumplir §3.2 (0 = frente, negativo = izquierda
   del usuario, positivo = derecha). El signo final depende de la convención de
   ejes del modelo 3D (§5.2) y del sistema de coordenadas de imagen; DEBE
   verificarse contra la fixture frontal (yaw≈0) y, si hay fixtures laterales,
   contra el signo esperado. Documentar la fórmula exacta y el signo en el código.

> Riesgo de signo: la dirección "izquierda del usuario" es opuesta a "izquierda
> de la imagen" (efecto espejo de la webcam). El diseño no asume que la imagen
> esté espejada; el implementador debe fijar el signo empíricamente con la
> fixture y documentarlo (ver §6 R-3).

### 5.4 Matriz de cámara (intrínsecos)
Sin calibración intrínseca real (fuera de alcance, §1.4). Se aproxima:
- `focal = ancho_imagen` (aprox. razonable para webcams),
- centro óptico = `(ancho/2, alto/2)`,
- `dist_coeffs = zeros(4)` (sin distorsión).
La matriz se construye **por frame** a partir del tamaño de imagen real, de modo
que funcione con cualquier resolución de fixture o cámara. Esta aproximación es
suficiente para yaw cualitativo en rango [-60,+60] y para cumplir M1-AC-001
(frontal → [-10,+10]). Ver §6 R-2.

### 5.5 Manejo de degradado (valid=False sin crash) — M1-RF-001/004, M1-AC-002/004
- **Cámara no abre** (M1-RF-001, M1-AC-004): `start()` no lanza; el lazo no tiene
  frames; `read()` devuelve `{"yaw_deg":0.0,"ts":...,"valid":False}`.
- **Frame inutilizable** (None / vacío): se trata como sin cara → `valid=False`.
- **Sin cara detectada** (M1-RF-004, M1-AC-002): el detector devuelve `None` →
  sample con `valid=False`; no se reusa el último yaw válido como fresco (§3.3).
- **`solvePnP` falla** (devuelve `False` o pose degenerada): `valid=False`.
- Toda excepción esperada de I/O de cámara o de MediaPipe se captura dentro del
  lazo/`start()` y se traduce a `valid=False`; nunca escapa al llamador. (No
  capturar errores de programación genéricos de forma que oculten bugs; capturar
  acotado.)

### 5.6 Submuestreo de FPS independiente de la captura (M1-RF-005)
- `target_fps` (default **15**, configurable por constructor) define el periodo de
  procesamiento `T = 1/target_fps`.
- Gate temporal (§2.6): la capa (d) procesa (b)+(c) sólo si
  `now - last_processed_ts >= T`; en caso contrario descarta el frame leído. Así
  la tasa de **procesamiento** queda acotada a `target_fps` con independencia de
  la tasa de **captura** del dispositivo.
- `target_fps <= 0` o inválido: política de saneamiento documentada (p.ej. usar
  default 15) — el SRS no especifica el comportamiento ante valores inválidos
  (ver §6 R-5).

### 5.7 No bloqueo en `read()` (M1-RF-006)
- `read()` nunca hace I/O de cámara ni espera a un frame; sólo lee una
  instantánea de `_last_sample` (§2.7) y la devuelve.
- El **mecanismo productor** que mantiene `_last_sample` actualizado (hilo de
  captura en background vs. lectura perezosa dentro de `read()`) es una decisión
  arquitectónica significativa: **se resuelve en ADR-M1-001**. Restricción dura:
  el SRS-01 §2 exige "un solo proceso" (no prohíbe hilos) y §5 prohíbe estado
  global mutable fuera de la clase (el hilo, si existe, vive dentro del objeto).

### 5.8 Resumen de configuración del constructor (contrato de diseño)
```
PoseEstimator(
    camera_index: int = 0,                       # SRS-01 §3
    target_fps: int = 15,                        # M1-RF-005
    frame_source: FrameSource | None = None,     # seam test (§4.1) — aditivo
    landmark_detector: LandmarkDetector | None = None,  # seam test (§4.2) — aditivo
)
```
Todos los parámetros de seam tienen default que reproduce el comportamiento de
producción, preservando el contrato público del SRS.

---

## 6. Riesgos y cuestiones abiertas

> Conforme a las reglas duras del encargo: las lagunas/contradicciones del SRS NO
> se resuelven inventando; se documentan aquí y se señalan al orquestador.

### Contradicciones / lagunas del SRS detectadas

- **C-1 (contradicción — seam de inyección no contractualizado).** El SRS-01 §3
  fija la interfaz pública como `start()/read()/stop()` con sólo `camera_index`
  configurable, pero §6 exige tests (M1-AC-001..002) que inyectan **frames
  estáticos sin webcam**. No existe en el contrato ningún punto documentado para
  inyectar frames. *Resolución de diseño propuesta (no inventa requisito, extiende
  el constructor de forma aditiva y con default):* parámetros opcionales
  `frame_source` / `landmark_detector` (§4). **Señalado al orquestador**: si se
  desea mantener la firma del constructor estrictamente como en §3, hace falta una
  decisión explícita (p.ej. monkeypatch de `cv2.VideoCapture` en los tests en
  lugar de inyección por constructor). Pendiente de confirmación.

- **R-1 (laguna — definición de la fixture frontal).** M1-AC-001 exige
  `yaw_deg ∈ [-10,+10]` para "cara frontal", pero el SRS delega la generación de
  la fixture al agente sin especificar tolerancia de frontalidad ni fuente exacta
  de la imagen. El rango [-10,+10] sólo es alcanzable si la fixture es realmente
  frontal. *Acción:* el implementador debe garantizar/medir frontalidad de la
  fixture. No se inventa la imagen aquí.

- **R-2 (laguna — sin calibración intrínseca).** No hay intrínsecos de cámara
  reales; se aproximan (§5.4). Esto introduce error absoluto en `yaw_deg`,
  aceptable para el rango cualitativo [-60,+60] y para M1-AC-001, pero no para
  precisión métrica. El SRS no pide exactitud absoluta, así que se asume
  aceptable; queda registrado por trazabilidad.

- **R-3 (laguna — signo del yaw y espejado de webcam).** El SRS define el signo
  respecto al **usuario** (izq/der del usuario), pero las webcams suelen producir
  imagen no espejada mientras el usuario razona en términos de espejo. Además el
  SRS no especifica si el frame de entrada está espejado ni pide clipping al rango
  [-60,+60]. *Decisión de diseño:* no se recorta el valor (yaw crudo) y el signo
  se fija empíricamente contra la fixture, documentándolo (§5.3). Señalado por si
  M4 esperase yaw recortado a [-60,+60].

- **R-4 (alcance — sólo yaw).** El SRS-01 contrata únicamente `yaw_deg`. `solvePnP`
  produce pose completa (pitch/roll disponibles "gratis"), pero exponerlos
  cambiaría el contrato `PoseSample`. Se mantiene sólo `yaw_deg` (no se infla el
  contrato). Registrado por si M4/M3 los necesitaran luego.

- **R-5 (laguna — valores inválidos de configuración).** El SRS no define el
  comportamiento ante `camera_index` negativo o `target_fps <= 0`. Diseño:
  saneamiento documentado (default), pero es una laguna del SRS.

- **R-6 (laguna — política de hilo / recursos).** Si ADR-M1-001 elige hilo de
  captura en background, el SRS no especifica garantías de cierre limpio,
  comportamiento de `start()` llamado dos veces, ni `read()` antes de `start()`.
  Diseño: `start()/stop()` idempotentes y `read()` siempre seguro (§3.4), pero la
  semántica exacta no está en el SRS.

### Riesgos técnicos

- **T-1.** MediaPipe Face Mesh puede no detectar cara en una imagen sintética
  pobre → M1-AC-001/002 frágiles. Mitigación: fixture frontal realista o seam
  `LandmarkDetector` con landmarks deterministas (§4.2/§4.3).
- **T-2.** Estabilidad numérica de `solvePnP` con 6 puntos casi coplanares.
  Mitigación: `SOLVEPNP_ITERATIVE`, modelo 3D no degenerado (§5.2), tratar
  `ok=False` como `valid=False`.
- **T-3.** Determinismo de MediaPipe entre versiones/CI. Mitigación: fijar el
  subset por índices estables (§5.1) y, si hace falta CI estable, usar el seam de
  detector.
- **T-4.** Condición de carrera entre el productor y `read()` si se usa hilo.
  Mitigación: lock corto en (e) y `read()` devolviendo copia (decidido en
  ADR-M1-001).
```
