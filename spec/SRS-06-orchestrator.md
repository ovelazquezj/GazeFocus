# SRS-06-orchestrator — Integration / Main Loop

| Campo | Valor |
|---|---|
| Módulo | M6 / orchestrator |
| Versión | 1.1 |
| Dependencias | M1, M2, M3, M4, M5 — todos DONE |
| Consumido por | Usuario final (entry point) |
| Estado | DRAFT |
| Enmienda | v1.1: M6-RF-006 propagación del flag `mirror` a M1 (ADR-M3-002, 2026-06-25) |

## 1. Objetivo
Ensamblar los cinco módulos en un único proceso ejecutable: leer pose (M1), aplicar decisión (M4) usando calibración (M3), y actuar el foco (M5) sobre la topología de monitores (M2).

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11, solo dependencias ya introducidas por M1–M5. Un solo proceso, loop síncrono.
- Entorno (restricción dura): Conda, entorno `gazefocus` (`environment.yml` raíz). M6 NO agrega dependencias nuevas al `environment.yml`. Los comandos de §6 y la ejecución (`python src/main.py`) corren dentro de `conda activate gazefocus`.

## 3. Contrato de E/S
- **Entry point:** `src/main.py` con CLI: `--cam-index`, `--fps`, `--debounce-ms`, `--dead-band`, `--calibrate` (lanza M3 y sale).
- **Comportamiento:** si no existe `config/calibration.json`, exige correr `--calibrate` primero.

## 4. Requisitos funcionales
- **M6-RF-001** Modo `--calibrate`: ejecuta `run_calibration()` (M3) y termina.
- **M6-RF-002** Modo normal: instancia `PoseEstimator` (M1), carga calibración (M3), construye `Decider` (M4), y por cada sample llama `decider.update`; ante `FocusEvent` invoca `focus_monitor` (M5).
- **M6-RF-003** Manejo de Ctrl+C: cierre limpio (`stop()` de M1, liberar cámara).
- **M6-RF-004** Logging configurable (nivel INFO por defecto) de eventos de foco emitidos y resultado de actuación (True/False).
- **M6-RF-005** Si la calibración no existe en modo normal: mensaje claro y exit code ≠ 0.
- **M6-RF-006** En **modo normal**, M6 lee el campo `mirror` de la calibración cargada (M3) y lo propaga a la construcción de `PoseEstimator(mirror=...)` (M1), de modo que el yaw de runtime quede en el mismo marco corregido que las anclas persistidas. En **modo `--calibrate`**, M6 construye el `PoseEstimator` en modo crudo (`mirror=false`) para que la detección de espejo de M3 (M3-RF-007) opere sobre el yaw sin corregir. M6 no reinterpreta el flag: solo lo lee y lo propaga. M4 no cambia.

## 5. Restricciones
- No reimplementar lógica de los módulos; solo orquestar.
- Sin nuevas dependencias.

## 6. Criterios de aceptación verificables
- **M6-AC-001** Test de wiring con todos los módulos mockeados: un `FocusEvent` emitido por el Decider mock produce exactamente una llamada a `focus_monitor` con el `target_order` correcto. Comando: `pytest tests/test_orchestrator_wiring.py`.
- **M6-AC-002** Test modo normal sin calibración: exit code ≠ 0 y mensaje. Comando: `pytest tests/test_orchestrator_nocalib.py`.
- **M6-AC-003** Test de cierre limpio: señal de interrupción llama `stop()` de M1. Comando: `pytest tests/test_orchestrator_shutdown.py`.
- **M6-AC-004** Test de wiring de espejo: con `load_calibration` mockeado devolviendo `mirror=true`, el `PoseEstimator` de modo normal se construye con `mirror=true` (verificado por un seam/espía de construcción); con `mirror=false` o ausente, se construye con `mirror=false`. Comando: `pytest tests/test_orchestrator_mirror.py`.

## 7. Definición de Done
- [ ] `src/main.py` implementado.
- [ ] M6-RF-001..006 implementados.
- [ ] M6-AC-001..004 en verde.
- [ ] `artifacts/reports/m6_check.json` con `status=PASS`.
- [ ] `README.md` raíz con instrucciones de instalación, calibración y ejecución.

## 8. Report de validación
`artifacts/reports/m6_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
