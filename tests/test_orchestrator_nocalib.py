"""M6-AC-002 — Modo normal SIN calibracion: exit code != 0 y mensaje (SRS-06 §6).

Criterio (SRS-06 §6 / M6-RF-005, SDD-M6 §2.4/§3.8/§7.5): si ``load_calibration``
lanza ``CalibrationError`` (archivo ausente o esquema invalido; SDD-M3 §5.6), el
modo normal sale con exit code != 0 (diseno: 2) emitiendo un mensaje claro que
insta a correr ``--calibrate``, y NO abre la camara (orden FAIL-FAST: la
calibracion se carga ANTES de construir/arrancar M1).

Headless: ``load_calibration_fn`` se inyecta para lanzar ``CalibrationError``; un
``pose_estimator`` falso verifica que ``start()`` NUNCA se llama. Los seams de SO
(set_dpi/ensure_path/install_signals) se inyectan como no-ops.
"""

from __future__ import annotations

from calibration.calibrate import CalibrationError

import main


class FakePose:
    """PoseEstimator falso: registra si se llego a abrir la camara (start())."""

    def __init__(self):
        self.start_called = False
        self.stop_called = False

    def start(self):
        self.start_called = True

    def read(self):  # no deberia alcanzarse en este test
        return {"yaw_deg": 0.0, "ts": 0.0, "valid": True}

    def stop(self):
        self.stop_called = True


def _raise_calibration_error():
    # Modela el archivo ausente / esquema invalido (mismo camino, SDD-M6 §7.5).
    raise CalibrationError(
        "config/calibration.json no existe; ejecute la calibracion primero"
    )


def _noop():
    return None


def _noop_signals(_on_shutdown):
    return None


def test_ac002_missing_calibration_exits_nonzero_with_message(capsys):
    """main([]) sin calibracion -> exit != 0 (2), mensaje emitido y camara cerrada."""
    pose = FakePose()

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        pose_estimator=pose,
        load_calibration_fn=_raise_calibration_error,
    )

    captured = capsys.readouterr()

    # Exit code != 0 (criterio del SRS); el diseno propone exactamente 2 (SDD-M6 §3.8).
    assert rc != 0, f"calibracion ausente debe dar exit code != 0; rc={rc}"
    assert rc == 2, f"el diseno (SDD-M6 §3.8) fija exit code 2 para M6-RF-005; rc={rc}"

    # Mensaje claro al usuario (M6-RF-005). Se emite por stdout (print).
    out = captured.out.lower()
    assert "calibrac" in out, f"debe emitirse un mensaje sobre la calibracion; stdout={captured.out!r}"
    assert "--calibrate" in captured.out, (
        f"el mensaje debe instar a ejecutar --calibrate; stdout={captured.out!r}"
    )

    # FAIL-FAST: la camara NUNCA se abre (load_calibration falla antes de M1).
    assert pose.start_called is False, "fail-fast: pose.start() NO debe llamarse sin calibracion"
