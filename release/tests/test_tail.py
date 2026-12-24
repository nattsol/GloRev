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
part = 'update' if '--update-test' in a else 'sound' if '--full-wake' in a else 'headless'
mode = os.environ.get('FAKE_' + part.upper(), 'pass')
if part == 'update':   # what tests/update/update_test.py writes, and the spec it was given
    spec = json.load(open(a[a.index('--update-test') + 1]))
    json.dump({'spec': spec, 'put': a[a.index('--put') + 1], 'good_mar_existed': os.path.exists(spec['good_mar'])},
              open(os.path.join(out, 'fake-update-call.json'), 'w'))
    json.dump({'verdict': 'pass' if mode == 'pass' else 'fail', 'from_build_id': spec['from_build_id'],
               'to_build_id': spec['build_id'], 'checks': [{'id': 'updated.new-build', 'status': 'pass' if mode == 'pass' else 'fail'}]},
              open(os.path.join(out, 'update.json'), 'w'))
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
               'xfail': 1, 'skip': 1}, 'results': [{'id': 'pages', 'status': 'fail'}] if mode == 'fail' else []},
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
        self.idle, self.looks = [(0, 0)], 0      # (seconds without input, display power) per look at the Mac; the last stays
        test = self

        def fake_mac(ctx_self, script, timeout=300):
            test.looks += 1
            idle, disp = test.idle.pop(0) if len(test.idle) > 1 else test.idle[0]
            return f'caps={test.caps}\nos=10.10.5\nidle_s={idle}\ndisplay={disp}\n' + ''.join('ev=' + l + '\n' for l in PMSET.splitlines())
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
        self.assertIn("smoke suite failed (exit 1; failed checks: ['pages'])", open(D.p('FAILED.md')).read())
        self.assertIn('failed ' + D.p('FAILED.md'), self.events())
        self.assertNotIn('sign', [p for p in D.rec['phases'] if D.rec['phases'][p].get('ok')])
        self.assertFalse(os.path.exists(os.path.join(self.draft, 'release')))
        self.assertEqual(tail.run_tail(self.cfg), 18)          # stays failed until --retry

    def test_retry_is_run_by_the_next_night(self):
        self.seed_sound()
        os.environ['FAKE_HEADLESS'] = 'fail'
        self.assertEqual(tail.run_tail(self.cfg), 18)
        n = len(self.runs())
        self.assertEqual(tail.run_tail(self.cfg, version='153.9.0esr', retry=True), 0)
        self.assertEqual(len(self.runs()), n)                  # this night had its try
        os.environ.update(FAKE_HEADLESS='pass', OMB_NOW='2026-12-20T02:05:00+00:00')
        self.assertEqual(tail.run_tail(self.cfg), 0)           # the nightly run, without --retry
        self.assertEqual(len(self.runs()), n + 1)
        self.assertTrue(tail.Draft(tail.Ctx(self.cfg), '153.9.0esr').rec['phases']['mactest']['ok'])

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
        n = D.rec['phases']['mactest']['nights'][-1]
        self.assertIn('awake', n['why'])
        self.assertEqual(self.looks, 3)       # 02:05, 02:50 and 03:35; 04:20 leaves no hour for the test

    def test_awake_but_idle_mac_is_tested(self):
        self.seed_sound()
        self.caps, self.idle = 'CPU Graphics Audio Network', [(90000, 0)]
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass'])

    def test_awake_and_used_waits_for_a_quiet_hour(self):
        self.seed_sound()
        self.caps, self.idle = 'CPU Graphics Audio Network', [(30, 4), (2700, 0), (7300, 0)]
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual((self.looks, self.runs()), (3, ['headless pass']))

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


def app_zip(path, build_id, version='153.9.0', bundle='io.github.nattsol.browser', channels='nattsol-browser-esr', floor='10.10'):
    """A package with the files the update steps read: application.ini, Info.plist, the updater's channel list."""
    import plistlib, zipfile
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('GloRev.app/', b'')
        z.writestr('GloRev.app/Contents/Resources/application.ini',
                   f'[App]\nVendor=Nattsol\nName=GloRev\nVersion={version}\nBuildID={build_id}\n')
        z.writestr('GloRev.app/Contents/Info.plist', plistlib.dumps({'CFBundleIdentifier': bundle,
                                                                      'CFBundleExecutable': 'glorev'}))
        z.writestr('GloRev.app/Contents/MacOS/updater.app/Contents/MacOS/org.mozilla.updater', b'updater')
        # as UpdateSettings.mm compiles it: the format string, then the channel list among the constant strings
        z.writestr('GloRev.app/Contents/MacOS/updater.app/Contents/Frameworks/UpdateSettings.framework/UpdateSettings',
                   b'\xcf\xfa\xed\xfe__TEXT\x00[Settings]\nACCEPTED_MAR_CHANNEL_IDS=%s\x00' + channels.encode() + b'\x00stringWithFormat:\x00')
        z.writestr('GloRev.app/Contents/Resources/precomplete', 'remove "Contents/MacOS/glorev"\n')
        z.writestr('GloRev.app/Contents/MacOS/glorev', f'a build for macOS {floor} and later, {build_id}')


def make_app_draft(root, version, build_id, dl=None):
    """A draft whose two packages are real zips (make_draft's are bytes), with the empty update file the draft phase
    writes when the updater is built; Mozilla's (stand-in) source tarball goes into dl, the tail's download cache."""
    d, commit = make_draft(root, version)
    if dl:
        os.makedirs(dl, exist_ok=True)
        for f in os.listdir(os.path.join(root, 'home', 'dl')):
            shutil.copy2(os.path.join(root, 'home', 'dl', f), os.path.join(dl, f))
    for z, floor in ((f'GloRev-{version}-macos-x86_64.zip', '10.10'), (f'GloRev-{version}-macos10.9-x86_64.zip', '10.9')):
        p = os.path.join(d, z)
        app_zip(p, build_id, version=version[:-3], floor=floor)
        open(p + '.sha256', 'w').write(tail.sha256_file(p) + '  ' + z + '\n')
    open(os.path.join(d, 'BUILDINFO.txt'), 'a').write('legacy-support floor 10.10: aaaa\nlegacy-support floor 10.9: bbbb\n')
    open(os.path.join(d, 'update-Darwin_x86_64-gcc3-esr.xml'), 'w').write('<?xml version="1.0" encoding="UTF-8"?>\n<updates>\n</updates>\n')
    return d, commit


class FakeMar:
    """Stand-ins for Mozilla's MAR tools (release/updates.py): what was made from what, signed with what."""
    def __init__(self, root):
        self.root, self.calls = root, []
        self.orig = {n: getattr(tail.updates, n) for n in ('make_mar', 'check_mar', 'sign', 'verify', 'product_info',
                                                          'throwaway_key', 'tiny_mar', 'sign_throwaway', 'rebrand_mar')}
        self.orig_make = tail.updates.Tools.make
        fm = self

        def make(t):
            return t

        def make_mar(t, zip_path, out, version, channel, work, bundle_id=None):
            fm.calls.append(('make_mar', os.path.basename(zip_path), bundle_id))
            open(out, 'w').write(f'MAR {os.path.basename(zip_path)} {version} {channel} {bundle_id}')
            return out

        def sign(t, unsigned, signed, key_cmd, certs, nickname=None):
            r = subprocess.run(key_cmd, shell=True, capture_output=True, text=True)
            fm.calls.append(('sign', os.path.basename(unsigned), [os.path.basename(c) for c in certs], r.returncode))
            open(signed, 'w').write('SIGNED-PRIMARY ' + open(unsigned).read())
            return signed

        def verify(t, mar, certs):
            ok = open(mar).read().startswith('SIGNED-PRIMARY') and any('primary' in c for c in certs)
            return ok, ('VERIFIED: ' if ok else 'NOT VERIFIED: ') + os.path.basename(mar)

        def product_info(t, mar):
            w = open(mar).read().split()
            return w[-2], w[-3]

        def throwaway_key(t, where='/dev/shm'):
            d = tempfile.mkdtemp(dir=fm.root)
            open(os.path.join(d, 'throwaway.pem'), 'w').write('cert')
            return d, 'throwaway', os.path.join(d, 'throwaway.pem')

        def tiny_mar(t, out, version, channel, work):
            open(out, 'w').write(f'TINY {version} {channel}')
            return out

        def rebrand_mar(t, src, out, version, channel, bundle_id, work):
            fm.calls.append(('rebrand_mar', os.path.basename(src), bundle_id))
            open(out, 'w').write(open(src).read().rsplit(' ', 1)[0] + ' ' + bundle_id)
            return out

        def sign_throwaway(t, unsigned, signed, db, nick, cert):
            open(signed, 'w').write('SIGNED-THROWAWAY ' + open(unsigned).read())
            return signed
        for n, f in (('make_mar', make_mar), ('check_mar', lambda *a, **k: None), ('sign', sign), ('verify', verify),
                     ('product_info', product_info), ('throwaway_key', throwaway_key), ('tiny_mar', tiny_mar),
                     ('sign_throwaway', sign_throwaway), ('rebrand_mar', rebrand_mar)):
            setattr(tail.updates, n, f)
        tail.updates.Tools.make = make

    def restore(self):
        for n, f in self.orig.items():
            setattr(tail.updates, n, f)
        tail.updates.Tools.make = self.orig_make


class Updates(unittest.TestCase):
    """The update part, the signed update each release offers, the update-proof build, and the publish gate."""
    events, runs, last_line = Phases.events, Phases.runs, Phases.last_line

    def setUp(self):
        Phases.setUp(self)
        for sub in ('update', os.path.join('patches', 'hardening')):
            os.makedirs(os.path.join(self.repo, sub), exist_ok=True)
        shutil.copytree(os.path.join(REPO, 'update'), os.path.join(self.repo, 'update'), dirs_exist_ok=True)
        shutil.copy2(os.path.join(REPO, 'patches', 'hardening', 'services-mar-certs.patch'),
                     os.path.join(self.repo, 'patches', 'hardening'))
        os.makedirs(os.path.join(self.repo, 'brand'), exist_ok=True)
        open(os.path.join(self.repo, 'brand', 'brand.conf'), 'w').write('BRAND_NAME="GloRev"\nBRAND_SHORT="GloRev"\n')
        self.fm = FakeMar(self.root)
        os.environ.update(OMB_MAC_SOUND='never', OMB_MAR_PRIMARY_KEY_CMD='echo primary-key-entry',
                          OMB_MAR_CHANNEL_ID='nattsol-browser-esr',
                          OMB_UPDATE_URL='https://github.com/nattsol/GloRev/releases/latest/download/update-%BUILD_TARGET%-%CHANNEL%.xml')
        st = tail.load_t(self.cfg)
        st['tail'] = {}
        tail.save_t(self.cfg, st)
        self.old, _ = make_app_draft(os.path.join(self.root, 'old'), '153.9.0esr', '20261202033800', self.cfg.dl)

    def tearDown(self):
        self.fm.restore()
        for k in ('OMB_MAC_SOUND', 'OMB_MAR_PRIMARY_KEY_CMD', 'OMB_MAR_CHANNEL_ID', 'OMB_UPDATE_URL', 'OMB_UPDATES',
                  'FAKE_UPDATE', 'OMB_PUBLISH_GATE', 'OMB_MAC_UPDATE_TEST'):
            os.environ.pop(k, None)
        Phases.tearDown(self)

    def publish_old(self):
        """153.9.0esr as published: the update part installs its main package first."""
        st = tail.load_t(self.cfg)
        z = 'GloRev-153.9.0esr-macos-x86_64.zip'
        st['published'] = {'153.9.0esr': {'tag': 'v153.9.0esr', 'draft': self.old, 'zip': os.path.join(self.old, z),
                                          'zip_sha256': open(os.path.join(self.old, z + '.sha256')).read().split()[0]}}
        tail.save_t(self.cfg, st)

    def queue_new(self, version='153.10.0esr', build_id='20261230010000'):
        d, _ = make_app_draft(os.path.join(self.root, 'new-' + version), version, build_id, self.cfg.dl)
        tail.enqueue(self.cfg, version, d)
        return d

    def update_call(self, D):
        p = [os.path.join(dp, 'fake-update-call.json') for dp, _, fs in os.walk(D.p('mac')) if 'fake-update-call.json' in fs]
        return json.load(open(p[0])) if p else None

    def test_first_release_offers_nothing(self):
        d = self.queue_new('153.9.0esr', '20261202033800')
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass'])            # nothing earlier to update from
        D = tail.Draft(tail.Ctx(self.cfg), '153.9.0esr')
        self.assertIn('no earlier build', D.rec['phases']['mactest']['update_skip'])
        self.assertEqual(tail.updates.offered(os.path.join(d, 'update-Darwin_x86_64-gcc3-esr.xml')), None)
        self.assertFalse([f for f in os.listdir(os.path.join(d, 'release')) if f.endswith('.mar')])
        self.assertIn('update-Darwin_x86_64-gcc3-esr.xml', D.rec['phases']['sign']['files'])
        self.assertIn('Updates: the built-in updater is switched on once a signed update has installed',
                      open(os.path.join(d, 'NOTES.md')).read())
        self.assertFalse(tail.load_t(self.cfg).get('updates', {}).get('proven'))

    def test_update_part_switches_updates_on_and_the_release_offers_itself(self):
        self.publish_old()
        d = self.queue_new()
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass', 'update pass'])
        D = tail.Draft(tail.Ctx(self.cfg), '153.10.0esr')
        call = self.update_call(D)
        # the earlier release's main package is installed first; this draft's update from its oldest-macOS package
        self.assertEqual(os.path.basename(call['put']), 'GloRev-153.9.0esr-macos-x86_64.zip')
        self.assertEqual((call['spec']['from_build_id'], call['spec']['build_id']), ('20261202033800', '20261230010000'))
        self.assertTrue(call['good_mar_existed'])
        self.assertFalse(os.path.exists(call['spec']['good_mar']))       # the signed test update is removed after
        # one heavy packing per draft: the release's update; the test update is it with the test copy's bundle id
        self.assertEqual([c for c in self.fm.calls if c[0] == 'make_mar'], [('make_mar', 'GloRev-153.10.0esr-macos10.9-x86_64.zip', None)])
        self.assertIn(('rebrand_mar', 'GloRev-153.10.0esr.complete.mar.unsigned', 'io.github.nattsol.browser.omb-test'), self.fm.calls)
        self.assertEqual(call['spec']['mar_name'], 'GloRev-153.10.0esr.complete.mar')
        st = tail.load_t(self.cfg)
        self.assertEqual(st['updates']['proven']['version'], '153.10.0esr')
        self.assertIn('update-passed', self.events())
        # signed: the complete update and the update file that offers it, both in the signed release files
        sg = D.rec['phases']['sign']
        self.assertTrue(sg['update']['offered'])
        self.assertEqual(sg['update']['package'], 'GloRev-153.10.0esr-macos10.9-x86_64.zip')
        self.assertIn('GloRev-153.10.0esr.complete.mar', sg['files'])
        rd = os.path.join(d, 'release')
        sums = open(os.path.join(rd, 'SHA256SUMS')).read()
        self.assertIn('GloRev-153.10.0esr.complete.mar', sums)
        self.assertTrue(open(os.path.join(rd, 'GloRev-153.10.0esr.complete.mar')).read().startswith('SIGNED-PRIMARY MAR GloRev-153.10.0esr-macos10.9'))
        url, bid, av = tail.updates.offered(os.path.join(rd, 'update-Darwin_x86_64-gcc3-esr.xml'))
        self.assertEqual(url, 'https://github.com/nattsol/GloRev/releases/download/v153.10.0esr/GloRev-153.10.0esr.complete.mar')
        self.assertEqual((bid, av), ('20261230010000', '153.10.0'))
        notes = open(os.path.join(d, 'NOTES.md')).read()
        self.assertIn('153.9.0esr updated itself to this release with its built-in updater', notes)
        self.assertIn('Updates: installed copies update themselves to this release (GloRev-153.10.0esr.complete.mar', notes)
        self.assertIn('update test passed on the Mac', self.last_line())

    def test_failed_update_test_releases_offering_nothing(self):
        self.publish_old()
        d = self.queue_new()
        os.environ['FAKE_UPDATE'] = 'fail'
        self.assertEqual(tail.run_tail(self.cfg), 0)               # the release still goes on: new installs are fine
        D = tail.Draft(tail.Ctx(self.cfg), '153.10.0esr')
        self.assertTrue(D.rec['phases']['mactest']['ok'])
        self.assertEqual(D.rec['phases']['mactest']['parts']['update']['outcome'], 'failed')
        self.assertIn('update-failed', self.events())
        self.assertFalse(D.rec['phases']['sign']['update']['offered'])
        self.assertIsNone(tail.updates.offered(os.path.join(d, 'release', 'update-Darwin_x86_64-gcc3-esr.xml')))
        self.assertFalse(tail.load_t(self.cfg).get('updates', {}).get('proven'))
        self.assertIn('the update test did not pass', open(os.path.join(d, 'NOTES.md')).read())
        self.assertIn('update test FAILED', self.last_line())

    def test_update_test_leaving_a_trace_is_loud(self):
        self.publish_old()
        self.queue_new()
        os.environ['FAKE_UPDATE'] = 'trace'
        self.assertEqual(tail.run_tail(self.cfg), 18)
        self.assertIn('left something on the Mac', open(os.path.join(self.home, 'tail', '153.10.0esr', 'FAILED.md')).read())

    def test_updates_off_pauses_every_release(self):
        self.publish_old()
        d = self.queue_new()
        os.environ['OMB_UPDATES'] = 'off'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless pass', 'update pass'])
        self.assertIsNone(tail.updates.offered(os.path.join(d, 'release', 'update-Darwin_x86_64-gcc3-esr.xml')))
        self.assertIn('updates are paused', open(os.path.join(d, 'NOTES.md')).read())

    def test_update_proof_build_switches_updates_on_and_is_never_signed(self):
        # 153.9.0esr published; a rebuild of it with a newer build id, queued only for the update test
        self.publish_old()
        D0 = tail.enqueue(self.cfg, '153.9.0esr', self.old)
        D0.rec['result'] = 'published'; D0.save()
        proof, _ = make_app_draft(os.path.join(self.root, 'proof'), '153.9.0esr', '20261221120000', self.cfg.dl)
        P = tail.register_update_proof(self.cfg, proof)
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['update pass'])
        P = tail.Draft(tail.Ctx(self.cfg), 'update-proof')
        call = self.update_call(P)
        self.assertEqual((call['spec']['from_build_id'], call['spec']['build_id']), ('20261202033800', '20261221120000'))
        self.assertEqual(P.rec['result'], 'update test passed: updates are on')
        self.assertNotIn('sign', P.rec['phases'])
        self.assertFalse(os.path.exists(os.path.join(P.draft, 'release')))
        self.assertEqual(tail.load_t(self.cfg)['updates']['proven']['kind'], 'update-proof')
        self.assertFalse(os.path.exists(os.path.join(P.draft, 'release')))                            # nothing signed for release
        self.assertEqual(tail.run_tail(self.cfg), 0)               # done: it does not run again
        self.assertEqual(self.runs(), ['update pass'])
        self.assertIn('updates: on since', tail.list_text(self.cfg))

    def test_update_proof_waits_while_a_queued_draft_needs_the_mac(self):
        d = self.queue_new('153.9.0esr', '20261202033800')
        proof, _ = make_app_draft(os.path.join(self.root, 'proof'), '153.9.0esr', '20261221120000', self.cfg.dl)
        tail.register_update_proof(self.cfg, proof)
        os.environ['FAKE_HEADLESS'] = 'doubt'
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless doubt'])          # the proof did not use the Mac
        os.environ['FAKE_HEADLESS'] = 'pass'
        os.environ['OMB_NOW'] = '2026-12-20T02:05:00+00:00'      # the next night: the draft, then the proof from it
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(self.runs(), ['headless doubt', 'headless pass', 'update pass'])
        P = tail.Draft(tail.Ctx(self.cfg), 'update-proof')
        self.assertEqual(self.update_call(P)['spec']['from_build_id'], '20261202033800')

    def test_update_from_picks_the_newest_older_build(self):
        self.publish_old()
        newer_same_version, _ = make_app_draft(os.path.join(self.root, 'x'), '153.9.0esr', '20261225000000', self.cfg.dl)
        D = tail.enqueue(self.cfg, '153.9.0esr', newer_same_version)
        to = tail.updates.app_info(os.path.join(newer_same_version, 'GloRev-153.9.0esr-macos10.9-x86_64.zip'))
        fr = tail.update_from(tail.Ctx(self.cfg), D, to)
        self.assertEqual((fr['version'], fr['build_id'], fr['how']), ('153.9.0esr', '20261202033800', 'published'))
        older_build = dict(to, build_id='20261101000000')           # an older build of the same version: nothing
        self.assertIsNone(tail.update_from(tail.Ctx(self.cfg), D, older_build))

    def use_clone(self):
        """A git clone of this repository as the tail's repository (publishing pushes its commit)."""
        clone = os.path.join(self.root, 'clone')
        subprocess.run(['git', 'clone', '-q', '--no-local', REPO, clone], check=True)
        for sub in ('keys', 'update', 'brand', os.path.join('patches', 'hardening'), 'release'):
            src = os.path.join(self.repo, sub)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(clone, sub), dirs_exist_ok=True)
        self.cfg.repo = clone

    def test_publish_gate_refuses_and_nothing_goes_out(self):
        self.publish_old()
        self.queue_new()
        self.use_clone()
        self.assertEqual(tail.run_tail(self.cfg), 0)               # tested and signed, publishing off
        pub = os.path.join(self.root, 'pub')
        gate_log = os.path.join(self.root, 'gate-args')
        os.environ.update(OMB_PUBLISH='1', OMB_PUBLISH_DIR=pub, OMB_PUBLISH_GIT='scratch',
                          OMB_PUBLISH_GATE=f'{sys.executable} -c "import sys; open(\'{gate_log}\', \'a\').write(sys.argv[1] + \'\\n\'); sys.exit(3)"')
        self.assertEqual(tail.run_tail(self.cfg, only='publish', version='153.10.0esr'), 22)
        self.assertEqual(open(gate_log).read().split(), [self.commit])
        self.assertFalse(os.path.exists(os.path.join(pub, 'releases')))
        self.assertFalse(os.path.exists(os.path.join(pub, 'git')) and subprocess.run(
            ['git', '--git-dir', os.path.join(pub, 'git'), 'show-ref'], capture_output=True, text=True).stdout)
        self.assertIn('the publish gate (OMB_PUBLISH_GATE) refused commit',
                      open(os.path.join(self.home, 'tail', '153.10.0esr', 'FAILED.md')).read())

    def test_publish_gate_passes_and_the_update_is_published(self):
        self.publish_old()
        d = self.queue_new()
        pub = os.path.join(self.root, 'pub')
        self.use_clone()
        gate_log = os.path.join(self.root, 'gate-args')
        os.environ.update(OMB_PUBLISH='1', OMB_PUBLISH_DIR=pub, OMB_PUBLISH_GIT='scratch',
                          OMB_PUBLISH_GATE=f'{sys.executable} -c "import sys; open(\'{gate_log}\', \'a\').write(sys.argv[1] + \'\\n\')"')
        self.assertEqual(tail.run_tail(self.cfg), 0)
        self.assertEqual(open(gate_log).read().split(), [self.commit])
        rel = json.load(open(os.path.join(pub, 'releases', 'v153.10.0esr', 'release.json')))
        names = [a['name'] for a in rel['assets']]
        self.assertIn('GloRev-153.10.0esr.complete.mar', names)
        self.assertIn('update-Darwin_x86_64-gcc3-esr.xml', names)
        latest = os.path.join(pub, 'releases', 'latest', 'update-Darwin_x86_64-gcc3-esr.xml')
        self.assertEqual(tail.updates.offered(latest)[1], '20261230010000')
        st = tail.load_t(self.cfg)
        self.assertTrue(st['published']['153.10.0esr']['update']['offered'])
        D = tail.Draft(tail.Ctx(self.cfg), '153.10.0esr')
        self.assertTrue(D.rec['phases']['publish']['gate']['ok'])


if __name__ == '__main__':
    unittest.main()
