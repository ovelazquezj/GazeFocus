"""M7-AC-001 — Ventana de inactividad (SRS-07 §6 / SDD-M7 §2.2, §4.3).

Criterio: una pulsacion en t=0 mantiene poll()==True mientras t <= inactivity_ms;
en t > inactivity_ms sin nuevas pulsaciones, poll()==False. Verifica el borde <=
(en t == inactivity_s aun bloquea). Reloj inyectado + Win32 falso: sin teclado,
sin raton, sin ventanas reales (M7 es 100% testeable sin hardware).
"""

from __future__ import annotations

from activity.focus_lock import FocusLock


class FakeWin32:
    """Fachada Win32 falsa (datos en memoria). NO importa pywin32.

    ``down_keys``: VK 'fisicamente abajo' (modela GetAsyncKeyState bit alto).
    ``foreground``: hwnd que devuelve get_foreground_window.
    """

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
    """Reloj determinista: devuelve los timestamps de la lista, en orden."""

    def __init__(self, times):
        self._it = iter(times)

    def __call__(self):
        return next(self._it)


def test_ac001_inactivity_window_holds_then_expires():
    # 5 ticks: una pulsacion en t=0; sin teclas despues.
    clock = ListClock([0.0, 1.0, 1.9, 2.0, 2.1])
    win32 = FakeWin32(foreground=100)
    lock = FocusLock(inactivity_ms=2000.0, win32=win32, clock=clock)

    # t=0.0: tecla 'A' abajo -> idle->typing, ancla=100, candado activo.
    win32.down_keys = {0x41}  # 'A'
    assert lock.poll() is True

    # Sin mas teclas; dentro de la ventana (<= 2.0 s) el candado se mantiene.
    win32.down_keys = set()
    assert lock.poll() is True   # t=1.0
    assert lock.poll() is True   # t=1.9
    assert lock.poll() is True   # t=2.0 -> borde <= : AUN bloqueado

    # t=2.1 > 2.0: fuera de la ventana de inactividad -> libera.
    assert lock.poll() is False


def test_ac001_disabled_when_inactivity_non_positive():
    # inactivity_ms <= 0 desactiva el candado (poll() siempre False) aunque se
    # teclee sin parar (SDD-M7 §3.2 / D-default).
    clock = ListClock([0.0, 0.1, 0.2])
    win32 = FakeWin32(down_keys={0x41}, foreground=100)
    lock = FocusLock(inactivity_ms=0.0, win32=win32, clock=clock)

    assert [lock.poll() for _ in range(3)] == [False, False, False]
    # Nunca se consulta el foreground si el candado esta desactivado.
    assert win32.get_fg_calls == 0
