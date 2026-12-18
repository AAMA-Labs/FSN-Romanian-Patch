"""End-to-end check of the launcher window: starts installer.py in browser mode and drives the page with Playwright.
   python3 tests/ui_e2e.py   (needs playwright + chromium; GAME_SRC env = folder with data.xp3 for the 'verified' check)"""
import asyncio, io, json, os, re, shutil, subprocess, sys, tempfile, time
from PIL import Image
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_out_')))
OUT.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix='fsnui_'))
game = tmp / 'Fate／stay night'
game.mkdir()
(game / 'Fate.exe').write_bytes(b'MZ')
src = os.environ.get('FSN_GAME_SRC')
if src and (Path(src) / 'data.xp3').exists():
    shutil.copy(Path(src) / 'data.xp3', game / 'data.xp3')
appdata = tmp / 'appdata'
(appdata / 'FSN-RO-Patch').mkdir(parents=True)
(appdata / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps({'game': str(game), 'intro': False, 'notice_ok': '4', 'media': 'on'}), encoding='utf-8')
prog = tmp / 'Translation'          # where the program would sit: next to the game folder
prog.mkdir()
env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_NO_YOUTUBE='1')
proc = subprocess.Popen([sys.executable, '-B', str(ROOT / 'installer.py'), '--browser', '--no-open'], cwd=str(ROOT), env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
url = None
for _ in range(100):
    line = proc.stdout.readline()
    m = re.search(r'Launcher: (\S+)', line)
    if m:
        url = m.group(1); break
assert url, 'server did not start'
print('url', url)
from playwright.async_api import async_playwright
fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)

async def later(page):
    # media is allowed in this config but no file is on this computer: every time the page opens, the launcher asks again; answer "Later"
    await page.wait_for_selector('#md-later:visible', timeout=15000)
    await page.click('#md-later')

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=2)
        pg = await ctx.new_page()
        errs = []
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(url)
        await later(pg)
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Am găsit jocul')", timeout=15000)
        await pg.wait_for_timeout(1500)
        await pg.screenshot(path=str(OUT / '1_start.png'))
        check(await pg.inner_text('#ver') == '0.8', 'version shown')
        check('v0.8' in await pg.inner_text('#notes-body') and 'v0.7' in await pg.inner_text('#notes-body') and '13 dec 2026' in await pg.inner_text('#notes-body'), 'patch notes with Romanian dates')
        check(await pg.locator('.comp').count() == 4, 'four rows: Prolog + interfață, Traseul Fate, and the two routes still to come')
        check(await pg.locator('.comp.soon').count() == 2 and await pg.locator('.comp.soon input:disabled').count() == 2, 'Unlimited Blade Works and Heaven\'s Feel are grayed out and cannot be ticked')
        check('în curând' in await pg.locator('.comp.soon').nth(0).inner_text() and 'Unlimited Blade Works' in await pg.locator('.comp.soon').nth(0).inner_text(), 'first soon row says so')
        check(await pg.locator('.comp:not(.soon) input:checked').count() == 2, 'the two real options start ticked')
        check(await pg.is_enabled('#btn-install'), 'install enabled')
        check('verificat' in await pg.inner_text('#fstatus') if (game / 'data.xp3').exists() else True, 'data.xp3 verified text')
        check(str(game) == await pg.input_value('#path'), 'path shown')
        check('lipsesc' in await pg.inner_text('#fstatus') and 'warn' in (await pg.get_attribute('#fstatus', 'class')), 'incomplete game folder is flagged in the status line')
        check('lipsesc' in await pg.inner_text('#msg'), 'incomplete game folder is flagged in the message')
        check(await pg.is_checked('#opt-close'), 'close-on-play option is on by default')
        await pg.uncheck('#opt-close')
        await pg.wait_for_timeout(300)
        check(json.loads((appdata / 'FSN-RO-Patch' / 'config.json').read_text(encoding='utf-8')).get('close_on_play') is False, 'close-on-play off is saved')
        await pg.check('#opt-close')
        await pg.wait_for_timeout(300)
        check(json.loads((appdata / 'FSN-RO-Patch' / 'config.json').read_text(encoding='utf-8')).get('close_on_play') is True, 'close-on-play on is saved')
        tags = await pg.locator('.comp small').all_inner_texts()
        check(len(tags) == 4 and all('neinstalat' in t for t in tags[:2]) and all('curând' in t for t in tags[2:]), 'both real options neinstalat, the two routes in curând: %s' % tags)
        # music
        await pg.wait_for_function("document.querySelector('#now').classList.contains('on')", timeout=15000)
        check('The Battle Is to the Strong' in await pg.inner_text('#now'), 'track credit shown')
        await pg.click('#btn-mute')
        check(await pg.evaluate("document.body.classList.contains('muted')"), 'mute toggles (class)')
        cfg = json.loads((appdata / 'FSN-RO-Patch' / 'config.json').read_text(encoding='utf-8'))
        check(cfg.get('music_muted') is True, 'mute saved to config')
        await pg.click('#btn-mute')
        # browse without a dialog -> hint
        await pg.click('#browse')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('lipește')", timeout=8000)
        check(True, 'browse fallback message')
        # ticking Fate ticks the base it needs; unticking the base unticks Fate
        await pg.uncheck('.comp:nth-child(1) input')
        check(not await pg.is_checked('.comp:nth-child(2) input'), 'unticking the base unticks the Fate route')
        await pg.check('.comp:nth-child(2) input')
        check(await pg.is_checked('.comp:nth-child(1) input'), 'ticking the Fate route ticks the base again')
        # install only the base (Prolog + interfață = patch.xp3 + patch2.xp3)
        await pg.uncheck('.comp:nth-child(2) input')
        await pg.click('#btn-install')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Gata, maestre')", timeout=30000)
        await pg.wait_for_timeout(600)
        await pg.screenshot(path=str(OUT / '2_installed_base.png'))
        check((game / 'patch.xp3').exists() and (game / 'patch2.xp3').exists() and not (game / 'patch3.xp3').exists(), 'the base option copied patch.xp3 and patch2.xp3 only')
        tags = await pg.locator('.comp small').all_inner_texts()
        check('neinstalat' not in tags[0] and 'instalat' in tags[0] and 'neinstalat' in tags[1], 'state tags updated: %s' % tags)
        await pg.click('#logrow')
        check(await pg.evaluate("document.querySelector('#logpanel').classList.contains('open')"), 'log panel opens')
        await pg.screenshot(path=str(OUT / '3_log.png'))
        await pg.keyboard.press('Escape')
        # now the Fate route
        await pg.check('.comp:nth-child(2) input')
        await pg.click('#btn-install')
        await pg.wait_for_function("document.querySelector('#logpanel').textContent.includes('patch3.xp3 instalat')", timeout=30000)
        await pg.wait_for_function("!document.querySelector('#btn-uninstall').disabled", timeout=10000)
        check((game / 'patch3.xp3').exists(), 'patch3.xp3 copied')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('traseul Fate')", timeout=10000)
        check(True, 'the done message mentions the Fate route')
        await pg.screenshot(path=str(OUT / '3b_installed_all.png'))
        await pg.click('#btn-uninstall')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('din nou cele originale')", timeout=30000)
        check(not any((game / f).exists() for f in ('patch.xp3', 'patch2.xp3', 'patch3.xp3')), 'uninstalled')
        check(not (game / '_fsn_ro_backup').exists(), 'no leftover backup dir')
        # the Fate file alone in the game: the engine would ignore it, and the window must say so (v0.5)
        shutil.copyfile(ROOT / 'patch_files' / 'patch3.xp3', game / 'patch3.xp3')
        await pg.reload()                                    # the way a person meets it: the window opens on that game folder
        await later(pg)
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('nu merge')", timeout=15000)
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('completez ce lipsește')", timeout=15000)
        txt = await pg.inner_text('#comps')
        check('instalat, dar inactiv' in txt, 'Fate route shown as installed but inactive')
        check('prologul și interfața' in await pg.inner_text('#msg'), 'message names what is missing')
        await pg.screenshot(path=str(OUT / '3c_inactive.png'))
        await pg.click('#btn-install')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Totul este deja instalat') || document.querySelector('#msg').textContent.includes('traseul Fate')", timeout=30000)
        check((game / 'patch.xp3').exists() and (game / 'patch2.xp3').exists(), 'Install completed the missing files')
        await pg.click('#btn-uninstall')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('din nou cele originale')", timeout=30000)
        check(not any((game / f).exists() for f in ('patch.xp3', 'patch2.xp3', 'patch3.xp3')), 'uninstalled again')
        # bad folder typed by hand
        await pg.fill('#path', str(tmp))
        await pg.press('#path', 'Enter')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Fate.exe')", timeout=8000)
        check(await pg.is_disabled('#btn-install'), 'install disabled for a wrong folder')
        await pg.screenshot(path=str(OUT / '4_wrong_folder.png'))
        # good folder again
        await pg.fill('#path', str(game))
        await pg.press('#path', 'Enter')
        await pg.wait_for_function("document.querySelector('#btn-install').disabled === false", timeout=8000)
        check(True, 'back to a good folder')
        check(not errs, 'no console errors: %s' % errs[:3])
        # narrow window: stage scales
        await pg.set_viewport_size({'width': 640, 'height': 400})
        await pg.wait_for_timeout(300)
        await pg.screenshot(path=str(OUT / '5_small.png'))
        # a window that is NOT 1120:700 (the real one is a bit off): the artwork must reach every edge, no black strips
        for (w, h) in ((1090, 660), (1280, 640), (820, 700), (1120, 700)):
            await pg.set_viewport_size({'width': w, 'height': h})
            await pg.wait_for_timeout(250)
            shot = await pg.screenshot()
            im = Image.open(io.BytesIO(shot)).convert('RGB')
            sx = im.width / w
            pts = [(2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3), (2, h // 2), (w - 3, h // 2), (w // 2, 2), (w // 2, h - 3)]
            dark = []
            for (x, y) in pts:
                r, g, bl = im.getpixel((int(x * sx), int(y * sx)))
                if r + g + bl < 70:        # the old strips were the page colour #050c1e = 5 + 12 + 30
                    dark.append((x, y, (r, g, bl)))
            check(not dark, 'window %dx%d: artwork reaches every edge, no black strips (dark points: %s)' % (w, h, dark))
            if (w, h) == (937, 568):
                await pg.screenshot(path=str(OUT / '5b_odd_window.png'))
            # the content itself stays inside the window
            box = await pg.evaluate("(() => { const r = document.querySelector('#app').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()")
            check(box[0] >= -0.5 and box[1] >= -0.5 and box[2] <= w + 0.5 and box[3] <= h + 0.5, 'window %dx%d: content (scaled 1120x700) fits: %s' % (w, h, [round(v) for v in box]))
        await pg.set_viewport_size({'width': 640, 'height': 400})
        await pg.wait_for_timeout(300)
        # inside the pywebview window (?app=1) the minimise button is shown; in a plain browser window it is hidden
        app = await ctx.new_page()
        await app.goto(url.replace('/index.html#', '/index.html?app=1#'))
        await app.wait_for_function("document.querySelector('#msg').textContent.length > 5", timeout=15000)
        check(await app.is_visible('#btn-min'), 'minimise visible in app window')
        check(not await pg.is_visible('#btn-min'), 'minimise hidden in browser window')
        # every picture and font of the page loaded (broken ones were the symptom in the built .exe)
        try:                                                                       # the artwork is fetched after the page opens: give the pictures a moment to arrive
            await app.wait_for_function("[...document.images].filter(i => !i.hidden).every(i => i.complete)", timeout=8000)
        except Exception:
            pass
        broken = await app.evaluate("[...document.images].filter(i => !i.hidden && (!i.complete || i.naturalWidth === 0)).map(i => i.src)")
        check(not broken, 'all images loaded: %s' % broken)
        fonts = await app.evaluate("document.fonts.ready.then(() => [...document.fonts].filter(f => f.status === 'error').map(f => f.family + ' ' + f.weight))")
        check(not fonts, 'no font failed to load: %s' % fonts)
        # ---- Play, "stay open" mode: music off (not saved), launcher stays, the mute button brings the music back
        await app.close()
        await pg.set_viewport_size({'width': 1120, 'height': 700})
        await pg.reload()
        await later(pg)
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Am găsit jocul') || document.querySelector('#msg').textContent.includes('Totul')", timeout=15000)
        await pg.wait_for_function("document.querySelector('#now').classList.contains('on')", timeout=15000)
        await pg.uncheck('#opt-close')
        await pg.wait_for_timeout(300)
        await pg.click('#btn-play')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('stă în fundal')", timeout=8000)
        check(await pg.evaluate("document.body.classList.contains('muted')"), 'music is switched off when the game starts')
        cfg = json.loads((appdata / 'FSN-RO-Patch' / 'config.json').read_text(encoding='utf-8'))
        check(cfg.get('music_muted') is not True, 'the automatic mute is not saved as the user\'s choice')
        check(proc.poll() is None, 'launcher still running in stay-open mode')
        await pg.wait_for_function("document.querySelector('#btn-play').disabled === false", timeout=8000)
        await pg.click('#btn-mute')
        check(not await pg.evaluate("document.body.classList.contains('muted')"), 'mute button brings the music back after Play')
        await pg.screenshot(path=str(OUT / '6_stay_open.png'))
        # ---- Play, default mode: the launcher closes itself (the server process exits)
        await pg.check('#opt-close')
        await pg.wait_for_timeout(300)
        await pg.click('#btn-play')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Închid launcherul')", timeout=8000)
        await pg.screenshot(path=str(OUT / '7_closing.png'))
        try:
            proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            pass
        check(proc.poll() is not None, 'launcher process exits by itself after Play')
        await b.close()
asyncio.run(main())
proc.terminate()
print('FAILS:', fails)
sys.exit(1 if fails else 0)
