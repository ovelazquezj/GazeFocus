"""M7 / activity — Candado de foco por actividad de tecleo (FocusLock).

Evita que el foco cambie de monitor por la MIRADA mientras el usuario esta
TECLEANDO sobre la ventana que actualmente tiene el foco. Escenario objetivo
(multi-pantalla): el usuario escribe en la pantalla A y, sin dejar de teclear,
gira la cara hacia la pantalla B para leer; el foco NO debe seguir a la mirada.

M7 SOLO emite un candado (``poll() -> bool``): NO da foco a ventanas (eso es M5),
NO decide ``target_order`` (eso es M4), NO conoce la topologia (M2) ni la
calibracion (M3), NO escribe a disco y NO modifica el modulo critico M4. M6
consume el candado para SUPRIMIR la decision de foco mientras esta activo
(M6-RF-007, SDD-M6 activity addendum): mientras ``poll()`` devuelve True, M6 no
llama a ``decider.update`` ni a ``focus_monitor``, de modo que M4 no deriva su
decision con yaws "de lectura" y ``target_actual`` queda congelado.

Fuente de verdad:
  - spec/SRS-07-activity.md (v1.0) — M7-RF-001..006, M7-AC-001..005.
  - docs/sdd/SDD-M7.md (v1.0) — capas K->T->A, contrato, seam, mapeo AC->mock.
  - docs/adr/ADR-M7-001 — D-detect (sondeo GetAsyncKeyState, no hook), D-anchor
    (ancla por hwnd + liberar/re-anclar al clic), D-gate (congelar M4 en M6),
    D-clock (reloj monotonico inyectable), D-default (2000 ms, rango 1500-3000).

Decisiones de diseno aplicadas (no improvisadas):
  - D-detect: deteccion por SONDEO en el tick (``GetAsyncKeyState`` bit alto
    ``0x8000`` = tecla abajo AHORA), NO el bit bajo ``0x0001`` (poco fiable, MS
    docs). Sin message-pump ni hilo extra (ADR-M6-001 D-loop). Solo teclado: el
    conjunto por defecto excluye los codigos de boton de raton ``0x01-0x06``.
  - D-clock: reloj monotonico inyectable (default ``time.monotonic``), propio de
    M7 e independiente del reloj logico de M4 (= ``sample["ts"]``): mide recencia
    REAL de tecleo, correcto aunque el fps fluctue o la camara se detenga.
  - D-anchor: ancla = ``hwnd`` en primer plano capturado en la transicion
    idle->typing; ``locked`` mientras teclea y ``foreground == ancla``; liberar
    por inactividad o por ``foreground != ancla`` (clic), re-anclando luego.
  - Fail-open (SDD-M7 §7.3): ante error Win32 puntual, ``poll()`` degrada a
    False (sin candado); ante la duda, no secuestrar el foco del usuario.

Sin dependencias nuevas: solo stdlib (``time``) mas ``pywin32`` (ya presente por
M5), importado de forma PEREZOSA dentro de los metodos del seam (headless-safe).
"""

from __future__ import annotations

import time


# ---------------------------------------------------------------------------
# Defaults de produccion (SRS-07 §3/§9, ADR-M7-001 D-default)
# ---------------------------------------------------------------------------

# Ventana de inactividad por defecto en milisegundos (M7-RF-002). 2000 ms es el
# valor mas corroborado (pausa cognitiva en keystroke-logging + indicadores
# "escribiendo..." reales); rango recomendado 1500-3000, sesgo al alto por la
# asimetria de error (el falso negativo -foco cambia a media escritura- es el
# error grave). ``<= 0`` desactiva el candado (poll() siempre False).
DEFAULT_INACTIVITY_MS: float = 2000.0


def _build_default_typing_keys() -> tuple[int, ...]:
    """Conjunto por defecto de teclas (VK) que cuentan como "tecleo" (M7-RF-001).

    EXCLUYE deliberadamente los codigos de boton de raton ``VK_LBUTTON=0x01`` ..
    ``VK_XBUTTON2=0x06`` (solo teclado: el raton es un puntero visual, decision
    del dueno 2026-06-30). Tampoco incluye modificadores en solitario
    (Shift/Ctrl/Alt) para no marcar "tecleo" por un atajo o un modificador
    retenido. Base razonable de produccion de caracteres + edicion (SDD-M7 §3.4);
    es contrato CONFIGURABLE via ``key_codes`` del constructor.
    """
    keys: list[int] = []
    keys.extend(range(0x41, 0x5A + 1))   # A-Z
    keys.extend(range(0x30, 0x39 + 1))   # 0-9 (fila superior)
    keys.extend(range(0x60, 0x6F + 1))   # teclado numerico 0-9 y operadores
    keys.extend((0x20, 0x0D, 0x08, 0x09))  # SPACE, RETURN, BACK, TAB
    keys.extend(range(0xBA, 0xC0 + 1))   # OEM_1.. (; = , - . / `)
    keys.extend(range(0xDB, 0xDF + 1))   # OEM_4.. ([ \ ] ')
    return tuple(keys)


# Conjunto por defecto (tupla inmutable). Invariante: ningun codigo de raton
# (0x01-0x06) esta presente (verificado en M7-AC-004).
DEFAULT_TYPING_KEYS: tuple[int, ...] = _build_default_typing_keys()

# Bit alto de GetAsyncKeyState: tecla pulsada AHORA (estado actual). Se usa este
# y NO el bit bajo 0x0001 ("pulsada desde la ultima consulta"), poco fiable.
_KEY_DOWN_BIT: int = 0x8000


# ---------------------------------------------------------------------------
# Seam Win32 inyectable — Win32Facade / PROD_WIN32 (SDD-M7 §4, patron de M5)
# ---------------------------------------------------------------------------

class Win32Facade:
    """Frontera Win32 de produccion: expone las DOS primitivas que M7 usa.

    Cada metodo hace un import PEREZOSO de pywin32, de modo que importar este
    modulo y construir ``Win32Facade()`` NO tocan el SO: las llamadas a pywin32
    ocurren solo al INVOCAR un metodo. Los tests inyectan una fachada falsa (datos
    en memoria) y nunca importan pywin32 (SDD-M7 §4.3, igual que M5).
    """

    def any_key_down(self, key_codes) -> bool:
        """True si ALGUNA tecla de ``key_codes`` esta pulsada ahora (bit alto).

        Colapsa el escaneo de N teclas en una sola llamada del seam. Usa el bit
        alto ``0x8000`` de ``GetAsyncKeyState`` (tecla abajo). ``GetAsyncKeyState``
        devuelve un SHORT con signo; el enmascarado ``& 0x8000`` es correcto en
        Python con el valor con o sin signo.
        """
        import win32api

        for vk in key_codes:
            if win32api.GetAsyncKeyState(vk) & _KEY_DOWN_BIT:
                return True
        return False

    def get_foreground_window(self) -> int:
        """``win32gui.GetForegroundWindow()`` -> hwnd (0 si no hay ninguna)."""
        import win32gui

        return win32gui.GetForegroundWindow()


# Default de produccion: construir la fachada NO importa pywin32 (imports
# perezosos en cada metodo), por lo que esta linea es headless-safe.
PROD_WIN32 = Win32Facade()


# ---------------------------------------------------------------------------
# Componente publico — FocusLock (contrato SRS-07 §3 / SDD-M7 §3.1)
# ---------------------------------------------------------------------------

class FocusLock:
    """Candado de foco por tecleo (M7). ``poll()`` devuelve si el foco esta bloqueado.

    Mantiene TODO su estado interno (ultima marca de tecleo + ancla); no hay
    estado global mutable. Es una funcion de estado puro sobre la secuencia de
    ticks: no arranca hilos, no toca disco y no actua sobre ventanas. Determinista
    respecto a ``(clock, any_key_down, get_foreground_window)`` inyectados
    (M7-AC-005).
    """

    def __init__(
        self,
        inactivity_ms: float = DEFAULT_INACTIVITY_MS,
        *,
        win32=PROD_WIN32,
        clock=None,
        key_codes=None,
    ) -> None:
        """Construye el candado.

        Args:
            inactivity_ms: ventana de inactividad en MILISEGUNDOS (M7-RF-002).
                Default 2000. Internamente se convierte a segundos. ``<= 0``
                desactiva el candado (``poll()`` siempre False). Un valor no
                numerico cae al default (saneamiento, precedente de M1).
            win32: frontera Win32 inyectable (seam). Default ``PROD_WIN32``.
            clock: callable ``() -> float`` (reloj monotonico). ``None`` ->
                ``time.monotonic`` de produccion (centinela, ADR-M7-001 D-clock).
            key_codes: secuencia de VK que cuentan como tecleo. ``None`` ->
                ``DEFAULT_TYPING_KEYS`` (solo teclado, excluye raton; §3.4).
        """
        try:
            self._inactivity_s: float = float(inactivity_ms) / 1000.0
        except (TypeError, ValueError):
            self._inactivity_s = DEFAULT_INACTIVITY_MS / 1000.0

        self._win32 = win32
        # Centinela None -> reloj monotonico de produccion (independiente del
        # reloj logico de M4; D-clock).
        self._clock = clock if clock is not None else time.monotonic
        self._key_codes: tuple[int, ...] = (
            tuple(key_codes) if key_codes is not None else DEFAULT_TYPING_KEYS
        )

        # Estado mutable minimo (SDD-M7 §3.5).
        self._last_key_ts = None   # marca (reloj) de la ultima pulsacion vista
        self._anchor = None        # hwnd anclado mientras hay candado

    def poll(self) -> bool:
        """Avanza un tick y devuelve True si el foco esta BLOQUEADO (M6 debe suprimir).

        Orden K -> T -> A (SDD-M7 §2, §3.5):
          (K) leer reloj + actividad de teclado (solo teclado);
          (T) ventana de inactividad: "tecleando" si la ultima pulsacion fue
              hace <= inactivity_s;
          (A) ancla: capturar el foreground en idle->typing; mantener mientras
              foreground == ancla; liberar (y re-anclar luego) si cambia (clic).

        Fail-open: una excepcion Win32 puntual degrada a False (sin candado), no
        se propaga (SDD-M7 §7.3).
        """
        # (K) Reloj. Si el reloj inyectado fallara, no bloquear.
        try:
            now = float(self._clock())
        except Exception:
            return False

        # (K) Deteccion de teclado (solo teclado). Fail-open: error -> sin actividad.
        try:
            key_down = bool(self._win32.any_key_down(self._key_codes))
        except Exception:
            key_down = False
        if key_down:
            self._last_key_ts = now

        # inactivity_s <= 0 desactiva el candado sin ramas especiales aguas abajo.
        if self._inactivity_s <= 0.0:
            self._anchor = None
            return False

        # (T) Ventana de inactividad (comparacion <= no estricta, coherente con el
        # borde de M7-AC-001).
        typing = (
            self._last_key_ts is not None
            and (now - self._last_key_ts) <= self._inactivity_s
        )
        if not typing:
            self._anchor = None
            return False

        # (A) Ancla + foreground. Solo se consulta el foreground si hay tecleo.
        try:
            fg = self._win32.get_foreground_window()
        except Exception:
            return False

        if self._anchor is None:
            # Transicion idle->typing: anclar a la ventana donde empieza a teclear.
            self._anchor = fg
            return True
        if fg == self._anchor:
            # Sigue tecleando sobre la ventana anclada: candado activo.
            return True
        # fg != ancla: el usuario cambio de ventana (clic). Liberar (M7-RF-004b) y
        # limpiar el ancla; si sigue tecleando, el proximo tick re-ancla a fg.
        self._anchor = None
        return False
