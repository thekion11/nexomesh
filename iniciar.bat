@echo off
rem NexoMesh: doble clic para arrancar el agente. Admite argumentos: iniciar.bat diag | tv | status
chcp 65001 >nul
cd /d "%~dp0agent-py"
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY (
  echo.
  echo  No se encontro Python. Instala Python 3.12 desde https://www.python.org/downloads/
  echo  y marca la casilla "Add python.exe to PATH" durante la instalacion.
  pause & exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo  Preparando NexoMesh por primera vez ^(1-2 minutos^)...
  %PY% -m venv .venv || goto :err
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q --upgrade pip
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt pycaw || goto :err
)
".venv\Scripts\python.exe" -m nexo_agent %*
echo.
pause
exit /b 0
:err
echo.
echo  Fallo la instalacion. Copia el texto de arriba y envialo.
pause & exit /b 1
