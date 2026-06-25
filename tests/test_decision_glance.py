"""M4-AC-002 — Cruce breve (< T) y retorno: NO emite evento (anti-glance).

Criterio (SRS-04 §6 / SDD-M4 §4.4): un candidato que cruza a la otra banda pero
revierte ANTES de acumular T (0.5 s) nunca se confirma -> cero eventos de cruce
(anti-glance, debounce §5.4).

Diseno: primero se establece un "hogar" estable en la banda 0 (yaw=-25
sostenido >= T -> un evento de orden 0, que es el setup). Luego una mirada breve
a la banda 1 (el yaw suavizado cruza realmente fuera de la banda muerta) que dura
solo ~0.10 s en estado candidato=1 y regresa a la banda 0. Como 0.10 s << 0.5 s,
el cruce NO se confirma: la mirada breve NO añade ningun evento.

Headless/determinista igual que el resto de M4 (dict + lista de samples + ts
inyectados). NO hay webcam, monitores, disco ni reloj de pared.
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


def test_ac002_brief_glance_emits_no_event():
    decider = Decider(CALIB_2MON)  # T_s = 0.5 s

    samples = [
        # --- Hogar: banda 0 sostenida -> confirma orden 0 en ts=0.5 (setup) ---
        _s(-25.0, 0.00),
        _s(-25.0, 0.25),
        _s(-25.0, 0.50),   # CONFIRMA orden 0 (since=0.0, 0.5-0.0 >= 0.5)
        _s(-25.0, 0.75),
        _s(-25.0, 1.00),   # buffer ya saturado de -25; target_actual = 0
        # --- Mirada breve a banda 1 (< T) ---
        _s(20.0, 1.05),    # suavizado aun en banda 0 (lag)
        _s(20.0, 1.10),    # suavizado cruza a banda 1: arranca ventana (since=1.10)
        _s(20.0, 1.15),    # candidato=1, ts-since=0.05 < 0.5
        # --- Retorno a banda 0 antes de cumplir T ---
        _s(-25.0, 1.20),   # aun candidato=1 por lag, ts-since=0.10 < 0.5
        _s(-25.0, 1.25),   # candidato revierte a 0 -> ventana de orden 1 reiniciada
        _s(-25.0, 1.30),
    ]

    events = _feed(decider, samples)

    # El UNICO evento es el establecimiento del hogar (orden 0). La mirada breve
    # a la banda 1 NO produjo ningun evento (anti-glance).
    assert len(events) == 1, f"la mirada breve no debia emitir eventos; eventos={events}"
    assert events[0]["target_order"] == 0
    assert events[0]["ts"] == pytest.approx(0.5)
    # En particular: NINGUN evento de orden 1 (el cruce breve no se confirmo).
    assert all(ev["target_order"] != 1 for ev in events)
