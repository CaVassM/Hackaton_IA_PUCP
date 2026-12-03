"""
Predicciones fuera de muestra (OOF) de una receta de red en un fold.

Toma la configuración EXACTA de un componente ya exportado (su .json), la reentrena con el train
del fold (sin evaluar cada época: solo se usa la última, como en el modelo final) y guarda la
predicción de las horas de validación en oof/<fold>/<receta>_s<semilla>.npy.

    python -u train/stacking/oof_net.py --component models/paso4_00utc/f21_l2trh_g_seed0.json --fold A --seed 0
"""
import argparse
import json
import shutil
import sys
import time
from dataclasses import fields
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import data as D  # noqa: E402
from tautlite import metric as M  # noqa: E402
from tautlite import submit as S  # noqa: E402
from tautlite import train as T  # noqa: E402
from tautlite.model import build_model  # noqa: E402


def _no_eval(*args, **kwargs):
    return {"score": 0.0, "score_vs_climatology": 0.0, "rmse": {v: 0.0 for v in M.VARS}}


def recipe_of(name):
    return name.rsplit("_seed", 1)[0]


def train_config(component):
    saved = component["train_config"]
    kwargs = {}
    for field in fields(T.TrainConfig):
        if field.name in saved:
            value = saved[field.name]
            kwargs[field.name] = tuple(value) if isinstance(value, list) else value
    config = T.TrainConfig(**kwargs)
    config.patience = 0
    config.checkpoint_every = 0
    config.log_train = False
    return config


def predict_rows(model, out_dir, config, rows, device):
    """Predicción del modelo del fold en `rows` de train.npz, con el mismo store que la submission."""
    static, train = D.load_static(), D.load_split("train")
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    statics = D.build_static_channels(static["dem"], static["wrf_lats"], static["wrf_lons"])
    altitude = None
    if config.base == "alt":
        with np.load(out_dir / "altitude.npz") as saved:
            altitude = {"delta_z": saved["delta_z"], "gamma": saved["gamma"]}
    ensemble = {"interp": W, "static": statics, "wrf_climatology": None, "altitude": altitude,
                "models": [model],
                "terrain": {"dem": static["dem"], "wrf_lats": static["wrf_lats"], "wrf_lons": static["wrf_lons"]}}
    store = S.make_store(train, ensemble, device)
    stats = np.load(out_dir / "norm_stats.npz")
    return S.predict_maps([model], store, rows, [stats["mean"]], [stats["std"]], clip_rh=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", required=True, help=".json de un componente exportado")
    parser.add_argument("--fold", required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", default="oof")
    parser.add_argument("--work", default="runs/oof")
    parser.add_argument("--epochs", type=int, default=0, help="0 = las del componente")
    parser.add_argument("--set", nargs="*", default=[], help="cambios de config: campo=valor (JSON)")
    parser.add_argument("--tag", default="", help="nombre de la receta si se cambia la config")
    args = parser.parse_args()

    component = json.loads(Path(args.component).read_text(encoding="utf-8"))
    config = train_config(component)
    if args.epochs:
        config.max_epochs = args.epochs
    for item in args.set:
        key, value = item.split("=", 1)
        value = json.loads(value)
        setattr(config, key, tuple(value) if isinstance(value, list) else value)
    recipe = args.tag or recipe_of(component["name"])
    target = Path(args.out) / args.fold / f"{recipe}_s{args.seed}.npy"
    if target.exists():
        print(f"ya existe {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(args.work) / f"{recipe}_{args.fold}_s{args.seed}"
    device = "cuda" if torch.cuda.is_available() else "cpu"

    T.evaluate = _no_eval            # sin evaluación por época: se usa la última (last.pt)
    start = time.time()
    T.run_training(config, args.seed, work, fold=args.fold, device=device)
    model = build_model(**config.model_kwargs()).to(device)
    model.load_state_dict(torch.load(work / "last.pt", map_location=device, weights_only=True))
    model.eval()

    train = D.load_split("train")
    _, val_idx = D.fold_indices(train["times"], args.fold)
    pred = predict_rows(model, work, config, val_idx, device)
    np.save(target, pred.astype(np.float32))
    clipped = pred.copy()
    clipped[..., 0] = np.clip(clipped[..., 0], 0, 100)
    score, _ = M.official_score(clipped, train["Y"][val_idx])
    print(f"OOF {recipe} fold {args.fold} seed {args.seed}: score {score:.4f} | {time.time() - start:.0f} s")
    # Pesos del fold: se guardan junto al OOF por si sirven; el resto del work se borra.
    shutil.copy(work / "last.pt", target.with_suffix(".pt"))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
