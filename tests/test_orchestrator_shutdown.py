"""M6-AC-003 — Cierre limpio: una interrupcion llama stop() de M1 (SRS-06 §6).

Criterio (SRS-06 §6 / M6-RF-003, SDD-M6 §2.5/§3.4/§7.6): una senal de interrupcion
provoca un cierre limpio que ejecuta ``pose.stop()`` (liberacion de la camara).
``main()`` captura el ``KeyboardInterrupt`` y devuelve 0; el ``finally`` garantiza
``stop()``.

Cobertura de este archivo:
  - test_ac003_keyboardinterrupt_triggers_clean_stop: el AC nuclear — Ctrl+C
    (KeyboardInterrupt desde read()) -> rc==0 y stop() llamado.
  - test_ac003_sigterm_sigbreak_share_clean_shutdown_path: la extension ratificada
    del dueno (2026-06-25, SDD-M6 §2.5): SIGTERM/SIGBREAK convergen en el MISMO
    cierre. Se inyecta install_signals como espia que captura el callback
    ``on_shutdown``; invocarlo lanza KeyboardInterrupt (misma ruta que Ctrl+C) y,
    en una corrida que alcanza ese camino, stop() se llama igualmente en finally.

Headless/determinista: el pose falso lanza KeyboardInterrupt tras N lecturas; los
seams de SO (set_dpi/ensure_path) se inyectan como no-ops.
"""

from __future__ import annotations

import pytest

import main


class InterruptingPose:
    """PoseEstimator falso: tras N lecturas, read() lanza KeyboardInterrupt.

    Modela el Ctrl+C (o el relanzamiento del manejador de senales) en medio del
    lazo. Registra start()/stop() para verificar la liberacion de recursos.
    """

    def __init__(self, raise_after: int = 3):
        self._raise_after = raise_after
        self._reads = 0
        self.start_called = False
        self.stop_called = False

    def start(self):
        self.start_called = True

    def read(self):
        self._reads += 1
        if self._reads > self._raise_after:
            raise KeyboardInterrupt
        # ts distinto en cada lectura para no activar la de-dup.
        return {"yaw_deg": 0.0, "ts": float(self._reads), "valid": True}

    def stop(self):
        self.stop_called = True


class NullDecider:
    """Decider falso que nunca emite (devuelve siempre None)."""

    def update(self, sample):
        return None


class NoLock:
    """FocusLock falso (M7): nunca bloquea. Inyectarlo evita que el lazo construya
    el FocusLock de produccion (que tocaria pywin32 en poll())."""

    def poll(self):
        return False


def _focus_fn(_target_order):
    return True


def _noop():
    return None


def _noop_signals(_on_shutdown):
    return None


# ---------------------------------------------------------------------------
# M6-AC-003 — cierre limpio ante interrupcion (criterio nuclear)
# ---------------------------------------------------------------------------


def test_ac003_keyboardinterrupt_triggers_clean_stop():
    """Ctrl+C en el lazo -> main captura KeyboardInterrupt, rc==0 y stop() llamado."""
    pose = InterruptingPose(raise_after=3)

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,  # no-op: no perturba el manejo de senales de pytest
        pose_estimator=pose,
        load_calibration_fn=lambda: {"anchors": [], "boundaries": []},
        decider=NullDecider(),
        focus_fn=_focus_fn,
        focus_lock=NoLock(),
        sleep_fn=lambda _s: None,
        max_iterations=None,  # infinito: solo el KeyboardInterrupt corta el lazo
    )

    assert pose.start_called is True, "el lazo debe haber arrancado la camara"
    assert rc == 0, f"el cierre limpio tras KeyboardInterrupt debe devolver 0; rc={rc}"
    assert pose.stop_called is True, "el finally debe liberar la camara (pose.stop())"


# ---------------------------------------------------------------------------
# Extension ratificada 2026-06-25 — SIGTERM/SIGBREAK comparten el cierre limpio
# ---------------------------------------------------------------------------


def test_ac003_sigterm_sigbreak_share_clean_shutdown_path():
    """El callback registrado para SIGTERM/SIGBREAK relanza KeyboardInterrupt.

    SDD-M6 §2.5: Ctrl+C, SIGTERM y SIGBREAK convergen en el MISMO
    ``finally: pose.stop()``. ``main()`` registra (via el seam install_signals) un
    manejador cuyo ``on_shutdown`` provoca el mismo cierre que Ctrl+C. Aqui se
    inyecta un espia que CAPTURA ese callback; se prueba que invocarlo lanza
    KeyboardInterrupt (prueba de que las senales se canalizan a la ruta limpia), y
    que la corrida que alcanza ese camino ejecuta stop() en finally.
    """
    captured = []

    def spy_install(on_shutdown):
        captured.append(on_shutdown)

    pose = InterruptingPose(raise_after=2)

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=spy_install,  # espia: captura el on_shutdown registrado
        pose_estimator=pose,
        load_calibration_fn=lambda: {"anchors": [], "boundaries": []},
        decider=NullDecider(),
        focus_fn=_focus_fn,
        focus_lock=NoLock(),
        sleep_fn=lambda _s: None,
        max_iterations=None,
    )

    # El manejador de senales fue registrado (un unico callback on_shutdown).
    assert len(captured) == 1, f"install_signals debe registrar el cierre una vez; captured={captured}"
    on_shutdown = captured[0]

    # SIGTERM/SIGBREAK -> on_shutdown -> MISMA ruta que Ctrl+C (KeyboardInterrupt).
    with pytest.raises(KeyboardInterrupt):
        on_shutdown()

    # La corrida normal que alcanza el cierre libera la camara igualmente.
    assert rc == 0, f"cierre limpio -> rc 0; rc={rc}"
    assert pose.stop_called is True, "el finally garantiza pose.stop() (liberacion) siempre"
