@echo off
REM Fonds d'ecran de veille aleatoires (xovi + randomSleepScreen.qmd) - tout par cable USB.
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Lance d'abord build.bat une fois : il prepare l'environnement Python.
  pause
  exit /b 1
)

:menu
echo.
echo  ============ Fonds d'ecran de veille (xovi + randomSleepScreen) ============
echo   1. Installer ma cle SSH            (une seule fois)
echo   2. Sauvegarde complete de la tablette (copie brute, lecture seule - avant d'installer)
echo   3. Installer xovi + randomSleepScreen (une seule fois)
echo   4. Envoyer mes dessins             (carnet "Fonds d'ecran" synchronise)
echo   5. Envoyer en remplacant les anciens + image de secours
echo   6. Relancer xovi                   (apres un redemarrage de la tablette)
echo   7. Desinstaller xovi
echo   0. Quitter
choice /C 12345670 /N /M "Choix : "
if errorlevel 8 exit /b 0
if errorlevel 7 ( "%PY%" tools\xovi_fonds.py desinstaller & goto menu )
if errorlevel 6 ( "%PY%" tools\xovi_fonds.py relancer & goto menu )
if errorlevel 5 ( "%PY%" tools\xovi_fonds.py fonds --remplacer --secours & goto menu )
if errorlevel 4 ( "%PY%" tools\xovi_fonds.py fonds & goto menu )
if errorlevel 3 ( "%PY%" tools\xovi_fonds.py installer & goto menu )
if errorlevel 2 ( "%PY%" tools\xovi_fonds.py sauvegarde & goto menu )
if errorlevel 1 ( "%PY%" tools\xovi_fonds.py cle & goto menu )
goto menu
