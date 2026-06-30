"""M6-AC-001 — Test de WIRING con todos los modulos mockeados (SRS-06 §6).

Criterio (SRS-06 §6 / SDD-M6 §3.6, §4.2): con M1/M3/M4/M5 sustituidos por dobles
en memoria, un unico ``FocusEvent`` emitido por el ``Decider`` mock produce
EXACTAMENTE UNA llamada a ``focus_monitor`` con el ``target_order`` correcto
(mapeo 1:1, SDD-M6 §3.6/§7.4). Sin webcam, sin monitores fisicos: toda
dependencia del SO entra por los seams inyectables de ``main()`` (SDD-M6 §4.1).

Cobertura de este archivo:
  - test_ac001_wiring_single_focusevent_maps_1to1: el AC nuclear (1:1) + start/stop.
  - test_wiring_main_imports_no_hardware_inproc: delta de sys.modules — main()
    NO agrega cv2/mediapipe/pywin32 (wiring hermetico, SDD-M6 §2.1/§4.2). Se mide
    como DELTA porque tests/conftest.py importa vision.pose_estimator (-> import
    cv2) a nivel de sesion: cv2 YA esta cargado por el fixture, no por main().
  - test_wiring_hermetic_subprocess_no_hardware: verificacion AUTORITATIVA en un
    interprete LIMPIO (subproceso) — ni cv2 ni mediapipe ni pywin32 quedan en
    sys.modules tras una corrida totalmente seamed.
  - test_wiring_dedup_by_ts_only_new_samples_reach_decider: white-box de la de-dup
    por ts (SDD-M6 §3.6/§7.3) — alimentar el MISMO ts no re-invoca decider.update.

Todos los seams de SO (set_dpi/ensure_path/install_signals) se inyectan como
no-ops, de modo que la suite es OS-agnostica y no toca DPI ni senales.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import main


# ---------------------------------------------------------------------------
# Dobles de prueba (fakes en memoria; no se toca src/)
# ---------------------------------------------------------------------------

# Dict de calibracion trivial pero valido en forma. En wiring NO se usa (el
# Decider se inyecta directamente), pero load_calibration_fn debe devolver algo
# sin lanzar (SDD-M6 §2.4 paso 1).
_TRIVIAL_CALIB = {"anchors": [], "boundaries": []}

# Roots de modulos de hardware/SO que un wiring hermetico NO debe importar.
#
# Se listan los modulos FUNCIONALES que M1 (cv2/mediapipe) y M2/M5 (la API de
# pywin32: win32api/win32con/win32gui/win32process, pywintypes, pythoncom)
# importan PEREZOSAMENTE. Se EXCLUYE adrede "pywin32_bootstrap" y
# "pywin32_system32": esos NO son la API de pywin32 sino stubs de arranque que el
# entorno conda carga en la INICIALIZACION del interprete (un .pth de pywin32 que
# se ejecuta en `site`), presentes en CUALQUIER proceso del entorno con
# independencia de lo que importe main(). Por eso el root preciso es "win32"
# (atrapa win32api/.../win32process pero NO "pywin32_*") + "pywintypes" +
# "pythoncom", no el demasiado amplio "pywin".
_HARDWARE_ROOTS = ("cv2", "mediapipe", "win32", "pywintypes", "pythoncom")


def _is_hardware_module(name: str) -> bool:
    return any(name == r or name.startswith(r) for r in _HARDWARE_ROOTS)


class FakePose:
    """PoseEstimator falso (M1): entrega samples con ``ts`` DISTINTOS.

    Registra ``start()``/``stop()`` para verificar el ciclo de vida. ``read()`` es
    un snapshot no bloqueante (contrato M1): tras agotar la lista, repite el ultimo
    sample (su ts == last_ts, de modo que la de-dup lo descarta sin efecto).
    """

    def __init__(self, samples):
        self._samples = list(samples)
        self._i = 0
        self.start_called = False
        self.stop_called = False
        self.read_count = 0

    def start(self):
        self.start_called = True

    def read(self):
        self.read_count += 1
        idx = min(self._i, len(self._samples) - 1)
        self._i += 1
        return self._samples[idx]

    def stop(self):
        self.stop_called = True


class OneEventDecider:
    """Decider falso (M4): emite UN ``FocusEvent`` en la n-esima llamada, None resto.

    El ``FocusEvent`` lleva las dos claves del contrato {target_order, ts} (SDD-M4
    §3.3); ``ts`` se copia del sample para que el log del lazo (event["ts"]) tenga
    valor real.
    """

    def __init__(self, fire_on_call: int, target_order: int):
        self._fire_on_call = fire_on_call
        self._target_order = target_order
        self.calls = 0

    def update(self, sample):
        self.calls += 1
        if self.calls == self._fire_on_call:
            return {"target_order": self._target_order, "ts": sample["ts"]}
        return None


class FocusSpy:
    """Espia de focus_monitor (M5): registra cada target_order recibido."""

    def __init__(self, result: bool = True):
        self._result = result
        self.calls = []

    def __call__(self, target_order):
        self.calls.append(target_order)
        return self._result


class NoLock:
    """FocusLock falso (M7): nunca bloquea (poll()->False). Inyectarlo mantiene la
    hermeticidad del wiring (el FocusLock de produccion tocaria pywin32 en poll())."""

    def __init__(self):
        self.poll_calls = 0

    def poll(self):
        self.poll_calls += 1
        return False


def _noop():
    return None


def _noop_signals(_on_shutdown):
    return None


def _noop_sleep(_seconds):
    return None


# ---------------------------------------------------------------------------
# M6-AC-001 — wiring 1:1 (criterio nuclear del SRS-06 §6)
# ---------------------------------------------------------------------------


def test_ac001_wiring_single_focusevent_maps_1to1():
    """Un FocusEvent del Decider mock -> EXACTAMENTE una llamada a focus_fn(1)."""
    pose = FakePose(
        samples=[
            {"yaw_deg": -25.0, "ts": 0.0, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.25, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.50, "valid": True},
        ]
    )
    decider = OneEventDecider(fire_on_call=2, target_order=1)  # emite en el 2o sample
    focus = FocusSpy(result=True)

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        pose_estimator=pose,
        load_calibration_fn=lambda: _TRIVIAL_CALIB,
        decider=decider,
        focus_fn=focus,
        focus_lock=NoLock(),
        sleep_fn=_noop_sleep,
        max_iterations=3,
    )

    # Mapeo 1:1 (SDD-M6 §3.6/§7.4): exactamente UNA actuacion, con el order correcto.
    assert focus.calls == [1], f"se esperaba focus_fn llamado una sola vez con 1; calls={focus.calls}"
    assert rc == 0, f"cierre limpio del lazo acotado debe devolver 0; rc={rc}"

    # Ciclo de vida de M1: el lazo arranco y libero el estimador.
    assert pose.start_called is True, "pose.start() debe llamarse antes del lazo"
    assert pose.stop_called is True, "pose.stop() debe llamarse en finally (liberacion)"

    # 3 samples distintos -> 3 update() (todos con ts nuevo).
    assert decider.calls == 3, f"3 ts distintos -> 3 update(); calls={decider.calls}"


# ---------------------------------------------------------------------------
# Wiring hermetico — delta in-proc (main() no agrega hardware)
# ---------------------------------------------------------------------------


def test_wiring_main_imports_no_hardware_inproc():
    """main() totalmente seamed NO agrega cv2/mediapipe/pywin32 a sys.modules.

    Se mide como DELTA (modulos NUEVOS tras main()) porque tests/conftest.py ya
    importa vision.pose_estimator (-> import cv2) a nivel de sesion: cv2 puede
    estar presente ANTES de main() por el fixture, no por el wiring. La afirmacion
    honesta es: el wiring NO importa ningun modulo de hardware nuevo.
    """
    pose = FakePose(samples=[{"yaw_deg": 0.0, "ts": 0.0, "valid": True}])
    decider = OneEventDecider(fire_on_call=99, target_order=0)  # nunca emite
    focus = FocusSpy()

    before = set(sys.modules)
    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        pose_estimator=pose,
        load_calibration_fn=lambda: _TRIVIAL_CALIB,
        decider=decider,
        focus_fn=focus,
        focus_lock=NoLock(),
        sleep_fn=_noop_sleep,
        max_iterations=2,
    )
    after = set(sys.modules)

    newly_loaded = sorted(m for m in (after - before) if _is_hardware_module(m))
    assert rc == 0
    assert newly_loaded == [], (
        "el wiring seamed no debe importar modulos de hardware; "
        f"nuevos importados por main()={newly_loaded}"
    )


def test_wiring_hermetic_subprocess_no_hardware():
    """Verificacion AUTORITATIVA en un interprete LIMPIO (subproceso).

    Sin conftest ni otros tests que contaminen sys.modules: una corrida totalmente
    seamed de main() no debe dejar cv2/mediapipe/pywin32 cargados. El subproceso
    sale 0 e imprime HERMETIC_OK solo si rc==0, focus_fn se llamo una vez con 1, y
    ningun modulo de hardware quedo en sys.modules.
    """
    src_dir = Path(__file__).resolve().parents[1] / "src"
    script = r"""
import sys
import main as m

class FakePose:
    def __init__(self):
        self._s = [
            {"yaw_deg": -25.0, "ts": 0.0, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.25, "valid": True},
            {"yaw_deg": 20.0, "ts": 0.50, "valid": True},
        ]
        self._i = 0
        self.started = False
        self.stopped = False
    def start(self):
        self.started = True
    def read(self):
        s = self._s[min(self._i, len(self._s) - 1)]
        self._i += 1
        return s
    def stop(self):
        self.stopped = True

class Decider:
    def __init__(self):
        self.calls = 0
    def update(self, sample):
        self.calls += 1
        if self.calls == 2:
            return {"target_order": 1, "ts": sample["ts"]}
        return None

class NoLock:
    def poll(self):
        return False

calls = []
def focus_fn(order):
    calls.append(order)
    return True

pose = FakePose()
rc = m.main(
    [],
    set_dpi=lambda: None,
    ensure_path=lambda: None,
    install_signals=lambda cb: None,
    pose_estimator=pose,
    load_calibration_fn=lambda: {"anchors": [], "boundaries": []},
    decider=Decider(),
    focus_fn=focus_fn,
    focus_lock=NoLock(),
    sleep_fn=lambda s: None,
    max_iterations=3,
)

# Roots FUNCIONALES (no "pywin", que atraparia los stubs de arranque
# pywin32_bootstrap/pywin32_system32 que el entorno carga en site, ajenos a main()).
roots = ("cv2", "mediapipe", "win32", "pywintypes", "pythoncom")
loaded = sorted(n for n in sys.modules if any(n == r or n.startswith(r) for r in roots))
if rc != 0:
    print("RC_NONZERO", rc); sys.exit(2)
if calls != [1]:
    print("FOCUS_CALLS", calls); sys.exit(3)
if not (pose.started and pose.stopped):
    print("LIFECYCLE", pose.started, pose.stopped); sys.exit(5)
if loaded:
    print("HARDWARE_IMPORTED", loaded); sys.exit(4)
print("HERMETIC_OK")
sys.exit(0)
"""
    env = dict(__import__("os").environ)
    env["PYTHONPATH"] = str(src_dir) + __import__("os").pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, (
        "el subproceso hermetico debio salir 0 (HERMETIC_OK); "
        f"rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    assert "HERMETIC_OK" in proc.stdout, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


# ---------------------------------------------------------------------------
# De-dup por ts (white-box, SDD-M6 §3.6/§7.3)
# ---------------------------------------------------------------------------


def test_wiring_dedup_by_ts_only_new_samples_reach_decider():
    """Alimentar el MISMO ts repetidamente -> decider.update se invoca solo 1 vez.

    M1.read() devuelve siempre el ultimo sample; si el lazo sondea mas rapido que
    M1, veria el MISMO sample. El lazo de M6 solo pasa al Decider samples con ts
    NUEVO (de-dup), para no contaminar el buffer de suavizado de M4 con yaws
    duplicados (SDD-M6 §3.6/§7.3). Aqui un pose entrega SIEMPRE ts=1.0 y un decider
    contador verifica que update() corre exactamente una vez en 5 iteraciones.
    """
    pose = FakePose(samples=[{"yaw_deg": 5.0, "ts": 1.0, "valid": True}])  # ts fijo
    decider = OneEventDecider(fire_on_call=99, target_order=0)  # nunca emite
    focus = FocusSpy()

    rc = main.main(
        [],
        set_dpi=_noop,
        ensure_path=_noop,
        install_signals=_noop_signals,
        pose_estimator=pose,
        load_calibration_fn=lambda: _TRIVIAL_CALIB,
        decider=decider,
        focus_fn=focus,
        focus_lock=NoLock(),
        sleep_fn=_noop_sleep,
        max_iterations=5,
    )

    assert rc == 0
    assert pose.read_count == 5, f"el lazo debe leer en cada iteracion; read_count={pose.read_count}"
    # Solo el PRIMER ts (nuevo) llega al Decider; los 4 repetidos se descartan.
    assert decider.calls == 1, f"de-dup por ts: update() solo para ts nuevo; calls={decider.calls}"
    assert focus.calls == [], f"sin FocusEvent no hay actuacion; calls={focus.calls}"
