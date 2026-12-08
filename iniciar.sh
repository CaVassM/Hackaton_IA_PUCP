#!/bin/sh
# Agroclima Huaylas · Mac / Linux: sh iniciar.sh
cd "$(dirname "$0")"
PY=$(command -v python3.12 || command -v python3.11 || command -v python3)
[ -x .venv/bin/python ] || "$PY" -m venv .venv || exit 1
if [ ! -f .venv/instalado.ok ]; then
  echo "Instalando librerías (primera vez)…"
  .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -r requirements-app.txt && touch .venv/instalado.ok || exit 1
fi
echo "Abre http://localhost:8000 (la primera carga tarda hasta un minuto)"
(sleep 3; open http://localhost:8000 2>/dev/null || xdg-open http://localhost:8000 2>/dev/null) &
exec .venv/bin/python app/servidor.py
