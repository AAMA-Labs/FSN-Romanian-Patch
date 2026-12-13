@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title FSN Romanian Patch - preview
rem  Starts the launcher straight from the source (no .exe), to try the design, the music and the buttons.
rem  Uses pywebview if build.bat already made .build_venv (or if it is installed), otherwise opens the same page
rem  in an Edge/Chrome app window.  Add  --browser  to force the second way.
set "PATCHDIR=%~dp0..\..\patch"
if exist "%PATCHDIR%\patch.xp3" copy /y "%PATCHDIR%\patch.xp3" "patch_files\patch.xp3" >nul
if exist "%PATCHDIR%\patch2.xp3" copy /y "%PATCHDIR%\patch2.xp3" "patch_files\patch2.xp3" >nul
if exist "%PATCHDIR%\patch3.xp3" copy /y "%PATCHDIR%\patch3.xp3" "patch_files\patch3.xp3" >nul
set "PY="
for %%V in (3.13 3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
  )
)
if not defined PY set "PY=python"
if exist ".build_venv\Scripts\python.exe" set "PY=.build_venv\Scripts\python.exe"
%PY% installer.py %*
if errorlevel 1 (
  echo.
  echo  The launcher stopped with an error. Read the lines above.
  pause
)
endlocal
