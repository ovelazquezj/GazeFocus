# Como probar GazeFocus (aceptacion manual de M5)

## En una frase

GazeFocus mueve la ventana activa al monitor que estas mirando, **girando la
cabeza**. Casi todo el sistema funciona y esta probado de forma automatica; la
UNICA cosa que no se puede comprobar automaticamente es que el foco **salte de
verdad** en Windows 11 (Windows complica que un programa en segundo plano traiga
una ventana al frente). Por eso lo compruebas tu, a ojo. Esta prueba es: lo
ejecutas, giras la cabeza y miras si la ventana correcta pasa al frente.

## Lo mas importante (leelo antes de nada)

GazeFocus usa la **ORIENTACION DE TU CABEZA**, no tus ojos. Tienes que **GIRAR LA
CABEZA** hacia cada monitor (como si lo encararas), no solo mover la mirada. Y tu
cara tiene que estar dentro del campo de la webcam en todo momento. Si solo mueves
los ojos con la cabeza fija, no funciona.

## Antes de empezar

- Windows 11, con una **webcam encendida** y buena luz de frente (la camara tiene
  que ver bien tu cara).
- Para la prueba completa, **2 o mas monitores**. Con un solo monitor solo puedes
  hacer la comprobacion basica.
- El entorno instalado (Paso 1).

---

## Paso 1 — Instalar y entrar al entorno

**Objetivo:** dejar todo listo para ejecutar. Se hace una sola vez.

```bash
conda env create -f environment.yml
conda activate gazefocus
```

A partir de aqui ejecuta TODO con el entorno activado (veras `(gazefocus)` al
principio de la linea de comandos).

---

## Paso 2 — Calibrar (ensenarle donde estan tus monitores)

**Objetivo:** que el programa aprenda **que angulo de cabeza** corresponde a cada
monitor. Sin esto no sabe hacia donde miras.

```bash
python src/main.py --calibrate
```

**Que vas a ver y que tienes que hacer:**

1. El programa numera tus monitores de **IZQUIERDA a DERECHA**: `0`, `1`, `2`, ...
   (el `0` es el de mas a la izquierda).
2. Te pedira, uno por uno, un mensaje como: `Mire al monitor 0 y pulse Enter`.
3. Para cada monitor:
   - **GIRA LA CABEZA** hacia ese monitor (encaralo de verdad).
   - Asegurate de que la **webcam te ve la cara**.
   - Pulsa **Enter** y manten la pose un instante, hasta que aparezca el siguiente
     mensaje.
4. Repite para cada monitor (mira al 0 y Enter, mira al 1 y Enter, ...).
5. Al terminar imprime la ruta del archivo creado (`config/calibration.json`).
   Listo: ya esta calibrado.

**Puede salir un aviso de "webcam espejada" (es NORMAL, no es un error):**

Algunas webcams entregan la imagen en espejo, lo que invierte los angulos. El
programa lo **detecta solo** durante la calibracion, lo **corrige automaticamente**
y te muestra un aviso parecido a: *"AVISO: se detecto una tendencia de yaw
invertida... se asume webcam espejada y se auto-corrige (mirror=true)"*. No tienes
que hacer nada: la calibracion se guarda ya corregida y el foco funcionara bien.
(Solo si SABES que tus monitores no estan colocados de izquierda a derecha como los
numera el programa, revisa la disposicion de pantallas en Windows y recalibra.)

**Si falla (no pasa nada, no se guarda nada, puedes reintentar):**

- Si la calibracion **se aborta** diciendo que tus angulos "no suben ni bajan de
  forma consistente" (o que hay un empate entre dos monitores): tu cabeza **no
  cambio de forma clara y ordenada** de un monitor al siguiente (fue en zig-zag),
  casi siempre porque no giraste lo suficiente o miraste el monitor equivocado en
  algun paso. **Solucion:** reejecuta y **exagera el giro de cabeza**, mirando los
  monitores EN ORDEN de izquierda a derecha.
- `Muestras insuficientes / revise la camara`: no te detecto la cara. **Solucion:**
  mejora la luz, centra la cara en la webcam y reintenta.

---

## Paso 3 — Probarlo de verdad (ver si el foco salta)

**Objetivo:** comprobar lo unico que falta — que la ventana correcta pase al
frente cuando miras a un monitor.

```bash
python src/main.py
```

Haz los escenarios que puedas segun cuantos monitores tengas. **Gira la cabeza**
(no los ojos) en cada caso.

- **A) Basico (1 monitor).** Abre 2 ventanas (p.ej. Bloc de notas y un navegador),
  una tapando a la otra. Con GazeFocus corriendo, encara ese monitor.
  *Esperado:* la ventana de ese monitor pasa al frente.

- **B) Multi-monitor (lo importante).** Pon una ventana distinta y visible en cada
  monitor. Encara cada monitor, uno por uno.
  *Esperado:* cada vez, la ventana del monitor que encaras pasa al frente. Dale
  ~medio segundo: hay un retardo a proposito para no cambiar por miradas fugaces.

- **C) Fallo a proposito.** Encara un monitor que **no** tenga ninguna ventana
  normal abierta.
  *Esperado:* no pasa nada (no se cae, no cambia el foco). Eso es correcto.

Mientras corre, en la consola veras una linea por cada decision que termina en
**True** o **False**:

- **True** = el foco salto bien.
- **False** = el foco **no** pego (la ventana no llego al frente). Mira la
  siguiente seccion.

Para salir: **Ctrl+C** (libera la camara limpiamente).

---

## Si el foco no salta (sale False, o no ves el cambio)

Es el unico punto delicado: Windows 11 a veces **bloquea** que un programa en
segundo plano traiga una ventana al frente. Solo hay **UNA palanca** que tocar, en
`src/actuator/focus.py`, en la funcion `_force_foreground`:

1. Por defecto ya usa la tecnica estandar (AttachThreadInput + reordenar). Si no
   basta en tu maquina, abre ese archivo y cambia:
   ```python
   _FORCE_FOREGROUND_USE_ALT_KEY = False
   ```
   por `True` (activa un truco adicional con la tecla Alt). Guarda y repite el
   Paso 3.
2. Apunta en la tabla cual de las dos variantes te funciono.

No toques nada mas: que ventana elegir y como verificar el foco ya estan probados
automaticamente; lo unico empirico es esta funcion.

---

## Anota tus resultados

Rellena esta tabla durante la prueba (es el registro que cierra M5). Anade tantas
filas como escenarios pruebes.

| Build de Windows | Escenario | Que esperabas | Que paso | True/False | Variante de `_force_foreground` | PASS/FAIL |
|---|---|---|---|---|---|---|
| `<p.ej. 11 23H2>` | Basico (1 mon.) | Ventana al frente | `<...>` | `<True/False>` | `<por defecto / +Alt>` | `<PASS/FAIL>` |
| `<...>` | Multi-monitor 0 | Ventana del mon. 0 al frente | `<...>` | `<...>` | `<...>` | `<PASS/FAIL>` |
| `<...>` | Multi-monitor 1 | Ventana del mon. 1 al frente | `<...>` | `<...>` | `<...>` | `<PASS/FAIL>` |
| `<...>` | Fallo a proposito | Nada (sin cambio, sin error) | `<...>` | `<False>` | `n/a` | `<PASS/FAIL>` |

**Veredicto global:** `<PASS / FAIL>` — Fecha: `<YYYY-MM-DD>` — Quien probo: `<nombre>`.

---

## Nota tecnica (para el registro del proyecto)

El reporte automatico `artifacts/reports/m5_check.json` solo cubre la **logica** de
M5 con simulaciones (que monitor resolver, que ventana elegir, como verificar el
foco); **no** prueba el cambio de foco real. La unica evidencia del foco real es
**esta tabla rellena**. Cuando la tengas en PASS, es el "PASS manual" que exige la
Definicion de Hecho de SRS-05 §7. El proceso se lanza a traves de `python
src/main.py` (M6), que declara la conciencia de DPI (Per-Monitor-V2) al arrancar
para que las coordenadas de monitores y ventanas coincidan.
