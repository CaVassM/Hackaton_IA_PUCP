"""
¿Ayuda suavizar en el tiempo DENTRO de la corrida del WRF (sin cruzar las 00 UTC)?

Para cada hora evaluada t en 03..21 UTC: P'(t) = (1 - 2a)·P(t) + a·P(t-1) + a·P(t+1) (y una ventana de
5 horas con pesos b, a, 1-2a-2b, a, b). Las 00 UTC no se tocan. Se prueba sobre la mezcla de redes de
fold y sobre el ridge, por variable, con ganancia fuera de muestra entre folds.

    python train/stacking/smooth_eval.py --folds A B
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import data as D  # noqa: E402
from tautlite import metric as M  # noqa: E402

GRID_A = [0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3]
GRID_B = [0.0, 0.05, 0.1]


def load(root, fold, recipes):
    folder = Path(root) / fold / "allhours"
    rows = np.load(folder / "rows.npy")
    nets = np.mean([np.load(folder / f"{r}.npy").astype(np.float64) for r in recipes], axis=0)
    ridge = np.load(folder / "ridge.npy").astype(np.float64)
    train = D.load_split("train")
    times = D.parse_times(train["times"][rows])
    index = {t: k for k, t in enumerate(times)}
    utc = np.array([int(str(t)[8:10]) for t in train["times"][rows]])
    target = np.where(np.isin(utc, (3, 6, 9, 12, 15, 18, 21)))[0]
    neighbors = {}
    for d in (-2, -1, 1, 2):
        neighbors[d] = np.array([index.get(times[k] + np.timedelta64(d, "h"), k) for k in target])
    Y = train["Y"][rows[target]].astype(np.float64)
    return {"nets": nets, "ridge": ridge, "target": target, "nb": neighbors, "Y": Y}


def smoothed(P, d, a, b):
    t = d["target"]
    return ((1 - 2 * a - 2 * b) * P[t] + a * (P[d["nb"][-1]] + P[d["nb"][1]])
            + b * (P[d["nb"][-2]] + P[d["nb"][2]]))


def rmse_v(pred, Y):
    return np.sqrt(((pred - Y) ** 2).mean(axis=(0, 1, 2))) / M.C


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--folds", nargs="+", default=["A", "B"])
    parser.add_argument("--root", default="oof")
    parser.add_argument("--recipes", nargs="+",
                        default=["f21_l2trh_g", "f21_sat64_g", "f21_sat80_g", "f21_comb_g"])
    args = parser.parse_args()
    datas = {f: load(args.root, f, args.recipes) for f in args.folds}
    for member in ("nets", "ridge", "mix"):
        print(f"== {member} (03–21 UTC) ==")
        table = {}
        for f, d in datas.items():
            P = d["nets"] if member == "nets" else d["ridge"] if member == "ridge" else 0.8 * d["nets"] + 0.2 * d["ridge"]
            for a in GRID_A:
                for b in GRID_B:
                    if 1 - 2 * a - 2 * b < 0.3:
                        continue
                    table[(f, a, b)] = rmse_v(smoothed(P, d, a, b), d["Y"])
        for f in args.folds:
            base = table[(f, 0.0, 0.0)]
            best = min(((a, b) for (g, a, b) in table if g == f), key=lambda k: table[(f, *k)].mean())
            print(f"  fold {f}: sin suavizar RMSE/C {np.round(base, 4).tolist()} | mejor (a, b) = {best} "
                  f"-> {np.round(table[(f, *best)], 4).tolist()} | ganancia de score {base.mean() - table[(f, *best)].mean():+.4f}")
        # Por variable, ajustado en un fold y medido en el otro (score solo de 03–21; × 7/8 en el total).
        for f in args.folds:
            others = [g for g in args.folds if g != f]
            gain = 0.0
            chosen = []
            for v in range(4):
                key = min(((a, b) for (g, a, b) in table if g == f),
                          key=lambda k: sum(table[(g, *k)][v] for g in others))
                chosen.append(key)
                gain += (table[(f, 0.0, 0.0)][v] - table[(f, *key)][v]) / 4
            print(f"  fuera de muestra en {f}: (a, b) por variable {chosen} -> ganancia {gain:+.4f} "
                  f"(≈ {gain * 7 / 8:+.4f} en el score total)")


if __name__ == "__main__":
    main()
