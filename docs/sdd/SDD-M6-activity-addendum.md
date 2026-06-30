# SDD-M6 (addendum) — Integración del candado de foco por tecleo (M7) en el lazo de M6

| Campo | Valor |
|---|---|
| Documento | SDD addendum (extiende `docs/sdd/SDD-M6.md` v1.0) |
| Módulo | M6 / orchestrator (wiring del gate); consume M7 / activity |
| Fuente de verdad | `spec/SRS-06-orchestrator.md` + enmienda **M6-RF-007**; `spec/SRS-07-activity.md` (v1.0) |
| ADR asociado | `docs/adr/ADR-M7-001-deteccion-por-sondeo-ancla-y-gate-en-m6.md` (D-gate, D-clock) |
| Estado | DRAFT |
| Artefactos afectados | `src/main.py` (CLI, `_run_normal`, `_run_loop`, `main`); `tests/test_orchestrator_wiring.py` (regresión, §5) |

> Solo diseño. No contiene código de producción. Firmas y nombres son contrato de
> diseño. M4 (módulo crítico) **no se modifica**: la "congelación" se realiza
> reteniendo el sample en el lazo de M6 (ADR-M7-001 D-gate).

---

## 1. Alcance del addendum
1. Añadir el **seam `focus_lock`** (centinela `None` ⇒ producción `FocusLock`) a
   `main()`/`_run_normal`, coherente con el patrón de seams aditivos (ADR-M6-001
   D-seams).
2. Añadir el flag CLI **`--inactivity-ms`** (default 2000.0; `<= 0` desactiva el
   candado) — extensión ratificable, igual que `--log-level` (ADR-M6-001 D-dispatch).
3. Modificar **`_run_loop`** para **sondear M7 una vez por tick** y **suprimir** la
   decisión de foco mientras `locked` (no llamar a `decider.update` ni a `focus_fn`).
4. Cubre **M6-RF-007** (nuevo) y **M6-AC-005** (nuevo). El resto del lazo (de-dup por
   `ts`, mapeo 1:1, cierre por señales) **no cambia**.

---

## 2. M6-RF-007 (nuevo requisito)
> **M6-RF-007** — En **modo normal**, M6 construye/recibe un `FocusLock` (M7) y lo
> **sondea (`poll()`) una vez por iteración** del lazo, **antes** de la de-dup por
> `ts`. Mientras `poll()` devuelve `True` (candado activo por tecleo), M6 **no** llama
> a `decider.update(sample)` ni a `focus_monitor`: el sample se **descarta** (no
> contamina el suavizado de M4). Mientras devuelve `False`, el lazo procede como hoy
> (de-dup por `ts` → `update` → `focus_monitor`, mapeo 1:1). M7 se sondea **siempre**
> (incluso en ticks con `ts` repetido) para que el cronómetro de inactividad refleje
> el tiempo real. **M4 no cambia.** En modo `--calibrate`, M7 **no** participa.

---

## 3. CLI — flag `--inactivity-ms` (`parse_args`, `src/main.py` ~120-160)
- Nuevo argumento:
  ```
  parser.add_argument(
      "--inactivity-ms", type=float, default=2000.0,
      help=("Ventana de inactividad de tecleo de M7 en ms: mientras se teclee, el "
            "foco no cambia por la mirada. Default 2000.0. <= 0 desactiva el candado."),
  )
  ```
- Default **2000.0** espeja el default de producción de `FocusLock` (SRS-07 §9,
  ADR-M7-001 D-default). El literal se mantiene en M6 (no se importa de M7), igual que
  los demás defaults de `parse_args` (SDD-M6 §3.1).
- La línea de log de arranque (`main()`, ~433) añade `inactivity_ms=%s`.

---

## 4. Wiring en `src/main.py`

### 4.1 `main()` — nuevo seam (firma, ~381-395)
Añadir `focus_lock=None` a los kwargs de `main()` (centinela ⇒ producción), y
reenviarlo a `_run_normal(...)` (~449-459). En `--calibrate` **no** se usa.

### 4.2 `_run_normal()` — construir/recibir el `FocusLock` (~279-363)
Tras los seams de cadencia/señales (paso 5, ~350-354) y antes de `_run_loop`:
```
# (6) Candado de foco por tecleo (M7). Seam aditivo: None => producción.
if focus_lock is None:
    from activity.focus_lock import FocusLock
    focus_lock = FocusLock(inactivity_ms=args.inactivity_ms)
```
- Import **perezoso** (tras DPI + `sys.path`), como el resto (ADR-M6-001 D-path).
  Construir `FocusLock` **no** importa pywin32 (imports perezosos en su `Win32Facade`,
  SDD-M7 §4.1); pywin32 solo se toca cuando `poll()` consulta el SO.
- `focus_lock` se pasa a `_run_loop(...)`.

### 4.3 `_run_loop()` — sondeo + gate (~168-195)
Firma: añadir `focus_lock` (p.ej. tras `decider`). Cuerpo modificado:
```
last_ts = None
i = 0
while max_iterations is None or i < max_iterations:
    sample = pose.read()                      # M1: snapshot no bloqueante.
    locked = focus_lock.poll()                # M7: sondeo CADA tick (NUEVO).
    if sample["ts"] != last_ts:               # de-dup por ts (sin cambio).
        last_ts = sample["ts"]                # se consume el ts aunque esté locked.
        if locked:
            # Gate (M6-RF-007): se descarta el sample; M4 no avanza, no se actúa.
            log.debug("typing-lock activo; decisión de foco suprimida (ts=%s)", sample["ts"])
        else:
            event = decider.update(sample)     # M4: FocusEvent | None (sin cambio).
            if event is not None:
                ok = focus_fn(event["target_order"])   # M5: 1:1 (sin cambio).
                log.info("FocusEvent target_order=%s ts=%s",
                         event["target_order"], event["ts"])
                (log.info if ok else log.warning)("focus_monitor -> %s", ok)
    sleep_fn(period)
    i += 1
```
Invariantes:
- `poll()` se llama **una vez por iteración**, fuera del `if` de de-dup, para que el
  reloj de inactividad de M7 avance en tiempo real aunque M1 repita `ts`.
- `locked == True` ⇒ **0** llamadas a `decider.update` y **0** a `focus_fn` para ese
  sample; el `ts` se marca consumido (`last_ts = sample["ts"]`), de modo que al
  liberar, el **siguiente** sample con `ts` nuevo entra a M4 (descarte equivalente a
  `valid=False`/de-dup; M4 intacto).
- `locked == False` ⇒ comportamiento idéntico al actual (mapeo 1:1, M6-AC-001).

---

## 5. Impacto en criterios de aceptación (M6) y tests

### 5.1 M6-AC-005 (nuevo) — gate por `locked`
Con todos los módulos seamed en memoria (incluido un `FocusLock` falso con `poll()`
guionizado):
- **Caso bloqueado:** un sample que **produciría** un `FocusEvent` (decider mock que
  emitiría) NO genera llamada a `focus_fn` mientras `poll()→True`. Verifica además
  que `decider.update` **no** se invoca para ese sample (white-box: contador de
  `update`).
- **Caso liberado:** con `poll()→False`, se recupera el wiring 1:1 (idéntico a
  M6-AC-001).
- **Sondeo por tick:** `poll()` se invoca una vez por iteración (contador del fake ==
  nº de iteraciones), incluso con `ts` repetido.
Comando: `pytest tests/test_orchestrator_typing_lock.py`.

### 5.2 Nota de regresión (tests existentes) — IMPORTANTE
`tests/test_orchestrator_wiring.py` llama a `main()` **sin** seam `focus_lock`. Con
este addendum, eso construiría un `FocusLock` de **producción**, cuyo `poll()` (en
cada iteración del lazo) importaría `pywin32`/`ctypes` y rompería:
- la hermeticidad (`test_wiring_main_imports_no_hardware_inproc`,
  `test_wiring_hermetic_subprocess_no_hardware`), y
- el determinismo OS-agnóstico de la suite.

**Acción requerida:** los tests de wiring existentes deben **inyectar un
`focus_lock` falso** (p.ej. `FakeFocusLock` con `poll()` que devuelve `False`
siempre y cuenta llamadas), igual que ya inyectan `pose`/`decider`/`focus`. Es el
mismo patrón de seam aditivo; cambio mecánico y acotado. Con el fake inyectado, la
hermeticidad se mantiene (no se importa `activity.focus_lock` de producción).

### 5.3 AC no afectados
M6-AC-001 (wiring 1:1), M6-AC-002 (sin calibración), M6-AC-003 (cierre), M6-AC-004
(espejo) siguen verdes una vez añadido el fake `focus_lock` (para AC-001/003 que
corren el lazo). AC-002/004 no corren el lazo o no dependen del gate.

---

## 6. Trazabilidad
| Elemento de diseño | Requisito/AC | Sección |
|---|---|---|
| Seam `focus_lock` aditivo (centinela None) | M6-RF-007, ADR-M6-001 D-seams | §4.1, §4.2 |
| Flag `--inactivity-ms` (default 2000; <=0 desactiva) | M6-RF-007 (CLI), ADR-M7-001 D-default | §3 |
| Sondeo por tick + gate por `locked` | M6-RF-007, ADR-M7-001 D-gate | §4.3 |
| M4 intacto (congelación por retención del sample) | (M4 sin cambios) | §2, §4.3 |
| Nuevo M6-AC-005 (gate) | enmienda SRS-06 | §5.1 |
| Regresión: inyectar fake `focus_lock` en wiring | M6-AC-001/003 | §5.2 |

---

## 7. Riesgos / cuestiones abiertas (adicionales a SDD-M6 §7)
- **G-a1 (orden poll vs de-dup).** `poll()` debe ir **fuera** del `if` de de-dup
  (cada tick) para que el reloj de inactividad sea real; ponerlo dentro lo congelaría
  con la cámara. Decisión tomada (§4.3); a ratificar como el resto del lazo.
- **G-a2 (regresión de hermeticidad).** Documentada (§5.2): exige inyectar fake
  `focus_lock` en los tests de wiring. No es un bug, es un cambio de seam a propagar.
- **G-a3 (desync M4↔foreground).** Preexistente, fuera de alcance v1.0 (SDD-M7 §7.4).
  Si en el checkpoint se decide resincronizar, M6 sería el lugar (lee foreground vía
  M7 y `get_monitors` de M2), y tocaría añadir un seam de resync a M4. Anotado.
