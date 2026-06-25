"""Tests de aceptacion de M5 / actuator (SRS-05 §6, M5-AC-001..005) + extras.

Fuente de verdad: docs/sdd/SDD-M5.md (§1.3 tabla AC, §3 contrato, §4.3 mapeo
AC->mock, §6 validacion) y docs/adr/ADR-M5-001 (D1 seam, D2 filtros, D3
force_foreground). Conjunto de exclusion RATIFICADO 2026-06-25: WS_EX_TOOLWINDOW
+ WS_EX_NOACTIVATE + owner (GW_OWNER) + cloaked (DWM), mas filtros base (no
visible, minimizada, titulo vacio).

ALCANCE: este suite cubre UNICAMENTE la parte mockeada (M5-AC-001..005). El
cambio de foco REAL en Windows 11 (que ``_force_foreground`` venza el
foreground-lock) NO se prueba aqui: es validacion MANUAL del usuario (SDD-M5
§6.2). ``force_foreground`` se sustituye por un stub no-op; ningun test importa
pywin32 ni toca ventanas/monitores reales (seam Win32Facade, ADR D1).

Todo corre con datos en memoria: una ``FakeWin32`` (fachada falsa) y un
``get_monitors`` falso inyectados por los parametros keyword-only de las
funciones publicas (SDD-M5 §4.1).
"""

from __future__ import annotations

import pytest

from actuator.focus import (
    SW_SHOWMINIMIZED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    _enumerate_candidates,
    _select_window,
    focus_monitor,
    pick_window_for_monitor,
)

SW_SHOWNORMAL = 1  # win32con.SW_SHOWNORMAL (ventana normal, no minimizada).


# ---------------------------------------------------------------------------
# Fakes en memoria (SDD-M5 §4.3): NO importan pywin32, NO tocan hardware.
# ---------------------------------------------------------------------------


class FakeWindow:
    """Una ventana falsa con los atributos que consultan los filtros de Capa E.

    Defaults = ventana "limpia" que pasa TODOS los filtros (visible, normal,
    titulo no vacio, sin estilos excluidos, sin owner, no cloaked).
    """

    def __init__(
        self,
        hwnd,
        rect=(0, 0, 100, 100),
        visible=True,
        show_cmd=SW_SHOWNORMAL,
        title="App",
        ex_style=0,
        owner=0,
        cloaked=False,
    ):
        self.hwnd = hwnd
        self.rect = rect
        self.visible = visible
        self.show_cmd = show_cmd
        self.title = title
        self.ex_style = ex_style
        self.owner = owner
        self.cloaked = cloaked


class FakeWin32:
    """Fachada Win32 falsa (datos en memoria). Mapea 1:1 SDD-M5 §4.2.

    ``windows`` se entrega en orden de z-order (la MAS al frente PRIMERO), igual
    que ``EnumWindows`` (§3.6 -> el modulo asigna z_front = -index). ``foreground``
    es lo que devuelve ``get_foreground_window`` (control directo del exito/fallo
    de la activacion, M5-AC-004). ``force_foreground`` es un stub NO-OP que solo
    registra la llamada (NO ejecuta la mitigacion real, §6.2). ``raise_on_rect``
    es un conjunto de hwnds cuyo ``get_window_rect`` lanza (handle muerto, §7.6).
    """

    def __init__(self, windows, foreground=None, raise_on_rect=()):
        self._windows = list(windows)
        self._by_hwnd = {w.hwnd: w for w in windows}
        self.foreground = foreground
        self._raise_on_rect = set(raise_on_rect)
        self.set_foreground_calls = []
        self.force_foreground_calls = []

    # --- Capa E: enumeracion + filtros ---
    def enum_windows(self):
        return [w.hwnd for w in self._windows]

    def is_window_visible(self, hwnd):
        return self._by_hwnd[hwnd].visible

    def get_window_placement(self, hwnd):
        # pywin32 devuelve (flags, showCmd, ptMin, ptMax, rcNormal); showCmd=idx 1.
        return (0, self._by_hwnd[hwnd].show_cmd, (0, 0), (0, 0), (0, 0, 0, 0))

    def get_window_text(self, hwnd):
        return self._by_hwnd[hwnd].title

    def get_window_ex_style(self, hwnd):
        return self._by_hwnd[hwnd].ex_style

    def get_window_owner(self, hwnd):
        return self._by_hwnd[hwnd].owner

    def is_cloaked(self, hwnd):
        return self._by_hwnd[hwnd].cloaked

    def get_window_rect(self, hwnd):
        if hwnd in self._raise_on_rect:
            raise OSError("hwnd muerto (condicion de carrera, §7.6)")
        return self._by_hwnd[hwnd].rect

    # --- Capa A/V: activacion + verificacion ---
    def set_foreground_window(self, hwnd):
        self.set_foreground_calls.append(hwnd)
        return True

    def force_foreground(self, hwnd):
        # Stub NO-OP: registra pero NO ejecuta la mitigacion real (§6.2).
        self.force_foreground_calls.append(hwnd)
        return None

    def get_foreground_window(self):
        return self.foreground


def make_monitors(*rects):
    """Devuelve un ``get_monitors`` falso con ``order == indice`` (invariante M2)."""
    monitors = [
        {"id": i, "order": i, "rect": r, "is_primary": i == 0}
        for i, r in enumerate(rects)
    ]
    return lambda: monitors


# Dos monitores horizontales contiguos 1920x1080 (espacio de escritorio virtual).
MON0 = (0, 0, 1920, 1080)
MON1 = (1920, 0, 3840, 1080)


# ===========================================================================
# M5-AC-001 — pick por centro: la ventana centrada en el monitor objetivo gana.
# ===========================================================================


def test_ac001_pick_window_by_center():
    get_monitors = make_monitors(MON0, MON1)
    win_a = FakeWindow(1001, rect=(100, 100, 500, 500))     # centro (300,300) -> mon 0
    win_b = FakeWindow(1002, rect=(2000, 100, 2400, 500))   # centro (2200,300) -> mon 1
    win32 = FakeWin32([win_a, win_b])

    # pick(1) -> la hwnd de B (su centro cae en el rect del monitor 1).
    assert pick_window_for_monitor(1, win32=win32, get_monitors=get_monitors) == 1002
    # Y, simetrico, pick(0) -> A (refuerza que la seleccion es por pertenencia).
    assert pick_window_for_monitor(0, win32=win32, get_monitors=get_monitors) == 1001


# ===========================================================================
# M5-AC-002 — sin candidata -> focus_monitor False y set_foreground NO se llama.
# ===========================================================================


def test_ac002_no_window_enum_empty_returns_false_no_side_effect():
    get_monitors = make_monitors(MON0, MON1)
    win32 = FakeWin32([])  # enumeracion vacia

    assert focus_monitor(1, win32=win32, get_monitors=get_monitors) is False
    # La tuberia corta en 'pick' (hwnd None): NUNCA se intenta activar el foco.
    assert win32.set_foreground_calls == []
    assert win32.force_foreground_calls == []


def test_ac002_no_window_in_target_monitor_returns_false_no_side_effect():
    get_monitors = make_monitors(MON0, MON1)
    # Unica ventana centrada en monitor 0; el objetivo es el monitor 1 (vacio).
    win_a = FakeWindow(2001, rect=(100, 100, 500, 500))  # centro (300,300) -> mon 0
    win32 = FakeWin32([win_a])

    assert focus_monitor(1, win32=win32, get_monitors=get_monitors) is False
    assert win32.set_foreground_calls == []


# ===========================================================================
# M5-AC-003 — z-order: gana la de MAYOR z-order (mas al frente = primera de enum).
# ===========================================================================


def test_ac003_higher_zorder_wins_over_larger_area():
    get_monitors = make_monitors(MON0)
    # 'front' es pequena (area de interseccion menor); 'back' es enorme (area
    # mayor). Ambas con centro en el monitor 0. z_front (clave PRIMARIA) manda
    # sobre el area (solo desempate), asi que la entregada PRIMERO debe ganar
    # aunque tenga menos area (prueba la primacia del z-order, §3.3).
    front = FakeWindow(3001, rect=(100, 100, 300, 300))     # centro (200,200)
    back = FakeWindow(3002, rect=(400, 400, 1400, 1400))    # centro (900,900), area >>

    # Entrega [front, back]: gana 'front' (z_front=0 > z_front=-1) pese a menos area.
    win32 = FakeWin32([front, back])
    assert pick_window_for_monitor(0, win32=win32, get_monitors=get_monitors) == 3001

    # Robustez/direccion del z-order: invertir la entrega invierte el ganador.
    win32_rev = FakeWin32([back, front])
    assert pick_window_for_monitor(0, win32=win32_rev, get_monitors=get_monitors) == 3002


# ===========================================================================
# M5-AC-004 — verificacion de foco: exito -> True, fallo -> False.
# ===========================================================================


def test_ac004_focus_success_when_foreground_matches_target():
    get_monitors = make_monitors(MON0)
    win = FakeWindow(4001, rect=(100, 100, 500, 500))  # centro (300,300) -> mon 0
    # get_foreground_window devuelve la hwnd objetivo: la activacion "pego".
    win32 = FakeWin32([win], foreground=4001)

    assert focus_monitor(0, win32=win32, get_monitors=get_monitors) is True
    # La Capa A si se ejecuto (set + force sobre la hwnd elegida)...
    assert win32.set_foreground_calls == [4001]
    assert win32.force_foreground_calls == [4001]  # mitigacion invocada (stub no-op)


def test_ac004_focus_failure_when_foreground_is_other_window():
    get_monitors = make_monitors(MON0)
    win = FakeWindow(4001, rect=(100, 100, 500, 500))
    # get_foreground_window devuelve OTRA hwnd: modela la restriccion de Win11
    # (la activacion no "pego"). La Capa V es el arbitro -> False.
    win32 = FakeWin32([win], foreground=9999)

    assert focus_monitor(0, win32=win32, get_monitors=get_monitors) is False
    assert win32.set_foreground_calls == [4001]  # si se intento activar


def test_ac004_focus_failure_when_no_foreground():
    get_monitors = make_monitors(MON0)
    win = FakeWindow(4001, rect=(100, 100, 500, 500))
    # foreground None (equivalente a 0 / sin ventana en primer plano) -> False.
    win32 = FakeWin32([win], foreground=None)

    assert focus_monitor(0, win32=win32, get_monitors=get_monitors) is False


# ===========================================================================
# M5-AC-005 — filtros: una ventana excluida por CADA categoria + una limpia.
# Conjunto ratificado: titulo vacio, minimizada, oculta, WS_EX_TOOLWINDOW,
# WS_EX_NOACTIVATE, owner != 0, cloaked. Solo la limpia sobrevive y se elige.
# ===========================================================================


def test_ac005_all_exclusion_categories_filtered_only_clean_survives():
    get_monitors = make_monitors(MON0)
    rect = (100, 100, 500, 500)  # centro (300,300) -> mon 0, identico para todas

    # Todas centradas en el MISMO monitor. La limpia va la ULTIMA en z-order
    # (z_front mas bajo): si CUALQUIER excluida se colara como candidata, ganaria
    # por z-order sobre la limpia. Que gane la limpia prueba que ninguna se colo.
    empty_title = FakeWindow(5001, rect=rect, title="   ")            # titulo vacio (strip)
    minimized = FakeWindow(5002, rect=rect, show_cmd=SW_SHOWMINIMIZED)  # minimizada
    hidden = FakeWindow(5003, rect=rect, visible=False)               # no visible
    toolwin = FakeWindow(5004, rect=rect, ex_style=WS_EX_TOOLWINDOW)  # tool-window
    noactivate = FakeWindow(5005, rect=rect, ex_style=WS_EX_NOACTIVATE)  # no activable
    owned = FakeWindow(5006, rect=rect, owner=42)                     # owner != 0
    cloaked = FakeWindow(5007, rect=rect, cloaked=True)               # cloaked (DWM)
    clean = FakeWindow(5008, rect=rect)                               # LIMPIA (al fondo)

    windows = [empty_title, minimized, hidden, toolwin, noactivate, owned, cloaked, clean]
    win32 = FakeWin32(windows)

    # White-box (Capa E): solo la limpia sobrevive como WinCand; las 7 excluidas
    # NUNCA aparecen como candidatas (SDD-M5 §3.5 / §4.3 M5-AC-005).
    cands = _enumerate_candidates(win32)
    assert [c["hwnd"] for c in cands] == [5008]

    # Y, en consecuencia, la seleccion devuelve la limpia.
    assert pick_window_for_monitor(0, win32=win32, get_monitors=get_monitors) == 5008


# ===========================================================================
# EXTRA-001 — pertenencia half-open en el borde (§3.4): centro exactamente en R
# pertenece al monitor de la DERECHA, no a este. Evita doble pertenencia.
# ===========================================================================


def test_extra001_halfopen_center_on_boundary_belongs_to_right_monitor():
    get_monitors = make_monitors(MON0, MON1)
    # rect (1820,100,2020,500) -> center_x = (1820+2020)//2 = 1920 (= frontera R de
    # mon0 / L de mon1), center_y = 300.
    win = FakeWindow(6001, rect=(1820, 100, 2020, 500))
    win32 = FakeWin32([win])

    # En mon0, R=1920 es EXCLUSIVO: 1920 < 1920 es falso -> NO candidata -> None.
    assert pick_window_for_monitor(0, win32=win32, get_monitors=get_monitors) is None
    # En mon1, L=1920 es INCLUSIVO: 1920 <= 1920 -> pertenece -> se elige.
    assert pick_window_for_monitor(1, win32=win32, get_monitors=get_monitors) == 6001


# ===========================================================================
# EXTRA-002 — desempate por area (§3.3): con z_front IGUAL (caso teorico que el
# SRS nombra), gana la de mayor area de interseccion. Se prueba Capa S pura
# directamente (la tuberia normal nunca empata z_front por ser indices distintos).
# ===========================================================================


def _cand(hwnd, rect, z_front):
    left, top, right, bottom = rect
    return {
        "hwnd": hwnd,
        "rect": rect,
        "center_x": (left + right) // 2,
        "center_y": (top + bottom) // 2,
        "z_front": z_front,
    }


def test_extra002_intersection_area_tiebreak_on_equal_zorder():
    monitor_rect = (0, 0, 1000, 1000)
    # Mismo z_front (empate): el desempate es por area de interseccion.
    small = _cand(7001, (0, 0, 100, 100), z_front=0)    # area 10000
    large = _cand(7002, (0, 0, 500, 500), z_front=0)    # area 250000

    assert _select_window(monitor_rect, [small, large]) == 7002
    # Intercambiar quien tiene mas area invierte el ganador (confirma el criterio).
    small2 = _cand(7003, (0, 0, 100, 100), z_front=0)
    large2 = _cand(7004, (0, 0, 800, 800), z_front=0)   # area 640000
    assert _select_window(monitor_rect, [small2, large2]) == 7004


# ===========================================================================
# EXTRA-003 — target_order inexistente en get_monitors (§7.5): pick None,
# focus False, sin lanzar y sin efectos secundarios.
# ===========================================================================


def test_extra003_absent_target_order_pick_none_focus_false():
    get_monitors = make_monitors(MON0, MON1)  # solo orders 0 y 1
    win = FakeWindow(8001, rect=(100, 100, 500, 500))
    win32 = FakeWin32([win], foreground=8001)

    # order 5 no existe -> Capa R devuelve None -> pick None / focus False.
    assert pick_window_for_monitor(5, win32=win32, get_monitors=get_monitors) is None
    assert focus_monitor(5, win32=win32, get_monitors=get_monitors) is False
    assert win32.set_foreground_calls == []  # nunca se intenta activar


# ===========================================================================
# EXTRA-004 — handle muerto (§7.6): una primitiva por-ventana que lanza sobre UN
# hwnd descarta SOLO esa ventana; la actuacion continua con el resto.
# ===========================================================================


def test_extra004_dead_handle_drops_only_that_window():
    get_monitors = make_monitors(MON0)
    dead = FakeWindow(9001, rect=(100, 100, 300, 300))   # front; su get_window_rect lanza
    alive = FakeWindow(9002, rect=(400, 400, 800, 800))  # back, limpia

    # Control: SIN excepcion, gana 'dead' por ser la mas al frente (z_front 0).
    ctrl = FakeWin32([dead, alive])
    assert pick_window_for_monitor(0, win32=ctrl, get_monitors=get_monitors) == 9001

    # Con get_window_rect lanzando sobre 'dead': se descarta SOLO esa ventana y
    # la tuberia continua -> gana 'alive'. No se aborta toda la actuacion.
    win32 = FakeWin32([dead, alive], raise_on_rect={9001})
    assert pick_window_for_monitor(0, win32=win32, get_monitors=get_monitors) == 9002
