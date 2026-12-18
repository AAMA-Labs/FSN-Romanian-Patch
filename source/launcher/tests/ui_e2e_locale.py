"""End-to-end check of the Japanese-locale behaviour of the window, with a pretend Windows locale (tests/fake_locale.py).
   python3 tests/ui_e2e_locale.py"""
import asyncio, json, os, re, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_loc_')))
OUT.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix='fsnloc_'))
game = tmp / 'Fate／stay night'
game.mkdir()
(game / 'Fate.exe').write_bytes(b'MZ')
appdata = tmp / 'appdata'
(appdata / 'FSN-RO-Patch').mkdir(parents=True)
(appdata / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps({'game': str(game), 'intro': False, 'notice_ok': '4', 'media': 'off'}), encoding='utf-8')
state = tmp / 'locale.json'
state.write_text(json.dumps({'live': 'en-US', 'cfg': 'en-US', 'uac': 0}), encoding='utf-8')
prog = tmp / 'Translation'; prog.mkdir()
env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_NO_YOUTUBE='1', FSN_FAKE_LOCALE=str(state))
proc = subprocess.Popen([sys.executable, '-B', str(ROOT / 'tests' / 'run_with_fake_locale.py'), '--browser', '--no-open'], cwd=str(ROOT), env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
url = None
for _ in range(100):
    m = re.search(r'Launcher: (\S+)', proc.stdout.readline())
    if m:
        url = m.group(1); break
assert url, 'server did not start'
from playwright.async_api import async_playwright
fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)
def st(): return json.loads(state.read_text(encoding='utf-8'))
def cfg(): return json.loads((appdata / 'FSN-RO-Patch' / 'config.json').read_text(encoding='utf-8'))

async def msg_has(pg, text, timeout=15000):
    await pg.wait_for_function("t => document.querySelector('#msg').textContent.includes(t)", arg=text, timeout=timeout)

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=2)
        pg = await ctx.new_page()
        errs = []
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(url)
        await msg_has(pg, 'Am găsit jocul')
        await pg.wait_for_timeout(1200)
        # 1. fresh game folder, Windows is en-US: the pill says so, but no button yet (nothing installed)
        check(await pg.is_visible('#locale') and 'en-US' in await pg.inner_text('#locale'), 'pill shows the current locale: %s' % await pg.inner_text('#locale'))
        check(not await pg.is_visible('#locbtn'), 'no locale button before the patch is installed')
        await pg.screenshot(path=str(OUT / 'L1_start.png'))
        # 2. install: switches the locale on its own, notes the original, asks for a restart
        await pg.click('#btn-install')
        await msg_has(pg, 'Patch instalat.', 30000)
        await msg_has(pg, 'ca să se aplice', 8000)
        check(st()['cfg'] == 'ja-JP' and st()['live'] == 'en-US', 'locale switched to ja-JP (restart pending)')
        check(cfg().get('locale_backup', {}).get('name') == 'en-US', 'original locale noted: %s' % cfg().get('locale_backup'))
        check('repornește' in (await pg.inner_text('#msg')).lower(), 'message asks for a restart')
        check('japoneză după repornire' in await pg.inner_text('#locale'), 'pill: japanese after restart')
        check(await pg.is_visible('#locbtn') and 'Repornește' in await pg.inner_text('#locbtn'), 'restart button shown')
        await pg.screenshot(path=str(OUT / 'L2_installed_pending.png'))
        # 3. restart button needs two presses (it would restart the computer): the first one only asks
        await pg.click('#locbtn')
        check('Sigur' in await pg.inner_text('#locbtn'), 'restart button asks for a second press')
        # 4. Play before the restart: warning, game not started; pressing again within 15 s starts it
        await pg.click('#btn-play')
        await msg_has(pg, 'nu a fost repornit', 8000)
        check(proc.poll() is None, 'launcher still open after the warning')
        # 5. "restart Windows" (live follows the stored value) and come back to the window
        s = st(); s['live'] = s['cfg']; state.write_text(json.dumps(s), encoding='utf-8')
        await pg.evaluate("window.dispatchEvent(new Event('focus'))")
        await pg.wait_for_function("document.querySelector('#locale').textContent.includes('✓')", timeout=8000)
        check(not await pg.is_visible('#locbtn'), 'no button once the locale is Japanese')
        await pg.screenshot(path=str(OUT / 'L3_japanese.png'))
        # 6. uninstall everything: the original locale comes back, with a warning that the game cannot be played
        await pg.click('#btn-uninstall')
        await msg_has(pg, 'nu mai poate fi jucat', 30000)
        check(st()['cfg'] == 'en-US', 'original locale restored (restart pending)')
        check(cfg().get('locale_backup') is None, 'note cleared after restoring')
        check('nu mai poate fi jucat' in await pg.inner_text('#msg'), 'warning: the game cannot be played')
        check(await pg.evaluate("document.querySelector('#msg').classList.contains('err')"), 'warning shown in the warning colour')
        check('revine la en-US' in await pg.inner_text('#locale'), 'pill: back to en-US after restart: %s' % await pg.inner_text('#locale'))
        await pg.screenshot(path=str(OUT / 'L4_restored_warning.png'))
        # 7. permission refused: install still works, the message says what to do, the button tries again
        s = st(); s['live'] = s['cfg'] = 'en-US'; s['uac'] = 1223; state.write_text(json.dumps(s), encoding='utf-8')
        await pg.evaluate("window.dispatchEvent(new Event('focus'))")
        await pg.wait_for_timeout(600)
        await pg.click('#btn-install')
        await msg_has(pg, 'permisiunea de administrator', 30000)
        await pg.wait_for_timeout(1500)
        check((game / 'patch.xp3').exists(), 'patch installed even though the permission was refused')
        check(st()['cfg'] == 'en-US' and cfg().get('locale_backup') is None, 'locale unchanged and no note after a refusal')
        check(await pg.is_visible('#locbtn') and 'Setează' in await pg.inner_text('#locbtn'), 'button offers to set the Japanese locale')
        await pg.screenshot(path=str(OUT / 'L5_refused.png'))
        s = st(); s['uac'] = 0; state.write_text(json.dumps(s), encoding='utf-8')
        await pg.click('#locbtn')
        await msg_has(pg, 'schimbată în japoneză', 15000)
        check(st()['cfg'] == 'ja-JP', 'the button switched it')
        # 8. second Play press within 15 s starts the game anyway (soft warning), and the launcher closes
        s = st(); s['live'] = 'en-US'; state.write_text(json.dumps(s), encoding='utf-8')
        await pg.evaluate("window.dispatchEvent(new Event('focus'))")
        await pg.wait_for_timeout(600)
        await pg.click('#btn-play'); await msg_has(pg, 'nu a fost repornit', 8000)
        await pg.wait_for_function("!document.querySelector('#btn-play').disabled", timeout=5000)
        await pg.click('#btn-play'); await msg_has(pg, 'Închid launcherul', 8000)
        try: proc.wait(timeout=12)
        except subprocess.TimeoutExpired: pass
        check(proc.poll() is not None, 'second press starts the game and the launcher closes')
        check(not errs, 'no console errors: %s' % errs[:3])
        await b.close()
asyncio.run(main())
if proc.poll() is None: proc.terminate()
print('FAILS:', fails)
sys.exit(1 if fails else 0)
