@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Build the public release folder
rem ===========================================================================
rem  make_public_release.bat [--repo owner/name]
rem  Builds  FSN Project\Public Release  (repository + release_files) from the allow-list and checks it: banned file types,
rem  Japanese game text, the difference files, the manifest and the program. Read AUDIT_REPORT.txt in that folder afterwards.
rem  The repository name is asked for once (a NEW public GitHub repository) and remembered.
rem  Order of the tools:  make_deltas.bat  ->  media_release.bat --repo owner/name  ->  build.bat  ->  make_public_release.bat
rem  Check an existing folder without changing anything:  make_public_release.bat --check "D:\folder"
rem ===========================================================================
set "PY="
if exist ".build_venv\Scripts\python.exe" set "PY=.build_venv\Scripts\python.exe"
if not defined PY py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto :nopython
echo.
%PY% make_public_release.py %*
goto :end

:nopython
echo  [!] Python was not found. Install Python 3 from python.org (tick "Add python.exe to PATH"), then run this file again.

:end
echo.
pause
endlocal
