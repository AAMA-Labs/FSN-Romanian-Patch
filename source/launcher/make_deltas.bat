@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Make the difference files (patch*.fsd) of the public release
rem ===========================================================================
rem  make_deltas.bat [game folder]
rem  Reads YOUR original game and the finished patch.xp3 / patch2.xp3 / patch3.xp3 (folder patch) and writes patch.fsd, patch2.fsd, patch3.fsd
rem  into patch_files. Those files hold only what is new, nothing of the game, and are what the public release carries.
rem  Run it after every change of the patches, then build.bat, then make_public_release.bat.
rem ===========================================================================
set "PY="
if exist ".build_venv\Scripts\python.exe" set "PY=.build_venv\Scripts\python.exe"
if not defined PY py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto :nopython
echo.
%PY% make_deltas.py %*
goto :end

:nopython
echo  [!] Python was not found. Install Python 3 from python.org (tick "Add python.exe to PATH"), then run this file again.

:end
echo.
pause
endlocal
