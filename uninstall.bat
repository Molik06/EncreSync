@echo off
REM Desinstalle EncreSync. Tes notes synchronisees et tes reglages ne sont PAS supprimes.
REM (Equivalent : Parametres Windows > Applications > EncreSync > Desinstaller.)
setlocal
set "DEST=%LOCALAPPDATA%\Programs\EncreSync"
if exist "%DEST%\encresync-install.json" goto :moderne

REM Ancienne installation (avant la 1.3) : suppression manuelle.
tasklist /FI "IMAGENAME eq EncreSync.exe" | find /I "EncreSync.exe" >nul
if not errorlevel 1 (
  echo Quitte d'abord EncreSync (clic droit sur son icone ^> Quitter^).
  pause
  exit /b 1
)
if exist "%DEST%" rmdir /s /q "%DEST%"
powershell -NoProfile -Command "foreach($d in @([Environment]::GetFolderPath('Programs'),[Environment]::GetFolderPath('Desktop'))){ Remove-Item -ErrorAction SilentlyContinue (Join-Path $d 'EncreSync.lnk') }"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v EncreSync /f >nul 2>nul
echo EncreSync desinstalle. Tes notes (Documents\Tablette) et reglages (%APPDATA%\EncreSync) sont conserves.
pause
exit /b 0

:moderne
start "" /wait "%DEST%\EncreSync.exe" --uninstall
exit /b %errorlevel%
