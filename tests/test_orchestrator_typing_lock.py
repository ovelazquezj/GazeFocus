"""M6-AC-005 — Gate del candado de tecleo (M7) en el lazo de M6 (M6-RF-007).

Criterio (SRS-06 enmienda M6-RF-007 / SDD-M6 activity addendum §5.1): con todos
los modulos seamed en memoria, mientras ``focus_lock.poll()`` devuelve True el
lazo SUPRIME la decision de foco: NO llama a ``decider.update`` ni a ``focus_fn``
para ese sample. Con poll()->False se recupera el wiring 1:1 (igual que M6-AC-001).
``poll()`` se invoca UNA VEZ POR TICK (fuera de la de-dup por ts).

Cobertura:
  - locked suprime decision y actuacion (decider.update NO se llama, focus_fn NO se
    llama) -> white-box del gate.
  - unlocked restaura el mapeo 1:1.
  - poll() se invoca en cada iteracion, independiente de la de-dup por ts.
  - transicion locked->unlocked: M4 solo avanza al liberar; el evento se emite tras
    liberar (demuestra que el candado CONGELA M4 sin perder la decision).

Headless: pose/decider/focus/focus_lock falsos en memoria; seams de SO no-op.
"""

from __future__ import annotations

import main

_TRIVIAL_CALIB = {"anchors": [], "boundaries": []}


class FakePose:
    """PoseEstimator falso: entrega samples (repite el ultimo al agotar)."""

    def __init__(self, samples):
        self._samples = list(samples)
        self._i = 0
        self.start_called = False
        self.stop_called = False

    def start(self):
        self.start_called = True

    def read(self):
        idx = min(self._i, len(self._samples) - 1)
        self._i += 1
        return self._samples[idx]

    def stop(self):
        self.stop_called = True


class CountingDecider:
    """Decider falso (M4): cuenta update() y emite en la n-esima llamada.

    ``fire_on_call=None`` -> nunca emite. El contador ``update_calls`` permite el
    white-box del gate (si esta locked, update NO debe invocarse).
    """

    def __init__(self, fire_on_call=None, target_order=1):
        self.fire_on_call = fire_on_call
        self.target_order = target_order
        self.update_calls = 0

    def update(self, sample):
        self.update_calls += 1
        if self.fire_on_call is not None and self.update_calls == self.fire_on_call:
            return {"target_order": self.target_order, "ts": sample["ts"]}
        return None


class ScriptedFocusLock:
    """FocusLock falso (M7): poll() devuelve la secuencia dada (repite el ultimo).

    Cuenta ``poll_calls`` para verificar que se sondea una vez por tick.
    """

    def __init__(self, locks):
        self._locks = list(locks)
        self._i = 0
        self.poll_calls = 0

    def poll(self):
        self.poll_calls += 1
        idx = min(self._i, len(self._locks) - 1)
        self._i += 1
        return self._locks[idx]


class FocusSpy:
    def __init__(self, result: bool = True):
        self._result = result
        self.calls = []

    def __call__(self, target_order):
        self.calls.append(target_order)
        return self._result


def _noop():
    return None


def _noop_signals(_on_shutdown):
    return None


def _noop_sleep(_seconds):
    return None


def _run(pose, decider, focus, lock, max_iterations):
    return main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        pose_estimator=pose,
        load_calibration_fn=lambda: _TRIVIAL_CALIB,
        decider=decider,
        focus_fn=focus,
        focus_lock=lock,
        sleep_fn=_noop_sleep,
        max_iterations=max_iterations,
    )


# ---------------------------------------------------------------------------
# locked -> se suprime decision y actuacion
# ---------------------------------------------------------------------------


def test_ac005_locked_suppresses_decision_and_actuation():
    """Con poll()->True, ni decider.update ni focus_fn se invocan para el sample."""
    pose = FakePose(
        [
            {"yaw_deg": 30.0, "ts": 0.0, "valid": True},
            {"yaw_deg": 30.0, "ts": 0.1, "valid": True},
            {"yaw_deg": 30.0, "ts": 0.2, "valid": True},
        ]
    )
    decider = CountingDecider(fire_on_call=1, target_order=1)  # emitiria de inmediato
    focus = FocusSpy()
    lock = ScriptedFocusLock([True])  # bloqueado en todos los ticks

    rc = _run(pose, decider, focus, lock, max_iterations=3)

    assert rc == 0
    # Gate (M6-RF-007): con candado activo, M4 NO se consulta y NO se actua.
    assert decider.update_calls == 0, (
        f"locked debe suprimir decider.update; update_calls={decider.update_calls}"
    )
    assert focus.calls == [], f"locked debe suprimir la actuacion; calls={focus.calls}"
    # poll() se invoca una vez por tick.
    assert lock.poll_calls == 3
    # Ciclo de vida intacto.
    assert pose.start_called is True and pose.stop_called is True


# ---------------------------------------------------------------------------
# unlocked -> mapeo 1:1 restaurado
# ---------------------------------------------------------------------------


def test_ac005_unlocked_restores_one_to_one_wiring():
    """Con poll()->False, el lazo procede como hoy (decider.update -> focus 1:1)."""
    pose = FakePose(
        [
            {"yaw_deg": -25.0, "ts": 0.0, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.25, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.50, "valid": True},
        ]
    )
    decider = CountingDecider(fire_on_call=2, target_order=1)  # emite en la 2a llamada
    focus = FocusSpy()
    lock = ScriptedFocusLock([False])  # nunca bloquea

    rc = _run(pose, decider, focus, lock, max_iterations=3)

    assert rc == 0
    assert decider.update_calls == 3, "3 ts distintos -> 3 update()"
    assert focus.calls == [1], f"mapeo 1:1 restaurado; calls={focus.calls}"
    assert lock.poll_calls == 3


# ---------------------------------------------------------------------------
# poll() en cada tick, independiente de la de-dup por ts
# ---------------------------------------------------------------------------


def test_ac005_poll_called_every_tick_independent_of_dedup():
    """ts fijo: la de-dup deja pasar 1 sample al decider, pero poll() corre cada tick."""
    pose = FakePose([{"yaw_deg": 5.0, "ts": 1.0, "valid": True}])  # ts fijo
    decider = CountingDecider(fire_on_call=None)  # nunca emite
    focus = FocusSpy()
    lock = ScriptedFocusLock([False])

    rc = _run(pose, decider, focus, lock, max_iterations=5)

    assert rc == 0
    assert lock.poll_calls == 5, f"poll() una vez por tick; poll_calls={lock.poll_calls}"
    assert decider.update_calls == 1, "de-dup por ts: solo el 1er ts llega a M4"
    assert focus.calls == []


# ---------------------------------------------------------------------------
# transicion locked->unlocked: M4 solo avanza al liberar; sin perder el evento
# ---------------------------------------------------------------------------


def test_ac005_release_resumes_decider_without_losing_focus():
    """Candado activo 2 ticks (lectura) y luego liberado.

    El decider emite en su 2a llamada. Mientras locked NO se le llama; al liberar,
    las llamadas se acumulan y el evento se emite (target 1). Demuestra que el
    candado CONGELA M4 (no lo hace avanzar) y no pierde la decision al liberar.
    """
    pose = FakePose(
        [
            {"yaw_deg": 30.0, "ts": 0.0, "valid": True},  # tick1 locked
            {"yaw_deg": 30.0, "ts": 0.1, "valid": True},  # tick2 locked
            {"yaw_deg": 30.0, "ts": 0.2, "valid": True},  # tick3 unlocked -> update#1
            {"yaw_deg": 30.0, "ts": 0.3, "valid": True},  # tick4 unlocked -> update#2 -> emite
        ]
    )
    decider = CountingDecider(fire_on_call=2, target_order=1)
    focus = FocusSpy()
    lock = ScriptedFocusLock([True, True, False, False])

    rc = _run(pose, decider, focus, lock, max_iterations=4)

    assert rc == 0
    # update() SOLO en los 2 ticks liberados (no en los 2 bloqueados).
    assert decider.update_calls == 2, (
        f"M4 solo avanza al liberar; update_calls={decider.update_calls}"
    )
    assert focus.calls == [1], f"el evento se emite tras liberar; calls={focus.calls}"
    assert lock.poll_calls == 4
