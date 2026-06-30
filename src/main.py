"""M6 / orchestrator — Punto de entrada del sistema (entry point ejecutable).

Unico proceso, loop sincrono, que ENSAMBLA M1->M3->M4->M5 sobre la topologia de
M2, con el candado de tecleo de M7 como gate de la decision (M6-RF-007). M6 NO
reimplementa logica de ningun modulo: solo orquesta por sus contratos de E/S.
Ademas, M6 es el dueno de los concerns de NIVEL DE PROCESO que ningun modulo
aislado puede fijar: el DPI-awareness Per-Monitor-V2 (via ctypes) y la resolucion
de imports (`sys.path`) en runtime.

Fuente de verdad (contrato de diseno):
  - spec/SRS-06-orchestrator.md (v1.0) — M6-RF-001..005, M6-AC-001..003.
  - docs/sdd/SDD-M6.md (v1.0) — arranque (§2), CLI (§3.1), lazo (§3.6), seams
    (§4), DPI + sys.path (§5).
  - docs/adr/ADR-M6-001 — D-dpi, D-path, D-loop, D-dispatch, D-seams.

Decisiones de diseno aplicadas (no improvisadas):
  - D-dpi: declarar PMv2 via ctypes como PRIMERA accion de main() (ambos modos).
  - D-path: insertar src/ (desde __file__) en sys.path; imports de los paquetes
    hermanos PEREZOSOS (dentro de las factorias de seam / funciones de modo),
    DESPUES de set_dpi + ensure_path. Asi un test totalmente seamed no importa
    cv2/mediapipe/pywin32 y la declaracion DPI es genuinamente la primera accion
    Win32.
  - D-loop: lazo sincrono en el hilo principal, reloj LOGICO de M4 (= sample ts),
    de-dup por ts, mapeo 1:1 FocusEvent->focus_monitor; cierre unificado Ctrl+C +
    SIGTERM/SIGBREAK por el MISMO finally: pose.stop().
  - D-dispatch: argparse con los 5 flags del SRS + --log-level (extension
    ratificada del dueno 2026-06-25); dispatch calibrate-vs-normal; fail-fast en
    calibracion ausente.
  - D-seams: kwargs opcionales aditivos con centinela None y default de
    produccion (precedente M1/M3/M4/M5).

Sin dependencias nuevas: solo stdlib (argparse, logging, signal, ctypes, sys,
pathlib, time) mas los cinco modulos del proyecto.
"""

from __future__ import annotations

import argparse
import logging


# ---------------------------------------------------------------------------
# Concerns de nivel de proceso (SDD-M6 §5, ADR-M6-001 D-dpi / D-path)
# ---------------------------------------------------------------------------


def _set_dpi_awareness() -> None:
    """Declara el proceso Per-Monitor-V2 DPI aware (PRIMERA accion, SDD-M6 §5.1).

    Debe ocurrir ANTES de cualquier llamada Win32 de monitor/ventana (M2
    `get_monitors`, M5 `focus_monitor`) y se aplica a AMBOS modos: tras la primera
    consulta Win32 el SO ya habria fijado el modo del proceso. `ctypes` es stdlib
    (sin dependencia nueva). No rompe en entornos sin estos simbolos (p.ej. CI
    no-Windows): degrada en silencio (M6 es OS-agnostico via el seam `set_dpi`).
    """
    import ctypes

    try:
        # -4 = DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (Windows 10 1703+ / 11).
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            # Fallback para Windows mas antiguos: PROCESS_PER_MONITOR_DPI_AWARE = 2.
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass  # entorno sin estos simbolos (CI no-Windows): no romper.


def _ensure_src_on_path() -> None:
    """Inserta el directorio src/ (el que CONTIENE los paquetes) en sys.path.

    Los modulos M1-M5 usan imports absolutos por nombre de paquete (`from
    vision...`, `from monitors...`). Bajo pytest, pyproject.toml ya pone src/ en
    el path; al lanzarse como programa (`python src/main.py`) M6 lo garantiza en
    runtime, calculandolo desde `__file__` (robusto al cwd). Idempotente (SDD-M6
    §5.2).
    """
    import sys
    from pathlib import Path

    src_dir = str(Path(__file__).resolve().parent)  # main.py vive en src/main.py
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)


def _install_signal_handlers(on_shutdown) -> None:
    """Registra el cierre unificado por senales (SDD-M6 §2.5, extension ratificada).

    Registra un manejador para SIGTERM y, si existe (Windows), SIGBREAK
    (Ctrl+Break) que invoca `on_shutdown`. `on_shutdown` provoca el MISMO cierre
    que Ctrl+C (relanza KeyboardInterrupt), de modo que la unica ruta
    `try/except KeyboardInterrupt` + `finally: pose.stop()` libera la camara
    SIEMPRE. `signal.signal` se llama desde el hilo principal (main()), que es lo
    correcto. Salvedad honesta (Win11): la entrega de SIGTERM es best-effort;
    Ctrl+C y Ctrl+Break son las rutas fiables en consola. `signal` es stdlib.
    """
    import signal

    def _handler(_signum, _frame):
        on_shutdown()

    try:
        signal.signal(signal.SIGTERM, _handler)
    except (ValueError, OSError, AttributeError):
        # signal.signal solo desde el hilo principal; guardado por robustez.
        pass

    sigbreak = getattr(signal, "SIGBREAK", None)  # SIGBREAK es Windows-only.
    if sigbreak is not None:
        try:
            signal.signal(sigbreak, _handler)
        except (ValueError, OSError, AttributeError):
            pass


# ---------------------------------------------------------------------------
# CLI (SDD-M6 §3.1, SRS-06 §3 + flag --log-level ratificado 2026-06-25)
# ---------------------------------------------------------------------------


def parse_args(argv=None) -> argparse.Namespace:
    """Parsea la CLI. Los defaults ESPEJAN los de produccion de cada modulo.

    Se ejecuta ANTES de los imports perezosos de los paquetes hermanos, por lo
    que los defaults son literales (no se importan constantes de M1/M4).
    """
    parser = argparse.ArgumentParser(
        prog="gazefocus",
        description=(
            "GazeFocus: cambio automatico de foco de ventana entre monitores "
            "segun head pose (yaw). Un solo proceso, Windows 11."
        ),
    )
    parser.add_argument(
        "--cam-index", type=int, default=0,
        help="Indice de la webcam para M1 (PoseEstimator). Default 0.",
    )
    parser.add_argument(
        "--fps", type=int, default=15,
        help="FPS de procesamiento de M1 y cadencia del lazo. Default 15.",
    )
    parser.add_argument(
        "--debounce-ms", type=float, default=500.0,
        help="Ventana de debounce de M4 (Decider) en ms. Default 500.0.",
    )
    parser.add_argument(
        "--dead-band", type=float, default=None,
        help=(
            "Banda muerta (radio) que sobreescribe la del mapa en M4. Si se "
            "omite, se usa la dead_band por frontera de la calibracion."
        ),
    )
    parser.add_argument(
        "--inactivity-ms", type=float, default=2000.0,
        help=(
            "Ventana de inactividad de tecleo de M7 en ms: mientras se teclee, el "
            "foco no cambia por la mirada. Default 2000.0. <= 0 desactiva el candado."
        ),
    )
    parser.add_argument(
        "--calibrate", action="store_true",
        help="Ejecuta la calibracion (M3) y termina (no entra al lazo).",
    )
    parser.add_argument(
        "--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default="INFO",
        help="Nivel de logging. Default INFO.",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Lazo sincrono (SDD-M6 §3.6, ADR-M6-001 D-loop)
# ---------------------------------------------------------------------------


def _run_loop(
    pose, decider, focus_lock, focus_fn, sleep_fn, period, max_iterations, log
) -> None:
    """Lazo `read -> [gate] -> update -> focus` con de-dup por ts y mapeo 1:1.

    - De-dup por ts (SDD-M6 §3.6): M1.read() devuelve siempre el ultimo sample;
      si el lazo sondea mas rapido que M1, solo se pasan al Decider samples con ts
      NUEVO, para no contaminar el buffer de suavizado con lecturas repetidas. El
      reloj de M4 es logico (= sample ts), asi que la correccion del debounce es
      independiente de la cadencia.
    - Candado de tecleo (M7, M6-RF-007 / SDD-M6 activity addendum): `focus_lock.poll()`
      se invoca UNA VEZ POR TICK (fuera de la de-dup, para que el cronometro de
      inactividad refleje tiempo real). Mientras devuelve True (el usuario teclea
      sobre la ventana enfocada), se SUPRIME la decision: NO se llama a
      `decider.update` ni a `focus_fn`; el sample se descarta (no llega a M4, igual
      que un valid=False), de modo que `target_actual` queda congelado y NO hay
      salto al liberar. M4 queda intacto.
    - Mapeo 1:1: cada FocusEvent no nulo produce EXACTAMENTE una llamada a
      focus_monitor(target_order). M4 ya evita eventos redundantes (M4-RF-006).
    - `max_iterations` acota el lazo en test (None = infinito hasta Ctrl+C).
    """
    last_ts = None
    i = 0
    while max_iterations is None or i < max_iterations:
        sample = pose.read()                       # M1: snapshot no bloqueante.
        locked = focus_lock.poll()                 # M7: sondeo CADA tick (M6-RF-007).
        if sample["ts"] != last_ts:                # de-dup por ts.
            last_ts = sample["ts"]                 # se consume el ts aunque este locked.
            if locked:
                # Gate (M6-RF-007): tecleo activo sobre la ventana enfocada ->
                # decision suprimida. El sample se descarta (M4 no avanza).
                log.debug(
                    "typing-lock activo; decision de foco suprimida (ts=%s)",
                    sample["ts"],
                )
            else:
                event = decider.update(sample)          # M4: FocusEvent | None.
                if event is not None:
                    ok = focus_fn(event["target_order"])  # M5: bool (1:1).
                    log.info(
                        "FocusEvent target_order=%s ts=%s",
                        event["target_order"], event["ts"],
                    )
                    (log.info if ok else log.warning)("focus_monitor -> %s", ok)
        sleep_fn(period)                           # cadencia (period = 1/fps).
        i += 1


# ---------------------------------------------------------------------------
# Modo --calibrate (M6-RF-001, SDD-M6 §2.3)
# ---------------------------------------------------------------------------


def _run_calibrate(
    args,
    log,
    *,
    pose_estimator=None,
    get_monitors_fn=None,
    run_calibration_fn=None,
) -> int:
    """Lanza la calibracion de M3 y termina; no entra al lazo (M6-RF-001).

    --cam-index/--fps aplican tambien aqui construyendo el PoseEstimator en M6 e
    inyectandolo en run_calibration (su default es construir uno sin args). Si se
    paso --dead-band, se reenvia como `dead_band`; si no, M3 usa su default.
    Imports de paquetes hermanos PEREZOSOS (tras set_dpi + ensure_path).
    """
    # Seams de produccion (import perezoso solo si no se inyectaron).
    if pose_estimator is None:
        from vision.pose_estimator import PoseEstimator

        # M6-RF-006 (SDD-M3-mirror-addendum §4.1): la calibracion DEBE recolectar
        # yaw CRUDO para que M3 (capa d') pueda detectar la tendencia y decidir el
        # espejo. Por eso el estimador de produccion se construye en modo crudo
        # (mirror=False). Invariante explicito; no propagar ningun flag aqui.
        pose_estimator = PoseEstimator(
            camera_index=args.cam_index, target_fps=args.fps, mirror=False
        )
    if get_monitors_fn is None:
        from monitors.topology import get_monitors

        get_monitors_fn = get_monitors

    default_config_path = None
    if run_calibration_fn is None:
        from calibration.calibrate import run_calibration, DEFAULT_CONFIG_PATH

        run_calibration_fn = run_calibration
        default_config_path = DEFAULT_CONFIG_PATH

    kwargs = {
        "pose_estimator": pose_estimator,
        "get_monitors_fn": get_monitors_fn,
    }
    if args.dead_band is not None:
        kwargs["dead_band"] = args.dead_band

    try:
        run_calibration_fn(**kwargs)
    except Exception as exc:  # noqa: BLE001 - se re-lanza salvo CalibrationError.
        # Import perezoso en el except: un test seamed que NO falla nunca importa
        # calibration (ni cv2); aqui la calibracion ya esta importada (produccion)
        # o el propio test importo CalibrationError para lanzarla.
        from calibration.calibrate import CalibrationError

        if not isinstance(exc, CalibrationError):
            raise
        # CalibrationError: N=0, muestras insuficientes o no-monotonicidad. El
        # mensaje ya nombra los order/yaw_mean implicados. Sin traza ni crash.
        log.error("Calibracion fallida: %s", exc)
        print(f"Calibracion fallida: {exc}")
        return 1

    if default_config_path is not None:
        msg = f"Calibracion completada. Configuracion escrita en: {default_config_path}"
    else:
        msg = "Calibracion completada."
    log.info(msg)
    print(msg)
    print("Ahora ejecute el modo normal con: python src/main.py")
    return 0


# ---------------------------------------------------------------------------
# Modo normal (M6-RF-002, M6-RF-005, SDD-M6 §2.4)
# ---------------------------------------------------------------------------


def _run_normal(
    args,
    log,
    *,
    pose_estimator=None,
    load_calibration_fn=None,
    decider=None,
    focus_fn=None,
    focus_lock=None,
    install_signals=None,
    sleep_fn=None,
    max_iterations=None,
) -> int:
    """Ensambla M3->M4->M1->M5->M7 y corre el lazo. Orden FAIL-FAST (SDD-M6 §2.4).

    Carga la calibracion ANTES de tocar la camara: si falta o es invalida, sale
    con exit code != 0 SIN abrir la webcam (M6-RF-005). Ctrl+C, SIGTERM y SIGBREAK
    convergen en el mismo `finally: pose.stop()` (M6-RF-003 + extension ratificada).
    """
    import time

    # (1) FAIL-FAST: cargar la calibracion (M3) antes de construir/arrancar M1.
    if load_calibration_fn is None:
        from calibration.calibrate import load_calibration

        load_calibration_fn = load_calibration
    try:
        calibration = load_calibration_fn()
    except Exception as exc:  # noqa: BLE001 - se re-lanza salvo CalibrationError.
        from calibration.calibrate import CalibrationError

        if not isinstance(exc, CalibrationError):
            raise
        # M6-RF-005: archivo ausente o esquema invalido (mismo camino). Mensaje
        # claro instando a --calibrate; la camara NO se abre.
        log.error("Calibracion ausente o invalida: %s", exc)
        print(f"No se encontro una calibracion valida: {exc}")
        print("Ejecute primero la calibracion: python src/main.py --calibrate")
        return 2

    # (2) Construir el Decider (M4). --dead-band -> dead_band_override
    #     (None => usar la dead_band por frontera del mapa de M3).
    if decider is None:
        from decision.decider import Decider

        decider = Decider(
            calibration,
            debounce_ms=args.debounce_ms,
            dead_band_override=args.dead_band,
        )

    # (3) Construir el PoseEstimator (M1). M1 degrada sin crash si falta la camara.
    if pose_estimator is None:
        from vision.pose_estimator import PoseEstimator

        # M6-RF-006 (SDD-M3-mirror-addendum §4.2): propagar el flag de espejo
        # decidido por M3 y persistido en la calibracion. load_calibration_fn() ya
        # garantizo que calibration["mirror"] esta presente (normalizado a False
        # para configs viejos). Solo aplica a la construccion de PRODUCCION: si el
        # seam pose_estimator se inyecta (tests), no se sobre-escribe.
        pose_estimator = PoseEstimator(
            camera_index=args.cam_index,
            target_fps=args.fps,
            mirror=calibration["mirror"],
        )

    # (4) Actuador de foco (M5).
    if focus_fn is None:
        from actuator.focus import focus_monitor

        focus_fn = focus_monitor

    # (5) Cadencia (inyectable) y senales (inyectable).
    if sleep_fn is None:
        sleep_fn = time.sleep
    if install_signals is None:
        install_signals = _install_signal_handlers

    # (6) Candado de foco por tecleo (M7, M6-RF-007). Seam aditivo: None =>
    #     produccion. Import perezoso (tras DPI + sys.path); construir FocusLock no
    #     toca pywin32 (imports perezosos en su Win32Facade), solo se toca el SO al
    #     hacer poll() en el lazo.
    if focus_lock is None:
        from activity.focus_lock import FocusLock

        focus_lock = FocusLock(inactivity_ms=args.inactivity_ms)

    # Cadencia del lazo: period = 1/fps (guard fps > 0).
    period = 1.0 / args.fps if args.fps > 0 else 1.0 / 15.0

    def _on_shutdown() -> None:
        # SIGTERM/SIGBREAK convergen en la MISMA ruta de cierre que Ctrl+C.
        raise KeyboardInterrupt

    install_signals(_on_shutdown)
    pose_estimator.start()
    try:
        _run_loop(
            pose_estimator, decider, focus_lock, focus_fn, sleep_fn, period,
            max_iterations, log,
        )
    except KeyboardInterrupt:
        log.info("Cierre solicitado (Ctrl+C/SIGTERM/SIGBREAK); cerrando...")
    finally:
        pose_estimator.stop()  # idempotente: join del hilo + release camara + close.
    return 0


# ---------------------------------------------------------------------------
# Entry point (SDD-M6 §2.2, §3.2)
# ---------------------------------------------------------------------------


def main(
    argv=None,
    *,
    set_dpi=None,
    ensure_path=None,
    install_signals=None,
    pose_estimator=None,
    get_monitors_fn=None,
    load_calibration_fn=None,
    run_calibration_fn=None,
    decider=None,
    focus_fn=None,
    focus_lock=None,
    sleep_fn=None,
    max_iterations=None,
) -> int:
    """Secuencia de arranque + dispatch a uno de dos modos. Devuelve exit code.

    Todos los seams tienen default None (centinela) -> produccion, resuelta
    DENTRO de main()/funciones de modo DESPUES de fijar DPI y sys.path, de modo
    que los imports de cv2/mediapipe/pywin32 sigan perezosos. Produccion:
    `python src/main.py` llama main() sin seams.

    Orden de arranque (fijo, ambos modos, SDD-M6 §2.1):
      (1) set_dpi() — PMv2 PRIMERO (antes de cualquier Win32 / import hermano).
      (2) ensure_path() — resolver sys.path.
      (3) parse_args() — CLI.
      (4) logging.basicConfig() — nivel desde --log-level.
      (5) dispatch segun --calibrate.

    Exit codes (SDD-M6 §3.8): 0 exito/cierre limpio; 1 CalibrationError en
    calibrate; 2 calibracion ausente/invalida en modo normal (M6-RF-005).
    """
    # (1) DPI Per-Monitor-V2 PRIMERO.
    if set_dpi is None:
        set_dpi = _set_dpi_awareness
    set_dpi()

    # (2) sys.path en runtime (antes de cualquier import de paquete hermano).
    if ensure_path is None:
        ensure_path = _ensure_src_on_path
    ensure_path()

    # (3) CLI.
    args = parse_args(argv)

    # (4) Logging (M6-RF-004): nivel desde --log-level (default INFO). El False de
    #     focus_monitor se registra a WARNING explicitamente en el lazo.
    logging.basicConfig(
        level=getattr(logging, args.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("gazefocus")
    log.info(
        "GazeFocus arrancando: modo=%s cam_index=%s fps=%s debounce_ms=%s "
        "dead_band=%s inactivity_ms=%s log_level=%s",
        "calibrate" if args.calibrate else "normal",
        args.cam_index, args.fps, args.debounce_ms, args.dead_band,
        args.inactivity_ms, args.log_level,
    )

    # (5) Dispatch.
    if args.calibrate:
        return _run_calibrate(
            args,
            log,
            pose_estimator=pose_estimator,
            get_monitors_fn=get_monitors_fn,
            run_calibration_fn=run_calibration_fn,
        )
    return _run_normal(
        args,
        log,
        pose_estimator=pose_estimator,
        load_calibration_fn=load_calibration_fn,
        decider=decider,
        focus_fn=focus_fn,
        focus_lock=focus_lock,
        install_signals=install_signals,
        sleep_fn=sleep_fn,
        max_iterations=max_iterations,
    )


if __name__ == "__main__":
    import sys

    sys.exit(main())
