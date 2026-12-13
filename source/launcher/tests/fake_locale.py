"""A pretend Windows locale for the tests (the real one reads the registry and starts PowerShell)."""
import json
from pathlib import Path

NAMES = {'ja-JP': (0x411, 932), 'en-US': (0x409, 1252), 'ro-RO': (0x418, 1250)}


class FakeLocale:
    """live = what the running Windows uses, cfg = what is stored for the next start; restart() makes live follow cfg.
    uac: 0 = the change works, 1223 = the user refused the permission box, anything else = failure."""

    def __init__(self, name='en-US', uac=0, utf8=False):
        self.live = self.cfg = name
        self.uac, self.calls, self.utf8 = uac, [], utf8

    def read(self):
        l, c = NAMES[self.live], NAMES[self.cfg]
        return {'live_lcid': l[0], 'live_acp': l[1], 'live_name': self.live, 'cfg_lcid': c[0], 'cfg_acp': 65001 if self.utf8 else c[1], 'cfg_name': self.cfg}

    def set(self, name):
        self.calls.append(name)
        if self.uac == 0:
            self.cfg = name
        return {'rc': self.uac, 'out': ''}

    def restart(self):
        self.live = self.cfg


class FileLocale(FakeLocale):
    """Same, but the state lives in a JSON file so a test can read it and 'restart Windows' from outside the server process."""

    def __init__(self, path):
        self.path = Path(path)

    def _st(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def _save(self, st):
        self.path.write_text(json.dumps(st), encoding='utf-8')

    def read(self):
        st = self._st()
        l, c = NAMES[st['live']], NAMES[st['cfg']]
        return {'live_lcid': l[0], 'live_acp': l[1], 'live_name': st['live'], 'cfg_lcid': c[0], 'cfg_acp': c[1], 'cfg_name': st['cfg']}

    def set(self, name):
        st = self._st()
        st.setdefault('calls', []).append(name)
        if st.get('uac', 0) == 0:
            st['cfg'] = name
        self._save(st)
        return {'rc': st.get('uac', 0), 'out': ''}
