# Reporte del producto · ChecaYA

**Integrantes:** Carlos Camilo Vásquez Morales · Kevin Eduardo Pinto Acevedo · Gianella Asencios Mendoza · Andy Sebastian Halanoca Flores
**Producto:** app web instalable en el celular. Se ejecuta en local y se comparte con un túnel: ver [README](README.md).
**Video pitch:** https://www.youtube.com/watch?v=QAAh_fnoK1Y

---

## 1. ¿Qué modelo o arquitectura usaron?

Un ensamble de 21 U-Net 2D ligeras (7 recetas × 3 semillas) más un ridge por píxel. Cada red recibe el GFS interpolado de t−2 a t+2 y canales del relieve (DEM, desnivel a 9 y 27 km, pendiente, orientación, profundidad de valle, lat/lon) y predice la corrección (WRF − GFS) normalizada. Algunas recetas usan una rama gruesa con el GFS completo, modulación por hora y una base corregida por altura. Pérdida: MSE sobre las 4 variables divididas por los RMSE climatológicos de la métrica. Validamos con cortes temporales (A: 2.ª quincena de junio; B: 1.ª de junio; C: 2.ª de mayo), con un día de embargo, nunca al azar.

| | |
|---|---|
| Arquitectura | 21 U-Net ligeras + ridge por píxel (`models/e41_e40`, el que usa el producto) |
| Parámetros / tamaño de los pesos | 14,022,036 parámetros · 65 MB |
| Score en el leaderboard público | 0.51286. La otra submission final, y nuestra mejor, es `paso4_semillas` (75 redes): 0.52692 |
| Score en la validación local | 0.5185 en el corte C, usado como confirmación |
| Tiempo de inferencia (24 horas de pronóstico) y hardware | unos 2 s en CPU (laptop con Ryzen 9 7940HX), sin GPU; aparte, la descarga del GFS |

## 2. ¿Para quién es y qué problema le resuelve?

Para el **Jefe de Fundo** y el **Supervisor de Riego** de un fundo de arándano de 400 ha en el Callejón de Huaylas (2,200–2,800 m). Entrevistamos a un supervisor de campo: según su testimonio, la lluvia parte la baya (al menos 2 % de la fruta por campaña) y la neblina frena la absorción del fertilizante (se aprovecha cerca de la mitad). Las aplicaciones se hacen de 3:00 a 9:00 y la decisión se toma la tarde anterior; hoy se guían por sus estaciones, que muestran lo que ya pasó, y por históricos.

## 3. ¿Cuál es la propuesta de valor del producto?

Decidir hoy en la tarde, estación por estación, si la aplicación de la madrugada va, se ajusta o se reprograma, y avisar a Sanidad, Riego y RR. HH. con un día de anticipación en un mensaje ya redactado.

## 4. ¿Por qué tu producto es diferente a algo usual?

- **3 km en lugar de 27 km:** separa fondo de valle y laderas que el GFS promedia. En temperatura, el error en las estaciones del fundo baja de 8.0 °C (GFS) a 3.2 °C con el modelo, y a 1.4 °C con la corrección por estación y hora.
- **Habla el idioma del fundo:** sus umbrales (5 h de humedad alta, lluvia > 10 mm), su ventana de 3 a 9 a. m., su DPV con las líneas de su tablero y sus roles.
- **Dice cuánto confiar:** muestra el acuerdo entre las 21 redes y la comparación con las propias estaciones, también cuando el resultado no es bueno.
- **Pensado para el lote:** lectura a pleno sol, último pronóstico disponible sin señal y resumen listo para WhatsApp.

## 5. ¿Cómo usa el producto la salida de tu modelo?

GFS de Open-Meteo (grilla 17 × 13, las 24 horas del día objetivo más 2 de margen a cada lado) → nuestro ensamble, con los mismos pesos de Kaggle → mapas 70 × 35 de humedad, temperatura y viento. Con ellos: (1) se toma la celda de cada estación y se calculan la racha de humedad, el DPV, el viento y la temperatura en la ventana; (2) el mapa de humedad se convierte en un mapa de riesgo y se unen las celdas vecinas en zonas (`scipy.ndimage.label`) con área y altitud; (3) la dispersión entre redes da la confianza.

**La lluvia no sale de nuestro modelo:** es la del GFS en el punto de cada estación, porque la data de entrenamiento no incluye precipitación. Con el historial de las estaciones se calcula además una corrección de temperatura y humedad por estación y hora.

La versión pública muestra estaciones ficticias; las reales solo se ven con clave.

## 6. Limitaciones y próximos pasos

**Lo que medimos en el fundo**

- **Humedad:** En 12 meses (dic 2025 – nov 2026, 6 estaciones, evaluando cada mes sin usarlo en el ajuste), nuestro modelo con una corrección por estación y hora avisó el 80 % de los 641 estación-días con humedad alta y 1 de cada 5 avisos fue falso; el GFS con la misma corrección avisó el 70 % (23 % de avisos falsos) y el modelo sin corregir, solo el 18 %.
- **Temperatura:** El error (RMSE) es de 1.4 °C con el modelo corregido por hora, contra 1.5 °C del GFS con la misma corrección, 3.2 °C del modelo sin corregir y 8.0 °C del GFS sin corregir.
- **Qué aporta el modelo:** Con la misma corrección por hora aplicada al pronóstico global sin nuestro modelo, el error de temperatura es 1.48 °C y la alerta de neblina rinde menos (Peirce 0.54 frente a 0.65): el modelo aporta por encima de la calibración.

**Limitaciones**

- **Lluvia, la principal:** el pronóstico global detecta el 89 % de los días con ≥ 10 mm, pero 9 de cada 10 avisos son falsos.
- **Alcance de la medición:** Evaluamos un solo año con Historical Forecast de Open-Meteo, que tiene poca anticipación (pocas horas), así que el resultado es optimista frente a una alerta emitida la tarde anterior.
- **Elección de la corrección:** la corrección por hora se eligió mirando ese mismo año; falta validarla en 2021–2025.
- **Neblina en temporada de lluvias:** el pronóstico global, incluso sin corregir, iguala al modelo (Peirce 0.72 frente a 0.69).
- **Temporada:** el modelo se entrenó con febrero–junio de 2024; la temporada de lluvias (diciembre–marzo) casi no está en el entrenamiento.
- **Umbrales:** salen de un solo testimonio. El rojo de humedad (> 90 %) es propuesta nuestra. El viento aún no tiene umbral.
- **Resolución:** dos estaciones comparten celda; 3 km no distingue lotes vecinos.
- **Operación:** corre en una computadora del equipo, que debe estar encendida y con internet.

**Próximos pasos:** validar la corrección por hora en 2021–2025; validar al plazo real de un día; piloto de dos semanas anotando aciertos y falsas alarmas; envío automático del resumen en la tarde; entrevistar al Supervisor de Riego y fijar el umbral de viento.
