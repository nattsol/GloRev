"""Tests for release/updates.py: python3 -m unittest discover -s release/tests (offline).

With OMB_TEST_MAR_TOOLS set to a folder holding Mozilla's update tools as release/updates.py keeps them
(<folder>/<sha>/bin/signmar and <folder>/<sha>/src/tools/update-packaging/), the real tools also make, sign and
check an update of a small app with throwaway keys."""
import glob, os, shutil, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import updates  # noqa: E402
from test_tail import app_zip, REPO  # noqa: E402


class Packages(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_oldest_package_is_the_floor_in_the_name_or_buildinfo(self):
        for z in ('GloRev-153.10.0esr-macos-x86_64.zip', 'GloRev-153.10.0esr-macos10.9-x86_64.zip'):
            open(os.path.join(self.d, z), 'w').write('x')
        open(os.path.join(self.d, 'BUILDINFO.txt'), 'w').write('legacy-support floor 10.10: a\nlegacy-support floor 10.9: b\n')
        self.assertEqual(updates.oldest_package(self.d), 'GloRev-153.10.0esr-macos10.9-x86_64.zip')
        os.remove(os.path.join(self.d, 'GloRev-153.10.0esr-macos10.9-x86_64.zip'))
        self.assertEqual(updates.oldest_package(self.d), 'GloRev-153.10.0esr-macos-x86_64.zip')

    def test_app_info_reads_version_build_bundle_and_channels(self):
        z = os.path.join(self.d, 'a.zip')
        app_zip(z, '20261230010000', version='153.10.0', channels='nattsol-browser-esr,other-channel')
        i = updates.app_info(z)
        self.assertEqual((i['version'], i['build_id'], i['bundle_id']), ('153.10.0', '20261230010000', 'io.github.nattsol.browser'))
        self.assertEqual(i['channels'], ['nattsol-browser-esr', 'other-channel'])
        self.assertTrue(i['updater'] and i['precomplete'])
        self.assertIn('Contents/MacOS/glorev', i['files'])

    def test_release_base_and_offered(self):
        self.assertEqual(updates.release_base(
            'https://github.com/nattsol/GloRev/releases/latest/download/update-%BUILD_TARGET%-%CHANNEL%.xml'),
            'https://github.com/nattsol/GloRev/releases')
        self.assertRaises(updates.UpdateError, updates.release_base, 'https://example.invalid/update.xml')
        m = os.path.join(self.d, 'x.mar'); open(m, 'w').write('mar')
        x = os.path.join(self.d, 'u.xml')
        updates.update_xml(x, m, 'https://github.com/o/r/releases/download/v1/x.mar', '153.10.0', '153.10.0esr',
                           '20261230010000', 'https://github.com/o/r/releases/tag/v1', repo=REPO)
        self.assertEqual(updates.offered(x), ('https://github.com/o/r/releases/download/v1/x.mar', '20261230010000', '153.10.0'))
        updates.empty_xml(x, repo=REPO)
        self.assertIsNone(updates.offered(x))

    def test_stale_key_databases_are_swept(self):
        old, new, other = (os.path.join(self.d, n) for n in ('mar-key.old', 'mar-key.new', 'not-a-key'))
        for p in (old, new, other):
            os.makedirs(p)
        os.utime(old, (0, 0)); os.utime(other, (0, 0))
        self.assertEqual(updates.sweep_stale_keys(self.d), [old])
        self.assertTrue(os.path.isdir(new) and os.path.isdir(other))

    def test_our_certificates_from_the_patch(self):
        c = updates.certs_from_patch(open(os.path.join(REPO, 'patches', 'hardening', 'services-mar-certs.patch')).read(), self.d)
        for role in ('primary', 'secondary'):
            self.assertTrue(open(c[role]).read().startswith('-----BEGIN CERTIFICATE-----'))


TOOLS = os.environ.get('OMB_TEST_MAR_TOOLS', '')


@unittest.skipUnless(TOOLS and glob.glob(os.path.join(TOOLS, '*', 'bin', 'signmar')) and shutil.which('certutil'),
                     'OMB_TEST_MAR_TOOLS not set (Mozilla\'s update tools) or certutil missing')
class RealTools(unittest.TestCase):
    def test_make_sign_check_and_refuse(self):
        d = tempfile.mkdtemp()
        try:
            sub = os.path.dirname(os.path.dirname(glob.glob(os.path.join(TOOLS, '*', 'bin', 'signmar'))[0]))
            t = updates.Tools(TOOLS, 'unused', os.path.basename(sub) + '0' * 48, REPO)
            t.dir, t.src = sub, os.path.join(sub, 'src')
            t.signmar = os.path.join(sub, 'bin', 'signmar')
            t.mfu = os.path.join(t.src, 'tools', 'update-packaging', 'make_full_update.sh')
            z = os.path.join(d, 'App-macos10.9-x86_64.zip')
            app_zip(z, '20261230010000', version='153.10.0')
            info = updates.app_info(z)
            rel = updates.make_mar(t, z, os.path.join(d, 'r.mar'), '153.10.0', 'nattsol-browser-esr', os.path.join(d, 'w'))
            updates.check_mar(t, rel, info, 'nattsol-browser-esr')
            un = updates.rebrand_mar(t, rel, os.path.join(d, 'u.mar'), '153.10.0', 'nattsol-browser-esr',
                                     'io.github.nattsol.browser.omb-test', os.path.join(d, 'w3'))
            updates.check_mar(t, un, info, 'nattsol-browser-esr')
            x = os.path.join(d, 'x'); os.makedirs(x)
            import subprocess
            subprocess.run([t.signmar, '-x', un], cwd=x, check=True)
            plist = subprocess.run(['xz', '-d', '-c', os.path.join(x, 'Contents', 'Info.plist')], capture_output=True).stdout
            self.assertIn(b'io.github.nattsol.browser.omb-test', plist)
            k1, k2 = updates.throwaway_key(t, d), updates.throwaway_key(t, d)
            s = updates.sign_throwaway(t, un, os.path.join(d, 's.mar'), *k1)
            self.assertTrue(updates.verify(t, s, [k1[2]])[0])
            self.assertFalse(updates.verify(t, s, [k2[2]])[0])
            ours = updates.certs_from_patch(open(os.path.join(REPO, 'patches', 'hardening', 'services-mar-certs.patch')).read(),
                                            os.path.join(d, 'certs'))
            self.assertFalse(updates.verify(t, s, [ours['primary'], ours['secondary']])[0])
            self.assertEqual(updates.product_info(t, s), ('nattsol-browser-esr', '153.10.0'))
            tiny = updates.tiny_mar(t, os.path.join(d, 't.mar'), '153.10.0', 'nattsol-browser-esr', os.path.join(d, 'w2'))
            self.assertEqual(set(updates.mar_entries(t, tiny)), {'updatev3.manifest', 'Contents/Resources/precomplete',
                                                                 'Contents/Resources/omb-refused-update.txt'})
        finally:
            shutil.rmtree(d)


if __name__ == '__main__':
    unittest.main()
