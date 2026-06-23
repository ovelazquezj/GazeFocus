# SRS-05-actuator — Win32 Focus Actuator

| Campo | Valor |
|---|---|
| Módulo | M5 / actuator |
| Versión | 1.0 |
| Dependencias | M2 (monitors), M4 (decision) — deben estar DONE |
| Consumido por | Orquestador (main) |
| Estado | DRAFT |

## 1. Objetivo
Dado un `FocusEvent` con `target_order`, identificar la ventana desplegada en ese monitor y darle el foco de entrada del usuario, manejando la restricción de Windows 11 sobre `SetForegroundWindow`.

## 2. Contexto fijo
- SO objetivo: Windows 11.
- Stack obligatorio: Python 3.11, `pywin32` (`EnumWindows`, `GetWindowRect`, `GetWindowPlacement`, `SetForegroundWindow`, `AttachThreadInput`). Consume `get_monitors()` (M2).
- Entorno (restricción dura): Conda, entorno `gazefocus` (`environment.yml` raíz). `pywin32` en la sección `pip:`. Los comandos de §6 corren dentro de `conda activate gazefocus`.
- Restricción conocida y documentada: Windows 11 bloquea `SetForegroundWindow` desde procesos en background. Debe implementarse mitigación (p.ej. `AttachThreadInput` al hilo de la ventana en primer plano, o secuencia de tecla de sistema). Esta es la parte frágil del sistema y debe quedar aislada y documentada.

## 3. Contrato de E/S
- **Inputs:** `FocusEvent` (M4), `get_monitors()` (M2).
- **Output (interfaz de software):** `src/actuator/focus.py` exponiendo:
  ```
  focus_monitor(target_order: int) -> bool   # True si el foco cambió; False si no se pudo
  pick_window_for_monitor(target_order: int) -> hwnd | None
  ```

## 4. Requisitos funcionales
- **M5-RF-001** Resolver el rect del monitor `target_order` desde `get_monitors()`.
- **M5-RF-002** Enumerar ventanas top-level visibles (filtros: visible, no minimizada, con título no vacío, no ventanas de sistema/herramienta).
- **M5-RF-003** Seleccionar la ventana del monitor: la de mayor z-order cuyo **centro** cae dentro del rect del monitor (criterio primario); en empate usar mayor área de intersección con el rect.
- **M5-RF-004** Si no hay ventana candidata en el monitor, `focus_monitor` devuelve `False` sin error.
- **M5-RF-005** Dar foco con `SetForegroundWindow` aplicando la mitigación de la restricción de background; devolver `True` solo si la ventana objetivo quedó efectivamente en primer plano (verificar con `GetForegroundWindow`).
- **M5-RF-006** Aislar la mitigación en una función única documentada (`_force_foreground(hwnd)`) para poder ajustarla empíricamente sin tocar el resto.

## 5. Restricciones
- M5 no decide cuándo cambiar foco; solo ejecuta `FocusEvent` recibidos.
- No minimizar, mover ni cerrar ventanas; solo activar.
- Toda llamada Win32 detrás de una capa inyectable para permitir mocks en test.

## 6. Criterios de aceptación verificables
- **M5-AC-001** Test con `EnumWindows` mockeado: dos ventanas, una con centro en monitor 1; `pick_window_for_monitor(1)` devuelve esa hwnd. Comando: `pytest tests/test_actuator_pick.py`.
- **M5-AC-002** Test sin ventanas en el monitor objetivo: `focus_monitor` devuelve `False`. Comando: `pytest tests/test_actuator_empty.py`.
- **M5-AC-003** Test de selección por z-order: dos ventanas solapando el mismo monitor, gana la de mayor z-order. Comando: `pytest tests/test_actuator_zorder.py`.
- **M5-AC-004** Test de verificación de foco: con `SetForegroundWindow`/`GetForegroundWindow` mockeados devolviendo éxito → `True`; devolviendo fallo → `False`. Comando: `pytest tests/test_actuator_verify.py`.
- **M5-AC-005** Test de contrato de filtros: ventana sin título / minimizada es excluida de candidatos. Comando: `pytest tests/test_actuator_filters.py`.

> Nota: toda la capa Win32 se mockea. La validación funcional real (que el foco efectivamente cambie en Windows 11) es una **prueba manual de aceptación** documentada en `docs/manual_acceptance.md`, NO automatizable en CI sin entorno gráfico. El agente debe marcar esto explícitamente.

## 7. Definición de Done
- [ ] `src/actuator/focus.py` implementado con el contrato de §3.
- [ ] M5-RF-001..006 implementados.
- [ ] M5-AC-001..005 en verde.
- [ ] `docs/manual_acceptance.md` con el procedimiento de validación real en Windows 11.
- [ ] `artifacts/reports/m5_check.json` con `status=PASS`.

## 8. Report de validación
`artifacts/reports/m5_check.json` con esquema estándar `status / module / evaluated_at / checks[]`.
