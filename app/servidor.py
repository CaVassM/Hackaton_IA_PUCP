"""
ChecaYa! · servidor local. Sirve la app móvil, calcula el pronóstico con el modelo del equipo y atiende al
asistente, las órdenes y los reportes.

    python app/servidor.py            # abre http://localhost:8000
    python app/servidor.py --abrir    # además abre el navegador
En el celular (misma red Wi-Fi): http://IP-DE-TU-PC:8000. Para instalarla como app hace falta HTTPS:
    cloudflared tunnel --url http://localhost:8000

Privacidad: sin clave, la API entrega el modo "demo" (estaciones ficticias, sin ubicación). Las estaciones
reales del fundo solo se entregan a quien manda la cabecera  Authorization: Bearer <AGRO_TOKEN>.
"""
import hmac
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory

import privado  # noqa: I001  (primero: carga ../estaciones_privado/.env)
import agente
import operaciones as OP

# Despliegue de demostración (p. ej. Vercel): sirve el último pronóstico calculado con el modelo en app/datos/,
# sin PyTorch, y las órdenes viajan con el propio equipo. La app completa corre con  python app/servidor.py.
INSTANTANEA = os.environ.get("CHECAYA_INSTANTANEA") == "1"
if not INSTANTANEA:
    import motor

APP = Path(__file__).resolve().parent
WEB = APP / "web"
DATOS = APP / "datos"
CACHE = {"demo": DATOS / "pronostico_demo.json", "privado": DATOS / "pronostico.json"}
MAX_EDAD = 3600 * float(os.environ.get("REFRESCO_HORAS", "1"))   # el GFS cambia 4 veces al día

app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
_lock = threading.Lock()
_ultimo = {"demo": None, "privado": None, "hora": 0.0, "error": None}


def _leer_cache():
    for modo, f in CACHE.items():
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("modo") == modo:                       # ignora cachés de versiones anteriores
                _ultimo[modo] = d
    if _ultimo["demo"]:
        _ultimo["hora"] = CACHE["demo"].stat().st_mtime


def con_clave():
    token = os.environ.get("AGRO_TOKEN")
    return bool(token) and hmac.compare_digest(request.headers.get("Authorization", "").encode(),
                                               f"Bearer {token}".encode())


def vencido():
    if INSTANTANEA:
        return False
    d = _ultimo["demo"]
    return d is None or time.time() - _ultimo["hora"] > MAX_EDAD or d["dia"] != motor.dia_objetivo().isoformat()


def calcular(forzar=False):
    if INSTANTANEA:                                                  # sin modelo aquí: queda el último calculado
        return
    antes = _ultimo["hora"]
    with _lock:
        if _ultimo["hora"] != antes or not (forzar or vencido()):      # otro pedido ya lo calculó
            return
        try:
            nuevos = motor.pronosticos()
            DATOS.mkdir(exist_ok=True)
            for modo, d in nuevos.items():
                if d is not None:
                    CACHE[modo].write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            _ultimo.update(nuevos, hora=time.time(), error=None)
        except Exception as e:                                       # sin internet, API saturada…
            traceback.print_exc()
            _ultimo["error"] = str(e)


def datos_para_este_pedido():
    """El pronóstico privado solo con clave; en cualquier otro caso, el de demostración."""
    return (_ultimo["privado"] if con_clave() else None) or _ultimo["demo"]


_val = {"corriendo": False, "error": None}
ESTACIONES = DATOS / "estaciones_horario.csv.gz"
VALIDACION = DATOS / "validacion.json"


def validar_en_fondo():
    """Compara el modelo con las estaciones sin bloquear la app. No toca la corrección (ver validar_estaciones.py)."""
    if INSTANTANEA or _val["corriendo"] or not ESTACIONES.exists() or privado.estaciones_privadas() is None:
        return

    def correr():
        r = subprocess.run([sys.executable, str(APP / "validar_estaciones.py")], cwd=str(APP), capture_output=True, text=True)
        _val["corriendo"] = False
        if r.returncode:
            _val["error"] = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["error"]
            print(r.stderr[-2000:])
        else:
            print(r.stdout)
    _val.update(corriendo=True, error=None)
    threading.Thread(target=correr, daemon=True).start()


@app.after_request
def sin_guardar(r):
    if request.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
        r.headers["Vary"] = "Authorization"
    return r


@app.get("/")
def raiz():
    return redirect("/app/")


@app.get("/app/")
@app.get("/app/<path:ruta>")
def web(ruta="index.html"):
    r = send_from_directory(WEB, ruta)
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.get("/api/pronostico")
def pronostico():
    forzar = request.args.get("refrescar") == "1" and (con_clave() or time.time() - _ultimo["hora"] > 900)
    if forzar or vencido():
        calcular(forzar)
    datos = datos_para_este_pedido()
    if datos is None:
        return jsonify({"error": "No se pudo descargar el pronóstico: " + (_ultimo["error"] or "")}), 503
    datos = dict(datos)
    if INSTANTANEA:
        datos["instantanea"] = True
    if _ultimo["error"]:
        datos["aviso"] = "No se pudo actualizar; se muestra el último pronóstico calculado."
    return jsonify(datos)


@app.get("/api/pronostico.csv")
def pronostico_csv():
    """Una fila por estación y hora (3 a 11 a. m.) para cargar en Power BI o Excel."""
    if vencido():
        calcular()
    d = datos_para_este_pedido()
    if d is None:
        return "No hay pronóstico todavía", 503
    filas = ["dia;estacion;estado_estacion;hora;estado_hora;humedad_pct;temperatura_c;lluvia_mm;viento_kmh"]
    for e in d["estaciones"]:
        for b in e["barra"]:
            filas.append(";".join(str(x) for x in (d["dia"], e["nombre"], e["estado"], b["h"], b["e"], b.get("hr", ""),
                                                  str(b.get("t", "")).replace(".", ","), str(b.get("ll", "")).replace(".", ","), b.get("v", ""))))
    r = app.response_class("﻿" + "\n".join(filas), mimetype="text/csv")
    r.headers["Content-Disposition"] = 'attachment; filename="checaya_' + d['dia'] + '.csv"'
    return r


def modo_pedido():
    """El modo real del pronóstico que recibe este pedido ('privado' solo con clave válida)."""
    return "privado" if con_clave() and _ultimo["privado"] else "demo"


def pronostico_listo():
    if vencido():
        calcular()
    return datos_para_este_pedido()


@app.get("/api/estado")
def estado():
    return jsonify({"ia": "claude" if agente.hay_claude() else "local", "modelo_ia": agente.MODELO_IA,
                    "privado_disponible": bool(os.environ.get("AGRO_TOKEN")) and privado.estaciones_privadas() is not None,
                    "instantanea": INSTANTANEA, "ordenes_en_equipo": INSTANTANEA})


@app.post("/api/sesion")
def sesion():
    """Valida la clave del modo privado. La app la guarda en el equipo y la desbloquea con rostro o huella."""
    clave = str((request.get_json(silent=True) or {}).get("clave", ""))
    token = os.environ.get("AGRO_TOKEN")
    if token and clave and hmac.compare_digest(clave.encode(), token.encode()):
        return jsonify({"ok": True, "modo": "privado"})
    time.sleep(0.8)                                              # frena a quien prueba claves
    return jsonify({"ok": False, "error": "Clave incorrecta."})     # 200: la app lo muestra sin ensuciar la consola


@app.post("/api/agente")
def asistente():
    d = pronostico_listo()
    if d is None:
        return jsonify({"error": "Todavía no hay pronóstico: " + (_ultimo["error"] or "")}), 503
    j = request.get_json(silent=True) or {}
    if not INSTANTANEA:
        return jsonify(agente.responder(j.get("mensaje"), j.get("historial") or [], d, modo_pedido(), j.get("costos"), j.get("rol", "jefe")))
    with OP.en_memoria(j.get("ordenes")) as m:
        r = agente.responder(j.get("mensaje"), j.get("historial") or [], d, modo_pedido(), j.get("costos"), j.get("rol", "jefe"))
    r["ordenes"] = m.ordenes
    return jsonify(r)


@app.get("/api/ordenes")
def ordenes():
    d = datos_para_este_pedido()
    return jsonify({"ordenes": OP.listar(modo_pedido(), request.args.get("dia") or (d or {}).get("dia"))})


@app.post("/api/ordenes")
def nueva_orden():
    d = datos_para_este_pedido()
    j = request.get_json(silent=True) or {}
    try:
        o = OP.crear(modo_pedido(), j.get("destino"), j.get("instruccion"), (d or {}).get("dia") or j.get("dia"),
                     j.get("estacion"), origen=j.get("origen", "app"), autor=j.get("quien", "Jefe de Fundo"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(o), 201


@app.post("/api/ordenes/<oid>")
def mover_orden(oid):
    j = request.get_json(silent=True) or {}
    try:
        if j.get("instruccion") is not None:
            return jsonify(OP.editar(modo_pedido(), oid, j["instruccion"], j.get("quien", "Jefe de Fundo")))
        return jsonify(OP.cambiar(modo_pedido(), oid, j.get("estado"), j.get("quien", "Jefe de Fundo")))
    except KeyError as e:
        return jsonify({"error": str(e.args[0])}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.post("/api/costos")
def costos():
    d = pronostico_listo()
    if d is None:
        return jsonify({"error": "Todavía no hay pronóstico."}), 503
    return jsonify(OP.estimar_costos(d, (request.get_json(silent=True) or {}).get("costos")))


@app.get("/api/validacion")
def validacion():
    if not VALIDACION.exists():
        validar_en_fondo()
        return jsonify({"pendiente": True, "corriendo": _val["corriendo"], "hay_estaciones": ESTACIONES.exists(),
                        "error": _val["error"]})
    d = json.loads(VALIDACION.read_text(encoding="utf-8"))
    if not con_clave():
        d.pop("por_estacion", None)                    # sin clave, solo cifras agregadas
    return jsonify(d)


_leer_cache()

if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", "8000"))
    url = f"http://localhost:{puerto}"
    print(f"ChecaYa! en {url}  (Ctrl+C para salir)")
    print("Asistente: " + ("Claude (" + agente.MODELO_IA + ")" if agente.hay_claude() else "modo local (sin clave de Claude)"))
    hay_reales = privado.estaciones_privadas() is not None and os.environ.get("AGRO_TOKEN")
    print("Estaciones reales disponibles con clave." if hay_reales else "Modo demostración (estaciones ficticias).")
    if "--abrir" in sys.argv:
        # Con estaciones reales en esta PC, el navegador entra ya con la clave (la app la guarda y la borra de la barra).
        destino = f"{url}/app/?token={os.environ['AGRO_TOKEN']}" if hay_reales else url
        threading.Timer(1.5, webbrowser.open, [destino]).start()
    app.run(host="0.0.0.0", port=puerto, threaded=True)
