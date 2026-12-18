@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Prepare the launcher artwork and music for a GitHub Release
rem ===========================================================================
rem  media_release.bat
rem  Makes launcher_extras.xp3 (artwork + music), checks it, writes its size and SHA-256
rem  into patch_files\manifest.json and tells you what to upload to GitHub (a Release, not git).
rem  The promotional clips are not released as files any more: the launcher plays them from YouTube
rem  (the "youtube" list in manifest.json). Run this only when the artwork or the music change,
rem  and BEFORE you build the exe again.
rem  Another folder or repository:  media_release.bat "D:\somewhere" --repo owner/name --tag media-v2
rem ===========================================================================
set "PY="
if exist ".build_venv\Scripts\python.exe" set "PY=.build_venv\Scripts\python.exe"
if not defined PY py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto :nopython
echo.
%PY% media_release.py %*
goto :end

:nopython
echo  [!] Python was not found. Install Python 3 from python.org (tick "Add python.exe to PATH"), then run this file again.

:end
echo.
pause
endlocal
