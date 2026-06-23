# SRS-00-environment — Conda Environment

| Campo | Valor |
|---|---|
| Módulo | M0 / environment |
| Versión | 1.0 |
| Dependencias | Ninguna (Fase 0, precede a todo) |
| Consumido por | M1, M2, M3, M4, M5, M6 (todos) |
| Estado | DRAFT |

## 1. Objetivo
Definir y materializar el entorno Conda reproducible `gazefocus` que todos los módulos usan. Es la Fase 0: ningún módulo inicia hasta que este entorno se cree sin error.

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Gestor de entorno: Conda (restricción dura). Nombre del entorno: `gazefocus`. Python 3.11.
- Estrategia de dependencias: mixta. Conda para Python base y NumPy; `pip:` para `mediapipe`, `opencv-python`, `pywin32`, `pytest` (no están de forma fiable en canales conda estándar).
- Prohibido: instalar paquetes ad-hoc fuera de `environment.yml`; usar otro gestor de entorno (venv, poetry); GPU obligatoria.

## 3. Contrato de E/S
- **Output (artefacto raíz):** `environment.yml` en la raíz del repo:
  ```yaml
  name: gazefocus
  channels:
    - conda-forge
  dependencies:
    - python=3.11
    - numpy
    - pip
    - pip:
        - opencv-python
        - mediapipe
        - pywin32
        - pytest
  ```
- **Artefacto consumido por:** todos los módulos. Cada `mN_check.json` asume que los tests corrieron dentro de `conda activate gazefocus`.

## 4. Requisitos funcionales
- **M0-RF-001** Generar `environment.yml` en la raíz con el contenido de §3 (nombre `gazefocus`, Python 3.11, dependencias mixtas conda/pip).
- **M0-RF-002** Toda dependencia nueva que cualquier módulo requiera se agrega a `environment.yml` y se documenta; no se instala ad-hoc.
- **M0-RF-003** `mediapipe`, `opencv-python` y `pywin32` se declaran exclusivamente en la sección `pip:`.

## 5. Restricciones
- Sin pin de versiones exactas salvo `python=3.11`, para evitar que el agente invente versiones no verificadas; las versiones las resuelve el resolutor. (Si una versión rompe en M1–M5, se fija entonces, con evidencia.)
- No usar canales fuera de `conda-forge` sin justificación documentada.

## 6. Criterios de aceptación verificables
- **M0-AC-001** `conda env create -f environment.yml` completa sin error y crea el entorno `gazefocus`. Comando: `conda env create -f environment.yml`.
- **M0-AC-002** Dentro del entorno, importan las cuatro dependencias clave. Comando: `conda run -n gazefocus python -c "import cv2, mediapipe, numpy, win32api"`.
- **M0-AC-003** `pytest` está disponible en el entorno. Comando: `conda run -n gazefocus pytest --version`.

> Nota: M0-AC-002 requiere Windows para `win32api`. En CI no-Windows, ese import se marca como SKIP documentado, no como FAIL; el resto del entorno debe crearse igual.

## 7. Definición de Done
- [ ] `environment.yml` en la raíz conforme a §3.
- [ ] M0-RF-001..003 cumplidos.
- [ ] M0-AC-001..003 en verde (AC-002 parcial-SKIP fuera de Windows, documentado).
- [ ] `artifacts/reports/m0_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m0_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
