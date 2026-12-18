# Fate/stay night – Romanian translation patch (unofficial fan project)

**By AAMA Labs, an independent developer.** A Digital Humanities study: the prologue and the first three days of the Fate route of *Fate/stay night* (TYPE-MOON, PC, 2005) translated from Japanese into **Romanian** with AI, plus a Romanian user interface. The question of the study is how good and how fast a translation can be when it is made by language models alone, inside a documented, repeatable pipeline.

> **This repository contains no game material.** *Fate/stay night* is © TYPE-MOON; all rights to the game, its story, pictures, music and characters belong to TYPE-MOON and the other rights holders. This is an unofficial fan project, not affiliated with or endorsed by them. **You need your own, legitimately bought copy of the game** (the 2005 Windows release) to use it.

## How it works, in short
Nothing of the game is shipped. The launcher carries **difference files** (`patch*.fsd`) that hold only what the translators added: Romanian script lines, a few redrawn menu pictures, a few new files. They refer to everything else as "lines 10–250 of the original" and mean nothing without the game. When you press *Install*, the launcher reads **your own** game files, applies the differences on **your** computer and writes the patch archives next to your game. Every result is checked against a SHA-256 checksum; if your game files are not the expected ones, nothing is written. Your original files are never changed. Details: [`docs/HOW_IT_WORKS.md`](docs/HOW_IT_WORKS.md).

## Using it
1. Install the game from your disc and start it once.
2. Download **FSN Romanian Patch.exe** from the [latest release](https://github.com/AAMA-Labs/FSN-Romanian-Patch/releases/latest) and run it (Windows SmartScreen may warn about an unknown publisher: *More info → Run anyway*; the program is not signed).
3. Read and confirm the terms. Choose what to install and press *Install*. For the translated prologue start a **new game**.

The game needs Windows with the Japanese locale for non-Unicode programs; the launcher takes care of it (it asks for administrator permission and a restart once, and puts the old setting back when you uninstall).

## Optional: clips, music and artwork (only with your permission)
The launcher can show promotional clips (CVs / PVs), play the title music and show artwork from the game's world. **None of this is in the program or in this repository.** After the terms, the launcher asks once whether you allow it. If you say *no*, nothing is downloaded, nothing is requested from YouTube, and the launcher has a plain look of its own and no music. If you say *yes*: the **clips are not downloaded**: the launcher plays official clips from the YouTube channels of ufotable and TYPE-MOON through YouTube's own embedded player (privacy-enhanced mode, `youtube-nocookie.com`), so it needs internet and YouTube (Google) receives your IP address when a clip plays; the music and the artwork (a few MB) are downloaded from the Release `media-v1` of this repository (resumable; size and SHA-256 are verified) into the launcher's own folder in your user profile (`%LOCALAPPDATA%\FSN-RO-Patch\media`, not next to the program). Everything is used **only as promotional material to promote the game and the anime series**. The clips come from a list in `patch_files/manifest.json` (`youtube`): only official uploads. You can change your mind at any time in *Settings* (switch, download, delete). **If you take the permission back (answer *no* or switch it off), the downloaded files are deleted from your computer and no clip is played.** A freshly downloaded copy of the program asks the terms and the question again. The rights to these files belong to their owners (TYPE-MOON, Aniplex, ufotable, Yuki Kajiura, …).

## Updates
After you confirm the terms, the launcher asks GitHub (`api.github.com`) which program is in the latest Release of this repository and compares its SHA-256 with the program that is running. Only when they differ, a small banner offers *Update* (or a cross for later). *Update* downloads the new program from this repository's Releases, checks its size and SHA-256, replaces the running program and starts the new one; if the new one does not start, the old one is put back. The search sends nothing about you or the game, and you can switch it off in *Settings*.

## What is in this repository
| Folder | Content |
|---|---|
| `source/launcher/` | the launcher (Python + an HTML window), the difference engine `fsn_delta.py`, the tools to make and check the release, the tests |
| `source/launcher/patch_files/` | `manifest.json`, `changelog.json` and the three difference files `patch.fsd`, `patch2.fsd`, `patch3.fsd` |
| `docs/` | how the difference files work |

Build the program yourself with `source/launcher/build.bat` (Windows, Python 3.10–3.13). Run the tests with `python -m unittest discover tests` inside `source/launcher`; the tests that need a real game folder run only if you point `FSN_GAME_SRC` at one.

## Rights and contact
Code: MIT licence ([`LICENSE.txt`](LICENSE.txt)). Translation text, redrawn labels and the launcher's own logo and icon: © AAMA Labs, usable only together with a legitimate copy of the game. See [`NOTICE.txt`](NOTICE.txt). If you are a rights holder and have a concern about anything here, please open an issue in this repository; it will be answered and handled promptly.

---

### Pe scurt, în română
Proiect de umanistică digitală: traducerea prologului și a primelor trei zile din traseul Fate din *Fate/stay night* (TYPE-MOON, 2005) în română, făcută cu inteligență artificială, plus interfața jocului în română. **Aici nu există nimic din joc.** Ai nevoie de propria copie a jocului. Launcherul aplică niște fișiere de diferențe pe fișierele **tale** și construiește patch-ul pe calculatorul tău. Clipurile promoționale, muzica și grafica sunt opționale, se descarcă doar cu permisiunea ta și poți renunța oricând din *Setări*. Toate drepturile asupra jocului aparțin TYPE-MOON. Proiect neoficial, fan-made, de la AAMA Labs, dezvoltator independent.
