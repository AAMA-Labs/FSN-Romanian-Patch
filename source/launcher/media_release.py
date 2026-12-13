"""media_release.py - prepares the promotional clips (intro.xp3, intro2.xp3 ...) and the launcher's artwork + music (launcher_extras.xp3)
for a GitHub Release.

The clips, the artwork and the music are other people's material (TYPE-MOON, Aniplex, ufotable, Yuki Kajiura). They are NOT part of the program and NOT committed to the repository
(.gitignore keeps intro*.xp3 out of git, and a git push refuses files over 100 MB anyway). Players get them through the launcher:
they allow the clips once, and the launcher downloads the archives from a GitHub Release of this repository.

Run this once, and again whenever the archives change (for example after pack_intro.py / build.bat packed new ones):

    python media_release.py                     (looks for intro*.xp3 next to INSTALL.bat, two folders above this file)
    python media_release.py "D:\\somewhere"      (another folder)
    python media_release.py --repo owner/name --tag media-v2

What it does:
  1. finds intro.xp3, intro2.xp3 ... and checks that each one is a readable XP3 archive,
  2. computes the size and the SHA-256 of each,
  3. writes them into patch_files/manifest.json (section "media"), with the download address of the Release,
  4. prints the steps to do on GitHub.
The launcher refuses a download whose size or SHA-256 does not match, so run this BEFORE you build the exe (build.bat packs the manifest in).
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
NAME = re.compile(r'(intro\d{0,3}|launcher_extras)\.xp3')
GIB = 1 << 30


def human(n):
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return ('%d %s' % (n, unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024


def sha256(path, say=None):
    h = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with open(path, 'rb') as f:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            h.update(b)
            done += len(b)
            if say and total:
                say('\r   %s  %3d%%' % (path.name, done * 100 // total))
    if say:
        say('\r' + ' ' * 40 + '\r')
    return h.hexdigest()


def find_archives(folder):
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and NAME.fullmatch(p.name)),
                  key=lambda p: (p.name.startswith('launcher'), len(p.name), p.name))


def prepare(folder, manifest_path, repo=None, tag=None, say=print, progress=None, assets=None):
    """Hashes the archives of `folder` and updates the manifest. Returns {'files': [...], 'base_url': str, 'problems': [...]}."""
    import installer
    problems = []
    files = []
    try:
        import pack_extras
        pack_extras.pack(Path(assets) if assets else HERE / 'assets', folder, say=say)       # the artwork + music of assets/ (skipped when there is none, or it is up to date)
    except (ImportError, OSError) as e:
        say('   (launcher_extras.xp3 not made: %s)' % e)
    arch = find_archives(folder)
    if not arch:
        raise SystemExit('No intro.xp3 / intro2.xp3 / launcher_extras.xp3 found in %s' % folder)
    for p in arch:
        size = p.stat().st_size
        if size <= 0:
            problems.append('%s is empty' % p.name)
            continue
        if not installer.xp3_entries(str(p)):
            problems.append('%s is not a readable XP3 archive (pack it again with pack_intro.py)' % p.name)
            continue
        if size >= 2 * GIB:
            problems.append('%s is %s: a GitHub Release file may not be larger than 2 GiB (pack_intro.py splits at 1900 MB; pack again)' % (p.name, human(size)))
        say('   %s: %s' % (p.name, human(size)))
        files.append({'name': p.name, 'size': size, 'sha256': sha256(p, progress)})
    man = json.loads(manifest_path.read_text(encoding='utf-8'))
    media = man.get('media') or {}
    base = media.get('base_url') or ''
    if repo or tag or not base:
        m = re.match(r'https://github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/?$', base)
        if not repo and not m:
            raise SystemExit('The manifest has no download address yet: say which repository with  --repo owner/name')
        r = repo or m.group(1)
        t = tag or (m.group(2) if m else 'media-v1')
        base = 'https://github.com/%s/releases/download/%s/' % (r, t)
    media['base_url'] = base
    media['files'] = files
    man['media'] = media
    manifest_path.write_text(json.dumps(man, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return {'files': files, 'base_url': base, 'problems': problems}


def main(argv=None):
    ap = argparse.ArgumentParser(description='Fills in the clip archives (size, SHA-256, download address) in patch_files/manifest.json')
    ap.add_argument('folder', nargs='?', help='the folder with intro.xp3, intro2.xp3 ... (default: next to INSTALL.bat)')
    ap.add_argument('--repo', help='GitHub repository, owner/name')
    ap.add_argument('--tag', help='the Release tag the files are uploaded under (default: media-v1)')
    ap.add_argument('--manifest', help='manifest.json to update (default: patch_files/manifest.json next to this file)')
    ap.add_argument('--assets', help='the folder with img/ and bgm.* to pack into launcher_extras.xp3 (default: assets next to this file)')
    a = ap.parse_args(argv)
    folder = Path(a.folder) if a.folder else HERE.parent.parent
    manifest = Path(a.manifest) if a.manifest else HERE / 'patch_files' / 'manifest.json'
    print('Archives in %s:' % folder)
    r = prepare(folder, manifest, a.repo, a.tag, progress=lambda s: (sys.stdout.write(s), sys.stdout.flush()), assets=a.assets)
    for pr in r['problems']:
        print(' [!] ' + pr)
    print()
    print('manifest.json updated (%s).' % manifest)
    for f in r['files']:
        print('   %-12s %14d bytes   sha256 %s' % (f['name'], f['size'], f['sha256']))
    m = re.match(r'https://github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/', r['base_url'])
    repo, tag = (m.group(1), m.group(2)) if m else ('owner/name', 'media-v1')
    print()
    print('Now, on GitHub (once):')
    print('  1. open  https://github.com/%s/releases/new' % repo)
    print('  2. "Choose a tag": type  %s  and create it on publish; title e.g. "Promotional clips"' % tag)
    print('  3. drag these files into the "Attach binaries" box (they are NOT committed to the repository):')
    for f in r['files']:
        print('        %s   (%s)' % (f['name'], human(f['size'])))
    print('  4. Publish release. The repository has to be public for the launcher to download without signing in.')
    print('  5. Rebuild the exe (source\\launcher\\build.bat) so the new sizes and checksums are inside it, then commit and push the code.')
    print('Whoever hosts these files is responsible for the rights to them (TYPE-MOON / Aniplex / ufotable / Yuki Kajiura).')
    return 1 if r['problems'] else 0


if __name__ == '__main__':
    sys.exit(main())
