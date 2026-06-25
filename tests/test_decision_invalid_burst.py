"""M4-AC-004 — Rafaga de valid=False intercalada: el suavizado NO colapsa a 0.

Criterio (SRS-04 §6 / SDD-M4 §4.4): los samples ``valid=False`` (con
``yaw_deg=0.0`` de relleno de M1) se descartan al entrar SIN tocar el buffer de
suavizado ni el reloj de debounce (§5.6). El yaw suavizado conserva su ultimo
valor valido (no colapsa hacia 0) y no se emiten eventos espurios.

Diseno: se establece el hogar en banda 0 (yaw=-25). Luego se inyecta una rafaga
LARGA de inválidos con ``yaw_deg=0.0`` y ``ts`` que abarca > T. Si esos ceros
entraran al suavizado, el yaw suavizado tenderia a 0 (> -2.5 -> banda 1) y, al
sostenerse > T, dispararia un evento espurio de orden 1. Se verifica que: (a) no
hay ningun evento tras el hogar; (b) el buffer de suavizado sigue conteniendo
solo los yaws validos (-25.0); (c) el yaw suavizado sigue siendo -25.0.

(b) y (c) inspeccionan el estado interno (white-box) para evidenciar
explicitamente el "no colapso a 0" que pide el criterio.
"""

from __future__ import annotations

import pytest

from decision.decider import Decider

CALIB_2MON = {
    "created_at": "2026-06-23T00:00:00+00:00",
    "anchors": [{"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0}],
    "boundaries": [{"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}],
}


def _s(yaw, ts, valid=True):
    return {"yaw_deg": yaw, "ts": ts, "valid": valid}


def _feed(decider, samples):
    return [ev for s in samples if (ev := decider.update(s)) is not None]


def test_ac004_invalid_burst_does_not_collapse_smoothing():
    decider = Decider(CALIB_2MON)

    # --- Hogar: banda 0 sostenida -> confirma orden 0 (setup) ---
    home = [
        _s(-25.0, 0.00),
        _s(-25.0, 0.25),
        _s(-25.0, 0.50),   # CONFIRMA orden 0
        _s(-25.0, 0.75),
        _s(-25.0, 1.00),   # buffer = [-25, -25, -25, -25, -25]; target = 0
    ]

    # --- Rafaga LARGA de invalidos (yaw_deg=0.0, valid=False), ts > T ---
    burst = [_s(0.0, round(1.25 + i * 0.25, 2), valid=False) for i in range(16)]

    # --- Un valido de banda 0 al final: confirma que no hay cambio espurio ---
    tail = [_s(-25.0, 5.50)]

    events = _feed(decider, home + burst + tail)

    # (a) Solo el evento de hogar; la rafaga de invalidos no genero eventos.
    assert len(events) == 1, f"la rafaga de invalidos no debia emitir; eventos={events}"
    assert events[0]["target_order"] == 0
    assert all(ev["target_order"] != 1 for ev in events)

    # (b) El buffer de suavizado contiene SOLO yaws validos (-25.0): los ceros de
    # relleno de los invalidos nunca entraron (no hay colapso a 0).
    assert list(decider._buffer) == [-25.0, -25.0, -25.0, -25.0, -25.0]

    # (c) El yaw suavizado sigue siendo -25.0 (no degrado hacia 0).
    assert decider._smoothed_yaw() == pytest.approx(-25.0)
