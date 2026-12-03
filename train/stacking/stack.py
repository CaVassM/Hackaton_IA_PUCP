"""
Stacking por hora UTC y por variable sobre predicciones OOF.

Miembros: "nets" (mezcla de redes con los pesos internos de paso4 en G1, o G0 a las 00 UTC), ridge,
ridge_hora, analogs, gfs. Para cada (hora, variable) se buscan pesos >= 0 que suman 1 minimizando el
MSE. Se compara con la receta actual de paso4 ajustando en un fold y midiendo en otro.

    python train/stacking/stack.py --folds A B X C
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import data as D  # noqa: E402
from tautlite import metric as M  # noqa: E402

HOURS = (0, 3, 6, 9, 12, 15, 18, 21)
LINEAR = ("ridge", "ridge_hora", "analogs", "gfs")


def recipe_weights(manifest, regime):
    """Peso de cada receta (suma de sus semillas) dentro de las redes del grupo."""
    weights = {}
    for name, w in manifest["regimes"][regime]["networks"].items():
        recipe = name.rsplit("_seed", 1)[0]
        weights[recipe] = weights.get(recipe, 0.0) + w
    return weights


def load_fold(root, fold, manifest):
    folder = Path(root) / fold
    data = {"Y": np.load(folder / "Y.npy").astype(np.float64), "rows": np.load(folder / "rows.npy")}
    for name in LINEAR:
        data[name] = np.load(folder / f"{name}.npy").astype(np.float64)
    nets = {}
    for path in sorted(folder.glob("*_s[0-9].npy")):
        recipe = path.stem.rsplit("_s", 1)[0]
        if ONLY and recipe not in ONLY:
            continue
        nets.setdefault(recipe, []).append(np.load(path).astype(np.float64))
    data["recipes"] = {r: np.mean(v, axis=0) for r, v in nets.items()}
    train = D.load_split("train")
    data["utc"] = np.array([int(str(t)[8:10]) for t in train["times"][data["rows"]]])
    for regime, key in ((0, "nets_g0"), (1, "nets")):
        weights = recipe_weights(manifest, regime)
        present = {r: w for r, w in weights.items() if r in data["recipes"] and w > 0}
        total = sum(present.values())
        data[f"{key}_coverage"] = total / sum(weights.values())
        if total == 0:          # sin ninguna receta del grupo: se usa la mezcla G1
            data[key] = None
            continue
        data[key] = sum(w / total * data["recipes"][r] for r, w in present.items())
    if data["nets_g0"] is None:
        data["nets_g0"] = data["nets"]
    add_neighbors(data, folder, train, manifest)
    return data


def add_neighbors(data, folder, train, manifest):
    """
    Miembros "vecinos": promedio de la predicción en t-1 y t+1 (misma corrida del WRF) de la mezcla de
    redes G1 y del ridge. A las 00 UTC el vecino sería de otra corrida: ahí vale lo mismo que el miembro.
    Necesita oof/<fold>/allhours/ (oof_allhours.py) con todas las recetas presentes.
    """
    all_dir = folder / "allhours"
    if not NEIGHBORS:
        return
    rows_all = np.load(all_dir / "rows.npy")
    times = D.parse_times(train["times"])
    position = {t: k for k, t in enumerate(times[rows_all])}
    weights = recipe_weights(manifest, 1)
    present = {r: w for r, w in weights.items() if r in data["recipes"] and w > 0}
    missing = [r for r in present if not (all_dir / f"{r}.npy").exists()]
    assert not missing, f"faltan predicciones de todas las horas: {missing}"
    total = sum(present.values())
    nets_all = sum(w / total * np.load(all_dir / f"{r}.npy").astype(np.float64) for r, w in present.items())
    ridge_all = np.load(all_dir / "ridge.npy").astype(np.float64)
    for name, full, base in (("nets_nb", nets_all, data["nets"]), ("ridge_nb", ridge_all, data["ridge"])):
        out = base.copy()
        for k, row in enumerate(data["rows"]):
            if data["utc"][k] == 0:
                continue
            t = times[row]
            before = position.get(t - np.timedelta64(1, "h"))
            after = position.get(t + np.timedelta64(1, "h"))
            pair = [full[i] for i in (before, after) if i is not None]
            if pair:
                out[k] = np.mean(pair, axis=0)
        data[name] = out


def score(pred, Y):
    pred = pred.copy()
    pred[..., 0] = np.clip(pred[..., 0], 0, 100)
    return M.official_score(pred, Y)[0]


def paso4(data, manifest):
    """La receta enviada: G0 y G1 con los pesos de ensemble.json (redes re-normalizadas a lo disponible)."""
    out = np.empty_like(data["Y"])
    for regime_id, regime in enumerate(manifest["regimes"]):
        here = np.isin(data["utc"], regime["hours"])
        nets = data["nets_g0"] if regime_id == 0 else data["nets"]
        mix = sum(regime["networks"].values()) * nets[here]
        for name in LINEAR:
            mix = mix + regime.get(name, 0.0) * data[name][here]
        out[here] = mix
    return out


NEIGHBORS = False
ONLY = None


def member_names():
    return ["nets", *LINEAR] + (["nets_nb", "ridge_nb"] if NEIGHBORS else [])


def members(data, hour):
    nets = data["nets_g0"] if hour == 0 else data["nets"]
    return [nets] + [data[name] for name in member_names()[1:]]


def fit_weights(datas, groups, names_count=None):
    names_count = names_count or len(member_names())
    """weights[g][v] (names_count,) por grupo de horas y variable, ajustado en la unión de `datas`."""
    weights = {}
    for g, hours in groups.items():
        weights[g] = np.zeros((4, names_count))
        for v in range(4):
            gram = np.zeros((names_count, names_count))
            for data in datas:
                for hour in hours:
                    here = data["utc"] == hour
                    if not here.any():
                        continue
                    E = np.stack([m[here][..., v] - data["Y"][here][..., v] for m in members(data, hour)])
                    E = E.reshape(names_count, -1)
                    gram += E @ E.T
            gram /= np.trace(gram) / names_count
            result = minimize(lambda w: w @ gram @ w, np.full(names_count, 1 / names_count),
                              jac=lambda w: 2 * gram @ w, method="SLSQP",
                              bounds=[(0, 1)] * names_count,
                              constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}])
            weights[g][v] = np.clip(result.x, 0, None) / np.clip(result.x, 0, None).sum()
    return weights


def apply_weights(data, weights, groups):
    out = np.empty_like(data["Y"])
    for g, hours in groups.items():
        for hour in hours:
            here = data["utc"] == hour
            if not here.any():
                continue
            stack = members(data, hour)
            block = np.empty_like(data["Y"][here])
            for v in range(4):
                block[..., v] = sum(w * m[here][..., v] for w, m in zip(weights[g][v], stack))
            out[here] = block
    return out


def paso4_weights(manifest, groups):
    """Los pesos de paso4 en el formato [nets, ridge, ridge_hora, analogs, gfs] para cada grupo."""
    out = {}
    for g, hours in groups.items():
        regime = manifest["regimes"][0 if hours == [0] else 1]
        assert hours == [0] or 0 not in hours, "un grupo no puede mezclar las 00 UTC con otras horas"
        row = [sum(regime["networks"].values())] + [regime.get(n, 0.0) for n in LINEAR]
        row += [0.0] * (len(member_names()) - len(row))
        out[g] = np.array([row] * 4)
    return out


def shrink(weights, base, alpha):
    """(1 - alpha)·ajustados + alpha·paso4: alpha = 1 es paso4."""
    return {g: (1 - alpha) * weights[g] + alpha * base[g] for g in weights}


GROUPINGS = {
    "2grupos": {"G0": [0], "G1": [3, 6, 9, 12, 15, 18, 21]},
    "3grupos": {"G0": [0], "G1": [3], "G2": [6, 9, 12, 15, 18, 21]},
    "4grupos": {"G0": [0], "G1": [3], "G2": [6, 9, 12], "G3": [15, 18, 21]},
    "8horas": {f"H{h:02d}": [h] for h in HOURS},
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="oof")
    parser.add_argument("--folds", nargs="+", default=["A", "B"])
    parser.add_argument("--manifest", default="models/paso4_00utc/ensemble.json")
    parser.add_argument("--export", help="json con los pesos ajustados en todos los folds (agrupación elegida)")
    parser.add_argument("--grouping", default="4grupos")
    parser.add_argument("--alphas", type=float, nargs="+", default=[0.0, 0.25, 0.5, 0.75])
    parser.add_argument("--alpha", type=float, default=0.5, help="acercamiento a paso4 de los pesos exportados")
    parser.add_argument("--only", nargs="*", help="usar solo estas recetas")
    parser.add_argument("--neighbors", action="store_true", help="añadir miembros vecinos t±1 (suavizado)")
    args = parser.parse_args()
    global NEIGHBORS, ONLY
    NEIGHBORS = args.neighbors
    ONLY = set(args.only) if args.only else None
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    datas = {f: load_fold(args.root, f, manifest) for f in args.folds}
    for f, d in datas.items():
        print(f"fold {f}: {len(d['rows'])} h | recetas {sorted(d['recipes'])} | cobertura G1 {d['nets_coverage']:.2f}"
              f" G0 {d['nets_g0_coverage']:.2f}")
        print(f"  paso4 {score(paso4(d, manifest), d['Y']):.4f} | nets {score(d['nets'], d['Y']):.4f} | "
              + " | ".join(f"{n} {score(d[n], d['Y']):.4f}" for n in LINEAR))
        per_hour = []
        for hour in HOURS:
            here = d["utc"] == hour
            per_hour.append(f"{hour:02d}:{score(paso4(d, manifest)[here], d['Y'][here]):.3f}")
        print("  paso4 por hora " + " ".join(per_hour))

    base_scores = {f: score(paso4(d, manifest), d["Y"]) for f, d in datas.items()}
    for label, groups in GROUPINGS.items():
        base = paso4_weights(manifest, groups)
        fitted = {f: fit_weights([datas[x] for x in args.folds if x != f], groups) for f in args.folds}
        for alpha in args.alphas:
            # Dejar uno fuera: ajustar en los demás folds y medir en este.
            gains = [score(apply_weights(datas[f], shrink(fitted[f], base, alpha), groups), datas[f]["Y"])
                     - base_scores[f] for f in args.folds]
            print(f"{label:8s} α={alpha:.2f} ganancia fuera de muestra {np.mean(gains):+.4f} "
                  f"por fold {dict(zip(args.folds, np.round(gains, 4).tolist()))}")

    groups = GROUPINGS[args.grouping]
    weights = shrink(fit_weights(list(datas.values()), groups), paso4_weights(manifest, groups), args.alpha)
    names = member_names()
    for g in groups:
        print(g, groups[g])
        for v, var in enumerate(M.VARS):
            print(f"   {var}: " + " ".join(f"{n} {w:.3f}" for n, w in zip(names, weights[g][v])))
    if args.export:
        payload = {"grouping": args.grouping, "groups": groups, "members": names,
                   "weights": {g: weights[g].tolist() for g in groups}, "folds": args.folds,
                   "alpha": args.alpha}
        Path(args.export).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"pesos -> {args.export}")


if __name__ == "__main__":
    main()
