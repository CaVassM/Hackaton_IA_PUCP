"""
Ridge por píxel, por variable y POR HORA UTC: ocho modelos independientes (00, 03, ..., 21), cada uno
ajustado solo con las horas de train de su hora. Predictores como en tautlite.ridge (16 nodos GFS, RH,
T, U, V en t-1, t, t+1, más sen/cos de la hora local y horas desde las 00; 195 por píxel). Objetivo Y - G.

λ por hora y por variable, elegido con 5 bloques contiguos de días DENTRO de las horas que se le pasan
a fit (con unas 100 muestras por hora, las 2 últimas semanas serían demasiado pocas).

Solo predice las 8 horas UTC que se evalúan.

    python -u -m tautlite.ridge_hora --export-dir models/final      # ajusta con todo train.npz
"""
import argparse
from pathlib import Path

import numpy as np

from . import data as D
from . import ridge as R

HOURS = tuple(range(0, 24, 3))
BLOCKS = 5
LAMBDAS = np.array(R.LAMBDAS)


def utc_of(times):
    return np.array([int(str(t)[8:10]) for t in times])


def _standardize(A, B):
    mean, std = A.mean(axis=0), A.std(axis=0)
    std[std == 0] = 1.0
    return (A - mean) / std, (B - mean) / std, mean, std


def _eigen(a, y):
    """Forma dual: autovalores y vectores de a·aᵀ y la proyección de y (centrado)."""
    values, vectors = np.linalg.eigh(a @ a.T)
    return values, vectors, vectors.T @ y


def fit(X, Y, times, static):
    """Ajusta con las horas recibidas (en el modelo final, todo train.npz). Devuelve los pesos."""
    X, Y = np.asarray(X, dtype=np.float64), np.asarray(Y, dtype=np.float64)
    times = np.asarray(times).astype(str)
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    window_idx, _ = D.build_windows(times)
    nodes = R.nearest_nodes(static)
    groups = R.pixel_groups(nodes)
    targets = [((i * 35 + j) * 4 + np.arange(4)[:, None]).T.ravel() for _, i, j in groups]
    residual = (Y - R.interpolated(X, W)).reshape(len(X), -1)
    utc = utc_of(times)
    days = D.parse_times(times).astype("datetime64[D]")
    n_features = len(groups[0][0])
    n_global = R.features(X, window_idx, times, np.arange(1)).shape[1]
    weights = np.zeros((len(HOURS), 70, 35, n_features, 4), dtype=np.float32)
    center = np.zeros((len(HOURS), 70, 35, 4), dtype=np.float32)
    means, stds = np.zeros((len(HOURS), n_global)), np.ones((len(HOURS), n_global))
    chosen = np.zeros((len(HOURS), 4))
    for h, hour in enumerate(HOURS):
        rows = np.where(utc == hour)[0]
        assert len(rows) >= 20, (hour, len(rows))
        features, target = R.features(X, window_idx, times, rows), residual[rows]
        unique = np.unique(days[rows])
        block = np.searchsorted(unique, days[rows]) * BLOCKS // len(unique)
        error = np.zeros((len(LAMBDAS), 4))
        for b in range(BLOCKS):                                # λ: solo con las filas de este ajuste
            used, held = np.where(block != b)[0], np.where(block == b)[0]
            A, B, _, _ = _standardize(features[used], features[held])
            middle = target[used].mean(axis=0)
            for (columns, _, _), cells in zip(groups, targets):
                values, vectors, projected = _eigen(A[:, columns], target[used][:, cells] - middle[cells])
                cross = (B[:, columns] @ A[:, columns].T) @ vectors
                for k, lam in enumerate(LAMBDAS):
                    difference = (cross / (values + lam)) @ projected + middle[cells] - target[held][:, cells]
                    error[k] += (difference.reshape(len(held), -1, 4) ** 2).sum(axis=(0, 1))
        best = error.argmin(axis=0)
        chosen[h] = LAMBDAS[best]
        A, _, means[h], stds[h] = _standardize(features, features[:1])
        middle = target.mean(axis=0)
        center[h] = middle.reshape(70, 35, 4)
        for (columns, rows_i, cols_i), cells in zip(groups, targets):
            a = A[:, columns]
            values, vectors, projected = _eigen(a, target[:, cells] - middle[cells])
            for v in range(4):
                solution = a.T @ (vectors @ (projected[:, v::4] / (values + LAMBDAS[best[v]])[:, None]))
                weights[h, rows_i, cols_i, :, v] = solution.T
    return {"nodes": nodes, "weights": weights, "center": center, "mean": means, "std": stds,
            "lambdas": chosen, "hours": np.array(HOURS)}


def predict(model, X, times, interp_matrix, rows=None):
    """(len(rows), 70, 35, 4) float32 en unidades físicas (RH sin recortar). Solo usa el GFS."""
    X = np.asarray(X, dtype=np.float64)
    times = np.asarray(times).astype(str)
    rows = np.arange(len(X)) if rows is None else np.asarray(rows)
    utc = utc_of(times[rows])
    assert np.isin(utc, model["hours"]).all(), "este ridge solo tiene las horas UTC múltiplo de 3"
    window_idx, _ = D.build_windows(times)
    features = R.features(X, window_idx, times, rows)
    result = R.interpolated(X, interp_matrix)[rows].astype(np.float64)
    groups = R.pixel_groups(model["nodes"])
    for h, hour in enumerate(model["hours"]):
        here = np.where(utc == hour)[0]
        if not len(here):
            continue
        matrix = (features[here] - model["mean"][h]) / model["std"][h]
        result[here] += model["center"][h]
        for columns, rows_i, cols_i in groups:
            local = matrix[:, columns]
            for v in range(4):
                weights = model["weights"][h, rows_i, cols_i, :, v].astype(np.float64).T
                result[here[:, None], rows_i[None, :], cols_i[None, :], v] += local @ weights
    return result.astype(np.float32)


def save(model, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **model)


def load(path):
    with np.load(path) as saved:
        return {key: saved[key] for key in ("nodes", "weights", "center", "mean", "std", "lambdas", "hours")}


def main():
    parser = argparse.ArgumentParser(description="Ridge por hora UTC con todo train.npz")
    parser.add_argument("--export-dir", required=True)
    args = parser.parse_args()
    static, train = D.load_static(), D.load_split("train")
    model = fit(train["X"], train["Y"], train["times"], static)
    path = Path(args.export_dir) / "ridge_hora.npz"
    save(model, path)
    print(f"ridge por hora: {len(train['X'])} h, {path.stat().st_size / 1e6:.1f} MB -> {path}")
    for hour, lambdas in zip(HOURS, model["lambdas"]):
        print(f"  {hour:02d} UTC: λ {lambdas.tolist()}")


if __name__ == "__main__":
    main()
