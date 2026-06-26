# ADR-M3-002 — Auto-deteccion y correccion de camara espejada (mirror) en calibracion

| Campo | Valor |
|---|---|
| Modulo | M3 / calibration (decision); M1 / vision y M6 / orchestrator (wiring) |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO (pendiente de ratificacion humana, ver §7) |
| Fecha | 2026-06-25 |
| Fuente de verdad | `spec/SRS-01-vision.md`, `spec/SRS-03-calibration.md`, `spec/SRS-06-orchestrator.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M1-mirror-addendum.md`, `docs/sdd/SDD-M3-mirror-addendum.md` |
| Enmienda de SRS propuesta | `docs/adr/PROPUESTA-enmienda-SRS-espejo.md` |
| Decide sobre | (D1) modelo de correccion del espejo; (D2) ubicacion y esquema del flag `mirror`; (D3) deteccion y politica de desambiguacion (incl. N=2); (D4) consistencia calibracion<->runtime |

Este ADR agrupa cuatro decisiones acopladas: el **modelo de correccion** (D1)
determina como se normalizan las anclas y como corrige M1 en runtime; la
**ubicacion del flag** (D2) define el contrato de datos entre M3 (escribe) y M6
(lee); la **deteccion** (D3) decide cuando activar el flag; y la **consistencia
calibracion<->runtime** (D4) exige que el MISMO transform se aplique a las anclas
persistidas y al yaw de runtime. Se agrupan por el mismo criterio que ADR-M1-001
y ADR-M3-001 (decisiones que se condicionan mutuamente).

---

## 1. Contexto

### 1.1 El hueco de requisitos (dado por cierto; no se re-investiga)
La webcam del usuario entrega el frame **espejado horizontalmente**. Evidencia
decisiva (test en vivo, el usuario gira la cabeza fisicamente): el signo de yaw
sale **invertido** respecto a la convencion de SRS-01 §3.2 (giro a la izquierda
del usuario -> yaw POSITIVO en esta camara, cuando deberia ser negativo). Se
verifico geometricamente que el pipeline de M1 (FACE_MODEL_3D con +X a la derecha
de imagen; `solvePnP` -> `Rodrigues`; `yaw = atan2(-R[2,0], sqrt(R00^2+R10^2))`)
produce la convencion **correcta para una camara NO espejada**. Por tanto el
codigo de M1 es correcto para camaras normales; el problema es que ESTA camara
entrega imagen espejada.

El **SRS no contempla camaras espejadas**: es un hueco de requisitos. SRS-01
§3.2 fija la convencion de signo asumiendo, implicitamente, una camara no
espejada; el riesgo ya estaba anotado en SDD-M1 §6 (R-3) pero sin resolucion.

### 1.2 Decision de producto ya tomada por el dueno
"**Auto-deteccion en calibracion**": M3 debe detectar el espejo cuando los
`yaw_mean` salen invertidos (estrictamente decrecientes con `order`) al recorrer
los monitores izq->der, corregirlo y **PERSISTIRLO** en el config, sin que el
usuario configure nada. El cambio toca M3 (deteccion + persistencia) + M1
(correccion opcional) + esquema de config + M6 (wiring en runtime).

### 1.3 Restricciones duras del proyecto (no violar)
- Sin dependencias nuevas (OpenCV/NumPy/stdlib ya presentes). Un solo proceso
  sincrono. Sin GPU obligatoria.
- Cambios de seam **aditivos y opcionales**: no romper firmas publicas; parametros
  nuevos con default que preserva la conducta actual.
- M1 **no** conoce monitores ni escribe a disco (SRS-01 §5). El flag de espejo se
  **decide en M3** y se **lee en M6**; M1 solo recibe un `bool` por constructor.

### 1.4 Estado relevante observado
- `Decider` (M4) consume unicamente `calibration["boundaries"]` (campos `yaw`,
  `dead_band`) y `anchors`; **ignora** cualquier clave top-level extra. Anadir
  `"mirror"` NO afecta a M4 (verificado en `src/decision/decider.py`).
- El `config/calibration.json` actual **no tiene** campo `mirror`: es el caso de
  "config viejo" que la carga debe tolerar con default seguro.

---

## 2. D1 — Modelo de correccion: NEGACION EXACTA del yaw

### Decision
Cuando `mirror=True`, el yaw corregido es la **negacion exacta** del yaw estimado:

```
corrected_yaw_deg = -raw_yaw_deg        (mirror=True)
corrected_yaw_deg =  raw_yaw_deg        (mirror=False, identidad)
```

Se **descarta** voltear el frame (`cv2.flip(frame, 1)`) antes de la deteccion.

### Justificacion (la tension calibracion<->runtime, explicita)
Las dos opciones planteadas:

1. **Negacion exacta** (`corrected = mirror ? -raw : raw`). Es una operacion
   matematica exacta, O(1), determinista, sin pasada extra de MediaPipe.
2. **Voltear el frame** (`cv2.flip(frame, 1)` antes de detectar). Es
   **geometricamente mas honesto** (des-espeja la imagen tal y como la percibe el
   usuario), pero su yaw resultante es `~= -raw` solo **aproximadamente**, no
   exacto: la deteccion de landmarks de MediaPipe NO es perfectamente equivariante
   al volteo horizontal (localizacion sub-pixel, confianza y `solvePnP` se
   reevaluan sobre una imagen distinta), por lo que el yaw del frame volteado no
   coincide bit a bit con `-raw`.

**Por que importa la exactitud.** Las anclas se almacenan en calibracion; en
runtime M4 mapea el yaw contra esas anclas/fronteras. Si la calibracion recolecta
bajo un transform y el runtime aplica OTRO transform, las anclas y el yaw de
runtime viven en marcos de coordenadas distintos y las fronteras quedan mal
ubicadas.

- Con **negacion**: la transformacion aplicada a las anclas en M3 (`y -> -y`) y la
  aplicada al yaw de runtime en M1 (`y -> -y`) son **la misma funcion**. La
  consistencia es **exacta y sin doble pasada**: un mismo gesto fisico que en
  calibracion dio crudo `Y_k` queda almacenado como `-Y_k`, y en runtime ese mismo
  gesto produce crudo `~= Y_k` y se publica `-Y_k`. Coinciden (modulo ruido de
  medida).
- Con **flip**: para ser consistente, la calibracion **tambien** tendria que
  voltear y recolectar bajo flip. Pero no se puede saber si hay que voltear hasta
  **despues** de recolectar y ver la tendencia -> obligaria a una **segunda
  pasada** de recoleccion (recolectar crudo para detectar, re-recolectar con flip
  para anclas consistentes), o a transformar las anclas por negacion (camino exacto)
  mientras runtime corre con flip (camino aproximado) -> **inconsistencia**. Ese es
  exactamente el riesgo a evitar.

Como aguas abajo **solo se consume `yaw_deg`** (M4; M1 no expone pitch/roll ni la
imagen), ambas son funcionalmente validas para el yaw, pero la negacion gana por
exactitud, simplicidad, coste cero y consistencia de una sola transformacion.

### Caveat honesto (riesgo registrado)
La negacion de un escalar **no** corrige pitch/roll ni ninguna magnitud de pose
completa ni el espacio de imagen. Si el contrato de M1 se ampliara en el futuro a
pitch/roll o expusiera la imagen/landmarks, el atajo de "negar el yaw" no
generaliza y habria que volver al flip con calibracion consistente (doble pasada o
recoleccion con flip desde el inicio). Mientras el contrato sea solo `yaw_deg`, la
negacion es estrictamente suficiente.

### Donde vive la negacion en M1
M1 recibe `mirror: bool` por constructor (aditivo, default `False`). Internamente
fija un signo `mirror_sign = -1.0 if mirror else +1.0` y lo aplica al yaw **ya
estimado** justo antes de publicarlo (al final de la capa (c) de estimacion). Los
samples invalidos siguen publicando `0.0` (la negacion de `0.0` es `0.0`,
inocua). El resto del contrato `PoseSample` y la firma publica
`start()/read()/stop()` no cambian. Detalle en SDD-M1-mirror-addendum.

---

## 3. D2 — Ubicacion y esquema del flag `mirror`

### Decision
Anadir un campo top-level **`"mirror": bool`** a `config/calibration.json`. M3 lo
**escribe** (siempre, true o false); M6 lo **lee** en modo normal y lo propaga a
`PoseEstimator(mirror=...)`. M1 nunca lee disco.

Esquema actualizado (SRS-03 §3 / SDD-M3 §3.2):
```json
{
  "created_at": "ISO-8601",
  "mirror": false,
  "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
  "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
}
```

### Validacion en `load_calibration()` (default seguro para configs viejos)
- Si `"mirror"` esta **presente**: debe ser `bool` nativo (no `int`, no truthy);
  en otro caso -> `CalibrationError` (esquema invalido), coherente con el resto de
  la validacion estructural.
- Si `"mirror"` esta **ausente** (config calibrado antes de esta funcionalidad):
  se trata como **`False`** (camara normal, que es justo el supuesto bajo el que se
  calibro). `load_calibration()` **normaliza** el dict devuelto incluyendo
  `"mirror": False`, de modo que M6 siempre puede leer la clave sin `.get`. Esto es
  retro-compatible: el `config/calibration.json` existente (sin `mirror`) carga sin
  error y se comporta como hoy.

### Por que en la calibracion y no en una config aparte
El espejo es una propiedad **co-determinada con las anclas**: las anclas estan
normalizadas bajo el supuesto de ese flag. Separar el flag de las anclas permitiria
estados incoherentes (anclas de una calibracion, flag de otra). Mantenerlo en el
mismo artefacto garantiza que anclas y flag viajan juntos y se versionan juntos por
`created_at`.

---

## 4. D3 — Deteccion y politica de desambiguacion (incl. N=2)

### Decision: arbol de decision sobre la tendencia de los `yaw_mean` CRUDOS
M3 recolecta los `yaw_mean` **crudos** (estimador en modo `mirror=False`) por
monitor en orden `0..N-1` (izq->der de M2) y clasifica la secuencia:

```
N == 1
    -> mirror = false. Persistir el unico ancla tal cual. (No hay tendencia; el
       espejo es indetectable e IRRELEVANTE: sin fronteras, runtime mapea todo
       yaw al unico monitor con independencia del signo. Default seguro: false.)

N >= 2, secuencia ESTRICTAMENTE CRECIENTE (yaw_mean[i] < yaw_mean[i+1] para todo i)
    -> mirror = false. Camara normal. Persistir anclas tal cual. (Rama feliz de
       M3-RF-004 actual.)

N >= 2, secuencia ESTRICTAMENTE DECRECIENTE (yaw_mean[i] > yaw_mean[i+1] para todo i)
    -> mirror = true. Normalizar anclas por NEGACION: yaw_mean'[i] = -yaw_mean[i]
       (la secuencia negada queda estrictamente CRECIENTE, manteniendo el mapeo
       order<->ancla). Emitir AVISO/log claro al usuario. Persistir anclas
       normalizadas + "mirror": true.

CUALQUIER OTRO patron (ni estrictamente creciente ni estrictamente decreciente;
incluye empates yaw_mean[i] == yaw_mean[i+1] y no-monotonias mixtas)
    -> ABORTAR con CalibrationError (error de setup real). NO se escribe archivo.
```

### Politica HONESTA de desambiguacion para N=2
Con N=2, "estrictamente decreciente" es **ambiguo** entre (a) camara espejada y
(b) montaje invertido (p.ej. monitores mal etiquetados, o camara rotada 180 grados):
con solo dos puntos no hay forma geometrica de distinguirlos.

- **Politica adoptada (honra la decision de producto):** interpretar
  decreciente-estricto en N=2 como **espejo**, corregir (negacion), persistir
  `mirror=true`, **y emitir un aviso/log prominente** instando al usuario a
  verificar: "Se detecto tendencia de yaw invertida; se asume webcam espejada y se
  auto-corrige. Si sus monitores NO estan dispuestos izq->der como se enumeran,
  re-ejecute la calibracion / verifique el montaje." El supuesto queda **documentado
  y avisado**; la ambiguedad de N=2 es **irreducible** y se reporta como tal.

- **Para N >= 3, la ambiguedad se reduce drasticamente:** un espejo produce una
  **reversion PERFECTA** (estrictamente decreciente en TODOS los pares), mientras
  que un error de montaje generalmente produce **no-monotonia** (algun par sube,
  otro baja). Por tanto, en N >= 3, "estrictamente decreciente en todos los pares"
  es una firma especifica de espejo, y cualquier patron no estrictamente monotono
  cae en la rama de ABORT. La hipotesis de espejo esta mucho mas respaldada con
  N >= 3 que con N = 2.

### Manejo de empates (sin cambio de criterio respecto a G-8)
Un empate (`yaw_mean[i] == yaw_mean[i+1]`) rompe **tanto** la condicion
estrictamente creciente **como** la estrictamente decreciente -> cae en "otro
patron" -> **ABORT**. Coherente con la decision previa (ADR-M3-001 / SDD-M3 §5.5,
G-8: empate = frontera ambigua = fallo). El espejo NO relaja el criterio de
empate.

---

## 5. D4 — Consistencia calibracion<->runtime (el MISMO flag corrige ambos)

### Decision
El **mismo** flag `mirror` corrige tanto las anclas persistidas (en M3) como el
yaw de runtime (en M1, via M6). Flujo completo:

```
CALIBRACION (modo --calibrate):
  M6 construye PoseEstimator en modo CRUDO (mirror=False) e inyecta en run_calibration.
  M3 recolecta yaw_mean CRUDO por monitor (mirror off).
  M3 clasifica la tendencia (D3):
     - creciente    -> mirror=false; anclas sin tocar.
     - decreciente  -> mirror=true; anclas = NEGADAS (quedan crecientes); aviso.
     - otro         -> abort (no escribe).
  M3 calcula boundaries a partir de las anclas (ya normalizadas/crecientes).
  M3 persiste: anchors (crecientes) + boundaries + "mirror": <bool>.

RUNTIME (modo normal):
  M6 carga la calibracion (fail-fast) ANTES de tocar la camara.
  M6 lee calibration["mirror"] y construye PoseEstimator(mirror=<bool>).
  M1 publica yaw corregido: corrected = (mirror ? -raw : raw).
  M4 (Decider) consume anclas/boundaries CRECIENTES y el yaw de runtime, ambos
     en el MISMO marco corregido. M4 NO cambia.
```

### Por que es exactamente consistente
- En calibracion, el ancla almacenada para `order k` es `-Y_k` (negacion del crudo
  `Y_k`).
- En runtime, M1 publica `-raw`. Para el mismo gesto fisico, `raw ~= Y_k`, luego se
  publica `~= -Y_k`.
- Ambos lados aplican **la misma** `y -> -y`. Las anclas crecientes y el yaw de
  runtime estan en el mismo marco -> las fronteras (puntos medios de anclas
  crecientes) clasifican correctamente. **M4 no requiere ningun cambio**: ve anclas
  crecientes hoy y manana.

### Confirmacion de que M4 NO cambia
`Decider` lee solo `boundaries` (`yaw`, `dead_band`) y opera sobre yaw creciente.
Las anclas quedan crecientes igual que hoy (sea por camara normal, sea por
normalizacion del espejo). La clave `mirror` es top-level y M4 la ignora. Cero
cambios en M4.

---

## 6. Alternativas consideradas

### Para D1 (modelo de correccion)
- **A1. Negacion exacta del yaw (ELEGIDA).** Exacta, O(1), una sola transformacion
  identica en calibracion y runtime; consistencia perfecta sin doble pasada.
  Suficiente porque aguas abajo solo se consume `yaw_deg`.
- **A2. `cv2.flip(frame, 1)` antes de la deteccion.** *Rechazada (por ahora).*
  Geometricamente mas honesta y necesaria si M1 expusiera pose completa, pero su
  yaw es `~= -raw` solo aproximado; para ser consistente exige recolectar la
  calibracion tambien con flip (doble pasada) o acepta inconsistencia anclas<->runtime.
  Coste y fragilidad sin beneficio para un escalar yaw. Reevaluable si el contrato
  de M1 crece a pitch/roll.
- **A3. Corregir el signo dentro de M4 (decision).** *Rechazada:* mete conocimiento
  de camara en M4, que debe ser pura logica de decision; ademas duplicaria la
  correccion en dos sitios (anclas en M3, yaw en M4) en vez de una sola fuente.
- **A4. Re-derivar el modelo 3D / signo en M1 segun la camara.** *Rechazada:*
  invasivo, cambia geometria correcta para camaras normales; el problema no es el
  modelo sino el espejado del frame.

### Para D2 (ubicacion del flag)
- **B1. Campo `mirror` en `calibration.json` (ELEGIDA).** Viaja con las anclas que
  asume; un solo artefacto versionado.
- **B2. Archivo de config separado / variable de entorno.** *Rechazada:* estado
  global oculto, permite estados incoherentes anclas/flag (mismo rechazo que
  ADR-M3-001 D-c / A4).
- **B3. Parametro de CLI `--mirror` en M6.** *Rechazada como fuente primaria:*
  contradice "auto-deteccion sin que el usuario configure nada". Podria existir
  como override manual futuro, pero no es la fuente de verdad.

### Para D3 (deteccion / desambiguacion)
- **C1. Decreciente-estricto -> mirror (ELEGIDA), otro -> abort.** Honra la decision
  de producto; honesto sobre la ambiguedad N=2 (aviso) y robusto en N>=3 (reversion
  perfecta vs no-monotonia).
- **C2. Exigir N>=3 para auto-corregir; en N=2 abortar y pedir confirmacion.**
  *Considerada.* Mas conservadora (elimina la ambiguedad irreducible de N=2), pero
  contradice "sin que el usuario configure nada" para el caso de 2 monitores, que es
  el setup tipico. Documentada como alternativa a ratificar (§7).
- **C3. Mantener el abort actual (decreciente -> error) sin auto-deteccion.**
  *Rechazada:* es justo lo que la decision de producto quiere eliminar.
- **C4. Relajar empates a no-estricto.** *Rechazada:* empate = frontera ambigua
  (G-8); no se relaja.

### Para D4 (consistencia)
- **D-a. Un solo flag corrige anclas (M3) y runtime (M1) con la misma negacion
  (ELEGIDA).** Exacta, una fuente de verdad.
- **D-b. Recolectar calibracion con flip y correr runtime con flip.** *Rechazada:*
  doble pasada de recoleccion para detectar-luego-corregir, o inconsistencia; ver D1.

---

## 7. Pendiente de ratificacion humana (checkpoint)

- **R-1 (modelo de correccion).** Confirmar **negacion exacta** (recomendado) frente
  a flip del frame, aceptando el caveat documentado: la negacion no generaliza a
  pitch/roll ni a uso en espacio de imagen (solo se consume `yaw_deg`).
- **R-2 (desambiguacion N=2).** Confirmar la politica de interpretar
  decreciente-estricto en N=2 como **espejo + aviso** (honra "sin configurar nada"),
  frente a la alternativa C2 (exigir N>=3 para auto-corregir y, en N=2, abortar/pedir
  confirmacion). Ambigüedad mirror-vs-montaje en N=2 es **irreducible**.
- **R-3 (redefinicion de M3-AC-002).** El test `test_calib_nonmonotonic` hoy verifica
  que decreciente-estricto (N=2: `{0:20, 1:-25}`) ABORTA. Con el cambio,
  decreciente-estricto YA NO aborta (es espejo). Ratificar que **M3-AC-002 se
  redefine** para cubrir un caso **genuinamente no-monotono con N>=3** (p.ej.
  `[-20, 10, 0]`: sube y luego baja) que **sigue abortando**, y que el caso
  decreciente-N=2 pasa a ser cubierto por el nuevo AC de espejo (M3-AC-006). Esto
  cambia un criterio de aceptacion existente y su test.
- **R-4 (IDs de requisito nuevos/modificados).** Ratificar la adopcion en el SRS de:
  **M1-RF-007** (correccion opcional de espejo por constructor), **M3-RF-004
  modificado** (rama de auto-deteccion), **M3-RF-007** (deteccion + persistencia del
  flag), **M6-RF-006** (M6 lee `mirror` y lo propaga); y los AC nuevos **M1-AC-005**,
  **M3-AC-006/007/008**, **M6-AC-004** (ver `PROPUESTA-enmienda-SRS-espejo.md`).
- **R-5 (esquema de config).** Ratificar el nuevo campo `"mirror": bool` en
  `config/calibration.json` y el default retro-compatible (ausente -> `false`),
  incluida la normalizacion del dict por `load_calibration()`.
- **R-6 (semantica del N=1 + mirror).** Confirmar que en N=1 el flag se fija a
  `false` por convencion (indetectable e irrelevante: sin fronteras, runtime ignora
  el signo del yaw).

---

## 8. Resumen de decisiones

| ID | Decision | Alternativa principal rechazada |
|---|---|---|
| D1 | Correccion = **negacion exacta** del yaw (`corrected = mirror ? -raw : raw`); aplicada en M1 antes de publicar. | `cv2.flip(frame,1)` (yaw `~= -raw` solo aproximado; exige doble pasada o rompe consistencia). |
| D2 | Flag **`"mirror": bool`** en `config/calibration.json`; M3 escribe, M6 lee, M1 recibe bool por constructor; `load_calibration` valida (ausente -> false). | Config separada / env var / `--mirror` CLI (estado oculto; contradice auto-deteccion). |
| D3 | Arbol: creciente->false; decreciente-estricto->true+negar+aviso; otro (incl. empate)->abort. N=2 = espejo con aviso (ambiguedad irreducible); N>=3 = reversion perfecta distinguible de no-monotonia. | Mantener abort en decreciente (no auto-detecta) / exigir N>=3 (rompe "sin configurar"). |
| D4 | El **mismo** `mirror` (negacion) corrige anclas en M3 y yaw en runtime en M1; M4 NO cambia (anclas crecientes igual que hoy). | Calibrar con flip + runtime con flip (doble pasada o inconsistencia). |
