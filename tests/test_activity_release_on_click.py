"""M7-AC-003 — Liberar por clic y re-anclar (SRS-07 §6 / SDD-M7 §2.3, §7.2).

Criterio: tecleando, el foreground cambia a un hwnd distinto del ancla (el usuario
clico a otra ventana) -> poll()==False (liberacion, M7-RF-004b); si el tecleo
continua, el siguiente tick re-ancla a la nueva ventana y vuelve a True. Headless.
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


def test_ac003_release_on_foreground_change_then_reanchor():
    clock = ListClock([0.0, 0.1, 0.2, 0.3])
    win32 = FakeWin32(down_keys={0x4B}, foreground=100)  # 'K' abajo, ventana 100
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=clock)

    # t0: idle->typing, ancla=100, candado activo.
    assert lock.poll() is True
    # t1: sigue tecleando en 100 (== ancla) -> candado activo.
    assert lock.poll() is True

    # El usuario clica a otra ventana (foreground=200).
    win32.foreground = 200
    # t2: fg=200 != ancla=100 -> LIBERA (False) y limpia el ancla.
    assert lock.poll() is False

    # t3: sigue tecleando -> ancla None -> re-ancla a 200 -> candado activo.
    assert lock.poll() is True
