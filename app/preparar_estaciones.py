"""
Pasa los Excel de las estaciones del fundo a una tabla horaria liviana (app/datos/estaciones_horario.csv.gz).
Los datos son del fundo: NO se suben al repositorio público (están en el .gitignore).

    python app/preparar_estaciones.py --carpeta ruta/a/los/excel      # todos los .xlsx de la carpeta
    python app/preparar_estaciones.py archivo1.xlsx archivo2.xlsx

Reconoce el tipo de archivo por sus hojas (no por el nombre): «BD» trae varias estaciones, con una columna que
dice cuál; «Data DAVIS …» trae una sola. Qué estación es cada una sale del archivo privado de estaciones
(ver app/privado.py). Supone que la hora de los registros es la de Perú.
Columnas de salida: id, local, T (°C), HR (%), viento_kmh.
"""
import argparse
from pathlib import Path

import pandas as pd
from python_calamine import CalamineWorkbook

import privado

APP = Path(__file__).resolve().parent


def normal(texto):
    return "".join(c for c in str(texto).lower() if c.isalnum())


def hoja(libro, nombre, columnas):
    filas = libro.get_sheet_by_name(nombre).to_python()
    encabezado = [str(h).strip() for h in filas[0]]
    idx = [encabezado.index(c) for c in columnas]
    return pd.DataFrame([[f[i] for i in idx] for f in filas[1:]], columns=columnas)


def a_horario(df, fecha, hora, t, hr, viento):
    d = pd.DataFrame({"fecha": pd.to_datetime(df[fecha], errors="coerce"),
                      "hora": df[hora].map(lambda x: getattr(x, "hour", None)),
                      "T": pd.to_numeric(df[t], errors="coerce"),
                      "HR": pd.to_numeric(df[hr], errors="coerce"),
                      "viento_kmh": pd.to_numeric(df[viento], errors="coerce")})
    d.loc[(d["HR"] < 5) | (d["HR"] > 100), "HR"] = None          # sensores en cero o fuera de rango
    d.loc[(d["T"] < -10) | (d["T"] > 45), "T"] = None
    d.loc[(d["viento_kmh"] < 0) | (d["viento_kmh"] > 150), "viento_kmh"] = None
    d = d.dropna(subset=["fecha", "hora"])
    d["local"] = d.fecha + pd.to_timedelta(d.hora, unit="h")
    return d.groupby("local")[["T", "HR", "viento_kmh"]].mean()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("archivos", nargs="*", help="archivos .xlsx")
    ap.add_argument("--carpeta", help="carpeta con los .xlsx")
    ap.add_argument("--salida", default=str(APP / "datos" / "estaciones_horario.csv.gz"))
    a = ap.parse_args()
    archivos = [Path(f) for f in a.archivos] + (sorted(Path(a.carpeta).glob("*.xlsx")) if a.carpeta else [])
    estaciones = privado.estaciones_privadas()
    if not archivos:
        raise SystemExit("No hay archivos .xlsx: usa --carpeta o pásalos como argumentos.")
    if estaciones is None:
        raise SystemExit("Falta el archivo privado de estaciones (variable AGRO_ESTACIONES).")
    por_nombre = {normal(e["nombre"]): e["id"] for e in estaciones if e["excel"] == "bd"}
    davis_ids = [e["id"] for e in estaciones if e["excel"] == "davis"]

    partes = []
    for f in archivos:
        libro = CalamineWorkbook.from_path(str(f))
        davis = [h for h in libro.sheet_names if h.upper().startswith("DATA DAVIS")]
        if "BD" in libro.sheet_names:
            df = hoja(libro, "BD", ["Fecha", "Hora", "Temperatura", "Humedad Relativa", "Velocidad de Viento", "Fundo"]).drop_duplicates()
            for nombre, g in df.groupby("Fundo"):
                if normal(nombre) in por_nombre:
                    h = a_horario(g, "Fecha", "Hora", "Temperatura", "Humedad Relativa", "Velocidad de Viento")
                    h["id"] = por_nombre[normal(nombre)]; partes.append(h)
        elif davis and davis_ids:
            df = hoja(libro, davis[0], ["Date", "Time", "Temp out", "Out hum", "Wind speed"])
            h = a_horario(df, "Date", "Time", "Temp out", "Out hum", "Wind speed")
            h["id"] = davis_ids[0]; partes.append(h)
        else:
            continue
        print("leído:", len(partes), "series", flush=True)
    if not partes:
        raise SystemExit("Ningún archivo tenía las hojas esperadas («BD» o «Data DAVIS …»).")
    out = pd.concat(partes).reset_index().groupby(["id", "local"]).mean().reset_index()
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(a.salida, index=False)
    print(out.groupby("id").local.agg(["min", "max", "count"]))


if __name__ == "__main__":
    main()
