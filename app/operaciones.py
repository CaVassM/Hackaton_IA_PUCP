"""
ChecaYA · operaciones del fundo alrededor del pronóstico: órdenes al equipo (con aprobación del profesional),
estimación de costos y resumen del día. Todo sale del pronóstico que arma motor.py con el modelo del equipo.

La app propone; la decisión final la toma el Jefe de Fundo. Por eso cada orden nace como BORRADOR y solo pasa a
APROBADA cuando una persona la aprueba en la pantalla Órdenes. Nada se envía solo.
"""
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP = Path(__file__).resolve().parent
DATOS = APP / "datos"
LIMA = timezone(timedelta(hours=-5))
_lock = threading.Lock()

DESTINOS = {"sanidad": "Sanidad", "riego": "Riego y fertilización", "rrhh": "RR. HH. y Logística"}
ESTADOS = ["borrador", "aprobada", "enviada", "confirmada", "cerrada", "descartada"]
SIGUIENTE = {"borrador": {"aprobada", "descartada"}, "aprobada": {"enviada", "descartada"},
             "enviada": {"confirmada", "cerrada"}, "confirmada": {"cerrada"}, "cerrada": set(), "descartada": set()}
VERBO = {"ok": "se aplica", "mod": "con cuidado", "cri": "reprogramar"}
TEXTO = {"ok": "Óptimo", "mod": "Moderado", "cri": "Crítico"}

# Supuestos de costos: todos se cambian en Perfil > Costos del fundo. Son ejemplos para mostrar el cálculo, no datos
# del fundo. Lo único que viene de la entrevista es la mitad del fertilizante que se pierde con humedad alta.
COSTOS_BASE = {
    "jornal": 60.0,               # S/ por aplicador y turno (supuesto)
    "aplicadores": 24,            # aplicadores de un turno normal
    "hectareas": 10.0,            # ha que se aplican en una madrugada en el área de cada estación (supuesto)
    "insumo_ha": 180.0,           # S/ de fertilizante o producto por ha y aplicación (supuesto)
    "perdida_humedad": 0.5,       # fracción que no se aprovecha con humedad alta (testimonio: ~la mitad)
}


# --------------------------------------------------------------------------- órdenes
_memoria = threading.local()


class en_memoria:
    """Órdenes que manda el propio equipo, para un despliegue sin disco (p. ej. Vercel): se leen y escriben en
    memoria durante el pedido y se devuelven al equipo, que las guarda."""

    def __init__(self, ordenes):
        self.ordenes = [o for o in (ordenes or []) if isinstance(o, dict) and o.get("id") and o.get("estado") in ESTADOS][-300:]

    def __enter__(self):
        _memoria.lista = self.ordenes
        return self

    def __exit__(self, *_):
        self.ordenes, _memoria.lista = _memoria.lista, None


def _archivo(modo):
    return DATOS / f"ordenes_{'privado' if modo == 'privado' else 'demo'}.json"


def _leer(modo):
    if getattr(_memoria, "lista", None) is not None:
        return _memoria.lista
    f = _archivo(modo)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []


def _escribir(modo, ordenes):
    if getattr(_memoria, "lista", None) is not None:
        _memoria.lista = ordenes[-300:]
        return
    DATOS.mkdir(exist_ok=True)
    tmp = _archivo(modo).with_suffix(".tmp")
    tmp.write_text(json.dumps(ordenes[-300:], ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_archivo(modo))


def ahora():
    return datetime.now(LIMA).isoformat(timespec="minutes")


def listar(modo, dia=None):
    ordenes = _leer(modo)
    if dia:
        ordenes = [o for o in ordenes if o.get("dia") == dia]
    return sorted(ordenes, key=lambda o: o["creada"], reverse=True)


def crear(modo, destino, instruccion, dia, estacion=None, origen="app", autor="Jefe de Fundo"):
    destino = destino if destino in DESTINOS else "sanidad"
    instruccion = " ".join(str(instruccion or "").split())[:400]
    if not instruccion:
        raise ValueError("La orden necesita una instrucción.")
    orden = {"id": uuid.uuid4().hex[:8], "dia": dia, "destino": destino, "destino_nombre": DESTINOS[destino],
             "estacion": (str(estacion)[:60] if estacion else None), "instruccion": instruccion,
             "estado": "borrador", "origen": origen, "creada": ahora(),
             "historial": [{"estado": "borrador", "cuando": ahora(), "quien": autor}]}
    with _lock:
        ordenes = _leer(modo)
        ordenes.append(orden)
        _escribir(modo, ordenes)
    return orden


def cambiar(modo, oid, estado, quien="Jefe de Fundo"):
    if estado not in ESTADOS:
        raise ValueError("Estado no válido.")
    with _lock:
        ordenes = _leer(modo)
        o = next((x for x in ordenes if x["id"] == oid), None)
        if o is None:
            raise KeyError("No existe esa orden.")
        if estado != o["estado"]:
            if estado not in SIGUIENTE[o["estado"]]:
                raise ValueError(f"Una orden {o['estado']} no puede pasar a {estado}.")
            o["estado"] = estado
            o["historial"].append({"estado": estado, "cuando": ahora(), "quien": str(quien)[:40]})
            _escribir(modo, ordenes)
    return o


def editar(modo, oid, instruccion, quien="Jefe de Fundo"):
    """Cambia el texto de una orden que aún no sale (borrador o aprobada). Queda en el historial."""
    instruccion = " ".join(str(instruccion or "").split())[:400]
    if not instruccion:
        raise ValueError("La orden necesita una instrucción.")
    with _lock:
        ordenes = _leer(modo)
        o = next((x for x in ordenes if x["id"] == oid), None)
        if o is None:
            raise KeyError("No existe esa orden.")
        if o["estado"] not in ("borrador", "aprobada"):
            raise ValueError("Solo se edita una orden que aún no se envía.")
        if instruccion != o["instruccion"]:
            o["instruccion"] = instruccion
            o["historial"].append({"estado": o["estado"], "cuando": ahora(), "quien": str(quien)[:40], "nota": "editada"})
            _escribir(modo, ordenes)
    return o


# --------------------------------------------------------------------------- lectura del pronóstico
def mejor_ventana(barra, estado=None):
    """Tramo seguido más largo entre 3 y 9 a. m.: primero en verde; si no hay, en ámbar (igual que la app).
    Si la estación está para reprogramar (estado 'cri') solo cuenta el verde, aunque sea una sola hora."""
    dentro = [b for b in barra if b["h"] <= 9]
    cri = estado == "cri"
    for acepta in (("ok",),) if cri else (("ok",), ("ok", "mod")):
        mejor, ini = None, None
        for i, b in enumerate(dentro):
            if b["e"] in acepta:
                ini = i if ini is None else ini
                if mejor is None or i - ini + 1 > mejor[1] - mejor[0] + 1:
                    mejor = (ini, i)
            else:
                ini = None
        if mejor and mejor[1] - mejor[0] >= (0 if cri else 1):
            return {"desde": dentro[mejor[0]]["h"], "hasta": dentro[mejor[1]]["h"], "tipo": "ok" if len(acepta) == 1 else "mod"}
    return None


DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre",
         "diciembre"]


def fecha_txt(iso):
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


def ventana_txt(w):
    if not w:
        return None
    return f"a las {hora_txt(w['hasta'])}" if w["desde"] == w["hasta"] else f"{w['desde']} a {hora_txt(w['hasta'])}"


def hora_txt(h):
    return "12 a. m." if h == 0 else f"{h} a. m." if h < 12 else "12 m." if h == 12 else f"{h - 12} p. m."


def ficha(e):
    """Lo esencial de una estación, en palabras y números, para el agente y el reporte."""
    v, w = e["variables"], mejor_ventana(e["barra"], e["estado"])
    return {"id": e["id"], "nombre": e["nombre"], "estado": e["estado"], "estado_texto": TEXTO[e["estado"]],
            "decision_sugerida": VERBO[e["estado"]],
            "mejor_ventana": ventana_txt(w),
            "lluvia_mm_dia": v["lluvia"]["valor"], "lluvia_estado": v["lluvia"]["estado"],
            "humedad_prom": v["humedad"]["valor"], "humedad_estado": v["humedad"]["estado"],
            "humedad_detalle": v["humedad"]["detalle"], "horas_seguidas_sobre_75": v["humedad"].get("racha75"),
            "viento_max_kmh": v["viento"]["valor"], "dpv_hpa": v["dpv"]["valor"],
            "temp_min_c": v["temperatura"]["valor"], "altitud_celda_m": e["alt_celda"],
            "confianza": e["confianza"]["nivel"], "dispersion_hr": e["confianza"]["sd_hr"],
            "horas": [{"hora": b["h"], "estado": b["e"], "hr": b.get("hr"), "t": b.get("t"), "lluvia": b.get("ll"),
                       "viento": b.get("v")} for b in e["barra"]]}


def resumen(D):
    return {"dia": D["dia"], "modo": D["modo"], "modelo": D["modelo"], "calculado": D["generado"],
            "conteo": D["conteo"], "estaciones": [{k: f[k] for k in ("nombre", "estado_texto", "decision_sugerida",
                                                                      "mejor_ventana", "lluvia_mm_dia", "humedad_prom")}
                                                   for f in map(ficha, D["estaciones"])],
            "zonas_humedad": D.get("zonas", []),
            "nota": "Humedad, temperatura y viento: nuestro modelo a 3 km. Lluvia: GFS en el punto de cada estación."}


def buscar_estacion(D, texto):
    t = (texto or "").lower().strip()
    if not t:
        return None
    for e in D["estaciones"]:
        n = e["nombre"].lower()
        if t == n or t == e["id"].lower() or n in t or t in n:
            return e
    letras = [e for e in D["estaciones"] if t.split()[-1] == e["nombre"].lower().split()[-1]]
    return letras[0] if len(letras) == 1 else None


# --------------------------------------------------------------------------- costos
def costos_de(params):
    c = dict(COSTOS_BASE)
    for k, v in (params or {}).items():
        if k in c:
            try:
                c[k] = max(0.0, float(v))
            except (TypeError, ValueError):
                pass
    c["aplicadores"] = int(round(c["aplicadores"])) or COSTOS_BASE["aplicadores"]
    c["perdida_humedad"] = min(1.0, c["perdida_humedad"])
    return c


def estimar_costos(D, params=None, estacion=None):
    """
    Dos caminos por estación, para que el profesional compare:
      reprogramar: cuadrilla extra para cerrar la aplicación en las horas útiles que quedan (jornales).
      aplicar igual: con humedad alta se aprovecha ~la mitad del insumo (testimonio); con lluvia, el producto se lava.
    """
    c = costos_de(params)
    lista = [estacion] if estacion else D["estaciones"]
    utiles = {e["id"]: sum(1 for b in e["barra"] if b["h"] <= 9 and b["e"] != "cri") for e in D["estaciones"]}
    # Cuadrilla del fundo, igual que la pantalla Acción: con menos horas útiles se necesitan más aplicadores.
    prom = sum(utiles.values()) / len(utiles)
    if prom >= 7:
        extra, rep = 0, 0.0
    elif prom < 1:
        extra, rep = c["aplicadores"], c["aplicadores"] * c["jornal"]       # no hay horas: otro turno completo
    else:
        extra = max(0, -(-c["aplicadores"] * 7 // prom) - c["aplicadores"])
        rep = extra * c["jornal"]
    filas, tot_riesgo = [], 0.0
    for e in lista:
        llueve_fuerte = e["variables"]["lluvia"]["estado"] == "cri"
        fraccion = c["perdida_humedad"] if (e["variables"]["humedad"]["estado"] != "ok" or llueve_fuerte) else 0.0
        riesgo = fraccion * c["insumo_ha"] * c["hectareas"] if e["estado"] != "ok" else 0.0
        tot_riesgo += riesgo
        filas.append({"estacion": e["nombre"], "estado": TEXTO[e["estado"]], "horas_utiles_3a9": utiles[e["id"]],
                      "insumo_en_riesgo_soles": round(riesgo),
                      "lectura": ("Sin riesgo: se aplica en el turno normal." if e["estado"] == "ok" else
                                  f"Si se aplica igual, ~S/ {round(riesgo):,} de insumo en riesgo en {c['hectareas']:g} ha.")})
    return {"filas": filas, "horas_utiles_promedio": round(prom, 1), "aplicadores_normales": c["aplicadores"],
            "aplicadores_extra": int(extra), "total_reprogramar_soles": round(rep),
            "total_insumo_en_riesgo_soles": round(tot_riesgo), "supuestos": c,
            "nota": "Estimación con supuestos editables en Perfil > Costos. La pérdida de ~50 % del insumo con humedad "
                    "alta es testimonio de un supervisor. La decisión final es del Jefe de Fundo."}
