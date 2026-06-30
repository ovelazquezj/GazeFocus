"""M7-AC-004 — Solo teclado (SRS-07 §6 / SDD-M7 §2.1, §3.4).

Criterio: la actividad de RATON nunca activa el candado. Dos verificaciones:
  (1) invariante estatico: ningun codigo de boton de raton (0x01-0x06) esta en
      DEFAULT_TYPING_KEYS;
  (2) con botones de raton 'abajo' pero ninguna tecla, poll() == False siempre, y
      ni siquiera se consulta el foreground (la tuberia corta en "no hay tecleo").
Headless.
"""

from __future__ import annotations

from activity.focus_lock import DEFAULT_TYPING_KEYS, FocusLock

# Codigos de boton de raton (VK): LBUTTON..XBUTTON2.
MOUSE_VK = (0x01, 0x02, 0x03, 0x04, 0x05, 0x06)


class FakeWin32:
    def __init__(self, down_keys=(), foreground=0):
        self.down_keys = set(down_keys)
        self.foreground = foreground
        self.any_key_down_calls = 0
        self.get_fg_calls = 0

    def any_key_down(self, key_codes):
        # Modela GetAsyncKeyState: True si alguna tecla 'abajo' esta en el conjunto
        # consultado. Como FocusLock pasa su key_codes (solo teclado por defecto),
        # los botones de raton 'abajo' NO interseccionan con el conjunto.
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


def test_ac004_default_key_set_excludes_mouse_buttons():
    # Invariante de diseno: el conjunto por defecto es solo teclado.
    assert all(vk not in DEFAULT_TYPING_KEYS for vk in MOUSE_VK)


def test_ac004_mouse_activity_never_locks():
    clock = ListClock([0.0, 0.5, 1.0, 1.5, 2.0, 2.5])
    # Botones izquierdo y derecho del raton 'abajo' en todos los ticks; SIN teclas.
    win32 = FakeWin32(down_keys={0x01, 0x02}, foreground=100)
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=clock)  # default keys

    results = [lock.poll() for _ in range(6)]

    assert results == [False] * 6
    # Como nunca hay "tecleo", el candado jamas consulta el foreground.
    assert win32.get_fg_calls == 0
    assert win32.any_key_down_calls == 6
