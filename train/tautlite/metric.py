"""Métrica oficial de la competencia."""
import numpy as np

VARS = ["RH", "T", "U", "V"]

# Denominadores oficiales (RMSE climatológicos de la competencia). Son constantes del
# reto: NO se recalculan con nuestros datos. También definen el target z = (Y - G) / C.
C = np.array([25.360, 2.0652, 2.6776, 2.0876])

# Kaggle solo evalúa estas horas UTC (hour % 3 == 0).
EVALUATED_HOURS = (0, 3, 6, 9, 12, 15, 18, 21)


def is_evaluated(times):
    """Máscara booleana: qué timestamps 'YYYYMMDDHH' entran a la métrica."""
    hours = np.array([int(str(t)[8:10]) for t in times])
    return np.isin(hours, EVALUATED_HOURS)


def rmse_per_variable(pred, true):
    """
    pred, true: (N, 70, 35, 4) en unidades físicas.

    Es la raíz de UN promedio global (todas las horas y píxeles juntos). Promediar
    raíces por hora daría un número distinto y menor.
    """
    assert pred.shape == true.shape and pred.shape[-1] == 4, (pred.shape, true.shape)
    error = np.asarray(pred, dtype=np.float64) - np.asarray(true, dtype=np.float64)
    return np.sqrt(np.mean(error**2, axis=tuple(range(error.ndim - 1))))


def official_score(pred, true):
    """Devuelve (score, rmse por variable). 0 = climatología, 1 = perfecto."""
    rmse = rmse_per_variable(pred, true)
    return float(1.0 - np.mean(rmse / C)), rmse


def fold_climatology(Y, times, train_idx):
    """
    (24, 70, 35, 4): promedio de Y por hora UTC y píxel, SOLO con el train del fold.
    Se usa como línea base informativa.
    """
    train_idx = np.asarray(train_idx)
    hours = np.array([int(str(t)[8:10]) for t in times])
    return np.stack([Y[train_idx[hours[train_idx] == h]].mean(axis=0, dtype=np.float64)
                     for h in range(24)])


def score_vs_climatology(pred, true, climatology_pred):
    """
    DATO INFORMATIVO, no sirve para elegir modelos (para eso está official_score).

    1 - promedio por variable de RMSE_modelo / RMSE_climatología_del_fold. C corresponde
    al periodo del test, así que en junio la climatología no puntúa 0; esto muestra
    cuánto se gana respecto a ella en el mismo periodo.
    """
    ratio = rmse_per_variable(pred, true) / rmse_per_variable(climatology_pred, true)
    return float(1.0 - ratio.mean())
