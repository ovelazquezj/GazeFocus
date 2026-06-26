"""M3-AC-006 — Auto-deteccion de webcam espejada (M3-RF-007 / M3-RF-004 rama b).

Criterio (SRS-03 §6): con un PoseEstimator mock que emite ``yaw_mean`` crudos
estrictamente DECRECIENTES por monitor (N>=2), ``run_calibration`` NO aborta; el
mapa persistido tiene ``"mirror": true`` y ``anchors`` estrictamente CRECIENTES
(negadas, mapeo order preservado), y las ``boundaries`` son los puntos medios de
las anclas NORMALIZADAS.

Headless y determinista (SDD-M3 §4): TODOS los seams se inyectan via parametros de
run_calibration (pose_estimator=fake, get_monitors_fn=lambda, prompt=callback,
config_path=tmp_path). NO se toca config/calibration.json real.
"""

from __future__ import annotations

import json

from calibration.calibrate import load_calibration, run_calibration


class FakePoseEstimator:
    """Mock de M1 (seam §4.1). read() emite el yaw del monitor ACTIVO; todas las
    muestras son valid=True. El monitor activo lo fija el prompt headless via
    set_active_monitor ANTES de recolectar cada monitor (SDD-M3 §4.3)."""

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


def _three_monitors():
    return [
        {"id": 1, "rect": (0, 0, 1920, 1080), "is_primary": True, "order": 0},
        {"id": 2, "rect": (1920, 0, 3840, 1080), "is_primary": False, "order": 1},
        {"id": 3, "rect": (3840, 0, 5760, 1080), "is_primary": False, "order": 2},
    ]


def test_calib_mirror_detected_anchors_negated_and_increasing(tmp_path):
    # yaw_mean crudos estrictamente DECRECIENTES con el order (izq->der): el sintoma
    # de una webcam espejada. Valores exactamente representables en IEEE-754 para
    # comparar por igualdad sin epsilon (30.0, 0.0, -30.0).
    yaw_by_order = {0: 30.0, 1: 0.0, 2: -30.0}
    fake = FakePoseEstimator(yaw_by_order)

    def prompt(order, monitor):
        fake.set_active_monitor(order)

    config_path = tmp_path / "calibration.json"
    result = run_calibration(
        pose_estimator=fake,
        get_monitors_fn=_three_monitors,
        prompt=prompt,
        config_path=config_path,
        samples_per_monitor=30,
        dead_band=4.0,
    )

    # NO aborta y persiste el archivo.
    assert config_path.exists(), "run_calibration NO debe abortar ante tendencia espejada"

    # mirror=true (bool nativo de Python).
    assert result["mirror"] is True, f"mirror debe ser True; result={result['mirror']!r}"

    # anchors NEGADAS -> estrictamente CRECIENTES, conservando el mapeo order<->ancla.
    assert result["anchors"] == [
        {"order": 0, "yaw_mean": -30.0},
        {"order": 1, "yaw_mean": 0.0},
        {"order": 2, "yaw_mean": 30.0},
    ], f"anchors normalizadas inesperadas: {result['anchors']}"

    yaws = [a["yaw_mean"] for a in result["anchors"]]
    assert all(yaws[i] < yaws[i + 1] for i in range(len(yaws) - 1)), (
        f"las anclas persistidas deben ser estrictamente crecientes: {yaws}"
    )

    # boundaries = puntos medios de las anclas NORMALIZADAS: (-30+0)/2=-15, (0+30)/2=15.
    assert result["boundaries"] == [
        {"between": [0, 1], "yaw": -15.0, "dead_band": 4.0},
        {"between": [1, 2], "yaw": 15.0, "dead_band": 4.0},
    ], f"boundaries inesperadas: {result['boundaries']}"

    # El JSON en disco refleja exactamente lo mismo (mirror:true serializado).
    with open(config_path, "r", encoding="utf-8") as fh:
        on_disk = json.load(fh)
    assert on_disk["mirror"] is True
    assert on_disk["anchors"] == result["anchors"]

    # load_calibration confirma el esquema y recupera mirror=true (round-trip ligero).
    loaded = load_calibration(config_path=config_path)
    assert loaded["mirror"] is True
    assert loaded["anchors"] == result["anchors"]


def test_calib_mirror_detected_n2_minimal(tmp_path):
    """N=2 estrictamente decreciente -> mirror=true (rama b, ambiguedad asumida)."""
    yaw_by_order = {0: 25.0, 1: -20.0}  # decreciente
    fake = FakePoseEstimator(yaw_by_order)

    def get_monitors_fn():
        return [
            {"id": 1, "rect": (0, 0, 1920, 1080), "is_primary": True, "order": 0},
            {"id": 2, "rect": (1920, 0, 3840, 1080), "is_primary": False, "order": 1},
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

    assert result["mirror"] is True
    # Negadas: {0:-25, 1:20} -> crecientes; frontera (-25+20)/2 = -2.5.
    assert result["anchors"] == [
        {"order": 0, "yaw_mean": -25.0},
        {"order": 1, "yaw_mean": 20.0},
    ]
    assert result["boundaries"] == [
        {"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}
    ]
