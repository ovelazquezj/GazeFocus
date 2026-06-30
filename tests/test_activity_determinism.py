"""M7-AC-005 — Determinismo y hermeticidad (SRS-07 §6 / SDD-M7 §3.1, §4.3).

Dos verificaciones:
  (1) determinismo: la misma secuencia inyectada de (reloj, teclas, foreground)
      produce la misma secuencia de `locked` en dos corridas;
  (2) hermeticidad: construir y usar FocusLock con un Win32 falso NO importa
      pywin32 (delta de sys.modules), porque la fachada de produccion solo toca
      pywin32 al invocarse y aqui se inyecta una falsa.
"""

from __future__ import annotations

import sys

from activity.focus_lock import FocusLock


class FakeWin32:
    def __init__(self, down_keys=(), foreground=0):
        self.down_keys = set(down_keys)
        self.foreground = foreground

    def any_key_down(self, key_codes):
        return bool(self.down_keys & set(key_codes))

    def get_foreground_window(self):
        return self.foreground


class ListClock:
    def __init__(self, times):
        self._it = iter(times)

    def __call__(self):
        return next(self._it)


# Guion compartido por las dos corridas. Tiempos en s; teclas/foreground por tick.
_TIMES = [0.0, 0.1, 1.0, 2.5, 2.6, 2.7]
_KEYS = [{0x41}, set(), set(), set(), {0x42}, set()]  # 'A' en t0, 'B' en t4
_FG = [100, 100, 100, 100, 100, 100]


def _run_scenario():
    win32 = FakeWin32(foreground=100)
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=ListClock(_TIMES))
    out = []
    for keys, fg in zip(_KEYS, _FG):
        win32.down_keys = keys
        win32.foreground = fg
        out.append(lock.poll())
    return out


def test_ac005_deterministic_same_sequence_same_locks():
    run1 = _run_scenario()
    run2 = _run_scenario()

    assert run1 == run2, f"M7 no es determinista: {run1} != {run2}"
    # Sentido esperado, anclado paso a paso:
    #   t0=0.0 'A' -> idle->typing, ancla=100, True
    #   t1=0.1 sin tecla, 0.1<=2.0 -> True
    #   t2=1.0 sin tecla, 1.0<=2.0 -> True
    #   t3=2.5 sin tecla, last=0.0 -> 2.5>2.0 -> False (libera)
    #   t4=2.6 'B' -> typing, ancla None -> ancla=100, True
    #   t5=2.7 sin tecla, 2.7-2.6=0.1<=2.0 -> True
    assert run1 == [True, True, True, False, True, True]


def test_ac005_headless_no_pywin32_import():
    before = set(sys.modules)

    win32 = FakeWin32(down_keys={0x41}, foreground=1)
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=ListClock([0.0, 0.1]))
    lock.poll()
    lock.poll()

    after = set(sys.modules)
    newly = sorted(
        m for m in (after - before)
        if m.startswith("win32") or m in ("pywintypes", "pythoncom")
    )
    assert newly == [], f"FocusLock con seam falso no debe importar pywin32; nuevos={newly}"
