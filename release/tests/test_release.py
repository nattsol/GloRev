#!/usr/bin/env python3
"""Tests for release/: python3 -m unittest discover -s release/tests   (offline; OMB_TEST_NET=1 adds network tests)."""
import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
REL = os.path.dirname(HERE)
REPO = os.path.dirname(REL)
sys.path.insert(0, REL)
import lockgen, notes, release  # noqa: E402

LOCK = os.path.join(REPO, 'build', 'locks', '153.9.0esr.lock')
B = chr(36) + '{'

SAMPLE = """## mfsa2026-138.yml
announced: December 08, 2026
impact: high
fixed_in:
- Firefox ESR 153.9
title: Security Vulnerabilities fixed in Firefox ESR 153.9
description: |
  **Note**: a block that must be skipped
  title: not a real title
advisories:
  CVE-2026-147139:
    title: 'Privilege escalation in the Machine Learning: General component'
    impact: high
    reporter: Florian Port
    description: |
      text: with a colon
    bugs:
      - url: 1995450
  CVE-2026-135501:
    title: Sandbox escape due to use-after-free in the Audio/Video: cubeb
      component, folded
    impact: moderate
    bugs:
      - url: 2054661
  MFSA-RESERVE-2026-1:
    title: "Memory safety bugs fixed in Firefox ESR 153.9"
    impact: high
"""


class Versions(unittest.TestCase):
    def test_order_and_tags(self):
        vs = ['153.10.0esr', '153.9.0esr', '153.5.1esr', '153.0esr']
        self.assertEqual(sorted(vs, key=release.vkey), ['153.0esr', '153.5.1esr', '153.9.0esr', '153.10.0esr'])
        self.assertEqual(release.moz_tag('153.10.0esr'), 'FIREFOX_153_10_0esr_RELEASE')
        self.assertEqual(release.moz_tag('153.0esr'), 'FIREFOX_153_0esr_RELEASE')
        self.assertRaises(ValueError, release.vkey, '153.10.0')
        self.assertIn('Firefox ESR 153.9', notes.esr_label('153.9.0esr'))
        self.assertIn('Firefox ESR 153', notes.esr_label('153.0esr'))
        self.assertEqual(notes.esr_label('153.5.1esr'), ['Firefox ESR 153.5.1'])

    def test_candidates(self):
        same, newer = release.esr_candidates({'FIREFOX_ESR': '175.0esr', 'FIREFOX_ESR153': '153.12.0esr',
                                              'FIREFOX_ESR115': '115.47.0esr', 'LATEST': '162.0.1'}, 153)
        self.assertEqual((same, newer), (['153.12.0esr'], [175]))
        same, newer = release.esr_candidates({'FIREFOX_ESR': '153.9.0esr', 'FIREFOX_ESR_NEXT': ''}, 153)
        self.assertEqual((same, newer), (['153.9.0esr'], []))


class Lock(unittest.TestCase):
    def test_read(self):
        d = lockgen.read_lock(LOCK)
        self.assertEqual(d['set']['MOZ_VERSION'], '153.9.0esr')
        self.assertEqual(len([v for v in d['file'].values() if v['role'] == 'toolchains']),
                         len([v for v in d['file'].values() if v['role'] == 'provenance']))
        self.assertEqual(lockgen.floors(LOCK), ['10.10', '10.9'])

    def test_dl_name_matches_build_sh(self):
        url = 'https://archive.mozilla.org/pub/firefox/releases/153.9.0esr/source/firefox-153.9.0esr.source.tar.xz'
        sha = lockgen.read_lock(LOCK)['file']['firefox-source']['sha']
        fn = ('dl_name(){ local sha="$1" url="$2"; echo "' + B + 'sha:0:16}-$(basename "' + B +
              'url%%\\?*}")"; }; dl_name "$1" "$2"')
        out = subprocess.run(['bash', '-c', fn, '_', sha, url + '?x=1'], capture_output=True, text=True).stdout.strip()
        self.assertTrue(out)
        self.assertEqual(lockgen.dl_name(sha, url + '?x=1'), out)

    def test_image_name_matches_build_sh(self):
        s = lockgen.read_lock(LOCK)['set']
        cf = os.path.join(REPO, 'build', 'Containerfile')
        sh = subprocess.run(['bash', '-c', 'cat "$1" <(echo "$2 $3") | sha256sum | cut -c1-12', '_', cf,
                             s['CONTAINER_BASE'], s['DEBIAN_SNAPSHOT']], capture_output=True, text=True).stdout.strip()
        self.assertEqual(lockgen.image_name(s['CONTAINER_BASE'], s['DEBIAN_SNAPSHOT'], cf), 'omb-build:' + sh)


class LockUpdateOutput(unittest.TestCase):
    def test_sdk_comment_stays_out_of_the_toolchain_block(self):
        tl = ['# toolchain-linux64-clang-21: task A, index x, expires 2027-11-28',
              'file clang aa https://tc/task/A/artifacts/public/build/clang.tar.zst toolchains',
              'file clang-cot bb https://tc/task/A/artifacts/public/chain-of-trust.json provenance clang',
              '# toolchain-macosx64-sdk-26.5: Apple Command Line Tools package, as pinned by Mozilla (sha512 5db8...)',
              'set MACOS_SDK_PREFIX Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk',
              'set MACOS_SDK_PKG_SHA512 5db8', 'file macos-sdk-pkg <sha256-of-download> https://apple/x.pkg sdk']
        block, sdk = lockgen.split_lock_update(tl)
        self.assertEqual(block, tl[:3])
        self.assertEqual(sdk, {'prefix': 'Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk', 'sha512': '5db8',
                               'url': 'https://apple/x.pkg'})


def _patch(subject, files):
    """A small patch with a header; files: {path: (removed, added)}."""
    body = [f'Subject: {subject}', '', 'What: x', 'Why: y', 'OS-Range: 10.10', 'Origin: ours', 'Security: no', 'Test: t', '---']
    for p, (rm, add) in files.items():
        body += [f'diff --git a/{p} b/{p}', 'index 1111111..2222222 100644', f'--- a/{p}', f'+++ b/{p}', '@@ -1,3 +1,3 @@',
                 ' context', f'-{rm}', f'+{add}', ' context']
    return '\n'.join(body) + '\n'


class CarryAudit(unittest.TestCase):
    def setUp(self):
        import carry, shutil
        self.carry = carry
        self.t = tempfile.mkdtemp()
        for d in ('old', 'new'):
            os.makedirs(os.path.join(self.t, d, 'compat'))
            open(os.path.join(self.t, d, 'series'), 'w').write('# comment\ncompat/a.patch\ncompat/b.patch\n')
        self.write('old', 'a', {'x/one.cpp': ('old1', 'new1'), 'x/two.cpp': ('old2', 'new2')})
        self.write('old', 'b', {'y/three.mm': ('old3', 'new3')})

    def write(self, d, n, files, subject=None):
        open(os.path.join(self.t, d, 'compat', f'{n}.patch'), 'w').write(_patch(subject or f'patch {n}', files))

    def audit(self, conflicts):
        sys.path.insert(0, os.path.join(REPO, 'tools'))
        import serieslib
        return self.carry.audit(os.path.join(self.t, 'old'), os.path.join(self.t, 'new'), conflicts, serieslib.missing_fields)

    def test_change_in_a_conflict_file_passes(self):
        self.write('new', 'a', {'x/one.cpp': ('old1', 'new1 carried'), 'x/two.cpp': ('old2', 'new2')})
        self.write('new', 'b', {'y/three.mm': ('old3', 'new3')})
        ok, probs, md = self.audit(['x/one.cpp'])
        self.assertTrue(ok, probs)
        self.assertIn('x/one.cpp', md)

    def test_change_outside_the_conflict_files_fails(self):
        self.write('new', 'a', {'x/one.cpp': ('old1', 'new1'), 'x/two.cpp': ('old2', 'new2')})
        self.write('new', 'b', {'y/three.mm': ('old3', 'new3 sneaked in')})
        ok, probs, md = self.audit(['x/one.cpp'])
        self.assertFalse(ok)
        self.assertIn('y/three.mm', ' '.join(probs))

    def test_header_change_fails(self):
        self.write('new', 'a', {'x/one.cpp': ('old1', 'new1'), 'x/two.cpp': ('old2', 'new2')}, subject='renamed')
        self.write('new', 'b', {'y/three.mm': ('old3', 'new3')})
        ok, probs, _ = self.audit([])
        self.assertFalse(ok)
        self.assertIn('header changed', ' '.join(probs))

    def carry_new(self, new):
        open(os.path.join(self.t, 'new', 'CARRY'), 'w').write(f'LINE=153\nCONFLICTS=y/three.mm\nNEW={new}\n')
        open(os.path.join(self.t, 'new', 'series'), 'w').write('compat/a.patch\ncompat/b.patch\ncompat/c.patch\n')
        self.write('new', 'a', {'x/one.cpp': ('old1', 'new1'), 'x/two.cpp': ('old2', 'new2')})
        self.write('new', 'b', {'y/three.mm': ('old3', 'new3')})

    def test_new_patch_listed_in_carry_on_a_conflict_file_passes(self):
        self.carry_new('compat/c.patch')
        self.write('new', 'c', {'y/three.mm': ('new3', 'new3 for the newer code')})
        ok, probs, md = self.audit(['y/three.mm'])
        self.assertTrue(ok, probs)
        self.assertIn('CARRY NEW', md)

    def test_new_patch_outside_the_conflict_files_fails(self):
        self.carry_new('compat/c.patch')
        self.write('new', 'c', {'x/one.cpp': ('new1', 'sneaked in')})
        ok, probs, _ = self.audit(['y/three.mm'])
        self.assertFalse(ok)
        self.assertIn('not in conflict', ' '.join(probs))

    def test_new_patch_not_named_in_carry_fails(self):
        self.carry_new('')
        self.write('new', 'c', {'y/three.mm': ('new3', 'x')})
        ok, probs, _ = self.audit(['y/three.mm'])
        self.assertFalse(ok)
        self.assertIn('different patches', ' '.join(probs))

    def test_binary_form_with_the_same_blobs_is_the_same(self):
        a = ([], ('b3e6cb0', '6e65353'), False)
        b = ([], ('b3e6cb0', '6e65353'), True)
        self.assertTrue(self.carry.same(a, b))
        self.assertFalse(self.carry.same(a, ([], ('b3e6cb0', '0000000'), True)))


class StartOver(unittest.TestCase):
    def test_moved_repository_and_fresh_clear_the_work(self):
        with tempfile.TemporaryDirectory() as t:
            os.environ['OMB_RELEASE_HOME'] = t
            r = release.Run(release.Config(), '153.10.0esr')
            os.makedirs(r.p('build', 'state')); open(r.p('build', 'state', 'patch.ok'), 'w').close()
            os.makedirs(r.p('snapshot'))
            r.meta['phases'] = {'snapshot': {'ok': True}, 'compile': {'ok': True}}
            r.meta['commit'] = '0' * 40
            self.assertTrue(r.repo_moved())
            r.start_over('test')
            self.assertFalse(os.path.exists(r.p('build')))
            self.assertFalse(os.path.exists(r.p('snapshot')))
            self.assertEqual(r.meta['phases'], {})
            self.assertIsNone(r.repo_moved())
            self.assertTrue(os.path.isdir(r.logs))


class ContainerBase(unittest.TestCase):
    def test_quoted_and_plain(self):
        with tempfile.TemporaryDirectory() as t:
            d = os.path.join(t, 'taskcluster', 'kinds', 'docker-image'); os.makedirs(d)
            for snap, want in (("'20230611T210420Z'", '20230611T210420Z'), ('20261104T203743Z', '20261104T203743Z')):
                open(os.path.join(d, 'kind.yml'), 'w').write(
                    'tasks:\n    debian12-raw:\n        symbol: I(deb12-raw)\n        definition: debian-raw\n        args:\n'
                    f'            BASE_IMAGE: "debian:bookworm-x"\n            DIST: bookworm\n            SNAPSHOT: {snap}\n'
                    '    debian12-packages:\n        symbol: I(deb12-pkg)\n')
                self.assertEqual(lockgen.container_base(t), ('debian:bookworm-x', want))


class Advisory(unittest.TestCase):
    def test_parse(self):
        a = notes.parse_advisory(SAMPLE)
        self.assertEqual(a['fixed_in'], ['Firefox ESR 153.9'])
        self.assertEqual(a['title'], 'Security Vulnerabilities fixed in Firefox ESR 153.9')
        self.assertEqual([c['id'] for c in a['advisories']], ['CVE-2026-147139', 'CVE-2026-135501', 'MFSA-RESERVE-2026-1'])
        self.assertEqual(a['advisories'][0]['title'], 'Privilege escalation in the Machine Learning: General component')
        self.assertEqual(a['advisories'][1]['title'], 'Sandbox escape due to use-after-free in the Audio/Video: cubeb component, folded')
        self.assertEqual(a['advisories'][1]['impact'], 'moderate')
        self.assertEqual(a['advisories'][2]['title'], 'Memory safety bugs fixed in Firefox ESR 153.9')


class FailureReport(unittest.TestCase):
    def test_every_class_has_a_fix_and_a_code(self):
        for cls in ('tool', 'network', 'verify', 'series', 'lock', 'build', 'check', 'draft', 'esr_move'):
            self.assertIn(cls, release.USUAL_FIX)
            self.assertNotEqual(release.EXIT[cls], 0)
        self.assertEqual(len(set(release.EXIT.values())), len(release.EXIT))

    def test_fail_writes_report(self):
        with tempfile.TemporaryDirectory() as t:
            os.environ['OMB_RELEASE_HOME'] = t
            cfg = release.Config()
            r = release.Run(cfg, '153.10.0esr')
            rc = r.fail('series', release.Fail('series', 'patch x does not apply', ['/e/1'], 'detail'))
            self.assertEqual(rc, 13)
            text = open(os.path.join(t, 'runs', '153.10.0esr', 'FAILED.md')).read()
            for s in ('FAILED in phase "series"', 'patch x does not apply', '/e/1', 'Usual fix', 'release/release.py run 153.10.0esr'):
                self.assertIn(s, text)


@unittest.skipUnless(os.environ.get('OMB_TEST_NET'), 'network tests: set OMB_TEST_NET=1')
class Net(unittest.TestCase):
    def test_every_2026_advisory_parses(self):
        import re, urllib.request
        names = [e['name'] for e in json.load(urllib.request.urlopen(notes.ADV_API + '/2026')) if e['name'].endswith('.yml')]
        bad = []
        for n in names:
            text = urllib.request.urlopen(f'{notes.ADV_RAW}/2026/{n}').read().decode()
            a = notes.parse_advisory(text)
            body = text.split('\nadvisories:', 1)[1] if '\nadvisories:' in text else ''
            want = len(re.findall(r'(?m)^  [^\s#][^:]*:\s*$', body))
            if not a['fixed_in'] or not a['title'] or len(a['advisories']) != want or any(not c['title'] for c in a['advisories']):
                bad.append((n, len(a['advisories']), want, a['fixed_in'][:2]))
        self.assertEqual(bad, [])
        self.assertGreater(len(names), 50)

    def test_finds_153_9(self):
        found = notes.find_advisories([('153.9.0esr', '2026-12-08')], lambda m: None)
        self.assertEqual([a['file'] for a in found['153.9.0esr']], ['mfsa2026-138.yml'])


if __name__ == '__main__':
    unittest.main()
