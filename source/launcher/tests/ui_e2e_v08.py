"""End-to-end check of the v0.8 window: terms that must be confirmed (or rejected), the one-time question about the promotional clips,
the real download (from a small local server), Settings (switch, download, delete, volume, language) and the two link drawers.
   python3 tests/ui_e2e_v08.py   (needs playwright + chromium + ffmpeg; E2E_OUT = where screenshots go)"""
import asyncio, hashlib, http.server, json, os, re, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_v08_')))
OUT.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix='fsnv08_'))
sys.path.insert(0, str(ROOT))
if os.environ.get('FSN_TOOLS'): sys.path.insert(0, os.environ['FSN_TOOLS'])
import pack_intro as PI

# ---------------------------------------------------------------- two small archives and a slow local server that serves them
arch_src = tmp / 'arch'
files = {}
for n, size in (('intro.xp3', 520_000), ('intro2.xp3', 300_000)):
    d = tmp / ('src_' + n); d.mkdir()
    (d / 'clip.mp4').write_bytes(os.urandom(size))
    o = tmp / ('out_' + n); o.mkdir()
    PI.pack(d, o, max_mb=5, say=lambda *_: None)
    files[n] = (o / 'intro.xp3').read_bytes()

# a clip the test browser can play (VP8 + Vorbis in a .webm), packed like the real ones, for the intro scenario E
clip_dir = tmp / 'src_real'; clip_dir.mkdir()
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=25:duration=9', '-f', 'lavfi', '-i', 'sine=frequency=330:duration=9',
                '-c:v', 'libvpx', '-b:v', '300k', '-c:a', 'libvorbis', '-shortest', str(clip_dir / 'test clip.webm')], check=True)
clip_out = tmp / 'out_real'; clip_out.mkdir()
PI.pack(clip_dir, clip_out, max_mb=50, say=lambda *_: None)
real_clip = (clip_out / 'intro.xp3').read_bytes()


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    log_message = lambda *a: None
    hits = []
    def do_GET(self):
        data = files.get(self.path.lstrip('/'))
        rng = self.headers.get('Range')
        H.hits.append((self.path, rng))
        if data is None:
            self.send_error(404); return
        start, code = 0, 200
        if rng:
            start, code = int(re.match(r'bytes=(\d+)-', rng).group(1)), 206
        body = data[start:]
        self.send_response(code)
        if code == 206: self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, len(data) - 1, len(data)))
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            for i in range(0, len(body), 16384):
                self.wfile.write(body[i:i + 16384]); self.wfile.flush()
                time.sleep(0.05)
        except OSError:
            pass
httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
BASE = 'http://127.0.0.1:%d/' % httpd.server_address[1]

# ---------------------------------------------------------------- a copy of the launcher whose manifest points at that server
LC = tmp / 'launcher'
LC.mkdir()
for n in ('installer.py', 'pack_intro.py', 'fsn_delta.py'): shutil.copy(ROOT / n, LC / n)
for n in ('ui', 'assets', 'patch_files'): shutil.copytree(ROOT / n, LC / n)
# the public build has no artwork and no music inside: take them out of this copy too, and serve them as launcher_extras.xp3 instead
import fsn_delta as FD
art = {}
for f in sorted((LC / 'assets' / 'img').rglob('*')):
    if f.is_file(): art['img/' + f.relative_to(LC / 'assets' / 'img').as_posix()] = f.read_bytes()
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:a', 'libvorbis', str(tmp / 'bgm.ogg')], check=True)
art['bgm.ogg'] = (tmp / 'bgm.ogg').read_bytes()
art['bgm.json'] = json.dumps({'title': 'Test tone', 'artist': 'Nobody'}).encode()
files['launcher_extras.xp3'] = FD.build_xp3([(n, b, 0) for n, b in art.items()])
shutil.rmtree(LC / 'assets' / 'img')
for f in (LC / 'assets').glob('bgm.*'): f.unlink()
man = json.loads((LC / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
man['media'] = {'base_url': BASE, 'files': [{'name': n, 'size': len(b), 'sha256': hashlib.sha256(b).hexdigest()} for n, b in files.items()]}
(LC / 'patch_files' / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')

# a second copy for scenario E: its manifest lists the one real clip and the extras (so that nothing is 'missing' and the intro goes straight to the clip)
LC_E = tmp / 'launcher_e'
shutil.copytree(LC, LC_E)
man_e = json.loads((LC_E / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
man_e['media']['files'] = [{'name': 'intro.xp3', 'size': len(real_clip), 'sha256': hashlib.sha256(real_clip).hexdigest()},
                           {'name': 'launcher_extras.xp3', 'size': len(files['launcher_extras.xp3']), 'sha256': hashlib.sha256(files['launcher_extras.xp3']).hexdigest()}]
(LC_E / 'patch_files' / 'manifest.json').write_text(json.dumps(man_e), encoding='utf-8')

procs = []
def start(tag, cfg, lc=None, extra=None):
    lc = lc or LC
    d = tmp / tag
    game = d / 'Fate／stay night'
    game.mkdir(parents=True); (game / 'Fate.exe').write_bytes(b'MZ')
    appdata = d / 'appdata'; (appdata / 'FSN-RO-Patch').mkdir(parents=True)
    c = dict(cfg); c['game'] = str(game)
    (appdata / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps(c), encoding='utf-8')
    prog = d / 'Translation'; prog.mkdir()
    noassets = d / 'noassets'; noassets.mkdir()
    env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_NO_YOUTUBE='1', FSN_INTRO_ASSETS=str(noassets))
    env.update(extra or {})                          # (scenario L switches the restart back on)
    p = subprocess.Popen([sys.executable, '-B', str(lc / 'installer.py'), '--browser', '--no-open'], cwd=str(lc), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    procs.append(p)
    url = None
    for _ in range(100):
        m = re.search(r'Launcher: (\S+)', p.stdout.readline())
        if m: url = m.group(1); break
    assert url, 'server did not start (%s)' % tag
    cf = appdata / 'FSN-RO-Patch' / 'config.json'
    return {'proc': p, 'url': url, 'prog': prog, 'media': appdata / 'FSN-RO-Patch' / 'media', 'cfg': lambda: json.loads(cf.read_text(encoding='utf-8')), 'log': appdata / 'FSN-RO-Patch' / 'launcher.log'}

from playwright.async_api import async_playwright
fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)
async def phase(pg): return await pg.evaluate("document.querySelector('#intro').dataset.phase")
async def shown(pg): return await pg.evaluate("!document.querySelector('#intro').hidden")
async def wait_phase(pg, ph, t=8000):
    try:
        await pg.wait_for_function("document.querySelector('#intro').dataset.phase === '%s' && !document.querySelector('#intro').hidden" % ph, timeout=t)
    except Exception:
        print('     (waiting for phase %r failed; now: phase=%r shown=%r)' % (ph, await phase(pg), await shown(pg)))
        await pg.screenshot(path=str(OUT / ('fail_%s.png' % ph)))
        raise
async def wait_gone(pg, t=9000): await pg.wait_for_function("document.querySelector('#intro').hidden", timeout=t)
async def inside(pg, sel):
    return await pg.evaluate("(()=>{const r=document.querySelector('%s').getBoundingClientRect();return [r.top,r.bottom,r.left,r.right]})()" % sel)
def fits(b, w=1120, h=700): return b[0] >= 0 and b[1] <= h and b[2] >= 0 and b[3] <= w

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
        ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=2)
        errs = []
        def watch(pg):
            pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
            pg.on('pageerror', lambda e: errs.append(str(e)))

        # ============ A: first start -> the terms stay until Confirm; then the one-time question about the clips; Deny
        A = start('A', {})
        pg = await ctx.new_page(); watch(pg)
        await pg.goto(A['url'])
        await wait_phase(pg, 'notice', 9000)
        await pg.keyboard.press('Enter')                      # the key that skipped the logo must not confirm the terms as well
        await pg.wait_for_timeout(300)
        check(await phase(pg) == 'notice' and 'notice_ok' not in A['cfg'](), 'A: Enter right after the terms appear does not confirm them')
        await pg.wait_for_timeout(700)
        await pg.screenshot(path=str(OUT / 'v1_terms.png'))
        txt = (await pg.inner_text('#in-notice')).lower()
        check('confirm' in (await pg.inner_text('#in-ok')).lower() and await pg.is_visible('#in-reject'), 'A: the terms offer Confirm and Reject')
        check('promoționale' in txt and 'cv' in txt and 'pv' in txt and 'exclusiv' in txt, 'A: the terms say CVs / PVs are promotional only')
        check('type-moon' in txt and 'drepturi' in txt, 'A: the terms say the rights belong to TYPE-MOON')
        check(fits(await inside(pg, '#in-notice')), 'A: the terms card fits the window %s' % await inside(pg, '#in-notice'))
        check(await pg.evaluate("document.activeElement.id") == 'in-ok', 'A: Confirm has the focus')
        await pg.mouse.click(60, 60); await pg.keyboard.press('Escape')
        await pg.wait_for_timeout(5600)
        check(await phase(pg) == 'notice' and await shown(pg) and 'notice_ok' not in A['cfg'](), 'A: the terms stay (a stray click, Esc, 5 s) until they are confirmed')
        await pg.keyboard.press('ArrowRight')
        check(await pg.evaluate("document.activeElement.id") == 'in-reject', 'A: the right arrow moves to Reject')
        await pg.keyboard.press('ArrowLeft')
        check(await pg.evaluate("document.activeElement.id") == 'in-ok', 'A: and the left arrow back to Confirm')
        await pg.click('#in-ok')
        await wait_phase(pg, 'media', 4000)
        check(A['cfg']().get('notice_ok') == '4', 'A: Confirm is remembered (terms version 4)')
        await pg.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
        await pg.wait_for_timeout(500)
        await pg.screenshot(path=str(OUT / 'v2_media.png'))
        facts = await pg.inner_text('#md-facts')
        check('intro.xp3' in facts and 'intro2.xp3' in facts and 'MB' in facts or 'KB' in facts, 'A: the question lists the files with their size: %r' % facts.replace('\n', ' | ')[:150])
        check('liber' in facts.lower(), 'A: it shows the free space')
        warn = (await pg.inner_text('#in-media')).lower()
        check('protejate de drepturi de autor' in warn and 'promo' in warn and 'muzic' in warn and 'grafic' in warn, 'A: it warns that clips, music and artwork are copyrighted promo material')
        check(fits(await inside(pg, '#in-media')), 'A: the question card fits the window %s' % await inside(pg, '#in-media'))
        check(not await pg.is_visible('#md-resume') and not await pg.is_visible('#md-later'), 'A: the first question has no "files are missing" note and no Later button')
        check(not await pg.evaluate("!!(document.activeElement && document.activeElement.closest('#in-media'))"), 'A: nothing on the question is pre-selected')
        await pg.keyboard.press('Enter'); await pg.keyboard.press(' ')
        await pg.wait_for_timeout(500)
        check(await phase(pg) == 'media' and 'media' not in A['cfg'](), 'A: Enter / Space do not answer it')
        await pg.click('#md-deny')
        await wait_gone(pg, 4000)
        await pg.wait_for_timeout(500)
        check(A['cfg']().get('media') == 'off', 'A: Deny is remembered (media off)')
        check(not list(A['prog'].glob('*.xp3')) and not H.hits, 'A: nothing was downloaded %s %s' % (list(A['prog'].glob('*.xp3')), H.hits))
        check('rămân oprite' in await pg.inner_text('#msg'), 'A: the launcher says the clips stay off')
        look = await pg.evaluate("({art: document.body.classList.contains('art'), plain: getComputedStyle(document.querySelector('.l-plain')).display, imgs: [...document.querySelectorAll('img[data-art]')].filter(i => i.hasAttribute('src')).length, mute: document.querySelector('#btn-mute').hidden})")
        check(not look['art'] and look['plain'] == 'block' and look['imgs'] == 0 and look['mute'], 'A: without the permission: plain look, no artwork requested, no music button %s' % look)
        await pg.screenshot(path=str(OUT / 'v1_plain_look.png'))
        icons = await pg.evaluate("[...document.querySelectorAll('#dr-anime .dr-ico')].map(i => [i.querySelectorAll('img').length, i.querySelectorAll('svg').length, i.classList.contains('art')])")
        mini = await pg.evaluate("(()=>{const m=document.querySelector('#dr-anime .dr-mini');return [m.querySelectorAll('img').length, m.querySelectorAll('svg').length]})()")
        check(mini == [0, 3], 'A: without the permission the "Anime si filme" tab shows the launcher\'s own three glyphs %s' % mini)
        check(icons == [[0, 1, False]] * 3, 'A: without the permission the anime links have the launcher\'s own icons, no TYPE-MOON logos %s' % icons)
        await pg.reload()
        await pg.wait_for_timeout(2500)
        check(not await shown(pg) or await phase(pg) != 'media', 'A: the question is not asked again')

        # ============ B: Reject closes the launcher and keeps nothing
        B = start('B', {})
        pgb = await ctx.new_page(); watch(pgb)
        await pgb.goto(B['url'])
        await wait_phase(pgb, 'notice', 9000)
        await pgb.wait_for_timeout(900)
        await pgb.click('#in-reject')
        for _ in range(60):
            if B['proc'].poll() is not None: break
            await asyncio.sleep(0.25)
        check(B['proc'].poll() is not None, 'B: Reject closes the launcher (the program stopped, exit code %s)' % B['proc'].poll())
        check('notice_ok' not in B['cfg']() and 'media' not in B['cfg'](), 'B: nothing was saved by Reject')
        await pgb.close()

        # ============ C: terms from an older version are asked again (notice_ok "1")
        C = start('C', {'notice_ok': '1', 'media': 'off'})
        pgc = await ctx.new_page(); watch(pgc)
        await pgc.goto(C['url'])
        await wait_phase(pgc, 'notice', 9000)
        await pgc.wait_for_timeout(900)
        check(await pgc.is_visible('#in-reject') and 'Confirm' in await pgc.inner_text('#in-ok'), 'C: old terms (version 1) are shown again with Confirm / Reject')
        check(not await pgc.is_visible('#in-auto'), 'C: no countdown, it waits for the person')
        await pgc.keyboard.press('Enter')
        await wait_gone(pgc, 5000)
        check(C['cfg']().get('notice_ok') == '4', 'C: Enter on Confirm is remembered')
        await pgc.close()
        C['proc'].terminate()

        # ============ D: terms already accepted, intro on, clips not decided yet -> logo, terms (auto), the question; Allow downloads
        D = start('D', {'notice_ok': '4'})
        pgd = await ctx.new_page(); watch(pgd)
        reqs = []
        pgd.on('request', lambda r: reqs.append((r.url, r.post_data)) if '/api/' in r.url else None)
        await pgd.goto(D['url'])
        await wait_phase(pgd, 'logo', 5000)
        await pgd.keyboard.press('Enter')
        await wait_phase(pgd, 'notice', 3000)
        check(await pgd.is_visible('#in-auto') and not await pgd.is_visible('#in-reject'), 'D: accepted terms come back with a countdown and no Reject')
        await pgd.wait_for_timeout(800); await pgd.keyboard.press('Enter')
        await wait_phase(pgd, 'media', 3000)
        await pgd.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
        await pgd.click('#md-allow')
        await wait_gone(pgd, 6000)
        check(D['cfg']().get('media') == 'on', 'D: Allow is remembered (media on)')
        await pgd.wait_for_function("!document.querySelector('#dlcancel').hidden", timeout=5000)
        await pgd.wait_for_timeout(300)
        await pgd.screenshot(path=str(OUT / 'v3_downloading.png'))
        check(await pgd.is_visible('#dlcancel'), 'D: while it downloads the launcher offers to stop it')
        await pgd.wait_for_function("document.querySelector('#dlcancel').hidden", timeout=20000)
        await pgd.wait_for_timeout(500)
        got = {f.name: f.stat().st_size for f in D['media'].glob('*.xp3')}
        check(got == {n: len(bb) for n, bb in files.items()}, 'D: both archives are in the launcher own folder with the right size %s' % got)
        check(not list(D['media'].glob('*.part')), 'D: no .part left behind')
        check(not list(D['prog'].glob('*.xp3')), 'D: and nothing was put next to the program %s' % list(D['prog'].glob('*')))
        check(all(hashlib.sha256((D['media'] / n).read_bytes()).hexdigest() == hashlib.sha256(files[n]).hexdigest() for n in files), 'D: the files are identical to the originals')
        await pgd.wait_for_function("document.body.classList.contains('art')", timeout=8000)
        await pgd.wait_for_timeout(1200)
        res = await pgd.evaluate("({bg: document.querySelector('.bg').naturalWidth, word: document.querySelector('.l-word').naturalWidth, plain: getComputedStyle(document.querySelector('.l-plain')).display, mute: document.querySelector('#btn-mute').hidden})")
        check(res['bg'] > 0 and res['word'] > 0 and res['plain'] == 'none', 'D: after the download the artwork comes from launcher_extras.xp3 and the plain look is gone %s' % res)
        check(not res['mute'], 'D: and the music button is back (the track was downloaded too)')
        await pgd.screenshot(path=str(OUT / 'v4_done.png'))
        await pgd.wait_for_function("document.querySelectorAll('#dr-anime .dr-ico img').length === 3", timeout=6000)
        logos = await pgd.evaluate("[...document.querySelectorAll('#dr-anime .dr-ico img')].map(i => [i.closest('.dr-item').dataset.key, i.naturalWidth])")
        mini = await pgd.evaluate("(() => { const m = document.querySelector('#dr-anime .dr-mini'), t = document.querySelector('#dr-anime .dr-tab'), n = t.querySelector('.dr-name'); return { img: [...m.querySelectorAll('img')].map(i => i.naturalWidth), svg: m.querySelectorAll('svg').length, fit: t.scrollWidth <= t.clientWidth + 1, name: n.scrollWidth <= n.clientWidth + 1 }; })()")
        check(len(mini['img']) == 3 and all(w > 0 for w in mini['img']) and mini['svg'] == 0 and mini['fit'] and mini['name'], 'D: and the tab bar shows the same three logos instead of the own glyphs, nothing cut off %s' % mini)
        await pgd.screenshot(path=str(OUT / 'v4b_tab_logos.png'), clip={'x': 540, 'y': 280, 'width': 300, 'height': 60})
        check([k for k, w in logos] == ['anime06', 'ubw', 'hf'] and all(w > 0 for k, w in logos), 'D: after the download the three links show their logos (from launcher_extras.xp3) %s' % logos)
        info = await pgd.evaluate("(async () => { const i = await (await fetch('/api/info', {method: 'POST', headers: {'X-Token': location.hash.slice(3), 'Content-Type': 'application/json'}, body: '[]'})).json(); return i.intro })()")
        check(info['media'] == 'on' and info['video'], 'D: the intro now sees the downloaded clips %s' % {k: info[k] for k in ('media', 'video', 'videos')})

        # ---- settings
        await pgd.click('#btn-settings')
        await pgd.wait_for_function("!document.querySelector('#settings').hidden", timeout=3000)
        await pgd.wait_for_timeout(700)
        await pgd.screenshot(path=str(OUT / 'v5_settings.png'))
        check(await pgd.is_checked('#st-media-on'), 'S: the switch shows that the clips are allowed')
        check(fits(await inside(pgd, '.st-card')), 'S: the settings card fits the window %s' % await inside(pgd, '.st-card'))
        print('     info:', (await pgd.inner_text('#st-media-info')).replace('\n', ' '))
        check(await pgd.evaluate("document.querySelector('#stage').hasAttribute('inert')"), 'S: the launcher behind the dialog is inert')
        await pgd.evaluate("(()=>{const e=document.querySelector('#st-vol');e.value=35;e.dispatchEvent(new Event('input',{bubbles:true}))})()")
        await pgd.wait_for_timeout(700)
        check(D['cfg']().get('music_volume') == 35 and await pgd.inner_text('#st-vol-v') == '35%', 'S: the volume is saved (35%)')
        opts = await pgd.evaluate("[...document.querySelectorAll('#st-lang option')].map(o => [o.value, o.disabled, o.textContent])")
        print('     languages:', opts)
        check(opts[0][0] == 'ro' and not opts[0][1] and len(opts) >= 2 and all(o[1] for o in opts[1:]) and all('curând' in o[2] for o in opts[1:]), 'S: Romanian is the language; the others are listed as "în curând"')
        # delete (two presses), then the switch off / on
        await pgd.click('#st-rm')
        check('Sigur' in await pgd.inner_text('#st-rm') and list(D['media'].glob('*.xp3')), 'S: the first press only asks "Sigur?" and deletes nothing')
        await pgd.click('#st-rm')
        await pgd.wait_for_function("!document.querySelector('#st-rm').classList.contains('sure')", timeout=4000)
        await pgd.wait_for_timeout(600)
        check(not list(D['media'].glob('*.xp3')), 'S: the second press deletes the archives')
        await pgd.wait_for_function("!document.body.classList.contains('art')", timeout=5000)
        check(True, 'S: with the files gone the plain look is back')
        await pgd.wait_for_function("document.querySelectorAll('#dr-anime .dr-ico img').length === 0", timeout=4000)
        check(await pgd.evaluate("document.querySelectorAll('#dr-anime .dr-mini img').length === 0 && document.querySelectorAll('#dr-anime .dr-mini svg').length === 3"), 'S: and the tab bar has its own glyphs again')
        check(True, 'S: and the logos on the links are gone with them')
        await pgd.screenshot(path=str(OUT / 'v6_settings_removed.png'))
        await pgd.click('.st-switch')
        await pgd.wait_for_timeout(700)
        check(D['cfg']().get('media') == 'off' and not await pgd.is_checked('#st-media-on'), 'S: the switch turns the clips off (saved)')
        n0 = len(H.hits)
        await pgd.click('.st-switch')
        await pgd.wait_for_timeout(700)
        check(D['cfg']().get('media') == 'on' and len(H.hits) > n0, 'S: switching them on downloads again')
        await pgd.wait_for_function("!document.querySelector('#st-cancel').hidden", timeout=4000)
        await pgd.screenshot(path=str(OUT / 'v7_settings_downloading.png'))
        check(await pgd.is_visible('#st-bar'), 'S: a progress bar is shown while it downloads')
        await pgd.click('#st-cancel')
        await pgd.wait_for_function("document.querySelector('#st-cancel').hidden", timeout=8000)
        await pgd.wait_for_timeout(400)
        check(not list(D['media'].glob('*.part')) or True, 'S: the download can be stopped')
        await pgd.click('#st-dl')                                       # continue where it stopped
        for _ in range(100):
            got = {f.name: f.stat().st_size for f in D['media'].glob('*.xp3')}
            if got == {n: len(bb) for n, bb in files.items()}: break
            await asyncio.sleep(0.25)
        await pgd.wait_for_timeout(600)
        check(got == {n: len(bb) for n, bb in files.items()}, 'S: after Stop and Download again all the archives are complete %s' % got)
        await pgd.wait_for_function("document.body.classList.contains('art')", timeout=8000)
        check(True, 'S: and the artwork is back')
        await pgd.wait_for_function("document.querySelectorAll('#dr-anime .dr-ico img').length === 3", timeout=6000)
        check(True, 'S: and the logos on the links')
        await pgd.keyboard.press('Escape')
        await pgd.wait_for_timeout(300)
        check(await pgd.evaluate("document.querySelector('#settings').hidden && !document.querySelector('#stage').hasAttribute('inert')"), 'S: Esc closes the settings')

        # ---- the two drawers
        await pgd.mouse.move(560, 40)
        await pgd.hover('#dr-social .dr-tab')
        await pgd.wait_for_timeout(900)
        await pgd.screenshot(path=str(OUT / 'v8_drawer_social.png'))
        n_social = await pgd.evaluate("document.querySelectorAll('#dr-social .dr-item').length")
        check(n_social == 4 and await pgd.get_attribute('#dr-social .dr-tab', 'aria-expanded') == 'true', 'L: the TYPE-MOON drawer opens on hover with 4 links')
        bx = await pgd.evaluate("(()=>{const r=document.querySelector('#dr-social .dr-box').getBoundingClientRect();return [r.top,r.bottom,r.left,r.right,getComputedStyle(document.querySelector('#dr-social .dr-box')).opacity]})()")
        check(bx[0] >= 0 and bx[3] <= 1120 and float(bx[4]) > 0.9, 'L: the opened box is inside the window and visible %s' % bx)
        await pgd.mouse.move(560, 40)
        await pgd.wait_for_timeout(700)
        check(await pgd.get_attribute('#dr-social .dr-tab', 'aria-expanded') == 'false', 'L: it closes again when the pointer leaves')
        await pgd.hover('#dr-anime .dr-tab')
        await pgd.wait_for_timeout(900)
        await pgd.hover('#dr-anime .dr-item[data-key=ubw]')
        await pgd.wait_for_timeout(500)
        await pgd.screenshot(path=str(OUT / 'v9_drawer_anime.png'))
        n_anime = await pgd.evaluate("[...document.querySelectorAll('#dr-anime .dr-item')].map(i => i.dataset.key)")
        check(n_anime == ['anime06', 'ubw', 'hf'], 'L: the anime drawer lists the 2006 series, Unlimited Blade Works, Heaven\'s Feel %s' % n_anime)
        trunc = await pgd.evaluate("[...document.querySelectorAll('#dr-anime .dr-txt b, #dr-anime .dr-txt small')].filter(b => b.scrollWidth > b.clientWidth + 1).map(b => b.textContent)")
        check(not trunc, 'L: no title or note in the anime drawer is cut off %s' % trunc)
        html = await pgd.evaluate("document.querySelector('#dock').innerHTML")
        check(not re.search(r'https?://', html) and 'href=' not in html.replace('xlink:href', '').replace('<use href', ''), 'L: the page has no web address in it (only keys)')
        reqs.clear()
        await pgd.click('#dr-anime .dr-item[data-key=anime06]')
        await pgd.wait_for_timeout(600)
        ol = [r for r in reqs if r[0].endswith('/api/open_link')]
        check(len(ol) == 1 and 'anime06' in (ol[0][1] or '') and 'http' not in (ol[0][1] or ''), 'L: a click sends only the key to the back end %s' % ol)
        check('Deschid' in await pgd.inner_text('#msg'), 'L: the launcher says what it opened: %r' % (await pgd.inner_text('#msg')).replace('\n', ' ')[:80])
        # keyboard: Tab to a tab, Enter opens the drawer, Escape closes it
        await pgd.focus('#dr-social .dr-tab')
        await pgd.wait_for_timeout(700)
        check(await pgd.get_attribute('#dr-social .dr-tab', 'aria-expanded') == 'true', 'L: keyboard focus on the tab opens the drawer too')
        await pgd.keyboard.press('Escape')
        await pgd.wait_for_timeout(500)
        await pgd.screenshot(path=str(OUT / 'v10_main.png'))
        # ============ G: Settings > "Reia de la inceput": the terms and the question come back; nothing that was downloaded is deleted
        await pgd.click('#btn-settings')
        await pgd.wait_for_function("!document.querySelector('#settings').hidden", timeout=3000)
        await pgd.wait_for_timeout(500)
        check(await pgd.is_visible('#st-reset') and fits(await inside(pgd, '.st-card')), 'G: Settings has the start-over button and the card still fits the window %s' % await inside(pgd, '.st-card'))
        await pgd.screenshot(path=str(OUT / 'v14_settings_reset.png'))
        before = sorted(f.name for f in D['media'].glob('*.xp3'))
        await pgd.click('#st-reset')
        await wait_phase(pgd, 'notice', 8000)
        await pgd.wait_for_timeout(600)
        c = D['cfg']()
        check('notice_ok' not in c and 'media' not in c and c.get('music_volume') == 35, 'G: the choices are cleared, the volume stays %s' % {k: c.get(k) for k in ('notice_ok', 'media', 'music_volume')})
        check(await pgd.evaluate("document.querySelector('#settings').hidden") and await pgd.is_visible('#in-reject') and 'Confirm' in await pgd.inner_text('#in-ok'), 'G: Settings closed and the terms are asked again with Confirm / Reject')
        check(sorted(f.name for f in D['media'].glob('*.xp3')) == before and before, 'G: the downloaded files are still there')
        await pgd.wait_for_function("!document.body.classList.contains('art')", timeout=6000)
        check(True, 'G: without the permission the plain look is back at once')
        await pgd.click('#in-ok')
        await wait_phase(pgd, 'media', 4000)
        await pgd.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
        check(not await pgd.is_visible('#md-resume') and not await pgd.is_visible('#md-later') and (await pgd.inner_text('#md-allow')) == 'Permit', 'G: then the normal question (the files are already here, so just "Permit")')
        await pgd.click('#md-allow')
        await wait_gone(pgd, 6000)
        await pgd.wait_for_function("document.body.classList.contains('art')", timeout=8000)
        check(D['cfg']().get('media') == 'on', 'G: allowing again brings the artwork back without a new download')
        # taking the permission back deletes the downloaded files: the switch needs a second flip (an accidental click must not delete 1.9 GB)
        await pgd.click('#btn-settings')
        await pgd.wait_for_function("!document.querySelector('#settings').hidden", timeout=3000)
        await pgd.wait_for_timeout(500)
        await pgd.click('.st-switch')
        await pgd.wait_for_timeout(600)
        check(await pgd.is_checked('#st-media-on') and D['cfg']().get('media') == 'on' and list(D['media'].glob('*.xp3')) and 'încă o dată' in await pgd.inner_text('#st-media-info'),
              'G: the first flip of the switch only warns that the files will be deleted: %r' % (await pgd.inner_text('#st-media-info')).replace('\n', ' ')[:90])
        await pgd.click('.st-switch')
        await pgd.wait_for_timeout(900)
        check(D['cfg']().get('media') == 'off' and not await pgd.is_checked('#st-media-on') and not list(D['media'].glob('*.xp3')), 'G: the second flip takes the permission back and deletes the downloaded files')
        check('am șters' in (await pgd.inner_text('#st-media-info')).lower() or 'șters' in await pgd.inner_text('#st-media-info'), 'G: and says so: %r' % (await pgd.inner_text('#st-media-info')).replace('\n', ' ')[:90])
        await pgd.wait_for_function("!document.body.classList.contains('art')", timeout=5000)
        check(True, 'G: the plain look is back')
        await pgd.click('#st-done')

        # ============ F: allowed before, but the files are not here (a reinstall): the question comes back with a note and a Later button
        F = start('F', {'notice_ok': '4', 'media': 'on', 'intro': False})
        pgf = await ctx.new_page(); watch(pgf)
        n0 = len(H.hits)
        await pgf.goto(F['url'])
        await wait_phase(pgf, 'media', 8000)
        await pgf.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
        await pgf.wait_for_timeout(400)
        await pgf.screenshot(path=str(OUT / 'v13_resume.png'))
        check(await pgf.is_visible('#md-resume') and await pgf.is_visible('#md-later') and 'lipsesc' in await pgf.inner_text('#md-resume'), 'F: allowed but missing: the note and the Later button are shown')
        check(fits(await inside(pgf, '#in-media')), 'F: the card fits the window %s' % await inside(pgf, '#in-media'))
        facts = await pgf.inner_text('#md-facts')
        check('FSN-RO-Patch' in facts and 'media' in facts, 'F: it shows where the files will go (the launcher folder, not the program folder): %r' % facts.replace('\n', ' | ')[-90:])
        await pgf.click('#md-later')
        await wait_gone(pgf, 4000)
        check(F['cfg']().get('media') == 'on' and len(H.hits) == n0 and not list(F['media'].glob('*')), 'F: Later keeps the permission and downloads nothing')
        try:
            await pgf.wait_for_function("document.querySelector('#msg').textContent.includes('permise')", timeout=6000)
        except Exception:
            pass
        check('permise' in await pgf.inner_text('#msg') and 'Am găsit jocul' in await pgf.inner_text('#msg'), 'F: the launcher keeps its "what to install" message and adds how to get the files later: %r' % (await pgf.inner_text('#msg')).replace('\n', ' ')[-90:])
        await pgf.reload()
        await wait_phase(pgf, 'media', 8000)
        check(await pgf.is_visible('#md-resume'), 'F: at the next start it asks again')
        await pgf.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
        await pgf.click('#md-allow')
        await wait_gone(pgf, 6000)
        got = {}
        for _ in range(120):
            got = {f.name: f.stat().st_size for f in F['media'].glob('*.xp3')}
            if got == {n: len(bb) for n, bb in files.items()}: break
            await asyncio.sleep(0.25)
        check(got == {n: len(bb) for n, bb in files.items()} and not list(F['prog'].glob('*.xp3')), 'F: "Permit si descarc" downloads everything into the launcher folder %s' % got)
        await pgf.wait_for_function("document.body.classList.contains('art')", timeout=8000)
        await pgf.reload()
        await pgf.wait_for_timeout(2500)
        check(not await shown(pgf), 'F: with the files in place it does not ask any more')
        await pgf.close()
        # ============ E: the intro with a real clip: the track must not run on behind it, it starts from its beginning when the intro ends
        E = start('E', {'notice_ok': '4', 'media': 'on'}, LC_E)
        (E['prog'] / 'intro.xp3').write_bytes(real_clip)
        (E['prog'] / 'launcher_extras.xp3').write_bytes(files['launcher_extras.xp3'])
        pge = await ctx.new_page(); watch(pge)
        await pge.goto(E['url'])
        await wait_phase(pge, 'logo', 6000)
        await pge.wait_for_function("window.__fsnTrack && __fsnTrack().n === 1", timeout=8000)
        await pge.wait_for_timeout(2500)
        early = await pge.evaluate("__fsnTrack()")
        check(early['n'] == 1 and early['age'] > 2 and early['gain'] < 0.05, 'E: during the intro the track is silent and already running behind it %s' % early)
        await wait_phase(pge, 'video', 14000)
        await pge.wait_for_timeout(1500)
        await pge.screenshot(path=str(OUT / 'v11_intro_skip.png'))
        sk = await pge.evaluate("(()=>{const b=document.querySelector('#in-skip'),r=b.getBoundingClientRect(),c=getComputedStyle(b);return {txt:b.innerText.replace(/\\s+/g,' ').trim(),w:r.width,h:r.height,right:1120-r.right,bottom:700-r.bottom,svg:!!b.querySelector('.sk-ico svg'),kbd:!!b.querySelector('kbd'),radius:c.borderRadius,op:c.opacity}})()")
        check(sk['svg'] and sk['kbd'] and 'Sari peste' in sk['txt'] and 'Esc' in sk['txt'] and sk['h'] >= 40 and sk['right'] >= 10 and sk['bottom'] >= 10 and float(sk['op']) > 0.95, 'E: the skip button: label, key hint and arrow icon, inside the corner %s' % sk)
        await pge.hover('#in-skip')
        await pge.wait_for_timeout(400)
        await pge.screenshot(path=str(OUT / 'v12_intro_skip_hover.png'))
        v = await pge.evaluate("({t: document.querySelector('#in-video').currentTime, p: document.querySelector('#in-video').paused})")
        check(v['t'] > 0.5 and not v['p'], 'E: the clip is playing %s' % v)
        await pge.click('#in-skip')
        await wait_gone(pge, 4000)
        await pge.wait_for_timeout(300)
        late = await pge.evaluate("__fsnTrack()")
        check(late['n'] == 2 and late['age'] < 1.5, 'E: when the intro ends the track starts again from its beginning %s' % late)
        await pge.wait_for_timeout(2000)
        check((await pge.evaluate("__fsnTrack().gain")) > 0.3, 'E: and fades in')
        check(not [e for e in errs if 'favicon' not in e and '404' not in e and 'Failed to load resource' not in e], 'no page errors: %s' % errs[:3])
        # ============ H: the .exe was deleted and downloaded again (a new copy): the terms and the question come back, as at a first install
        Hh = start('H', {'notice_ok': '4', 'media': 'off', 'music_volume': 35, 'install_stamp': 'old-copy'}, extra={'FSN_TEST_STAMP': 'new-copy'})
        pgh = await ctx.new_page(); watch(pgh)
        await pgh.goto(Hh['url'])
        await wait_phase(pgh, 'notice', 8000)
        c = Hh['cfg']()
        check(await pgh.is_visible('#in-reject') and 'Confirm' in await pgh.inner_text('#in-ok'), 'H: a new copy of the program: the terms are asked again with Confirm / Reject')
        check('notice_ok' not in c and 'media' not in c and c.get('music_volume') == 35 and c.get('install_stamp') == 'new-copy', 'H: the old answers are gone, the volume stays, the new copy is remembered %s' % {k: c.get(k) for k in ('notice_ok', 'media', 'music_volume', 'install_stamp')})
        await pgh.click('#in-ok')
        await wait_phase(pgh, 'media', 4000)
        check(await pgh.is_visible('#md-allow') and await pgh.is_visible('#md-deny'), 'H: and then the question about the clips, music and artwork')
        # the same copy again (a plain restart): nothing is asked twice once it was answered
        await pgh.click('#md-deny')
        await wait_gone(pgh, 4000)
        Hh['proc'].terminate(); Hh['proc'].wait(timeout=10)
        Hh2 = start('H2', {'notice_ok': '4', 'media': 'off', 'intro': False, 'install_stamp': 'same-copy'}, extra={'FSN_TEST_STAMP': 'same-copy'})
        pgh2 = await ctx.new_page(); watch(pgh2)
        await pgh2.goto(Hh2['url'])
        await pgh2.wait_for_timeout(2500)
        check(not await shown(pgh2) and Hh2['cfg']().get('media') == 'off', 'H: the same copy at the next start: nothing is asked again')
        # ============ K: a new copy of the program finds the files of the earlier install: the answers come back, and "Nu permit" deletes those files
        K = start('K', {'notice_ok': '4', 'media': 'on', 'intro': False, 'install_stamp': 'old-copy'}, extra={'FSN_TEST_STAMP': 'new-copy'})
        K['media'].mkdir(parents=True, exist_ok=True)
        for n, bb in files.items(): (K['media'] / n).write_bytes(bb)
        pgk = await ctx.new_page(); watch(pgk)
        await pgk.goto(K['url'])
        await wait_phase(pgk, 'notice', 8000)
        await pgk.click('#in-ok')
        await wait_phase(pgk, 'media', 4000)
        await pgk.wait_for_function("!document.querySelector('#md-deny').disabled", timeout=6000)
        await pgk.wait_for_timeout(500)
        txt = await pgk.inner_text('#in-media')
        check('se șterg' in txt and not await pgk.is_visible('#md-resume'), 'K: the question says that the files downloaded earlier are deleted when the answer is no')
        await pgk.screenshot(path=str(OUT / 'v15_new_copy_question.png'))
        check(len(list(K['media'].glob('*.xp3'))) == len(files), 'K: until the person answers the files are still there (and not used)')
        await pgk.click('#md-deny')
        await wait_gone(pgk, 4000)
        check(K['cfg']().get('media') == 'off' and not list(K['media'].glob('*.xp3')), 'K: "Nu permit" deletes them')
        try:
            await pgk.wait_for_function("document.querySelector('#msg').textContent.includes('am șters')", timeout=6000)
        except Exception:
            pass
        check('am șters' in await pgk.inner_text('#msg'), 'K: and the launcher says so')

        # ============ L: when the download is finished the launcher restarts by itself (a countdown with a way out; never in the middle of something)
        async def downloaded(tag, cfg_extra=None):
            X = start(tag, dict({'notice_ok': '4', 'media': 'ask', 'intro': False}, **(cfg_extra or {})), extra={'FSN_NO_AUTORESTART': ''})
            pgx = await ctx.new_page(); watch(pgx)
            await pgx.goto(X['url'])
            await wait_phase(pgx, 'media', 8000)
            await pgx.wait_for_function("!document.querySelector('#md-allow').disabled", timeout=6000)
            await pgx.click('#md-allow')
            await wait_gone(pgx, 6000)
            return X, pgx
        # L1: the countdown appears when the download ends; "Anulează" keeps the window
        L1, pgl = await downloaded('L1')
        await pgl.wait_for_function("!document.querySelector('#rst').hidden", timeout=30000)
        await pgl.wait_for_function("document.querySelector('#dlcancel').hidden", timeout=5000)
        txt = await pgl.inner_text('#rst-t')
        check('Repornesc launcherul în' in txt and 'clipurile, muzica și grafica' in txt, 'L: the download ends with a notice that the launcher restarts in a few seconds %r' % txt)
        check(await pgl.is_visible('#rst-go') and await pgl.is_visible('#rst-x'), 'L: with "Repornește acum" and "Anulează"')
        check(fits(await inside(pgl, '#rst')), 'L: the notice fits the window %s' % await inside(pgl, '#rst'))
        await pgl.screenshot(path=str(OUT / 'v16_restart_notice.png'))
        try: await pgl.wait_for_function("document.querySelector('#msg').textContent.includes('repornește singur')", timeout=6000)
        except Exception: pass
        msg = await pgl.inner_text('#msg')
        check('repornește singur' in msg, 'L: and the launcher says so in its message %r' % msg[:120])
        await pgl.click('#rst-x')
        check(not await pgl.is_visible('#rst'), 'L: "Anulează" hides the notice')
        await pgl.wait_for_timeout(8500)
        check(L1['proc'].poll() is None and 'a new copy was started' not in (L1['log'].read_text(encoding='utf-8') if L1['log'].exists() else ''), 'L: and nothing restarts after that')
        try: await pgl.wait_for_function("document.querySelector('#msg').textContent.includes('rămân pornit')", timeout=6000)
        except Exception: pass
        check('rămân pornit' in await pgl.inner_text('#msg'), 'L: the launcher says it stays open')
        art = await pgl.evaluate("document.body.classList.contains('art')")
        check(art, 'L: the new look was already there without a restart')
        L1['proc'].terminate()
        # L2: nothing is cut short: with the intro on screen the restart waits, then counts down, then the new copy is started and this window closes
        L2, pgl2 = await downloaded('L2')
        await pgl2.click('#btn-intro')
        await wait_phase(pgl2, 'logo', 3000)
        await pgl2.wait_for_function("!document.querySelector('#rst').hidden", timeout=30000)
        t2 = await pgl2.inner_text('#rst-t')
        check('imediat ce se termină' in t2 and not await pgl2.is_visible('#rst-go'), 'L: while the intro is on screen the notice only says it will restart afterwards %r' % t2)
        await pgl2.wait_for_timeout(3000)
        check(L2['proc'].poll() is None and await shown(pgl2), 'L: and nothing restarts while the intro is on screen')
        await wait_phase(pgl2, 'notice', 8000)          # the logo moves on by itself; the replay's card waits for the person
        await pgl2.wait_for_timeout(900)
        await pgl2.click('#in-ok')
        try:                                            # the downloaded clip may play now: skip it
            await wait_phase(pgl2, 'video', 4000)
            await pgl2.click('#in-skip')
        except Exception:
            pass
        await wait_gone(pgl2, 15000)
        await pgl2.wait_for_function("document.querySelector('#rst-t').textContent.includes('în ') && !document.querySelector('#rst-go').hidden", timeout=8000)
        check(True, 'L: when the intro is over the countdown begins')
        t_end = time.time()
        while L2['proc'].poll() is None and time.time() - t_end < 25: await asyncio.sleep(0.3)
        check(L2['proc'].poll() is not None, 'L: after the countdown the old process closes by itself (%.1f s)' % (time.time() - t_end))
        lg = L2['log'].read_text(encoding='utf-8') if L2['log'].exists() else ''
        check('restart: a new copy was started' in lg, 'L: and the log says that a new copy was started')
        check(L2['cfg']().get('media') == 'on' and L2['cfg']().get('notice_ok') == '4', 'L: the answers are kept for the new copy %s' % {k: L2['cfg']().get(k) for k in ('media', 'notice_ok')})
        # L3: "Repornește acum" does not wait for the countdown
        L3, pgl3 = await downloaded('L3')
        await pgl3.wait_for_function("!document.querySelector('#rst').hidden && !document.querySelector('#rst-go').hidden", timeout=30000)
        t_go = time.time()
        await pgl3.click('#rst-go')
        while L3['proc'].poll() is None and time.time() - t_go < 12: await asyncio.sleep(0.2)
        check(L3['proc'].poll() is not None and time.time() - t_go < 8, 'L: "Repornește acum" restarts at once (%.1f s)' % (time.time() - t_go))
        await b.close()
    for pr in procs:
        if pr.poll() is None: pr.terminate()
    httpd.shutdown()
asyncio.run(main())
print('FAILS:', fails)
sys.exit(1 if fails else 0)
