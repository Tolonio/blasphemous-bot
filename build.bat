@echo off
REM Compila o plugin BlasBot e copia a DLL para Blasphemous 2\Modding\plugins
REM Feche o jogo antes (a DLL fica travada enquanto ele roda).
cd /d "%~dp0plugin"
dotnet build -c Release
if errorlevel 1 (
  echo.
  echo *** ERRO NA COMPILACAO - copie a mensagem acima e mande para o Claude ***
  pause
  exit /b 1
)
echo.
echo Pronto! Abra o jogo pela Steam.
pause
