# SDD-M1 (addendum) — Correccion opcional de camara espejada (mirror) en PoseEstimator

| Campo | Valor |
|---|---|
| Documento | SDD addendum (extiende `docs/sdd/SDD-M1.md` v1.0) |
| Modulo | M1 / vision |
| Fuente de verdad | `spec/SRS-01-vision.md` (v1.0) + enmienda propuesta (M1-RF-007) |
| ADR asociado | `docs/adr/ADR-M3-002-auto-deteccion-y-correccion-de-camara-espejada.md` (D1, D4) |
| Estado | DRAFT |
| Artefacto afectado | `src/vision/pose_estimator.py` (extension ADITIVA; no rompe firma) |

> Solo diseño. No contiene codigo de produccion. Las firmas y nombres son
> contrato de diseño para el agente implementador. Sin emojis.

---

## 1. Alcance del addendum
Añadir a `PoseEstimator` un parametro de constructor **aditivo y opcional**
`mirror: bool = False` que, cuando es `True`, **niega exactamente** el yaw estimado
antes de publicarlo, corrigiendo el efecto de una webcam que entrega el frame
espejado horizontalmente. Cubre el nuevo requisito **M1-RF-007**.

Este addendum **no** modifica ninguna otra capa de SDD-M1: captura (a), deteccion
de landmarks (b), submuestreo (d) y publicacion (e) quedan igual. El cambio vive
exclusivamente al final de la capa (c) de estimacion de yaw (SDD-M1 §2.5, §5.3).

Trazabilidad del modelo de correccion (negacion exacta vs flip) y de por que solo
toca el yaw: ADR-M3-002 D1.

---

## 2. Contrato publico extendido (aditivo)

Firma actual (SDD-M1 §5.8):
```
PoseEstimator(
    camera_index: int = 0,
    target_fps: int = 15,
    frame_source: FrameSource | None = None,
    landmark_detector: LandmarkDetector | None = None,
)
```

Firma extendida (este addendum):
```
PoseEstimator(
    camera_index: int = 0,
    target_fps: int = 15,
    frame_source: FrameSource | None = None,
    landmark_detector: LandmarkDetector | None = None,
    mirror: bool = False,            # NUEVO — correccion de espejo (M1-RF-007)
)
```

- `mirror` es **keyword-compatible** y va al final: ninguna llamada posicional
  existente se rompe. Default `False` -> comportamiento **identico** al actual
  (identidad sobre el yaw).
- La superficie publica `start()/read()/stop()` y el contrato `PoseSample`
  (`{yaw_deg, ts, valid}`) **no cambian**. `mirror` solo altera el **valor** de
  `yaw_deg`, no su tipo ni las claves.
- M1 **no** lee disco ni conoce monitores (SRS-01 §5): recibe el bool ya decidido
  por M3 y propagado por M6. La responsabilidad de M1 es exclusivamente aplicar la
  correccion escalar.

---

## 3. Diseño por capas del cambio

### 3.1 Estado del constructor
- Sanear y guardar el flag como un **signo** precomputado:
  ```
  self._mirror = bool(mirror)
  self._mirror_sign = -1.0 if self._mirror else +1.0
  ```
- Politica de saneamiento (coherente con el saneamiento de `target_fps` en M1):
  cualquier valor se castea con `bool(...)`. No se acepta `None` como "auto"
  (M1 no decide; si llegara `None` se trata como `False`). Documentado.

### 3.2 Aplicacion en la capa (c) de estimacion de yaw
- Punto exacto: al final de `_estimate_yaw(...)`, **despues** de extraer
  `yaw_deg` de la matriz de rotacion y de las guardas anti-NaN/inf, y **antes** de
  devolverlo:
  ```
  yaw_deg = yaw_deg * self._mirror_sign
  return yaw_deg
  ```
- Asi el valor que llega a la capa (e) de publicacion ya esta corregido; `_publish`
  y `_publish_invalid` **no cambian**.
- Orden respecto a las guardas: la negacion se aplica **solo a un yaw valido y
  finito**. Si la estimacion devuelve `None` (sin cara, `solvePnP` fallo, pose
  degenerada), no hay negacion: el lazo publica `valid=False` con `yaw_deg=0.0`
  como hoy. La negacion de `0.0` seria `0.0` de todos modos (signo inocuo), pero por
  diseño la rama invalida ni siquiera la ejecuta.

### 3.3 Invariantes preservadas
- **Frontalidad (M1-AC-001).** Una cara frontal da yaw `~= 0`; `-0.0 ~= 0.0`, sigue
  en `[-10, +10]`. El signo no afecta el caso frontal.
- **Sin cara (M1-AC-002) y sin camara (M1-AC-004).** Rutas degradadas intactas:
  `valid=False`, `yaw_deg=0.0`. `mirror` no toca estas rutas.
- **Contrato de tipos (M1-AC-003).** `yaw_deg` sigue siendo `float` nativo; la
  multiplicacion por `-1.0`/`+1.0` mantiene `float`.
- **No bloqueo / hilo (M1-RF-006 / ADR-M1-001 D1).** La negacion es O(1) dentro del
  hilo productor; no añade I/O ni bloqueo.

---

## 4. Seam de test y verificacion (sin webcam)

El mismo seam existente (`frame_source` / `landmark_detector`, SDD-M1 §4) habilita
la verificacion del nuevo comportamiento de forma determinista:

- **Verificacion de negacion exacta (nuevo M1-AC-005, propuesto).** Construir DOS
  estimadores con el MISMO `landmark_detector` inyectado (o el mismo frame estatico
  con detector real) que produzca un yaw no nulo conocido:
  - `est_norm = PoseEstimator(frame_source=fs, landmark_detector=ld, mirror=False)`
  - `est_mir  = PoseEstimator(frame_source=fs, landmark_detector=ld, mirror=True)`
  - Tras `start()` y `read()`, se verifica `est_mir.yaw == -est_norm.yaw` (igualdad
    exacta de floats, salvo el caso `0.0`). Esto valida que la correccion es
    **negacion exacta** y que el default `mirror=False` preserva el valor.
  - Alternativa headless de capa (c) pura: inyectar `StubLandmarkDetector` con
    landmarks asimetricos fijos (yaw conocido != 0) y comparar ambos signos sin
    imagen.
- **Regresion.** M1-AC-001..004 deben seguir verdes con `mirror=False` (default):
  el cambio es inerte cuando no se pide espejo.

> Mapa AC -> seam (adicion a SDD-M1 §4.3):
> | Test | Seam | Verifica |
> |---|---|---|
> | M1-AC-005 (negacion) | `landmark_detector` stub (o frame asimetrico) + dos estimadores | `mirror=True` -> `yaw == -yaw(mirror=False)`; default preserva. |

---

## 5. Trazabilidad
| Elemento de diseño | Requisito/AC | Seccion |
|---|---|---|
| Parametro `mirror: bool=False` (aditivo) | M1-RF-007 | §2, §3.1 |
| Negacion exacta al final de capa (c) | M1-RF-007, ADR-M3-002 D1 | §3.2 |
| Default preserva conducta; rutas degradadas intactas | M1-AC-001..004 | §3.3 |
| Verificacion de negacion via seam | M1-AC-005 (propuesto) | §4 |
| M1 no lee disco ni conoce monitores | SRS-01 §5 | §2 |

---

## 6. Riesgos / notas
- **N-1 (ambito de la correccion).** La negacion corrige **solo** el yaw. Si una
  version futura de M1 expusiera pitch/roll o la imagen, este atajo no generaliza
  (ver ADR-M3-002 D1, caveat). Registrado.
- **N-2 (fuente del flag).** M1 **confia** en el bool que recibe; no lo valida
  contra la realidad de la camara (no puede: no conoce monitores). La correccion del
  flag es responsabilidad de M3 (deteccion) y M6 (propagacion).
