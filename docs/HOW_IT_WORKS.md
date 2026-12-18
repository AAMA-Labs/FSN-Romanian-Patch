# How the public release works

A normal Fate/stay night patch is an archive (`patch.xp3`) that contains whole game scripts and pictures with the new text put in. Publishing it would publish the game's own material. This project publishes **differences** instead.

## Difference files (`.fsd`)
`fsn_delta.py` makes and applies them. A file has the layout `FSD1 | header length | header (JSON) | data`. Each entry of the patch archive is stored in one of four ways:

| Kind | What is stored | Used for |
|---|---|---|
| `text` | line operations against the original script: *copy lines a–b* or *insert these new lines* (the original is Shift-JIS, the patch UTF-16) | the translated scripts |
| `tlg` | for a TLG5 picture: the per-pixel difference `(new − original) mod 256` of the filtered rows, plus the changed alpha plane | redrawn menu pictures |
| `bin` | the part between the common start and end of two binary files | rare |
| `raw` | the whole file | only what the game does not have at all: scripts and labels written for this project |

Every entry carries a reference to its original (`archive`, `entry`, SHA-256 of the original) and the SHA-256 of the finished entry. A difference file alone does not contain a single game line or pixel that the translation did not change.

## On the player's computer
1. The launcher looks for the original entries in the player's game archives and checks their SHA-256. A different version of the game is refused with a message.
2. It applies every entry, checks the SHA-256 of the result, writes the XP3 archive as `*.part` and renames it. The archive is built in a fixed way (no timestamps, zlib level 9), so the same input always gives the same bytes.
3. An installed archive counts as current when its entries have the expected checksums.

## Making and checking a release (author)
`make_deltas.py` makes the `.fsd` files from the author's game and finished patches, rebuilds each archive from its `.fsd` and compares it with the patch (it must be identical), and lists everything stored whole. `make_public_release.py` copies an allow-list of files into a clean folder and audits it: banned file types, Japanese text, the contents of the `.fsd` files, the manifest and the program's table of contents.

## Optional material
The title music and the launcher's artwork are never part of the program. They sit in a separate archive (`launcher_extras.xp3`, a few MB) in a Release and are downloaded only after the user allows it. The promotional clips are not hosted at all: with the same permission the intro plays one of the official clips listed in `patch_files/manifest.json` (`youtube`) through YouTube's embedded IFrame player (`youtube-nocookie.com`); nothing is downloaded or kept, and YouTube receives the user's IP address when a clip plays. Without the permission the launcher uses a plain look of its own, plays no music and never contacts YouTube. The downloaded files are kept in `%LOCALAPPDATA%\FSN-RO-Patch\media`, and taking the permission back deletes them.

The launcher can also look for a newer program: it asks GitHub's API for the latest Release of this repository and compares the SHA-256 of the program in it with the one that is running (a version number would not do: a patch release does not change the number inside the launcher). Only when they differ is a small banner shown; *Update* downloads the new program from the Release, verifies it, swaps the file and starts it, and puts the old one back if the new one does not stay up. It can be switched off in Settings.

## What the audit cannot do
It checks what is in the folder, not what the law says. The Romanian text is a translation of copyrighted material; distributing it as differences for owners of the game is the usual practice of fan translations, but it is not a guarantee against a rights holder's objection.
