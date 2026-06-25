"""M5 / actuator — Actuador de foco Win32.

Dado un ``target_order`` (el que decide M4 en un ``FocusEvent``), identifica la
ventana de aplicacion desplegada en ese monitor y le da el foco de entrada,
manejando la restriccion de Windows 11 sobre ``SetForegroundWindow`` desde un
proceso en background. M5 SOLO ejecuta: no decide cuando cambiar el foco (eso es
M4), no minimiza, no mueve ni cierra ventanas; SOLO activa (SRS-05 §5).

Fuente de verdad:
  - spec/SRS-05-actuator.md (v1.0)
  - docs/sdd/SDD-M5.md (v1.0) — tuberia de 5 capas R->E->S->A->V, seam, contrato.
  - docs/adr/ADR-M5-001 — D1 (forma del seam Win32Facade), D2 (criterio de
    filtros), D3 (estrategia de _force_foreground aislada).

Arquitectura: tuberia de CINCO capas con responsabilidades disjuntas (SDD-M5 §2).
Solo las capas [Win32] tocan pywin32/M2 y lo hacen a traves del seam inyectable
``Win32Facade`` (§4); el resto es logica pura.

  Capa R  ``_resolve_monitor_rect``   [Win32->M2]  rect del monitor objetivo.
  Capa E  ``_enumerate_candidates``   [Win32]      EnumWindows + filtros -> WinCand.
  Capa S  ``_select_window``          (pura)       z-order + centro -> hwnd|None.
  Capa A  set_foreground + force_foreground         activa el foco.    [Win32, FRAGIL]
  Capa V  get_foreground_window == hwnd             verifica el foco.  [Win32]

  ``pick_window_for_monitor`` = R -> E -> S (puro de efectos; solo lee).
  ``focus_monitor``           = pick + A -> V (unica funcion con efecto secundario).

Aislamiento de la fragilidad (M5-RF-006, §5, ADR D3): TODA la mitigacion del
foreground-lock de Windows 11 vive en una unica funcion ``_force_foreground``,
expuesta por la fachada como ``force_foreground`` para poder stubbearla en CI. El
resto del modulo (R/E/S/V) no contiene una sola linea de mitigacion. El exito NO
se asume: la Capa V (``GetForegroundWindow``) es el arbitro final; si la
mitigacion no logra el foco, ``focus_monitor`` devuelve False limpiamente
(M5-RF-005) y el sistema degrada con gracia (§5.4).

DPI (decision ratificada 2026-06-25, SDD-M5 §7.4): M5 NO declara el DPI-awareness
del proceso. El proceso se declara Per-Monitor-V2 en el ARRANQUE como
responsabilidad de M6 (via ctypes), no de M5. M5 asume que ``get_monitors()`` (M2)
y ``GetWindowRect`` comparten un mismo espacio fisico de coordenadas porque M6 lo
garantizo al arrancar. Este modulo es DPI-free.

Seam (§4, M2 precedente): importar este modulo e inyectar un ``win32`` falso NO
requiere tocar ventanas reales ni enumerar nada. Las llamadas a pywin32 de
produccion ocurren SOLO cuando se INVOCA un metodo de la fachada, nunca al importar
el modulo ni al construir ``Win32Facade`` (imports perezosos, igual que M2).
"""

from __future__ import annotations

# M5 consume M2 por su seam ya establecido. Importar topology NO toca pywin32:
# su dependencia de pywin32 esta confinada en _enumerate_raw_monitors (import
# local), por lo que este import es headless-safe (SDD-M2 §2.1).
from monitors.topology import get_monitors

# ---------------------------------------------------------------------------
# Constantes Win32 (valores estables del SDK). Se replican como literales para
# NO importar win32con al cargar el modulo: el seam debe importar limpio y
# headless. pywin32/win32con se importan de forma perezosa dentro de los metodos
# del Win32Facade y de _force_foreground.
# ---------------------------------------------------------------------------
SW_SHOWMINIMIZED = 2            # win32con.SW_SHOWMINIMIZED (ventana minimizada).
WS_EX_TOOLWINDOW = 0x00000080   # win32con.WS_EX_TOOLWINDOW (ventana de herramienta).
WS_EX_NOACTIVATE = 0x08000000   # win32con.WS_EX_NOACTIVATE (ventana no activable).


# ---------------------------------------------------------------------------
# Capa R — Resolver el rect del monitor objetivo (M5-RF-001, §2.1, §3.2)
# ---------------------------------------------------------------------------

def _resolve_monitor_rect(target_order, _get_monitors):
    """Devuelve ``rect = (l, t, r, b)`` del monitor cuyo ``order == target_order``.

    Llama a ``get_monitors()`` (M2) y localiza el ``Monitor`` por su ``order``
    (consumidor canonico por order, SDD-M2 §5.4). Si NO existe un monitor con ese
    order (p.ej. se desconecto entre la decision de M4 y la actuacion de M5),
    devuelve ``None``: la tuberia corta en seco (pick -> None, focus -> False) sin
    lanzar error (§7.5, M5-RF-004). No ordena ni normaliza: confia en M2.
    """
    for monitor in _get_monitors():
        if monitor["order"] == target_order:
            return monitor["rect"]
    return None


# ---------------------------------------------------------------------------
# Capa E — Enumerar y filtrar ventanas top-level visibles (M5-RF-002, §2.2)
# ---------------------------------------------------------------------------

def _show_cmd(placement):
    """Extrae ``showCmd`` del resultado de ``GetWindowPlacement``.

    pywin32 devuelve una tupla ``(flags, showCmd, ptMin, ptMax, rcNormal)`` donde
    el indice 1 es ``showCmd``. Se acepta tambien un objeto/namedtuple con
    atributo ``.showCmd`` (notacion usada por el SDD-M5 §2.2 y por mocks) para ser
    robusto a la representacion del seam.
    """
    show = getattr(placement, "showCmd", None)
    if show is not None:
        return show
    return placement[1]


def _enumerate_candidates(win32):
    """Enumera ventanas top-level y aplica los filtros de candidatura (Capa E).

    Recorre ``win32.enum_windows()`` (entregadas en orden de z-order, la mas al
    frente primero, §3.6) y, por cada hwnd, aplica los filtros consultando la
    fachada (ADR D2, §2.2):
      - visible (``is_window_visible``),
      - NO minimizada (``get_window_placement().showCmd != SW_SHOWMINIMIZED``;
        se usa GetWindowPlacement, NO IsIconic, por exigencia de SRS-05 §2),
      - titulo no vacio tras ``strip`` (``get_window_text``),
      - NO ``WS_EX_TOOLWINDOW`` ni ``WS_EX_NOACTIVATE`` (``get_window_ex_style``,
        consultado UNA vez y testeando ambos bits),
      - NO owned (``get_window_owner(hwnd) != 0`` via GW_OWNER; opcional: solo si
        la fachada expone el metodo),
      - NO cloaked (``is_cloaked``, via DWM; opcional: solo si la fachada expone el
        metodo).

    Conjunto de exclusion RATIFICADO 2026-06-25 (checkpoint del orquestador,
    resuelve la laguna SRS-05 §7.1 / ADR-M5-001 D2): WS_EX_TOOLWINDOW + cloaked +
    owner (GW_OWNER) + WS_EX_NOACTIVATE.

    Cada superviviente se materializa como ``WinCand`` (forma SDD-M5 §3.5):
    ``{hwnd, rect=(l,t,r,b), center_x, center_y, z_front}`` con ``z_front = -i``
    (i = indice de entrega de EnumWindows; mayor = mas al frente, §3.6).

    Manejo de handles muertos (§7.6): si CUALQUIER primitiva por-ventana falla
    sobre un hwnd concreto (la ventana se cerro entre EnumWindows y la consulta),
    se descarta ESA ventana (no es candidata) y se continua; NUNCA se aborta toda
    la actuacion. No se silencian errores de programacion: solo condiciones de
    carrera esperables sobre handles.
    """
    # Primitivas opcionales del conjunto ratificado (§7.1, ADR D2): la fachada de
    # produccion (PROD_WIN32) las implementa, asi que en produccion SIEMPRE se
    # aplican; las fachadas falsas parciales que no las exponen simplemente no
    # disparan ese filtro (getattr-opcional, igual patron que is_cloaked).
    is_cloaked = getattr(win32, "is_cloaked", None)
    get_window_owner = getattr(win32, "get_window_owner", None)
    candidates = []
    for index, hwnd in enumerate(win32.enum_windows()):
        try:
            if not win32.is_window_visible(hwnd):
                continue
            if _show_cmd(win32.get_window_placement(hwnd)) == SW_SHOWMINIMIZED:
                continue
            if not win32.get_window_text(hwnd).strip():
                continue
            # ex_style se consulta UNA vez y se testean ambos bits del conjunto
            # ratificado: WS_EX_TOOLWINDOW (herramienta) y WS_EX_NOACTIVATE (no
            # activable por el usuario).
            ex_style = win32.get_window_ex_style(hwnd)
            if ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
                continue
            if get_window_owner is not None and get_window_owner(hwnd) != 0:
                continue
            if is_cloaked is not None and is_cloaked(hwnd):
                continue
            left, top, right, bottom = win32.get_window_rect(hwnd)
        except Exception:
            # §7.6: hwnd muerto/condicion de carrera -> descartar esta ventana.
            continue
        candidates.append(
            {
                "hwnd": hwnd,
                "rect": (left, top, right, bottom),
                "center_x": (left + right) // 2,
                "center_y": (top + bottom) // 2,
                "z_front": -index,
            }
        )
    return candidates


# ---------------------------------------------------------------------------
# Capa S — Seleccionar la ventana objetivo (M5-RF-003, §2.3, §3.3) — LOGICA PURA
# ---------------------------------------------------------------------------

def _intersection_area(a, b):
    """Area del solape de dos RECT con semantica Win32 (right/bottom exclusivos).

    Devuelve 0 si no solapan. Ancho = ``min(rights) - max(lefts)`` (sin +1, por
    ser exclusivos); analogamente el alto.
    """
    a_left, a_top, a_right, a_bottom = a
    b_left, b_top, b_right, b_bottom = b
    width = min(a_right, b_right) - max(a_left, b_left)
    height = min(a_bottom, b_bottom) - max(a_top, b_top)
    if width <= 0 or height <= 0:
        return 0
    return width * height


def _select_window(rect, candidates):
    """Elige la hwnd objetivo entre los candidatos (Capa S, deterministe).

    1. Primario: entre las candidatas cuyo CENTRO cae en el rect del monitor
       (semantica half-open Win32: ``L <= cx < R`` y ``T <= cy < B``,
       right/bottom exclusivos, §3.4), elegir la de MAYOR z-order (mas al frente).
    2. Desempate: mayor area de interseccion con el rect del monitor (§3.3).
    3. Si ninguna candidata tiene su centro en el rect -> ``None`` (NO se cae a
       "mayor interseccion" como criterio primario; el centro es el primario que
       fija M5-RF-003).

    Para los mismos ``candidates`` y ``rect`` produce siempre la misma hwnd.
    """
    left, top, right, bottom = rect
    in_monitor = [
        cand
        for cand in candidates
        if left <= cand["center_x"] < right and top <= cand["center_y"] < bottom
    ]
    if not in_monitor:
        return None
    best = max(
        in_monitor,
        key=lambda cand: (cand["z_front"], _intersection_area(cand["rect"], rect)),
    )
    return best["hwnd"]


# ---------------------------------------------------------------------------
# Capa A — Activar  +  Capa V — Verificar (M5-RF-005, §2.4)
# ---------------------------------------------------------------------------

def _activate_and_verify(win32, hwnd):
    """Activa el foco sobre ``hwnd`` (Capa A) y verifica el resultado (Capa V).

    Capa A: ``set_foreground_window(hwnd)`` y, envuelta, la mitigacion aislada
    ``force_foreground(hwnd)`` (§5). El valor de retorno de SetForegroundWindow NO
    se considera prueba de exito (en Windows 11 puede "tener exito" sin activar).

    Capa V: ``get_foreground_window() == hwnd`` es el ARBITRO final (M5-RF-005);
    devuelve True solo si coinciden.

    Degradacion (§7.6, §5.4): una excepcion Win32 sobre una hwnd ya muerta en A/V
    degrada a ``False`` limpiamente (sin crash); la verificacion fallaria igual.
    M6 registra ese False (SRS-06 M6-RF-004).
    """
    try:
        win32.set_foreground_window(hwnd)           # Capa A.
        win32.force_foreground(hwnd)                # Capa A: mitigacion aislada (§5).
        return win32.get_foreground_window() == hwnd  # Capa V: arbitro (§2.4).
    except Exception:
        return False


# ---------------------------------------------------------------------------
# _force_foreground — la parte FRAGIL, AISLADA (M5-RF-006, §5, ADR D3)
# ---------------------------------------------------------------------------
# Variante de ultimo recurso (§5.3 paso 3, ADR D3): inyectar una pulsacion de
# tecla de sistema (ALT down/up) para desbloquear el foreground-lock del SO. Es la
# mas intrusiva y fragil; queda DESACTIVADA POR DEFECTO. Por defecto solo estan
# activas (1) AttachThreadInput y (2) el refuerzo de z-order. Se habilita SOLO si
# (1)+(2) no bastan en la maquina objetivo, ajustando empiricamente este flag.
_FORCE_FOREGROUND_USE_ALT_KEY = False


def _force_foreground(hwnd):
    """Mitigacion del foreground-lock de Windows 11 (TODA la fragilidad, AISLADA).

    Windows 11 bloquea que un proceso en background traiga una ventana al frente
    con ``SetForegroundWindow`` (solo parpadea el boton de la barra de tareas).
    GazeFocus corre en background, asi que cae siempre en el caso restringido.
    Esta funcion concentra la mitigacion para poder iterarla empiricamente (prueba
    MANUAL, §6) sin tocar la seleccion ni la verificacion (M5-RF-006, §5.4). Su
    exito NO se asume: la Capa V es el arbitro.

    Estrategia (§5.3, ADR D3), respetando "solo activar, no mover/redimensionar":
      1. PRIMARIA — AttachThreadInput: adjuntar la cola de entrada de NUESTRO hilo
         a la del hilo de la ventana en primer plano y, mientras estan adjuntos,
         llamar SetForegroundWindow. Se DESADJUNTA SIEMPRE en un ``finally``.
      2. Refuerzo de z-order: BringWindowToTop + SetWindowPos(HWND_TOP) con
         SWP_NOMOVE|SWP_NOSIZE (NO mueve ni redimensiona, SRS-05 §5).
      3. ULTIMO RECURSO (desactivado por defecto): secuencia de tecla de sistema
         (ALT down/up) antes de SetForegroundWindow (flag _FORCE..._ALT_KEY).

    Devuelve ``None``. Las excepciones se propagan al llamador (_activate_and_verify),
    que las degrada a ``False`` (§7.6); el ``finally`` garantiza el desadjunte.
    """
    import win32api
    import win32con
    import win32gui
    import win32process

    # (3) Variante de ultimo recurso, desactivada por defecto (§5.3 paso 3).
    if _FORCE_FOREGROUND_USE_ALT_KEY:
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)

    our_thread = win32api.GetCurrentThreadId()
    foreground = win32gui.GetForegroundWindow()
    foreground_thread = 0
    if foreground:
        # GetWindowThreadProcessId devuelve [threadId, processId]; indice 0 = tid.
        foreground_thread = win32process.GetWindowThreadProcessId(foreground)[0]

    attached = False
    try:
        # (1) Tecnica primaria: adjuntar la entrada para que el SO acepte el foco.
        if foreground_thread and foreground_thread != our_thread:
            win32process.AttachThreadInput(our_thread, foreground_thread, True)
            attached = True
        win32gui.SetForegroundWindow(hwnd)
        # (2) Refuerzo de z-order (no mueve ni redimensiona).
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOP,
            0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
        )
    finally:
        # Desadjuntar SIEMPRE (§5.3 paso 1), aunque algo haya fallado.
        if attached:
            win32process.AttachThreadInput(our_thread, foreground_thread, False)


# ---------------------------------------------------------------------------
# Seam Win32 inyectable — Win32Facade / PROD_WIN32 (§4, ADR D1)
# ---------------------------------------------------------------------------

class Win32Facade:
    """Frontera Win32 de produccion: expone las primitivas de SDD-M5 §4.2.

    Cada metodo hace un import PEREZOSO de pywin32 (patron del seam de M2), de modo
    que importar este modulo y construir ``Win32Facade()`` NO tocan ventanas
    reales ni enumeran nada: las llamadas a pywin32 ocurren solo al INVOCAR un
    metodo. Los tests inyectan una fachada falsa (datos en memoria) y nunca
    importan pywin32 (§4.3).
    """

    def enum_windows(self):
        """``win32gui.EnumWindows`` acumulando hwnds en orden de z-order (§3.6)."""
        import win32gui

        hwnds = []

        def _collect(hwnd, _lparam):
            hwnds.append(hwnd)
            return True

        win32gui.EnumWindows(_collect, None)
        return hwnds

    def is_window_visible(self, hwnd):
        import win32gui

        return bool(win32gui.IsWindowVisible(hwnd))

    def get_window_placement(self, hwnd):
        import win32gui

        return win32gui.GetWindowPlacement(hwnd)

    def get_window_text(self, hwnd):
        import win32gui

        return win32gui.GetWindowText(hwnd)

    def get_window_ex_style(self, hwnd):
        import win32con
        import win32gui

        return win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)

    def get_window_owner(self, hwnd):
        """``win32gui.GetWindow(hwnd, GW_OWNER)``; 0 si la ventana no tiene owner.

        Parte del conjunto de exclusion ratificado (§7.1, ADR D2): las ventanas
        con owner (dialogos/popups propiedad de otra ventana) se descartan en la
        Capa E.
        """
        import win32con
        import win32gui

        return win32gui.GetWindow(hwnd, win32con.GW_OWNER)

    def is_cloaked(self, hwnd):
        """Filtro recomendado: ventana cloaked (UWP fantasma) via DWM (ADR D2).

        pywin32 NO expone ``DwmGetWindowAttribute``, asi que se usa ``ctypes``
        (stdlib, permitido) contra ``dwmapi.dll`` con ``DWMWA_CLOAKED`` (14). NO es
        DPI (eso es M6, §7.4). Defensivo: cualquier fallo del DWM -> ``False`` (se
        trata como NO cloaked, no se descarta la ventana); los handles muertos los
        captura el resto de primitivas por-ventana de la Capa E (§7.6).
        """
        import ctypes
        from ctypes import wintypes

        dwmwa_cloaked = 14
        try:
            value = wintypes.DWORD(0)
            result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                dwmwa_cloaked,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if result != 0:
                return False
            return value.value != 0
        except Exception:
            return False

    def get_window_rect(self, hwnd):
        import win32gui

        return win32gui.GetWindowRect(hwnd)

    def set_foreground_window(self, hwnd):
        import win32gui

        return win32gui.SetForegroundWindow(hwnd)

    def get_foreground_window(self):
        import win32gui

        return win32gui.GetForegroundWindow()

    def force_foreground(self, hwnd):
        """Mitigacion del foreground-lock; delega en _force_foreground (§5)."""
        _force_foreground(hwnd)


# Default de produccion: construir la fachada NO importa pywin32 (imports
# perezosos en cada metodo), por lo que esta linea es headless-safe.
PROD_WIN32 = Win32Facade()


# ---------------------------------------------------------------------------
# Funciones publicas (contrato SRS-05 §3 / SDD-M5 §3.1, §4.1)
# ---------------------------------------------------------------------------

def pick_window_for_monitor(target_order, *, win32=PROD_WIN32, get_monitors=get_monitors):
    """Selecciona la ventana del monitor ``target_order`` SIN activar nada.

    Composicion ``R -> E -> S`` (puro de efectos: solo lee estado del SO). Devuelve
    la hwnd de la ventana de mayor z-order cuyo CENTRO cae en el rect del monitor
    (desempate por interseccion), o ``None`` si no existe ese monitor o no hay
    candidata (M5-RF-003/004, §2.5). No lanza ante esos casos: son resultados
    normales, no errores.

    ``win32`` y ``get_monitors`` son seams inyectables (default de produccion,
    ADR D1); de uso interno/test, los consumidores en produccion no los pasan.
    """
    rect = _resolve_monitor_rect(target_order, get_monitors)   # Capa R.
    if rect is None:
        return None
    candidates = _enumerate_candidates(win32)                  # Capa E.
    return _select_window(rect, candidates)                    # Capa S.


def focus_monitor(target_order, *, win32=PROD_WIN32, get_monitors=get_monitors):
    """Da el foco a la ventana del monitor ``target_order``; True si lo logro.

    Anhade ``A -> V`` sobre ``pick_window_for_monitor`` (§2.5):
      1. ``hwnd = pick_window_for_monitor(...)``.
      2. Si ``hwnd is None`` -> ``return False`` sin error (M5-RF-004; sin candidata
         o monitor inexistente, §7.5). NO se llama a set_foreground_window.
      3. Si no, Capa A (set_foreground_window + force_foreground) y Capa V
         (get_foreground_window == hwnd); devuelve el booleano de V (M5-RF-005).

    ``True`` si y solo si la ventana objetivo quedo efectivamente en primer plano.
    Es la UNICA funcion con efecto secundario (cambia el foco del SO).
    """
    hwnd = pick_window_for_monitor(target_order, win32=win32, get_monitors=get_monitors)
    if hwnd is None:
        return False
    return _activate_and_verify(win32, hwnd)
