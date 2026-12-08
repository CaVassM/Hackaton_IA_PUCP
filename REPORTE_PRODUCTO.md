# Reporte del producto · Agroclima Huaylas

**Integrantes:** [INTEGRANTES]
**Producto:** app web instalable en el celular. Se ejecuta en local y se comparte con un túnel: ver [README](README.md).
**Video pitch:** [LINK VIDEO]

---

## 1. ¿Qué modelo o arquitectura usaron?

Un ensamble de 21 U-Net 2D ligeras (7 recetas × 3 semillas) más un ridge por píxel. Cada red recibe el GFS interpolado de t−2 a t+2 y canales del relieve (DEM, desnivel a 9 y 27 km, pendiente, orientación, profundidad de valle, lat/lon) y predice la corrección (WRF − GFS) normalizada. Algunas recetas usan una rama gruesa con el GFS completo, modulación por hora y una base corregida por altura. Pérdida: MSE sobre las 4 variables divididas por los RMSE climatológicos de la métrica. Validamos con cortes temporales (A: 2.ª quincena de junio; B: 1.ª de junio; C: 2.ª de mayo), con un día de embargo, nunca al azar.

| | |
|---|---|
| Arquitectura | 21 U-Net ligeras + ridge por píxel (`models/e41_e40`, el que usa el producto) |
| Parámetros / tamaño de los pesos | 14,022,036 parámetros · 65 MB |
| Score en el leaderboard público | 0.51286 (nuestra mejor submission, `paso4_00utc`: 0.52636) |
| Score en la validación local | 0.5185 en el corte C, usado como confirmación |
| Tiempo de inferencia (24 horas de pronóstico) y hardware | unos 2 s en CPU (laptop con Ryzen 9 7940HX), sin GPU; aparte, la descarga del GFS |

## 2. ¿Para quién es y qué problema le resuelve?

Para el **Jefe de Fundo** y el **Supervisor de Riego** de un fundo de arándano de 400 ha en el Callejón de Huaylas (2,200–2,800 m). Entrevistamos a un supervisor de campo: según su testimonio, la lluvia parte la baya (al menos 2 % de la fruta por campaña) y la neblina frena la absorción del fertilizante (se aprovecha cerca de la mitad). Las aplicaciones se hacen de 3:00 a 9:00 y la decisión se toma la tarde anterior; hoy se guían por sus estaciones, que muestran lo que ya pasó, y por históricos.

## 3. ¿Cuál es la propuesta de valor del producto?

Decidir hoy en la tarde, estación por estación, si la aplicación de la madrugada va, se ajusta o se reprograma, y avisar a Sanidad, Riego y RR. HH. con un día de anticipación en un mensaje ya redactado.

## 4. ¿Por qué tu producto es diferente a algo usual?

- **3 km en lugar de 27 km:** separa fondo de valle y laderas que el GFS promedia. En temperatura, el error en las estaciones del fundo baja de 7.6 a 2.5 °C.
- **Habla el idioma del fundo:** sus umbrales (5 h de humedad alta, lluvia > 10 mm), su ventana de 3 a 9 a. m., su DPV con las líneas de su tablero y sus roles.
- **Dice cuánto confiar:** muestra el acuerdo entre las 21 redes y la comparación con las propias estaciones, también cuando el resultado no es bueno.
- **Pensado para el lote:** lectura a pleno sol, último pronóstico disponible sin señal y resumen listo para WhatsApp.

## 5. ¿Cómo usa el producto la salida de tu modelo?

GFS de Open-Meteo (grilla 17 × 13, las 24 horas del día objetivo más 2 de margen a cada lado) → nuestro ensamble, con los mismos pesos de Kaggle → mapas 70 × 35 de humedad, temperatura y viento. Con ellos: (1) se toma la celda de cada estación y se calculan la racha de humedad, el DPV, el viento y la temperatura en la ventana; (2) el mapa de humedad se convierte en un mapa de riesgo y se unen las celdas vecinas en zonas (`scipy.ndimage.label`) con área y altitud; (3) la dispersión entre redes da la confianza.

**La lluvia no sale de nuestro modelo:** es la del GFS en el punto de cada estación, porque la data de entrenamiento no incluye precipitación. Con el historial de las estaciones se calcula además una corrección de temperatura y humedad por estación y hora.

La versión pública muestra estaciones ficticias; las reales solo se ven con clave.

## 6. Limitaciones y próximos pasos

**Cómo medimos en el fundo.** 14 días (20 nov – 3 dic 2026), 6 estaciones, 1,642 horas, error medio absoluto, contra el GFS interpolado a la misma celda (sin corrección por altura). Usamos el archivo de pronósticos de Open-Meteo, que tiene poca anticipación: al plazo real de la alerta el error probablemente sea mayor.

- **Temperatura: el modelo mejora al GFS** (2.5 contra 7.6 °C). Buena parte del error del GFS es un sesgo frío.
- **Humedad: no podemos afirmar que mejore.** Sin corrección, el modelo tuvo más error que el GFS (14.2 contra 10.0 puntos) y subestimó la humedad: no detectó ninguno de los 47 estación-días con alerta medida. Es la limitación más importante, porque la humedad decide el semáforo. [RESULTADO MOS HR]
- **Lluvia:** es el GFS crudo y no la hemos validado contra las estaciones.
- **Temporada:** el modelo se entrenó con febrero–junio de 2024; la temporada de lluvias (diciembre–marzo) casi no está en el entrenamiento.
- **Umbrales:** salen de un solo testimonio. El rojo de humedad (> 90 %) es propuesta nuestra. El viento aún no tiene umbral.
- **Resolución:** dos estaciones comparten celda; 3 km no distingue lotes vecinos.
- **Operación:** corre en una computadora del equipo, que debe estar encendida y con internet.

**Próximos pasos:** calibración por estación y temporada con más años de datos; validar al plazo real de un día; piloto de dos semanas anotando aciertos y falsas alarmas; envío automático del resumen en la tarde; entrevistar al Supervisor de Riego y fijar el umbral de viento.
