"""Stubs deterministas y helpers de polling para los tests de M1 (vision).

Reglas (encargo del tester M1): tests SIN webcam, SIN MediaPipe real, SIN
depender de la deteccion sobre imagenes sinteticas. Todo via los seams
inyectables del constructor de PoseEstimator (frame_source=, landmark_detector=).

Estos stubs se definen aqui (no se toca src/). El estimador corre en un hilo de
background: tras start() se hace POLLING de read() hasta que llegue un sample con
el estado esperado o hasta un deadline corto.
"""

from __future__ import annotations

import time
from typing import Optional

import numpy as np

from vision.pose_estimator import LANDMARK_INDICES


# ---------------------------------------------------------------------------
# Stubs de FrameSource (seam de webcam)
# ---------------------------------------------------------------------------


class StaticFrameSource:
    """FrameSource de test: siempre abierta, devuelve el mismo frame.

    Contrato estilo cv2.VideoCapture (SDD §4.1):
        is_opened() -> True
        read() -> (True, frame)
        release() -> None
    """

    def __init__(self, frame: np.ndarray) -> None:
        self._frame = frame

    def is_opened(self) -> bool:
        return True

    def read(self):
        return True, self._frame

    def release(self) -> None:
        return None


class ClosedFrameSource:
    """FrameSource de test en modo degradado: camara ausente / no abre.

    is_opened() -> False, read() -> (False, None). Habilita el caso "sin
    camara" (M1-RF-001 / M1-AC-004) de forma determinista.
    """

    def is_opened(self) -> bool:
        return False

    def read(self):
        return False, None

    def release(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Stub de LandmarkDetector (seam de MediaPipe)
# ---------------------------------------------------------------------------


class _Landmark:
    """Punto de landmark con atributos .x / .y normalizados a [0, 1].

    Mismo formato que un landmark de mediapipe Face Mesh (el modulo accede a
    ``landmarks[idx].x`` / ``.y``).
    """

    __slots__ = ("x", "y")

    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y


class StubLandmarkDetector:
    """LandmarkDetector de test determinista.

    Contrato (SDD §4.2):
        detect(frame) -> landmarks | None   # None = sin cara
        close() -> None

    ``landmarks`` es un dict {idx: _Landmark} con una entrada por cada idx de
    LANDMARK_INDICES, indexable por indice de Face Mesh (el modulo hace
    ``landmarks[idx].x`` / ``.y``). Si se construye con ``landmarks=None``,
    ``detect`` devuelve None (caso "sin cara").
    """

    def __init__(self, landmarks: Optional[dict] = None) -> None:
        self._landmarks = landmarks

    def detect(self, frame_bgr):
        return self._landmarks

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Helper de polling (el estimador produce en un hilo de background)
# ---------------------------------------------------------------------------


def poll_until(predicate, estimator, timeout: float = 2.0, interval: float = 0.01):
    """Hace polling de estimator.read() hasta que predicate(sample) sea True.

    Devuelve el ultimo sample leido (cumpla o no el predicado al expirar el
    deadline). NO asume que el primer read() ya tiene dato fresco.
    """
    deadline = time.monotonic() + timeout
    sample = estimator.read()
    while time.monotonic() < deadline:
        sample = estimator.read()
        if predicate(sample):
            return sample
        time.sleep(interval)
    return sample
