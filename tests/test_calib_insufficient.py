"""M3-AC-003 — Muestras insuficientes (<K validas) -> error explicito, sin archivo.

Criterio (SRS-03 §6): el fake entrega menos de K muestras validas por monitor ->
run_calibration aborta con error explicito (CalibrationError, G-1) y NO escribe
el archivo (SDD-M3 §5.1/§5.6).

Para terminar rapido y de forma determinista (sin depender del reloj) se usan
samples_per_monitor pequeno (5) y max_reads_per_monitor pequeno (10): el fake
emite siempre valid=False, asi que tras agotar el tope de lecturas hay 0 validas
< K y M3 aborta.
"""

from __future__ import annotations

import pytest

from calibration.calibrate import CalibrationError, run_calibration


class FakePoseEstimatorAllInvalid:
    """Mock de M1 que SIEMPRE emite valid=False: ningun yaw se acumula, por lo
    que nunca se alcanzan K muestras validas (SDD-M3 §4.1, caso insuficientes)."""

    def __init__(self) -> None:
        self._ts = 0.0

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def set_active_monitor(self, order: int) -> None:
        return None

    def read(self) -> dict:
        self._ts += 1.0
        # valid=False siempre -> M3 descarta todas; 0 validas < K.
        return {"yaw_deg": 0.0, "ts": self._ts, "valid": False}


def test_calib_insufficient_aborts_and_no_file(tmp_path):
    fake = FakePoseEstimatorAllInvalid()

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
            samples_per_monitor=5,        # K pequeno
            dead_band=4.0,
            max_reads_per_monitor=10,     # tope pequeno -> termina rapido
        )

    # No se escribe el archivo cuando faltan muestras validas.
    assert not config_path.exists(), (
        f"El archivo de calibracion NO debia crearse ante muestras insuficientes, "
        f"pero existe: {config_path}"
    )
