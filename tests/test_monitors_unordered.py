"""M2-AC-003 — Mock de 3 monitores enumerados en orden DESORDENADO.

Criterio (SRS-02 §6): mock de 3 monitores en orden de enumeracion desordenado
(incluye left negativo) -> salida correctamente ordenada izq->der con
``order`` 0, 1, 2.

Cubre topologia con monitor a la IZQUIERDA del primario (coordenadas
negativas), tal como exige la restriccion "no asumir laptop=izquierda"
(SDD-M2 §4.3). El seam se inyecta; sin pywin32, sin hardware.
"""

from monitors.topology import get_monitors


def _mock_three_unordered():
    """3 RawMonitors enumerados desordenados: left = 1920, -1920, 0."""
    return [
        {"rect": (1920, 0, 3840, 1080), "is_primary": False, "device": r"\\.\DISPLAY3"},
        {"rect": (-1920, 0, 0, 1080), "is_primary": False, "device": r"\\.\DISPLAY2"},
        {"rect": (0, 0, 1920, 1080), "is_primary": True, "device": r"\\.\DISPLAY1"},
    ]


def test_three_monitors_ordered_left_to_right():
    monitors = get_monitors(_enumerator=_mock_three_unordered)

    # Cardinalidad: 3 monitores.
    assert len(monitors) == 3

    # Salida ordenada izq->der por 'left': -1920, 0, 1920.
    lefts = [m["rect"][0] for m in monitors]
    assert lefts == [-1920, 0, 1920], f"esperado [-1920, 0, 1920], obtenido {lefts}"

    # 'order' 0, 1, 2 y lista[i]['order'] == i (post-cond SDD §3.3.3/.4).
    assert [m["order"] for m in monitors] == [0, 1, 2]
    for i, m in enumerate(monitors):
        assert m["order"] == i

    # El monitor a la izquierda del primario (left negativo) recibe order 0.
    assert monitors[0]["rect"] == (-1920, 0, 0, 1080)
    # El primario (left=0) queda en medio: NO se asume que el primario sea order 0.
    assert monitors[1]["rect"] == (0, 0, 1920, 1080)
    assert monitors[1]["is_primary"] is True
    assert monitors[2]["rect"] == (1920, 0, 3840, 1080)
