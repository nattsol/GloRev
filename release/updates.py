#!/usr/bin/env python3
"""Signed complete updates (MAR files) for a release draft, made and checked on Linux. Used by release/tail.py.

Mozilla's own tools, from the release's verified source tarball, do the work: tools/update-packaging/
make_full_update.sh packages the app, and modules/libmar built by update/build-signmar.sh (Mozilla's MAR tool with
signing) signs and verifies. The keys and the reasons are in docs/UPDATES.md.

Which package: one update address serves every Mac, and the browser cannot tell apart the packages for different
macOS versions (the address carries no OS version), so the update is made from the package for the oldest macOS the
release supports (oldest_package): the one package that runs on every Mac that asks.
"""
import hashlib, json, os, plistlib, re, shutil, subprocess, tempfile, time, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOL_PATHS = ('tools/update-packaging', 'modules/libmar', 'other-licenses/nsis/Contrib/CityHash')


class UpdateError(Exception):
    def __init__(self, what, evidence=(), detail=''):
        super().__init__(what)
        self.what, self.evidence, self.detail = what, list(evidence), detail


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def _vt(v):
    return tuple(int(x) for x in re.findall(r'\d+', v))


def oldest_package(draft):
    """The zip in a draft for the oldest macOS: '<base>-macos<floor>-x86_64.zip' carries its floor in its name; the main
    zip '<base>-macos-x86_64.zip' has the first floor BUILDINFO.txt lists ('legacy-support floor X')."""
    zips = sorted(z for z in os.listdir(draft) if z.endswith('.zip'))
    main = [z for z in zips if not re.search(r'-macos\d+\.\d+-', z)]
    by_floor = {}
    for z in zips:
        m = re.search(r'-macos(\d+\.\d+)-', z)
        if m:
            by_floor[m.group(1)] = z
    floors = []
    bi = os.path.join(draft, 'BUILDINFO.txt')
    if os.path.exists(bi):
        floors = re.findall(r'^legacy-support floor (\d+\.\d+):', open(bi).read(), re.M)
    if len(main) == 1:
        by_floor.setdefault(floors[0] if floors else '99.0', main[0])
    if not by_floor:
        raise UpdateError(f'no package in {draft} (zips: {zips})', [draft])
    return by_floor[min(by_floor, key=_vt)]


def app_info(zip_path):
    """What the update file has to say about the app in a package, read from the package itself."""
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        apps = sorted({n.split('/', 1)[0] for n in names if n.split('/', 1)[0].endswith('.app')})
        if len(apps) != 1:
            raise UpdateError(f'{os.path.basename(zip_path)} does not hold exactly one app ({apps})', [zip_path])
        app = apps[0]
        ini, sect = {}, ''
        for line in z.read(app + '/Contents/Resources/application.ini').decode().splitlines():
            m = re.match(r'\s*\[(.+)\]\s*$', line)
            if m:
                sect = m.group(1)
            elif '=' in line and not line.startswith(';'):
                k, v = line.split('=', 1)
                ini[f'{sect}.{k.strip()}'] = v.strip()
        plist = plistlib.loads(z.read(app + '/Contents/Info.plist'))
        updater = app + '/Contents/MacOS/updater.app/Contents/MacOS/org.mozilla.updater'
        # the MAR channels the updater accepts are compiled into UpdateSettings.framework (UpdateSettings.mm:
        # "[Settings]\nACCEPTED_MAR_CHANNEL_IDS=%s" and the list after it among the binary's constant strings)
        us = app + '/Contents/MacOS/updater.app/Contents/Frameworks/UpdateSettings.framework/UpdateSettings'
        channels = []
        if us in names:
            data = z.read(us)
            i = data.find(b'ACCEPTED_MAR_CHANNEL_IDS=%s')
            if i >= 0:
                m = re.search(rb'\x00+([\x21-\x7e]+)\x00', data[i + 27:i + 27 + 4096])
                if m:
                    channels = [c for c in re.split(r'[ ,\t]+', m.group(1).decode()) if c]
        files = sorted(n[len(app) + 1:] for n in names if n.startswith(app + '/') and not n.endswith('/'))
    info = {'app': app, 'version': ini.get('App.Version', ''), 'build_id': ini.get('App.BuildID', ''),
            'vendor': ini.get('App.Vendor', ''), 'name': ini.get('App.Name', ''),
            'bundle_id': plist.get('CFBundleIdentifier', ''), 'channels': channels,
            'updater': updater in names, 'precomplete': 'Contents/Resources/precomplete' in files, 'files': files}
    if not re.fullmatch(r'\d{14}', info['build_id']) or not info['version']:
        raise UpdateError(f'{os.path.basename(zip_path)}: no Version and 14-digit BuildID in application.ini', [zip_path])
    return info


class Tools:
    """Mozilla's update packaging scripts and the MAR tool, from one Mozilla source tarball, kept in cache/<sha>/."""

    def __init__(self, cache, tarball, tarball_sha256, repo=REPO):
        self.dir = os.path.join(cache, tarball_sha256[:16])
        self.src = os.path.join(self.dir, 'src')
        self.signmar = os.path.join(self.dir, 'bin', 'signmar')
        self.mfu = os.path.join(self.src, 'tools', 'update-packaging', 'make_full_update.sh')
        self.repo, self.tarball, self.sha = repo, tarball, tarball_sha256
        self.update = os.path.join(repo, 'update')

    def ready(self):
        return os.path.exists(os.path.join(self.dir, 'OK'))

    def make(self):
        """Unpack the three folders from the tarball (its sha256 checked first) and build signmar."""
        if self.ready():
            return self
        if sha256_file(self.tarball) != self.sha:
            raise UpdateError(f'{self.tarball} does not have the sha256 BUILDINFO.txt names', [self.tarball])
        shutil.rmtree(self.dir, ignore_errors=True)
        tmp = self.dir + '.tmp'
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        r = subprocess.run(['tar', '-xf', self.tarball, '-C', tmp, '--wildcards'] +
                           [f'firefox-*/{p}' for p in TOOL_PATHS], capture_output=True, text=True, timeout=3600)
        tops = [d for d in os.listdir(tmp) if d.startswith('firefox-')]
        if r.returncode or len(tops) != 1:
            raise UpdateError('unpacking the update tools from Mozilla\'s source tarball failed', [self.tarball],
                              r.stderr[-2000:])
        os.makedirs(self.dir)
        os.rename(os.path.join(tmp, tops[0]), self.src)
        shutil.rmtree(tmp)
        r = subprocess.run(['bash', os.path.join(self.update, 'build-signmar.sh'), self.src,
                            os.path.join(self.dir, 'bin')], capture_output=True, text=True, timeout=1800)
        if r.returncode or not os.path.exists(self.signmar):
            raise UpdateError('building signmar (update/build-signmar.sh) failed', [self.dir], r.stdout[-1500:] + r.stderr[-1500:])
        open(os.path.join(self.dir, 'OK'), 'w').write(f'{self.tarball} {self.sha}\n')
        return self


def make_mar(t, zip_path, out, version, channel, work, bundle_id=None):
    """The complete update of the app in zip_path, unsigned: Mozilla's make_full_update.sh over the unpacked app (Unix
    modes from the zip). bundle_id: write this CFBundleIdentifier into the app first (only for a test update, so a
    test copy keeps its own identity after it updates)."""
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        r = subprocess.run(['unzip', '-q', zip_path, '-d', work], capture_output=True, text=True, timeout=1800)
        apps = [a for a in os.listdir(work) if a.endswith('.app')]
        if r.returncode or len(apps) != 1:
            raise UpdateError(f'unzipping {os.path.basename(zip_path)} failed', [zip_path], r.stderr[-1000:])
        app = os.path.join(work, apps[0])
        if bundle_id:
            p = os.path.join(app, 'Contents', 'Info.plist')
            raw = open(p, 'rb').read()
            fmt = plistlib.FMT_BINARY if raw.startswith(b'bplist') else plistlib.FMT_XML
            d = plistlib.loads(raw)
            d['CFBundleIdentifier'] = bundle_id
            open(p, 'wb').write(plistlib.dumps(d, fmt=fmt))
        out = os.path.abspath(out)
        if os.path.exists(out):
            os.remove(out)
        env = dict(os.environ, MAR=t.signmar, MOZ_PRODUCT_VERSION=version, MAR_CHANNEL_ID=channel)
        # Mozilla's settings (xz -T1 -7e, one file after another): about an hour of a busy machine for a whole app
        r = subprocess.run(['bash', t.mfu, '-q', out, app], capture_output=True, text=True, env=env, timeout=6 * 3600)
        if r.returncode or not os.path.exists(out):
            raise UpdateError('make_full_update.sh failed', [zip_path], r.stdout[-1500:] + r.stderr[-1500:])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def rebrand_mar(t, src, out, version, channel, bundle_id, work):
    """A copy of an unsigned update with only Contents/Info.plist changed (its CFBundleIdentifier set to bundle_id),
    compressed as make_full_update.sh compresses it, every other entry byte for byte, in the same order. The update
    test installs this one, so the update a release offers and the one tested differ only in the test copy's id."""
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        order = list(mar_entries(t, src))
        r = subprocess.run([t.signmar, '-x', os.path.abspath(src)], cwd=work, capture_output=True, text=True)
        if r.returncode or 'Contents/Info.plist' not in order:
            raise UpdateError(f'extracting {os.path.basename(src)} failed', [src], r.stderr[-800:])
        p = os.path.join(work, 'Contents', 'Info.plist')
        raw = subprocess.run(['xz', '-d', '-c', p], capture_output=True, check=True).stdout
        fmt = plistlib.FMT_BINARY if raw.startswith(b'bplist') else plistlib.FMT_XML
        d = plistlib.loads(raw)
        d['CFBundleIdentifier'] = bundle_id
        plain = os.path.join(work, 'Info.plist.new')
        open(plain, 'wb').write(plistlib.dumps(d, fmt=fmt))
        with open(p, 'wb') as f:   # common.sh: XZ_OPT="-T1 -7e"; make_full_update.sh's own options
            subprocess.run(['xz', '-T1', '-7e', '--compress', '--lzma2', '--format=xz', '--check=crc64', '--force',
                            '--stdout', plain], stdout=f, check=True)
        os.remove(plain)
        os.chmod(p, 0o644)
        out = os.path.abspath(out)
        if os.path.exists(out):
            os.remove(out)
        r = subprocess.run([t.signmar, '-V', version, '-H', channel, '-C', work, '-c', out] + order,
                           capture_output=True, text=True)
        if r.returncode or not os.path.exists(out):
            raise UpdateError('re-making the update with the test bundle id failed', [src], r.stderr[-800:])
        a, b = mar_entries(t, src), mar_entries(t, out)
        if list(a) != list(b) or any(a[n] != b[n] for n in a if n != 'Contents/Info.plist'):
            raise UpdateError('the test update differs from the release update in more than Contents/Info.plist', [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def mar_entries(t, mar):
    """{name: size} of the files in a MAR (signmar -t)."""
    r = subprocess.run([t.signmar, '-t', mar], capture_output=True, text=True)
    if r.returncode:
        raise UpdateError(f'signmar -t {os.path.basename(mar)} failed', [mar], r.stderr[-500:])
    out = {}
    for line in r.stdout.splitlines():
        m = re.match(r'^(\d+)\s+0?[0-7]{3,4}\s+(.+)$', line)
        if m:
            out[m.group(2)] = int(m.group(1))
    return out


def product_info(t, mar):
    """(channel id, product version) from a MAR's product information block (signmar -T)."""
    r = subprocess.run([t.signmar, '-T', mar], capture_output=True, text=True)
    ch = re.search(r'MAR channel name:\s*(\S+)', r.stdout)
    pv = re.search(r'Product version:\s*(\S+)', r.stdout)
    if r.returncode or not ch or not pv:
        raise UpdateError(f'signmar -T {os.path.basename(mar)} gave no product information', [mar], r.stdout[-500:] + r.stderr[-500:])
    return ch.group(1), pv.group(1)


def check_mar(t, mar, info, channel):
    """The unsigned MAR holds every file of the app and the manifest, nothing else, and names our channel and version."""
    got = set(mar_entries(t, mar))
    want = set(info['files']) | {'updatev3.manifest'}
    if got != want:
        raise UpdateError(f'{os.path.basename(mar)} does not hold exactly the app\'s files: missing '
                          f'{sorted(want - got)[:10]}, extra {sorted(got - want)[:10]}', [mar])
    if product_info(t, mar) != (channel, info['version']):
        raise UpdateError(f'{os.path.basename(mar)} names {product_info(t, mar)}, not ({channel}, {info["version"]})', [mar])


def verify(t, mar, certs):
    """(ok, output): update/verify-mar.sh, which passes when the signature matches one of the certificates."""
    try:
        r = subprocess.run(['bash', os.path.join(t.update, 'verify-mar.sh'), t.signmar, mar] + list(certs),
                           capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired:
        return False, 'update/verify-mar.sh took more than an hour'
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def sign(t, unsigned, signed, key_cmd, certs, nickname=None):
    """Sign with the key key_cmd prints (the secret store's entry: JSON with p12_base64, password, nickname), loaded by
    update/load-mar-key.sh into a database in /dev/shm that is removed when this returns. update/sign-mar.sh checks
    the result against certs and removes it if it does not verify. The key never touches a disk."""
    try:   # a secret store's command line tool can take minutes on a busy machine
        r = subprocess.run(key_cmd, shell=True, capture_output=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise UpdateError('the update-signing key command did not answer within 900 s')
    try:
        entry = json.loads(r.stdout or b'{}')
    except ValueError:
        entry = {}
    if r.returncode or not entry.get('p12_base64'):
        raise UpdateError(f'the update-signing key command gave no key (exit {r.returncode})', [],
                          r.stderr.decode(errors='replace')[-500:])
    nick = nickname or entry.get('nickname') or 'update-primary'
    entry = None
    before = set(os.listdir('/dev/shm'))
    p = subprocess.Popen(['bash', os.path.join(t.update, 'load-mar-key.sh'), '-'], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:   # importing the key (PKCS#12 decryption) takes minutes on a busy machine
        out, err = p.communicate(r.stdout, timeout=3600)
        ld = subprocess.CompletedProcess(p.args, p.returncode, out, err)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, 9)
        p.wait()
        # a killed load-mar-key.sh cannot remove its folder: the folders it made are the new ones
        for d in set(os.listdir('/dev/shm')) - before:
            if d.startswith('mar-key.'):
                shutil.rmtree(os.path.join('/dev/shm', d), ignore_errors=True)
        raise UpdateError('loading the update-signing key into memory took more than an hour (update/load-mar-key.sh)')
    r = None
    db = ld.stdout.decode().strip().splitlines()[-1] if ld.stdout.strip() else ''
    try:
        if ld.returncode or not db.startswith('/dev/shm/') or not os.path.isdir(db):
            raise UpdateError('loading the update-signing key into memory failed (update/load-mar-key.sh)', [],
                              ld.stderr.decode(errors='replace')[-500:])
        with open(os.path.join(db, 'pw')) as pw:
            try:
                s = subprocess.run(['bash', os.path.join(t.update, 'sign-mar.sh'), t.signmar, db, nick, unsigned, signed]
                                   + list(certs), stdin=pw, capture_output=True, text=True, timeout=3600)
            except subprocess.TimeoutExpired:
                raise UpdateError(f'signing {os.path.basename(unsigned)} took more than an hour (update/sign-mar.sh)')
        if s.returncode or not os.path.exists(signed):
            raise UpdateError(f'signing {os.path.basename(unsigned)} failed or did not verify (update/sign-mar.sh)',
                              [unsigned], s.stdout[-1000:] + s.stderr[-1000:])
    finally:
        if db.startswith('/dev/shm/'):
            shutil.rmtree(db, ignore_errors=True)
    return signed


def sweep_stale_keys(where='/dev/shm', max_age=3 * 3600):
    """Remove key databases (mar-key.*, mar-throwaway.*) of ours older than max_age: what a signing step leaves when the
    process that started it is killed after the key was loaded. A signing step never takes that long."""
    gone = []
    for d in os.listdir(where):
        p = os.path.join(where, d)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if d.startswith(('mar-key.', 'mar-throwaway.')) and os.path.isdir(p) and not os.path.islink(p)                 and st.st_uid == os.getuid() and time.time() - st.st_mtime > max_age:
            shutil.rmtree(p, ignore_errors=True)
            gone.append(p)
    return gone


def throwaway_key(t, where='/dev/shm'):
    """A key nobody keeps: (database, nickname, certificate). Remove the database when done. RSA 2048 (ours are 4096):
    any key but ours is refused alike, and a 4096-bit key takes minutes to make on a busy machine."""
    db = tempfile.mkdtemp(prefix='mar-throwaway.', dir=where)
    pw = os.path.join(db, 'pw')
    open(pw, 'w').write(hashlib.sha256(os.urandom(32)).hexdigest())
    noise = os.path.join(db, 'noise')
    open(noise, 'wb').write(os.urandom(2048))
    try:
        for cmd in (['certutil', '-N', '-d', f'sql:{db}', '-f', pw],
                    ['certutil', '-S', '-d', f'sql:{db}', '-n', 'throwaway', '-s', 'CN=throwaway update key (test)', '-x',
                     '-t', ',,', '-k', 'rsa', '-g', '2048', '-Z', 'SHA384', '-v', '12', '-z', noise, '-f', pw]):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
            if r.returncode:
                raise UpdateError('making a throwaway key failed (certutil)', [], r.stdout[-500:] + r.stderr[-500:])
    except (UpdateError, subprocess.SubprocessError, OSError):
        shutil.rmtree(db, ignore_errors=True)
        raise
    os.remove(noise)
    cert = os.path.join(db, 'throwaway.pem')
    r = subprocess.run(['certutil', '-L', '-d', f'sql:{db}', '-n', 'throwaway', '-a'], capture_output=True, text=True)
    open(cert, 'w').write(r.stdout)
    return db, 'throwaway', cert


def sign_throwaway(t, unsigned, signed, db, nick, cert):
    with open(os.path.join(db, 'pw')) as pw:
        try:
            s = subprocess.run(['bash', os.path.join(t.update, 'sign-mar.sh'), t.signmar, db, nick, unsigned, signed, cert],
                               stdin=pw, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            raise UpdateError('signing with the throwaway key took more than an hour')
    if s.returncode:
        raise UpdateError('signing with the throwaway key failed', [unsigned], s.stdout[-800:] + s.stderr[-800:])
    return signed


def tiny_mar(t, out, version, channel, work):
    """A small complete update (one marker file) for refusal tests: if an updater ever accepted it, the app it updated
    would lose every file, which no check could miss."""
    shutil.rmtree(work, ignore_errors=True)
    res = os.path.join(work, 'x.app', 'Contents', 'Resources')
    os.makedirs(res)
    open(os.path.join(res, 'precomplete'), 'w').write('remove "Contents/Resources/omb-refused-update.txt"\n')
    open(os.path.join(res, 'omb-refused-update.txt'), 'w').write('this update must never install\n')
    env = dict(os.environ, MAR=t.signmar, MOZ_PRODUCT_VERSION=version, MAR_CHANNEL_ID=channel)
    r = subprocess.run(['bash', t.mfu, '-q', os.path.abspath(out), os.path.join(work, 'x.app')], capture_output=True,
                       text=True, env=env, timeout=600)
    shutil.rmtree(work, ignore_errors=True)
    if r.returncode:
        raise UpdateError('make_full_update.sh failed on the small test update', [], r.stderr[-800:])
    return out


def certs_from_patch(text, dest):
    """update_primary.pem and update_secondary.pem as patches/hardening/services-mar-certs.patch adds them."""
    os.makedirs(dest, exist_ok=True)
    out = {}
    for role in ('primary', 'secondary'):
        m = re.search(r'^\+\+\+ b/\S*update_%s\.pem\n@@[^\n]*\n((?:\+[^\n]*\n)+)' % role, text, re.M)
        if not m:
            raise UpdateError(f'services-mar-certs.patch has no update_{role}.pem')
        p = os.path.join(dest, f'update_{role}.pem')
        open(p, 'w').write(''.join(l[1:] + '\n' for l in m.group(1).splitlines()))
        out[role] = p
    return out


def release_base(update_url):
    """https://github.com/<owner>/<repo>/releases from the address compiled into the browser
    (.../releases/latest/download/update-%BUILD_TARGET%-%CHANNEL%.xml): the update file names the MAR beside it."""
    m = re.match(r'^(https://github\.com/[^/]+/[^/]+/releases)/latest/download/[^/]+$', update_url or '')
    if not m:
        raise UpdateError(f'OMB_UPDATE_URL {update_url!r} is not a GitHub releases/latest/download address')
    return m.group(1)


def update_xml(out, mar, url, app_version, display_version, build_id, details_url, repo=REPO, test_local=False):
    cmd = ['python3', '-I', os.path.join(repo, 'update', 'make-update-xml.py'), '--mar', mar, '--url', url,
           '--app-version', app_version, '--display-version', display_version, '--build-id', build_id,
           '--details-url', details_url, '-o', out] + (['--test-local'] if test_local else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise UpdateError('update/make-update-xml.py failed', [out], r.stdout + r.stderr)
    return out


def empty_xml(out, repo=REPO):
    r = subprocess.run(['python3', '-I', os.path.join(repo, 'update', 'make-update-xml.py'), '--empty', '-o', out],
                       capture_output=True, text=True)
    if r.returncode:
        raise UpdateError('update/make-update-xml.py --empty failed', [out], r.stdout + r.stderr)
    return out


def offered(xml_path):
    """The (url, buildID, appVersion) an update file offers, or None for an empty one."""
    text = open(xml_path).read()
    u = re.search(r'<patch type="complete" URL="([^"]+)"', text)
    b = re.search(r'buildID="(\d+)"', text)
    a = re.search(r'appVersion="([^"]+)"', text)
    return (u.group(1), b.group(1), a.group(1)) if u and b and a else None
