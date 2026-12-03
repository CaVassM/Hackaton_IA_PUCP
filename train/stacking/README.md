# train/stacking/

Experimento sobre `paso4_00utc` **sin reentrenar sus modelos finales**: combinar los mismos miembros con
pesos distintos por hora UTC y por variable, y añadir como miembros el promedio de las predicciones en
t−1 y t+1 dentro de la misma corrida del WRF (nunca a través de las 00 UTC).

**Resultado: no mejora.** +0.0011 fuera de muestra en los folds A y B, pero **0.52590** en el público de
Kaggle frente a 0.52636 de `paso4_00utc`. Queda documentado para no repetirlo y porque los scripts
sirven para medir cualquier cambio futuro del ensamble.

| Envío | Público | Pesos |
|---|---|---|
| `sub_e34s_r7_paso4_00utc.csv` | **0.52636** | `models/paso4_00utc/ensemble.json` |
| `sub_stack_top8_nb.csv` | 0.52590 | [`weights/stack_top8_nb.json`](weights/stack_top8_nb.json) |

## Scripts

| Script | Qué hace | GPU | Tiempo (RTX 5060 Laptop) |
|---|---|---|---|
| `oof_linear.py` | Ajusta ridge, ridge por hora y análogos con el train de un fold y predice su validación | No | ~10–15 min por fold |
| `oof_net.py` | Reentrena una receta de `paso4` (su `.json` exacto) con el train de un fold y guarda su predicción de validación | Sí | ~4–5 min por receta y fold |
| `queue.sh` | Cola de `oof_net.py`: una receta a la vez, alternando folds, con pausa si la GPU pasa de 83 °C | Sí | — |
| `oof_allhours.py` | Con los modelos de fold, predice **todas** las horas de los días de validación (para los vecinos t±1) | Sí | ~1 min por fold |
| `smooth_eval.py` | Diagnóstico: ganancia de suavizar en el tiempo dentro de la corrida | No | segundos |
| `stack.py` | Ajusta pesos por grupo de horas y variable, los mide dejando un fold fuera y los exporta | No | ~1–3 min |
| `submit_stacked.py` | Genera el CSV de Kaggle con los modelos de `paso4_00utc` y un archivo de pesos | Sí (o CPU) | ~2–3 min |

Las predicciones intermedias van a `oof/` y los logs a `logs/` (no se suben: pesan ~0.5 GB y se regeneran).

## Reproducir el CSV enviado (solo inferencia)

Desde la raíz del repo, con la data en `data/` y la memoria de análogos generada (ver `models/README.md`):

```bash
python -m tautlite.analogs --export-dir models/paso4_00utc       # con PYTHONPATH=train, una vez
python -u train/stacking/submit_stacked.py --weights train/stacking/weights/stack_top8_nb.json \
    --out submissions/sub_stack_top8_nb.csv
```

Comprobación del generador: con los pesos originales de `paso4` (mismo formato, iguales para las 4
variables) reproduce `sub_e34s_r7_paso4_00utc.csv` con diferencias ≤ 3e-5.

## Reproducir el experimento completo

```bash
# 1. Miembros lineales fuera de muestra (CPU)
for f in A B; do python -u train/stacking/oof_linear.py --fold $f; done

# 2. Redes fuera de muestra: las 8 recetas con más peso en paso4 (~70 % del peso de las redes), ~1 h 15 min
bash train/stacking/queue.sh "B A" f21_l2trh_g f21_sat64_g f21_sat80_g f21_comb_g sat64_g l2trh_g e35_g e9trh_g

# 3. Predicción de todas las horas (para los vecinos t±1)
TOP="f21_l2trh_g f21_sat64_g f21_sat80_g f21_comb_g sat64_g l2trh_g e35_g e9trh_g"
for f in A B; do python -u train/stacking/oof_allhours.py --fold $f --recipes $TOP; done

# 4. Pesos y export
python train/stacking/stack.py --folds A B --only $TOP --neighbors --grouping 8horas --alpha 0.5 \
    --export train/stacking/weights/stack_top8_nb.json
```

`--alpha 0.5` acerca los pesos ajustados a mitad de camino hacia los de `paso4`: las redes de fold tienen
una sola semilla (el modelo final usa 3), así que sin ese freno el ajuste sobrevalora al ridge.

## Lo que se midió

Ganancia fuera de muestra (ajustar en un fold, medir en el otro) frente a `paso4` con las mismas redes de fold:

| Redes de fold | Pesos por hora y variable | + vecinos t±1 |
|---|---|---|
| 4 recetas (47 % del peso) | +0.0017 | +0.0025 |
| 8 recetas (70 % del peso) | — | +0.0011 (A +0.0005, B +0.0018) |

La ganancia baja a medida que el ensamble de redes se completa: el ensamble ya promedia y suaviza. Con
las 19 recetas y 3 semillas de `paso4` queda en el orden del ruido, y el público lo confirmó.

## Notas de entorno

- En GPU RTX serie 50 (Blackwell) hace falta PyTorch con CUDA 12.8 o superior; el `cu121` del
  `requirements.txt` no las soporta:
  `pip install torch --index-url https://download.pytorch.org/whl/cu128`
- `stack.py` necesita `scipy`.
- Con dos entrenamientos en paralelo una laptop llega a ~82 °C; `queue.sh` corre uno a la vez.
