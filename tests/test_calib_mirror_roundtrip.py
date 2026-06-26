"""M3-AC-007 — Round-trip con espejo: load_calibration recupera mirror=true.

Criterio (SRS-03 §6): tras un run con espejo (yaw_mean crudos estrictamente
decrecientes -> mirror=true, anclas negadas), ``load_calibration()`` recupera
``"mirror": true``, esquema valido y ``anchors`` estrictamente CRECIENTES; las
``boundaries`` son los puntos medios de las anclas normalizadas.

config_path = tmp_path (misma ruta para run y load): no se toca el config real.
"""

from __future__ import annotations

from datetime import datetime

from calibration.calibrate import load_calibration, run_calibration


class FakePoseEstimator:
    """Mock de M1: yaw fijo por monitor; todas validas. Monitor activo fijado por
    el prompt headless (SDD-M3 §4.1/§4.3)."""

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


def test_calib_mirror_roundtrip_write_then_load(tmp_path):
    # yaw crudos estrictamente DECRECIENTES (espejo). Valores exactos en IEEE-754.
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

    written = run_calibration(
        pose_estimator=fake,
        get_monitors_fn=get_monitors_fn,
        prompt=prompt,
        config_path=config_path,
        samples_per_monitor=30,
        dead_band=4.0,
    )

    assert config_path.exists(), "run_calibration con espejo debio escribir el JSON"
    assert written["mirror"] is True

    loaded = load_calibration(config_path=config_path)

    # Esquema valido con la clave 'mirror' presente.
    assert set(loaded.keys()) == {"created_at", "mirror", "anchors", "boundaries"}
    assert isinstance(loaded["created_at"], str)
    assert isinstance(loaded["mirror"], bool)
    assert isinstance(loaded["anchors"], list)
    assert isinstance(loaded["boundaries"], list)

    # mirror=true recuperado.
    assert loaded["mirror"] is True

    # created_at parseable (no se compara su valor exacto).
    assert datetime.fromisoformat(loaded["created_at"]) is not None

    # anchors negadas -> estrictamente CRECIENTES ({0:-20, 1:25}).
    assert loaded["anchors"] == [
        {"order": 0, "yaw_mean": -20.0},
        {"order": 1, "yaw_mean": 25.0},
    ]
    yaws = [a["yaw_mean"] for a in loaded["anchors"]]
    assert all(yaws[i] < yaws[i + 1] for i in range(len(yaws) - 1)), (
        f"anclas persistidas deben ser estrictamente crecientes: {yaws}"
    )

    # boundaries = punto medio de las anclas normalizadas: (-20+25)/2 = 2.5.
    assert loaded["boundaries"] == [
        {"between": [0, 1], "yaw": 2.5, "dead_band": 4.0}
    ]

    # load devuelve el MISMO dict estructural salvo created_at (no determinista).
    assert {k: v for k, v in loaded.items() if k != "created_at"} == {
        k: v for k, v in written.items() if k != "created_at"
    }
