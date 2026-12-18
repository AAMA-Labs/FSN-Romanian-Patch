"""Tests of the update prompt of installer.py: the look at GitHub's newest release, the checks before anything is replaced, the replacement
itself (with a fake GitHub on the loopback address; nothing is started for real) and the ways it can go wrong.
    python -m unittest tests.test_update"""
import hashlib, http.server, json, os, shutil, sys, tempfile, threading, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnupd_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
os.environ.setdefault('FSN_NO_YOUTUBE', '1')          # the clips of these tests are files; the YouTube clips have their own tests (test_youtube.py)
import installer as I

OLD = b'MZ' + b'old program ' * 100000          # ~1.2 MB: the program that runs
NEW = b'MZ' + b'new program ' * 100000
SUMS_NAME = 'SHA256SUMS.txt'


def sha(b): return hashlib.sha256(b).hexdigest()


class Fake:
    """A fake GitHub: /repos/o/r/releases/latest (the release list answer) and the files it points at."""

    def __init__(self):
        self.routes, self.hits = {}, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *a): pass

            def do_GET(self):
                outer.hits.append(self.path)
                r = outer.routes.get(self.path)
                if r is None:
                    self.send_error(404); return
                code, body = r[0], r[1]
                if callable(body): body = body()
                self.send_response(code)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def release(self, exe=NEW, name='FSN.Romanian.Patch.exe', digest=True, sums=False, tag='v0.8.2', **extra):
        a = {'name': name, 'size': len(exe), 'state': 'uploaded', 'browser_download_url': self.base + '/dl/' + name}
        if digest: a['digest'] = 'sha256:' + sha(exe)
        assets = [a]
        self.routes['/dl/' + name] = (200, exe)
        if sums:
            self.routes['/dl/' + SUMS_NAME] = (200, ('%s  %s\r\n' % (sha(exe), 'FSN Romanian Patch.exe')).encode())
            assets.append({'name': SUMS_NAME, 'size': 100, 'state': 'uploaded', 'browser_download_url': self.base + '/dl/' + SUMS_NAME})
        rel = {'tag_name': tag, 'name': 'Launcher ' + tag, 'draft': False, 'prerelease': False, 'assets': assets}
        rel.update(extra)
        self.routes['/repos/o/r/releases/latest'] = (200, json.dumps(rel).encode())
        return rel

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()


class FakeProc:
    def __init__(self, code=None): self.code = code
    def poll(self): return self.code


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(TMP) / self._testMethodName
        self.d.mkdir()
        self.gh = Fake()
        self.exe = self.d / 'prog' / 'FSN Romanian Patch.exe'
        self.exe.parent.mkdir()
        self.exe.write_bytes(OLD)
        patch = self.d / 'patch'
        patch.mkdir()
        man = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
        man['media'] = {'base_url': 'https://github.com/o/r/releases/download/media-v1/', 'files': man.get('media', {}).get('files', [])}
        (patch / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
        for c in man['components']:                           # the downloadable program: difference files only
            if c.get('delta'): (patch / c['delta']).write_bytes(b'x')
        self.patch = patch
        os.environ['FSN_TEST_UPDATE_API'] = self.gh.base + '/repos/o/r/releases/latest'
        os.environ['FSN_TEST_UPDATE_EXE'] = str(self.exe)
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        self.core = I.Core(patch=patch, config=self.d / 'cfg.json')
        self.core.save_config(notice_ok=I.NOTICE_VERSION)
        self.core.update_wait = 0.3

    def tearDown(self):
        self.gh.stop()
        for k in ('FSN_TEST_UPDATE_API', 'FSN_TEST_UPDATE_EXE', 'FSN_TEST_NO_LAUNCH'):
            os.environ.pop(k, None)

    def wait_applied(self, timeout=15):
        t = time.time()
        while time.time() - t < timeout:
            ev = [e for e in self.core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'update']
            if ev: return ev[-1]
            time.sleep(0.02)
        self.fail('the update did not finish')

    # ---- looking
    def test_a_newer_release_is_offered(self):
        self.gh.release()
        r = self.core.update_check()
        self.assertEqual(r['state'], 'available'); self.assertEqual(r['tag'], 'v0.8.2'); self.assertEqual(r['size'], len(NEW))
        self.assertEqual(self.core.update_page()['url'], 'https://github.com/o/r/releases/latest')

    def test_the_same_program_is_not_offered(self):
        self.gh.release(exe=OLD)
        self.assertEqual(self.core.update_check()['state'], 'current')

    def test_the_checksum_may_come_from_the_sums_file(self):
        self.gh.release(digest=False, sums=True)                              # the asset is "FSN.Romanian.Patch.exe", the list says "FSN Romanian Patch.exe"
        self.assertEqual(self.core.update_check()['state'], 'available')
        self.gh.release(exe=OLD, digest=False, sums=True)
        self.assertEqual(self.core.update_check()['state'], 'current')

    def test_no_checksum_means_no_offer(self):
        self.gh.release(digest=False, sums=False)
        r = self.core.update_check()
        self.assertEqual(r['state'], 'error')                                 # it cannot tell, so it never offers

    def test_the_page_never_sees_the_addresses(self):
        self.gh.release()
        out = I.Api(self.core).update_check()
        self.assertEqual(out['state'], 'available')
        self.assertFalse([k for k in out if k.startswith('_')]); self.assertNotIn(self.gh.base, json.dumps(out))

    def test_drafts_and_prereleases_are_ignored(self):
        self.gh.release(prerelease=True)
        self.assertEqual(self.core.update_check()['state'], 'current')

    def test_switched_off_asks_nothing(self):
        self.gh.release()
        self.assertTrue(self.core.set_updates(False)['ok'])
        self.assertEqual(self.core.update_check()['state'], 'off'); self.assertEqual(self.gh.hits, [])
        self.assertFalse(self.core.updates_on())
        self.core.set_updates(True)
        self.assertEqual(self.core.update_check()['state'], 'available')

    def test_nothing_is_asked_before_the_terms_are_confirmed(self):
        self.gh.release()
        cfg = self.core.load_config(); cfg.pop('notice_ok')
        self.core.config_path.write_text(json.dumps(cfg), encoding='utf-8')
        self.assertEqual(self.core.update_check()['state'], 'wait'); self.assertEqual(self.gh.hits, [])

    def test_only_the_downloaded_program_checks(self):
        self.gh.release()
        (self.patch / 'patch.xp3').write_bytes(b'x')                          # the author's private build carries the finished patch
        self.assertEqual(self.core.update_check()['state'], 'unsupported'); self.assertEqual(self.gh.hits, [])
        (self.patch / 'patch.xp3').unlink()
        os.environ.pop('FSN_TEST_UPDATE_EXE')                                 # and a run from the sources has no program file to replace
        self.assertEqual(self.core.update_check()['state'], 'unsupported')

    def test_a_broken_github_is_quiet(self):
        self.assertEqual(self.core.update_check()['state'], 'error')           # 404
        self.gh.routes['/repos/o/r/releases/latest'] = (500, b'oops')
        self.assertEqual(self.core.update_check()['state'], 'error')
        self.gh.routes['/repos/o/r/releases/latest'] = (200, b'not json')
        self.assertEqual(self.core.update_check()['state'], 'error')
        self.gh.stop()
        self.assertEqual(self.core.update_check()['state'], 'error')           # nobody answers

    def test_an_address_outside_the_repository_is_refused(self):
        rel = self.gh.release()
        rel['assets'][0]['browser_download_url'] = 'https://evil.example/FSN.exe'
        self.gh.routes['/repos/o/r/releases/latest'] = (200, json.dumps(rel).encode())
        self.assertEqual(self.core.update_check()['state'], 'error')
        for url in ('http://github.com/o/r/releases/download/v1/x.exe', 'https://github.com/other/repo/releases/download/v1/x.exe',
                    'https://github.com.evil.example/o/r/releases/download/v1/x.exe', 'file:///etc/passwd'):
            os.environ.pop('FSN_TEST_UPDATE_API')
            with self.assertRaises(I.MediaFatal): I.check_update_url(url, ('o', 'r'))
            os.environ['FSN_TEST_UPDATE_API'] = 'x'

    def test_the_repository_comes_from_the_download_address(self):
        self.assertEqual(I.github_repo('https://github.com/AAMA-Labs/FSN-Romanian-Patch/releases/download/media-v1/'), ('AAMA-Labs', 'FSN-Romanian-Patch'))
        for bad in ('http://github.com/a/b/releases/', 'https://example.com/a/b/releases/', '', None, 'https://github.com/a/b/'):
            self.assertIsNone(I.github_repo(bad))

    # ---- doing it
    def test_the_update_replaces_the_program_and_starts_it(self):
        self.gh.release()
        self.assertEqual(self.core.update_check()['state'], 'available')
        called = []
        r = self.core.update_apply(done=called.append)
        self.assertEqual(r, {'started': True, 'error': ''})
        ev = self.wait_applied()
        self.assertTrue(ev['ok'], ev)
        self.assertEqual(self.exe.read_bytes(), NEW)                                   # the new program has the old one's name
        self.assertEqual(self.exe.with_name(self.exe.name + '.old').read_bytes(), OLD)  # and the old one waits beside it
        self.assertFalse(self.exe.with_name(self.exe.name + '.new').exists())
        self.assertEqual(self.core.launched, [str(self.exe)])
        for _ in range(100):
            if called: break
            time.sleep(0.02)
        self.assertEqual(called, [True])                                               # the window may close
        self.assertTrue([e for e in self.core.events.since(0) if e.get('job') == 'update' and e['kind'] == 'progress'])
        self.core.update_cleanup()                                                     # the next start tidies up
        self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name])

    def test_a_tampered_download_is_never_installed(self):
        self.gh.release()
        self.core.update_check()
        bad = b'MZ' + b'evil program ' * 100000
        bad = bad[:len(NEW)].ljust(len(NEW), b'x')                                      # same size, other content
        self.gh.routes['/dl/FSN.Romanian.Patch.exe'] = (200, bad)
        self.assertTrue(self.core.update_apply()['started'])
        ev = self.wait_applied()
        self.assertFalse(ev['ok']); self.assertIn('suma de control', ev['error'])
        self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name]); self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertEqual(self.core.launched, [])

    def test_a_short_download_is_never_installed(self):
        self.gh.release()
        self.core.update_check()
        self.gh.routes['/dl/FSN.Romanian.Patch.exe'] = (200, NEW[:len(NEW) // 2])
        self.assertTrue(self.core.update_apply()['started'])
        ev = self.wait_applied()
        self.assertFalse(ev['ok']); self.assertEqual(self.exe.read_bytes(), OLD); self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name])
        self.assertFalse(self.core.update_busy)

    def test_something_that_is_not_a_program_is_never_installed(self):
        notexe = b'PK' + b'zip file ' * 200000
        self.gh.release(exe=notexe)
        self.core.update_check()
        self.assertTrue(self.core.update_apply()['started'])
        ev = self.wait_applied()
        self.assertFalse(ev['ok']); self.assertIn('nu este un program', ev['error']); self.assertEqual(self.exe.read_bytes(), OLD)

    def test_when_the_new_program_does_not_stay_up_the_old_one_comes_back(self):
        self.gh.release()
        self.core.update_check()
        self.core._spawn_new = lambda exe: FakeProc(code=3)                              # it dies at once
        called = []
        self.assertTrue(self.core.update_apply(done=called.append)['started'])
        ev = self.wait_applied()
        self.assertFalse(ev['ok']); self.assertIn('s-a oprit', ev['error'])
        self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name])
        time.sleep(0.2); self.assertEqual(called, [])                                    # and the window stays open

    def test_a_new_program_that_stays_up_is_kept(self):
        self.gh.release()
        self.core.update_check()
        self.core._spawn_new = lambda exe: FakeProc(code=None)
        called = []
        self.assertTrue(self.core.update_apply(done=called.append)['started'])
        self.assertTrue(self.wait_applied()['ok']); self.assertEqual(self.exe.read_bytes(), NEW)

    def _scripts(self, new_body):
        """Programs that are shell scripts, so that the real start of a process can be tried on any computer."""
        pad = b'#' * (1 << 20)
        self.exe.write_bytes(b'#!/bin/sh\nsleep 0\n' + pad)
        self.new_exe = b'#!/bin/sh\n' + new_body + b'\n' + pad
        self.core.exe_magic = b'#!'
        self.gh.release(exe=self.new_exe)

    def test_the_new_program_really_starts_as_its_own_process(self):
        self._scripts(b'sleep 4')
        os.environ.pop('FSN_TEST_NO_LAUNCH')
        os.environ['_MEIPASS2'] = '/tmp/old-unpack'; os.environ['_PYI_APPLICATION_HOME_DIR'] = '/tmp/x'
        seen = {}
        real = I.subprocess.Popen
        def fake(args, **kw):
            seen.update(kw); seen['args'] = args
            return real(['sh', args[0]], **kw)
        I.subprocess.Popen = fake
        self.addCleanup(lambda: setattr(I.subprocess, 'Popen', real))
        self.addCleanup(lambda: (os.environ.pop('_MEIPASS2', None), os.environ.pop('_PYI_APPLICATION_HOME_DIR', None)))
        self.core.update_wait = 1.0
        self.assertEqual(self.core.update_check()['state'], 'available')
        self.assertTrue(self.core.update_apply()['started'])
        self.assertTrue(self.wait_applied()['ok'])
        env = seen['env']
        self.assertEqual(env.get('PYINSTALLER_RESET_ENVIRONMENT'), '1'); self.assertEqual(env.get('FSN_UPDATED'), '1')
        self.assertFalse([k for k in env if k.startswith('_MEI') or k.startswith('_PYI')])    # nothing of the old program's unpacked files is passed on
        self.assertEqual(seen['cwd'], str(self.exe.parent)); self.assertEqual(seen['args'], [str(self.exe)])
        self.assertEqual(self.exe.read_bytes(), self.new_exe)

    def test_a_new_program_that_exits_at_once_is_taken_back(self):
        self._scripts(b'exit 7')
        os.environ.pop('FSN_TEST_NO_LAUNCH')
        real = I.subprocess.Popen
        I.subprocess.Popen = lambda args, **kw: real(['sh', args[0]], **kw)
        self.addCleanup(lambda: setattr(I.subprocess, 'Popen', real))
        old_bytes = self.exe.read_bytes()
        self.core.update_wait = 1.5
        self.assertEqual(self.core.update_check()['state'], 'available')
        self.assertTrue(self.core.update_apply()['started'])
        ev = self.wait_applied()
        self.assertFalse(ev['ok']); self.assertIn('s-a oprit', ev['error'])
        self.assertEqual(self.exe.read_bytes(), old_bytes); self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name])

    def test_it_waits_for_the_installer_and_the_downloads(self):
        self.gh.release(); self.core.update_check()
        self.core.busy = True
        r = self.core.update_apply(); self.assertFalse(r['started']); self.assertEqual(self.exe.read_bytes(), OLD)
        self.core.busy = False; self.core.media_busy = True
        self.assertFalse(self.core.update_apply()['started'])
        self.core.media_busy = False
        self.assertTrue(self.core.update_apply()['started']); self.wait_applied()
        self.assertFalse(self.core.update_apply()['started'])                            # done: nothing more to install

    def test_nothing_to_install_without_a_look_first(self):
        r = self.core.update_apply()
        self.assertFalse(r['started']); self.assertEqual(self.gh.hits, [])

    def test_a_folder_that_cannot_be_written_falls_back_to_the_page(self):
        self.gh.release(); self.core.update_check()
        saved = I.Core.__dict__['_can_write_into']
        I.Core._can_write_into = staticmethod(lambda d: False)
        try:
            r = self.core.update_apply()
        finally:
            I.Core._can_write_into = saved
        self.assertFalse(r['started']); self.assertTrue(r.get('page')); self.assertEqual(self.exe.read_bytes(), OLD)

    def test_leftovers_are_tidied_at_the_start(self):
        for suffix in ('.old', '.new'):
            self.exe.with_name(self.exe.name + suffix).write_bytes(b'leftover')
        self.core.update_cleanup()
        self.assertEqual(sorted(os.listdir(self.exe.parent)), [self.exe.name]); self.assertEqual(self.exe.read_bytes(), OLD)


if __name__ == '__main__':
    unittest.main()
