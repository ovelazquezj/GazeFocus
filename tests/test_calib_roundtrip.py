"""M3-AC-004 — Round-trip: run_calibration escribe JSON y load_calibration lo recupera.

Criterio (SRS-03 §6): run_calibration (con mocks) escribe JSON y load_calibration
lo recupera con esquema valido. Se comparan anchors y boundaries por igualdad
estructural; created_at se valida como ISO-8601 PARSEABLE
(datetime.fromisoformat) pero NO por su valor exacto (no determinista, SDD-M3
§5.7). Se confirma que load devuelve el mismo dict estructural.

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


def test_calib_roundtrip_write_then_load(tmp_path):
    yaw_by_order = {0: -25.0, 1: 20.0}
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

    # El JSON se escribio en la ruta temporal.
    assert config_path.exists(), "run_calibration debio escribir el JSON en tmp"

    loaded = load_calibration(config_path=config_path)

    # Esquema valido: claves presentes con los tipos correctos. El esquema v1.1
    # (ADR-M3-002) incluye 'mirror' (bool nativo, false para camara normal).
    assert set(loaded.keys()) == {"created_at", "mirror", "anchors", "boundaries"}
    assert isinstance(loaded["created_at"], str)
    assert isinstance(loaded["mirror"], bool)
    assert loaded["mirror"] is False, "camara normal (creciente) -> mirror False"
    assert isinstance(loaded["anchors"], list)
    assert isinstance(loaded["boundaries"], list)

    # created_at: ISO-8601 PARSEABLE (no se compara su valor exacto).
    parsed = datetime.fromisoformat(loaded["created_at"])
    assert parsed is not None

    # Igualdad estructural de anchors y boundaries entre lo escrito y lo cargado.
    assert loaded["anchors"] == written["anchors"]
    assert loaded["boundaries"] == written["boundaries"]

    # Valores concretos esperados (mismo ejemplo del SRS).
    assert loaded["anchors"] == [
        {"order": 0, "yaw_mean": -25.0},
        {"order": 1, "yaw_mean": 20.0},
    ]
    assert loaded["boundaries"] == [
        {"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}
    ]

    # load devuelve el MISMO dict estructural salvo created_at (no determinista).
    assert {k: v for k, v in loaded.items() if k != "created_at"} == {
        k: v for k, v in written.items() if k != "created_at"
    }

    # 'between' es list (no tuple) tras el round-trip por JSON (§3.2).
    assert isinstance(loaded["boundaries"][0]["between"], list)
