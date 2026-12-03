"""
CSV de Kaggle con los modelos de paso4_00utc y pesos por grupo de horas UTC y por variable
(salida de stack.py --export). Las redes se mezclan entre sí con los pesos internos de paso4
(G0 a las 00 UTC, G1 en el resto); luego cada (grupo, variable) combina redes, ridge, ridge por
hora, análogos y GFS interpolado.

    python -u train/stacking/submit_stacked.py --models models/paso4_00utc --weights stack_weights.json \
        --out submissions/sub_stack.csv
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tautlite import analogs as A  # noqa: E402
from tautlite import data as D  # noqa: E402
from tautlite import metric as M  # noqa: E402
from tautlite import ridge as R  # noqa: E402
from tautlite import ridge_hora as H  # noqa: E402
from tautlite import submit as S  # noqa: E402


def network_mix(ensemble, store, rows, regime):
    names = ensemble["config"]["components"]
    used = [k for k, n in enumerate(names) if regime["networks"].get(n, 0.0) > 0]
    inside = sum(regime["networks"][names[k]] for k in used)
    return S.predict_maps([ensemble["models"][k] for k in used], store, rows,
                          [ensemble["mean"][k] for k in used], [ensemble["std"][k] for k in used],
                          clip_rh=False, weights=[regime["networks"][names[k]] / inside for k in used]
                          ).astype(np.float64)


def neighbor_members(ensemble, split, store, rows, utc, regime, nets, ridge):
    """
    Promedio de la predicción en t-1 y t+1 (misma corrida: nunca a las 00 UTC) de la mezcla de redes G1 y
    del ridge. Si falta una vecina se usa la otra; si faltan las dos, la de t.
    """
    times = D.parse_times(split["times"])
    position = {t: k for k, t in enumerate(times)}
    pairs = {}
    for k, row in enumerate(rows):
        if utc[k] == 0:
            continue
        found = [position.get(times[row] + np.timedelta64(d, "h")) for d in (-1, 1)]
        pairs[k] = [i for i in found if i is not None]
    needed = np.array(sorted({i for pair in pairs.values() for i in pair}))
    at = {i: n for n, i in enumerate(needed)}
    nets_all = network_mix(ensemble, store, needed, regime)
    ridge_all = R.predict(ensemble["ridge"]["model"], split["X"], split["times"], ensemble["interp"],
                          rows=needed).astype(np.float64)
    out = {"nets_nb": nets.copy(), "ridge_nb": ridge.copy()}
    for k, pair in pairs.items():
        if pair:
            out["nets_nb"][k] = np.mean([nets_all[at[i]] for i in pair], axis=0)
            out["ridge_nb"][k] = np.mean([ridge_all[at[i]] for i in pair], axis=0)
    return out


def predict_stacked(ensemble, split, store, rows, stack):
    rows = np.asarray(rows)
    utc = np.array([int(str(split["times"][i])[8:10]) for i in rows])
    regimes = {0: ensemble["regimes"][0], 1: ensemble["regimes"][1]}
    assert regimes[0]["hours"] == [0], "se espera G0 = 00 UTC"
    arguments = (split["X"], split["times"], ensemble["interp"])
    linear = {
        "ridge": R.predict(ensemble["ridge"]["model"], *arguments, rows=rows).astype(np.float64),
        "ridge_hora": H.predict(ensemble["ridge_hora"]["model"], *arguments, rows=rows).astype(np.float64),
        "analogs": A.predict(ensemble["analogs"]["model"], *arguments, rows=rows).astype(np.float64),
        "gfs": R.interpolated(np.asarray(split["X"], dtype=np.float64)[rows], ensemble["interp"]),
    }
    nets = np.empty((len(rows), 70, 35, 4))
    zero = utc == 0
    if zero.any():
        nets[zero] = network_mix(ensemble, store, rows[zero], regimes[0])
    if (~zero).any():
        nets[~zero] = network_mix(ensemble, store, rows[~zero], regimes[1])
    members = {"nets": nets, **linear}
    if {"nets_nb", "ridge_nb"} & set(stack["members"]):
        members.update(neighbor_members(ensemble, split, store, rows, utc, regimes[1], nets, linear["ridge"]))
    result = np.full((len(rows), 70, 35, 4), np.nan)
    for group, hours in stack["groups"].items():
        here = np.isin(utc, hours)
        weights = np.asarray(stack["weights"][group])            # (4 variables, miembros)
        assert np.allclose(weights.sum(axis=1), 1) and (weights >= 0).all()
        for v in range(4):
            result[here, ..., v] = sum(w * members[name][here][..., v]
                                       for w, name in zip(weights[v], stack["members"]))
    assert np.isfinite(result).all(), "hay horas sin grupo de pesos"
    maps = result.astype(np.float32)
    maps[..., 0] = np.clip(maps[..., 0], 0.0, 100.0)
    return maps


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default="models/paso4_00utc")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    stack = json.loads(Path(args.weights).read_text(encoding="utf-8"))
    device = "cuda" if torch.cuda.is_available() else "cpu"
    ensemble = S.load_ensemble(args.models, device)
    test = D.load_split("test")
    store = S.make_store(test, ensemble, device)
    evaluated = np.where(M.is_evaluated(test["times"]))[0]
    maps = predict_stacked(ensemble, test, store, evaluated, stack)
    sample = pd.read_csv(D.find_file("sample_submission.csv"))
    frame = S.build_submission(maps, test["times"][evaluated], sample["id"].to_numpy())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out, index=False, float_format="%.6f")
    print(f"escrito {out} ({out.stat().st_size / 1e6:.1f} MB)")
    checks = S.verify_submission(out, sample)
    for name, ok, detail in checks:
        print(f"{'OK ' if ok else 'MAL'} {name}" + (f" — {detail}" if detail else ""))
    raise SystemExit(0 if all(ok for _, ok, _ in checks) else 1)


if __name__ == "__main__":
    main()
