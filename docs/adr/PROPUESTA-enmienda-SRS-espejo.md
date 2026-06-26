# PROPUESTA de enmienda al SRS — Correccion de camara espejada (mirror)

| Campo | Valor |
|---|---|
| Tipo | Propuesta de enmienda a `spec/` (NO se edita `spec/` desde aqui) |
| Modulos | SRS-01 (M1 / vision), SRS-03 (M3 / calibration), SRS-06 (M6 / orchestrator) |
| Fecha | 2026-06-25 |
| ADR | `docs/adr/ADR-M3-002-auto-deteccion-y-correccion-de-camara-espejada.md` |
| SDD | `docs/sdd/SDD-M1-mirror-addendum.md`, `docs/sdd/SDD-M3-mirror-addendum.md` |
| Estado | PROPUESTO (requiere ratificacion humana antes de aplicar a `spec/`) |

> Este documento contiene el **texto literal** propuesto para los nuevos requisitos
> y la modificacion de los existentes. El ARQUITECTO no edita `spec/` ni `src/`. La
> aplicacion de estos cambios al SRS requiere ratificacion humana (ver ADR-M3-002
> §7). Sin emojis.

---

## A. SRS-01-vision (M1)

### A.1 Nuevo requisito M1-RF-007 (añadir a §4)
> **M1-RF-007** Soportar correccion opcional de **camara espejada** mediante un
> parametro de constructor `mirror: bool` (default `False`). Cuando `mirror=True`,
> el `yaw_deg` publicado es la **negacion exacta** del yaw estimado
> (`corrected = -raw`); cuando `mirror=False`, el comportamiento es identico al
> actual (identidad). M1 NO detecta el espejo ni lee disco ni conoce monitores: solo
> recibe el `bool` ya decidido aguas arriba (M3) y propagado por M6. El parametro es
> una extension **aditiva** del constructor; el contrato publico
> `start()/read()/stop()` y el `PoseSample` (`{yaw_deg, ts, valid}`) no cambian.

### A.2 Modificacion de §3 (Contrato de E/S) — artefacto
Texto actual:
> **Artefacto producido:** `src/vision/pose_estimator.py` exponiendo `class
> PoseEstimator` con metodos `start()`, `read() -> PoseSample`, `stop()`.

Texto propuesto (añadir frase):
> **Artefacto producido:** `src/vision/pose_estimator.py` exponiendo `class
> PoseEstimator` con metodos `start()`, `read() -> PoseSample`, `stop()`. El
> constructor acepta, ademas de `camera_index`, un parametro opcional
> `mirror: bool = False` (M1-RF-007) que corrige por negacion el yaw de una webcam
> espejada; con su default se preserva el contrato historico.

### A.3 Modificacion de §3.2 (convencion de signo) — nota de espejo
Añadir nota tras la definicion del signo de `yaw_deg`:
> Nota (M1-RF-007): la convencion de signo anterior asume una webcam **no
> espejada**. Para webcams que entregan el frame espejado horizontalmente, la
> correccion se activa via `mirror=True` (negacion exacta del yaw); la deteccion del
> espejo es responsabilidad de M3 (SRS-03) y su propagacion de M6 (SRS-06).

### A.4 Nuevo criterio de aceptacion M1-AC-005 (añadir a §6)
> **M1-AC-005** Test de negacion de espejo: con un `landmark_detector`/frame
> inyectado que produzca un yaw no nulo conocido, dos estimadores con el mismo
> input cumplen `PoseEstimator(mirror=True).yaw == -PoseEstimator(mirror=False).yaw`
> (igualdad exacta de floats); el default `mirror=False` preserva el valor. Comando:
> `pytest tests/test_vision_mirror.py`.

---

## B. SRS-03-calibration (M3)

### B.1 Modificacion de M3-RF-004 (§4)
Texto actual:
> **M3-RF-004** Validar monotonicidad: los `yaw_mean` deben crecer con `order`; si
> no, abortar con mensaje de error claro (setup fisico/camara inconsistente).

Texto propuesto:
> **M3-RF-004** Clasificar la **tendencia** de los `yaw_mean` crudos con `order`
> (izq->der) y actuar segun: **(a)** estrictamente **creciente** -> camara normal,
> `mirror=false`, persistir las anclas tal cual; **(b)** estrictamente
> **decreciente** -> webcam espejada, `mirror=true`, **normalizar** las anclas por
> negacion (quedan estrictamente crecientes, conservando el mapeo `order<->ancla`) y
> emitir un aviso claro al usuario; **(c)** cualquier **otro** patron (ni
> estrictamente creciente ni estrictamente decreciente, incluidos empates) ->
> abortar con mensaje de error claro (setup fisico/camara inconsistente) sin escribir
> el archivo. Con N=2 la rama (b) es ambigua entre webcam espejada y montaje
> invertido; se asume espejo y se avisa (ambiguedad irreducible). Con N>=3, una
> webcam espejada produce reversion perfecta (decreciente en todos los pares),
> distinguible de un montaje erroneo (no-monotono, que cae en la rama (c)).

### B.2 Nuevo requisito M3-RF-007 (añadir a §4)
> **M3-RF-007** **Auto-detectar** la condicion de webcam espejada durante la
> calibracion a partir de la tendencia estrictamente decreciente de los `yaw_mean`
> crudos, corregirla por negacion (M3-RF-004 rama (b)) y **persistir** el flag
> `mirror: bool` en `config/calibration.json`. La deteccion no requiere que el
> usuario configure nada. La recoleccion de calibracion se realiza con el estimador
> en modo crudo (`mirror=false`) para que la deteccion opere sobre el yaw sin
> corregir.

### B.3 Modificacion de §3 (esquema) — campo `mirror`
Esquema actual:
```json
{
  "created_at": "ISO-8601",
  "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
  "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
}
```
Esquema propuesto (añadir `mirror`):
```json
{
  "created_at": "ISO-8601",
  "mirror": false,
  "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
  "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
}
```
Nota de validacion (M3-RF-005): `load_calibration()` valida `mirror` como `bool`; si
el campo **falta** (config previo a esta funcionalidad) se asume `false`
(retro-compatible) y el dict devuelto se normaliza incluyendo `"mirror": false`. Las
`anchors` persistidas son siempre estrictamente crecientes.

### B.4 Redefinicion de M3-AC-002 (§6)
Texto actual:
> **M3-AC-002** Test de no-monotonicidad: yaw del monitor derecho menor que el
> izquierdo -> aborta con error. Comando: `pytest tests/test_calib_nonmonotonic.py`.

Texto propuesto:
> **M3-AC-002** Test de patron **genuinamente no-monotono** (N>=3), p.ej.
> `yaw_mean = [-20, 10, 0]` (sube y luego baja) o un empate -> `run_calibration`
> aborta con `CalibrationError` y **no** escribe archivo. (NOTA: el caso historico de
> "derecho < izquierdo" con N=2, estrictamente decreciente, **ya NO aborta**: se
> detecta como webcam espejada y se cubre en M3-AC-006.) Comando:
> `pytest tests/test_calib_nonmonotonic.py`.

### B.5 Nuevos criterios de aceptacion (§6)
> **M3-AC-006** Auto-deteccion de espejo: con un `PoseEstimator` mock que emite
> `yaw_mean` crudos **estrictamente decrecientes** por monitor (N>=2),
> `run_calibration` NO aborta; el mapa persistido tiene `"mirror": true` y `anchors`
> estrictamente **crecientes** (negadas), y las `boundaries` son los puntos medios de
> las anclas normalizadas. Comando: `pytest tests/test_calib_mirror_detect.py`.
>
> **M3-AC-007** Round-trip con espejo: tras un run con espejo, `load_calibration()`
> recupera `"mirror": true`, esquema valido y `anchors` crecientes. Comando:
> `pytest tests/test_calib_mirror_roundtrip.py`.
>
> **M3-AC-008** Retro-compatibilidad: `load_calibration()` sobre un JSON **sin**
> campo `mirror` devuelve `mirror=false` y no lanza error. Comando:
> `pytest tests/test_calib_mirror_legacy.py`.

> Nota: M3-AC-006 reconcilia ademas el "M3-AC-006 inexistente" señalado en
> SDD-M3 §1.3 / §6 (G-7): este es el AC-006 que ahora si existe, con semantica de
> espejo.

---

## C. SRS-06-orchestrator (M6)

### C.1 Nuevo requisito M6-RF-006 (añadir a §4)
> **M6-RF-006** En **modo normal**, M6 lee el campo `mirror` de la calibracion
> cargada (M3) y lo propaga a la construccion de `PoseEstimator(mirror=...)` (M1),
> de modo que el yaw de runtime quede en el mismo marco corregido que las anclas
> persistidas. En **modo `--calibrate`**, M6 construye el `PoseEstimator` en modo
> crudo (`mirror=false`) para que la deteccion de espejo de M3 (M3-RF-007) opere
> sobre el yaw sin corregir. M6 no reinterpreta el flag: solo lo lee y lo propaga.

### C.2 Nuevo criterio de aceptacion M6-AC-004 (§6)
> **M6-AC-004** Test de wiring de espejo: con `load_calibration` mockeado
> devolviendo `mirror=true`, el `PoseEstimator` de modo normal se construye con
> `mirror=true` (verificado por un seam/espia de construccion); con `mirror=false` o
> ausente, se construye con `mirror=false`. Comando:
> `pytest tests/test_orchestrator_mirror.py`.

### C.3 Nota (M4 sin cambios)
M4 (Decider) **no** se modifica: consume `anchors`/`boundaries` ya en marco corregido
(anclas crecientes) e ignora la clave top-level `mirror`. No se añade ningun requisito
a SRS-04.

---

## D. Resumen de IDs

| ID | Tipo | Modulo | Descripcion |
|---|---|---|---|
| M1-RF-007 | NUEVO | M1 | Correccion opcional de espejo por constructor (`mirror`, negacion exacta). |
| M1-AC-005 | NUEVO | M1 | Verifica negacion exacta y default preservador. |
| M3-RF-004 | MODIFICADO | M3 | Clasificacion de tendencia (creciente/decreciente/otro) con auto-deteccion. |
| M3-RF-007 | NUEVO | M3 | Auto-deteccion + persistencia del flag `mirror`. |
| M3-AC-002 | REDEFINIDO | M3 | Ahora cubre no-monotonia genuina N>=3 (decreciente-N=2 deja de abortar). |
| M3-AC-006 | NUEVO | M3 | Auto-deteccion de espejo: mirror=true, anclas negadas crecientes. |
| M3-AC-007 | NUEVO | M3 | Round-trip con `mirror=true`. |
| M3-AC-008 | NUEVO | M3 | Retro-compatibilidad: config sin `mirror` -> false. |
| (§3 schema) | MODIFICADO | M3 | Campo `"mirror": bool` en `calibration.json`. |
| M6-RF-006 | NUEVO | M6 | M6 lee `mirror` y lo propaga a M1 (normal); crudo en `--calibrate`. |
| M6-AC-004 | NUEVO | M6 | Wiring de espejo verificado. |
