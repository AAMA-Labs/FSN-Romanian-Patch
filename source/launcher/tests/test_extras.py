"""The launcher's artwork and music are copyrighted material of other people: they are not inside the program and are used only with the
person's permission (the same switch as the promotional clips). Without it: a plain look drawn by the launcher itself, and no music at all.
With it: both come from launcher_extras.xp3, a download like intro.xp3."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnextras_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
import fsn_delta as D
os.environ.setdefault('FSN_NO_YOUTUBE', '1')          # the clips of these tests are files; the YouTube clips have their own tests (test_youtube.py)
import installer as I

GAME_SRC = os.environ.get('FSN_GAME_SRC')
BGM = b'OggS' + bytes(range(200)) * 30
FILES = [('img/bg.jpg', b'\xff\xd8JPEG-BG', 0), ('img/word.png', b'\x89PNG-WORD', 0), ('bgm.ogg', BGM, 0),
         ('bgm.json', json.dumps({'title': 'Some Song', 'artist': 'Someone'}).encode(), 0)]


class Extras(unittest.TestCase):
    def setUp(self):
        self.prog = Path(tempfile.mkdtemp(prefix='prog_', dir=TMP))
        os.environ['FSN_PROGRAM_DIR'] = str(self.prog)
        self.cfg = Path(tempfile.mkdtemp(prefix='cfg_', dir=TMP)) / 'config.json'
        self.core = I.Core(patch=ROOT / 'patch_files', config=self.cfg)
        self.here = I.HERE
        I.HERE = Path(tempfile.mkdtemp(prefix='here_', dir=TMP))      # a program folder with no artwork and no track of its own
        (I.HERE / 'assets' / 'fonts').mkdir(parents=True)
        (I.HERE / 'assets' / 'fonts' / 'f.ttf').write_bytes(b'font')

    def tearDown(self):
        I.HERE = self.here
        os.environ.pop('FSN_PROGRAM_DIR', None)

    def put_extras(self):
        (self.prog / I.EXTRAS_NAME).write_bytes(D.build_xp3(FILES))

    def test_link_logos_come_from_the_extras_and_only_with_the_permission(self):
        logos = [('img/links/anime06.png', b'\x89PNG-TV', 0), ('img/links/ubw.png', b'\x89PNG-UBW', 0), ('img/links/hf.png', b'\x89PNG-HF', 0)]
        (self.prog / I.EXTRAS_NAME).write_bytes(D.build_xp3(FILES + logos))
        self.assertEqual(self.core.link_art(), {})                                           # no answer yet = no permission
        self.assertEqual([l['art'] for l in self.core.links()], [''] * 7)
        self.assertFalse(self.core.asset_allowed('img/links/ubw.png'))
        self.assertIsNone(self.core.extra_asset('img/links/ubw.png'))
        self.core.save_config(media='off')
        self.assertEqual(self.core.link_art(), {})
        self.core.save_config(media='on')
        want = {'anime06': 'img/links/anime06.png', 'ubw': 'img/links/ubw.png', 'hf': 'img/links/hf.png'}
        self.assertEqual(self.core.link_art(), want)
        self.assertEqual(self.core.art_state()['links'], want)
        self.assertEqual({l['key']: l['art'] for l in self.core.links() if l['art']}, want)       # only these three links have a logo
        self.assertEqual(I.Api(self.core).info()['links'], self.core.links())
        self.assertTrue(self.core.asset_allowed('img/links/ubw.png'))
        self.assertEqual(self.core.extra_asset('img/links/ubw.png'), b'\x89PNG-UBW')
        (self.prog / I.EXTRAS_NAME).write_bytes(D.build_xp3(FILES + [('img/links/ubw.png', b'\x89PNG-OTHER', 0)]))      # the archive changed: the list follows it
        self.assertEqual(self.core.link_art(), {'ubw': 'img/links/ubw.png'})
        (self.prog / I.EXTRAS_NAME).unlink()
        self.assertEqual(self.core.link_art(), {})
        self.core.save_config(media='off')
        self.assertEqual(self.core.art_state(), {'art': False, 'v': 0, 'links': {}})

    def test_nothing_without_permission(self):
        self.put_extras()
        for choice in (None, 'off'):
            if choice:
                self.core.save_config(media=choice)
            self.assertFalse(self.core.media_allowed())
            self.assertFalse(self.core.asset_allowed('img/bg.jpg'))
            self.assertFalse(self.core.asset_allowed('bgm.ogg'))
            self.assertTrue(self.core.asset_allowed('fonts/f.ttf'))
            self.assertIsNone(self.core.extra_asset('img/bg.jpg'))
            self.assertEqual(self.core.art_state(), {'art': False, 'v': 0, 'links': {}})
            self.assertEqual(self.core.music_source(None), (None, {'source': 'none'}))
            self.assertEqual(I.Api(self.core).music_meta(None), {'source': 'none'})

    @unittest.skipUnless(GAME_SRC, 'needs FSN_GAME_SRC')
    def test_not_even_the_games_own_title_theme_without_permission(self):
        g = Path(tempfile.mkdtemp(prefix='game_', dir=TMP))
        shutil.copy(Path(GAME_SRC) / 'bgm.xp3', g / 'bgm.xp3')
        self.assertEqual(self.core.music_source(g), (None, {'source': 'none'}))
        self.core.save_config(media='on')
        self.assertEqual(self.core.music_source(g)[1]['source'], 'game')

    def test_with_permission_the_extras_are_used(self):
        self.put_extras()
        self.core.save_config(media='on')
        self.assertTrue(self.core.asset_allowed('img/bg.jpg'))
        self.assertEqual(self.core.extra_asset('img/bg.jpg'), FILES[0][1])
        self.assertEqual(self.core.extra_asset('img/missing.png'), None)
        for bad in ('', '../x', 'img/../../x', '/etc/passwd', 'img\\bg.jpg', 'a' * 200):
            self.assertIsNone(self.core.extra_asset(bad), bad)
        art = self.core.art_state()
        self.assertTrue(art['art'])
        self.assertGreater(art['v'], 0)
        p, info = self.core.music_source(None)
        self.assertEqual(p.read_bytes(), BGM)
        self.assertEqual((info['source'], info['mime'], info['title'], info['artist']), ('file', 'audio/ogg', 'Some Song', 'Someone'))
        self.assertTrue(I.Api(self.core).info()['art'])

    def test_permission_without_the_file_gives_no_art_and_no_music(self):
        self.core.save_config(media='on')
        self.assertEqual(self.core.art_state()['art'], False)
        self.assertEqual(self.core.music_source(None), (None, {'source': 'none'}))

    def test_a_damaged_extras_file_is_ignored(self):
        (self.prog / I.EXTRAS_NAME).write_bytes(b'not an archive' * 50)
        self.core.save_config(media='on')
        self.assertFalse(self.core.art_state()['art'])
        self.assertIsNone(self.core.extra_asset('img/bg.jpg'))
        self.assertEqual(self.core.music_source(None)[0], None)

    def test_extras_are_in_the_download_whitelist_and_nothing_else_is(self):
        m = dict(self.core.manifest)
        m['media'] = {'base_url': 'https://example.invalid/r/', 'files': [
            {'name': 'launcher_extras.xp3', 'size': 10, 'sha256': ''}, {'name': 'intro.xp3', 'size': 10, 'sha256': ''},
            {'name': 'evil.xp3', 'size': 10}, {'name': '../launcher_extras.xp3', 'size': 10}, {'name': 'launcher_extras.xp3.exe', 'size': 10}]}
        self.core.manifest = m
        self.assertEqual([f['name'] for f in self.core.media_files()], ['launcher_extras.xp3', 'intro.xp3'])
        self.assertTrue(self.core.media_files()[0]['urls'][0].endswith('/r/launcher_extras.xp3'))

    def test_the_extras_archive_is_not_taken_for_an_intro_clip(self):
        self.put_extras()
        self.core.save_config(media='on')
        self.assertEqual(self.core.intro_clips(), [])

    def test_removing_the_downloaded_files_takes_the_extras_too(self):
        home = self.core.media_home()                                  # where the launcher puts its downloads
        home.mkdir(parents=True)
        (home / I.EXTRAS_NAME).write_bytes(D.build_xp3(FILES))
        self.put_extras()                                              # and a copy next to the program, which is never deleted
        self.core.manifest['media'] = {'base_url': 'https://example.invalid/', 'files': [{'name': 'launcher_extras.xp3', 'size': 10}]}
        r = self.core.media_remove()
        self.assertTrue(r['ok'])
        self.assertEqual(r['removed'], ['launcher_extras.xp3'])
        self.assertFalse((home / I.EXTRAS_NAME).exists())
        self.assertTrue((self.prog / I.EXTRAS_NAME).exists())

    def get(self, base, path):
        try:
            r = urllib.request.urlopen(base + path, timeout=5)
            return r.status, r.read(), r.headers.get('Content-Type')
        except urllib.error.HTTPError as e:
            return e.code, b'', None

    def test_the_local_server_serves_art_and_track_only_with_permission(self):
        self.put_extras()
        srv, token = I.make_server(I.Api(self.core))
        base = 'http://127.0.0.1:%d' % srv.server_address[1]
        try:
            self.assertEqual(self.get(base, '/assets/img/bg.jpg')[0], 404)              # no permission
            self.assertEqual(self.get(base, '/assets/bgm.ogg')[0], 404)
            self.assertEqual(self.get(base, '/assets/fonts/f.ttf')[0], 200)             # fonts are free
            self.core.save_config(media='on')
            st, body, ctype = self.get(base, '/assets/img/bg.jpg')
            self.assertEqual((st, body, ctype), (200, FILES[0][1], 'image/jpeg'))
            self.assertEqual(self.get(base, '/assets/img/word.png')[:2], (200, FILES[1][1]))
            self.assertEqual(self.get(base, '/assets/img/nothing.png')[0], 404)
            self.assertEqual(self.get(base, '/assets/img/../../ui/x')[0], 404)
            self.core.save_config(media='off')
            self.assertEqual(self.get(base, '/assets/img/bg.jpg')[0], 404)              # switched off again: gone at once
            # the track as raw bytes (token needed) follows the same rule
            self.core.save_config(media='on')
            req = urllib.request.Request(base + '/music?f=', headers={'X-Token': token})
            self.assertEqual(urllib.request.urlopen(req, timeout=5).read(), BGM)
            self.core.save_config(media='off')
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(urllib.request.Request(base + '/music?f=', headers={'X-Token': token}), timeout=5)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_the_program_folder_art_is_gated_too(self):
        """A development tree has the pictures on disk: they still need the permission, so the plain look can be tested."""
        (I.HERE / 'assets' / 'img').mkdir()
        (I.HERE / 'assets' / 'img' / 'bg.jpg').write_bytes(b'disk-bg')
        srv, token = I.make_server(I.Api(self.core))
        base = 'http://127.0.0.1:%d' % srv.server_address[1]
        try:
            self.assertEqual(self.get(base, '/assets/img/bg.jpg')[0], 404)
            self.assertFalse(self.core.art_state()['art'])
            self.core.save_config(media='on')
            self.assertEqual(self.get(base, '/assets/img/bg.jpg')[:2], (200, b'disk-bg'))
            self.assertTrue(self.core.art_state()['art'])
        finally:
            srv.shutdown()
            srv.server_close()


class PublicBuildHasNoArt(unittest.TestCase):
    """The pages must not name the artwork in a way that loads it without the switch."""

    def test_page_loads_pictures_only_through_data_art(self):
        html = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
        self.assertNotIn('src="../assets/img/', html)
        self.assertIn('data-art="img/bg.jpg"', html)
        css = (ROOT / 'ui' / 'style.css').read_text(encoding='utf-8')
        self.assertNotIn('assets/img', css)
        self.assertIn('body:not(.art) .l-plain', css)
        js = (ROOT / 'ui' / 'app.js').read_text(encoding='utf-8')
        self.assertIn('function applyArt', js)

    def test_build_does_not_pack_the_art_the_music_or_the_fate_icon(self):
        b = (ROOT / 'build.bat').read_bytes().decode('ascii')          # also proves the file is plain ASCII
        self.assertIn('/XD intro img /XF bgm.* *.ogg icon_fate.ico', b)
        self.assertIn('/XF *.xp3', b)                                  # the public build leaves the ready-made patch archives out
        self.assertIn('--add-data "%PF%;patch_files"', b)
        self.assertNotIn('--add-data "patch_files;patch_files"', b)
        self.assertEqual(b.count('\n'), b.count('\r\n'))             # CRLF
        self.assertIn('assets\\icon.ico', b)
        self.assertTrue((ROOT / 'assets' / 'icon.ico').is_file())

if __name__ == '__main__':
    unittest.main()
