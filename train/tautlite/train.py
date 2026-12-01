"""
Entrenamiento: semillas, loss, optimizador, gradient accumulation, schedule,
folds con early stopping y entrenamiento final.

Uso (desde la raíz del repositorio, con PYTHONPATH=train):
    python -u -m tautlite.train --fold A
    python -u -m tautlite.train --fold B
    python -u -m tautlite.train --final --epochs 40 --seed 0

En una GPU con 16 GB (Kaggle): añadir --micro-batch 32 --accum-steps 1.
"""
import argparse
import copy
import csv
import json
import math
import random
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from . import data as D
from . import metric as M
from .model import build_model, crop_patches
from .submit import predict_maps


@dataclass
class TrainConfig:
    # Batch efectivo = micro_batch × accum_steps. Como la red solo usa LayerNorm,
    # acumular es matemáticamente igual a un batch grande, con menos memoria.
    micro_batch: int = 16
    accum_steps: int = 2
    lr: float = 5e-4
    min_lr: float = 1e-6
    weight_decay: float = 0.05
    betas: tuple = (0.9, 0.999)
    grad_clip: float = 1.0
    warmup_epochs: int = 5
    max_epochs: int = 100          # también es el horizonte del cosine
    patience: int = 15             # 0 = sin early stopping
    # Regularización y variantes (los valores por defecto son la corrida v1).
    ema_decay: float = 0.0         # 0 = sin EMA; si se usa, se evalúa y guarda el EMA
    drop_path: float = 0.0
    input_noise: float = 0.0       # σ del ruido como fracción de la desviación de cada variable
    channels: tuple = (32, 64, 128)
    head_dim: int = 16
    conv_blocks: bool = False      # ablación E2
    wrf_clim: bool = False         # paso 2b: climatología horaria del WRF como 4 canales más
    arch: str = "taut"             # "lite" = Lite U-Net 2D (paso 6)
    bottleneck_blocks: int = 2     # solo Lite U-Net
    # Ronda 2 (solo Lite U-Net salvo recency).
    base: str = "gfs"              # base del residual: 'gfs', 'clim' o 'hybrid' (ver HourlyStore.reference)
    orography: bool = False        # forzamiento orográfico w por frame y curvatura estática
    frames: int = 5                # 3 = solo t-1, t, t+1
    recency: float = 0.0           # peso de muestra 1 + recency·día_relativo (media 1)
    context: bool = False          # E5: GFS completo 17×13 -> FiLM en el bottleneck
    history: bool = False          # E6: 19 canales con la historia del GFS de las 24 h previas
    run_memory: bool = False       # E7: lead desde las 00 UTC y memoria de la corrida del día
    lead: bool = False             # E7b: solo el canal lead
    coarse: bool = False           # E8: rama gruesa 17×13 concatenada a la entrada (E8b: + --context)
    time_film: str = "none"        # E9: 'all' o 'dec' (E9b)
    multiscale: bool = False       # E10
    global_vector: bool = False    # E10b
    dropout: float = 0.0           # E11: Dropout2d tras cada bloque residual
    patch: tuple = (0, 0)          # E11: (alto, ancho) del parche de entrenamiento; (0, 0) = dominio entero
    no_latlon: bool = False        # E11: quitar los canales lat/lon
    var_weights: tuple = (1.0, 1.0, 1.0, 1.0)      # E12: peso de RH, T, U, V en la loss
    highfreq_loss: float = 0.0     # E49: lambda de MSE de alta frecuencia estandarizada U/V (sigma=4)
    sun: int = 0                   # E14: 1 = insolación sobre la ladera, 2 = + cos(cenit)
    valley: bool = False           # E16: profundidad de valle (6 canales estáticos)
    sx: bool = False               # E19: abrigo/exposición al viento (Sx) por muestra
    stability: bool = False        # E25: índices de estabilidad en la FiLM y canal de humedad específica
    ridge_base: str = ""           # E27: .npy (N, 70, 35, 4) con la base; se usa con base='ridge'
    ridge_input: str = ""          # E27b: .npy del ridge como 4 canales de entrada extra
    level_t: tuple = (0.0, 0.0)    # E29: delta ~ U(bajo, alto) K sumado a T del GFS (y a G_T) al entrenar
    level_rh: tuple = (0.0, 0.0)   # E29b: igual para RH (puntos), recortando a [0, 100]
    level_prob: float = 0.5        # probabilidad por muestra (independiente para T y RH)
    level_wind: tuple = (0.0, 0.0)  # E38: s ~ U(bajo, alto) multiplica U, V del GFS, de la base y del target
    wind_prob: float = 0.5
    mixup: float = 0.0             # E39: alfa de la Beta; 0 = sin mixup
    mixup_prob: float = 0.5
    thermo_t: tuple = (0.0, 0.0)   # E43: delta de T conservando la humedad (con probabilidad level_prob)
    thermo_q: tuple = (0.0, 0.0)   # E43: factor de la humedad específica (con probabilidad q_prob)
    q_prob: float = 0.5
    cycles: int = 1                # E46: ciclos de coseno; se guarda snapshot_k.pt al final de cada uno
    sample_weights: str = ""       # E23: .npy con el peso de cada hora de train.npz (media 1 en el train)
    # E15 se activa con base='alt'.
    # Diagnóstico (no cambian el modelo).
    days_fraction: float = 1.0     # curva de datos: fracción de los DÍAS del train del fold
    days_seed: int = 0             # semilla del submuestreo de días
    log_train: bool = False        # registrar el score en train (horas evaluadas) cada época
    # Ronda 6, diversidad de arquitectura (solo Lite U-Net).
    attention_heads: int = 0       # A1: self-attention en el cuello
    block: str = "res"             # A2: "convnext"
    split_decoders: bool = False   # A3: decodificadores separados para RH, T y (U, V)
    checkpoint_every: int = 0      # guarda epoch_NNN.pt (pesos del EMA si está activo) cada N épocas
    run_state: bool = False        # E57: GFS(00 UTC del día) y media 00..t como 8 canales extra
    pseudo: str = ""               # E59: .npz (rows, target) con pseudo-etiquetas de las ENTRADAS de validación
    pseudo_weight: float = 1.0     # E59: peso de cada pseudo-muestra en la loss

    def model_kwargs(self):
        in_channels = (len(D.CHANNEL_NAMES) + (4 if self.wrf_clim else 0) + (2 if self.orography else 0)
                       + (D.N_HISTORY if self.history else 0) + (D.N_RUN_CHANNELS if self.run_memory else 0)
                       + (1 if self.lead else 0) + self.sun + (D.N_VALLEY if self.valley else 0) + (D.N_SX if self.sx else 0)
                       + (D.N_STABILITY_CHANNELS if self.stability else 0) + (4 if self.ridge_input else 0)
                       + (D.N_STATE if self.run_state else 0))
        # Solo si no son los valores por defecto: las configuraciones anteriores quedan idénticas.
        extra = {key: value for key, value, default in
                 [("attention_heads", self.attention_heads, 0), ("block", self.block, "res"),
                  ("split_decoders", self.split_decoders, False), ("run_state", self.run_state, False)]
                 if value != default}
        if self.arch == "lite":
            return {**extra, "arch": "lite", "channels": list(self.channels),
                    "bottleneck_blocks": self.bottleneck_blocks, "drop_path_rate": self.drop_path,
                    "in_channels": in_channels, "orography": self.orography, "frames": self.frames,
                    "base": self.base, "context": self.context, "history": self.history,
                    "run_memory": self.run_memory, "lead": self.lead, "coarse": self.coarse,
                    "time_film": self.time_film, "multiscale": self.multiscale,
                    "global_vector": self.global_vector, "dropout": self.dropout, "latlon": not self.no_latlon,
                    "sun": self.sun, "valley": self.valley, "sx": self.sx, "stability": self.stability,
                    "ridge_input": bool(self.ridge_input)}
        assert not extra, "solo en la Lite U-Net"
        assert not (self.sun or self.valley or self.sx or self.stability or self.ridge_input), "solo en la Lite U-Net"
        assert (self.base == "gfs" and not self.orography and self.frames == 5 and not self.context
                and not self.history and not self.run_memory and not self.lead and not self.coarse), \
            "solo en la Lite U-Net"
        return {"channels": list(self.channels), "head_dim": self.head_dim,
                "drop_path_rate": self.drop_path, "conv_blocks": self.conv_blocks,
                "in_channels": in_channels}

    @property
    def batch_size(self):
        return self.micro_batch * self.accum_steps


def set_seed(seed):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def loss_fn(z_pred, z_true):
    """
    MSE sobre las 4 variables y los 70×35 píxeles (ya recortados, sin halo).
    Sin pesos: z ya está dividido por C, así que cada término es MSE_v / c_v².
    """
    return F.mse_loss(z_pred.float(), z_true)


def build_optimizer(model, config):
    """AdamW sin decay en LayerNorm, bias ni tablas de posición."""
    decay, no_decay = [], []
    for name, parameter in model.named_parameters():
        # Todo parámetro 1D es un bias o un peso de LayerNorm.
        if parameter.ndim == 1 or name.endswith(("rel_bias_table", "attention.pos")):
            no_decay.append(parameter)
        else:
            decay.append(parameter)
    groups = [{"params": decay, "weight_decay": config.weight_decay},
              {"params": no_decay, "weight_decay": 0.0}]
    return torch.optim.AdamW(groups, lr=config.lr, betas=config.betas)


def autocast(device):
    """AMP fp16 solo en GPU (la T4 no tiene bf16). En CPU se entrena en fp32."""
    device_type = torch.device(device).type
    return torch.autocast(device_type, dtype=torch.float16, enabled=device_type == "cuda")


def learning_rate(step, steps_per_epoch, config):
    """
    Warmup lineal (warmup_epochs) y cosine hasta min_lr en max_epochs.
    `step` cuenta pasos EFECTIVOS (actualizaciones del optimizador), no micro-batches.
    """
    warmup = config.warmup_epochs * steps_per_epoch
    total = config.max_epochs * steps_per_epoch
    if step < warmup:
        return config.lr * (step + 1) / warmup
    if config.cycles > 1:
        # E46: ciclos iguales; el warmup está dentro del primero y cada ciclo baja de lr a min_lr.
        length = total // config.cycles
        cycle = min(step // length, config.cycles - 1)
        start = max(cycle * length, warmup)
        progress = min((step - start) / max((cycle + 1) * length - 1 - start, 1), 1.0)
        return config.min_lr + 0.5 * (config.lr - config.min_lr) * (1 + math.cos(math.pi * progress))
    progress = min((step - warmup) / max(total - 1 - warmup, 1), 1.0)
    return config.min_lr + 0.5 * (config.lr - config.min_lr) * (1 + math.cos(math.pi * progress))


# --------------------------------------------------------------------------- un paso
class EMA:
    """
    Promedio móvil exponencial de los pesos, con corrección de sesgo (como en Adam):
    es una media ponderada SOLO de los pesos ya entrenados. Sin la corrección, tras
    3000 pasos todavía quedaría ~4% de la inicialización aleatoria dentro.
    """

    def __init__(self, model, decay):
        self.decay, self.updates = decay, 0
        self.model = copy.deepcopy(model).eval().requires_grad_(False)

    @torch.no_grad()
    def update(self, model):
        self.updates += 1
        weight = (1 - self.decay) / (1 - self.decay ** self.updates)     # 1 en el primer paso
        for average, parameter in zip(self.model.parameters(), model.parameters()):
            average.lerp_(parameter, weight)


def recency_weights(times, train_idx, strength):
    """
    (N,) peso de cada hora: 1 + strength·día_relativo (0 = primer día del train, 1 = último),
    dividido para que la media sobre el train sea 1. Fuera del train queda en 0.
    """
    days = D.parse_times(times)[train_idx].astype("datetime64[D]").astype(np.int64)
    relative = (days - days.min()) / (days.max() - days.min())
    weights = 1.0 + strength * relative
    result = np.zeros(len(times), dtype=np.float32)
    result[train_idx] = weights / weights.mean()
    return result


def patch_loss(prediction, z, offsets, size, var_weights):
    """
    Loss de un parche: solo los píxeles reales (sin halo). z (B,4,70,35) es el target completo;
    se coloca en la grilla 72×40 y se recorta igual que la entrada.
    """
    full = z.new_zeros(len(z), 5, *D.HALO_SHAPE)
    full[:, :4, D.CROP_ROWS, D.CROP_COLS] = z
    full[:, 4, D.CROP_ROWS, D.CROP_COLS] = 1.0                    # canal 4 = píxel válido
    patch = crop_patches(full, offsets, size)
    valid = patch[:, 4:]
    squared = (prediction.float() - patch[:, :4]) ** 2 * var_weights.view(1, 4, 1, 1)
    return ((squared * valid).sum(dim=(1, 2, 3)) / (4 * valid.sum(dim=(1, 2, 3)))).mean()


def draw_level_shift(count, level, generator, device):
    """
    (count, 4): desplazamiento de RH, T, U, V de cada muestra. level = (rango_t, rango_rh, probabilidad).
    Cada variable se desplaza con esa probabilidad, con su propia moneda.
    """
    level_t, level_rh, probability = level
    shift = torch.zeros(count, 4, device=device)
    for variable, (low, high) in ((1, level_t), (0, level_rh)):
        if low == 0 and high == 0:
            continue
        assert low < high
        applied = torch.rand(count, generator=generator, device=device) < probability
        delta = low + (high - low) * torch.rand(count, generator=generator, device=device)
        shift[:, variable] = delta * applied
    return shift


def draw_thermo(count, thermo, generator, device):
    """(delta (count,), factor (count,)). thermo = (rango_t, p_t, rango_q, p_q)."""
    (low_t, high_t), p_t, (low_q, high_q), p_q = thermo
    uniform = lambda: torch.rand(count, generator=generator, device=device)
    delta = torch.where(uniform() < p_t, low_t + (high_t - low_t) * uniform(), torch.zeros(count, device=device))
    factor = torch.where(uniform() < p_q, low_q + (high_q - low_q) * uniform(), torch.ones(count, device=device))
    return delta, factor


def draw_wind_scale(count, wind, generator, device):
    """(count,): factor del viento de cada muestra; 1 donde no se aplica. wind = (bajo, alto, probabilidad)."""
    low, high, probability = wind
    assert 0 < low < high
    applied = torch.rand(count, generator=generator, device=device) < probability
    factor = low + (high - low) * torch.rand(count, generator=generator, device=device)
    return torch.where(applied, factor, torch.ones_like(factor))


def draw_mix(count, mix, device):
    """(count,): lambda de cada muestra (1 = sin mezcla). mix = (alfa, probabilidad, generador numpy)."""
    alpha, probability, rng = mix
    lam = np.where(rng.random(count) < probability, rng.beta(alpha, alpha, count), 1.0)
    return torch.tensor(lam, dtype=torch.float32, device=device)


def blend(first, second, lam):
    """lam · first + (1 - lam) · second, con un lambda por muestra."""
    shape = (len(lam),) + (1,) * (first.ndim - 1)
    return lam.view(shape) * first + (1 - lam.view(shape)) * second


def accumulate_gradients(model, scaler, store, batch_idx, mean, std, micro_batch,
                         noise_sigma=None, generator=None, sample_weight=None,
                         patch=(0, 0), var_weights=None, level=None, wind=None, mix=None, thermo=None,
                         highfreq_loss=0.0):
    """
    Backward de un batch efectivo en micro-batches. No actualiza pesos.

    Cada loss se pondera por (muestras del micro-batch / muestras del batch): con
    16 + 16 es "dividir entre 2", y en el último batch incompleto de la época sigue
    dando el mismo gradiente que un solo batch.
    """
    total_loss = 0.0

    def prepare(indices):
        # E29: se desplazan las entradas (y con ellas G); z = (Y - G) / C queda igual.
        shift = None if level is None else draw_level_shift(len(indices), level, generator, store.device)
        # E38: el viento se multiplica en las entradas y, con G y Y, en el residual de U y V.
        scale = None if wind is None else draw_wind_scale(len(indices), wind, generator, store.device)
        moist = None if thermo is None else draw_thermo(len(indices), thermo, generator, store.device)
        x = store.inputs(indices, mean, std, noise_sigma, generator, shift=shift, scale=scale, thermo=moist)
        z = (store.target(indices, model.base) if moist is None          # siempre del GFS limpio
             else store.target_thermo(indices, moist, model.base))
        if scale is not None:
            z = z.clone()
            z[:, 2:] *= scale.view(-1, 1, 1, 1)
        return x, z, store.model_extras(model, indices, mean, std, shift, scale, moist)

    if mix is not None:                                           # E39: pareja al azar del batch efectivo
        partners = np.asarray(batch_idx)[mix[2].permutation(len(batch_idx))]
    for start in range(0, len(batch_idx), micro_batch):
        chunk = batch_idx[start:start + micro_batch]
        x, z, extra = prepare(chunk)
        lam = None
        if mix is not None:
            other = partners[start:start + micro_batch]
            x_other, z_other, extra_other = prepare(other)
            lam = draw_mix(len(chunk), mix, store.device)
            x, z = blend(x, x_other, lam), blend(z, z_other, lam)       # base y target mezclados: z lineal
            if extra:
                extra = (blend(extra[0], extra_other[0], lam), *extra[1:])
        offsets = None
        if patch[0]:
            limits = torch.tensor([D.HALO_SHAPE[0] - patch[0] + 1, D.HALO_SHAPE[1] - patch[1] + 1], device=x.device)
            offsets = (torch.rand(len(chunk), 2, generator=generator, device=x.device) * limits).long()
        with autocast(x.device):
            prediction = model(x, *extra) if offsets is None else model(x, *extra, crop=(offsets, patch))
        if offsets is not None:
            weights = torch.ones(4, device=x.device) if var_weights is None else var_weights
            loss = patch_loss(prediction, z, offsets, patch, weights) * (len(chunk) / len(batch_idx))
        elif var_weights is not None:
            squared = (prediction.float() - z) ** 2 * var_weights.view(1, 4, 1, 1)
            loss = squared.mean() * (len(chunk) / len(batch_idx))
        elif sample_weight is None:
            loss = loss_fn(prediction, z) * (len(chunk) / len(batch_idx))
        else:
            per_sample = ((prediction.float() - z) ** 2).mean(dim=(1, 2, 3))
            weight = sample_weight[store._index(chunk)]
            if lam is not None:
                weight = blend(weight, sample_weight[store._index(other)], lam)
            loss = (per_sample * weight).sum() / len(batch_idx)
        if highfreq_loss:
            assert offsets is None, "E49 se define en el dominio completo, no con parches"
            # H_sigma = x - GaussianFilter(x, sigma=4, reflect), aplicado al error
            # estandarizado de U/V. El padding reproduce scipy.ndimage 'reflect'
            # (simetría que incluye el píxel de borde).
            uv_error = (prediction.float() - z)[:, 2:4]
            radius, sigma = 16, 4.0             # scipy truncate=4 -> radio 16
            positions = torch.arange(-radius, radius + 1, device=x.device, dtype=torch.float32)
            kernel = torch.exp(-0.5 * (positions / sigma) ** 2)
            kernel = kernel / kernel.sum()

            def reflect_indices(length):
                index = torch.arange(-radius, length + radius, device=x.device).remainder(2 * length)
                return torch.where(index < length, index, 2 * length - 1 - index).long()

            padded = uv_error.index_select(-1, reflect_indices(uv_error.shape[-1]))
            padded = padded.index_select(-2, reflect_indices(uv_error.shape[-2]))
            low = F.conv2d(padded, kernel.view(1, 1, 1, -1).expand(2, 1, 1, -1), groups=2)
            low = F.conv2d(low, kernel.view(1, 1, -1, 1).expand(2, 1, -1, 1), groups=2)
            hf_loss = (uv_error - low).square().mean()
            loss = loss + highfreq_loss * hf_loss * (len(chunk) / len(batch_idx))
        scaler.scale(loss).backward()
        total_loss += loss.item()
    return total_loss


def train_step(model, optimizer, scaler, store, batch_idx, mean, std, config,
               noise_sigma=None, generator=None, sample_weight=None, mix_rng=None):
    """Un paso efectivo: acumular, des-escalar, clip, actualizar."""
    optimizer.zero_grad(set_to_none=True)
    var_weights = None
    if tuple(config.var_weights) != (1.0, 1.0, 1.0, 1.0):
        var_weights = torch.tensor(config.var_weights, dtype=torch.float32, device=store.device)
        assert abs(float(var_weights.mean()) - 1) < 1e-4, "los pesos por variable deben tener media 1"
    level = None
    if any(config.level_t) or any(config.level_rh):
        assert generator is not None
        level = (tuple(config.level_t), tuple(config.level_rh), config.level_prob)
    wind = None
    if any(config.level_wind):
        assert generator is not None
        wind = (*config.level_wind, config.wind_prob)
    mix = (config.mixup, config.mixup_prob, mix_rng) if config.mixup > 0 else None
    thermo = None
    if any(config.thermo_t) or any(config.thermo_q):
        assert generator is not None and any(config.thermo_t) and any(config.thermo_q)
        thermo = (tuple(config.thermo_t), config.level_prob, tuple(config.thermo_q), config.q_prob)
    loss = accumulate_gradients(model, scaler, store, batch_idx, mean, std, config.micro_batch,
                                noise_sigma, generator, sample_weight, tuple(config.patch), var_weights, level,
                                wind, mix, thermo, config.highfreq_loss)
    scaler.unscale_(optimizer)               # el clip debe ver los gradientes reales
    torch.nn.utils.clip_grad_norm_(model.parameters(), config.grad_clip)
    scaler.step(optimizer)                   # se salta solo si hubo overflow en fp16
    scaler.update()
    return loss


# --------------------------------------------------------------------------- loop
def evaluate(model, store, indices, mean, std, config, Y, climatology, hours):
    """Score oficial, relativo a la climatología del fold y RMSE sobre `indices`."""
    prediction = predict_maps([model], store, indices, mean, std, config.micro_batch)
    score, rmse = M.official_score(prediction, Y[indices])
    return {"score": score,
            "score_vs_climatology": M.score_vs_climatology(prediction, Y[indices], climatology[hours[indices]]),
            "rmse": {v: float(r) for v, r in zip(M.VARS, rmse)}}


def set_pseudo_targets(store, Y, train_idx, val_idx, path, weight):
    """
    E59: añade al entrenamiento las entradas de la validación del fold con las predicciones de otro
    modelo (el teacher) como objetivo. El objetivo del store queda así: train = Y real; validación =
    pseudo-etiqueta; todo lo demás NaN. La Y real de validación NO está en el store: si el entrenamiento
    la necesitara, la loss saldría NaN. La evaluación usa su propia copia de Y.
    Devuelve (índices de entrenamiento, peso por hora).
    """
    saved = np.load(path)
    assert np.array_equal(saved["rows"], val_idx), "las pseudo-etiquetas no son de este fold"
    assert not np.intersect1d(train_idx, val_idx).size and weight > 0
    target = np.full(Y.shape, np.nan, dtype=np.float32)
    target[train_idx] = Y[train_idx]
    target[val_idx] = saved["target"]
    store.Y = torch.from_numpy(np.ascontiguousarray(target.transpose(0, 3, 1, 2))).to(store.device)
    weights = torch.zeros(len(store), dtype=torch.float32, device=store.device)
    weights[torch.as_tensor(train_idx, device=store.device)] = 1.0
    weights[torch.as_tensor(val_idx, device=store.device)] = float(weight)
    return np.concatenate([train_idx, val_idx]), weights


def export_component(export_dir, name, model, config, seed, epochs, train_hours, mean, std,
                     climatology, statics, W):
    """
    Guarda un miembro de un ensamble: <name>.pt (solo pesos) y <name>.json con todo lo
    necesario para reconstruirlo. Cada componente tiene su nombre, así no se pisan.
    Los estáticos, la interpolación y la climatología son comunes a todo el ensamble.
    """
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), export_dir / f"{name}.pt")
    np.save(export_dir / "static_channels.npy", statics)
    np.savez_compressed(export_dir / "interp_matrix.npz", W=W)
    if climatology is not None:
        np.savez_compressed(export_dir / "clim_hourly.npz", climatology=climatology.astype(np.float32))
    component = {
        "name": name, "weights": f"{name}.pt", "seed": seed, "epochs": epochs, "train_hours": train_hours,
        "model": config.model_kwargs(), "uses_climatology": config.wrf_clim,
        "channels": D.CHANNEL_NAMES + ([f"clim_{v}" for v in M.VARS] if config.wrf_clim else []),
        "norm_stats": {"mean": [float(v) for v in mean], "std": [float(v) for v in std]},
        "train_config": asdict(config),
    }
    (export_dir / f"{name}.json").write_text(json.dumps(component, indent=2), encoding="utf-8")


def run_training(config, seed, out_dir, fold=None, epochs=None, device=None, export_dir=None, name=None):
    """
    fold='A'/'B': entrena con el train del fold, valida cada época con la métrica
    oficial y guarda best.pt y last.pt (del EMA si está activo).
    fold=None: entrena `epochs` épocas con todo train.npz y guarda el modelo final;
    con export_dir y name lo guarda como componente de un ensamble.
    """
    assert (fold is None) == (epochs is not None), "usar --fold o (--final y --epochs)"
    assert (export_dir is None) == (name is None), "--export-dir y --name van juntos"
    assert export_dir is None or fold is None, "solo se exportan componentes entrenados con --final"
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    static = D.load_static()
    train = D.load_split("train")
    Y = train["Y"]
    hours = np.array([int(t[8:10]) for t in train["times"]])
    W = D.build_interp_matrix(static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
    statics = D.build_static_channels(static["dem"], static["wrf_lats"], static["wrf_lons"])
    store = D.HourlyStore(train["X"], train["times"], W, statics, Y=Y, device=device)

    if fold:
        train_idx, val_idx = D.fold_indices(train["times"], fold)
        if config.days_fraction < 1:
            # Días completos al azar; normalización y todo lo demás sale de los que quedan.
            days = np.array([str(t)[:8] for t in train["times"][train_idx]])
            unique = np.unique(days)
            keep = int(round(config.days_fraction * len(unique)))
            chosen = np.random.default_rng(config.days_seed).choice(unique, keep, replace=False)
            train_idx = train_idx[np.isin(days, chosen)]
            print(f"submuestreo: {keep} de {len(unique)} días ({len(train_idx)} h)")
        climatology = M.fold_climatology(Y, train["times"], train_idx)
        total_epochs = config.max_epochs
    else:
        train_idx, val_idx = np.arange(len(store)), None
        total_epochs = epochs

    wrf_climatology = None
    if config.wrf_clim:
        # Usa Y, así que sale SOLO de las horas de train de esta corrida.
        wrf_climatology = M.fold_climatology(Y, train["times"], train_idx)
        store.set_climatology(wrf_climatology)
        np.savez_compressed(out_dir / "clim_hourly.npz", climatology=wrf_climatology.astype(np.float32))

    # Normalización y ruido SOLO a partir de las horas de train de esta corrida.
    mean, std = D.compute_norm_stats(store.fields.cpu().numpy(), train_idx)
    noise_sigma = None
    if config.input_noise > 0:
        noise_sigma = config.input_noise * train["X"][train_idx].std(axis=(0, 1, 2), dtype=np.float64)
    assert config.base in ("gfs", "alt", "ridge", "td") or config.wrf_clim, "una base climatológica necesita --wrf-clim"
    if config.base == "td":
        assert config.arch == "lite" and export_dir is None, "E31 todavía solo en folds"
        store.set_dewpoint()
        store.td_scale = store.dewpoint_scale(train_idx)
    assert (config.base == "ridge") == bool(config.ridge_base), "--base ridge y --ridge-base van juntos"
    if config.base == "ridge":
        # R es específica del fold: debe existir exactamente en su train y su validación. Con el
        # archivo de otro fold habría horas de train cuya base vio su propia Y.
        assert fold and export_dir is None, "E27 todavía solo en folds"
        R = np.load(config.ridge_base)
        present = np.where(np.isfinite(R).all(axis=(1, 2, 3)))[0]
        assert np.array_equal(present, np.union1d(train_idx, val_idx)), "la base ridge no es de este fold"
        store.set_ridge(R)
    if config.sun:
        store.set_sun(static["dem"], static["wrf_lats"], static["wrf_lons"], config.sun)
    if config.valley:
        store.set_valley(static["dem"])
    if config.run_state:
        assert not config.run_memory
        store.set_state()
    if export_dir and (config.sun or config.valley):
        # El producto recalcula estos canales a partir del terreno, que viaja con los pesos.
        Path(export_dir).mkdir(parents=True, exist_ok=True)
        np.savez(Path(export_dir) / "terrain.npz", dem=static["dem"], wrf_lats=static["wrf_lats"],
                 wrf_lons=static["wrf_lons"])
    if config.base == "alt":
        # γ por hora UTC SOLO con las horas de train de esta corrida.
        delta_z = D.gfs_height_difference(static["dem"], static["gfs_lats"], static["gfs_lons"],
                                          static["wrf_lats"], static["wrf_lons"], W)
        G_temperature = store.fields[:, 1][:, D.CROP_ROWS, D.CROP_COLS].cpu().numpy()
        utc = np.array([int(str(t)[8:10]) for t in train["times"]])
        gamma = D.fit_lapse_rate(G_temperature, Y[..., 1], delta_z, utc, train_idx)
        store.set_altitude(delta_z, gamma)
        np.savez(out_dir / "altitude.npz", delta_z=delta_z, gamma=gamma)
        if export_dir:
            # Común a todos los componentes con base 'alt' del ensamble (mismo train, mismo ajuste).
            Path(export_dir).mkdir(parents=True, exist_ok=True)
            np.savez(Path(export_dir) / "altitude.npz", delta_z=delta_z, gamma=gamma)
    if config.orography:
        assert export_dir is None, "el producto todavía no guarda los rasgos de relieve"
        store.set_orography(D.build_orography(static["dem"]))
        forcing_mean, forcing_std = store.forcing_stats(train_idx)
        mean, std = np.append(mean, forcing_mean).astype(np.float32), np.append(std, forcing_std).astype(np.float32)
    if config.context or config.coarse:
        # El FiLM (E5) y la rama gruesa (E8) leen el mismo GFS nativo con la misma normalización.
        # Se pueden exportar: sus 4 medias y desviaciones van al final de norm_stats (9 valores).
        assert not config.orography and noise_sigma is None, "no implementado juntos"
        context_mean, context_std = store.context_stats(train_idx)
        mean = np.append(mean, context_mean).astype(np.float32)
        std = np.append(std, context_std).astype(np.float32)
    if config.history:
        # E6 = E5 + memoria larga. El test es posterior a todo train: nunca entra en la historia.
        assert config.context and export_dir is None and noise_sigma is None, "E6 se define sobre E5"
        store.set_history()
        history_mean, history_std = store.history_stats(train_idx)
        mean = np.append(mean, history_mean).astype(np.float32)
        std = np.append(std, history_std).astype(np.float32)
    if config.run_memory:
        # E7 = E5 + tiempo desde el reinicio.
        assert config.context and not config.history and export_dir is None and noise_sigma is None
        store.set_run_memory()
        run_mean, run_std = store.run_memory_stats(train_idx)
        mean = np.append(mean, run_mean).astype(np.float32)
        std = np.append(std, run_std).astype(np.float32)
    if config.lead:
        assert config.context and not config.run_memory and not config.history and export_dir is None
        store.lead_only = True
    if config.sx:
        # Al final de norm_stats: [5 meteo, (4 GFS grueso), 3 Sx].
        assert export_dir is None and not (config.history or config.run_memory or config.orography)
        store.set_sx(static["dem"])
        sx_mean, sx_std = store.sx_stats(train_idx)
        mean = np.append(mean, sx_mean).astype(np.float32)
        std = np.append(std, sx_std).astype(np.float32)
    if config.stability:
        # Al final de norm_stats: [..., q, pendiente, contraste, q media].
        assert export_dir is None and not (config.sx or config.history or config.run_memory or config.orography)
        store.set_stability(static)
        stability_mean, stability_std = store.stability_stats(train_idx)
        mean = np.append(mean, stability_mean).astype(np.float32)
        std = np.append(std, stability_std).astype(np.float32)
    if config.ridge_input:
        # Igual que la base ridge de E27: el archivo es específico del fold.
        assert fold and export_dir is None and noise_sigma is None, "E27b todavía solo en folds"
        R = np.load(config.ridge_input)
        present = np.where(np.isfinite(R).all(axis=(1, 2, 3)))[0]
        assert np.array_equal(present, np.union1d(train_idx, val_idx)), "el ridge de entrada no es de este fold"
        store.set_ridge_input(R)
    sample_weight = None
    if config.sample_weights:
        assert config.recency == 0
        weights = np.load(config.sample_weights)
        outside = np.setdiff1d(np.arange(len(store)), train_idx)
        assert len(weights) == len(store) and np.all(weights[outside] == 0), "los pesos no son de este fold"
        assert abs(weights[train_idx].mean() - 1) < 1e-4 and np.all(weights[train_idx] > 0)
        sample_weight = torch.from_numpy(weights.astype(np.float32)).to(device)
    if config.recency > 0:
        sample_weight = torch.from_numpy(recency_weights(train["times"], train_idx, config.recency)).to(device)

    fit_idx = train_idx
    if config.pseudo:
        assert fold and export_dir is None and sample_weight is None and noise_sigma is None
        fit_idx, sample_weight = set_pseudo_targets(store, Y, train_idx, val_idx, config.pseudo, config.pseudo_weight)

    set_seed(seed)
    model = build_model(**config.model_kwargs()).to(device)
    if config.base == "td":
        model.C[0, 0, 0, 0] = store.td_scale             # antes de copiar el EMA; viaja en el state_dict
        print(f"E31: escala del residual de Td en el train = {store.td_scale:.4f} °C")
    optimizer = build_optimizer(model, config)
    scaler = torch.amp.GradScaler("cuda", enabled=torch.device(device).type == "cuda")
    ema = EMA(model, config.ema_decay) if config.ema_decay else None
    evaluated_model = ema.model if ema else model            # el que se valida y se guarda
    shuffler = np.random.default_rng(seed)
    noise_generator = torch.Generator(device=device).manual_seed(seed)
    mix_rng = np.random.default_rng(seed + 12345)
    steps_per_epoch = math.ceil(len(fit_idx) / config.batch_size)
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()

    label = f"fold {fold}" if fold else "final"
    print(f"[{label}] seed {seed} | train {len(train_idx)} h | val {0 if val_idx is None else len(val_idx)} h | "
          f"batch {config.micro_batch}x{config.accum_steps} | {steps_per_epoch} pasos efectivos/época | {device}")
    print(f"[{label}] config {asdict(config)}")
    print(f"[{label}] parámetros {sum(p.numel() for p in model.parameters()):,} | "
          f"sigma ruido {None if noise_sigma is None else np.round(noise_sigma, 4).tolist()}")

    best = {"score": -np.inf, "epoch": 0}
    history, step = [], 0
    for epoch in range(1, total_epochs + 1):
        start = time.perf_counter()
        model.train()
        order = shuffler.permutation(fit_idx)
        loss_sum = 0.0
        for s in range(steps_per_epoch):
            batch_idx = order[s * config.batch_size:(s + 1) * config.batch_size]
            lr = learning_rate(step, steps_per_epoch, config)
            for group in optimizer.param_groups:
                group["lr"] = lr
            loss = train_step(model, optimizer, scaler, store, batch_idx, mean, std, config,
                              noise_sigma, noise_generator, sample_weight, mix_rng)
            if ema:
                ema.update(model)
            assert math.isfinite(loss), f"loss no finita en época {epoch}, paso {s}"
            loss_sum += loss * len(batch_idx)
            step += 1

        row = {"epoch": epoch, "lr": lr, "train_loss": loss_sum / len(fit_idx)}
        message = f"[{label}] época {epoch:3d} | lr {lr:.2e} | loss {row['train_loss']:.4f}"
        if fold:
            result = evaluate(evaluated_model, store, val_idx, mean, std, config, Y, climatology, hours)
            score, rmse = result["score"], result["rmse"]
            row.update({"val_score": score, "val_score_vs_climatology": result["score_vs_climatology"],
                        **{f"rmse_{v}": rmse[v] for v in M.VARS}})
            if score > best["score"]:
                best = {"score": score, "epoch": epoch}
                torch.save(evaluated_model.state_dict(), out_dir / "best.pt")       # solo pesos
            message += f" | score {score:+.4f} | RMSE " + " ".join(f"{v} {rmse[v]:.3f}" for v in M.VARS)
            if ema:
                # Informativo: los pesos sin promediar, para separar el efecto del EMA.
                raw = evaluate(model, store, val_idx, mean, std, config, Y, climatology, hours)
                row["val_score_sin_ema"] = raw["score"]
                message += f" | sin EMA {raw['score']:+.4f}"
            message += f" | mejor {best['score']:+.4f} (ép. {best['epoch']})"
        if fold and config.log_train:
            evaluated_train = train_idx[M.is_evaluated(train["times"][train_idx])]
            row["train_score"] = evaluate(evaluated_model, store, evaluated_train, mean, std, config, Y,
                                          climatology, hours)["score"]
        if config.cycles > 1 and epoch % (total_epochs // config.cycles) == 0:
            number = epoch // (total_epochs // config.cycles)
            torch.save(evaluated_model.state_dict(), out_dir / f"snapshot_{number}.pt")
        if config.checkpoint_every and epoch % config.checkpoint_every == 0:
            torch.save(evaluated_model.state_dict(), out_dir / f"epoch_{epoch:03d}.pt")
        row["seconds"] = time.perf_counter() - start
        history.append(row)
        print(message + f" | {row['seconds']:.1f}s")

        if fold and config.patience and epoch - best["epoch"] >= config.patience:
            print(f"[{label}] early stopping: {config.patience} épocas sin mejorar")
            break

    with open(out_dir / "log.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(history[0]))
        writer.writeheader()
        writer.writerows(history)

    summary = {
        "seed": seed, "fold": fold, "config": asdict(config), "steps_per_epoch": steps_per_epoch,
        "epochs_run": len(history), "parameters": sum(p.numel() for p in model.parameters()),
        "seconds_per_epoch_median": float(np.median([r["seconds"] for r in history])),
        "peak_memory_allocated_GB": torch.cuda.max_memory_allocated() / 1e9 if device == "cuda" else None,
        "peak_memory_reserved_GB": torch.cuda.max_memory_reserved() / 1e9 if device == "cuda" else None,
        "train_hours": int(len(train_idx)),
    }
    np.savez(out_dir / "norm_stats.npz", mean=mean, std=std)

    if fold:
        torch.save(evaluated_model.state_dict(), out_dir / "last.pt")
        train_evaluated = train_idx[M.is_evaluated(train["times"][train_idx])]
        for which, file_name, epoch in [("best", "best.pt", best["epoch"]), ("last", "last.pt", len(history))]:
            # Se recarga desde disco: se reporta lo que realmente quedó guardado.
            checkpoint = build_model(**config.model_kwargs()).to(device)
            checkpoint.load_state_dict(torch.load(out_dir / file_name, map_location=device, weights_only=True))
            summary[which] = {
                "epoch": epoch,
                "val": evaluate(checkpoint, store, val_idx, mean, std, config, Y, climatology, hours),
                "train": evaluate(checkpoint, store, train_evaluated, mean, std, config, Y, climatology, hours),
            }
        assert abs(summary["best"]["val"]["score"] - best["score"]) < 1e-4, "best.pt no reproduce el mejor score"
    elif export_dir:
        export_component(export_dir, name, evaluated_model, config, seed, total_epochs, int(len(train_idx)),
                         mean, std, wrf_climatology, statics, W)
        summary["final_train_loss"] = history[-1]["train_loss"]
    else:
        weights_name = f"tautlite_seed{seed}.pt"
        torch.save(evaluated_model.state_dict(), out_dir / weights_name)
        np.save(out_dir / "static_channels.npy", statics)
        np.savez_compressed(out_dir / "interp_matrix.npz", W=W)
        model_config = {
            "weights": [weights_name], "seeds": [seed], "epochs": total_epochs,
            "model": config.model_kwargs(), "train_hours": int(len(train_idx)),
            "channels": D.CHANNEL_NAMES + ([f"clim_{v}" for v in M.VARS] if config.wrf_clim else []),
            "residual_scale_C": M.C.tolist(), "clip_rh": [0, 100], "train_config": asdict(config),
        }
        (out_dir / "config.json").write_text(json.dumps(model_config, indent=2), encoding="utf-8")
        summary["final_train_loss"] = history[-1]["train_loss"]

    name = "summary.json" if fold else "final_summary.json"
    (out_dir / name).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[{label}] RESUMEN " + json.dumps({k: v for k, v in summary.items() if k != "config"}))
    return summary


def main():
    parser = argparse.ArgumentParser(description="Entrenamiento de TAUT-lite")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fold", choices=list(D.FOLDS))
    mode.add_argument("--final", action="store_true", help="entrenar con todo train.npz")
    parser.add_argument("--epochs", type=int, help="solo con --final")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", help="carpeta de salida")
    parser.add_argument("--export-dir", help="con --final: carpeta del ensamble (p. ej. models/v2)")
    parser.add_argument("--name", help="con --export-dir: nombre del componente (p. ej. l1_seed0)")
    # Cada campo de TrainConfig se puede cambiar: --max-epochs 40, --drop-path 0.1, ...
    defaults = TrainConfig()
    for field in fields(TrainConfig):
        flag, value = "--" + field.name.replace("_", "-"), getattr(defaults, field.name)
        if isinstance(value, bool):
            parser.add_argument(flag, action="store_true")
        elif isinstance(value, tuple):
            parser.add_argument(flag, type=type(value[0]), nargs=len(value), default=value)
        else:
            parser.add_argument(flag, type=type(value), default=value)
    args = parser.parse_args()

    config = TrainConfig(**{f.name: (tuple(v) if isinstance(v := getattr(args, f.name), list) else v)
                            for f in fields(TrainConfig)})
    out_dir = args.out or (f"runs/fold_{args.fold}" if args.fold else
                           f"runs/final_{args.name}" if args.name else "models")
    run_training(config, args.seed, out_dir, fold=args.fold, epochs=args.epochs,
                 export_dir=args.export_dir, name=args.name)


if __name__ == "__main__":
    main()
