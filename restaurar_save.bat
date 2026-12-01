@echo off
REM Copia o save do backup-save para o jogo (use so se a Steam Cloud nao trouxer sua campanha).
REM Antes de sobrescrever, guarda o save atual em backup-save\antes_de_restaurar_*.
setlocal
set "DEST=%USERPROFILE%\AppData\LocalLow\The Game Kitchen\Blasphemous 2"
for /f "delims=" %%d in ('dir /b /ad /o-n "%~dp0backup-save\2*"') do (set "SRC=%~dp0backup-save\%%d" & goto :found)
echo Nenhum backup encontrado. & pause & exit /b 1
:found
echo Vai restaurar: %SRC%
echo Para:          %DEST%
echo (feche o jogo antes)
choice /m "Continuar"
if errorlevel 2 exit /b 0
if exist "%DEST%" (
  for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "TS=%%t"
  xcopy /e /i /y "%DEST%" "%~dp0backup-save\antes_de_restaurar_%TS%\" >nul
)
xcopy /e /i /y "%SRC%" "%DEST%\" >nul
echo Save restaurado.
pause
