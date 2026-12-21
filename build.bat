@echo off
REM EncreSync : tests, construction, verification, puis installation (optionnelle).
REM Prerequis : Python 3.14+ (https://www.python.org/downloads/ , cocher "Add to PATH").
REM Pour simplement UTILISER EncreSync : EncreSync-Setup.exe (Releases GitHub), Python inclus.
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto :python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 14) else 1)"
if errorlevel 1 goto :python
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto :err
)
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip >nul
pip install -r requirements.txt pyinstaller -c requirements-build.txt
if errorlevel 1 goto :err

echo.
echo === 1/4 Tests (fausse tablette, matieres, mises a jour) ===
set QT_QPA_PLATFORM=offscreen
set PYTHONIOENCODING=utf-8
python tests\test_sync.py
if errorlevel 1 goto :err
python tests\test_matieres.py
if errorlevel 1 goto :err
python tests\test_updater.py
if errorlevel 1 goto :err
python tests\test_tags.py
if errorlevel 1 goto :err
set QT_QPA_PLATFORM=

echo.
echo === 2/4 Construction ===
if exist "dist\EncreSync" rmdir /s /q "dist\EncreSync"
if exist "dist\EncreSync.exe" del /f /q "dist\EncreSync.exe"
REM Format "dossier" (onedir) : pas d'auto-extraction, beaucoup moins bloque par les antivirus, demarrage plus rapide.
pyinstaller --noconfirm --clean --onedir --windowed --name EncreSync --icon assets\icon.ico --collect-submodules rmscene run.py
if errorlevel 1 goto :err

echo.
echo === 3/4 Verification de l'exe ===
set "EXE=%~dp0dist\EncreSync\EncreSync.exe"
if not exist "%EXE%" goto :antivirus
for %%A in ("%EXE%") do if %%~zA LSS 100000 goto :antivirus
start "" /wait "%EXE%" --selftest
if errorlevel 1 goto :selftest
echo Exe verifie : %EXE%

echo.
echo === 4/4 Installation ===
choice /C ON /M "Installer cette version dans %LOCALAPPDATA%\Programs\EncreSync (menu Demarrer + Bureau)"
if errorlevel 2 goto :done
REM L'exe s'installe lui-meme : copie atomique, ancienne version gardee, entree "Applications installees".
REM S'il est ouvert, EncreSync est ferme proprement (apres la fin d'une synchro en cours).
set "RES=%TEMP%\encresync-install.json"
start "" /wait "%EXE%" --install --desktop --no-launch --result-file "%RES%"
if errorlevel 1 (
  echo Installation impossible :
  type "%RES%"
  goto :err
)
echo Installe dans %LOCALAPPDATA%\Programs\EncreSync (raccourcis : menu Demarrer + Bureau).
echo Desinstallation : Parametres Windows ^> Applications ^> EncreSync.
goto :done

:python
echo.
echo Python 3.14 ou plus recent est necessaire pour compiler EncreSync (teste avec 3.15).
echo Installe la derniere version depuis https://www.python.org/downloads/ en cochant "Add to PATH",
echo puis relance build.bat. Pour simplement UTILISER EncreSync : EncreSync-Setup.exe (Python inclus).
start "" https://www.python.org/downloads/
goto :err

:antivirus
echo.
echo L'exe est absent ou tronque : il a tres probablement ete bloque par l'antivirus.
echo Ouvre Securite Windows ^> Protection contre les virus et menaces ^> Historique de protection.
echo Si EncreSync y figure, choisis "Autoriser sur l'appareil", puis relance build.bat.
echo Autre option : EncreSync-Setup.exe, compile sur GitHub (voir README).
goto :err

:selftest
echo.
echo L'exe a ete construit mais son auto-test echoue.
echo Envoie le fichier %APPDATA%\EncreSync\encresync.log pour diagnostic.
goto :err

:done
echo.
echo Termine.
pause
exit /b 0

:err
echo.
echo ECHEC. Copie tout le texte ci-dessus pour diagnostic.
pause
exit /b 1
