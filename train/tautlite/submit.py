"""
Predicción, ensamble, CSV de Kaggle y sus verificaciones.

Uso (desde la raíz del repositorio, con PYTHONPATH=train):
    python -u -m tautlite.submit --models models --out submissions/sub_v1_seed0.csv
"""
import argparse
import json
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from . import analogs as A
from . import data as D
from . import metric as M
from . import ridge as R
from . import ridge_hora as H
from .model import build_model

N_ROWS = 646800


@contextmanager
def exact_fp32():
    """
    fp32 de verdad. En las GPU RTX, PyTorch usa TF32 en las convoluciones por defecto:
    con eso la salida cambiaba con el tamaño del batch y frente a CPU (hasta 0.035 en
    RH), y el producto no podría reproducir la submission.
    """
    previous = torch.backends.cudnn.allow_tf32, torch.backends.cuda.matmul.allow_tf32
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    try:
        yield
    finally:
        torch.backends.cudnn.allow_tf32, torch.backends.cuda.matmul.allow_tf32 = previous


def predict_maps(models, store, indices, mean, std, batch_size=16, clip_rh=True, weights=None, tta=None):
    """
    (H, 70, 35, 4) float32 en unidades físicas, promediando Ŷ de los modelos.

    Es la ÚNICA ruta de predicción: la usan la validación, la submission y el
    producto. Corre en fp32 sin AMP para que los tres den lo mismo en CPU o GPU.

    Los modelos pueden ser distintos entre sí: cada uno declara qué canales usa y sobre
    qué base reconstruye. mean y std son un vector común o uno por modelo (lista o matriz).
    weights: None = promedio simple; o un peso por modelo (suman 1).
    tta: None, o por modelo None / lista de deltas de T (K) a promediar (E44): se suman a las T de
    entrada del GFS y se restan de la T predicha (es decir, se reconstruye sobre la base sin mover).
    """
    indices = np.asarray(indices)
    assert weights is None or (len(weights) == len(models) and abs(sum(weights) - 1) < 1e-6)
    total = 0
    for k, model in enumerate(models):
        model.eval()
        model_mean = mean[k] if isinstance(mean, list) or np.ndim(mean) == 2 else mean
        model_std = std[k] if isinstance(std, list) or np.ndim(std) == 2 else std
        chunks = []
        with torch.no_grad(), exact_fp32():
            for start in range(0, len(indices), batch_size):
                chunk = indices[start:start + batch_size]
                deltas = None if tta is None else tta[k]
                z = 0
                for delta in (deltas or [None]):
                    shift = None
                    if delta is not None:
                        shift = torch.zeros(len(chunk), 4, device=store.device)
                        shift[:, 1] = float(delta)
                    x = store.inputs(chunk, model_mean, model_std, use_climatology=model.uses_climatology,
                                     use_orography=model.uses_orography, use_history=model.uses_history,
                                     use_run=model.uses_run, use_lead=model.uses_lead,
                                     use_sun=model.uses_sun, use_valley=model.uses_valley, use_sx=model.uses_sx,
                                     use_stability=model.uses_stability, use_ridge=model.uses_ridge_input, shift=shift,
                                     use_state=model.uses_state)
                    z = z + model(x, *store.model_extras(model, chunk, model_mean, model_std, shift))
                if deltas:
                    z = z / len(deltas)
                chunks.append(model.reconstruct(z, store.reference(chunk, model.base)).cpu())
        total = total + (torch.cat(chunks) if weights is None else float(weights[k]) * torch.cat(chunks))
    average = total / len(models) if weights is None else total
    maps = average.permute(0, 2, 3, 1).numpy().astype(np.float32)
    if clip_rh:
        maps[..., 0] = np.clip(maps[..., 0], 0.0, 100.0)    # la humedad relativa es un porcentaje
    return maps


def _load_components(models_dir, device):
    """Ensamble descrito por ensemble.json: un .pt y un .json por componente."""
    manifest = json.loads((models_dir / "ensemble.json").read_text(encoding="utf-8"))
    assert manifest["combine"] in ("mean", "weighted", "regimes"), manifest["combine"]
    weights = None
    if manifest["combine"] == "weighted":
        # Peso de cada red dentro de la parte de redes (suman 1); el ridge tiene el suyo aparte.
        weights = [float(manifest["component_weights"][name]) for name in manifest["components"]]
        assert min(weights) >= 0 and abs(sum(weights) - 1) < 1e-6, sum(weights)
    models, means, stds, components = [], [], [], []
    for name in manifest["components"]:
        component = json.loads((models_dir / f"{name}.json").read_text(encoding="utf-8"))
        model = build_model(**component["model"]).to(device)
        model.load_state_dict(torch.load(models_dir / component["weights"], map_location=device,
                                         weights_only=True))
        assert component["uses_climatology"] == model.uses_climatology, name
        # Rasgos que el producto todavía no sabe preparar (relieve, memorias de horas previas).
        assert not (model.uses_orography or model.uses_history or model.uses_run or model.uses_lead), name
        assert model.base in ("gfs", "alt") and not (model.uses_sx or model.uses_stability or model.uses_ridge_input), name    # sin soporte aún
        models.append(model.eval())
        components.append(component)
        # Cada componente tiene su propio vector: 5 valores (L2, L1-clim) o 9 (con GFS grueso).
        means.append(np.array(component["norm_stats"]["mean"], dtype=np.float32))
        stds.append(np.array(component["norm_stats"]["std"], dtype=np.float32))
        assert len(means[-1]) == (9 if model.uses_coarse or model.uses_context else 5), name
    wrf_climatology = None
    if any(c["uses_climatology"] for c in components):
        wrf_climatology = np.load(models_dir / "clim_hourly.npz")["climatology"]
    altitude = None
    if any(model.base == "alt" for model in models):
        with np.load(models_dir / "altitude.npz") as saved:
            altitude = {"delta_z": saved["delta_z"], "gamma": saved["gamma"]}
        assert altitude["delta_z"].shape == (70, 35) and altitude["gamma"].shape == (24,)
    terrain = None
    if any(model.uses_sun or model.uses_valley for model in models):
        with np.load(models_dir / "terrain.npz") as saved:
            terrain = {key: saved[key] for key in ("dem", "wrf_lats", "wrf_lons")}
    # E58: pesos distintos por grupo de horas UTC. Cada grupo declara los pesos de las redes, del ridge,
    # de los análogos, del ridge por hora y del GFS interpolado; suman 1.
    regimes = None
    if manifest["combine"] == "regimes":
        regimes = manifest["regimes"]
        for regime in regimes:
            total = sum(regime["networks"].values()) + sum(regime.get(k, 0.0) for k in
                                                           ("ridge", "analogs", "ridge_hora", "gfs"))
            assert abs(total - 1) < 1e-6 and set(regime["networks"]) <= set(manifest["components"]), total
        hours = [h for regime in regimes for h in regime["hours"]]
        assert len(hours) == len(set(hours)), "una hora está en dos grupos"
    # Segundo miembro opcional: ensamble = (1 - w)·promedio de redes + w·ridge.
    linear = None
    if "ridge" in manifest and regimes is None:
        linear = {"model": R.load(models_dir / manifest["ridge"]["weights"]), "weight": float(manifest["ridge"]["weight"])}
        assert 0 < linear["weight"] < 1
    # Tercer miembro opcional: análogos (memoria de todo el train).
    memory = None
    if "analogs" in manifest and regimes is None:
        memory = {"model": A.load(models_dir / manifest["analogs"]["weights"]),
                  "weight": float(manifest["analogs"]["weight"])}
        assert 0 < memory["weight"] < 1
    # E44: TTA de nivel de T en los componentes que se declaren.
    tta = None
    if "tta" in manifest:
        chosen = set(manifest["tta"]["components"])
        assert chosen <= set(manifest["components"])
        tta = [list(manifest["tta"]["shifts_t"]) if n in chosen else None for n in manifest["components"]]
    if regimes is not None:
        linear = {"model": R.load(models_dir / manifest["ridge"]["weights"])} if "ridge" in manifest else None
        memory = {"model": A.load(models_dir / manifest["analogs"]["weights"])} if "analogs" in manifest else None
    hourly = None
    if "ridge_hora" in manifest:
        assert regimes is not None, "el ridge por hora solo se usa con pesos por grupo de horas"
        hourly = {"model": H.load(models_dir / manifest["ridge_hora"]["weights"])}
    return {
        "tta": tta,
        "analogs": memory,
        "regimes": regimes,
        "ridge_hora": hourly,
        "models": models, "config": manifest, "components": components, "ridge": linear, "weights": weights,
        "mean": means, "std": stds,              # listas: la longitud depende del componente
        "wrf_climatology": wrf_climatology, "altitude": altitude, "terrain": terrain,
        "static": np.load(models_dir / "static_channels.npy"),
        "interp": np.load(models_dir / "interp_matrix.npz")["W"],
    }


def load_ensemble(models_dir, device):
    """Carga pesos, normalización, estáticos e interpolación. No necesita train.npz."""
    models_dir = Path(models_dir)
    if (models_dir / "ensemble.json").exists():
        return _load_components(models_dir, device)
    config = json.loads((models_dir / "config.json").read_text(encoding="utf-8"))     # formato v1
    stats = np.load(models_dir / "norm_stats.npz")
    models = []
    for name in config["weights"]:
        model = build_model(**config.get("model", {})).to(device)   # v1 no guarda "model": base
        model.load_state_dict(torch.load(models_dir / name, map_location=device, weights_only=True))
        models.append(model.eval())
    wrf_climatology = None
    if config.get("model", {}).get("in_channels", 16) == 20:
        wrf_climatology = np.load(models_dir / "clim_hourly.npz")["climatology"]
    return {
        "models": models, "config": config, "mean": stats["mean"], "std": stats["std"],
        "wrf_climatology": wrf_climatology,
        "static": np.load(models_dir / "static_channels.npy"),
        "interp": np.load(models_dir / "interp_matrix.npz")["W"],
    }


def make_store(split, ensemble, device):
    """HourlyStore tal como lo espera el ensamble (con climatología si la usa)."""
    store = D.HourlyStore(split["X"], split["times"], ensemble["interp"], ensemble["static"], device=device)
    if ensemble["wrf_climatology"] is not None:
        store.set_climatology(ensemble["wrf_climatology"])
    if ensemble.get("altitude") is not None:
        store.set_altitude(**ensemble["altitude"])
    if any(model.uses_state for model in ensemble["models"]):
        store.set_state()                     # E57: sale del propio GFS del split
    terrain = ensemble.get("terrain")
    if terrain is not None:
        # Cada modelo toma solo los canales que declara (predict_maps los pide explícitamente).
        if any(model.uses_sun for model in ensemble["models"]):
            store.set_sun(terrain["dem"], terrain["wrf_lats"], terrain["wrf_lons"], 2)
        if any(model.uses_valley for model in ensemble["models"]):
            store.set_valley(terrain["dem"])
    return store


def predict_ensemble(ensemble, split, store, indices):
    """
    La predicción del ensamble completo, (H, 70, 35, 4): redes (predict_maps) y, si el ensamble
    lo declara, mezcla con el ridge. La RH se recorta al final. split es el mismo del store.
    """
    if ensemble.get("regimes") is not None:
        return _predict_regimes(ensemble, split, store, np.asarray(indices))
    maps = predict_maps(ensemble["models"], store, indices, ensemble["mean"], ensemble["std"], clip_rh=False,
                        weights=ensemble.get("weights"), tta=ensemble.get("tta"))
    linear, memory = ensemble.get("ridge"), ensemble.get("analogs")
    if linear is not None or memory is not None:
        # (1 - w_ridge - w_analogos) · redes + w_ridge · ridge + w_analogos · análogos
        w_linear = 0.0 if linear is None else linear["weight"]
        w_memory = 0.0 if memory is None else memory["weight"]
        total = (1 - w_linear - w_memory) * maps.astype(np.float64)
        if linear is not None:
            total = total + w_linear * R.predict(linear["model"], split["X"], split["times"], ensemble["interp"],
                                                 rows=indices)
        if memory is not None:
            total = total + w_memory * A.predict(memory["model"], split["X"], split["times"], ensemble["interp"],
                                                 rows=indices)
        maps = total.astype(np.float32)
    maps[..., 0] = np.clip(maps[..., 0], 0.0, 100.0)
    return maps


def _predict_regimes(ensemble, split, store, indices):
    """E58: cada grupo de horas UTC con sus propios pesos. Las horas sin grupo no se pueden predecir."""
    names = ensemble["config"]["components"]
    utc = np.array([int(str(split["times"][i])[8:10]) for i in indices])
    result = np.empty((len(indices), 70, 35, 4), dtype=np.float64)
    covered = np.zeros(len(indices), dtype=bool)
    for regime in ensemble["regimes"]:
        here = np.where(np.isin(utc, regime["hours"]))[0]
        if not len(here):
            continue
        rows = indices[here]
        used = [k for k, name in enumerate(names) if regime["networks"].get(name, 0.0) > 0]
        inside = sum(regime["networks"][names[k]] for k in used)
        total = 0.0
        if used:
            maps = predict_maps([ensemble["models"][k] for k in used], store, rows,
                                [ensemble["mean"][k] for k in used], [ensemble["std"][k] for k in used], clip_rh=False,
                                weights=[regime["networks"][names[k]] / inside for k in used])
            total = inside * maps.astype(np.float64)
        arguments = (split["X"], split["times"], ensemble["interp"])
        if regime.get("ridge", 0.0) > 0:
            total = total + regime["ridge"] * R.predict(ensemble["ridge"]["model"], *arguments, rows=rows)
        if regime.get("analogs", 0.0) > 0:
            total = total + regime["analogs"] * A.predict(ensemble["analogs"]["model"], *arguments, rows=rows)
        if regime.get("ridge_hora", 0.0) > 0:
            total = total + regime["ridge_hora"] * H.predict(ensemble["ridge_hora"]["model"], *arguments, rows=rows)
        if regime.get("gfs", 0.0) > 0:
            total = total + regime["gfs"] * R.interpolated(np.asarray(split["X"], dtype=np.float64)[rows],
                                                           ensemble["interp"])
        result[here] = total
        covered[here] = True
    assert covered.all(), f"horas UTC sin grupo de pesos: {sorted(set(utc[~covered]))}"
    maps = result.astype(np.float32)
    maps[..., 0] = np.clip(maps[..., 0], 0.0, 100.0)
    return maps


def build_submission(maps, times, sample_ids):
    """Reparte (H, 70, 35, 4) en el orden de ids de sample_submission.csv."""
    parts = pd.Series(sample_ids).str.split("_", expand=True)
    hour_of = {str(t): i for i, t in enumerate(times)}
    hour = parts[0].map(hour_of)
    assert hour.notna().all(), "hay ids con horas que no están en test.npz"
    hour = hour.to_numpy().astype(int)
    row = parts[1].to_numpy().astype(int)          # 00 = sur, igual que el índice de Y
    col = parts[2].to_numpy().astype(int)          # 00 = oeste
    values = maps[hour, row, col]                  # (646800, 4)
    frame = pd.DataFrame({"id": sample_ids})
    for k, variable in enumerate(M.VARS):
        frame[variable] = values[:, k]
    return frame


def verify_submission(path, sample):
    """Lee el CSV escrito en disco y devuelve [(nombre, ok, detalle)]."""
    sub = pd.read_csv(path)
    values = sub[M.VARS].to_numpy()
    low, high = values.min(axis=0), values.max(axis=0)
    return [
        ("columnas id,RH,T,U,V", list(sub.columns) == ["id", *M.VARS], str(list(sub.columns))),
        ("646,800 filas", len(sub) == N_ROWS, f"{len(sub)}"),
        ("mismos ids y mismo orden que el sample",
         len(sub) == len(sample) and bool((sub["id"].values == sample["id"].values).all()), ""),
        ("sin NaN ni Inf", bool(np.isfinite(values).all()), ""),
        ("RH en [0, 100]", low[0] >= 0 and high[0] <= 100, f"{low[0]:.2f} a {high[0]:.2f}"),
        ("T en [255, 305] K (esperado ~265–300)", low[1] >= 255 and high[1] <= 305,
         f"{low[1]:.2f} a {high[1]:.2f}"),
        ("|U| < 20 m/s", max(-low[2], high[2]) < 20, f"{low[2]:.2f} a {high[2]:.2f}"),
        ("|V| < 20 m/s", max(-low[3], high[3]) < 20, f"{low[3]:.2f} a {high[3]:.2f}"),
    ]


def main():
    parser = argparse.ArgumentParser(description="Genera el CSV de Kaggle")
    parser.add_argument("--models", default="models")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    ensemble = load_ensemble(args.models, device)
    test = D.load_split("test")
    store = make_store(test, ensemble, device)

    evaluated = np.where(M.is_evaluated(test["times"]))[0]
    maps = predict_ensemble(ensemble, test, store, evaluated)
    sample = pd.read_csv(D.find_file("sample_submission.csv"))
    frame = build_submission(maps, test["times"][evaluated], sample["id"].to_numpy())

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # 6 decimales: con 4, el redondeo solo ya consumía la mitad de la tolerancia de 1e-4.
    frame.to_csv(out, index=False, float_format="%.6f")
    if ensemble.get("regimes"):                # cada grupo de horas tiene sus propios pesos
        kind, extra = " (pesos por grupo de horas UTC)", ""
    else:
        linear = ensemble.get("ridge")
        extra = "" if linear is None else f" + ridge con peso {linear['weight']}"
        kind = " (promedio ponderado)" if ensemble.get("weights") else ""
    print(f"escrito {out} ({out.stat().st_size / 1e6:.1f} MB) con {len(ensemble['models'])} red(es){kind}{extra}")

    checks = verify_submission(out, sample)
    for name, ok, detail in checks:
        print(f"{'✅' if ok else '❌'} {name}" + (f" — {detail}" if detail else ""))
    raise SystemExit(0 if all(ok for _, ok, _ in checks) else 1)


if __name__ == "__main__":
    main()
