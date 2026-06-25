"""M4-AC-005 — Permanencia en la misma banda: update siempre devuelve None.

Criterio (SRS-04 §6 / SDD-M4 §4.4): mientras el yaw permanece dentro de la misma
banda, el candidato == target_actual y la idempotencia (§5.5, M4-RF-006) hace que
``update`` devuelva ``None`` (nunca se re-emite el monitor activo).

Diseno: yaw constante en banda 1 (yaw=+20) con ``ts`` crecientes. El primer
target se confirma tras el debounce (un evento de orden 1, en ts=0.5 = setup);
a partir de ahi TODOS los ``update`` siguientes devuelven ``None`` porque el yaw
no sale de la banda 1.

Headless/determinista: dict + lista de samples + ts inyectados.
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


def test_ac005_staying_in_same_band_returns_none():
    decider = Decider(CALIB_2MON)

    # 20 samples constantes en banda 1 (yaw=+20), ts = 0.0, 0.25, ... 4.75.
    samples = [_s(20.0, round(i * 0.25, 2)) for i in range(20)]

    returns = [decider.update(s) for s in samples]
    events = [r for r in returns if r is not None]

    # Exactamente un evento: el establecimiento inicial del target (orden 1) en
    # ts=0.5 tras cumplir el debounce. Es inevitable (M4-RF-007).
    assert len(events) == 1, f"se esperaba 1 evento de establecimiento; eventos={events}"
    assert events[0]["target_order"] == 1
    assert events[0]["ts"] == pytest.approx(0.5)

    # Tras el establecimiento, TODOS los update devuelven None (idempotencia):
    # localizamos el indice del unico evento y comprobamos que el resto es None.
    event_indices = [i for i, r in enumerate(returns) if r is not None]
    assert event_indices == [2], f"el evento debia ser unico y en s2; indices={event_indices}"
    after = returns[3:]
    assert all(r is None for r in after), "permanecer en la misma banda debe devolver siempre None"
