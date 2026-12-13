"""pack_extras.py - packs the launcher's artwork and music into launcher_extras.xp3, the file players download if they allow it.

The artwork (Fate logo, crest, background ...) and the title music belong to other people (TYPE-MOON, Yuki Kajiura). They are NOT part
of the program and NOT in the code repository: the exe is built without them, and the launcher fetches this archive like the promotional
clips, only when the person has allowed it. Without it the launcher uses a plain look of its own and plays no music.

    python pack_extras.py [assets_folder] [output_folder]
        assets_folder  default: assets next to this file   (img/*.png|jpg|webp, bgm.ogg|mp3|m4a, bgm.json)
        output_folder  default: two folders above this file (next to INSTALL.bat, where intro*.xp3 are)

An archive that already holds exactly these files is left untouched (so its SHA-256 in manifest.json stays valid).
"""
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fsn_delta as D

NAME = 'launcher_extras.xp3'
ART = {'.png', '.jpg', '.jpeg', '.webp'}


def collect(assets):
    """[(entry name, bytes)] of everything that belongs in the archive, in a fixed order."""
    assets = Path(assets)
    files = []
    img = assets / 'img'
    if img.is_dir():
        for p in sorted(img.rglob('*')):
            if p.is_file() and p.suffix.lower() in ART:
                files.append(('img/' + p.relative_to(img).as_posix(), p.read_bytes()))
    for n in ('bgm.ogg', 'bgm.m4a', 'bgm.mp3', 'bgm.json'):
        p = assets / n
        if p.is_file():
            files.append((n, p.read_bytes()))
    return files


def same(path, files):
    try:
        x = D.Xp3(path)
        return list(x.entries) == [n for n, _ in files] and all(hashlib.sha256(x.read(n)).digest() == hashlib.sha256(b).digest() for n, b in files)
    except (OSError, D.DeltaError):
        return False


def pack(assets, out, say=print):
    """Returns the path of the archive, or None when there is nothing to pack."""
    files = collect(assets)
    if not any(n.startswith('img/') for n, _ in files):
        say('No artwork in %s (assets\\img is empty or missing): nothing to pack.' % assets)
        return None
    target = Path(out) / NAME
    if target.is_file() and same(target, files):
        say('%s is up to date (%d files).' % (NAME, len(files)))
        return target
    Path(out).mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(NAME + '.part')
    tmp.write_bytes(D.build_xp3([(n, b, 0) for n, b in files]))
    if not same(tmp, files):
        tmp.unlink()
        raise SystemExit('The archive could not be written correctly.')
    tmp.replace(target)
    say('%s written: %d files, %d bytes.' % (NAME, len(files), target.stat().st_size))
    return target


if __name__ == '__main__':
    a = sys.argv[1] if len(sys.argv) > 1 else str(HERE / 'assets')
    o = sys.argv[2] if len(sys.argv) > 2 else str(HERE.parent.parent)
    pack(a, o)
