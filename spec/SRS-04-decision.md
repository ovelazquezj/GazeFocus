# SRS-04-decision — Focus Decision Logic

| Campo | Valor |
|---|---|
| Módulo | M4 / decision |
| Versión | 1.0 |
| Dependencias | M1 (vision), M3 (calibration) — deben estar DONE |
| Consumido por | M5 (actuator) |
| Estado | DRAFT |

## 1. Objetivo
Convertir el flujo de yaw en una decisión estable de "monitor objetivo", aplicando suavizado, banda muerta e histéresis temporal (debounce) para evitar cambios de foco espurios. Es el módulo crítico del sistema.

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11, NumPy. Consume `PoseEstimator` (M1) y `load_calibration()` (M3).
- Entorno (restricción dura): Conda, entorno `gazefocus` (`environment.yml` raíz). Los comandos de §6 corren dentro de `conda activate gazefocus`.
- Prohibido: llamar a M5 ni a Win32 directamente; M4 solo decide y emite eventos.

## 3. Contrato de E/S
- **Inputs:** stream de `PoseSample` (M1), mapa de `load_calibration()` (M3).
- **Output (interfaz de software):** `src/decision/decider.py` exponiendo:
  ```
  FocusEvent = { "target_order": int, "ts": float }
  class Decider:
      def update(sample: PoseSample) -> FocusEvent | None   # None si no hay cambio confirmado
  ```
  Emite `FocusEvent` solo cuando se confirma un cambio de monitor distinto al actual.

## 4. Requisitos funcionales
- **M4-RF-001** Mantener un yaw suavizado mediante media móvil ponderada de los últimos K samples válidos, con mayor peso a los recientes (K y pesos configurables; K default 5).
- **M4-RF-002** Descartar samples con `valid=False` sin alterar el estado suavizado (no degradar hacia 0).
- **M4-RF-003** Mapear yaw suavizado → `target_order` usando fronteras de M3.
- **M4-RF-004** Banda muerta: si el yaw cae dentro de `dead_band` alrededor de una frontera, no cambiar el target (mantener el actual).
- **M4-RF-005** Debounce temporal: emitir `FocusEvent` solo si el `target_order` candidato (distinto del actual) se mantiene estable durante ≥ T ms (T configurable, default 500).
- **M4-RF-006** No re-emitir eventos para el monitor ya activo (idempotencia: sin cambio → `None`).
- **M4-RF-007** Estado inicial: el primer target confirmado se emite tras cumplir el debounce; antes de eso `update` devuelve `None`.

## 5. Restricciones
- M4 no conoce ventanas ni Win32. Solo trabaja con `order` de monitor.
- Determinista respecto a la secuencia de entrada y los timestamps (testeable con tiempo inyectado).
- Sin escritura a disco.

## 6. Criterios de aceptación verificables
- **M4-AC-001** Secuencia sintética de yaw que cruza la frontera y se sostiene > T: emite exactamente un `FocusEvent` con el `target_order` correcto. Comando: `pytest tests/test_decision_cross.py`.
- **M4-AC-002** Cruce breve (< T) y retorno: **no** emite evento (anti-glance). Comando: `pytest tests/test_decision_glance.py`.
- **M4-AC-003** Oscilación de yaw dentro de la banda muerta alrededor de la frontera: **no** emite eventos. Comando: `pytest tests/test_decision_deadband.py`.
- **M4-AC-004** Ráfaga de samples `valid=False` intercalados: el estado suavizado no colapsa a 0 ni emite eventos espurios. Comando: `pytest tests/test_decision_invalid.py`.
- **M4-AC-005** Permanencia en el mismo monitor: `update` siempre devuelve `None`. Comando: `pytest tests/test_decision_idempotent.py`.
- **M4-AC-006** Determinismo: misma secuencia de (sample, ts) → misma secuencia de eventos en dos corridas. Comando: `pytest tests/test_decision_determinism.py`.

> Nota: todos los tests usan secuencias sintéticas de yaw + timestamps inyectados. M4 es 100% testeable sin hardware. Este es el punto del §5 de definición que exige mocks de yaw.

## 7. Definición de Done
- [ ] `src/decision/decider.py` implementado con el contrato de §3.
- [ ] M4-RF-001..007 implementados.
- [ ] M4-AC-001..006 en verde.
- [ ] `artifacts/reports/m4_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m4_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
