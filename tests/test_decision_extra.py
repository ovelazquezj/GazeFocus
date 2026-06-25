"""Checks focalizados de M4 (apoyan los veredictos AC, no los reemplazan).

Cada test mapea a una decision de diseño concreta de SDD-M4 / ADR-M4-001:

- EXTRA-001 (tipos nativos del FocusEvent): SDD-M4 §3.3 / T-2. El FocusEvent
  tiene EXACTAMENTE dos claves y sus valores son ``int``/``float`` NATIVOS de
  Python (nunca ``numpy.*``).
- EXTRA-002 (weights de longitud incorrecta -> ValueError): SDD-M4 §5.1, G-1,
  ADR-M4-001 D-weights. ``len(weights) != k`` debe lanzar ``ValueError``; un
  ``weights`` de longitud correcta se acepta.
- EXTRA-003 (N=1, sin fronteras): SDD-M4 §5.2 / G-7. Con ``boundaries == []``,
  todo yaw mapea a ``order 0``; tras el debounce hay un unico evento de orden 0 y
  luego idempotencia (None), pase lo que pase con el yaw.
"""

from __future__ import annotations

import numpy as np
import pytest

from decision.decider import Decider

CALIB_2MON = {
    "created_at": "2026-06-23T00:00:00+00:00",
    "anchors": [{"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0}],
    "boundaries": [{"between": [0, 1], "yaw": -2.5, "dead_band": 4.0}],
}

CALIB_1MON = {
    "created_at": "2026-06-23T00:00:00+00:00",
    "anchors": [{"order": 0, "yaw_mean": 0.0}],
    "boundaries": [],
}


def _s(yaw, ts, valid=True):
    return {"yaw_deg": yaw, "ts": ts, "valid": valid}


def _feed(decider, samples):
    return [ev for s in samples if (ev := decider.update(s)) is not None]


def test_extra001_focusevent_has_native_types_and_two_keys():
    decider = Decider(CALIB_2MON)
    samples = [
        _s(-25.0, 0.0),
        _s(20.0, 0.25),
        _s(20.0, 0.50),
        _s(20.0, 0.75),  # confirma orden 1
    ]
    events = _feed(decider, samples)
    assert len(events) == 1
    ev = events[0]

    # Exactamente dos claves.
    assert set(ev.keys()) == {"target_order", "ts"}
    # Tipos NATIVOS (no numpy). 'type(...) is' es estricto: numpy.intp/float64
    # NO son int/float nativos, asi que esto los rechazaria.
    assert type(ev["target_order"]) is int
    assert type(ev["ts"]) is float
    assert not isinstance(ev["target_order"], np.generic)
    assert not isinstance(ev["ts"], np.generic)


def test_extra002_wrong_length_weights_raises_valueerror():
    # len(weights)=3 != k=5 -> ValueError explicito (G-1).
    with pytest.raises(ValueError):
        Decider(CALIB_2MON, k=5, weights=[1, 2, 3])

    # Un weights de longitud k correcta se acepta (no lanza).
    decider = Decider(CALIB_2MON, k=5, weights=[1, 1, 1, 1, 1])
    assert decider is not None


def test_extra003_single_monitor_maps_everything_to_order_zero():
    decider = Decider(CALIB_1MON)
    # yaws muy dispares (negativos y positivos); sin fronteras order_geom == 0.
    samples = [_s(yaw, round(i * 0.25, 2)) for i, yaw in enumerate(
        [-50.0, 50.0, -50.0, 50.0, -50.0, 50.0, -50.0, 50.0]
    )]
    events = _feed(decider, samples)

    # Un unico evento de orden 0 (tras el debounce); el resto idempotencia.
    assert len(events) == 1, f"N=1 debia emitir un solo evento de orden 0; eventos={events}"
    assert events[0]["target_order"] == 0
