"""make_deltas.py - makes the DIFFERENCE files (patch.fsd, patch2.fsd, patch3.fsd) of the public release.

Run it on the computer where the patches are made (it needs your own, original game and the finished patch*.xp3):

    python make_deltas.py                         (game folder and patch folder are looked for next to this project)
    python make_deltas.py "D:\\Games\\Fate／stay night" --patch "D:\\FSN Project\\Translation\\patch"

A difference file holds only what is NEW: translated script lines, redrawn pixels, files that the game does not have. It refers to
everything else ("lines 10-250 of the original") and means nothing without the game. The launcher applies it to the player's own
game and builds patch*.xp3 on THEIR computer, so no game material is published.

For every patch it
  1. makes the .fsd into patch_files\\,
  2. builds the archive back from it and checks that every file is exactly the one in your patch*.xp3,
  3. lists what is stored whole ("nou" = new): scripts you wrote, and pictures drawn from scratch. Look at that list: a picture
     that is only listed there because the original was not found would carry game art. Pictures bigger than 40 KB are marked.
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fsn_delta as D

PATCHES = ('patch.xp3', 'patch2.xp3', 'patch3.xp3')
BIG = 40000
# pictures that were looked at one by one and are drawn from scratch (text labels in a new font, with no game art in them): they may be stored whole
VERIFIED_SCRATCH = {'t_config.tlg', 't_exit.tlg', 't_extra.tlg', 't_load.tlg', 't_start.tlg',
                    'ex_back.tlg', 'ex_edlist.tlg', 'ex_gallery.tlg', 'ex_music.tlg', 'ex_prologue.tlg', 'ex_status.tlg'}


def find_game(start):
    """The game folder: a sibling of the project folder that holds Fate.exe (e.g. FSN Project\\Fate／stay night)."""
    seen = []
    for base in (start.parent, start.parent.parent):
        try:
            for d in sorted(base.iterdir()):
                if d.is_dir() and (d / 'Fate.exe').is_file() and (d / 'data.xp3').is_file():
                    seen.append(d)
        except OSError:
            pass
    return seen[0] if seen else None


def main(argv=None):
    ap = argparse.ArgumentParser(description='Makes patch*.fsd (difference files) from your game and the finished patch*.xp3')
    ap.add_argument('game', nargs='?', help='the original game folder (with Fate.exe and data.xp3)')
    ap.add_argument('--patch', help='the folder with patch.xp3, patch2.xp3, patch3.xp3 (default: ..\\..\\patch)')
    ap.add_argument('--out', help='where the .fsd files go (default: patch_files next to this file)')
    ap.add_argument('--only', nargs='*', help='only these (patch.xp3 ...)')
    ap.add_argument('--allow-raw', nargs='*', default=[], help='big pictures that really are drawn from scratch and may be stored whole')
    a = ap.parse_args(argv)
    project = HERE.parent.parent
    game = Path(a.game) if a.game else find_game(project)
    patch = Path(a.patch) if a.patch else project / 'patch'
    out = Path(a.out) if a.out else HERE / 'patch_files'
    if game is None or not (game / 'data.xp3').is_file():
        print(' [!] The game folder was not found. Give it as the first argument, e.g.  make_deltas.bat "D:\\Games\\Fate／stay night"')
        return 2
    print('Game   : %s' % game)
    print('Patches: %s' % patch)
    print('Output : %s' % out)
    out.mkdir(parents=True, exist_ok=True)
    problems, summary = [], []
    for name in (a.only or PATCHES):
        src = patch / name
        if not src.is_file():
            problems.append('%s is missing in %s' % (name, patch))
            continue
        print('\n== %s' % name)
        t = time.time()
        try:
            fsd, rep = D.make_delta(src, game, say=print)
            target = out / (Path(name).stem + '.fsd')
            tmp = target.with_name(target.name + '.part')
            tmp.write_bytes(fsd)
            tmp.replace(target)
            built, head = D.build_from_delta(fsd, game)
            chk = out / ('_check_' + name)
            chk.write_bytes(built)
            ref = D.Xp3(src)
            ok = D.archive_matches(chk, {n: __import__('hashlib').sha256(ref.read(n)).hexdigest() for n in ref.entries})
            chk.unlink()
        except D.DeltaError as e:
            problems.append('%s: %s' % (name, e))
            continue
        if not ok:
            problems.append('%s: the archive built from the difference file does NOT match your patch' % name)
        kinds = ', '.join('%s %d' % (k, v) for k, v in sorted(rep['kinds'].items()))
        print('   -> %s  %s  (patch %s, %s, %.0fs)  rebuild check: %s' % (target.name, human(len(fsd)), human(rep['patch_bytes']), kinds, time.time() - t, 'OK' if ok else 'FAILED'))
        whole = [(n, z) for n, k, z, l in rep['entries'] if k == 'raw']
        if whole:
            print('   stored whole (new files of yours):')
            for n, z in whole:
                flag = '   <-- look at this picture: no original was found for it' if n.lower().endswith('.tlg') and z > BIG else ''
                print('      %-40s %9d bytes%s' % (n, z, flag))
            summary += [(name, n, z) for n, z in whole if n.lower().endswith('.tlg') and z > BIG and n not in a.allow_raw and n not in VERIFIED_SCRATCH]
        if rep['japanese']:
            print('   Japanese characters in NEW lines (code names, expected): %s' % ', '.join('%s %d' % kv for kv in rep['japanese'].items()))
    print()
    if summary:
        print(' [!] %d big picture(s) are stored whole because the game has no picture of that name (or of that size):' % len(summary))
        for pn, n, z in summary:
            print('       %s / %s' % (pn, n))
        print('     Normally the original is in an archive that was not found (bgimage.xp3 for the chant pictures): check the game folder.')
        print('     A picture drawn from scratch may be allowed with  --allow-raw NAME ; one made from game art must NOT be published.')
        problems.append('big pictures stored whole: the difference files must not be published like this')
    for p in problems:
        print(' [!] ' + p)
    if not problems:
        print('Done. Now: build.bat (public build), then make_public_release.bat.')
    return 1 if problems else 0


def human(n):
    return '%.1f MB' % (n / 1048576) if n >= 1048576 else '%d KB' % max(1, round(n / 1024))


if __name__ == '__main__':
    sys.exit(main())
