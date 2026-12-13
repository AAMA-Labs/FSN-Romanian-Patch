"""fsn_delta.py - "delta patches": the patch is shipped as the DIFFERENCE to the player's own game files.

Why: a normal patch.xp3 contains whole game scripts and pictures (with the Romanian text put in). A delta file (.fsd) contains only
what is NEW: the lines that were translated, the pixels that were redrawn, a few new files. Every unchanged line and pixel is a
reference ("copy lines 10-250 of the original") that only means something next to the player's own copy of the game. The launcher
reads the player's data.xp3 / image.xp3 / ..., applies the delta and writes the finished patch*.xp3 into the game folder.

    make_delta(patch_xp3, game_folder)  -> (bytes of the .fsd file, report)       (used by make_deltas.py, on the author's PC)
    build_from_delta(fsd_bytes, game_folder) -> (bytes of the patch .xp3, entries) (used by the launcher, on the player's PC)

Nothing but the Python standard library is used, so the launcher needs no extra packages.

File layout of a .fsd:   b'FSD1' | u32 length of the header | header (JSON, UTF-8) | blobs
  header: {"v":1, "file":"patch.xp3", "size":<bytes of the finished archive>, "blob":<sha256 of the blobs>, "sources":["data.xp3", ...],
           "entries":[{"n":name, "k":kind, "f":flags, "z":size of the entry, "h":sha256 of the entry, "o":offset, "l":length of its blob, ...}]}
  kinds:  "text"  lines of a script: copy lines a..b of the original, or insert these new lines (original and result may use different encodings)
          "tlg"   a TLG5 picture: only the changed spans of the filtered pixel rows (the rows are what a TLG5 file stores)
          "bin"   anything else that has an original: common start and end are copied, the middle is stored
          "raw"   a file that has no original in the game (written by this project): stored whole
  every kind carries "src": {"a": archive, "n": entry name in it, "h": sha256 of the ORIGINAL entry} except "raw".
"""
import difflib
import hashlib
import json
import re
import struct
import zlib
from pathlib import Path

XP3_MAGIC = b'XP3\r\n \n\x1a\x8b\x67\x01'
FSD_MAGIC = b'FSD1'
PROTECTED = 0x80000000
TLG5 = b'TLG5.0\x00raw\x1a'
LINES = re.compile(r'[^\n]*\n|[^\n]+')


class DeltaError(Exception):
    """Something is wrong with a delta file or with the game files it is applied to (the text is meant for the person)."""


class SourceMissing(DeltaError):
    pass


class SourceMismatch(DeltaError):
    pass


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------------------------------------------------------ XP3
def scramble(data):
    """The 'Fate/stay night' scheme of protected entries (XOR 0x36 and two single-bit fixes). It is its own inverse."""
    out = bytearray(b ^ 0x36 for b in data)
    if len(out) > 0x13:
        out[0x13] ^= 1
    if len(out) > 0x2EA29:
        out[0x2EA29] ^= 3
    return bytes(out)


class Xp3:
    """Read access to one XP3 archive: names, and the content of an entry (unscrambled, checked with its Adler-32)."""

    def __init__(self, path):
        self.path = Path(path)
        self.entries = {}
        try:
            self._load()
        except (zlib.error, struct.error, IndexError, UnicodeError):
            raise DeltaError('%s este deteriorat sau incomplet (nu i se poate citi lista de fișiere).' % self.path.name)

    def _load(self):
        with open(self.path, 'rb') as f:
            if f.read(11) != XP3_MAGIC:
                raise DeltaError('%s nu este o arhivă XP3.' % self.path.name)
            f.seek(struct.unpack('<Q', f.read(8))[0])
            flag = f.read(1)[0]
            if flag == 0x80:
                raise DeltaError('%s are un antet XP3 extins, care nu este acceptat.' % self.path.name)
            if flag & 7 == 1:
                csize, osize = struct.unpack('<QQ', f.read(16))
                data = zlib.decompress(f.read(csize))
            else:
                data = f.read(struct.unpack('<Q', f.read(8))[0])
        p = 0
        while p + 12 <= len(data):
            tag, size = data[p:p + 4], struct.unpack('<Q', data[p + 4:p + 12])[0]
            body, p = data[p + 12:p + 12 + size], p + 12 + size
            if tag != b'File':
                continue
            e, q = {'segs': [], 'flags': 0, 'adler': None}, 0
            while q + 12 <= len(body):
                t, s = body[q:q + 4], struct.unpack('<Q', body[q + 4:q + 12])[0]
                b, q = body[q + 12:q + 12 + s], q + 12 + s
                if t == b'info':
                    e['flags'], _, _, n = struct.unpack('<IQQH', b[:22])
                    e['name'] = b[22:22 + n * 2].decode('utf-16le', 'replace')
                elif t == b'segm':
                    for i in range(0, len(b), 28):
                        e['segs'].append(struct.unpack('<IQQQ', b[i:i + 28]))
                elif t == b'adlr':
                    e['adler'] = struct.unpack('<I', b[:4])[0]
            if 'name' in e:
                self.entries[e['name']] = e

    def read(self, name):
        e = self.entries[name]
        raw = b''
        try:
            with open(self.path, 'rb') as f:
                for flag, off, _, packed in e['segs']:
                    f.seek(off)
                    chunk = f.read(packed)
                    raw += zlib.decompress(chunk) if flag & 7 == 1 else chunk
        except zlib.error:
            raise DeltaError('%s: intrarea %s este deteriorată.' % (self.path.name, name))
        if e['adler'] is not None and zlib.adler32(raw) & 0xFFFFFFFF != e['adler']:
            raise DeltaError('%s: intrarea %s este deteriorată (suma de control nu se potrivește).' % (self.path.name, name))
        return scramble(raw) if e['flags'] & PROTECTED else raw


def build_xp3(files):
    """files: [(name, bytes, flags)] -> the archive, written the way the game's own tools and fsn_pack.py write it
    (flat names, one zlib segment per file, Adler-32, index compressed). Deterministic for one zlib version."""
    body = bytearray()
    index = bytearray()
    pos = len(XP3_MAGIC) + 8
    for name, data, flags in files:
        raw = scramble(data) if flags & PROTECTED else data
        packed = zlib.compress(raw, 9)
        nm = name.encode('utf-16-le')
        info = struct.pack('<IQQH', flags, len(raw), len(packed), len(name)) + nm
        segm = struct.pack('<IQQQ', 1, pos, len(raw), len(packed))
        adlr = struct.pack('<I', zlib.adler32(raw) & 0xFFFFFFFF)
        entry = b''.join(tag + struct.pack('<Q', len(b)) + b for tag, b in ((b'info', info), (b'segm', segm), (b'adlr', adlr)))
        index += b'File' + struct.pack('<Q', len(entry)) + entry
        body += packed
        pos += len(packed)
    packed_index = zlib.compress(bytes(index), 9)
    tail = b'\x01' + struct.pack('<QQ', len(packed_index), len(index)) + packed_index
    return XP3_MAGIC + struct.pack('<Q', pos) + bytes(body) + tail


def archive_matches(path, entries):
    """True when the XP3 at `path` holds exactly these entries ({name: sha256 of the unscrambled content}). Independent of the zlib
    version that compressed it, so it tells 'this is the patch' on any computer."""
    try:
        x = Xp3(path)
        if set(x.entries) != set(entries):
            return False
        return all(sha(x.read(n)) == h for n, h in entries.items())
    except (OSError, DeltaError, zlib.error, struct.error, KeyError):
        return False


# ------------------------------------------------------------------------------------------------------------------ TLG5
def _unlzss(src, outlen, text, r):
    out = bytearray(outlen)
    o = i = 0
    n = len(src)
    flags = 0
    while i < n and o < outlen:
        flags >>= 1
        if (flags & 256) == 0:
            flags = src[i] | 0xff00
            i += 1
        if flags & 1:
            mpos = src[i] | ((src[i + 1] & 0xf) << 8)
            mlen = ((src[i + 1] & 0xf0) >> 4) + 3
            i += 2
            if mlen == 18:
                mlen += src[i]
                i += 1
            for _ in range(mlen):
                c = text[mpos]
                mpos = (mpos + 1) & 4095
                text[r] = c
                r = (r + 1) & 4095
                if o < outlen:
                    out[o] = c
                    o += 1
        else:
            c = src[i]
            i += 1
            text[r] = c
            r = (r + 1) & 4095
            out[o] = c
            o += 1
    return out, r


def tlg_rows(data):
    """A TLG5 picture -> (colors, w, h, blockheight, rows) with rows[channel][y] = the w filtered bytes of that row (what the file stores)."""
    if data[:11] != TLG5:
        raise DeltaError('nu este o imagine TLG5')
    colors = data[11]
    w, h, bh = struct.unpack_from('<III', data, 12)
    if not (0 < w < 20000 and 0 < h < 20000 and 0 < bh < 1000 and colors in (3, 4)):
        raise DeltaError('antet TLG5 neobișnuit')
    nblocks = (h - 1) // bh + 1
    sizes = struct.unpack_from('<%dI' % nblocks, data, 24)
    p = 24 + 4 * nblocks
    text = bytearray(4096)
    r = 0
    rows = [[None] * h for _ in range(colors)]
    y0 = 0
    for b in range(nblocks):
        nrows = min(bh, h - y0)
        start = p
        for c in range(colors):
            mark = data[p]
            size = struct.unpack_from('<I', data, p + 1)[0]
            raw = data[p + 5:p + 5 + size]
            p += 5 + size
            buf = _unlzss(raw, w * bh, text, r) if mark == 0 else None
            if buf is not None:
                buf, r = buf
            else:
                buf = raw
            if len(buf) < w * nrows:
                raise DeltaError('imagine TLG5 incompletă')
            for yy in range(nrows):
                rows[c][y0 + yy] = bytes(buf[yy * w:(yy + 1) * w])
        if p - start != sizes[b]:
            raise DeltaError('imagine TLG5 deteriorată (blocul %d)' % b)
        y0 += nrows
    return colors, w, h, bh, rows


def tlg_build(colors, w, h, bh, rows):
    """The inverse of tlg_rows, written like tlg.encode of the image makers: raw (stored) chunks of blockheight*width bytes."""
    nblocks = (h - 1) // bh + 1
    blocks = []
    y0 = 0
    for b in range(nblocks):
        nrows = min(bh, h - y0)
        parts = []
        for c in range(colors):
            raw = bytearray(bh * w)
            for yy in range(nrows):
                raw[yy * w:(yy + 1) * w] = rows[c][y0 + yy]
            parts.append(b'\x01' + struct.pack('<I', len(raw)) + bytes(raw))
        blocks.append(b''.join(parts))
        y0 += nrows
    head = TLG5 + bytes([colors]) + struct.pack('<III', w, h, bh) + struct.pack('<%dI' % nblocks, *[len(x) for x in blocks])
    return head + b''.join(blocks)


def _swar(n):
    return (int.from_bytes(b'\x80' * n, 'big'), int.from_bytes(b'\x7f' * n, 'big'), int.from_bytes(b'\xff' * n, 'big'))


def sub8(x, y):
    """Byte-wise (x - y) mod 256 of two equally long byte strings (whole-number arithmetic, so it is fast in plain Python)."""
    n = len(x)
    if not n:
        return b''
    h, l, al = _swar(n)
    a, b = int.from_bytes(x, 'big'), int.from_bytes(y, 'big')
    return (((a | h) - (b & l)) ^ ((a ^ b ^ al) & h)).to_bytes(n, 'big')


def add8(x, y):
    """Byte-wise (x + y) mod 256."""
    n = len(x)
    if not n:
        return b''
    h, l, _ = _swar(n)
    a, b = int.from_bytes(x, 'big'), int.from_bytes(y, 'big')
    return (((a & l) + (b & l)) ^ ((a ^ b) & h)).to_bytes(n, 'big')


def _tlg_diff(orig, new):
    """The difference of two TLG5 pictures of the same size: for every plane of the new picture, (new - original) byte by byte.
    Where the pictures agree this is 0, so only the NEW work (text, redrawn parts) is stored, and the stored numbers mean nothing
    without the player's own picture. (The TLG5 filter is a sum of differences, so the difference of the filtered planes is the filtered
    difference of the pixels.) A plane the original does not have (an added alpha channel) counts as zeros."""
    ocolors, w, h, _, orows = orig
    parts = []
    for c in range(new[0]):
        nplane = b''.join(new[4][c])
        oplane = b''.join(orows[c]) if c < ocolors else bytes(len(nplane))
        parts.append(sub8(nplane, oplane))
    return b''.join(parts)


def _tlg_apply(orig, head, payload):
    """head: {'c': colors, 'bh': blockheight} of the new picture. Returns the bytes of the new TLG5 file."""
    ocolors, w, h, _, orows = orig
    ncolors = head['c']
    if len(payload) != ncolors * w * h:
        raise DeltaError('diferență de imagine nevalidă')
    rows = []
    for c in range(ncolors):
        oplane = b''.join(orows[c]) if c < ocolors else bytes(w * h)
        plane = add8(payload[c * w * h:(c + 1) * w * h], oplane)
        rows.append([plane[y * w:(y + 1) * w] for y in range(h)])
    return tlg_build(ncolors, w, h, head['bh'], rows)


# ------------------------------------------------------------------------------------------------------------------ text
def _decode_text(b):
    if b[:2] == b'\xff\xfe':
        return b[2:].decode('utf-16-le'), 'u16'
    return b.decode('cp932'), 'cp932'


def _encode_text(s, enc):
    return (b'\xff\xfe' + s.encode('utf-16-le')) if enc == 'u16' else s.encode('cp932')


def _text_ops(orig_text, new_text):
    o, n = LINES.findall(orig_text), LINES.findall(new_text)
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, o, n, autojunk=False).get_opcodes():
        if tag == 'equal':
            ops.append([0, i1, i2])
        elif tag in ('replace', 'insert'):
            ops.append([1, ''.join(n[j1:j2])])
    return ops


def _text_apply(orig_bytes, ops, oenc, nenc):
    o = LINES.findall(_decode_text(orig_bytes)[0])
    out = []
    for op in ops:
        if op[0] == 0:
            out.extend(o[op[1]:op[2]])
        else:
            out.append(op[1])
    return _encode_text(''.join(out), nenc)


def _bin_ops(orig, new):
    a = 0
    m = min(len(orig), len(new))
    while a < m and orig[a] == new[a]:
        a += 1
    z = 0
    while z < m - a and orig[len(orig) - 1 - z] == new[len(new) - 1 - z]:
        z += 1
    return a, z, new[a:len(new) - z]


# ------------------------------------------------------------------------------------------------------------------ game files
class Game:
    """The archives of a game folder (not the patches): finds an entry by its file name and reads it."""

    def __init__(self, folder, extra=()):
        self.folder = Path(folder)
        self.extra = [Path(x) for x in extra]
        self._xp3 = {}
        self.names = sorted(p.name for p in self.folder.iterdir() if p.is_file() and p.suffix.lower() == '.xp3' and not p.name.lower().startswith('patch'))

    def archive(self, name):
        if name not in self._xp3:
            p = self.folder / name
            if not p.is_file():
                raise SourceMissing('Lipsește %s din folderul jocului.' % name)
            self._xp3[name] = Xp3(p)
        return self._xp3[name]

    def read(self, src):
        x = self.archive(src['a'])
        if src['n'] not in x.entries:
            raise SourceMissing('În %s nu există %s.' % (src['a'], src['n']))
        data = x.read(src['n'])
        if sha(data) != src['h']:
            raise SourceMismatch('%s din %s nu este la fel ca în versiunea jocului pentru care e făcut patch-ul.' % (src['n'], src['a']))
        return data

    def find(self, base):
        """[(archive, entry name)] of every entry whose file name (without folders) is `base`."""
        hits = []
        for a in self.names:
            try:
                x = self.archive(a)
            except DeltaError:
                continue
            hits += [(a, n) for n in x.entries if n.split('/')[-1] == base]
        return hits

    def extra_file(self, base):
        for d in self.extra:
            p = d / base
            if p.is_file():
                return p.read_bytes()
        return None


# ------------------------------------------------------------------------------------------------------------------ make
def _make_entry(name, flags, new, game, say):
    """(header dict, blob bytes, note) for one entry of the patch."""
    base = {'n': name, 'f': flags, 'z': len(new), 'h': sha(new)}
    cands = []
    for a, n in game.find(name):
        cands.append(({'a': a, 'n': n}, None))
    extra = game.extra_file(name)
    if extra is not None and not cands:
        cands.append(({'a': '', 'n': name, 'x': True}, extra))
    best = None
    for src, data in cands[:4]:
        if data is None:
            data = game.archive(src['a']).read(src['n'])
        src = dict(src, h=sha(data))
        for kind, meta, blob in _attempts(name, data, new):
            # a text or picture difference beats a plain binary one; among equals the smaller wins
            key = (kind == 'bin', len(zlib.compress(blob, 6)))
            if best is None or key < best[3]:
                best = (kind, dict(meta, src=src), blob, key)
    whole = zlib.compress(new, 9)
    if best is not None:
        packed = zlib.compress(best[2], 9)
        # a picture or a script that has an original is ALWAYS stored as a difference, however big: that is what keeps the game's own
        # material out of the file. Only a plain binary difference has to be clearly smaller than the whole file to be worth it.
        if best[0] in ('text', 'tlg') or (len(new) >= 4096 and len(packed) < 0.85 * len(whole)):
            return dict(base, k=best[0], **best[1]), packed, 'diferență'
    return dict(base, k='raw'), whole, 'nou'


def _attempts(name, orig, new):
    low = name.lower()
    if low.endswith('.tlg'):
        try:
            o, n = tlg_rows(orig), tlg_rows(new)
            if o[1:3] == n[1:3]:
                payload = _tlg_diff(o, n)
                head = {'c': n[0], 'bh': n[3]}
                if _tlg_apply(o, head, payload) == new:
                    yield 'tlg', head, payload
        except (DeltaError, struct.error, IndexError, ValueError):
            pass
    else:
        try:
            ot, oe = _decode_text(orig)
            nt, ne = _decode_text(new)
            if _encode_text(nt, ne) == new:
                ops = _text_ops(ot, nt)
                if _text_apply(orig, ops, oe, ne) == new:
                    yield 'text', {'oe': oe, 'ne': ne}, json.dumps(ops, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        except (UnicodeError, ValueError):
            pass
    a, z, mid = _bin_ops(orig, new)
    yield 'bin', {'a': a, 'z2': z}, mid


def make_delta(patch_path, game_folder, extra=(), say=None):
    """Delta of one patch archive against the game folder -> (bytes of the .fsd, report). `extra`: folders with original files (by name)
    for entries whose original is not in the game folder you have here (e.g. the pictures taken out of bgimage.xp3)."""
    say = say or (lambda *_: None)
    patch_path = Path(patch_path)
    px = Xp3(patch_path)
    game = Game(game_folder, extra)
    entries, blobs, pos = [], [], 0
    report = {'file': patch_path.name, 'entries': [], 'kinds': {}, 'raw': []}
    sources = set()
    for name in px.entries:
        e = px.entries[name]
        new = px.read(name)
        h, blob, note = _make_entry(name, e['flags'], new, game, say)
        h['o'], h['l'] = pos, len(blob)
        pos += len(blob)
        blobs.append(blob)
        entries.append(h)
        if 'src' in h and h['src'].get('a'):
            sources.add(h['src']['a'])
        report['kinds'][h['k']] = report['kinds'].get(h['k'], 0) + 1
        if h['k'] == 'raw':
            report['raw'].append(name)
        report['entries'].append((name, h['k'], len(new), len(blob)))
        say('  %-34s %-5s %9d -> %8d' % (name, h['k'], len(new), len(blob)))
    blob = b''.join(blobs)
    built = build_xp3([(n, px.read(n), px.entries[n]['flags']) for n in px.entries])
    header = {'v': 1, 'file': patch_path.name, 'size': len(built), 'blob': sha(blob), 'sources': sorted(sources), 'entries': entries}
    hb = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    out = FSD_MAGIC + struct.pack('<I', len(hb)) + hb + blob
    report['bytes'] = len(out)
    # Japanese characters left in the NEW lines of a script would be game text that went into the file: list them for a look
    jp = re.compile('[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]')
    report['japanese'] = {}
    for h in entries:
        if h['k'] in ('text', 'raw') and h['n'].lower().endswith(('.ks', '.tjs', '.txt', '.fcf', '.csv')):
            payload = zlib.decompress(blob[h['o']:h['o'] + h['l']])
            if h['k'] == 'text':
                lines = [op[1] for op in json.loads(payload.decode('utf-8')) if op[0] == 1]
            else:
                try:
                    lines = [_decode_text(payload)[0]]
                except (UnicodeError, ValueError):
                    lines = []
            n = sum(1 for t in lines for ln in t.split('\n') if jp.search(ln))
            if n:
                report['japanese'][h['n']] = n
    report['patch_bytes'] = patch_path.stat().st_size
    return out, report


# ------------------------------------------------------------------------------------------------------------------ apply
def read_header(data):
    """The header of a .fsd (a dict), after checking the container and its checksum. Raises DeltaError."""
    if data[:4] != FSD_MAGIC or len(data) < 8:
        raise DeltaError('Fișierul de diferențe nu este valid.')
    n = struct.unpack_from('<I', data, 4)[0]
    try:
        header = json.loads(data[8:8 + n].decode('utf-8'))
    except ValueError:
        raise DeltaError('Fișierul de diferențe este deteriorat (antet).')
    if sha(data[8 + n:]) != header.get('blob'):
        raise DeltaError('Fișierul de diferențe este deteriorat (suma de control).')
    return header


def expected_entries(header):
    """{name: sha256 of the finished entry}: what the finished patch archive has to hold."""
    return {e['n']: e['h'] for e in header['entries']}


def build_from_delta(data, game_folder, progress=None):
    """Applies a .fsd to the player's game folder -> (bytes of the finished patch archive, header). Every entry is checked against the
    checksum made when the delta was created, so the result is exactly the patch that was meant, or an error."""
    header = read_header(data)
    blob = memoryview(data)[8 + struct.unpack_from('<I', data, 4)[0]:]
    game = Game(game_folder)
    files = []
    total = len(header['entries'])
    for i, e in enumerate(header['entries']):
        if progress:
            progress(i, total, e['n'])
        payload = zlib.decompress(bytes(blob[e['o']:e['o'] + e['l']]))
        if e['k'] == 'raw':
            new = payload
        else:
            orig = game.read(e['src'])
            if e['k'] == 'text':
                new = _text_apply(orig, json.loads(payload.decode('utf-8')), e['oe'], e['ne'])
            elif e['k'] == 'tlg':
                new = _tlg_apply(tlg_rows(orig), e, payload)
            else:
                new = orig[:e['a']] + payload + (orig[len(orig) - e['z2']:] if e['z2'] else b'')
        if sha(new) != e['h']:
            raise DeltaError('Rezultatul pentru %s nu se potrivește cu patch-ul (%s).' % (e['n'], 'fișierele jocului sunt altele decât cele așteptate'))
        files.append((e['n'], new, e['f']))
    if progress:
        progress(total, total, '')
    return build_xp3(files), header
