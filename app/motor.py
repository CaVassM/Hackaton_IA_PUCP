"""
Motor del producto: pronóstico GFS actual -> modelo de downscaling del equipo (los MISMOS pesos de Kaggle)
-> mapas de 3 km -> celda de cada estación del fundo -> semáforo, zonas de riesgo y confianza.

    python app/motor.py            # imprime el semáforo de mañana (sirve para probar sin la web)
"""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests
import torch

APP = Path(__file__).resolve().parent
RAIZ = APP.parent
sys.path.insert(0, str(RAIZ / "train"))
sys.path.insert(0, str(APP))

from tautlite import submit as S  # noqa: E402
from tautlite import ridge as R  # noqa: E402
from gfs_forecast import API, API_HIST, LATS, LONS, get_gfs_forecast  # noqa: E402
import privado  # noqa: E402
import reglas  # noqa: E402

MODELO = RAIZ / "models" / "e41_e40"   # el que predice cualquier hora; ver README
LIMA = timezone(timedelta(hours=-5))
KM2_PIXEL = 9.0

_ensemble = None


def ensamble():
    global _ensemble
    if _ensemble is None:
        _ensemble = S.load_ensemble(MODELO, "cpu")
        assert _ensemble.get("regimes") is None, "la app espera un ensamble de pesos fijos (e41_e40)"
    return _ensemble


def ubicar(lista, ter):
    """Completa lat/lon con el centro de la celda cuando la estación no los trae (las de demostración)."""
    return [{"lat": round(float(ter["wrf_lats"][e["celda"][0]]), 4),
             "lon": round(float(ter["wrf_lons"][e["celda"][1]]), 4), **e} for e in lista]


def terreno():
    with np.load(MODELO / "terrain.npz") as t:
        return {k: t[k] for k in ("dem", "wrf_lats", "wrf_lons")}


# --------------------------------------------------------------------------- datos de entrada
def margen():
    """Horas vecinas que exige el ensamble a cada lado (t-2..t+2 -> 2), leído de los .json de cada red."""
    nombres = json.loads((MODELO / "ensemble.json").read_text(encoding="utf-8"))["components"]
    return max((json.loads((MODELO / f"{n}.json").read_text(encoding="utf-8"))["model"]["frames"] - 1) // 2
               for n in nombres)


def horas_utc(dia, extra=0):
    """Las 24 h del día `dia` en Lima, en UTC 'YYYYMMDDHH', con `extra` horas a cada lado."""
    inicio = datetime(dia.year, dia.month, dia.day, tzinfo=LIMA).astimezone(timezone.utc)
    return [(inicio + timedelta(hours=h)).strftime("%Y%m%d%H") for h in range(-extra, 24 + extra)]


def _tramo(horas):
    """past_hours y forecast_hours de Open-Meteo para que la descarga cubra `horas`."""
    ahora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    desde, hasta = (datetime.strptime(h, "%Y%m%d%H").replace(tzinfo=timezone.utc) for h in (horas[0], horas[-1]))
    return max(1, int((ahora - desde).total_seconds() // 3600) + 1), max(1, int((hasta - ahora).total_seconds() // 3600) + 2)


def recortar(X, times, horas):
    """Deja exactamente `horas`; si falta alguna, error (el modelo copiaría la vecina sin avisar)."""
    pos = {str(t): k for k, t in enumerate(times)}
    faltan = [h for h in horas if h not in pos]
    if faltan:
        raise RuntimeError(f"El GFS no cubre el día completo: faltan {len(faltan)} de {len(horas)} horas.")
    return X[[pos[h] for h in horas]], np.array(horas)


def descargar_gfs(horas):
    """GFS para exactamente esas horas; reusa la caché de 1 h solo si las cubre."""
    atras, adelante = _tramo(horas)
    cache = str(APP / "datos" / "gfs_cache.npz")
    (APP / "datos").mkdir(exist_ok=True)
    X, times = get_gfs_forecast(forecast_hours=adelante, past_hours=atras, cache_path=cache)
    if not set(horas) <= set(times.astype(str)):
        X, times = get_gfs_forecast(forecast_hours=adelante, past_hours=atras, cache_path=cache, cache_max_age_h=0)
    return recortar(X, times, horas)


def lluvia_puntos(puntos, horas, chunk=50):
    """
    Lluvia horaria del GFS (mm) en una lista de (lat, lon) para esas horas: (puntos, horas).
    None si falla la descarga o falta alguna hora: sin dato no es lo mismo que sin lluvia.
    """
    atras, adelante = _tramo(horas)
    valores = []
    try:
        for i in range(0, len(puntos), chunk):
            sub = puntos[i:i + chunk]
            r = requests.get(API, timeout=60, params={
                "latitude": ",".join(str(a) for a, _ in sub), "longitude": ",".join(str(b) for _, b in sub),
                "hourly": "precipitation", "models": "gfs_global", "timezone": "GMT",
                "past_hours": atras, "forecast_hours": adelante})
            r.raise_for_status()
            js = r.json()
            for j in js if isinstance(js, list) else [js]:
                serie = {t.replace("-", "").replace("T", "")[:10]: v
                         for t, v in zip(j["hourly"]["time"], j["hourly"]["precipitation"])}
                valores.append([np.nan if serie.get(h) is None else serie[h] for h in horas])
    except requests.RequestException:
        return None
    valores = np.array(valores, float)
    return None if np.isnan(valores).any() else valores


# --------------------------------------------------------------------------- modelo
def predecir(X, times, filas):
    """
    Mapas (len(filas), 70, 35, 4) del ensamble completo y la dispersión de la humedad entre sus redes.
    Combina igual que tautlite.submit.predict_ensemble (redes ponderadas + ridge); se calcula red por red
    para medir cuánto coinciden.
    """
    ens = ensamble()
    split = {"X": X, "times": np.asarray(times).astype(str)}
    store = S.make_store(split, ens, "cpu")
    filas = np.asarray(filas)
    por_red = np.stack([S.predict_maps([m], store, filas, ens["mean"][k], ens["std"][k], clip_rh=False)
                        for k, m in enumerate(ens["models"])]).astype(np.float64)      # (redes, N, 70, 35, 4)
    w = np.asarray(ens["weights"], float)
    redes = np.tensordot(w, por_red, axes=1)
    total = redes
    if ens.get("ridge") is not None:
        wr = ens["ridge"]["weight"]
        total = (1 - wr) * redes + wr * R.predict(ens["ridge"]["model"], X, split["times"], ens["interp"], rows=filas)
    total[..., 0] = np.clip(total[..., 0], 0, 100)
    media = np.tensordot(w, por_red[..., 0], axes=1)
    dispersion = np.sqrt(np.tensordot(w, (por_red[..., 0] - media) ** 2, axes=1))      # (N, 70, 35)
    return total.astype(np.float32), dispersion.astype(np.float32)


def a_lima(t_utc):
    return datetime.strptime(str(t_utc), "%Y%m%d%H").replace(tzinfo=timezone.utc).astimezone(LIMA)


def dia_objetivo(ahora=None):
    """Antes de las 9 a. m. importa la madrugada de hoy; después, la de mañana (se decide en la tarde)."""
    ahora = ahora or datetime.now(LIMA)
    return (ahora.date() if ahora.hour < 9 else ahora.date() + timedelta(days=1))


def correccion():
    """Corrección por estación y hora local que calcula validar_estaciones.py (si ya se corrió)."""
    f = APP / "datos" / "correccion.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


# --------------------------------------------------------------------------- análisis de imagen
def zonas_de_riesgo(nivel, ter, lista):
    """
    Regiones conectadas del mapa de riesgo (scipy.ndimage.label): área, rango de altitud y la estación
    más cercana. Convierte 2,450 píxeles en 2 o 3 frases.
    """
    from scipy import ndimage
    salida = []
    for valor, nombre in ((2, "cri"), (1, "mod")):
        etiquetas, n = ndimage.label(nivel >= valor)
        for k in range(1, n + 1):
            m = etiquetas == k
            if m.sum() < 3:
                continue
            filas, cols = np.where(m)
            plat, plon = ter["wrf_lats"][filas], ter["wrf_lons"][cols]
            # Distancia desde el píxel de la zona más cercano a cada estación (no desde el centro: cuando todo el
            # valle es una sola zona, su centro queda lejos y la zona se perdía aunque cubra las estaciones).
            d = [(float(((plat - e["lat"]) ** 2 + (plon - e["lon"]) ** 2).min()), e["nombre"]) for e in lista]
            alt = ter["dem"][m]
            salida.append({"nivel": nombre, "km2": round(float(m.sum() * KM2_PIXEL)),
                           "alt_min": int(np.percentile(alt, 5)), "alt_max": int(np.percentile(alt, 95)),
                           "cerca_de": min(d)[1], "dist_km": round(float(np.sqrt(min(d)[0]) * 111))})
    salida = [z for z in salida if z["dist_km"] <= 30]        # solo lo que importa al fundo
    salida.sort(key=lambda z: (-reglas.ORDEN[z["nivel"]], z["dist_km"], -z["km2"]))
    return salida[:4]


# --------------------------------------------------------------------------- todo junto
def entradas(dia=None):
    """GFS + modelo para el día objetivo completo. No sabe nada de estaciones ni de reglas."""
    inicio = time.time()
    dia = dia or dia_objetivo()
    m = margen()
    X, times = descargar_gfs(horas_utc(dia, m))
    filas = np.arange(m, m + 24)                          # las 24 h locales del día
    Y, disp = predecir(X, times, filas)                   # (24, 70, 35, 4)
    malla = [(float(a), float(b)) for a in LATS for b in LONS]
    grilla = lluvia_puntos(malla, horas_utc(dia))         # solo para la capa animada del mapa
    return {"dia": dia, "gfs_desde": times[0], "Y": Y, "disp": disp, "inicio": inicio,
            "lluvia_mapa": None if grilla is None else grilla.T.reshape(24, len(LATS), len(LONS))}


def armar(base, lista, modo, lluvia, ter):
    """
    Semáforo, zonas y mapas para una lista de estaciones. modo 'demo' no incluye lat, lon, altitud ni maps.
    lluvia: (estaciones, 24) en mm, o None.
    """
    dia, Y, disp = base["dia"], base["Y"], base["disp"]
    horas = np.arange(24)
    T = Y[..., 1] - 273.15
    HR = Y[..., 0]
    VIENTO = np.hypot(Y[..., 2], Y[..., 3]) * 3.6
    corr = correccion()
    ubicadas = ubicar(lista, ter)

    resultado = []
    for s, e in enumerate(ubicadas):
        i, j = e["celda"]
        hr, t, v = HR[:, i, j].astype(float), T[:, i, j].astype(float), VIENTO[:, i, j].astype(float)
        corregido = False
        if corr and e["id"] in corr["estaciones"]:
            c = corr["estaciones"][e["id"]]
            t = t + np.array(c["T"]); hr = np.clip(hr + np.array(c["HR"]), 0, 100)
            corregido = True
        ll = np.zeros(24) if lluvia is None else lluvia[s]
        ev = reglas.evaluar(horas, hr, t, v, ll)
        w = np.isin(horas, reglas.VENTANA)
        sd = float(disp[w, i, j].mean())
        ev.update({"id": e["id"], "nombre": e["nombre"], "celda": [i, j], "alt_celda": int(ter["dem"][i, j]),
                   "corregido": corregido,
                   "confianza": {"sd_hr": round(sd, 1), "nivel": "alta" if sd < 4 else "media" if sd < 8 else "baja"}})
        if modo == "privado":
            ev.update({k: e[k] for k in ("lat", "lon", "altitud", "maps") if k in e})
        resultado.append(ev)

    # Mapas de la ventana (3 a 11 a. m.) para la pantalla Mapa, en enteros para que pese poco.
    w9 = np.isin(horas, reglas.VENTANA_LLUVIA)
    nivel = reglas.nivel_pixel(HR[np.isin(horas, reglas.VENTANA)])
    dpv = reglas.dpv_hpa(T, HR)
    mapas = {"horas": horas[w9].tolist(),
             "hr": np.rint(HR[w9]).astype(int).tolist(),
             "t": np.rint(T[w9] * 10).astype(int).tolist(),
             "viento": np.rint(VIENTO[w9]).astype(int).tolist(),
             "dpv": np.rint(dpv[w9] * 10).astype(int).tolist(),
             "u": np.rint(Y[w9][..., 2] * 10).astype(int).tolist(),       # m/s × 10, para animar el viento
             "v": np.rint(Y[w9][..., 3] * 10).astype(int).tolist(),
             "nivel": nivel.tolist()}
    if base["lluvia_mapa"] is not None:
        mapas["lluvia"] = np.round(base["lluvia_mapa"][w9], 1).tolist()
        mapas["lluvia_lats"], mapas["lluvia_lons"] = LATS.tolist(), LONS.tolist()
    salida = {
        "modo": modo,
        "dia": dia.isoformat(),
        "es_hoy": dia == datetime.now(LIMA).date(),
        "generado": datetime.now(LIMA).isoformat(timespec="minutes"),
        "gfs_desde": a_lima(base["gfs_desde"]).isoformat(timespec="minutes"),
        "lluvia_disponible": lluvia is not None,
        "modelo": MODELO.name,
        "segundos": round(time.time() - base["inicio"], 1),
        "conteo": {k: sum(r["estado"] == k for r in resultado) for k in ("ok", "mod", "cri")},
        "estaciones": resultado,
        "zonas": zonas_de_riesgo(nivel, ter, ubicadas),
        "terreno": {"dem": np.rint(ter["dem"]).astype(int).tolist(),
                    "lat": [round(float(x), 4) for x in ter["wrf_lats"]],
                    "lon": [round(float(x), 4) for x in ter["wrf_lons"]]},
        "mapas": mapas,
    }
    if lluvia is None:
        salida["aviso"] = "No hay datos de lluvia: el semáforo de hoy no la considera."
    return salida


def pronosticos(dia=None):
    """
    Corre la cadena completa y devuelve {"demo": ..., "privado": ... o None}. El modelo corre una sola vez.
    """
    ter = terreno()
    base = entradas(dia)
    listas = {"demo": privado.estaciones_demo(), "privado": privado.estaciones_privadas()}
    salida = {}
    for modo, lista in listas.items():
        if lista is None:
            salida[modo] = None
            continue
        puntos = [(e["lat"], e["lon"]) for e in ubicar(lista, ter)]
        salida[modo] = armar(base, lista, modo, lluvia_puntos(puntos, horas_utc(base["dia"])), ter)
    return salida


def pronostico(dia=None):
    """El de las estaciones reales si están en esta computadora; si no, el de demostración."""
    p = pronosticos(dia)
    return p["privado"] or p["demo"]


if __name__ == "__main__":
    p = pronostico()
    print(f"Día {p['dia']} · modo {p['modo']} · {p['segundos']} s · {p['conteo']}")
    for e in p["estaciones"]:
        v = e["variables"]
        print(f"  {e['nombre']:17s} {reglas.TEXTO[e['estado']]:9s} HR {v['humedad']['valor']} % "
              f"({v['humedad']['detalle']}) · lluvia {v['lluvia']['valor']} mm · confianza {e['confianza']['nivel']}")
    for z in p["zonas"]:
        print(f"  zona {z['nivel']}: {z['km2']} km², {z['alt_min']}–{z['alt_max']} m, a {z['dist_km']} km de {z['cerca_de']}")
