"""M1-AC-001 — Cara frontal -> yaw_deg in [-10, +10].

Metodo determinista (sanciona SDD §4.3): se construyen landmarks frontales
EXACTOS proyectando el MISMO modelo 3D del modulo (FACE_MODEL_3D) con rotacion
identidad y una traslacion puramente frontal t = [0, 0, d], usando la MISMA
matriz de camara que reconstruye el modulo (focal = W, centro = (W/2, H/2),
dist = 0). Los puntos pixel se normalizan (x/W, y/H) y se montan en un
StubLandmarkDetector indexado por LANDMARK_INDICES.

Asi NO se asserta sobre el stub: se ejercita de verdad el pipeline
solvePnP -> Rodrigues -> yaw del modulo, que para una pose frontal simetrica
debe dar yaw ~= 0 (dentro de [-10, +10]).
"""

from __future__ import annotations

import numpy as np
import cv2

from vision.pose_estimator import (
    PoseEstimator,
    FACE_MODEL_3D,
    LANDMARK_INDICES,
)

from conftest import StaticFrameSource, StubLandmarkDetector, _Landmark, poll_until


H, W = 480, 640


def _build_frontal_landmarks():
    """Proyecta FACE_MODEL_3D frontalmente y devuelve {idx: _Landmark} normalizado."""
    # Misma matriz de camara que el modulo (SDD §5.4): focal = ancho, centro
    # optico = (W/2, H/2), sin distorsion.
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

    # Pose frontal exacta: rotacion identidad (rvec = 0), traslacion frontal.
    rvec = np.zeros((3, 1), dtype=np.float64)
    tvec = np.array([[0.0], [0.0], [1000.0]], dtype=np.float64)

    image_points, _ = cv2.projectPoints(
        FACE_MODEL_3D, rvec, tvec, camera_matrix, dist_coeffs
    )
    image_points = image_points.reshape(-1, 2)

    # Montar en dict {idx: _Landmark} con coords normalizadas a [0, 1].
    landmarks = {}
    for i, idx in enumerate(LANDMARK_INDICES):
        px, py = image_points[i]
        landmarks[idx] = _Landmark(px / W, py / H)
    return landmarks


def test_frontal_yaw_in_range():
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    landmarks = _build_frontal_landmarks()

    estimator = PoseEstimator(
        frame_source=StaticFrameSource(frame),
        landmark_detector=StubLandmarkDetector(landmarks),
    )
    estimator.start()
    try:
        sample = poll_until(lambda s: s["valid"], estimator, timeout=2.0)
    finally:
        estimator.stop()

    assert sample["valid"] is True, f"no llego sample valido: {sample}"
    yaw = sample["yaw_deg"]
    assert -10.0 <= yaw <= 10.0, f"yaw fuera de [-10, +10]: {yaw}"
