"""
Predicción de los modelos de fold (oof/<fold>/<receta>_s0.pt) en TODAS las horas de los días de
validación, para probar suavizados temporales dentro de la corrida del WRF.

    python -u train/stacking/oof_allhours.py --fold A --recipes f21_l2trh_g f21_sat64_g
Guarda oof/<fold>/allhours/<receta>.npy (H, 70, 35, 4) y rows.npy (índices de train.npz).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import data as D  # noqa: E402
from tautlite import ridge as R  # noqa: E402
from tautlite import submit as S  # noqa: E402
from tautlite.model import build_model  # noqa: E402
from oof_net import train_config  # noqa: E402


def norm_stats(config, fold, store_full, train):
    """Recalcula mean/std como en run_training (solo con el train del fold)."""
    train_idx, _ = D.fold_indices(train["times"], fold)
    mean, std = D.compute_norm_stats(store_full.fields.cpu().numpy(), train_idx)
    if config.context or config.coarse:
        cm, cs = store_full.context_stats(train_idx)
        mean, std = np.append(mean, cm).astype(np.float32), np.append(std, cs).astype(np.float32)
    return mean, std, train_idx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fold", required=True)
    parser.add_argument("--recipes", nargs="+", required=True)
    parser.add_argument("--root", default="oof")
    args = parser.parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    static, train = D.load_static(), D.load_split("train")
    _, val_idx = D.fold_indices(train["times"], args.fold)
    days = np.array([str(t)[:8] for t in train["times"]])
    rows = np.where(np.isin(days, np.unique(days[val_idx])))[0]
    out = Path(args.root) / args.fold / "allhours"
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "rows.npy", rows)
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    statics = D.build_static_channels(static["dem"], static["wrf_lats"], static["wrf_lons"])
    if not (out / "ridge.npy").exists():
        train_idx, _ = D.fold_indices(train["times"], args.fold)
        model = R.fit(train["X"][train_idx], train["Y"][train_idx], train["times"][train_idx], static)
        np.save(out / "ridge.npy", R.predict(model, train["X"], train["times"], W, rows=rows))
    for recipe in args.recipes:
        target = out / f"{recipe}.npy"
        if target.exists():
            continue
        component = json.loads((Path("models/paso4_00utc") / f"{recipe}_seed0.json").read_text(encoding="utf-8"))
        config = train_config(component)
        model = build_model(**config.model_kwargs()).to(device)
        model.load_state_dict(torch.load(Path(args.root) / args.fold / f"{recipe}_s0.pt", map_location=device,
                                         weights_only=True))
        model.eval()
        altitude = None
        store_tmp = D.HourlyStore(train["X"], train["times"], W, statics, device=device)
        mean, std, train_idx = norm_stats(config, args.fold, store_tmp, train)
        if config.base == "alt":
            delta_z = D.gfs_height_difference(static["dem"], static["gfs_lats"], static["gfs_lons"],
                                              static["wrf_lats"], static["wrf_lons"], W)
            G_t = store_tmp.fields[:, 1][:, D.CROP_ROWS, D.CROP_COLS].cpu().numpy()
            utc = np.array([int(str(t)[8:10]) for t in train["times"]])
            altitude = {"delta_z": delta_z,
                        "gamma": D.fit_lapse_rate(G_t, train["Y"][..., 1], delta_z, utc, train_idx)}
        ensemble = {"interp": W, "static": statics, "wrf_climatology": None, "altitude": altitude,
                    "models": [model], "terrain": {k: static[k] for k in ("dem", "wrf_lats", "wrf_lons")}}
        store = S.make_store(train, ensemble, device)
        pred = S.predict_maps([model], store, rows, [mean], [std], clip_rh=False)
        np.save(target, pred.astype(np.float32))
        print(f"{args.fold} {recipe}: {len(rows)} h", flush=True)


if __name__ == "__main__":
    main()
