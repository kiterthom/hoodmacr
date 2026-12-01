@echo off
rem DNS821 starten (Doppelklick). Ab 0.10 geht die Bedienung im Browser auf (wie makro3).
rem Dieses Fenster offen lassen, solange man auswertet.
rem Alte Bedienung im schwarzen Fenster: "DNS821.bat konsole" oder Ordner/CSV-Dateien auf diese Datei ziehen.
rem Bei jedem Problem bleibt dieses Fenster offen und zeigt, was fehlt.
setlocal
title DNS821
cd /d "%~dp0"
if not exist "dns821.py" goto nozip

set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto havepy
python --version >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto havepy
goto nopy

:havepy
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)"
if errorlevel 1 goto oldpy
rem openpyxl liegt im Ordner vendor bei, keine Installation noetig
if not exist "vendor\openpyxl" goto nopip

:run
%PY% dns821.py %*
if errorlevel 1 pause
goto ende

:nozip
echo FEHLER: dns821.py fehlt neben dieser Datei.
echo Meist wurde DNS821.bat direkt im ZIP doppelgeklickt. Bitte das ZIP zuerst entpacken.
goto fehler

:nopy
echo FEHLER: Python 3 wurde nicht gefunden (python.org, Haken "Add python.exe to PATH").
goto fehler

:oldpy
echo FEHLER: Python ist zu alt, gebraucht wird 3.7 oder neuer.
goto fehler

:nopip
echo FEHLER: Ordner vendor fehlt neben DNS821.bat. Bitte das ZIP vollstaendig entpacken.
goto fehler

:fehler
echo.
pause
exit /b 1

:ende
endlocal
