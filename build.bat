@echo off
REM ---------------------------------------------------------------
REM  Construye dist\BusSleuth\BusSleuth.exe en Windows (requiere Python 3.10+)
REM ---------------------------------------------------------------
setlocal
cd /d "%~dp0"
echo.
echo === BusSleuth: construccion del ejecutable ===
echo Carpeta: %CD%
echo.

REM --- 1. Buscar Python ---------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [ERROR] No se encuentra Python en este equipo.
    echo.
    echo  1. Descargalo de https://www.python.org/downloads/  ^(3.12 recomendado^)
    echo  2. En el instalador MARCA la casilla "Add python.exe to PATH"
    echo  3. Cierra esta ventana y vuelve a ejecutar build.bat
    goto :fail
)
echo [1/5] Python encontrado:
%PY% --version

REM --- 2. Entorno virtual ---------------------------------------------
if not exist ".venv\Scripts\python.exe" (
    echo [2/5] Creando entorno virtual .venv ...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] No se pudo crear el entorno virtual.
        goto :fail
    )
) else (
    echo [2/5] Entorno virtual .venv ya existe
)
set "VPY=.venv\Scripts\python.exe"

REM --- 3. Dependencias -------------------------------------------------
echo [3/5] Instalando dependencias ^(la primera vez tarda unos minutos^)...
"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install -r requirements-dev.txt
if errorlevel 1 (
    echo [ERROR] Fallo al instalar dependencias. Revisa la conexion a Internet.
    goto :fail
)

REM --- 4. Pruebas (no bloquean la construccion) ------------------------
echo [4/5] Ejecutando pruebas...
"%VPY%" -m pytest -q tests
if errorlevel 1 (
    echo [AVISO] Alguna prueba ha fallado. Se continua con la construccion;
    echo         copia el texto de arriba si quieres que lo revisemos.
)

REM --- 5. Empaquetado ---------------------------------------------------
echo [5/5] Empaquetando con PyInstaller ^(1-3 minutos^)...
"%VPY%" -m PyInstaller BusSleuth.spec --noconfirm --clean
if errorlevel 1 (
    echo [ERROR] PyInstaller ha fallado.
    goto :fail
)

REM --- Instalador opcional (si Inno Setup 6 esta instalado) -------------
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
    for /f %%v in ('"%VPY%" -c "import modbusdiag; print(modbusdiag.__version__)"') do set "APPVER=%%v"
    echo Creando instalador con Inno Setup...
    "%ISCC%" /Q "/DAppVersion=%APPVER%" installer\BusSleuth.iss
) else (
    echo [INFO] Inno Setup 6 no esta instalado: se omite el instalador ^(el .exe funciona igual^).
)

echo.
echo ============================================================
echo  LISTO:  %CD%\dist\BusSleuth\BusSleuth.exe
echo ============================================================
start "" explorer "%CD%\dist"
pause
exit /b 0

:fail
echo.
echo La construccion NO se ha completado. Lee el mensaje de arriba.
pause
exit /b 1
