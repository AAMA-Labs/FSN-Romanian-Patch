@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Get the intro videos back out of intro.xp3
rem ===========================================================================
rem  unpack_intro.bat
rem  Copies the videos out of intro.xp3 (and intro2.xp3 ...) next to the exe into assets\intro,
rem  byte for byte. Never overwrites a file that is already there. Use it when you deleted the
rem  original videos to save space and want to change the set of intro videos later.
rem ===========================================================================
set "PY="
if exist ".build_venv\Scripts\python.exe" set "PY=.build_venv\Scripts\python.exe"
if not defined PY py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto :nopython
echo.
%PY% pack_intro.py --unpack "%~dp0..\.." "assets\intro"
goto :end

:nopython
echo  [!] Python was not found. Install Python 3 from python.org (tick "Add python.exe to PATH"), then run this file again.

:end
echo.
pause
endlocal
