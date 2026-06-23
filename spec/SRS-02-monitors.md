# SRS-02-monitors — Dynamic Monitor Topology

| Campo | Valor |
|---|---|
| Módulo | M2 / monitors |
| Versión | 1.0 |
| Dependencias | Ninguna (módulo raíz) |
| Consumido por | M3 (calibration), M5 (actuator) |
| Estado | DRAFT |

## 1. Objetivo
Detectar en runtime la topología real de monitores configurada en Windows 11 y exponerla ordenada de izquierda a derecha, sin hardcodear número ni posición de pantallas.

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11, `pywin32` (`win32api.EnumDisplayMonitors`, `GetMonitorInfo`). Un solo proceso.
- Entorno (restricción dura): Conda, entorno `gazefocus`, definido en `environment.yml` (raíz). `pywin32` se declara en la sección `pip:` del `environment.yml`. Los comandos de §6 corren dentro de `conda activate gazefocus`.
- Prohibido: hardcodear cantidad/posición de monitores; asumir laptop=izquierda externo=derecha.

## 3. Contrato de E/S
- **Output (interfaz de software):** `src/monitors/topology.py` exponiendo:
  ```
  Monitor = { "id": int, "rect": (left, top, right, bottom), "is_primary": bool, "order": int }
  get_monitors() -> list[Monitor]   # ordenada por 'left' ascendente; 'order' = índice izq→der, base 0
  ```
- **Artefacto producido:** `src/monitors/topology.py`.

## 4. Requisitos funcionales
- **M2-RF-001** Enumerar todos los monitores activos vía `EnumDisplayMonitors`.
- **M2-RF-002** Para cada monitor obtener rect en coordenadas del escritorio virtual y flag `is_primary` vía `GetMonitorInfo`.
- **M2-RF-003** Ordenar la lista por coordenada `left` ascendente y asignar `order` 0..N-1 (izquierda a derecha).
- **M2-RF-004** Soportar N≥1 monitores; con N=1 devolver lista de un elemento.
- **M2-RF-005** `get_monitors()` re-consulta el estado actual en cada llamada (refleja reconfiguraciones sin reiniciar el proceso).

## 5. Restricciones
- Sin dependencia de M1 ni de visión.
- Sin escritura a disco.
- No abrir, mover ni manipular ventanas (eso es M5).

## 6. Criterios de aceptación verificables
- **M2-AC-001** Test con mock de `EnumDisplayMonitors` simulando 2 monitores horizontales: salida ordenada por `left`, `order` 0 y 1 correctos. Comando: `pytest tests/test_monitors_two.py`.
- **M2-AC-002** Test con mock de 1 monitor: lista de longitud 1, `order=0`, `is_primary=True`. Comando: `pytest tests/test_monitors_single.py`.
- **M2-AC-003** Test con mock de 3 monitores en orden de enumeración desordenado: salida correctamente ordenada izq→der. Comando: `pytest tests/test_monitors_unordered.py`.
- **M2-AC-004** Test de contrato: cada `Monitor` contiene `id, rect, is_primary, order` con tipos correctos. Comando: `pytest tests/test_monitors_contract.py`.

> Nota: los tests mockean la capa pywin32; no requieren múltiples monitores físicos. El agente aísla la llamada a `EnumDisplayMonitors` tras una función inyectable para permitir el mock.

## 7. Definición de Done
- [ ] `src/monitors/topology.py` implementado con el contrato de §3.
- [ ] M2-RF-001..005 implementados.
- [ ] M2-AC-001..004 en verde.
- [ ] `artifacts/reports/m2_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m2_check.json` con esquema `status / module / evaluated_at / checks[]` (idéntico a M1).
