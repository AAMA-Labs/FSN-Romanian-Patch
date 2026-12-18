"""Tests of the restart after the download (installer.py: restart_self) and of the way config.json is saved (all at once, under a lock).
    python -m unittest tests.test_restart"""
import json, os, sys, tempfile, threading, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnrst_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
os.environ.setdefault('FSN_NO_YOUTUBE', '1')          # the clips of these tests are files; the YouTube clips have their own tests (test_youtube.py)
import installer as I


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(TMP) / self._testMethodName
        self.d.mkdir()
        self.core = I.Core(config=self.d / 'cfg.json')
        self.core.restart_wait = 0.4
        self.closed = []
        for k in ('FSN_TEST_NO_LAUNCH', 'FSN_NO_AUTORESTART'):
            os.environ.pop(k, None)

    def tearDown(self):
        for k in ('FSN_TEST_NO_LAUNCH', 'FSN_NO_AUTORESTART'):
            os.environ.pop(k, None)

    def wait_done(self, timeout=10):
        t = time.time()
        while time.time() - t < timeout:
            ev = [e for e in self.core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'restart']
            if ev: return ev[-1]
            time.sleep(0.02)
        self.fail('the restart did not finish')

    # ---- when it is wanted
    def test_on_by_default_and_switchable(self):
        self.assertTrue(self.core.auto_restart_on())
        self.core.save_config(auto_restart=False)
        self.assertFalse(self.core.auto_restart_on())
        self.core.save_config(auto_restart=True)
        self.assertTrue(self.core.auto_restart_on())
        os.environ['FSN_NO_AUTORESTART'] = '1'
        self.assertFalse(self.core.auto_restart_on())

    def test_the_page_is_told(self):
        api = I.Api(self.core)
        self.assertIs(api.info()['auto_restart'], True)
        os.environ['FSN_NO_AUTORESTART'] = '1'
        self.assertIs(api.info()['auto_restart'], False)

    # ---- how the program starts itself again
    def test_command_of_a_program_run_from_the_sources(self):
        c = self.core.restart_command()
        self.assertEqual(c[0], sys.executable)
        self.assertTrue(c[1].endswith('.py'))

    def test_command_of_the_exe(self):
        old = getattr(sys, 'frozen', None)
        sys.frozen = True
        self.addCleanup(lambda: delattr(sys, 'frozen') if old is None else setattr(sys, 'frozen', old))
        self.assertEqual(self.core.restart_command(), [sys.executable] + sys.argv[1:])

    # ---- never in the middle of something
    def test_not_while_something_runs(self):
        for attr in ('busy', 'media_busy', 'update_busy'):
            setattr(self.core, attr, True)
            r = self.core.restart_self(done=self.closed.append)
            self.assertFalse(r['started'], attr)
            self.assertTrue(r['error'])
            setattr(self.core, attr, False)
        self.assertEqual(self.closed, [])
        self.assertEqual(self.core.launched, [])

    def test_only_one_restart_at_a_time(self):
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        self.core.restart_busy = True
        self.assertFalse(self.core.restart_self()['started'])

    # ---- the restart itself
    def test_a_new_copy_is_started_and_the_old_window_closes(self):
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        r = self.core.restart_self(done=self.closed.append)
        self.assertTrue(r['started'])
        ev = self.wait_done()
        self.assertTrue(ev['ok'])
        t = time.time()
        while not self.closed and time.time() - t < 3: time.sleep(0.02)
        self.assertEqual(self.closed, [True])
        self.assertEqual(self.core.launched, [sys.executable])
        self.assertFalse(self.core.restart_busy)

    def test_a_real_process_gets_a_clean_environment(self):
        """The new copy must not inherit the folder the old one unpacked itself into (it is deleted when the old one closes)."""
        out = self.d / 'env.json'
        script = self.d / 'child.py'
        script.write_text('import json, os, sys, time\nopen(%r, "w").write(json.dumps({"keys": sorted(os.environ), "args": sys.argv[1:], "reset": os.environ.get("PYINSTALLER_RESET_ENVIRONMENT"), "updated": os.environ.get("FSN_UPDATED")}))\ntime.sleep(3)\n' % str(out), encoding='utf-8')
        os.environ['_MEIPASS2'] = 'C:\\leftover'
        os.environ['_PYI_APPLICATION_HOME_DIR'] = 'C:\\leftover'
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('_MEIPASS2', '_PYI_APPLICATION_HOME_DIR')])
        self.core.restart_command = lambda: [sys.executable, str(script), '--browser']
        procs = []
        real = I.subprocess.Popen
        I.subprocess.Popen = lambda *a, **kw: procs.append(real(*a, **kw)) or procs[-1]
        self.addCleanup(lambda: setattr(I.subprocess, 'Popen', real))
        self.assertTrue(self.core.restart_self(done=self.closed.append)['started'])
        ev = self.wait_done()
        self.assertTrue(ev['ok'], ev)
        for p in procs:
            self.addCleanup(lambda p=p: p.poll() is None and p.kill())
        got = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual(got['args'], ['--browser'])
        self.assertEqual(got['reset'], '1')
        self.assertEqual(got['updated'], '1')
        self.assertFalse([k for k in got['keys'] if k.startswith('_MEI') or k.startswith('_PYI')], got['keys'])

    def test_a_copy_that_dies_at_once_keeps_the_old_window_open(self):
        script = self.d / 'dies.py'
        script.write_text('import sys\nsys.exit(3)\n', encoding='utf-8')
        self.core.restart_command = lambda: [sys.executable, str(script)]
        self.core.restart_wait = 5
        self.assertTrue(self.core.restart_self(done=self.closed.append)['started'])
        ev = self.wait_done()
        self.assertFalse(ev['ok'])
        self.assertIn('Închide-l', ev['error'])
        time.sleep(0.2)
        self.assertEqual(self.closed, [])
        self.assertFalse(self.core.restart_busy)
        self.core.restart_wait = 0.4
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        self.assertTrue(self.core.restart_self(done=self.closed.append)['started'], 'and it can be tried again')

    def test_a_program_that_cannot_be_started(self):
        self.core.restart_command = lambda: [str(self.d / 'nothing-here.exe')]
        self.assertTrue(self.core.restart_self(done=self.closed.append)['started'])
        ev = self.wait_done()
        self.assertFalse(ev['ok'])
        self.assertEqual(self.closed, [])


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(TMP) / self._testMethodName
        self.d.mkdir()
        self.core = I.Core(config=self.d / 'config.json')

    def test_saved_all_at_once_without_leftovers(self):
        self.core.save_config(game='G', notice_ok='3')
        self.assertEqual(json.loads((self.d / 'config.json').read_text(encoding='utf-8')), {'game': 'G', 'notice_ok': '3'})
        self.assertEqual(sorted(p.name for p in self.d.iterdir() if p.name.startswith('config')), ['config.json'])

    def test_settings_survive_many_saves_at_once(self):
        """The page's requests, the download and the updater all save settings from different threads: a read that meets a half-written file
        used to see nothing, and the save that followed wrote a config holding only its own key."""
        self.core.save_config(game='G', notice_ok='3', media='on')
        stop, bad = threading.Event(), []

        def reader():
            while not stop.is_set():
                c = self.core.load_config()
                if c.get('game') != 'G' or c.get('notice_ok') != '3' or c.get('media') != 'on': bad.append(c)

        def writer(i):
            for k in range(150): self.core.save_config(**{'k%d' % i: k})
        rs = [threading.Thread(target=reader) for _ in range(2)]
        ws = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
        for t in rs + ws: t.start()
        for t in ws: t.join()
        stop.set()
        for t in rs: t.join()
        self.assertEqual(bad, [])
        c = self.core.load_config()
        self.assertEqual((c.get('game'), c.get('notice_ok'), c.get('media')), ('G', '3', 'on'))
        self.assertEqual([c.get('k%d' % i) for i in range(4)], [149] * 4)

    def test_a_config_that_is_not_an_object_is_ignored(self):
        (self.d / 'config.json').write_text('[1, 2]', encoding='utf-8')
        self.assertEqual(self.core.load_config(), {})
        self.core.save_config(a=1)
        self.assertEqual(self.core.load_config(), {'a': 1})

    def test_a_missing_or_damaged_config_is_empty(self):
        self.assertEqual(self.core.load_config(), {})
        (self.d / 'config.json').write_text('{"game": ', encoding='utf-8')
        self.assertEqual(self.core.load_config(), {})

    def test_choices_and_stamp_use_the_same_safe_write(self):
        self.core.save_config(game='G', notice_ok='3', media='on', intro_last='x')
        self.assertTrue(self.core.reset_choices()['ok'])
        c = self.core.load_config()
        self.assertEqual(c, {'game': 'G'})
        os.environ['FSN_TEST_STAMP'] = 'A'
        self.addCleanup(lambda: os.environ.pop('FSN_TEST_STAMP', None))
        self.core.check_fresh_install()
        self.assertEqual(self.core.load_config().get('install_stamp'), 'A')

class GateTests(unittest.TestCase):
    """Two quick clicks must never start the same job twice, and nothing may start while the launcher restarts."""
    def setUp(self):
        self.d = Path(TMP) / self._testMethodName
        self.d.mkdir()
        self.core = I.Core(config=self.d / 'cfg.json')

    def test_nothing_starts_while_the_launcher_restarts(self):
        self.core.restart_busy = True
        self.assertFalse(self.core.run_job('install', self.d, ['x'])['started'])
        self.assertFalse(self.core.media_allow()['started'])
        self.assertFalse(self.core.update_apply()['started'])
        self.assertFalse(self.core.busy or self.core.media_busy or self.core.update_busy)

    def test_a_second_install_is_refused_while_the_first_runs(self):
        self.core.busy = True
        r = self.core.run_job('install', self.d, ['x'])
        self.assertFalse(r['started'])
        self.assertTrue(r['error'])

    def test_many_clicks_at_once_start_one_job(self):
        gate = threading.Event()
        started = []
        self.core.install = lambda folder, ids: gate.wait(5)      # a job that takes a while
        res, lock = [], threading.Lock()

        def click():
            r = self.core.run_job('install', self.d, ['x'])
            with lock:
                res.append(r['started'])
        ts = [threading.Thread(target=click) for _ in range(12)]
        for t in ts: t.start()
        for t in ts: t.join()
        gate.set()
        self.assertEqual(sum(1 for r in res if r), 1, res)
        t0 = time.time()
        while self.core.busy and time.time() - t0 < 10: time.sleep(0.02)
        self.assertFalse(self.core.busy)


class ServerTests(unittest.TestCase):
    """The local web server: no way past the permission check for the art, and no huge request bodies."""
    @classmethod
    def setUpClass(cls):
        import http.client
        cls.http = http.client
        d = Path(TMP) / 'server'
        d.mkdir()
        cls.api = I.Api(I.Core(config=d / 'cfg.json'))
        cls.srv, cls.token = I.make_server(cls.api)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, path):
        c = self.http.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.request('GET', path)
            r = c.getresponse()
            r.read()
            return r.status
        finally:
            c.close()

    def test_the_page_is_served(self):
        self.assertEqual(self.get('/index.html'), 200)

    def test_paths_cannot_leave_the_assets_folder(self):
        for p in ('/assets/../installer.py', '/assets/../../installer.py', '/assets/%2e%2e/installer.py', '/assets//etc/passwd', '/assets/..\\installer.py'):
            self.assertEqual(self.get(p), 404, p)

    def test_art_is_refused_without_permission_even_with_dots_in_the_path(self):
        assets = Path(I.__file__).resolve().parent / 'assets'
        names = sorted(f.name for f in assets.glob('*') if f.is_file())
        refused = [n for n in names if not self.api._core.asset_allowed(n)]
        self.assertTrue(refused or not names, 'the test needs at least one asset that is refused without permission')
        for n in refused:
            for form in (n, './' + n, './/' + n, 'x/../' + n):
                self.assertEqual(self.get('/assets/' + form), 404, form)

    def test_a_huge_post_body_is_refused(self):
        c = self.http.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.putrequest('POST', '/api/info')
            c.putheader('X-Token', self.token)
            c.putheader('Content-Type', 'application/json')
            c.putheader('Content-Length', str(8 * 1048576))
            c.endheaders()
            r = c.getresponse()
            body = r.read().decode('utf-8')
            self.assertEqual(r.status, 500)
            self.assertIn('prea mare', body)
        finally:
            c.close()

    def test_a_normal_post_works_and_a_wrong_token_does_not(self):
        c = self.http.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.request('POST', '/api/info', body='[]', headers={'X-Token': self.token, 'Content-Type': 'application/json'})
            r = c.getresponse(); r.read()
            self.assertEqual(r.status, 200)
            c.request('POST', '/api/info', body='[]', headers={'X-Token': 'wrong', 'Content-Type': 'application/json'})
            r = c.getresponse(); r.read()
            self.assertEqual(r.status, 403)
        finally:
            c.close()


if __name__ == '__main__':
    unittest.main()
