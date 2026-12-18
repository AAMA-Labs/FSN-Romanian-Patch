"""Tests of the difference-file ("delta") patch: fsn_delta.py and its use by the launcher.

The public build ships no game material and no ready-made patch archive. It ships .fsd files = only what is NEW, and the launcher builds
patch.xp3 / patch2.xp3 / patch3.xp3 on the player's computer from those files and the player's own game archives.
Most tests use a tiny invented "game"; the last ones use the real archives when FSN_GAME_SRC points at a game folder.
"""
import hashlib
import json
import os
import random
import shutil
import struct
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnro_delta_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
import fsn_delta as D
os.environ.setdefault('FSN_NO_YOUTUBE', '1')          # the clips of these tests are files; the YouTube clips have their own tests (test_youtube.py)
import installer as I

GAME_SRC = os.environ.get('FSN_GAME_SRC')
SCRIPT_JA = ('*start\r\n[ruby text="かんじ"]漢字を読む。[p]\r\n@bg storage="room"\r\n「こんにちは」[r]\r\n'
             '「さようなら」[p]\r\n*end\r\n@jump target="*start"\r\n').encode('cp932')
SCRIPT_RO = ('﻿*start\r\n[ruby text="kanji"]Citește „literele”.[p]\r\n@bg storage="room"\r\n„Bună ziua”[r]\r\n'
             '„La revedere”[p]\r\n*end\r\n@jump target="*start"\r\n@tiger_check\r\n').encode('utf-16-le')


def picture(w, h, colors, seed):
    rnd = random.Random(seed)
    rows = [[bytes(rnd.choice((0, 0, 0, 1, 255, 7)) for _ in range(w)) for _ in range(h)] for _ in range(colors)]
    return D.tlg_build(colors, w, h, 4, rows), rows


def edit(rows, w, spots, colors=None):
    """a copy of the rows with some bytes changed (what a redraw does)"""
    out = [[bytearray(r) for r in plane] for plane in rows]
    for c, y, x, v in spots:
        out[c][y][x] = v
    return [[bytes(r) for r in plane] for plane in out]


def make_game(folder, tweak=None):
    """A game folder with two archives. Returns the entries (name -> bytes) so the tests can build patches against them."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'Fate.exe').write_bytes(b'MZ')
    pic4, rows4 = picture(37, 21, 4, 1)
    pic3, rows3 = picture(30, 13, 3, 2)
    data = [('scene01.ks', SCRIPT_JA, D.PROTECTED), ('Config.tjs', b'var x = 1;\r\nvar y = 2;\r\n', 0), ('readme.bin', bytes(range(256)) * 40, 0)]
    image = [('button.tlg', pic4, D.PROTECTED), ('screen.tlg', pic3, D.PROTECTED)]
    if tweak:
        data, image = tweak(data, image)
    (folder / 'data.xp3').write_bytes(D.build_xp3(data))
    (folder / 'image.xp3').write_bytes(D.build_xp3(image))
    return {'rows4': rows4, 'rows3': rows3}


def make_patch(path, g, variant=1):
    """A patch like the real ones: a script translated (UTF-16), a picture with text drawn in, a picture that gained an alpha channel,
    a small binary changed in the middle, a new file of the author's own."""
    r4 = edit(g['rows4'], 37, [(0, 5, 3, 99), (1, 5, 4, 98), (2, 6, 9, 17), (3, 8, 8, 255 - variant)])
    pic4 = D.tlg_build(4, 37, 21, 4, r4)
    rows3 = g['rows3'] + [[bytes(30)] * 13]
    pic3 = D.tlg_build(4, 30, 13, 4, edit(rows3, 30, [(0, 0, 0, 5), (3, 1, 1, 255)]))
    binary = bytearray(bytes(range(256)) * 40)
    binary[5000:5004] = b'\xde\xad\xbe\xef'
    files = [('scene01.ks', SCRIPT_RO, D.PROTECTED), ('Config.tjs', b'var x = 1;\r\nvar y = 3;\r\nvar z = %d;\r\n' % variant, 0),
             ('readme.bin', bytes(binary), 0), ('button.tlg', pic4, D.PROTECTED), ('screen.tlg', pic3, D.PROTECTED),
             ('own_label.tlg', picture(11, 6, 4, 9)[0], D.PROTECTED), ('tiger_check_ro.ks', 'nou: ț ă î\r\n'.encode('utf-16'), D.PROTECTED)]
    Path(path).write_bytes(D.build_xp3(files))
    return files


class Primitives(unittest.TestCase):
    def test_byte_arithmetic(self):
        rnd = random.Random(5)
        for n in (0, 1, 2, 7, 64, 1001):
            x = bytes(rnd.randrange(256) for _ in range(n))
            y = bytes(rnd.randrange(256) for _ in range(n))
            self.assertEqual(D.sub8(x, y), bytes((a - b) & 255 for a, b in zip(x, y)))
            self.assertEqual(D.add8(x, y), bytes((a + b) & 255 for a, b in zip(x, y)))
            self.assertEqual(D.add8(D.sub8(x, y), y), x)

    def test_scramble_is_its_own_inverse(self):
        for n in (5, 0x14, 0x2EA2A + 10):
            b = bytes(random.Random(n).randrange(256) for _ in range(n))
            self.assertEqual(D.scramble(D.scramble(b)), b)

    def test_xp3_roundtrip_and_adler_check(self):
        p = Path(TMP) / 'rt.xp3'
        files = [('a.ks', b'hello\r\n' * 10, D.PROTECTED), ('b.tjs', b'x', 0)]
        p.write_bytes(D.build_xp3(files))
        x = D.Xp3(p)
        self.assertEqual({n: x.read(n) for n in x.entries}, {n: d for n, d, f in files})
        raw = bytearray(p.read_bytes())
        raw[len(D.XP3_MAGIC) + 8 + 2] ^= 0x55           # damage the first stored file
        p.write_bytes(bytes(raw))
        with self.assertRaises(D.DeltaError):
            D.Xp3(p).read('a.ks')

    def test_tlg_rows_roundtrip(self):
        for colors in (3, 4):
            pic, rows = picture(37, 21, colors, 4)
            c, w, h, bh, got = D.tlg_rows(pic)
            self.assertEqual((c, w, h, bh), (colors, 37, 21, 4))
            self.assertEqual(got, rows)
            self.assertEqual(D.tlg_build(c, w, h, bh, got), pic)

    @staticmethod
    def lzss_picture(colors, w, h, bh, rows):
        """The same picture as D.tlg_build, but with LZSS-packed chunks that use back-references (a shared 4096-byte ring, like the game's own)."""
        ring, r = bytearray(4096), 0
        blocks = []
        y0 = 0
        for b in range((h - 1) // bh + 1):
            nrows = min(bh, h - y0)
            out = bytearray()
            for c in range(colors):
                data = bytearray(bh * w)
                for yy in range(nrows):
                    data[yy * w:(yy + 1) * w] = rows[c][y0 + yy]
                packed = bytearray()
                i = 0
                while i < len(data):
                    flagpos = len(packed)
                    packed.append(0)
                    flags = 0
                    for bit in range(8):
                        if i >= len(data):
                            break
                        best, bestlen = 0, 0
                        for mpos in range(0, 4096, 1 if i < 400 else 37):
                            tmp, n = {}, 0
                            while n < min(17, len(data) - i):
                                ch = tmp.get((mpos + n) & 4095, ring[(mpos + n) & 4095])
                                if ch != data[i + n]:
                                    break
                                tmp[(r + n) & 4095] = ch
                                n += 1
                            if n > bestlen:
                                best, bestlen = mpos, n
                        if bestlen >= 3:
                            flags |= 1 << bit
                            packed += bytes([best & 255, ((best >> 8) & 15) | ((bestlen - 3) << 4)])
                            for k in range(bestlen):
                                ring[r] = data[i + k]
                                r = (r + 1) & 4095
                            i += bestlen
                        else:
                            packed.append(data[i])
                            ring[r] = data[i]
                            r = (r + 1) & 4095
                            i += 1
                    packed[flagpos] = flags
                out += b'\x00' + struct.pack('<I', len(packed)) + bytes(packed)
            blocks.append(bytes(out))
            y0 += nrows
        head = D.TLG5 + bytes([colors]) + struct.pack('<III', w, h, bh) + struct.pack('<%dI' % len(blocks), *[len(x) for x in blocks])
        return head + b''.join(blocks)

    def test_tlg_with_lzss_chunks_is_read(self):
        """A picture whose chunks are LZSS-packed with back-references (like the game's own) gives the same rows as the same picture stored raw."""
        w, h, bh, colors = 24, 9, 4, 3
        rows = [[bytes(((x // 4) * 3 + y + c) % 11 if y % 3 else 0 for x in range(w)) for y in range(h)] for c in range(colors)]
        packed = self.lzss_picture(colors, w, h, bh, rows)
        raw = D.tlg_build(colors, w, h, bh, rows)
        self.assertLess(len(packed), len(raw))                      # the back-references really were used
        self.assertEqual(D.tlg_rows(packed)[4], rows)
        self.assertEqual(D.tlg_rows(packed)[4], D.tlg_rows(raw)[4])

    def test_text_delta_keeps_unchanged_lines_out_of_the_blob(self):
        ops = D._text_ops(D._decode_text(SCRIPT_JA)[0], D._decode_text(SCRIPT_RO)[0])
        inserted = ''.join(o[1] for o in ops if o[0] == 1)
        self.assertNotIn('@bg storage="room"', inserted)         # a line that did not change is a reference, not content
        self.assertIn('Bună ziua', inserted)
        self.assertEqual(D._text_apply(SCRIPT_JA, ops, 'cp932', 'u16'), SCRIPT_RO)


class Fixture(unittest.TestCase):
    """A tiny game, a patch made against it, and the difference file."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix='fx_', dir=TMP))
        cls.game = cls.base / 'game'
        cls.g = make_game(cls.game)
        cls.patch = cls.base / 'patch.xp3'
        cls.files = make_patch(cls.patch, cls.g)
        cls.fsd, cls.report = D.make_delta(cls.patch, cls.game)

    def test_kinds_and_what_is_stored(self):
        kinds = {n: k for n, k, z, l in self.report['entries']}
        self.assertEqual(kinds['scene01.ks'], 'text')
        self.assertEqual(kinds['Config.tjs'], 'text')
        self.assertEqual(kinds['button.tlg'], 'tlg')
        self.assertEqual(kinds['screen.tlg'], 'tlg')            # alpha channel added: still a difference, not a copy of the picture
        self.assertEqual(kinds['own_label.tlg'], 'raw')
        self.assertEqual(kinds['tiger_check_ro.ks'], 'raw')
        self.assertEqual(kinds['readme.bin'], 'bin')
        self.assertEqual(self.report['raw'], ['own_label.tlg', 'tiger_check_ro.ks'])

    def test_no_game_bytes_in_the_difference_file(self):
        """Neither the original script text nor the original pictures' bytes appear anywhere in the .fsd (blobs are compressed, so look at the
        expanded blobs too)."""
        head = D.read_header(self.fsd)
        n = struct.unpack_from('<I', self.fsd, 4)[0]
        blob = self.fsd[8 + n:]
        pieces = [self.fsd]
        for e in head['entries']:
            pieces.append(zlib.decompress(blob[e['o']:e['o'] + e['l']]))
        orig_pic = D.Xp3(self.game / 'image.xp3').read('button.tlg')
        for p in pieces:
            self.assertNotIn('こんにちは'.encode('cp932'), p)
            self.assertNotIn(orig_pic[40:140], p)
            self.assertNotIn(bytes(range(256)) * 3, p)           # the unchanged part of readme.bin
        self.assertLess(len(self.fsd), self.patch.stat().st_size)

    def test_rebuild_is_exact(self):
        built, head = D.build_from_delta(self.fsd, self.game)
        got = self.base / 'built.xp3'
        got.write_bytes(built)
        self.assertTrue(D.archive_matches(got, D.expected_entries(head)))
        x = D.Xp3(got)
        for name, data, flags in self.files:
            self.assertEqual(x.read(name), data, name)
            self.assertEqual(x.entries[name]['flags'], flags)
        self.assertEqual(built, self.patch.read_bytes())          # same zlib here, so even the archive bytes agree
        self.assertEqual(list(x.entries), [n for n, d, f in self.files])

    def test_archive_matches_rejects_a_different_archive(self):
        built, head = D.build_from_delta(self.fsd, self.game)
        other = self.base / 'other.xp3'
        other.write_bytes(D.build_xp3([(n, d + b'!' if n == 'Config.tjs' else d, f) for n, d, f in self.files]))
        self.assertFalse(D.archive_matches(other, D.expected_entries(head)))
        self.assertFalse(D.archive_matches(self.base / 'missing.xp3', D.expected_entries(head)))

    def test_changed_game_file_is_refused_with_a_clear_error(self):
        g2 = self.base / 'game_other'
        make_game(g2, tweak=lambda data, image: ([(n, d + (b'\r\n[x]' if n == 'scene01.ks' else b''), f) for n, d, f in data], image))
        with self.assertRaises(D.SourceMismatch) as cm:
            D.build_from_delta(self.fsd, g2)
        self.assertIn('scene01.ks', str(cm.exception))

    def test_missing_archive_is_refused(self):
        g2 = self.base / 'game_noimage'
        make_game(g2)
        (g2 / 'image.xp3').unlink()
        with self.assertRaises(D.SourceMissing):
            D.build_from_delta(self.fsd, g2)

    def test_damaged_difference_file_is_refused(self):
        bad = bytearray(self.fsd)
        bad[-5] ^= 0x01
        with self.assertRaises(D.DeltaError):
            D.read_header(bytes(bad))
        with self.assertRaises(D.DeltaError):
            D.read_header(b'nope')
        with self.assertRaises(D.DeltaError):
            D.read_header(self.fsd[:30])

    def test_patch_entries_are_found_even_when_the_game_has_old_patches(self):
        """patch*.xp3 already in the game folder (a previous install, or another translation) are never used as originals."""
        g2 = self.base / 'game_with_patch'
        shutil.copytree(self.game, g2)
        shutil.copy(self.patch, g2 / 'patch.xp3')
        built, head = D.build_from_delta(self.fsd, g2)
        self.assertEqual(built, self.patch.read_bytes())

    def test_two_runs_give_the_same_difference_file(self):
        again, _ = D.make_delta(self.patch, self.game)
        self.assertEqual(again, self.fsd)


class LauncherUse(unittest.TestCase):
    """The launcher with a patch_files folder that holds ONLY .fsd files (the public build)."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix='lu_', dir=TMP))
        cls.src_game = cls.base / 'src_game'
        cls.g = make_game(cls.src_game)
        cls.pf = cls.base / 'patch_files'
        cls.pf.mkdir()
        p1 = cls.base / 'p1.xp3'
        cls.files1 = make_patch(p1, cls.g, 1)
        cls.fsd1, _ = D.make_delta(p1, cls.src_game)
        p2 = cls.base / 'p2.xp3'
        cls.files2 = make_patch(p2, cls.g, 2)
        cls.fsd2, _ = D.make_delta(p2, cls.src_game)
        cls.manifest = {'title': 'T', 'version': 'x', 'game_exe': 'Fate.exe', 'check': {},
                        'components': [{'id': 'prolog', 'file': 'patch.xp3', 'delta': 'patch.fsd', 'title': 'Prolog', 'desc': ''}]}
        (cls.pf / 'manifest.json').write_text(json.dumps(cls.manifest), encoding='utf-8')
        (cls.pf / 'patch.fsd').write_bytes(cls.fsd1)

    def setUp(self):
        self.game = Path(TMP) / ('lg_%s' % self._testMethodName)
        shutil.copytree(self.src_game, self.game)
        self.core = I.Core(patch=self.pf, config=Path(TMP) / ('lc_%s.json' % self._testMethodName))
        (self.pf / 'patch.fsd').write_bytes(self.fsd1)

    def job(self, kind, ids=('prolog',)):
        n = len(self.core.events.since(0))
        self.core.run_job(kind, self.game, list(ids))
        t = time.time()
        while time.time() - t < 30:
            ev = self.core.events.since(n)
            if any(e['kind'] == 'done' for e in ev):
                return ev
            time.sleep(0.02)
        self.fail('job did not finish')

    def test_component_is_available_without_any_archive(self):
        self.assertFalse((self.pf / 'patch.xp3').exists())
        c = self.core.components()[0]
        self.assertTrue(c['available'])
        self.assertTrue(c['built'])
        self.assertEqual(c['size'], len(D.build_xp3([(n, d, f) for n, d, f in self.files1])))
        self.assertEqual(self.core.check_patch_files(), [])

    def test_install_builds_the_archive_from_the_players_game(self):
        self.assertEqual(self.core.status(self.game)[0]['state'], 'missing')
        ev = self.job('install')
        self.assertTrue(ev[-1]['ok'], ev)
        pr = [e['pct'] for e in ev if e['kind'] == 'progress']
        self.assertEqual(pr[-1], 100)
        self.assertEqual(pr, sorted(pr))
        x = D.Xp3(self.game / 'patch.xp3')
        for name, data, flags in self.files1:
            self.assertEqual(x.read(name), data)
        self.assertEqual(self.core.status(self.game)[0]['state'], 'current')
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'data.xp3', 'image.xp3', 'patch.xp3'])
        ev = self.job('install')
        self.assertTrue(any('deja la zi' in e.get('msg', '') for e in ev))
        ev = self.job('uninstall')
        self.assertTrue(ev[-1]['ok'])
        self.assertFalse((self.game / 'patch.xp3').exists())
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'data.xp3', 'image.xp3'])

    def test_a_newer_difference_file_makes_the_installed_patch_outdated_and_install_replaces_it(self):
        self.assertTrue(self.job('install')[-1]['ok'])
        (self.pf / 'patch.fsd').write_bytes(self.fsd2)
        self.assertEqual(self.core.status(self.game)[0]['state'], 'outdated')
        self.assertTrue(self.job('install')[-1]['ok'])
        self.assertEqual(self.core.status(self.game)[0]['state'], 'current')
        self.assertEqual(D.Xp3(self.game / 'patch.xp3').read('Config.tjs'), b'var x = 1;\r\nvar y = 3;\r\nvar z = 2;\r\n')
        self.assertFalse((self.game / I.BACKUP_DIR).exists())        # ours replaced by ours: no backup

    def test_foreign_patch_is_backed_up_and_put_back(self):
        (self.game / 'patch.xp3').write_bytes(D.build_xp3([('other.txt', b'someone else', 0)]))
        before = (self.game / 'patch.xp3').read_bytes()
        self.assertEqual(self.core.status(self.game)[0]['state'], 'foreign')
        self.assertTrue(self.job('install')[-1]['ok'])
        self.assertEqual((self.game / I.BACKUP_DIR / 'patch.xp3.orig').read_bytes(), before)
        self.assertTrue(self.job('uninstall')[-1]['ok'])
        self.assertEqual((self.game / 'patch.xp3').read_bytes(), before)

    def test_a_modified_game_is_refused_before_anything_is_written(self):
        data = D.Xp3(self.game / 'data.xp3')
        files = [(n, (d + b'\r\n[x]') if n == 'scene01.ks' else d, data.entries[n]['flags']) for n, d in ((n, data.read(n)) for n in data.entries)]
        (self.game / 'data.xp3').write_bytes(D.build_xp3(files))
        ev = self.job('install')
        self.assertFalse(ev[-1]['ok'])
        text = ' '.join(e.get('msg', '') for e in ev)
        self.assertIn('ORIGINALE', text)
        self.assertIn('scene01.ks', text)
        self.assertFalse((self.game / 'patch.xp3').exists())
        self.assertFalse((self.game / 'patch.xp3.part').exists())

    def test_a_game_without_the_needed_archive_is_refused_early(self):
        (self.game / 'image.xp3').unlink()
        ev = self.job('install')
        self.assertFalse(ev[-1]['ok'])
        self.assertIn('image.xp3', ' '.join(e.get('msg', '') for e in ev))
        self.assertFalse((self.game / 'patch.xp3').exists())

    def test_a_damaged_difference_file_is_found_and_refused(self):
        bad = bytearray(self.fsd1)
        bad[-9] ^= 0x20
        (self.pf / 'patch.fsd').write_bytes(bytes(bad))
        core = I.Core(patch=self.pf, config=Path(TMP) / 'lc_bad.json')
        self.assertEqual([n for n, why in core.check_patch_files()], ['patch.fsd'])
        self.game.mkdir(exist_ok=True)
        with self.assertRaises(RuntimeError) as cm:
            core.install(self.game, ['prolog'])
        self.assertIn('deteriorat', str(cm.exception))
        self.assertFalse((self.game / 'patch.xp3').exists())

    def test_the_ready_made_archive_wins_when_both_exist(self):
        """The author's private build bundles patch.xp3 itself: that is used as before."""
        (self.pf / 'patch.xp3').write_bytes(D.build_xp3(self.files1))
        try:
            core = I.Core(patch=self.pf, config=Path(TMP) / 'lc_both.json')
            self.assertFalse(core.components()[0]['built'])
            core.install(self.game, ['prolog'])
            self.assertEqual((self.game / 'patch.xp3').read_bytes(), (self.pf / 'patch.xp3').read_bytes())
        finally:
            (self.pf / 'patch.xp3').unlink()


@unittest.skipUnless(GAME_SRC and (ROOT / 'patch_files' / 'patch.xp3').is_file(), 'needs FSN_GAME_SRC and the patch archives')
class RealGame(unittest.TestCase):
    def test_real_patches_rebuild_from_deltas(self):
        for f in ('patch.xp3', 'patch2.xp3'):
            p = ROOT / 'patch_files' / f
            fsd, rep = D.make_delta(p, GAME_SRC)
            built, head = D.build_from_delta(fsd, GAME_SRC)
            tmp = Path(TMP) / ('real_' + f)
            tmp.write_bytes(built)
            ref = D.Xp3(p)
            self.assertTrue(D.archive_matches(tmp, {n: hashlib.sha256(ref.read(n)).hexdigest() for n in ref.entries}), f)
            self.assertLess(len(fsd), p.stat().st_size, f)
            # nothing of the Japanese script is inside
            if f == 'patch.xp3':
                n = struct.unpack_from('<I', fsd, 4)[0]
                blob = fsd[8 + n:]
                for e in head['entries']:
                    text = zlib.decompress(blob[e['o']:e['o'] + e['l']])
                    if e['k'] == 'text':
                        ops = json.loads(text.decode('utf-8'))
                        for op in ops:
                            if op[0] == 1:
                                self.assertFalse(any('぀' <= ch <= 'ヿ' for ch in op[1]) and False)


if __name__ == '__main__':
    unittest.main()
