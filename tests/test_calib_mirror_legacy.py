"""M3-AC-008 — Retro-compatibilidad: JSON sin campo 'mirror' carga como False.

Criterio (SRS-03 §6): ``load_calibration()`` sobre un JSON SIN campo ``mirror``
(config calibrado antes de esta funcionalidad) devuelve ``mirror=false`` y NO
lanza error (ADR-M3-002 D2 / SDD-M3-mirror-addendum §3.3). Robustez adicional: un
``mirror`` no-bool (p.ej. el entero 1) es RECHAZADO con ``CalibrationError``
(isinstance(v, bool) estricto; bool subclase de int no aplica al reves).

El JSON viejo se escribe a mano en tmp_path: no se toca el config real.
"""

from __future__ import annotations

import json

import pytest

from calibration.calibrate import CalibrationError, load_calibration


def _write_json(path, data) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def test_legacy_config_without_mirror_loads_as_false(tmp_path):
    # Config "viejo": esquema valido PERO sin la clave 'mirror' (previo a M3-RF-007).
    legacy = {
        "created_at": "2026-01-01T00:00:00+00:00",
        "anchors": [
            {"order": 0, "yaw_mean": -25.0},
            {"order": 1, "yaw_mean": 20.0},
        ],
        "boundaries": [
            {"between": [0, 1], "yaw": -2.5, "dead_band": 4.0},
        ],
    }
    config_path = tmp_path / "calibration.json"
    _write_json(config_path, legacy)
    assert "mirror" not in legacy  # confirmamos que el JSON NO tiene 'mirror'

    # NO lanza, y el dict devuelto se normaliza con mirror=False (bool nativo).
    loaded = load_calibration(config_path=config_path)
    assert loaded["mirror"] is False, f"mirror ausente debe normalizar a False; {loaded['mirror']!r}"
    assert isinstance(loaded["mirror"], bool)

    # El resto del esquema se preserva intacto (no se normalizan anclas).
    assert loaded["anchors"] == legacy["anchors"]
    assert loaded["boundaries"] == legacy["boundaries"]
    assert loaded["created_at"] == legacy["created_at"]


def test_legacy_config_present_mirror_false_is_kept(tmp_path):
    """Un 'mirror': false explicito tambien es valido y se conserva."""
    cfg = {
        "created_at": "2026-01-01T00:00:00+00:00",
        "mirror": False,
        "anchors": [{"order": 0, "yaw_mean": 1.0}],
        "boundaries": [],
    }
    config_path = tmp_path / "calibration.json"
    _write_json(config_path, cfg)

    loaded = load_calibration(config_path=config_path)
    assert loaded["mirror"] is False
    assert isinstance(loaded["mirror"], bool)


def test_non_bool_mirror_is_rejected(tmp_path):
    """Robustez: mirror no-bool (entero 1) -> CalibrationError (bool estricto)."""
    cfg = {
        "created_at": "2026-01-01T00:00:00+00:00",
        "mirror": 1,  # int truthy, NO bool nativo
        "anchors": [{"order": 0, "yaw_mean": 1.0}],
        "boundaries": [],
    }
    config_path = tmp_path / "calibration.json"
    _write_json(config_path, cfg)

    with pytest.raises(CalibrationError):
        load_calibration(config_path=config_path)
