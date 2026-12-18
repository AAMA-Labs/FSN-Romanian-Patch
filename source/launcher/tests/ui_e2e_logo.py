"""End-to-end check that the logo animations wait for their pictures (the start-up logo and the logo of the main window) and that the heavy
start-up work waits for the logo. The pictures are slowed down on purpose, which is what a slow disk or a busy computer does.
   python3 tests/ui_e2e_logo.py   (needs playwright + chromium; E2E_OUT = where screenshots go)"""
import asyncio, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from PIL import Image, ImageDraw
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_logo_')))
OUT.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix='fsnlogo_'))

LC = tmp / 'launcher'
LC.mkdir()
for n in ('installer.py', 'pack_intro.py', 'fsn_delta.py'): shutil.copy(ROOT / n, LC / n)
for n in ('ui', 'assets', 'patch_files'): shutil.copytree(ROOT / n, LC / n)
man = json.loads((LC / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
man['media'] = {}                                  # nothing to download: no resume question in the way
(LC / 'patch_files' / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')

# the person's own studio logo: emblem, word mark and tag line with empty rows between them (so that it is cut into three layers)
im = Image.new('RGBA', (700, 520), (0, 0, 0, 0))
dr = ImageDraw.Draw(im)
dr.ellipse((200, 10, 500, 310), fill=(30, 200, 150, 255))
dr.rectangle((100, 340, 600, 420), fill=(240, 240, 240, 255))
dr.rectangle((220, 470, 480, 500), fill=(180, 180, 180, 255))

procs = []
def start(tag, cfg, extra=None):
    d = tmp / tag
    game = d / 'Fate／stay night'
    game.mkdir(parents=True); (game / 'Fate.exe').write_bytes(b'MZ')
    appdata = d / 'appdata'; (appdata / 'FSN-RO-Patch').mkdir(parents=True)
    c = dict(cfg); c['game'] = str(game)
    (appdata / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps(c), encoding='utf-8')
    prog = d / 'Translation'; prog.mkdir()
    im.save(prog / 'intro_logo.png')
    noassets = d / 'noassets'; noassets.mkdir()
    env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_NO_YOUTUBE='1', FSN_INTRO_ASSETS=str(noassets))
    env.update(extra or {})
    p = subprocess.Popen([sys.executable, '-B', str(LC / 'installer.py'), '--browser', '--no-open'], cwd=str(LC), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    procs.append(p)
    url = None
    for _ in range(100):
        m = re.search(r'Launcher: (\S+)', p.stdout.readline())
        if m: url = m.group(1); break
    assert url, 'server did not start (%s)' % tag
    return {'proc': p, 'url': url}

fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)

# runs in the page before anything else: notes when things happen, and every frame looks for an animation that runs while it should stand still
INIT = r"""
(() => {
  const T = window.__t = { loads: {}, reqs: [], inGo: null, notice: null, mainGo: [], badIn: 0, badMain: 0, frames: 0 };
  const now = () => performance.now();
  let mainWas = false;
  const watch = () => {
    const l = document.querySelector('#in-logo'), m = document.querySelector('#logo'), i = document.querySelector('#intro');
    if (l && T.inGo === null && l.classList.contains('go')) T.inGo = now();
    if (i && T.notice === null && i.dataset.phase === 'notice') T.notice = now();
    const mg = !!(m && m.classList.contains('go'));
    if (mg && !mainWas) T.mainGo.push(now());
    mainWas = mg;
  };
  new MutationObserver(watch).observe(document, { subtree: true, attributes: true, attributeFilter: ['class', 'data-phase'], childList: true });
  document.addEventListener('load', (e) => {
    const t = e.target;
    if (!t || t.tagName !== 'IMG') return;
    const key = t.id || (t.closest('#logo') ? 'logo:' + t.className : t.className || (t.getAttribute('src') || '').split('/').pop().split('?')[0]);
    if (!(key in T.loads)) T.loads[key] = now();
  }, true);
  (function frame() {
    T.frames++;
    const l = document.querySelector('#in-logo'), m = document.querySelector('#logo');
    document.getAnimations().forEach((a) => {
      const t = a.effect && a.effect.target;
      if (!t || !a.animationName || a.playState !== 'running') return;
      if (l && !l.classList.contains('go') && l.contains(t) && l.offsetParent !== null) T.badIn++;
      if (m && !m.classList.contains('go') && m.contains(t) && t.tagName === 'IMG') T.badMain++;
    });
    requestAnimationFrame(frame);
  })();
})();
"""

async def main():
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
        ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=1)

        async def slow(route):
            await asyncio.sleep(1.1 if 'k=logo' in route.request.url else 0.9)
            await route.continue_()
        await ctx.route(re.compile(r'.*/media\?k=logo.*'), slow)
        await ctx.route(re.compile(r'.*/assets/img/(magic|word)\.png.*'), slow)

        # ============ A: first start, terms accepted, the studio logo and the pictures arrive late
        A = start('A', {'notice_ok': '4', 'media': 'on'})
        pg = await ctx.new_page()
        errs = []
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.add_init_script(INIT)
        times = {}
        def on_req(r):
            u = r.url.split('#')[0]
            for k in ('/music', 'img/word.png', 'img/bg.jpg', 'img/magic.png', '/media?k=logo'):
                if k in u and k not in times: times[k] = asyncio.get_event_loop().time()
        pg.on('request', on_req)
        t_start = asyncio.get_event_loop().time()
        await pg.goto(A['url'])
        await pg.wait_for_function("window.__t && window.__t.inGo !== null", timeout=9000)
        await pg.wait_for_timeout(200)
        t = await pg.evaluate("window.__t")
        st = await pg.evaluate("(() => { const i = document.querySelector('#in-logo-img'), r = document.querySelector('#in-logo .lg-ring'); return {img: [i.complete, i.naturalWidth], ring: [r.complete, r.naturalWidth], layers: document.querySelector('#in-logo').dataset.layers, custom: document.querySelector('#in-logo').classList.contains('custom')}; })()")
        check(st['custom'] and st['img'][1] == 700 and st['ring'][1] > 0, 'A: the studio logo and the ring picture are loaded when the animation starts %s' % st)
        check(st['layers'] == '3', 'A: the logo was cut into its three layers before the animation started (%s)' % st['layers'])
        check(t['loads'].get('in-logo-img') is not None and t['inGo'] >= t['loads']['in-logo-img'], 'A: the animation did not start before the logo picture had loaded (loaded %.0f ms, start %.0f ms)' % (t['loads'].get('in-logo-img', -1), t['inGo']))
        ring_t = t['loads'].get('lg-ring')
        check(ring_t is not None and t['inGo'] >= ring_t, 'A: nor before the ring picture (loaded %.0f ms)' % (ring_t or -1))
        check(t['inGo'] > 1000, 'A: and the delay I put on the pictures really was in play (start at %.0f ms)' % t['inGo'])
        check(t['badIn'] == 0, 'A: no animation of the intro logo ran while the logo was still waiting (%d frames with a running one)' % t['badIn'])
        await pg.screenshot(path=str(OUT / 'l1_logo_start.png'))
        anims = await pg.evaluate("[...document.getAnimations()].filter(a => a.animationName && document.querySelector('#in-logo').contains(a.effect.target)).map(a => [a.animationName, a.playState, Math.round(a.currentTime || 0)])")
        check(anims and all(ct < 900 for n, s, ct in anims if n in ('lgEmblem', 'lgGlow', 'lgRing')), 'A: right after the start the entrance animations are at their beginning %s' % anims[:6])
        await pg.wait_for_function("window.__t.notice !== null", timeout=9000)
        t = await pg.evaluate("window.__t")
        check(t['notice'] - t['inGo'] >= 3700, 'A: the logo is shown for its full time after it started (%.0f ms), not from the page load' % (t['notice'] - t['inGo']))
        await pg.screenshot(path=str(OUT / 'l2_notice.png'))
        # the work that can wait did wait: the pictures of the window behind the logo and the music were asked for after the logo was over
        await pg.wait_for_timeout(1500)
        mus, wrd = times.get('/music'), times.get('img/word.png')
        check(wrd is not None and (wrd - t_start) * 1000 >= t['inGo'] + 3000, 'A: the pictures of the window behind the logo were asked for only after the logo (word.png at %.0f ms, logo start %.0f ms)' % (((wrd or 0) - t_start) * 1000, t['inGo']))
        check(mus is not None and (mus - t_start) * 1000 >= t['inGo'] + 3000, 'A: and so was the music (at %.0f ms)' % (((mus or 0) - t_start) * 1000))
        mag = times.get('img/magic.png')
        check(mag is not None and (mag - t_start) * 1000 < t['inGo'], 'A: but the ring of the logo itself was asked for at once (%.0f ms)' % (((mag or 0) - t_start) * 1000))
        # Enter on the notice, then the launcher: its logo must not have been drawn half-way
        await pg.keyboard.press('Enter')
        await pg.wait_for_function("document.querySelector('#intro').hidden", timeout=9000)
        await pg.wait_for_function("document.querySelector('#logo').classList.contains('go')", timeout=6000)
        t = await pg.evaluate("window.__t")
        check(t['badMain'] == 0, 'A: no picture of the main logo ran an animation while it was waiting (%d)' % t['badMain'])
        check(len(t['mainGo']) >= 1, 'A: the main logo started after the intro %s' % t['mainGo'])
        pics = await pg.evaluate("[...document.querySelectorAll('#logo img[data-art]')].map(i => [i.className, i.complete, i.naturalWidth])")
        check(all(c and w > 0 for _, c, w in pics), 'A: and all its pictures were loaded by then %s' % pics)
        await pg.wait_for_timeout(1900)
        await pg.screenshot(path=str(OUT / 'l3_main.png'))
        a2 = await pg.evaluate("[...document.getAnimations()].filter(a => a.animationName === 'rise' && a.effect.target.closest('#logo')).map(a => [a.effect.target.className, a.playState])")
        check(a2 and all(s == 'finished' for _, s in a2), 'A: the main logo finished its entrance %s' % a2)
        # ---- replay with the play button: the entrance runs again from its first frame
        n0 = len((await pg.evaluate("window.__t.mainGo")))
        await pg.click('#btn-intro')
        await pg.wait_for_function("!document.querySelector('#intro').hidden", timeout=3000)
        await pg.wait_for_function("document.querySelector('#intro').dataset.phase === 'logo'", timeout=3000)
        await pg.wait_for_function("document.querySelector('#in-logo').classList.contains('go')", timeout=6000)
        await pg.keyboard.press('Enter')
        await pg.wait_for_function("document.querySelector('#intro').dataset.phase === 'notice'", timeout=3000)
        await pg.wait_for_timeout(900)
        await pg.click('#in-ok')
        await pg.wait_for_function("document.querySelector('#intro').hidden", timeout=9000)
        await pg.wait_for_function("window.__t.mainGo.length > %d" % n0, timeout=6000)
        ct = await pg.evaluate("(() => { const a = document.querySelector('#logo .l-word').getAnimations().find(x => x.animationName === 'rise'); return a ? [a.playState, Math.round(a.currentTime || 0)] : null; })()")
        check(ct is not None and ct[1] < 900, 'A: after the play button the main logo plays its entrance again from the start %s' % ct)
        t = await pg.evaluate("window.__t")
        check(t['badMain'] == 0 and t['badIn'] == 0, 'A: and nothing ran while it was waiting (%d / %d)' % (t['badIn'], t['badMain']))
        check(not errs, 'A: no errors in the page %s' % errs[:3])
        await pg.close()
        A['proc'].terminate()

        # ============ B: no intro at the start: the logo of the main window waits for its pictures (word.png comes 0.9 s late)
        B = start('B', {'notice_ok': '4', 'media': 'on', 'intro': False})
        pgb = await ctx.new_page()
        await pgb.add_init_script(INIT)
        await pgb.goto(B['url'])
        await pgb.wait_for_timeout(500)
        early = await pgb.evaluate("({go: document.querySelector('#logo').classList.contains('go'), vis: getComputedStyle(document.querySelector('#logo .l-word')).visibility, intro: document.querySelector('#intro').hidden})")
        check(early['intro'] and not early['go'] and early['vis'] == 'hidden', 'B: while a picture is still on its way the logo is not drawn at all %s' % early)
        await pgb.wait_for_function("document.querySelector('#logo').classList.contains('go')", timeout=6000)
        t = await pgb.evaluate("window.__t")
        wl = t['loads'].get('logo:l-word')
        check(wl is not None and t['mainGo'][0] >= wl, 'B: and then it starts, after the last picture (loaded %.0f ms, start %.0f ms)' % (wl or -1, t['mainGo'][0]))
        check(t['badMain'] == 0, 'B: no picture ran an animation before that (%d)' % t['badMain'])
        await pgb.wait_for_timeout(2200)
        await pgb.screenshot(path=str(OUT / 'l4_no_intro.png'))
        await pgb.close()
        B['proc'].terminate()
        await b.close()
    for pr in procs:
        if pr.poll() is None: pr.terminate()

asyncio.run(main())
print('FAILS:', fails)
sys.exit(1 if fails else 0)
