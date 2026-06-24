"""M1-AC-002 — Frame sin cara -> read() devuelve valid=False.

Determinista: StaticFrameSource(frame negro) + StubLandmarkDetector que
devuelve None (sin cara). Tras start() + polling breve, read()["valid"] debe
ser False (M1-RF-004 / SDD §5.5).
"""

from __future__ import annotations

import numpy as np

from vision.pose_estimator import PoseEstimator

from conftest import StaticFrameSource, StubLandmarkDetector, poll_until


H, W = 480, 640


def test_noface_invalid():
    frame = np.zeros((H, W, 3), dtype=np.uint8)

    estimator = PoseEstimator(
        frame_source=StaticFrameSource(frame),
        landmark_detector=StubLandmarkDetector(landmarks=None),  # sin cara
    )
    estimator.start()
    try:
        # El estado inicial ya es valid=False; aun asi damos margen al hilo para
        # procesar al menos un frame y confirmar que sigue invalido (no congela
        # un yaw viejo como fresco).
        sample = poll_until(
            lambda s: s["valid"] is False, estimator, timeout=1.0
        )
    finally:
        estimator.stop()

    assert sample["valid"] is False, f"esperaba valid=False, fue: {sample}"
