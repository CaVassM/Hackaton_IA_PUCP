"""
Ridge por píxel y por variable: el segundo miembro del ensamble final.

Entrada de cada píxel: RH, T, U, V crudos de los 16 nodos GFS más cercanos en t-1, t y t+1, más
sen/cos de la hora local y las horas desde las 00 UTC (195 predictores). Objetivo: Y - G, con G el
GFS de la hora t interpolado. Un λ por variable, elegido dentro del train (se ajusta sin las 2
últimas semanas y se mide en ellas). La normalización es por columna, así que la matriz de cada
píxel es un recorte de una sola matriz global: se calcula una vez.

    python -u -m tautlite.ridge --export-dir models/final      # ajusta con todo train.npz
"""
import argparse
import os
from pathlib import Path

import numpy as np

from . import data as D
from . import metric as M

LAMBDAS = [3.0, 10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0, 30000.0]
N_NODES, INTERNAL_DAYS, GFS_NODES = 16, 15, 17 * 13


def nearest_nodes(static):
    """(70, 35, 16): índices planos (fila 0 = norte) de los nodos GFS más cercanos a cada píxel."""
    gfs_lat, gfs_lon = np.meshgrid(static["gfs_lats"], static["gfs_lons"], indexing="ij")
    nodes = np.zeros((70, 35, N_NODES), dtype=np.int16)
    for i, lat in enumerate(static["wrf_lats"]):
        for j, lon in enumerate(static["wrf_lons"]):
            distance = (gfs_lat - lat) ** 2 + ((gfs_lon - lon) * np.cos(np.radians(lat))) ** 2
            nodes[i, j] = sorted(np.argsort(distance.ravel(), kind="stable")[:N_NODES])
    return nodes


def pixel_groups(nodes):
    """[(columnas de la matriz global, filas, columnas)] de los píxeles que comparten nodos."""
    groups = {}
    for i in range(70):
        for j in range(35):
            groups.setdefault(tuple(int(n) for n in nodes[i, j]), []).append((i, j))
    result = []
    for key, pixels in groups.items():
        frame, node, variable = np.meshgrid(np.arange(3), np.array(key), np.arange(4), indexing="ij")
        columns = np.concatenate([((frame * GFS_NODES + node) * 4 + variable).ravel(), 3 * GFS_NODES * 4 + np.arange(3)])
        result.append((columns, *np.array(pixels).T))
    return result


def features(X, window_idx, times, rows):
    """(len(rows), 3·221·4 + 3): columnas (frame t-1..t+1, nodo, variable), y al final sen, cos y lead."""
    flat = X.reshape(len(X), GFS_NODES, 4)
    values = flat[window_idx[rows][:, 1:4]].reshape(len(rows), -1)
    utc = np.array([int(str(t)[8:10]) for t in np.asarray(times)[rows]])
    angle = 2 * np.pi * ((utc - 5) % 24) / 24
    return np.concatenate([values, np.stack([np.sin(angle), np.cos(angle), utc / 23], axis=1)], axis=1).astype(np.float64)


def interpolated(X, interp_matrix):
    """G: (N, 70, 35, 4), el GFS de cada hora interpolado a la grilla fina."""
    return D.interpolate_gfs(X, interp_matrix)[:, :4][:, :, D.CROP_ROWS, D.CROP_COLS].transpose(0, 2, 3, 1).astype(np.float64)


def fit(X, Y, times, static):
    """Ajusta con todas las horas recibidas (en el modelo final, todo train.npz). Devuelve los pesos."""
    X, Y = np.asarray(X, dtype=np.float64), np.asarray(Y, dtype=np.float64)
    times = np.asarray(times).astype(str)
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    window_idx, _ = D.build_windows(times)
    nodes = nearest_nodes(static)
    groups = pixel_groups(nodes)
    residual = (Y - interpolated(X, W)).reshape(len(X), -1)                      # (N, 70·35·4)
    flat_index = lambda i, j: (i * 35 + j) * 4

    # 1) λ por variable, con un corte temporal dentro de las horas de ajuste
    days = D.parse_times(times).astype("datetime64[D]")
    cut = days.max() - np.timedelta64(INTERNAL_DAYS, "D")
    inner_fit, inner_val = np.where(days < cut)[0], np.where((days > cut) & M.is_evaluated(times))[0]
    A = features(X, window_idx, times, inner_fit)
    mean, std = A.mean(axis=0), A.std(axis=0)
    std[std == 0] = 1.0
    A, B = (A - mean) / std, (features(X, window_idx, times, inner_val) - mean) / std
    center = residual[inner_fit].mean(axis=0)
    gram, cross = A.T @ A, A.T @ (residual[inner_fit] - center)
    truth = residual[inner_val]
    error = np.zeros((len(LAMBDAS), 4))
    for columns, rows_i, cols_i in groups:
        target = (flat_index(rows_i, cols_i)[:, None] + np.arange(4)).ravel()
        local_gram, local_cross = gram[np.ix_(columns, columns)], cross[np.ix_(columns, target)]
        local_val = B[:, columns]
        for k, lam in enumerate(LAMBDAS):
            weights = np.linalg.solve(local_gram + lam * np.eye(len(columns)), local_cross)
            prediction = (local_val @ weights + center[target]).reshape(len(B), len(rows_i), 4)
            error[k] += ((prediction - truth[:, target].reshape(prediction.shape)) ** 2).sum(axis=(0, 1))
    chosen = [LAMBDAS[k] for k in error.argmin(axis=0)]

    # 2) ajuste final con todas las horas
    A = features(X, window_idx, times, np.arange(len(X)))
    mean, std = A.mean(axis=0), A.std(axis=0)
    std[std == 0] = 1.0
    A = (A - mean) / std
    center = residual.mean(axis=0)
    gram, cross = A.T @ A, A.T @ (residual - center)
    n_features = len(groups[0][0])
    weights = np.zeros((70, 35, n_features, 4), dtype=np.float32)
    for columns, rows_i, cols_i in groups:
        local_gram = gram[np.ix_(columns, columns)]
        for v in range(4):
            target = flat_index(rows_i, cols_i) + v
            solution = np.linalg.solve(local_gram + chosen[v] * np.eye(len(columns)), cross[np.ix_(columns, target)])
            weights[rows_i, cols_i, :, v] = solution.T
    return {"nodes": nodes, "weights": weights, "center": center.reshape(70, 35, 4).astype(np.float32),
            "mean": mean, "std": std, "lambdas": np.array(chosen)}


def predict(model, X, times, interp_matrix, rows=None):
    """(len(rows), 70, 35, 4) float32 en unidades físicas (RH sin recortar). Solo usa el GFS."""
    X = np.asarray(X, dtype=np.float64)
    times = np.asarray(times).astype(str)
    rows = np.arange(len(X)) if rows is None else np.asarray(rows)
    window_idx, _ = D.build_windows(times)
    matrix = (features(X, window_idx, times, rows) - model["mean"]) / model["std"]
    result = interpolated(X, interp_matrix)[rows]
    for columns, rows_i, cols_i in pixel_groups(model["nodes"]):
        local = matrix[:, columns]
        for v in range(4):
            weights = model["weights"][rows_i, cols_i, :, v].astype(np.float64).T          # (195, píxeles)
            result[:, rows_i, cols_i, v] += local @ weights + model["center"][rows_i, cols_i, v]
    return result.astype(np.float32)


def save(model, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **model)


def load(path):
    with np.load(path) as saved:
        return {key: saved[key] for key in ("nodes", "weights", "center", "mean", "std", "lambdas")}


def main():
    parser = argparse.ArgumentParser(description="Ajusta el ridge con todo train.npz")
    parser.add_argument("--export-dir", required=True)
    args = parser.parse_args()
    static, train = D.load_static(), D.load_split("train")
    model = fit(train["X"], train["Y"], train["times"], static)
    path = Path(args.export_dir) / "ridge.npz"
    save(model, path)
    print(f"ridge: {len(train['X'])} h, λ por variable {model['lambdas'].tolist()}, {path.stat().st_size / 1e6:.1f} MB "
          f"-> {path} (hilos: {os.environ.get('OMP_NUM_THREADS', 'por defecto')})")


if __name__ == "__main__":
    main()
