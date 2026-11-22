# Segundo modelo YOLO: detector de casillas

El detector de casillas (`bestboxes.pt`) **complementa** al detector de
microplásticos. No se activa ni sustituye el modelo principal desde el catálogo
de modelos. Se ejecuta secuencialmente dentro de la tarea de análisis, para
no duplicar la concurrencia de inferencias en el VPS.

## Archivo recibido

El archivo entregado originalmente como `bestboxes.pt.zip` es una serialización
ZIP de PyTorch (`best/data.pkl`), no un ZIP que contenga un `best.pt` separado.
Debe copiarse sin modificar su contenido como `bestboxes.pt`.

Datos verificados del archivo recibido el 20-11-2026:

- Tamaño: **5 494 298 bytes**.
- SHA-256: `4eb9f894835143497d84d46ffb69d012bab5e99a0036517f14a2cc0248baa816`.
- Clase encontrada en metadatos: `casilla`.

**Precaución:** los archivos `.pt` pueden contener código ejecutable al
deserializarlos. La verificación estructural y de SHA-256 demuestra integridad,
no seguridad ni confiabilidad del autor. Solo habilitar los pesos si la
procedencia es conocida y aprobada. No abrirlos con `torch.load` como prueba
preliminar en un entorno privilegiado.

## Activar en un entorno autorizado

1. Verificar que `modelos/bestboxes.pt` está junto a `modelos/best.pt` en
   la copia del repositorio del **host** de Docker Compose. El modelo
   proporcionado se integra en el repositorio tras verificar su SHA-256.
   No compartirlo en una carpeta públicamente accesible por HTTP.
2. Verificar que su SHA-256 coincide exactamente con la indicada arriba.
3. Mantener la siguiente configuración en el `.env` del backend:

   ```dotenv
   BOXES_MODEL_ENABLED=true
   BOXES_MODEL_TRUSTED=true
   BOXES_MODEL_PATH=/app/modelos/bestboxes.pt
   BOXES_MODEL_SHA256=4eb9f894835143497d84d46ffb69d012bab5e99a0036517f14a2cc0248baa816
   BOXES_MODEL_VERSION=casillas-v1
   BOXES_MODEL_CONFIDENCE=0.25
   BOXES_MODEL_IMAGE_SIZE=640
   BOXES_MODEL_DEVICE=cpu
   ```

4. Ejecutar las migraciones de Django en el despliegue habitual y recrear al
   menos el servicio `celery_worker` para que lea las nuevas variables. El
   `docker-compose.yaml` monta `./modelos` en solo lectura dentro de backend y
   Celery. Si el archivo falta o su hash no coincide, el detector auxiliar no
   se ejecutará, pero el detector principal conservará sus resultados.
5. Probar primero una imagen propia con casillas conocidas. Comparar las
   detecciones con el análisis visual manual antes de utilizar conteos para
   investigación.

## Interpretación de casillas

Las etiquetas `Casilla 1`, `Casilla 2`, etc. son un orden espacial calculado
por el sistema: no equivalen a identificadores de laboratorio como `C4` o
`C10`. Esos códigos solo deben asignarse con una convención explícita de
fila/columna y orientación, o una validación manual.

Las partículas que no quedan dentro de ninguna caja detectada se muestran
como **Sin casilla**; una falla del detector auxiliar se registra por separado
del estado de clasificación de microplásticos.

## Regla del 50 % del cuerpo dentro de la casilla

- **Se suma a una casilla únicamente cuando al menos el 50 % del área del cuerpo
  de la partícula queda dentro de su caja detectada**. Exactamente 50 % cuenta.
- Si **más de la mitad queda fuera**, la partícula no se suma a ninguna casilla
  donde incumpla el umbral, aunque su centro geométrico esté dentro.
- Si el modelo principal proporciona un contorno de segmentación válido, se
  usa el área del polígono y su intersección con la casilla. Si solo produce
  detección de cajas, se usa el área del bbox de la partícula como aproximación.
- Cuando hay varias casillas que cumplen, se escoge la de mayor proporción
  incluida; para empates se utiliza menor área de casilla, mayor confianza y
  el índice estable.
- Las partículas sin casilla quedan registradas como **Sin casilla** para
  revisión y trazabilidad. **No forman parte de los conteos por casilla**;
  permanecen visibles en las detecciones totales del modelo principal.
- En `?formato=casillas`, la columna `Cantidad` vale **0** para una detección
  no asignada, de forma que sumar esa columna no cuente partículas excluidas.
  En el CSV estándar de laboratorio de diez columnas, `Cantidad` conserva
  **1 por detección bruta** (o por partícula seleccionada al exportar un
  subconjunto). Las dos filas de cabecera agrupan Posición, Conteo y
  Morfologia; `altura en mm` convierte `Altura total µm` dividiendo entre 1000.

La regla se aplica en persistencia a los análisis procesados con la nueva
versión. Al **consultar** análisis anteriores con casillas guardadas, la API,
el reporte PDF y los CSV reevalúan las asociaciones según su geometría para
dar un conteo uniforme y correcto sin volver a ejecutar los modelos. Este
recálculo es **solo de lectura**: los vínculos históricos `fk_casilla` no se
reescriben ni se borran las detecciones originales del modelo principal.

## Alcance de las pruebas

Las pruebas automatizadas simulan las salidas del detector y verifican los
contratos API/CSV. No sustituyen una validación real de precisión, falsos
positivos o consumo de RAM/CPU en el VPS.
