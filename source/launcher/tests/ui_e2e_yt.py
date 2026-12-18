"""End-to-end check of the intro clips that are played through YouTube's embedded player. YouTube itself is replaced by a fake IFrame API
(playwright intercepts https://www.youtube.com/iframe_api), so this checks OUR side: when the player is created, with which parameters, the keys,
the sound fallback, errors and time-outs (the next clip, then quietly on), nothing is requested without the permission, the layout, and the
clean-up row in Settings. Real YouTube behaviour (embedding permission, referrer, autoplay) can only be judged on a real PC.
   python3 tests/ui_e2e_yt.py   (needs playwright + chromium; E2E_OUT = where screenshots go)"""
import asyncio, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get('E2E_OUT', tempfile.mkdtemp(prefix='e2e_yt_')))
OUT.mkdir(parents=True, exist_ok=True)
procs = []

FAKE_API = r"""
window.__yt = { created: [], calls: [], mode: {}, dur: 30, tick: 100 };
class Player {
  constructor(el, o) {
    const Y = window.__yt; this.o = o; this.id = o.videoId; this.state = -1; this.t = 0; this.muted = false; this.dead = false;
    Y.created.push({ host: o.host, id: o.videoId, vars: o.playerVars }); Y.last = this;
    const host = typeof el === 'string' ? document.getElementById(el) : el;
    const f = document.createElement('iframe'); f.src = 'about:blank'; f.title = 'fake ' + o.videoId; f.style.cssText = 'width:100%;height:100%;border:0;background:#123';
    host.replaceWith(f); this.f = f;
    const m = Y.mode[this.id] || 'ok';
    if (m === 'never') return;
    setTimeout(() => { if (this.dead) return; if (m.startsWith('error:')) { o.events.onError({ data: +m.slice(6) }); return; } o.events.onReady({ target: this }); }, 40);
  }
  _go() {
    if (this.dead || this.state === 1) return;
    const Y = window.__yt, m = Y.mode[this.id] || 'ok';
    if (m === 'blocked' && !this.muted) return;                 // the browser wants a click before it plays with sound
    this.state = 3; this.o.events.onStateChange({ data: 3 });
    setTimeout(() => {
      if (this.dead) return; this.state = 1; this.o.events.onStateChange({ data: 1 });
      this.iv = setInterval(() => {
        if (this.dead || this.state !== 1) return;
        this.t += Y.tick / 1000;
        if (this.t >= Y.dur) { this.t = Y.dur; this.state = 0; clearInterval(this.iv); this.o.events.onStateChange({ data: 0 }); }
      }, Y.tick);
    }, 60);
  }
  playVideo() { window.__yt.calls.push('play:' + this.id); if (this.state === 2) { this.state = 1; this.o.events.onStateChange({ data: 1 }); } else this._go(); }
  pauseVideo() { window.__yt.calls.push('pause'); if (this.state === 1) { this.state = 2; this.o.events.onStateChange({ data: 2 }); } }
  stopVideo() { window.__yt.calls.push('stop'); }
  destroy() { window.__yt.calls.push('destroy:' + this.id); this.dead = true; clearInterval(this.iv); this.f.remove(); }
  mute() { window.__yt.calls.push('mute'); this.muted = true; }
  unMute() { window.__yt.calls.push('unMute'); this.muted = false; }
  isMuted() { return this.muted; }
  getCurrentTime() { return this.t; }
  getDuration() { return window.__yt.dur; }
  getPlayerState() { return this.state; }
  seekTo(s) { window.__yt.calls.push('seek:' + Math.round(s)); this.t = s; }
}
window.YT = { Player };
setTimeout(() => window.onYouTubeIframeAPIReady && window.onYouTubeIframeAPIReady(), 30);
"""


def start(tag, cfg, videos=None, keep_media=False, extra_files=None):
    tmp = Path(tempfile.mkdtemp(prefix='fsnyt_%s_' % tag))
    game = tmp / 'Fate／stay night'; game.mkdir(); (game / 'Fate.exe').write_bytes(b'MZ')
    appdata = tmp / 'appdata'; (appdata / 'FSN-RO-Patch').mkdir(parents=True)
    (appdata / 'FSN-RO-Patch' / 'config.json').write_text(json.dumps(dict({'game': str(game)}, **cfg)), encoding='utf-8')
    prog = tmp / 'Translation'; prog.mkdir()
    noassets = tmp / 'noassets'; noassets.mkdir()
    lc = tmp / 'launcher'; lc.mkdir()
    for n in ('installer.py', 'pack_intro.py', 'fsn_delta.py'): shutil.copy(ROOT / n, lc / n)
    for n in ('ui', 'assets', 'patch_files'): shutil.copytree(ROOT / n, lc / n)
    man = json.loads((lc / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
    if not keep_media: man['media'] = {}                 # no download list: the question about downloads is not what is tested here
    if videos is not None: man['youtube'] = {'videos': [{'id': v, 'title': 'Clip ' + v[-2:], 'by': 'ufotable'} for v in videos]}
    (lc / 'patch_files' / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
    for rel, data in (extra_files or {}).items():
        p = appdata / 'FSN-RO-Patch' / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
    env = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING='utf-8', FSN_PROGRAM_DIR=str(prog), FSN_TEST_NO_LAUNCH='1', FSN_NO_AUTORESTART='1', FSN_INTRO_ASSETS=str(noassets))
    env.pop('FSN_NO_YOUTUBE', None)
    p = subprocess.Popen([sys.executable, '-B', str(lc / 'installer.py'), '--browser', '--no-open'], cwd=str(lc), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    procs.append(p)
    url = None
    for _ in range(100):
        m = re.search(r'Launcher: (\S+)', p.stdout.readline())
        if m: url = m.group(1); break
    assert url, 'server did not start (%s)' % tag
    cf = appdata / 'FSN-RO-Patch' / 'config.json'
    return {'url': url, 'cfg': lambda: json.loads(cf.read_text(encoding='utf-8')), 'log': appdata / 'FSN-RO-Patch' / 'launcher.log', 'media': appdata / 'FSN-RO-Patch' / 'media'}


from playwright.async_api import async_playwright
fails = []
def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)
async def phase(pg): return await pg.evaluate("document.querySelector('#intro').dataset.phase")
async def shown(pg): return await pg.evaluate("!document.querySelector('#intro').hidden")
async def wait_phase(pg, ph, t=9000):
    try:
        await pg.wait_for_function("document.querySelector('#intro').dataset.phase === '%s' && !document.querySelector('#intro').hidden" % ph, timeout=t)
    except Exception:
        print('     (waiting for phase %r failed; now: phase=%r shown=%r)' % (ph, await phase(pg), await shown(pg)))
        await pg.screenshot(path=str(OUT / ('fail_%s.png' % ph)))
        raise
async def wait_gone(pg, t=9000): await pg.wait_for_function("document.querySelector('#intro').hidden", timeout=t)
async def yt(pg, expr): return await pg.evaluate("(() => { const Y = window.__yt; return %s })()" % expr)
def logtext(S):
    try: return S['log'].read_text(encoding='utf-8', errors='replace')
    except OSError: return ''

IDS = ['aaaaaaaaa01', 'bbbbbbbbb02', 'ccccccccc03']


async def newpage(b, reqs=None, offline_flag=False, api='fake'):
    ctx = await b.new_context(viewport={'width': 1120, 'height': 700}, device_scale_factor=1)
    pg = await ctx.new_page()
    errs = []
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append(str(e)))
    seen = [] if reqs is None else reqs
    async def route(r):
        u = r.request.url
        seen.append(u)
        if api == 'fake': await r.fulfill(status=200, content_type='application/javascript', body=FAKE_API)
        elif api == 'slow': await asyncio.sleep(30); await r.abort()
        else: await r.abort()
    await ctx.route('**://www.youtube.com/**', route)
    await ctx.route('**://*.youtube-nocookie.com/**', lambda r: r.abort())
    await ctx.route('**://*.ytimg.com/**', lambda r: r.abort())
    if offline_flag: await ctx.add_init_script("Object.defineProperty(navigator, 'onLine', { get: () => false })")
    pg.errs = errs
    return ctx, pg


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])

        # ---------------- A: a YouTube clip plays; the player's parameters; keys; skip
        S = start('A', {'media': 'on', 'notice_ok': '4'}, IDS)
        reqs = []
        ctx, pg = await newpage(b, reqs)
        await pg.goto(S['url'])
        await pg.wait_for_timeout(1200)
        check(not any('youtube' in u for u in reqs), 'A: nothing is requested from YouTube while the logo and the terms are up (%s)' % reqs[:2])
        await wait_phase(pg, 'video', 14000)
        await pg.wait_for_function("window.__yt && window.__yt.created.length > 0", timeout=8000)
        await pg.wait_for_function("document.querySelector('#intro').classList.contains('yt-ready')", timeout=8000)
        c = (await yt(pg, "Y.created[0]"))
        check(c['host'] == 'https://www.youtube-nocookie.com', 'A: the privacy-enhanced host is used (%s)' % c['host'])
        check(c['id'] in [i for i in IDS], 'A: the video id comes from the manifest (%s)' % c['id'])
        v = c['vars']
        check(v.get('autoplay') == 1 and v.get('controls') == 0 and v.get('disablekb') == 1 and v.get('rel') == 0 and v.get('fs') == 0 and v.get('playsinline') == 1 and v.get('origin', '').startswith('http://127.0.0.1'), 'A: player parameters (no controls, no keyboard) %s' % v)
        check(await pg.evaluate("document.querySelector('#intro').dataset.kind") == 'yt', 'A: the intro is in YouTube mode')
        check(not await pg.is_visible('#in-video'), 'A: the local <video> is not shown')
        cap = await pg.inner_text('#in-cap')
        check('Clip' in cap and 'ufotable' in cap and 'YouTube' in cap, 'A: the caption credits the clip and the channel (%r)' % cap)
        g = await pg.evaluate("(() => { const r = s => { const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom] }; return { yt: r('#in-yt'), skip: r('#in-skip'), cap: r('#in-cap'), snd: r('#in-sound') } })()")
        w, h = g['yt'][2] - g['yt'][0], g['yt'][3] - g['yt'][1]
        check(abs(w / h - 16 / 9) < 0.02 and g['yt'][0] >= 0 and g['yt'][2] <= 1120 and g['yt'][1] >= 0, 'A: the player is a 16:9 box inside the window %s' % [round(x) for x in g['yt']])
        overlap = lambda a, c2: not (a[2] <= c2[0] or c2[2] <= a[0] or a[3] <= c2[1] or c2[3] <= a[1])
        check(not overlap(g['yt'], g['skip']) and not overlap(g['yt'], g['cap']), 'A: nothing of ours covers the player (skip %s, caption %s)' % ([round(x) for x in g['skip']], [round(x) for x in g['cap']]))
        check(not overlap(g['skip'], g['cap']), 'A: caption and skip button do not touch')
        await pg.screenshot(path=str(OUT / 'y1_playing.png'))
        # the clip cannot be touched: no mouse, no hover, no keys for the player; only skip (and M for mute) answer
        ptr = await pg.evaluate("(() => [getComputedStyle(document.querySelector('#in-yt')).pointerEvents, getComputedStyle(document.querySelector('#in-yt iframe')).pointerEvents, document.querySelector('#in-yt iframe').tabIndex])()")
        check(ptr == ['none', 'none', -1], 'A: the player takes no mouse and no keyboard focus %s' % ptr)
        top = await pg.evaluate("(() => { const e = document.elementFromPoint(560, 320); return [e.tagName, !!e.closest('#in-yt')] })()")
        check(top[0] != 'IFRAME' and top[1] is False, 'A: the point over the middle of the video belongs to the page, not to the player %s' % top)
        n0 = len(await yt(pg, "Y.calls"))
        await pg.mouse.move(560, 320); await pg.mouse.move(600, 340); await pg.mouse.click(560, 320); await pg.mouse.dblclick(560, 320)
        await pg.wait_for_timeout(300)
        check(await yt(pg, "Y.last.state") == 1 and await shown(pg) and len(await yt(pg, "Y.calls")) == n0, 'A: hovering and clicking the video does nothing: no pause, no seek, the intro goes on')
        t0 = await yt(pg, "Y.last.t")
        for k in ('ArrowRight', 'ArrowLeft', 'Space'):
            await pg.keyboard.press(k)
        await pg.wait_for_timeout(300)
        t1 = await yt(pg, "Y.last.t")
        check(await yt(pg, "Y.last.state") == 1 and 0 <= t1 - t0 < 1.5, 'A: space and the arrows do not pause or seek the clip (%.1f -> %.1f)' % (t0, t1))
        await pg.keyboard.press('m'); await pg.wait_for_timeout(100)
        check(await yt(pg, "Y.last.muted") is True, 'A: M mutes')
        await pg.keyboard.press('m'); await pg.wait_for_timeout(100)
        check(await yt(pg, "Y.last.muted") is False, 'A: M unmutes')
        await pg.wait_for_timeout(700)
        pct = await pg.evaluate("parseFloat(document.querySelector('#in-bar i').style.width)")
        check(pct > 0, 'A: the progress bar moves (%s%%)' % pct)
        await pg.keyboard.press('Escape')
        await wait_gone(pg, 3000)
        check('destroy:' + c['id'] in await yt(pg, "Y.calls"), 'A: Esc ends the intro and destroys the player (sound stops at once)')
        check(await pg.evaluate("!document.querySelector('#stage').hasAttribute('inert')"), 'A: the launcher is usable again')
        check(await pg.evaluate("document.querySelector('#in-yt').children.length === 1 && !!document.querySelector('#in-ytp')"), 'A: an empty place for the next player is left behind')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Am găsit jocul')", timeout=15000)
        # the intro can be replayed with the corner button: a new player each time, never the same clip twice in a row
        first = c['id']; seq = [first]
        for _ in range(3):
            await pg.click('#btn-intro'); await wait_phase(pg, 'logo', 3000)
            await pg.keyboard.press('Enter'); await wait_phase(pg, 'notice', 3000)
            await pg.click('#in-ok'); await wait_phase(pg, 'video', 3000)
            await pg.wait_for_function("window.__yt.created.length > %d" % (len(seq)), timeout=8000)
            seq.append(await yt(pg, "Y.created[Y.created.length - 1].id"))
            await pg.keyboard.press('Escape'); await wait_gone(pg, 3000)
        check(all(a != b2 for a, b2 in zip(seq, seq[1:])), 'A: replays never repeat the clip just played %s' % seq)
        check(not [e for e in pg.errs if 'favicon' not in e and 'Failed to load resource' not in e], 'A: no script errors (%s)' % pg.errs[:3])
        await ctx.close()

        # ---------------- B: the clip ends by itself
        S = start('B', {'media': 'on', 'notice_ok': '4'}, IDS[:1])
        ctx, pg = await newpage(b)
        await pg.goto(S['url'])
        await wait_phase(pg, 'video', 14000)
        await pg.wait_for_function("window.__yt && window.__yt.created.length > 0", timeout=15000)
        await pg.evaluate("window.__yt.dur = 1.2")
        await wait_gone(pg, 8000)
        check(await pg.evaluate("window.__yt.last.state") == 0, 'B: the end of the clip ends the intro by itself')
        check('destroy:' + IDS[0] in await yt(pg, "Y.calls"), 'B: and the player is destroyed')
        await ctx.close()

        # ---------------- C: a clip that cannot be embedded -> the next one is tried
        S = start('C', {'media': 'on', 'notice_ok': '4'}, IDS)
        ctx, pg = await newpage(b)
        # the fake API is served by the route; its mode table is filled by a small preamble in front of it
        async def route_modes(r):
            await r.fulfill(status=200, content_type='application/javascript', body=FAKE_API + "\nwindow.__yt.mode = { 'aaaaaaaaa01': 'error:101', 'bbbbbbbbb02': 'error:153', 'ccccccccc03': 'ok' };")
        await ctx.unroute('**://www.youtube.com/**')
        await ctx.route('**://www.youtube.com/**', route_modes)
        await pg.goto(S['url'])
        await wait_phase(pg, 'video', 14000)
        await pg.wait_for_function("document.querySelector('#intro').classList.contains('yt-ready')", timeout=15000)
        ids = await yt(pg, "Y.created.map(c => c.id)")
        check(ids[-1] == 'ccccccccc03' and len(ids) == len(set(ids)) and len(ids) <= 3, 'C: failed clips are skipped, the playable one plays, no clip is tried twice (%s)' % ids)
        check(re.search(r'intro video yt:\w+: YouTube error (101|153)', logtext(S)) is not None or len(ids) == 1, 'C: the error code reaches launcher.log')
        await pg.keyboard.press('Escape'); await wait_gone(pg, 3000)
        await ctx.close()

        # ---------------- D: every clip fails -> the intro ends quietly and the launcher works
        S = start('D', {'media': 'on', 'notice_ok': '4'}, IDS)
        ctx, pg = await newpage(b)
        async def route_bad(r):
            await r.fulfill(status=200, content_type='application/javascript', body=FAKE_API + "\nwindow.__yt.mode = { 'aaaaaaaaa01': 'error:150', 'bbbbbbbbb02': 'error:150', 'ccccccccc03': 'error:100' };")
        await ctx.unroute('**://www.youtube.com/**'); await ctx.route('**://www.youtube.com/**', route_bad)
        await pg.goto(S['url'])
        await wait_gone(pg, 30000)
        check(len(await yt(pg, "Y.created")) == 3, 'D: three clips were tried, then the page moved on')
        check(await pg.evaluate("!document.querySelector('#stage').hasAttribute('inert')"), 'D: the launcher is usable (no stuck intro)')
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Am găsit jocul')", timeout=15000)
        await ctx.close()

        # ---------------- E: the YouTube script cannot be loaded / does not answer / the PC is offline
        S = start('E', {'media': 'on', 'notice_ok': '4'}, IDS)
        reqs = []
        ctx, pg = await newpage(b, reqs, api='abort')
        await pg.goto(S['url'])
        await wait_gone(pg, 30000)
        check(any('iframe_api' in u for u in reqs), 'E: the script was tried')
        check(await pg.evaluate("!window.YT") and await pg.evaluate("!document.querySelector('#stage').hasAttribute('inert')"), 'E: script blocked: the intro ends by itself and the launcher is usable')
        check('cannot be loaded' in logtext(S) or 'did not answer' in logtext(S), 'E: the reason is in launcher.log')
        await ctx.close()
        S = start('E2', {'media': 'on', 'notice_ok': '4'}, IDS)
        reqs = []
        ctx, pg = await newpage(b, reqs, offline_flag=True)
        await pg.goto(S['url'])
        await wait_gone(pg, 20000)
        check(not any('iframe_api' in u for u in reqs), 'E: offline: YouTube is not even asked')
        check('offline' in logtext(S), 'E: offline: logged')
        await ctx.close()

        # ---------------- F: a clip that never starts -> time-out, next clip
        S = start('F', {'media': 'on', 'notice_ok': '4'}, IDS[:2])
        ctx, pg = await newpage(b)
        async def route_never(r):
            await r.fulfill(status=200, content_type='application/javascript', body=FAKE_API + "\nwindow.__yt.mode = { 'aaaaaaaaa01': 'never', 'bbbbbbbbb02': 'ok' };")
        await ctx.unroute('**://www.youtube.com/**'); await ctx.route('**://www.youtube.com/**', route_never)
        await pg.goto(S['url'])
        await wait_phase(pg, 'video', 14000)
        await pg.wait_for_function("document.querySelector('#intro').classList.contains('yt-ready')", timeout=40000)
        ids = await yt(pg, "Y.created.map(c => c.id)")
        check(ids[-1] == 'bbbbbbbbb02', 'F: a clip that never starts is given up after the time-out and the other one plays (%s)' % ids)
        await pg.keyboard.press('Escape'); await wait_gone(pg, 3000)
        await ctx.close()

        # ---------------- G: the browser blocks sound -> starts muted after a few seconds, a click turns the sound on
        S = start('G', {'media': 'on', 'notice_ok': '4'}, IDS[:1])
        ctx, pg = await newpage(b)
        async def route_blocked(r):
            await r.fulfill(status=200, content_type='application/javascript', body=FAKE_API + "\nwindow.__yt.mode = { 'aaaaaaaaa01': 'blocked' };")
        await ctx.unroute('**://www.youtube.com/**'); await ctx.route('**://www.youtube.com/**', route_blocked)
        await pg.goto(S['url'])
        await wait_phase(pg, 'video', 14000)
        await pg.wait_for_function("document.querySelector('#intro').classList.contains('yt-ready')", timeout=15000)
        check(await yt(pg, "Y.last.muted") is True and await pg.is_visible('#in-sound'), 'G: sound blocked: it plays muted and says how to get the sound')
        sb = await pg.evaluate("(() => { const a = document.querySelector('#in-sound').getBoundingClientRect(), y = document.querySelector('#in-yt').getBoundingClientRect(), s = document.querySelector('#in-skip').getBoundingClientRect(); const o = (p, q) => !(p.right <= q.left || q.right <= p.left || p.bottom <= q.top || q.bottom <= p.top); return [o(a, y), o(a, s)] })()")
        check(sb == [False, False], 'G: the hint lies outside the player and clear of the skip button')
        await pg.screenshot(path=str(OUT / 'y2_sound_hint.png'))
        await pg.mouse.click(560, 320)                                                          # a click anywhere, over the video too (it passes through the player), turns the sound on
        await pg.wait_for_timeout(200)
        check(await yt(pg, "Y.last.muted") is False and not await pg.is_visible('#in-sound'), 'G: a click over the video turns the sound on (the click passes through the player)')
        await pg.click('#in-skip'); await wait_gone(pg, 3000)
        check('destroy:aaaaaaaaa01' in await yt(pg, "Y.calls"), 'G: the skip button ends it')
        await ctx.close()

        # ---------------- H: without the permission nothing is asked from YouTube, and no clip is offered
        for tag, cfgx in (('H1', {'media': 'off', 'notice_ok': '4'}), ('H2', {'notice_ok': '4'})):
            S = start(tag, cfgx, IDS)
            reqs = []
            ctx, pg = await newpage(b, reqs)
            await pg.goto(S['url'])
            await wait_gone(pg, 20000)
            check(not any('youtube' in u for u in reqs), '%s: no request to YouTube without the permission' % tag)
            check(await pg.evaluate("!window.__yt"), '%s: no player was created' % tag)
            await ctx.close()

        # ---------------- I: the question (real media list): says what is streamed and what is downloaded; allowing starts the clip at once
        S = start('I', {'notice_ok': '4'}, None, keep_media=True)
        reqs = []
        ctx, pg = await newpage(b, reqs)
        await pg.goto(S['url'])
        await wait_phase(pg, 'media', 20000)
        q = (await pg.inner_text('#in-media')).lower()
        check('youtube' in q and 'nu se descarcă nimic' in q and 'internet' in q, 'I: the question says the clips come from YouTube and are not downloaded')
        facts = (await pg.inner_text('#md-facts')).lower()
        check('clipuri' in facts and 'youtube' in facts and 'launcher_extras.xp3' in facts and 'intro.xp3' not in facts, 'I: the facts list the clips (YouTube) and only the small file to download')
        check(not any('youtube' in u for u in reqs), 'I: still nothing requested from YouTube before the answer')
        await pg.screenshot(path=str(OUT / 'y3_question.png'))
        await pg.click('#md-allow')
        await wait_phase(pg, 'video', 10000)
        await pg.wait_for_function("window.__yt && window.__yt.created.length > 0", timeout=15000)
        check(True, 'I: allowing starts a clip at once (no restart or download needed first)')
        await pg.keyboard.press('Escape'); await wait_gone(pg, 3000)
        await ctx.close()
        S = start('I2', {'notice_ok': '4'}, None, keep_media=True)
        reqs = []
        ctx, pg = await newpage(b, reqs)
        await pg.goto(S['url'])
        await wait_phase(pg, 'media', 20000)
        await pg.click('#md-deny')
        await wait_gone(pg, 5000)
        check(not any('youtube' in u for u in reqs) and S['cfg']().get('media') == 'off', 'I: refusing: no YouTube request and the choice is saved')
        await ctx.close()

        # ---------------- J: terms text names YouTube; settings: the old clip archives can be deleted
        S = start('J', {'media': 'on', 'notice_ok': '4', 'intro': False}, IDS, extra_files={'media/intro.xp3': b'a' * 1000, 'media/intro2.xp3': b'b' * 500, 'media/intro3.xp3': b'mine'})
        ctx, pg = await newpage(b)
        await pg.goto(S['url'])
        await pg.wait_for_function("document.querySelector('#msg').textContent.includes('Am găsit jocul')", timeout=20000)
        await pg.click('#btn-settings')
        await pg.wait_for_selector('#settings:not([hidden])', timeout=4000)
        await pg.wait_for_timeout(500)
        check(await pg.is_visible('#st-stale') and await pg.is_visible('#st-stale-rm'), 'J: Settings offers to delete the old clip archives')
        t = await pg.inner_text('#st-stale')
        check('intro.xp3' in t and 'intro2.xp3' in t and 'intro3' not in t and 'YouTube' in t, 'J: it names the two old archives only (%r)' % t[:140])
        await pg.screenshot(path=str(OUT / 'y4_settings.png'))
        await pg.click('#st-stale-rm')
        await pg.wait_for_timeout(700)
        left = sorted(x.name for x in S['media'].iterdir())
        check(left == ['intro3.xp3'], 'J: only the two old archives are deleted (%s)' % left)
        check(not await pg.is_visible('#st-stale') and not await pg.is_visible('#st-stale-rm'), 'J: the row disappears')
        check('YouTube' in await pg.inner_text('#settings'), 'J: Settings tell that the clips come from YouTube')
        await pg.click('#st-x')
        await ctx.close()
        S = start('J2', {'media': 'on', 'notice_ok': '3'}, IDS)                       # the old terms version: the new terms must be confirmed again
        ctx, pg = await newpage(b)
        await pg.goto(S['url'])
        await wait_phase(pg, 'notice', 8000)
        await pg.wait_for_timeout(5600)
        check(await phase(pg) == 'notice' and 'youtube' in (await pg.inner_text('#in-notice')).lower() and await pg.is_visible('#in-reject'), 'J: terms of an older version are asked again, and they name YouTube')
        check('YouTube' in await pg.inner_text('#in-notice') and 'IP' in await pg.inner_text('#in-notice'), 'J: the terms say that YouTube receives the IP address')
        fit = await pg.evaluate("(() => { const n = document.querySelector('#in-notice').getBoundingClientRect(), k = document.querySelector('#in-ok').getBoundingClientRect(), r = document.querySelector('#in-reject').getBoundingClientRect(); return [n.top, n.bottom, k.bottom, r.bottom] })()")
        check(fit[0] >= 0 and fit[1] <= 700 and fit[2] <= 700 and fit[3] <= 700, 'J: the terms card with its buttons fits the 700 px window %s' % [round(x) for x in fit])
        await pg.screenshot(path=str(OUT / 'y5_terms.png'))
        await ctx.close()
        await b.close()

asyncio.run(main())
for pr in procs:
    try: pr.terminate()
    except Exception: pass
print('FAILS:', fails)
sys.exit(1 if fails else 0)
