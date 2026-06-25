"""M3 / calibration — Mapa yaw->monitor (calibracion de cabeza a monitor).

Consume el flujo de yaw de M1 (``PoseEstimator``) y la topologia de M2
(``get_monitors()``) para producir un mapa que asocia, por cada monitor, un
ancla ``yaw_mean``, y entre monitores adyacentes una frontera angular con su
banda muerta (``dead_band``). El mapa se persiste en
``config/calibration.json`` y se recupera/valida con ``load_calibration()``.

M3 produce *datos* (el JSON); M4 (decision) los consume para clasificar hacia
que monitor mira el usuario. M3 NO clasifica en tiempo real, NO da foco a
ventanas (eso es M5), NO modifica la topologia de M2 y NO interpreta la
semantica de ``dead_band`` (eso es M4): solo la persiste.

Fuente de verdad:
  - spec/SRS-03-calibration.md (v1.0) — contrato de E/S y M3-RF-001..006.
  - docs/sdd/SDD-M3.md — diseno por capas (a)-(e), seams.
  - docs/adr/ADR-M3-001 — D1 (seams por parametros aditivos), D2 (prompt
    callback headless), D3 (outliers-then-mean, ±2σ no estricto), D4
    (config_path por argumento).

Resoluciones del orquestador aplicadas (no improvisadas):
  - C-1: inyeccion por PARAMETROS OPCIONALES ADITIVOS con default de produccion.
  - G-1: recoleccion acotada por ``max_reads_per_monitor`` por monitor; si se
    agota el tope con <K validas -> CalibrationError y NO se escribe archivo.
  - G-8: excepcion dedicada ``CalibrationError`` (subclase de Exception);
    monotonicidad ESTRICTA (yaw_mean[i] < yaw_mean[i+1]); empate = fallo; el
    mensaje nombra los ``order`` implicados y sus ``yaw_mean``.
  - G-3: ``anchor.order == Monitor.order`` de M2.
  - G-2: filtro outliers ±2σ con cotas NO estrictas (mu-2σ <= y <= mu+2σ), de
    modo que σ=0 conserva todo; si el filtro vaciara el conjunto -> fallback a
    la media bruta.
  - G-9: ``created_at`` en UTC ISO-8601 con offset
    (``datetime.now(timezone.utc).isoformat()``).
  - G-6: N=0 (lista de monitores vacia) -> CalibrationError.
  - ``dead_band``: solo se PERSISTE tal cual (default 4.0).

Contrato publico (SRS-03 §3, con seams aditivos de ADR-M3-001 D1):
    run_calibration(...)  -> dict   # ejecuta, persiste y devuelve el mapa
    load_calibration(...) -> dict   # lee config/calibration.json y valida esquema
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

# Imports absolutos de los modulos hermanos (SDD-M3 §1.6). src/ ya esta en el
# pythonpath (responsabilidad del entorno de test y de M6); no se manipula
# sys.path dentro de este modulo.
from vision.pose_estimator import PoseEstimator   # M1 (SDD-M1)
from monitors.topology import get_monitors        # M2 (SDD-M2)


# ---------------------------------------------------------------------------
# Constantes y excepcion del modulo
# ---------------------------------------------------------------------------

# DEFAULT_CONFIG_PATH: ruta robusta a config/calibration.json anclada a la RAIZ
# del repo via __file__ (G-/D4). calibrate.py esta en src/calibration/, asi que
# la raiz del repo es parents[2]:
#   parents[0] = src/calibration
#   parents[1] = src
#   parents[2] = <raiz del repo>
# No es relativa al cwd (volatil).
DEFAULT_CONFIG_PATH: Path = Path(__file__).resolve().parents[2] / "config" / "calibration.json"

# Banda muerta por defecto (SRS-03 §3/§5). M3 solo la persiste; M4 la interpreta.
DEFAULT_DEAD_BAND: float = 4.0

# K minimo de muestras VALIDAS por monitor (SRS-03 §5; default 30).
DEFAULT_SAMPLES_PER_MONITOR: int = 30

# Multiplicador del tope de lecturas por monitor (G-1). El tope por defecto es
# 20 * samples_per_monitor: holgado para tolerar samples valid=False intercalados
# sin colgarse indefinidamente si M1 nunca produce K validas.
DEFAULT_MAX_READS_FACTOR: int = 20


class CalibrationError(Exception):
    """Error explicito de la calibracion de M3 (G-8).

    Se lanza ante: lista de monitores vacia (N=0, G-6), muestras validas
    insuficientes por monitor (G-1), no-monotonicidad estricta de los yaw_mean
    (M3-RF-004 / G-8), y esquema invalido o archivo ausente en
    ``load_calibration`` (M3-RF-005). En todos los casos de ``run_calibration``,
    el archivo de config NO se crea ni se modifica.
    """


# ---------------------------------------------------------------------------
# Prompt de produccion (seam de interaccion de usuario, ADR-M3-001 D2)
# ---------------------------------------------------------------------------

def _default_prompt(monitor_order: int, monitor: dict) -> None:
    """Prompt de produccion: guia al usuario a mirar el monitor ``order``.

    Mensaje minimo y reemplazable (SRS-03 no fija el medio de guia, laguna G-4):
    imprime la indicacion y espera ``input()`` (Enter) antes de recolectar. En
    test se inyecta un ``prompt`` headless que no bloquea (ADR-M3-001 D2).
    """
    input(f"Gire la cabeza hacia el monitor {monitor_order} (que la webcam vea su cara) y pulse Enter")


# ---------------------------------------------------------------------------
# Capa (b): calculo de yaw_mean por monitor (logica pura) — M3-RF-002
# ---------------------------------------------------------------------------

def _yaw_mean(yaws: list[float]) -> float:
    """yaw_mean de un monitor: descartar outliers ±2σ y luego promediar.

    Orden = outliers-then-mean en UNA sola pasada (ADR-M3-001 D3):
      1. mu = mean(yaws), sigma = std(yaws) poblacional (ddof=0).
      2. Conservar solo y con ``mu - 2σ <= y <= mu + 2σ`` (cotas NO estrictas,
         G-2/D3): con σ=0 todo ``y == mu`` cae dentro -> no se vacia el conjunto
         y yaw_mean == mu (clave para el mock de yaw fijo de M3-AC-001).
      3. yaw_mean = mean(conjunto_filtrado), casteado a ``float`` nativo de
         Python (NUNCA numpy.float64, contrato de tipos §3.2).

    ddof: se usa ``np.std`` con ddof=0 (desviacion poblacional). Decision de
    diseno documentada; con cotas no estrictas el caso σ=0 conserva todo.

    Fallback (G-2): si el filtro vaciara el conjunto (no deberia con cotas no
    estrictas, pero si teoricamente con NaN/inf patologicos), se cae a la media
    bruta del conjunto sin filtrar.
    """
    arr = np.asarray(yaws, dtype=np.float64)
    mu = arr.mean()
    sigma = arr.std()  # ddof=0 (poblacional) por defecto en numpy
    lower = mu - 2.0 * sigma
    upper = mu + 2.0 * sigma
    mask = (arr >= lower) & (arr <= upper)
    filtered = arr[mask]
    if filtered.size == 0:
        # G-2: fallback a la media bruta para no fallar por conjunto vacio.
        return float(mu)
    return float(filtered.mean())


# ---------------------------------------------------------------------------
# Capa (a): recoleccion de muestras por monitor — M3-RF-001, M3-AC-003
# ---------------------------------------------------------------------------

def _collect_valid_yaws(
    pose_estimator,
    order: int,
    samples_per_monitor: int,
    max_reads_per_monitor: int,
) -> list[float]:
    """Recolecta K=samples_per_monitor yaws VALIDOS del monitor ``order``.

    Lee ``pose_estimator.read()`` repetidamente, acumulando los ``yaw_deg`` de
    samples con ``valid is True`` y DESCARTANDO ``valid is False`` (M3-RF-001).
    Tope: no exceder ``max_reads_per_monitor`` lecturas (G-1). Si al agotar el
    tope hay <K validas -> CalibrationError (M3-AC-003); el llamador NO escribe
    archivo.
    """
    valid_yaws: list[float] = []
    reads = 0
    while len(valid_yaws) < samples_per_monitor:
        if reads >= max_reads_per_monitor:
            raise CalibrationError(
                f"Muestras validas insuficientes para el monitor order={order}: "
                f"se requerian {samples_per_monitor} muestras validas pero solo se "
                f"obtuvieron {len(valid_yaws)} tras agotar el tope de "
                f"{max_reads_per_monitor} lecturas. Revise la deteccion de cara / "
                f"la camara. No se ha escrito el archivo de calibracion."
            )
        sample = pose_estimator.read()
        reads += 1
        # Descartar valid=False (M3-RF-001). 'valid is True' es estricto para no
        # aceptar truthy distinto de bool nativo.
        if sample.get("valid") is True:
            valid_yaws.append(float(sample["yaw_deg"]))
    return valid_yaws


# ---------------------------------------------------------------------------
# Funcion publica: run_calibration — orquestacion (a)->(b)->(c)->(d)->(e)
# ---------------------------------------------------------------------------

def run_calibration(
    pose_estimator=None,
    get_monitors_fn=get_monitors,
    prompt=None,
    config_path=DEFAULT_CONFIG_PATH,
    samples_per_monitor: int = DEFAULT_SAMPLES_PER_MONITOR,
    dead_band: float = DEFAULT_DEAD_BAND,
    max_reads_per_monitor: int | None = None,
) -> dict:
    """Ejecuta la calibracion, persiste el mapa yaw->monitor y lo devuelve.

    Seams aditivos con default de produccion (ADR-M3-001 D1): llamar
    ``run_calibration()`` sin argumentos reproduce el comportamiento del SRS §3.

    Args:
        pose_estimator: objeto M1 (``start()/read()/stop()``). Si es ``None``,
            se construye ``PoseEstimator()`` de produccion (seam §4.1).
        get_monitors_fn: funcion M2 que devuelve ``list[Monitor]``; default = la
            real (seam §4.2). M3 solo usa el campo ``order`` y la cardinalidad N.
        prompt: callback ``prompt(monitor_order, monitor) -> None`` invocado
            ANTES de recolectar cada monitor (seam §4.3). Si es ``None`` se usa
            ``_default_prompt`` (consola + input()).
        config_path: ruta del JSON (seam §4.4); default ``DEFAULT_CONFIG_PATH``.
        samples_per_monitor: K minimo de muestras validas por monitor (default
            30).
        dead_band: banda muerta a persistir tal cual (default 4.0). M3 no la
            interpreta.
        max_reads_per_monitor: tope de lecturas por monitor (G-1). Si es
            ``None``, default = ``20 * samples_per_monitor``.

    Returns:
        El ``dict`` del mapa (esquema §3.2), el MISMO que se persistio.

    Raises:
        CalibrationError: N=0 (G-6), muestras validas insuficientes (G-1), o
            no-monotonicidad estricta (G-8). En todos los casos NO se escribe el
            archivo.
    """
    # interactive: True solo en produccion (sin prompt inyectado). Gobierna el
    # unico stdout ADICIONAL de confirmacion por monitor, garantizando salida
    # CERO cuando el llamador inyecta un prompt (tests headless de M3).
    interactive = prompt is None
    if prompt is None:
        prompt = _default_prompt
    if max_reads_per_monitor is None:
        max_reads_per_monitor = DEFAULT_MAX_READS_FACTOR * samples_per_monitor

    # (M2) Topologia vigente, ordenada por 'order' ascendente.
    monitors = list(get_monitors_fn())
    monitors.sort(key=lambda m: m["order"])

    # G-6: N=0 -> error explicito (sin anclas no hay mapa).
    if len(monitors) == 0:
        raise CalibrationError(
            "No se detectaron monitores (N=0): no es posible calibrar sin al "
            "menos un monitor. No se ha escrito el archivo de calibracion."
        )

    # Ciclo de vida del estimador: construir si None; start() al inicio y stop()
    # en finally (try/finally) para liberar recursos SIEMPRE.
    if pose_estimator is None:
        pose_estimator = PoseEstimator()

    pose_estimator.start()
    try:
        # (a) Recoleccion + (b) yaw_mean por monitor.
        anchors: list[dict] = []
        for monitor in monitors:
            order = int(monitor["order"])
            # (a) Indicar al usuario que mire al monitor ANTES de recolectar.
            prompt(order, monitor)
            valid_yaws = _collect_valid_yaws(
                pose_estimator,
                order,
                samples_per_monitor,
                max_reads_per_monitor,
            )
            # Confirmacion de captura SOLO en produccion (sin prompt inyectado):
            # feedback al usuario de que el monitor se registro. No altera el
            # dict, el archivo ni las excepciones; en tests (prompt inyectado) no
            # se emite.
            if interactive:
                print(f"Monitor {order} capturado.")
            # (b) yaw_mean (±2σ, cast a float nativo).
            yaw_mean = _yaw_mean(valid_yaws)
            anchors.append({"order": order, "yaw_mean": yaw_mean})
    finally:
        # Liberar recursos siempre, incluso ante excepcion (cara no detectada,
        # etc.). stop() de M1 es idempotente.
        pose_estimator.stop()

    # (d) Validacion de monotonicidad ESTRICTA antes de persistir (G-8). Si
    # falla -> CalibrationError nombrando los 'order' y sus yaw_mean; NO escribe.
    for i in range(len(anchors) - 1):
        a, b = anchors[i], anchors[i + 1]
        if not (a["yaw_mean"] < b["yaw_mean"]):
            raise CalibrationError(
                "Monotonicidad violada: el yaw_mean debe crecer estrictamente con "
                f"el order (izq->der). order={a['order']} tiene yaw_mean="
                f"{a['yaw_mean']} y order={b['order']} tiene yaw_mean="
                f"{b['yaw_mean']} (se esperaba {a['yaw_mean']} < {b['yaw_mean']}). "
                "Revise la disposicion fisica de los monitores o la orientacion de "
                "la camara. No se ha escrito el archivo de calibracion."
            )

    # (c) Fronteras = punto medio entre yaw_mean adyacentes; dead_band tal cual.
    # N-1 fronteras; N=1 -> [] (M3-RF-006).
    boundaries: list[dict] = []
    for i in range(len(anchors) - 1):
        a, b = anchors[i], anchors[i + 1]
        boundaries.append(
            {
                "between": [int(a["order"]), int(b["order"])],
                "yaw": float((a["yaw_mean"] + b["yaw_mean"]) / 2.0),
                "dead_band": float(dead_band),
            }
        )

    # Construir el mapa (todos los numeros nativos de Python; created_at UTC
    # ISO-8601 con offset, G-9).
    calibration = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "anchors": anchors,
        "boundaries": boundaries,
    }

    # (e) Persistencia atomica (tmp + os.replace). Es la ULTIMA accion: solo se
    # ejecuta si (a)-(d) tuvieron exito, de modo que cualquier abort previo deja
    # el sistema sin crear/modificar el archivo (M3-AC-003).
    _write_atomic(config_path, calibration)

    # Devuelve el MISMO dict persistido (round-trip estructural, M3-AC-004).
    return calibration


def _write_atomic(config_path, calibration: dict) -> None:
    """Escribe el JSON de forma atomica: crea el dir padre, tmp + os.replace.

    Evita dejar un JSON corrupto si el proceso muere a mitad de escritura
    (SDD-M3 §5.6 / T-4).
    """
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(calibration, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


# ---------------------------------------------------------------------------
# Funcion publica: load_calibration — carga y validacion de esquema (e')
# ---------------------------------------------------------------------------

def load_calibration(config_path=DEFAULT_CONFIG_PATH) -> dict:
    """Lee ``config_path``, valida el esquema y devuelve el ``dict`` (M3-RF-005).

    Esquema validado (§3.2/§3.5):
      - ``created_at``: str.
      - ``anchors``: list de {``order``: int, ``yaw_mean``: number}.
      - ``boundaries``: list de {``between``: [int, int], ``yaw``: number,
        ``dead_band``: number}.

    Tras cargar, ``between`` es ``list`` (no ``tuple``) y los numeros son
    ``int``/``float`` nativos (JSON ya los entrega asi; no hay numpy.* en disco).

    Args:
        config_path: ruta del JSON (seam §4.4); default ``DEFAULT_CONFIG_PATH``.

    Returns:
        El ``dict`` de calibracion (esquema §3.2).

    Raises:
        CalibrationError: si el archivo no existe, no parsea, o el esquema es
            invalido. (Decision documentada G-8/§5.6: se usa la excepcion
            dedicada del modulo, no FileNotFoundError, para uniformidad.)
    """
    path = Path(config_path)
    if not path.exists():
        raise CalibrationError(f"El archivo de calibracion no existe: {path}")

    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        raise CalibrationError(
            f"No se pudo leer/parsear el archivo de calibracion {path}: {exc}"
        ) from exc

    _validate_schema(data, path)
    return data


def _is_number(value) -> bool:
    """True si value es un numero (int/float) de Python, excluyendo bool.

    bool es subclase de int en Python; se excluye explicitamente para no aceptar
    True/False como numeros del esquema.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_schema(data, path) -> None:
    """Valida el esquema estructural (§3.2/§3.5). Lanza CalibrationError si falla."""
    if not isinstance(data, dict):
        raise CalibrationError(
            f"Esquema invalido en {path}: la raiz debe ser un objeto JSON."
        )

    # created_at: str
    if not isinstance(data.get("created_at"), str):
        raise CalibrationError(
            f"Esquema invalido en {path}: 'created_at' debe ser str."
        )

    # anchors: list de {order:int, yaw_mean:number}
    anchors = data.get("anchors")
    if not isinstance(anchors, list):
        raise CalibrationError(
            f"Esquema invalido en {path}: 'anchors' debe ser una lista."
        )
    for idx, anchor in enumerate(anchors):
        if not isinstance(anchor, dict):
            raise CalibrationError(
                f"Esquema invalido en {path}: anchors[{idx}] debe ser un objeto."
            )
        if not isinstance(anchor.get("order"), int) or isinstance(anchor.get("order"), bool):
            raise CalibrationError(
                f"Esquema invalido en {path}: anchors[{idx}]['order'] debe ser int."
            )
        if not _is_number(anchor.get("yaw_mean")):
            raise CalibrationError(
                f"Esquema invalido en {path}: anchors[{idx}]['yaw_mean'] debe ser "
                "un numero."
            )

    # boundaries: list de {between:[int,int], yaw:number, dead_band:number}
    boundaries = data.get("boundaries")
    if not isinstance(boundaries, list):
        raise CalibrationError(
            f"Esquema invalido en {path}: 'boundaries' debe ser una lista."
        )
    for idx, boundary in enumerate(boundaries):
        if not isinstance(boundary, dict):
            raise CalibrationError(
                f"Esquema invalido en {path}: boundaries[{idx}] debe ser un objeto."
            )
        between = boundary.get("between")
        if (
            not isinstance(between, list)
            or len(between) != 2
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in between)
        ):
            raise CalibrationError(
                f"Esquema invalido en {path}: boundaries[{idx}]['between'] debe ser "
                "una lista de 2 enteros."
            )
        if not _is_number(boundary.get("yaw")):
            raise CalibrationError(
                f"Esquema invalido en {path}: boundaries[{idx}]['yaw'] debe ser un "
                "numero."
            )
        if not _is_number(boundary.get("dead_band")):
            raise CalibrationError(
                f"Esquema invalido en {path}: boundaries[{idx}]['dead_band'] debe ser "
                "un numero."
            )
