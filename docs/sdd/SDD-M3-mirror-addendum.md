# SDD-M3 (addendum) — Auto-deteccion, normalizacion y persistencia del espejo (mirror); wiring en M6

| Campo | Valor |
|---|---|
| Documento | SDD addendum (extiende `docs/sdd/SDD-M3.md` v1.0; incluye wiring de M6) |
| Modulo | M3 / calibration (deteccion + persistencia); M6 / orchestrator (wiring runtime) |
| Fuente de verdad | `spec/SRS-03-calibration.md`, `spec/SRS-06-orchestrator.md` (v1.0) + enmienda (M3-RF-004 mod, M3-RF-007, M6-RF-006) |
| ADR asociado | `docs/adr/ADR-M3-002-auto-deteccion-y-correccion-de-camara-espejada.md` (D2, D3, D4) |
| Estado | DRAFT |
| Artefactos afectados | `src/calibration/calibrate.py` (deteccion/normalizacion/persistencia/carga); `src/main.py` (wiring) |

> Solo diseño. No contiene codigo de produccion. Firmas y nombres son contrato de
> diseño. Sin emojis.

---

## 1. Alcance del addendum
1. Reemplazar la **capa (d)** de validacion de monotonicidad de M3 (SDD-M3 §2.4,
   §5.5) por una **capa (d') de clasificacion de tendencia** que: detecta camara
   normal vs espejada vs setup invalido, normaliza las anclas por negacion cuando
   hay espejo, y decide el flag `mirror`.
2. Extender la **capa (e)** de persistencia (SDD-M3 §2.5, §3) con el campo
   `"mirror": bool` y extender `load_calibration()` para validarlo con default
   retro-compatible.
3. Documentar el **wiring en M6** (`src/main.py`): construir el estimador en modo
   crudo durante `--calibrate`, y leer `mirror` de la calibracion y propagarlo al
   `PoseEstimator` en modo normal.

Cubre **M3-RF-004 (modificado)**, **M3-RF-007** y **M6-RF-006**. El resto de capas
de M3 (recoleccion (a), `yaw_mean` (b), fronteras (c)) no cambian.

---

## 2. Capa (d') — clasificacion de tendencia y normalizacion (reemplaza la capa (d))

### 2.1 Entrada y posicion en el flujo
- Entrada: la lista de anclas **crudas** `anchors = [{order, yaw_mean}, ...]`
  ordenada por `order` ascendente, tal como sale de las capas (a)+(b) **con el
  estimador en modo `mirror=False`** (recoleccion cruda; ver §4 wiring).
- Posicion: tras (a)+(b) y **antes** de calcular fronteras (c). Esto invierte el
  orden actual (hoy (c) fronteras se calcula tras (d) validacion; el resultado es
  equivalente porque (c) ya se ejecuta despues de (d) en el codigo actual). Las
  fronteras se calculan a partir de las anclas **ya normalizadas**.

### 2.2 Logica pura de clasificacion (arbol de decision, ADR-M3-002 D3)
Sea `y[i] = anchors[i]["yaw_mean"]` para `i in 0..N-1`.

```
si N == 1:
    mirror = False
    anclas sin cambio                      # espejo indetectable e irrelevante en N=1

si N >= 2 y estrictamente_creciente(y):    # y[i] < y[i+1] para todo i
    mirror = False
    anclas sin cambio                      # camara normal (rama feliz actual)

si N >= 2 y estrictamente_decreciente(y):  # y[i] > y[i+1] para todo i
    mirror = True
    para cada ancla: yaw_mean <- -yaw_mean # NEGACION -> queda estrictamente creciente
    emitir AVISO/log                       # ambiguedad N=2, ver §2.4

en cualquier otro caso:                    # ni creciente ni decreciente; incluye empates
    raise CalibrationError(...)            # setup real invalido; NO se escribe archivo
```

- `estrictamente_creciente` / `estrictamente_decreciente` se evaluan con `<` / `>`
  (estricto). Un empate (`y[i] == y[i+1]`) falla **ambas** -> rama de abort
  (coherente con G-8: empate = frontera ambigua = fallo).
- La **normalizacion por negacion** preserva el mapeo `order <-> ancla`: el ancla de
  `order k` pasa de `y[k]` a `-y[k]`. Como la secuencia cruda era estrictamente
  decreciente, la negada es estrictamente **creciente**, invariante que M4 espera
  (SDD-M3 §3.5, invariante 5). No se reordenan los `order`.
- **Garantia post-normalizacion (assert de diseño):** tras negar una secuencia
  estrictamente decreciente, la resultante es estrictamente creciente; no hace falta
  re-validar, pero un assert defensivo es admisible.

### 2.3 Fronteras a partir de anclas normalizadas
- La capa (c) calcula `boundary.yaw = (y'[i] + y'[i+1]) / 2` sobre las anclas **ya
  normalizadas** `y'`. Para el caso espejo, son los puntos medios de las anclas
  negadas (crecientes). Para camara normal, identico a hoy.
- N=1 -> `boundaries = []` (sin cambio, M3-RF-006).

### 2.4 Aviso al usuario (politica honesta de desambiguacion N=2)
- Cuando `mirror=True`, M3 emite un **aviso claro** (al canal de log y, en modo
  interactivo, a stdout) **antes o junto** a la persistencia:
  > "Se detecto una tendencia de yaw invertida al recorrer los monitores izq->der.
  > Se asume una webcam espejada y se auto-corrige (mirror=true). Si sus monitores
  > NO estan dispuestos izq->der como se enumeran, o sospecha un montaje invertido,
  > re-ejecute la calibracion y verifique. (Con 2 monitores esta deteccion es
  > ambigua entre webcam espejada y montaje invertido.)"
- En modo headless de test (prompt inyectado), el aviso **no** debe romper el
  determinismo ni exigir interaccion: se emite por `logging` (capturable) y no por
  `input()`. Coherente con SDD-M3 §intro (salida cero adicional cuando hay prompt
  inyectado, salvo logging).
- **N >= 3:** el mismo aviso aplica, pero la confianza es mayor (reversion perfecta
  vs no-monotonia), segun ADR-M3-002 D3.

### 2.5 Mensaje de abort (rama "otro patron")
- Para la rama de abort, el mensaje de `CalibrationError` debe nombrar el primer par
  que rompe **ambas** monotonias e indicar la causa probable: "los yaw_mean no son
  ni estrictamente crecientes ni estrictamente decrecientes con el order; revise la
  disposicion fisica de monitores o la orientacion de la camara. No se ha escrito el
  archivo." Reemplaza el mensaje actual de la capa (d) (que hablaba solo de
  "crecer").

---

## 3. Capa (e)/(e') — persistencia y carga con `mirror`

### 3.1 Esquema persistido (extiende SDD-M3 §3.1/§3.2)
```json
{
  "created_at": "ISO-8601",
  "mirror": false,
  "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
  "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
}
```
- `mirror`: `bool` nativo de Python. **Siempre presente** en lo que escribe
  `run_calibration()` (true o false). Se serializa junto con `created_at`, `anchors`
  y `boundaries`.
- `anchors` persistidas son **siempre estrictamente crecientes** (sea por camara
  normal, sea por normalizacion del espejo). Invariante 5 de SDD-M3 §3.5 se mantiene.

### 3.2 `run_calibration()` — construccion del dict
- El dict construido en la capa (e) añade `"mirror": <bool decidido en (d')>`. El
  orden de claves es indiferente (JSON); se sugiere `created_at`, `mirror`,
  `anchors`, `boundaries` por legibilidad.
- La escritura atomica (tmp + `os.replace`) y la politica "no escribir ante fallo"
  no cambian: si (d') aborta, no se llega a (e).

### 3.3 `load_calibration()` — validacion y default retro-compatible (ADR-M3-002 D2)
Extension de `_validate_schema` (SDD-M3 §5.6):
- Si la clave `"mirror"` **existe**: debe ser `bool` nativo (`isinstance(v, bool)`).
  Cualquier otro tipo (incluido `int`/`0`/`1`, o truthy) -> `CalibrationError`
  ("'mirror' debe ser bool"). Se reusa el cuidado de `_is_number` que ya excluye
  `bool` de los numeros: aqui simetrico, se exige `bool` estricto.
- Si la clave `"mirror"` **no existe** (config calibrado antes de esta
  funcionalidad, p.ej. el `config/calibration.json` actual): **no es error**; se
  **normaliza** el dict devuelto inyectando `data["mirror"] = False` antes de
  retornar. Asi todo consumidor (M6) lee `calibration["mirror"]` sin `.get`.
- El resto de la validacion estructural (created_at, anchors, boundaries) no cambia.

> Decision de diseño (retro-compatibilidad): inyectar el default en el dict
> devuelto (en vez de dejar la clave ausente) mantiene a M6 simple y uniforme y no
> rompe ningun round-trip (run_calibration siempre escribe `mirror`). El
> `config/calibration.json` existente sin `mirror` carga como `mirror=false`
> (= camara normal, su supuesto original).

---

## 4. Wiring en M6 (`src/main.py`) — M6-RF-006

Punto exacto de inyeccion (referencias a `src/main.py` actual):

### 4.1 Modo `--calibrate` (`_run_calibrate`, lineas ~219-224): estimador CRUDO
- M6 construye el `PoseEstimator` que inyecta en `run_calibration` **en modo crudo**
  (`mirror=False`). Como `mirror` es un parametro nuevo con default `False`, el
  codigo actual `PoseEstimator(camera_index=args.cam_index, target_fps=args.fps)`
  **ya** satisface esto sin cambios. Se hace **explicito** en el diseño: la
  calibracion DEBE recolectar yaw crudo (mirror off) para que (d') detecte la
  tendencia. No pasar `mirror` aqui (o pasar `mirror=False`).
- M3 (run_calibration) decide y persiste el flag; M6 en modo calibrate **no** lee ni
  escribe `mirror`.

### 4.2 Modo normal (`_run_normal`): leer `mirror` y propagarlo
Orden fail-fast ya existente (SDD-M6 §2.4): `load_calibration()` se llama **antes**
de construir/arrancar M1 (linea ~301). Eso permite leer el flag antes de crear el
estimador:
- (1) `calibration = load_calibration_fn()` -> dict que **ya** incluye `"mirror"`
  (presente, o normalizado a `False` para configs viejos; §3.3).
- (2) Al construir el `PoseEstimator` (linea ~329), propagar el flag:
  ```
  PoseEstimator(
      camera_index=args.cam_index,
      target_fps=args.fps,
      mirror=calibration["mirror"],     # NUEVO
  )
  ```
- (3) El `Decider` (M4) se sigue construyendo con `calibration` tal cual (linea
  ~319). M4 **ignora** la clave `mirror` (lee solo `boundaries`/`anchors`); **no
  cambia**. Verificado en `src/decision/decider.py`.

### 4.3 Consistencia del flujo (ADR-M3-002 D4)
```
--calibrate:  M6 -> PoseEstimator(mirror=False) -> M3 recolecta CRUDO ->
              (d') clasifica -> normaliza anclas (si espejo) -> persiste mirror+anclas.
normal:       M6 -> load_calibration() (lee mirror) ->
              PoseEstimator(mirror=<flag>) -> M1 publica yaw corregido ->
              M4 consume anclas crecientes + yaw en el MISMO marco. (M4 sin cambios.)
```
El mismo `mirror` corrige anclas (en M3) y runtime (en M1): consistencia exacta sin
doble pasada.

---

## 5. Impacto en criterios de aceptacion (M3) y nuevos tests

### 5.1 M3-AC-002 (test_calib_nonmonotonic) — REDEFINIDO
- **Hoy:** `{0: 20.0, 1: -25.0}` (N=2, estrictamente decreciente) -> ABORTA. Con el
  cambio, ese caso es **espejo** (mirror=true, anclas negadas a `{0:-20, 1:25}`,
  crecientes) y **YA NO aborta**. El test actual quedaria **invalido**.
- **Redefinicion propuesta:** M3-AC-002 pasa a cubrir un caso **genuinamente
  no-monotono con N>=3** que **sigue abortando**, p.ej. `yaw_mean = [-20, 10, 0]`
  (sube de -20 a 10, baja de 10 a 0: ni creciente ni decreciente) -> `CalibrationError`
  y **no** se escribe archivo. (Tambien valido como caso de abort: un empate, p.ej.
  `[5, 5]`.)
- El caso decreciente-N=2 que hoy prueba M3-AC-002 se traslada al nuevo **M3-AC-006**
  (auto-deteccion de espejo), donde ahora el comportamiento esperado es persistir
  mirror=true, no abortar.

### 5.2 Nuevos AC propuestos (ver PROPUESTA-enmienda-SRS-espejo.md)
- **M3-AC-006 (auto-deteccion espejo).** N>=2 con `yaw_mean` crudos estrictamente
  decrecientes -> `run_calibration` NO aborta; el dict persistido tiene
  `mirror=true` y `anchors` estrictamente crecientes (negadas). Headless con los
  seams existentes (FakePoseEstimator yaw decreciente por monitor + prompt
  coordinador + `config_path=tmp`).
- **M3-AC-007 (round-trip con mirror=true).** Tras un run con espejo,
  `load_calibration()` recupera `mirror=true`, esquema valido, `anchors` crecientes;
  `boundaries` = puntos medios de las anclas normalizadas.
- **M3-AC-008 (retro-compatibilidad).** `load_calibration()` sobre un JSON **sin**
  campo `mirror` (config viejo) devuelve `mirror=false` y no lanza error.

### 5.3 AC no afectados
- M3-AC-001 (2 monitores crecientes), M3-AC-003 (insuficientes), M3-AC-004
  (round-trip creciente), M3-AC-005 (N=1): siguen verdes. Para M3-AC-004 y
  M3-AC-005, el dict ahora incluye `mirror=false`; si el test compara el conjunto de
  claves top-level, debe incluir `"mirror"` (ver nota de regresion abajo).

> **Nota de regresion (impacto en tests existentes).** Los tests de round-trip y N=1
> que verifican `set(loaded.keys()) == {"created_at","anchors","boundaries"}` deben
> actualizarse a `{"created_at","mirror","anchors","boundaries"}`. Es un cambio de
> esquema ratificable (ADR-M3-002 R-5). Los asserts de `anchors`/`boundaries` por
> valor no cambian (mirror=false no normaliza nada).

---

## 6. Trazabilidad
| Elemento de diseño | Requisito/AC | Seccion |
|---|---|---|
| Capa (d') clasificacion de tendencia | M3-RF-004 (mod) | §2.2 |
| Normalizacion por negacion (anclas crecientes) | M3-RF-004 (mod), ADR-M3-002 D3/D4 | §2.2, §2.3 |
| Aviso honesto (ambiguedad N=2) | M3-RF-007 | §2.4 |
| Persistencia de `"mirror"` | M3-RF-007 | §3.1, §3.2 |
| Validacion + default retro-compatible en carga | M3-RF-005 (mod), ADR-M3-002 D2 | §3.3 |
| Wiring crudo en --calibrate; lectura+propagacion en normal | M6-RF-006 | §4 |
| M4 sin cambios | (M4 intacto) | §4.2, §4.3 |
| Redefinicion M3-AC-002; nuevos M3-AC-006/007/008 | enmienda SRS-03 | §5 |

---

## 7. Riesgos / cuestiones abiertas (adicionales a SDD-M3 §6)
- **G-m1 (ambiguedad irreducible N=2).** Mirror vs montaje invertido no se distinguen
  con 2 monitores; se mitiga con aviso (D3). No es un bug, es informacion ausente.
- **G-m2 (dependencia de la correccion de M2).** La deteccion supone que M2 enumera
  los monitores estrictamente izq->der por posicion fisica. Si el `order` de M2 fuera
  incorrecto, la deteccion de espejo se corrompe. El SRS no enuncia explicitamente
  esta dependencia para la logica de espejo; se señala.
- **G-m3 (re-calibracion tras cambio de setup).** Si el usuario des-espeja la camara
  por driver despues de calibrar con `mirror=true`, el flag persistido queda
  obsoleto. No hay mecanismo de invalidacion automatica; la mitigacion es
  re-calibrar. Hueco pre-existente del SRS, se señala.
- **G-m4 (N=1 + mirror).** Indeterminable e irrelevante; se fija `false` por
  convencion. Confirmar (ADR-M3-002 R-6).
