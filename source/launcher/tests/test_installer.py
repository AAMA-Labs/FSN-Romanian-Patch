import hashlib, json, os, shutil, subprocess, sys, tempfile, time, types, unittest, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TOOLS = os.environ.get('FSN_TOOLS')            # folder with fsn_pack.py (only to build small test archives)
GAME_SRC = os.environ.get('FSN_GAME_SRC')      # a real game folder (data.xp3, bgm.xp3) for the checks that need them
sys.path.insert(0, TOOLS) if TOOLS else None
TMP = tempfile.mkdtemp(prefix='fsnro_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault('FSN_NO_YOUTUBE', '1')          # the clips of these tests are files; the YouTube clips have their own tests (test_youtube.py)
import installer as I
import fsn_pack as P
import pack_intro as PI
from fake_locale import FakeLocale

# The public build carries no ready-made patch archives (only .fsd differences, see tests/test_delta.py) and no music file:
# the checks that install or compare those archives run in the private working copy only.
HAVE_XP3 = (ROOT / 'patch_files' / 'patch.xp3').is_file()
needs_xp3 = unittest.skipUnless(HAVE_XP3, 'needs the ready-made patch archives (not part of the public build)')
needs_music = unittest.skipUnless((ROOT / 'assets' / 'bgm.ogg').is_file(), 'needs assets/bgm.ogg (not part of the public build)')


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()



def _profile_with_clips(name):
    """An APPDATA folder whose config allows the promotional clips (for the tests that start installer.py as a separate program)."""
    a = Path(TMP) / ('appdata_' + name)
    (a / 'FSN-RO-Patch').mkdir(parents=True, exist_ok=True)
    (a / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps({'media': 'on'}), encoding='utf-8')
    return a

class T(unittest.TestCase):
    def setUp(self):
        self.game = Path(TMP) / ('game_%s' % self._testMethodName)
        self.game.mkdir()
        (self.game / 'Fate.exe').write_bytes(b'MZ')
        self.core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / ('cfg_%s.json' % self._testMethodName))

    def run_job(self, kind, ids=('prolog', 'ui')):
        n = len(self.core.events.since(0))
        self.core.run_job(kind, self.game, list(ids))
        t = time.time()
        while time.time() - t < 20:
            ev = self.core.events.since(n)
            if any(e['kind'] == 'done' for e in ev):
                return ev
            time.sleep(0.02)
        self.fail('job did not finish')

    def test_check_game(self):
        self.assertFalse(self.core.check_game(Path(TMP) / 'nope')['ok'])
        empty = Path(TMP) / 'empty'; empty.mkdir(exist_ok=True)
        r = self.core.check_game(empty)
        self.assertFalse(r['ok']); self.assertIn('Fate.exe', r['reason'])
        self.assertTrue(self.core.check_game(self.game)['ok'])
        (self.game / 'FATE.EXE').write_bytes(b'x') if False else None

    @unittest.skipUnless(GAME_SRC, 'needs FSN_GAME_SRC')
    def test_data_check(self):
        shutil.copy(Path(GAME_SRC) / 'data.xp3', self.game / 'data.xp3')
        r = self.core.check_game(self.game)
        self.assertEqual(r['data'], 'verified')
        with open(self.game / 'data.xp3', 'ab') as f: f.write(b'0')
        r = self.core.check_game(self.game)
        self.assertEqual(r['data'], 'different'); self.assertTrue(r['ok']); self.assertTrue(r['notes'])

    @needs_xp3

    def test_install_uninstall_clean(self):
        st = {c['id']: c['state'] for c in self.core.status(self.game)}
        self.assertEqual(st, {'prolog': 'missing', 'ui': 'missing', 'saber': 'missing'})
        ev = self.run_job('install')
        self.assertTrue(ev[-1]['ok'], ev)
        pr = [e['pct'] for e in ev if e['kind'] == 'progress']
        self.assertEqual(pr[-1], 100); self.assertEqual(pr, sorted(pr))
        for f in ('patch.xp3', 'patch2.xp3'):
            self.assertEqual(sha(self.game / f), sha(ROOT / 'patch_files' / f))
        self.assertFalse((self.game / I.BACKUP_DIR).exists())
        self.assertEqual({c['id']: c['state'] for c in self.core.status(self.game)}, {'prolog': 'current', 'ui': 'current', 'saber': 'missing'})
        ev = self.run_job('install')                      # again: nothing to copy
        self.assertTrue(any('deja la zi' in e.get('msg', '') for e in ev))
        ev = self.run_job('uninstall')
        self.assertTrue(ev[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'])

    @needs_xp3

    def test_options_bundle_files_and_the_fate_route_needs_the_base(self):
        opts = {o['id']: o for o in self.core.options(self.game)}
        self.assertEqual(list(opts), ['base', 'fate', 'ubw', 'hf'])
        self.assertEqual(opts['base']['parts'], ['prolog', 'ui'])
        self.assertEqual(opts['fate']['requires'], ['base'])
        self.assertTrue(opts['base']['available'] and opts['fate']['available'])
        self.assertEqual(opts['base']['size'], sum((ROOT / 'patch_files' / f).stat().st_size for f in ('patch.xp3', 'patch2.xp3')))
        for k in ('ubw', 'hf'):                              # announced, grayed out: nothing to install
            self.assertTrue(opts[k]['soon']); self.assertFalse(opts[k]['available']); self.assertEqual(opts[k]['state'], 'soon'); self.assertEqual(opts[k]['parts'], [])
        self.assertEqual({opts['base']['state'], opts['fate']['state']}, {'missing'})
        self.assertIsNone(self.core.options(None)[0]['state'])
        # ONLY the Fate route chosen: the two files that the engine reads before patch3.xp3 come with it, in this order
        ev = self.run_job('install', ['fate'])
        self.assertTrue(ev[-1]['ok'], ev)
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'patch.xp3', 'patch2.xp3', 'patch3.xp3'])
        self.assertTrue(any('nevoie' in e.get('msg', '') for e in ev))
        copied = [e['msg'] for e in ev if e['kind'] == 'log' and e['msg'].endswith('instalat.')]
        self.assertEqual(copied, ['patch.xp3 instalat.', 'patch2.xp3 instalat.', 'patch3.xp3 instalat.'])
        for f in ('patch.xp3', 'patch2.xp3', 'patch3.xp3'):
            self.assertEqual(sha(self.game / f), sha(ROOT / 'patch_files' / f))
        self.assertEqual({o['state'] for o in self.core.options(self.game) if not o['soon']}, {'current'})
        # removing only the Fate route leaves the base
        self.assertTrue(self.run_job('uninstall', ['fate'])[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'patch.xp3', 'patch2.xp3'])
        self.assertEqual({o['id']: o['state'] for o in self.core.options(self.game)}, {'base': 'current', 'fate': 'missing', 'ubw': 'soon', 'hf': 'soon'})
        # removing the base takes the Fate route with it (the game would ignore patch3.xp3 without patch2.xp3 anyway)
        self.assertTrue(self.run_job('install', ['fate'])[-1]['ok'])
        ev = self.run_job('uninstall', ['base'])
        self.assertTrue(ev[-1]['ok'], ev)
        self.assertTrue(any('elimin și pe acesta' in e.get('msg', '') for e in ev))
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'])

    @needs_xp3

    def test_base_alone_does_not_touch_the_fate_route_and_half_a_base_is_outdated(self):
        self.assertTrue(self.run_job('install', ['base'])[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'patch.xp3', 'patch2.xp3'])
        (self.game / 'patch2.xp3').unlink()                  # the interface file got lost: the option is not complete any more
        self.assertEqual({o['id']: o['state'] for o in self.core.options(self.game)}['base'], 'outdated')
        self.assertTrue(self.run_job('install', ['base'])[-1]['ok'])
        self.assertEqual({o['id']: o['state'] for o in self.core.options(self.game)}['base'], 'current')

    @needs_xp3

    def test_fate_file_the_game_would_ignore_is_inactive_and_install_repairs_it(self):
        pf = ROOT / 'patch_files'
        def put(*names):
            for n in ('patch.xp3', 'patch2.xp3', 'patch3.xp3'):
                (self.game / n).unlink(missing_ok=True)
            for n in names:
                shutil.copyfile(pf / n, self.game / n)
            return {o['id']: o for o in self.core.options(self.game)}
        # patch3.xp3 alone: it is a good file, but the engine does not read it (patch2.xp3 missing) and the font fix is missing too
        o = put('patch3.xp3')
        self.assertEqual((o['base']['state'], o['fate']['state']), ('missing', 'inactive'))
        self.assertEqual(o['fate']['needs'], ['Prologul tradus', 'Interfața în română'])
        self.assertEqual(o['fate']['needs_ids'], ['prolog', 'ui'])
        # with the interface but without the prologue file: still no font fix, so still "inactive"
        o = put('patch2.xp3', 'patch3.xp3')
        self.assertEqual((o['base']['state'], o['fate']['state']), ('outdated', 'inactive'))
        self.assertEqual(o['fate']['needs'], ['Prologul tradus'])
        o = put('patch.xp3', 'patch3.xp3')
        self.assertEqual((o['base']['state'], o['fate']['state']), ('outdated', 'inactive'))
        self.assertEqual(o['fate']['needs'], ['Interfața în română'])
        self.assertNotIn('needs', o['base'])
        # an old copy of patch3.xp3 behaves the same way: the problem is what is missing, not the version
        (self.game / 'patch3.xp3').write_bytes(P.build([(sorted(I.xp3_names(pf / 'patch3.xp3'))[0], b'old text')], protect=True))
        self.assertEqual(self.core.status(self.game)[2]['state'], 'outdated')
        self.assertEqual(self.core.options(self.game)[1]['state'], 'inactive')
        # a different file with that name is somebody else's: it keeps its own label
        (self.game / 'patch3.xp3').write_bytes(b'not ours')
        self.assertEqual(self.core.options(self.game)[1]['state'], 'foreign')
        # the checker of the program says so, in words
        g, t = self._kit('inactive')
        shutil.copyfile(pf / 'patch3.xp3', g / 'patch3.xp3')
        os.environ['FSN_PROGRAM_DIR'] = str(t)
        try:
            text = I.format_report(I.selfcheck(self.core))
        finally:
            del os.environ['FSN_PROGRAM_DIR']
        self.assertIn('[WARN] Installed but not working', text)
        self.assertIn('Prologul tradus + Interfața în română', text)
        # Install with what the launcher ticks by default (everything) completes the set
        put('patch3.xp3')
        self.assertTrue(self.run_job('install', ['base', 'fate'])[-1]['ok'])
        self.assertEqual({o['id']: o['state'] for o in self.core.options(self.game)}, {'base': 'current', 'fate': 'current', 'ubw': 'soon', 'hf': 'soon'})
        o = put('patch.xp3', 'patch2.xp3', 'patch3.xp3')
        self.assertNotIn('needs', o['fate'])
        # nothing to say without a folder, and "coming soon" stays "coming soon"
        self.assertTrue(all('needs' not in x for x in self.core.options(None)))

    def test_coming_soon_options_install_nothing(self):
        for k in ('ubw', 'hf'):
            ev = self.run_job('install', [k])
            self.assertFalse(ev[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'])
        self.assertEqual(self.core.expand(['ubw', 'base']), ['prolog', 'ui'])
        self.assertEqual(self.core.expand(['saber', 'ui']), ['saber', 'ui'])      # component ids still work (CLI, tests)
        self.assertEqual(self.core.with_requires(['saber']), ['prolog', 'ui', 'saber'])
        self.assertEqual(self.core.with_dependents(['ui']), ['ui', 'saber'])
        with self.assertRaises(KeyError):
            self.core.expand(['nope'])

    @needs_xp3

    def test_only_ui(self):
        self.assertTrue(self.run_job('install', ['ui'])[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe', 'patch2.xp3'])
        self.assertTrue(self.run_job('uninstall', ['ui'])[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'])

    @needs_xp3

    def test_foreign_file_is_backed_up_and_restored(self):
        other = P.build([('something.ks', b'hello')], protect=True)
        (self.game / 'patch.xp3').write_bytes(other)
        self.assertEqual(self.core.status(self.game)[0]['state'], 'foreign')
        ev = self.run_job('install')
        self.assertTrue(ev[-1]['ok'])
        self.assertEqual(sha(self.game / 'patch.xp3'), sha(ROOT / 'patch_files' / 'patch.xp3'))
        self.assertEqual((self.game / I.BACKUP_DIR / 'patch.xp3.orig').read_bytes(), other)
        ev = self.run_job('uninstall')
        self.assertTrue(ev[-1]['ok'])
        self.assertEqual((self.game / 'patch.xp3').read_bytes(), other)           # the player's own file is back
        self.assertFalse((self.game / I.BACKUP_DIR).exists())                      # and the backup folder is gone
        self.assertFalse((self.game / 'patch2.xp3').exists())

    def test_foreign_file_untouched_by_uninstall(self):
        other = P.build([('something.ks', b'hello')], protect=True)
        (self.game / 'patch.xp3').write_bytes(other)
        ev = self.run_job('uninstall', ['prolog'])
        self.assertTrue(ev[-1]['ok'])
        self.assertEqual((self.game / 'patch.xp3').read_bytes(), other)
        self.assertTrue(any(e.get('level') == 'warn' for e in ev))

    @needs_xp3

    def test_older_version_of_ours_is_replaced_without_backup(self):
        names = I.xp3_names(ROOT / 'patch_files' / 'patch.xp3')
        old = P.build([(sorted(names)[0], b'old text')], protect=True)
        (self.game / 'patch.xp3').write_bytes(old)
        self.assertEqual(self.core.status(self.game)[0]['state'], 'outdated')
        self.assertTrue(self.run_job('install', ['prolog'])[-1]['ok'])
        self.assertFalse((self.game / I.BACKUP_DIR).exists())
        self.assertEqual(sha(self.game / 'patch.xp3'), sha(ROOT / 'patch_files' / 'patch.xp3'))

    def test_not_a_game_folder_is_refused(self):
        (self.game / 'Fate.exe').unlink()
        ev = self.run_job('install')
        self.assertFalse(ev[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), [])

    def test_nothing_selected(self):
        self.assertFalse(self.run_job('install', [])[-1]['ok'])

    def test_no_part_files_left_when_copy_fails(self):
        orig = I.sha256
        calls = {'n': 0}
        def bad(p):
            calls['n'] += 1
            return 'x' if str(p).endswith('.part') else orig(p)
        I.sha256 = bad
        try:
            ev = self.run_job('install', ['ui'])
        finally:
            I.sha256 = orig
        self.assertFalse(ev[-1]['ok'])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'])

    @unittest.skipUnless(GAME_SRC, 'needs FSN_GAME_SRC')
    def test_music_from_game(self):
        self.core.save_config(media='on')          # music needs the permission for copyrighted material
        # with no assets/bgm.* in the program folder, the title theme is taken from the player's own bgm.xp3
        shutil.copy(Path(GAME_SRC) / 'bgm.xp3', self.game / 'bgm.xp3')
        here = I.HERE
        I.HERE = Path(TMP) / 'program_without_music'
        try:
            m = self.core.music(self.game)
            self.assertEqual(m['source'], 'game')
            import base64
            ogg = base64.b64decode(m['b64'])
            self.assertEqual(ogg[:4], b'OggS'); self.assertGreater(len(ogg), 2000000)
            self.assertEqual((m['loop_start'], m['loop_length']), (847337, 4231185))
            self.assertEqual(self.core.music(None)['source'], 'none')
        finally:
            I.HERE = here

    @needs_music

    def test_music_from_assets(self):
        self.core.save_config(media='on')
        # the track shipped in assets/ wins and carries its credit line
        m = self.core.music(None)
        self.assertEqual(m['source'], 'file'); self.assertEqual(m['mime'], 'audio/ogg')
        self.assertIn('Battle', m['title']); self.assertTrue(m['artist'])
        import base64
        self.assertEqual(base64.b64decode(m['b64'])[:4], b'OggS')

    # ---- integrity of the packaged patch files
    @needs_xp3
    def test_xp3_verify_accepts_the_real_patch_files(self):
        for f in ('patch.xp3', 'patch2.xp3'):
            self.assertEqual(I.xp3_verify(ROOT / 'patch_files' / f), (True, ''), f)
        self.assertEqual(self.core.check_patch_files(), [])

    def _damaged_program(self, how):
        """A copy of patch_files with patch2.xp3 damaged in one of the ways a transfer can do it."""
        d = Path(TMP) / ('prog_%s_%s' % (self._testMethodName, how))
        shutil.copytree(ROOT / 'patch_files', d)
        f = d / 'patch2.xp3'
        data = bytearray(f.read_bytes())
        if how == 'flip':
            data[len(data) // 2] ^= 0x55            # one wrong byte in the middle of the data
        elif how == 'cut':
            data = data[:len(data) - 4000]          # an interrupted download
        elif how == 'junk':
            data = bytearray(b'<html>Google Drive: virus scan warning</html>')
        f.write_bytes(bytes(data))
        return I.Core(patch=d, config=Path(TMP) / ('cfg_dmg_%s_%s.json' % (self._testMethodName, how)))

    @needs_xp3

    def test_damaged_patch_file_is_found_and_refused(self):
        for how in ('flip', 'cut', 'junk'):
            core = self._damaged_program(how)
            bad = core.check_patch_files()
            self.assertEqual([b[0] for b in bad], ['patch2.xp3'], how)
            self.assertTrue(bad[0][1], how)
            with self.assertRaises(RuntimeError) as c:
                core.install(self.game, ['prolog', 'ui'])
            self.assertIn('deteriorat', str(c.exception), how)
            self.assertIn('patch2.xp3', str(c.exception), how)
            self.assertEqual(sorted(p.name for p in self.game.iterdir()), ['Fate.exe'], 'nothing was copied: ' + how)
            # the healthy half can still be installed on its own
            core.install(self.game, ['prolog'])
            self.assertTrue((self.game / 'patch.xp3').is_file()); self.assertFalse((self.game / 'patch2.xp3').exists())
            core.uninstall(self.game, ['prolog'])

    @needs_xp3

    def test_check_report_has_the_integrity_row(self):
        rows = I.selfcheck(self.core)
        row = [r for r in rows if r[1] == 'Patch files intact']
        self.assertEqual(len(row), 1); self.assertEqual(row[0][0], 'ok')
        rows = I.selfcheck(self._damaged_program('flip'))
        row = [r for r in rows if r[1] == 'Patch files intact']
        self.assertEqual(row[0][0], 'fail'); self.assertIn('patch2.xp3', row[0][2])

    # ---- speed: process detection, music over HTTP, config writes
    def test_game_running_uses_the_snapshot_and_falls_back_to_tasklist(self):
        saved = (I.IS_WIN, I.process_running, I.subprocess.run)
        calls = []
        try:
            I.IS_WIN = True
            I.process_running = lambda name: calls.append(name) or True
            self.assertTrue(self.core.game_running()); self.assertEqual(calls, ['Fate.exe'])
            I.process_running = lambda name: False
            self.assertFalse(self.core.game_running())
            def broken(name): raise OSError('no snapshot')
            I.process_running = broken
            I.subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout='Fate.exe   1234 Console')
            self.assertTrue(self.core.game_running())
            I.subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout='INFO: No tasks are running')
            self.assertFalse(self.core.game_running())
        finally:
            I.IS_WIN, I.process_running, I.subprocess.run = saved
        self.assertFalse(self.core.game_running())      # not Windows: never "running"

    def test_save_config_skips_a_write_that_changes_nothing(self):
        self.core.save_config(game=str(self.game))
        cp = self.core.config_path
        old = cp.read_text(encoding='utf-8')
        os.utime(cp, (1000000000, 1000000000))
        self.core.save_config(game=str(self.game))
        self.assertEqual(cp.stat().st_mtime, 1000000000)          # untouched
        self.core.save_config(close_on_play=False)
        self.assertNotEqual(cp.stat().st_mtime, 1000000000)       # a real change is written
        self.assertEqual(self.core.load_config()['game'], str(self.game))
        self.assertIs(self.core.load_config()['close_on_play'], False)

    @needs_music

    def test_music_meta_has_no_audio_bytes(self):
        self.core.save_config(media='on')
        m = I.Api(self.core).music_meta(None)
        self.assertEqual(m['source'], 'file'); self.assertGreater(m['size'], 100000); self.assertNotIn('b64', m)
        here = I.HERE
        I.HERE = Path(TMP) / 'program_without_music2'
        try:
            self.assertEqual(I.Api(self.core).music_meta(None), {'source': 'none'})
        finally:
            I.HERE = here

    def test_find_game_uses_hint_and_saved_folder(self):
        self.assertEqual(self.core.find_game(self.game), str(self.game))
        self.core.save_config(game=str(self.game))
        self.assertEqual(self.core.load_config()['game'], str(self.game))

    # ---- transfer to another PC / USB stick
    def _kit(self, name):
        """<tmp>/<name>/FSN Project/{Fate／stay night/Fate.exe, Translation/}  ->  (game folder, Translation folder)"""
        base = Path(TMP) / ('kit_%s_%s' % (self._testMethodName, name)) / 'FSN Project'
        g = base / 'Fate／stay night'
        g.mkdir(parents=True)
        (g / 'Fate.exe').write_bytes(b'MZ')
        t = base / 'Translation'
        t.mkdir()
        return g, t

    def _isolated(self, name):
        """A folder nested so deep that the search upwards (4 levels) never leaves it: other tests' folders in /tmp stay out of sight."""
        d = Path(TMP) / ('iso_%s_%s' % (self._testMethodName, name)) / 'a' / 'b' / 'c' / 'd' / 'e'
        d.mkdir(parents=True)
        return d

    def test_game_next_to_program_beats_the_remembered_one(self):
        g, t = self._kit('usb')
        self.core.save_config(game=str(self.game))                     # remembered from "the other computer"
        self.assertEqual(self.core.find_game(here=t), str(g))          # the copy on the stick patches ITS OWN game
        found, why = self.core.find_game_ex(here=t)
        self.assertEqual(why, 'next to the program')
        # no game near the program: the remembered one is used
        far = self._isolated('far')
        self.assertEqual(self.core.find_game(here=far), str(self.game))
        self.assertEqual(self.core.find_game_ex(here=far)[1], 'saved from the last run')

    def test_game_found_from_a_nested_program_folder(self):
        g, t = self._kit('nested')
        deep = t / 'source' / 'launcher'; deep.mkdir(parents=True)
        self.assertEqual(self.core.find_game(here=deep), str(g))       # run_dev from source/launcher
        flat = g.parent.parent / 'OtherName'; flat.mkdir()
        self.assertEqual(self.core.find_game(here=flat), str(g))       # exe next to the "FSN Project" folder

    def test_game_folder_with_a_plain_name(self):
        base = Path(TMP) / ('plain_%s' % self._testMethodName)
        g = base / 'Fate-stay night'; g.mkdir(parents=True); (g / 'Fate.exe').write_bytes(b'MZ')
        (base / 'Translation').mkdir()
        self.assertEqual(self.core.find_game(here=base / 'Translation'), str(g))

    def test_incomplete_copy_is_reported(self):
        self.core.manifest['game_files'] = {'Fate.exe': 2, 'bgm.xp3': 5, 'sound.xp3': 7, 'data.xp3': 99}
        (self.game / 'bgm.xp3').write_bytes(b'12345')                  # right size
        (self.game / 'Sound.XP3').write_bytes(b'12')                   # wrong size, other letter case
        r = self.core.check_game(self.game)
        self.assertTrue(r['ok'])
        self.assertEqual(r['files'], {'checked': 3, 'missing': [], 'different': ['sound.xp3']})  # data.xp3 has its own check
        self.assertTrue(any('altă mărime' in n for n in r['notes']))
        (self.game / 'bgm.xp3').unlink()
        r = self.core.check_game(self.game)
        self.assertEqual(r['files']['missing'], ['bgm.xp3'])
        self.assertTrue(any('Lipsesc 1' in n and 'bgm.xp3' in n for n in r['notes']))
        self.assertTrue(r['ok'])                                       # a warning, not a refusal

    def test_shipped_manifest_lists_the_game_files(self):
        gf = self.core.manifest['game_files']
        self.assertIn('Fate.exe', gf); self.assertIn('bgimage.xp3', gf); self.assertNotIn('data.xp3', gf)
        self.assertTrue(all(isinstance(v, int) and v > 0 for v in gf.values()))
        self.assertTrue(self.core.check_game(self.game)['files']['missing'])   # the fake game here has only Fate.exe

    def test_fit_window(self):
        self.assertEqual(I.fit_window(1920, 1040), (1120, 700))        # plenty of room: design size
        w, h = I.fit_window(1093, 582)                                 # 1366x768 laptop at 125%
        self.assertLessEqual(w, 1093 - 24); self.assertLessEqual(h, 582 - 24)
        self.assertAlmostEqual(w / h, 1.6, delta=0.02)                 # same shape, the page scales itself
        w, h = I.fit_window(910, 485)                                  # 150%
        self.assertLessEqual(h, 485 - 24)
        self.assertEqual(I.fit_window(100, 100), (616, 385))           # never absurdly small
        self.assertEqual(I.fit_window(None, None), (1120, 700))

    def test_windows_probes_are_quiet_elsewhere(self):
        if I.IS_WIN:
            self.skipTest('Windows')
        self.assertIsNone(I.webview2_version()); self.assertIsNone(I.dotnet_release()); self.assertIsNone(I.browser_exe())
        self.assertIsNone(I.screen_work_area()); self.assertEqual(I.drive_roots(), [])
        self.assertEqual(I.window_mode(), 'webview')

    def test_close_on_play_setting_and_play(self):
        api = I.Api(self.core)
        self.assertIs(api.info()['close_on_play'], True)               # default: the launcher closes itself
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        try:
            self.assertEqual(api.play(str(self.game)), {'ok': True, 'close': True})
            api.set_close_on_play(False)
            self.assertIs(api.info()['close_on_play'], False)
            self.assertEqual(api.play(str(self.game)), {'ok': True, 'close': False})
            r = api.play(str(Path(TMP) / 'nope'))
            self.assertFalse(r['ok'])
        finally:
            del os.environ['FSN_TEST_NO_LAUNCH']

    def test_check_report(self):
        g, t = self._kit('report')
        os.environ['FSN_PROGRAM_DIR'] = str(t)
        try:
            rows = I.selfcheck(self.core)
            text = I.format_report(rows)
            self.assertIn('--- Program ---', text); self.assertIn('--- Game ---', text)
            self.assertIn(str(g), text); self.assertIn('next to the program', text)
            self.assertIn('[FAIL] Game files', text)                    # the fake game has only Fate.exe
            self.assertIn('Patch status: patch.xp3: not installed', text)
            self.assertIn('Result: PROBLEMS FOUND', text)
            self.assertIn('\r\n', text)
            # the file is written next to the program and the run returns 0
            sys.argv.append('--no-open')
            try:
                self.assertEqual(I.run_check(), 0)
            finally:
                sys.argv.remove('--no-open')
            out = (t / 'FSN_launcher_check.txt').read_text(encoding='utf-8-sig')
            self.assertIn('FSN Romanian Patch - check of this computer', out)
        finally:
            del os.environ['FSN_PROGRAM_DIR']

    def test_check_report_windows_branch(self):
        """Runs the Windows-only part of the report with made-up answers from the probes (a typo there would only show on the laptop)."""
        g, t = self._kit('winreport')
        saved = {n: getattr(I, n) for n in ('IS_WIN', 'webview2_version', 'dotnet_release', 'browser_exe', 'screen_work_area', 'drive_info')}
        I.IS_WIN = True
        I.webview2_version = lambda: None
        I.dotnet_release = lambda: ('4.8', 528372)
        I.browser_exe = lambda: ('Edge', r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
        I.screen_work_area = lambda: {'w': 910, 'h': 485, 'dpi': 144, 'scale': 1.5, 'screen': (1366, 768)}
        I.drive_info = lambda p: {'drive': 'E:', 'type': 'removable (USB stick / card)', 'fs': 'exFAT', 'free': 12_000_000_000}
        self.core.game_running = lambda: False       # tasklist does not exist here
        os.environ['FSN_PROGRAM_DIR'] = str(t)
        try:
            text = I.format_report(I.selfcheck(self.core))
        finally:
            del os.environ['FSN_PROGRAM_DIR']
            for n, v in saved.items():
                setattr(I, n, v)
        self.assertIn('[WARN] WebView2 runtime: NOT installed', text)
        self.assertIn('[ ok ] .NET Framework: 4.8 (build 528372)', text)
        self.assertIn('Edge app window', text)
        self.assertIn('1366x768, scaling 150%', text); self.assertIn('(reduced to fit)', text)
        self.assertIn('E:  (removable (USB stick / card), exFAT, 12.0 GB free)', text)
        self.assertIn('USB stick: The first start', text)

    # ---- the Japanese system locale
    def _loc(self, name='en-US', uac=0, **kw):
        fake = FakeLocale(name, uac, **kw)
        self.core.locale_backend = fake
        return fake

    def test_locale_states(self):
        f = self._loc('en-US')
        self.assertEqual(self.core.locale_info()['state'], 'other')
        f.cfg = 'ja-JP'                                                # changed, Windows not restarted yet
        li = self.core.locale_info()
        self.assertEqual((li['state'], li['restart_needed']), ('pending', True))
        f.restart()
        li = self.core.locale_info()
        self.assertEqual((li['state'], li['restart_needed'], li['live']), ('japanese', False, 'ja-JP'))

    def test_locale_unsupported_is_silent(self):                       # not Windows: the real backend reads nothing
        r = self.core.ensure_japanese()
        self.assertEqual(r['action'], 'off'); self.assertEqual(r['msg'], '')
        self.assertFalse(self.core.locale_info()['supported'])
        api = I.Api(self.core)
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        try:
            self.assertTrue(api.play(str(self.game))['ok'])           # no locale warning where there is no locale
        finally:
            del os.environ['FSN_TEST_NO_LAUNCH']

    def test_install_switches_locale_and_notes_the_original(self):
        f = self._loc('en-US')
        r = self.core.ensure_japanese()
        self.assertEqual((r['action'], r['restart']), ('set', True))
        self.assertEqual(f.calls, ['ja-JP'])
        self.assertEqual(self.core.load_config()['locale_backup']['name'], 'en-US')
        self.assertEqual(self.core.locale_info()['state'], 'pending')
        r = self.core.ensure_japanese()                                # a second install while the restart is pending: nothing more
        self.assertEqual(r['action'], 'pending'); self.assertEqual(f.calls, ['ja-JP'])
        f.restart()
        r = self.core.ensure_japanese()
        self.assertEqual(r['action'], 'none'); self.assertEqual(f.calls, ['ja-JP'])
        self.assertEqual(self.core.load_config()['locale_backup']['name'], 'en-US')   # still the real original, not Japanese

    def test_locale_already_japanese_is_left_alone(self):
        f = self._loc('ja-JP')
        self.assertEqual(self.core.ensure_japanese()['action'], 'none')
        self.assertEqual(f.calls, []); self.assertNotIn('locale_backup', self.core.load_config())
        self.assertEqual(self.core.restore_locale()['action'], 'none')   # nothing of ours to give back
        self.assertEqual(f.calls, [])

    def test_locale_refused_or_failed_changes_nothing_and_says_so(self):
        f = self._loc('en-US', uac=1223)
        r = self.core.ensure_japanese()
        self.assertEqual(r['action'], 'declined'); self.assertEqual(r['level'], 'err')
        self.assertIn('administrator', r['msg']); self.assertNotIn('locale_backup', self.core.load_config())
        f.uac = 2
        r = self.core.ensure_japanese()
        self.assertEqual(r['action'], 'failed'); self.assertIn('Panou de control', r['msg'])
        self.assertNotIn('locale_backup', self.core.load_config())

    def test_remove_patch_restores_locale_with_a_warning(self):
        f = self._loc('ro-RO')
        self.core.ensure_japanese(); f.restart()
        r = self.core.restore_locale()
        self.assertEqual((r['action'], r['restart']), ('restored', True))
        self.assertEqual(f.calls, ['ja-JP', 'ro-RO'])
        self.assertIn('ro-RO', r['msg']); self.assertIn('nu mai poate fi jucat', r['msg'])
        self.assertIsNone(self.core.load_config().get('locale_backup'))
        li = self.core.locale_info()
        self.assertEqual((li['configured'], li['restart_needed']), ('ro-RO', True))   # shown as "back to ro-RO after the restart"

    def test_restore_keeps_the_note_when_it_cannot_be_done(self):
        f = self._loc('en-US')
        self.core.ensure_japanese(); f.restart()
        f.uac = 1223
        r = self.core.restore_locale()
        self.assertEqual(r['action'], 'declined')
        self.assertEqual(self.core.load_config()['locale_backup']['name'], 'en-US')   # can be done later

    @needs_xp3

    def test_locale_follows_install_and_uninstall_jobs(self):
        f = self._loc('en-US')
        ev = self.run_job('install')
        done = ev[-1]
        self.assertTrue(done['ok']); self.assertEqual(done['locale']['action'], 'set')
        f.restart()
        ev = self.run_job('uninstall', ids=('ui',))                    # one part stays: the locale stays Japanese
        self.assertIsNone(ev[-1]['locale']); self.assertEqual(f.calls, ['ja-JP'])
        ev = self.run_job('uninstall', ids=('prolog',))                # nothing of the patch left: the original locale comes back
        self.assertEqual(ev[-1]['locale']['action'], 'restored'); self.assertEqual(f.calls, ['ja-JP', 'en-US'])

    def test_failed_install_does_not_touch_the_locale(self):
        f = self._loc('en-US')
        (self.game / 'Fate.exe').unlink()
        ev = self.run_job('install')
        self.assertFalse(ev[-1]['ok']); self.assertEqual(f.calls, [])

    def test_locale_switch_can_be_turned_off(self):
        f = self._loc('en-US')
        self.core.save_config(manage_locale=False)
        self.assertEqual(self.core.ensure_japanese()['action'], 'off'); self.assertEqual(f.calls, [])
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        try:
            self.assertTrue(I.Api(self.core).play(str(self.game))['ok'])
        finally:
            del os.environ['FSN_TEST_NO_LAUNCH']

    def test_play_warns_without_the_japanese_locale(self):
        f = self._loc('en-US')
        api = I.Api(self.core)
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        try:
            r = api.play(str(self.game))
            self.assertFalse(r['ok']); self.assertTrue(r['locale_warning']); self.assertIn('en-US', r['error'])
            self.assertEqual(api.play(str(self.game), True), {'ok': True, 'close': True})      # pressed again: starts anyway
            f.cfg = 'ja-JP'                                            # set but not restarted
            r = api.play(str(self.game))
            self.assertTrue(r['locale_warning']); self.assertIn('Repornește', r['error'])
            f.restart()
            self.assertTrue(api.play(str(self.game))['ok'])           # Japanese and running: no warning
        finally:
            del os.environ['FSN_TEST_NO_LAUNCH']

    def test_locale_in_info_and_report(self):
        f = self._loc('en-US', utf8=False)
        api = I.Api(self.core)
        self.assertEqual(api.info()['locale']['state'], 'other')
        self.assertEqual(api.locale_state()['live'], 'en-US')
        r = api.set_japanese_locale()
        self.assertEqual(r['action'], 'set'); self.assertEqual(r['info']['state'], 'pending')
        g, t = self._kit('localerep')
        saved = {n: getattr(I, n) for n in ('IS_WIN', 'webview2_version', 'dotnet_release', 'browser_exe', 'screen_work_area', 'drive_info')}
        I.IS_WIN = True; I.webview2_version = lambda: '120.0'; I.dotnet_release = lambda: ('4.8', 528372); I.browser_exe = lambda: None
        I.screen_work_area = lambda: None; I.drive_info = lambda p: {'drive': 'C:', 'type': 'fixed disk', 'fs': 'NTFS', 'free': 5_000_000_000}
        self.core.game_running = lambda: False
        os.environ['FSN_PROGRAM_DIR'] = str(t)
        try:
            text = I.format_report(I.selfcheck(self.core))
            f.restart()
            text2 = I.format_report(I.selfcheck(self.core))
        finally:
            del os.environ['FSN_PROGRAM_DIR']
            for n, v in saved.items(): setattr(I, n, v)
        self.assertIn('[WARN] System locale (non-Unicode programs): set to ja-JP but Windows has not been restarted', text)
        self.assertIn('Locale before the patch: en-US', text)
        self.assertIn('[ ok ] System locale (non-Unicode programs): Japanese (ja-JP)', text2)

    def test_locale_utf8_option_is_reported(self):
        f = self._loc('ja-JP', utf8=True)
        li = self.core.locale_info()
        self.assertTrue(li['utf8']); self.assertEqual(li['state'], 'other')                 # code page 65001 is not 932
        r = self.core.ensure_japanese()                                                      # changing the locale would not help: say so, do not ask for permission
        self.assertEqual((r['action'], r['level']), ('utf8', 'err')); self.assertEqual(f.calls, [])
        self.assertIn('UTF-8', r['msg'])

    def test_check_report_without_a_game(self):
        far = self._isolated('nogame')
        os.environ['FSN_PROGRAM_DIR'] = str(far)
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_none.json')
            text = I.format_report(I.selfcheck(core))
            self.assertIn('[FAIL] Game folder: NOT found', text)
        finally:
            del os.environ['FSN_PROGRAM_DIR']

    def test_intro_media_and_settings(self):
        """The start-up intro: the person drops intro.mp4 / intro_logo.png next to the program; nothing there = logo + notice only."""
        far = self._isolated('intro')
        os.environ['FSN_PROGRAM_DIR'] = str(far)
        os.environ['FSN_INTRO_ASSETS'] = str(far / 'noassets')                    # the logo packed into the program does not count here
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_intro.json')
            core.save_config(media='on')                                    # the promotional clips are shown only when the person allowed them
            s = core.intro_state()
            self.assertEqual((s['enabled'], s['notice_ok'], s['video'], s['logo']), (True, False, False, False))
            (far / 'intro.mp4').write_bytes(b'')                                   # an empty file is not a video
            self.assertIsNone(core.intro_media('video'))
            (far / 'intro.mp4').write_bytes(b'x' * 100)
            (far / 'intro_logo.png').write_bytes(b'\x89PNG' + b'0' * 20)
            s = core.intro_state()
            self.assertEqual((s['video'], s['video_name'], s['logo'], s['logo_name']), (True, 'intro.mp4', True, 'intro_logo.png'))
            (far / 'intro.mkv').write_bytes(b'm' * 80)                              # Matroska is accepted; both files are in the list
            self.assertEqual([n for n, _ in core.intro_videos()], ['intro.mkv', 'intro.mp4'])
            (far / 'intro.mkv').unlink()
            (far / 'intro').mkdir()                                                # a folder 'intro' next to the program works too (listed after the files next to it)
            (far / 'intro' / 'intro.webm').write_bytes(b'y' * 50)
            self.assertEqual([n for n, _ in core.intro_videos()], ['intro.mp4', 'intro/intro.webm'])
            self.assertEqual(core.intro_media('video').name, 'intro.mp4')
            (far / 'intro.mp4').unlink()
            self.assertEqual(core.intro_media('video'), far / 'intro' / 'intro.webm')
            api = I.Api(core)
            self.assertTrue(api.ack_notice()); self.assertTrue(core.intro_state()['notice_ok'])
            self.assertTrue(api.set_intro(False)); self.assertFalse(core.intro_state()['enabled'])
            self.assertTrue(api.set_intro(True)); self.assertTrue(core.intro_state()['enabled'])
            self.assertEqual(api.info()['intro']['video_name'], 'intro/intro.webm')
            self.assertTrue(api.client_log('intro video: test line'))
            core.save_config(notice_ok='0')                                        # a changed notice text (version) asks again
            self.assertFalse(core.intro_state()['notice_ok'])
        finally:
            del os.environ['FSN_PROGRAM_DIR']
            del os.environ['FSN_INTRO_ASSETS']

    def test_several_intro_videos_are_picked_at_random(self):
        """More than one video next to the program: one of them is chosen each time, never the same one twice in a row."""
        far = self._isolated('manyintro')
        os.environ['FSN_PROGRAM_DIR'] = str(far)
        os.environ['FSN_INTRO_ASSETS'] = str(far / 'noassets')
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_manyintro.json')
            core.save_config(media='on')                                    # the promotional clips are shown only when the person allowed them
            api = I.Api(core)
            self.assertEqual(api.intro_pick(), {'name': '', 'count': 0, 'kind': 'file', 'title': '', 'by': ''})                 # nothing there: nothing to play
            for n in ('intro.mp4', 'intro2.mkv', 'intro_battle.webm', 'intro 3.mov', 'Intro5.MP4'):
                (far / n).write_bytes(b'v' * 60)
            for n in ('introduction.mp4', 'battle.mp4', 'intro_logo.png', '._intro.mp4', 'intro.txt'):   # not intro videos
                (far / n).write_bytes(b'n' * 60)
            (far / 'intro4.mp4').write_bytes(b'')                                           # empty: not a video
            (far / 'intro').mkdir()                                                         # inside the folder 'intro' any name will do
            (far / 'intro' / 'my battle.mp4').write_bytes(b'v' * 60)
            (far / 'intro' / 'notes.txt').write_bytes(b'n' * 60)
            want = ['intro 3.mov', 'intro.mp4', 'intro2.mkv', 'Intro5.MP4', 'intro_battle.webm', 'intro/my battle.mp4']
            self.assertEqual([n for n, _ in core.intro_videos()], want)
            self.assertEqual(core.intro_state()['videos'], want)
            self.assertEqual(core.intro_video('intro2.mkv'), far / 'intro2.mkv')
            self.assertEqual(core.intro_video('intro/my battle.mp4'), far / 'intro' / 'my battle.mp4')
            for bad in ('nope.mp4', '../installer.py', 'introduction.mp4', 'intro/notes.txt', str(far / 'intro.mp4')):
                self.assertIsNone(core.intro_video(bad), bad)                               # only the labels of the list, never a path from the page
            seen, last = set(), None
            for _ in range(80):
                r = api.intro_pick()
                self.assertEqual(r['count'], 6); self.assertIn(r['name'], want)
                self.assertNotEqual(r['name'], last)                                         # never the same one twice in a row
                seen.add(r['name']); last = r['name']
            self.assertEqual(seen, set(want))                                                # and all of them come up
            self.assertEqual(core.load_config()['intro_last'], last)                         # the next launch remembers it
            r = api.intro_pick(want[:5])                                                     # these could not be played: another one
            self.assertEqual(r['name'], want[5])
            self.assertEqual(api.intro_pick(want)['name'], '')
            self.assertEqual(api.intro_pick('not a list')['count'], 6)
            for n in want[1:]:
                (far / n).unlink() if '/' not in n else (far / n).unlink()
            self.assertEqual([n for n, _ in core.intro_videos()], ['intro 3.mov'])
            self.assertEqual(api.intro_pick()['name'], 'intro 3.mov')                        # one video: always that one
            self.assertEqual(api.intro_pick()['name'], 'intro 3.mov')
        finally:
            del os.environ['FSN_PROGRAM_DIR']
            del os.environ['FSN_INTRO_ASSETS']

    def test_intro_videos_packed_into_the_program(self):
        """The videos that reach the players are the ones in assets\\intro (build.bat packs them into the exe); no file next to the exe needed."""
        far = self._isolated('packedvid')
        os.environ['FSN_PROGRAM_DIR'] = str(far / 'prog')
        os.environ['FSN_INTRO_ASSETS'] = str(far / 'assets')
        (far / 'prog').mkdir(); (far / 'assets' / 'intro').mkdir(parents=True)
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_packedvid.json')
            core.save_config(media='on')                                    # the promotional clips are shown only when the person allowed them
            api = I.Api(core)
            self.assertEqual(core.intro_state()['video'], False)
            (far / 'assets' / 'intro' / 'PUT_VIDEOS_HERE.txt').write_bytes(b'note')            # the note that sits in the folder is not a video
            for n in ('b clip.mp4', '01 first.mkv', 'z.webm'):
                (far / 'assets' / 'intro' / n).write_bytes(b'v' * 90)                         # any file name, nothing named "intro" needed
            want = ['packed/intro/01 first.mkv', 'packed/intro/b clip.mp4', 'packed/intro/z.webm']
            self.assertEqual([n for n, _ in core.intro_videos()], want)
            self.assertEqual(core.intro_state()['videos'], want)
            self.assertEqual(core.intro_video('packed/intro/z.webm'), far / 'assets' / 'intro' / 'z.webm')
            self.assertEqual({api.intro_pick()['name'] for _ in range(40)}, set(want))
            (far / 'assets' / 'intro_old.mp4').write_bytes(b'o' * 20)                          # intro*.ext straight in assets still works
            self.assertEqual(core.intro_videos()[-1][0], 'packed/intro_old.mp4')
            (far / 'prog' / 'intro.mp4').write_bytes(b'x' * 30)                                # and a file next to the exe joins the pool (for a quick try)
            self.assertEqual(core.intro_videos()[0][0], 'intro.mp4'); self.assertEqual(len(core.intro_videos()), 5)
            # what the repository itself ships: the folder with its note, and no video
            os.environ['FSN_INTRO_ASSETS'] = str(ROOT / 'assets')
            self.assertTrue((ROOT / 'assets' / 'intro' / 'PUT_VIDEOS_HERE.txt').is_file())
            (far / 'prog' / 'intro.mp4').unlink()
            self.assertEqual([n for n, _ in core.intro_videos() if not n.startswith('packed/intro/')], [])
        finally:
            del os.environ['FSN_PROGRAM_DIR']
            del os.environ['FSN_INTRO_ASSETS']

    def test_the_patch_notes_are_written_for_players(self):
        # the notes the launcher shows (and CHANGELOG.txt) are for people who play, not for the people who build: no file names of
        # the build, no error class names, short lines, newest version first and the same as the manifest's version
        notes = json.loads((ROOT / 'patch_files' / 'changelog.json').read_text(encoding='utf-8'))
        man = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(notes[0]['version'], man['version'])
        vers = [tuple(int(x) for x in v['version'].split('.')) for v in notes]
        self.assertEqual(vers, sorted(vers, reverse=True)); self.assertEqual(len(set(vers)), len(vers))
        internal = ('.bat', '.py', '.tjs', '.ks', '.json', 'EAccessViolation', 'MKV_', 'PyInstaller', 'webview', 'WebView', 'Range', 'api/')
        labels = ('Nou: ', 'Remediat: ', 'Important: ', '\u00cembun\u0103t\u0103\u021bit: ')
        for v in notes:
            self.assertRegex(v['date'], r'^\d{4}-\d{2}-\d{2}$'); self.assertTrue(1 <= len(v['items']) <= 6, v['version'])
            for it in v['items']:
                self.assertLessEqual(len(it), 230, it)
                self.assertFalse([w for w in internal if w in it], it)
        self.assertTrue(any(i.startswith(labels) for i in notes[0]['items']))
        out = Path(TMP) / 'chlog_check'                                  # the text file that is made from the same list
        subprocess.run([sys.executable, str(ROOT / 'make_changelog.py'), str(out)], check=True, capture_output=True)
        txt = (out / 'CHANGELOG.txt').read_bytes().decode('utf-8-sig')
        self.assertIn('v%s' % man['version'], txt); self.assertIn(notes[0]['items'][0], txt)

    def test_pack_intro_makes_an_archive_the_launcher_plays_in_place(self):
        """pack_intro.py: the videos go into intro.xp3 (stored, not compressed); the launcher finds each one inside it and serves its bytes."""
        far = self._isolated('xp3intro')
        (far / 'src').mkdir(); (far / 'out').mkdir()
        data = {}
        for i, n in enumerate(['b.mkv', 'a one.mp4', 'c.webm', 'd.mov', 'notes.txt', '.hidden.mp4']):
            data[n] = os.urandom(150_000 + i * 7000)
            (far / 'src' / n).write_bytes(data[n])
        (far / 'src' / 'empty.mp4').write_bytes(b'')
        lines = []
        self.assertEqual(PI.pack(far / 'src', far / 'out', max_mb=0.4, say=lines.append), (2, 0))     # 4 videos, at most 0.4 MB per archive: 2 + 2
        self.assertEqual(sorted(os.listdir(far / 'out')), ['intro.xp3', 'intro2.xp3'])
        self.assertEqual([e[0] for e in PI.read_index(far / 'out' / 'intro.xp3')], ['a one.mp4', 'b.mkv'])
        self.assertEqual([e[0] for e in PI.read_index(far / 'out' / 'intro2.xp3')], ['c.webm', 'd.mov'])
        ents = I.xp3_entries(far / 'out' / 'intro.xp3')                                             # the launcher's own XP3 reader sees a normal archive
        self.assertEqual([(e['name'], e['flags'], len(e['segs']), e['segs'][0][0]) for e in ents], [('a one.mp4', 0, 1, 0), ('b.mkv', 0, 1, 0)])
        self.assertEqual(I.xp3_verify(far / 'out' / 'intro.xp3'), (True, ''))
        os.environ['FSN_PROGRAM_DIR'] = str(far / 'out'); os.environ['FSN_INTRO_ASSETS'] = str(far / 'noassets')
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_xp3intro.json')
            core.save_config(media='on')                                    # the promotional clips are shown only when the person allowed them
            want = ['intro.xp3/a one.mp4', 'intro.xp3/b.mkv', 'intro2.xp3/c.webm', 'intro2.xp3/d.mov']
            self.assertEqual([n for n, _ in core.intro_videos()], want)
            self.assertEqual(core.intro_state()['videos'], want)
            for lb in want:
                c = core.intro_clip(lb)
                raw = Path(c.path).read_bytes()
                self.assertEqual(raw[c.offset:c.offset + c.size], data[c.name], lb)                # the bytes of the video are where the index says
            self.assertEqual({I.Api(core).intro_pick()['name'] for _ in range(60)}, set(want))
            for bad in ('intro.xp3/notes.txt', 'intro.xp3/../intro2.xp3', 'intro.xp3', 'intro3.xp3/x.mp4'):
                self.assertIsNone(core.intro_clip(bad), bad)
            # a second run changes nothing; a changed video rewrites only its archive; --force rewrites all
            self.assertEqual(PI.pack(far / 'src', far / 'out', max_mb=0.4, say=lines.append), (0, 2))
            m1 = os.stat(far / 'out' / 'intro2.xp3').st_mtime_ns
            time.sleep(0.05)
            (far / 'src' / 'a one.mp4').write_bytes(os.urandom(160_000)); os.utime(far / 'src' / 'a one.mp4', (time.time() + 5, time.time() + 5))
            self.assertEqual(PI.pack(far / 'src', far / 'out', max_mb=0.4, say=lines.append), (1, 1))
            self.assertEqual(os.stat(far / 'out' / 'intro2.xp3').st_mtime_ns, m1)
            self.assertEqual(PI.pack(far / 'src', far / 'out', max_mb=0.4, force=True, say=lines.append), (2, 0))
            # a bigger build leaves a volume behind: reported, never deleted
            lines.clear()
            self.assertEqual(PI.pack(far / 'src', far / 'out', max_mb=5, say=lines.append)[0], 1)
            self.assertTrue((far / 'out' / 'intro2.xp3').exists())
            self.assertTrue(any('intro2.xp3 is left over' in l for l in lines), lines)
            # a damaged archive is not offered; a compressed / scrambled one made for the engine cannot be played in place
            cut = far / 'out' / 'intro3.xp3'
            blob = (far / 'out' / 'intro.xp3').read_bytes()
            cut.write_bytes(blob[:len(blob) // 2])
            self.assertEqual([n for n, _ in core.intro_videos() if n.startswith('intro3.xp3')], [])
            cut.write_bytes(P.build([('zipped.mkv', b'x' * 5000)], protect=False))
            self.assertEqual([n for n, _ in core.intro_videos() if n.startswith('intro3.xp3')], [])
            cut.write_bytes(P.build([('scrambled.mkv', b'x' * 5000)], protect=True))
            self.assertEqual([n for n, _ in core.intro_videos() if n.startswith('intro3.xp3')], [])
            # the cache notices a rewritten archive
            n_before = len(core.intro_videos())
            (far / 'src2').mkdir()
            (far / 'src2' / 'only.mp4').write_bytes(b'o' * 5000)
            PI.pack(far / 'src2', far / 'out', say=lines.append)
            self.assertEqual([n for n, _ in core.intro_videos() if n.startswith('intro.xp3')], ['intro.xp3/only.mp4'])
        finally:
            del os.environ['FSN_PROGRAM_DIR']; del os.environ['FSN_INTRO_ASSETS']
        # trouble is reported, not hidden
        (far / 'dup').mkdir(); (far / 'dup' / 'x.mp4').write_bytes(b'1' * 10); (far / 'dup' / 'X.MP4').write_bytes(b'2' * 10)
        if len(os.listdir(far / 'dup')) == 2:                                        # (a Windows disk cannot hold both names)
            with self.assertRaises(RuntimeError): PI.pack(far / 'dup', far / 'out2', say=lines.append)
            self.assertEqual(PI.main([str(far / 'dup'), str(far / 'out2')]), 1)
        lines.clear()
        self.assertEqual(PI.pack(far / 'nothing', far / 'out3', say=lines.append), (0, 0))
        self.assertTrue(any('No intro videos' in l for l in lines))
        self.assertEqual(PI.main([str(far / 'nothing'), str(far / 'out3')]), 0)

    def test_unpack_gives_the_videos_back(self):
        """intro.xp3 can serve as the backup of the originals: --unpack returns every video byte for byte and never overwrites."""
        far = self._isolated('xp3unpack')
        (far / 'src').mkdir()
        data = {n: os.urandom(90_000 + i * 3000) for i, n in enumerate(['PV01.mkv', 'PV02 clip.mp4', 'CV1.webm'])}
        for n, b in data.items(): (far / 'src' / n).write_bytes(b)
        PI.pack(far / 'src', far / 'out', max_mb=0.2, say=lambda *_: None)                 # two archives
        self.assertEqual(len(os.listdir(far / 'out')), 2)
        lines = []
        self.assertEqual(PI.unpack(far / 'out', far / 'back', say=lines.append), (3, 0))
        self.assertEqual({n: (far / 'back' / n).read_bytes() for n in data}, data)
        self.assertEqual(sorted(os.listdir(far / 'back')), sorted(data))                   # no .tmp left behind
        self.assertEqual(PI.unpack(far / 'out', far / 'back', say=lines.append), (0, 3))   # again: nothing is touched
        (far / 'back' / 'CV1.webm').write_bytes(b'mine')                                   # a different file with that name stays as it is
        lines.clear()
        self.assertEqual(PI.unpack(far / 'out' / 'intro.xp3', far / 'back', say=lines.append)[0], 0)
        self.assertEqual((far / 'back' / 'CV1.webm').read_bytes(), b'mine')
        self.assertTrue(any('different file' in l for l in lines), lines)
        self.assertEqual(PI.main(['--unpack', str(far / 'out'), str(far / 'back2')]), 0)
        self.assertEqual((far / 'back2' / 'PV01.mkv').read_bytes(), data['PV01.mkv'])
        # a damaged archive is refused and leaves nothing half-written
        bad = bytearray((far / 'out' / 'intro.xp3').read_bytes()); bad[1000] ^= 0xFF
        (far / 'bad').mkdir(); (far / 'bad' / 'intro.xp3').write_bytes(bytes(bad))
        with self.assertRaises(RuntimeError): PI.unpack(far / 'bad', far / 'back3', say=lines.append)
        self.assertEqual([n for n in os.listdir(far / 'back3') if n.endswith('.tmp')], [])
        self.assertEqual(PI.main(['--unpack', str(far / 'bad'), str(far / 'back4')]), 1)
        (far / 'notxp3').mkdir(); (far / 'notxp3' / 'intro.xp3').write_bytes(b'not an archive')
        with self.assertRaises(RuntimeError): PI.unpack(far / 'notxp3', far / 'back5', say=lines.append)
        self.assertEqual(PI.unpack(far / 'empty_dir_that_does_not_exist_yet' if False else far / 'src', far / 'back6', say=lines.append), (0, 0))   # no archive there

    def test_the_intro_media_endpoint_serves_a_video_from_inside_an_archive(self):
        """Range requests land inside intro.xp3: the page gets exactly the bytes of one video, seeking included."""
        d = Path(TMP) / 'xp3_media'
        (d / 'src').mkdir(parents=True, exist_ok=True)
        a, b = os.urandom(40_000), os.urandom(25_000)
        (d / 'src' / 'first.mp4').write_bytes(a); (d / 'src' / 'second video.mkv').write_bytes(b)
        PI.pack(d / 'src', d, say=lambda *_: None)
        env = dict(os.environ, FSN_PROGRAM_DIR=str(d), FSN_INTRO_ASSETS=str(d / 'noassets'), APPDATA=str(_profile_with_clips('xp3_ep')))
        p = subprocess.Popen([sys.executable, str(ROOT / 'installer.py'), '--browser', '--no-open'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            base, token = p.stdout.readline().split('Launcher: ')[1].strip().split('/index.html#t=')
            def get(label, rng=None):
                import urllib.parse
                req = urllib.request.Request(base + '/media?k=video&t=%s&n=%s' % (token, urllib.parse.quote(label, safe='')))
                if rng: req.add_header('Range', rng)
                return urllib.request.urlopen(req, timeout=10)
            r = get('intro.xp3/first.mp4')
            self.assertEqual((r.status, r.headers['Content-Type'], r.headers['Content-Length'], r.read()), (200, 'video/mp4', '40000', a))
            r = get('intro.xp3/second video.mkv')
            self.assertEqual((r.status, r.headers['Content-Type'], r.read()), (200, 'video/x-matroska', b))
            r = get('intro.xp3/second video.mkv', 'bytes=1000-1999')
            self.assertEqual((r.status, r.read(), r.headers['Content-Range']), (206, b[1000:2000], 'bytes 1000-1999/25000'))
            r = get('intro.xp3/second video.mkv', 'bytes=-10')                             # the end of the video, not the end of the archive
            self.assertEqual((r.status, r.read()), (206, b[-10:]))
            r = get('intro.xp3/first.mp4', 'bytes=39990-')
            self.assertEqual((r.status, r.read()), (206, a[-10:]))
            with self.assertRaises(urllib.error.HTTPError) as c: get('intro.xp3/first.mp4', 'bytes=40000-')
            self.assertEqual(c.exception.code, 416)
            for bad in ('intro.xp3', 'intro.xp3/nope.mp4', 'intro.xp3/../first.mp4', 'first.mp4'):
                with self.assertRaises(urllib.error.HTTPError) as c: get(bad)
                self.assertEqual(c.exception.code, 404, bad)
            urllib.request.urlopen(urllib.request.Request(base + '/api/close', data=b'[]', method='POST', headers={'X-Token': token, 'Content-Type': 'application/json'}), timeout=10)
            p.wait(timeout=10)
            self.assertNotIn('Traceback', p.stderr.read())
        finally:
            if p.poll() is None: p.kill()

    def test_the_packed_intro_logo(self):
        """assets\\intro_logo.png (the studio logo, packed into the .exe) is the default logo; a file next to the program wins."""
        far = self._isolated('packedlogo')
        os.environ['FSN_PROGRAM_DIR'] = str(far)
        try:
            core = I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_packedlogo.json')
            p = core.intro_media('logo')
            self.assertEqual(p, ROOT / 'assets' / 'intro_logo.png')
            self.assertEqual(core.intro_state()['logo_name'], 'intro_logo.png')
            from PIL import Image
            im = Image.open(p)
            self.assertEqual(im.mode, 'RGBA')
            self.assertEqual(im.getpixel((2, 2))[3], 0)                            # transparent corners: the logo sits on the animated background
            self.assertGreater(im.getchannel('A').getbbox()[2], im.width // 2)
            (far / 'intro_logo.webp').write_bytes(b'RIFF' + b'0' * 20)
            self.assertEqual(core.intro_media('logo'), far / 'intro_logo.webp')
        finally:
            del os.environ['FSN_PROGRAM_DIR']


class ServerMode(unittest.TestCase):
    @needs_xp3
    def test_http_api(self):
        env = dict(os.environ)
        env['APPDATA'] = str(_profile_with_clips('http_api'))     # the artwork and the music are served only with the permission
        p = subprocess.Popen([sys.executable, str(ROOT / 'installer.py'), '--browser', '--no-open'], stdout=subprocess.PIPE, text=True, env=env)
        try:
            line = p.stdout.readline()
            url = line.split('Launcher: ')[1].strip()
            base, token = url.split('/index.html#t=')
            def post(path, body, tok=token, host=None):
                req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method='POST',
                                             headers={'X-Token': tok, 'Content-Type': 'application/json'})
                if host: req.add_header('Host', host)
                return urllib.request.urlopen(req, timeout=10)
            info = json.loads(post('/api/info', []).read())
            self.assertEqual(info['version'], '0.8'); self.assertEqual(len(info['components']), 3); self.assertEqual([o['id'] for o in info['options']], ['base', 'fate', 'ubw', 'hf'])
            with self.assertRaises(urllib.error.HTTPError) as c: post('/api/info', [], tok='wrong')
            self.assertEqual(c.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as c: post('/api/info', [], host='evil.example')
            self.assertEqual(c.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as c: post('/api/__class__', [])
            self.assertEqual(c.exception.code, 500)
            with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(base + '/../installer.py', timeout=5)
            self.assertIn(c.exception.code, (403, 404))
            with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(base + '/%2e%2e/installer.py', timeout=5)
            self.assertIn(c.exception.code, (403, 404))
            # the title track comes as raw bytes, only with the token
            req = urllib.request.Request(base + '/music?f=', headers={'X-Token': token})
            r = urllib.request.urlopen(req, timeout=10)
            body = r.read()
            self.assertEqual(body[:4], b'OggS'); self.assertEqual(r.headers['Content-Type'], 'audio/ogg')
            self.assertEqual(int(r.headers['Content-Length']), len(body)); self.assertGreater(len(body), 100000)
            with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(base + '/music?f=', timeout=5)
            self.assertEqual(c.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(urllib.request.Request(base + '/music?f=', headers={'X-Token': 'wrong'}), timeout=5)
            self.assertEqual(c.exception.code, 403)
            # keep-alive: several requests over ONE connection (the page's fonts and images used to open one each)
            import http.client
            host, port = base.split('//')[1].split(':')
            conn = http.client.HTTPConnection(host, int(port), timeout=10)
            for path in ('/index.html', '/style.css', '/app.js', '/index.html'):
                conn.request('GET', path)
                resp = conn.getresponse(); data = resp.read()
                self.assertEqual(resp.status, 200, path); self.assertGreater(len(data), 100)
                self.assertNotEqual((resp.getheader('Connection') or '').lower(), 'close', path)
            conn.request('POST', '/api/info', body=b'[]', headers={'X-Token': token, 'Content-Type': 'application/json'})
            resp = conn.getresponse(); self.assertEqual(json.loads(resp.read())['version'], '0.8')
            conn.request('POST', '/api/info', body=b'[]', headers={'X-Token': 'wrong'})   # a refusal closes the connection (the body was not read)
            resp = conn.getresponse(); resp.read(); self.assertEqual(resp.status, 403)
            conn.close()
            post('/api/close', [])
            p.wait(timeout=10)
        finally:
            if p.poll() is None: p.kill()


    def test_media_endpoint(self):
        """/media streams the person's intro video with Range support (a <video> seeks), only with the token."""
        d = Path(TMP) / 'media_prog'
        d.mkdir(exist_ok=True)
        data = bytes(range(256)) * 40                                               # 10240 bytes
        (d / 'intro.mp4').write_bytes(data)
        pk = Path(TMP) / 'media_assets'                                             # stands for the assets folder inside the exe
        (pk / 'intro').mkdir(parents=True, exist_ok=True)
        (pk / 'intro' / 'packed clip.mp4').write_bytes(data[:2000])
        shutil.copy(ROOT / 'assets' / 'intro_logo.png', pk / 'intro_logo.png')
        env = dict(os.environ, FSN_PROGRAM_DIR=str(d), FSN_INTRO_ASSETS=str(pk), APPDATA=str(_profile_with_clips('media_ep')))
        p = subprocess.Popen([sys.executable, str(ROOT / 'installer.py'), '--browser', '--no-open'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            line = p.stdout.readline()
            base, token = line.split('Launcher: ')[1].strip().split('/index.html#t=')
            def get(path, rng=None):
                req = urllib.request.Request(base + path)
                if rng: req.add_header('Range', rng)
                return urllib.request.urlopen(req, timeout=10)
            r = get('/media?k=video&t=' + token)
            body = r.read()
            self.assertEqual((r.status, body), (200, data)); self.assertEqual(r.headers['Content-Type'], 'video/mp4'); self.assertEqual(r.headers['Accept-Ranges'], 'bytes')
            r = get('/media?k=video&t=' + token, 'bytes=100-199')
            self.assertEqual((r.status, r.read(), r.headers['Content-Range']), (206, data[100:200], 'bytes 100-199/10240'))
            r = get('/media?k=video&t=' + token, 'bytes=10000-')
            self.assertEqual((r.status, r.read()), (206, data[10000:]))
            r = get('/media?k=video&t=' + token, 'bytes=-16')
            self.assertEqual((r.status, r.read()), (206, data[-16:]))
            r = get('/media?k=video&t=' + token, 'bytes=0-999999')                 # an end past the file is cut to the file
            self.assertEqual((r.status, len(r.read())), (206, 10240))
            with self.assertRaises(urllib.error.HTTPError) as c: get('/media?k=video&t=' + token, 'bytes=20000-')
            self.assertEqual(c.exception.code, 416)
            with self.assertRaises(urllib.error.HTTPError) as c: get('/media?k=video&t=wrong')
            self.assertEqual(c.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as c: get('/media?k=video')
            self.assertEqual(c.exception.code, 403)
            r = get('/media?k=logo&t=' + token)                                                       # the studio logo packed into the program
            body = r.read()
            self.assertEqual((r.status, r.headers['Content-Type'], body[:8]), (200, 'image/png', b'\x89PNG\r\n\x1a\n'))
            with self.assertRaises(urllib.error.HTTPError) as c: get('/media?k=../installer.py&t=' + token)
            self.assertEqual(c.exception.code, 404)
            (d / 'intro2.mkv').write_bytes(data[:5000])                                               # several videos: the page asks for one by its label
            (d / 'intro').mkdir(exist_ok=True); (d / 'intro' / 'my battle.webm').write_bytes(data[:3000])
            r = get('/media?k=video&t=' + token + '&n=intro2.mkv')
            self.assertEqual((r.status, r.headers['Content-Type'], len(r.read())), (200, 'video/x-matroska', 5000))
            r = get('/media?k=video&t=' + token + '&n=intro%2Fmy%20battle.webm')
            self.assertEqual((r.status, r.headers['Content-Type'], len(r.read())), (200, 'video/webm', 3000))
            r = get('/media?k=video&t=' + token + '&n=intro.mp4', 'bytes=0-9')
            self.assertEqual((r.status, r.headers['Content-Type'], r.headers['Content-Range']), (206, 'video/mp4', 'bytes 0-9/10240'))
            r = get('/media?k=video&t=' + token + '&n=packed%2Fintro%2Fpacked%20clip.mp4')                  # a video packed into the exe
            self.assertEqual((r.status, r.headers['Content-Type'], len(r.read())), (200, 'video/mp4', 2000))
            for bad in ('nope.mp4', '..%2Finstaller.py', '..%5Cinstaller.py', 'installer.py', 'intro%2F..%2Fintro.mp4', 'packed%2Fintro%2F..%2F..%2Finstaller.py'):
                with self.assertRaises(urllib.error.HTTPError) as c: get('/media?k=video&t=' + token + '&n=' + bad)
                self.assertEqual(c.exception.code, 404, bad)
            req = urllib.request.Request(base + '/api/intro_pick', data=b'[[]]', method='POST', headers={'X-Token': token, 'Content-Type': 'application/json'})
            pick = json.loads(urllib.request.urlopen(req, timeout=10).read().decode('utf-8'))
            self.assertEqual(pick['count'], 4); self.assertIn(pick['name'], ('intro.mp4', 'intro2.mkv', 'intro/my battle.webm', 'packed/intro/packed clip.mp4'))
            (d / 'intro2.mkv').unlink(); (d / 'intro' / 'my battle.webm').unlink()
            (d / 'intro.mp4').unlink(); (d / 'intro.mkv').write_bytes(data)                          # a Matroska file is served as such
            r = get('/media?k=video&t=' + token)
            self.assertEqual((r.status, r.headers['Content-Type'], r.read()), (200, 'video/x-matroska', data))
            (d / 'intro.mkv').unlink()
            # the page walks away in the middle of a big video (skip pressed): no error, and the server keeps answering
            import socket
            host, port = base.split('//')[1].split(':')
            (d / 'intro.mp4').write_bytes(b'z' * 30_000_000)
            s = socket.create_connection((host, int(port)), timeout=10)
            s.sendall(('GET /media?k=video&t=%s HTTP/1.1\r\nHost: %s:%s\r\n\r\n' % (token, host, port)).encode())
            self.assertGreater(len(s.recv(1000)), 100)
            s.close()
            time.sleep(0.5)
            r = get('/media?k=video&t=' + token, 'bytes=29999990-')
            self.assertEqual((r.status, r.read()), (206, b'z' * 10))
            urllib.request.urlopen(urllib.request.Request(base + '/api/close', data=b'[]', method='POST', headers={'X-Token': token, 'Content-Type': 'application/json'}), timeout=10)
            p.wait(timeout=10)
            self.assertNotIn('Traceback', p.stderr.read())
        finally:
            if p.poll() is None: p.kill()


class WebviewMode(unittest.TestCase):
    """run_webview() must give the window an http address of our own server (the built .exe failed when pywebview served ui/ itself:
    ../assets/... was outside its root and /api/... answered with the page)."""

    @needs_xp3

    def test_window_gets_our_server(self):
        import types
        seen = {}
        fake = types.ModuleType('webview')

        def create_window(title, url=None, **kw):
            seen['url'], seen['kw'] = url, kw
            return types.SimpleNamespace()

        def start(**kw):  # while the "window" is open the page, its pictures, the music and the API must all answer
            u = seen['url']
            base, token = u.split('/index.html')[0], u.split('#t=')[1]
            seen['index'] = urllib.request.urlopen(base + '/index.html?app=1', timeout=5).read()
            for name in ('img/bg.jpg', 'img/word.png', 'fonts/FiraSans-Regular.ttf', 'bgm.ogg'):
                seen[name] = urllib.request.urlopen(base + '/assets/' + name, timeout=5).status
            req = urllib.request.Request(base + '/api/info', data=b'[]', headers={'X-Token': token, 'Content-Type': 'application/json'})
            seen['info'] = json.loads(urllib.request.urlopen(req, timeout=5).read())

        fake.create_window, fake.start = create_window, start
        sys.modules['webview'] = fake
        try:
            cfg = Path(TMP) / 'cfg_webview.json'
            cfg.write_text(json.dumps({'media': 'on'}), encoding='utf-8')      # artwork and music need the permission
            I.run_webview(I.Api(I.Core(patch=ROOT / 'patch_files', config=cfg)))
        finally:
            del sys.modules['webview']
        self.assertTrue(seen['url'].startswith('http://127.0.0.1:'), seen['url'])
        self.assertIn('/index.html?app=1#t=', seen['url'])
        self.assertIn(b'app.js', seen['index'])
        self.assertTrue(all(seen[n] == 200 for n in ('img/bg.jpg', 'img/word.png', 'fonts/FiraSans-Regular.ttf', 'bgm.ogg')))
        self.assertEqual(seen['info']['version'], '0.8')
        self.assertTrue(seen['kw']['frameless'])
        self.assertEqual((seen['kw']['width'], seen['kw']['height']), (1120, 700))


    def test_windows_gets_edge_engine_and_a_writable_profile(self):
        """On Windows pywebview must be told to use WebView2 (never the old IE engine) and a profile folder that is always writable."""
        import types
        seen = {}
        fake = types.ModuleType('webview')
        fake.create_window = lambda title, url=None, **kw: types.SimpleNamespace()
        fake.start = lambda **kw: seen.update(kw)
        sys.modules['webview'] = fake
        old = I.IS_WIN
        I.IS_WIN = True
        try:
            I.run_webview(I.Api(I.Core(patch=ROOT / 'patch_files', config=Path(TMP) / 'cfg_webview2.json')))
        finally:
            I.IS_WIN = old
            del sys.modules['webview']
        self.assertEqual(seen.get('gui'), 'edgechromium')
        self.assertIn('FSN-RO-Patch-webview', seen.get('storage_path', ''))


if __name__ == '__main__':
    unittest.main(verbosity=2)
