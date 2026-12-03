"""
Predicciones fuera de muestra (OOF) de los miembros no neuronales en un fold:
ridge, ridge por hora, análogos y GFS interpolado. Ajusta solo con el train del fold.

    python -u train/stacking/oof_linear.py --fold A --out oof
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import analogs as A  # noqa: E402
from tautlite import data as D  # noqa: E402
from tautlite import ridge as R  # noqa: E402
from tautlite import ridge_hora as H  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fold", required=True)
    parser.add_argument("--out", default="oof")
    args = parser.parse_args()
    static, train = D.load_static(), D.load_split("train")
    X, Y, times = train["X"], train["Y"], train["times"]
    train_idx, val_idx = D.fold_indices(times, args.fold)
    out = Path(args.out) / args.fold
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "rows.npy", val_idx)
    np.save(out / "Y.npy", Y[val_idx].astype(np.float32))
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    np.save(out / "gfs.npy", R.interpolated(np.asarray(X, dtype=np.float64), W)[val_idx].astype(np.float32))

    # Los modelos lineales ven todo X (para t±1) pero solo las Y de su train.
    Xt, Yt, tt = X[train_idx], Y[train_idx], times[train_idx]
    for name, module in (("ridge", R), ("ridge_hora", H), ("analogs", A)):
        start = time.time()
        if (out / f"{name}.npy").exists():
            continue
        model = module.fit(Xt, Yt, tt, static)
        pred = module.predict(model, X, times, W, rows=val_idx)
        np.save(out / f"{name}.npy", np.asarray(pred, dtype=np.float32))
        print(f"{args.fold} {name}: {time.time() - start:.0f} s", flush=True)


if __name__ == "__main__":
    main()
