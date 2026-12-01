@echo off
cd /d "%~dp0python"
where python >nul 2>nul || (echo Python nao encontrado. Instale com: winget install Python.Python.3.12 & pause & exit /b 1)
python record.py --god
pause
