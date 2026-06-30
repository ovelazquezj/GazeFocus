# ADR-M7-001 — Candado de foco por tecleo: detección por sondeo (sin hook), ancla por ventana con liberar/re-anclar al clic, gate en M6 (M4 intacto), reloj inyectable y default 2000 ms

| Campo | Valor |
|---|---|
| Módulo | M7 / activity |
| Documento | ADR (Architecture Decision Record) |
| Estado | PROPUESTO |
| Fecha | 2026-06-30 |
| Fuente de verdad | `spec/SRS-07-activity.md` (v1.0) |
| SDD relacionado | `docs/sdd/SDD-M7.md`, `docs/sdd/SDD-M6-activity-addendum.md` |
| Decide sobre | (D-detect) detección de teclado por sondeo `GetAsyncKeyState`, no hook; (D-anchor) ancla por `hwnd` + liberar/re-anclar al clic; (D-gate) congelar M4 reteniendo el sample en M6, sin modificar M4; (D-clock) reloj monotónico inyectable; (D-default) ventana de inactividad 2000 ms (rango 1500–3000) |

---

## 1. Contexto

GazeFocus cambia el foco entre monitores siguiendo la pose de la cabeza (yaw):
`M1.read → M4.update → M5.focus_monitor`, orquestado por M6. Funciona, pero falla en
un patrón frecuente multi-pantalla: el usuario **teclea en la pantalla A** y, sin
dejar de escribir, **gira la cara hacia la pantalla B para leer**; hoy el yaw hacia
B, tras el debounce (~500 ms), arrastra el foco a B. El dueño pide (2026-06-30) que
**mientras se teclea sobre la ventana enfocada, el foco no cambie por la mirada**.

Esto exige una **segunda señal de intención** además del yaw: **actividad de
teclado**. Mirar ≠ querer cambiar de ventana; teclear es evidencia fuerte de que el
trabajo está en la ventana enfocada. Decisiones del dueño que enmarcan el diseño:
- **Solo teclado** (el ratón es un puntero visual que suele quedarse sobre la
  ventana mirada; no es señal de tecleo). Esto **descarta `GetLastInputInfo`**, que
  no distingue teclado de ratón.
- **Ventana de inactividad** como mecanismo (no un evento puntual): se sigue
  considerando "tecleando" durante N ms tras la última pulsación.
- Liberar el candado por **inactividad** y también cuando el usuario cambia de
  ventana por **clic**.

Restricciones duras heredadas (ADR-M6-001, LAUNCH): **un proceso, lazo síncrono, sin
hilos nuevos, sin dependencias nuevas**. M4 es el **módulo crítico** (no se debe
tocar sin necesidad). Como en los ADR previos, varias decisiones están acopladas y
se agrupan en un único ADR.

---

## 2. Decisión

### D-detect — Detección de teclado por **sondeo** (`GetAsyncKeyState`, bit alto), **no** por hook

- M7 detecta tecleo **sondeando** en cada tick del lazo: `any_key_down(key_codes)`
  = `any(GetAsyncKeyState(vk) & 0x8000)` sobre un conjunto de VK (solo teclado).
- Se usa el **bit alto** (`0x8000`, tecla abajo *ahora*), **no** el bit bajo
  `0x0001` ("pulsada desde la última consulta"), porque MS documenta que ese bit es
  poco fiable (otro proceso que consulte la misma tecla puede robar el flag).
- **Por qué basta el sondeo:** no hacemos *keystroke dynamics*; solo "¿hubo alguna
  tecla en la ventana de inactividad?". A `fps≈15` el periodo es ~66 ms, ~30× menor
  que la ventana de 2000 ms. En tecleo real (IKI ~120–240 ms, dwell ~100 ms) hay
  teclas abajo en múltiples ticks por segundo; la probabilidad de no ver **ninguna**
  en 2 s de tecleo activo es despreciable.
- **Por qué no hook:** `WH_KEYBOARD_LL`/Raw Input exigen un **message-pump** en un
  **segundo hilo**; viola "un proceso, lazo síncrono, sin hilos nuevos"
  (ADR-M6-001 D-loop). El sondeo encaja en el tick existente, como `pose.read()`.
- `ctypes`/`pywin32` ya están disponibles ⇒ **sin dependencia nueva**.

### D-anchor — Candado por **identidad de ventana** (`hwnd`), con **liberar + re-anclar** al clic

- El candado defiende "no muevas el foco mientras tecleas en *esta ventana*". Se
  compara `GetForegroundWindow()` (hwnd) contra un **ancla** capturada en la
  transición idle→typing. **No** se mapea a monitor (no se usa M2): si el usuario
  teclea, el foreground es su ventana de trabajo, esté donde esté.
- **Liberación (M7-RF-004):** por **inactividad** (cesa el tecleo) **o** por
  `foreground != ancla` (clic del usuario a otra ventana). En el tick del clic,
  `poll()` devuelve `False` (liberación literal) y limpia el ancla; si el tecleo
  continúa, el siguiente tick **re-ancla** a la nueva ventana. Honra "liberar al
  clic" y re-protege la nueva ventana de trabajo.

### D-gate — Congelar M4 **reteniendo el sample en M6**, **sin modificar M4**

- Mientras `locked == True`, M6 **no** llama a `decider.update(sample)` (ni a
  `focus_monitor`): el sample se **descarta**, exactamente como un `valid=False`
  (M4-RF-002) o un `ts` repetido (de-dup de M6). Efecto: M4 **no deriva** su decisión
  con yaws "de lectura" y `target_actual` queda **congelado** en la ventana de
  trabajo; al liberar no hay salto.
- **M4 queda intacto** (ni un flag nuevo en el módulo crítico). El gate vive en M6,
  el punto de integración por diseño. Es la misma técnica que la de-dup por `ts`.

### D-clock — Reloj **monotónico inyectable**, independiente del reloj lógico de M4

- M7 usa un reloj propio (default `time.monotonic`) para medir **recencia real** de
  tecleo, no ticks ni `sample["ts"]`. Es correcto aunque el `fps` fluctúe y aunque
  la cámara se detenga (el reloj lógico de M4 podría congelarse; el de M7 no debe).
- Inyectable (centinela `None` ⇒ producción), de modo que M7-AC-001/005 son
  deterministas con una secuencia de tiempos en memoria (sin esperar tiempo real).

### D-default — Ventana de inactividad **2000 ms** (rango **1500–3000**), sesgo al alto

- Default **2000 ms**, el valor más corroborado (investigación 2026-06-30): umbral
  de "pausa cognitiva" en keystroke-logging (Chenoweth & Hayes 2001; práctica de
  Inputlog) **e** indicadores "escribiendo…" reales (WhatsApp ~2 s, Signal 3 s).
- **Sesgo al extremo alto** por la **asimetría de error**: el falso negativo (el
  foco cambia a media escritura) rompe el flujo y es el error grave; el falso
  positivo (retrasar ~2 s un cambio deseado) es leve. Configurable vía
  `--inactivity-ms`; `<= 0` desactiva el candado.
- **Refinamiento opcional (fuera de alcance v1.0):** cutoff adaptativo ~4× la mediana
  de IKI del usuario, acotado a 1500–3000 ms (Wengelin 2006). Anotado, no implementado.

---

## 3. Alternativas consideradas

### Para D-detect (detección)
- **A1. Sondeo `GetAsyncKeyState` bit alto en el tick (ELEGIDA).** Sin hilos ni
  message-pump; solo teclado; sin deps; fidelidad suficiente para la ventana de 2 s.
- **A2. Hook `WH_KEYBOARD_LL` / Raw Input.** *Rechazada:* exige message-pump en un
  **segundo hilo**; contradice "lazo síncrono, sin hilos nuevos" (ADR-M6-001). Mayor
  fidelidad de la que necesitamos (no hacemos keystroke dynamics).
- **A3. `GetLastInputInfo`.** *Rechazada por el dueño:* **mezcla teclado y ratón** y
  es por sesión; no permite "solo teclado".
- **A4. Bit bajo `0x0001` de `GetAsyncKeyState`.** *Rechazada:* MS lo documenta como
  poco fiable (otro proceso puede robar el flag "pulsada desde la última consulta").

### Para D-anchor (ancla y liberación)
- **B1. Ancla por `hwnd` + liberar/re-anclar al clic (ELEGIDA).** Mínima superficie
  Win32 (solo foreground); no necesita M2; satisface literal "liberar al clic".
- **B2. Ancla por monitor (mapear hwnd→monitor con M2).** *Rechazada:* añade
  dependencia de M2 sin beneficio (el candado es por ventana de trabajo, no por
  pantalla). Más superficie y más modos de fallo (DPI, ventana sin monitor).
- **B3. Re-anclar en el mismo tick (sin pasar por `False`) al clic.** *Rechazada:*
  no honra la palabra "liberar"; el debounce de M4 (≥500 ms) ya evita un cambio
  espurio en el único tick de liberación, así que liberar+re-anclar es seguro y más
  fiel al requisito.
- **B4. Sin ancla (candado = solo "hay tecleo").** *Rechazada:* no podría liberar al
  clic (requisito 4b); ataría el candado a "hay tecleo en el sistema" aunque el
  usuario haya cambiado de ventana.

### Para D-gate (congelar M4)
- **C1. Retener el sample en M6 mientras `locked` (ELEGIDA).** M4 intacto; reusa el
  patrón de de-dup; mantiene `target_actual` coherente (no deriva con yaws de
  lectura); sin salto al liberar.
- **C2. Flag `locked` aditivo en `Decider.update()`.** *Considerada, rechazada por
  ahora:* toca el módulo crítico para un efecto idéntico al de retener el sample;
  el centinela aditivo es válido (precedente del proyecto), pero innecesario aquí.
- **C3. Gate solo en actuación (M6 deja que M4 emita pero no llama a
  `focus_monitor`).** *Rechazada:* M4 confirmaría `target_actual = B` (pantalla de
  lectura) aunque el foco no se mueva ⇒ **desincroniza** la creencia de M4 y produce
  churn/saltos al liberar. Retener la **entrada** evita esto (M4 no avanza).

### Para D-clock (reloj)
- **D1. Reloj monotónico inyectable propio de M7 (ELEGIDA).** Mide recencia real de
  tecleo; inmune a fluctuación de `fps` y a cámara detenida; determinista en test.
- **D2. Reusar el reloj lógico de M4 (`sample["ts"]`).** *Rechazada:* si la cámara se
  detiene, `ts` se congela y el candado nunca liberaría; además acopla M7 a M1.
- **D3. Contar ticks en vez de tiempo.** *Rechazada:* con `fps` variable, "N ticks"
  no equivale a "N ms"; la ventana de inactividad es intrínsecamente temporal.

### Para D-default (valor)
- **E1. 2000 ms, rango 1500–3000, sesgo al alto (ELEGIDA).** Doble corroboración
  (writing-research + apps reales); respeta la asimetría de error del dueño.
- **E2. ~1000 ms.** *Rechazada como default:* cae dentro de pausas normales
  entre frases (riesgo de falso negativo, el error grave).
- **E3. Adaptativo (4× mediana IKI) desde v1.0.** *Aplazada:* mejor soportada pero
  exige rastrear IKI por usuario; fuera de alcance v1.0, anotada como mejora.

---

## 4. Consecuencias

### Positivas
- **Resuelve el escenario "escribo aquí, leo allá"** sin tocar M4 (módulo crítico
  intacto) ni añadir hilos/dependencias.
- **Testabilidad total sin hardware:** Win32 y reloj inyectables ⇒ M7-AC-001..005
  con datos en memoria; wiring hermético (no importa pywin32 en test).
- **Coherencia inter-módulo:** mismo patrón de seam que M5 y de seams aditivos con
  centinela `None` que M1/M3/M6.
- **Degradación segura (fail-open):** ante error Win32 o escritorio seguro, sin
  candado (no se secuestra el foco).

### Negativas / costes
- **El sondeo no captura cada pulsación** (solo el estado por tick); aceptable para
  el propósito (ventana de 2 s ≫ periodo de sondeo), documentado (D-detect, SDD §5.2).
- **Desincronización preexistente M4↔foreground** ante clics del ratón (SDD-M7 §7.4):
  **no la introduce M7** (ya ocurre hoy), pero puede hacerse más visible tras
  "liberar por clic". **No se resuelve en v1.0**; queda como cuestión abierta
  (posible resync M6→M4, que tocaría el módulo crítico).
- **Conjunto de teclas (`DEFAULT_TYPING_KEYS`) es una propuesta** (SDD-M7 §3.4,
  §7.5): laguna del SRS dejada **configurable**, a ratificar (¿incluir atajos?).

### Neutras / seguimiento
- **Nuevo flag CLI `--inactivity-ms`** (default 2000; `<=0` desactiva) — extensión a
  ratificar, igual que `--log-level` lo fue para M6 (SDD-M6 addendum §3).
- **Validación real es manual** (SDD-M7 §6): nuevo escenario en
  `docs/manual_acceptance.md` (tecleo + giro de cabeza → foco estable; al parar → el
  foco vuelve a seguir la mirada).

---

## 5. Resumen de decisiones

| ID | Decisión | Alternativa principal rechazada |
|---|---|---|
| D-detect | Sondeo `GetAsyncKeyState` (bit alto), solo teclado, en el tick; sin hook/hilo. | Hook `WH_KEYBOARD_LL` (message-pump+hilo) / `GetLastInputInfo` (mezcla ratón) / bit bajo (poco fiable). |
| D-anchor | Candado por `hwnd`; liberar por inactividad o `fg!=ancla` (clic) y re-anclar. | Ancla por monitor (M2) / re-anclar sin liberar / sin ancla. |
| D-gate | Congelar M4 reteniendo el sample en M6; **M4 intacto**. | Flag `locked` en M4 / gate solo en actuación (desincroniza M4). |
| D-clock | Reloj monotónico inyectable propio de M7. | Reusar `ts` de M4 (se congela si para la cámara) / contar ticks. |
| D-default | `inactivity_ms = 2000` (rango 1500–3000), sesgo al alto; `<=0` desactiva. | ~1000 ms (cae en pausas normales) / adaptativo desde v1.0 (aplazado). |

---

## 6. Pendiente de confirmación del dueño (checkpoint)

> **Ratificado por el dueño (2026-06-30):** al ordenar la implementación se
> adoptaron las recomendaciones de este ADR: **D-default = 2000 ms** (rango
> 1500–3000), **D-gate = congelar M4 reteniendo el sample en M6 (M4 intacto)**,
> **D-anchor = liberar + re-anclar al clic**, **`DEFAULT_TYPING_KEYS` = caracteres
> + edición** (sin modificadores en solitario), **§7.4 (desync M4↔foreground)
> fuera de v1.0**, y el flag **`--inactivity-ms`** (con `<=0` ⇒ desactivar).
> Implementado en `src/activity/focus_lock.py` + `src/main.py`; M7-AC-001..005 y
> M6-AC-005 en verde (`artifacts/reports/m7_check.json`). Los puntos abajo quedan
> como registro de lo decidido.

- **D-default (PRINCIPAL):** ratificar `inactivity_ms = 2000` y el rango 1500–3000.
- **D-gate:** ratificar congelar M4 **reteniendo el sample en M6** (M4 intacto) frente
  a un flag `locked` aditivo en `Decider.update()`.
- **D-anchor:** ratificar la semántica "liberar + re-anclar" al clic (vs. re-anclar
  en el mismo tick).
- **§7.4 (desync M4↔foreground):** ratificar **dejarlo fuera de v1.0** (preexistente)
  o pedir el resync M6→M4 (tocaría M4).
- **§7.5 (conjunto de teclas):** ratificar `DEFAULT_TYPING_KEYS` (¿incluir
  modificadores/atajos como "tecleo"?).
- **CLI `--inactivity-ms`:** ratificar la extensión del flag (y `<=0` ⇒ desactivar).
