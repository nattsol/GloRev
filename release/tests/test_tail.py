#!/usr/bin/env python3
"""Tests for release/tail.py and release/minisign.py: python3 -m unittest discover -s release/tests (offline).

The Mac, ssh and the runner are stand-ins here: a fake runner writes the records mac_runner.py writes, and Ctx.mac
answers with canned pmset output. Signing uses a key made for the test; publishing goes to a local folder."""
import datetime as dt, json, os, shutil, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
REL = os.path.dirname(HERE)
REPO = os.path.dirname(REL)
sys.path.insert(0, REL)
import minisign, tail  # noqa: E402

PMSET = """2026-12-14 20:00:00 +0000 Notification        \tDisplay is turned off
2026-12-14 20:00:05 +0000 Sleep               \tEntering Sleep state due to 'Software Sleep pid=100': Using AC (Charge:0%)        \t1 secs
2026-12-14 22:00:00 +0000 DarkWake            \tDarkWake from Normal Sleep [CDN] : due to RTC/Maintenance Using AC        \t45 secs
2026-12-14 22:00:45 +0000 Sleep               \tEntering Sleep state due to 'Maintenance Sleep':TCPKeepAlive=active Using AC   \t7200 secs
2026-12-15 08:00:00 +0000 Wake                \tWake from Normal Sleep [CDNVA] : due to RTC/Alarm Using AC   \t
2026-12-15 08:00:02 +0000 Notification        \tDisplay is turned on
2026-12-15 12:00:00 +0000 Notification        \tDisplay is turned off
2026-12-15 21:00:00 +0000 Sleep               \tEntering Sleep state due to 'Software Sleep pid=4000': Using AC            \t18 secs
"""


class FakeCfg:
    def __init__(self, home, repo=REPO):
        self.home, self.repo, self.dl, self.notify, self.fx_git = home, repo, os.path.join(home, 'dl'), '', ''
        self.events = []

    def state_path(self):
        return os.path.join(self.home, 'state', 'state.json')

    def load_state(self):
        try:
            return json.load(open(self.state_path()))
        except FileNotFoundError:
            return {}

    def save_state(self, st):
        tail.save_json(self.state_path(), st)


class Env:
    """Set environment variables for one test and put them back after."""
    def __init__(self, **kw):
        self.kw, self.old = kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Minisign(unittest.TestCase):
    def test_roundtrip_and_refusals(self):
        s = minisign.generate()
        sig = minisign.sign(s, b'data', 'GloRev 1 SHA256SUMS')
        self.assertEqual(minisign.verify(s.public_text(), b'data', sig), 'GloRev 1 SHA256SUMS')
        self.assertRaises(minisign.KeyError_, minisign.verify, s.public_text(), b'dat4', sig)
        other = minisign.generate()
        self.assertRaises(minisign.KeyError_, minisign.verify, other.public_text(), b'data', sig)
        bad = sig.replace('GloRev 1', 'GloRev 2')
        self.assertRaises(minisign.KeyError_, minisign.verify, s.public_text(), b'data', bad)
        s2 = minisign.parse_secret(s.secret_text())
        self.assertEqual((s2.keynum, s2.pk), (s.keynum, s.pk))

    @unittest.skipUnless(shutil.which('minisign'), 'minisign not installed')
    def test_minisign_tool_agrees(self):
        s = minisign.generate()
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, 'f'), 'wb').write(b'release files')
            open(os.path.join(d, 'k.pub'), 'w').write(s.public_text())
            open(os.path.join(d, 'f.minisig'), 'w').write(minisign.sign(s, b'release files', 'tc'))
            r = subprocess.run(['minisign', '-Vm', os.path.join(d, 'f'), '-p', os.path.join(d, 'k.pub')],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Asleep(unittest.TestCase):
    def ev(self):
        return [c for c in (tail.classify(l) for l in PMSET.splitlines()) if c]

    def test_classify(self):
        kinds = [k for _, k, _ in self.ev()]
        self.assertEqual(kinds, ['display_off', 'own_sleep', 'dark_wake', 'maint_sleep', 'full_wake', 'display_on',
                                 'display_off', 'cmd_sleep'])
        self.assertEqual(self.ev()[4][2], 'RTC/Alarm')

    def test_asleep_and_untouched(self):
        ok, why = tail.still_asleep(self.ev(), 'CPU Network')
        self.assertTrue(ok, why)

    def test_awake_is_doubt(self):
        self.assertFalse(tail.still_asleep(self.ev(), 'CPU Graphics Audio Network')[0])
        self.assertFalse(tail.still_asleep(self.ev(), '')[0])

    def test_wake_requests_are_not_wakes(self):
        # 10.10 logs the wakes it has scheduled right after each sleep; they are not wakes
        req = ['2026-12-15 21:00:02 +0000 Wake                \tRequests [*proc=mDNSResponder request=Maintenance '
               'inDelta=5400 info="en1"]',
               '2026-12-15 23:00:00 +0000 DarkWake            \tDarkWake from Normal Sleep [CDN] : due to RTC/Maintenance '
               'Using AC        \t45 secs',
               '2026-12-15 23:00:45 +0000 Sleep               \tEntering Sleep state due to \'Maintenance Sleep\' Using AC',
               '2026-12-15 23:00:47 +0000 Wake                \tRequests [*proc=mDNSResponder request=Maintenance '
               'inDelta=1800 info="en1"]']
        self.assertIsNone(tail.classify(req[0]))
        ev = self.ev() + [c for c in (tail.classify(l) for l in req) if c]
        ok, why = tail.still_asleep(ev, 'CPU Network')
        self.assertTrue(ok, why)

    def test_stored_wake_requests_are_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            a = tail.Activity(d)
            os.makedirs(os.path.join(d, 'state'))
            open(a.path, 'w').write('100\town_sleep\tpid=90\n102\tfull_wake\tRequests [*proc=mDNSResponder request=M\n'
                                    '200\tfull_wake\tEHC2/HID Activity:\n')
            self.assertEqual([k for _, k, _ in a.load()], ['own_sleep', 'full_wake'])
            self.assertEqual(a.load()[1][2], 'EHC2/HID Activity:')

    def test_woken_since_sleep_is_doubt(self):
        ev = self.ev() + [tail.classify('2026-12-16 01:30:00 +0000 Notification        \tDisplay is turned on')]
        ok, why = tail.still_asleep(ev, 'CPU Network')
        self.assertFalse(ok)
        self.assertIn('display_on', why)


class History(unittest.TestCase):
    def test_outside_history(self):
        with tempfile.TemporaryDirectory() as d:
            def g(*a):
                return subprocess.run(['git', '-C', d] + list(a), capture_output=True, text=True,
                                      env=dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
                                               GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')).stdout.strip()
            g('init', '-q')
            g('commit', '-q', '--allow-empty', '-m', 'old line')
            old = g('rev-parse', 'HEAD')
            g('checkout', '-q', '--orphan', 'new')
            g('commit', '-q', '--allow-empty', '-m', 'one root')
            new = g('rev-parse', 'HEAD')
            self.assertFalse(tail.outside_history(d, new))
            self.assertTrue(tail.outside_history(d, old))            # still in the repository, not in HEAD's history
            self.assertTrue(tail.outside_history(d, 'f' * 40))      # not in the repository at all
            self.assertFalse(tail.outside_history(d, ''))
            self.assertFalse(tail.outside_history(tempfile.gettempdir(), old))   # not a repository: no judgement


class Slot(unittest.TestCase):
    def settings(self, **kw):
        with Env(OMB_MAC_TZ='UTC', OMB_MAC_WINDOW='00:00-05:00', OMB_MAC_PREFER='02:00-03:00', **kw):
            return tail.Settings(tempfile.gettempdir())

    def test_no_record_gives_preferred(self):
        s = self.settings()
        mid = dt.datetime(2026, 12, 19, tzinfo=s.tz())
        self.assertEqual(tail.choose_slot(s, [], mid)[:2], (120, 180))

    def test_learns_away_from_display_activity(self):
        s = self.settings()
        mid = dt.datetime(2026, 12, 19, tzinfo=s.tz())
        ev = []
        for i in range(1, 11):   # ten nights: the display is on 01:50 to 02:40 each night
            d0 = mid - dt.timedelta(days=i)
            ev += [((d0 + dt.timedelta(minutes=110)).timestamp(), 'display_on', ''),
                   ((d0 + dt.timedelta(minutes=160)).timestamp(), 'display_off', '')]
        a, b, why = tail.choose_slot(s, sorted(ev), mid)
        # clear of those hours with the margins the slot keeps: an hour before, half an hour after
        self.assertTrue(b + 30 <= 110 or a - 60 >= 160, (a, b, why))
        self.assertTrue(why.startswith('0 of the last'), why)

    def test_night_of(self):
        s = self.settings()
        tz = s.tz()
        key, w0, w1, mid = tail.night_of(s, dt.datetime(2026, 12, 18, 23, 50, tzinfo=tz))
        self.assertEqual((key, w0.hour, w1.hour), ('2026-12-19', 0, 5))
        key, *_ = tail.night_of(s, dt.datetime(2026, 12, 19, 2, 30, tzinfo=tz))
        self.assertEqual(key, '2026-12-19')
        key, *_ = tail.night_of(s, dt.datetime(2026, 12, 19, 6, 0, tzinfo=tz))
        self.assertEqual(key, '2026-12-20')


class Audio(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        g = lambda *a: subprocess.run(['git', '-C', self.d] + list(a), check=True, capture_output=True)
        self.g = g
        g('init', '-q'); g('config', 'user.email', 't@t.invalid'); g('config', 'user.name', 't')
        os.makedirs(os.path.join(self.d, 'patches', 'compat'))
        self.write('patches/compat/0017-video.patch', 'diff --git a/dom/media/platforms/apple/AppleVTDecoder.cpp b/dom/media/platforms/apple/AppleVTDecoder.cpp\n+x\n')
        self.write('patches/series', 'compat/0017-video.patch\n')
        g('add', '-A'); g('commit', '-qm', 'one')
        self.c1 = self.head()

    def tearDown(self):
        shutil.rmtree(self.d)

    def write(self, p, t):
        open(os.path.join(self.d, p), 'w').write(t)

    def head(self):
        return subprocess.run(['git', '-C', self.d, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()

    def decide(self):
        pats = tail.audio_paths(REPO)
        return tail.audio_decision(self.d, '', {'commit': self.c1, 'mozilla_tag': 'T'},
                                   {'commit': self.head(), 'mozilla_tag': 'T'}, pats)

    def test_video_patch_is_not_sound(self):
        self.write('patches/compat/0017-video.patch', 'diff --git a/dom/media/platforms/apple/AppleVTDecoder.cpp b/dom/media/platforms/apple/AppleVTDecoder.cpp\n+y\n')
        self.g('commit', '-qam', 'two')
        self.assertEqual(self.decide(), (False, []))

    def test_patch_touching_mio_is_sound(self):
        self.write('patches/compat/0030-wake.patch', 'diff --git a/third_party/rust/mio/src/sys/unix/selector/kqueue.rs b/third_party/rust/mio/src/sys/unix/selector/kqueue.rs\n+z\n')
        self.g('add', '-A'); self.g('commit', '-qm', 'three')
        need, why = self.decide()
        self.assertTrue(need); self.assertIn('0030-wake.patch', why[0])

    def test_pref_line_naming_cubeb_is_sound(self):
        self.write('patches/compat/0031-pref.patch', 'diff --git a/modules/libpref/init/StaticPrefList.yaml b/modules/libpref/init/StaticPrefList.yaml\n-  name: media.cubeb.sandbox\n+  name: media.cubeb.sandbox\n')
        self.g('add', '-A'); self.g('commit', '-qm', 'four')
        self.assertTrue(self.decide()[0])

    def test_pref_value_under_a_cubeb_name_is_sound(self):
        diff = ('diff --git a/modules/libpref/init/StaticPrefList.yaml b/modules/libpref/init/StaticPrefList.yaml\n'
                '@@ -1,4 +1,4 @@\n - name: media.cubeb.sandbox\n   type: bool\n-#if defined(XP_LINUX) || defined(XP_MACOSX)\n'
                '+#if defined(XP_LINUX)\n')
        self.assertTrue(tail.patch_is_audio(diff, []))
        other = diff.replace('media.cubeb.sandbox', 'gfx.webrender.all')
        self.assertFalse(tail.patch_is_audio(other, []))

    def test_unknown_history_is_sound(self):
        self.assertTrue(tail.audio_decision(self.d, '', None, {'commit': self.c1, 'mozilla_tag': 'T'}, [])[0])
        self.assertTrue(tail.audio_decision(self.d, '', {'commit': '0' * 40, 'mozilla_tag': 'T'},
                                            {'commit': self.c1, 'mozilla_tag': 'T'}, [])[0])
        self.assertTrue(tail.audio_decision(self.d, '', {'commit': self.c1, 'mozilla_tag': 'A'},
                                            {'commit': self.c1, 'mozilla_tag': 'B'}, [])[0])


FAKE_RUNNER = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv; out = a[a.index('--out') + 1]
part = 'sound' if '--full-wake' in a else 'headless'
mode = os.environ.get('FAKE_' + part.upper(), 'pass')
steps = [{'name': 'preflight'}, {'name': 'idle', 'asleep': True}]
rec = {'tool': 'mac_runner', 'steps': steps, 'clean': True, 'smoke_rc': 0}
code = 0
if mode == 'doubt':
    steps.append({'name': 'stop', 'why': 'another test browser is still running'}); rec.pop('smoke_rc'); rec.pop('clean'); code = 3
else:
    if part == 'sound':
        steps.append({'name': 'full-wake', 'caps': 'CPU Graphics Audio Network'})
    steps.append({'name': 'smoke', 'rc': 0 if mode != 'fail' else 1,
                  'stopped_because_the_mac_woke': mode == 'woke'})
    steps.append({'name': 'verify-clean', 'still_new': ['/Users/x/Library/Preferences/t.plist'] if mode == 'trace' else [],
                  'changed': [], 'run_dir': 'gone'})
    rec['clean'] = mode != 'trace'
    rec['smoke_rc'] = 1 if mode in ('fail', 'woke') else 0
    code = 0 if mode == 'pass' else 1
    json.dump({'verdict': 'pass' if mode != 'fail' else 'fail', 'counts': {'pass': 24, 'fail': int(mode == 'fail'),
               'xfail': 1, 'skip': 1}, 'results': [{'name': 'pages', 'status': 'fail'}] if mode == 'fail' else []},
              open(os.path.join(out, 'smoke.json'), 'w'))
json.dump(rec, open(os.path.join(out, 'mac-run.json'), 'w'))
open(os.environ['FAKE_LOG'], 'a').write(part + ' ' + mode + '\n')
sys.exit(code)
'''


def make_draft(root, version='153.9.0esr'):
    d = os.path.join(root, 'draft', f'GloRev-{version}')
    os.makedirs(d)
    import hashlib
    for z in (f'GloRev-{version}-macos-x86_64.zip', f'GloRev-{version}-macos10.9-x86_64.zip'):
        open(os.path.join(d, z), 'wb').write(z.encode() * 100)
        open(os.path.join(d, z + '.sha256'), 'w').write(hashlib.sha256(z.encode() * 100).hexdigest() + '  ' + z + '\n')
    open(os.path.join(d, f'GloRev-{version}.app-files.sha256'), 'w').write('x  GloRev.app/a\n')
    commit = subprocess.run(['git', '-C', REPO, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    src_sha = hashlib.sha256(b'mozilla source').hexdigest()
    open(os.path.join(d, 'BUILDINFO.txt'), 'w').write(
        f'app: GloRev.app from Mozilla Firefox {version}\n'
        f'source: https://archive.example/firefox-{version}.source.tar.xz sha256 {src_sha}\n'
        f'repository commit: {commit}\n')
    open(os.path.join(d, 'NOTES.md'), 'w').write('# GloRev\n\nTested on a real Mac: (filled in later)\n')
    open(os.path.join(d, 'STATUS'), 'w').write('BUILT AND CHECKED\n')
    dl = os.path.join(root, 'home', 'dl'); os.makedirs(dl, exist_ok=True)
    open(os.path.join(dl, src_sha[:16] + f'-firefox-{version}.source.tar.xz'), 'wb').write(b'mozilla source')
    open(os.path.join(dl, f'0123456789abcdef-firefox-{version}.source.tar.xz.asc'), 'w').write('sig')
    return d, commit


class Phases(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.home = os.path.join(self.root, 'home')
        os.makedirs(os.path.join(self.home, 'state'))
        self.cfg = FakeCfg(self.home)
        self.cfg.notify = f'{sys.executable} -c "import sys; open(\'{self.root}/events\', \'a\').write(\' \'.join(sys.argv[1:]) + \'\\n\')"'
        self.runner = os.path.join(self.root, 'fake_runner.py')
        open(self.runner, 'w').write(FAKE_RUNNER)
        self.key = minisign.generate()
        self.keyfile = os.path.join(self.root, 'test.key')
        open(self.keyfile, 'w').write(self.key.secret_text())
        self.repo = os.path.join(self.root, 'repo')     # a repo copy whose keys/minisign.pub is the test key
        os.makedirs(os.path.join(self.repo, 'keys'))
        open(os.path.join(self.repo, 'keys', 'minisign.pub'), 'w').write(self.key.public_text())
        shutil.copytree(os.path.join(REPO, 'release'), os.path.join(self.repo, 'release'),
                        ignore=shutil.ignore_patterns('__pycache__'))
        self.cfg.repo = self.repo
        self.draft, self.commit = make_draft(self.root)
        self.env = Env(OMB_MAC_HOST='testmac', OMB_MAC_TZ='UTC', OMB_MAC_RUNNER=self.runner,
                       OMB_NOW='2026-12-19T02:05:00+00:00', OMB_TAIL_NO_SLEEP='1', OMB_SIGN_KEY_CMD=f'cat {self.keyfile}',
                       FAKE_LOG=os.path.join(self.root, 'runner.log'), OMB_MAC_SOUND='auto', OMB_PUBLISH='0',
                       OMB_PUBLISH_DIR='', OMB_PUBLISH_REPO='', OMB_PUBLISH_GIT='', FAKE_HEADLESS='pass', FAKE_SOUND='pass')
        self.env.__enter__()
        self.caps = 'CPU Network'
        test = self

        def fake_mac(ctx_self, script, timeout=300):
            return f'caps={test.caps}\nos=10.10.5\n' + ''.join('ev=' + l + '\n' for l in PMSET.splitlines())
        self._orig = tail.Ctx.mac
        tail.Ctx.mac = fake_mac
        # a repository for the audio decision: the tested build is this commit, so only "no record" makes sound needed
        tail.enqueue(self.cfg, '153.9.0esr', self.draft)

    def tearDown(self):
        tail.Ctx.mac = self._orig
        self.env.__exit__()
        shutil.rmtree(self.root)

    def events(self):
        p = os.path.join(self.root, 'events')
        return open(p).read() if os.path.exists(p) else ''

    def runs(self):
        p = os.path.join(self.root, 'runner.log')
        return open(p).read().split('\n')[:-1] if os.path.exists(p) else []

    def seed_sound(self):
        st = tail.load_t(self.cfg)
        st['mac'] = {'last_sound': {'commit': self.commit, 'mozilla_tag': tail.moz_tag('153.9.0esr')}}
        tail.save_t(self.cfg, st)

    def test_pass_signs_and_holds_publish(self):
        self.seed_sound()
        rc = tail.run_tail(self.cfg)
        self.assertEqual(rc, 0)
        self.assertEqual(self.runs(), ['headless pass'])      # no sound-path change: no sound check
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertTrue(D.rec['phases']['mactest']['ok'])
        self.assertTrue(D.rec['phases']['sign']['ok'])
        self.assertTrue(D.rec['phases']['publish']['held'])
        rd = os.path.join(self.draft, 'release')
        sums = open(os.path.join(rd, 'SHA256SUMS'), 'rb').read()
        tc = minisign.verify(self.key.public_text(), sums, open(os.path.join(rd, 'SHA256SUMS.minisig')).read())
        self.assertIn('153.9.0esr SHA256SUMS', tc)
        self.assertIn('firefox-153.9.0esr.source.tar.xz.asc', sums.decode())
        notes = open(os.path.join(self.draft, 'NOTES.md')).read()
        self.assertIn('Tested on a real Mac: OS X 10.10.5; the headless suite passed', notes)
        self.assertIn('Signed: SHA256SUMS.minisig, with the minisign key ' + self.key.public_text().split()[-1], notes)
        self.assertTrue(os.path.exists(os.path.join(self.draft, 'PUBLISH-PLAN.md')))
        ev = self.events()
        for e in ('mactest-passed', 'signed', 'publish-held'):
            self.assertIn(e, ev)
        self.assertEqual(tail.load_t(self.cfg)['mac']['last_tested']['commit'], self.commit)
        self.assertEqual(tail.run_tail(self.cfg), 0)          # a second run redoes nothing
        self.assertEqual(self.runs(), ['headless pass'])

    def test_new_build_in_the_same_folder_starts_afresh(self):
        import hashlib
        self.seed_sound()
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass'])
        # a rebuild of the same version written over the same draft folder, then queued: its own Mac test runs
        z = 'GloRev-153.9.0esr-macos-x86_64.zip'
        open(os.path.join(self.draft, z), 'wb').write(b'rebuilt' * 100)
        open(os.path.join(self.draft, z + '.sha256'), 'w').write(hashlib.sha256(b'rebuilt' * 100).hexdigest() + '  ' + z + '\n')
        tail.enqueue(self.cfg, '153.9.0esr', self.draft)
        self.assertEqual(tail.Draft(tail.Ctx(self.cfg), '153.9.0esr').rec['phases'], {})
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass', 'headless pass'])
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertTrue(D.rec['phases']['sign']['ok'])
        tail.enqueue(self.cfg, '153.9.0esr', self.draft)       # the same build queued again keeps its record
        self.assertTrue(tail.Draft(tail.Ctx(self.cfg), '153.9.0esr').rec['phases']['mactest']['ok'])

    def test_sound_check_when_no_record(self):
        rc = tail.run_tail(self.cfg)
        self.assertEqual(rc, 0)
        self.assertEqual(self.runs(), ['headless pass', 'sound pass'])
        self.assertIn('played through the sandbox', open(os.path.join(self.draft, 'NOTES.md')).read())
        self.assertEqual(tail.load_t(self.cfg)['mac']['last_sound']['commit'], self.commit)

    def test_failed_suite_is_loud(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'fail'
        rc = tail.run_tail(self.cfg)
        self.assertEqual(rc, 18)
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertIn('smoke suite failed', open(D.p('FAILED.md')).read())
        self.assertIn('failed ' + D.p('FAILED.md'), self.events())
        self.assertNotIn('sign', [p for p in D.rec['phases'] if D.rec['phases'][p].get('ok')])
        self.assertFalse(os.path.exists(os.path.join(self.draft, 'release')))
        self.assertEqual(tail.run_tail(self.cfg), 18)          # stays failed until --retry

    def notices(self):
        return [l for l in self.events().splitlines() if l.startswith('tail-done ')]

    def last_line(self):
        return open(os.path.join(self.home, 'state', 'TAIL-LAST.txt')).read().splitlines()[0]

    def test_a_run_ends_in_one_notice(self):
        self.seed_sound()
        self.assertEqual(tail.run_tail(self.cfg), 0)
        ev = [l.split()[0] for l in self.events().splitlines()]
        self.assertEqual(ev, ['mactest-passed', 'signed', 'publish-held', 'tail-done'])   # the notice comes last, once
        line = self.last_line()
        for want in ('153.9.0esr', 'tested on the Mac in the night of 2026-12-19', 'headless passed', 'signed',
                     'publishing is off'):
            self.assertIn(want, line)
        self.assertNotIn('?', line)
        self.assertEqual(tail.run_tail(self.cfg), 0)          # a run that sends nothing sends no notice either
        self.assertEqual(len(self.notices()), 1)

    def test_a_night_without_a_test_is_one_notice(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'doubt'
        os.environ['OMB_MAC_STALL_NIGHTS'] = '1'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(len(self.notices()), 1)
        line = self.last_line()
        self.assertIn('no test on the Mac in the night of 2026-12-19', line)
        self.assertIn('1 nights in a row without a result', line)

    def test_a_failed_night_is_one_notice(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'fail'
        self.assertEqual(tail.run_tail(self.cfg), 18)
        ev = [l.split()[0] for l in self.events().splitlines()]
        self.assertEqual(ev, ['failed', 'tail-done'])
        self.assertIn('FAILED in mactest (exit 18): headless on the Mac: the smoke suite failed', self.last_line())
        self.assertIn('FAILED.md', self.last_line())
        self.assertEqual(tail.run_tail(self.cfg), 18)          # stays failed, and says nothing more
        self.assertEqual(len(self.notices()), 1)

    def test_nothing_queued_sends_nothing(self):
        st = tail.load_t(self.cfg)
        st['tail'] = {}
        tail.save_t(self.cfg, st)
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.events(), '')

    def test_an_error_still_ends_in_one_notice(self):
        self.seed_sound()
        orig = tail.ph_sign

        def boom(ctx, D):
            raise RuntimeError('stand-in for a bug in the sign phase')
        tail.ph_sign = boom
        try:
            with self.assertRaises(RuntimeError):
                tail.run_tail(self.cfg)
        finally:
            tail.ph_sign = orig
        self.assertEqual(len(self.notices()), 1)
        self.assertIn('the tail stopped with an error: RuntimeError: stand-in for a bug', self.last_line())
        self.assertIn('tested on the Mac', self.last_line())

    def test_trace_left_is_loud(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'trace'
        self.assertEqual(tail.run_tail(self.cfg), 18)

    def test_doubt_means_no_run_tonight(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'doubt'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertEqual(D.rec['phases']['mactest']['nights'][-1]['outcome'], 'doubt')
        self.assertIn('mactest-skipped', self.events())
        self.assertEqual(tail.run_tail(self.cfg), 0)           # one try per night
        self.assertEqual(self.runs(), ['headless doubt'])

    def test_awake_mac_is_not_touched(self):
        self.seed_sound()
        self.caps = 'CPU Graphics Audio Network'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), [])
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertIn('awake', D.rec['phases']['mactest']['nights'][-1]['why'])

    def test_hold_file_stops_it(self):
        open(os.path.join(self.home, 'state', 'MAC-HOLD'), 'w').write('paused for the week')
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), [])

    def test_mac_woke_is_no_result(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'woke'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertEqual(D.rec['phases']['mactest']['nights'][-1]['outcome'], 'interrupted')

    def test_outside_window_waits(self):
        self.seed_sound()
        os.environ['OMB_NOW'] = '2026-12-19T10:00:00+00:00'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), [])

    def test_evening_start_waits_for_slot(self):
        self.seed_sound()
        os.environ['OMB_NOW'] = '2026-12-18T23:50:00+00:00'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        n = D.rec['phases']['mactest']['nights'][-1]
        self.assertEqual((n['night'], n['slot'], n['outcome']), ('2026-12-19', '02:00', 'passed'))
        self.assertEqual(dt.datetime.fromtimestamp(n['at'], tail.Settings(self.home).tz()).strftime('%H:%M'), '02:00')

    def test_wrong_key_is_loud(self):
        self.seed_sound()
        other = minisign.generate()
        open(self.keyfile, 'w').write(other.secret_text())
        self.assertEqual(tail.run_tail(self.cfg), 19)
        self.assertIn('not the one in keys/minisign.pub', open(os.path.join(self.home, 'tail', '153.9.0esr', 'FAILED.md')).read())

    def test_publish_to_local_folder(self):
        self.seed_sound()
        pubdir = os.path.join(self.root, 'scratch-github')
        clone = os.path.join(self.root, 'clone')
        subprocess.run(['git', 'clone', '-q', '--no-local', REPO, clone], check=True)
        subprocess.run(['git', '-C', clone, 'config', 'user.email', 't@t.invalid'], check=True)
        subprocess.run(['git', '-C', clone, 'config', 'user.name', 't'], check=True)
        # the release machinery reads its key from keys/ of the repository it publishes
        os.makedirs(os.path.join(clone, 'keys'), exist_ok=True)
        open(os.path.join(clone, 'keys', 'minisign.pub'), 'w').write(self.key.public_text())
        shutil.copy2(os.path.join(REPO, 'release', 'audio-paths.txt'), os.path.join(clone, 'release', 'audio-paths.txt'))
        self.cfg.repo = clone
        os.environ.update(OMB_PUBLISH='1', OMB_PUBLISH_DIR=pubdir, OMB_PUBLISH_GIT='scratch')
        self.assertEqual(tail.run_tail(self.cfg), 0)
        rel = json.load(open(os.path.join(pubdir, 'releases', 'v153.9.0esr', 'release.json')))
        self.assertEqual(rel['target'], self.commit)
        self.assertIn('SHA256SUMS.minisig', [a['name'] for a in rel['assets']])
        self.assertEqual(os.readlink(os.path.join(pubdir, 'releases', 'latest')), 'v153.9.0esr')
        refs = subprocess.run(['git', '--git-dir', os.path.join(pubdir, 'git'), 'show-ref'], capture_output=True, text=True).stdout
        self.assertIn('refs/tags/v153.9.0esr', refs)
        self.assertIn(self.commit + ' refs/heads/main', refs)
        self.assertIn('published', self.events())
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertEqual(D.rec['result'], 'published')

    def test_added_draft_source_untouched(self):
        src, _ = make_draft(os.path.join(self.root, 'other'))
        before = open(os.path.join(src, 'STATUS')).read()
        D = tail.add_external(self.cfg, src)
        self.assertNotEqual(os.path.realpath(D.draft), os.path.realpath(src))
        self.seed_sound()
        self.assertEqual(tail.run_tail(self.cfg), 0)    # tests, signs, writes STATUS and NOTES.md in its copy
        self.assertEqual(open(os.path.join(src, 'STATUS')).read(), before)
        self.assertIn('(filled in later)', open(os.path.join(src, 'NOTES.md')).read())
        self.assertIn('Tested on a real Mac: OS X', open(os.path.join(D.draft, 'NOTES.md')).read())

    def test_newer_build_at_the_slot_is_tested_instead(self):
        self.seed_sound()
        newer, _ = make_draft(os.path.join(self.root, 'rc'))
        open(os.path.join(newer, 'CANDIDATE.txt'), 'w').write('a release candidate')
        rc_draft = os.path.join(self.home, 'drafts', 'rc-draft')
        hook = os.path.join(self.root, 'hook.py')
        open(hook, 'w').write('\n'.join([
            'import shutil, sys', f'sys.path.insert(0, {REL!r})', 'import tail',
            'class C: pass', 'c = C()', f'c.home = {self.home!r}',
            'st = tail.load_t(c)',
            f'if st["tail"]["153.9.0esr"]["draft"] != {rc_draft!r}:',
            f'    shutil.copytree({newer!r}, {rc_draft!r})',
            f'    st["tail"]["153.9.0esr"]["draft"] = {rc_draft!r}',
            '    tail.save_t(c, st)', '']))
        os.environ['OMB_TAIL_BEFORE'] = f'{sys.executable} {hook}'
        os.environ['OMB_PUBLISH'] = '1'; os.environ['OMB_PUBLISH_DIR'] = os.path.join(self.root, 'pub')
        try:
            self.assertEqual(tail.run_tail(self.cfg), 0)
        finally:
            del os.environ['OMB_TAIL_BEFORE']
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertEqual(D.draft, rc_draft)
        self.assertEqual(self.runs(), ['headless pass'])          # tested once: the newer build
        self.assertTrue(D.rec['phases']['sign']['ok'])
        self.assertTrue(D.rec['phases']['publish']['held'])       # a candidate is never published
        self.assertIn('never published', open(os.path.join(D.draft, 'PUBLISH-PLAN.md')).read())
        self.assertFalse(os.path.exists(os.path.join(self.root, 'pub', 'releases')))

    def test_publish_refuses_a_changed_file(self):
        self.seed_sound()
        self.assertEqual(tail.run_tail(self.cfg), 0)      # signed, publishing off
        z = os.path.join(self.draft, 'release', 'GloRev-153.9.0esr-macos-x86_64.zip')
        os.remove(z); open(z, 'wb').write(b'tampered')
        os.environ.update(OMB_PUBLISH='1', OMB_PUBLISH_DIR=os.path.join(self.root, 'p'), OMB_PUBLISH_GIT='scratch')
        self.assertEqual(tail.run_tail(self.cfg, only='publish'), 22)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'p', 'releases')))


if __name__ == '__main__':
    unittest.main()
