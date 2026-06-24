"""M2-AC-001 — Mock de 2 monitores horizontales.

Criterio (SRS-02 §6): mock de ``EnumDisplayMonitors`` simulando 2 monitores
horizontales -> salida ordenada por ``left``, ``order`` 0 y 1 correctos.

El seam (SDD-M2 §4) se inyecta via ``get_monitors(_enumerator=mock)``. El mock
devuelve ``list[RawMonitor]`` = lista de dicts
``{"rect": (l, t, r, b), "is_primary": bool, "device": str}``. Ningun test
importa pywin32 ni requiere monitores fisicos.
"""

from monitors.topology import get_monitors


def _mock_two_horizontal():
    """RawMonitors de 2 monitores 1920x1080 horizontales, ya en orden por left."""
    return [
        {"rect": (0, 0, 1920, 1080), "is_primary": True, "device": r"\\.\DISPLAY1"},
        {"rect": (1920, 0, 3840, 1080), "is_primary": False, "device": r"\\.\DISPLAY2"},
    ]


def test_two_monitors_ordered_by_left():
    monitors = get_monitors(_enumerator=_mock_two_horizontal)

    # Cardinalidad: exactamente 2 monitores.
    assert len(monitors) == 2

    # Salida ordenada por 'left' ascendente.
    lefts = [m["rect"][0] for m in monitors]
    assert lefts == [0, 1920], f"esperado left [0, 1920], obtenido {lefts}"

    # 'order' 0 y 1 correctos, y lista[i]['order'] == i (post-cond SDD §3.3.3).
    assert monitors[0]["order"] == 0
    assert monitors[1]["order"] == 1
    assert [m["order"] for m in monitors] == [0, 1]

    # El monitor con order 0 es el de la izquierda (left=0).
    assert monitors[0]["rect"] == (0, 0, 1920, 1080)
    assert monitors[1]["rect"] == (1920, 0, 3840, 1080)

    # A lo sumo un primario (aqui DISPLAY1).
    assert monitors[0]["is_primary"] is True
    assert monitors[1]["is_primary"] is False
