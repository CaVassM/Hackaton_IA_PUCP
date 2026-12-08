# models/

Pesos de las dos submissions finales y de una anterior. Son solo pesos (`state_dict`), sin estado del optimizador. Ningún archivo
supera 100 MB.

| Carpeta | Submission de Kaggle | Score público | Redes | Parámetros | Tamaño |
|---|---|---|---|---|---|
| [`paso4_semillas/`](paso4_semillas/) (final) | `sub_e34s_r7_paso4_semillas.csv` | **0.52692** | 75 | 116,972,940 | 541 MB (+ 59 MB que se regeneran) |
| [`e41_e40/`](e41_e40/) (final, la usa la app) | `sub_e34s_E41-E40.csv` | 0.51286 | 21 | 14,022,036 | 65 MB |
| [`paso4_00utc/`](paso4_00utc/) (anterior) | `sub_e34s_r7_paso4_00utc.csv` | 0.52636 | 57 | 81,095,556 | 396 MB (+ 59 MB que se regeneran) |

## Generar la submission desde los pesos

Con la data oficial en `data/` y desde la raíz del repositorio:

```bash
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu121
export PYTHONPATH=train                    # PowerShell: $env:PYTHONPATH = "train"

# Solo paso4_semillas, una vez: reconstruye la memoria de análogos desde data/train.npz
python -m tautlite.analogs --export-dir models/paso4_semillas

python -m tautlite.submit --models models/paso4_semillas --out submission.csv
python -m tautlite.submit --models models/e41_e40 --out submission_e41_e40.csv
```

Comprobado con `train/submission_notebook.ipynb` en una RTX 4070 Laptop: los CSV de las dos finales salen
idénticos a los enviados a Kaggle (inferencia: 21 s y 5 s).
También corre en CPU, más lento.

`analogs.npz` no está en el repositorio porque contiene las diferencias WRF − GFS de las horas de
entrenamiento, es decir, data de la competencia. El comando de arriba la reconstruye igual.

## Qué hay en cada modelo

**`paso4_semillas`**: un ensamble con pesos distintos según la hora UTC, porque el WRF de la data se
reinicia cada día a las 00 UTC desde el GFS.

- **00 UTC:** sobre todo un ridge por píxel ajustado para cada hora (`ridge_hora.npz`, peso 0.77).
- **03 a 21 UTC:** redes U-Net ligeras (peso total ≈ 0.81), ridge por píxel (0.18) y análogos (0.01).
- Parte de las redes recibe además el GFS de las 00 UTC del mismo día y su media desde las 00 hasta la
  hora predicha.
- Solo predice las horas UTC múltiplo de 3 (las que se evalúan). Necesita el GFS de t−2 a t+2 y el de las
  00 UTC del día.
- Es `paso4_00utc` más 18 redes: las semillas 3, 4 y 5 de las 6 recetas de más peso de las 03 a las
  21 UTC. Salvo `ensemble.json`, el resto de archivos es idéntico.

**`e41_e40`**: promedio ponderado de 7 grupos de U-Net ligeras (3 semillas cada uno, peso total 0.83) y
ridge por píxel (0.17). Los mismos pesos a todas las horas. Predice cualquier hora; necesita el GFS de
t−2 a t+2.

Los pesos exactos de cada componente están en el `ensemble.json` de cada carpeta, y la configuración de
cada red en su `.json`. El código está en [`train/tautlite/`](../train/tautlite/).
