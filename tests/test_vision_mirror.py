"""M1-AC-005 — Negacion exacta de espejo en PoseEstimator (M1-RF-007).

Criterio (SRS-01 §6): con un landmark_detector/frame inyectado que produzca un
yaw NO nulo conocido, dos estimadores con el MISMO input cumplen
``PoseEstimator(mirror=True).yaw == -PoseEstimator(mirror=False).yaw`` (igualdad
EXACTA de floats); el default ``mirror=False`` preserva el valor.

Metodo determinista (sanciona SDD-M1-mirror-addendum §4): se construyen landmarks
GIRADOS proyectando el MISMO modelo 3D del modulo (FACE_MODEL_3D) con una rotacion
de YAW conocida (sobre el eje Y) y una traslacion frontal, usando la MISMA matriz
de camara que reconstruye el modulo. Esto produce un yaw recuperado NO nulo y
ejercita de verdad el pipeline real de la capa (c) (solvePnP -> Rodrigues -> yaw);
NO se asserta sobre el stub. La unica diferencia entre los dos estimadores es el
signo final (mirror), de modo que el espejo debe ser la negacion EXACTA bit a bit.
"""

from __future__ import annotations

import math

import numpy as np
import cv2

from vision.pose_estimator import (
    PoseEstimator,
    FACE_MODEL_3D,
    LANDMARK_INDICES,
)

from conftest import StaticFrameSource, StubLandmarkDetector, _Landmark, poll_until


H, W = 480, 640


def _build_yawed_landmarks(yaw_deg: float):
    """Proyecta FACE_MODEL_3D con una rotacion de yaw conocida (eje Y).

    Devuelve {idx: _Landmark} con coords normalizadas a [0, 1]. Una rotacion sobre
    el eje vertical produce una cara girada -> yaw recuperado NO nulo, garantizando
    que el signo importa (no se cae en el caso degenerado yaw == 0.0).
    """
    focal = float(W)
    camera_matrix = np.array(
        [
            [focal, 0.0, W / 2.0],
            [0.0, focal, H / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    dist_coeffs = np.zeros((4, 1), dtype=np.float64)

    # rvec = rotacion sobre el eje Y (yaw) por yaw_deg; traslacion frontal lejana.
    rvec = np.array([[0.0], [math.radians(yaw_deg)], [0.0]], dtype=np.float64)
    tvec = np.array([[0.0], [0.0], [1000.0]], dtype=np.float64)

    image_points, _ = cv2.projectPoints(
        FACE_MODEL_3D, rvec, tvec, camera_matrix, dist_coeffs
    )
    image_points = image_points.reshape(-1, 2)

    landmarks = {}
    for i, idx in enumerate(LANDMARK_INDICES):
        px, py = image_points[i]
        landmarks[idx] = _Landmark(px / W, py / H)
    return landmarks


def _read_yaw(mirror_kwargs: dict, landmarks: dict) -> float:
    """Construye un PoseEstimator con los seams inyectados y devuelve el yaw valido."""
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    estimator = PoseEstimator(
        frame_source=StaticFrameSource(frame),
        landmark_detector=StubLandmarkDetector(landmarks),
        **mirror_kwargs,
    )
    estimator.start()
    try:
        sample = poll_until(lambda s: s["valid"], estimator, timeout=2.0)
    finally:
        estimator.stop()
    assert sample["valid"] is True, f"no llego sample valido: {sample}"
    return sample["yaw_deg"]


def test_mirror_negates_yaw_exactly():
    """mirror=True -> yaw == -yaw(mirror=False), igualdad EXACTA de floats."""
    landmarks = _build_yawed_landmarks(25.0)

    yaw_normal = _read_yaw({"mirror": False}, landmarks)
    yaw_mirror = _read_yaw({"mirror": True}, landmarks)

    # Sanity: el yaw recuperado es NO nulo (no estamos en el caso degenerado 0.0
    # donde el signo seria inocuo). Asi el test ejerce realmente la negacion.
    assert abs(yaw_normal) > 1.0, (
        f"el setup debe producir un yaw no nulo conocido; yaw_normal={yaw_normal}"
    )

    # Negacion EXACTA (la unica diferencia entre ambos estimadores es _mirror_sign,
    # un *-1.0 sobre el MISMO yaw crudo: IEEE-754 niega exacto, sin epsilon).
    assert yaw_mirror == -yaw_normal, (
        f"mirror debe ser negacion exacta: {yaw_mirror} != {-yaw_normal}"
    )


def test_default_mirror_preserves_value():
    """El default (sin pasar mirror) es identico a mirror=False explicito."""
    landmarks = _build_yawed_landmarks(25.0)

    yaw_default = _read_yaw({}, landmarks)              # default mirror=False
    yaw_explicit_false = _read_yaw({"mirror": False}, landmarks)

    # El default preserva el valor (identidad sobre el yaw): igualdad EXACTA.
    assert yaw_default == yaw_explicit_false, (
        f"el default debe preservar el yaw: {yaw_default} != {yaw_explicit_false}"
    )
    # Y es exactamente el opuesto de mirror=True.
    yaw_mirror = _read_yaw({"mirror": True}, landmarks)
    assert yaw_mirror == -yaw_default
