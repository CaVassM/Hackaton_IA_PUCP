# ChecaYA · el supervisor de campo que decide contigo la aplicación de la madrugada

**Hackathon IA PUCP 2026** (DSC PUCP × Grupo IA-PUCP)

> «Yo debería saberlo hoy en la tarde si mañana va a amanecer lloviendo.» — supervisor de campo entrevistado

**Video pitch:** https://www.youtube.com/watch?v=QAAh_fnoK1Y
**Integrantes:** Carlos Camilo Vásquez Morales · Kevin Eduardo Pinto Acevedo · Gianella Asencios Mendoza · Andy Sebastian Halanoca Flores
**Reporte del producto:** [REPORTE_PRODUCTO.md](REPORTE_PRODUCTO.md)
**App en línea (demostración):** https://checaya-nine.vercel.app — entrar con «Entrar en modo demostración»

## Qué hace y para quién

Es una app móvil para el **Jefe de Fundo** y el **Supervisor de Riego** de un fundo de arándano en el Callejón de Huaylas (Caraz y Yungay). En la tarde responde, estación por estación, si la aplicación de la madrugada siguiente **va, se ajusta o se reprograma**.

1. Baja el GFS más reciente (Open-Meteo, ~27 km).
2. Lo pasa por **nuestro modelo** (`models/e41_e40/`, los mismos pesos de una de nuestras submissions de Kaggle) y obtiene humedad, temperatura y viento en 70 × 35 celdas de 3 km.
3. Toma la celda de cada estación y aplica las reglas del campo: humedad > 75 % por 5 h seguidas, lluvia > 10 mm en el día, ventana de aplicación 3:00–9:00 (hasta 11:00 con lluvia).
4. Muestra un **semáforo por estación**, la barra hora por hora y las acciones según el perfil, y prepara el mensaje de **WhatsApp** para Sanidad, Riego o RR. HH.
5. Une las celdas de riesgo del mapa en **zonas** y dice cuánto coinciden las 21 redes del ensamble.

6. Un **asistente** (chat) hace el trabajo de supervisión: consulta estaciones, estima costos, propone órdenes y arma el reporte. **La decisión final es del profesional**: toda orden nace en borrador y solo sale por WhatsApp cuando el Jefe de Fundo la aprueba.

La **lluvia no la predice el modelo**: es la del GFS en el punto de cada estación.

| Pantalla | Para qué |
|---|---|
| Mañana | Semáforo por estación, zonas de riesgo y resumen para WhatsApp |
| Estación | Barra 3–11 a. m., humedad, lluvia, viento, DPV, temperatura y confianza |
| Ingreso | Rostro o huella (passkey del equipo), clave del fundo o modo demostración |
| Acción | Tareas según el perfil, mensaje listo para WhatsApp y «Guardar como orden por aprobar» |
| Mapa 3 km | Imagen satelital con las celdas del modelo: riesgo, humedad, temperatura, viento, lluvia (GFS) y DPV |
| Asistente | Chat: «¿se aplica mañana?», «¿cuánto cuesta reprogramar?», «avisa a Sanidad», «genera el reporte». Responde con tarjetas que llevan a cada pantalla |
| Órdenes | Borrador → aprobada → enviada por WhatsApp → confirmada → cerrada, con historial de quién y cuándo |
| Reporte | Hoja del día para imprimir o guardar en PDF: semáforo, costos, órdenes y firma del Jefe de Fundo |
| Aciertos | Lo medido en 12 meses y, con el historial de las estaciones, el error del modelo frente al GFS |
| Perfil | Rol, costos del fundo (supuestos editables), contactos de WhatsApp por área y sesión |

### Asistente

Funciona de dos formas, y la app no cambia entre una y otra:

- **Con Claude** (`claude-opus-5-5`): si la computadora que corre el servidor tiene la variable `ANTHROPIC_API_KEY` (o está en `../estaciones_privado/.env`) y el paquete `anthropic`. Claude solo llama a herramientas de la app (resumen, estación, costos, proponer orden, reporte): **las cifras salen siempre del modelo de pronóstico**, no del LLM.
- **Modo local**, sin clave ni internet adicional: entiende las mismas peticiones con reglas simples en español. Para forzarlo: `CHECAYA_IA=local`.

Los costos son estimaciones con supuestos que el fundo cambia en Perfil (jornal, aplicadores, hectáreas, insumo); la pérdida de ~50 % del insumo con humedad alta es testimonio de un supervisor, por validar.

## Instalar y ejecutar

Requiere Python 3.11 o superior e internet. No hace falta la data de Kaggle para la app.

**Windows:** doble clic en `iniciar.bat` (la primera vez instala todo). **Mac / Linux:** `sh iniciar.sh`. O a mano:

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-app.txt
python app/servidor.py                                   # http://localhost:8000
```

Sin la web, `python app/motor.py` imprime el semáforo de mañana.

### Versión en línea (Vercel)

https://checaya-nine.vercel.app sirve la misma app con estaciones de demostración y el **último pronóstico calculado con nuestro modelo** (la fecha y hora se ven en la barra superior). Vercel no corre PyTorch, así que ahí no se recalcula: el pronóstico del día lo calcula la app local. En esa versión las órdenes se guardan en el propio celular. Para publicar un pronóstico nuevo:

```bash
python app/servidor.py                      # recalcula el pronóstico con el GFS más reciente
python app/exportar_vercel.py               # arma ../despliegue_vercel (sin datos privados)
cd ../despliegue_vercel && vercel deploy --prod
```

### En el celular, con el túnel de Cloudflare

La inferencia corre en la computadora (CPU, sin GPU) y se comparte con un túnel. La computadora debe quedar encendida.

1. Instala `cloudflared` ([descargas](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/); en Windows: `winget install Cloudflare.cloudflared`).
2. Con el servidor corriendo, en otra terminal: `cloudflared tunnel --url http://localhost:8000`
3. Abre en el celular la dirección `https://….trycloudflare.com` que imprime → «Agregar a la pantalla de inicio».

En la misma red Wi-Fi también sirve `http://IP-DE-TU-PC:8000` (sin instalación como app).

## Estaciones y privacidad

La ubicación, los nombres y los datos de las estaciones del fundo **no están en este repositorio**.

| Modo | Estaciones | Cuándo |
|---|---|---|
| Demostración | 6 ficticias («Estación A–F», `app/estaciones_demo.json`) en otra zona del valle | Siempre que no se envíe la clave, también a través del túnel |
| Privado | Las del fundo | Solo con la clave `AGRO_TOKEN` |

Para el modo privado, crea **fuera del repositorio** la carpeta `../estaciones_privado/` con:

- `estaciones_privadas.json`: `{"estaciones": [{"id", "nombre", "lat", "lon", "alt_m", "fila", "col", "maps", "excel"}]}` (otra ruta: variable `AGRO_ESTACIONES`);
- `.env`: `AGRO_TOKEN=una-clave-larga`.

`python app/servidor.py --abrir` abre el navegador ya con la clave. No compartas ese enlace.

**Ingreso.** La app pide rostro o huella, clave o «Entrar en modo demostración» (un toque, estaciones ficticias). La primera vez se entra con la clave `AGRO_TOKEN` y la app ofrece activar el rostro o la huella del propio equipo (passkey WebAuthn: Face ID, Windows Hello o huella; funciona en `localhost` y en el túnel HTTPS). Las órdenes se guardan en `app/datos/` (no se sube al repositorio).

### Comparar con las estaciones (opcional)

```bash
python app/preparar_estaciones.py --carpeta "ruta/a/los/excel"
python app/validar_estaciones.py                  # pantalla «Aciertos»
python app/validar_estaciones.py --correccion     # además crea la corrección por estación y hora
```

La app aplica `app/datos/correccion.json` si existe. Si ya existe, solo se reemplaza con `--correccion --forzar`.

## El modelo

| Submissions finales | `e41_e40` (el de la app) | `paso4_semillas` |
|---|---|---|
| Arquitectura | 21 U-Net ligeras + ridge por píxel | 75 redes + ridge, ridge por hora y análogos |
| Parámetros · tamaño | 14,022,036 · 65 MB | 116,972,940 · 541 MB |
| Score público en Kaggle | 0.51286 | **0.52692** |

Entradas: GFS de t−2 a t+2 y relieve (DEM, pendiente, orientación, profundidad de valle). La app usa `e41_e40` porque predice cualquier hora y corre rápido en CPU. Detalle en [models/README.md](models/README.md); código en [train/tautlite/](train/tautlite/).

**Pesos:** todos están en [`models/`](models/); ningún archivo supera los 100 MB. Los del conjunto grande (más de 100 MB en total) están en [models/paso4_semillas](https://github.com/CaVassM/Hackaton_IA_PUCP/tree/main/models/paso4_semillas). Su memoria de análogos (`analogs.npz`) contiene datos de la competencia, así que no se publica: el notebook la regenera desde `train.npz`.

## Reproducir las submissions

[`train/submission_notebook.ipynb`](train/submission_notebook.ipynb), con la data oficial en `data/`:

```bash
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu121
kaggle competitions download -c hackathon-ia-pucp-2026 && unzip hackathon-ia-pucp-2026.zip -d data/
jupyter notebook train/submission_notebook.ipynb
```

- `MODO = "DESDE_PESOS"` (por defecto): carga los pesos de `models/` y genera `submission.csv` (`e41_e40`) y `submission_paso4_semillas.csv`. Se guarda con las salidas.
- `MODO = "ENTRENAR"`: reentrena desde cero con la data oficial las redes de las recetas guardadas.

## Estructura

```text
app/      servidor.py (Flask) · motor.py (GFS → modelo → semáforo) · reglas.py (umbrales) · privado.py
          estaciones_demo.json · preparar_estaciones.py · validar_estaciones.py · web/ (app móvil)
models/   pesos de las finales (e41_e40, paso4_semillas) y de una submission anterior (paso4_00utc)
train/    tautlite/ (modelo) · submission_notebook.ipynb · stacking/ (experimento descartado)
```

## Limitaciones principales

Lluvia tomada del GFS (con muchas falsas alarmas), corrección por estación validada en un solo año y modelo entrenado solo con febrero–junio de 2024. Ver la sección 6 del [reporte](REPORTE_PRODUCTO.md).

Datos: Carhuancho, C., Villanueva, E., Yarlequé, C., Principe, R. E., & Castromonte, M. (2025). *Generating high-resolution climate data in the Andes using artificial intelligence: A lightweight alternative to the WRF model.* Artificial Intelligence in Geosciences, 6, 100143. https://doi.org/10.1016/j.aiig.2025.100143
