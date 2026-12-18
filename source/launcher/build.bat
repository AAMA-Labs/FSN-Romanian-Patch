@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Build - FSN Romanian Patch.exe
rem ===========================================================================
rem  build.bat [private] [debug]
rem
rem  PUBLIC build (the default) - the one that may be given to other people:
rem    "FSN Romanian Patch.exe" carries the launcher window, the patch notes and the patch as DIFFERENCE files (patch_files\*.fsd,
rem    made by make_deltas.bat from your own game). It carries NO game material, NO ready-made patch archive and NONE of the
rem    copyrighted artwork or music: those are downloaded by the launcher, only if the person allows it (launcher_extras.xp3).
rem
rem  PRIVATE build (build.bat private) - for your own computers only, never publish it:
rem    "FSN Romanian Patch (PRIVATE).exe" carries the finished patch*.xp3 and the artwork and the music (works offline, without any download).
rem
rem    1. finds a Python that pywebview supports (3.10 - 3.13)
rem    2. makes a private environment in .build_venv and installs pywebview + pyinstaller into it
rem    3. collects what goes inside (public: the .fsd files; private: the patch*.xp3), writes patch\CHANGELOG.txt
rem    4. packs the intro videos (assets\intro) into intro.xp3 next to INSTALL.bat (they are never inside the exe)
rem    5. packs everything else into a single .exe and puts it next to INSTALL.bat
rem  With the word  debug  the program keeps a console window that prints errors (for testing).
rem  Needs an internet connection the first time (to download pywebview and pyinstaller).
rem ===========================================================================
set "OUT=FSN Romanian Patch"
set "MODE=--noconsole"
set "PRIV="
set "TAG=public"
for %%A in (%*) do (
  if /i "%%~A"=="debug" set "MODE=--console"
  if /i "%%~A"=="private" set "PRIV=1"
)
if defined PRIV set "OUT=FSN Romanian Patch (PRIVATE)"
if defined PRIV set "TAG=private"
set "PATCHDIR=%~dp0..\..\patch"

echo.
echo  Building "%OUT%.exe" (%TAG% build) ...
echo.

rem ---- 1. which Python? ----
set "PY="
for %%V in (3.13 3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys" >nul 2>nul && set "PY=python"
  if defined PY echo  [!] No Python 3.10 - 3.13 found with the py launcher. Trying the default python, which may be too new for pywebview.
)
if not defined PY goto :nopython
echo  Python: %PY%
%PY% --version

rem ---- what must exist ----
if defined PRIV goto :chkprivate
if not exist "patch_files\patch.fsd" goto :nodelta
if not exist "patch_files\patch2.fsd" goto :nodelta
if not exist "patch_files\patch3.fsd" goto :nodelta
goto :chkdone
:chkprivate
if not exist "%PATCHDIR%\patch.xp3" goto :nopatch
if not exist "%PATCHDIR%\patch2.xp3" goto :nopatch
if not exist "%PATCHDIR%\patch3.xp3" goto :nopatch
:chkdone

rem ---- 2. private environment ----
if not exist ".build_venv\Scripts\python.exe" (
  echo  Creating the build environment ...
  %PY% -m venv .build_venv
  if errorlevel 1 goto :fail
)
set "VPY=.build_venv\Scripts\python.exe"
"%VPY%" -m pip install --quiet --upgrade pip
echo  Installing pywebview ...
"%VPY%" -m pip install --quiet pywebview
if errorlevel 1 echo  [!] pywebview could not be installed. The program will still work: it opens in an Edge/Chrome app window instead.
echo  Installing pyinstaller ...
"%VPY%" -m pip install --quiet pyinstaller
if errorlevel 1 goto :fail
echo  Installing certifi (the list of trusted certificates the program carries for its optional downloads) ...
"%VPY%" -m pip install --quiet --upgrade certifi
if errorlevel 1 goto :fail

rem ---- 3. what goes inside (a folder of its own for each kind of build, so nothing of the other one is left over) ----
"%VPY%" make_changelog.py "%PATCHDIR%"
set "PF=.build_patch_files_%TAG%"
set "AS=.build_assets_%TAG%"
if defined PRIV (
  robocopy "patch_files" "%PF%" /MIR /XF *.fsd /NFL /NDL /NJH /NJS /NP >nul
  if errorlevel 8 goto :fail
  copy /y "%PATCHDIR%\patch.xp3" "%PF%\patch.xp3" >nul
  copy /y "%PATCHDIR%\patch2.xp3" "%PF%\patch2.xp3" >nul
  copy /y "%PATCHDIR%\patch3.xp3" "%PF%\patch3.xp3" >nul
) else (
  robocopy "patch_files" "%PF%" /MIR /XF *.xp3 /NFL /NDL /NJH /NJS /NP >nul
  if errorlevel 8 goto :fail
)

rem ---- the intro videos: packed into intro.xp3 (and intro2.xp3 ... when it is more than 1900 MB) next to the exe ----
rem      NOT into the exe: the exe unpacks everything it carries at every start, so videos in it would make it slow.
rem      The launcher plays them straight out of the archive. Give players the exe together with the intro*.xp3 files.
echo  Intro videos (assets\intro) ...
"%VPY%" pack_intro.py "assets\intro" "%~dp0..\.."
if errorlevel 1 goto :fail

rem ---- what the exe carries from assets ----
rem      public : the fonts and the launcher's own logo only. NOT the Fate artwork (assets\img), NOT the music (bgm.*), NOT the Fate icon.
rem      private: everything except the intro videos.
if defined PRIV (
  robocopy "assets" "%AS%" /MIR /XD intro /NFL /NDL /NJH /NJS /NP >nul
) else (
  robocopy "assets" "%AS%" /MIR /XD intro img /XF bgm.* *.ogg icon_fate.ico /NFL /NDL /NJH /NJS /NP >nul
)
if errorlevel 8 goto :fail

rem ---- 4. pack ----
echo  Packing (a minute or two) ...
"%VPY%" -m PyInstaller --noconfirm --clean --onefile %MODE% --name "%OUT%" --icon "assets\icon.ico" ^
  --hidden-import certifi --collect-data certifi --add-data "ui;ui" --add-data "%AS%;assets" --add-data "%PF%;patch_files" installer.py
if errorlevel 1 goto :fail
if not exist "dist\%OUT%.exe" goto :fail
copy /y "dist\%OUT%.exe" "%~dp0..\..\%OUT%.exe" >nul
echo.
echo  Done: "%OUT%.exe" is now next to INSTALL.bat.
if defined PRIV echo  This is the PRIVATE build: it contains copyrighted artwork, music and the finished patch. Keep it on your own computers.
if not defined PRIV echo  This is the PUBLIC build: no game material, no artwork, no music inside. Run make_public_release.bat to put it in the release folder.
if exist "%~dp0..\..\intro.xp3" echo  intro.xp3 (and intro2.xp3 ...) next to it are for your own computers only: the public clips are played from YouTube (list in patch_files\manifest.json).
echo  (If Windows SmartScreen warns about an unknown publisher: More info, then Run anyway. The program is not signed.)
goto :end

:nopython
echo  [!] Python was not found. Install Python 3.12 from python.org (tick "Add python.exe to PATH"), then run this file again.
goto :end

:nodelta
echo  [!] patch_files\patch.fsd, patch2.fsd or patch3.fsd is missing. Run make_deltas.bat first (it makes them from your game and the finished patches).
echo      For a build that carries the finished patch files instead (your own computers only):  build.bat private
goto :end

:nopatch
echo  [!] %PATCHDIR%\patch.xp3, patch2.xp3 or patch3.xp3 is missing. Build the patches first: source\bat\build_patch.bat, source\bat\ui_patch.bat and source\bat\build_patch3.bat.
goto :end

:fail
echo.
echo  [!] The build failed. Read the lines above and send them to Claude.

:end
echo.
pause
endlocal
