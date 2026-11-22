# MicroplastScan — metodología de color y estimación de volumen

## 1. Color visible en micrografías

El campo `color_rgb` representa un **color aparente de la imagen**, dependiente
de iluminación, exposición, balance de blancos, tinción y cámara. No identifica
el polímero ni constituye una medición colorimétrica estandarizada. El YOLO
principal detecta formas (`fibra` / `fragmento`); la categoría `color` se
calcula posteriormente a partir de los píxeles, con reglas HSV deterministas.

Cuando existe un polígono de segmentación del modelo, se conserva la máscara
completa para área y perímetro. Para medir RGB, se toma preferentemente el
**interior erosionado 1 píxel** (erosión cuadrada 3×3), si conserva al menos el
35 % del área y cuatro píxeles; si la máscara es muy delgada, se usa completa.
Así se reduce la contaminación de bordes con fondo, sin perder fibras finas.
Se emplea **mediana RGB por canal** y se valida que al menos el 55 % de los
píxeles estén a una distancia máxima de 65 unidades en cada canal de esa
mediana; la mediana final se calcula entre los coincidentes. Esta regla limita
la influencia de reflejos aislados, sombras y píxeles de colores discordantes.
Un objeto con múltiples tonos sin dominante claro devuelve
`color="INDETERMINADO"` y `color_rgb=null`, sin fabricar una media intermedia.
La procedencia se marca `fuente_color="MASCARA"`.

Si solo existe **bbox** (YOLO detect), el fondo dentro de la caja es
desconocido: se utiliza exclusivamente el centro (la mitad del ancho y alto,
aproximadamente) de la caja válida y recortada a los límites de la imagen. Se
calcula la mediana RGB; para aceptar la categoría se exige cobertura de al
menos el **70 %** de píxeles cercanos a dicha mediana (umbral por canal: 65).
Ante heterogeneidad significativa se devuelve `INDETERMINADO` con
`color_rgb=null`. La procedencia sigue siendo `fuente_color="CAJA"`,
que indica **aproximación visual**, no segmentación segura. Una caja que
contiene fondo homogéneo podría todavía dar el color del fondo: esta limitación
es inevitable sin máscara validada; no puede interpretarse como prueba de
color de la partícula.

Las categorías visuales (`NEGRO`, `BLANCO`, `GRIS`, `ROJO`,
`AMARILLO`, `VERDE`, `CIAN`, `AZUL`, `MAGENTA` e
`INDETERMINADO`) resultan de reglas predefinidas sobre el RGB medido.
La mediana aumenta robustez ante valores extremos minoritarios, pero **no
corrige** por sí misma la iluminación ni los reflejos dominantes. Para
comparar colores entre imágenes es necesario estandarizar adquisición y
calibrar el dispositivo con una referencia de color.

## 2. Volumen: hipótesis geométricas explícitas

Una fotografía 2D mide proyección: normalmente no aporta **profundidad o
espesor real**. Las clases `fibra` y `fragmento` tampoco validan una
geometría 3D. Por ello los registros existentes y el CSV de laboratorio de
diez columnas, con dos niveles de cabecera, **no reciben un volumen
automáticamente**. Si falta alguna
evidencia, el método retorna `None` (dato no disponible), nunca un cero
fabricado. No se infiere espesor a partir de la menor dimensión del bbox.

El helper puro `apps.api.services.mediciones_geometricas.estimar_volumen_particula`
admite una partícula con los atributos del modelo Django: `clase_n4`,
`segmentacion_xy`, `escala_um_por_pixel` y `area_um2`. Para cualquier
cálculo exige una máscara de segmentación existente, escala positiva finita,
selección explícita de geometría y confirmación externa
`morfologia_verificada=True`.

### Fragmento aproximadamente esférico (solo bajo verificación)

Para `clase_n4="FRAGMENTO"`, `hipotesis_geometrica="ESFERA"`, área
**de máscara** `A` en µm² y geometría aproximadamente esférica verificada por
un protocolo externo, el radio proyectado equivalente es

\[
r = \sqrt{\frac{A}{\pi}} \quad (\mu\mathrm{m});
\qquad V = \frac{4}{3}\pi r^3 \quad (\mu\mathrm{m}^3).
\]

Este volumen se refiere a una **esfera equivalente hipotética**, no al
volumen observado. Un fragmento irregular puede tener el mismo área
proyectada y un espesor completamente diferente. Ejemplo:
`A=100π µm²` implica `r=10 µm` y
`V≈4.18879×10⁻⁹ cm³` únicamente bajo esta hipótesis.

### Fibra de sección aproximadamente circular

Para `clase_n4="FIBRA"`, `hipotesis_geometrica="CILINDRO"` y
validación externa de diámetro uniforme/circular, se requieren dos medidas
adicionales **sobre la partícula**, en píxeles calibrados:
`longitud_eje_px` (longitud de eje/centro de la fibra) y
`diametro_transversal_px` (anchura perpendicular al eje). No se toman
automáticamente de la caja delimitadora.

\[
L_{\mu m}=L_{px}\,s, \quad D_{\mu m}=D_{px}\,s,\qquad
V=\pi\left(\frac{D_{\mu m}}{2}\right)^2L_{\mu m}.
\]

Aquí `s` es la calibración en µm/píxel. Debe verificarse
`0 < D < L`, y que el diámetro visible pueda representar espesor físico.
Ejemplo: `s=0.5`, `L=100 px`, `D=10 px` implica
`L=50 µm`, `D=5 µm`, `V≈9.81748×10⁻¹⁰ cm³` bajo la hipótesis cilíndrica.

La conversión de unidades en ambos modelos es
`1 µm³ = 10⁻¹² cm³`. No se aplica ninguna densidad, concentración,
corrección por huecos o identificación química.

### Contrato de integración

```python
from apps.api.services.mediciones_geometricas import estimar_volumen_particula

# Comportamiento por defecto: indisponible / None.
resultado = estimar_volumen_particula(particula)

# Solo con morfología esférica confirmada por un analista independiente:
resultado = estimar_volumen_particula(
    particula, hipotesis_geometrica="ESFERA", morfologia_verificada=True
)

# Solo con medidas de eje y diámetro transversal verificadas:
resultado = estimar_volumen_particula(
    fibra, hipotesis_geometrica="CILINDRO", morfologia_verificada=True,
    longitud_eje_px=100, diametro_transversal_px=10,
)
```

El resultado, cuando existe, contiene `estado="ESTIMADO"`,
`modelo_geometrico`, `formula`, `volumen_cm3`, `volumen_um3`,
`escala_um_por_pixel`, `fuente_area="MASCARA"`, `supuestos`,
`limitacion` y las dimensiones correspondientes. Este contrato permite un
futuro formato científico explícito que distinga **estimado** de **medido**,
con comprobación humana de hipótesis y trazabilidad. Un CSV de laboratorio
que pida un volumen real debe conservar la celda vacía hasta que se disponga
de datos físicos suficientes.

## 3. Alcance y referencias

Esta implementación no reconstruye topografía 3D, no usa enfoque múltiple,
estereoscopía, microscopía confocal ni medición física del espesor. Tampoco
recalcula ni reescribe partículas históricas. La máscara almacenada permite
trazar área de segmentación, pero no sustituye una medición de profundidad.

Trabajos que explican las diferencias entre proyección 2D y volumen 3D, y el
carácter hipotético de los modelos geométricos:

- *A practical primer for image-based particle measurements in microplastic
  research*, Microplastics and Nanoplastics (2023):
  https://doi.org/10.1186/s43591-023-00064-4
- *Microplastics' Shape and Morphology Analysis in the Presence of Natural
  Organic Matter Using Flow Imaging Microscopy*, Molecules (2023):
  https://pmc.ncbi.nlm.nih.gov/articles/PMC10574296/
- *Adding Depth to Microplastics*, Environmental Science & Technology (2023):
  https://doi.org/10.1021/acs.est.3c03620
