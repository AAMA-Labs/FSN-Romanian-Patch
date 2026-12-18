"""make_public_release.py - builds the PUBLIC release folder and checks that it holds nothing that belongs to somebody else.

    python make_public_release.py --repo owner/name            (the first time; the name is remembered)
    python make_public_release.py                              (later runs)
    python make_public_release.py --check "D:\\some\\folder"     (only audits a folder that already exists, changes nothing)

It makes (next to the game folder and the Translation folder, inside "FSN Project"):

    Public Release\\
        repository\\        what goes to the NEW public GitHub repository: the launcher's source code, the difference files
                           (patch*.fsd), the texts, the fonts and the author's own logo and icon. NO game material.
        release_files\\     what is attached to a GitHub Release of that repository: the program ("FSN Romanian Patch.exe", the PUBLIC build)
        HOW_TO_PUBLISH.txt  the steps, with the real names filled in
        AUDIT_REPORT.txt    what the check found
        DO_NOT_PUBLISH.txt  only exists while the check has found a problem
        _removed\\          files that were in repository\\ but are no longer part of the release (moved here, never deleted)

The files come from an ALLOW-LIST (a file that is not named below is never copied), and then the result is audited:
  * banned kinds of files: game archives, pictures, scripts (.ks .tjs .tlg), sound, video, anything that is not the author's own logo/icon/fonts,
  * Japanese text in any file (the game's story is Japanese; a leak would show up here),
  * the three difference files: every entry is looked at (nothing stored whole that could carry game art, no Japanese story lines),
  * the manifest: the files it points to exist, and the download address is the address of the new public repository,
  * the program: its table of contents must not list a ready-made patch archive, the artwork or the music.
The audit does not make anything legal. It only makes sure the folder is what it is meant to be: the author's own code and text.
"""
import argparse
import hashlib
import json
import re
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fsn_delta as D
from make_deltas import VERIFIED_SCRATCH, BIG

EXE_NAME = 'FSN Romanian Patch.exe'
OWNER_DEFAULT = 'AAMA-Labs'
REPO_DEFAULT = 'FSN-Romanian-Patch'
TAG_MEDIA = 'media-v1'
JP = re.compile('[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]')
MAX_FILE = 5 << 20                      # nothing in the repository is bigger than this
MAX_EXE = 80 << 20

# ------------------------------------------------------------------------------------------------------------ the allow-list
LAUNCHER_FILES = [
    'installer.py', 'fsn_delta.py', 'make_deltas.py', 'make_deltas.bat', 'pack_extras.py', 'pack_intro.py',
    'media_release.py', 'media_release.bat', 'make_changelog.py', 'make_public_release.py', 'make_public_release.bat',
    'build.bat', 'run_dev.bat', 'unpack_intro.bat',
    'ui/index.html', 'ui/style.css', 'ui/app.js',
    'assets/icon.ico', 'assets/intro_logo.png', 'assets/intro/PUT_VIDEOS_HERE.txt',
    'patch_files/manifest.json', 'patch_files/changelog.json', 'patch_files/patch.fsd', 'patch_files/patch2.fsd', 'patch_files/patch3.fsd',
]
LAUNCHER_GLOBS = [('assets/fonts', '*.ttf'), ('assets/fonts', '*.otf'), ('assets/fonts', '*.txt'), ('tests', '*.py')]
# top-level files of the repository, made from the templates in public\\
TEMPLATES = {            # template name -> name in the repository
    'README.md': 'README.md', 'README.txt': 'README.txt', 'NOTICE.txt': 'NOTICE.txt', 'LICENSE.txt': 'LICENSE.txt',
    'gitignore.txt': '.gitignore', 'gitattributes.txt': '.gitattributes', 'HOW_IT_WORKS.md': 'docs/HOW_IT_WORKS.md',
}

# ------------------------------------------------------------------------------------------------------------ the audit rules
BANNED_EXT = {
    '.xp3': 'game archive', '.tlg': 'game picture', '.ks': 'game script', '.tjs': 'game script', '.fcf': 'game scene list',
    '.ogg': 'sound', '.mp3': 'sound', '.m4a': 'sound', '.wav': 'sound', '.flac': 'sound', '.mid': 'sound', '.wma': 'sound',
    '.mp4': 'video', '.webm': 'video', '.mkv': 'video', '.avi': 'video', '.mov': 'video', '.m4v': 'video', '.ogv': 'video', '.wmv': 'video',
    '.jpg': 'picture', '.jpeg': 'picture', '.webp': 'picture', '.gif': 'picture', '.bmp': 'picture', '.psd': 'picture', '.svg': 'picture',
    '.pdf': 'document', '.exe': 'program (belongs in release_files, not in the repository)', '.dll': 'program', '.zip': 'archive', '.7z': 'archive',
    '.rar': 'archive', '.sha': 'unknown', '.jsonl': 'game text',
}
ALLOWED_BINARY = {                      # the only binary files the repository may hold (exact paths)
    'source/launcher/assets/icon.ico', 'source/launcher/assets/intro_logo.png',
    'source/launcher/patch_files/patch.fsd', 'source/launcher/patch_files/patch2.fsd', 'source/launcher/patch_files/patch3.fsd',   # looked into one by one by audit_fsd
}
FONT = re.compile(r'source/launcher/assets/fonts/(FiraSans-(Light|Regular|SemiBold)\.ttf|texgyrebonum-(regular|italic)\.otf)')
BANNED_NAMES = {'fate.exe', 'icon_fate.ico', 'bgimage.xp3', 'launcher_extras.xp3'}
BANNED_PARTS = {'scripts', 'results', 'story_img', 'story_images_src', 'ui_img', 'segments', 'work', 'dist', 'build', '__pycache__', 'img'}
JP_ALLOWED_FILES = {'source/launcher/tests/test_delta.py': 40}   # test strings for the text encodings (invented, not from the game); a cap, not a pass
TEXT_EXT = {'.py', '.js', '.html', '.css', '.json', '.txt', '.md', '.bat', '.spec', '.cfg', '.ini', '.gitignore', '.gitattributes', ''}
EXE_FORBIDDEN = [b'patch_files\\patch.xp3', b'patch_files/patch.xp3', b'patch_files\\patch2.xp3', b'patch_files/patch2.xp3',
                 b'patch_files\\patch3.xp3', b'patch_files/patch3.xp3', b'assets\\img', b'assets/img', b'assets\\bgm', b'assets/bgm',
                 b'icon_fate', b'launcher_extras.xp3.part']
EXE_EXPECTED = [b'patch_files\\patch.fsd', b'patch_files/patch.fsd']
GAME_ARCHIVES = {'data.xp3', 'image.xp3', 'bgimage.xp3', 'fgimage.xp3', 'bgm.xp3', 'sound.xp3', 'system.xp3', 'version.xp3', 'video.xp3'}


class Report:
    def __init__(self):
        self.errors, self.warnings, self.notes = [], [], []

    def error(self, m):
        self.errors.append(m)

    def warn(self, m):
        self.warnings.append(m)

    def note(self, m):
        self.notes.append(m)

    def text(self):
        out = []
        if self.errors:
            out += ['PROBLEMS (%d): do NOT publish until these are fixed' % len(self.errors)] + ['  [!] ' + e for e in self.errors] + ['']
        if self.warnings:
            out += ['Warnings (%d):' % len(self.warnings)] + ['  [?] ' + w for w in self.warnings] + ['']
        out += ['What was checked:'] + ['  ' + n for n in self.notes]
        out += ['', 'RESULT: ' + ('NOT SAFE TO PUBLISH' if self.errors else 'nothing banned was found')]
        return '\n'.join(out) + '\n'


def human(n):
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return ('%d %s' % (n, unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------------------ audit: files
def audit_files(root, rep):
    root = Path(root)
    count = total = 0
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if '.git' in p.relative_to(root).parts:
            continue
        if not p.is_file():
            continue
        count += 1
        size = p.stat().st_size
        total += size
        low = rel.lower()
        name = p.name.lower()
        ext = p.suffix.lower()
        parts = [x.lower() for x in p.relative_to(root).parts[:-1]]
        if name in BANNED_NAMES:
            rep.error('%s: this name is a game / media file' % rel)
        bad = [x for x in parts if x in BANNED_PARTS]
        if bad:
            rep.error('%s: lies in a folder called "%s" (game or private material)' % (rel, bad[0]))
        if size > MAX_FILE:
            rep.error('%s: %s is too big for a source repository' % (rel, human(size)))
        if re.match(r'bgm\.', name):
            rep.error('%s: music' % rel)
        if ext in BANNED_EXT:
            rep.error('%s: %s files must not be published' % (rel, BANNED_EXT[ext]))
        elif ext in ('.png', '.ico', '.ttf', '.otf', '.fsd'):
            if rel not in ALLOWED_BINARY and not FONT.fullmatch(rel):
                rep.error('%s: a picture/icon/font that is not on the list of the author\'s own files' % rel)
        elif ext in TEXT_EXT:
            try:
                text = p.read_text(encoding='utf-8-sig')
            except UnicodeDecodeError:
                rep.warn('%s: is not UTF-8 text (looked at as binary)' % rel)
                continue
            jp = [ln for ln in text.splitlines() if JP.search(ln)]
            if jp:
                cap = JP_ALLOWED_FILES.get(rel)
                n = sum(len(JP.findall(ln)) for ln in jp)
                if cap is None:
                    rep.error('%s: contains Japanese text (%d line(s), e.g. "%s")' % (rel, len(jp), jp[0].strip()[:50]))
                elif n > cap:
                    rep.error('%s: %d Japanese characters (at most %d are allowed here)' % (rel, n, cap))
            if rel != 'source/launcher/make_public_release.py' and re.search(r'aama2\b|C:\\Users\\', text):
                rep.warn('%s: mentions a local Windows user name or path' % rel)
        else:
            rep.error('%s: a kind of file (%s) that is not on the list' % (rel, ext))
    rep.note('files: %d, %s in all; none of a banned kind; no Japanese text outside the allowed test strings' % (count, human(total)) if not rep.errors
             else 'files: %d, %s in all' % (count, human(total)))
    return count


# ------------------------------------------------------------------------------------------------------------ audit: .fsd
def fsd_lines(data):
    """{entry: [new lines]} of a difference file (only the lines that are NEW; text and raw scripts), plus the header."""
    header = D.read_header(data)
    blob = data[8 + struct.unpack_from('<I', data, 4)[0]:]
    out = {}
    for e in header['entries']:
        payload = zlib.decompress(blob[e['o']:e['o'] + e['l']])
        lines = []
        if e['k'] == 'text':
            lines = [ln for op in json.loads(payload.decode('utf-8')) if op[0] == 1 for ln in op[1].split('\n')]
        elif e['k'] == 'raw' and not e['n'].lower().endswith(('.tlg', '.png', '.jpg', '.ogg')):
            try:
                lines = D._decode_text(payload)[0].split('\n')
            except (UnicodeError, ValueError):
                lines = []
        out[e['n']] = lines
    return header, out


def audit_fsd(path, rep, allow_raw=()):
    path = Path(path)
    try:
        data = path.read_bytes()
        header, lines = fsd_lines(data)
    except (OSError, D.DeltaError, zlib.error, ValueError, struct.error) as e:
        rep.error('%s: cannot be read (%s)' % (path.name, e))
        return
    kinds = {}
    raw_bytes = 0
    jp_total = 0
    for e in header['entries']:
        kinds[e['k']] = kinds.get(e['k'], 0) + 1
        name = e['n']
        low = name.lower()
        if e['k'] == 'raw':
            raw_bytes += e['z']
            if low.endswith(('.ogg', '.mp3', '.wav', '.mp4', '.webm', '.m4a')):
                rep.error('%s / %s: sound or video stored whole' % (path.name, name))
            elif low.endswith('.tlg') and e['z'] > BIG and name not in VERIFIED_SCRATCH and name not in allow_raw:
                rep.error('%s / %s: a picture of %s stored whole (it may carry game art; the original was not found when the file was made)' % (path.name, name, human(e['z'])))
            elif not low.endswith('.tlg') and e['z'] > 100000:
                rep.error('%s / %s: a file of %s stored whole' % (path.name, name, human(e['z'])))
        elif e['k'] in ('text', 'tlg', 'bin'):
            if 'src' not in e or e['src'].get('a') not in GAME_ARCHIVES:
                rep.error('%s / %s: the reference to the original is not one of the game archives' % (path.name, name))
        else:
            rep.error('%s / %s: unknown kind "%s"' % (path.name, name, e['k']))
        ln = [x for x in lines.get(name, []) if JP.search(x)]
        if ln:
            jp_total += len(ln)
            longest = max(len(JP.findall(x)) for x in ln)
            if low.endswith('.ks') and e['k'] == 'text':
                rep.error('%s / %s: %d new line(s) with Japanese in a story script (e.g. "%s")' % (path.name, name, len(ln), ln[0].strip()[:50]))
            elif len(ln) > 12 or longest > 30:
                rep.error('%s / %s: %d new line(s) with Japanese (longest %d characters): that looks like game text' % (path.name, name, len(ln), longest))
    if jp_total > 60:
        rep.error('%s: %d new lines with Japanese in all' % (path.name, jp_total))
    for s in header.get('sources', []):
        if s not in GAME_ARCHIVES:
            rep.error('%s: refers to "%s", which is not a game archive' % (path.name, s))
    rep.note('%s: %d entries (%s), %s stored whole, %d line(s) with Japanese code names; every entry refers to the player\'s own archives (%s)'
             % (path.name, len(header['entries']), ', '.join('%s %d' % kv for kv in sorted(kinds.items())), human(raw_bytes), jp_total, ', '.join(header.get('sources', [])) or 'none'))


# ------------------------------------------------------------------------------------------------------------ audit: manifest
def audit_manifest(root, rep, repo=None):
    pf = Path(root) / 'source' / 'launcher' / 'patch_files'
    try:
        man = json.loads((pf / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        rep.error('manifest.json cannot be read (%s)' % e)
        return
    for c in man.get('components', []):
        d = c.get('delta')
        if not d or not (pf / d).is_file():
            rep.error('manifest.json: component "%s" has no difference file (%s)' % (c.get('id'), d))
            continue
        try:
            h = D.read_header((pf / d).read_bytes())
            if h.get('file') != c.get('file'):
                rep.error('manifest.json: %s is the difference of %s, but the component says %s' % (d, h.get('file'), c.get('file')))
        except D.DeltaError as e:
            rep.error('%s: %s' % (d, e))
    media = man.get('media') or {}
    base = media.get('base_url', '')
    m = re.fullmatch(r'https://github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/', base)
    if not m:
        rep.error('manifest.json: the download address of the media files is not a GitHub release address (%s)' % base)
    elif repo and m.group(1).lower() != repo.lower():
        rep.error('manifest.json: the media address points to %s, not to the new repository %s. Run media_release.bat --repo %s --tag %s, then build.bat again'
                  % (m.group(1), repo, repo, m.group(2)))
    for f in media.get('files', []):
        if not re.fullmatch(r'launcher_extras\.xp3', f.get('name', '')):
            rep.error('manifest.json: unexpected media file name "%s" (the promotional clips come from YouTube, they are never a download)' % f.get('name'))
        elif not f.get('size') or not re.fullmatch(r'[0-9a-f]{64}', f.get('sha256', '')):
            rep.warn('manifest.json: %s has no size / checksum yet: players would not get it. Run media_release.bat, then build.bat again' % f['name'])
    rep.note('manifest.json: %d components (each with its difference file), media address %s, %d media file(s) listed (they are NOT in this folder)'
             % (len(man.get('components', [])), base, len(media.get('files', []))))
    yt = man.get('youtube')
    vids = yt.get('videos') if isinstance(yt, dict) else None
    ids = []
    for v in vids if isinstance(vids, list) else []:
        vid = str(v.get('id', '')) if isinstance(v, dict) else ''
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', vid):
            rep.error('manifest.json: "%s" in the youtube list is not a YouTube video id (11 letters, digits, - or _)' % vid[:40])
        elif vid in ids:
            rep.error('manifest.json: the YouTube video %s is listed twice' % vid)
        else:
            ids.append(vid)
            if not str(v.get('by', '')).strip():
                rep.warn('manifest.json: the YouTube clip %s has no "by" (the channel it comes from)' % vid)
    if ids:
        rep.note('manifest.json: %d official YouTube clip(s), played through YouTube\'s embedded player (nothing is downloaded)' % len(ids))
    else:
        rep.warn('manifest.json: no YouTube clips are listed: the launcher would show no promotional clips')
    return man


# ------------------------------------------------------------------------------------------------------------ audit: the program
def audit_exe(path, rep, sources=None):
    path = Path(path)
    if not path.is_file():
        rep.warn('%s is missing: build it with build.bat (the public build)' % path.name)
        return False
    data = path.read_bytes()
    bad = [m.decode() for m in EXE_FORBIDDEN if m in data]
    if bad:
        rep.error('%s is not the public build: its table of contents lists %s. Run build.bat (not "build.bat private")' % (path.name, ', '.join(sorted(set(bad)))))
    if not any(m in data for m in EXE_EXPECTED):
        rep.warn('%s: could not see the difference files in its table of contents (cannot confirm it is a current public build)' % path.name)
    if len(data) > MAX_EXE:
        rep.error('%s is %s: far bigger than a program without media should be' % (path.name, human(len(data))))
    if sources:
        newest = max((Path(s).stat().st_mtime for s in sources if Path(s).is_file()), default=0)
        if path.stat().st_mtime + 2 < newest:
            rep.error('%s is older than the source files it carries: run build.bat again' % path.name)
    rep.note('%s: %s, SHA-256 %s; no ready-made patch archive, artwork or music listed inside' % (path.name, human(len(data)), hashlib.sha256(data).hexdigest()[:16] + '...'))
    return True


# ------------------------------------------------------------------------------------------------------------ the build
def render(text, **kw):
    for k, v in kw.items():
        text = text.replace('{{%s}}' % k, v)
    return text


def read_text(path):
    """A text file as it is on disk: the line endings are kept (README.txt and HOW_TO_PUBLISH.txt are CRLF for Notepad)."""
    with open(path, encoding='utf-8', newline='') as f:
        return f.read()


def save_text(path, text):
    """Text for the person to read in Notepad: UTF-8 with a BOM and CRLF line ends, whatever the platform does with newlines."""
    Path(path).write_bytes(text.replace('\r\n', '\n').replace('\n', '\r\n').encode('utf-8-sig'))


def wanted(repo, version):
    """{relative path in the repository: bytes}"""
    out = {}
    base = 'source/launcher/'
    for rel in LAUNCHER_FILES:
        p = HERE / rel
        if p.is_file():
            out[base + rel] = p.read_bytes()
    for folder, pat in LAUNCHER_GLOBS:
        for p in sorted((HERE / folder).glob(pat)):
            if p.is_file():
                out[base + folder + '/' + p.name] = p.read_bytes()
    tdir = HERE / 'public'
    owner, name = repo.split('/')
    for src, dst in TEMPLATES.items():
        p = tdir / src
        if p.is_file():
            out[dst] = render(read_text(p), REPO=repo, OWNER=owner, NAME=name, VERSION=version, TAG=TAG_MEDIA).encode('utf-8')
    return out


def sync(dest, files, removed_to):
    """Writes `files` into dest. Changes only what differs; whatever else is in dest (except .git) is MOVED to removed_to, never deleted."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    written = unchanged = moved = 0
    for rel, data in files.items():
        p = dest / rel
        if p.is_file() and p.read_bytes() == data:
            unchanged += 1
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + '.part')
        tmp.write_bytes(data)
        tmp.replace(p)
        written += 1
    for p in sorted(dest.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(dest)
        if '.git' in rel.parts or rel.as_posix() in files:
            continue
        target = Path(removed_to) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target = target.with_name(target.name + '.%d' % int(time.time()))
        shutil.move(str(p), str(target))
        moved += 1
    return written, unchanged, moved


def put_away(path, out, stamp, sub):
    """Moves a file into _removed\\<stamp>\\<sub> (nothing is ever deleted)."""
    target = Path(out) / '_removed' / stamp / sub
    target.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(target / Path(path).name))


def how_to_publish(repo, tag, files, exe_ok):
    p = HERE / 'public' / 'HOW_TO_PUBLISH.txt'
    text = read_text(p) if p.is_file() else 'See the project documentation.\n'
    owner, name = repo.split('/')
    listing = '\n'.join('        %-26s %s' % (f['name'], human(f['size'])) for f in files) or '        (none yet: run media_release.bat)'
    return render(text, REPO=repo, OWNER=owner, NAME=name, TAG=tag, MEDIA_LIST=listing, EXE_NOTE='' if exe_ok else '   (not made yet: run build.bat first)')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Builds the public release folder and audits it')
    ap.add_argument('--repo', help='the NEW public GitHub repository, owner/name (remembered for the next runs)')
    ap.add_argument('--out', help='the output folder (default: "Public Release" next to the Translation and the game folders)')
    ap.add_argument('--exe', help='the public build of the program (default: "FSN Romanian Patch.exe" next to INSTALL.bat)')
    ap.add_argument('--check', metavar='FOLDER', help='only audit this folder (a repository folder), change nothing')
    ap.add_argument('--allow-raw', nargs='*', default=[], help='big pictures drawn from scratch that may be stored whole')
    a = ap.parse_args(argv)
    project = HERE.parent.parent
    out = Path(a.out) if a.out else project.parent / 'Public Release'
    cfg_path = out / 'public_release.json'
    cfg = {}
    try:
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    repo = a.repo or cfg.get('repo')

    if a.check:
        rep = Report()
        root = Path(a.check)
        audit_files(root, rep)
        for n in ('patch.fsd', 'patch2.fsd', 'patch3.fsd'):
            f = root / 'source' / 'launcher' / 'patch_files' / n
            if f.is_file():
                audit_fsd(f, rep, a.allow_raw)
            else:
                rep.error('%s is missing' % n)
        audit_manifest(root, rep, repo)
        print(rep.text())
        return 1 if rep.errors else 0

    if not repo and sys.stdin is not None and sys.stdin.isatty():       # started by a double-click: ask once (Enter takes the suggestion)
        suggestion = '%s/%s' % (OWNER_DEFAULT, REPO_DEFAULT)
        try:
            repo = input(' GitHub repository of the public release, owner/name [%s]: ' % suggestion).strip() or suggestion
        except EOFError:
            repo = None
    if not repo or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        print(' [!] Say which GitHub repository the public release goes to, once, e.g.')
        print('       make_public_release.bat --repo %s/%s' % (OWNER_DEFAULT, REPO_DEFAULT))
        print('     (create the repository empty on github.com first, or choose the name now and create it later; it must be a NEW repository)')
        return 2
    man = json.loads((HERE / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
    version = str(man.get('version', ''))
    print('Public release for %s (launcher v%s)' % (repo, version))
    print('Folder: %s' % out)
    repo_dir, rel_dir = out / 'repository', out / 'release_files'
    stamp = time.strftime('%Y%m%d-%H%M%S')
    files = wanted(repo, version)
    missing = [r for r in LAUNCHER_FILES if not (HERE / r).is_file()]
    for m in missing:
        print(' [?] not found, left out: %s' % m)
    w, u, mv = sync(repo_dir, files, out / '_removed' / stamp)
    print('repository: %d file(s) written, %d unchanged, %d moved to _removed' % (w, u, mv))

    rep = Report()
    audit_files(repo_dir, rep)
    for n in ('patch.fsd', 'patch2.fsd', 'patch3.fsd'):
        f = repo_dir / 'source' / 'launcher' / 'patch_files' / n
        if f.is_file():
            audit_fsd(f, rep, a.allow_raw)
        else:
            rep.error('%s is missing: run make_deltas.bat' % n)
    manifest = audit_manifest(repo_dir, rep, repo)

    exe_src = Path(a.exe) if a.exe else project / EXE_NAME
    rel_dir.mkdir(parents=True, exist_ok=True)
    exe_dst = rel_dir / EXE_NAME
    carried = [HERE / 'installer.py', HERE / 'fsn_delta.py', HERE / 'ui' / 'index.html', HERE / 'ui' / 'app.js', HERE / 'ui' / 'style.css',
               HERE / 'patch_files' / 'manifest.json', HERE / 'patch_files' / 'changelog.json', HERE / 'patch_files' / 'patch.fsd',
               HERE / 'patch_files' / 'patch2.fsd', HERE / 'patch_files' / 'patch3.fsd']
    erep = Report()
    exe_found = audit_exe(exe_src, erep, carried)
    exe_ok = exe_found and not erep.errors
    rep.errors += erep.errors
    rep.warnings += erep.warnings
    rep.notes += erep.notes
    if exe_ok:
        shutil.copy2(exe_src, exe_dst)
        (rel_dir / 'SHA256SUMS.txt').write_bytes(('%s  %s\n' % (sha256_file(exe_dst), EXE_NAME)).encode('utf-8'))
    else:                                    # never leave an older or a wrong program in the folder that is meant to be uploaded
        for f in (exe_dst, rel_dir / 'SHA256SUMS.txt'):
            if f.exists():
                put_away(f, out, stamp, 'release_files')
    media = (manifest or {}).get('media', {}).get('files', [])
    tag = TAG_MEDIA
    if manifest:
        m = re.search(r'/download/([^/]+)/$', manifest['media'].get('base_url', ''))
        tag = m.group(1) if m else TAG_MEDIA
    save_text(out / 'HOW_TO_PUBLISH.txt', how_to_publish(repo, tag, media, exe_ok and not rep.errors))
    save_text(out / 'AUDIT_REPORT.txt', time.strftime('Audit of %Y-%m-%d %H:%M\n\n') + rep.text())
    marker = out / 'DO_NOT_PUBLISH.txt'
    if rep.errors:
        save_text(marker, 'The check found problems. Read AUDIT_REPORT.txt and fix them before anything goes to GitHub.\n')
    elif marker.exists():
        put_away(marker, out, stamp, '')
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({'repo': repo}, indent=1) + '\n', encoding='utf-8')
    print()
    print(rep.text())
    print('Next: open "%s" and follow HOW_TO_PUBLISH.txt.' % (out / 'HOW_TO_PUBLISH.txt'))
    return 1 if rep.errors else 0


if __name__ == '__main__':
    sys.exit(main())
