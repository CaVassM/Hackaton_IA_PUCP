"""
Datos de TAUT-lite: carga, tiempos, interpolación, halo, ventanas, máscara,
terreno, normalización y armado de batches.

Convención que usa todo el paquete: fila 0 = SUR (como Y y el DEM). El GFS llega
con fila 0 = norte y se voltea una sola vez, dentro de interpolate_gfs.
"""
import glob
import os
from pathlib import Path

import numpy as np
import torch

from .metric import C, is_evaluated

N_FRAMES = 5                       # t-2, t-1, t, t+1, t+2
CENTER = 2                         # posición del frame t dentro de la ventana
HALO_SHAPE = (72, 40)              # grilla WRF ampliada
WRF_SHAPE = (70, 35)

# Halo asimétrico (1 sur, 1 norte, 2 oeste, 3 este): deja 72 y 40 divisibles por las
# ventanas Swin y los dos downsamplings.
PAD_SOUTH, PAD_NORTH, PAD_WEST, PAD_EAST = 1, 1, 2, 3
CROP_ROWS = slice(PAD_SOUTH, PAD_SOUTH + WRF_SHAPE[0])      # 1:71
CROP_COLS = slice(PAD_WEST, PAD_WEST + WRF_SHAPE[1])        # 2:37

CHANNEL_NAMES = [
    "RH", "T", "U", "V", "WS", "mask", "sin_hour", "cos_hour",
    "dem", "dz27", "dz9", "slope", "sin_aspect", "cos_aspect", "lat", "lon",
]

# Distancia entre píxeles WRF para el gradiente del terreno.
PIXEL_METERS = 3000.0

FOLDS = {
    "A": {"train": ("2024-02-18", "2024-06-14"), "embargo": "2024-06-15",
          "val": ("2024-06-16", "2024-06-30")},
    "B": {"train": ("2024-02-18", "2024-05-30"), "embargo": "2024-05-31",
          "val": ("2024-06-01", "2024-06-15")},
    # C se reserva para CONFIRMAR decisiones al final: no usarlo para elegir.
    "C": {"train": ("2024-02-18", "2024-05-14"), "embargo": "2024-05-15",
          "val": ("2024-05-16", "2024-05-30")},
    # X (frío y seco): el 15 % de días (18 de 123) con menor z(T) + z(RH) de la media diaria del GFS en
    # toda su grilla, calculado solo con train.npz. 1 día de embargo a cada lado; se entrena con el resto.
    "X": {"val_days": ("2024-05-30", "2024-06-01", "2024-06-02", "2024-06-03", "2024-06-04", "2024-06-05",
                       "2024-06-06", "2024-06-07", "2024-06-08", "2024-06-09", "2024-06-10", "2024-06-16",
                       "2024-06-23", "2024-06-24", "2024-06-25", "2024-06-26", "2024-06-27", "2024-06-28")},
}


# --------------------------------------------------------------------------- carga
def find_file(name):
    """
    Mismo orden de búsqueda que el starter oficial (Kaggle, repo, carpeta actual).
    La variable de entorno DATA_DIR, si existe, tiene prioridad.
    """
    patterns = [f"/kaggle/input/**/{name}", f"../data/**/{name}", f"data/**/{name}", f"**/{name}"]
    if os.environ.get("DATA_DIR"):
        patterns.insert(0, f"{glob.escape(os.environ['DATA_DIR'])}/**/{name}")
    for pattern in patterns:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return Path(hits[0])
    raise FileNotFoundError(f"No encuentro {name}. Pon la data oficial en data/.")


def load_static():
    with np.load(find_file("static.npz"), allow_pickle=False) as data:
        static = {key: data[key] for key in data.files}
    assert static["dem"].shape == WRF_SHAPE
    assert np.all(np.diff(static["gfs_lats"]) < 0), "GFS debe venir con fila 0 = norte"
    assert np.all(np.diff(static["wrf_lats"]) > 0), "WRF debe venir con fila 0 = sur"
    assert np.all(np.diff(static["gfs_lons"]) > 0) and np.all(np.diff(static["wrf_lons"]) > 0)
    assert [str(v) for v in static["vars"]] == ["RH", "T", "U", "V"]
    return static


def load_split(name):
    """name: 'train' o 'test'. Devuelve dict con X, times y (solo train) Y."""
    with np.load(find_file(f"{name}.npz"), allow_pickle=False) as data:
        split = {"X": data["X"], "times": data["times"].astype(str)}
        if "Y" in data.files:
            split["Y"] = data["Y"]
    assert split["X"].shape[1:] == (17, 13, 4) and len(split["X"]) == len(split["times"])
    assert np.isfinite(split["X"]).all()
    return split


# --------------------------------------------------------------------------- tiempos
def parse_times(times):
    """'YYYYMMDDHH' (UTC) -> datetime64[h]. Todo se indexa por fecha real, nunca por fila."""
    iso = [f"{t[0:4]}-{t[4:6]}-{t[6:8]}T{t[8:10]}" for t in map(str, times)]
    return np.array(iso, dtype="datetime64[h]")


def build_windows(times):
    """
    Devuelve (window_idx (N, 5), mask (N, 5)).

    Cada lado se llena desde el centro hacia afuera: si falta una hora se copia la
    posición vecina más cercana al centro (mask = 0). Así el frame copiado nunca
    "salta" por encima de uno más cercano que sí existe.
    """
    stamps = parse_times(times).astype(np.int64)
    assert np.all(np.diff(stamps) > 0), "times debe estar ordenado y sin duplicados"
    row_of = {int(stamp): row for row, stamp in enumerate(stamps)}

    window_idx = np.zeros((len(stamps), N_FRAMES), dtype=np.int64)
    mask = np.zeros((len(stamps), N_FRAMES), dtype=np.float32)

    for row, stamp in enumerate(stamps):
        window_idx[row, CENTER] = row
        mask[row, CENTER] = 1.0
        for pos, inner in [(1, 2), (0, 1), (3, 2), (4, 3)]:
            found = row_of.get(int(stamp) + pos - CENTER)
            if found is None:
                window_idx[row, pos] = window_idx[row, inner]
            else:
                window_idx[row, pos] = found
                mask[row, pos] = 1.0
    return window_idx, mask


def local_hour_features(times):
    """(N, 2): sen y cos de la hora de Perú (UTC-5). El ciclo diurno depende del sol local."""
    utc = np.array([int(str(t)[8:10]) for t in times])
    angle = 2 * np.pi * ((utc - 5) % 24) / 24
    return np.stack([np.sin(angle), np.cos(angle)], axis=1).astype(np.float32)


# --------------------------------------------------------------------------- folds
def fold_indices(times, fold):
    """
    Devuelve (train_idx, val_idx) del fold 'A', 'B' o 'C'.
    Train usa las 24 horas; validación solo las horas que evalúa Kaggle.
    """
    days = parse_times(times).astype("datetime64[D]")
    if "val_days" in FOLDS[fold]:                       # días sueltos: embargo a cada lado de cada uno
        chosen = np.array(FOLDS[fold]["val_days"], dtype="datetime64[D]")
        val = np.isin(days, chosen)
        blocked = val | np.isin(days, np.concatenate([chosen - 1, chosen + 1]))
        return np.where(~blocked)[0], np.where(val & is_evaluated(times))[0]

    def between(limits):
        return (days >= np.datetime64(limits[0])) & (days <= np.datetime64(limits[1]))

    train_idx = np.where(between(FOLDS[fold]["train"]))[0]
    val_idx = np.where(between(FOLDS[fold]["val"]) & is_evaluated(times))[0]
    return train_idx, val_idx


# --------------------------------------------------------------------------- grilla e interpolación
def build_halo_grid(wrf_lats, wrf_lons):
    """Grilla WRF ampliada a 72x40 con el mismo espaciado (así el recorte es exacto)."""
    lats = np.asarray(wrf_lats, dtype=np.float64)
    lons = np.asarray(wrf_lons, dtype=np.float64)
    dlat = np.diff(lats).mean()
    dlon = np.diff(lons).mean()

    halo_lats = np.concatenate([
        lats[0] - dlat * np.arange(PAD_SOUTH, 0, -1),
        lats,
        lats[-1] + dlat * np.arange(1, PAD_NORTH + 1),
    ])
    halo_lons = np.concatenate([
        lons[0] - dlon * np.arange(PAD_WEST, 0, -1),
        lons,
        lons[-1] + dlon * np.arange(1, PAD_EAST + 1),
    ])
    return halo_lats, halo_lons


def _linear_weights(source, target):
    """Matriz (len(target), len(source)) de interpolación lineal 1D, sin extrapolar."""
    assert np.all(np.diff(source) > 0)
    assert target.min() >= source[0] and target.max() <= source[-1], "habría extrapolación"

    left = np.clip(np.searchsorted(source, target, side="right") - 1, 0, len(source) - 2)
    frac = (target - source[left]) / (source[left + 1] - source[left])

    weights = np.zeros((len(target), len(source)))
    rows = np.arange(len(target))
    weights[rows, left] = 1 - frac
    weights[rows, left + 1] = frac
    return weights


def build_interp_matrix(gfs_lats, gfs_lons, wrf_lats, wrf_lons):
    """
    Matriz (2880, 221) = bilineal por coordenadas, calculada una sola vez.

    La bilineal es separable (lat por un lado, lon por otro), así que la matriz 2D es
    el producto de Kronecker de las dos 1D. Espera el campo GFS aplanado con las
    filas ya ordenadas de SUR a NORTE.
    """
    halo_lats, halo_lons = build_halo_grid(wrf_lats, wrf_lons)
    lat_ascending = np.asarray(gfs_lats, dtype=np.float64)[::-1]
    lon_weights = _linear_weights(np.asarray(gfs_lons, dtype=np.float64), halo_lons)
    lat_weights = _linear_weights(lat_ascending, halo_lats)
    return np.kron(lat_weights, lon_weights)


def interpolate_gfs(X, interp_matrix):
    """
    X: (N, 17, 13, 4) con fila 0 = norte.
    Devuelve (N, 5, 72, 40) float32 en unidades físicas: RH, T, U, V, WS.
    """
    south_first = np.asarray(X, dtype=np.float64)[:, ::-1]          # voltear junto con gfs_lats
    flat = south_first.transpose(0, 3, 1, 2).reshape(len(X), 4, 17 * 13)
    fine = (flat @ interp_matrix.T).reshape(len(X), 4, *HALO_SHAPE)

    # WS se calcula con U y V YA interpolados: es el módulo del viento que ve cada píxel.
    wind_speed = np.sqrt(fine[:, 2] ** 2 + fine[:, 3] ** 2)
    return np.concatenate([fine, wind_speed[:, None]], axis=1).astype(np.float32)


# --------------------------------------------------------------------------- memoria larga (E6)
HISTORY_WINDOWS = (6, 12, 24)          # horas previas a t
HISTORY_LAGS = (12, 24)                # tendencias X(t) - X(t - lag)
N_HISTORY = 19                         # 12 medias + 4 tendencias + 3 máscaras
N_HISTORY_NORMALIZED = 16              # las máscaras no se normalizan


def history_features(fields, times, rows):
    """
    Historia del GFS de las 24 h anteriores a cada hora t, indexada SIEMPRE por timestamp.

    fields: (M, 4, H, W) RH, T, U, V físicos de toda la línea de tiempo; times: sus M horas
    ordenadas; rows: posiciones de las horas t. Devuelve (len(rows), 19, H, W):
      0-11  medias de RH, T, U, V en [t-6, t-1], [t-12, t-1] y [t-24, t-1]
      12-15 T(t)-T(t-12), T(t)-T(t-24), RH(t)-RH(t-12), RH(t)-RH(t-24)
      16-18 fracción de horas disponibles de las ventanas de 6, 12 y 24 h
    Ventana vacía: se usa el valor de t y su máscara es 0. Si falta t-12 o t-24 se toma la
    hora disponible más cercana a ±2 h (a igual distancia, la más antigua); si no hay,
    la tendencia es 0 y la máscara de esa ventana se pone en 0 para marcarlo.
    """
    stamps = parse_times(times).astype(np.int64)
    assert np.all(np.diff(stamps) > 0), "times debe estar ordenado y sin duplicados"
    row_of = {int(stamp): row for row, stamp in enumerate(stamps)}
    result = np.zeros((len(rows), N_HISTORY, *fields.shape[2:]), dtype=np.float32)

    for k, row in enumerate(rows):
        t = int(stamps[row])
        for w, length in enumerate(HISTORY_WINDOWS):
            available = [row_of[t - h] for h in range(1, length + 1) if t - h in row_of]
            result[k, 4 * w:4 * w + 4] = (fields[available].mean(axis=0, dtype=np.float64)
                                          if available else fields[row])
            result[k, 16 + w] = len(available) / length
        for slot, lag in enumerate(HISTORY_LAGS):
            past = next((row_of[t - lag + d] for d in (0, -1, 1, -2, 2) if t - lag + d in row_of), None)
            if past is None:
                result[k, 16 + 1 + slot] = 0.0
            else:
                result[k, 12 + slot] = fields[row, 1] - fields[past, 1]
                result[k, 14 + slot] = fields[row, 0] - fields[past, 0]
    return result


# --------------------------------------------------------------------------- reinicio diario del WRF (E7)
# El WRF de la data arranca cada día a las 00 UTC desde el GFS.
N_RUN_MEMORY = 13                      # GFS(00), media 00..t, GFS(t)-GFS(00) (4 c/u) + 1 máscara
N_RUN_NORMALIZED = 12
N_RUN_CHANNELS = N_RUN_MEMORY + 1      # más el canal "lead" de cada frame
N_STATE = 8                            # E57: GFS(00 UTC del día) y media 00..t, RH T U V cada uno


def run_memory_features(fields, times):
    """
    fields (N, 4, H, W) RH, T, U, V físicos; times: sus N horas ordenadas. Para cada hora t,
    usando solo el GFS desde las 00 UTC de ese día HASTA t, devuelve (N, 13, H, W):
      0-3   GFS a las 00 UTC (la condición inicial de la corrida)
      4-7   media del GFS desde las 00 hasta t inclusive
      8-11  GFS(t) - GFS(00)
      12    1 si existe la hora 00; 0 si se usó la primera disponible después
    """
    stamps = parse_times(times).astype(np.int64)             # horas desde 1970-01-01 00 UTC
    assert np.all(np.diff(stamps) > 0), "times debe estar ordenado y sin duplicados"
    result = np.zeros((len(stamps), N_RUN_MEMORY, *fields.shape[2:]), dtype=np.float32)
    for row, t in enumerate(stamps):
        day_start = t - t % 24
        first = int(np.searchsorted(stamps, day_start))      # la 00, o la primera que haya después
        result[row, 0:4] = fields[first]
        result[row, 4:8] = fields[first:row + 1].mean(axis=0, dtype=np.float64)
        result[row, 8:12] = fields[row] - fields[first]
        result[row, 12] = stamps[first] == day_start
    return result


# --------------------------------------------------------------------------- insolación (E14)
def solar_position(times, lats, lons):
    """
    Posición del sol con las fórmulas astronómicas estándar (series de Spencer para la
    declinación y la ecuación del tiempo); no usa datos externos.

    times (N,) 'YYYYMMDDHH' UTC; lats (H,) y lons (W,) en grados (este positivo).
    Devuelve (cos del cenit, acimut en radianes desde el norte en sentido horario), (N, H, W).
    """
    stamps = parse_times(times)
    days = stamps.astype("datetime64[D]")
    day_of_year = (days - stamps.astype("datetime64[Y]")).astype(np.int64) + 1
    hour = (stamps - days).astype(np.int64).astype(np.float64)
    g = 2 * np.pi / 365 * (day_of_year - 1 + (hour - 12) / 24)
    equation_of_time = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                                 - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))          # minutos
    declination = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
                   + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    latitude = np.radians(np.asarray(lats, dtype=np.float64))[None, :, None]
    longitude = np.asarray(lons, dtype=np.float64)[None, None, :]
    true_solar_minutes = (hour * 60 + equation_of_time)[:, None, None] + 4 * longitude
    hour_angle = np.radians(true_solar_minutes / 4 - 180)
    d = declination[:, None, None]
    cos_zenith = np.sin(latitude) * np.sin(d) + np.cos(latitude) * np.cos(d) * np.cos(hour_angle)
    azimuth = np.arctan2(np.sin(hour_angle), np.cos(hour_angle) * np.sin(latitude) - np.tan(d) * np.cos(latitude))
    return cos_zenith, np.mod(azimuth + np.pi, 2 * np.pi)


def slope_insolation(cos_zenith, azimuth, slope_degrees, sin_aspect, cos_aspect):
    """
    cos del ángulo entre el sol y la normal de la ladera, en [0, 1]; 0 con el sol bajo el
    horizonte. sin/cos_aspect son los de terrain_gradient (0 en terreno plano).
    """
    slope = np.radians(slope_degrees)
    sin_zenith = np.sqrt(np.clip(1 - cos_zenith ** 2, 0, 1))
    facing = np.cos(azimuth) * cos_aspect + np.sin(azimuth) * sin_aspect          # cos(acimut - orientación)
    value = cos_zenith * np.cos(slope) + sin_zenith * np.sin(slope) * facing
    return np.where(cos_zenith > 0, np.clip(value, 0.0, 1.0), 0.0)


def build_sun(times, dem, wrf_lats, wrf_lons):
    """(N, 2, 72, 40): insolación sobre la ladera y cos(cenit) recortado (superficie plana)."""
    halo_lats, halo_lons = build_halo_grid(wrf_lats, wrf_lons)
    cos_zenith, azimuth = solar_position(times, halo_lats, halo_lons)
    padding = ((PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST))
    slope, sin_aspect, cos_aspect = (np.pad(a, padding, mode="edge") for a in terrain_gradient(dem))
    sloped = slope_insolation(cos_zenith, azimuth, slope, sin_aspect, cos_aspect)
    return np.stack([sloped, np.clip(cos_zenith, 0.0, 1.0)], axis=1).astype(np.float32)


# --------------------------------------------------------------------------- base corregida por altura (E15)
def gfs_height_difference(dem, gfs_lats, gfs_lons, wrf_lats, wrf_lons, interp_matrix):
    """
    Δz (70, 35) = DEM - altura media del DEM dentro de cada celda GFS (±0.125°), llevada a la
    grilla fina con la misma interpolación que el GFS. Un nodo sin píxeles WRF en su celda
    (fuera del dominio) usa la media de sus 9 píxeles más cercanos.
    """
    dem = np.asarray(dem, dtype=np.float64)
    height = gfs_node_heights(dem, gfs_lats, gfs_lons, wrf_lats, wrf_lons)
    coarse = (height[::-1].ravel() @ interp_matrix.T).reshape(HALO_SHAPE)       # de sur a norte
    return (dem - coarse[CROP_ROWS, CROP_COLS]).astype(np.float32)


def gfs_node_heights(dem, gfs_lats, gfs_lons, wrf_lats, wrf_lons):
    """(17, 13), fila 0 = norte: altura media del DEM en la celda de cada nodo GFS."""
    dem = np.asarray(dem, dtype=np.float64)
    lat, lon = np.meshgrid(np.asarray(wrf_lats, dtype=np.float64), np.asarray(wrf_lons, dtype=np.float64),
                           indexing="ij")
    height = np.zeros((len(gfs_lats), len(gfs_lons)))
    for i, node_lat in enumerate(gfs_lats):                     # fila 0 = norte, como el GFS
        for j, node_lon in enumerate(gfs_lons):
            inside = (np.abs(lat - node_lat) <= 0.125) & (np.abs(lon - node_lon) <= 0.125)
            if inside.any():
                height[i, j] = dem[inside].mean()
            else:
                nearest = np.argsort((lat - node_lat).ravel() ** 2 + (lon - node_lon).ravel() ** 2)[:9]
                height[i, j] = dem.ravel()[nearest].mean()
    return height


def fit_lapse_rate(G_temperature, Y_temperature, delta_z, utc_hour, train_idx):
    """
    γ (24,) en K/m, uno por hora UTC: mínimos cuadrados de Y_T - G_T = -γ·Δz usando SOLO las
    horas de train (recta por el origen: donde Δz = 0 no se corrige nada).
    """
    gamma = np.zeros(24)
    dz = np.asarray(delta_z, dtype=np.float64)
    for hour in range(24):
        rows = np.asarray(train_idx)[np.asarray(utc_hour)[train_idx] == hour]
        residual = (np.asarray(Y_temperature[rows], dtype=np.float64)
                    - np.asarray(G_temperature[rows], dtype=np.float64))
        gamma[hour] = -(residual * dz).sum() / (len(rows) * (dz ** 2).sum())
    return gamma.astype(np.float32)


def saturation_pressure(temperature):
    """Fórmula de Magnus (hPa); temperature en K."""
    celsius = temperature - 273.15
    return 6.112 * torch.exp(17.62 * celsius / (243.12 + celsius))


def altitude_corrected(G, delta_z, gamma):
    """
    G (N, 4, 70, 35) RH,T,U,V; delta_z (70, 35) m; gamma (N,) el de la hora de cada muestra.
    T' = T - γ·Δz. RH' conserva la humedad específica del GFS: la presión de vapor cambia con
    la presión (hipsométrica, exp(-gΔz/(R·T))) y la saturación con T' (Magnus). U, V igual.
    """
    RH, T = G[:, 0].double(), G[:, 1].double()
    dz = delta_z.double()
    new_T = T - gamma.double()[:, None, None] * dz
    pressure_ratio = torch.exp(-9.80665 * dz / (287.05 * 0.5 * (T + new_T)))
    new_RH = (RH * saturation_pressure(T) / saturation_pressure(new_T) * pressure_ratio).clamp(0.0, 100.0)
    result = G.clone()
    result[:, 0], result[:, 1] = new_RH.to(G.dtype), new_T.to(G.dtype)
    # Donde no hay diferencia de altura la base es exactamente G (sin error de redondeo).
    return torch.where((delta_z == 0)[None, None], G, result)


# --------------------------------------------------------------------------- profundidad de valle (E16)
VALLEY_WINDOWS = (5, 9, 15)
N_VALLEY = 2 * len(VALLEY_WINDOWS)


def window_extreme(field, size, reduce):
    """max o min local usando solo píxeles del dominio."""
    half = size // 2
    result = np.zeros(field.shape, dtype=np.float64)
    for i in range(field.shape[0]):
        for j in range(field.shape[1]):
            result[i, j] = reduce(field[max(i - half, 0):i + half + 1, max(j - half, 0):j + half + 1])
    return result


def build_valley_depth(dem):
    """(6, 72, 40): DEM - máx y DEM - mín en ventanas 5×5, 9×9 y 15×15, z-score en 70×35."""
    dem = np.asarray(dem, dtype=np.float64)
    channels = []
    for size in VALLEY_WINDOWS:
        channels.append(_zscore(dem - window_extreme(dem, size, np.max)))
        channels.append(_zscore(dem - window_extreme(dem, size, np.min)))
    padding = ((0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST))
    return np.pad(np.stack(channels), padding, mode="edge").astype(np.float32)


# --------------------------------------------------------------------------- estabilidad (E25)
N_STABILITY = 3                        # pendiente T-altura, contraste valle-cordillera, humedad específica media
N_STABILITY_CHANNELS = 1 + N_STABILITY # canal q por frame + 3 índices por muestra (solo para la FiLM)
CORDILLERA_HEIGHT = 4000.0             # una celda GFS es "cordillera" si su altura media llega a esto


def pressure_from_height(height):
    """Presión (hPa) de la atmósfera estándar; la data no trae presión."""
    return 1013.25 * np.exp(-np.asarray(height, dtype=np.float64) / 8434.0)


def specific_humidity(rh, temperature, pressure):
    """g/kg a partir de RH (%), T (K) y p (hPa), con Magnus para la saturación."""
    celsius = temperature - 273.15
    e = rh / 100.0 * 6.112 * np.exp(17.62 * celsius / (243.12 + celsius))
    return 1000.0 * 0.622 * e / (pressure - 0.378 * e)


def gfs_cells(dem, gfs_lats, gfs_lons, wrf_lats, wrf_lons):
    """
    Celdas GFS (±0.125°) con al menos 40 píxeles WRF: índices (fila 0 = norte, como X), altura media
    del DEM y quiénes son cordillera (>= 4000 m) o valle (entre 77.8°W y la cresta de la Cordillera
    Blanca, por debajo de 4000 m). La cresta es una recta ajustada a las cumbres de más de 5000 m.
    """
    dem = np.asarray(dem, dtype=np.float64)
    lat, lon = np.meshgrid(wrf_lats, wrf_lons, indexing="ij")
    rows = np.where(dem.max(axis=1) > 5000)[0]
    slope, intercept = np.polyfit(np.asarray(wrf_lats)[rows], np.asarray(wrf_lons)[dem[rows].argmax(axis=1)], 1)
    index, height, valley, cordillera = [], [], [], []
    for i, node_lat in enumerate(gfs_lats):
        for j, node_lon in enumerate(gfs_lons):
            inside = (np.abs(lat - node_lat) <= 0.125) & (np.abs(lon - node_lon) <= 0.125)
            if inside.sum() >= 40:
                mean_height = dem[inside].mean()
                index.append((i, j))
                height.append(mean_height)
                cordillera.append(mean_height >= CORDILLERA_HEIGHT)
                valley.append(mean_height < CORDILLERA_HEIGHT and -77.8 <= node_lon < intercept + slope * node_lat)
    return {"index": np.array(index), "height": np.array(height), "valley": np.array(valley),
            "cordillera": np.array(cordillera)}


def stability_indices(X, cells):
    """
    (N, 3) de cada hora, solo con el GFS nativo X (N, 17, 13, 4; fila 0 = norte):
    pendiente de T contra altura entre celdas (K/km), T media del valle menos la de la
    cordillera (K) y humedad específica media de las celdas (g/kg).
    """
    X = np.asarray(X, dtype=np.float64)
    i, j = cells["index"].T
    rh, temperature = X[:, i, j, 0], X[:, i, j, 1]                         # (N, celdas)
    h = cells["height"] / 1000.0
    design = h - h.mean()
    slope = (temperature - temperature.mean(axis=1, keepdims=True)) @ design / (design @ design)
    contrast = temperature[:, cells["valley"]].mean(axis=1) - temperature[:, cells["cordillera"]].mean(axis=1)
    q = specific_humidity(rh, temperature, pressure_from_height(cells["height"])).mean(axis=1)
    return np.stack([slope, contrast, q], axis=1).astype(np.float32)


# --------------------------------------------------------------------------- abrigo / exposición al viento (E19)
N_SX_DIRECTIONS = 16                   # cada 22.5°, desde el norte en sentido horario
SX_DISTANCES = (3, 6, 10)              # píxeles de 3 km: 9, 18 y 30 km
N_SX = len(SX_DISTANCES)


def build_sx(dem):
    """
    Sx de Winstral: (16, 3, 70, 35) en radianes. Para cada dirección DE la que viene el viento
    y cada dmax: máximo de atan((z_j - z_i) / distancia) sobre los puntos del rayo viento arriba
    (uno por píxel de distancia, DEM bilineal). Positivo = abrigado; negativo = expuesto.
    El rayo se trunca al salir del dominio; sin ningún punto dentro, Sx = 0.
    """
    dem = np.asarray(dem, dtype=np.float64)
    H, W = dem.shape
    rows, cols = np.meshgrid(np.arange(H, dtype=np.float64), np.arange(W, dtype=np.float64), indexing="ij")
    result = np.zeros((N_SX_DIRECTIONS, N_SX, H, W))
    for d in range(N_SX_DIRECTIONS):
        angle = 2 * np.pi * d / N_SX_DIRECTIONS
        north, east = np.cos(angle), np.sin(angle)              # filas crecen al norte, columnas al este
        best = np.full((H, W), -np.inf)
        inside = np.ones((H, W), dtype=bool)
        for step in range(1, max(SX_DISTANCES) + 1):
            r, c = rows + step * north, cols + step * east
            r, c = np.where(np.abs(r - np.round(r)) < 1e-9, np.round(r), r), np.where(np.abs(c - np.round(c)) < 1e-9, np.round(c), c)
            inside &= (r >= 0) & (r <= H - 1) & (c >= 0) & (c <= W - 1)
            r0 = np.clip(np.floor(r).astype(int), 0, H - 2)
            c0 = np.clip(np.floor(c).astype(int), 0, W - 2)
            fr, fc = np.clip(r - r0, 0, 1), np.clip(c - c0, 0, 1)
            height = ((1 - fr) * (1 - fc) * dem[r0, c0] + (1 - fr) * fc * dem[r0, c0 + 1]
                      + fr * (1 - fc) * dem[r0 + 1, c0] + fr * fc * dem[r0 + 1, c0 + 1])
            angle_to_point = np.arctan((height - dem) / (step * PIXEL_METERS))
            best = np.where(inside, np.maximum(best, angle_to_point), best)
            if step in SX_DISTANCES:
                result[d, SX_DISTANCES.index(step)] = np.where(np.isfinite(best), best, 0.0)
    return result.astype(np.float32)


def sx_features(U, V, table):
    """
    U, V (N, h, w) del GFS; table (16, 3, h, w). Para cada píxel, la dirección DE la que viene el
    viento (meteorológica) e interpolación lineal entre las dos direcciones más cercanas.
    Devuelve (N, 3, h, w).
    """
    direction = torch.remainder(torch.atan2(-U, -V), 2 * np.pi) / (2 * np.pi / N_SX_DIRECTIONS)   # [0, 16)
    lower = torch.floor(direction)
    fraction = (direction - lower)[:, None]                                    # (N, 1, h, w)
    lower = lower.long() % N_SX_DIRECTIONS
    upper = (lower + 1) % N_SX_DIRECTIONS
    flat = table.flatten(2)                                                    # (16, 3, h*w)
    pixels = torch.arange(flat.shape[-1], device=U.device)
    pick = lambda index: flat[index.flatten(1)[:, None, :], torch.arange(N_SX, device=U.device)[None, :, None],
                              pixels[None, None, :]].reshape(len(U), N_SX, *U.shape[1:])
    return (1 - fraction) * pick(lower) + fraction * pick(upper)


# --------------------------------------------------------------------------- terreno
def window_mean(field, size):
    """Media local usando solo píxeles dentro del dominio (sin reflejar ni replicar)."""
    half = size // 2
    result = np.zeros(field.shape, dtype=np.float64)
    for i in range(field.shape[0]):
        for j in range(field.shape[1]):
            patch = field[max(i - half, 0):i + half + 1, max(j - half, 0):j + half + 1]
            result[i, j] = patch.mean()
    return result


def terrain_gradient(dem):
    """
    Devuelve (pendiente en grados, sen(orientación), cos(orientación)).

    Filas crecen hacia el norte y columnas hacia el este. La orientación apunta
    cuesta abajo, medida desde el norte en sentido horario.
    """
    dz_dy, dz_dx = np.gradient(np.asarray(dem, dtype=np.float64), PIXEL_METERS, PIXEL_METERS)
    slope = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))
    aspect = np.arctan2(-dz_dx, -dz_dy)

    # En terreno casi plano la orientación es puro ruido: se anula.
    flat = slope < 1.0
    sin_aspect = np.where(flat, 0.0, np.sin(aspect))
    cos_aspect = np.where(flat, 0.0, np.cos(aspect))
    return slope, sin_aspect, cos_aspect


def _zscore(field):
    return (field - field.mean()) / field.std()


def _minmax(values):
    return 2 * (values - values.min()) / (values.max() - values.min()) - 1


def build_static_channels(dem, wrf_lats, wrf_lons):
    """
    (8, 72, 40). Se calcula y normaliza en 70x35 (solo terreno real) y luego se
    replica el borde: el halo no debe alterar las medias ni los gradientes.
    No depende de Y ni de los folds.
    """
    dem = np.asarray(dem, dtype=np.float64)
    slope, sin_aspect, cos_aspect = terrain_gradient(dem)
    lat_map, lon_map = np.meshgrid(np.asarray(wrf_lats, dtype=np.float64),
                                   np.asarray(wrf_lons, dtype=np.float64), indexing="ij")

    channels = np.stack([
        _zscore(dem),
        _zscore(dem - window_mean(dem, 9)),     # relieve relativo a ~27 km
        _zscore(dem - window_mean(dem, 3)),     # relieve relativo a ~9 km
        _zscore(slope),
        sin_aspect,
        cos_aspect,
        _minmax(lat_map),
        _minmax(lon_map),
    ])
    padding = ((0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST))
    return np.pad(channels, padding, mode="edge").astype(np.float32)


def build_orography(dem):
    """
    (3, 72, 40): ∂z/∂x, ∂z/∂y (m por m; x al este, y al norte) y curvatura (z-score).

    El gradiente es el mismo que se usa para la pendiente. La curvatura es el laplaciano
    del DEM suavizado con una media 3×3: positiva en valles, negativa en cumbres y crestas.
    Como los demás estáticos, se calcula en 70×35 y después se replica el borde.
    """
    dem = np.asarray(dem, dtype=np.float64)
    dz_dy, dz_dx = np.gradient(dem, PIXEL_METERS, PIXEL_METERS)
    smooth = window_mean(dem, 3)
    padded = np.pad(smooth, 1, mode="edge")
    laplacian = (padded[2:, 1:-1] + padded[:-2, 1:-1] + padded[1:-1, 2:] + padded[1:-1, :-2]
                 - 4 * smooth) / PIXEL_METERS ** 2
    channels = np.stack([dz_dx, dz_dy, _zscore(laplacian)])
    padding = ((0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST))
    return np.pad(channels, padding, mode="edge").astype(np.float32)


# --------------------------------------------------------------------------- normalización
def compute_norm_stats(fields, train_idx):
    """
    Media y desviación (5,) de RH, T, U, V, WS usando SOLO las horas indicadas
    (el train del fold) y todos los píxeles 72x40. Pasar aquí la validación sería leakage.
    """
    selected = fields[np.asarray(train_idx)]
    mean = selected.mean(axis=(0, 2, 3), dtype=np.float64)
    std = selected.std(axis=(0, 2, 3), dtype=np.float64)
    assert np.isfinite(mean).all() and np.isfinite(std).all() and np.all(std > 0)
    return mean.astype(np.float32), std.astype(np.float32)


# --------------------------------------------------------------------------- batches
# --------------------------------------------------------------------------- punto de rocío (E31)
RH_FLOOR = 1.0                     # %: con RH = 0 (unos pocos píxeles del WRF) el punto de rocío no existe


def dewpoint(rh, temperature):
    """Td en °C a partir de RH (%) y T (K), con Magnus. Tensores."""
    celsius = temperature - 273.15
    gamma = torch.log(rh.clamp(RH_FLOOR, 100.0) / 100.0) + 17.62 * celsius / (243.12 + celsius)
    return 243.12 * gamma / (17.62 - gamma)


def relative_humidity(dew, temperature):
    """RH (%) a partir de Td (°C) y T (K). Sin recortar."""
    celsius = temperature - 273.15
    return 100.0 * torch.exp(17.62 * dew / (243.12 + dew) - 17.62 * celsius / (243.12 + celsius))


def shift_levels(values, shift):
    """
    E29 (aumento de nivel). values (B, frames, >=4, H, W) con RH, T, U, V en los 4 primeros canales,
    en unidades físicas; shift (B, 4) se suma a todos los frames y píxeles de cada muestra. La RH
    desplazada se recorta a [0, 100]; donde no se desplaza no se toca nada.
    """
    delta = shift.view(len(shift), 1, 4, 1, 1)
    result = values.clone()
    result[:, :, :4] += delta
    moved = delta[:, :, 0] != 0
    result[:, :, 0] = torch.where(moved, result[:, :, 0].clamp(0.0, 100.0), values[:, :, 0])
    return result


def scale_wind(values, scale):
    """
    E38. values (B, frames, C, H, W) en unidades físicas; U y V son los canales 2 y 3 y, si C == 5,
    el 4 es la rapidez del viento. scale (B,) multiplica el viento de cada muestra.
    """
    factor = scale.view(len(scale), 1, 1, 1, 1)
    result = values.clone()
    result[:, :, 2:] *= factor                    # U, V y, en los campos finos, también WS
    return result


def saturation(temperature):
    """Presión de vapor de saturación (hPa) con Magnus; T en K, tensor."""
    celsius = temperature - 273.15
    return 6.112 * torch.exp(17.62 * celsius / (243.12 + celsius))


def thermo_shift(rh, temperature, delta, factor):
    """
    E43. T' = T + delta conservando el vapor (RH' = RH · es(T)/es(T')) y "secado" q' = q · factor
    (equivale a RH' · factor, con error menor al 0.2 %). Recorta a [0, 100]. Donde delta = 0 y
    factor = 1 no cambia nada.
    """
    warmer = temperature + delta
    changed = (delta != 0) | (factor != 1)
    moved = (rh * saturation(temperature) / saturation(warmer) * factor).clamp(0.0, 100.0)
    return torch.where(changed, moved, rh), warmer


def thermo_fields(values, thermo):
    """values (B, frames, >=4, H, W) en unidades físicas; thermo = (delta (B,), factor (B,))."""
    delta, factor = (v.view(len(v), 1, 1, 1) for v in thermo)
    result = values.clone()
    rh, temperature = thermo_shift(values[:, :, 0], values[:, :, 1], delta, factor)
    result[:, :, 0], result[:, :, 1] = rh, temperature
    return result


class HourlyStore:
    """
    Guarda cada hora UNA sola vez (en GPU si hay) y arma las ventanas por índice.
    Materializar X para todo el dataset costaría ~2.7 GB; esto cuesta ~0.2 GB.

    Sirve igual para train, test y el producto: solo train tiene Y.
    """

    def __init__(self, X, times, interp_matrix, static_channels, Y=None, device="cpu"):
        window_idx, mask = build_windows(times)
        self.times = np.asarray(times).astype(str)
        self.device = torch.device(device)
        self.fields = torch.from_numpy(interpolate_gfs(X, interp_matrix)).to(self.device)
        self.window_idx = torch.from_numpy(window_idx).to(self.device)
        self.mask = torch.from_numpy(mask).to(self.device)
        self.hour = torch.from_numpy(local_hour_features(times)).to(self.device)
        self.static = torch.from_numpy(static_channels).to(self.device)
        # GFS nativo (filas sur -> norte) e interpolación: solo para el ruido de entrada.
        native = np.ascontiguousarray(np.asarray(X, dtype=np.float32)[:, ::-1].transpose(0, 3, 1, 2))
        self.native = torch.from_numpy(native).to(self.device)                # (N, 4, 17, 13)
        self.interp = torch.as_tensor(interp_matrix, dtype=torch.float32, device=self.device)
        self.interp_matrix = interp_matrix
        self.history = None                   # canales opcionales, ver set_history
        self.run_memory = None                # canales opcionales, ver set_run_memory
        self.state = None                     # E57, ver set_state
        self.lead_only = False                # E7b: solo el canal "lead", sin la memoria
        self.sun, self.sun_channels = None, 0 # E14, ver set_sun
        self.valley = None                    # E16, ver set_valley
        self.sx = None                        # E19, ver set_sx
        self.q_fine = self.stability = None    # E25, ver set_stability
        self.altitude_base = None             # E15, ver set_altitude
        self.ridge_base = None                # E27, ver set_ridge
        self.ridge_input = None               # E27b, ver set_ridge_input
        self.td_base = self.td_true = self.td_scale = None    # E31, ver set_dewpoint
        self.C = torch.tensor(C, dtype=torch.float32, device=self.device).view(1, 4, 1, 1)
        utc = np.array([int(t[8:10]) for t in self.times])
        self.utc_hour = torch.from_numpy(utc).to(self.device)
        self.climatology = None               # canales opcionales, ver set_climatology
        self.forcing = self.curvature = None  # canales opcionales, ver set_orography
        self.Y = None
        if Y is not None:
            assert Y.shape == (len(X), *WRF_SHAPE, 4)
            # (N, 70, 35, 4) -> (N, 4, 70, 35), el orden de canales de la red.
            channels_first = np.ascontiguousarray(Y.transpose(0, 3, 1, 2), dtype=np.float32)
            self.Y = torch.from_numpy(channels_first).to(self.device)

    def __len__(self):
        return len(self.times)

    def _index(self, sample_idx):
        return torch.as_tensor(sample_idx, dtype=torch.long, device=self.device)

    def _halo(self, maps):
        """(K, 70, 35, 4) en numpy -> tensor (K, 4, 72, 40) replicando el borde."""
        padded = np.pad(np.asarray(maps, dtype=np.float32).transpose(0, 3, 1, 2),
                        ((0, 0), (0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST)), mode="edge")
        assert np.isfinite(padded).all()
        return torch.from_numpy(np.ascontiguousarray(padded)).to(self.device)

    def set_climatology(self, climatology):
        """
        Climatología horaria del WRF, (24, 70, 35, 4) en unidades físicas. A partir de
        aquí `inputs` agrega 4 canales (RH, T, U, V climatológicos) a cada frame.
        Debe venir SOLO de las horas de train de la corrida: usa Y.

        Es la MISMA tabla para todas las muestras, incluidas las de train. NO usar
        leave-one-out: como la suma S de cada (hora, píxel) es constante, (S - y)/(n - 1)
        es una función lineal exacta del target y la red podría decodificarlo.
        """
        assert np.shape(climatology) == (24, *WRF_SHAPE, 4)
        self.climatology = self._halo(climatology)                             # (24, 4, 72, 40)

    def set_sun(self, dem, wrf_lats, wrf_lons, channels=1):
        """Insolación de cada hora (con la fecha y la hora UTC de ESA hora)."""
        self.sun = torch.from_numpy(build_sun(self.times, dem, wrf_lats, wrf_lons)).to(self.device)
        self.sun_channels = channels

    def set_stability(self, static):
        """
        E25: humedad específica del GFS interpolado (por hora) e índices de estabilidad.
        La presión sale de la atmósfera estándar a la altura "GFS" interpolada de cada píxel.
        """
        cells = gfs_cells(static["dem"], static["gfs_lats"], static["gfs_lons"], static["wrf_lats"], static["wrf_lons"])
        heights = gfs_node_heights(static["dem"], static["gfs_lats"], static["gfs_lons"], static["wrf_lats"],
                                   static["wrf_lons"])
        coarse = (heights[::-1].ravel() @ self.interp_matrix.T).reshape(HALO_SHAPE)
        fields = self.fields[:, :2].cpu().numpy().astype(np.float64)
        q = specific_humidity(fields[:, 0], fields[:, 1], pressure_from_height(coarse))
        self.q_fine = torch.from_numpy(q.astype(np.float32)).to(self.device)           # (N, 72, 40)
        X = self.native.cpu().numpy().transpose(0, 2, 3, 1)[:, ::-1]                    # vuelve a fila 0 = norte
        self.stability = torch.from_numpy(stability_indices(X, cells)).to(self.device)  # (N, 3)

    def stability_stats(self, train_idx):
        """Media y desviación (4,) de q y de los 3 índices SOLO en las horas de train."""
        index = self._index(train_idx)
        q, indices = self.q_fine[index].double(), self.stability[index].double()
        mean = torch.cat([q.mean().view(1), indices.mean(dim=0)])
        std = torch.cat([q.std(correction=0).view(1), indices.std(dim=0, correction=0)])
        return mean.cpu().numpy(), std.cpu().numpy()

    def set_sx(self, dem):
        """Sx de cada hora según el viento del GFS interpolado de ESA hora (frame t)."""
        table = np.pad(build_sx(dem), ((0, 0), (0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST)), mode="edge")
        table = torch.from_numpy(table).to(self.device)
        U, V = self.fields[:, 2], self.fields[:, 3]
        self.sx = torch.cat([sx_features(U[k:k + 256], V[k:k + 256], table) for k in range(0, len(self), 256)])

    def sx_stats(self, train_idx):
        """Media y desviación (3,) SOLO en las horas de train."""
        selected = self.sx[self._index(train_idx)].double()
        return selected.mean(dim=(0, 2, 3)).cpu().numpy(), selected.std(dim=(0, 2, 3), correction=0).cpu().numpy()

    def set_valley(self, dem):
        self.valley = torch.from_numpy(build_valley_depth(dem)).to(self.device)

    def set_altitude(self, delta_z, gamma):
        """Prepara G' (la base corregida por altura) de todas las horas. gamma (24,) del train."""
        G = self.fields[:, :4][:, :, CROP_ROWS, CROP_COLS]
        delta_z = torch.as_tensor(np.asarray(delta_z), dtype=torch.float32, device=self.device)
        gamma = torch.as_tensor(np.asarray(gamma), dtype=torch.float32, device=self.device)
        self.altitude_base = altitude_corrected(G, delta_z, gamma[self.utc_hour])

    def set_dewpoint(self):
        """E31: Td del GFS interpolado de cada hora (la base) y, si hay Y, Td del WRF (el objetivo)."""
        G = self.fields[:, :4][:, :, CROP_ROWS, CROP_COLS]
        self.td_base = dewpoint(G[:, 0], G[:, 1])                                   # (N, 70, 35)
        if self.Y is not None:
            self.td_true = dewpoint(self.Y[:, 0], self.Y[:, 1])

    def dewpoint_scale(self, train_idx):
        """Desviación estándar del residual de Td SOLO en las horas de train."""
        index = self._index(train_idx)
        return float((self.td_true[index].double() - self.td_base[index].double()).std(correction=0))

    def set_ridge(self, R):
        """
        E27: la base es la predicción de un ridge, (N, 70, 35, 4) en unidades físicas. En las horas
        de train debe venir de un ridge que NO vio su bloque de días (cross-fit). NaN donde no hay.
        """
        assert R.shape == (len(self), *WRF_SHAPE, 4), R.shape
        channels_first = np.ascontiguousarray(R.transpose(0, 3, 1, 2), dtype=np.float32)
        self.ridge_base = torch.from_numpy(channels_first).to(self.device)

    def set_ridge_input(self, R):
        """
        E27b: la predicción del ridge de la hora t como 4 canales de entrada. Mismo archivo que
        set_ridge (train = cross-fit, validación = ridge de todo el train; NaN en el resto).
        """
        assert R.shape == (len(self), *WRF_SHAPE, 4), R.shape
        padded = np.pad(np.asarray(R, dtype=np.float32).transpose(0, 3, 1, 2),
                        ((0, 0), (0, 0), (PAD_SOUTH, PAD_NORTH), (PAD_WEST, PAD_EAST)), mode="edge")
        self.ridge_input = torch.from_numpy(np.ascontiguousarray(padded)).to(self.device)   # (N, 4, 72, 40)

    def set_orography(self, orography):
        """
        orography: salida de build_orography. Prepara el forzamiento orográfico
        w = U·∂z/∂x + V·∂z/∂y (m/s) de cada hora: positivo = el viento del GFS sube la ladera.
        """
        orography = torch.as_tensor(orography, dtype=torch.float32, device=self.device)
        self.forcing = self.fields[:, 2] * orography[0] + self.fields[:, 3] * orography[1]   # (N, 72, 40)
        self.curvature = orography[2]

    def forcing_stats(self, train_idx):
        """Media y desviación de w SOLO en las horas indicadas (el train del fold)."""
        selected = self.forcing[self._index(train_idx)].double()
        return float(selected.mean()), float(selected.std(correction=0))

    def set_history(self, extra_X=None, extra_times=None):
        """
        Calcula las features de memoria larga de cada hora del store. extra_X/extra_times
        añaden horas de GFS a la línea de tiempo (p. ej. las de train.npz para el test).
        Solo se usan horas ANTERIORES a t, nunca Y.
        """
        fields, times = self.fields[:, :4].cpu().numpy(), self.times
        if extra_X is not None:
            extra_times = np.asarray(extra_times).astype(str)
            assert not np.intersect1d(extra_times, self.times).size, "horas repetidas en la línea de tiempo"
            fields = np.concatenate([fields, interpolate_gfs(extra_X, self.interp_matrix)[:, :4]])
            times = np.concatenate([times, extra_times])
        order = np.argsort(times)
        position = np.empty(len(order), dtype=np.int64)
        position[order] = np.arange(len(order))
        history = history_features(fields[order], times[order], position[:len(self)])
        self.history = torch.from_numpy(history).to(self.device)

    def history_stats(self, train_idx):
        """Media y desviación (16,) de medias y tendencias SOLO en las horas de train."""
        selected = self.history[self._index(train_idx), :N_HISTORY_NORMALIZED].cpu().numpy()
        return (selected.mean(axis=(0, 2, 3), dtype=np.float64),
                selected.std(axis=(0, 2, 3), dtype=np.float64))

    def set_run_memory(self):
        """Prepara la memoria de la corrida actual de cada hora (solo GFS, nunca Y)."""
        memory = run_memory_features(self.fields[:, :4].cpu().numpy(), self.times)
        self.run_memory = torch.from_numpy(memory).to(self.device)

    def set_state(self):
        """
        E57: (N, 2, 4, 72, 40) en unidades físicas: el GFS a las 00 UTC del día de cada hora (el estado
        del que arranca la corrida del WRF) y la media del GFS desde las 00 hasta esa hora. Solo usa el
        GFS de horas <= t del mismo día.
        """
        memory = run_memory_features(self.fields[:, :4].cpu().numpy(), self.times)[:, :N_STATE]
        self.state = torch.from_numpy(memory).to(self.device).reshape(len(self), 2, 4, *HALO_SHAPE)

    def run_memory_stats(self, train_idx):
        """Media y desviación (12,) SOLO en las horas de train."""
        selected = self.run_memory[self._index(train_idx), :N_RUN_NORMALIZED].cpu().numpy()
        return (selected.mean(axis=(0, 2, 3), dtype=np.float64),
                selected.std(axis=(0, 2, 3), dtype=np.float64))

    def context_stats(self, train_idx):
        """Media y desviación (4,) de RH, T, U, V del GFS NATIVO en las horas de train."""
        selected = self.native[self._index(train_idx)].double()          # (n, 4, 17, 13)
        return (selected.mean(dim=(0, 2, 3)).cpu().numpy(),
                selected.std(dim=(0, 2, 3), correction=0).cpu().numpy())

    def context(self, sample_idx, mean, std, shift=None, scale=None, thermo=None):
        """
        (B, 20, 17, 13): el GFS completo (fila 0 = sur) de t-2..t+2, 5 frames × RH,T,U,V.
        Las entradas 5-8 de mean y std son las de context_stats.
        """
        frames = self.window_idx[self._index(sample_idx)]                       # (B, 5)
        mean = torch.as_tensor(mean, dtype=torch.float32, device=self.device)[5:9].view(1, 1, 4, 1, 1)
        std = torch.as_tensor(std, dtype=torch.float32, device=self.device)[5:9].view(1, 1, 4, 1, 1)
        native = self.native[frames] if shift is None else shift_levels(self.native[frames], shift)
        if scale is not None:
            native = scale_wind(native, scale)
        if thermo is not None:
            native = thermo_fields(native, thermo)
        return ((native - mean) / std).flatten(1, 2)

    def model_extras(self, model, sample_idx, mean, std, shift=None, scale=None, thermo=None):
        """Argumentos de model(x, ...) además de x: el GFS grueso y, para E8, la interpolación."""
        if model.uses_coarse:
            return self.context(sample_idx, mean, std, shift, scale, thermo), self.interp
        return (self.context(sample_idx, mean, std, shift, scale, thermo),) if model.uses_context else ()

    def noisy_fields(self, frames, noise_sigma, generator=None):
        """
        (B, 5, 5, 72, 40) con ruido gaussiano añadido al GFS NATIVO antes de interpolar.

        noise_sigma (4,): desviación del ruido de RH, T, U, V en unidades físicas.
        Un frame copiado recibe el mismo ruido que su origen (sigue siendo una copia).
        """
        B = len(frames)
        sigma = torch.as_tensor(noise_sigma, dtype=torch.float32, device=self.device).view(1, 1, 4, 1, 1)
        noise = torch.randn(B, N_FRAMES, 4, 17, 13, generator=generator, device=self.device) * sigma
        first_with_same_hour = (frames[:, :, None] == frames[:, None, :]).int().argmax(dim=2)   # (B, 5)
        noise = noise[torch.arange(B, device=self.device)[:, None], first_with_same_hour]

        gfs = self.native[frames] + noise                                     # (B, 5, 4, 17, 13)
        gfs[:, :, 0] = gfs[:, :, 0].clamp(0.0, 100.0)                         # RH sigue siendo un %
        fine = (gfs.flatten(-2) @ self.interp.T).reshape(B, N_FRAMES, 4, *HALO_SHAPE)
        wind_speed = torch.sqrt(fine[:, :, 2] ** 2 + fine[:, :, 3] ** 2)
        return torch.cat([fine, wind_speed[:, :, None]], dim=2)

    def inputs(self, sample_idx, mean, std, noise_sigma=None, generator=None, use_climatology=None,
               use_orography=None, use_history=None, use_run=None, use_lead=None,
               use_sun=None, use_valley=None, use_sx=None, use_stability=None, use_ridge=None, shift=None, scale=None, thermo=None,
               use_state=None):
        """
        X: (B, 16, 5, 72, 40). mean y std (5,) vienen del train del fold.
        noise_sigma solo se usa al ENTRENAR; G y el target salen siempre del GFS limpio.
        use_climatology: None = añadirla si está cargada; True/False la exige u omite
        (un ensamble puede mezclar modelos con y sin climatología sobre el mismo store).
        use_orography: igual, para el forzamiento w y la curvatura (van al final). Con ellos,
        mean y std tienen un sexto valor: los de w.
        """
        sample_idx = self._index(sample_idx)
        frames = self.window_idx[sample_idx]                                   # (B, 5)
        B = len(sample_idx)
        size = (B, -1, N_FRAMES, *HALO_SHAPE)

        if use_orography is None:
            use_orography = self.forcing is not None
        all_mean = torch.as_tensor(mean, dtype=torch.float32, device=self.device)
        all_std = torch.as_tensor(std, dtype=torch.float32, device=self.device)
        mean = all_mean[:5].view(1, 1, 5, 1, 1)
        std = all_std[:5].view(1, 1, 5, 1, 1)
        fields = (self.fields[frames] if noise_sigma is None
                  else self.noisy_fields(frames, noise_sigma, generator))      # (B, T, 5, 72, 40)
        if shift is not None:                    # E29, solo al entrenar; el target no cambia
            assert noise_sigma is None
            fields = shift_levels(fields, shift)
        if scale is not None:                    # E38, solo al entrenar; el target U, V se escala aparte
            assert noise_sigma is None
            fields = scale_wind(fields, scale)
        if thermo is not None:                   # E43: RH y T consistentes; el target se transforma aparte
            assert noise_sigma is None
            fields = thermo_fields(fields, thermo)
        meteo = ((fields - mean) / std).transpose(1, 2)                        # (B, 5, T, 72, 40)

        mask = self.mask[sample_idx][:, None, :, None, None].expand(size[0], 1, *size[2:])
        # La hora sale de `frames`: un frame copiado lleva la hora de los datos copiados.
        hour = self.hour[frames].transpose(1, 2)[:, :, :, None, None].expand(size[0], 2, *size[2:])
        static = self.static[None, :, None].expand(size[0], 8, *size[2:])
        channels = [meteo, mask, hour, static]                                 # 0..15
        if use_climatology is None:
            use_climatology = self.climatology is not None
        if use_climatology:
            assert self.climatology is not None, "el modelo usa climatología y no está cargada"
            # Climatología de la hora UTC de ESE frame (la del dato copiado, si lo es),
            # normalizada igual que RH, T, U, V del GFS (canales 0..3).
            climatology = self.climatology[self.utc_hour[frames]]              # (B, T, 4, 72, 40)
            climatology = (climatology - mean[:, :, :4]) / std[:, :, :4]
            channels.append(climatology.transpose(1, 2))                       # 16..19
        if use_orography:
            assert self.forcing is not None and len(all_mean) == 6 and noise_sigma is None
            forcing = (self.forcing[frames] - all_mean[5]) / all_std[5]        # (B, T, 72, 40), dinámico
            channels.append(forcing[:, None])
            channels.append(self.curvature[None, None, None].expand(size[0], 1, *size[2:]))   # estático
        if use_history is None:
            use_history = self.history is not None
        if use_history:
            # Van al final y son iguales en los 5 frames; las 16 primeras se normalizan
            # con las últimas 16 entradas de mean y std (history_stats).
            assert self.history is not None and noise_sigma is None
            history = self.history[sample_idx].clone()                         # (B, 19, 72, 40)
            n = N_HISTORY_NORMALIZED
            history[:, :n] = ((history[:, :n] - all_mean[-n:].view(1, n, 1, 1))
                              / all_std[-n:].view(1, n, 1, 1))
            channels.append(history[:, :, None].expand(-1, -1, *size[2:]))
        if use_run is None:
            use_run = self.run_memory is not None
        if use_lead is None:
            use_lead = self.lead_only
        if use_run or use_lead:
            # "lead": horas desde la última 00 UTC (= hora UTC del dato de ESE frame) en [0, 1].
            lead = self.utc_hour[frames].float() / 23.0                        # (B, T)
            channels.append(lead[:, None, :, None, None].expand(size[0], 1, *size[2:]))
        if use_run:
            assert self.run_memory is not None and not use_history and noise_sigma is None
            memory = self.run_memory[sample_idx].clone()                       # (B, 13, 72, 40)
            n = N_RUN_NORMALIZED
            memory[:, :n] = (memory[:, :n] - all_mean[-n:].view(1, n, 1, 1)) / all_std[-n:].view(1, n, 1, 1)
            channels.append(memory[:, :, None].expand(-1, -1, *size[2:]))
        if use_sun is None:
            use_sun = self.sun_channels
        if use_sun:
            assert self.sun is not None
            channels.append(self.sun[frames][:, :, :int(use_sun)].transpose(1, 2))   # (B, n, T, 72, 40)
        if use_valley is None:
            use_valley = self.valley is not None
        if use_valley:
            assert self.valley is not None                                    # estáticos: van al final
            channels.append(self.valley[None, :, None].expand(size[0], N_VALLEY, *size[2:]))
        if use_ridge is None:
            use_ridge = self.ridge_input is not None
        if use_ridge:
            # Uno por muestra (hora t), normalizado como RH, T, U, V del GFS (mean y std 0..3).
            assert self.ridge_input is not None
            R = self.ridge_input[sample_idx]
            assert torch.isfinite(R).all(), "hay horas sin predicción del ridge"
            R = (R - all_mean[:4].view(1, 4, 1, 1)) / all_std[:4].view(1, 4, 1, 1)
            channels.append(R[:, :, None].expand(-1, -1, *size[2:]))
        if use_state is None:
            use_state = self.state is not None
        if use_state:
            # E57: uno por muestra (hora t). El aumento de nivel se aplica igual que a los frames y se
            # normaliza como RH, T, U, V del GFS (mean y std 0..3).
            assert self.state is not None and noise_sigma is None and scale is None and thermo is None
            state = self.state[sample_idx]                                     # (B, 2, 4, 72, 40)
            if shift is not None:
                state = shift_levels(state, shift)
            state = (state - all_mean[:4].view(1, 1, 4, 1, 1)) / all_std[:4].view(1, 1, 4, 1, 1)
            channels.append(state.flatten(1, 2)[:, :, None].expand(-1, -1, *size[2:]))
        if use_sx is None:
            use_sx = self.sx is not None
        if use_sx:
            # Uno por muestra (viento de t), al final; normalizado con las 3 últimas de mean y std.
            assert self.sx is not None
            sx = (self.sx[sample_idx] - all_mean[-N_SX:].view(1, N_SX, 1, 1)) / all_std[-N_SX:].view(1, N_SX, 1, 1)
            channels.append(sx[:, :, None].expand(-1, -1, *size[2:]))
        if use_stability is None:
            use_stability = self.stability is not None
        if use_stability:
            # q de cada frame (canal dinámico) y, al final, los 3 índices de t como mapas constantes:
            # el modelo los lee para la FiLM y no los mete en el stem. Normalizados con mean[-4:].
            assert self.stability is not None
            m, s = all_mean[-N_STABILITY_CHANNELS:], all_std[-N_STABILITY_CHANNELS:]
            channels.append(((self.q_fine[frames] - m[0]) / s[0])[:, None])
            indices = (self.stability[sample_idx] - m[1:]) / s[1:]
            channels.append(indices[:, :, None, None, None].expand(-1, -1, *size[2:]))
        return torch.cat(channels, dim=1)

    def reference(self, sample_idx, base="gfs"):
        """
        Base sobre la que la red predice la corrección, (B, 4, 70, 35) en unidades físicas.
        'gfs'    = G, el GFS de la hora t interpolado.
        'clim'   = climatología del WRF para la hora UTC de t (la cargada con set_climatology).
        'hybrid' = G para RH y climatología para T, U y V.
        'alt'    = G corregido por altura (E15; ver set_altitude).
        'ridge'  = predicción del ridge por píxel (E27; ver set_ridge).
        """
        sample_idx = self._index(sample_idx)
        G = self.fields[sample_idx, :4][:, :, CROP_ROWS, CROP_COLS]
        if base == "gfs":
            return G
        if base == "alt":
            assert self.altitude_base is not None
            return self.altitude_base[sample_idx]
        if base == "ridge":
            assert self.ridge_base is not None
            R = self.ridge_base[sample_idx]
            assert torch.isfinite(R).all(), "hay horas sin base ridge"
            return R
        if base == "td":
            assert self.td_base is not None
            return torch.cat([self.td_base[sample_idx][:, None], G[:, 1:]], dim=1)     # canal 0 = Td, no RH
        assert base in ("clim", "hybrid") and self.climatology is not None, base
        climatology = self.climatology[self.utc_hour[sample_idx]][:, :, CROP_ROWS, CROP_COLS]
        return climatology if base == "clim" else torch.cat([G[:, :1], climatology[:, 1:]], dim=1)

    def target_thermo(self, sample_idx, thermo, base="gfs"):
        """E43: z = (Y' - G') / C con la misma transformación aplicada al WRF y a la base."""
        assert base == "gfs" and self.Y is not None
        index = self._index(sample_idx)
        delta, factor = (v.view(len(v), 1, 1) for v in thermo)
        results = []
        for values in (self.Y[index], self.reference(sample_idx, base)):
            rh, temperature = thermo_shift(values[:, 0], values[:, 1], delta, factor)
            results.append(torch.cat([rh[:, None], temperature[:, None], values[:, 2:]], dim=1))
        return (results[0] - results[1]) / self.C

    def target(self, sample_idx, base="gfs"):
        """z = (Y - base) / C: (B, 4, 70, 35)."""
        assert self.Y is not None, "este conjunto no tiene Y"
        index = self._index(sample_idx)
        if base == "td":
            # En el canal 0 el residual es de Td y se normaliza con su desviación en el train.
            assert self.td_true is not None and self.td_scale is not None
            Y = torch.cat([self.td_true[index][:, None], self.Y[index][:, 1:]], dim=1)
            scale = self.C.clone()
            scale[:, 0] = self.td_scale
            return (Y - self.reference(sample_idx, base)) / scale
        return (self.Y[index] - self.reference(sample_idx, base)) / self.C
