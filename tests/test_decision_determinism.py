"""M4-AC-006 — Determinismo: misma secuencia -> misma secuencia de eventos.

Criterio (SRS-04 §6 / SDD-M4 §4.4): alimentar la MISMA lista de
``(yaw, ts, valid)`` a DOS ``Decider`` recien construidos produce listas de
eventos IDENTICAS. El reloj es logico (``sample["ts"]``, ADR-M4-001 D-clock), no
hay estado global ni azar -> determinismo total sin mocks de tiempo.

Diseno: una secuencia rica que produce TRES eventos (orden 0 -> orden 1 ->
orden 0) recorriendo banda 0, cruce a banda 1 sostenido y cruce de vuelta a
banda 0 sostenido. Se compara por igualdad estricta el resultado de las dos
corridas. Se exige ademas que la secuencia sea NO trivial (>= 2 eventos) para que
la igualdad sea significativa.

Headless/determinista: dict + lista de samples + ts inyectados. ts en multiplos
de 0.25 s (exactos en IEEE-754) -> confirmaciones del debounce sin ambiguedad.
"""

from __future__ import annotations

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


def _build_sequence():
    # Fase A: banda 0 (yaw=-25), ts 0.00..1.50 -> confirma orden 0 en ts=0.5.
    seq_a = [_s(-25.0, round(i * 0.25, 2)) for i in range(7)]
    # Fase B: banda 1 (yaw=+20), ts 1.75..3.00 -> confirma orden 1 en ts=2.5.
    seq_b = [_s(20.0, round(1.75 + i * 0.25, 2)) for i in range(6)]
    # Fase C: banda 0 (yaw=-25), ts 3.25..4.50 -> confirma orden 0 en ts=4.0.
    seq_c = [_s(-25.0, round(3.25 + i * 0.25, 2)) for i in range(6)]
    return seq_a + seq_b + seq_c


def test_ac006_two_runs_produce_identical_events():
    sequence = _build_sequence()

    decider_a = Decider(CALIB_2MON)
    decider_b = Decider(CALIB_2MON)

    events_a = _feed(decider_a, sequence)
    events_b = _feed(decider_b, sequence)

    # Igualdad estricta entre las dos corridas (determinismo).
    assert events_a == events_b, f"corridas divergentes: a={events_a} b={events_b}"

    # La secuencia es no trivial (>= 2 eventos) para que la igualdad sea fuerte;
    # ademas verifica el recorrido completo orden 0 -> 1 -> 0.
    assert [ev["target_order"] for ev in events_a] == [0, 1, 0]
    assert len(events_a) == 3

    # Valores concretos (ts exactos en IEEE-754, multiplos de 0.25/0.5):
    assert events_a == [
        {"target_order": 0, "ts": 0.5},
        {"target_order": 1, "ts": 2.5},
        {"target_order": 0, "ts": 4.0},
    ]
