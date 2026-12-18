#!/usr/bin/env python3
"""installer.py - backend of the Fate/stay night Romanian patch launcher.

What it does (the user interface in ui/ only calls these functions):
  * finds the game folder and checks it (Fate.exe must be there; data.xp3 is compared with the one the patch was built for)
  * installs / removes the patch archives (patch.xp3 = prologue text, patch2.xp3 = interface, patch3.xp3 = the Fate route);
    the window lists OPTIONS (bundles of one or more of these files, see manifest.json) and the grayed-out routes still to come
  * before it replaces a file that is NOT ours it saves that file in <game>\\_fsn_ro_backup and puts it back on uninstall
  * never deletes or changes any other file of the game
  * plays the title theme from the player's OWN bgm.xp3 (nothing from the game is bundled in the program)
  * the promotional clips (PV / CV, intro.xp3 + intro2.xp3) are NOT part of the program: the person is asked once, and only if they allow
    it are the archives downloaded (size and free disk space are shown first) and played; they can be removed again in the settings

The window: pywebview (HTML/CSS/JS front end, this file as back end). If pywebview is not available the same page opens in
Edge/Chrome "app" mode, served from a small local server (127.0.0.1 only, protected by a random token).

    python installer.py                 start the launcher
    python installer.py --browser       force the local-server mode
    python installer.py --check         write a report about THIS computer (WebView2, game folder, files, drive ...) and open it
    python installer.py --cli status|install|uninstall [game_folder] [prolog] [ui] [saber]     (for tests)
"""
import base64
import collections
import hashlib
import http.client
import json
import os
import platform
import posixpath
import random
import re
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from pathlib import Path

try:
    import fsn_delta                      # builds the patch archives from the difference files + the player's own game
except ImportError:                       # (a build without it can still install ready-made patch*.xp3 files)
    fsn_delta = None

APP_NAME = 'FSN Romanian Patch'
APP_DIR = 'FSN-RO-Patch'
BACKUP_DIR = '_fsn_ro_backup'
HERE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
IS_WIN = os.name == 'nt'


# ---------------------------------------------------------------- small helpers
def patch_dir():
    return HERE / 'patch_files'


def ui_dir():
    return HERE / 'ui'


def config_dir():
    base = os.environ.get('APPDATA') or os.path.join(str(Path.home()), '.config')
    return Path(base) / APP_DIR


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def md5(path):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def human(n):
    if n < 1024 * 1024:
        return '%d KB' % max(1, round(n / 1024))
    return ('%.1f MB' % (n / 1048576.0)).replace('.', ',')


def human_size(n):
    """'1,66 GB', '213,1 MB' (1024-based, like Windows shows it)."""
    n = max(0, int(n))
    if n >= 1 << 30:
        return ('%.2f GB' % (n / float(1 << 30))).replace('.', ',')
    return human(n)


class MediaCancelled(Exception):
    pass


class MediaFatal(Exception):
    """A download problem that trying again will not fix."""


def check_media_url(url):
    """Downloads only over https (the loopback address is allowed for the tests)."""
    u = urllib.parse.urlsplit(str(url))
    host = (u.hostname or '').lower()
    if host and (u.scheme == 'https' or (u.scheme == 'http' and host in LOOPBACK)):
        return
    raise MediaFatal('adresă de descărcare nepermisă (se acceptă doar https)')


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_media_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github_repo(base_url):
    """('owner', 'repo') from a GitHub release address like https://github.com/owner/repo/releases/download/tag/, else None."""
    m = re.match(r'^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/releases/', str(base_url or ''))
    return (m.group(1), m.group(2)) if m else None


def check_update_url(url, repo, api=False):
    """The only addresses the update check may use: the GitHub API (for the release list) and the files of that repository's releases.
    (The loopback address is allowed when the tests set FSN_TEST_UPDATE_API.)"""
    u = urllib.parse.urlsplit(str(url))
    host = (u.hostname or '').lower()
    if os.environ.get('FSN_TEST_UPDATE_API') and host in LOOPBACK and u.scheme in ('http', 'https'):
        return
    if u.scheme == 'https' and api and host == 'api.github.com':
        return
    if u.scheme == 'https' and not api and host == 'github.com' and repo and u.path.startswith('/%s/%s/releases/download/' % repo):
        return
    raise MediaFatal('adresă de actualizare nepermisă')


class CertRejected(Exception):
    """No list of trusted certificates that this program knows accepts the server's certificate."""


def cert_problem(err):
    """True when a download error is about the server's certificate (not about the connection)."""
    reason = getattr(err, 'reason', err)
    return isinstance(reason, ssl.SSLCertVerificationError) or isinstance(err, ssl.SSLCertVerificationError)


def tls_contexts():
    """The lists of trusted certificates to try, in this order: (1) the computer's own (on Windows its certificate store), then
    (2) the list that comes with the program (certifi). A freshly installed Windows often lacks some of the root certificates that
    GitHub uses (it fetches them later, but only for programs that ask Windows to do it), and then Python alone says
    "unable to get local issuer certificate". The second list covers that case; the first one still covers computers whose antivirus
    or firewall re-signs https traffic with its own certificate."""
    out = []
    try:
        out.append(ssl.create_default_context())
    except Exception:
        pass
    try:
        import certifi
        out.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    return out


def program_dir():
    """Folder of the program: the .exe when frozen, else this file. (FSN_PROGRAM_DIR is for tests.)"""
    env = os.environ.get('FSN_PROGRAM_DIR')
    if env:
        return Path(env)
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent


def log_line(msg):
    """One line in %APPDATA%\\FSN-RO-Patch\\launcher.log (start-up problems, so --check can show them). Never raises."""
    try:
        d = config_dir()
        d.mkdir(parents=True, exist_ok=True)
        f = d / 'launcher.log'
        if f.is_file() and f.stat().st_size > 100000:
            f.write_text('', encoding='utf-8')
        with open(f, 'a', encoding='utf-8') as fh:
            fh.write('%s  %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


# ---- what this computer offers (Windows only; everything returns None / [] elsewhere)
WEBVIEW2_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'


def webview2_version():
    """Version string of the WebView2 runtime (the thing that draws the window), or None if it is not installed."""
    if not IS_WIN:
        return None
    try:
        import winreg
    except ImportError:
        return None
    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\%s' % WEBVIEW2_GUID),
                      (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\%s' % WEBVIEW2_GUID),
                      (winreg.HKEY_CURRENT_USER, r'Software\Microsoft\EdgeUpdate\Clients\%s' % WEBVIEW2_GUID)):
        try:
            with winreg.OpenKey(hive, sub) as k:
                v = str(winreg.QueryValueEx(k, 'pv')[0])
                if v and v != '0.0.0.0':
                    return v
        except OSError:
            continue
    return None


def dotnet_release():
    """('4.8', 528372) of the installed .NET Framework 4.x, or None."""
    if not IS_WIN:
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full') as k:
            rel = int(winreg.QueryValueEx(k, 'Release')[0])
    except (OSError, ImportError, ValueError):
        return None
    name = '4.0'
    for lim, nm in ((533320, '4.8.1'), (528040, '4.8'), (461808, '4.7.2'), (461308, '4.7.1'), (460798, '4.7'), (394802, '4.6.2'), (394254, '4.6.1'), (393295, '4.6'), (379893, '4.5.2')):
        if rel >= lim:
            name = nm
            break
    return name, rel


def browser_exe():
    """(name, path) of Edge or Chrome, or None. Every Windows 10/11 has Edge."""
    if not IS_WIN:
        return None
    roots = [os.environ.get(v) for v in ('ProgramFiles(x86)', 'ProgramFiles', 'LocalAppData')] + [r'C:\Program Files (x86)', r'C:\Program Files']
    for rel, name in ((r'Microsoft\Edge\Application\msedge.exe', 'Edge'), (r'Google\Chrome\Application\chrome.exe', 'Chrome')):
        for root in roots:
            if root and os.path.isfile(os.path.join(root, rel)):
                return name, os.path.join(root, rel)
    return None


def window_mode():
    """Which kind of window this computer gets: 'webview' (own window), 'edge-app' / 'chrome-app' (browser app window), 'browser'."""
    if '--browser' in sys.argv:
        b = browser_exe()
        return (b[0].lower() + '-app') if b else 'browser'
    if IS_WIN and not webview2_version():
        b = browser_exe()
        return (b[0].lower() + '-app') if b else 'browser'
    return 'webview'


def screen_work_area():
    """{'w','h','dpi','scale'}: work area (screen without the taskbar) in LOGICAL pixels, or None. The same unit the window size uses."""
    if not IS_WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        if not user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return None
        dpi = 96
        try:
            dpi = int(user32.GetDpiForSystem()) or 96
        except Exception:
            try:
                dc = user32.GetDC(0)
                dpi = int(ctypes.windll.gdi32.GetDeviceCaps(dc, 88)) or 96
                user32.ReleaseDC(0, dc)
            except Exception:
                pass
        scale = dpi / 96.0
        return {'w': int((rect.right - rect.left) / scale), 'h': int((rect.bottom - rect.top) / scale), 'dpi': dpi, 'scale': scale,
                'screen': (int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))}
    except Exception:
        return None


NOTICE_VERSION = '4'   # raise it when the text of the terms (the fan-project notice) changes: everybody has to accept it again
EXTRAS_NAME = 'launcher_extras.xp3'   # the launcher's own artwork and music (Type-Moon / Kajiura material): a download like the clips, never inside the program
MEDIA_MARGIN = 64 * 1048576      # free space that has to be left over after the download of the promotional clips
LOOPBACK = ('127.0.0.1', 'localhost', '::1')
LANGS = [{'code': 'ro', 'name': 'Română', 'ready': True}, {'code': 'en', 'name': 'English', 'ready': False}, {'code': 'ja', 'name': 'Japoneză', 'ready': False}]
# Links the launcher can open in the browser. The page only ever sends a KEY from this table; the addresses never come from the page.
# group 'social' = TYPE-MOON and the Fate/stay night anime accounts, group 'anime' = the series and films (English official page when there is one).
LINKS = {
    'tm_site': ('social', 'Site-ul oficial TYPE-MOON', 'site oficial (JP)', 'https://typemoon.com/'),
    'tm_x': ('social', 'TYPE-MOON pe X (Twitter)', 'cont oficial', 'https://x.com/tmitterofficial'),
    'tm_yt': ('social', 'TYPE-MOON pe YouTube', 'canal oficial (GAMES)', 'https://www.youtube.com/@TYPE-MOON_GAMES'),
    'fsn_x': ('social', 'Anime Fate pe X (Twitter)', 'contul seriei anime', 'https://x.com/Fate_SN_Anime'),
    'anime06': ('anime', 'Fate/stay night (2006)', 'seria TV · site oficial (JP)', 'https://www.nbcuni.co.jp/rondorobe/anime/staynight/top.html'),
    'ubw': ('anime', 'Unlimited Blade Works', 'seria TV · site oficial (EN)', 'https://www.fatestaynightusa.com/ubw/'),
    'hf': ('anime', "Heaven's Feel", 'filmele · site oficial (EN)', 'https://www.fatestaynightusa.com/'),
}
VIDEO_EXTS = ('.mp4', '.webm', '.mkv', '.m4v', '.ogv', '.mov')
MAX_INTRO_VIDEOS = 200
MAX_YT_VIDEOS = 100
YT_ID_RE = re.compile(r'[A-Za-z0-9_-]{11}')                       # a YouTube video id (it ends up in the player's address, so nothing else is accepted)
STALE_CLIP_RE = re.compile(r'intro2?\.xp3(\.part)?', re.I)    # the two clip archives that v0.8.x downloaded: no longer offered (the clips come from YouTube now)
IntroClip = collections.namedtuple('IntroClip', 'path offset size name')   # a video: where it lies in which file
LOGO_EXTS = ('.png', '.webp', '.svg', '.jpg', '.jpeg')
DESIGN = (1120, 700)    # the size of the page's stage (ui/style.css #app, ui/app.js DW/DH); the window has the same shape


def fit_window(avail_w, avail_h, design=DESIGN, margin=24, smallest=0.55):
    """Window size (w, h) in logical pixels: the design size, or smaller (same shape) if the screen is small. The page scales itself."""
    dw, dh = design
    if not avail_w or not avail_h:
        return dw, dh
    s = min(1.0, (avail_w - margin) / dw, (avail_h - margin) / dh)
    s = max(smallest, s)
    return int(round(dw * s)), int(round(dh * s))


def drive_info(path):
    """{'drive': 'E:', 'type': 'removable', 'fs': 'exFAT', 'free': bytes} for the drive of path (best effort)."""
    out = {'drive': '', 'type': '', 'fs': '', 'free': None}
    try:
        anchor = Path(path).resolve().anchor
        out['drive'] = anchor.rstrip('\\/')
        if IS_WIN:
            import ctypes
            k32 = ctypes.windll.kernel32
            out['type'] = {2: 'removable (USB stick / card)', 3: 'fixed disk', 4: 'network drive', 5: 'CD/DVD', 6: 'RAM disk'}.get(k32.GetDriveTypeW(anchor), 'unknown')
            fs = ctypes.create_unicode_buffer(64)
            if k32.GetVolumeInformationW(anchor, None, 0, None, None, None, fs, 64):
                out['fs'] = fs.value
            free = ctypes.c_ulonglong(0)
            if k32.GetDiskFreeSpaceExW(anchor, ctypes.byref(free), None, None):
                out['free'] = free.value
        else:
            q = Path(path).resolve()
            while not q.exists() and q != q.parent:       # a folder that is not there yet: ask its nearest existing parent
                q = q.parent
            out['free'] = shutil.disk_usage(str(q)).free
    except Exception:
        pass
    return out


def drive_roots():
    """Other drives with a letter (not A:, B:, not network/CD), for the last-resort search of the game."""
    if not IS_WIN:
        return []
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        roots = []
        for i in range(2, 26):
            if mask >> i & 1:
                r = '%s:\\' % chr(65 + i)
                if k32.GetDriveTypeW(r) in (2, 3):
                    roots.append(Path(r))
        return roots
    except Exception:
        return []


# ---------------------------------------------------------------- the system locale ("Language for non-Unicode programs")
# The game is a Japanese program: it only draws its text correctly when Windows' system locale is Japanese (code page 932). Changing
# that locale is a Windows setting for the whole computer: it needs administrator rights (Windows asks once) and a restart.
JA_NAME, JA_LCID, JA_ACP = 'ja-JP', 0x0411, 932
UAC_CANCELLED = 1223


def is_japanese(lcid, acp):
    return (int(lcid) & 0x3FF) == (JA_LCID & 0x3FF) and int(acp) == JA_ACP


class WindowsLocale:
    """Reads and sets the system locale. Everything that touches Windows is in here, so the tests can swap it for a fake."""

    @staticmethod
    def _name(lcid):
        import ctypes
        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.LCIDToLocaleName(int(lcid), buf, 85, 0) > 0:
            return buf.value
        return '0x%04X' % int(lcid)

    def read(self):
        """{live_lcid, live_acp, live_name, cfg_lcid, cfg_acp, cfg_name} or None. 'live' = what the running Windows uses, 'cfg' = what is
        stored for the next start; they differ between a change and the restart."""
        if not IS_WIN:
            return None
        try:
            import ctypes
            import winreg
            k32 = ctypes.windll.kernel32
            out = {'live_lcid': int(k32.GetSystemDefaultLCID()), 'live_acp': int(k32.GetACP())}
            out['live_name'] = self._name(out['live_lcid'])
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Nls\Language') as k:
                out['cfg_lcid'] = int(str(winreg.QueryValueEx(k, 'Default')[0]), 16)
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Nls\CodePage') as k:
                out['cfg_acp'] = int(str(winreg.QueryValueEx(k, 'ACP')[0]))
            out['cfg_name'] = self._name(out['cfg_lcid'])
            return out
        except (OSError, ValueError, AttributeError, ImportError):
            return None

    def set(self, name):
        """Sets the system locale (administrator needed: Windows shows its own permission box). Returns {'rc': 0 ok | 1223 refused | other}."""
        if not IS_WIN:
            return {'rc': -1, 'out': 'not Windows'}
        import base64 as b64
        def enc(text):
            return b64.b64encode(text.encode('utf-16-le')).decode('ascii')
        inner = "try { Set-WinSystemLocale -SystemLocale %s -ErrorAction Stop; exit 0 } catch { exit 2 }" % name
        outer = ("$ErrorActionPreference = 'Stop'\n"
                 "try {\n"
                 "  $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
                 "-ArgumentList '-NoProfile','-NonInteractive','-EncodedCommand','%s'\n"
                 "  exit $p.ExitCode\n"
                 "} catch { exit %d }" % (enc(inner), UAC_CANCELLED))
        try:
            r = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', enc(outer)],
                               capture_output=True, text=True, timeout=240, creationflags=0x08000000)
            return {'rc': r.returncode, 'out': (r.stdout + r.stderr).strip()[:300]}
        except (OSError, subprocess.SubprocessError) as e:
            return {'rc': -2, 'out': str(e)}


# ---------------------------------------------------------------- is a program running? (Windows Toolhelp, no tasklist.exe)
def process_running(image_name):
    """True if a process with this image name (e.g. Fate.exe) is running. Raises on anything unexpected so the caller can fall back."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                    ('szExeFile', ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)          # a private copy: nobody else's argtypes get changed
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for fn in (k32.Process32FirstW, k32.Process32NextW):
        fn.restype = wintypes.BOOL
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)                  # TH32CS_SNAPPROCESS
    if snap in (None, 0, wintypes.HANDLE(-1).value):
        raise OSError('Toolhelp snapshot failed')
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        want = image_name.lower()
        more = k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == want:
                return True
            more = k32.Process32NextW(snap, ctypes.byref(entry))
        return False
    finally:
        k32.CloseHandle(snap)


# ---------------------------------------------------------------- minimal XP3 reader (names + one extractor)
XP3_MAGIC = b'XP3\r\n \n\x1a\x8b\x67\x01'
XP3_PROTECTED = 0x80000000


def xp3_entries(path):
    """[{name, flags, segs}] of an XP3 archive; [] if the file is not a plain XP3."""
    try:
        with open(path, 'rb') as f:
            if f.read(11) != XP3_MAGIC:
                return []
            f.seek(struct.unpack('<Q', f.read(8))[0])
            flag = f.read(1)[0]
            if flag == 0x80:
                return []
            if flag & 7 == 1:
                csize, osize = struct.unpack('<QQ', f.read(16))
                data = zlib.decompress(f.read(csize))
            else:
                data = f.read(struct.unpack('<Q', f.read(8))[0])
    except (OSError, struct.error, zlib.error, IndexError):   # IndexError: the file ends before the index (cut short)
        return []
    p, out = 0, []
    while p < len(data):
        tag, size = data[p:p + 4], struct.unpack('<Q', data[p + 4:p + 12])[0]
        body, p = data[p + 12:p + 12 + size], p + 12 + size
        if tag != b'File':
            continue
        e, q = {'segs': [], 'name': '', 'flags': 0, 'adler': None}, 0
        while q < len(body):
            t, s = body[q:q + 4], struct.unpack('<Q', body[q + 4:q + 12])[0]
            b, q = body[q + 12:q + 12 + s], q + 12 + s
            if t == b'info':
                e['flags'], _, _, n = struct.unpack('<IQQH', b[:22])
                e['name'] = b[22:22 + n * 2].decode('utf-16le', 'replace')
            elif t == b'segm':
                for i in range(0, len(b), 28):
                    e['segs'].append(struct.unpack('<IQQQ', b[i:i + 28]))
            elif t == b'adlr' and len(b) >= 4:
                e['adler'] = struct.unpack('<I', b[:4])[0]   # Adler-32 of the stored (still scrambled) bytes
        out.append(e)
    return out


def xp3_names(path):
    return {e['name'] for e in xp3_entries(path)}


def xp3_verify(path):
    """(True, '') when every file inside the archive unpacks and matches the checksum stored next to it; otherwise (False, what is wrong).
    Catches a patch file that was damaged by a download, a cloud-drive sync or a copy to a USB stick."""
    ents = xp3_entries(path)
    if not ents:
        return False, 'nu este o arhivă XP3 întreagă'
    try:
        with open(path, 'rb') as f:
            for e in ents:
                raw = b''
                for flag, off, _, packed in e['segs']:
                    f.seek(off)
                    chunk = f.read(packed)
                    if len(chunk) != packed:
                        return False, '%s este tăiat (fișier incomplet)' % e['name']
                    raw += zlib.decompress(chunk) if flag & 7 == 1 else chunk
                if e.get('adler') is not None and (zlib.adler32(raw) & 0xFFFFFFFF) != e['adler']:
                    return False, 'suma de control nu se potrivește la %s' % e['name']
    except (OSError, zlib.error) as ex:
        return False, 'date deteriorate (%s)' % ex
    return True, ''


def xp3_read(path, name):
    """Bytes of one entry, unscrambled the way this game's archives are (every byte ^0x36 + two bit fixes), or None."""
    with open(path, 'rb') as f:
        for e in xp3_entries(path):
            if e['name'] != name:
                continue
            raw = b''
            for flag, off, _, packed in e['segs']:
                f.seek(off)
                chunk = f.read(packed)
                raw += zlib.decompress(chunk) if flag & 7 == 1 else chunk
            if not e['flags'] & XP3_PROTECTED:
                return raw
            out = bytearray(b ^ 0x36 for b in raw)
            if len(out) > 0x13:
                out[0x13] ^= 1
            if len(out) > 0x2EA29:
                out[0x2EA29] ^= 3
            return bytes(out)
    return None


# videos that can be played straight out of an archive (intro.xp3, made by pack_intro.py): stored, not scrambled, in one piece
_XP3_CLIPS = {}


def xp3_clips(path):
    """[(name, offset, size)]: the videos of an XP3 archive whose bytes lie in the file as they are, so the launcher can serve them in place."""
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _XP3_CLIPS:
        return _XP3_CLIPS[key]
    out = []
    for e in xp3_entries(path):
        nm, segs = e['name'], e['segs']
        if (os.path.splitext(nm.lower())[1] not in VIDEO_EXTS or '/' in nm or '\\' in nm or nm.startswith('.')
                or e['flags'] & XP3_PROTECTED or len(segs) != 1):
            continue
        flag, off, size, packed = segs[0]
        if flag & 7 or size != packed or size <= 0 or off + size > st.st_size:       # compressed, empty or cut short
            continue
        out.append((nm, off, size))
    out.sort(key=lambda t: t[0].lower())
    for k in [k for k in _XP3_CLIPS if k[0] == key[0]]:
        del _XP3_CLIPS[k]
    _XP3_CLIPS[key] = out
    return out


def _intro_stem(stem):
    """'intro', 'intro2', 'intro_x', 'intro 3' - but not 'introduction'."""
    return stem == 'intro' or (stem.startswith('intro') and not stem[5].isalpha())


# ---------------------------------------------------------------- the core
class Events:
    """Messages for the window. The page asks for everything after the last number it has seen (works with pywebview and with the
    local-server mode alike)."""

    def __init__(self):
        self.items, self.lock = [], threading.Lock()

    def emit(self, kind, **data):
        with self.lock:
            e = {'i': len(self.items) + 1, 'kind': kind, 't': time.strftime('%H:%M:%S')}
            e.update(data)
            self.items.append(e)
        return e

    def since(self, i):
        with self.lock:
            return [e for e in self.items if e['i'] > i]


class Core:
    def __init__(self, patch=None, config=None):
        self.patch = Path(patch) if patch else patch_dir()
        self.config_path = Path(config) if config else config_dir() / 'config.json'
        self.events = Events()
        self.busy = False
        self.locale_backend = WindowsLocale()
        self.manifest = self._load_manifest()
        self.media_busy = False
        self._media_cancel = threading.Event()
        self.tls_contexts = None        # filled at the first download (tls_contexts()); the tests put their own in
        self._tls_pref = 0              # the list that worked last time goes first
        self.media_retry_wait = 2.0     # seconds between two attempts of one download (the tests set it to 0)
        self.opened_links = []          # what open_link opened (kept for the tests; FSN_TEST_NO_LAUNCH only records)
        self._dcache = {}               # difference files: header by (path, size, mtime); installed archives: verdict by (path, size, mtime)
        self._update = {'state': 'idle'}  # what the last look at GitHub found (update_check); keys starting with _ never go to the page
        self.update_busy = False
        self.update_wait = 3.0          # seconds the new program must stay up before the old one is let go (the tests make it short)
        self.restart_busy = False
        self.restart_wait = 2.0         # the same, for the restart after the extras were downloaded
        self._gate = threading.Lock()   # "is something running?" and "now it runs" are one step (two quick clicks must not start two installs)
        self._cfg_lock = threading.RLock()  # read-change-write of config.json is one step (the page's requests, the downloads and the updater all save settings)
        self.exe_magic = b'MZ'          # a Windows program starts with these two letters (the tests change it)
        self.launched = []              # the new programs that were started (kept for the tests)

    # ---- data shipped with the program
    def _load_manifest(self):
        m = {'title': 'Fate/stay night – patch în română', 'version': '0.0', 'game_exe': 'Fate.exe', 'check': {}, 'components': [], 'options': [],
             'music': {'archive': 'bgm.xp3', 'storage': 'bgm45.ogg'}}
        try:
            m.update(json.loads((self.patch / 'manifest.json').read_text(encoding='utf-8')))
        except (OSError, ValueError):
            pass
        if not m['components']:
            m['components'] = [{'id': 'prolog', 'file': 'patch.xp3', 'title': 'Prologul tradus', 'desc': ''},
                               {'id': 'ui', 'file': 'patch2.xp3', 'title': 'Interfața în română', 'desc': ''},
                               {'id': 'saber', 'file': 'patch3.xp3', 'title': 'Traseul Fate', 'desc': '', 'requires': ['prolog', 'ui']}]
        if not m['options']:        # no grouping in the manifest: every file is an option of its own
            m['options'] = [{'id': c['id'], 'title': c['title'], 'desc': c.get('desc', ''), 'parts': [c['id']], 'requires': list(c.get('requires') or [])}
                            for c in m['components']]
        return m

    def changelog(self):
        try:
            return json.loads((self.patch / 'changelog.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []

    # ---- where a component comes from: a ready-made archive (patch_files/<file>.xp3, the author's own build) or a difference file
    # (patch_files/<file>.fsd, the public build): the archive is then made on this computer from the difference and the player's own game.
    def _src(self, c):
        """('xp3', path) | ('delta', path) | None"""
        f = self.patch / c['file']
        if f.is_file():
            return 'xp3', f
        if c.get('delta') and fsn_delta is not None and (self.patch / c['delta']).is_file():
            return 'delta', self.patch / c['delta']
        return None

    def _delta_header(self, path):
        """The checked header of a difference file (cached). Raises fsn_delta.DeltaError."""
        st = Path(path).stat()
        key = ('h', str(path), st.st_size, st.st_mtime_ns)
        if key not in self._dcache:
            self._dcache[key] = fsn_delta.read_header(Path(path).read_bytes())
        return self._dcache[key]

    def _delta_current(self, dst, c, path):
        """True when the installed archive holds exactly the files this difference file produces."""
        try:
            head = self._delta_header(path)
            st = Path(dst).stat()
        except (OSError, fsn_delta.DeltaError):
            return False
        key = ('c', str(dst), st.st_size, st.st_mtime_ns, head['blob'])
        if key not in self._dcache:
            self._dcache[key] = fsn_delta.archive_matches(dst, fsn_delta.expected_entries(head))
        return self._dcache[key]

    def _names_of(self, c):
        src = self._src(c)
        if src is None:
            return set()
        if src[0] == 'xp3':
            return xp3_names(src[1])
        try:
            return {e['n'] for e in self._delta_header(src[1])['entries']}
        except (OSError, fsn_delta.DeltaError):
            return set()

    def components(self):
        out = []
        for c in self.manifest['components']:
            src = self._src(c)
            d = dict(c)
            d['available'] = src is not None
            d['size'] = 0
            if src is not None:
                try:
                    d['size'] = src[1].stat().st_size if src[0] == 'xp3' else int(self._delta_header(src[1]).get('size') or 0)
                except (OSError, ValueError, fsn_delta.DeltaError):
                    d['size'] = 0
            d['size_text'] = human(d['size']) if src is not None else '—'
            d['built'] = bool(src and src[0] == 'delta')      # made on this computer from the player's own game files
            out.append(d)
        return out

    def _component(self, cid):
        for c in self.manifest['components']:
            if c['id'] == cid:
                return c
        raise KeyError(cid)

    # ---- options: what the window lists. An option is one or more components (files) that are installed together; an option with
    # "soon": true is only announced (a route that is not translated yet) and has nothing to install.
    def options(self, folder=None):
        comps = {c['id']: c for c in (self.status(folder) if folder else self.components())}
        out = []
        for o in self.manifest['options']:
            d = {'id': o['id'], 'title': o.get('title', o['id']), 'desc': o.get('desc', ''), 'soon': bool(o.get('soon')),
                 'parts': list(o.get('parts') or []), 'requires': list(o.get('requires') or [])}
            parts = [comps[p] for p in d['parts'] if p in comps]
            d['available'] = (not d['soon']) and bool(parts) and len(parts) == len(d['parts']) and all(p['available'] for p in parts)
            d['size'] = sum(p['size'] for p in parts)
            d['size_text'] = human(d['size']) if d['available'] else '—'
            states = [p.get('state') for p in parts]
            if d['soon']:
                st = 'soon'
            elif not folder or not parts:
                st = None
            elif 'foreign' in states:
                st = 'foreign'
            elif all(x == 'current' for x in states):
                st = 'current'
            elif all(x == 'missing' for x in states):
                st = 'missing'
            else:                                       # some files old, or only some of the files there
                st = 'outdated'
            if folder and st in ('current', 'outdated') and not d['soon']:
                # a file the game ignores: the Fate route is only read when patch.xp3 and patch2.xp3 are there too
                gone = [r for r in self.with_requires(d['parts'])
                        if r not in d['parts'] and r in comps and comps[r].get('state') == 'missing']
                if gone:
                    st = 'inactive'
                    d['needs_ids'] = gone
                    d['needs'] = [comps[r].get('title', r) for r in gone]
            d['state'] = st
            out.append(d)
        return out

    def expand(self, ids):
        """Option ids and/or component ids -> component ids (no duplicates, in the order given)."""
        opts = {o['id']: o for o in self.manifest['options']}
        known = {c['id'] for c in self.manifest['components']}
        out = []
        for i in ids:
            if i in opts:
                parts = list(opts[i].get('parts') or [])
            elif i in known:
                parts = [i]
            else:
                raise KeyError(i)
            out += [p for p in parts if p not in out]
        return out

    def _in_manifest_order(self, ids):
        s = set(ids)
        return [c['id'] for c in self.manifest['components'] if c['id'] in s]

    def with_requires(self, ids):
        """The components that must be there too (the Fate route is only read by the game when patch.xp3 and patch2.xp3 are before it)."""
        need, stack = set(), list(ids)
        while stack:
            i = stack.pop()
            if i not in need:
                need.add(i)
                stack += list(self._component(i).get('requires') or [])
        return self._in_manifest_order(need)

    def with_dependents(self, ids):
        """The components that stop working when `ids` are removed."""
        out, grew = set(ids), True
        while grew:
            grew = False
            for c in self.manifest['components']:
                if c['id'] not in out and any(r in out for r in (c.get('requires') or [])):
                    out.add(c['id'])
                    grew = True
        return self._in_manifest_order(out)

    # ---- the start-up intro: the person's own logo and video (optional)
    @staticmethod
    def intro_assets():
        """The assets folder (packed into the .exe). FSN_INTRO_ASSETS is only a switch for the tests."""
        d = os.environ.get('FSN_INTRO_ASSETS')
        return Path(d) if d else HERE / 'assets'

    def intro_clips(self):
        """Every intro video there is, as [(label, IntroClip)], so that one of them can be picked at random.
        1. Archives next to the program: intro.xp3, intro2.xp3 ... (made by pack_intro.py / build.bat from the videos in
           source\\launcher\\assets\\intro). A video is read straight out of the archive, nothing is unpacked, so there is
           no size limit. This is how the videos reach the players: exe + intro.xp3 side by side.
        2. For trying a video without packing: loose files next to the program (intro.mp4 / intro2.mkv / intro_battle.webm ...)
           and any video inside a folder 'intro' next to it.
        3. What the exe carries inside (assets): intro*.ext and any video in assets\\intro (small videos only; build.bat
           leaves assets\\intro out of the exe), also intro*.xp3. A dev run (run_dev.bat) finds assets\\intro this way.
        All of them go into the same pool. The label ('intro2.mkv', 'intro.xp3/PV01.mkv') is what the page asks for;
        a path from the page is never used."""
        out, seen = [], set()
        if self.load_config().get('media') != 'on':      # the promotional clips are shown only when the person allowed them
            return out

        def add(label, clip, key):
            if key not in seen and len(out) < MAX_INTRO_VIDEOS:
                seen.add(key)
                out.append((label, clip))

        pdir, adir = program_dir(), self.intro_assets()
        for d, label, any_name in ((pdir, '', False), (pdir / 'intro', 'intro/', True),
                                   (adir / 'intro', 'packed/intro/', True), (adir, 'packed/', False)):
            try:
                names = sorted(os.listdir(d), key=str.lower)
            except OSError:
                continue
            for n in names:
                stem, ext = os.path.splitext(n.lower())
                if ext not in VIDEO_EXTS or n.startswith('.'):
                    continue
                if not any_name and not _intro_stem(stem):
                    continue
                p = d / n
                try:
                    size = p.stat().st_size
                    if not p.is_file() or size <= 0:
                        continue
                    key = p.resolve()
                except OSError:
                    continue
                add(label + n, IntroClip(p, 0, size, n), key)
        for d, label in [(pdir, ''), (adir, 'packed/')] + [(m, 'media/') for m in self.media_dirs()[:-1]]:
            try:
                names = sorted(os.listdir(d), key=str.lower)
            except OSError:
                continue
            for n in names:
                stem, ext = os.path.splitext(n.lower())
                if ext != '.xp3' or not _intro_stem(stem):
                    continue
                p = d / n
                try:
                    pkey = str(p.resolve())
                except OSError:
                    continue
                for nm, off, size in xp3_clips(p):
                    add('%s%s/%s' % (label, n, nm), IntroClip(p, off, size, nm), (pkey, nm))
        return out

    def intro_videos(self):
        """[(label, path of the file it lies in)] - see intro_clips."""
        return [(lb, c.path) for lb, c in self.intro_clips()]

    @staticmethod
    def _plain(v, n):
        """A short single-line text from the manifest (no control characters, no angle brackets)."""
        return re.sub(r'[\x00-\x1f\x7f<>]+', ' ', str(v or '')).strip()[:n]

    def youtube_videos(self):
        """The official clips that are played through YouTube's own embedded player (nothing is downloaded, nothing is kept):
        [{'id', 'title', 'by'}] from the 'youtube' part of manifest.json. Only a valid 11-character video id is accepted. They are offered
        only when the person allowed the optional material (the same single switch as for the music and the artwork).
        FSN_NO_YOUTUBE is a switch for the tests."""
        if not self.media_allowed():
            return []
        return self._youtube_all()

    def _youtube_all(self):
        """The valid videos of the manifest, whatever the person's choice (the window says how many there are before it asks)."""
        if os.environ.get('FSN_NO_YOUTUBE'):
            return []
        sec = self.manifest.get('youtube')
        src = sec.get('videos') if isinstance(sec, dict) else None
        out, seen = [], set()
        for v in src if isinstance(src, list) else []:
            if not isinstance(v, dict):
                continue
            vid = str(v.get('id') or '').strip()
            if not YT_ID_RE.fullmatch(vid) or vid in seen:
                continue
            seen.add(vid)
            out.append({'id': vid, 'title': self._plain(v.get('title'), 120), 'by': self._plain(v.get('by'), 80)})
            if len(out) >= MAX_YT_VIDEOS:
                break
        return out

    def intro_labels(self):
        """Every label the intro can play: the clips on this computer (files) first, then the YouTube ones ('yt:<id>')."""
        return [lb for lb, _ in self.intro_videos()] + ['yt:' + v['id'] for v in self.youtube_videos()]

    def youtube_info(self, label):
        """{'id', 'title', 'by'} for a 'yt:<id>' label of the list above, else None."""
        if not isinstance(label, str) or not label.startswith('yt:'):
            return None
        for v in self.youtube_videos():
            if 'yt:' + v['id'] == label:
                return v
        return None

    def intro_clip(self, label=None):
        """One video by its label (None when there is no such video); no label = the first one."""
        clips = self.intro_clips()
        if not label:
            return clips[0][1] if clips else None
        for lb, c in clips:
            if lb == label:
                return c
        return None

    def intro_video(self, label=None):
        """The path of the file one video lies in (the video's own file, or the archive), or None."""
        c = self.intro_clip(label)
        return c.path if c else None

    def pick_intro_video(self, exclude=()):
        """The label of a random intro video, never the one played last time when there is another one;
        `exclude` = labels that could not be played just now. '' when there is nothing to play."""
        pool = [lb for lb in self.intro_labels() if lb not in exclude]
        if not pool:
            return ''
        last = self.load_config().get('intro_last', '')
        pick = random.choice([lb for lb in pool if lb != last] or pool)
        self.save_config(intro_last=pick)
        return pick

    def intro_media(self, kind):
        """Path of the intro video (the first one) or logo ('logo': intro_logo.png ...), or None.
        Looked for next to the program first (a quick try without a rebuild), then in a folder 'intro' next to it,
        then in assets (what build.bat packs into the .exe)."""
        if kind == 'video':
            return self.intro_video()
        for d in (program_dir(), program_dir() / 'intro', self.intro_assets()):
            for ext in LOGO_EXTS:
                p = d / ('intro_logo' + ext)
                try:
                    if p.is_file() and p.stat().st_size > 0:
                        return p
                except OSError:
                    pass
        return None

    def intro_state(self):
        cfg = self.load_config()
        vids = self.intro_labels()
        lg = self.intro_media('logo')
        return {'enabled': bool(cfg.get('intro', True)), 'notice_ok': cfg.get('notice_ok') == NOTICE_VERSION,
                'media': cfg.get('media') if cfg.get('media') in ('on', 'off') else 'ask',
                'media_missing': bool(self.media_state()['missing']),
                'video': bool(vids), 'video_name': vids[0] if vids else '', 'videos': vids, 'youtube': len(self.youtube_videos()),
                'logo': bool(lg), 'logo_name': lg.name if lg else ''}

    # ---- the promotional clips (PV / CV): not part of the program, downloaded only when the person allows it
    def media_files(self):
        """The archives that may be downloaded: [{name, size, sha256, urls}] from the 'media' part of manifest.json.
        Only names like intro.xp3 / intro2.xp3 / launcher_extras.xp3 are accepted, so a download can never write anywhere else."""
        m = self.manifest.get('media') or {}
        base = str(m.get('base_url') or '')
        out = []
        for f in m.get('files') or []:
            name = str(f.get('name') or '')
            try:
                size = int(f.get('size') or 0)
            except (TypeError, ValueError):
                size = 0
            if not re.fullmatch(r'(intro\d{0,3}|launcher_extras)\.xp3', name) or size <= 0:
                continue
            urls = [str(u) for u in (f.get('urls') or []) if str(u).strip()]
            if not urls and base:
                urls = [base.rstrip('/') + '/' + name]
            out.append({'name': name, 'size': size, 'sha256': str(f.get('sha256') or '').strip().lower(), 'urls': urls})
        return out

    # ---- artwork and music of the launcher: NOT part of the program. They belong to the same permission as the clips: without it the
    # window shows a plain look of its own and there is no music; with it they come from launcher_extras.xp3 (downloaded like the clips).
    def media_allowed(self):
        return self.load_config().get('media') == 'on'

    def extras_path(self):
        for d in self.media_dirs():
            p = d / EXTRAS_NAME
            try:
                if p.is_file():
                    return p
            except OSError:
                pass
        return None

    def extra_asset(self, rel):
        """Bytes of one picture (img/bg.jpg ...) or of the track (bgm.ogg) out of launcher_extras.xp3; None without permission, file or entry."""
        if not self.media_allowed() or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_./-]{0,79}', rel or '') or '..' in rel:
            return None
        p = self.extras_path()
        if p is None:
            return None
        try:
            return xp3_read(p, rel)
        except (OSError, zlib.error, struct.error):
            return None

    def extras_names(self):
        """The entry names inside launcher_extras.xp3 (remembered while the file does not change)."""
        p = self.extras_path()
        if p is None:
            return set()
        try:
            st = p.stat()
        except OSError:
            return set()
        key = (str(p), st.st_mtime_ns, st.st_size)
        c = getattr(self, '_xnames', None)
        if c and c[0] == key:
            return c[1]
        names = {e['name'] for e in xp3_entries(str(p))}
        self._xnames = (key, names)
        return names

    def link_art(self):
        """{key: 'img/links/<key>.png'}: the logos on the links to the anime and films. They are TYPE-MOON's, so they come with the same permission
        as the artwork and the clips, from launcher_extras.xp3 (or, in the source tree, from assets). Without the permission: {} and the page draws its own icons."""
        if not self.media_allowed():
            return {}
        have = self.extras_names()
        out = {}
        for k in LINKS:
            for ext in ('.png', '.webp', '.jpg', '.jpeg'):
                rel = 'img/links/' + k + ext
                if rel in have or (HERE / 'assets' / rel).is_file():
                    out[k] = rel
                    break
        return out

    def asset_allowed(self, rel):
        """The pictures and the track need the permission; fonts and the person's own files do not."""
        return not (rel.startswith('img/') or rel.startswith('bgm')) or self.media_allowed()

    def art_state(self):
        """{'art': the Fate artwork may be shown (permission + the files are here), 'v': changes when the file does}"""
        if not self.media_allowed():
            return {'art': False, 'v': 0, 'links': {}}
        p = self.extras_path()
        try:
            if p is not None and p.stat().st_size > 0 and self.extra_asset('img/bg.jpg'):
                return {'art': True, 'v': int(p.stat().st_mtime) % 100000000, 'links': self.link_art()}
        except OSError:
            pass
        return {'art': (HERE / 'assets' / 'img' / 'bg.jpg').is_file(), 'v': 1, 'links': self.link_art()}

    def media_home(self):
        """The folder the optional files (clips, artwork, music) are downloaded to: %LOCALAPPDATA%\\FSN-RO-Patch\\media (a folder of the launcher in the
        person's profile, not synced to the cloud and not next to the program). FSN_MEDIA_DIR is for the tests; a launcher with a
        config file of its own (the tests) keeps it next to that file."""
        env = os.environ.get('FSN_MEDIA_DIR')
        if env:
            return Path(env)
        local = os.environ.get('LOCALAPPDATA')
        if local and self.config_path.parent == config_dir():
            return Path(local) / APP_DIR / 'media'
        return self.config_path.parent / 'media'

    def media_dirs(self):
        """Where the archives may lie, best place first: the launcher's folder, the folder an earlier version used when the program's own folder was
        not writable, and last the folder of the program (a copy put there by hand, or a private build). Only the first two are ever cleaned up."""
        out = [self.media_home()]
        legacy = self.config_path.parent / 'media'
        if legacy != out[0]:
            out.append(legacy)
        out.append(program_dir())
        return out

    @staticmethod
    def _can_write_into(d):
        """Whether files can be made in folder d, which may not exist yet (its nearest existing parent decides)."""
        try:
            q = Path(d)
            while not q.exists() and q != q.parent:
                q = q.parent
            return q.is_dir() and os.access(str(q), os.W_OK)
        except OSError:
            return False

    def media_dir(self):
        """Where a download goes: the launcher's own folder in the profile (made when the download starts); only if that is impossible, the program's folder."""
        for d in self.media_dirs()[:-1]:
            if self._can_write_into(d):
                return d
        return program_dir()

    def _media_have(self, f):
        """Size of the archive of that name if it lies in one of the folders (0 when there is none)."""
        for d in self.media_dirs():
            try:
                p = d / f['name']
                if p.is_file():
                    return p.stat().st_size
            except OSError:
                pass
        return 0

    def stale_clips(self):
        """The clip archives of an earlier version (intro.xp3, intro2.xp3 ... and their half-finished .part files) that lie in the launcher's own
        folders: [(path, size)]. They are no longer offered (the clips are streamed from YouTube now); they still play as long as they are there,
        and the person can delete them (about 1.9 GB). What lies next to the program is never listed, and neither is a file the manifest still names."""
        names = {f['name'] for f in self.media_files()}
        out = []
        for d in self.media_dirs()[:-1]:
            try:
                for n in sorted(os.listdir(d)):
                    p = d / n
                    if STALE_CLIP_RE.fullmatch(n) and n not in names and n[:-5] not in names and p.is_file():
                        out.append((p, p.stat().st_size))
            except OSError:
                pass
        return out

    def media_state(self):
        """Everything the window shows about the clips: the person's choice, the files, how much has to be downloaded, the free space."""
        cfg = self.load_config()
        choice = cfg.get('media') if cfg.get('media') in ('on', 'off') else 'ask'
        target = self.media_dir()
        files, total, need = [], 0, 0
        removable = False
        raw = self.media_files()
        for f in raw:
            have = self._media_have(f)
            ready = have == f['size']
            part = 0
            if not ready:
                try:
                    part = (target / (f['name'] + '.part')).stat().st_size
                except OSError:
                    part = 0
                if part > f['size']:                                  # more than it should be: _media_get throws it away and starts again
                    part = 0
                need += f['size'] - part
            total += f['size']
            files.append({'name': f['name'], 'size': f['size'], 'size_h': human_size(f['size']), 'ready': ready, 'partial': part, 'wrong_size': bool(have and not ready)})
        for d in self.media_dirs()[:-1]:                     # something the launcher itself put there, so it may delete it (never what lies next to the program)
            try:
                if any((d / f['name']).is_file() or (d / (f['name'] + '.part')).is_file() for f in raw):
                    removable = True
            except OSError:
                pass
        stale = self.stale_clips()
        if stale:
            removable = True
        stale_total = sum(sz for _, sz in stale)
        di = drive_info(target)
        free = di.get('free')
        need_all = need + MEDIA_MARGIN if need else 0
        return {'choice': choice, 'stale': sorted({p.name for p, _ in stale}), 'stale_h': human_size(stale_total) if stale_total else '',
                'youtube': len(self._youtube_all()), 'configured': bool(raw) and all(f['urls'] for f in raw), 'files': files, 'total': total, 'total_h': human_size(total),
                'need': need, 'need_h': human_size(need), 'free': free, 'free_h': human_size(free) if free is not None else '', 'drive': di.get('drive', ''),
                'enough': free is None or free >= need_all, 'ready': bool(files) and all(f['ready'] for f in files), 'dir': str(target), 'busy': self.media_busy,
                'removable': removable, 'missing': choice == 'on' and bool(raw) and all(f['urls'] for f in raw) and not (bool(files) and all(f['ready'] for f in files)) and not self.media_busy}

    def media_allow(self):
        """The person allowed the clips: remember it and download what is missing (in the background). {'started', 'error'}"""
        st = self.media_state()
        if not st['configured']:
            return {'started': False, 'error': 'Această versiune nu are o adresă de descărcare pentru clipuri.'}
        if st['need'] and not st['enough']:
            return {'started': False, 'error': 'Nu este destul spațiu pe %s: ai nevoie de %s (plus o rezervă), mai ai %s.' % (st['drive'] or 'disc', st['need_h'], st['free_h'])}
        with self._gate:
            if self.media_busy:
                return {'started': False, 'error': 'Descărcarea este deja în curs.'}
            if self.restart_busy:
                return {'started': False, 'error': 'Launcherul repornește chiar acum. Încearcă din nou în câteva secunde.'}
            self.save_config(media='on')
            if not st['need'] and st['ready']:
                return {'started': False, 'error': '', 'ready': True}
            self._media_cancel.clear()                    # before the flag: a "deny" that comes right after must not lose its stop signal
            self.media_busy = True
        self.events.emit('start', job='media')
        threading.Thread(target=self._media_work, daemon=True).start()
        return {'started': True}

    def media_deny(self):
        """The person does not allow the clips/music/artwork (or takes the permission back): nothing is shown, a running download stops and the
        files that were downloaded are deleted, so that nothing protected stays on the computer without a permission. {'ok', 'removed', 'error'}
        (a download that is still stopping deletes what it has as soon as it ends)."""
        self.save_config(media='off')
        self._media_cancel.set()
        if self.media_busy:
            return {'ok': True, 'removed': [], 'error': '', 'pending': True}
        return self._wipe_media()

    def media_cancel(self):
        self._media_cancel.set()
        return True

    CHOICE_KEYS = ('notice_ok', 'media', 'intro_last')      # what "start over" clears: the terms, the answer about the extras, the clip played last

    def install_stamp(self):
        """Which copy of the program this is: its path and the moment its file was created (a new download, a copy or a move gives a new one).
        Empty when the program runs from the sources. FSN_TEST_STAMP is for the tests."""
        env = os.environ.get('FSN_TEST_STAMP')
        if env is not None:
            return env
        if not getattr(sys, 'frozen', False):
            return ''
        try:
            exe = Path(sys.executable).resolve()
            return '%s|%d' % (str(exe).lower(), int(exe.stat().st_ctime))     # on Windows st_ctime is the creation time
        except OSError:
            return ''

    def check_fresh_install(self):
        """Called once at the start. When this is not the copy of the program that was here last time (the .exe was deleted and downloaded again,
        or put somewhere else), the terms and the question about the clips/music/artwork come back, as at a first install: the answers belong to
        an installation, not to the computer. Downloaded files, the volume and the other settings stay. The first time a program with this check
        runs there is nothing to compare with, so the stamp is only written. The updater starts the new copy with FSN_UPDATED=1: the same
        installation, so nothing is cleared. Returns True when the choices were cleared."""
        updated = os.environ.pop('FSN_UPDATED', '') == '1'
        stamp = self.install_stamp()
        if not stamp:
            return False
        with self._cfg_lock:
            cfg = self.load_config()
            old = cfg.get('install_stamp')
            if old == stamp:
                return False
            fresh = bool(old) and not updated
            if fresh:
                for k in self.CHOICE_KEYS:
                    cfg.pop(k, None)
            cfg['install_stamp'] = stamp
            try:
                self._write_config(cfg)
            except OSError:
                return False
        if fresh:
            log_line('a new copy of the program: the terms and the question about the extras are asked again')
        return fresh

    def reset_choices(self):
        """Start over: the terms and the question about the clips/music/artwork are shown again at the next start. Downloaded files, the
        music volume and the other settings stay. A running download is stopped."""
        if self.media_busy:
            self._media_cancel.set()
        with self._cfg_lock:
            cfg = self.load_config()
            for k in self.CHOICE_KEYS:
                cfg.pop(k, None)
            try:
                self._write_config(cfg)
            except OSError as e:
                return {'ok': False, 'error': 'Nu am putut șterge alegerile (%s).' % e}
        return {'ok': True, 'error': ''}

    def media_remove(self):
        """Deletes the downloaded archives (only the names listed in manifest.json) and their half-finished .part files, from the launcher's own
        folder(s) in the profile. A copy that lies next to the program is never touched (it may be the author's own file)."""
        if self.media_busy:
            return {'ok': False, 'removed': [], 'error': 'Oprește mai întâi descărcarea.'}
        return self._wipe_media()

    def media_clean_stale(self):
        """Deletes only the clip archives of an earlier version (see stale_clips) from the launcher's own folders. {'ok', 'removed', 'error'}"""
        if self.media_busy:
            return {'ok': False, 'removed': [], 'error': 'Oprește mai întâi descărcarea.'}
        return self._wipe_stale()

    def _wipe_stale(self):
        gone, errs = [], []
        for p, _ in self.stale_clips():
            try:
                p.unlink()
                gone.append(p.name)
            except OSError as e:
                errs.append('%s: %s' % (p.name, e))
        return {'ok': not errs, 'removed': gone, 'error': '; '.join(errs)}

    def _wipe_media(self):
        names = [f['name'] for f in self.media_files()]
        old = self._wipe_stale()
        gone, errs = list(old['removed']), ([old['error']] if old['error'] else [])
        for d in self.media_dirs()[:-1]:
            for n in names:
                for fn in (n, n + '.part'):
                    p = d / fn
                    try:
                        if p.is_file():
                            p.unlink()
                            gone.append(fn)
                    except OSError as e:
                        errs.append('%s: %s' % (fn, e))
        return {'ok': not errs, 'removed': gone, 'error': '; '.join(errs)}

    def _media_work(self):
        ok, err = True, ''
        try:
            target = self.media_dir()
            target.mkdir(parents=True, exist_ok=True)
            todo = [f for f in self.media_files() if self._media_have(f) != f['size']]
            total = sum(f['size'] for f in todo)
            done = 0
            for f in todo:
                self._say('Descarc %s (%s)…' % (f['name'], human_size(f['size'])))
                self._media_fetch(f, target, done, total)
                done += f['size']
                self._say('%s: descărcat și verificat.' % f['name'], 'ok')
        except MediaCancelled:
            ok, err = False, ('Descărcarea a fost oprită. Ce s-a descărcat rămâne și continuă data viitoare.' if self.media_allowed() else 'Descărcarea a fost oprită.')
            self._say(err)
        except Exception as e:
            ok, err = False, str(e)
            self._say(err, 'error')
        finally:
            self.media_busy = False
            if self.load_config().get('media') != 'on':         # the permission was taken back while it was downloading: nothing stays
                self._wipe_media()
            self.events.emit('done', job='media', ok=ok, error=err)

    def _media_fetch(self, f, target, done, total):
        part = target / (f['name'] + '.part')
        problem = ''
        gone = True                                   # every address answered "404 not found": the file is simply not published (any more)
        cert = ''                                     # why the certificate of the last address was refused (empty: it was not)
        for url in f['urls']:
            problem, code, cert = '', 0, ''
            for attempt in range(3):
                code = 0
                try:
                    self._media_get(url, part, f, done, total)
                    problem = ''
                    break
                except (MediaCancelled, MediaFatal):
                    raise
                except CertRejected as e:
                    cert = str(e)
                    problem = 'certificat respins'
                    break                                   # trying the same address again cannot change that
                except urllib.error.HTTPError as e:
                    code = e.code
                    problem = 'serverul a răspuns %d' % e.code
                    if e.code < 500 and e.code != 429:
                        break
                except PermissionError as e:
                    raise MediaFatal('Nu pot scrie în folderul %s (%s). Pune programul într-un folder în care poți scrie, de exemplu pe Desktop.' % (target, e))
                except (OSError, http.client.HTTPException) as e:
                    problem = str(e) or e.__class__.__name__
                if attempt < 2 and self.media_retry_wait:
                    for _ in range(int(self.media_retry_wait * 10)):
                        if self._media_cancel.is_set():
                            raise MediaCancelled()
                        time.sleep(0.1)
                if self._media_cancel.is_set():
                    raise MediaCancelled()
            if not problem:
                gone = False
                break
            if code != 404:
                gone = False
        if problem and gone:
            raise RuntimeError('%s nu este publicat (eroare 404 la adresa de descărcare). Nu e o problemă de internet: fișierele opționale nu sunt (sau nu mai sunt) online. '
                               'Launcherul funcționează și fără ele (aspect simplu, fără muzică); poți opri descărcarea din Setări.' % f['name'])
        if problem and cert:
            raise RuntimeError('Nu pot verifica certificatul de securitate al serverului de descărcare (%s). Nu e o problemă de internet: Windows de pe acest calculator '
                               'nu recunoaște certificatul. Pornește Windows Update, verifică data și ora calculatorului și încearcă din nou. Dacă ai un antivirus care '
                               'scanează conexiunile https, exclude programul sau oprește scanarea https. Launcherul funcționează și fără fișierele opționale.' % cert)
        if problem:
            raise RuntimeError('Nu am putut descărca %s: %s. Verifică internetul și încearcă din nou.' % (f['name'], problem))
        self._media_verify(part, f)
        os.replace(part, target / f['name'])

    def _media_get(self, url, part, f, done, total):
        """One try of one address: with each list of trusted certificates in turn (the one that worked last time first) until one is accepted."""
        check_media_url(url)
        if self.tls_contexts is None:
            self.tls_contexts = tls_contexts()
        ctxs = self.tls_contexts or [None]
        pref = min(self._tls_pref, len(ctxs) - 1)
        order = sorted(range(len(ctxs)), key=lambda i: i != pref)
        why = ''
        for i in order:
            try:
                self._media_get_once(url, part, f, done, total, ctxs[i], i)
                return
            except urllib.error.URLError as e:
                if not cert_problem(e):
                    raise
                r = getattr(e, 'reason', e)
                why = getattr(r, 'verify_message', '') or str(r)
        raise CertRejected(why)

    def _media_get_once(self, url, part, f, done, total, ctx, index):
        have = 0
        try:
            have = part.stat().st_size
        except OSError:
            pass
        if have > f['size']:
            part.unlink()
            have = 0
        if have == f['size']:
            return
        headers = {'User-Agent': 'FSN-RO-Patch/%s' % self.manifest.get('version', '0')}
        if have:
            headers['Range'] = 'bytes=%d-' % have
        handlers = [_SafeRedirects()] + ([urllib.request.HTTPSHandler(context=ctx)] if ctx is not None else [])
        opener = urllib.request.build_opener(*handlers)
        with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as r:
            self._tls_pref = index
            code = getattr(r, 'status', 200)
            if code == 200:
                have = 0                                    # the server sent the whole file again (no Range support)
            elif code == 206:
                m = re.match(r'bytes (\d+)-', r.headers.get('Content-Range') or '')
                if not m or int(m.group(1)) != have:
                    part.unlink()
                    raise MediaFatal('serverul a trimis altă parte a fișierului; încearcă din nou')
            else:
                raise OSError('HTTP %s' % code)
            got, last = have, 0.0
            with open(part, 'ab' if have else 'wb') as out:
                while True:
                    if self._media_cancel.is_set():
                        raise MediaCancelled()
                    chunk = (getattr(r, 'read1', None) or r.read)(1 << 18)     # read1: whatever has arrived, so cancel and progress answer at once on a slow line
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    if got > f['size']:
                        raise MediaFatal('serverul trimite mai multe date decât ar trebui pentru %s' % f['name'])
                    now = time.time()
                    if now - last > 0.2:
                        last = now
                        self.events.emit('progress', job='media', pct=round(100.0 * (done + got) / max(1, total), 1),
                                         label='%s · %s din %s' % (f['name'], human_size(got), human_size(f['size'])))
        if got < f['size']:                                   # the connection ended early: what came stays in the .part file and the next try goes on from there
            raise OSError('conexiunea s-a întrerupt după %s din %s' % (human_size(got), human_size(f['size'])))
        self.events.emit('progress', job='media', pct=round(100.0 * (done + got) / max(1, total), 1), label=f['name'])

    def _media_verify(self, part, f):
        """Size, checksum (when the manifest has one) and a readable XP3 index; a bad file is deleted so the next try starts clean."""
        why = ''
        try:
            if part.stat().st_size != f['size']:
                why = 'fișierul este incomplet sau are altă mărime'
            elif f['sha256'] and sha256(part) != f['sha256']:
                why = 'suma de control nu se potrivește'
            elif not xp3_entries(part):
                why = 'nu este o arhivă întreagă'
        except OSError as e:
            why = str(e)
        if why:
            try:
                part.unlink()
            except OSError:
                pass
            raise RuntimeError('%s nu a trecut verificarea (%s). Încearcă din nou.' % (f['name'], why))

    # ---- links to the official sites (the page sends a key, never an address)
    def links(self):
        art = self.link_art()
        return [{'key': k, 'group': g, 'label': lb, 'note': nt, 'art': art.get(k, '')} for k, (g, lb, nt, _) in LINKS.items()]

    def open_link(self, key):
        item = LINKS.get(key) if isinstance(key, str) else None
        if item is None:
            return {'ok': False, 'error': 'Link necunoscut.'}
        url = item[3]
        if os.environ.get('FSN_TEST_NO_LAUNCH'):        # tests: only note it
            self.opened_links.append(url)
            return {'ok': True, 'url': url, 'test': True}
        try:
            if not webbrowser.open(url):
                return {'ok': False, 'error': 'Nu am putut deschide browserul. Adresa: ' + url, 'url': url}
        except Exception as e:
            return {'ok': False, 'error': 'Nu am putut deschide browserul (%s). Adresa: %s' % (e, url), 'url': url}
        return {'ok': True, 'url': url}

    # ---- updates: a small prompt, shown only when GitHub has a release whose program differs from this one
    def updates_on(self):
        return self.load_config().get('updates') != 'off'

    def set_updates(self, on):
        self.save_config(updates='on' if on else 'off')
        if not on:
            self._update = {'state': 'off'}
        return {'ok': True, 'on': bool(on)}

    def _update_exe(self):
        """The running program as a file that may be replaced: the .exe of the downloaded build (FSN_TEST_UPDATE_EXE is for the tests)."""
        env = os.environ.get('FSN_TEST_UPDATE_EXE')
        if env:
            return Path(env)
        if getattr(sys, 'frozen', False):
            return Path(sys.executable)
        return None

    def _is_public_build(self):
        """The downloadable program (patch as difference files only), not the author's own private build and not the sources."""
        comps = self.manifest.get('components') or []
        return (bool(comps) and not any((self.patch / (c.get('file') or '-')).is_file() for c in comps)
                and any(c.get('delta') and (self.patch / c['delta']).is_file() for c in comps))

    def _tls_order(self):
        if self.tls_contexts is None:
            self.tls_contexts = tls_contexts()
        ctxs = self.tls_contexts or [None]
        pref = min(self._tls_pref, len(ctxs) - 1)
        return ctxs, sorted(range(len(ctxs)), key=lambda i: i != pref)

    def _open_https(self, url, accept='*/*', timeout=15):
        """An open answer from url, trying each list of trusted certificates in turn (see tls_contexts). The caller closes it."""
        ctxs, order = self._tls_order()
        why = ''
        for i in order:
            handlers = [_SafeRedirects()] + ([urllib.request.HTTPSHandler(context=ctxs[i])] if ctxs[i] is not None else [])
            req = urllib.request.Request(url, headers={'User-Agent': 'FSN-RO-Patch/%s' % self.manifest.get('version', '0'), 'Accept': accept})
            try:
                r = urllib.request.build_opener(*handlers).open(req, timeout=timeout)
                self._tls_pref = i
                return r
            except urllib.error.URLError as e:
                if not cert_problem(e):
                    raise
                r2 = getattr(e, 'reason', e)
                why = getattr(r2, 'verify_message', '') or str(r2)
        raise CertRejected(why)

    def _small_get(self, url, limit, accept='*/*'):
        with self._open_https(url, accept) as r:
            data = r.read(limit + 1)
        if len(data) > limit:
            raise MediaFatal('răspuns prea mare')
        return data

    def _set_update(self, **kw):
        self._update = dict(kw)
        return self._update

    def update_check(self):
        """Asks GitHub once whether the newest release carries a different program than the one that is running (the checksum of the file is
        compared, not a version number). Never raises. state: off | wait (the terms are not confirmed yet) | unsupported (not the downloaded
        program) | current | available | error."""
        try:
            cfg = self.load_config()
            if cfg.get('updates') == 'off':
                return self._set_update(state='off')
            if not cfg.get('notice_ok'):
                return self._set_update(state='wait')
            exe = self._update_exe()
            repo = github_repo((self.manifest.get('media') or {}).get('base_url'))
            api_url = os.environ.get('FSN_TEST_UPDATE_API') or ('https://api.github.com/repos/%s/%s/releases/latest' % repo if repo else '')
            if exe is None or not api_url or not exe.is_file() or not self._is_public_build():
                return self._set_update(state='unsupported')
            check_update_url(api_url, repo, api=True)
            rel = json.loads(self._small_get(api_url, 1 << 20, 'application/vnd.github+json').decode('utf-8'))
            if not isinstance(rel, dict) or rel.get('draft') or rel.get('prerelease'):
                return self._set_update(state='current')
            asset = self._update_asset(rel, repo)
            if asset is None:
                raise MediaFatal('versiunea nu are programul atașat sau suma lui de control')
            tag = re.sub(r'[^\w.+ -]', '', str(rel.get('tag_name') or ''))[:40]
            name = re.sub(r'[^\w.+ -]', '', str(rel.get('name') or ''))[:60]
            if self._self_sha(exe) == asset['sha256']:
                return self._set_update(state='current', tag=tag, name=name)
            page = 'https://github.com/%s/%s/releases/latest' % repo if repo else ''
            return self._set_update(state='available', tag=tag, name=name, size=asset['size'], size_h=human_size(asset['size']),
                                    _url=asset['url'], _sha=asset['sha256'], _page=page, _repo=repo)
        except Exception as e:
            log_line('update check: %s' % e)
            return self._set_update(state='error', error=str(e))

    def _update_asset(self, rel, repo):
        """{'url', 'size', 'sha256'} of the program in a release, or None. The checksum is the one GitHub itself computed for the file
        (the 'digest' of the asset) or, failing that, the one in the release's SHA256SUMS.txt."""
        assets = [a for a in (rel.get('assets') or []) if isinstance(a, dict)]
        progs = [a for a in assets if str(a.get('name', '')).lower().endswith('.exe') and 'private' not in str(a.get('name', '')).lower()
                 and a.get('state', 'uploaded') == 'uploaded']
        if not progs:
            return None
        a = progs[0]
        url, size = str(a.get('browser_download_url') or ''), a.get('size')
        if not isinstance(size, int) or not (1 << 20) <= size <= (1 << 30):
            return None
        check_update_url(url, repo)
        digest = str(a.get('digest') or '').lower()
        sha = digest[7:] if digest.startswith('sha256:') else ''
        if not re.fullmatch(r'[0-9a-f]{64}', sha):
            sha = ''
            sums = next((x for x in assets if re.search(r'sha256', str(x.get('name', '')), re.I) and x.get('browser_download_url')), None)
            if sums is not None:
                surl = str(sums['browser_download_url'])
                check_update_url(surl, repo)
                norm = lambda t: re.sub(r'[^a-z0-9]', '', t.lower())
                for line in self._small_get(surl, 1 << 16).decode('utf-8', 'replace').splitlines():
                    m = re.match(r'^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$', line)
                    if m and norm(m.group(2)) == norm(str(a.get('name'))):
                        sha = m.group(1).lower()
                        break
        return {'url': url, 'size': size, 'sha256': sha} if sha else None

    def _self_sha(self, exe):
        st = exe.stat()
        key = ('self', str(exe), st.st_size, st.st_mtime_ns)
        if self._dcache.get('self_key') != key:
            self._dcache['self_sha'] = sha256(exe)
            self._dcache['self_key'] = key
        return self._dcache['self_sha']

    def update_state(self):
        """What the page may know: the last answer without the addresses."""
        return {k: v for k, v in self._update.items() if not k.startswith('_')}

    def update_page(self):
        """Opens the page of the newest release in the browser (the fallback when the automatic update cannot be done)."""
        page = self._update.get('_page') or ''
        if not page:
            repo = github_repo((self.manifest.get('media') or {}).get('base_url'))
            page = 'https://github.com/%s/%s/releases/latest' % repo if repo else ''
        if not page:
            return {'ok': False, 'error': 'Nu cunosc pagina versiunilor.'}
        if os.environ.get('FSN_TEST_NO_LAUNCH'):
            self.opened_links.append(page)
            return {'ok': True, 'url': page, 'test': True}
        try:
            if not webbrowser.open(page):
                return {'ok': False, 'error': 'Nu am putut deschide browserul. Adresa: ' + page, 'url': page}
        except Exception as e:
            return {'ok': False, 'error': 'Nu am putut deschide browserul (%s). Adresa: %s' % (e, page), 'url': page}
        return {'ok': True, 'url': page}

    def update_cleanup(self):
        """At the start: the files an earlier update left beside the program (the old copy, a half-downloaded new one). Never raises."""
        exe = self._update_exe()
        if exe is None:
            return
        for suffix in ('.old', '.new'):
            try:
                f = exe.with_name(exe.name + suffix)
                if f.is_file():
                    f.unlink()
            except OSError:
                pass                                    # still in use (the old program is just closing): the next start tries again

    def update_apply(self, done=None):
        """Downloads the new program next to the running one, checks it, puts it in the place of the running one and starts it. {'started', 'error'}.
        done(True) is called when the new program runs and this window should close."""
        up = self._update
        if up.get('state') != 'available' or not up.get('_url'):
            return {'started': False, 'error': 'Nu este nicio versiune nouă de instalat.'}
        exe = self._update_exe()
        with self._gate:
            if self.busy or self.media_busy or self.restart_busy:
                return {'started': False, 'error': 'Așteaptă să se termine instalarea sau descărcarea în curs, apoi încearcă din nou.'}
            if self.update_busy:
                return {'started': False, 'error': 'Actualizarea este deja în curs.'}
            if exe is None or not self._can_write_into(exe.parent):
                return {'started': False, 'error': 'Nu pot scrie în folderul programului, deci nu mă pot înlocui singur. Descarcă versiunea nouă de pe pagina ei.', 'page': True}
            self.update_busy = True
        threading.Thread(target=self._update_work, args=(exe, dict(up), done), daemon=True).start()
        return {'started': True, 'error': ''}

    def _update_work(self, exe, up, done):
        new, old = exe.with_name(exe.name + '.new'), exe.with_name(exe.name + '.old')
        ok, err = False, ''
        try:
            self.events.emit('start', job='update')
            self._update_download(up, new)
            self._update_swap(exe, new, old)
            ok = True
            self._set_update(state='updated')
        except CertRejected as e:
            err = ('Nu pot verifica certificatul de securitate al serverului (%s). Descarcă versiunea nouă de pe pagina ei.' % e)
        except Exception as e:
            err = 'Nu am putut actualiza: %s. Programul rămâne cum era.' % e
            log_line('update: %s' % e)
        finally:
            if not ok:
                try:
                    if new.is_file():
                        new.unlink()
                except OSError:
                    pass
            self.update_busy = False
            self.events.emit('done', job='update', ok=ok, error=err)
        if ok and done:
            done(True)

    def _update_download(self, up, part):
        url, size, want = up['_url'], int(up['size']), up['_sha']
        check_update_url(url, up.get('_repo'))
        got, last = 0, 0.0
        with self._open_https(url, timeout=30) as r, open(part, 'wb') as out:
            while True:
                chunk = (getattr(r, 'read1', None) or r.read)(1 << 18)
                if not chunk:
                    break
                got += len(chunk)
                if got > size:
                    raise MediaFatal('serverul trimite mai multe date decât ar trebui')
                out.write(chunk)
                now = time.time()
                if now - last > 0.2:
                    last = now
                    self.events.emit('progress', job='update', pct=round(100.0 * got / max(1, size), 1),
                                     label='%s din %s' % (human_size(got), human_size(size)))
        if got != size:
            raise OSError('conexiunea s-a întrerupt după %s din %s' % (human_size(got), human_size(size)))
        with open(part, 'rb') as f:
            head = f.read(len(self.exe_magic))
        if head != self.exe_magic:
            raise MediaFatal('fișierul descărcat nu este un program')
        if sha256(part) != want:
            raise MediaFatal('suma de control nu se potrivește')
        self.events.emit('progress', job='update', pct=100, label='verificat')

    def _spawn_new(self, exe, args=()):
        """Starts the new program as a separate process. A one-file PyInstaller program that starts a copy of itself must say so, or the copy
        would use the files the old one unpacked (which are deleted when the old one closes)."""
        if os.environ.get('FSN_TEST_NO_LAUNCH'):
            self.launched.append(str(exe))
            return None
        env = {k: v for k, v in os.environ.items() if not (k.startswith('_MEI') or k.startswith('_PYI'))}
        env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        env['FSN_UPDATED'] = '1'
        flags = (0x00000008 | 0x00000200) if IS_WIN else 0                    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen([str(exe)] + [str(a) for a in args], cwd=str(Path(exe).parent), env=env, close_fds=True, creationflags=flags,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.launched.append(str(exe))
        return proc

    # ---- restart: when the clips, the music and the artwork have been downloaded the launcher starts over by itself (a fresh start is what
    # shows all of them), so the person does not have to close it and open it again
    def auto_restart_on(self):
        if os.environ.get('FSN_NO_AUTORESTART'):                    # the tests that are not about the restart
            return False
        return self.load_config().get('auto_restart') is not False

    def restart_command(self):
        """The command line that starts this very program again."""
        if getattr(sys, 'frozen', False):
            return [sys.executable] + sys.argv[1:]
        return [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:]

    def restart_self(self, done=None):
        """Starts a new copy of this program; done(True) is called when it stays up, and the old window closes then. {'started', 'error'}.
        Not while the installer, a download or an update is running (the person's work is never cut short)."""
        with self._gate:
            if self.busy or self.media_busy or self.update_busy:
                return {'started': False, 'error': 'Așteaptă să se termine lucrul în curs (instalarea sau descărcarea), apoi încearcă din nou.'}
            if self.restart_busy:
                return {'started': False, 'error': 'Repornirea este deja în curs.'}
            self.restart_busy = True
        threading.Thread(target=self._restart_work, args=(self.restart_command(), done), daemon=True).start()
        return {'started': True, 'error': ''}

    def _restart_work(self, cmd, done):
        ok, err = False, ''
        try:
            proc = self._spawn_new(cmd[0], cmd[1:])
            log_line('restart: a new copy was started (%s)' % Path(cmd[0]).name)
            if proc is not None:
                t = time.time()
                while time.time() - t < self.restart_wait and proc.poll() is None:
                    time.sleep(0.1)
                if proc.poll() is not None:
                    raise RuntimeError('programul nou s-a oprit imediat după pornire (cod %s)' % proc.poll())
            ok = True
        except Exception as e:
            err = 'Nu am putut reporni launcherul: %s. Închide-l și deschide-l tu.' % e
            log_line('restart: %s' % e)
        finally:
            self.restart_busy = False
            self.events.emit('done', job='restart', ok=ok, error=err)
        if ok and done:
            done(True)

    def _update_swap(self, exe, new, old):
        """The running program steps aside (a running .exe can be renamed but not overwritten), the new one takes its name and is started.
        When the new one does not stay up, everything goes back as it was."""
        self.events.emit('progress', job='update', pct=100, label='pornesc versiunea nouă')
        try:
            if old.is_file():
                old.unlink()
        except OSError as e:
            raise OSError('nu pot șterge fișierul vechi %s (%s)' % (old.name, e))
        os.replace(exe, old)
        try:
            os.replace(new, exe)
        except OSError:
            os.replace(old, exe)
            raise

        def back():
            try:
                if exe.is_file():
                    exe.unlink()
                os.replace(old, exe)
            except OSError as e:
                log_line('update: the old program could not be put back: %s' % e)
        try:
            proc = self._spawn_new(exe)
        except OSError as e:
            back()
            raise OSError('nu pot porni versiunea nouă (%s)' % e)
        if proc is not None:
            t = time.time()
            while time.time() - t < self.update_wait and proc.poll() is None:
                time.sleep(0.1)
            if proc.poll() is not None:
                back()
                raise RuntimeError('versiunea nouă s-a oprit imediat după pornire (cod %s)' % proc.poll())

    # ---- settings
    def load_config(self):
        for attempt in range(2):
            try:
                cfg = json.loads(self.config_path.read_text(encoding='utf-8'))
                return cfg if isinstance(cfg, dict) else {}
            except FileNotFoundError:
                return {}
            except (OSError, ValueError):
                time.sleep(0.03)                            # half written by another process (or locked for a moment): look again before giving up
        return {}

    def _write_config(self, cfg):
        """Writes config.json all at once: the new text goes to a file beside it, which then takes the place of the old one. A reader (or a
        crash, or a power cut) never sees half a file, so the settings are never lost to an empty read followed by a save."""
        path = self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(cfg, indent=1, ensure_ascii=False)
        tmp = path.with_name(path.name + '.tmp')
        try:
            tmp.write_text(text, encoding='utf-8')
            for attempt in range(6):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:                     # a virus scanner or another reader holds the old file for a moment (Windows)
                    time.sleep(0.05)
        except OSError:
            pass
        try:
            if tmp.is_file():
                tmp.unlink()                                # our own temporary file
        except OSError:
            pass
        path.write_text(text, encoding='utf-8')             # last resort: in place (raises OSError when even that fails)

    def save_config(self, **kw):
        with self._cfg_lock:
            cfg = self.load_config()
            if self.config_path.is_file() and all(cfg.get(k) == v for k, v in kw.items()):
                return cfg                                 # nothing new: no disk write on every window focus
            cfg.update(kw)
            try:
                self._write_config(cfg)
            except OSError:
                pass
            return cfg

    def volume(self):
        """Music volume 0-100 (100 = the launcher's normal level)."""
        try:
            return max(0, min(100, int(self.load_config().get('music_volume', 100))))
        except (TypeError, ValueError):
            return 100

    def set_volume(self, value):
        try:
            v = max(0, min(100, int(round(float(value)))))
        except (TypeError, ValueError):
            return self.volume()
        self.save_config(music_volume=v)
        return v

    def lang(self):
        code = self.load_config().get('lang')
        return code if code in [l['code'] for l in LANGS if l['ready']] else 'ro'

    def set_lang(self, code):
        """Only the languages that are ready can be chosen (for now just Romanian)."""
        if code in [l['code'] for l in LANGS if l['ready']]:
            self.save_config(lang=code)
            return True
        return False

    # ---- the game folder
    def _exe_name(self):
        return self.manifest.get('game_exe', 'Fate.exe')

    def has_exe(self, folder):
        folder = Path(folder)
        want = self._exe_name().lower()
        try:
            return any(p.name.lower() == want and p.is_file() for p in folder.iterdir())
        except OSError:
            return False

    def game_candidates(self, hint=None, here=None):
        """(why, folder) in the order they are tried. The game NEXT TO THE PROGRAM comes before the remembered one: a copy of the whole
        kit on a USB stick or another computer must patch its own game, not the one this program saw last time elsewhere."""
        if hint:
            yield 'chosen', Path(hint)
        here = Path(here) if here else program_dir()
        for base in [here] + list(here.parents)[:4]:
            yield 'next to the program', base
            try:
                for c in sorted(base.glob('Fate*stay night')) + sorted(base.glob('*/Fate*stay night')):
                    yield 'next to the program', c
            except OSError:
                pass
        saved = self.load_config().get('game')
        if saved:
            yield 'saved from the last run', Path(saved)
        home = Path.home()
        for sub in ('Desktop', 'Desktop/FSN Project', 'Downloads', 'Documents'):
            try:
                for c in sorted((home / sub).glob('Fate*stay night')):
                    yield 'in your user folders', c
            except OSError:
                pass
        for pat in ('C:/Games', 'C:/Program Files (x86)', 'C:/Program Files', 'D:/Games'):
            try:
                for c in sorted(Path(pat).glob('Fate*stay night')):
                    yield 'in a usual place', c
            except OSError:
                pass
        for root in drive_roots():  # last resort: top of every other disk and one folder down
            try:
                for c in sorted(root.glob('Fate*stay night')) + sorted(root.glob('*/Fate*stay night')):
                    yield 'found by searching the drives', c
            except OSError:
                pass

    def find_game_ex(self, hint=None, here=None):
        """(folder, why) of the first folder with Fate.exe, or (None, '')."""
        seen = set()
        for why, c in self.game_candidates(hint, here):
            key = str(c)
            if key in seen:
                continue
            seen.add(key)
            try:
                if c.is_dir() and self.has_exe(c):
                    return str(c), why
            except OSError:
                continue
        return None, ''

    def find_game(self, hint=None, here=None):
        return self.find_game_ex(hint, here)[0]

    def check_game(self, folder):
        """{ok, folder, reason, notes[]}: ok only if the game's exe is in the folder."""
        res = {'ok': False, 'folder': str(folder or ''), 'reason': '', 'notes': [], 'data': 'missing'}
        if not folder or not Path(folder).is_dir():
            res['reason'] = 'Folderul nu există.'
            return res
        folder = Path(folder)
        if not self.has_exe(folder):
            res['reason'] = 'În acest folder nu există %s. Alege folderul jocului.' % self._exe_name()
            return res
        res['ok'] = True
        data = folder / 'data.xp3'
        want = self.manifest.get('check', {}).get('data.xp3')
        if not data.is_file():
            res['notes'].append('data.xp3 lipsește: este jocul complet?')
        elif want:
            if data.stat().st_size == want.get('size') and (not want.get('md5') or md5(data) == want['md5']):
                res['data'] = 'verified'
            else:
                res['data'] = 'different'
                res['notes'].append('data.xp3 diferă de cel pentru care a fost făcută traducerea (altă ediție?). Poți continua, dar textul s-ar putea să nu se potrivească.')
        else:
            res['data'] = 'present'
        # every other file the game needs (sizes only): a copy to a USB stick that stopped half way shows up here
        want_files = {k: v for k, v in (self.manifest.get('game_files') or {}).items() if k.lower() != 'data.xp3'}
        if want_files:
            try:
                have = {p.name.lower(): p for p in folder.iterdir() if p.is_file()}
            except OSError:
                have = {}
            missing = sorted(k for k in want_files if k.lower() not in have)
            wrong = sorted(k for k, v in want_files.items() if k.lower() in have and have[k.lower()].stat().st_size != v)
            res['files'] = {'checked': len(want_files), 'missing': missing, 'different': wrong}
            if missing:
                res['notes'].append('Lipsesc %d fișiere din joc (copiere întreruptă?): %s' % (len(missing), ', '.join(missing[:4]) + (' …' if len(missing) > 4 else '')))
            if wrong:
                res['notes'].append('%d fișiere au altă mărime decât în jocul pentru care e făcut patch-ul: %s' % (len(wrong), ', '.join(wrong[:4]) + (' …' if len(wrong) > 4 else '')))
        return res

    # ---- the system locale the game needs (Japanese)
    def locale_info(self):
        cur = self.locale_backend.read()
        cfg = self.load_config()
        if not cur:
            return {'supported': False, 'state': 'unknown', 'live': '', 'configured': '', 'target': JA_NAME, 'restart_needed': False,
                    'original': None, 'managed': bool(cfg.get('manage_locale', True)), 'utf8': False}
        live_ja = is_japanese(cur['live_lcid'], cur['live_acp'])
        cfg_ja = is_japanese(cur['cfg_lcid'], cur['cfg_acp'])
        bk = cfg.get('locale_backup') or {}
        return {'supported': True, 'state': 'japanese' if (live_ja and cfg_ja) else 'pending' if cfg_ja else 'other',
                'live': cur['live_name'], 'configured': cur['cfg_name'], 'target': JA_NAME,
                'restart_needed': cur['live_lcid'] != cur['cfg_lcid'] or cur['live_acp'] != cur['cfg_acp'],
                'original': bk.get('name'), 'managed': bool(cfg.get('manage_locale', True)),
                'utf8': 65001 in (cur['live_acp'], cur['cfg_acp'])}

    def _locale_result(self, action, msg, level='info', restart=False):
        return {'action': action, 'msg': msg, 'level': level, 'restart': restart}

    def ensure_japanese(self):
        """After an install: make the system locale Japanese. The original one is written down first (only if we change it).
        Never raises; the install has succeeded either way and the result says what is left for the user to do."""
        info = self.locale_info()
        if not info['supported'] or not info['managed']:
            return self._locale_result('off', '')
        if info['state'] == 'japanese':
            self._say('Limba sistemului (programe non-Unicode) este deja japoneză: nimic de schimbat.', 'ok')
            return self._locale_result('none', '', 'ok')
        if info['state'] == 'pending':
            self._say('Limba sistemului este setată pe japoneză și așteaptă repornirea calculatorului.', 'warn')
            return self._locale_result('pending', 'Limba japoneză e deja setată, dar se aplică abia după repornirea calculatorului.', 'warn', True)
        if info['utf8']:  # the Windows option "Beta: Use Unicode UTF-8" makes the code page 65001 whatever the locale: changing the locale would not help
            self._say('Opțiunea Windows „Use Unicode UTF-8 for worldwide language support” este activă și înlocuiește limba japoneză.', 'warn')
            return self._locale_result('utf8', 'Opțiunea Windows „Use Unicode UTF-8” este activă și blochează limba japoneză. Dezactiveaz-o: Panou de control → Regiune → Administrativ → Schimbă limba sistemului, apoi repornește.', 'err')
        cur = self.locale_backend.read()
        self._say('Jocul cere limba japoneză pentru programe non-Unicode; acum este %s. Windows va cere permisiunea de administrator…' % info['configured'])
        r = self.locale_backend.set(JA_NAME)
        if r['rc'] == 0:
            self.save_config(locale_backup={'name': cur['cfg_name'], 'lcid': cur['cfg_lcid'], 'acp': cur['cfg_acp'], 'when': time.strftime('%Y-%m-%d %H:%M')})
            self._say('Limba sistemului: %s -> %s (originalul este memorat și revine la dezinstalare).' % (cur['cfg_name'], JA_NAME), 'ok')
            return self._locale_result('set', 'Limba sistemului a fost schimbată în japoneză. Repornește calculatorul ca să se aplice, apoi pornește jocul.', 'warn', True)
        log_line('set locale failed: %s' % r)
        if r['rc'] == UAC_CANCELLED:
            self._say('Permisiunea de administrator a fost refuzată: limba sistemului nu s-a schimbat.', 'warn')
            return self._locale_result('declined', 'Fără permisiunea de administrator limba nu s-a schimbat, iar jocul cere japoneză. Încearcă din nou cu butonul „Setează limba japoneză”.', 'err')
        self._say('Nu am putut schimba limba sistemului (cod %s).' % r['rc'], 'warn')
        return self._locale_result('failed', 'Nu am putut schimba limba singur. Manual: Panou de control → Regiune → Administrativ → Schimbă limba sistemului → Japoneză, apoi repornește.', 'err')

    def restore_locale(self):
        """After the last part of the patch is removed: put the original locale back. Playing the original (Japanese) game needs the
        Japanese locale, so the result always carries a warning."""
        bk = self.load_config().get('locale_backup')
        if not bk:
            return self._locale_result('none', '')
        info = self.locale_info()
        if not info['supported'] or not info['managed']:
            return self._locale_result('off', '')
        name = bk.get('name') or 'en-US'
        if info['configured'] == name and not info['restart_needed']:
            self.save_config(locale_backup=None)
            return self._locale_result('none', '')
        self._say('Limba sistemului revine la %s (valoarea de dinainte de patch). Windows va cere permisiunea de administrator…' % name)
        r = self.locale_backend.set(name)
        if r['rc'] == 0:
            self.save_config(locale_backup=None)
            self._say('Limba sistemului: %s (după repornire).' % name, 'ok')
            return self._locale_result('restored', 'Limba sistemului revine la %s după repornire. Atenție: cu această limbă jocul nu mai poate fi jucat, pentru că programul japonez cere locale japoneză.' % name, 'warn', True)
        log_line('restore locale failed: %s' % r)
        keep = 'Limba sistemului a rămas pe japoneză (originalul, %s, este memorat). ' % name
        if r['rc'] == UAC_CANCELLED:
            return self._locale_result('declined', keep + 'Fără permisiunea de administrator nu am putut-o readuce; o poți face din Panou de control → Regiune → Administrativ.', 'warn')
        return self._locale_result('failed', keep + 'Nu am putut-o readuce singur (cod %s); o poți face din Panou de control → Regiune → Administrativ.' % r['rc'], 'warn')

    # ---- the game must not be running
    def game_running(self):
        if not IS_WIN:
            return False
        try:
            return process_running(self._exe_name())      # a Toolhelp snapshot: a few milliseconds, no console process to start
        except Exception:
            pass                                          # unusual Windows build or policy: the slower way below
        try:
            out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq %s' % self._exe_name(), '/NH'], capture_output=True, text=True,
                                 creationflags=0x08000000, timeout=15).stdout
            return self._exe_name().lower() in out.lower()
        except (OSError, subprocess.SubprocessError):
            return False

    def kill_game(self):
        if not IS_WIN:
            return False
        try:
            subprocess.run(['taskkill', '/F', '/IM', self._exe_name()], capture_output=True, creationflags=0x08000000, timeout=15)
        except (OSError, subprocess.SubprocessError):
            return False
        time.sleep(0.6)
        return not self.game_running()

    # ---- state of each component in a game folder
    def _is_ours(self, path):
        mine = set()
        for c in self.manifest['components']:
            mine |= self._names_of(c)
        return bool(xp3_names(path) & mine)

    def check_patch_files(self, ids=None):
        """[(file, what is wrong)] for the packaged patch files that are damaged; a file that is simply missing is reported elsewhere."""
        bad = []
        for c in ([self._component(i) for i in ids] if ids else self.components()):
            src = self._src(c)
            if src is None:
                continue
            if src[0] == 'xp3':
                if c['file'].lower().endswith('.xp3'):
                    ok, why = xp3_verify(src[1])
                    if not ok:
                        bad.append((c['file'], why))
            else:
                try:
                    self._delta_header(src[1])
                except (OSError, fsn_delta.DeltaError) as e:
                    bad.append((c['delta'], str(e)))
        return bad

    def status(self, folder):
        """Per component: missing | current | outdated | foreign."""
        out = []
        for c in self.components():
            dst = Path(folder) / c['file'] if folder else None
            st = 'missing'
            if dst is not None and dst.is_file():
                src = self._src(c)
                if src is not None and src[0] == 'xp3':
                    same = dst.stat().st_size == src[1].stat().st_size and sha256(dst) == sha256(src[1])
                else:
                    same = src is not None and self._delta_current(dst, c, src[1])
                if same:
                    st = 'current'
                elif self._is_ours(dst):
                    st = 'outdated'
                else:
                    st = 'foreign'
            d = dict(c)
            d['state'] = st
            out.append(d)
        return out

    # ---- backup bookkeeping
    def _state_path(self, folder):
        return Path(folder) / BACKUP_DIR / 'state.json'

    def _load_state(self, folder):
        try:
            return json.loads(self._state_path(folder).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'backups': {}}

    def _save_state(self, folder, st):
        p = self._state_path(folder)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding='utf-8')

    # ---- file copy with progress and verification
    def _copy(self, src, dst, done, total, label):
        tmp = dst.with_name(dst.name + '.part')
        size = src.stat().st_size
        copied = 0
        with open(src, 'rb') as a, open(tmp, 'wb') as b:
            for chunk in iter(lambda: a.read(1 << 18), b''):
                b.write(chunk)
                copied += len(chunk)
                self.events.emit('progress', pct=round(100.0 * (done + copied) / max(1, total), 1), label=label)
        if sha256(tmp) != sha256(src):
            tmp.unlink()
            raise OSError('copia lui %s nu se potrivește cu originalul' % dst.name)
        os.replace(tmp, dst)

    def _say(self, msg, level='info'):
        self.events.emit('log', level=level, msg=msg)

    def _build_delta(self, c, srcpath, folder, done, total, size):
        """Makes the archive of a difference-file component in the game folder: unpack the pieces of the player's own game that it
        refers to, apply the difference, check every file against the checksum made when the patch was built, and only then move
        the finished archive into place (a failure leaves no half-written patch behind)."""
        dst = folder / c['file']
        tmp = dst.with_name(dst.name + '.part')
        try:
            data = Path(srcpath).read_bytes()

            def progress(i, n, name):
                self.events.emit('progress', pct=round(100.0 * (done + size * i / max(1, n)) / max(1, total), 1), label='%s · %s' % (c['file'], name) if name else c['file'])
            built, head = fsn_delta.build_from_delta(data, folder, progress)
            tmp.write_bytes(built)
            if not fsn_delta.archive_matches(tmp, fsn_delta.expected_entries(head)):
                raise RuntimeError('Arhiva construită pentru %s nu se potrivește cu patch-ul (ceva a mers prost la scriere). Încearcă din nou.' % c['file'])
            os.replace(tmp, dst)
        except fsn_delta.SourceMissing as e:
            raise RuntimeError('%s Folderul trebuie să conțină jocul întreg, așa cum l-ai instalat de pe disc.' % e)
        except fsn_delta.SourceMismatch as e:
            raise RuntimeError('%s Patch-ul se construiește din fișierele ORIGINALE ale jocului (versiunea japoneză de pe disc, fără alte patch-uri sau '
                               'traduceri în data.xp3, image.xp3 etc.). Reinstalează jocul curat sau folosește o copie nemodificată.' % e)
        except fsn_delta.DeltaError as e:
            raise RuntimeError('%s: %s' % (c['file'], e))
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def preflight_delta(self, folder, comps):
        """Error text (or '') when the game folder lacks an archive that a difference file needs; checked BEFORE anything is written."""
        need = set()
        for c in comps:
            src = self._src(c)
            if src is not None and src[0] == 'delta':
                try:
                    need |= set(self._delta_header(src[1]).get('sources') or [])
                except (OSError, fsn_delta.DeltaError):
                    pass
        miss = sorted(n for n in need if not (Path(folder) / n).is_file())
        if miss:
            return 'Din folderul jocului lipsesc: %s. Patch-ul se construiește din fișierele jocului tău, deci jocul trebuie să fie întreg.' % ', '.join(miss)
        return ''

    # ---- install
    def install(self, folder, ids):
        folder = Path(folder)
        chk = self.check_game(folder)
        if not chk['ok']:
            raise RuntimeError(chk['reason'])
        if self.game_running():
            raise RuntimeError('%s rulează acum (sau o copie blocată a rămas în memorie). Închide-l și încearcă din nou.' % self._exe_name())
        ids = self.expand(ids)
        if not ids:
            raise RuntimeError('Nu ai ales nimic de instalat.')
        wanted = set(ids)
        ids = self.with_requires(ids)
        comps = [self._component(i) for i in ids]
        added = [c['title'] for c in comps if c['id'] not in wanted]
        if added:
            self._say('Ce ai ales are nevoie și de: %s. Le instalez și pe acestea.' % ', '.join(added))
        for c in comps:
            if self._src(c) is None:
                raise RuntimeError('%s lipsește din program.' % c['file'])
        for name, why in self.check_patch_files([c['id'] for c in comps]):   # damaged on its way here (Drive, USB stick, download) = garbled text in the game
            raise RuntimeError('Fișierul %s din program este deteriorat (%s). Copiază sau descarcă din nou programul de pe sursa originală și încearcă iar.' % (name, why))
        why = self.preflight_delta(folder, comps)
        if why:
            raise RuntimeError(why)
        self._say('Folder verificat: %s' % folder)
        for n in chk['notes']:
            self._say(n, 'warn')
        sizes = {c['id']: c['size'] for c in self.components()}
        total = sum(max(1, sizes.get(c['id'], 0)) for c in comps)
        done = 0
        state = self._load_state(folder)
        for c in comps:
            f = c['file']
            kind, src = self._src(c)
            dst = folder / f
            size = max(1, sizes.get(c['id'], 0))
            if dst.is_file():
                if kind == 'xp3':
                    same = dst.stat().st_size == src.stat().st_size and sha256(dst) == sha256(src)
                else:
                    same = self._delta_current(dst, c, src)
                if same:
                    self._say('%s este deja la zi.' % f)
                    done += size
                    self.events.emit('progress', pct=round(100.0 * done / max(1, total), 1), label=f)
                    continue
                if self._is_ours(dst):
                    self._say('%s: versiune mai veche a patch-ului, se înlocuiește.' % f)
                else:
                    bdir = folder / BACKUP_DIR
                    bdir.mkdir(exist_ok=True)
                    keep = bdir / (f + '.orig')
                    if not keep.exists():
                        shutil.copy2(dst, keep)
                    state['backups'][f] = f + '.orig'
                    self._save_state(folder, state)
                    self._say('%s exista deja (nu e al nostru): copie de siguranță în %s.' % (f, BACKUP_DIR), 'warn')
            if kind == 'xp3':
                self._say('Se copiază %s (%s) …' % (f, human(size)))
                self._copy(src, dst, done, total, f)
            else:
                self._say('Se construiește %s din fișierele jocului tău (%s) …' % (f, human(size)))
                self._build_delta(c, src, folder, done, total, size)
            done += size
            self._say('%s instalat.' % f, 'ok')
        self.save_config(game=str(folder))
        self.events.emit('progress', pct=100, label='')
        self._say('Gata. Pornește jocul și alege un joc NOU%s.' % (' (prologul, apoi traseul Fate)' if any(c['id'] == 'saber' for c in comps) else ' ca să vezi prologul în română'), 'ok')

    # ---- uninstall
    def uninstall(self, folder, ids):
        folder = Path(folder)
        chk = self.check_game(folder)
        if not chk['ok']:
            raise RuntimeError(chk['reason'])
        if self.game_running():
            raise RuntimeError('%s rulează acum (sau o copie blocată a rămas în memorie). Închide-l și încearcă din nou.' % self._exe_name())
        ids = self.expand(ids)
        if not ids:
            raise RuntimeError('Nu ai ales nimic de eliminat.')
        for i in self.with_dependents(ids):         # what needs a removed file would stay in the game and be ignored: take it away too
            if i not in ids and (folder / self._component(i)['file']).is_file():
                self._say('%s nu mai poate funcționa fără ce elimini: îl elimin și pe acesta.' % self._component(i)['title'])
                ids.append(i)
        comps = [self._component(i) for i in self._in_manifest_order(ids)]
        state = self._load_state(folder)
        bdir = folder / BACKUP_DIR
        n = 0
        for c in comps:
            f = c['file']
            dst = folder / f
            n += 1
            self.events.emit('progress', pct=round(100.0 * (n - 0.5) / len(comps), 1), label=f)
            if dst.is_file():
                srcc = self._src(c)
                if srcc is not None and srcc[0] == 'xp3':
                    same = dst.stat().st_size == srcc[1].stat().st_size and sha256(dst) == sha256(srcc[1])
                else:
                    same = srcc is not None and self._delta_current(dst, c, srcc[1])
                ours = same or self._is_ours(dst)
                if ours:
                    dst.unlink()
                    self._say('%s eliminat.' % f, 'ok')
                else:
                    self._say('%s nu pare să fie al nostru: l-am lăsat neatins.' % f, 'warn')
                    continue
            else:
                self._say('%s nu era instalat.' % f)
            kept = state['backups'].get(f)
            if kept and (bdir / kept).is_file():
                shutil.copy2(bdir / kept, dst)
                (bdir / kept).unlink()
                del state['backups'][f]
                self._say('%s: fișierul vechi a fost pus la loc.' % f, 'ok')
        if state['backups']:
            self._save_state(folder, state)
        else:
            try:
                self._state_path(folder).unlink()
            except OSError:
                pass
            try:
                bdir.rmdir()
            except OSError:
                pass
        self.events.emit('progress', pct=100, label='')
        self._say('Gata. Jocul este din nou cel original în ce privește aceste fișiere.', 'ok')

    # ---- run a job in the background so the window stays alive
    def run_job(self, kind, folder, ids):
        with self._gate:
            if self.busy:
                return {'started': False, 'error': 'O operație este deja în curs.'}
            if self.restart_busy:
                return {'started': False, 'error': 'Launcherul repornește chiar acum. Încearcă din nou în câteva secunde.'}
            self.busy = True
        self.events.emit('start', job=kind)

        def work():
            ok, err, loc = True, '', None
            try:
                (self.install if kind == 'install' else self.uninstall)(folder, ids)
                try:  # the Windows locale follows the patch: Japanese while it is installed, the original after the last part is gone
                    if kind == 'install':
                        loc = self.ensure_japanese()
                    elif all(c['state'] == 'missing' for c in self.status(folder)):
                        loc = self.restore_locale()
                except Exception as e:  # never turns a finished install into an error
                    log_line('locale step failed: %s' % e)
            except Exception as e:  # shown in the window, never a traceback
                ok, err = False, str(e)
                self._say(err, 'error')
            finally:
                self.busy = False
                self.events.emit('done', job=kind, ok=ok, error=err, locale=loc)

        threading.Thread(target=work, daemon=True).start()
        return {'started': True}

    # ---- music: the player's own bgm.xp3 (title theme), cached in the user's profile
    def music_source(self, folder=None):
        """(file, info) of the title track: a file dropped in assets/ wins, otherwise the game's own bgm.xp3 (unpacked once into the
        profile cache). (None, {'source': 'none'}) when there is no music. info: source, mime, title/artist, loop_start/loop_length."""
        m = self.manifest.get('music', {})
        if not self.media_allowed():                    # no permission for copyrighted material: no music at all, not even the game's own
            return None, {'source': 'none'}
        # 0. the track of launcher_extras.xp3 (downloaded with the permission)
        ex = self.extras_path()
        if ex is not None:
            try:
                ogg = xp3_read(ex, 'bgm.ogg')
                if ogg and ogg[:4] == b'OggS':
                    cache = config_dir() / 'cache'
                    cache.mkdir(parents=True, exist_ok=True)
                    cf = cache / 'bgm_extras.ogg'
                    if not cf.is_file() or cf.stat().st_size != len(ogg):
                        cf.write_bytes(ogg)
                    res = {'source': 'file', 'mime': 'audio/ogg'}
                    try:
                        meta = json.loads(xp3_read(ex, 'bgm.json').decode('utf-8'))
                        res.update({k: str(meta[k]) for k in ('title', 'artist') if k in meta})
                    except (AttributeError, OSError, ValueError, UnicodeError):
                        pass
                    return cf, res
            except (OSError, zlib.error, struct.error):
                pass
        # 1. a track the user dropped in the program folder (assets/bgm.ogg|mp3)
        for name, mime in (('bgm.ogg', 'audio/ogg'), ('bgm.m4a', 'audio/mp4'), ('bgm.mp3', 'audio/mpeg')):
            p = HERE / 'assets' / name
            if p.is_file():
                res = {'source': 'file', 'mime': mime}
                try:  # optional credit line: assets/bgm.json {"title": ..., "artist": ...}
                    meta = json.loads((HERE / 'assets' / 'bgm.json').read_text(encoding='utf-8'))
                    res.update({k: str(meta[k]) for k in ('title', 'artist') if k in meta})
                except (OSError, ValueError):
                    pass
                return p, res
        # 2. the title theme of the installed game
        if folder:
            arc = Path(folder) / m.get('archive', 'bgm.xp3')
            storage = m.get('storage', 'bgm45.ogg')
            cache = config_dir() / 'cache'
            cf, sf = cache / storage, cache / (storage + '.sli')
            try:
                if not cf.is_file() and arc.is_file():
                    ogg = xp3_read(arc, storage)
                    if ogg and ogg[:4] == b'OggS':
                        cache.mkdir(parents=True, exist_ok=True)
                        cf.write_bytes(ogg)
                        sli = xp3_read(arc, storage + '.sli')
                        if sli:
                            sf.write_bytes(sli)
                if cf.is_file():
                    loop = {}
                    if sf.is_file():
                        for line in sf.read_text(errors='replace').splitlines():
                            if '=' in line:
                                k, v = line.split('=', 1)
                                if v.strip().isdigit():
                                    loop[k.strip()] = int(v)
                    return cf, {'source': 'game', 'mime': 'audio/ogg', 'loop_start': loop.get('LoopStart'), 'loop_length': loop.get('LoopLength')}
            except (OSError, zlib.error, struct.error):
                pass
        return None, {'source': 'none'}

    def music(self, folder=None):
        """The same, with the track itself as base64 (the old way; the window now fetches the bytes from /music instead)."""
        p, info = self.music_source(folder)
        if p is None:
            return info
        try:
            return dict(info, b64=base64.b64encode(p.read_bytes()).decode('ascii'))
        except OSError:
            return {'source': 'none'}

    def play_game(self, folder):
        """Starts the game detached from this program (closing the launcher does not touch it)."""
        exe = next((p for p in Path(folder).iterdir() if p.name.lower() == self._exe_name().lower()), None)
        if exe is None:
            raise RuntimeError('Nu găsesc %s.' % self._exe_name())
        if os.environ.get('FSN_TEST_NO_LAUNCH'):  # tests: pretend
            return
        if not IS_WIN:
            raise RuntimeError('Pornirea jocului merge doar pe Windows.')
        proc = subprocess.Popen([str(exe)], cwd=str(folder), creationflags=0x00000008)
        rc = None
        for _ in range(8):  # a game that dies at once (missing file, blocked by antivirus) is reported instead of "closing the launcher"
            time.sleep(0.15)
            rc = proc.poll()
            if rc is not None:
                break
        if rc not in (None, 0):
            raise RuntimeError('Jocul s-a oprit imediat (cod %s). Fișierele jocului sunt complete? Rulează CHECK_THIS_PC.bat pentru detalii.' % rc)


# ---------------------------------------------------------------- the API the page calls (pywebview js_api / local server)
class Api:
    # Every attribute that is not a method starts with "_": pywebview publishes the public attributes of this object to the page.
    def __init__(self, core=None):
        self._core = core or Core()
        self._window = None
        self._last_ping = None
        self._closing = False

    def info(self):
        c = self._core
        return {'title': c.manifest['title'], 'version': c.manifest['version'], 'components': c.components(), 'options': c.options(),
                'art': c.art_state()['art'], 'art_v': c.art_state()['v'], 'changelog': c.changelog(), 'music_muted': bool(c.load_config().get('music_muted', False)),
                'close_on_play': bool(c.load_config().get('close_on_play', True)), 'locale': c.locale_info(), 'intro': c.intro_state(),
                'media': c.media_state(), 'links': c.links(), 'volume': c.volume(), 'lang': c.lang(), 'langs': LANGS, 'updates': c.updates_on(), 'auto_restart': c.auto_restart_on()}

    def detect_game(self):
        g, why = self._core.find_game_ex()
        if g:
            res = self.select_game(g)
            res['found'] = why
            return res
        return {'ok': False, 'folder': '', 'reason': 'Nu am găsit jocul singur. Apasă Browse… sau scrie calea folderului.', 'notes': [], 'components': [], 'options': [], 'running': False}

    def select_game(self, folder):
        folder = (folder or '').strip().strip('"')
        chk = self._core.check_game(folder)
        chk['components'] = self._core.status(folder) if chk['ok'] else []
        chk['options'] = self._core.options(folder) if chk['ok'] else []
        chk['running'] = self._core.game_running() if chk['ok'] else False
        if chk['ok']:
            self._core.save_config(game=str(folder))
        return chk

    def pick_folder(self):
        """Opens the native folder dialog; returns the check of the chosen folder, or None if cancelled."""
        path = None
        if self._window is not None:
            import webview
            kind = getattr(getattr(webview, 'FileDialog', None), 'FOLDER', None) or getattr(webview, 'FOLDER_DIALOG', None)
            res = self._window.create_file_dialog(kind)
            path = res[0] if res else None
        else:
            try:
                import tkinter
                from tkinter import filedialog
                root = tkinter.Tk()
                root.withdraw()
                root.attributes('-topmost', True)
                path = filedialog.askdirectory(title='Folderul jocului (cel cu Fate.exe)') or None
                root.destroy()
            except Exception:
                # no dialog available in this mode: the page falls back to the editable path field
                return {'ok': False, 'folder': '', 'reason': 'Nu pot deschide fereastra de alegere aici. Scrie sau lipește calea folderului în câmp și apasă Enter.',
                        'notes': [], 'components': [], 'options': [], 'running': False, 'no_dialog': True}
        return self.select_game(path) if path else None

    def install(self, folder, ids):
        return self._core.run_job('install', folder, ids)

    def uninstall(self, folder, ids):
        return self._core.run_job('uninstall', folder, ids)

    def events(self, since=0):
        return self._core.events.since(int(since))

    def kill_game(self):
        return self._core.kill_game()

    def locale_state(self):
        return self._core.locale_info()

    def set_japanese_locale(self):
        """The button for the case the automatic change was refused or failed: same step, asked again."""
        c = self._core
        res = c.ensure_japanese()
        res['info'] = c.locale_info()
        return res

    def restart_pc(self):
        """Restarts Windows in 30 seconds (the page asks twice first). 'shutdown /a' cancels it."""
        if not IS_WIN:
            return False
        subprocess.run(['shutdown', '/r', '/t', '30', '/c', 'FSN Romanian Patch: repornire pentru limba sistemului. Anulare: shutdown /a'],
                       capture_output=True, creationflags=0x08000000)
        return True

    def open_region_settings(self):
        if IS_WIN:
            try:
                os.startfile('intl.cpl')
            except OSError:
                return False
        return IS_WIN

    def play(self, folder, force=False):
        """Starts the game. 'close' tells the page whether to shut the launcher down afterwards (frees its memory for the game).
        Without the Japanese locale the game shows broken text: the first call only warns, the page may call again with force."""
        try:
            if not force:
                li = self._core.locale_info()
                if li['supported'] and li['managed'] and li['state'] != 'japanese':
                    return {'ok': False, 'locale_warning': True, 'locale': li,
                            'error': ('Limba japoneză a fost setată, dar calculatorul nu a fost repornit încă: jocul ar arăta text stricat. Repornește întâi.'
                                      if li['state'] == 'pending' else
                                      'Limba sistemului este %s, iar jocul cere japoneză: textul ar apărea stricat. Apasă „Setează limba japoneză” (sau Play încă o dată, ca să pornesc oricum).' % li['live'])}
            self._core.play_game(folder)
            return {'ok': True, 'close': bool(self._core.load_config().get('close_on_play', True))}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def set_close_on_play(self, value):
        self._core.save_config(close_on_play=bool(value))
        return True

    def music(self, folder=None):
        return self._core.music(folder)

    def art_state(self):
        return self._core.art_state()

    def music_meta(self, folder=None):
        """What the window needs to play the title track; the bytes come from GET /music (no base64 through JSON, no byte loop in the page)."""
        p, info = self._core.music_source(folder)
        if p is None:
            return info
        try:
            return dict(info, size=p.stat().st_size)
        except OSError:
            return {'source': 'none'}

    def set_intro(self, value):
        self._core.save_config(intro=bool(value))
        return True

    # -- the promotional clips (PV / CV)
    def media_info(self):
        return self._core.media_state()

    def media_allow(self):
        return self._core.media_allow()

    def media_deny(self):
        return self._core.media_deny()

    def media_cancel(self):
        return self._core.media_cancel()

    def media_remove(self):
        return self._core.media_remove()

    def media_clean_stale(self):
        return self._core.media_clean_stale()

    def reset_choices(self):
        return self._core.reset_choices()

    # -- updates
    def update_check(self):
        self._core.update_check()
        return self._core.update_state()

    def update_apply(self):
        return self._core.update_apply(done=lambda ok: self.close())

    def update_page(self):
        return self._core.update_page()

    def restart(self):
        return self._core.restart_self(done=lambda ok: self.close())

    def set_updates(self, on):
        return self._core.set_updates(bool(on))

    # -- settings window: music volume, language, links
    def set_volume(self, value):
        return self._core.set_volume(value)

    def set_lang(self, code):
        return self._core.set_lang(code)

    def open_link(self, key):
        return self._core.open_link(key)

    def reject_terms(self):
        """The person did not accept the terms: nothing is saved and the launcher closes."""
        log_line('terms rejected: closing')
        self.close()
        return True

    def intro_info(self):
        """The intro settings and the videos there are right now (the page asks again before it replays the intro)."""
        return self._core.intro_state()

    def intro_pick(self, exclude=None):
        """Which intro video to play now: a random one (not the last one played), skipping `exclude`."""
        ex = [str(x) for x in (exclude if isinstance(exclude, list) else [])][:MAX_INTRO_VIDEOS]
        name = self._core.pick_intro_video(ex)
        yt = self._core.youtube_info(name)
        return {'name': name, 'count': len(self._core.intro_labels()), 'kind': 'yt' if yt else 'file',
                'title': yt['title'] if yt else '', 'by': yt['by'] if yt else ''}

    def ack_notice(self):
        self._core.save_config(notice_ok=NOTICE_VERSION)
        return True

    def client_log(self, msg):
        """A line from the page for launcher.log (e.g. 'intro video could not be played')."""
        log_line('page: ' + str(msg)[:300])
        return True

    def set_muted(self, muted):
        self._core.save_config(music_muted=bool(muted))
        return True

    def ping(self):
        if not self._closing:                    # a ping that arrives after close() must not cancel the closing
            self._last_ping = time.time()
        return True

    def minimize(self):
        if self._window is not None:
            self._window.minimize()

    def close(self):
        if self._window is not None:
            self._window.destroy()
        else:
            self._closing = True
            self._last_ping = -1


# ---------------------------------------------------------------- the local server (127.0.0.1 only, random token) used by both window kinds
def make_server(api):
    """Serves ui/ and assets/ and answers POST /api/<method>. The page can reach the back end only with the token that is in the
    address (#t=...). Returns (server, token)."""
    import http.server
    import secrets
    import socketserver

    token = secrets.token_urlsafe(16)
    root = ui_dir()
    # the same files the window would load, plus the fonts/images in assets/ (served under /assets/)
    mime = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.png': 'image/png', '.jpg': 'image/jpeg',
            '.ttf': 'font/ttf', '.otf': 'font/otf', '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.ogg': 'audio/ogg', '.m4a': 'audio/mp4', '.mp3': 'audio/mpeg', '.json': 'application/json', '.ico': 'image/x-icon',
            '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.webm': 'video/webm', '.ogv': 'video/ogg', '.mov': 'video/quicktime', '.mkv': 'video/x-matroska', '.webp': 'image/webp', '.jpeg': 'image/jpeg'}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'   # keep-alive: the page's fonts and images do not each open a new connection
        timeout = 30

        def log_message(self, *a):
            pass

        def _host_ok(self):
            return self.headers.get('Host', '').split(':')[0] in ('127.0.0.1', 'localhost')

        def do_GET(self):
            if not self._host_ok():
                self.send_error(403)
                return
            rel = self.path.split('?')[0].split('#')[0].lstrip('/') or 'index.html'
            if rel == 'music':                      # the title track as raw bytes (needs the token, like the API)
                self._music()
                return
            if rel == 'media':                      # the person's own intro video / logo (a <video> tag cannot send headers: the token is in the query)
                self._media()
                return
            base = root
            extra = None
            if rel.startswith('assets/'):
                base, rel = HERE / 'assets', posixpath.normpath(rel[len('assets/'):].replace('\\', '/'))      # "./img/x" or "img//x" must not slip past the permission check
                if rel.startswith('..') or rel.startswith('/'):
                    self.send_error(404)
                    return
                if not api._core.asset_allowed(rel):          # artwork and music only with the person's permission
                    self.send_error(404)
                    return
                if not (base / rel).is_file():
                    extra = api._core.extra_asset(rel)
            f = (base / rel).resolve()
            if extra is not None:
                body = extra
                f = Path(rel)
            elif base.resolve() not in f.parents or not f.is_file():
                self.send_error(404)
                return
            else:
                body = f.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mime.get(f.suffix.lower(), 'application/octet-stream'))
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _media(self):
            from urllib.parse import parse_qs, urlsplit
            q = parse_qs(urlsplit(self.path).query)
            import secrets as _s
            if not _s.compare_digest((q.get('t') or [''])[0], token):
                self.send_error(403)
                return
            kind = (q.get('k') or [''])[0]
            clip = None
            try:
                if kind == 'video':
                    clip = api._core.intro_clip((q.get('n') or [''])[0])        # by label from the list the launcher itself made
                elif kind == 'logo':
                    lp = api._core.intro_media('logo')
                    clip = IntroClip(lp, 0, lp.stat().st_size, lp.name) if lp is not None else None
            except OSError:
                clip = None
            size = clip.size if clip is not None else 0
            if not size:
                self.send_error(404)
                return
            start, end, code = 0, size - 1, 200
            m = re.match(r'bytes=(\d*)-(\d*)$', (self.headers.get('Range') or '').strip())      # a <video> asks for pieces (seeking, metadata first)
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:                                                                               # "the last N bytes"
                    start, end = max(0, size - int(m.group(2))), size - 1
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */%d' % size)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                code = 206
            self.send_response(code)
            self.send_header('Content-Type', mime.get(Path(clip.name).suffix.lower(), 'application/octet-stream'))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end - start + 1))
            if code == 206:
                self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                with open(clip.path, 'rb') as fh:
                    fh.seek(clip.offset + start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(262144, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except OSError:                         # the page stopped listening (the video was skipped or seeked): nothing to report
                self.close_connection = True

        def _music(self):
            if self.headers.get('X-Token') != token:
                self.send_error(403)
                return
            from urllib.parse import parse_qs, urlsplit
            folder = (parse_qs(urlsplit(self.path).query).get('f') or [''])[0] or None
            try:
                p, info = api._core.music_source(folder)
                body = p.read_bytes() if p is not None else None
            except Exception:
                body = None
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', info.get('mime', 'application/octet-stream'))
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._host_ok() or self.headers.get('X-Token') != token or not self.path.startswith('/api/'):
                self.send_error(403)
                return
            name = self.path[5:]
            try:
                n = int(self.headers.get('Content-Length', 0) or 0)
                if n < 0 or n > 1 << 20:
                    self.close_connection = True               # the body is not read: this connection cannot be used again
                    raise ValueError('cerere prea mare')
                args = json.loads(self.rfile.read(n).decode('utf-8') or '[]')
                if name.startswith('_') or not hasattr(api, name):
                    raise AttributeError(name)
                res = getattr(api, name)(*args)
                out, code = json.dumps(res, ensure_ascii=False).encode('utf-8'), 200
            except Exception as e:
                out, code = json.dumps({'error': str(e)}).encode('utf-8'), 500
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

        def handle_error(self, request, client_address):
            if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
                return                    # the window closed or reloaded in the middle of a transfer: nothing to report
            super().handle_error(request, client_address)

    srv = Server(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, token


# ---------------------------------------------------------------- window 1: pywebview (own frameless window, uses the system WebView2)
def window_size():
    wa = screen_work_area()
    return fit_window(wa['w'], wa['h']) if wa else DESIGN


def run_webview(api):
    import webview
    srv, token = make_server(api)
    url = 'http://127.0.0.1:%d/index.html?app=1#t=%s' % (srv.server_address[1], token)
    # the intro video has sound and starts by itself: WebView2 must not insist on a click first
    os.environ.setdefault('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '--autoplay-policy=no-user-gesture-required')
    w, h = window_size()
    log_line('window: pywebview %dx%d' % (w, h))
    try:
        window = webview.create_window(APP_NAME, url=url, js_api=api, width=w, height=h, resizable=False,
                                       frameless=True, easy_drag=False, background_color='#0c2150')
        api._window = window
        kw = {'debug': False}
        if IS_WIN:
            kw['gui'] = 'edgechromium'  # never the old Internet Explorer engine: it would show a broken page
            # a folder that is always writable (a locked-down school PC may not let programs write to the profile)
            kw['storage_path'] = str(Path(tempfile.gettempdir()) / 'FSN-RO-Patch-webview')
        try:
            webview.start(**kw)
        except TypeError:  # an older pywebview without storage_path
            kw.pop('storage_path', None)
            webview.start(**kw)
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- window 2: Edge/Chrome "app" window on the same server
def run_browser(api):
    import webbrowser

    srv, token = make_server(api)
    url = 'http://127.0.0.1:%d/index.html#t=%s' % (srv.server_address[1], token)
    proc = None
    if '--no-open' not in sys.argv:
        b = browser_exe()
        if b:
            w, h = window_size()
            prof = config_dir() / 'browser-profile'
            log_line('window: %s app window %dx%d' % (b[0], w, h))
            try:
                proc = subprocess.Popen([b[1], '--app=' + url, '--window-size=%d,%d' % (w + 16, h + 40), '--user-data-dir=' + str(prof), '--no-first-run'])
            except OSError as e:
                log_line('could not start %s: %s' % (b[0], e))
        if proc is None:
            log_line('window: default browser tab')
            webbrowser.open(url)
    print('Launcher: %s' % url)
    # leave when the window stops sending pings (it closed) or asks to close
    start = time.time()
    while True:
        time.sleep(1)
        lp = api._last_ping
        if lp == -1 or (lp and time.time() - lp > 15) or (not lp and time.time() - start > 120 and '--no-open' not in sys.argv):
            break
    srv.shutdown()
    if proc is not None and proc.poll() is None:  # the window that this program opened goes away with it
        try:
            proc.terminate()
        except OSError:
            pass


# ---------------------------------------------------------------- "is this computer ready?" report (--check)
def selfcheck(core=None):
    """List of (level, label, text); level is ok / warn / fail / info. Written to be read by a person, never raises."""
    core = core or Core()
    rows = []

    def add(level, label, text):
        rows.append((level, label, text))

    def section(title):
        rows.append(('head', title, ''))

    def safe(fn, default=None):
        try:
            return fn()
        except Exception as e:  # a report must survive anything
            add('warn', 'check failed', '%s' % e)
            return default

    exe = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve()
    section('Program')
    add('info', 'Launcher', '%s v%s' % (APP_NAME, core.manifest.get('version', '?')))
    add('info', 'Program file', str(exe))
    d = drive_info(exe)
    free = ('%.1f GB free' % (d['free'] / 1e9)) if d['free'] is not None else 'free space unknown'
    add('info', 'Runs from', '%s  (%s, %s, %s)' % (d['drive'] or '?', d['type'] or 'type unknown', d['fs'] or 'file system unknown', free))
    if 'removable' in d['type']:
        add('info', 'USB stick', 'The first start from a USB stick is slower (the program unpacks itself into the Temp folder). Wait a few seconds.')
    if IS_WIN and getattr(sys, 'frozen', False):
        try:
            with open(str(exe) + ':Zone.Identifier', encoding='utf-8', errors='replace') as f:
                zone = f.read().strip().splitlines()
            add('warn', 'Downloaded-file mark', 'The .exe carries "came from the Internet" (%s). Windows SmartScreen may show a blue "protected your PC" box: choose More info -> Run anyway.' % (zone[1] if len(zone) > 1 else zone))
        except OSError:
            add('ok', 'Downloaded-file mark', 'none (no SmartScreen warning expected)')
    try:
        t = Path(tempfile.gettempdir()) / ('fsn_check_%d.tmp' % os.getpid())
        t.write_text('x')
        t.unlink()
        add('ok', 'Temp folder', 'writable (%s)' % tempfile.gettempdir())
    except OSError as e:
        add('fail', 'Temp folder', 'NOT writable (%s): the .exe cannot unpack itself. Use INSTALL.bat instead.' % e)
    music = HERE / 'assets' / 'bgm.ogg'
    add('ok' if music.is_file() else 'warn', 'Background music', ('bundled (%s)' % human(music.stat().st_size)) if music.is_file() else 'not bundled: the launcher will use the game\'s own title theme')
    comps = core.components()
    miss = [c['file'] for c in comps if not c['available']]
    add('fail' if miss else 'ok', 'Patch files inside', ('MISSING: ' + ', '.join(miss)) if miss else ', '.join('%s (%s)' % (c['file'], c['size_text']) for c in comps))
    if not miss:
        bad = safe(core.check_patch_files, [])
        add('fail' if bad else 'ok', 'Patch files intact', ('DAMAGED: ' + '; '.join('%s - %s' % b for b in bad) + ' (copy the program again from the original source)') if bad
            else 'checksums match (nothing was damaged by Drive, a download or a USB stick)')

    section('This computer')
    add('info', 'Windows', '%s, %s' % (platform.platform(), platform.machine()))
    if IS_WIN:
        net = safe(dotnet_release)
        if net:
            add('ok' if net[1] >= 394802 else 'warn', '.NET Framework', '%s (build %d)' % net)
        else:
            add('warn', '.NET Framework', '4.x not found: the launcher window (pywebview) may not start; the Edge/Chrome window or INSTALL.bat still work.')
        wv = safe(webview2_version)
        add('ok' if wv else 'warn', 'WebView2 runtime', wv or 'NOT installed: the launcher opens in an Edge/Chrome app window instead (works the same).')
        b = safe(browser_exe)
        add('ok' if b else ('info' if wv else 'fail'), 'Edge / Chrome', ('%s: %s' % b) if b else ('not found' + ('' if wv else ': no way to draw the window. Use INSTALL.bat.')))
        modes = {'webview': 'own launcher window (WebView2)', 'edge-app': 'Edge app window', 'chrome-app': 'Chrome app window', 'browser': 'tab in the default browser'}
        add('info', 'Window that will be used', modes.get(window_mode(), window_mode()))
        wa = safe(screen_work_area)
        if wa:
            w, h = fit_window(wa['w'], wa['h'])
            add('info', 'Screen', '%dx%d, scaling %d%%, usable area %dx%d -> launcher window %dx%d%s' % (wa['screen'][0], wa['screen'][1], round(wa['scale'] * 100), wa['w'], wa['h'], w, h, '' if (w, h) == DESIGN else ' (reduced to fit)'))
        arial = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'arial.ttf'
        add('ok' if arial.is_file() else 'fail', 'Arial font', 'installed (the Romanian text in the game uses it)' if arial.is_file() else 'NOT found: the game would show boxes instead of ă â î ș ț')
        d3d = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32' / 'd3d9.dll'
        add('ok' if d3d.is_file() else 'warn', 'DirectX 9 (d3d9.dll)', 'found' if d3d.is_file() else 'not found: the game may not start')
        li = core.locale_info()
        if li['supported']:
            lv = {'japanese': 'ok', 'pending': 'warn', 'other': 'warn'}[li['state']]
            txt = {'japanese': 'Japanese (%s): the game can show its text' % li['live'],
                   'pending': 'set to %s but Windows has not been restarted yet (running: %s)' % (li['configured'], li['live']),
                   'other': 'NOT Japanese (%s): the game needs Japanese here. The launcher switches it when the patch is installed (Windows asks for permission once; a restart follows)' % li['live']}[li['state']]
            add(lv, 'System locale (non-Unicode programs)', txt)
            if li['utf8']:
                add('warn', 'UTF-8 option', 'Windows option "Use Unicode UTF-8 for worldwide language support" is ON: it overrides the Japanese locale. Turn it off in Region -> Administrative.')
            if li['original']:
                add('info', 'Locale before the patch', '%s (restored when the patch is removed)' % li['original'])
        import locale
        safe(lambda: add('info', 'Regional settings', 'ANSI code page %s, locale %s' % (locale.getpreferredencoding(False), locale.getlocale()[0] or 'default')))
    else:
        add('info', 'Note', 'not Windows: only the file checks below are meaningful')

    section('Game')
    folder, why = core.find_game_ex()
    if not folder:
        add('fail', 'Game folder', 'NOT found. Put the game folder (the one with Fate.exe) next to the Translation folder, e.g.  FSN Project\\Fate／stay night  and  FSN Project\\Translation, or choose it with Browse… in the launcher.')
        return rows
    add('ok', 'Game folder', '%s  (%s)' % (folder, why))
    chk = core.check_game(folder)
    add('ok', 'Fate.exe', 'found')
    gd = drive_info(folder)
    if gd['drive'] and gd['drive'] != d['drive']:
        add('info', 'Game is on', '%s  (%s, %s)' % (gd['drive'], gd['type'] or 'type unknown', gd['fs'] or 'file system unknown'))
    add({'verified': 'ok', 'present': 'info'}.get(chk['data'], 'warn'), 'data.xp3',
        {'verified': 'identical to the one the translation was made for (md5 matches)', 'different': 'DIFFERENT from the one the translation was made for (other edition or damaged copy)',
         'present': 'present', 'missing': 'MISSING'}[chk['data']])
    fl = chk.get('files')
    if fl:
        if fl['missing']:
            add('fail', 'Game files', '%d of %d files MISSING: %s (an unfinished copy?)' % (len(fl['missing']), fl['checked'], ', '.join(fl['missing'])))
        if fl['different']:
            add('warn', 'File sizes', '%d files differ in size: %s' % (len(fl['different']), ', '.join(fl['different'])))
        if not fl['missing'] and not fl['different']:
            add('ok', 'Game files', 'all %d files present, sizes match' % fl['checked'])
    try:
        t = Path(folder) / ('.fsn_write_test_%d' % os.getpid())
        t.write_text('x')
        t.unlink()
        add('ok', 'Game folder writable', 'yes (the patch can be installed)')
    except OSError as e:
        add('fail', 'Game folder writable', 'NO (%s): the patch cannot be installed here. Copy the game to a folder you may write to (e.g. Desktop or a USB stick).' % e)
    st = safe(lambda: core.status(folder), [])
    names = {'missing': 'not installed', 'current': 'installed, up to date', 'outdated': 'installed, OLD version', 'foreign': 'a different file with that name'}
    add('info', 'Patch status', '; '.join('%s: %s' % (c['file'], names.get(c['state'], c['state'])) for c in st) or 'unknown')
    for o in safe(lambda: core.options(folder), []):
        if o.get('state') == 'inactive':
            add('warn', 'Installed but not working', '%s is in the game, but the game ignores it without: %s. Open the launcher and press Install.' % (o['title'], ' + '.join(o.get('needs') or [])))
    add('warn' if core.game_running() else 'ok', 'Game running now', 'YES: close it before installing' if core.game_running() else 'no')
    return rows


def format_report(rows):
    bad = sum(1 for r in rows if r[0] == 'fail')
    warn = sum(1 for r in rows if r[0] == 'warn')
    verdict = 'PROBLEMS FOUND (%d)' % bad if bad else ('OK, with %d thing(s) to look at' % warn if warn else 'ALL GOOD')
    out = ['FSN Romanian Patch - check of this computer', time.strftime('%Y-%m-%d %H:%M'), '', 'Result: ' + verdict, '']
    tag = {'ok': '[ ok ]', 'warn': '[WARN]', 'fail': '[FAIL]', 'info': '[ .. ]'}
    for level, label, text in rows:
        if level == 'head':
            out += ['', '--- %s ---' % label]
        else:
            out.append('%s %s: %s' % (tag.get(level, '[ .. ]'), label, text))
    try:
        lines = (config_dir() / 'launcher.log').read_text(encoding='utf-8').strip().splitlines()[-8:]
        if lines:
            out += ['', '--- Last launcher start-up notes ---'] + lines
    except OSError:
        pass
    out += ['', 'Send this file to whoever helps you with the patch (it contains no passwords; it does contain folder names).', '']
    return '\r\n'.join(out)


def run_check():
    text = format_report(selfcheck())
    target = None
    for d in (program_dir(), Path(tempfile.gettempdir())):
        try:
            f = d / 'FSN_launcher_check.txt'
            f.write_text(text, encoding='utf-8-sig')
            target = f
            break
        except OSError:
            continue
    print(text)
    if target is not None:
        print('Report saved: %s' % target)
        if IS_WIN and '--no-open' not in sys.argv:
            try:
                os.startfile(str(target))
            except OSError:
                pass
    return 0


# ---------------------------------------------------------------- command line (for tests)
def cli(argv):
    core = Core()
    cmd = argv[0] if argv else 'status'
    folder = argv[1] if len(argv) > 1 else core.find_game()
    ids = argv[2:] or [c['id'] for c in core.manifest['components']]
    if cmd == 'status':
        print(json.dumps({'check': core.check_game(folder), 'components': core.status(folder)}, ensure_ascii=False, indent=1))
        return 0
    if cmd in ('install', 'uninstall'):
        job = core.run_job(cmd, folder, ids)
        while core.busy or not any(e['kind'] == 'done' for e in core.events.since(0)):
            time.sleep(0.05)
        for e in core.events.since(0):
            if e['kind'] == 'log':
                print('[%s] %s %s' % (e['t'], e['level'].upper().ljust(5), e['msg']))
        return 0 if core.events.since(0)[-1].get('ok') else 1
    print(__doc__)
    return 2


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    args = [a for a in sys.argv[1:]]
    if args and args[0] == '--cli':
        return cli(args[1:])
    if '--check' in args:
        return run_check()
    api = Api()
    try:
        api._core.check_fresh_install()
        api._core.update_cleanup()
    except Exception as e:      # never stops the start
        log_line('install check: %s' % e)
    if '--browser' not in args:
        if IS_WIN and not webview2_version():
            log_line('WebView2 runtime not found: using the Edge/Chrome app window')
        else:
            try:
                import webview  # noqa: F401
                run_webview(api)
                return 0
            except ImportError:
                log_line('pywebview is not installed: using the browser window')
            except Exception as e:  # pythonnet / .NET problem, WebView2 refused to start ...
                log_line('pywebview did not start (%s): using the browser window' % e)
                print('pywebview nu a pornit (%s); folosesc modul browser.' % e)
    run_browser(api)
    return 0


if __name__ == '__main__':
    sys.exit(main())
