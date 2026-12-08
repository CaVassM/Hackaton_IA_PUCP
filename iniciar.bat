@echo off
chcp 65001 >nul
title Agroclima Huaylas
cd /d "%~dp0"
echo.
echo  === Agroclima Huaylas ===
echo.

rem 1) Buscar Python 3.11 o superior (primero el lanzador "py", luego "python")
set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY py -3.13 -c "import sys" >nul 2>&1 && set "PY=py -3.13"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo  No encontre Python 3.11 o superior.
  echo  Instalalo desde https://www.python.org/downloads/ marcando "Add python.exe to PATH" y vuelve a abrir este archivo.
  pause
  exit /b 1
)

rem 2) Primera vez: crear el entorno e instalar todo (2 a 6 minutos, con internet)
if not exist ".venv\Scripts\python.exe" (
  echo  Primera vez: creando el entorno .venv ...
  %PY% -m venv .venv || (echo  No se pudo crear el entorno. & pause & exit /b 1)
)
if not exist ".venv\instalado.ok" (
  echo  Instalando librerias, espera unos minutos ...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
  ".venv\Scripts\python.exe" -m pip install -r requirements-app.txt || (echo  Fallo la instalacion. Revisa tu internet y vuelve a intentar. & pause & exit /b 1)
  echo ok> ".venv\instalado.ok"
)

rem 3) Mostrar la direccion para el celular (misma red Wi-Fi)
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
  for /f "tokens=* delims= " %%b in ("%%a") do set "IP=%%b"
)
echo.
echo  En esta PC:      http://localhost:8000
if defined IP echo  En el celular:   http://%IP%:8000   (misma red Wi-Fi)
echo  Para instalarla en el celular usa el tunel: cloudflared tunnel --url http://localhost:8000
echo  La primera carga tarda hasta un minuto (baja el GFS y corre el modelo).
echo  Para cerrar: Ctrl+C o cierra esta ventana.
echo.

rem 4) Arrancar el servidor (abre el navegador solo)
".venv\Scripts\python.exe" app\servidor.py --abrir
pause
