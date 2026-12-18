FATE/STAY NIGHT - ROMANIAN TRANSLATION PATCH   (unofficial fan project, AAMA Labs, independent developer)
=====================================================================================================
A Digital Humanities study: the prologue and the first three days of the Fate route of Fate/stay night
(TYPE-MOON, PC, 2005) translated from Japanese into Romanian with AI, plus a Romanian interface.

THIS FOLDER CONTAINS NO GAME MATERIAL. Fate/stay night is (c) TYPE-MOON; all rights to the game belong to
TYPE-MOON and the other rights holders. This is an unofficial fan project. You need your own, legitimately
bought copy of the game.

HOW IT WORKS
  The launcher carries "difference files" (patch.fsd, patch2.fsd, patch3.fsd): only what the translators
  added. When you press Install it reads YOUR game files, applies the differences on YOUR computer and
  writes patch.xp3 / patch2.xp3 / patch3.xp3 into your game folder. Every result is checked with a SHA-256
  checksum; if your game files are not the expected ones nothing is written. The original files are never
  changed. See docs\HOW_IT_WORKS.md.

USING IT
  1. Install the game and start it once.
  2. Download "FSN Romanian Patch.exe" from the latest Release of https://github.com/AAMA-Labs/FSN-Romanian-Patch/releases and run it.
     (Windows SmartScreen may warn about an unknown publisher: More info, then Run anyway. It is not signed.)
  3. Confirm the terms, choose what to install, press Install. For the translated prologue start a NEW game.
  The game needs Windows with "Language for non-Unicode programs" = Japanese. The launcher sets it (it asks for
  administrator permission and one restart) and puts the old setting back when you uninstall.

OPTIONAL: CLIPS, MUSIC, ARTWORK (only with your permission)
  Not in the program, not in this repository. After the terms the launcher asks once. "No": nothing is downloaded,
  nothing is requested from YouTube, the launcher has a plain look of its own and no music. "Yes": the CLIPS ARE NOT
  DOWNLOADED, they are official clips of ufotable / TYPE-MOON played through YouTube's own embedded player (needs
  internet; YouTube/Google receives your IP address when a clip plays); the music and the artwork (a few MB) are
  downloaded from the Release "media-v1" (resumable, size and SHA-256 verified). All of it is used ONLY as
  promotional material to promote the game and the anime series. You can change your mind any time in Settings (switch, download, delete). The files go to
  %LOCALAPPDATA%\FSN-RO-Patch\media (not next to the program). If you take the permission back ("no", or the switch
  turned off) they are deleted from your computer. A freshly downloaded copy of the program asks again.
  The rights to those files belong to their owners (TYPE-MOON, Aniplex, ufotable, Yuki Kajiura, ...).

UPDATES
  After you confirm the terms the launcher asks GitHub (api.github.com) which program is in the latest Release of this
  repository and compares its SHA-256 with the running one. Only if they differ, a small banner offers "Update" (or a
  cross for later). Update downloads the new program from this repository's Releases, checks size and SHA-256, replaces
  the running program and starts the new one (the old one is put back if the new one does not start). Nothing about you
  or the game is sent. Switch it off in Settings.

BUILDING THE PROGRAM
  source\launcher\build.bat   (Windows, Python 3.10 - 3.13; needs the three .fsd files in patch_files)
  Tests: python -m unittest discover tests   (inside source\launcher; tests that need a real game folder run
  only if the environment variable FSN_GAME_SRC points at one)

RIGHTS
  Code: MIT licence (LICENSE.txt). Translation text, redrawn labels, the launcher's logo and icon:
  (c) AAMA Labs, only to be used together with a legitimate copy of the game. See NOTICE.txt.
  A rights holder with a concern: please open an issue in the repository; it will be handled promptly.

PE SCURT, IN ROMANA
  Proiect neoficial de umanistica digitala (AAMA Labs, dezvoltator independent): traducerea prologului si a
  primelor trei zile din traseul Fate din Fate/stay night in romana, cu inteligenta artificiala, plus interfata.
  Aici nu exista nimic din joc: ai nevoie de propria copie. Launcherul construieste patch-ul pe calculatorul tau,
  din fisierele tale. Clipurile, muzica si grafica sunt optionale si se descarca doar cu permisiunea ta.
