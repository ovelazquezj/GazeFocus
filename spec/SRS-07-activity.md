# SRS-07-activity — Typing-Activity Focus Lock

| Campo | Valor |
|---|---|
| Módulo | M7 / activity |
| Versión | 1.0 |
| Dependencias | Ninguna de cómputo (M1–M6 no se modifican salvo wiring en M6). Consume Win32 (`GetAsyncKeyState`, `GetForegroundWindow`). |
| Consumido por | M6 (orchestrator) — gate de la decisión de foco |
| Estado | DRAFT |

## 1. Objetivo
Evitar que el foco cambie de monitor por la **mirada** mientras el usuario está **tecleando** sobre la ventana que actualmente tiene el foco. Escenario objetivo (multi-pantalla): el usuario escribe en la pantalla A y, sin dejar de teclear, **gira la cara hacia la pantalla B para leer**; el foco **no debe** seguir a la mirada. Mirar ≠ querer cambiar de ventana; **teclear es la evidencia fuerte de intención de trabajo** en la ventana enfocada.

M7 **solo detecta y decide un candado** (`locked: bool`): NO da foco a ventanas (eso es M5), NO decide monitor objetivo (eso es M4), NO conoce la topología (M2) ni la calibración (M3), y NO modifica el módulo crítico M4. M6 consume el candado para **suprimir** la decisión de foco mientras está activo (SRS-06, enmienda M6-RF-007 — ver SDD-M6 activity addendum).

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11. Solo **stdlib** + las primitivas Win32 ya disponibles vía `ctypes`/`pywin32` ya presentes en el entorno (M5 ya usa pywin32). **Sin dependencias nuevas** en `environment.yml`.
- Entorno (restricción dura): Conda, entorno `gazefocus`. Los comandos de §6 corren dentro de `conda activate gazefocus`.
- **Modelo de proceso (restricción dura):** un solo proceso, **lazo síncrono**, **sin hilos nuevos** (ADR-M6-001 D-loop). La detección de teclado debe ser **por sondeo en el tick del lazo** (no un hook con message-pump, que exigiría un segundo hilo). Ver ADR-M7-001 D-detect.
- **Solo teclado.** El ratón es un puntero visual: el usuario suele dejar el cursor sobre la ventana que mira, así que la actividad de ratón **no** es señal de intención de tecleo (decisión del dueño 2026-06-30). `GetLastInputInfo` queda **descartado** porque mezcla teclado y ratón sin distinguirlos (MS docs).

## 3. Contrato de E/S
- **Inputs (vía seam Win32):** estado de teclas (`GetAsyncKeyState`), ventana en primer plano (`GetForegroundWindow`). Reloj monotónico inyectable.
- **Output (interfaz de software):** `src/activity/focus_lock.py` exponiendo:
  ```
  class FocusLock:
      def __init__(self, inactivity_ms: float = 2000.0, *, win32=PROD_WIN32,
                   clock=None, key_codes=None) -> None: ...
      def poll(self) -> bool   # avanza un tick; True si el foco está BLOQUEADO
                               # (M6 debe suprimir el cambio de foco)
  ```
  `poll()` se invoca **una vez por iteración del lazo de M6**, con independencia de la de-dup por `ts` de M1, para que el cronómetro de inactividad refleje el tiempo real de tecleo.

## 4. Requisitos funcionales
- **M7-RF-001** Detectar **actividad de teclado** por **sondeo** en cada tick: alguna tecla de un conjunto configurable (por defecto teclas de escritura/edición; **excluye** los códigos de botón de ratón `0x01–0x06`) está pulsada (bit alto `0x8000` de `GetAsyncKeyState`). Sin message-pump ni hilos nuevos.
- **M7-RF-002** Mantener una **ventana de inactividad** configurable `inactivity_ms` (default **2000 ms**; rango recomendado **1500–3000 ms**). El usuario se considera "tecleando" si la última pulsación detectada ocurrió hace `≤ inactivity_ms`. El cronómetro usa un **reloj monotónico inyectable** (default tiempo real).
- **M7-RF-003** **Anclar** el `hwnd` en primer plano en la **transición idle→typing** (al detectar tecleo tras estar inactivo). Mientras el usuario teclea **y** `GetForegroundWindow() == ancla`, devolver `locked = True`.
- **M7-RF-004** **Liberar** el candado (`locked = False`, limpiar ancla) cuando: (a) cesa el tecleo (no hay pulsación dentro de la ventana de inactividad), **o** (b) `GetForegroundWindow() != ancla` (el usuario cambió de ventana, p.ej. por **clic**). Tras liberar, si el tecleo continúa, el siguiente tick **re-ancla** a la nueva ventana en primer plano.
- **M7-RF-005** Toda llamada Win32 detrás de un **seam inyectable** (`Win32Facade` con default de producción) y el reloj inyectable, de modo que M7 sea **100% testeable sin teclado, sin ratón y sin ventanas reales** (datos en memoria). Importar el módulo y construir `FocusLock` **no** debe tocar Win32 (imports perezosos, patrón de M5).
- **M7-RF-006** M7 **no** actúa sobre ventanas, **no** decide `target_order`, **no** escribe a disco y **no** mantiene más estado que el mínimo del candado (última marca de tecleo + ancla). Es una función de estado puro sobre la secuencia de ticks; determinista respecto a `(reloj, teclas, foreground)` inyectados.

## 5. Restricciones
- M7 no modifica M4 (módulo crítico): la "congelación" de la decisión la realiza **M6** reteniendo el sample (no llamando a `decider.update`) mientras `locked` (SDD-M6 activity addendum, M6-RF-007). M7 solo emite el booleano.
- No introducir hilos ni message-pump (modelo de proceso, §2). Detección por sondeo.
- Solo teclado: la actividad de ratón nunca activa el candado.
- Determinista y headless-testeable: reloj y Win32 inyectables.

## 6. Criterios de aceptación verificables
- **M7-AC-001** *(ventana de inactividad)* Con reloj inyectado: una pulsación en `t=0` mantiene `poll()==True` mientras `t ≤ inactivity_ms`; en `t > inactivity_ms` sin nuevas pulsaciones, `poll()==False`. Comando: `pytest tests/test_activity_inactivity_window.py`.
- **M7-AC-002** *(ancla sostenida)* Tecleo continuo con `foreground` constante == ancla a lo largo de varios ticks → `poll()` permanece `True`. Comando: `pytest tests/test_activity_anchor_hold.py`.
- **M7-AC-003** *(liberar por clic)* Tecleando, el `foreground` cambia a un `hwnd` distinto del ancla → `poll()==False` (liberación); si el tecleo continúa, el siguiente tick re-ancla y vuelve a `True`. Comando: `pytest tests/test_activity_release_on_click.py`.
- **M7-AC-004** *(solo teclado)* Con `any_key_down` reportando únicamente códigos de botón de ratón (`0x01–0x06`) → nunca hay actividad → `poll()==False`. Comando: `pytest tests/test_activity_keyboard_only.py`.
- **M7-AC-005** *(determinismo / headless)* La misma secuencia inyectada de `(reloj, teclas, foreground)` produce la misma secuencia de `locked` en dos corridas, sin importar `pywin32` ni tocar hardware. Comando: `pytest tests/test_activity_determinism.py`.

> Nota: toda la frontera Win32 se mockea (datos en memoria) y el reloj se inyecta. M7 es 100% testeable sin hardware. La validación de que el candado **realmente** evita el cambio de foco durante el tecleo en Windows 11 es una **prueba manual de aceptación** (escenario nuevo en `docs/manual_acceptance.md`), por depender del SO real y del usuario tecleando.

## 7. Definición de Done
- [ ] `src/activity/focus_lock.py` implementado con el contrato de §3.
- [ ] M7-RF-001..006 implementados.
- [ ] M7-AC-001..005 en verde.
- [ ] M6 integrado (SDD-M6 activity addendum: M6-RF-007 + M6-AC-005) con el gate por `locked`.
- [ ] Escenario manual nuevo en `docs/manual_acceptance.md` (tecleo + giro de cabeza, foco no cambia; al parar, sí).
- [ ] `artifacts/reports/m7_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m7_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.

## 9. Justificación del default (insumo de la investigación, 2026-06-30)
El valor **2000 ms** es el más corroborado por dos cuerpos de evidencia independientes:
- **Investigación del proceso de escritura (keystroke logging):** umbral de "pausa cognitiva" ≥ 2 s (Chenoweth & Hayes, *Written Communication* 2001; práctica dominante en Inputlog, Leijten & Van Waes 2013). Las pausas entre palabra/frase **dentro** de una sesión activa son cortas (IKI en flujo ~120–240 ms; vacilaciones ~250–500 ms; Dhakal et al., CHI 2018; Feit et al., CHI 2016), de modo que 2 s no declara "idle" a media frase.
- **Indicadores de "escribiendo…" en software real:** WhatsApp ~2 s, Signal 3 s (`PAUSE_TYPING_TIMEOUT`); VS Code autosave-on-idle 1 s.

**Asimetría de error (define el sesgo):** el **falso negativo** (el foco cambia mientras el usuario teclea) rompe el flujo y es el error disruptivo; el **falso positivo** (se retrasa ~2 s un cambio de foco deseado) es leve. Por eso el rango se sesga al alto (1500–3000 ms) y el default es 2000 ms. Refinamiento opcional documentado en ADR-M7-001 (cutoff adaptativo ~4× la mediana de IKI del usuario, acotado al rango); fuera de alcance de v1.0.
