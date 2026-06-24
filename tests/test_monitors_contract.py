"""M2-AC-004 — Contrato de tipos de cada Monitor.

Criterio (SRS-02 §6): cada ``Monitor`` contiene EXACTAMENTE las claves
``id, rect, is_primary, order`` con tipos correctos:
  - ``id``         : int
  - ``rect``       : tuple de 4 int (left, top, right, bottom)
  - ``is_primary`` : bool nativo (no int 0/1)
  - ``order``      : int

El seam se inyecta; sin pywin32, sin hardware. Se ejerce sobre un mock con
varios monitores (incluido un primario False) para cubrir ambos valores de
``is_primary``.
"""

from monitors.topology import get_monitors

_EXPECTED_KEYS = {"id", "rect", "is_primary", "order"}


def _mock_for_contract():
    return [
        {"rect": (0, 0, 1920, 1080), "is_primary": True, "device": r"\\.\DISPLAY1"},
        {"rect": (1920, 0, 3840, 1080), "is_primary": False, "device": r"\\.\DISPLAY2"},
    ]


def test_monitor_contract_types():
    monitors = get_monitors(_enumerator=_mock_for_contract)

    assert len(monitors) >= 1

    for m in monitors:
        # Claves EXACTAS: ni mas ni menos.
        assert set(m.keys()) == _EXPECTED_KEYS, (
            f"claves inesperadas: {set(m.keys())} != {_EXPECTED_KEYS}"
        )

        # id: int (y no bool, que es subclase de int).
        assert type(m["id"]) is int, f"id no es int: {type(m['id'])}"

        # rect: tuple de exactamente 4 int.
        assert type(m["rect"]) is tuple, f"rect no es tuple: {type(m['rect'])}"
        assert len(m["rect"]) == 4, f"rect no tiene 4 elementos: {m['rect']}"
        for coord in m["rect"]:
            assert type(coord) is int, f"coord de rect no es int: {type(coord)}"

        # is_primary: bool NATIVO (no int 0/1). type() is bool excluye int.
        assert type(m["is_primary"]) is bool, (
            f"is_primary no es bool nativo: {type(m['is_primary'])}"
        )

        # order: int (y no bool).
        assert type(m["order"]) is int, f"order no es int: {type(m['order'])}"
