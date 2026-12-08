"""
¿Acierta el modelo en el fundo? Compara, hora por hora, lo que habría pronosticado la app con lo que
midieron las estaciones del fundo. También mide el GFS crudo (sin nuestro modelo) en la misma celda,
para saber cuánto aporta el downscaling.

    python app/preparar_estaciones.py --carpeta ruta/a/los/excel      # una vez
    python app/validar_estaciones.py --desde 2026-11-17 --hasta 2026-12-03
    python app/validar_estaciones.py --correccion      # además, crea la corrección que usa la app
    python app/validar_estaciones.py --correccion --forzar   # reemplaza una corrección que ya existe

Usa el GFS histórico de Open-Meteo (el mismo modelo que la app, pero reconstruido para fechas pasadas).
Escribe:
  app/datos/validacion.json  -> lo que muestra la pantalla «Confianza» (solo cifras agregadas)
  app/datos/correccion.json  -> (solo con --correccion) sesgo por estación y hora local; la app lo descuenta
La corrección se mide sin trampa: se ajusta con la primera mitad de los días y se evalúa en la segunda.
El archivo final se ajusta con todos los días.
"""
import argparse
import json
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

import motor
import privado
import reglas
from tautlite import ridge as R

ENCOGER = 5.0          # días "virtuales" en cero: con pocos días la corrección se acerca a 0


def sesgo(df):
    """Sesgo medio (observado - modelo) por estación y hora local, encogido hacia 0."""
    g = df.groupby(["id", "hora"])
    n = g.size()
    out = {}
    for var in ("T", "HR"):
        s = g[f"err_{var}"].sum() / (n + ENCOGER)
        out[var] = s
    res = {}
    for est in df.id.unique():
        res[est] = {v: [float(out[v].get((est, h), 0.0)) for h in range(24)] for v in ("T", "HR")}
    return res


def aplicar(df, corr):
    d = df.copy()
    d["pT"] = d.pT + [corr.get(i, {"T": [0] * 24})["T"][h] for i, h in zip(d.id, d.hora)]
    d["pHR"] = np.clip(d.pHR + [corr.get(i, {"HR": [0] * 24})["HR"][h] for i, h in zip(d.id, d.hora)], 0, 100)
    return d


def alerta(d, col):
    """Por estación y día: ¿hubo 5 h seguidas con HR > 75 % entre 3 y 9 a. m.?"""
    v = d[d.hora.isin(reglas.VENTANA)].sort_values("local")
    return v.groupby(["id", "dia"])[col].apply(lambda x: reglas.racha(x, reglas.HR_ALTA) >= reglas.HORAS_SEGUIDAS)


def metricas(d):
    m = {}
    for nombre, (pt, ph) in {"modelo": ("pT", "pHR"), "gfs": ("gT", "gHR")}.items():
        m[nombre] = {"mae_T": round(float((d[pt] - d["T"]).abs().mean()), 2),
                     "mae_HR": round(float((d[ph] - d["HR"]).abs().mean()), 1),
                     "sesgo_T": round(float((d[pt] - d["T"]).mean()), 2),
                     "sesgo_HR": round(float((d[ph] - d["HR"]).mean()), 1)}
    obs, pre = alerta(d, "HR"), alerta(d, "pHR")
    juntos = pd.concat([obs.rename("o"), pre.rename("p")], axis=1).dropna()
    m["alerta_humedad"] = {"dias": int(len(juntos)), "acierto": round(float((juntos.o == juntos.p).mean()), 2),
                           "falsas_alarmas": int((~juntos.o & juntos.p).sum()),
                           "no_avisadas": int((juntos.o & ~juntos.p).sum()),
                           "dias_con_alerta_real": int(juntos.o.sum())}
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", help="AAAA-MM-DD; por defecto, 13 días antes de --hasta")
    ap.add_argument("--hasta", help="AAAA-MM-DD; por defecto, el último día completo con datos de estación")
    ap.add_argument("--correccion", action="store_true", help="escribe app/datos/correccion.json si no existe")
    ap.add_argument("--forzar", action="store_true", help="con --correccion, reemplaza el correccion.json que ya existe")
    a = ap.parse_args()

    lista = privado.estaciones_privadas()
    if lista is None:
        raise SystemExit("Falta el archivo privado de estaciones (variable AGRO_ESTACIONES).")
    obs = pd.read_csv(motor.APP / "datos" / "estaciones_horario.csv.gz", parse_dates=["local"])
    ultimo = (obs.local.max() - pd.Timedelta(days=1)).date()
    a.hasta = a.hasta or ultimo.isoformat()
    a.desde = a.desde or (date.fromisoformat(a.hasta) - timedelta(days=13)).isoformat()
    # Se pide un día antes y uno después para tener las ventanas t-2..t+2 completas.
    ini = (date.fromisoformat(a.desde) - timedelta(days=1)).isoformat()
    fin = (date.fromisoformat(a.hasta) + timedelta(days=1)).isoformat()
    print(f"Descargando GFS histórico {ini} a {fin}…", flush=True)
    X, times = motor.get_gfs_forecast(start_date=ini, end_date=fin)
    times = np.asarray(times).astype(str)
    locales = [motor.a_lima(t) for t in times]
    filas = [k for k, t in enumerate(locales) if a.desde <= t.date().isoformat() <= a.hasta]
    print(f"Prediciendo {len(filas)} horas…", flush=True)
    Y, _ = motor.predecir(X, times, filas)
    G = R.interpolated(np.asarray(X, dtype=np.float64)[filas], motor.ensamble()["interp"])

    filas_df = []
    for e in lista:
        i, j = e["celda"]
        for n, k in enumerate(filas):
            t = locales[k].replace(tzinfo=None)
            filas_df.append({"id": e["id"], "local": pd.Timestamp(t), "hora": t.hour, "dia": t.date(),
                             "pT": Y[n, i, j, 1] - 273.15, "pHR": Y[n, i, j, 0],
                             "gT": G[n, i, j, 1] - 273.15, "gHR": G[n, i, j, 0]})
    d = pd.DataFrame(filas_df).merge(obs, on=["id", "local"]).dropna(subset=["T", "HR"])
    if d.empty:
        raise SystemExit("No hay horas en común entre las estaciones y el periodo pedido.")
    d["err_T"], d["err_HR"] = d["T"] - d.pT, d["HR"] - d.pHR

    dias = sorted(d.dia.unique())
    mitad = dias[len(dias) // 2]
    ajuste, prueba = d[d.dia < mitad], d[d.dia >= mitad]
    corregido = aplicar(prueba, sesgo(ajuste))

    resultado = {
        "periodo": [a.desde, a.hasta], "horas_comparadas": int(len(d)), "generado": datetime.now().isoformat(timespec="minutes"),
        "todo_el_periodo": metricas(d),
        "segunda_mitad": {"sin_correccion": metricas(prueba), "con_correccion": metricas(corregido)},
        "por_estacion": {e: metricas(g) for e, g in d.groupby("id")},
        "nota": "GFS histórico de Open-Meteo; la lluvia no se valida aquí. Cifras de un periodo corto: orientativas.",
    }
    (motor.APP / "datos" / "validacion.json").write_text(json.dumps(resultado, indent=1, default=str), encoding="utf-8")
    if a.correccion:
        destino = motor.APP / "datos" / "correccion.json"
        if destino.exists() and not a.forzar:
            print("correccion.json ya existe y no se ha tocado. Para reemplazarlo: --correccion --forzar")
        else:
            destino.write_text(json.dumps({"periodo": [a.desde, a.hasta], "estaciones": sesgo(d)}, indent=1),
                               encoding="utf-8")
    t = resultado["todo_el_periodo"]
    print(f"Error medio T: modelo {t['modelo']['mae_T']} °C vs GFS {t['gfs']['mae_T']} °C")
    print(f"Error medio HR: modelo {t['modelo']['mae_HR']} % vs GFS {t['gfs']['mae_HR']} %")
    s = resultado["segunda_mitad"]
    print(f"Con corrección (2.ª mitad): T {s['sin_correccion']['modelo']['mae_T']} -> {s['con_correccion']['modelo']['mae_T']} °C, "
          f"HR {s['sin_correccion']['modelo']['mae_HR']} -> {s['con_correccion']['modelo']['mae_HR']} %")
    print("Alerta de humedad:", t["alerta_humedad"])


if __name__ == "__main__":
    main()
