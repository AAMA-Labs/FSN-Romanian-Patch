#!/usr/bin/env python3
"""make_changelog.py [out_folder] - writes CHANGELOG.txt (UTF-8 with BOM, opens correctly in Notepad) from patch_files\\changelog.json."""
import json, sys
from pathlib import Path

here = Path(__file__).resolve().parent
out = Path(sys.argv[1]) if len(sys.argv) > 1 else here
data = json.loads((here / 'patch_files' / 'changelog.json').read_text(encoding='utf-8'))
man = json.loads((here / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))
lines = [man.get('title', 'Patch'), '=' * len(man.get('title', 'Patch')), '', 'NOTE DE VERSIUNE', '']
for v in data:
    head = 'v%s  (%s)' % (v['version'], v['date'])
    lines += [head, '-' * len(head)] + ['  * ' + i for i in v['items']] + ['']
out.mkdir(parents=True, exist_ok=True)
(out / 'CHANGELOG.txt').write_bytes(('\r\n'.join(lines)).encode('utf-8-sig'))
print('wrote', out / 'CHANGELOG.txt')
