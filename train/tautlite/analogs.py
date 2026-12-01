"""
Miembro de análogos (E20): las 10 horas del train con el GFS más parecido y la misma hora UTC, en un
espacio PCA de 50 componentes; salida = G + promedio (1/distancia) de lo que el WRF corrigió allí.

    python -u -m tautlite.analogs --export-dir models/final      # memoria con todo train.npz

La memoria guarda los residuales en float16 (así pesa ~58 MB).
"""
import argparse
from pathlib import Path

import numpy as np

from . import data as D

N_COMPONENTS, K = 50, 10


def interpolated(X, interp_matrix):
    return D.interpolate_gfs(X, interp_matrix)[:, :4][:, :, D.CROP_ROWS, D.CROP_COLS].transpose(0, 2, 3, 1).astype(np.float64)


def utc_of(times):
    return np.array([int(str(t)[8:10]) for t in times])


def fit(X, Y, times, static):
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    G = interpolated(np.asarray(X, dtype=np.float32), W)
    X, Y = np.asarray(X, dtype=np.float64), np.asarray(Y, dtype=np.float64)
    mean, std = X.mean(axis=(0, 1, 2)), X.std(axis=(0, 1, 2))
    flat = ((X - mean) / std).reshape(len(X), -1)
    center = flat.mean(axis=0)
    basis = np.linalg.svd(flat - center, full_matrices=False)[2][:N_COMPONENTS]
    return {"mean": mean, "std": std, "center": center, "basis": basis, "coords": (flat - center) @ basis.T,
            "utc": utc_of(times), "residual": (Y - G).astype(np.float16)}


def predict(model, X, times, interp_matrix, rows=None):
    """(len(rows), 70, 35, 4) float64 en unidades físicas, RH recortada a [0, 100]."""
    rows = np.arange(len(X)) if rows is None else np.asarray(rows)
    selected = np.asarray(X)[rows]
    G = interpolated(selected, interp_matrix)
    flat = ((selected.astype(np.float64) - model["mean"]) / model["std"]).reshape(len(rows), -1)
    coords = (flat - model["center"]) @ model["basis"].T
    utc = utc_of(np.asarray(times)[rows])
    result = np.empty((len(rows), 70, 35, 4))
    for k in range(len(rows)):
        candidates = np.where(model["utc"] == utc[k])[0]
        distance = np.linalg.norm(model["coords"][candidates] - coords[k], axis=1)
        order = np.argsort(distance, kind="stable")[:K]
        weight = 1.0 / (distance[order] + 1e-9)
        correction = np.tensordot(weight / weight.sum(), model["residual"][candidates[order]].astype(np.float64), axes=1)
        result[k] = G[k] + correction
    result[..., 0] = np.clip(result[..., 0], 0.0, 100.0)
    return result


def save(model, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **model)


def load(path):
    with np.load(path) as saved:
        return {key: saved[key] for key in ("mean", "std", "center", "basis", "coords", "utc", "residual")}


def main():
    parser = argparse.ArgumentParser(description="Memoria de análogos con todo train.npz")
    parser.add_argument("--export-dir", required=True)
    args = parser.parse_args()
    static, train = D.load_static(), D.load_split("train")
    model = fit(train["X"], train["Y"], train["times"], static)
    path = Path(args.export_dir) / "analogs.npz"
    save(model, path)
    print(f"análogos: {len(train['X'])} h, {path.stat().st_size / 1e6:.1f} MB -> {path}")


if __name__ == "__main__":
    main()
