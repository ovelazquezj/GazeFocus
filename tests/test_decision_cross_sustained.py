"""M4-AC-001 — Cruce de frontera sostenido > T: EXACTAMENTE un FocusEvent.

Criterio (SRS-04 §6 / SDD-M4 §4.4): una secuencia de yaws que pasa de la banda 0
a la banda 1 y se MANTIENE con ``ts`` que cubren >= T (0.5 s) tras el cruce debe
emitir UN SOLO ``FocusEvent`` con ``target_order == 1``.

Headless y determinista (SDD-M4 §4): mapa de calibracion = dict literal en
memoria (esquema M3, §4.1); stream = lista sintetica de PoseSample empujada a
``update`` (§4.2); reloj logico = ``sample["ts"]`` inyectado (§4.3, §3.4). NO hay
webcam, NI monitores, NI disco, NI reloj de pared.

Construccion de los ``ts``: multiplos de 0.25 s (todos exactos en IEEE-754) para
que las comparaciones del debounce (``ts - since >= T_s``) no dependan de errores
de coma flotante (p.ej. 0.75 - 0.25 == 0.5 exacto).
"""

from __future__ import annotations

import pytest

from decision.decider import Decider

# Mapa de 2 monitores del ejemplo de SDD-M4 §4.1: frontera en yaw=-2.5,
# dead_band (RADIO, G-5) = 4.0 -> zona muerta [-6.5, 1.5].
CALIB_2MON = {
    "created_at": "2026-06-23T00:00:00+00:00",
    "anchors": [{"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0}],
    "boundaries": [{"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}],
}


def _s(yaw, ts, valid=True):
    return {"yaw_deg": yaw, "ts": ts, "valid": valid}


def _feed(decider, samples):
    """Empuja cada sample a update y acumula los FocusEvent (no-None)."""
    return [ev for s in samples if (ev := decider.update(s)) is not None]


def test_ac001_sustained_cross_emits_exactly_one_event():
    decider = Decider(CALIB_2MON)  # defaults: k=5, debounce_ms=500 -> T_s=0.5 s

    # s0: arranque en banda 0 (yaw=-25) durante un solo sample (ts=0.0). El
    # candidato inicial de orden 0 NO llega a confirmarse porque en s1 el yaw
    # suavizado cruza a banda 1 y el candidato cambia (ventana reiniciada).
    # s1..s5: cruce sostenido a banda 1 (yaw=+20). La ventana de orden 1 arranca
    # en ts=0.25 (s1, primer order_geom=1) y se confirma cuando ts-0.25 >= 0.5,
    # es decir en s3 (ts=0.75). Despues, idempotencia -> None.
    samples = [
        _s(-25.0, 0.0),   # banda 0 (breve): no confirma orden 0
        _s(20.0, 0.25),   # cruza a banda 1: arranca ventana de orden 1 (since=0.25)
        _s(20.0, 0.50),   # ts-since=0.25 < 0.5 -> None
        _s(20.0, 0.75),   # ts-since=0.50 >= 0.5 -> CONFIRMA orden 1
        _s(20.0, 1.00),   # idempotencia -> None
        _s(20.0, 1.25),   # idempotencia -> None
    ]

    events = _feed(decider, samples)

    # EXACTAMENTE un evento.
    assert len(events) == 1, f"se esperaba 1 evento; se obtuvieron {events}"
    # target_order correcto: la banda 1 (el monitor de la derecha).
    assert events[0]["target_order"] == 1
    # El ts del evento es el del sample que CONFIRMO (s3, ts=0.75) (G-2b).
    assert events[0]["ts"] == pytest.approx(0.75)
    # FocusEvent con EXACTAMENTE dos claves (SDD-M4 §3.3).
    assert set(events[0].keys()) == {"target_order", "ts"}
