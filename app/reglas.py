"""
Reglas del semáforo. Todo umbral sale de la entrevista con el supervisor de campo (testimonio de un fundo,
variedad Emerald) o de las líneas que el fundo ya usa en su tablero; los marcados PROPUESTA son del equipo.
Se cambian aquí, en un solo lugar.
"""
import numpy as np

VENTANA = list(range(3, 10))          # aplicación 3:00–9:00 (hora de Perú)
VENTANA_LLUVIA = list(range(3, 12))   # hasta 11:00 si llueve

HR_ALTA = 75          # testimonio: > 70–75 % por 5 h seguidas frena la absorción del fertilizante
HR_MUY_ALTA = 90      # PROPUESTA: con 75 % el 92 % de los días de ene–abr saldrían en alerta (datos del fundo)
HORAS_SEGUIDAS = 5    # testimonio
HR_BAJA = 30          # testimonio: < 30 % deshidrata la fruta
LLUVIA_DIA = 10.0     # testimonio: > 10–11 mm constantes pueden partir la baya
LLUVIA_AVISO = 2.0    # PROPUESTA: lluvia del día que ya amerita revisar
LLUVIA_HORA = 0.5     # PROPUESTA: una hora "con lluvia" en la barra horaria
DPV_LINEAS = (5.0, 35.0)  # hPa: líneas mínima y máxima del tablero del fundo (columnas Lim Min/Sup DPV)

ORDEN = {"ok": 0, "mod": 1, "cri": 2}
TEXTO = {"ok": "Óptimo", "mod": "Moderado", "cri": "Crítico", "na": "Sin umbral"}


def racha(valores, umbral):
    """Máximo de horas seguidas por encima del umbral."""
    mejor = actual = 0
    for v in valores:
        actual = actual + 1 if v > umbral else 0
        mejor = max(mejor, actual)
    return mejor


def dpv_hpa(t_c, hr):
    """Déficit de presión de vapor en hPa (Tetens), como en el tablero del fundo."""
    es = 6.1078 * np.exp(17.27 * t_c / (t_c + 237.3))
    return es * (1 - np.asarray(hr) / 100.0)


def evaluar(hora, hr, t_c, viento_kmh, lluvia_mm):
    """
    hora: horas locales (0–23) del día evaluado; el resto, valores por hora en la celda.
    Devuelve el semáforo de la estación, de cada variable y de cada hora de 3 a 11.
    """
    hora = np.asarray(hora)
    w = np.isin(hora, VENTANA)
    hr_w, t_w = np.asarray(hr)[w], np.asarray(t_c)[w]
    lluvia = np.asarray(lluvia_mm)
    lluvia_dia = float(np.nansum(lluvia))
    lluvia_ventana = float(np.nansum(lluvia[np.isin(hora, VENTANA_LLUVIA)]))
    r75, r90 = racha(hr_w, HR_ALTA), racha(hr_w, HR_MUY_ALTA)
    dpv = dpv_hpa(t_w, hr_w)

    est_hr = "cri" if r90 >= HORAS_SEGUIDAS else "mod" if (r75 >= HORAS_SEGUIDAS or hr_w.min() < HR_BAJA) else "ok"
    est_ll = "cri" if lluvia_dia >= LLUVIA_DIA else "mod" if (lluvia_dia >= LLUVIA_AVISO or lluvia_ventana >= LLUVIA_HORA) else "ok"
    general = max(est_hr, est_ll, key=ORDEN.get)
    llueve = lluvia_ventana >= LLUVIA_HORA

    barra = []
    for h in VENTANA_LLUVIA:
        k = np.where(hora == h)[0]
        if not len(k):
            barra.append({"h": h, "e": "na"})
            continue
        k = k[0]
        e = "cri" if (lluvia[k] >= LLUVIA_HORA or hr[k] > HR_MUY_ALTA) else "mod" if hr[k] > HR_ALTA else "ok"
        barra.append({"h": h, "e": e, "hr": round(float(hr[k])), "t": round(float(t_c[k]), 1),
                      "ll": round(float(lluvia[k]), 1), "v": round(float(viento_kmh[k]))})

    motivo_hr = (f"Más de {HR_MUY_ALTA} % por {r90} h seguidas" if est_hr == "cri" else
                 f"Más de {HR_ALTA} % por {r75} h seguidas" if r75 >= HORAS_SEGUIDAS else
                 f"Baja a {round(float(hr_w.min()))} %" if hr_w.min() < HR_BAJA else
                 f"Máx. {r75} h seguidas sobre {HR_ALTA} %")
    return {
        "estado": general,
        "ventana": "3:00 – 11:00" if llueve else "3:00 – 9:00",
        "barra": barra,
        "variables": {
            "lluvia": {"estado": est_ll, "valor": round(lluvia_dia, 1), "unidad": "mm/día", "ventana_mm": round(lluvia_ventana, 1),
                       "detalle": f"{round(lluvia_ventana, 1)} mm entre 3 y 11 a. m.", "fuente": "GFS"},
            "humedad": {"estado": est_hr, "valor": round(float(hr_w.mean())), "unidad": "% prom.",
                        "detalle": motivo_hr, "racha75": r75, "racha90": r90},
            "viento": {"estado": "na", "valor": round(float(np.max(np.asarray(viento_kmh)[w]))), "unidad": "km/h máx.",
                       "detalle": "Sin umbral de suspensión aún"},
            "dpv": {"estado": "na", "valor": round(float(dpv.mean()), 1), "unidad": "hPa prom.",
                    "detalle": ("Dentro" if DPV_LINEAS[0] <= dpv.mean() <= DPV_LINEAS[1] else "Fuera")
                    + f" de las líneas {DPV_LINEAS[0]:g}–{DPV_LINEAS[1]:g} de su tablero"},
            "temperatura": {"estado": "na", "valor": round(float(t_w.min()), 1), "unidad": "°C mín.",
                            "detalle": f"Máx. {round(float(t_w.max()), 1)} °C en la ventana"},
        },
    }


def nivel_pixel(hr_ventana):
    """(H, 70, 35) humedad de la ventana -> (70, 35) nivel 0/1/2 por la regla de humedad."""
    a = np.asarray(hr_ventana)
    r75 = np.zeros(a.shape[1:], int); r90 = np.zeros(a.shape[1:], int)
    c75 = np.zeros_like(r75); c90 = np.zeros_like(r90)
    for capa in a:
        c75 = np.where(capa > HR_ALTA, c75 + 1, 0); r75 = np.maximum(r75, c75)
        c90 = np.where(capa > HR_MUY_ALTA, c90 + 1, 0); r90 = np.maximum(r90, c90)
    return np.where(r90 >= HORAS_SEGUIDAS, 2, np.where(r75 >= HORAS_SEGUIDAS, 1, 0))
