"""M3-AC-002 (REDEFINIDO) — Patron genuinamente no-monotono -> aborta sin escribir.

Criterio (SRS-03 §6, enmienda v1.1 / SDD-M3-mirror-addendum §5.1): el caso historico
de "derecho < izquierdo" con N=2 (estrictamente DECRECIENTE) ya NO aborta: se detecta
como webcam espejada (mirror=true) y se cubre en M3-AC-006. Aqui M3-AC-002 cubre un
patron GENUINAMENTE no-monotono (N>=3, ni estrictamente creciente ni estrictamente
decreciente) y el caso de EMPATE, que SIGUEN abortando con ``CalibrationError`` y NO
escriben el archivo (politica "no escribir ante fallo", SDD-M3 §5.6; empate = frontera
ambigua = fallo, G-8).

Headless via seams inyectados; config_path=tmp (no se toca el config real).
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


def _monitors(n: int):
    return [
        {
            "id": i + 1,
            "rect": (1920 * i, 0, 1920 * (i + 1), 1080),
            "is_primary": i == 0,
            "order": i,
        }
        for i in range(n)
    ]


def _run(yaw_by_order, n, config_path):
    fake = FakePoseEstimator(yaw_by_order)

    def prompt(order, monitor):
        fake.set_active_monitor(order)

    return run_calibration(
        pose_estimator=fake,
        get_monitors_fn=lambda: _monitors(n),
        prompt=prompt,
        config_path=config_path,
        samples_per_monitor=30,
        dead_band=4.0,
    )


def test_calib_genuinely_nonmonotonic_n3_aborts_and_no_file(tmp_path):
    # N=3 que SUBE y luego BAJA: -20 -> 10 (sube), 10 -> 0 (baja). Ni estrictamente
    # creciente (cae el 2o par) ni estrictamente decreciente (cae el 1er par):
    # setup fisico/camara inconsistente -> aborta (NO es espejo).
    yaw_by_order = {0: -20.0, 1: 10.0, 2: 0.0}
    config_path = tmp_path / "calibration.json"

    with pytest.raises(CalibrationError):
        _run(yaw_by_order, 3, config_path)

    assert not config_path.exists(), (
        f"el archivo NO debia crearse ante un patron no-monotono; existe: {config_path}"
    )


def test_calib_tie_aborts_and_no_file(tmp_path):
    # Empate (y[0] == y[1]): falla AMBAS monotonias estrictas -> frontera ambigua ->
    # aborta (G-8), sin escribir archivo.
    yaw_by_order = {0: 5.0, 1: 5.0}
    config_path = tmp_path / "calibration.json"

    with pytest.raises(CalibrationError):
        _run(yaw_by_order, 2, config_path)

    assert not config_path.exists(), (
        f"el archivo NO debia crearse ante un empate; existe: {config_path}"
    )
