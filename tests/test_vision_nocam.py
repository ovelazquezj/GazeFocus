"""M1-AC-004 — Modo degradado sin camara: start()/stop() no lanzan.

Se inyecta un FrameSource con is_opened() -> False (camara ausente). Se
verifica que:
  - start() no lanza excepcion sin camara (M1-AC-004),
  - read() devuelve valid=False (modo degradado, SDD §5.5),
  - stop() no lanza,
  - start()/stop() son idempotentes (llamar dos veces no lanza).
"""

from __future__ import annotations

from vision.pose_estimator import PoseEstimator

from conftest import ClosedFrameSource, poll_until


def test_nocam_start_stop_no_raise_and_invalid():
    estimator = PoseEstimator(frame_source=ClosedFrameSource())

    # start() no debe lanzar sin camara.
    estimator.start()
    try:
        # read() siempre seguro y en modo degradado da valid=False.
        sample = poll_until(lambda s: s["valid"] is False, estimator, timeout=1.0)
        assert sample["valid"] is False, f"esperaba valid=False, fue: {sample}"
    finally:
        # stop() no debe lanzar.
        estimator.stop()


def test_nocam_start_stop_idempotent():
    estimator = PoseEstimator(frame_source=ClosedFrameSource())

    # start() dos veces: idempotente, no lanza.
    estimator.start()
    estimator.start()

    # read() antes de cualquier dato fresco siempre es seguro.
    sample = estimator.read()
    assert sample["valid"] is False

    # stop() dos veces: idempotente, no lanza.
    estimator.stop()
    estimator.stop()


def test_nocam_stop_without_start_no_raise():
    # stop() sin haber arrancado nunca: no debe lanzar.
    estimator = PoseEstimator(frame_source=ClosedFrameSource())
    estimator.stop()

    # read() sigue seguro y degradado.
    assert estimator.read()["valid"] is False
