"""End-to-end check of the update prompt in the launcher window: a fake GitHub (on the loopback address) with a newer program, the small banner
that appears only then, "later", the real replacement of the program file (nothing is started), a damaged download, and the Settings switch.
   python3 tests/ui_e2e_update.py   (needs playwright + chromium; E2E_OUT = where screenshots go)"""
import asyncio, hashlib, http.server, json, os, re, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_upd_')))
OUT.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix='fsnupdui_'))

OLD = b'MZ' + b'old program ' * 100000
NEW = b'MZ' + b'new program ' * 100000
sha = lambda b: hashlib.sha256(b).hexdigest()

# ---------------------------------------------------------------- a fake GitHub
state = {'exe': NEW, 'serve': NEW, 'hits': []}
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    log_message = lambda *a: None
    def do_GET(self):
        state['hits'].append(self.path)
        if self.path == '/repos/o/r/releases/latest':
            base = 'http://127.0.0.1:%d' % httpd.server_address[1]
            rel = {'tag_name': 'v0.8.2', 'name': 'Launcher v0.8.2', 'draft': False, 'prerelease': False,
                   'assets': [{'name': 'FSN.Romanian.Patch.exe', 'size': len(state['exe']), 'state': 'uploaded', 'digest': 'sha256:' + sha(state['exe']),
                               'browser_download_url': base + '/dl/FSN.Romanian.Patch.exe'}]}
            body = json.dumps(rel).encode()
        elif self.path == '/dl/FSN.Romanian.Patch.exe':
            body = state['serve']
        else:
            self.send_error(404); return
        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()
        try:
            for i in range(0, len(body), 65536):
                self.wfile.write(body[i:i + 65536]); self.wfile.flush()
                if self.path.startswith('/dl/'): time.sleep(0.03)
        except OSError:
            pass
httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
API = 'http://127.0.0.1:%d/repos/o/r/releases/latest' % httpd.server_address[1]

# ---------------------------------------------------------------- a copy of the launcher that looks like the downloadable one (difference files only)
LC = tmp / 'launcher'; LC.mkdir()
for n in ('installer.py', 'pack_intro.py', 'fsn_delta.py'): shutil.copy(ROOT / n, LC / n)
for n in ('ui', 'assets'): shutil.copytree(ROOT / n, LC / n)
(LC / 'patch_files').mkdir()
for n in ('manifest.json', 'changelog.json'): shutil.copy(ROOT / 'patch_files' / n, LC / 'patch_files' / n)
man = json.loads((LC / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
man['media'] = dict(man.get('media') or {}, base_url='https://github.com/o/r/releases/download/media-v1/')
(LC / 'patch_files' / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
for c in man['components']:
    if c.get('delta'): (LC / 'patch_files' / c['delta']).write_bytes(b'x')

procs = []
def start(tag, cfg, exe_bytes=OLD):
    d = tmp / tag
    game = d / 'Fate／stay night'; game.mkdir(parents=True); (game / 'Fate.exe').write_bytes(b'MZ')
    appdata = d / 'appdata'; (appdata / 'FSN-RO-Patch').mkdir(parents=True)
    c = dict(cfg); c['game'] = str(game)
    cf = appdata / 'FSN-RO-Patch' / 'config.json'
    cf.write_text(json.dumps(c), encoding='utf-8')
    prog = d / 'prog'; prog.mkdir()
    exe = prog / 'FSN Romanian Patch.exe'; exe.write_bytes(exe_bytes)
    env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_NO_YOUTUBE='1',
               FSN_INTRO_ASSETS=str(d / 'noassets'), FSN_TEST_UPDATE_API=API, FSN_TEST_UPDATE_EXE=str(exe))
    p = subprocess.Popen([sys.executable, '-B', str(LC / 'installer.py'), '--browser', '--no-open'], cwd=str(LC), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    procs.append(p)
    url = None
    for _ in range(100):
        m = re.search(r'Launcher: (\S+)', p.stdout.readline())
        if m: url = m.group(1); break
    assert url, 'server did not start (%s)' % tag
    return {'proc': p, 'url': url, 'exe': exe, 'cfg': lambda: json.loads(cf.read_text(encoding='utf-8'))}

from playwright.async_api import async_playwright
fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)
BASE = {'notice_ok': '4', 'media': 'off', 'intro': False}

async def banner(pg, t=9000):
    await pg.wait_for_selector('#upd:visible', timeout=t)

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=2)
        errs = []
        def watch(pg):
            pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
            pg.on('pageerror', lambda e: errs.append(str(e)))
        # ============ A: a newer program exists
        A = start('A', BASE); pg = await ctx.new_page(); watch(pg)
        await pg.goto(A['url'])
        await pg.wait_for_function("document.querySelector('#msg').textContent.length > 5", timeout=15000)
        check(not await pg.is_visible('#upd'), 'A: nothing is shown until GitHub has answered')
        await banner(pg)
        await pg.wait_for_timeout(400)
        await pg.screenshot(path=str(OUT / 'u1_banner.png'))
        txt = await pg.inner_text('#upd-t')
        check('v0.8.2' in txt and 'MB' in txt, 'A: the banner names the new version and its size: %r' % txt)
        check(await pg.is_visible('#upd-go') and await pg.inner_text('#upd-go') == 'Actualizează' and await pg.is_visible('#upd-x'), 'A: it has the Update button and a "later" cross')
        box = await pg.evaluate("(()=>{const r=document.querySelector('#upd').getBoundingClientRect();const c=document.querySelector('.ctl').getBoundingClientRect();return [r.left,r.right,r.top,r.bottom,c.left]})()")
        check(box[1] <= box[4] - 4 and box[0] > 0 and box[3] < 60, 'A: it sits in the top bar, left of the window buttons %s' % box)
        html = await pg.evaluate("document.querySelector('#upd').outerHTML")
        check('127.0.0.1' not in html and 'http' not in html, 'A: the page never gets an address to download from')
        await pg.click('#upd-x')
        check(not await pg.is_visible('#upd'), 'A: the cross hides it ("later")')
        check(A['exe'].read_bytes() == OLD, 'A: and nothing was touched')
        await pg.reload()
        await banner(pg)
        check(True, 'A: at the next start it is offered again')
        # ---- the update itself
        await pg.click('#upd-go')
        await pg.wait_for_function("document.querySelector('#upd-bar') && !document.querySelector('#upd-bar').hidden", timeout=6000)
        await pg.screenshot(path=str(OUT / 'u2_downloading.png'))
        check(not await pg.is_visible('#upd-go') and 'Se descarcă' in await pg.inner_text('#upd-t'), 'A: while it downloads the banner shows a progress bar and no button')
        await pg.wait_for_function("document.querySelector('#upd-t').textContent.includes('Repornesc')", timeout=20000)
        await pg.screenshot(path=str(OUT / 'u3_restarting.png'))
        check(A['exe'].read_bytes() == NEW and A['exe'].with_name(A['exe'].name + '.old').read_bytes() == OLD, 'A: the program file is the new one and the old one waits beside it')
        check(not A['exe'].with_name(A['exe'].name + '.new').exists(), 'A: no half-downloaded file is left')
        # ============ B: the same program as GitHub's: no banner
        state['exe'] = state['serve'] = OLD
        B = start('B', BASE, exe_bytes=OLD); pgb = await ctx.new_page(); watch(pgb)
        n0 = len(state['hits'])
        await pgb.goto(B['url'])
        await pgb.wait_for_function("document.querySelector('#msg').textContent.length > 5", timeout=15000)
        await pgb.wait_for_timeout(5000)
        check(len(state['hits']) > n0 and not await pgb.is_visible('#upd'), 'B: GitHub was asked, the program is the same, so nothing is shown')
        # ============ C: switched off in Settings
        state['exe'] = state['serve'] = NEW
        C = start('C', BASE); pgc = await ctx.new_page(); watch(pgc)
        await pgc.goto(C['url'])
        await banner(pgc)
        await pgc.click('#btn-settings')
        await pgc.wait_for_function("!document.querySelector('#settings').hidden", timeout=3000)
        await pgc.wait_for_timeout(500)
        check(await pgc.is_checked('#st-upd-on'), 'C: Settings shows the search for new versions as on')
        await pgc.screenshot(path=str(OUT / 'u4_settings.png'))
        await pgc.click('#st-upd-on', force=True) if False else await pgc.click('#st-upd-on + .sw')
        await pgc.wait_for_timeout(700)
        check(C['cfg']().get('updates') == 'off' and not await pgc.is_checked('#st-upd-on') and not await pgc.is_visible('#upd'), 'C: switching it off is saved and hides the banner')
        C['proc'].terminate(); C['proc'].wait(timeout=10)
        C2 = start('C2', dict(BASE, updates='off')); pgc2 = await ctx.new_page(); watch(pgc2)
        n0 = len(state['hits'])
        await pgc2.goto(C2['url'])
        await pgc2.wait_for_timeout(5000)
        check(len(state['hits']) == n0 and not await pgc2.is_visible('#upd'), 'C: switched off: GitHub is not asked at all')
        # ============ D: the terms are not confirmed yet: nothing is asked
        D = start('D', {'media': 'off'}); pgd = await ctx.new_page(); watch(pgd)
        n0 = len(state['hits'])
        await pgd.goto(D['url'])
        await pgd.wait_for_timeout(5000)
        check(len(state['hits']) == n0 and not await pgd.is_visible('#upd'), 'D: before the terms are confirmed GitHub is not asked')
        # ============ E: a damaged download is refused and the program is left alone
        state['exe'] = NEW; state['serve'] = (b'MZ' + b'evil program ' * 100000)[:len(NEW)].ljust(len(NEW), b'x')
        E = start('E', BASE); pge = await ctx.new_page(); watch(pge)
        await pge.goto(E['url'])
        await banner(pge)
        await pge.click('#upd-go')
        await pge.wait_for_function("document.querySelector('#upd').classList.contains('bad')", timeout=20000)
        await pge.screenshot(path=str(OUT / 'u5_failed.png'))
        check(E['exe'].read_bytes() == OLD and sorted(os.listdir(E['exe'].parent)) == [E['exe'].name], 'E: the program file is untouched and no leftover file remains')
        check(await pge.inner_text('#upd-go') == 'Deschide pagina' and 'suma de control' in await pge.inner_text('#msg'), 'E: the banner offers the release page and the message says why: %r' % (await pge.inner_text('#msg')).replace('\n', ' ')[:90])
        await pge.click('#upd-go')
        await pge.wait_for_function("document.querySelector('#msg').textContent.includes('pagina versiunilor')", timeout=5000)
        check(True, 'E: "Deschide pagina" works (nothing is opened in the test)')
        check(not [e for e in errs if 'favicon' not in e and '404' not in e and 'Failed to load resource' not in e], 'no page errors: %s' % errs[:3])
        await b.close()
    for pr in procs:
        if pr.poll() is None: pr.terminate()
    httpd.shutdown()
asyncio.run(main())
print('FAILS:', fails)
sys.exit(1 if fails else 0)
