# SRS-03-calibration — Yaw-to-Monitor Calibration

| Campo | Valor |
|---|---|
| Módulo | M3 / calibration |
| Versión | 1.0 |
| Dependencias | M1 (vision), M2 (monitors) — deben estar DONE |
| Consumido por | M4 (decision) |
| Estado | DRAFT |

## 1. Objetivo
Producir un mapa que asocie ángulos yaw con monitores, generando las fronteras angulares y bandas muertas que el módulo de decisión usará para clasificar hacia qué monitor mira el usuario.

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11, NumPy. Consume `PoseEstimator` (M1) y `get_monitors()` (M2).
- Entorno (restricción dura): Conda, entorno `gazefocus` (`environment.yml` raíz). Los comandos de §6 corren dentro de `conda activate gazefocus`.
- Persistencia del mapa: archivo JSON en disco (`config/calibration.json`).

## 3. Contrato de E/S
- **Inputs:** `PoseEstimator` (M1), `get_monitors()` (M2), interacción del usuario (mira cada monitor a indicación).
- **Output (artefacto persistido):** `config/calibration.json`:
  ```json
  {
    "created_at": "ISO-8601",
    "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
    "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
  }
  ```
- **Artefacto de software producido:** `src/calibration/calibrate.py` exponiendo `run_calibration() -> dict` y `load_calibration() -> dict`.

## 4. Requisitos funcionales
- **M3-RF-001** Para cada monitor (orden izq→der de M2), guiar al usuario a mirarlo y registrar el yaw promedio sobre una ventana de muestras válidas (descartar `valid=False`).
- **M3-RF-002** Calcular `yaw_mean` por monitor a partir de las muestras recolectadas (media; descartar outliers fuera de ±2σ).
- **M3-RF-003** Calcular cada frontera como punto medio entre `yaw_mean` de monitores adyacentes; `dead_band` configurable (default 4.0°).
- **M3-RF-004** Validar monotonicidad: los `yaw_mean` deben crecer con `order`; si no, abortar con mensaje de error claro (setup físico/cámara inconsistente).
- **M3-RF-005** Persistir el resultado en `config/calibration.json`; `load_calibration()` lo lee y valida esquema.
- **M3-RF-006** Soportar N=1 monitor: sin fronteras, todo yaw mapea al único monitor.

## 5. Restricciones
- No dar foco a ventanas (eso es M5).
- No modificar la topología de M2.
- Fallar de forma explícita ante datos insuficientes (menos de K muestras válidas por monitor; K default 30).

## 6. Criterios de aceptación verificables
- **M3-AC-001** Test con `PoseEstimator` mock que emite secuencias de yaw fijas por monitor (2 monitores): `anchors` y `boundary` calculados correctamente; frontera = punto medio. Comando: `pytest tests/test_calib_two.py`.
- **M3-AC-002** Test de no-monotonicidad: yaw del monitor derecho menor que el izquierdo → aborta con error. Comando: `pytest tests/test_calib_nonmonotonic.py`.
- **M3-AC-003** Test de muestras insuficientes (<K válidas) → error explícito, no escribe archivo. Comando: `pytest tests/test_calib_insufficient.py`.
- **M3-AC-004** Test round-trip: `run_calibration()` (con mocks) escribe JSON y `load_calibration()` lo recupera con esquema válido. Comando: `pytest tests/test_calib_roundtrip.py`.
- **M3-AC-005** Test N=1: sin `boundaries`, mapa válido. Comando: `pytest tests/test_calib_single.py`.

> Nota: M1 y M2 se inyectan como mocks. La calibración es testeable sin webcam ni multi-monitor físico.

## 7. Definición de Done
- [ ] `src/calibration/calibrate.py` implementado con el contrato de §3.
- [ ] M3-RF-001..006 implementados.
- [ ] M3-AC-001..005 en verde.
- [ ] `artifacts/reports/m3_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m3_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
