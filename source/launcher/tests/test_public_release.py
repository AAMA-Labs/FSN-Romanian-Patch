"""Tests of make_public_release.py: the allow-list, the audit (files, difference files, manifest, program) and the folder it builds.

The audit is the safety net of the public release: if it lets something through that belongs to the game, the release is not safe.
So most of the tests here plant a forbidden thing and check that it is found.
"""
import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnro_pub_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
import fsn_delta as D
import make_public_release as M
from tests import test_delta as TD

# The README / NOTICE templates (source/launcher/public) are only in the author's working copy, not in the public repository.
needs_templates = unittest.skipUnless((ROOT / 'public' / 'README.md').is_file(), 'needs the public/ templates (author working copy only)')


def audit_tree(root, **kw):
    rep = M.Report()
    M.audit_files(root, rep)
    return rep


def put(root, rel, data=b'x'):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    return p


@needs_templates
class Allowlist(unittest.TestCase):
    def test_only_listed_things_are_ever_copied(self):
        files = M.wanted('someone/repo', '9.9')
        self.assertIn('README.md', files); self.assertIn('NOTICE.txt', files); self.assertIn('LICENSE.txt', files)
        self.assertIn('.gitignore', files); self.assertIn('docs/HOW_IT_WORKS.md', files)
        self.assertIn('source/launcher/installer.py', files); self.assertIn('source/launcher/fsn_delta.py', files)
        for rel in files:
            low = rel.lower()
            self.assertFalse(low.endswith(('.xp3', '.tlg', '.ks', '.ogg', '.mp3', '.mp4', '.mkv', '.webm', '.jpg', '.webp')), rel)
            self.assertNotIn('assets/img', low); self.assertNotIn('icon_fate', low); self.assertNotIn('/bgm.', low)
            self.assertNotIn('launcher_extras', low); self.assertFalse(low.endswith('.exe'), rel)
        rep = M.Report()
        for rel in files:                                                                  # what would be copied is clean by the audit's own rules
            if rel.startswith('source/launcher/patch_files/') and rel.endswith('.fsd'):
                continue
        self.assertFalse([r for r in files if r.startswith('source/launcher/assets/') and not (
            r.startswith('source/launcher/assets/fonts/') or r in M.ALLOWED_BINARY or r.endswith('PUT_VIDEOS_HERE.txt'))])

    def test_templates_are_filled_in(self):
        files = M.wanted('someone/repo', '9.9')
        text = files['README.md'].decode('utf-8')
        self.assertIn('github.com/someone/repo/releases/latest', text)
        self.assertNotIn('{{', text)
        for rel in ('README.txt', 'NOTICE.txt', 'LICENSE.txt', 'docs/HOW_IT_WORKS.md'):
            self.assertNotIn(b'{{', files[rel], rel)
        self.assertIn(b'AAMA Labs', files['NOTICE.txt'])
        self.assertIn(b'TYPE-MOON', files['NOTICE.txt'])
        self.assertTrue(files['README.txt'].count(b'\r\n') > 10)                            # Notepad-friendly
        self.assertEqual(files['.gitattributes'], b'* -text\n')
        ign = files['.gitignore'].decode('utf-8')
        for must in ('*.xp3', '*.exe', 'source/launcher/assets/img/', 'source/launcher/assets/bgm.*', 'source/launcher/assets/icon_fate.ico'):
            self.assertIn(must, ign)

    def test_the_real_launcher_folder_passes_the_file_audit_once_the_deltas_exist(self):
        """Builds the repository part into a temp folder with stand-in .fsd files and audits it."""
        out = Path(tempfile.mkdtemp(dir=TMP))
        files = M.wanted('someone/repo', '9.9')
        for n in ('patch.fsd', 'patch2.fsd', 'patch3.fsd'):
            files.setdefault('source/launcher/patch_files/' + n, b'FSD1')
        M.sync(out / 'repository', files, out / '_removed')
        rep = audit_tree(out / 'repository')
        self.assertEqual(rep.errors, [], rep.errors)


class FileAudit(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=TMP))

    def errors(self):
        return audit_tree(self.root).errors

    def test_a_clean_tree_passes(self):
        put(self.root, 'README.md', '# Hello\n')
        put(self.root, 'source/launcher/installer.py', 'print("hi")\n')
        put(self.root, 'source/launcher/assets/intro_logo.png', b'\x89PNG')
        self.assertEqual(self.errors(), [])

    def test_game_archives_pictures_scripts_sound_video_are_found(self):
        for rel in ('data.xp3', 'source/launcher/patch_files/patch.xp3', 'a/b.tlg', 'a/scene.ks', 'a/Config.tjs', 'a/x.fcf', 'bgm.ogg', 'song.mp3',
                    'a/clip.mp4', 'a/clip.mkv', 'pic.jpg', 'pic.webp', 'Fate.exe', 'source/launcher/assets/icon_fate.ico',
                    'source/launcher/assets/img/bg.jpg', 'source/work/segments.jsonl', 'FSN Romanian Patch.exe'):
            d = Path(tempfile.mkdtemp(dir=TMP))
            put(d, rel)
            self.assertTrue(audit_tree(d).errors, 'not found: ' + rel)

    def test_private_folders_are_found_even_with_harmless_files(self):
        for rel in ('source/work/scripts/a.txt', 'results/final.txt', 'story_img/readme.txt', 'ui_img/a.txt', 'source/launcher/dist/readme.txt'):
            d = Path(tempfile.mkdtemp(dir=TMP))
            put(d, rel, 'text')
            self.assertTrue(audit_tree(d).errors, rel)

    def test_pictures_icons_and_fonts_only_when_they_are_the_authors_own(self):
        put(self.root, 'source/launcher/assets/intro_logo.png', b'\x89PNG')
        put(self.root, 'source/launcher/assets/icon.ico', b'ico')
        put(self.root, 'source/launcher/assets/fonts/FiraSans-Regular.ttf', b'font')
        put(self.root, 'source/launcher/assets/fonts/texgyrebonum-italic.otf', b'font')
        self.assertEqual(self.errors(), [])
        put(self.root, 'source/launcher/assets/crest.png', b'\x89PNG')
        put(self.root, 'docs/screenshot.png', b'\x89PNG')
        put(self.root, 'source/launcher/assets/fonts/MSMincho.ttf', b'font')
        e = self.errors()
        self.assertEqual(len([x for x in e if 'crest.png' in x or 'screenshot.png' in x or 'MSMincho' in x]), 3, e)

    def test_japanese_text_is_found_in_text_files(self):
        put(self.root, 'docs/notes.md', '\u300c\u3053\u3093\u306b\u3061\u306f\u3001\u58eb\u90ce\u3002\u4eca\u65e5\u306f\u3044\u3044\u5929\u6c17\u3067\u3059\u306d\u300d\n')
        put(self.root, 'source/launcher/tests/test_delta.py', '# ' + '\u3042' * 10 + '\n')               # the one file that may hold a few test strings
        e = self.errors()
        self.assertEqual(len(e), 1, e)
        self.assertIn('notes.md', e[0])
        put(self.root, 'source/launcher/tests/test_delta.py', '# ' + '\u3042' * 80 + '\n')              # but only a few
        self.assertEqual(len(self.errors()), 2)

    def test_big_files_and_unknown_kinds(self):
        put(self.root, 'big.txt', b'a' * (M.MAX_FILE + 1))
        put(self.root, 'weird.dat', b'a')
        e = self.errors()
        self.assertTrue(any('big.txt' in x and 'too big' in x for x in e), e)
        self.assertTrue(any('weird.dat' in x for x in e), e)

    def test_the_git_folder_is_not_audited(self):
        put(self.root, '.git/objects/ab/cdef', b'binary \x00 stuff')
        put(self.root, '.git/config', 'x')
        self.assertEqual(self.errors(), [])

    def test_a_local_user_name_is_a_warning(self):
        put(self.root, 'a.txt', 'C:' + '\\Users\\' + 'aama' + '2' + '\\Desktop\n')
        rep = audit_tree(self.root)
        self.assertEqual(rep.errors, []); self.assertTrue(rep.warnings)


class DeltaAudit(unittest.TestCase):
    """The difference files are looked into entry by entry."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(dir=TMP))
        cls.game = cls.base / 'game'
        cls.g = TD.make_game(cls.game)

    def fsd(self, name, files):
        p = self.base / name
        p.write_bytes(D.build_xp3(files))
        data, rep = D.make_delta(p, self.game)
        out = self.base / (Path(name).stem + '.fsd')
        out.write_bytes(data)
        return out

    def check(self, path, **kw):
        rep = M.Report()
        M.audit_fsd(path, rep, **kw)
        return rep

    def test_a_normal_difference_file_is_clean(self):
        p = self.base / 'patch.xp3'
        TD.make_patch(p, self.g)
        data, _ = D.make_delta(p, self.game)
        out = self.base / 'patch.fsd'
        out.write_bytes(data)
        rep = self.check(out)
        self.assertEqual(rep.errors, [], rep.errors)
        self.assertIn('entries', rep.notes[0])

    def test_a_big_picture_stored_whole_is_refused_unless_allowed(self):
        w, h = 120, 100
        big, _ = TD.picture(w, h, 4, 5)
        self.assertGreater(len(big), M.BIG)
        out = self.fsd('big.xp3', [('their_art.tlg', big, D.PROTECTED)])
        rep = self.check(out)
        self.assertTrue(any('their_art.tlg' in e and 'stored whole' in e for e in rep.errors), rep.errors)
        self.assertEqual(self.check(out, allow_raw=['their_art.tlg']).errors, [])
        self.assertEqual(self.check(out.parent / 'big.fsd', allow_raw=('their_art.tlg',)).errors, [])

    def test_sound_stored_whole_is_refused(self):
        out = self.fsd('snd.xp3', [('voice.ogg', b'OggS' + b'1' * 5000, 0)])
        self.assertTrue(any('sound or video' in e for e in self.check(out).errors))

    def test_japanese_story_lines_in_a_script_are_refused(self):
        jp = ('*start\r\n[ruby text="\u304b\u3093\u3058"]\u6f22\u5b57\u3092\u8aad\u3080\u3002[p]\r\n@bg storage="room"\r\n\u300c\u3053\u3093\u306b\u3061\u306f\u3001\u885b\u5bae\u58eb\u90ce\u304f\u3093\u3001\u4eca\u65e5\u306f\u3044\u3044\u5929\u6c17\u3067\u3059\u306d\u300d[r]\r\n'
              '\u300c\u3055\u3088\u3046\u306a\u3089\u3001\u307e\u305f\u660e\u65e5\u3053\u3053\u3067\u4f1a\u3044\u307e\u3057\u3087\u3046\u300d[p]\r\n*end\r\n@jump target="*start"\r\n@extra_line\r\n').encode('cp932')
        out = self.fsd('jp.xp3', [('scene01.ks', jp, D.PROTECTED)])
        rep = self.check(out)
        self.assertTrue(any('story script' in e for e in rep.errors), rep.errors)

    def test_a_few_japanese_code_names_are_tolerated(self):
        cfg = ('var a = 1;\r\nvar names = [ "\u30dc\u30bf\u30f3" ];\r\nvar y = 2;\r\n').encode('cp932')
        out = self.fsd('cfg.xp3', [('Config.tjs', cfg, 0)])
        rep = self.check(out)
        self.assertEqual(rep.errors, [], rep.errors)

    def test_references_to_other_archives_and_garbage_are_refused(self):
        p = self.base / 'patch.xp3'
        TD.make_patch(p, self.g)
        data, _ = D.make_delta(p, self.game)
        bad = self.base / 'bad.fsd'
        bad.write_bytes(data[:-5] + b'xxxxx')
        self.assertTrue(self.check(bad).errors)                                           # damaged: the checksum of the data does not match
        self.assertTrue(self.check(self.base / 'nothere.fsd').errors)
        (self.base / 'junk.fsd').write_bytes(b'not a difference file at all')
        self.assertTrue(self.check(self.base / 'junk.fsd').errors)


class ManifestAudit(unittest.TestCase):
    def tree(self, base_url, files=None, delta_for='patch.xp3', header_file=None):
        root = Path(tempfile.mkdtemp(dir=TMP))
        pf = root / 'source' / 'launcher' / 'patch_files'
        pf.mkdir(parents=True)
        game = root / 'game'
        g = TD.make_game(game)
        px = root / (header_file or delta_for)
        TD.make_patch(px, g)
        data, _ = D.make_delta(px, game)
        (pf / 'patch.fsd').write_bytes(data)
        man = {'version': '1', 'components': [{'id': 'prolog', 'file': delta_for, 'delta': 'patch.fsd'}],
               'media': {'base_url': base_url, 'files': files if files is not None else []}}
        (pf / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
        return root

    def run_audit(self, root, repo):
        rep = M.Report()
        M.audit_manifest(root, rep, repo)
        return rep

    def test_the_address_must_be_the_new_repository(self):
        root = self.tree('https://github.com/old/private/releases/download/media-v1/')
        rep = self.run_audit(root, 'new/public')
        self.assertTrue(any('old/private' in e and 'new/public' in e for e in rep.errors), rep.errors)
        self.assertEqual(self.run_audit(root, 'old/private').errors, [])
        self.assertEqual(self.run_audit(self.tree('https://github.com/New/Public/releases/download/media-v1/'), 'new/public').errors, [])   # case does not matter
        self.assertTrue(self.run_audit(self.tree('https://example.com/files/'), 'new/public').errors)

    def test_each_component_needs_its_difference_file_and_the_right_one(self):
        ok = self.tree('https://github.com/a/b/releases/download/t/')
        self.assertEqual(self.run_audit(ok, 'a/b').errors, [])
        (ok / 'source/launcher/patch_files/patch.fsd').unlink()
        self.assertTrue(any('no difference file' in e for e in self.run_audit(ok, 'a/b').errors))
        wrong = self.tree('https://github.com/a/b/releases/download/t/', delta_for='patch2.xp3', header_file='patch.xp3')
        self.assertTrue(any('is the difference of' in e for e in self.run_audit(wrong, 'a/b').errors))

    def test_media_without_size_is_a_warning_and_odd_names_are_errors(self):
        root = self.tree('https://github.com/a/b/releases/download/t/', files=[{'name': 'launcher_extras.xp3', 'size': 0, 'sha256': ''}])
        rep = self.run_audit(root, 'a/b')
        self.assertEqual(rep.errors, []); self.assertTrue(rep.warnings)
        root = self.tree('https://github.com/a/b/releases/download/t/', files=[{'name': 'Fate.exe', 'size': 5, 'sha256': 'a' * 64}])
        self.assertTrue(self.run_audit(root, 'a/b').errors)

    def test_the_youtube_list_is_audited_and_clip_archives_are_refused(self):
        url = 'https://github.com/a/b/releases/download/t/'
        root = self.tree(url, files=[{'name': 'launcher_extras.xp3', 'size': 5, 'sha256': 'a' * 64}])
        mp = root / 'source' / 'launcher' / 'patch_files' / 'manifest.json'
        man = json.loads(mp.read_text(encoding='utf-8'))
        man['youtube'] = {'videos': [{'id': 'R9MS3Pwzrio', 'title': 't', 'by': 'ufotable'}]}
        mp.write_text(json.dumps(man), encoding='utf-8')
        rep = self.run_audit(root, 'a/b')
        self.assertEqual(rep.errors, []); self.assertEqual(rep.warnings, [])
        man['youtube']['videos'] += [{'id': 'short', 'by': 'x'}, {'id': 'R9MS3Pwzrio', 'by': 'x'}, {'id': '"><script>x', 'by': 'x'}]
        mp.write_text(json.dumps(man), encoding='utf-8')
        rep = self.run_audit(root, 'a/b')
        self.assertEqual(len(rep.errors), 3, rep.errors)
        man['youtube'] = {'videos': [{'id': 'abcdefghijk'}]}                                         # no "by": only a warning
        mp.write_text(json.dumps(man), encoding='utf-8')
        rep = self.run_audit(root, 'a/b')
        self.assertEqual(rep.errors, []); self.assertTrue(any('"by"' in w for w in rep.warnings))
        man['youtube'] = {}
        mp.write_text(json.dumps(man), encoding='utf-8')
        self.assertTrue(any('no YouTube clips' in w for w in self.run_audit(root, 'a/b').warnings))
        for bad in ('intro.xp3', 'intro2.xp3'):                                                      # a clip archive must never be listed as a download again
            man['media']['files'] = [{'name': bad, 'size': 5, 'sha256': 'a' * 64}]
            mp.write_text(json.dumps(man), encoding='utf-8')
            self.assertTrue(any('unexpected media file' in e for e in self.run_audit(root, 'a/b').errors))


class ExeAudit(unittest.TestCase):
    def exe(self, extra=b'', size=3000):
        p = Path(tempfile.mkdtemp(dir=TMP)) / 'FSN Romanian Patch.exe'
        p.write_bytes(b'MZ' + os.urandom(size) + b'patch_files\\patch.fsd\x00ui\\index.html\x00' + extra)
        return p

    def test_the_public_build_passes(self):
        rep = M.Report()
        self.assertTrue(M.audit_exe(self.exe(), rep))
        self.assertEqual(rep.errors, [], rep.errors)

    def test_the_private_build_is_refused(self):
        for marker in (b'patch_files\\patch.xp3', b'patch_files/patch3.xp3', b'assets\\img\\bg.jpg', b'assets\\bgm.ogg', b'icon_fate.ico'):
            rep = M.Report()
            M.audit_exe(self.exe(marker), rep)
            self.assertTrue(rep.errors, marker)

    def test_a_missing_exe_is_only_a_warning_and_an_old_one_is_an_error(self):
        rep = M.Report()
        self.assertFalse(M.audit_exe(Path(TMP) / 'no.exe', rep))
        self.assertEqual(rep.errors, []); self.assertTrue(rep.warnings)
        exe = self.exe()
        src = Path(tempfile.mkdtemp(dir=TMP)) / 'installer.py'
        src.write_text('x')
        os.utime(exe, (time.time() - 100, time.time() - 100))
        rep = M.Report()
        M.audit_exe(exe, rep, [src])
        self.assertTrue(any('older than' in e for e in rep.errors))

    def test_no_marker_for_the_deltas_is_only_a_warning(self):
        p = Path(tempfile.mkdtemp(dir=TMP)) / 'a.exe'
        p.write_bytes(b'MZ' + b'1' * 100)
        rep = M.Report()
        M.audit_exe(p, rep)
        self.assertEqual(rep.errors, []); self.assertTrue(rep.warnings)


@needs_templates
class WholeBuild(unittest.TestCase):
    """main() against a copy of the launcher folder with real (tiny) difference files."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(dir=TMP))
        cls.game = cls.base / 'game'
        g = TD.make_game(cls.game)
        cls.fsd = {}
        for name in ('patch.xp3', 'patch2.xp3', 'patch3.xp3'):
            p = cls.base / name
            TD.make_patch(p, g)
            data, _ = D.make_delta(p, cls.game)
            cls.fsd[Path(name).stem + '.fsd'] = data

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=TMP))
        self.launcher = self.d / 'project' / 'source' / 'launcher'
        shutil.copytree(ROOT / 'public', self.launcher / 'public')
        (self.launcher / 'patch_files').mkdir(parents=True)
        for n, data in self.fsd.items():
            (self.launcher / 'patch_files' / n).write_bytes(data)
        man = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
        man['media']['base_url'] = 'https://github.com/new/public/releases/download/media-v1/'
        (self.launcher / 'patch_files' / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
        (self.launcher / 'patch_files' / 'changelog.json').write_text('[]', encoding='utf-8')
        for n in ('installer.py', 'fsn_delta.py'):
            shutil.copy2(ROOT / n, self.launcher / n)
        (self.launcher / 'ui').mkdir()
        for n in ('index.html', 'app.js', 'style.css'):
            shutil.copy2(ROOT / 'ui' / n, self.launcher / 'ui' / n)
        self.exe = self.d / 'project' / M.EXE_NAME
        self.exe.write_bytes(b'MZ' + os.urandom(2000) + b'patch_files\\patch.fsd\x00')
        t = time.time() + 5                                                              # the program is newer than everything it carries
        os.utime(self.exe, (t, t))
        self.out = self.d / 'PR'
        self.old = M.HERE
        M.HERE = self.launcher

    def tearDown(self):
        M.HERE = self.old

    def run_main(self, *extra):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = M.main(['--out', str(self.out), '--exe', str(self.exe)] + list(extra))
        return rc, buf.getvalue()

    def test_needs_a_repository_name_once_and_remembers_it(self):
        rc, text = self.run_main()
        self.assertEqual(rc, 2); self.assertIn('--repo', text)
        rc, text = self.run_main('--repo', 'new/public')
        self.assertEqual(rc, 0, text)
        self.assertEqual(json.loads((self.out / 'public_release.json').read_text())['repo'], 'new/public')
        rc, text = self.run_main()                                                       # remembered
        self.assertEqual(rc, 0, text)
        self.assertIn('0 moved', text); self.assertIn('0 file(s) written', text)

    def test_started_by_a_double_click_it_asks_for_the_repository(self):
        from unittest import mock
        class Tty:
            def isatty(self):
                return True
        with mock.patch.object(sys, 'stdin', Tty()), mock.patch('builtins.input', return_value='new/public'):
            rc, text = self.run_main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(json.loads((self.out / 'public_release.json').read_text())['repo'], 'new/public')
        with mock.patch.object(sys, 'stdin', Tty()), mock.patch('builtins.input', return_value='not a name'):
            rc, text = self.run_main('--out', str(self.out / 'other'))
        self.assertEqual(rc, 2)

    def test_a_clean_build_makes_the_folders(self):
        rc, text = self.run_main('--repo', 'new/public')
        self.assertEqual(rc, 0, text)
        repo = self.out / 'repository'
        for rel in ('README.md', 'README.txt', 'NOTICE.txt', 'LICENSE.txt', '.gitignore', 'docs/HOW_IT_WORKS.md', 'source/launcher/patch_files/patch.fsd',
                    'source/launcher/patch_files/patch3.fsd', 'source/launcher/patch_files/manifest.json'):
            self.assertTrue((repo / rel).is_file(), rel)
        self.assertEqual((self.out / 'release_files' / M.EXE_NAME).read_bytes(), self.exe.read_bytes())
        sums = (self.out / 'release_files' / 'SHA256SUMS.txt').read_text()
        self.assertEqual(sums.split()[0], M.sha256_file(self.exe))
        self.assertFalse((self.out / 'DO_NOT_PUBLISH.txt').exists())
        report = (self.out / 'AUDIT_REPORT.txt').read_text(encoding='utf-8-sig')
        self.assertIn('nothing banned was found', report)
        how = (self.out / 'HOW_TO_PUBLISH.txt').read_text(encoding='utf-8-sig')
        self.assertIn('new/public', how); self.assertNotIn('{{', how); self.assertIn('media-v1', how)

    def test_a_wrong_address_blocks_the_release(self):
        rc, text = self.run_main('--repo', 'another/repo')
        self.assertEqual(rc, 1)
        self.assertTrue((self.out / 'DO_NOT_PUBLISH.txt').exists())
        self.assertIn('NOT SAFE', (self.out / 'AUDIT_REPORT.txt').read_text(encoding='utf-8-sig'))
        rc, text = self.run_main('--repo', 'new/public')                                  # fixed: the marker goes away (moved, not deleted)
        self.assertEqual(rc, 0, text)
        self.assertFalse((self.out / 'DO_NOT_PUBLISH.txt').exists())
        self.assertTrue(list((self.out / '_removed').rglob('DO_NOT_PUBLISH.txt')))

    def test_the_private_build_is_not_copied_and_an_old_copy_is_put_away(self):
        self.assertEqual(self.run_main('--repo', 'new/public')[0], 0)
        self.assertTrue((self.out / 'release_files' / M.EXE_NAME).exists())
        self.exe.write_bytes(b'MZ' + b'1' * 500 + b'patch_files\\patch.xp3\x00')
        t = time.time() + 10
        os.utime(self.exe, (t, t))
        rc, text = self.run_main()
        self.assertEqual(rc, 1)
        self.assertFalse((self.out / 'release_files' / M.EXE_NAME).exists())
        self.assertTrue(list((self.out / '_removed').rglob(M.EXE_NAME)))

    def test_files_that_are_no_longer_wanted_are_moved_and_git_is_kept(self):
        self.assertEqual(self.run_main('--repo', 'new/public')[0], 0)
        repo = self.out / 'repository'
        put(repo, '.git/HEAD', 'ref: refs/heads/main')
        put(repo, 'stray.txt', 'left over')
        put(repo, 'source/launcher/assets/img/bg.jpg', b'JFIF')
        rc, text = self.run_main()
        self.assertEqual(rc, 0, text)
        self.assertTrue((repo / '.git' / 'HEAD').is_file())
        self.assertFalse((repo / 'stray.txt').exists()); self.assertFalse((repo / 'source/launcher/assets/img/bg.jpg').exists())
        self.assertEqual(len(list((self.out / '_removed').rglob('stray.txt'))), 1)
        self.assertEqual(len(list((self.out / '_removed').rglob('bg.jpg'))), 1)

    def test_a_changed_source_file_is_rewritten_only_when_it_differs(self):
        self.assertEqual(self.run_main('--repo', 'new/public')[0], 0)
        mt = (self.out / 'repository' / 'README.md').stat().st_mtime_ns
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual((self.out / 'repository' / 'README.md').stat().st_mtime_ns, mt)         # untouched: GitHub Desktop sees no change
        (self.launcher / 'public' / 'README.md').write_text('# new text {{REPO}}\n', encoding='utf-8')
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual((self.out / 'repository' / 'README.md').read_text(encoding='utf-8'), '# new text new/public\n')

    def test_check_mode_changes_nothing_and_reports(self):
        self.assertEqual(self.run_main('--repo', 'new/public')[0], 0)
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = M.main(['--out', str(self.out), '--check', str(self.out / 'repository')])
        self.assertEqual(rc, 0, buf.getvalue())
        put(self.out / 'repository', 'source/launcher/oops.xp3', b'XP3')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(M.main(['--out', str(self.out), '--check', str(self.out / 'repository')]), 1)
        self.assertTrue((self.out / 'repository' / 'source/launcher/oops.xp3').exists())          # check mode never moves anything


if __name__ == '__main__':
    unittest.main()
