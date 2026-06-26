"""Head pose yaw estimation (modulo M1 / vision).

Produce, a partir de la webcam, un flujo continuo del angulo *yaw* de la cabeza
del usuario con timestamp, expuesto como interfaz de software consumible por el
modulo M4 (decision).

Trazabilidad:
  - SRS-01-vision.md (v1.0) — contrato de E/S (PoseSample) y M1-RF-001..006.
  - SDD-M1.md — diseno por capas (a)-(e), seams, manejo de degradado.
  - ADR-M1-001 — D1 (hilo de captura en background), D2 (seam FrameSource /
    LandmarkDetector por constructor aditivo), D3 (set fijo de 6 landmarks).

Decision del orquestador (C-1): inyeccion por CONSTRUCTOR ADITIVO. Los seams se
exponen como parametros opcionales del constructor con default de produccion
(frame_source=None, landmark_detector=None). En produccion se construyen en
start(); no se usa monkeypatch.

Contrato publico (SRS-01 §3):
    PoseEstimator(camera_index=0, target_fps=15,
                  frame_source=None, landmark_detector=None, mirror=False)
        start() -> None
        read()  -> PoseSample   # dict {"yaw_deg": float, "ts": float, "valid": bool}
        stop()  -> None

Extension aditiva M1-RF-007 (SDD-M1-mirror-addendum / ADR-M3-002 D1): parametro
`mirror: bool = False` que, cuando es True, NIEGA exactamente el yaw estimado
antes de publicarlo (correccion de webcam espejada). Default False -> conducta
identica a la actual (identidad).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Optional, Tuple

import numpy as np

# cv2 y mediapipe se importan a nivel de modulo. Estan declarados en
# environment.yml (seccion pip:) y son parte del stack obligatorio (SRS-01 §2).
import cv2  # type: ignore


# ---------------------------------------------------------------------------
# Constantes de diseno
# ---------------------------------------------------------------------------

# Periodo de procesamiento por defecto (M1-RF-005): 15 fps de procesamiento.
DEFAULT_TARGET_FPS: int = 15

# D3 (ADR-M1-001 / SDD §5.1) — SUBCONJUNTO FIJO DE LANDMARKS 3D-2D.
#
# Set canonico de 6 puntos rigidos de MediaPipe Face Mesh, escogidos por ser
# poco sensibles a la expresion facial (pose estable con solvePnP) y por tener
# indices estables validos CON y SIN refine_landmarks. El ORDEN de esta lista
# define el orden uno-a-uno con el modelo 3D (FACE_MODEL_3D); ambos DEBEN
# mantenerse alineados.
#
#   Punto anatomico                          Indice Face Mesh
#   --------------------------------------   ----------------
#   Punta de la nariz (nose tip)                    1
#   Menton (chin)                                 152
#   Esquina externa ojo izquierdo (img izq)        33
#   Esquina externa ojo derecho (img der)         263
#   Comisura izquierda de la boca                  61
#   Comisura derecha de la boca                   291
LANDMARK_INDICES: Tuple[int, ...] = (1, 152, 33, 263, 61, 291)

# D3 / SDD §5.2 — MODELO 3D DE REFERENCIA DE LA CABEZA.
#
# Un punto 3D por cada landmark de LANDMARK_INDICES, en el MISMO ORDEN. Valores
# indicativos de un modelo canonico de cabeza humana (en mm).
#
# Convencion de ejes (documentada y coherente con el signo del yaw, ver mas
# abajo):
#   - origen en la punta de la nariz,
#   - +X hacia la DERECHA de la imagen,
#   - +Y hacia ABAJO (mismo sentido que el eje vertical de la imagen en pixeles),
#   - +Z saliendo de la cara hacia la camara.
#
# La SIMETRIA en X de los pares ojo/boca es lo que garantiza que una cara
# frontal produzca yaw ~= 0 (clave para M1-AC-001). Menton y nariz quedan sobre
# el plano de simetria (x = 0).
FACE_MODEL_3D: np.ndarray = np.array(
    [
        (0.0, 0.0, 0.0),        # nariz (indice 1)
        (0.0, 63.6, -12.5),     # menton (indice 152)  -> +Y abajo
        (-43.3, -32.7, -26.0),  # ojo izquierdo (indice 33)
        (43.3, -32.7, -26.0),   # ojo derecho (indice 263)
        (-28.9, 28.9, -24.1),   # comisura boca izq (indice 61)
        (28.9, 28.9, -24.1),    # comisura boca der (indice 291)
    ],
    dtype=np.float64,
)


# ---------------------------------------------------------------------------
# Seams inyectables (D2 / ADR-M1-001, SDD §4)
# ---------------------------------------------------------------------------


class FrameSource:
    """Frontera de hardware de la webcam (SDD §4.1).

    Contrato estilo cv2.VideoCapture:
        is_opened() -> bool
        read() -> (ok: bool, frame: np.ndarray | None)
        release() -> None
    """

    def is_opened(self) -> bool:  # pragma: no cover - interfaz
        raise NotImplementedError

    def read(self) -> Tuple[bool, Optional[np.ndarray]]:  # pragma: no cover
        raise NotImplementedError

    def release(self) -> None:  # pragma: no cover - interfaz
        raise NotImplementedError


class CameraFrameSource(FrameSource):
    """Implementacion de produccion: envuelve cv2.VideoCapture(camera_index).

    Modo degradado (M1-RF-001 / M1-AC-004): si la camara no abre, is_opened()
    devuelve False y read() devuelve (False, None); no se lanza excepcion.
    """

    def __init__(self, camera_index: int = 0) -> None:
        try:
            self._cap = cv2.VideoCapture(camera_index)
        except Exception:
            # Apertura de hardware fallida: degradar sin crash.
            self._cap = None

    def is_opened(self) -> bool:
        if self._cap is None:
            return False
        try:
            return bool(self._cap.isOpened())
        except Exception:
            return False

    def read(self) -> Tuple[bool, Optional[np.ndarray]]:
        if self._cap is None:
            return False, None
        try:
            ok, frame = self._cap.read()
            return bool(ok), frame
        except Exception:
            return False, None

    def release(self) -> None:
        if self._cap is None:
            return
        try:
            self._cap.release()
        except Exception:
            pass
        finally:
            self._cap = None


class LandmarkDetector:
    """Frontera de MediaPipe Face Mesh (SDD §4.2).

    Contrato:
        detect(frame_bgr) -> landmarks | None   # None = sin cara
        close() -> None

    `landmarks` es un objeto iterable indexable por indice de Face Mesh, donde
    cada elemento expone atributos .x e .y normalizados a [0, 1] (mismo formato
    que mediapipe). El consumidor (capa c) los desnormaliza al tamano del frame.
    """

    def detect(self, frame_bgr: np.ndarray):  # pragma: no cover - interfaz
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interfaz
        raise NotImplementedError


class MediaPipeLandmarkDetector(LandmarkDetector):
    """Implementacion de produccion: envuelve mediapipe FaceMesh (max_num_faces=1).

    Convierte BGR->RGB y llama process(). Devuelve la lista de landmarks de la
    primera (unica) cara, o None si no hay cara.
    """

    def __init__(self) -> None:
        # Import perezoso de mediapipe: aisla el coste/efectos de import al uso
        # real de produccion y evita penalizar el import del modulo.
        import mediapipe as mp  # type: ignore

        self._mp = mp
        self._face_mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=False,
            max_num_faces=1,
            refine_landmarks=False,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )

    def detect(self, frame_bgr: np.ndarray):
        if frame_bgr is None:
            return None
        try:
            frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            result = self._face_mesh.process(frame_rgb)
        except Exception:
            return None
        if not getattr(result, "multi_face_landmarks", None):
            return None
        # max_num_faces=1 -> tomamos la primera cara; .landmark es la lista
        # indexable por indice de Face Mesh.
        return result.multi_face_landmarks[0].landmark

    def close(self) -> None:
        try:
            self._face_mesh.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Componente publico
# ---------------------------------------------------------------------------


class PoseEstimator:
    """Estimador de yaw de cabeza (componente publico M1).

    Interfaz publica exacta (SRS-01 §3): start() / read() -> PoseSample / stop().

    Los parametros `frame_source` y `landmark_detector` son extensiones ADITIVAS
    y OPCIONALES del constructor (C-1 / ADR-M1-001 D2): con default None se
    construyen las implementaciones de produccion en start(); inyectables para
    test sin hardware.

    `mirror` (M1-RF-007 / SDD-M1-mirror-addendum) es una extension ADITIVA mas:
    bool con default False. True -> niega exactamente el yaw estimado antes de
    publicarlo (correccion de espejo). M1 NO decide el flag (lo recibe de M6, que
    lo lee de la calibracion); solo aplica la correccion escalar.
    """

    def __init__(
        self,
        camera_index: int = 0,
        target_fps: int = DEFAULT_TARGET_FPS,
        frame_source: Optional[FrameSource] = None,
        landmark_detector: Optional[LandmarkDetector] = None,
        mirror: bool = False,
    ) -> None:
        self._camera_index = camera_index

        # Correccion de espejo (M1-RF-007 / SDD-M1-mirror-addendum §3.1). Se
        # guarda como un signo precomputado aplicado al yaw ya estimado. M1 no
        # acepta None como "auto" (no decide): bool(None) -> False, identidad.
        self._mirror = bool(mirror)
        self._mirror_sign = -1.0 if self._mirror else +1.0

        # Saneamiento de target_fps (M1-RF-005 / SDD §5.6, R-5). El SRS no
        # define el comportamiento ante valores invalidos; politica documentada:
        # target_fps <= 0 (o no numerico) -> usar DEFAULT_TARGET_FPS (15).
        try:
            tf = int(target_fps)
        except (TypeError, ValueError):
            tf = DEFAULT_TARGET_FPS
        if tf <= 0:
            tf = DEFAULT_TARGET_FPS
        self._target_fps = tf
        self._process_period = 1.0 / float(self._target_fps)

        # Seams inyectados (pueden ser None -> se construyen en start()).
        self._injected_frame_source = frame_source
        self._injected_landmark_detector = landmark_detector
        self._frame_source: Optional[FrameSource] = None
        self._landmark_detector: Optional[LandmarkDetector] = None

        # Estado del ultimo sample (capa (e)). Protegido por _lock (D1 / T-4).
        # Estado inicial: invalido y fresco en timestamp (SDD §3.4).
        self._lock = threading.Lock()
        self._last_sample = {
            "yaw_deg": 0.0,
            "ts": time.monotonic(),
            "valid": False,
        }

        # Hilo de captura/procesamiento en background (D1). Propiedad del objeto.
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._started = False

    # -- ciclo de vida -----------------------------------------------------

    def start(self) -> None:
        """Inicializa seams y arranca el hilo productor. Idempotente; no lanza.

        En modo degradado (camara ausente) no lanza excepcion (M1-AC-004): el
        hilo arranca igual y produce valid=False.
        """
        if self._started:
            return
        self._started = True
        self._stop_event.clear()

        # Construir seams de produccion si no se inyectaron. Acotamos cualquier
        # fallo de inicializacion de hardware/MediaPipe a degradado sin crash.
        try:
            if self._injected_frame_source is not None:
                self._frame_source = self._injected_frame_source
            else:
                self._frame_source = CameraFrameSource(self._camera_index)
        except Exception:
            self._frame_source = None

        try:
            if self._injected_landmark_detector is not None:
                self._landmark_detector = self._injected_landmark_detector
            else:
                self._landmark_detector = MediaPipeLandmarkDetector()
        except Exception:
            self._landmark_detector = None

        self._thread = threading.Thread(
            target=self._run_loop,
            name="PoseEstimatorCaptureLoop",
            daemon=True,
        )
        self._thread.start()

    def read(self):
        """Devuelve una instantanea del ultimo PoseSample. No bloquea, sin I/O.

        M1-RF-006 / SDD §3.4: adquiere el lock brevemente, copia y devuelve. No
        espera frame nuevo ni toca la camara.
        """
        with self._lock:
            # Copia defensiva: el llamador no comparte el dict interno.
            return dict(self._last_sample)

    def stop(self) -> None:
        """Detiene el hilo, libera la camara y cierra el detector. Idempotente."""
        if not self._started:
            return
        self._started = False

        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass
        self._thread = None

        # release() de la camara.
        if self._frame_source is not None:
            try:
                self._frame_source.release()
            except Exception:
                pass
            self._frame_source = None

        # close() del detector MediaPipe.
        if self._landmark_detector is not None:
            try:
                self._landmark_detector.close()
            except Exception:
                pass
            self._landmark_detector = None

    # -- lazo de procesamiento (hilo de background, D1) --------------------

    def _run_loop(self) -> None:
        """Lazo del hilo productor: captura -> gate FPS -> deteccion -> yaw.

        Toda excepcion esperada de I/O de camara o MediaPipe se traduce a
        valid=False (SDD §5.5); no escapa al llamador. No se capturan de forma
        global errores de programacion que oculten bugs: el cuerpo critico esta
        acotado y los seams ya degradan internamente.
        """
        last_processed = -math.inf
        # Cadencia de sondeo de la captura. La captura corre a la tasa nativa
        # del dispositivo; el gate temporal (d) decide que frames se procesan.
        poll_period = min(self._process_period, 0.005)

        while not self._stop_event.is_set():
            source = self._frame_source
            if source is None or not source.is_opened():
                # Camara no disponible (M1-RF-001): emitir invalido y esperar.
                self._publish_invalid()
                if self._stop_event.wait(self._process_period):
                    break
                continue

            ok, frame = source.read()

            # Gate temporal de submuestreo (M1-RF-005 / SDD §5.6): procesar solo
            # si transcurrio el periodo desde el ultimo procesamiento.
            now = time.monotonic()
            if now - last_processed < self._process_period:
                # Frame descartado por el gate; breve sondeo y continuar.
                if self._stop_event.wait(poll_period):
                    break
                continue
            last_processed = now

            if not ok or frame is None:
                # Frame inutilizable -> tratar como sin cara (SDD §5.5).
                self._publish_invalid()
                continue

            yaw = self._estimate_yaw(frame)
            if yaw is None:
                # Sin cara / solvePnP fallo / pose degenerada -> valid=False.
                # No se reusa el ultimo yaw valido como fresco (M1-RF-004 / §3.3).
                self._publish_invalid()
            else:
                self._publish(float(yaw), True)

    # -- capa (c): estimacion de yaw (pura, sin I/O) -----------------------

    def _estimate_yaw(self, frame_bgr: np.ndarray) -> Optional[float]:
        """Estima yaw en grados desde un frame BGR. Devuelve None si no es fiable.

        Pasos (SDD §5.3):
          1. Detectar landmarks (capa b). None -> sin cara.
          2. Extraer el subset fijo (D3) en pixeles.
          3. cv2.solvePnP(SOLVEPNP_ITERATIVE) -> rvec.
          4. cv2.Rodrigues(rvec) -> R (3x3).
          5. yaw = atan2(-R[2,0], sqrt(R[0,0]^2 + R[1,0]^2)) en grados.

        Signo del yaw (SRS-01 §3.2): 0 = frente; negativo = giro a la izquierda
        del usuario; positivo = giro a la derecha del usuario. Con el modelo 3D
        de FACE_MODEL_3D (+X a la derecha de la imagen, +Y abajo, +Z hacia la
        camara) y la matriz de camara aproximada (§5.4), la formula anterior
        produce directamente ese signo: una cara frontal simetrica da yaw ~= 0.
        """
        detector = self._landmark_detector
        if detector is None or frame_bgr is None:
            return None

        # Capa (b): deteccion de landmarks.
        try:
            landmarks = detector.detect(frame_bgr)
        except Exception:
            return None
        if landmarks is None:
            return None

        h, w = frame_bgr.shape[0], frame_bgr.shape[1]
        if not w or not h:
            return None

        # Extraer el subset fijo (D3) en coordenadas de pixel, en el mismo orden
        # que FACE_MODEL_3D.
        try:
            image_points = np.empty((len(LANDMARK_INDICES), 2), dtype=np.float64)
            for i, idx in enumerate(LANDMARK_INDICES):
                lm = landmarks[idx]
                image_points[i, 0] = float(lm.x) * w
                image_points[i, 1] = float(lm.y) * h
        except (IndexError, KeyError, AttributeError, TypeError, ValueError):
            # Landmarks incompletos o con formato inesperado -> no fiable.
            return None

        # Matriz de camara aproximada por frame (SDD §5.4): focal = ancho,
        # centro optico = (ancho/2, alto/2), sin distorsion.
        focal = float(w)
        camera_matrix = np.array(
            [
                [focal, 0.0, w / 2.0],
                [0.0, focal, h / 2.0],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        dist_coeffs = np.zeros((4, 1), dtype=np.float64)

        try:
            ok, rvec, _tvec = cv2.solvePnP(
                FACE_MODEL_3D,
                image_points,
                camera_matrix,
                dist_coeffs,
                flags=cv2.SOLVEPNP_ITERATIVE,
            )
        except cv2.error:
            return None
        except Exception:
            return None

        if not ok or rvec is None:
            return None

        try:
            rmat, _ = cv2.Rodrigues(rvec)
        except cv2.error:
            return None

        # Extraccion del yaw (rotacion alrededor del eje vertical Y).
        #   yaw = atan2(-R[2,0], sqrt(R[0,0]^2 + R[1,0]^2))
        r00 = float(rmat[0, 0])
        r10 = float(rmat[1, 0])
        r20 = float(rmat[2, 0])
        yaw_rad = math.atan2(-r20, math.sqrt(r00 * r00 + r10 * r10))
        yaw_deg = math.degrees(yaw_rad)

        if math.isnan(yaw_deg) or math.isinf(yaw_deg):
            return None

        # Correccion de espejo (M1-RF-007 / SDD-M1-mirror-addendum §3.2): se aplica
        # SOLO a un yaw valido y finito (despues de las guardas anti-NaN/inf, antes
        # de devolverlo). mirror=False -> _mirror_sign=+1.0 -> identidad exacta.
        yaw_deg = yaw_deg * self._mirror_sign

        # No se recorta al rango util [-60, +60] (SDD §3.2 / R-3): se devuelve el
        # yaw crudo; el rango util queda documentado para el consumidor M4.
        return yaw_deg

    # -- capa (e): publicacion del ultimo sample ---------------------------

    def _publish(self, yaw_deg: float, valid: bool) -> None:
        """Actualiza _last_sample bajo lock corto. ts via time.monotonic().

        Garantiza el contrato de tipos de PoseSample (M1-AC-003):
          - yaw_deg: float nativo (0.0 si invalido; nunca None/NaN).
          - ts: float (time.monotonic()).
          - valid: bool nativo de Python (no numpy.bool_).
        """
        sample = {
            "yaw_deg": float(yaw_deg),
            "ts": time.monotonic(),
            "valid": bool(valid),
        }
        with self._lock:
            self._last_sample = sample

    def _publish_invalid(self) -> None:
        """Publica un sample invalido fresco (valid=False, yaw_deg=0.0).

        M1-RF-004 / §3.3: no se congela un yaw viejo como fresco; la frescura la
        indica `valid`. ts se actualiza igualmente para deteccion de staleness.
        """
        self._publish(0.0, False)
