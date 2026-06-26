# SRS-03-calibration — Yaw-to-Monitor Calibration

| Campo | Valor |
|---|---|
| Módulo | M3 / calibration |
| Versión | 1.1 |
| Dependencias | M1 (vision), M2 (monitors) — deben estar DONE |
| Consumido por | M4 (decision) |
| Estado | DRAFT |
| Enmienda | v1.1: M3-RF-004 (mod) + M3-RF-007 auto-detección de espejo; campo `mirror` (ADR-M3-002, 2026-06-25) |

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
    "mirror": false,
    "anchors": [ {"order": 0, "yaw_mean": -25.0}, {"order": 1, "yaw_mean": 20.0} ],
    "boundaries": [ {"between": [0,1], "yaw": -2.5, "dead_band": 4.0} ]
  }
  ```
  - `mirror` (M3-RF-007): `bool`. `load_calibration()` lo valida como `bool` nativo; si el campo **falta** (config previo a esta funcionalidad) se asume `false` (retro-compatible) y el dict devuelto se normaliza incluyendo `"mirror": false`. Las `anchors` persistidas son **siempre estrictamente crecientes**.
- **Artefacto de software producido:** `src/calibration/calibrate.py` exponiendo `run_calibration() -> dict` y `load_calibration() -> dict`.

## 4. Requisitos funcionales
- **M3-RF-001** Para cada monitor (orden izq→der de M2), guiar al usuario a mirarlo y registrar el yaw promedio sobre una ventana de muestras válidas (descartar `valid=False`).
- **M3-RF-002** Calcular `yaw_mean` por monitor a partir de las muestras recolectadas (media; descartar outliers fuera de ±2σ).
- **M3-RF-003** Calcular cada frontera como punto medio entre `yaw_mean` de monitores adyacentes; `dead_band` configurable (default 4.0°).
- **M3-RF-004** Clasificar la **tendencia** de los `yaw_mean` crudos con `order` (izq→der) y actuar según: **(a)** estrictamente **creciente** → cámara normal, `mirror=false`, persistir las anclas tal cual; **(b)** estrictamente **decreciente** → webcam espejada, `mirror=true`, **normalizar** las anclas por negación (quedan estrictamente crecientes, conservando el mapeo `order↔ancla`) y emitir un aviso claro al usuario; **(c)** cualquier **otro** patrón (ni estrictamente creciente ni estrictamente decreciente, incluidos empates) → abortar con mensaje de error claro (setup físico/cámara inconsistente) sin escribir el archivo. Con N=2 la rama (b) es ambigua entre webcam espejada y montaje invertido; se asume espejo y se avisa (ambigüedad irreducible). Con N≥3, una webcam espejada produce reversión perfecta (decreciente en todos los pares), distinguible de un montaje erróneo (no-monótono, que cae en la rama (c)).
- **M3-RF-005** Persistir el resultado en `config/calibration.json`; `load_calibration()` lo lee y valida esquema.
- **M3-RF-006** Soportar N=1 monitor: sin fronteras, todo yaw mapea al único monitor. En N=1 el flag `mirror` se fija a `false` por convención (el espejo es indetectable e irrelevante sin fronteras).
- **M3-RF-007** **Auto-detectar** la condición de webcam espejada durante la calibración a partir de la tendencia estrictamente decreciente de los `yaw_mean` crudos, corregirla por negación (M3-RF-004 rama (b)) y **persistir** el flag `mirror: bool` en `config/calibration.json`. La detección no requiere que el usuario configure nada. La recolección de calibración se realiza con el estimador en modo crudo (`mirror=false`) para que la detección opere sobre el yaw sin corregir.

## 5. Restricciones
- No dar foco a ventanas (eso es M5).
- No modificar la topología de M2.
- Fallar de forma explícita ante datos insuficientes (menos de K muestras válidas por monitor; K default 30).

## 6. Criterios de aceptación verificables
- **M3-AC-001** Test con `PoseEstimator` mock que emite secuencias de yaw fijas por monitor (2 monitores): `anchors` y `boundary` calculados correctamente; frontera = punto medio. Comando: `pytest tests/test_calib_two.py`.
- **M3-AC-002** Test de patrón **genuinamente no-monótono** (N≥3), p.ej. `yaw_mean = [-20, 10, 0]` (sube y luego baja) o un empate → `run_calibration` aborta con `CalibrationError` y **no** escribe archivo. (NOTA: el caso histórico de "derecho < izquierdo" con N=2, estrictamente decreciente, **ya NO aborta**: se detecta como webcam espejada y se cubre en M3-AC-006.) Comando: `pytest tests/test_calib_nonmonotonic.py`.
- **M3-AC-003** Test de muestras insuficientes (<K válidas) → error explícito, no escribe archivo. Comando: `pytest tests/test_calib_insufficient.py`.
- **M3-AC-004** Test round-trip: `run_calibration()` (con mocks) escribe JSON y `load_calibration()` lo recupera con esquema válido. Comando: `pytest tests/test_calib_roundtrip.py`.
- **M3-AC-005** Test N=1: sin `boundaries`, mapa válido. Comando: `pytest tests/test_calib_single.py`.
- **M3-AC-006** Auto-detección de espejo: con un `PoseEstimator` mock que emite `yaw_mean` crudos **estrictamente decrecientes** por monitor (N≥2), `run_calibration` NO aborta; el mapa persistido tiene `"mirror": true` y `anchors` estrictamente **crecientes** (negadas), y las `boundaries` son los puntos medios de las anclas normalizadas. Comando: `pytest tests/test_calib_mirror_detect.py`.
- **M3-AC-007** Round-trip con espejo: tras un run con espejo, `load_calibration()` recupera `"mirror": true`, esquema válido y `anchors` crecientes. Comando: `pytest tests/test_calib_mirror_roundtrip.py`.
- **M3-AC-008** Retro-compatibilidad: `load_calibration()` sobre un JSON **sin** campo `mirror` devuelve `mirror=false` y no lanza error. Comando: `pytest tests/test_calib_mirror_legacy.py`.

> Nota: M1 y M2 se inyectan como mocks. La calibración es testeable sin webcam ni multi-monitor físico.

## 7. Definición de Done
- [ ] `src/calibration/calibrate.py` implementado con el contrato de §3.
- [ ] M3-RF-001..007 implementados.
- [ ] M3-AC-001..008 en verde.
- [ ] `artifacts/reports/m3_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m3_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
