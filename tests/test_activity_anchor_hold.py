"""M7-AC-002 — Ancla sostenida (SRS-07 §6 / SDD-M7 §2.3, §3.5).

Criterio: tecleo continuo con foreground constante == ancla a lo largo de varios
ticks -> poll() permanece True. El ancla se fija en el primer tick (idle->typing)
y se mantiene mientras la ventana en primer plano no cambie. Headless.
"""

from __future__ import annotations

from activity.focus_lock import FocusLock


class FakeWin32:
    def __init__(self, down_keys=(), foreground=0):
        self.down_keys = set(down_keys)
        self.foreground = foreground
        self.any_key_down_calls = 0
        self.get_fg_calls = 0

    def any_key_down(self, key_codes):
        self.any_key_down_calls += 1
        return bool(self.down_keys & set(key_codes))

    def get_foreground_window(self):
        self.get_fg_calls += 1
        return self.foreground


class ListClock:
    def __init__(self, times):
        self._it = iter(times)

    def __call__(self):
        return next(self._it)


def test_ac002_anchor_held_while_typing_same_window():
    # Tecleo en TODOS los ticks, foreground constante (la misma ventana).
    clock = ListClock([0.0, 0.1, 0.2, 0.3, 0.4])
    win32 = FakeWin32(down_keys={0x58}, foreground=100)  # 'X' abajo
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=clock)

    results = [lock.poll() for _ in range(5)]

    assert results == [True, True, True, True, True]
    # El foreground se consulta cada tick (hay tecleo en cada uno).
    assert win32.get_fg_calls == 5
    assert win32.any_key_down_calls == 5
