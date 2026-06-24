"""M2 / monitors — Topologia dinamica de monitores en Windows 11.

Detecta en runtime la topologia real de monitores y la expone ordenada de
izquierda a derecha, sin hardcodear numero ni posicion de pantallas y sin
asumir que el portatil esta a la izquierda o el externo a la derecha.

Fuente de verdad:
  - spec/SRS-02-monitors.md (v1.0)
  - docs/sdd/SDD-M2.md (v1.0)
  - docs/adr/ADR-M2-001-seam-y-empates-left.md

Arquitectura de dos capas (SDD-M2 §2), con frontera en un seam inyectable:

  Capa A  ``_enumerate_raw_monitors()``  -> list[RawMonitor]
          Unica funcion que toca pywin32 (EnumDisplayMonitors + GetMonitorInfo).
          Es el seam: se sustituye por un mock en los tests (ADR-M2-001 D1).

  Capa B  ``_normalize_and_order(raw)``  -> list[Monitor]
          Logica pura, sin Win32. Normaliza tipos, ordena por (left, top,
          device) ascendente con sort estable (ADR-M2-001 D2), asigna order
          0..N-1 por posicion y un id estable derivado del device (D3).

  Orquestacion  ``get_monitors(_enumerator=...)``  -> list[Monitor]
          Re-consulta el estado en CADA llamada (sin cache, M2-RF-005).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Contrato de E/S (SDD-M2 §3, ADR-M2-001)
# ---------------------------------------------------------------------------

# Monitor: dict del contrato publico expuesto por get_monitors(). Forma exacta:
#   {
#       "id":         int,                          # id estable derivado del device
#       "rect":       (left, top, right, bottom),   # tuple[int,int,int,int], escritorio virtual
#       "is_primary": bool,                         # bool nativo (no int 0/1)
#       "order":      int,                          # indice izq->der, base 0 (0..N-1)
#   }
# right/bottom son exclusivos al estilo Win32 RECT (ancho = right - left).
Monitor = dict

# RawMonitor: frontera de datos entre Capa A y Capa B (ADR-M2-001 D1). Forma
# concreta = dict pequeno; contenido fijo:
#   {
#       "rect":       (left, top, right, bottom),   # del campo "Monitor" de GetMonitorInfo
#       "is_primary": bool,                         # (Flags & MONITORINFOF_PRIMARY) != 0
#       "device":     str,                          # del campo "Device" (para id estable)
#   }
RawMonitor = dict


# ---------------------------------------------------------------------------
# Capa A — Enumeracion Win32 (el SEAM; unica funcion que toca pywin32)
# ---------------------------------------------------------------------------

def _enumerate_raw_monitors() -> list[RawMonitor]:
    """Enumera los monitores activos via pywin32 y devuelve registros crudos.

    Es la UNICA funcion del modulo que importa y usa ``pywin32``. Invoca
    ``win32api.EnumDisplayMonitors()`` y, por cada handle de monitor, invoca
    ``win32api.GetMonitorInfo(hMonitor)`` para obtener su rectangulo completo en
    coordenadas del escritorio virtual, su flag de primario y su device.

    No ordena, no asigna ``order`` ni ``id``, no normaliza nada mas alla de
    aplanar el dict de pywin32 a la forma minima ``RawMonitor`` (SDD-M2 §2.1).

    Returns:
        Lista de ``RawMonitor`` (dict con claves ``rect``, ``is_primary``,
        ``device``), una por monitor activo reportado por el SO. Se expone tal
        cual lo reporta el SO: no se fabrican ni se filtran entradas (SDD-M2
        §6.3, §6.4 — propuesta neutral).

    Cumple M2-RF-001 (enumerar activos) y M2-RF-002 (rect virtual + is_primary).
    """
    # Import local: confina la dependencia de pywin32 a esta funcion (el seam).
    import win32api
    import win32con

    raw: list[RawMonitor] = []
    # EnumDisplayMonitors() devuelve una secuencia de tuplas, una por monitor:
    # (hMonitor, hdcMonitor, (l, t, r, b)). Solo se usa el handle; el rect
    # completo del monitor se toma de GetMonitorInfo (campo "Monitor"), no de la
    # tercera componente (que es el rect de interseccion del hdc).
    for handle, _hdc, _intersect_rect in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        left, top, right, bottom = info["Monitor"]
        flags = info["Flags"]
        is_primary = (flags & win32con.MONITORINFOF_PRIMARY) != 0
        raw.append(
            {
                "rect": (int(left), int(top), int(right), int(bottom)),
                "is_primary": bool(is_primary),
                "device": str(info["Device"]),
            }
        )
    return raw


# ---------------------------------------------------------------------------
# Capa B — Normalizacion y ordenamiento (logica pura, sin Win32)
# ---------------------------------------------------------------------------

def _id_from_device(device: str) -> int:
    """Deriva un ``id`` estable (int) a partir del string ``device`` (ADR D3).

    Estrategia determinista: si el device es de la forma ``\\\\.\\DISPLAYk`` (el
    caso normal en Windows), el ``id`` es el indice ``k``. Si no hay un sufijo
    numerico parseable, se cae a un hash estable de la cadena (FNV-1a de 32 bits)
    para garantizar un mapeo determinista y reproducible entre llamadas y
    sesiones, sin depender del ``hash()`` builtin (aleatorizado por proceso).

    No se usa ``order`` como id (cambiaria al reconfigurar) ni el ``hMonitor``
    crudo (handle volatil entre sesiones).
    """
    # Sufijo numerico final del device (p.ej. "\\.\DISPLAY1" -> 1).
    tail = []
    for ch in reversed(device):
        if ch.isdigit():
            tail.append(ch)
        else:
            break
    if tail:
        return int("".join(reversed(tail)))

    # Fallback determinista: FNV-1a 32-bit sobre los bytes UTF-8 del device.
    h = 0x811C9DC5
    for byte in device.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _normalize_and_order(raw: list[RawMonitor]) -> list[Monitor]:
    """Transforma registros crudos en la ``list[Monitor]`` del contrato.

    Logica pura, sin ninguna llamada a Win32. Pasos (SDD-M2 §5.3, §5.4):
      1. Normaliza tipos: rect a tuple[int x4], is_primary a bool nativo,
         device a str.
      2. Ordena por clave compuesta ``(left, top, device)`` ascendente con sort
         estable (Timsort), garantizando orden total y determinista incluso ante
         empates en ``left`` (topologias apiladas) o ``(left, top)`` (ADR D2).
      3. Asigna ``order = i`` por posicion -> conjunto {0..N-1} sin huecos y
         ``lista[i]["order"] == i``.
      4. Asigna ``id`` estable derivado del device (ADR D3).

    Cumple M2-RF-003 (orden + order) y M2-RF-004 (N>=1, incluido N=1). Soporta
    coordenadas ``left`` negativas (monitor a la izquierda del primario) sin
    asumir posiciones.
    """
    # Normalizacion de tipos (no se confia en que el enumerador inyectado ya los
    # entregue normalizados; se hace explicito para cumplir el contrato §3.1).
    normalized: list[tuple[tuple[int, int, int, int], bool, str]] = []
    for rec in raw:
        left, top, right, bottom = rec["rect"]
        rect = (int(left), int(top), int(right), int(bottom))
        is_primary = bool(rec["is_primary"])
        device = str(rec["device"])
        normalized.append((rect, is_primary, device))

    # Orden total y determinista por (left, top, device) ascendente (ADR D2).
    # sorted() es estable (Timsort): preserva el orden de entrada ante empates
    # residuales como red de seguridad.
    normalized.sort(key=lambda item: (item[0][0], item[0][1], item[2]))

    monitors: list[Monitor] = []
    for order, (rect, is_primary, device) in enumerate(normalized):
        monitors.append(
            {
                "id": _id_from_device(device),
                "rect": rect,
                "is_primary": is_primary,
                "order": order,
            }
        )
    return monitors


# ---------------------------------------------------------------------------
# Orquestacion — funcion publica del modulo
# ---------------------------------------------------------------------------

def get_monitors(_enumerator=_enumerate_raw_monitors) -> list[Monitor]:
    """Devuelve la topologia actual de monitores, ordenada de izquierda a derecha.

    Re-consulta el estado del SO en CADA invocacion (sin cache, M2-RF-005): el
    enumerador se llama cada vez, de modo que reconfiguraciones en caliente
    (conectar/desconectar, reordenar, cambiar primario) se reflejan sin
    reiniciar el proceso. La funcion es sin estado e idempotente: no escribe a
    disco ni manipula ventanas (SRS-02 §5).

    Args:
        _enumerator: seam inyectable (ADR-M2-001 D1). Por defecto la Capa A de
            produccion ``_enumerate_raw_monitors``. Los tests inyectan su propio
            enumerador que devuelve ``list[RawMonitor]`` en memoria, sin tocar
            pywin32 ni requerir pantallas fisicas. Uso interno/test: los
            consumidores en produccion NO deben pasar este parametro.

    Returns:
        ``list[Monitor]`` con las post-condiciones (SDD-M2 §3.3):
          - ``len(L) >= 1`` en un sistema con sesion interactiva;
          - ordenada de forma no decreciente por ``left`` (con desempate);
          - ``L[i]["order"] == i`` para todo i; conjunto de order = {0..N-1};
          - a lo sumo un elemento con ``is_primary == True``.
        El estado degenerado (N=0, o 0/>1 primarios) se expone tal cual lo
        reporte el SO, sin fabricar datos (SDD-M2 §6.3, §6.4).

    Cumple M2-RF-005 (re-consulta en cada llamada).
    """
    raw = _enumerator()                  # seam: produccion o mock
    return _normalize_and_order(raw)     # Capa B, pura
