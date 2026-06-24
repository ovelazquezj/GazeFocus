"""M3-AC-002 — No-monotonicidad: yaw del monitor derecho < izquierdo -> aborta.

Criterio (SRS-03 §6): yaw del monitor derecho menor que el izquierdo ->
run_calibration aborta con error (CalibrationError, G-8). Se verifica ademas que
el archivo en config_path (tmp) NO se creo (politica "no escribir ante fallo",
SDD-M3 §5.6).
"""

from __future__ import annotations

import pytest

from calibration.calibrate import CalibrationError, run_calibration


class FakePoseEstimator:
    """Mock de M1: yaw fijo por monitor; todas validas. El monitor activo lo
    fija el prompt headless via set_active_monitor (SDD-M3 §4.1/§4.3)."""

    def __init__(self, yaw_by_order: dict[int, float]) -> None:
        self._yaw_by_order = yaw_by_order
        self._active_order: int | None = None
        self._ts = 0.0

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def set_active_monitor(self, order: int) -> None:
        self._active_order = order

    def read(self) -> dict:
        self._ts += 1.0
        return {
            "yaw_deg": self._yaw_by_order[self._active_order],
            "ts": self._ts,
            "valid": True,
        }


def test_calib_nonmonotonic_aborts_and_no_file(tmp_path):
    # Monitor derecho (order=1) con yaw MENOR que el izquierdo (order=0): viola
    # la monotonicidad estricta (yaw_mean debe crecer con order).
    yaw_by_order = {0: 20.0, 1: -25.0}
    fake = FakePoseEstimator(yaw_by_order)

    def get_monitors_fn():
        return [
            {"id": 1, "rect": (0, 0, 1920, 1080), "is_primary": True, "order": 0},
            {"id": 2, "rect": (1920, 0, 3840, 1080), "is_primary": False, "order": 1},
        ]

    def prompt(order, monitor):
        fake.set_active_monitor(order)

    config_path = tmp_path / "calibration.json"

    with pytest.raises(CalibrationError):
        run_calibration(
            pose_estimator=fake,
            get_monitors_fn=get_monitors_fn,
            prompt=prompt,
            config_path=config_path,
            samples_per_monitor=30,
            dead_band=4.0,
        )

    # El archivo NO debe haberse creado (abort antes de la capa de persistencia).
    assert not config_path.exists(), (
        f"El archivo de calibracion NO debia crearse ante no-monotonicidad, "
        f"pero existe: {config_path}"
    )
