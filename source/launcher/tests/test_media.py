"""Tests of the v0.8 features of installer.py: the promotional clips (allow / download / remove), the terms version, the link table,
volume and language. The download is tried against a small local HTTP server.
    FSN_TOOLS=<folder with fsn_pack.py> python -m unittest tests.test_media"""
import hashlib, http.server, json, os, re, shutil, ssl, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TOOLS = os.environ.get('FSN_TOOLS')
sys.path.insert(0, TOOLS) if TOOLS else None
TMP = tempfile.mkdtemp(prefix='fsnmedia_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
import installer as I
import pack_intro as PI


class Srv:
    """A tiny download server. mode: range (normal), norange (ignores Range: sends all), cut (the first request breaks off half way),
    slow (small pieces with pauses), 404."""

    def __init__(self, files, tls=None):
        self.files, self.mode, self.log, self.cut_once = files, 'range', [], True
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a):
                pass

            def do_GET(self):
                data = outer.files.get(self.path)
                rng = self.headers.get('Range')
                outer.log.append((self.path, rng))
                if outer.mode == '404' or data is None:
                    self.send_error(404)
                    return
                start, code = 0, 200
                if rng and outer.mode != 'norange':
                    start, code = int(re.match(r'bytes=(\d+)-', rng).group(1)), 206
                body = data[start:]
                self.send_response(code)
                if code == 206:
                    self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, len(data) - 1, len(data)))
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                if outer.mode == 'cut' and outer.cut_once and not rng:
                    outer.cut_once = False
                    self.wfile.write(body[:len(body) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                try:
                    if outer.mode == 'slow':
                        for i in range(0, len(body), 4096):
                            self.wfile.write(body[i:i + 4096])
                            self.wfile.flush()
                            time.sleep(0.05)
                    else:
                        self.wfile.write(body)
                except OSError:
                    self.close_connection = True

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.httpd.daemon_threads = True
        scheme = 'http'
        if tls:                                                  # tls = (certificate file, key file): an https server
            sc = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sc.load_cert_chain(*tls)
            self.httpd.socket = sc.wrap_socket(self.httpd.socket, server_side=True)
            scheme = 'https'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = '%s://127.0.0.1:%d' % (scheme, self.httpd.server_address[1])

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def real_archives(d):
    """Two small real XP3 archives made with pack_intro.py: {name: bytes}."""
    src = d / 'src'
    src.mkdir(parents=True)
    out = d / 'archives'
    out.mkdir()
    for i, n in enumerate(['first.mp4', 'second.mkv', 'third.webm']):
        (src / n).write_bytes(os.urandom(120_000 + i * 9000))
    PI.pack(src, out, max_mb=0.2, say=lambda *_: None)        # 0.2 MB per archive: intro.xp3, intro2.xp3, intro3.xp3 (one video each)
    return {p.name: p.read_bytes() for p in sorted(out.glob('intro*.xp3'))}


def make_test_ca(d):
    """A test certificate authority and a certificate for 127.0.0.1 signed by it (needs the openssl program): (ca.pem, srv.pem, srv.key) or None."""
    if not shutil.which('openssl'):
        return None
    d.mkdir(parents=True, exist_ok=True)
    def run(*a):
        subprocess.run(['openssl'] + list(a), cwd=str(d), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        run('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '2', '-subj', '/CN=Test CA',
            '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        run('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'srv.key', '-out', 'srv.csr', '-subj', '/CN=127.0.0.1')
        (d / 'ext.cnf').write_text('subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\n')
        run('x509', '-req', '-in', 'srv.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out', 'srv.pem', '-days', '2', '-extfile', 'ext.cnf')
    except (OSError, subprocess.CalledProcessError):
        return None
    return d / 'ca.pem', d / 'srv.pem', d / 'srv.key'


class MediaTests(unittest.TestCase):
    def setUp(self):
        name = self._testMethodName
        self.d = Path(TMP) / name
        self.d.mkdir()
        self.arch = real_archives(self.d)
        self.assertGreaterEqual(len(self.arch), 2, 'the test needs two archives: %s' % list(self.arch))
        self.names = sorted(self.arch)[:2]
        self.prog = self.d / 'prog'
        self.prog.mkdir()
        self.srv = Srv({'/' + n: self.arch[n] for n in self.names})
        os.environ['FSN_PROGRAM_DIR'] = str(self.prog)
        os.environ['FSN_INTRO_ASSETS'] = str(self.d / 'noassets')
        os.environ['FSN_TEST_NO_LAUNCH'] = '1'
        self.core = self.make_core()
        self.core.media_retry_wait = 0

    def tearDown(self):
        self.srv.stop()
        for k in ('FSN_PROGRAM_DIR', 'FSN_INTRO_ASSETS', 'FSN_TEST_NO_LAUNCH'):
            os.environ.pop(k, None)

    def make_core(self, files=None, base=None):
        patch = self.d / 'patch'
        patch.mkdir(exist_ok=True)
        man = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
        man['media'] = {'base_url': (base if base is not None else self.srv.base + '/'),
                        'files': files if files is not None else [{'name': n, 'size': len(self.arch[n]), 'sha256': hashlib.sha256(self.arch[n]).hexdigest()} for n in self.names]}
        (patch / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
        return I.Core(patch=patch, config=self.d / 'cfg.json')

    def wait_done(self, core=None, timeout=20):
        core = core or self.core
        t = time.time()
        while time.time() - t < timeout:
            ev = [e for e in core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'media']
            if ev:
                return ev[-1]
            time.sleep(0.02)
        self.fail('the download did not finish')

    # ---- which files may be downloaded
    def test_only_archive_names_are_accepted(self):
        core = self.make_core(files=[{'name': 'intro.xp3', 'size': 5}, {'name': 'intro2.xp3', 'size': 7, 'urls': ['https://example.org/x']},
                                     {'name': '../evil.xp3', 'size': 5}, {'name': 'intro\\x.xp3', 'size': 5}, {'name': 'evil.exe', 'size': 5},
                                     {'name': 'intro99999.xp3', 'size': 5}, {'name': 'intro3.xp3', 'size': 0}, {'name': 'Intro4.xp3', 'size': 5}, {'size': 5}])
        got = core.media_files()
        self.assertEqual([f['name'] for f in got], ['intro.xp3', 'intro2.xp3'])
        self.assertEqual(got[0]['urls'], [self.srv.base + '/intro.xp3'])                # from base_url
        self.assertEqual(got[1]['urls'], ['https://example.org/x'])                      # its own address wins

    # ---- nothing is shown before the person allows it
    def test_clips_stay_hidden_until_allowed(self):
        for n in self.names:
            (self.prog / n).write_bytes(self.arch[n])
        self.assertEqual(self.core.intro_videos(), [])                                    # nothing chosen yet
        s = self.core.intro_state()
        self.assertEqual((s['media'], s['video'], s['videos']), ('ask', False, []))
        st = self.core.media_state()
        self.assertEqual((st['choice'], st['ready'], st['need']), ('ask', True, 0))       # the files are there, the person has not said yes
        self.core.save_config(media='off')
        self.assertEqual(self.core.intro_videos(), [])
        self.assertEqual(self.core.intro_state()['media'], 'off')
        self.core.save_config(media='on')
        names = [n for n, _ in self.core.intro_videos()]
        self.assertEqual(len(names), 2)                                                   # one video in each of the two archives
        self.assertTrue(self.core.intro_state()['video'])
        self.core.save_config(media='maybe')                                              # anything but 'on' is not yes
        self.assertEqual(self.core.intro_videos(), [])
        self.assertEqual(self.core.media_state()['choice'], 'ask')

    def test_deny_and_allow_without_missing_files(self):
        for n in self.names:
            (self.prog / n).write_bytes(self.arch[n])
        r = self.core.media_allow()
        self.assertEqual((r['started'], r.get('ready'), r['error']), (False, True, ''))   # everything is there: nothing to download
        self.assertEqual(self.core.load_config()['media'], 'on')
        self.assertEqual(len(self.core.intro_videos()), 2)
        self.assertTrue(self.core.media_deny())
        self.assertEqual(self.core.load_config()['media'], 'off')
        self.assertEqual(self.core.intro_videos(), [])
        self.assertEqual(sorted(os.listdir(self.prog)), sorted(self.names))               # denying never deletes anything

    # ---- state: sizes, free space
    def test_state_shows_size_and_free_space(self):
        st = self.core.media_state()
        total = sum(len(self.arch[n]) for n in self.names)
        self.assertEqual((st['choice'], st['configured'], st['total'], st['need'], st['ready']), ('ask', True, total, total, False))
        self.assertEqual([f['name'] for f in st['files']], self.names)
        self.assertTrue(st['enough'] and st['free'] and st['free_h'])
        self.assertEqual(st['dir'], str(self.prog))
        (self.prog / (self.names[0] + '.part')).write_bytes(self.arch[self.names[0]][:1000])
        st = self.core.media_state()
        self.assertEqual(st['need'], total - 1000)                                         # a half-finished file counts as already downloaded
        self.assertEqual(st['files'][0]['partial'], 1000)
        self.assertEqual(I.human_size(1783643780), '1,66 GB'); self.assertEqual(I.human_size(223495547), '213,1 MB')
        orig = I.drive_info
        try:
            I.drive_info = lambda p: {'drive': 'E:', 'type': '', 'fs': '', 'free': 5000}
            st = self.core.media_state()
            self.assertFalse(st['enough']); self.assertEqual(st['drive'], 'E:')
            I.drive_info = lambda p: {'drive': '', 'type': '', 'fs': '', 'free': total + I.MEDIA_MARGIN - 1000}   # exactly what is needed (margin included)
            self.assertTrue(self.core.media_state()['enough'])
            I.drive_info = lambda p: {'drive': '', 'type': '', 'fs': '', 'free': total + I.MEDIA_MARGIN - 1001}
            self.assertFalse(self.core.media_state()['enough'])
        finally:
            I.drive_info = orig

    def test_not_configured(self):
        core = self.make_core(files=[], base='')
        st = core.media_state()
        self.assertFalse(st['configured'])
        r = core.media_allow()
        self.assertFalse(r['started']); self.assertIn('adresă', r['error'])
        self.assertNotIn('media', core.load_config())                                      # nothing was saved

    # ---- the download
    def test_download_ok(self):
        r = self.core.media_allow()
        self.assertTrue(r['started'])
        self.assertTrue(self.core.media_busy)
        self.assertFalse(self.core.media_allow()['started'])                              # a second press while it runs
        ev = self.wait_done()
        self.assertTrue(ev['ok'], ev)
        for n in self.names:
            self.assertEqual((self.prog / n).read_bytes(), self.arch[n])
        self.assertEqual([f for f in os.listdir(self.prog) if f.endswith('.part')], [])
        st = self.core.media_state()
        self.assertTrue(st['ready']); self.assertEqual(st['need'], 0)
        self.assertEqual(self.core.load_config()['media'], 'on')
        prog = [e for e in self.core.events.since(0) if e['kind'] == 'progress' and e.get('job') == 'media']
        self.assertTrue(prog and all(0 <= e['pct'] <= 100 for e in prog) and prog[-1]['pct'] == 100.0, prog[-1:])
        self.assertTrue(any('intro' in e['label'] for e in prog))
        self.assertEqual([e['kind'] for e in self.core.events.since(0) if e.get('job') == 'media'][0], 'start')
        self.assertEqual(len(self.core.intro_videos()), 2)                                # and the clips are listed at once
        self.assertFalse(self.core.media_busy)

    def test_download_resumes_after_a_broken_connection(self):
        self.srv.mode = 'cut'
        r = self.core.media_allow()
        self.assertTrue(r['started'])
        ev = self.wait_done()
        self.assertTrue(ev['ok'], ev)
        first = '/' + self.names[0]
        ranges = [rg for p, rg in self.srv.log if p == first]
        self.assertEqual(ranges[0], None)
        self.assertTrue(ranges[1] and re.fullmatch(r'bytes=\d+-', ranges[1]), ranges)       # the second try asked only for the rest
        self.assertGreater(int(ranges[1][6:-1]), 0)
        for n in self.names:
            self.assertEqual((self.prog / n).read_bytes(), self.arch[n])

    def test_download_continues_an_old_part_file(self):
        n = self.names[0]
        (self.prog / (n + '.part')).write_bytes(self.arch[n][:5000])
        self.assertTrue(self.core.media_allow()['started'])
        self.assertTrue(self.wait_done()['ok'])
        self.assertIn(('/' + n, 'bytes=5000-'), self.srv.log)
        self.assertEqual((self.prog / n).read_bytes(), self.arch[n])

    def test_server_without_range_sends_everything_again(self):
        n = self.names[0]
        self.srv.mode = 'norange'
        (self.prog / (n + '.part')).write_bytes(self.arch[n][:5000])
        self.assertTrue(self.core.media_allow()['started'])
        self.assertTrue(self.wait_done()['ok'])
        self.assertEqual((self.prog / n).read_bytes(), self.arch[n])                      # the old piece was not glued to a full copy

    def test_second_address_is_used_when_the_first_fails(self):
        files = [{'name': n, 'size': len(self.arch[n]), 'urls': [self.srv.base + '/missing/' + n, self.srv.base + '/' + n]} for n in self.names]
        core = self.make_core(files=files)
        core.media_retry_wait = 0
        self.assertTrue(core.media_allow()['started'])
        self.assertTrue(self.wait_done(core)['ok'])
        self.assertEqual((self.prog / self.names[1]).read_bytes(), self.arch[self.names[1]])

    def test_all_addresses_fail(self):
        self.srv.mode = '404'
        self.assertTrue(self.core.media_allow()['started'])
        ev = self.wait_done()
        self.assertFalse(ev['ok'])
        self.assertIn('404', ev['error']); self.assertIn(self.names[0], ev['error'])
        self.assertIn('nu este publicat', ev['error']); self.assertNotIn('Verifică internetul', ev['error'])       # not the internet's fault: say so
        self.assertEqual([f for f in os.listdir(self.prog)], [])
        self.assertFalse(self.core.media_busy)
        self.assertEqual(self.core.load_config()['media'], 'on')                          # the choice stays; the settings offer to try again
        self.srv.mode = 'range'
        self.assertTrue(self.core.media_allow()['started'])                               # and a new try works
        self.assertTrue([e for e in self.core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'media'][-1] is not None)

    # ---- the certificate of the download server (a fresh Windows laptop may not know GitHub's root certificate)
    def https_core(self):
        """A download from an https server whose certificate is signed by an authority the system does not know."""
        ca = make_test_ca(self.d / 'tls')
        if ca is None:
            self.skipTest('the openssl program is needed to make a test certificate')
        self.srv.stop()
        self.srv = Srv({'/' + n: self.arch[n] for n in self.names}, tls=(str(ca[1]), str(ca[2])))
        core = self.make_core()
        core.media_retry_wait = 0
        system = ssl.create_default_context()                          # does not know the test authority
        bundled = ssl.create_default_context(cafile=str(ca[0]))        # the list that comes with the program knows it
        with self.assertRaises(urllib.error.URLError) as cm:           # (the test itself: the system list really refuses this server)
            urllib.request.urlopen(self.srv.base + '/' + self.names[0], context=system, timeout=10)
        self.assertTrue(I.cert_problem(cm.exception), cm.exception)
        return core, system, bundled

    def test_the_second_list_of_certificates_is_used_when_the_system_does_not_know_the_server(self):
        core, system, bundled = self.https_core()
        core.tls_contexts = [system, bundled]
        self.assertTrue(core.media_allow()['started'])
        ev = self.wait_done(core)
        self.assertTrue(ev['ok'], ev)
        for n in self.names:
            self.assertEqual((self.prog / n).read_bytes(), self.arch[n])
        self.assertEqual(core._tls_pref, 1)                            # and the list that worked is the first one next time

    def test_no_list_knows_the_certificate_so_the_message_says_so(self):
        core, system, bundled = self.https_core()
        core.tls_contexts = [system]
        self.assertTrue(core.media_allow()['started'])
        ev = self.wait_done(core)
        self.assertFalse(ev['ok'])
        self.assertIn('certificat', ev['error']); self.assertIn('Nu e o problemă de internet', ev['error'])
        self.assertIn('issuer', ev['error'])                           # the technical reason is there, for the person who helps
        self.assertNotIn('Verifică internetul', ev['error'])
        self.assertEqual(self.srv.log, [])                             # nothing was sent to the server
        self.assertEqual(os.listdir(self.prog), [])
        self.assertFalse(core.media_busy)

    def test_certificate_problem_is_not_retried_and_the_next_address_is_tried(self):
        core, system, bundled = self.https_core()
        plain = Srv({'/' + n: self.arch[n] for n in self.names})
        try:
            files = [{'name': n, 'size': len(self.arch[n]), 'urls': [self.srv.base + '/' + n, plain.base + '/' + n]} for n in self.names]
            core = self.make_core(files=files)
            core.media_retry_wait = 0
            core.tls_contexts = [system]
            self.assertTrue(core.media_allow()['started'])
            self.assertTrue(self.wait_done(core)['ok'])
            self.assertEqual(self.srv.log, [])
            self.assertEqual([p for p, _ in plain.log if p == '/' + self.names[0]], ['/' + self.names[0]])
        finally:
            plain.stop()

    def test_the_program_carries_a_second_list_of_certificates(self):
        ctxs = I.tls_contexts()
        self.assertGreaterEqual(len(ctxs), 1)
        try:
            import certifi
        except ImportError:
            self.skipTest('certifi is not installed here (the build installs it)')
        self.assertEqual(len(ctxs), 2)
        self.assertGreater(ctxs[1].cert_store_stats()['x509_ca'], 50)

    def test_a_damaged_download_is_refused_and_deleted(self):
        n = self.names[0]
        bad = bytearray(self.arch[n]); bad[len(bad) // 2] ^= 0xFF                         # right size, wrong content
        self.srv.files['/' + n] = bytes(bad)
        self.assertTrue(self.core.media_allow()['started'])
        ev = self.wait_done()
        self.assertFalse(ev['ok']); self.assertIn('verificare', ev['error']); self.assertIn('suma de control', ev['error'])
        self.assertFalse((self.prog / n).exists()); self.assertFalse((self.prog / (n + '.part')).exists())
        # a file of the wrong size
        self.srv.files['/' + n] = self.arch[n] + b'extra'
        self.assertTrue(self.core.media_allow()['started'])
        self.wait_done_count(2)                                                           # the second end, not the first one that is still in the list
        ev = [e for e in self.core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'media'][-1]
        self.assertFalse(ev['ok']); self.assertFalse((self.prog / n).exists())
        # no checksum in the manifest: size and a readable XP3 index still have to match
        files = [{'name': n, 'size': len(self.arch[n])}]
        self.srv.files['/' + n] = b'N' * len(self.arch[n])
        core = self.make_core(files=files); core.media_retry_wait = 0
        self.assertTrue(core.media_allow()['started'])
        ev = self.wait_done(core)
        self.assertFalse(ev['ok']); self.assertIn('arhivă', ev['error'])
        self.assertFalse((self.prog / n).exists())

    def test_not_enough_space_means_no_download(self):
        orig = I.drive_info
        try:
            I.drive_info = lambda p: {'drive': 'E:', 'type': '', 'fs': '', 'free': 1000}
            r = self.core.media_allow()
        finally:
            I.drive_info = orig
        self.assertFalse(r['started']); self.assertIn('spațiu', r['error']); self.assertIn('E:', r['error'])
        self.assertEqual(self.srv.log, [])                                                # nothing was requested
        self.assertNotEqual(self.core.load_config().get('media'), 'on')
        self.assertFalse(self.core.media_busy)

    def test_cancel_keeps_what_was_downloaded(self):
        self.srv.mode = 'slow'
        self.assertTrue(self.core.media_allow()['started'])
        t = time.time()
        while not [e for e in self.core.events.since(0) if e['kind'] == 'progress'] and time.time() - t < 10:
            time.sleep(0.01)
        self.assertTrue(self.core.media_cancel())
        ev = self.wait_done()
        self.assertFalse(ev['ok']); self.assertIn('oprită', ev['error'])
        self.assertFalse(self.core.media_busy)
        self.assertTrue(any(f.endswith('.part') for f in os.listdir(self.prog)))          # the half is kept for the next try
        self.assertFalse((self.prog / self.names[0]).exists())
        self.srv.mode = 'range'
        self.assertTrue(self.core.media_allow()['started'])                               # the next press goes on (the cancel flag is cleared)
        self.assertTrue([e for e in self.core.events.since(0) if e.get('job') == 'media'])
        self.wait_done_count(2)
        for n in self.names:
            self.assertEqual((self.prog / n).read_bytes(), self.arch[n])

    def wait_done_count(self, k, timeout=20):
        t = time.time()
        while time.time() - t < timeout:
            if len([e for e in self.core.events.since(0) if e['kind'] == 'done' and e.get('job') == 'media']) >= k and not self.core.media_busy:
                return
            time.sleep(0.02)
        self.fail('no second end of the download')

    def test_deny_stops_a_running_download(self):
        self.srv.mode = 'slow'
        self.assertTrue(self.core.media_allow()['started'])
        time.sleep(0.1)
        self.assertTrue(self.core.media_deny())
        ev = self.wait_done()
        self.assertFalse(ev['ok'])
        self.assertEqual(self.core.load_config()['media'], 'off')
        self.assertEqual(self.core.intro_videos(), [])

    def test_only_https_is_accepted(self):
        for url in ('http://example.com/intro.xp3', 'ftp://example.com/intro.xp3', 'file:///etc/passwd', 'https:///nohost', 'javascript:alert(1)'):
            with self.assertRaises(I.MediaFatal, msg=url):
                I.check_media_url(url)
        for url in ('https://github.com/x/releases/download/v1/intro.xp3', 'http://127.0.0.1:8000/intro.xp3', 'http://localhost/x'):
            I.check_media_url(url)
        files = [{'name': n, 'size': len(self.arch[n]), 'urls': ['http://downloads.example.com/' + n]} for n in self.names]
        core = self.make_core(files=files); core.media_retry_wait = 0
        self.assertTrue(core.media_allow()['started'])
        ev = self.wait_done(core)
        self.assertFalse(ev['ok']); self.assertIn('https', ev['error'])
        self.assertEqual(os.listdir(self.prog), [])

    def test_a_redirect_to_plain_http_is_refused(self):
        class R(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(302); self.send_header('Location', 'http://evil.example.com/intro.xp3'); self.send_header('Content-Length', '0'); self.end_headers()
        httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), R)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            files = [{'name': self.names[0], 'size': len(self.arch[self.names[0]]), 'urls': ['http://127.0.0.1:%d/x' % httpd.server_address[1]]}]
            core = self.make_core(files=files); core.media_retry_wait = 0
            self.assertTrue(core.media_allow()['started'])
            ev = self.wait_done(core)
            self.assertFalse(ev['ok']); self.assertIn('https', ev['error'])
        finally:
            httpd.shutdown(); httpd.server_close()

    def test_the_program_folder_cannot_be_written(self):
        """No write permission next to the program: the clips go to the profile and are found there."""
        real = os.access
        os.access = lambda p, mode, *a, **k: False if str(p) == str(self.prog) else real(p, mode, *a, **k)
        try:
            self.assertEqual(self.core.media_dir(), self.d / 'media')
            self.assertTrue(self.core.media_allow()['started'])
            self.assertTrue(self.wait_done()['ok'])
        finally:
            os.access = real
        self.assertEqual((self.d / 'media' / self.names[0]).read_bytes(), self.arch[self.names[0]])
        self.assertEqual(os.listdir(self.prog), [])
        self.assertTrue(self.core.media_state()['ready'])                                 # found in the profile folder
        self.assertEqual(len(self.core.intro_videos()), 2)

    # ---- remove
    def test_remove_deletes_only_the_listed_archives(self):
        for n in self.names:
            (self.prog / n).write_bytes(self.arch[n])
        (self.prog / (self.names[0] + '.part')).write_bytes(b'x')
        for keep in ('intro3.xp3', 'notes.txt', 'Fate.exe', 'my intro.mp4'):
            (self.prog / keep).write_bytes(b'mine')
        r = self.core.media_remove()
        self.assertTrue(r['ok']); self.assertEqual(sorted(r['removed']), sorted(self.names + [self.names[0] + '.part']))
        self.assertEqual(sorted(os.listdir(self.prog)), ['Fate.exe', 'intro3.xp3', 'my intro.mp4', 'notes.txt'])
        self.assertEqual(self.core.media_remove(), {'ok': True, 'removed': [], 'error': ''})
        st = self.core.media_state()
        self.assertFalse(st['ready']); self.assertEqual(st['need'], sum(len(self.arch[n]) for n in self.names))

    def test_remove_is_refused_while_downloading(self):
        self.srv.mode = 'slow'
        self.assertTrue(self.core.media_allow()['started'])
        r = self.core.media_remove()
        self.assertFalse(r['ok']); self.assertIn('descărcarea', r['error'])
        self.core.media_cancel(); self.wait_done()

    # ---- the Api the page uses
    def test_api_methods(self):
        api = I.Api(self.core)
        info = api.info()
        self.assertEqual(info['media']['choice'], 'ask'); self.assertEqual(info['volume'], 100); self.assertEqual(info['lang'], 'ro')
        self.assertEqual([l['code'] for l in info['langs']], ['ro', 'en', 'ja'])
        self.assertEqual([l['ready'] for l in info['langs']], [True, False, False])
        self.assertEqual(len(info['links']), 7)
        self.assertEqual(api.media_info()['choice'], 'ask')
        self.assertTrue(api.media_allow()['started']); self.wait_done()
        self.assertEqual(api.info()['intro']['media'], 'on'); self.assertTrue(api.info()['intro']['video'])
        self.assertTrue(api.media_deny()); self.assertEqual(api.info()['intro']['media'], 'off'); self.assertFalse(api.info()['intro']['video'])
        self.assertTrue(api.media_remove()['ok'])
        self.assertTrue(api.media_cancel())

    # ---- terms
    def test_terms_have_a_version_and_can_be_rejected(self):
        self.assertEqual(I.NOTICE_VERSION, '3')
        self.core.save_config(notice_ok='1')                                              # accepted in v0.7: the new text (clips, rights) must be accepted again
        self.assertFalse(self.core.intro_state()['notice_ok'])
        api = I.Api(self.core)
        self.assertTrue(api.ack_notice())
        self.assertTrue(self.core.intro_state()['notice_ok'])
        self.core.save_config(notice_ok='0')
        self.assertFalse(api.info()['intro']['notice_ok'])
        closed = []
        api._window = types_ns(destroy=lambda: closed.append(1))
        self.assertTrue(api.reject_terms())
        self.assertEqual(closed, [1])                                                      # the window is closed
        self.assertFalse(self.core.intro_state()['notice_ok'])                             # and nothing was accepted
        api2 = I.Api(self.core)
        api2.reject_terms()
        self.assertEqual(api2._last_ping, -1)                                              # browser mode: the server loop ends
        api2.ping()                                                                        # the page's keep-alive ping that arrives afterwards
        self.assertEqual(api2._last_ping, -1)                                              # must not cancel the closing
        api3 = I.Api(self.core)
        api3.ping(); self.assertGreater(api3._last_ping, 0)                                # normal pings still count

    # ---- the helper that fills in sizes and checksums before a release
    def test_media_release_script_fills_the_manifest(self):
        import contextlib, io
        import media_release as MR
        folder = self.d / 'rel'
        folder.mkdir()
        for n in self.names:
            (folder / n).write_bytes(self.arch[n])
        man = self.d / 'm.json'
        shutil.copy(ROOT / 'patch_files' / 'manifest.json', man)
        before = json.loads(man.read_text(encoding='utf-8'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = MR.main([str(folder), '--manifest', str(man), '--assets', str(self.d / 'no_assets')])
        self.assertEqual(rc, 0, out.getvalue())
        after = json.loads(man.read_text(encoding='utf-8'))
        self.assertEqual([f['name'] for f in after['media']['files']], self.names)
        for f in after['media']['files']:
            self.assertEqual(f['size'], len(self.arch[f['name']]))
            self.assertEqual(f['sha256'], hashlib.sha256(self.arch[f['name']]).hexdigest())
        self.assertEqual(after['media']['base_url'], before['media']['base_url'])                 # the address of the Release is kept
        self.assertEqual({k: v for k, v in after.items() if k != 'media'}, {k: v for k, v in before.items() if k != 'media'})   # nothing else changes
        self.assertEqual(list(after), list(before))                                               # not even the order of the sections
        self.assertIn('releases/new', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):                                           # another repository / tag
            MR.main([str(folder), '--manifest', str(man), '--repo', 'someone/else', '--tag', 'media-v9', '--assets', str(self.d / 'no_assets')])
        self.assertEqual(json.loads(man.read_text(encoding='utf-8'))['media']['base_url'], 'https://github.com/someone/else/releases/download/media-v9/')
        (folder / 'intro3.xp3').write_bytes(b'not an archive' * 100)                              # a damaged archive is reported
        with contextlib.redirect_stdout(out):
            self.assertEqual(MR.main([str(folder), '--manifest', str(man), '--assets', str(self.d / 'no_assets')]), 1)
        self.assertEqual([f['name'] for f in json.loads(man.read_text(encoding='utf-8'))['media']['files']], self.names)
        # the checksums are real SHA-256 values
        files = json.loads(man.read_text(encoding='utf-8'))['media']['files']
        self.assertTrue(all(re.fullmatch(r'[0-9a-f]{64}', f['sha256']) for f in files))

    # ---- volume and language
    def test_volume_and_language(self):
        api = I.Api(self.core)
        self.assertEqual(api.set_volume(55), 55); self.assertEqual(self.core.volume(), 55); self.assertEqual(api.info()['volume'], 55)
        self.assertEqual(api.set_volume(250), 100); self.assertEqual(api.set_volume(-4), 0); self.assertEqual(api.set_volume('37.6'), 38)
        self.assertEqual(api.set_volume('loud'), 38); self.assertEqual(api.set_volume(None), 38)                  # nonsense changes nothing
        self.assertTrue(api.set_lang('ro')); self.assertFalse(api.set_lang('en')); self.assertFalse(api.set_lang('ja')); self.assertFalse(api.set_lang('../x'))
        self.assertEqual(api.info()['lang'], 'ro')
        self.core.save_config(lang='en')                                                    # a language that is not ready is never used
        self.assertEqual(self.core.lang(), 'ro')

    # ---- links
    def test_links(self):
        api = I.Api(self.core)
        links = api.info()['links']
        self.assertEqual([l['key'] for l in links if l['group'] == 'anime'], ['anime06', 'ubw', 'hf'])
        self.assertEqual([l['key'] for l in links if l['group'] == 'social'], ['tm_site', 'tm_x', 'tm_yt', 'fsn_x'])
        hosts = {'tm_site': 'typemoon.com', 'tm_x': 'x.com', 'tm_yt': 'www.youtube.com', 'fsn_x': 'x.com', 'anime06': 'www.nbcuni.co.jp', 'ubw': 'www.fatestaynightusa.com', 'hf': 'www.fatestaynightusa.com'}
        for k, host in hosts.items():
            r = api.open_link(k)
            self.assertTrue(r['ok'] and r['test'], r)
            self.assertEqual(I.urllib.parse.urlsplit(r['url']).hostname, host); self.assertTrue(r['url'].startswith('https://'))
        self.assertEqual(len(self.core.opened_links), 7)
        for bad in ('https://evil.example', 'tm_site ', '', None, 5, ['tm_site'], '../x', 'TM_SITE'):
            self.assertFalse(api.open_link(bad)['ok'], bad)                                # the page can only name a key from the table
        self.assertEqual(len(self.core.opened_links), 7)
        for l in links:
            self.assertEqual(set(l), {'key', 'group', 'label', 'note', 'art'})
            self.assertNotIn('http', json.dumps(l))                                        # the page never even sees an address

    def test_link_pictures_are_used_when_they_exist_and_only_with_the_permission(self):
        art = ROOT / 'assets' / 'img' / 'links'
        existed = art.exists()
        art.mkdir(parents=True, exist_ok=True)
        f = art / 'ubw_test_probe.png'
        g = art / 'ubw.png'
        had = g.exists()
        saved = g.read_bytes() if had else None
        try:
            g.write_bytes(b'\x89PNG')
            self.core.save_config(media='off')
            self.assertEqual({l['key']: l['art'] for l in self.core.links()}, {'tm_site': '', 'tm_x': '', 'tm_yt': '', 'fsn_x': '', 'anime06': '', 'ubw': '', 'hf': ''})   # TYPE-MOON's logos: not without the permission
            self.assertEqual(self.core.link_art(), {})
            self.core.save_config(media='on')
            m = {l['key']: l['art'] for l in self.core.links()}
            self.assertEqual(m['ubw'], 'img/links/ubw.png'); self.assertEqual(m['hf'], '' if not (art / 'hf.png').exists() else 'img/links/hf.png')
        finally:
            if had:
                g.write_bytes(saved)
            else:
                g.unlink()
            if not existed:
                try:
                    art.rmdir()
                except OSError:
                    pass

    def test_the_real_manifest_and_gitignore(self):
        man = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
        media = man['media']
        self.assertTrue(media['base_url'].startswith('https://github.com/') and media['base_url'].endswith('/'))
        self.assertTrue(media['files'])
        for f in media['files']:
            self.assertRegex(f['name'], r'^(intro\d{0,3}|launcher_extras)\.xp3$')
            if f['name'] == 'launcher_extras.xp3' and not f['size']:                      # placeholder until media_release has packed the artwork
                self.assertEqual(f.get('sha256', ''), '')
                continue
            self.assertGreater(f['size'], 0)
            self.assertLess(f['size'], 2 * 1024 ** 3, 'a GitHub release file may be 2 GiB at most')
            self.assertRegex(f.get('sha256', ''), r'^([0-9a-f]{64})?$')
        core = I.Core(patch=ROOT / 'patch_files', config=self.d / 'cfg_real.json')
        self.assertTrue(core.media_state()['configured'])
        ign = (ROOT.parent.parent / '.gitignore')
        if ign.is_file():
            text = ign.read_text(encoding='utf-8')
            self.assertTrue('intro*.xp3' in text or '*.xp3' in text)                       # the videos never go into the repository
            self.assertTrue('launcher_extras.xp3' in text or '*.xp3' in text)              # nor the artwork and music


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


if __name__ == '__main__':
    unittest.main()
