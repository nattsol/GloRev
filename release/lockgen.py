"""Write the lock file for a new Mozilla ESR point release from the previous release's lock and Mozilla's own data.

Used by release/release.py (phase "lock"). What it regenerates, and from where:

  MOZ_VERSION, MOZ_TAG          the version asked for
  MOZ_COMMIT                    git ls-remote of Mozilla's repository (patches/UPSTREAM MOZILLA_REPO) for the tag
  SOURCE_DATE_EPOCH, BUILD_DATE the time of Mozilla's signature on the source tarball (verified before this runs)
  source, signature, KEY lines  the files verified in phase "source"
  CONTAINER_BASE, DEBIAN_SNAPSHOT   taskcluster/kinds/docker-image/kind.yml, image debian12-raw, in the new source;
                                kept when the snapshot date is unchanged, else the base tag is resolved to a digest
  toolchain lines               build/tools/lock-update.py on Mozilla's task graph (mach taskgraph, run in the build
                                container), then build/tools/cot-verify.py on every chain-of-trust record
  macOS SDK lines               the same task graph; the package's sha256 is reused when URL and sha512 are unchanged,
                                else the package is downloaded and its sha512 checked against Mozilla's pin
  Rust standard library crates  kept when the Rust toolchain is unchanged, else read from the new toolchain's
                                library/Cargo.lock (build/tools/lock-update.py --std-crates)

Everything else in the previous lock (legacy-support, RUST_STD, the macOS floors, the deployment target, the pinned
Mozilla key fingerprint, comments) is carried over unchanged, line for line.
"""
import datetime as dt, hashlib, json, os, re, shutil, subprocess, sys, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MOZ_REPO_DEFAULT = 'https://github.com/mozilla-firefox/firefox'


class LockError(Exception):
    def __init__(self, cls, msg, evidence=()):
        super().__init__(msg)
        self.cls, self.evidence = cls, list(evidence)


def read_lock(path):
    d = {'set': {}, 'file': {}, 'git': {}, 'lines': open(path).read().splitlines()}
    for l in d['lines']:
        f = l.split()
        if not f or f[0].startswith('#'):
            continue
        if f[0] == 'set' and len(f) >= 3:
            d['set'][f[1]] = f[2]
        elif f[0] == 'file' and len(f) >= 4:
            d['file'][f[1]] = {'sha': f[2], 'url': f[3], 'role': f[4] if len(f) > 4 else '', 'of': f[5] if len(f) > 5 else ''}
        elif f[0] == 'git' and len(f) >= 4:
            d['git'][f[1]] = {'commit': f[2], 'url': f[3]}
    for need in ('MOZ_VERSION', 'MOZ_KEY_FPR', 'LEGACY_MIN'):
        if need not in d['set']:
            raise LockError('lock', f'{path}: no "set {need}" line')
    return d


def dl_name(sha, url):
    """build/build.sh's name for a download in the cache: first 16 hex digits of its sha256, then the URL's file name."""
    return f'{sha[:16]}-{os.path.basename(url.split("?")[0])}'


def link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def floors(lock_path):
    s = read_lock(lock_path)['set']
    return [s['LEGACY_MIN']] + ([s['LEGACY_MIN_EXTRA']] if s.get('LEGACY_MIN_EXTRA') else [])


def series_entries(path):
    return [l.strip() for l in open(path) if l.strip() and not l.strip().startswith('#')]


def brand_conf(root):
    out = {}
    p = os.path.join(root, 'brand', 'brand.conf')
    if os.path.exists(p):
        for l in open(p):
            m = re.match(r'\s*([A-Z_]+)="?([^"\n]*)"?\s*$', l)
            if m:
                out[m.group(1)] = m.group(2)
    return out


def sha_file(p, algo='sha256'):
    h = hashlib.new(algo)
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def image_name(base, snap, containerfile):
    """The build image's tag exactly as build/build.sh computes it: Containerfile, then "<base> <snapshot>\n"."""
    data = open(containerfile, 'rb').read() + f'{base} {snap}\n'.encode()
    return 'omb-build:' + hashlib.sha256(data).hexdigest()[:12]


class Ctx:
    def __init__(self, log_path):
        self.log_path = log_path
        os.makedirs(os.path.dirname(log_path), exist_ok=True)

    def log(self, msg):
        with open(self.log_path, 'a') as f:
            f.write(f'[{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}] {msg}\n')

    def run(self, cmd, cls='lock', what=None, timeout=3600, capture=True):
        self.log('$ ' + ' '.join(map(str, cmd)))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        with open(self.log_path, 'a') as f:
            f.write(r.stdout[-20000:] + r.stderr[-20000:])
        if r.returncode:
            err = r.stderr + r.stdout
            if re.search(r'URLError|HTTPError|timed out|Temporary failure in name resolution|Could not resolve|'
                         r'Connection (refused|reset)|unable to access', err):
                cls = 'network'
            raise LockError(cls, (what or f'{cmd[0]} failed') + f' (exit {r.returncode}): ' + err.strip()[-600:])
        return r.stdout


def ensure_image(ctx, base, snap):
    cf = os.path.join(REPO, 'build', 'Containerfile')
    name = image_name(base, snap, cf)
    if subprocess.run(['docker', 'image', 'inspect', name], capture_output=True).returncode:
        ctx.log(f'building {name}')
        ctx.run(['docker', 'pull', '-q', base], 'network', 'docker pull of the container base')
        ctx.run(['docker', 'build', '-t', name, '--build-arg', f'BASE_IMAGE={base}', '--build-arg', f'SNAPSHOT={snap}',
                 '-f', cf, os.path.join(REPO, 'build', 'tools')], 'build', 'docker build of the build image', timeout=7200)
    return name


def container_base(src):
    """(BASE_IMAGE tag, SNAPSHOT) of Mozilla's debian12-raw image in this source tree."""
    p = os.path.join(src, 'taskcluster', 'kinds', 'docker-image', 'kind.yml')
    text = open(p).read()
    m = re.search(r'^    debian12-raw:\n((?:        .*\n|\s*\n)+)', text, re.M)
    if not m:
        raise LockError('lock', f'{p} has no debian12-raw image (Mozilla changed its build image: read kind.yml)', [p])
    block = m.group(1)
    b = re.search(r'BASE_IMAGE:\s*(\S+)', block)
    s = re.search(r'SNAPSHOT:\s*(\S+)', block)
    if not (b and s):
        raise LockError('lock', f'{p}: debian12-raw lacks BASE_IMAGE or SNAPSHOT', [p])
    # YAML may quote either value (153.8.0esr writes SNAPSHOT: '20230611T210420Z')
    return b.group(1).strip('\'"'), s.group(1).strip('\'"')


def split_lock_update(tl):
    """lock-update.py's output -> (the toolchain block, {prefix, sha512, url} of the SDK). A "# toolchain-..." comment
    belongs to the block only when a toolchain line follows it: lock-update.py also prints one above the SDK lines."""
    tool_block, sdk = [], {}
    for i, l in enumerate(tl):
        f = l.split()
        if l.startswith('# toolchain-'):
            nxt = tl[i + 1].split() if i + 1 < len(tl) else []
            if nxt[:1] == ['file'] and len(nxt) >= 5 and nxt[4] == 'toolchains':
                tool_block.append(l)
        elif f[:1] == ['file'] and len(f) >= 5 and f[4] in ('toolchains', 'provenance'):
            tool_block.append(l)
        elif f[:2] == ['set', 'MACOS_SDK_PREFIX']:
            sdk['prefix'] = f[2]
        elif f[:2] == ['set', 'MACOS_SDK_PKG_SHA512']:
            sdk['sha512'] = f[2]
        elif f[:2] == ['file', 'macos-sdk-pkg']:
            sdk['url'] = f[3]
    return tool_block, sdk


def moz_tag(v):
    return 'FIREFOX_' + v[:-3].replace('.', '_') + 'esr_RELEASE'


def make_lock(version, prev_lock, src, source, dl, work, log_path):
    """Returns (lock text, a plain-language list of what changed from the previous lock)."""
    ctx = Ctx(log_path)
    os.makedirs(work, exist_ok=True)
    prev = read_lock(prev_lock)
    ps, pf = prev['set'], prev['file']
    pv = ps['MOZ_VERSION']
    ctx.log(f'lock for {version} from {prev_lock} ({pv})')
    new_set, new_file = {}, {}
    changes = []

    # -- identity of the release
    tag = moz_tag(version)
    up = {}
    upf = os.path.join(REPO, 'patches', 'UPSTREAM')
    if os.path.exists(upf):
        up = dict(l.strip().split('=', 1) for l in open(upf) if '=' in l and not l.startswith('#'))
    repo_url = up.get('MOZILLA_REPO', MOZ_REPO_DEFAULT)
    out = ctx.run(['git', 'ls-remote', repo_url, f'refs/tags/{tag}', f'refs/tags/{tag}^{{}}'], 'network',
                  f'git ls-remote {repo_url}')
    refs = dict((l.split()[1], l.split()[0]) for l in out.splitlines() if l.strip())
    commit = refs.get(f'refs/tags/{tag}^{{}}') or refs.get(f'refs/tags/{tag}')
    if not commit:
        raise LockError('lock', f'tag {tag} not found in {repo_url}')
    epoch = int(source['sig_epoch'])
    new_set.update(MOZ_VERSION=version, MOZ_TAG=tag, MOZ_COMMIT=commit, SOURCE_DATE_EPOCH=str(epoch),
                   BUILD_DATE=dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime('%Y%m%d%H%M%S'))
    new_file['firefox-source'] = (source['sha256'], source['url'])
    new_file['firefox-source-sig'] = (source['asc_sha256'], source['asc_url'])
    new_file['mozilla-key'] = (source['key_sha256'], source['key_url'])
    changes.append(f'source: Mozilla {pv} -> {version} (tag {tag}, commit {commit[:12]}, tarball sha256 {source["sha256"][:16]}...)')
    if source['key_sha256'] != pf['mozilla-key']['sha']:
        changes.append("Mozilla's KEY file changed (new subkeys); the signature still verifies with the pinned key "
                       f"{ps['MOZ_KEY_FPR']}")

    # -- container base
    btag, bsnap = container_base(src)
    if bsnap == ps.get('DEBIAN_SNAPSHOT'):
        new_set['CONTAINER_BASE'], new_set['DEBIAN_SNAPSHOT'] = ps['CONTAINER_BASE'], bsnap
        changes.append(f'build container: unchanged (Debian snapshot {bsnap})')
    else:
        ctx.run(['docker', 'pull', '-q', btag], 'network', f'docker pull {btag}')
        repo = btag.split(':')[0]
        digs = json.loads(ctx.run(['docker', 'image', 'inspect', '--format', '{{json .RepoDigests}}', btag]) or '[]')
        dig = next((d for d in digs if d.startswith(repo + '@sha256:')), '')
        if not dig:
            raise LockError('lock', f'no {repo}@sha256 digest for {btag}: {digs!r}')
        new_set['CONTAINER_BASE'], new_set['DEBIAN_SNAPSHOT'] = dig, bsnap
        changes.append(f'build container: CHANGED to {btag} ({dig}) with Debian snapshot {bsnap} '
                       f'(was {ps.get("DEBIAN_SNAPSHOT")})')

    # -- toolchains and SDK from Mozilla's task graph, computed in a build container. Any of our images runs mach;
    # use one that exists (the newest committed lock's, then the previous lock's) before building one.
    cands = [(ps['CONTAINER_BASE'], ps['DEBIAN_SNAPSHOT'])]
    ldir = os.path.join(REPO, 'build', 'locks')
    for n in sorted((x for x in os.listdir(ldir) if x.endswith('.lock')), key=lambda x: [int(d) for d in re.findall(r'\d+', x)],
                    reverse=True):
        s2 = read_lock(os.path.join(ldir, n))['set']
        cands.insert(0, (s2['CONTAINER_BASE'], s2['DEBIAN_SNAPSHOT'].strip('\'"')))
        break
    cf = os.path.join(REPO, 'build', 'Containerfile')
    have = [c for c in cands if not subprocess.run(['docker', 'image', 'inspect', image_name(c[0], c[1], cf)],
                                                     capture_output=True).returncode]
    image = image_name(*have[0], cf) if have else ensure_image(ctx, *cands[0])
    tg = os.path.join(work, 'taskgraph')
    os.makedirs(os.path.join(tg, 'home'), exist_ok=True)
    tasks = os.path.join(tg, 'tasks.json')
    if not os.path.exists(tasks):
        open(os.path.join(tg, 'params.json'), 'w').write('{"level":"3","files_changed":[]}')
        ctx.run(['docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}', '-e', 'HOME=/w/home',
                 '-e', 'MOZBUILD_STATE_PATH=/w/mozbuild', '-v', f'{os.path.abspath(src)}:/src:ro', '-v', f'{tg}:/w',
                 '-w', '/src', image, 'nice', '-n', '10', './mach', '--no-interactive', 'taskgraph', 'tasks',
                 '-k', 'fetch', '-k', 'toolchain', '-J', '--output-file', '/w/tasks.json.part', '-p', '/w/params.json'],
                'lock', "mach taskgraph (Mozilla's task definitions for this release)", timeout=7200)
        os.replace(tasks + '.part', tasks)
    lu = os.path.join(REPO, 'build', 'tools', 'lock-update.py')
    tl = ctx.run([sys.executable, '-I', lu, tasks], 'lock', 'build/tools/lock-update.py').splitlines()
    tool_block, sdk = split_lock_update(tl)
    tool_files = {l.split()[1]: {'sha': l.split()[2], 'url': l.split()[3]} for l in tool_block if l.startswith('file ')}
    n_tc = sum(1 for l in tool_block if l.startswith('file ') and l.split()[4] == 'toolchains')
    n_pv = sum(1 for l in tool_block if l.startswith('file ') and l.split()[4] == 'provenance')
    if n_tc == 0 or n_tc != n_pv or not {'prefix', 'sha512', 'url'} <= set(sdk):
        raise LockError('lock', f'lock-update.py printed {n_tc} toolchains, {n_pv} chain-of-trust records and SDK '
                        f'{sorted(sdk)}; expected one record per toolchain and all three SDK values')
    prev_tc = {k: v for k, v in pf.items() if v['role'] == 'toolchains'}
    if set(prev_tc) != {k for k, v in tool_files.items() if not k.endswith('-cot')}:
        changes.append(f'toolchains: the SET CHANGED: was {sorted(prev_tc)}, now '
                       f'{sorted(k for k in tool_files if not k.endswith("-cot"))}')
    for name in sorted(k for k in tool_files if not k.endswith('-cot')):
        if name in prev_tc and prev_tc[name]['sha'] == tool_files[name]['sha']:
            changes.append(f'toolchain {name}: unchanged')
        else:
            task = re.search(r'/task/([^/]+)/', tool_files[name]['url'])
            changes.append(f'toolchain {name}: CHANGED (task {task.group(1) if task else "?"}, sha256 '
                           f'{tool_files[name]["sha"][:16]}...; was {prev_tc.get(name, {}).get("sha", "none")[:16]}...)')

    # -- SDK package
    if sdk['url'] == pf['macos-sdk-pkg']['url'] and sdk['sha512'] == ps.get('MACOS_SDK_PKG_SHA512'):
        sdk['sha256'] = pf['macos-sdk-pkg']['sha']
        changes.append(f'macOS SDK: unchanged ({sdk["prefix"].split("/")[-1]})')
    else:
        tmp = os.path.join(dl, 'incoming-sdk.pkg')
        ctx.log(f'download {sdk["url"]}')
        try:
            req = urllib.request.Request(sdk['url'], headers={'User-Agent': 'omb-release/1'})
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, 'wb') as f:
                shutil.copyfileobj(r, f, 1 << 20)
        except (urllib.error.URLError, OSError) as e:
            raise LockError('network', f'downloading the SDK package {sdk["url"]} failed: {e}')
        if sha_file(tmp, 'sha512') != sdk['sha512']:
            raise LockError('verify', f'the SDK package at {sdk["url"]} does not match the sha512 Mozilla pins')
        sdk['sha256'] = sha_file(tmp)
        os.replace(tmp, os.path.join(dl, dl_name(sdk['sha256'], sdk['url'])))
        changes.append(f'macOS SDK: CHANGED to {sdk["prefix"].split("/")[-1]} ({sdk["url"]})')
    new_set['MACOS_SDK_PREFIX'], new_set['MACOS_SDK_PKG_SHA512'] = sdk['prefix'], sdk['sha512']
    new_file['macos-sdk-pkg'] = (sdk['sha256'], sdk['url'])

    # -- Rust standard library crates
    std_block = None
    if tool_files['rustc']['sha'] != pf.get('rustc', {}).get('sha'):
        rz = os.path.join(dl, dl_name(tool_files['rustc']['sha'], tool_files['rustc']['url']))
        if not os.path.exists(rz):
            ctx.log(f'download {tool_files["rustc"]["url"]}')
            try:
                with urllib.request.urlopen(tool_files['rustc']['url'], timeout=1800) as r, open(rz + '.part', 'wb') as f:
                    shutil.copyfileobj(r, f, 1 << 20)
            except (urllib.error.URLError, OSError) as e:
                raise LockError('network', f'downloading the Rust toolchain failed: {e}')
            if sha_file(rz + '.part') != tool_files['rustc']['sha']:
                raise LockError('verify', "the Rust toolchain download does not match its chain-of-trust sha256")
            os.replace(rz + '.part', rz)
        cl = os.path.join(work, 'std-Cargo.lock')
        with open(cl, 'wb') as f:
            r = subprocess.run(['tar', '--zstd', '-xOf', rz, 'rustc/lib/rustlib/src/rust/library/Cargo.lock'], stdout=f)
        if r.returncode or os.path.getsize(cl) == 0:
            raise LockError('lock', "the new Rust toolchain has no rustc/lib/rustlib/src/rust/library/Cargo.lock")
        std_block = ctx.run([sys.executable, '-I', lu, '--std-crates', cl], 'lock', 'lock-update.py --std-crates').splitlines()
        if not [l for l in std_block if l.startswith('file ')]:
            raise LockError('lock', 'lock-update.py --std-crates printed no crates')
        changes.append(f'Rust standard library crates: CHANGED with the Rust toolchain '
                       f'({len([l for l in std_block if l.startswith("file ")])} crates)')
    else:
        changes.append('Rust standard library crates: unchanged (same Rust toolchain)')

    # -- assemble, line for line from the previous lock
    out, did_tc, did_std = [], False, False
    pv_re = re.escape(pv)
    stamp = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    sdk_ver = re.search(r'MacOSX([\d.]+)\.sdk', sdk['prefix'])
    for l in prev['lines']:
        f = l.split()
        if l.startswith('# toolchain-') or (f[:1] == ['file'] and len(f) >= 5 and f[4] in ('toolchains', 'provenance')):
            if not did_tc:
                out += tool_block; did_tc = True
            continue
        if f[:1] == ['file'] and len(f) >= 5 and f[4] == 'stdcrate':
            if std_block is None:
                out.append(l)
            elif not did_std:
                out += [x for x in std_block if x.startswith('file ')]; did_std = True
            continue
        if l.startswith('#'):
            l = re.sub(pv_re, version, l)
            if 'signature time on the source tarball' in l:
                l = re.sub(r'\(\d{4}-\d\d-\d\d \d\d:\d\d UTC\)', f'({stamp})', l)
            if sdk_ver:
                l = re.sub(r'macOS [\d.]+ SDK', f'macOS {sdk_ver.group(1)} SDK', l)
            out.append(l)
        elif f[:1] == ['set'] and len(f) >= 3 and f[1] in new_set:
            out.append(f'set {f[1]} {new_set[f[1]]}')
        elif f[:1] == ['file'] and len(f) >= 4 and f[1] in new_file:
            sha, url = new_file[f[1]]
            out.append(' '.join(['file', f[1], sha, url] + f[4:]))
        else:
            out.append(l)
    if not did_tc:
        raise LockError('lock', 'the previous lock has no toolchain lines to replace')
    text = '\n'.join(out) + '\n'

    # -- every value made it in, and Mozilla's signatures on the toolchain records verify
    chk = os.path.join(work, 'check.lock')
    open(chk, 'w').write(text)
    got = read_lock(chk)
    for k, v in new_set.items():
        if got['set'].get(k) != v:
            raise LockError('lock', f'assembled lock lacks "set {k} {v}" (the previous lock has no such line?)')
    for k, (sha, url) in new_file.items():
        if got['file'].get(k, {}).get('sha') != sha:
            raise LockError('lock', f'assembled lock lacks the new "{k}" line')
    try:
        import cryptography  # noqa: F401  (build/tools/cot-verify.py needs it)
    except ImportError:
        raise LockError('tool', 'python3-cryptography is not installed; build/tools/cot-verify.py needs it')
    cv = ctx.run([sys.executable, os.path.join(REPO, 'build', 'tools', 'cot-verify.py'), chk], 'verify',
                 "chain-of-trust signatures (build/tools/cot-verify.py)")
    n_ok = len([l for l in cv.splitlines() if l.startswith('ok ')])
    if n_ok != n_tc:
        raise LockError('verify', f'cot-verify.py confirmed {n_ok} of {n_tc} toolchains:\n{cv}')
    changes.append(f'chain of trust: all {n_tc} toolchain records verify against the worker keys Mozilla publishes')
    changes.append('carried unchanged from the previous lock: ' + ', '.join(
        f'{k} {ps[k]}' for k in ('DEPLOYMENT_TARGET', 'LEGACY_MIN', 'LEGACY_MIN_EXTRA', 'RUST_STD', 'MOZ_KEY_FPR') if k in ps)
        + ', legacy-support ' + prev['git'].get('legacy-support', {}).get('commit', '?')[:12])
    return text, '\n'.join(changes) + '\n'
