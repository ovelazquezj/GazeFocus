"""M2-AC-002 — Mock de 1 monitor.

Criterio (SRS-02 §6): mock de 1 monitor -> lista de longitud 1, ``order=0``,
``is_primary=True``.

El seam (SDD-M2 §4) se inyecta via ``get_monitors(_enumerator=mock)``; el mock
devuelve ``list[RawMonitor]`` en memoria. Sin pywin32, sin hardware.
"""

from monitors.topology import get_monitors


def _mock_single():
    """Un unico RawMonitor primario."""
    return [
        {"rect": (0, 0, 1920, 1080), "is_primary": True, "device": r"\\.\DISPLAY1"},
    ]


def test_single_monitor():
    monitors = get_monitors(_enumerator=_mock_single)

    # Lista de longitud 1 (M2-RF-004: N=1 devuelve lista de un elemento).
    assert len(monitors) == 1

    monitor = monitors[0]

    # order = 0.
    assert monitor["order"] == 0

    # is_primary = True (bool nativo).
    assert monitor["is_primary"] is True

    # El rect inyectado se preserva.
    assert monitor["rect"] == (0, 0, 1920, 1080)
