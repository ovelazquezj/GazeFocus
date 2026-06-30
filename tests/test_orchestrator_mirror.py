"""M6-AC-004 — Wiring de espejo: M6 propaga calibration['mirror'] a M1 (M6-RF-006).

Criterio (SRS-06 §6 / SDD-M3-mirror-addendum §4.2): en MODO NORMAL, M6 lee el
campo ``mirror`` de la calibracion cargada (M3) y lo propaga a la construccion de
``PoseEstimator(mirror=...)`` (M1). Con ``mirror=true`` el estimador de produccion
se construye con ``mirror=True``; con ``mirror=false`` (o un config viejo sin el
campo, normalizado a False por load_calibration), con ``mirror=False``.

Mecanismo SIN tocar src/ (recomendado por el encargo): ``_run_normal`` construye
el ``PoseEstimator`` de PRODUCCION via un import PEREZOSO
``from vision.pose_estimator import PoseEstimator`` que resuelve el atributo del
modulo en tiempo de llamada. Monkeypatcheando ``vision.pose_estimator.PoseEstimator``
por una clase ESPIA antes de invocar ``main()``, el import perezoso toma la espia y
podemos inspeccionar el kwarg ``mirror`` con el que M6 la construyo. NO se inyecta
el seam ``pose_estimator`` (eso saltaria la construccion de produccion que se quiere
verificar). Los demas seams (decider/focus_fn/sleep/signals/dpi/path) se inyectan
para que el lazo termine de forma determinista y hermetica.

Verificado: el espia recibio mirror=True (caso espejo) y mirror=False (caso normal
y caso legacy sin campo, via el load_calibration REAL que normaliza a False).
"""

from __future__ import annotations

import json

import pytest

import main
from calibration.calibrate import load_calibration


class SpyPose:
    """Espia de PoseEstimator (M1): captura los kwargs de construccion.

    Expone la superficie publica minima que el lazo de M6 usa: start(),
    read() -> {valid:False,...} (no dispara FocusEvent), stop(). Registra cada
    instancia construida en la lista de clase ``instances`` para inspeccionar el
    kwarg ``mirror`` con el que M6 la construyo.
    """

    instances: list["SpyPose"] = []

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.mirror = kwargs.get("mirror", "ABSENT")
        self.start_called = False
        self.stop_called = False
        SpyPose.instances.append(self)

    def start(self):
        self.start_called = True

    def read(self):
        # valid=False -> el Decider (fake) no emite; ts fijo (de-dup tras la 1a).
        return {"yaw_deg": 0.0, "ts": 0.0, "valid": False}

    def stop(self):
        self.stop_called = True


class NullDecider:
    """Decider falso (M4): nunca emite FocusEvent. Evita construir el Decider real
    (que validaria el dict de calibracion) y mantiene el lazo inerte."""

    def update(self, sample):
        return None


class FocusSpy:
    def __init__(self):
        self.calls = []

    def __call__(self, target_order):
        self.calls.append(target_order)
        return True


class NoLock:
    """FocusLock falso (M7): nunca bloquea. Inyectarlo mantiene el lazo hermetico
    (sin tocar pywin32 en poll()) sin afectar la verificacion del flag mirror."""

    def poll(self):
        return False


def _noop():
    return None


def _noop_signals(_on_shutdown):
    return None


def _noop_sleep(_seconds):
    return None


def _run_normal_with_calibration(monkeypatch, load_calibration_fn):
    """Corre main() en modo normal con la espia parcheada; devuelve la instancia
    de PoseEstimator que M6 construyo en produccion."""
    SpyPose.instances = []
    # El import perezoso de _run_normal hace `from vision.pose_estimator import
    # PoseEstimator`, que resuelve el atributo del modulo en tiempo de llamada:
    # parchearlo aqui hace que M6 construya la espia.
    monkeypatch.setattr("vision.pose_estimator.PoseEstimator", SpyPose)

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        # NO se inyecta pose_estimator: queremos la construccion de PRODUCCION.
        load_calibration_fn=load_calibration_fn,
        decider=NullDecider(),
        focus_fn=FocusSpy(),
        focus_lock=NoLock(),
        sleep_fn=_noop_sleep,
        max_iterations=1,
    )

    assert rc == 0, f"el lazo acotado debe cerrar limpio (rc=0); rc={rc}"
    assert len(SpyPose.instances) == 1, (
        f"M6 debe construir EXACTAMENTE un PoseEstimator de produccion; "
        f"instancias={len(SpyPose.instances)}"
    )
    spy = SpyPose.instances[0]
    # Ciclo de vida: el lazo arranco y libero el estimador.
    assert spy.start_called is True
    assert spy.stop_called is True
    return spy


def test_mirror_true_is_propagated(monkeypatch):
    """calibration['mirror']=True -> PoseEstimator(mirror=True)."""
    calib = {
        "created_at": "2026-06-25T00:00:00+00:00",
        "mirror": True,
        "anchors": [{"order": 0, "yaw_mean": -10.0}, {"order": 1, "yaw_mean": 10.0}],
        "boundaries": [{"between": [0, 1], "yaw": 0.0, "dead_band": 4.0}],
    }
    spy = _run_normal_with_calibration(monkeypatch, lambda: calib)
    assert spy.mirror is True, f"M6 debe propagar mirror=True a M1; kwargs={spy.kwargs}"


def test_mirror_false_is_propagated(monkeypatch):
    """calibration['mirror']=False -> PoseEstimator(mirror=False)."""
    calib = {
        "created_at": "2026-06-25T00:00:00+00:00",
        "mirror": False,
        "anchors": [{"order": 0, "yaw_mean": -10.0}, {"order": 1, "yaw_mean": 10.0}],
        "boundaries": [{"between": [0, 1], "yaw": 0.0, "dead_band": 4.0}],
    }
    spy = _run_normal_with_calibration(monkeypatch, lambda: calib)
    assert spy.mirror is False, f"M6 debe propagar mirror=False a M1; kwargs={spy.kwargs}"


def test_mirror_absent_legacy_propagates_false(monkeypatch, tmp_path):
    """Config viejo SIN campo 'mirror': el load_calibration REAL lo normaliza a
    False y M6 propaga mirror=False (integracion honesta M3->M6 del caso 'ausente').
    """
    legacy = {
        "created_at": "2026-01-01T00:00:00+00:00",
        "anchors": [{"order": 0, "yaw_mean": -10.0}, {"order": 1, "yaw_mean": 10.0}],
        "boundaries": [{"between": [0, 1], "yaw": 0.0, "dead_band": 4.0}],
    }
    config_path = tmp_path / "calibration.json"
    with open(config_path, "w", encoding="utf-8") as fh:
        json.dump(legacy, fh, ensure_ascii=False, indent=2)
    assert "mirror" not in legacy

    # load_calibration_fn de M6 se llama sin args; envolvemos el REAL con la ruta
    # legacy para ejercer la normalizacion ausente->False de M3 (no un dict a mano).
    spy = _run_normal_with_calibration(
        monkeypatch, lambda: load_calibration(config_path=config_path)
    )
    assert spy.mirror is False, (
        f"un config legacy sin 'mirror' debe propagarse como mirror=False; "
        f"kwargs={spy.kwargs}"
    )
    # Sanity: el espia recibio el kwarg explicitamente (no quedo ausente).
    assert "mirror" in spy.kwargs, f"M6 debe pasar mirror explicitamente; kwargs={spy.kwargs}"
