"""M1-AC-003 — Contrato de tipos de PoseSample.

read() devuelve un dict con EXACTAMENTE las claves {"yaw_deg", "ts", "valid"}
y tipos NATIVOS: yaw_deg float, ts float, valid bool de Python (no numpy.bool_).
Se verifica en estado invalido (sin cara) y en estado valido (cara frontal).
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
_EXPECTED_KEYS = {"yaw_deg", "ts", "valid"}


def _assert_contract(sample):
    # Claves EXACTAS: ni mas ni menos.
    assert set(sample.keys()) == _EXPECTED_KEYS, (
        f"claves inesperadas: {set(sample.keys())} != {_EXPECTED_KEYS}"
    )
    # yaw_deg: float nativo (no None, no numpy.float64).
    assert type(sample["yaw_deg"]) is float, (
        f"yaw_deg no es float nativo: {type(sample['yaw_deg'])}"
    )
    # ts: float nativo.
    assert type(sample["ts"]) is float, (
        f"ts no es float nativo: {type(sample['ts'])}"
    )
    # valid: bool NATIVO (type() is bool excluye int y numpy.bool_).
    assert type(sample["valid"]) is bool, (
        f"valid no es bool nativo: {type(sample['valid'])}"
    )


def _build_frontal_landmarks():
    focal = float(W)
    camera_matrix = np.array(
        [[focal, 0.0, W / 2.0], [0.0, focal, H / 2.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    dist_coeffs = np.zeros((4, 1), dtype=np.float64)
    rvec = np.zeros((3, 1), dtype=np.float64)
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


def test_contract_invalid_state():
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    estimator = PoseEstimator(
        frame_source=StaticFrameSource(frame),
        landmark_detector=StubLandmarkDetector(landmarks=None),
    )
    estimator.start()
    try:
        sample = poll_until(lambda s: s["valid"] is False, estimator, timeout=1.0)
    finally:
        estimator.stop()
    _assert_contract(sample)
    assert sample["valid"] is False


def test_contract_valid_state():
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    estimator = PoseEstimator(
        frame_source=StaticFrameSource(frame),
        landmark_detector=StubLandmarkDetector(_build_frontal_landmarks()),
    )
    estimator.start()
    try:
        sample = poll_until(lambda s: s["valid"], estimator, timeout=2.0)
    finally:
        estimator.stop()
    _assert_contract(sample)
    assert sample["valid"] is True
