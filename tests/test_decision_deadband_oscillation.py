"""M4-AC-003 — Oscilacion dentro de la banda muerta: NO emite eventos.

Criterio (SRS-04 §6 / SDD-M4 §4.4): un yaw que oscila alrededor de la frontera
pero SIEMPRE dentro de +/- dead_band mantiene el target actual (histeresis
espacial, §5.3) -> cero eventos de cambio, incluso con ``ts`` largos.

Diseno: se usa ``dead_band_override = 10.0`` (RADIO, G-5) para cubrir
holgadamente la oscilacion: zona muerta de la frontera (yaw=-2.5) =
[-12.5, 7.5]. Primero se establece el hogar en banda 0 (yaw=-25, fuera de la
zona muerta) -> un evento de orden 0 (setup). Luego se oscila el yaw entre +3 y
-8: el yaw suavizado se queda acotado dentro de [-8, +3] (la media ponderada
nunca supera el maximo del buffer), siempre dentro de [-12.5, 7.5]. Aunque
``order_geom`` alterne entre 0 y 1, la banda muerta lo retiene en el target
actual (0) -> NINGUN evento, por mucho que se prolongue la oscilacion.

Headless/determinista: dict + lista de samples + ts inyectados. Como ningun
cambio puede confirmarse (la banda muerta cancela el candidato de raiz, antes del
debounce, ADR-M4-001 D-order), el resultado NO depende del temporizado.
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


def test_ac003_oscillation_within_dead_band_emits_no_event():
    # dead_band_override = 10.0 (RADIO): zona muerta [-12.5, 7.5] alrededor de -2.5.
    decider = Decider(CALIB_2MON, dead_band_override=10.0)

    # --- Hogar: banda 0 sostenida (yaw=-25, fuera de la zona muerta) ---
    home = [
        _s(-25.0, 0.00),
        _s(-25.0, 0.25),
        _s(-25.0, 0.50),   # CONFIRMA orden 0 (setup)
        _s(-25.0, 0.75),
        _s(-25.0, 1.00),
    ]

    # --- Oscilacion alrededor de la frontera, dentro de +/- 10 ---
    # Alterna +3 / -8 durante mucho tiempo (ts hasta ~7 s, muy por encima de T):
    # el yaw suavizado se mantiene en [-8, +3] (dentro de la zona muerta), de modo
    # que la banda muerta retiene el target actual (0) en todo momento.
    oscillation = []
    ts = 1.25
    for i in range(24):
        yaw = 3.0 if (i % 2 == 0) else -8.0
        oscillation.append(_s(yaw, round(ts, 2)))
        ts += 0.25

    events = _feed(decider, home + oscillation)

    # Solo el evento de hogar (orden 0); la oscilacion NO emitio nada.
    assert len(events) == 1, f"la oscilacion en banda muerta no debia emitir; eventos={events}"
    assert events[0]["target_order"] == 0
    assert events[0]["ts"] == pytest.approx(0.5)
    # Ningun evento de cambio a la banda 1 pese a que order_geom cruza la frontera.
    assert all(ev["target_order"] != 1 for ev in events)
