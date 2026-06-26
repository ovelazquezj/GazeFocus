# SRS-01-vision — Head Pose Yaw Estimation

| Campo | Valor |
|---|---|
| Módulo | M1 / vision |
| Versión | 1.1 |
| Dependencias | Ninguna (módulo raíz) |
| Consumido por | M4 (decision) |
| Estado | DRAFT |
| Enmienda | v1.1: M1-RF-007 corrección de cámara espejada (ADR-M3-002, 2026-06-25) |

## 1. Objetivo
Producir, a partir de la webcam, un flujo continuo de ángulo **yaw** de la cabeza del usuario con timestamp, expuesto como una interfaz de software consumible por el módulo de decisión.

## 2. Contexto fijo
- Workspace: raíz del repo.
- SO objetivo: Windows 11.
- Stack obligatorio (restricción dura): Python 3.11, OpenCV (`opencv-python`), MediaPipe (`mediapipe`), NumPy. Estimación por MediaPipe Face Mesh + `cv2.solvePnP`. Un solo proceso.
- Entorno (restricción dura): Conda, entorno `gazefocus`, definido en `environment.yml` (raíz). `mediapipe` y `opencv-python` se declaran en la sección `pip:` del `environment.yml`. Todos los comandos de §6 corren dentro de `conda activate gazefocus`.
- Prohibido: usar YOLO, descargar pesos de repos de terceros, frameworks de detección de objetos, GPU obligatoria, instalar paquetes fuera de `environment.yml`. Debe correr en CPU de laptop.

## 3. Contrato de E/S
- **Inputs en runtime:** dispositivo de webcam (índice configurable, default 0).
- **Output (interfaz de software):** función/clase que expone el último estado de pose:
  ```
  PoseSample = { "yaw_deg": float, "ts": float, "valid": bool }
  ```
  - `yaw_deg`: grados. Convención: 0 = cara al frente respecto a la cámara; negativo = giro a la izquierda del usuario; positivo = giro a la derecha. Rango útil declarado: [-60, +60].
    - Nota (M1-RF-007): la convención de signo anterior asume una webcam **no espejada**. Para webcams que entregan el frame espejado horizontalmente, la corrección se activa vía `mirror=True` (negación exacta del yaw); la detección del espejo es responsabilidad de M3 (SRS-03) y su propagación de M6 (SRS-06).
  - `valid`: False cuando no se detecta cara o el frame es inutilizable.
- **Artefacto producido:** `src/vision/pose_estimator.py` exponiendo `class PoseEstimator` con métodos `start()`, `read() -> PoseSample`, `stop()`. El constructor acepta, además de `camera_index`, un parámetro opcional `mirror: bool = False` (M1-RF-007) que corrige por negación el yaw de una webcam espejada; con su default se preserva el contrato histórico.

## 4. Requisitos funcionales
- **M1-RF-001** Capturar frames de la webcam al índice configurado; degradar con `valid=False` si la cámara no abre, sin crash.
- **M1-RF-002** Detectar landmarks faciales con MediaPipe Face Mesh sobre cada frame procesado.
- **M1-RF-003** Estimar yaw mediante `solvePnP` usando un subconjunto fijo de landmarks 3D-2D documentado en el código.
- **M1-RF-004** Cuando no haya cara detectada, emitir `PoseSample(valid=False)` y no propagar el último yaw como si fuera fresco.
- **M1-RF-005** Permitir submuestreo configurable de FPS de procesamiento (default 15) independiente de la tasa de captura.
- **M1-RF-006** No bloquear: `read()` devuelve el último sample disponible de forma no bloqueante.
- **M1-RF-007** Soportar corrección opcional de **cámara espejada** mediante un parámetro de constructor `mirror: bool` (default `False`). Cuando `mirror=True`, el `yaw_deg` publicado es la **negación exacta** del yaw estimado (`corrected = -raw`); cuando `mirror=False`, el comportamiento es idéntico al actual (identidad). M1 NO detecta el espejo ni lee disco ni conoce monitores: solo recibe el `bool` ya decidido aguas arriba (M3) y propagado por M6. El parámetro es una extensión **aditiva** del constructor; el contrato público `start()/read()/stop()` y el `PoseSample` (`{yaw_deg, ts, valid}`) no cambian.

## 5. Restricciones
- Sin estado global mutable fuera de la clase `PoseEstimator`.
- Sin escritura a disco salvo logs opt-in.
- Sin dependencia de la disposición de monitores (M1 no conoce monitores).

## 6. Criterios de aceptación verificables
- **M1-AC-001** Test unitario con un frame sintético / imagen estática de cara frontal: `yaw_deg` resultante en rango [-10, +10]. Comando: `pytest tests/test_vision_frontal.py`.
- **M1-AC-002** Test con frame sin cara (imagen en negro): `read()` devuelve `valid=False`. Comando: `pytest tests/test_vision_noface.py`.
- **M1-AC-003** Test de contrato: `PoseSample` contiene exactamente las claves `yaw_deg`, `ts`, `valid` con tipos correctos. Comando: `pytest tests/test_vision_contract.py`.
- **M1-AC-004** El módulo importa y `PoseEstimator().start()/stop()` no lanza excepción sin cámara presente (modo degradado). Comando: `pytest tests/test_vision_nocam.py`.
- **M1-AC-005** Test de negación de espejo: con un `landmark_detector`/frame inyectado que produzca un yaw no nulo conocido, dos estimadores con el mismo input cumplen `PoseEstimator(mirror=True).yaw == -PoseEstimator(mirror=False).yaw` (igualdad exacta de floats); el default `mirror=False` preserva el valor. Comando: `pytest tests/test_vision_mirror.py`.

> Nota: los tests usan imágenes estáticas en `tests/fixtures/`, no requieren webcam física. El agente genera las fixtures (una cara frontal de dominio público o sintética, y un frame negro).

## 7. Definición de Done
- [ ] `src/vision/pose_estimator.py` implementado con el contrato de §3.
- [ ] M1-RF-001..007 implementados.
- [ ] M1-AC-001..005 en verde.
- [ ] `artifacts/reports/m1_check.json` generado con `status=PASS`.

## 8. Report de validación
Generar `artifacts/reports/m1_check.json`:
```json
{
  "status": "PASS | FAIL",
  "module": "M1-vision",
  "evaluated_at": "ISO-8601",
  "checks": [
    {"id": "M1-AC-001", "result": "PASS | FAIL", "evidence": "ruta test", "message": "..."}
  ]
}
```
