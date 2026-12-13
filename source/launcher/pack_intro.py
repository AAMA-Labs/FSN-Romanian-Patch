#!/usr/bin/env python3
"""pack_intro.py - pack the launcher's intro videos into intro.xp3 (next to the exe).

    python pack_intro.py <folder with the videos> <folder for intro.xp3> [--max-mb 1900] [--force]
    python pack_intro.py --unpack <folder with intro.xp3 (or one archive)> <folder for the videos>

build.bat runs it before it builds the exe. Why an archive instead of putting the videos into the exe:
the exe is one self-extracting file that unpacks EVERYTHING it carries into a temporary folder every time
it starts, so 2 GB of video would make every start take many seconds. intro.xp3 stays on the disk as it is;
the launcher reads a video straight out of it (it seeks to the place where the video sits, nothing is unpacked).

Format: an ordinary XP3 archive (the engine's own container) with the videos STORED - no compression, no
scrambling - each in one piece, so a byte of a video is a byte of the archive. File names are stored flat.
  header : 11-byte magic + 8-byte offset of the index
  data   : the videos one after the other
  index  : flag 0x01 (zlib) + packed size + original size + zlib(entries); each entry has 'info', 'segm', 'adlr'

--unpack gives the videos back, byte for byte (so intro.xp3 can serve as the backup of the originals): it writes into the
folder you name, never overwrites a file that is already there, and checks each video against its checksum.

Big collections are split into volumes: intro.xp3, intro2.xp3, intro3.xp3 ... (default: up to 1900 MB each, because
GitHub releases take files below 2 GiB). The launcher plays from all of them. Nothing here ever deletes a file:
an old volume that is no longer part of the build is only reported.
"""
import argparse
import os
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path

MAGIC = b'XP3\r\n \n\x1a\x8b\x67\x01'
HEADER = len(MAGIC) + 8
VIDEO_EXTS = ('.mp4', '.webm', '.mkv', '.m4v', '.ogv', '.mov')
CHUNK = 4 << 20
DEFAULT_MAX_MB = 1900


def find_videos(folder):
    """The videos of a folder (any file name), in name order."""
    out = []
    for n in sorted(os.listdir(folder), key=str.lower):
        p = Path(folder) / n
        if n.startswith('.') or os.path.splitext(n.lower())[1] not in VIDEO_EXTS:
            continue
        try:
            if p.is_file() and p.stat().st_size > 0:
                out.append(p)
        except OSError:
            pass
    return out


def split_volumes(files, max_bytes):
    """Groups of files (in order) whose sizes add up to at most max_bytes; a file bigger than that gets a volume of its own."""
    vols, cur, size = [], [], 0
    for p in files:
        s = p.stat().st_size
        if cur and size + s > max_bytes:
            vols.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += s
    if cur:
        vols.append(cur)
    return vols


def volume_name(i):
    return 'intro.xp3' if i == 0 else 'intro%d.xp3' % (i + 1)


def _entry(name, size, offset, adler):
    nm = name.encode('utf-16-le')
    info = struct.pack('<IQQH', 0, size, size, len(nm) // 2) + nm
    segm = struct.pack('<IQQQ', 0, offset, size, size)            # flag 0 = stored
    adlr = struct.pack('<I', adler & 0xFFFFFFFF)
    body = b''.join(tag + struct.pack('<Q', len(b)) + b for tag, b in ((b'info', info), (b'segm', segm), (b'adlr', adlr)))
    return b'File' + struct.pack('<Q', len(body)) + body


def read_index(path):
    """[(name, offset, size, adler)] of an archive written by this program, or None when it is not one."""
    try:
        with open(path, 'rb') as f:
            if f.read(11) != MAGIC:
                return None
            f.seek(struct.unpack('<Q', f.read(8))[0])
            if f.read(1) != b'\x01':
                return None
            csize, osize = struct.unpack('<QQ', f.read(16))
            data = zlib.decompress(f.read(csize))
    except (OSError, struct.error, zlib.error):
        return None
    out, p = [], 0
    try:
        while p < len(data):
            tag, size = data[p:p + 4], struct.unpack('<Q', data[p + 4:p + 12])[0]
            body, p = data[p + 12:p + 12 + size], p + 12 + size
            if tag != b'File':
                continue
            name = off = sz = ad = None
            q = 0
            while q < len(body):
                t, s = body[q:q + 4], struct.unpack('<Q', body[q + 4:q + 12])[0]
                b, q = body[q + 12:q + 12 + s], q + 12 + s
                if t == b'info':
                    n = struct.unpack('<H', b[20:22])[0]
                    name = b[22:22 + n * 2].decode('utf-16-le')
                elif t == b'segm':
                    _, off, sz, _ = struct.unpack('<IQQQ', b[:28])
                elif t == b'adlr':
                    ad = struct.unpack('<I', b[:4])[0]
            out.append((name, off, sz, ad))
    except (struct.error, UnicodeDecodeError):
        return None
    return out


def up_to_date(dest, files):
    """True when dest already holds exactly these files (same names and sizes) and is not older than any of them."""
    idx = read_index(dest)
    if idx is None or len(idx) != len(files):
        return False
    try:
        newest = max(p.stat().st_mtime for p in files)
        if os.stat(dest).st_mtime + 2 < newest:
            return False
        return all(n == p.name and s == p.stat().st_size for (n, _, s, _), p in zip(idx, files))
    except OSError:
        return False


def verify(path, files):
    """Reads the finished archive back: every video must be where the index says, as long as the source and with the same checksum."""
    idx = read_index(path)
    if idx is None or len(idx) != len(files):
        raise RuntimeError('the archive cannot be read back')
    with open(path, 'rb') as f:
        for (name, off, size, ad), p in zip(idx, files):
            if name != p.name or size != p.stat().st_size:
                raise RuntimeError('the index does not match ' + p.name)
            f.seek(off)
            left, cs = size, 1
            while left > 0:
                b = f.read(min(CHUNK, left))
                if not b:
                    raise RuntimeError('the archive is cut short at ' + p.name)
                cs = zlib.adler32(b, cs)
                left -= len(b)
            if (cs & 0xFFFFFFFF) != ad:
                raise RuntimeError('checksum mismatch for ' + p.name)


def write_volume(files, dest, say=print):
    """Writes one archive (to a .tmp name first, replaced only when it has been read back successfully)."""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + '.tmp')
    try:
        with open(tmp, 'wb') as out:
            out.write(MAGIC + b'\0' * 8)
            index, pos = bytearray(), HEADER
            for p in files:
                ad, size = 1, 0
                with open(p, 'rb') as src:
                    while True:
                        b = src.read(CHUNK)
                        if not b:
                            break
                        out.write(b)
                        ad = zlib.adler32(b, ad)
                        size += len(b)
                index += _entry(p.name, size, pos, ad)
                pos += size
                say('    %-34s %8.1f MB' % (p.name, size / 1e6))
            packed = zlib.compress(bytes(index), 9)
            out.write(b'\x01' + struct.pack('<QQ', len(packed), len(index)) + packed)
            out.seek(len(MAGIC))
            out.write(struct.pack('<Q', pos))
        say('    checking ...')
        verify(tmp, files)
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def pack(src_dir, out_dir, max_mb=DEFAULT_MAX_MB, force=False, say=print):
    """Returns (volumes written, volumes already up to date). Raises RuntimeError / OSError when something is wrong."""
    src_dir, out_dir = Path(src_dir), Path(out_dir)
    files = find_videos(src_dir) if src_dir.is_dir() else []
    if not files:
        old = out_dir / volume_name(0)
        say('  No intro videos in %s: no intro.xp3 is made.' % src_dir)
        if old.exists():
            say('  [!] An older %s is still there and the launcher will still play it. Delete it if you do not want that.' % old.name)
        return 0, 0
    names = [p.name.lower() for p in files]
    if len(set(names)) != len(names):
        raise RuntimeError('two videos have the same name: ' + ', '.join(sorted(n for n in set(names) if names.count(n) > 1)))
    vols = split_volumes(files, int(max_mb * 1_000_000))
    total = sum(p.stat().st_size for p in files)
    out_dir.mkdir(parents=True, exist_ok=True)
    say('  %d video(s), %.1f MB -> %d archive(s) next to the exe' % (len(files), total / 1e6, len(vols)))
    written = same = 0
    for i, group in enumerate(vols):
        dest = out_dir / volume_name(i)
        if not force and up_to_date(dest, group):
            say('  %s: already up to date (%d videos)' % (dest.name, len(group)))
            same += 1
            continue
        need = sum(p.stat().st_size for p in group)
        free = shutil.disk_usage(out_dir).free
        if free < need + (200 << 20):
            raise RuntimeError('not enough free disk space for %s: it needs %.1f GB, %.1f GB are free'
                               % (dest.name, need / 1e9, free / 1e9))
        say('  %s: %d videos, %.1f MB' % (dest.name, len(group), need / 1e6))
        t0 = time.time()
        write_volume(group, dest, say)
        say('  %s written in %.0f s' % (dest.name, time.time() - t0))
        written += 1
    for j in range(len(vols), len(vols) + 25):                    # an older, bigger build left volumes behind
        old = out_dir / volume_name(j)
        if old.exists():
            say('  [!] %s is left over from an older build and the launcher still plays it. Delete it if those videos should go.' % old.name)
    return written, same


def archives_in(where):
    """The intro archives of a folder (intro.xp3, intro2.xp3 ...) or the one archive file that was named."""
    where = Path(where)
    if where.is_file():
        return [where]
    out = []
    for n in sorted(os.listdir(where), key=str.lower):
        stem, ext = os.path.splitext(n.lower())
        if ext == '.xp3' and (stem == 'intro' or (stem.startswith('intro') and not stem[5].isalpha())):
            out.append(where / n)
    return out


def unpack(where, dest, say=print):
    """Copies every video out of the intro archives. Returns (written, skipped). Never overwrites; a file that is already
    there is left alone (and reported when it differs). Raises RuntimeError when an archive is damaged."""
    dest = Path(dest)
    arcs = archives_in(where)
    if not arcs:
        say('  No intro.xp3 found in %s.' % where)
        return 0, 0
    dest.mkdir(parents=True, exist_ok=True)
    written = skipped = 0
    for arc in arcs:
        idx = read_index(arc)
        if idx is None:
            raise RuntimeError('%s is not an intro archive made by this program' % arc.name)
        say('  %s: %d videos' % (arc.name, len(idx)))
        with open(arc, 'rb') as f:
            for name, off, size, ad in idx:
                out = dest / name
                if out.exists():
                    same = out.stat().st_size == size
                    say('    %-34s already there%s' % (name, '' if same else '  [!] a different file with this name is there: left alone'))
                    skipped += 1
                    continue
                tmp = out.with_name(out.name + '.tmp')
                f.seek(off)
                left, cs = size, 1
                try:
                    with open(tmp, 'wb') as w:
                        while left > 0:
                            b = f.read(min(CHUNK, left))
                            if not b:
                                raise RuntimeError('%s is cut short at %s' % (arc.name, name))
                            w.write(b)
                            cs = zlib.adler32(b, cs)
                            left -= len(b)
                    if (cs & 0xFFFFFFFF) != ad:
                        raise RuntimeError('checksum mismatch for ' + name)
                    os.replace(tmp, out)
                except BaseException:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    raise
                say('    %-34s %8.1f MB' % (name, size / 1e6))
                written += 1
    return written, skipped


def main(argv=None):
    ap = argparse.ArgumentParser(description='pack the launcher intro videos into intro.xp3 (stored, no compression)')
    ap.add_argument('videos', help='folder with the videos (any file names); with --unpack: the folder with intro.xp3 (or one archive)')
    ap.add_argument('out', help='folder where intro.xp3 (and intro2.xp3 ...) is written - next to the exe; with --unpack: where the videos go')
    ap.add_argument('--unpack', action='store_true', help='give the videos back out of intro.xp3 (never overwrites)')
    ap.add_argument('--max-mb', type=int, default=DEFAULT_MAX_MB, help='largest archive in MB (default %d)' % DEFAULT_MAX_MB)
    ap.add_argument('--force', action='store_true', help='write the archives again even when they are up to date')
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass
    try:
        if a.unpack:
            unpack(a.videos, a.out)
        else:
            pack(a.videos, a.out, a.max_mb, a.force)
    except (RuntimeError, OSError) as e:
        print('  [!] ' + str(e))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
