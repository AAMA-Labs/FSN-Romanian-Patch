"""Tests of the clips that are played through YouTube's embedded player (nothing is downloaded): the list in manifest.json, the permission,
the pool of the intro, the pick, and the clean-up of the clip archives that v0.8.x downloaded.
    FSN_TOOLS=<folder with fsn_pack.py> python -m unittest tests.test_youtube"""
import json, os, re, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix='fsnyt_')
os.environ['APPDATA'] = os.path.join(TMP, 'appdata')
import installer as I

MANIFEST = json.loads((ROOT / 'patch_files' / 'manifest.json').read_text(encoding='utf-8'))


class YT(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix='t_', dir=TMP))
        (self.d / 'prog').mkdir(); (self.d / 'noassets').mkdir()
        self._env = {k: os.environ.get(k) for k in ('FSN_PROGRAM_DIR', 'FSN_INTRO_ASSETS', 'FSN_MEDIA_DIR', 'FSN_NO_YOUTUBE')}
        os.environ['FSN_PROGRAM_DIR'] = str(self.d / 'prog')
        os.environ['FSN_INTRO_ASSETS'] = str(self.d / 'noassets')
        os.environ.pop('FSN_MEDIA_DIR', None); os.environ.pop('FSN_NO_YOUTUBE', None)
        self.core = I.Core(patch=ROOT / 'patch_files', config=self.d / 'cfg' / 'config.json')
        self.core.save_config(media='on')

    def tearDown(self):
        for k, v in self._env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def vids(self, n):
        return {'videos': [{'id': 'abcdefghi%02d' % i, 'title': 'Clip %d' % i, 'by': 'ufotable'} for i in range(n)]}

    # ---- the list that ships in manifest.json
    def test_the_manifest_has_valid_unique_ids_and_no_clip_downloads(self):
        v = MANIFEST['youtube']['videos']
        self.assertGreaterEqual(len(v), 10)
        ids = [x['id'] for x in v]
        self.assertEqual(len(ids), len(set(ids)))
        for x in v:
            self.assertRegex(x['id'], r'^[A-Za-z0-9_-]{11}$'); self.assertTrue(x['title']); self.assertTrue(x['by'])
        self.assertEqual([f['name'] for f in MANIFEST['media']['files']], ['launcher_extras.xp3'])      # no 1.9 GB clip archives any more
        self.assertEqual(len(self.core.youtube_videos()), len(v))
        self.assertTrue(all(lb.startswith('yt:') for lb in self.core.intro_labels()))

    # ---- the permission is the one switch of the optional material
    def test_nothing_is_offered_without_the_permission(self):
        for choice in ('off', None):
            if choice is None:
                self.core.save_config(media=None)
            else:
                self.core.save_config(media=choice)
            self.assertEqual(self.core.youtube_videos(), [])
            self.assertEqual(self.core.intro_labels(), [])
            self.assertEqual(self.core.pick_intro_video(), '')
            s = self.core.intro_state()
            self.assertFalse(s['video']); self.assertEqual(s['videos'], []); self.assertEqual(s['youtube'], 0)
        self.assertEqual(self.core.media_state()['youtube'], len(MANIFEST['youtube']['videos']))   # the question can say how many there are

    def test_the_test_switch_turns_them_off(self):
        os.environ['FSN_NO_YOUTUBE'] = '1'
        self.assertEqual(self.core.youtube_videos(), [])
        self.assertEqual(self.core.media_state()['youtube'], 0)

    # ---- what the manifest may say
    def test_only_valid_ids_are_accepted_and_texts_are_cleaned(self):
        self.core.manifest['youtube'] = {'videos': [
            {'id': 'R9MS3Pwzrio', 'title': 'Fate <b>opening</b>\n\x07x', 'by': 'ufo\ttable'},
            {'id': 'R9MS3Pwzrio', 'title': 'a duplicate'},
            {'id': 'short'}, {'id': 'toolongtoolongid'}, {'id': '"><script>x'}, {'id': 'abc def ghi'}, {'id': '../../etc/p'},
            {'id': 12345678901}, 'R9MS3Pwzrio', None, ['x'], {'title': 'no id'},
            {'id': 'IeHShG5Bv-8', 'title': 'T' * 500, 'by': 'B' * 500}]}
        got = self.core.youtube_videos()
        ids = [v['id'] for v in got]
        self.assertIn('R9MS3Pwzrio', ids); self.assertIn('IeHShG5Bv-8', ids)
        self.assertTrue(all(re.fullmatch(r'[A-Za-z0-9_-]{11}', i) for i in ids))
        self.assertEqual(len(ids), len(set(ids)))
        for bad in ('short', 'toolongtoolongid', '"><script>x', 'abc def ghi', '../../etc/p'):
            self.assertNotIn(bad, ids)
        first = got[0]
        self.assertNotIn('<', first['title']); self.assertNotIn('\n', first['title']); self.assertNotIn('\x07', first['title']); self.assertNotIn('\t', first['by'])
        last = [v for v in got if v['id'] == 'IeHShG5Bv-8'][0]
        self.assertEqual((len(last['title']), len(last['by'])), (120, 80))

    def test_a_broken_youtube_section_is_harmless(self):
        for bad in (None, 'x', 5, [], {'videos': 'x'}, {'videos': None}, {'videos': {}}):
            self.core.manifest['youtube'] = bad
            self.assertEqual(self.core.youtube_videos(), [])
        del self.core.manifest['youtube']
        self.assertEqual(self.core.youtube_videos(), [])

    def test_the_list_has_a_ceiling(self):
        self.core.manifest['youtube'] = {'videos': [{'id': 'v%010d' % i} for i in range(I.MAX_YT_VIDEOS + 30)]}
        self.assertEqual(len(self.core.youtube_videos()), I.MAX_YT_VIDEOS)

    # ---- the pool and the pick
    def test_pick_never_repeats_and_describes_the_clip(self):
        self.core.manifest['youtube'] = self.vids(4)
        api = I.Api(self.core)
        last, seen = '', set()
        for _ in range(60):
            r = api.intro_pick()
            self.assertEqual((r['kind'], r['count'], r['by']), ('yt', 4, 'ufotable'))
            self.assertTrue(r['name'].startswith('yt:') and r['title'].startswith('Clip '))
            self.assertNotEqual(r['name'], last); last = r['name']; seen.add(last)
        self.assertEqual(len(seen), 4)
        r = api.intro_pick([x for x in seen if x != 'yt:abcdefghi01'])                     # the others could not be played
        self.assertEqual(r['name'], 'yt:abcdefghi01')
        self.assertEqual(api.intro_pick(list(seen))['name'], '')                           # nothing left: the page moves on

    def test_files_and_youtube_share_one_pool(self):
        self.core.manifest['youtube'] = self.vids(2)
        (self.d / 'prog' / 'intro.mp4').write_bytes(b'v' * 60)
        labels = self.core.intro_labels()
        self.assertEqual(labels, ['intro.mp4', 'yt:abcdefghi00', 'yt:abcdefghi01'])
        api = I.Api(self.core)
        kinds = {api.intro_pick()['kind'] for _ in range(60)}
        self.assertEqual(kinds, {'file', 'yt'})
        s = self.core.intro_state()
        self.assertTrue(s['video']); self.assertEqual(s['youtube'], 2); self.assertEqual(s['videos'], labels)

    def test_a_youtube_label_is_never_a_file(self):
        self.core.manifest['youtube'] = self.vids(1)
        self.assertIsNone(self.core.intro_clip('yt:abcdefghi00'))          # the /media route would answer 404
        self.assertIsNone(self.core.intro_video('yt:abcdefghi00'))
        self.assertEqual(self.core.youtube_info('yt:abcdefghi00')['title'], 'Clip 0')
        for bad in ('yt:zzzzzzzzzzz', 'yt:', 'abcdefghi00', None, 5, ['yt:abcdefghi00']):
            self.assertIsNone(self.core.youtube_info(bad))

    def test_no_clip_is_a_download(self):
        self.core.manifest['youtube'] = self.vids(3)
        st = self.core.media_state()
        self.assertEqual(st['need'], max(0, sum(f['size'] for f in st['files'] if not f['ready'])))
        self.assertEqual([f['name'] for f in st['files']], ['launcher_extras.xp3'])

    # ---- the archives of v0.8.x
    def _old_files(self):
        med = self.core.media_home(); med.mkdir(parents=True, exist_ok=True)
        for n, data in (('intro.xp3', b'a' * 100), ('intro2.xp3', b'b' * 50), ('intro2.xp3.part', b'c' * 10),
                        ('intro3.xp3', b'mine'), ('notes.txt', b'n'), ('my intro.mp4', b'm')):
            (med / n).write_bytes(data)
        (self.d / 'prog' / 'intro.xp3').write_bytes(b'next to the program')
        return med

    def test_old_clip_archives_are_found_and_only_those_are_removed(self):
        med = self._old_files()
        st = self.core.media_state()
        self.assertEqual(st['stale'], ['intro.xp3', 'intro2.xp3', 'intro2.xp3.part'])
        self.assertTrue(st['stale_h']); self.assertTrue(st['removable'])
        r = self.core.media_clean_stale()
        self.assertTrue(r['ok']); self.assertEqual(sorted(r['removed']), ['intro.xp3', 'intro2.xp3', 'intro2.xp3.part'])
        self.assertEqual(sorted(os.listdir(med)), ['intro3.xp3', 'my intro.mp4', 'notes.txt'])
        self.assertEqual(sorted(os.listdir(self.d / 'prog')), ['intro.xp3'])                  # a copy next to the program is never touched
        self.assertEqual(self.core.media_state()['stale'], [])
        self.assertEqual(self.core.media_clean_stale(), {'ok': True, 'removed': [], 'error': ''})

    def test_old_clips_still_play_until_they_are_deleted(self):
        med = self.core.media_home(); med.mkdir(parents=True, exist_ok=True)
        import pack_intro as PI                                                           # a real archive (the launcher reads clips out of it)
        src = self.d / 'src'; src.mkdir(); (src / 'a.mp4').write_bytes(b'v' * 300)
        try:
            PI.pack(src, med, say=lambda *a: None)
        except Exception as e:                                                             # the packer needs fsn_pack: skip when it is not at hand
            self.skipTest('cannot pack a test archive: %s' % e)
        self.core.manifest['youtube'] = self.vids(1)
        self.assertEqual(len(self.core.intro_labels()), 2)
        self.core.media_clean_stale()
        self.assertEqual(self.core.intro_labels(), ['yt:abcdefghi00'])

    def test_stale_is_empty_when_the_manifest_still_lists_the_file(self):
        med = self._old_files()
        self.core.manifest.setdefault('media', {}).setdefault('files', []).append({'name': 'intro.xp3', 'size': 100, 'sha256': ''})
        self.assertNotIn('intro.xp3', self.core.media_state()['stale'])
        self.assertNotIn('intro.xp3', [p.name for p, _ in self.core.stale_clips()])

    def test_deleting_the_files_also_removes_the_old_clips(self):
        med = self._old_files()
        r = self.core.media_remove()
        self.assertTrue(r['ok']); self.assertIn('intro.xp3', r['removed'])
        self.assertEqual(sorted(os.listdir(med)), ['intro3.xp3', 'my intro.mp4', 'notes.txt'])
        med = self._old_files()
        self.core.media_deny()                                                             # taking the permission back clears them as well
        self.assertEqual(sorted(os.listdir(med)), ['intro3.xp3', 'my intro.mp4', 'notes.txt'])

    def test_clean_stale_is_refused_while_downloading(self):
        med = self._old_files()
        self.core.media_busy = True
        try:
            r = self.core.media_clean_stale()
        finally:
            self.core.media_busy = False
        self.assertFalse(r['ok']); self.assertTrue((med / 'intro.xp3').exists())

    def test_the_api_exposes_the_cleanup(self):
        med = self._old_files()
        api = I.Api(self.core)
        self.assertTrue(api.media_clean_stale()['ok'])
        self.assertFalse((med / 'intro.xp3').exists())

    def test_the_terms_version_was_raised_for_the_youtube_text(self):
        self.assertEqual(I.NOTICE_VERSION, '4')
        self.assertFalse(I.Core(patch=ROOT / 'patch_files', config=self.d / 'c2' / 'config.json').intro_state()['notice_ok'])


if __name__ == '__main__':
    unittest.main()
