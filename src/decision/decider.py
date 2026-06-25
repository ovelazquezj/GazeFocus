"""M4 / decision — Logica de decision de foco (Decider).

Convierte el flujo de yaw de M1 (``PoseSample``) en una decision ESTABLE de
"monitor objetivo" (``target_order``), aplicando, en este orden fijo
(ADR-M4-001 D-order):

    (b) validez -> (a) suavizado -> (c) mapeo -> (d) banda muerta ->
    (e) debounce -> (f) idempotencia

M4 SOLO decide y emite eventos (``FocusEvent``): NO da foco a ventanas (eso es
M5), NO llama a Win32, NO conoce ventanas ni geometria de pantallas, NO escribe
a disco y NO mantiene estado global mutable fuera del objeto ``Decider``. El
reloj es LOGICO: la unica fuente de tiempo del debounce es ``sample["ts"]``
(ADR-M4-001 D-clock), lo que garantiza determinismo reproducible (M4-AC-006).

Fuente de verdad:
  - docs/sdd/SDD-M4.md (v1.0) — diseno por capas (a)-(f), seams, contrato.
  - docs/adr/ADR-M4-001 — D-clock (reloj logico = ts), D-order (banda muerta
    antes que debounce), D-weights (pesos lineales [1..K], K=5, renormalizados),
    D-g5 (dead_band = RADIO; |yaw - b.yaw| <= dead_band), D-inject (mapa por
    constructor, stream por update).

Resoluciones ratificadas del checkpoint humano aplicadas (no improvisadas):
  - G-5: dead_band = RADIO (semi-anchura); dentro de banda muerta si
    abs(yaw_suavizado - b.yaw) <= b.dead_band (SDD-M4 §5.3, variante
    D-principal). NO se implementa la alternativa dead_band/2.
  - G-1: pesos lineales crecientes [1, 2, ..., K] por defecto (mayor peso al mas
    reciente), renormalizados sobre el sub-buffer presente (SDD-M4 §5.1);
    weights de longitud != k -> ValueError explicito.
  - G-2: T_s = debounce_ms / 1000.0 (comparacion en segundos), comparacion >=
    (no estricta); el ts del FocusEvent es el del sample que CONFIRMA el cambio
    (SDD-M4 §5.4).
  - Reloj logico = sample["ts"]; sin reloj de pared ni parametro clock
    (SDD-M4 §3.4, §5.7).
  - valid=False: se descarta al entrar, sin tocar el buffer de suavizado NI el
    reloj de debounce; update devuelve None (SDD-M4 §5.6).
  - Estado inicial: target_actual arranca None; el primer target confirmado se
    emite tras cumplir el debounce; con target_actual is None la banda muerta NO
    aplica (no hay banda actual que defender) -> candidato inicial = order_geom
    crudo (SDD-M4 §5.5, G-5c).
  - Tipos nativos: yaw_suavizado y los campos del FocusEvent se castean a
    float/int nativos de Python (nunca numpy.*); el FocusEvent tiene EXACTAMENTE
    dos claves: target_order (int) y ts (float) (SDD-M4 §3.3).

Contrato publico (SDD-M4 §3.3):
    class Decider:
        def __init__(self, calibration, k=5, weights=None, debounce_ms=500.0,
                     dead_band_override=None) -> None: ...
        def update(self, sample) -> dict | None: ...
"""

from __future__ import annotations

from collections import deque

import numpy as np

# Convencion de imports del proyecto (SDD-M4 §1.6): imports absolutos con src/
# en el pythonpath. M4 lee los samples como dicts planos y NO importa
# PoseSample de M1 ni load_calibration de M3 en tiempo de ejecucion, para
# mantener M4 desacoplado de M1/M3 (sin camara, sin disco, sin I/O). El tipo
# PoseSample/Calibration es un contrato de dict (SDD-M4 §3.1/§3.2), no una
# dependencia de import.


# ---------------------------------------------------------------------------
# Defaults de produccion (SDD-M4 §3.3, §5.1, §5.4)
# ---------------------------------------------------------------------------

# Tamano de ventana del suavizado (M4-RF-001). Default 5 (SRS-04 §4).
DEFAULT_K: int = 5

# T del debounce en milisegundos (M4-RF-005). Default 500 ms (SRS-04 §4).
DEFAULT_DEBOUNCE_MS: float = 500.0


class Decider:
    """Decisor de foco estable yaw -> target_order (M4, modulo critico).

    Mantiene TODO su estado interno (buffer de yaws validos, target actual,
    candidato y su marca de tiempo); no hay estado global mutable. Es una
    funcion de estado puro sobre la secuencia de samples: no arranca camara, no
    toca disco y no consulta reloj de pared.
    """

    def __init__(
        self,
        calibration: dict,
        k: int = DEFAULT_K,
        weights=None,
        debounce_ms: float = DEFAULT_DEBOUNCE_MS,
        dead_band_override=None,
    ) -> None:
        """Construye el Decider con el mapa de calibracion en memoria.

        Args:
            calibration: dict de ``load_calibration()`` (M3) EN MEMORIA (esquema
                SDD-M3 §3.2). M4 NO lo lee de disco; lo recibe ya cargado
                (ADR-M4-001 D-inject). Se usan ``boundaries`` (campos ``yaw`` y
                ``dead_band``) para el mapeo (§5.2) y la banda muerta (§5.3).
            k: tamano de la ventana del suavizado (M4-RF-001). Default 5.
            weights: pesos del suavizado. ``None`` -> lineales crecientes
                ``[1, 2, ..., k]`` (mayor peso al mas reciente; §5.1). Una
                secuencia de longitud ``k`` se usa tal cual. Longitud distinta de
                ``k`` -> ValueError (G-1).
            debounce_ms: T del debounce en MILISEGUNDOS (M4-RF-005). Default 500.
                Internamente se convierte a segundos (``T_s = debounce_ms/1000``)
                porque ``ts`` esta en segundos (§5.4).
            dead_band_override: ``None`` -> usar ``boundary.dead_band`` de cada
                frontera del mapa (fuente normativa M3). Un valor -> aplicarlo a
                TODAS las fronteras (§3.3.1).

        Raises:
            ValueError: si ``k`` no es un entero positivo o si ``weights`` tiene
                longitud distinta de ``k`` (G-1).
        """
        # --- k: entero positivo ---
        if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
            raise ValueError(
                f"k debe ser un entero positivo; se recibio k={k!r}."
            )
        self._k: int = k

        # --- pesos del suavizado (G-1, §5.1) ---
        # None -> lineales crecientes [1..k] (mayor peso al mas reciente).
        # Longitud incorrecta -> error explicito.
        if weights is None:
            weights_arr = np.arange(1, k + 1, dtype=np.float64)
        else:
            weights_arr = np.asarray(weights, dtype=np.float64)
            if weights_arr.ndim != 1 or weights_arr.shape[0] != k:
                raise ValueError(
                    "weights debe ser una secuencia de longitud k="
                    f"{k}; se recibio una secuencia de longitud "
                    f"{weights_arr.shape[0] if weights_arr.ndim == 1 else weights_arr.shape}."
                )
        # weights_arr esta alineado del mas viejo (indice 0) al mas reciente
        # (indice -1): w[-1] es el peso del sample mas reciente.
        self._weights: np.ndarray = weights_arr

        # --- debounce: ms -> s (§5.4, G-2) ---
        self._t_s: float = float(debounce_ms) / 1000.0

        # --- fronteras del mapa de M3 (§3.2) ---
        # Se asumen ordenadas por 'yaw' ascendente (invariante M3, SDD-M3 §3.5);
        # M4 confia en el productor (no re-valida; T-3/G-5b). Se extraen
        # (yaw, dead_band) por frontera, aplicando dead_band_override si procede.
        raw_boundaries = calibration.get("boundaries", [])
        self._boundary_yaws: list[float] = []
        self._boundary_dead_bands: list[float] = []
        for b in raw_boundaries:
            self._boundary_yaws.append(float(b["yaw"]))
            if dead_band_override is None:
                self._boundary_dead_bands.append(float(b["dead_band"]))
            else:
                self._boundary_dead_bands.append(float(dead_band_override))

        # --- estado mutable del Decider ---
        # Buffer FIFO de los ultimos k yaws VALIDOS (mas viejo a la izquierda,
        # mas reciente a la derecha). valid=False NO entra aqui (§5.6).
        self._buffer: deque[float] = deque(maxlen=k)
        # target actual confirmado; None hasta el primer evento (M4-RF-007).
        self._target_actual = None
        # candidato en curso del debounce y el ts (de sample valido) en que
        # aparecio por primera vez (§5.4).
        self._candidate_order = None
        self._candidate_since_ts = None

    # -----------------------------------------------------------------------
    # API publica
    # -----------------------------------------------------------------------

    def update(self, sample: dict) -> dict | None:
        """Procesa un PoseSample y devuelve un FocusEvent o None.

        Orden de evaluacion (ADR-M4-001 D-order):
            (b) validez -> (a) suavizado -> (c) mapeo -> (d) banda muerta ->
            (e) debounce -> (f) idempotencia.

        Args:
            sample: dict con claves ``yaw_deg`` (float), ``ts`` (float, segundos)
                y ``valid`` (bool) (contrato M1, SDD-M1 §3.1 / SDD-M4 §3.1).

        Returns:
            ``{"target_order": int, "ts": float}`` SOLO cuando se confirma un
            cambio a un monitor DISTINTO del actual; ``None`` en cualquier otro
            caso (sample invalido, sin candidato, candidato == actual, o
            candidato aun no confirmado por debounce).
        """
        # (b) Filtro de validez (M4-RF-002, §5.6). 'valid is True' es estricto
        # (no acepta truthy distinto de bool nativo, coherente con M3). Un sample
        # invalido se descarta SIN tocar el buffer de suavizado NI el reloj de
        # debounce (su ts no avanza la ventana), y update devuelve None.
        if sample.get("valid") is not True:
            return None

        # (a) Suavizado: media movil ponderada de los ultimos k validos (§5.1).
        self._buffer.append(float(sample["yaw_deg"]))
        yaw_smoothed = self._smoothed_yaw()  # float nativo

        # (c) Mapeo yaw_suavizado -> order geometrico crudo (§5.2). Comparacion
        # estricta '>' (yaw exactamente en la frontera cae a la banda izquierda).
        # N=1 (sin fronteras) -> order_geom == 0 para todo yaw.
        order_geom = self._order_geom(yaw_smoothed)  # int nativo

        # (d) Banda muerta (histeresis espacial, §5.3, G-5). Decide el candidato.
        candidate = self._apply_dead_band(order_geom, yaw_smoothed)

        # (e) Debounce temporal + (f) idempotencia (§5.4, §5.5). Decide el
        # retorno: FocusEvent si se confirma un cambio distinto del actual, o
        # None en cualquier otro caso.
        ts = float(sample["ts"])
        return self._debounce_and_decide(candidate, ts)

    # -----------------------------------------------------------------------
    # (a) Suavizado — media movil ponderada lineal (M4-RF-001, §5.1)
    # -----------------------------------------------------------------------

    def _smoothed_yaw(self) -> float:
        """Media movil ponderada del buffer presente, casteada a float nativo.

        Con ``m < k`` validos (arranque) se usan los ``m`` pesos de las ``m``
        posiciones MAS RECIENTES y se renormaliza por su suma (§5.1): un solo
        valido da ``yaw_suavizado == yaw_0``. El buffer esta ordenado del mas
        viejo (izq) al mas reciente (der), igual que ``self._weights``, por eso
        se toman los ULTIMOS ``m`` pesos.
        """
        buf = np.asarray(self._buffer, dtype=np.float64)
        m = buf.shape[0]
        # Pesos alineados a las m posiciones mas recientes del buffer.
        w = self._weights[-m:]
        smoothed = float(np.dot(w, buf) / np.sum(w))
        return smoothed

    # -----------------------------------------------------------------------
    # (c) Mapeo yaw -> order geometrico (M4-RF-003, §5.2)
    # -----------------------------------------------------------------------

    def _order_geom(self, yaw_smoothed: float) -> int:
        """order_geom = count(b in boundaries : yaw_smoothed > b.yaw).

        Comparacion estricta '>' (G-4): un yaw EXACTAMENTE igual a una frontera
        se asigna a la banda izquierda (order menor). Con ``boundaries == []``
        (N=1) el conteo es 0 -> order_geom == 0 para todo yaw (G-7).
        """
        order = 0
        for b_yaw in self._boundary_yaws:
            if yaw_smoothed > b_yaw:
                order += 1
        return int(order)

    # -----------------------------------------------------------------------
    # (d) Banda muerta — histeresis espacial (M4-RF-004, §5.3, G-5)
    # -----------------------------------------------------------------------

    def _apply_dead_band(self, order_geom: int, yaw_smoothed: float) -> int:
        """Devuelve el candidato tras aplicar la banda muerta (radio, G-5).

        - Si ``target_actual is None`` (arranque, G-5c): NO hay banda actual que
          defender, asi que la banda muerta NO aplica; el candidato es el
          ``order_geom`` crudo.
        - Si ``order_geom == target_actual``: no se propone cambio; el candidato
          es el actual.
        - Si ``order_geom != target_actual``: se examina la PRIMERA frontera en
          la direccion del movimiento (la adyacente a la banda actual; G-6). Si
          ``abs(yaw_smoothed - b.yaw) <= b.dead_band``, el yaw esta DENTRO de la
          banda muerta -> se mantiene el target actual (candidato := actual). Si
          esta FUERA, el candidato es ``order_geom`` (cambio propuesto, sujeto a
          debounce).
        """
        # Arranque: sin banda actual que defender, la histeresis no aplica.
        if self._target_actual is None:
            return order_geom

        # Mismo order que el actual: no hay cruce que examinar.
        if order_geom == self._target_actual:
            return self._target_actual

        # Cruce propuesto: identificar la frontera adyacente a la banda actual en
        # la direccion del movimiento (G-6). Las fronteras estan indexadas de
        # modo que la frontera i separa la banda i de la banda i+1.
        if order_geom > self._target_actual:
            # Movimiento hacia la derecha (order creciente): la frontera adyacente
            # a la banda actual es la de indice target_actual.
            boundary_idx = self._target_actual
        else:
            # Movimiento hacia la izquierda (order decreciente): la frontera
            # adyacente a la banda actual es la de indice target_actual - 1.
            boundary_idx = self._target_actual - 1

        b_yaw = self._boundary_yaws[boundary_idx]
        b_dead_band = self._boundary_dead_bands[boundary_idx]

        # G-5 (RADIO): dentro de la banda muerta -> mantener el target actual.
        if abs(yaw_smoothed - b_yaw) <= b_dead_band:
            return self._target_actual

        # Fuera de la banda muerta -> proponer el order geometrico.
        return order_geom

    # -----------------------------------------------------------------------
    # (e) Debounce + (f) idempotencia (M4-RF-005/006/007, §5.4, §5.5)
    # -----------------------------------------------------------------------

    def _debounce_and_decide(self, candidate: int, ts: float) -> dict | None:
        """Aplica el debounce temporal sobre el candidato y decide el retorno.

        Reloj logico = ``ts`` del sample valido (§3.4). Comparacion ``>= T_s``
        (no estricta, G-2). El ts del evento es el del sample que CONFIRMA.
        """
        # (1) candidato == actual: no hay cambio pendiente; limpiar la ventana e
        # idempotencia -> None (M4-RF-006, §5.5).
        if candidate == self._target_actual:
            self._candidate_order = None
            self._candidate_since_ts = None
            return None

        # (2) candidato distinto del actual y distinto del candidato en curso:
        # arranca una NUEVA ventana de debounce; aun no se confirma.
        if candidate != self._candidate_order:
            self._candidate_order = candidate
            self._candidate_since_ts = ts
            return None

        # (3) candidato distinto del actual y == candidato en curso (se repite):
        # confirmar si la ventana alcanza T_s (comparacion >= no estricta).
        if ts - self._candidate_since_ts >= self._t_s:
            self._target_actual = candidate
            # Limpiar la ventana tras confirmar.
            self._candidate_order = None
            self._candidate_since_ts = None
            # FocusEvent con EXACTAMENTE dos claves y tipos nativos (§3.3). El ts
            # es el del sample que confirmo (§5.4, G-2b).
            return {"target_order": int(candidate), "ts": float(ts)}

        # Aun no se alcanza T_s: sigue acumulando -> None.
        return None
