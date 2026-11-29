@echo off
REM Ejecuta la aplicacion desde el codigo fuente (usa el entorno de build.bat si existe)
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe run.py
) else (
    python run.py
)
