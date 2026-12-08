"""
Arma la versión en línea de ChecaYA para Vercel (demostración, sin PyTorch).

    python app/exportar_vercel.py                 # crea ../despliegue_vercel (fuera del repo)
    cd ../despliegue_vercel && vercel deploy --prod

Lleva solo la app web, el asistente, las órdenes y el ÚLTIMO pronóstico de demostración calculado con el modelo
(app/datos/pronostico_demo.json, estaciones ficticias). Nunca copia estaciones privadas, claves ni órdenes.
Para un pronóstico nuevo: correr la app local (python app/servidor.py), que lo recalcula, y volver a exportar.
"""
import json
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent
DESTINO = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else APP.parent.parent / "despliegue_vercel"
PY = ["servidor.py", "agente.py", "operaciones.py", "privado.py"]

pron = APP / "datos" / "pronostico_demo.json"
d = json.loads(pron.read_text(encoding="utf-8"))
if d.get("modo") != "demo" or any(e.get("lat") is not None for e in d["estaciones"]):
    sys.exit("El pronóstico no es de demostración: no se exporta.")

DESTINO.mkdir(parents=True, exist_ok=True)
for viejo in DESTINO.iterdir():                     # conserva .vercel (el enlace al proyecto)
    if viejo.name != ".vercel":
        shutil.rmtree(viejo) if viejo.is_dir() else viejo.unlink()
(DESTINO / "app" / "datos").mkdir(parents=True)
for f in PY:
    shutil.copy2(APP / f, DESTINO / "app" / f)
shutil.copytree(APP / "web", DESTINO / "app" / "web")
inicio = DESTINO / "app" / "web" / "index.html"        # marca para que la pantalla de carga no diga que está calculando
html = inicio.read_text(encoding="utf-8")
assert '<html lang="es">' in html
inicio.write_text(html.replace('<html lang="es">', '<html lang="es" data-instantanea>'), encoding="utf-8")
shutil.copy2(pron, DESTINO / "app" / "datos" / "pronostico_demo.json")
(DESTINO / "requirements.txt").write_text("flask>=3.0\nanthropic>=0.100\n", encoding="utf-8")
(DESTINO / "index.py").write_text('''"""Entrada de Vercel: ChecaYA en modo de demostración en línea."""
import os
import sys

os.environ["CHECAYA_INSTANTANEA"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app"))

from servidor import app  # noqa: E402,F401
''', encoding="utf-8")
(DESTINO / ".vercelignore").write_text("__pycache__\n*.pyc\n.venv\n", encoding="utf-8")
print(f"Listo: {DESTINO}  (pronóstico del {d['dia']}, calculado {d['generado']})")
