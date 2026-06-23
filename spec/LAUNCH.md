# LAUNCH — Claude Code Orchestration Prompt

## Proyecto
Sistema de cambio automático de foco de ventana entre monitores según head pose (yaw) en Windows 11. Un solo proceso Python.

## Fuente de verdad
Los SRS en `spec/` son la única fuente de verdad. Todo commit referencia el ID de requisito que implementa (p.ej. `M4-RF-005`). No se escribe código que no trace a un requisito de un SRS.

## Stack obligatorio (restricción dura, no negociable)
Python 3.11, OpenCV, MediaPipe, NumPy, pywin32. Un proceso, loop síncrono. SO: Windows 11.
Entorno: Conda, nombre `gazefocus`, definido en `environment.yml` (raíz), dependencias mixtas
(conda para Python/NumPy; `pip:` para mediapipe, opencv-python, pywin32, pytest). Todo comando
y ejecución corre dentro de `conda activate gazefocus`.
Prohibido: YOLO, frameworks de detección de objetos, GPU obligatoria, microservicios,
dependencias no listadas en `environment.yml`, gestores de entorno distintos de Conda.

## Grafo de dependencias (orden de ejecución)
```
M0 (environment) ──> [ M1 (vision) ──┐
                                     ├─> M3 (calibration) ──> M4 (decision) ──┐
                      M2 (monitors)──┘                                        ├─> M6 (orchestrator)
                      M2 (monitors) ─────────────────────> M5 (actuator) ────┘ ]
```
- Fase 0: M0 (environment.yml). Bloquea todo lo demás.
- Fase 1 (paralelizable): M1, M2 (sin dependencias entre sí; ambos requieren M0).
- Fase 2: M3 (requiere M1, M2).
- Fase 3 (paralelizable): M4 (requiere M3), M5 (requiere M2).
- Fase 4: M6 (requiere todos).

Un agente no inicia un módulo hasta que sus dependencias tengan `artifacts/reports/mN_check.json` con `status=PASS`.

## Estructura de repo
```
environment.yml      M0 (raíz) — entorno conda gazefocus
spec/                SRS-00..06 (read-only para los agentes dev)
src/vision/          M1
src/monitors/        M2
src/calibration/     M3
src/decision/        M4
src/actuator/        M5
src/main.py          M6
tests/               pytest, con fixtures y mocks
config/              calibration.json (generado en runtime)
docs/                manual_acceptance.md, README
artifacts/reports/   mN_check.json por módulo
```

## Protocolo por módulo
0. Fase 0 obligatoria: generar y validar `environment.yml` (M0) antes de cualquier módulo.
   `conda env create -f environment.yml` debe completar sin error. Sin M0 PASS, nada arranca.
1. Leer el SRS correspondiente completo.
2. **Confirmar comprensión antes de escribir código** (resumen de objetivo, contrato E/S, criterios de aceptación). No proceder sin esta confirmación.
3. Implementar solo lo especificado. Sin features no solicitadas.
4. Escribir tests de §6 del SRS. Todos los criterios AC deben quedar en verde.
5. Generar `artifacts/reports/mN_check.json`.
6. Commit referenciando IDs de requisito.

## Reglas duras
- No inventar requisitos. Si un SRS tiene una laguna, detenerse y reportarla, no improvisar.
- No tocar código de otro módulo; comunicar por los contratos de E/S definidos.
- Toda llamada a hardware (webcam) y a Win32 detrás de capa inyectable para permitir mocks. Los tests no requieren webcam ni multi-monitor físico, salvo la prueba manual de M5 documentada en `docs/manual_acceptance.md`.
- La validación real de M5 (foco efectivo en Windows 11) es manual; no se simula como PASS automático.

## Inconsistencia conocida a vigilar
La restricción de `SetForegroundWindow` en background (M5) es el único punto de fallo probable en runtime real. M5-RF-006 exige aislar la mitigación. No marcar M5 como cerrado en aceptación real hasta validar en la laptop objetivo.

## Arranque
Leer este archivo, luego `spec/SRS-00-environment.md`. Materializar y validar `environment.yml`
(Fase 0) antes de cualquier código de módulo. Después leer `spec/SRS-01-vision.md` y
`spec/SRS-02-monitors.md`. Entregar confirmación de comprensión de la Fase 0 y Fase 1 antes de
escribir código.
