"""M3-AC-005 — N=1 (un monitor): sin boundaries, mapa valido.

Criterio (SRS-03 §6): con N=1, anchors tiene 1 elemento y boundaries es la lista
vacia [] (clave presente). El mapa es valido (round-trip opcional para confirmar
el esquema). Headless via seams inyectados (SDD-M3 §4.2/§5.4).
"""

from __future__ import annotations

from datetime import datetime

import pytest

from calibration.calibrate import load_calibration, run_calibration


class FakePoseEstimator:
    """Mock de M1: yaw fijo para el unico monitor; todas validas."""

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


def test_calib_single_monitor_no_boundaries(tmp_path):
    yaw_by_order = {0: 3.7}
    fake = FakePoseEstimator(yaw_by_order)

    def get_monitors_fn():
        return [
            {"id": 1, "rect": (0, 0, 1920, 1080), "is_primary": True, "order": 0},
        ]

    def prompt(order, monitor):
        fake.set_active_monitor(order)

    config_path = tmp_path / "calibration.json"

    result = run_calibration(
        pose_estimator=fake,
        get_monitors_fn=get_monitors_fn,
        prompt=prompt,
        config_path=config_path,
        samples_per_monitor=30,
        dead_band=4.0,
    )

    # anchors: exactamente 1 elemento, con el yaw_mean del unico monitor.
    # yaw_mean via pytest.approx: la media NumPy de 30 muestras de 3.7 da
    # 3.700000000000001 (error de coma flotante IEEE-754; el modulo NO redondea
    # por diseno, SDD-M3 §5.7). Lo ESTRUCTURAL (1 ancla, order=0) es exacto.
    assert len(result["anchors"]) == 1
    assert result["anchors"][0]["order"] == 0
    assert result["anchors"][0]["yaw_mean"] == pytest.approx(3.7)

    # boundaries: lista VACIA, pero la clave esta presente (N=1 -> 0 fronteras).
    assert "boundaries" in result
    assert result["boundaries"] == []

    # Round-trip (opcional): el mapa N=1 se persiste y se recupera con esquema
    # valido, confirmando boundaries==[] tras la carga.
    loaded = load_calibration(config_path=config_path)
    assert len(loaded["anchors"]) == 1
    assert loaded["anchors"][0]["order"] == 0
    assert loaded["anchors"][0]["yaw_mean"] == pytest.approx(3.7)
    assert loaded["boundaries"] == []
    assert datetime.fromisoformat(loaded["created_at"]) is not None
