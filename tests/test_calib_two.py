"""M3-AC-001 — Dos monitores: anchors y boundary (punto medio) correctos.

Criterio (SRS-03 §6): test con PoseEstimator mock que emite secuencias de yaw
fijas por monitor (2 monitores) -> anchors y boundary calculados correctamente;
frontera = punto medio.

Headless y determinista (SDD-M3 §4): se inyectan TODOS los seams via parametros
de run_calibration (pose_estimator=fake, get_monitors_fn=lambda, prompt=callback,
config_path=tmp_path). NO se toca config/calibration.json real, NO hay webcam, NO
hay multi-monitor fisico.
"""

from __future__ import annotations

from calibration.calibrate import run_calibration


class FakePoseEstimator:
    """Mock de M1 (seam §4.1). read() emite el yaw del monitor ACTIVO.

    El monitor activo lo fija ``set_active_monitor(order)``, invocado por el
    prompt headless ANTES de recolectar cada monitor (SDD-M3 §4.3, T-1). El yaw
    por monitor es fijo; todas las muestras son ``valid=True`` (caso ideal: con
    σ=0 el filtro ±2σ no descarta nada y yaw_mean == el yaw fijo, SDD-M3 §5.2).
    """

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


def test_calib_two_anchors_and_midpoint_boundary(tmp_path):
    # Valores del ejemplo del SRS-03 §3: order=0 -> -25.0, order=1 -> +20.0.
    yaw_by_order = {0: -25.0, 1: 20.0}
    fake = FakePoseEstimator(yaw_by_order)

    def get_monitors_fn():
        return [
            {"id": 1, "rect": (0, 0, 1920, 1080), "is_primary": True, "order": 0},
            {"id": 2, "rect": (1920, 0, 3840, 1080), "is_primary": False, "order": 1},
        ]

    # prompt coordinador headless: notifica al fake que empiece a emitir el yaw
    # del monitor que M3 va a recolectar (no bloquea, no usa input()).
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

    # anchors: yaw_mean fijo por monitor.
    assert result["anchors"] == [
        {"order": 0, "yaw_mean": -25.0},
        {"order": 1, "yaw_mean": 20.0},
    ], f"anchors inesperados: {result['anchors']}"

    # boundary: punto medio (-25.0 + 20.0) / 2 == -2.5, dead_band 4.0.
    assert result["boundaries"] == [
        {"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}
    ], f"boundaries inesperados: {result['boundaries']}"

    # Verificacion explicita: la frontera es el punto medio de las dos anclas.
    midpoint = (yaw_by_order[0] + yaw_by_order[1]) / 2.0
    assert result["boundaries"][0]["yaw"] == midpoint == -2.5
