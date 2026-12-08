"""
Lo privado vive FUERA del repositorio (carpeta ../estaciones_privado): las estaciones reales del fundo y las
claves locales (.env). Si no existe, la app funciona con las estaciones de demostración (ficticias).

    AGRO_ESTACIONES  ruta del JSON de estaciones reales
    AGRO_TOKEN       clave para que el servidor entregue el modo privado
"""
import json
import os
from pathlib import Path

APP = Path(__file__).resolve().parent
RAIZ = APP.parent
DEMO = APP / "estaciones_demo.json"


def carpeta_privada():
    if os.environ.get("CHECAYA_INSTANTANEA") == "1":        # versión en línea: nunca lee datos privados
        return APP / "sin_datos_privados"
    for base in (RAIZ.parent, RAIZ.parent.parent):
        if (base / "estaciones_privado").is_dir():
            return base / "estaciones_privado"
    return RAIZ.parent / "estaciones_privado"


def cargar_env():
    """Lee <carpeta privada>/.env sin pisar las variables que ya estén definidas."""
    f = carpeta_privada() / ".env"
    if not f.is_file():
        return
    for linea in f.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            clave, valor = linea.split("=", 1)
            os.environ.setdefault(clave.strip(), valor.strip().strip('"'))


def estaciones_privadas():
    """Estaciones reales, o None si no hay archivo privado."""
    f = Path(os.environ.get("AGRO_ESTACIONES") or carpeta_privada() / "estaciones_privadas.json")
    if not f.is_file():
        return None
    return [{"id": e["id"], "nombre": e["nombre"], "celda": [e["fila"], e["col"]], "lat": e["lat"], "lon": e["lon"],
             "altitud": e.get("alt_m"), "maps": e.get("maps", ""), "excel": e.get("excel", "bd")}
            for e in json.loads(f.read_text(encoding="utf-8"))["estaciones"]]


def estaciones_demo():
    return json.loads(DEMO.read_text(encoding="utf-8"))["estaciones"]


cargar_env()
