#!/usr/bin/env python3
"""Turn a new Mozilla Firefox ESR point release into a checked, packaged release draft, with no hands.

    release/release.py run VERSION [--prev VERSION | --prev-lock FILE] [--commit] [--fresh] [--until PHASE]
                               [--build-date YYYYMMDDHHMMSS]   (a rebuild of the same version with a newer build id)
    release/release.py watch [--dry-run] [--retry] [--commit]
    release/release.py lock VERSION --prev-lock FILE --out FILE       (the lock phase on its own)
    release/release.py notes VERSION --draft DIR [--since VERSION]     (write or refresh NOTES.md in a draft)
    release/release.py status
    release/release.py tip                                             (rehearse onto Mozilla's live ESR branch)
    release/release.py tail [--version V] [--add DRAFT] [--update-proof DRAFT] [--list] [--slot] [--only PHASE] [--now] [--retry]
                                                                       (the release tail: release/tail.py)

"run" does, in order (each phase is timed; a finished phase is not redone unless --fresh):

  preflight   the tools, disk space and export lists the run needs
  source      download Mozilla's source tarball, its signature and key; verify the signature against the key
              fingerprint pinned in the previous lock; cross-check Mozilla's signed SHA256SUMS
  snapshot    git archive of this repository's HEAD (a build never reads the live checkout)
  unpack      unpack the source tarball (for the series check and Mozilla's task graph)
  series      apply patches/series to the new source, strictly (no fuzz, no three-way merge)
  lock        write build/locks/VERSION.lock from the previous lock and Mozilla's own data for VERSION
              (toolchains from Mozilla's task graph and chain-of-trust records, SDK, container, Rust std crates)
  image fetch prepare compile package
              build/build.sh, one phase at a time (network only in fetch)
  checks      what needs no Mac: the build's own checks (instruction set, audio wake-up, static loader check per
              macOS version), legacy-support linked into XUL, brand check, services check, zips against checksums
  notes       release notes from Mozilla's security advisories for every ESR release since the previous one
  draft       the release draft folder: both zips, SHA256SUMS, BUILDINFO, NOTES.md, CHECKS, NEXT.md; the draft is
              queued for the tail

"tail" (release/tail.py, run nightly by a timer) takes each queued draft the rest of the way, unattended:
mactest (overnight, the smoke suite on a real old Mac while it is idle, plus a silent sound check when
the sound-output code changed, and the update test from the newest published release), sign (the signed complete
update once updates are on, SHA256SUMS and its minisign signature, the keys held in memory only), and publish
(switched off until OMB_PUBLISH=1: until then it writes PUBLISH-PLAN.md and stops; OMB_PUBLISH_GATE checks the commit
before anything is pushed).

"watch" reads product-details.mozilla.org, and when a newer point release of the ESR line this repository builds
is out (and its source is published), runs "run" for it. It also notices a newer ESR line (the yearly move). When
nothing is new it runs "tip" once a day (OMB_TIP_CHECK_HOURS, 0 = never): the series rehearsed onto Mozilla's live
ESR branch, which the next point release is built from, with a notice (event tip-conflicts) when a patch stops
applying there, weeks before release day.

Every failure ends with a nonzero exit and a FAILED.md in the run folder, written for someone who has no other
context: what failed, where the evidence is, the usual fix, and how to resume. Exit codes:

   0 done (a draft is ready, or nothing new)     13 the patch series does not apply strictly
   2 usage                                        14 the lock could not be written (Mozilla data missing or changed)
  10 a tool, disk space or input is missing       15 the build failed
  11 network: a download or query failed          16 a check failed
  12 a signature, checksum or chain-of-trust      17 the draft could not be written
     record did not verify                        18 tail: the test on the real Mac failed or left a trace
                                                  19 tail: signing failed
                                                  20 a newer ESR line is out (the yearly move; run does not do it)
                                                  21 another run holds the pipeline lock
                                                  22 tail: publishing failed or did not read back

Configuration (environment; all optional except OMB_OS_EXPORTS):
  OMB_RELEASE_HOME  state, runs and drafts (default: <repo>/../omb-release)
  OMB_DL            download cache shared with build/build.sh (default: <repo>/../omb-dl)
  OMB_OS_EXPORTS    export lists for tests/static/check_app.py (tests/static/fetch_os.py makes them); required
  OMB_CHECK_OS      macOS versions for the static check (default: 10.10 10.11 10.12 10.13 10.14)
  OMB_BUILD_LOCK    a file to lock around the build phases, so builds on one machine run one at a time
  OMB_BUILD_GATE    a shell command that must succeed before prepare and compile start (polled every minute, before
                    the build lock is taken; 6 hours closed is a failure). It must not match itself: pgrep -f sees
                    the shell running it, so write a pattern as [m]ach build
  OMB_FX_GIT        a git directory of Mozilla's repository (tools/series.py rehearse) for conflict reports
  OMB_NOTIFY        a command run as: $OMB_NOTIFY <event> <path>
                    (event: draft, failed, esr-move, notes-pending, tip-conflicts; the tail's events,
                    tail-done among them, are in release/tail.py's docstring)
  OMB_SAFEBROWSING_KEYFILE, OMB_UPDATER, OMB_MAR_CHANNEL_ID, OMB_UPDATE_URL: passed to build/build.sh
                    (patches/hardening/services.mozconfig). OMB_UPDATER=1 needs the other two; the checks phase then
                    requires exactly these values and the certificates in patches/hardening/services-mar-certs.patch
  OMB_SAFEBROWSING_KEY_CMD  a command that prints the Safe Browsing key (e.g. a secret store read), used when
                    OMB_SAFEBROWSING_KEYFILE is not given: the key goes to a file in /dev/shm (mode 600) for the
                    build and is removed when the run ends
  OMB_MOZ_ARCHIVE, OMB_PRODUCT_DETAILS, OMB_ADVISORY_API, OMB_ADVISORY_RAW  other addresses for Mozilla's release
                    archive, product-details and security advisories: a rehearsal of a release Mozilla has not made yet
  OMB_KEEP_RUNS     finished runs whose out/ and state/ folders are kept (default 2); drafts always stay
  OMB_KEEP_BUILD    1 keeps a finished run's whole build tree (sources, objects, toolchains: about 13 GB); by
                    default only out/ and state/ are kept
  OMB_BUILD_WRAPPER a command put in front of each heavy step (unpack, the build phases), {name} = the step, e.g.
                    a command that queues heavy jobs
  OMB_MAC_*, OMB_SIGN_KEY_CMD, OMB_PUBLISH*: the tail's settings (the docstring of release/tail.py)

Python 3.9 or later, standard library only; docker, git, gpg, tar, xz, unzip.
"""
import argparse, datetime as dt, fcntl, hashlib, json, os, re, shlex, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import carry, lockgen, notes as notesmod, tail as tailmod  # noqa: E402

FENCE = chr(96) * 3
PHASES = ['preflight', 'source', 'snapshot', 'unpack', 'series', 'lock', 'image', 'fetch', 'prepare', 'compile',
          'package', 'checks', 'notes', 'draft']
BUILD_PHASES = ['image', 'fetch', 'prepare', 'compile', 'package']
ARCHIVE = os.environ.get('OMB_MOZ_ARCHIVE', 'https://archive.mozilla.org/pub/firefox/releases')
PRODUCT_DETAILS = os.environ.get('OMB_PRODUCT_DETAILS', 'https://product-details.mozilla.org/1.0')

EXIT = dict(ok=0, usage=2, tool=10, network=11, verify=12, series=13, lock=14, build=15, check=16, draft=17,
            mactest=18, sign=19, esr_move=20, busy=21, publish=22)

# The usual fix for each failure class, for a reader with no other context (docs/UPKEEP.md has the long form).
USUAL_FIX = {
    'tool': "Install or free what is named, then run the same command again. Nothing about the release is wrong.",
    'network': "Usually transient (Mozilla's archive, Taskcluster or GitHub did not answer). The watcher retries on "
               "its next run. If it keeps failing, open the URL in the evidence by hand: a 404 for a file Mozilla "
               "always publishes means the release is not fully published yet, or Mozilla moved it.",
    'verify': "Do NOT work around this. A signature or checksum that does not verify means the download is not what "
              "Mozilla published, or Mozilla changed its signing key. Delete the named files from the run's source/ "
              "folder and the download cache and run again once; if it still fails, compare the key fingerprint with "
              "the one Mozilla publishes for its release key, and get a person to decide (docs/UPKEEP.md, "
              "'A signature or checksum does not verify').",
    'series': "Mozilla changed a file one of our patches touches. Carry the patch: tools/series.py materialize, fix the "
              "conflicting hunks by reading both sides, tools/series.py export, then tools/prove-series.py, commit, "
              "and run this command again (docs/UPKEEP.md, 'A patch no longer applies'). series-rehearse.txt and "
              "carried/ (when present) show which files conflict and the rest of the series carried over.",
    'lock': "Mozilla's data for this release could not be read the usual way (a toolchain task, its chain-of-trust "
            "record, the SDK or the container base). Read lock/lock.log; compare the new task graph with the "
            "previous release's; fix build/tools/lock-update.py or release/lockgen.py if Mozilla changed a name "
            "(docs/UPKEEP.md, 'The lock could not be written').",
    'build': "Read the end of the named log. A compile error right after Mozilla changed a file one of our patches "
             "touches is the usual cause: fix the patch (as for a series failure), commit, and run the same command: a "
             "run whose repository moved since its snapshot starts over from the new commit; otherwise finished steps "
             "are kept (docs/UPKEEP.md, 'The build failed').",
    'check': "A check that needs no Mac failed: the app would most likely not start or not be safe on an old Mac. "
             "Do not publish. Read the named check's output; the static check names each missing symbol and the "
             "binary that binds it (docs/UPKEEP.md, 'A check failed').",
    'draft': "Writing the draft folder failed (disk full or a file missing). Free space or read the log, then run "
             "the same command again.",
    'esr_move': "Mozilla has a newer ESR line. Point releases of the current line still build as usual. The move "
                "itself (patches carried across a year of Mozilla changes) is planned work for a person: "
                "docs/UPKEEP.md, 'The yearly ESR move'.",
}


class Fail(Exception):
    def __init__(self, cls, what, evidence=(), detail=''):
        super().__init__(what)
        self.cls, self.what, self.evidence, self.detail = cls, what, list(evidence), detail


def log(msg):
    print(f'[{dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}] {msg}', file=sys.stderr, flush=True)


def vkey(v):
    """Sort key for an ESR version such as 153.10.0esr or 153.0esr."""
    m = re.fullmatch(r'(\d+)\.(\d+)(?:\.(\d+))?esr', v or '')
    if not m:
        raise ValueError(f'not an ESR version: {v!r} (expected like 153.10.0esr)')
    return tuple(int(x or 0) for x in m.groups())


def major(v):
    return vkey(v)[0]


def moz_tag(v):
    return 'FIREFOX_' + v[:-3].replace('.', '_') + 'esr_RELEASE'


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def http_get(url, dest=None, timeout=120, retries=3):
    """Fetch url; to dest (atomically) when given, else return bytes. Network trouble raises Fail('network')."""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'omb-release/1'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if dest is None:
                    return r.read()
                tmp = dest + '.part'
                with open(tmp, 'wb') as f:
                    shutil.copyfileobj(r, f, 1 << 20)
                os.replace(tmp, dest)
                return dest
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise Fail('network', f'{url} answered 404 (not published, or moved)', [url])
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
        time.sleep(5 * (i + 1))
    raise Fail('network', f'could not download {url}: {last}', [url])


def run(cmd, log_path=None, cwd=None, env=None, check=True, timeout=None):
    """Run a command; with log_path, append its output there."""
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, 'ab') as lf:
            lf.write(f'\n$ {" ".join(map(str, cmd))}\n'.encode())
            lf.flush()
            r = subprocess.run(cmd, cwd=cwd, env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=timeout)
    else:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout)
    if check and r.returncode:
        raise subprocess.CalledProcessError(r.returncode, cmd, getattr(r, 'stdout', None), getattr(r, 'stderr', None))
    return r


def tail(path, n=40):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            return '\n'.join(f.read().decode(errors='replace').splitlines()[-n:])
    except OSError:
        return '(no log)'


# ---------------------------------------------------------------------------------------------------------------------
class Config:
    def __init__(self):
        e = os.environ
        self.repo = REPO
        self.home = os.path.abspath(e.get('OMB_RELEASE_HOME') or os.path.join(os.path.dirname(REPO), 'omb-release'))
        self.dl = os.path.abspath(e.get('OMB_DL') or os.path.join(os.path.dirname(REPO), 'omb-dl'))
        self.os_exports = e.get('OMB_OS_EXPORTS', '')
        self.check_os = (e.get('OMB_CHECK_OS') or '10.10 10.11 10.12 10.13 10.14').split()
        self.build_lock = e.get('OMB_BUILD_LOCK', '')
        self.build_gate = e.get('OMB_BUILD_GATE', '')
        self.fx_git = e.get('OMB_FX_GIT', '')
        self.notify = e.get('OMB_NOTIFY', '')
        self.keep_runs = int(e.get('OMB_KEEP_RUNS', '2'))
        self.sb_key = e.get('OMB_SAFEBROWSING_KEYFILE', '')
        self.sb_key_cmd = e.get('OMB_SAFEBROWSING_KEY_CMD', '')
        self.updater = e.get('OMB_UPDATER', '0')
        self.mar_channel = e.get('OMB_MAR_CHANNEL_ID', '')
        self.update_url = e.get('OMB_UPDATE_URL', '')

    def keyed(self):
        return bool(self.sb_key or self.sb_key_cmd)

    def sb_keyfile(self, version):
        """The Safe Browsing key file for a build: OMB_SAFEBROWSING_KEYFILE, or OMB_SAFEBROWSING_KEY_CMD's output written
        to /dev/shm (mode 600). '' when neither is set."""
        if self.sb_key or not self.sb_key_cmd:
            return self.sb_key
        d = f'/dev/shm/omb-release-{os.getuid()}-{version}'
        p = os.path.join(d, 'safebrowsing.key')
        if not os.path.exists(p):
            os.makedirs(d, mode=0o700, exist_ok=True)
            try:   # a secret store's command line tool can take minutes on a busy machine
                r = subprocess.run(self.sb_key_cmd, shell=True, capture_output=True, text=True, timeout=900)
            except subprocess.TimeoutExpired:
                raise Fail('tool', 'OMB_SAFEBROWSING_KEY_CMD did not answer within 900 s', [])
            key = r.stdout.strip()
            if r.returncode or not re.fullmatch(r'[A-Za-z0-9_-]{20,}', key):
                raise Fail('tool', f'OMB_SAFEBROWSING_KEY_CMD gave no usable key (exit {r.returncode}); the release build '
                           'needs it (docs/SERVICES.md)', [], r.stderr[-1000:])
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.write(fd, key.encode())
            os.close(fd)
        return p

    def drop_keyfile(self, version):
        if self.sb_key_cmd and not self.sb_key:
            shutil.rmtree(f'/dev/shm/omb-release-{os.getuid()}-{version}', ignore_errors=True)

    def state_path(self):
        return os.path.join(self.home, 'state', 'state.json')

    def load_state(self):
        try:
            return json.load(open(self.state_path()))
        except FileNotFoundError:
            return {}

    def save_state(self, st):
        os.makedirs(os.path.dirname(self.state_path()), exist_ok=True)
        tmp = self.state_path() + '.tmp'
        json.dump(st, open(tmp, 'w'), indent=1, sort_keys=True)
        os.replace(tmp, self.state_path())


def notify(cfg, event, path):
    if not cfg.notify:
        return
    try:
        q = lambda s: "'" + s.replace("'", "'\\''") + "'"
        r = subprocess.run(f'{cfg.notify} {q(event)} {q(path)}', shell=True, timeout=120)
        if r.returncode:
            log(f'notify command exited {r.returncode}')
    except Exception as e:  # a failed notification must not hide the result it was about
        log(f'notify command failed: {e}')


# ---------------------------------------------------------------------------------------------------------------------
class Run:
    """One release run: runs/<version>/ holds its state, logs, work folders and, on failure, FAILED.md."""

    def __init__(self, cfg, version, prev=None, prev_lock=None, commit=False, build_date=None):
        self.cfg, self.v = cfg, version
        self.dir = os.path.join(cfg.home, 'runs', version)
        self.logs = os.path.join(self.dir, 'logs')
        self.meta_path = os.path.join(self.dir, 'run.json')
        os.makedirs(self.logs, exist_ok=True)
        self.meta = json.load(open(self.meta_path)) if os.path.exists(self.meta_path) else {}
        self.meta.setdefault('version', version)
        self.meta.setdefault('phases', {})
        if prev:
            self.meta['prev'] = prev
        if prev_lock:
            self.meta['prev_lock'] = os.path.abspath(prev_lock)
        self.meta['commit_lock'] = commit
        if build_date:
            self.meta['build_date'] = build_date
        self.save()

    # Everything a run makes from the repository and Mozilla's source; build/ holds build.sh's own step markers
    # (state/*.ok), which would otherwise skip patching and configuring on a later attempt.
    WORK_DIRS = ('build', 'src', 'snapshot', 'lock', 'carry', 'checks', 'notes')

    def start_over(self, why):
        log(f'starting over ({why}): removing {", ".join(self.WORK_DIRS)} of {self.dir}')
        for sub in self.WORK_DIRS:
            shutil.rmtree(self.p(sub), ignore_errors=True)
        self.meta['phases'] = {}
        for k in ('started', 'commit', 'lock_note', 'series', 'carry', 'series_note', 'checks'):
            self.meta.pop(k, None)
        self.save()

    def repo_moved(self):
        """The repository's HEAD when it is no longer the commit this run's snapshot was taken from (and release.py's
        own lock or carry commit, which move both together, did not do it); else None."""
        if not self.meta.get('phases', {}).get('snapshot', {}).get('ok') or not self.meta.get('commit'):
            return None
        head = subprocess.run(['git', '-C', self.cfg.repo, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
        return head if head and head != self.meta['commit'] else None

    def save(self):
        tmp = self.meta_path + '.tmp'
        json.dump(self.meta, open(tmp, 'w'), indent=1, sort_keys=True)
        os.replace(tmp, self.meta_path)

    def p(self, *parts):
        return os.path.join(self.dir, *parts)

    # ---- phase runner
    def run_phases(self, until=None, only=None):
        failed_md = self.p('FAILED.md')
        if os.path.exists(failed_md):
            os.replace(failed_md, self.p(f'FAILED-{int(time.time())}.md'))
        self.meta['started'] = self.meta.get('started') or time.time()
        self.meta.pop('result', None)
        for ph in PHASES:
            if only and ph not in only:
                continue
            rec = self.meta['phases'].get(ph, {})
            if rec.get('ok') and not only:
                log(f'phase {ph}: done before ({rec.get("secs", 0):.0f} s)')
            else:
                log(f'phase {ph}')
                t0 = time.time()
                self.meta['phases'][ph] = {'start': t0}
                self.save()
                try:
                    getattr(self, 'ph_' + ph)()
                except Fail as f:
                    self.meta['phases'][ph].update(end=time.time(), secs=time.time() - t0, ok=False, cls=f.cls)
                    self.save()
                    return self.fail(ph, f)
                except subprocess.CalledProcessError as e:
                    self.meta['phases'][ph].update(end=time.time(), secs=time.time() - t0, ok=False)
                    self.save()
                    out = e.stderr if isinstance(e.stderr, bytes) else b''
                    return self.fail(ph, Fail('build' if ph in BUILD_PHASES else 'tool',
                                              f'command failed in phase {ph}: {" ".join(map(str, e.cmd))[:300]}',
                                              [self.logs], out.decode(errors='replace')[-3000:]))
                except Exception as e:  # anything unforeseen still ends loud, with its traceback in the report
                    import traceback
                    self.meta['phases'][ph].update(end=time.time(), secs=time.time() - t0, ok=False)
                    self.save()
                    return self.fail(ph, Fail('tool', f'unexpected error in phase {ph}: {e!r} (a bug in '
                                              'release/release.py or a missing input)', [self.logs],
                                              traceback.format_exc()))
                self.meta['phases'][ph].update(end=time.time(), secs=time.time() - t0, ok=True)
                self.save()
                log(f'phase {ph}: ok in {time.time() - t0:.0f} s')
            if ph == until:
                break
        self.meta['result'] = 'ok' if not (until or only) or until == 'draft' else f'stopped after {until or only}'
        self.meta['finished'] = time.time()
        self.save()
        return 0

    def fail(self, phase, f):
        code = EXIT[f.cls]
        lines = [f'# Release run {self.v}: FAILED in phase "{phase}" (exit {code}, {f.cls})', '',
                 f'Written {dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")} by release/release.py. '
                 f'Repository: {self.cfg.repo}. Run folder: {self.dir}.', '',
                 '## What failed', '', f.what, '']
        if f.detail:
            lines += [FENCE, f.detail.strip()[-6000:], FENCE, '']
        lines += ['## Evidence', ''] + [f'- {e}' for e in (f.evidence or [self.logs])] + ['']
        lines += ['## Usual fix', '', USUAL_FIX[f.cls], '']
        done = [p for p in PHASES if self.meta['phases'].get(p, {}).get('ok')]
        lines += ['## Where the run stands', '',
                  f'Phases finished: {", ".join(done) or "none"}. Finished phases are kept; after the fix, resume with:',
                  '', FENCE, f'release/release.py run {self.v}', FENCE, '',
                  'To start over: add --fresh. Exit codes and the long form of each fix: docs/UPKEEP.md.', '']
        open(self.p('FAILED.md'), 'w').write('\n'.join(lines))
        self.meta['result'] = f'failed:{f.cls}:{phase}'
        self.save()
        log(f'FAILED in {phase}: {f.what}  (report: {self.p("FAILED.md")})')
        notify(self.cfg, 'failed', self.p('FAILED.md'))
        return code

    # ---- helpers
    def prev_version(self):
        return self.meta.get('prev') or self.cfg.load_state().get('built')

    def prev_lock_path(self):
        if self.meta.get('prev_lock'):
            return self.meta['prev_lock']
        pv = self.prev_version()
        st = self.cfg.load_state()
        cands = []
        if pv:
            cands.append(os.path.join(self.cfg.repo, 'build', 'locks', f'{pv}.lock'))
            if st.get('built') == pv and st.get('built_lock'):
                cands.append(st['built_lock'])
        for c in cands:
            if os.path.exists(c):
                return c
        locks = []
        for n in os.listdir(os.path.join(self.cfg.repo, 'build', 'locks')):
            m = re.fullmatch(r'(.+esr)\.lock', n)
            if m and major(m.group(1)) == major(self.v) and vkey(m.group(1)) < vkey(self.v):
                locks.append(m.group(1))
        if not locks:
            raise Fail('tool', f'no previous lock to start {self.v} from (give --prev-lock)', [self.cfg.state_path()])
        return os.path.join(self.cfg.repo, 'build', 'locks', f'{max(locks, key=vkey)}.lock')

    def tarball(self):
        return self.p('source', f'firefox-{self.v}.source.tar.xz')

    # ---- phases ---------------------------------------------------------------------------------------------------
    def ph_preflight(self):
        missing = [t for t in ('docker', 'git', 'gpg', 'tar', 'xz', 'unzip') if not shutil.which(t)]
        if missing:
            raise Fail('tool', f'tools not found on PATH: {", ".join(missing)}', [f'PATH={os.environ.get("PATH")}'])
        if sys.version_info < (3, 9):
            raise Fail('tool', f'Python 3.9 or later needed, this is {sys.version.split()[0]}')
        r = subprocess.run(['docker', 'info', '--format', '{{.ServerVersion}}'], capture_output=True, text=True)
        if r.returncode:
            raise Fail('tool', 'docker is installed but does not answer (is the daemon running, may this user use it?)',
                       [], r.stderr[-1000:])
        if not self.cfg.os_exports or not os.path.isdir(self.cfg.os_exports):
            raise Fail('tool', 'OMB_OS_EXPORTS is not set to a folder of export lists; the static check cannot run '
                       'without them (tests/static/fetch_os.py 10.10 makes one)',
                       [f'OMB_OS_EXPORTS={self.cfg.os_exports!r}'])
        absent = [l for l in (f'macos-{o}.json.gz' for o in self.cfg.check_os)
                  if not os.path.exists(os.path.join(self.cfg.os_exports, l))]
        if absent:
            raise Fail('tool', f'export lists missing in {self.cfg.os_exports}: {", ".join(absent)}')
        for d, need in ((self.cfg.home, 45), (self.cfg.dl, 3)):
            os.makedirs(d, exist_ok=True)
            free = shutil.disk_usage(d).free / 1e9
            if free < need:
                raise Fail('tool', f'{free:.0f} GB free at {d}; a release run needs about {need} GB there')
        if subprocess.run(['git', '-C', self.cfg.repo, 'rev-parse', 'HEAD'], capture_output=True).returncode:
            raise Fail('tool', f'{self.cfg.repo} is not a git repository with a commit')
        newest = max((n[:-5] for n in os.listdir(os.path.join(self.cfg.repo, 'build', 'locks')) if n.endswith('esr.lock')),
                     key=vkey)
        if major(self.v) != major(newest):
            raise Fail('esr_move', f"{self.v} is a different ESR line from this repository's ({newest}); "
                       'that is the yearly move, which this command does not do')
        pl = self.prev_lock_path()
        lockgen.read_lock(pl)['set']['MOZ_KEY_FPR']  # the previous lock must be readable and pin Mozilla's key
        self.meta['prev_lock_used'] = pl
        log(f'previous lock: {pl}')
        # The release settings (an env file on the build machine; docs/UPDATES.md, docs/SERVICES.md)
        if self.cfg.updater == '1':
            if not self.cfg.mar_channel or not re.fullmatch(r'[A-Za-z0-9._-]+', self.cfg.mar_channel):
                raise Fail('tool', f'OMB_UPDATER=1 needs OMB_MAR_CHANNEL_ID (letters, digits, . _ -), got '
                           f'{self.cfg.mar_channel!r}; it never changes once a release is out (docs/UPDATES.md)')
            if not self.cfg.update_url.startswith('https://'):
                raise Fail('tool', f'OMB_UPDATER=1 needs OMB_UPDATE_URL, an https address, got {self.cfg.update_url!r}')
            if 'hardening/services-mar-certs.patch' not in lockgen.series_entries(os.path.join(self.cfg.repo, 'patches', 'series')):
                raise Fail('tool', 'OMB_UPDATER=1 but patches/series does not list hardening/services-mar-certs.patch '
                           '(the update-signing certificates; update/make-mar-keys.sh writes it)')
        if self.cfg.keyed():
            self.cfg.sb_keyfile(self.v)   # read once now, so a missing key stops the run before hours of building
            log('Safe Browsing key: ' + ('OMB_SAFEBROWSING_KEYFILE' if self.cfg.sb_key else 'read with OMB_SAFEBROWSING_KEY_CMD'))
        log(f'updater: {"on, channel id " + self.cfg.mar_channel + ", " + self.cfg.update_url if self.cfg.updater == "1" else "off"}')

    def ph_source(self):
        d = self.p('source'); os.makedirs(d, exist_ok=True)
        base = f'{ARCHIVE}/{self.v}'
        tar_url = f'{base}/source/firefox-{self.v}.source.tar.xz'
        files = {'asc': (tar_url + '.asc', self.tarball() + '.asc'), 'key': (f'{base}/KEY', os.path.join(d, 'KEY')),
                 'sums': (f'{base}/SHA256SUMS', os.path.join(d, 'SHA256SUMS')),
                 'sums_asc': (f'{base}/SHA256SUMS.asc', os.path.join(d, 'SHA256SUMS.asc'))}
        for url, dest in files.values():
            if not os.path.exists(dest):
                log(f'download {url}')
                http_get(url, dest, timeout=300)
        pinned = lockgen.read_lock(self.prev_lock_path())['set']['MOZ_KEY_FPR']
        lp = os.path.join(self.logs, 'source.log')
        gh = tempfile.mkdtemp(prefix='omb-gpg-')
        try:
            run(['gpg', '-q', '--homedir', gh, '--import', files['key'][1]], log_path=lp)

            def verify(which, data, sig):
                r = subprocess.run(['gpg', '--homedir', gh, '--status-fd', '1', '--verify', sig, data],
                                   capture_output=True, text=True)
                open(lp, 'a').write(f'\n$ gpg --verify {sig} {data}\n{r.stdout}{r.stderr}')
                v = [l.split() for l in r.stdout.splitlines() if l.startswith('[GNUPG:] VALIDSIG')]
                if r.returncode or not v:
                    raise Fail('verify', f"Mozilla's signature on the {which} does not verify", [sig, data, files['key'][0], lp],
                               r.stdout[-2000:] + r.stderr[-2000:])
                if v[0][-1] != pinned:
                    raise Fail('verify', f'the {which} is signed by key {v[0][-1]}, not the pinned Mozilla release key '
                               f'{pinned} (key rotation or a forged release: a person decides)', [sig, files['key'][0], lp])
                return v[0]

            verify('SHA256SUMS', files['sums'][1], files['sums_asc'][1])
            listed = [l.split() for l in open(files['sums'][1]) if l.rstrip().endswith(f'source/firefox-{self.v}.source.tar.xz')]
            if not listed:
                raise Fail('verify', f"Mozilla's signed SHA256SUMS does not list the source tarball for {self.v}",
                           [files['sums'][0]])
            want = listed[0][0]
            cached = os.path.join(self.cfg.dl, lockgen.dl_name(want, tar_url))
            if not os.path.exists(self.tarball()):
                if os.path.exists(cached) and sha256_file(cached) == want:
                    log(f'source tarball from the download cache: {cached}')
                    lockgen.link_or_copy(cached, self.tarball())
                else:
                    log(f'download {tar_url}')
                    http_get(tar_url, self.tarball(), timeout=1800)
            sha = sha256_file(self.tarball())
            if sha != want:
                raise Fail('verify', f"the source tarball's sha256 {sha} is not the {want} in Mozilla's signed SHA256SUMS",
                           [self.tarball(), files['sums'][0]])
            sig = verify('source tarball', self.tarball(), files['asc'][1])
        finally:
            shutil.rmtree(gh, ignore_errors=True)
        epoch = int(sig[4])  # [GNUPG:] VALIDSIG <fpr> <date> <sig-timestamp> ...
        self.meta['source'] = {'sha256': sha, 'sig_epoch': epoch, 'key_fpr': pinned, 'url': tar_url,
                               'asc_sha256': sha256_file(files['asc'][1]), 'asc_url': files['asc'][0],
                               'key_sha256': sha256_file(files['key'][1]), 'key_url': files['key'][0]}
        # The three files go into the shared download cache under build/build.sh's names, so its fetch finds them.
        for url, path in ((tar_url, self.tarball()), files['asc'], files['key']):
            cache = os.path.join(self.cfg.dl, lockgen.dl_name(sha256_file(path), url))
            if not os.path.exists(cache):
                os.makedirs(self.cfg.dl, exist_ok=True)
                lockgen.link_or_copy(path, cache)
        log(f'source verified: sha256 {sha}, signed {dt.datetime.fromtimestamp(epoch, dt.timezone.utc):%Y-%m-%d %H:%M} UTC '
            f'by {pinned}')

    def ph_snapshot(self):
        snap = self.p('snapshot')
        shutil.rmtree(snap, ignore_errors=True); os.makedirs(snap)
        head = run(['git', '-C', self.cfg.repo, 'rev-parse', 'HEAD']).stdout.decode().strip()
        a = subprocess.Popen(['git', '-C', self.cfg.repo, 'archive', head], stdout=subprocess.PIPE)
        t = subprocess.run(['tar', '-x', '-C', snap], stdin=a.stdout)
        a.stdout.close()
        if a.wait() or t.returncode:
            raise Fail('tool', f'git archive {head} into {snap} failed')
        if not os.path.exists(os.path.join(snap, 'build', 'build.sh')):
            raise Fail('tool', f'snapshot of {head} has no build/build.sh')
        self.meta['commit'] = head
        log(f'snapshot of {head[:12]} in {snap}')

    def ph_unpack(self):
        d = self.p('src')
        shutil.rmtree(d, ignore_errors=True); shutil.rmtree(d + '.tmp', ignore_errors=True)
        os.makedirs(d + '.tmp')
        run(self.wrap(['tar', '-xf', self.tarball(), '-C', d + '.tmp'], 'unpack'), log_path=os.path.join(self.logs, 'unpack.log'))
        inner = [x for x in os.listdir(d + '.tmp') if x.startswith('firefox-')]
        if len(inner) != 1:
            raise Fail('verify', f'the source tarball does not hold exactly one firefox-* folder: {inner}', [self.tarball()])
        os.rename(os.path.join(d + '.tmp', inner[0]), d)
        os.rmdir(d + '.tmp')

    def ph_series(self):
        snap = self.p('snapshot')
        lp = os.path.join(self.logs, 'series.log')
        r = subprocess.run([sys.executable, '-I', os.path.join(snap, 'tools', 'series.py'), '--patches',
                            os.path.join(snap, 'patches'), 'check', self.p('src')], capture_output=True, text=True)
        open(lp, 'w').write(r.stdout + r.stderr)
        n = len(lockgen.series_entries(os.path.join(snap, 'patches', 'series')))
        if r.returncode or not r.stdout.startswith('OK: '):
            first = re.search(r'^FAIL (\S+)', r.stdout, re.M)
            ev = [lp] + self.series_diagnose()
            what = (f"patch {first.group(1) if first else '(see log)'} does not apply strictly to Mozilla's "
                    f'{self.v} source (patches/series lists {n} patches)')
            got = self.try_carried()
            if got is True:
                return
            if got:
                what += f'; {got}'
                if os.path.exists(self.p('carry', 'CARRY-AUDIT.md')):
                    ev.append(self.p('carry', 'CARRY-AUDIT.md'))
            raise Fail('series', what, ev, r.stdout[-4000:] + r.stderr[-2000:])
        if n == 0 or f'OK: {n} patches' not in r.stdout:
            raise Fail('series', f'tools/series.py checked a different number of patches than patches/series lists '
                       f'({n}): {r.stdout.strip()}', [lp])
        self.meta['series'] = {'patches': n, 'sha256': sha256_file(os.path.join(snap, 'patches', 'series'))}
        log(r.stdout.strip())

    def try_carried(self):
        """patches/ failed: adopt the pre-carried series in patches-next/ when it applies strictly to the same verified
        source and passes its audit (release/carry.py). True when adopted, else why not (None: there is none)."""
        snap = self.p('snapshot')
        nxt = os.path.join(snap, 'patches-next')
        c = carry.read_carry(nxt)
        if not c:
            return None
        if c.get('LINE') != str(major(self.v)):
            return f'patches-next/ is for ESR {c.get("LINE")}, not {major(self.v)}'
        lp = os.path.join(self.logs, 'series-next.log')
        r = subprocess.run([sys.executable, '-I', os.path.join(snap, 'tools', 'series.py'), '--patches', nxt, 'check',
                            self.p('src')], capture_output=True, text=True)
        open(lp, 'w').write(r.stdout + r.stderr)
        if r.returncode or not r.stdout.startswith('OK: '):
            f = re.search(r'^FAIL (\S+)', r.stdout, re.M)
            return f'the pre-carried series in patches-next/ does not apply strictly either (first: {f.group(1) if f else "?"}; {lp})'
        rep = self.p('series-rehearse.txt')
        if os.path.exists(rep):
            conflicts = sorted({p.strip().rstrip(',') for l in open(rep) if ' CONFLICT ' in l
                                for p in l.split(' CONFLICT ', 1)[1].split(None, 1)[1].split(', ') if p.strip() and p.strip() != '-'})
            src = f"tools/series.py rehearse of patches/ onto {moz_tag(self.v)} ({rep})"
        else:
            conflicts, src = c['CONFLICTS'], 'patches-next/CARRY (OMB_FX_GIT not set, so not re-derived for this release)'
        sys.path.insert(0, os.path.join(snap, 'tools'))
        import serieslib
        ok, probs, md = carry.audit(os.path.join(snap, 'patches'), nxt, conflicts, serieslib.missing_fields)
        os.makedirs(self.p('carry'), exist_ok=True)
        md = md.replace('# Carry audit\n', f'# Carry audit: the patch series carried to Mozilla {self.v}\n\n'
                        f'patches/ did not apply strictly to Mozilla\'s signed {self.v} source; the pre-carried series '
                        f'in patches-next/ (carried onto Mozilla commit {c.get("ONTO", "?")} on esr{c["LINE"]}) applies '
                        f'with no fuzz. Files in conflict taken from: {src}.\n', 1)
        open(self.p('carry', 'CARRY-AUDIT.md'), 'w').write(md)
        if not ok:
            return 'patches-next/ applies but fails its audit: ' + '; '.join(probs)
        old_tag = self.upstream(os.path.join(snap, 'patches', 'UPSTREAM')).get('MOZILLA_TAG', '')
        carry.adopt(nxt, os.path.join(snap, 'patches'))
        shutil.rmtree(nxt)
        head = self.meta['commit']
        commit = self.update_upstream(os.path.join(snap, 'patches', 'UPSTREAM'), old_tag, head)
        n = len(carry.entries(os.path.join(snap, 'patches')))
        self.meta['series'] = {'patches': n, 'sha256': sha256_file(os.path.join(snap, 'patches', 'series')),
                               'carried': True}
        self.meta['carry'] = {'onto': c.get('ONTO'), 'conflicts': conflicts, 'audit': self.p('carry', 'CARRY-AUDIT.md')}
        if self.meta.get('commit_lock'):
            ents = carry.entries(os.path.join(snap, 'patches'))
            for rel in ents + ['series', 'UPSTREAM']:
                shutil.copy2(os.path.join(snap, 'patches', rel), os.path.join(self.cfg.repo, 'patches', rel))
            run(['git', '-C', self.cfg.repo, 'rm', '-r', '-q', '--', 'patches-next'])
            paths = [f'patches/{e}' for e in ents] + ['patches/series', 'patches/UPSTREAM', 'patches-next']
            run(['git', '-C', self.cfg.repo, 'add', '--'] + paths[:-1])
            msg = (f'Carry the patch series to Mozilla {self.v}: the pre-carried set from patches-next/\n\n'
                   f'patches/ did not apply strictly to Mozilla\'s signed {self.v} source; patches-next/ (carried onto '
                   f'{c.get("ONTO", "?")[:12]}) does, and its audit passes: what the patches add and remove changed only '
                   f'in {", ".join(conflicts)}. Written by release/release.py run {self.v}; the audit is in the release '
                   f'draft (CARRY-AUDIT.md).')
            run(['git', '-C', self.cfg.repo, 'commit', '-q', '-m', msg, '--'] + paths, env=dict(os.environ, TZ='UTC'))
            self.meta['commit'] = run(['git', '-C', self.cfg.repo, 'rev-parse', 'HEAD']).stdout.decode().strip()
            self.meta['carry']['commit'] = self.meta['commit']
            note = f'committed as {self.meta["commit"][:12]}'
        else:
            self.meta['series_note'] = 'pre-carried series adopted from patches-next/, not committed (--commit not given)'
            note = 'not committed (--commit not given)'
        log(f'patches/ did not apply; the pre-carried series (patches-next/) applies with no fuzz and passes its audit: '
            f'{n} patches, {note}; audit {self.p("carry", "CARRY-AUDIT.md")}')
        return True

    @staticmethod
    def upstream(path):
        return dict(l.strip().split('=', 1) for l in open(path) if '=' in l and not l.startswith('#'))

    def update_upstream(self, path, old_tag, anchor_commit):
        """patches/UPSTREAM after a carry: MOZILLA_TAG and MOZILLA_COMMIT name this release; the first carry records
        where the Momiji equality was proved (MOMIJI_BASE, MOMIJI_ANCHOR; tools/prove-series.py)."""
        new_tag = moz_tag(self.v)
        up = self.upstream(path)
        commit = ''
        try:
            out = run(['git', 'ls-remote', up.get('MOZILLA_REPO', ''), f'refs/tags/{new_tag}', f'refs/tags/{new_tag}^{{}}'],
                      timeout=120).stdout.decode()
            refs = dict((l.split()[1], l.split()[0]) for l in out.splitlines() if l.strip())
            commit = refs.get(f'refs/tags/{new_tag}^{{}}') or refs.get(f'refs/tags/{new_tag}', '')
        except Exception as e:
            log(f'git ls-remote for {new_tag} failed: {e}')
        old_v = re.sub(r'^FIREFOX_(.*)esr_RELEASE$', lambda m: m.group(1).replace('_', '.') + 'esr', old_tag)
        out, have = [], set()
        for l in open(path).read().splitlines():
            k = l.split('=', 1)[0].strip() if '=' in l and not l.startswith('#') else None
            if k == 'MOZILLA_TAG':
                l = f'MOZILLA_TAG={new_tag}'
            elif k == 'MOZILLA_COMMIT':
                l = f'MOZILLA_COMMIT={commit or "unknown (tag not found when carried)"}'
            elif l.startswith('#') and old_v and old_v != old_tag:
                l = l.replace(old_v, self.v)
            out.append(l)
            if k:
                have.add(k)
        if 'MOMIJI_BASE' not in have:
            out += ["# Momiji's tree equals Mozilla's MOMIJI_BASE + compat/ + excluded/ at repository commit MOMIJI_ANCHOR",
                    '# (tools/prove-series.py there); each carry since is proved by the carry audit in its release draft.',
                    f'MOMIJI_BASE={old_tag}', f'MOMIJI_ANCHOR={anchor_commit}']
        open(path, 'w').write('\n'.join(out) + '\n')
        return commit

    def series_diagnose(self):
        """On a series failure: the per-patch table and a carried series, from tools/series.py rehearse (best effort)."""
        if not self.cfg.fx_git or not os.path.isdir(self.cfg.fx_git):
            return ["(no conflict table: set OMB_FX_GIT to a git directory of Mozilla's repository to get one)"]
        snap = self.p('snapshot')
        tag = moz_tag(self.v)
        lp = os.path.join(self.logs, 'series-diagnose.log')
        try:
            up = dict(l.strip().split('=', 1) for l in open(os.path.join(snap, 'patches', 'UPSTREAM'))
                      if '=' in l and not l.startswith('#'))
            if subprocess.run(['git', '--git-dir', self.cfg.fx_git, 'rev-parse', '-q', '--verify', f'refs/tags/{tag}'],
                              capture_output=True).returncode:
                run(['git', '--git-dir', self.cfg.fx_git, 'fetch', '-q', '--filter=blob:none', '--depth=1',
                     up.get('MOZILLA_REPO', 'mozilla'), f'+refs/tags/{tag}:refs/tags/{tag}'], log_path=lp, timeout=1800)
            carried = self.p('carried')
            shutil.rmtree(carried, ignore_errors=True)
            shutil.copytree(os.path.join(snap, 'patches'), carried)
            run([sys.executable, '-I', os.path.join(snap, 'tools', 'series.py'), '--patches', os.path.join(snap, 'patches'),
                 'rehearse', '--git', self.cfg.fx_git, '--onto', tag, '--report', self.p('series-rehearse.txt'),
                 '--export', carried], log_path=lp, check=False, timeout=3600)
            return [self.p('series-rehearse.txt') + ' (each patch: clean, merged three-way, or conflict, with its files)',
                    carried + ' (the series carried onto the new tag; files in conflict are left out of their patch)']
        except Exception as e:
            return [f'(conflict table could not be made: {e}; log {lp})']

    def ph_lock(self):
        snap = self.p('snapshot')
        ld = self.p('lock'); os.makedirs(ld, exist_ok=True)
        try:
            text, changes = lockgen.make_lock(self.v, self.prev_lock_path(), self.p('src'), self.meta['source'],
                                              self.cfg.dl, ld, log_path=os.path.join(ld, 'lock.log'))
        except lockgen.LockError as e:
            raise Fail(e.cls, str(e), [os.path.join(ld, 'lock.log')] + e.evidence, tail(os.path.join(ld, 'lock.log'), 30))
        out = os.path.join(ld, f'{self.v}.lock')
        open(out, 'w').write(text)
        open(os.path.join(ld, 'changes.txt'), 'w').write(changes)
        log(f'lock written: {out}\n{changes}')
        committed = os.path.join(self.cfg.repo, 'build', 'locks', f'{self.v}.lock')
        if os.path.exists(committed) and open(committed).read() == text:
            self.meta['lock_note'] = 'identical to the committed lock'
        elif os.path.exists(committed):
            # A lock for this version is already committed and differs: never overwrite it unattended.
            d = subprocess.run(['diff', '-u', committed, out], capture_output=True, text=True).stdout
            open(os.path.join(ld, 'differs-from-committed.diff'), 'w').write(d)
            raise Fail('lock', f'the lock written for {self.v} differs from the one already committed '
                       f'(build/locks/{self.v}.lock)', [os.path.join(ld, 'differs-from-committed.diff')], d[-3000:])
        elif self.meta.get('commit_lock'):
            shutil.copy2(out, committed)
            run(['git', '-C', self.cfg.repo, 'add', '--', f'build/locks/{self.v}.lock'])
            msg = f'Lock for Mozilla {self.v}, written by release/release.py\n\n{changes}'
            run(['git', '-C', self.cfg.repo, 'commit', '-q', '-m', msg, '--', f'build/locks/{self.v}.lock'],
                env=dict(os.environ, TZ='UTC'))   # commit dates in UTC (+0000)
            self.meta['commit'] = run(['git', '-C', self.cfg.repo, 'rev-parse', 'HEAD']).stdout.decode().strip()
            self.meta['lock_note'] = f'committed as {self.meta["commit"][:12]}'
        else:
            self.meta['lock_note'] = 'written by this run, not committed (--commit not given)'
        bd = self.meta.get('build_date')
        if bd:
            # A rebuild of the same version (docs/UPDATES.md, "Rollback and pausing"): the lock's BUILD_DATE, which
            # becomes the app's BuildID, is raised for this build only, so installed copies are offered it. The
            # committed lock is not changed; BUILDINFO.txt names the lock this build used.
            m = re.search(r'^set BUILD_DATE (\d{14})$', text, re.M)
            if not m:
                raise Fail('lock', f'the lock for {self.v} has no "set BUILD_DATE" line to raise', [out])
            if bd <= m.group(1):
                raise Fail('lock', f'--build-date {bd} is not later than the lock\'s BUILD_DATE {m.group(1)}: the '
                           'browser offers a rebuild only when its build id differs, and ours only rise')
            text = text[:m.start(1)] + bd + text[m.end(1):]
            out = os.path.join(ld, f'{self.v}.build-date-{bd}.lock')
            open(out, 'w').write(text)
            self.meta['lock_note'] = (self.meta.get('lock_note', '') + f'; BUILD_DATE raised from {m.group(1)} to {bd} '
                                      'for this build (--build-date)').lstrip('; ')
        shutil.copy2(out, os.path.join(snap, 'build', 'locks', f'{self.v}.lock'))
        self.meta['lock_sha256'] = sha256_file(out)
        self.meta['lock_changes'] = changes

    # ---- build phases through build/build.sh
    def build_env(self):
        e = dict(os.environ)
        commit = self.meta['commit']
        if self.meta.get('lock_note', '').startswith('written by this run'):
            commit += f' + build/locks/{self.v}.lock written by release/release.py (sha256 {self.meta["lock_sha256"]})'
        elif self.meta.get('build_date'):
            commit += (f' + build/locks/{self.v}.lock with BUILD_DATE {self.meta["build_date"]} (release/release.py run '
                       f'--build-date; sha256 {self.meta["lock_sha256"]})')
        e.update(OMB_WORK=self.p('build'), OMB_DL=self.cfg.dl, OMB_OS_EXPORTS=self.cfg.os_exports,
                 OMB_CHECK_OS=' '.join(self.cfg.check_os), OMB_REPO_COMMIT=commit, OMB_UPDATER=self.cfg.updater,
                 OMB_MAR_CHANNEL_ID=self.cfg.mar_channel, OMB_UPDATE_URL=self.cfg.update_url)
        kf = self.cfg.sb_keyfile(self.v)
        if kf:
            e['OMB_SAFEBROWSING_KEYFILE'] = kf
        e.pop('FORCE', None)
        return e

    def gate_open(self, phase):
        if not self.cfg.build_gate or phase not in ('prepare', 'compile'):
            return True
        return subprocess.run(self.cfg.build_gate, shell=True).returncode == 0

    def wrap(self, cmd, step):
        """OMB_BUILD_WRAPPER (e.g. a command that queues heavy jobs) in front of a heavy command; {name} becomes the step."""
        w = os.environ.get('OMB_BUILD_WRAPPER', '')
        if not w:
            return cmd
        return shlex.split(w.replace('{name}', f'glorev-{self.v}-{step}')) + cmd

    def build_phase(self, phase):
        lp = os.path.join(self.logs, f'build-{phase}.log')
        cmd = self.wrap(['bash', os.path.join(self.p('snapshot'), 'build', 'build.sh'), self.v, phase], phase)
        t0, said = time.time(), 0
        while True:
            # The gate is waited for before the build lock is taken, so a closed gate never holds the lock.
            while not self.gate_open(phase):
                if time.time() - t0 > 6 * 3600:
                    raise Fail('tool', f'the build gate has said "wait" for 6 hours: {self.cfg.build_gate} (a gate '
                               'that matches itself, such as pgrep -f on a pattern in its own command line, never opens: '
                               'write the pattern as [m]ach build)', [lp])
                if time.time() - said > 600:
                    log(f'build gate says wait: {self.cfg.build_gate}')
                    said = time.time()
                time.sleep(60)
            lockf = None
            if self.cfg.build_lock and phase not in ('image', 'fetch'):
                lockf = open(self.cfg.build_lock, 'a')
                log(f'waiting for the build lock {self.cfg.build_lock}')
                fcntl.flock(lockf, fcntl.LOCK_EX)
                log(f'build lock taken after {time.time() - t0:.0f} s')
            if self.gate_open(phase):
                break
            fcntl.flock(lockf, fcntl.LOCK_UN)
            lockf.close()
        self.meta['phases'][phase]['lock_wait_secs'] = time.time() - t0
        self.save()
        try:
            t1 = time.time()
            with open(lp, 'ab') as lf:
                lf.write(f'\n$ {" ".join(cmd)}   ({dt.datetime.now().isoformat()})\n'.encode())
                lf.flush()
                rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, env=self.build_env()).returncode
            self.meta['phases'][phase]['work_secs'] = time.time() - t1
            self.save()
        finally:
            if lockf:
                fcntl.flock(lockf, fcntl.LOCK_UN)
                lockf.close()
        if rc:
            self.build_failed(phase, rc, lp)

    def build_failed(self, phase, rc, lp):
        text = tail(lp, 600)
        steps = re.findall(r'\] step (\w+)$', text, re.M)
        step = steps[-1] if steps else phase
        err = re.findall(r'ERROR: (.*)$', text, re.M)
        # Without build.sh's own ERROR line, name the build system's last error (mach, the compiler, the linker)
        moz = re.findall(r'^(?:\s*[\d:.]+\s+)?(.*(?:\berror\b|Error:|\bfatal\b).*)$', text, re.M)
        what = f'build/build.sh {self.v} {phase} exited {rc} in step {step}' + (
            f': {err[-1]}' if err else f'; last error line: {moz[-1].strip()[:300]}' if moz else '')
        cls = {'fetch': 'network', 'verify': 'verify', 'patch': 'series', 'check': 'check'}.get(step, 'build')
        if err and ('sha256 mismatch' in err[-1] or 'chain-of-trust' in err[-1] or 'not signed by' in err[-1]):
            cls = 'verify'
        st = os.path.join(self.p('build'), 'state')
        ev = [lp, st]
        if step == 'check':
            ev += [os.path.join(st, f) for f in ('isa-check.txt', 'xul-waker.txt')]
            ev += [os.path.join(st, f'static-check-{fl}.txt') for fl in
                   lockgen.floors(os.path.join(self.p('snapshot'), 'build', 'locks', f'{self.v}.lock'))]
        raise Fail(cls, what, ev, '\n'.join(text.splitlines()[-60:]))

    def ph_image(self): self.build_phase('image')
    def ph_fetch(self): self.build_phase('fetch')
    def ph_prepare(self): self.build_phase('prepare')
    def ph_compile(self): self.build_phase('compile')
    def ph_package(self): self.build_phase('package')

    # ---- checks that need no Mac
    def ph_checks(self):
        b = self.p('build'); st = os.path.join(b, 'state'); out = os.path.join(b, 'out')
        snap = self.p('snapshot')
        os.makedirs(self.p('checks'), exist_ok=True)
        res, fails = {}, []
        floors = lockgen.floors(os.path.join(snap, 'build', 'locks', f'{self.v}.lock'))
        app_name = open(os.path.join(st, 'app-name.txt')).read().strip()
        expect = json.load(open(os.path.join(snap, 'release', 'expected-failures.json')))

        def add(name, ok, detail=''):
            res[name] = {'ok': bool(ok), 'detail': detail}
            if not ok:
                fails.append(f'{name}: {detail}')

        # 1. the build's own checks ran (their records exist) and passed (build/build.sh stops otherwise)
        add('instruction-set check ran', os.path.exists(os.path.join(st, 'isa-check.txt')), 'state/isa-check.txt missing')
        add('audio wake-up check ran', os.path.exists(os.path.join(st, 'xul-waker.txt')), 'state/xul-waker.txt missing')
        for fl in floors:
            j = os.path.join(st, f'static-check-{fl}.json')
            if not os.path.exists(j):
                add(f'static check ran for the {fl} package', False, f'{j} missing: the static check was skipped')
                continue
            try:
                sj = json.load(open(j))
                targets = sorted(t if isinstance(t, str) else str(t.get('os', t)) for t in sj.get('targets', []))
                add(f'static check passed for the {fl} package ({", ".join(self.cfg.check_os)})', sj.get('verdict') == 'pass',
                    f'verdict {sj.get("verdict")!r} in {j}; read static-check-{fl}.txt beside it')
                res[f'static check passed for the {fl} package ({", ".join(self.cfg.check_os)})']['targets'] = targets
            except Exception as e:
                add(f'static check passed for the {fl} package', False, f'unreadable {j}: {e}')
        # 2. legacy-support linked into XUL in every package (the silent skip of 2026-12-18)
        for fl in floors:
            rl = os.path.join(st, f'relinked-{fl}.txt')
            lines = open(rl).read().splitlines() if os.path.exists(rl) else []
            add(f'XUL linked to legacy-support in the {fl} package',
                any(l.split('\t')[0].endswith('MacOS/XUL') for l in lines),
                f'{rl}: {len(lines)} binaries listed, XUL not among them')
        # 3. zips, checksums, BUILDINFO
        zips = sorted(z for z in os.listdir(out) if z.endswith('.zip')) if os.path.isdir(out) else []
        add('one zip per legacy-support floor', len(zips) == len(floors), f'{len(zips)} zips for floors {floors}: {zips}')
        for z in zips:
            want = open(os.path.join(out, z + '.sha256')).read().split()[0]
            add(f'{z} matches its .sha256', sha256_file(os.path.join(out, z)) == want, 'checksum differs')
            t = subprocess.run(['unzip', '-tq', os.path.join(out, z)], capture_output=True, text=True)
            add(f'{z} unzips cleanly', t.returncode == 0, (t.stdout + t.stderr)[-500:])
        bi_path = os.path.join(out, 'BUILDINFO.txt')
        bi = open(bi_path).read() if os.path.exists(bi_path) else ''
        add('BUILDINFO names this release and commit', self.v in bi and self.meta['commit'][:12] in bi, bi_path)
        # 4. brand and services checks on each app
        cond = {'no-safebrowsing-key': not self.cfg.keyed(), 'updater-off': self.cfg.updater != '1', 'always': True}
        expected = {e['check']: e for e in expect['services'] if cond.get(e['when'])}
        prefs = os.path.join(b, 'src', 'browser', 'app', 'profile', '00-hardening.js')
        for fl in floors:
            app = os.path.join(b, f'app-{fl}', app_name)
            j = self.p('checks', f'brand-{fl}.json')
            r = subprocess.run([sys.executable, '-I', os.path.join(snap, 'tests', 'brand', 'brand_check.py'), app, '--json', j],
                               capture_output=True, text=True)
            open(j[:-5] + '.txt', 'w').write(r.stdout + r.stderr)
            add(f'brand check, {fl} package', r.returncode == 0, f'exit {r.returncode}, {j[:-5]}.txt')
            j = self.p('checks', f'services-{fl}.json')
            extra = []
            mc = os.path.join(b, 'src', 'toolkit', 'mozapps', 'update', 'updater')   # Mozilla's update certificates
            if os.path.exists(os.path.join(mc, 'release_primary.der')):
                extra = ['--mozilla-certs', mc]
            if self.cfg.updater == '1':   # exactly our certificates, channel id and update address
                extra += ['--certs', self.our_certs(), '--mar-channel', self.cfg.mar_channel,
                          '--update-url', self.cfg.update_url]
            r = subprocess.run([sys.executable, '-I', os.path.join(snap, 'tests', 'services', 'check_services.py'), app,
                                '--prefs-file', prefs, '--json', j] + extra, capture_output=True, text=True)
            open(j[:-5] + '.txt', 'w').write(r.stdout + r.stderr)
            if r.returncode not in (0, 1) or not os.path.exists(j):
                add(f'services check ran, {fl} package', False, f'exit {r.returncode}: {(r.stdout + r.stderr)[-800:]}')
                continue
            for name, v in json.load(open(j))['checks'].items():
                key = f'services, {fl} package: {name}'
                if v.startswith('FAIL') and name in expected:
                    res[key] = {'ok': True, 'expected_failure': expected[name]['why'], 'detail': v}
                elif v.startswith('FAIL'):
                    add(key, False, v)
                elif name in expected:
                    res[key] = {'ok': True, 'detail': 'passes now; take it out of release/expected-failures.json'}
                else:
                    res[key] = {'ok': True, 'detail': v}
        json.dump(res, open(self.p('checks', 'checks.json'), 'w'), indent=1)
        lines = []
        for k, v in res.items():
            s = ('xfail ' if v.get('expected_failure') else 'ok    ' if v['ok'] else 'FAIL  ') + k
            if v.get('expected_failure'):
                s += f'  (fails as expected: {v["expected_failure"]})'
            elif not v['ok']:
                s += f'  [{v["detail"]}]'
            lines.append(s)
        open(self.p('checks', 'CHECKS.txt'), 'w').write('\n'.join(lines) + '\n')
        if fails:
            raise Fail('check', f'{len(fails)} check(s) failed: ' + '; '.join(fails)[:1500],
                       [self.p('checks', 'CHECKS.txt'), self.p('checks')])
        self.meta['checks'] = {'count': len(res), 'expected_failures': sum(1 for v in res.values() if v.get('expected_failure'))}
        log(f'checks: {len(res)} passed or failed as expected')

    def update_file_name(self):
        """The update file each release carries when the updater is on: the last part of OMB_UPDATE_URL with the
        values a Mac fills in (docs/UPDATES.md). Without it the browser's daily check gets an error, and after 10 in a
        row Firefox shows its "couldn't update" notice."""
        if self.cfg.updater != '1':
            return ''
        name = self.cfg.update_url.rstrip('/').rsplit('/', 1)[-1]
        return name.replace('%BUILD_TARGET%', 'Darwin_x86_64-gcc3').replace('%CHANNEL%', 'esr')

    def our_certs(self):
        """update_primary.pem and update_secondary.pem as this repository's series adds them (services-mar-certs.patch),
        in the checks folder, for the services check."""
        d = self.p('checks', 'certs')
        os.makedirs(d, exist_ok=True)
        text = open(os.path.join(self.p('snapshot'), 'patches', 'hardening', 'services-mar-certs.patch')).read()
        for role in ('primary', 'secondary'):
            m = re.search(r'^\+\+\+ b/\S*update_%s\.pem\n@@[^\n]*\n((?:\+[^\n]*\n)+)' % role, text, re.M)
            if not m:
                raise Fail('check', f'services-mar-certs.patch has no update_{role}.pem', [d])
            open(os.path.join(d, f'update_{role}.pem'), 'w').write(''.join(l[1:] + '\n' for l in m.group(1).splitlines()))
        return d

    def ph_notes(self):
        st = self.cfg.load_state()
        if st.get('built') == self.prev_version() and st.get('built_commit'):
            self.meta['prev_commit'] = st['built_commit']
        try:
            text, complete = notesmod.write_notes(self.v, self.prev_version(), self.p('snapshot'), self.p('build', 'out'),
                                                  self.meta, log_path=os.path.join(self.logs, 'notes.log'))
        except notesmod.NetError as e:
            raise Fail('network', str(e), [os.path.join(self.logs, 'notes.log')])
        os.makedirs(self.p('notes'), exist_ok=True)
        open(self.p('notes', 'NOTES.md'), 'w').write(text)
        self.meta['notes_complete'] = complete
        if not complete:
            log("notes: Mozilla's advisory for this release was not found yet; the draft says so")

    def ph_draft(self):
        out = self.p('build', 'out')
        brand = lockgen.brand_conf(self.p('snapshot'))
        d = os.path.join(self.cfg.home, 'drafts', f'{brand.get("BRAND_SHORT", "omb")}-{self.v}')
        try:
            if os.path.exists(d):
                shutil.rmtree(d)
            os.makedirs(d)
            zips = sorted(z for z in os.listdir(out) if z.endswith('.zip'))
            for f in sorted(os.listdir(out)):
                if f.endswith(('.zip', '.sha256')) or f == 'BUILDINFO.txt':
                    lockgen.link_or_copy(os.path.join(out, f), os.path.join(d, f))
            with open(os.path.join(d, 'SHA256SUMS'), 'w') as f:
                for z in zips:
                    f.write(f'{sha256_file(os.path.join(out, z))}  {z}\n')
            shutil.copy2(self.p('notes', 'NOTES.md'), d)
            shutil.copy2(self.p('checks', 'CHECKS.txt'), d)
            upd = self.update_file_name()
            if upd:   # offers nothing until a signed update has installed on a real OS X 10.10 Mac (docs/UPDATES.md)
                run([sys.executable, '-I', os.path.join(self.p('snapshot'), 'update', 'make-update-xml.py'), '--empty',
                     '-o', os.path.join(d, upd)])
            shutil.copy2(self.p('lock', 'changes.txt'), os.path.join(d, 'LOCK-CHANGES.txt'))
            shutil.copy2(self.p('lock', f'{self.v}.lock'), d)
            if self.meta.get('carry') and os.path.exists(self.p('carry', 'CARRY-AUDIT.md')):
                shutil.copy2(self.p('carry', 'CARRY-AUDIT.md'), d)
            open(os.path.join(d, 'TIMINGS.tsv'), 'w').write(self.timings_tsv())
            open(os.path.join(d, 'NEXT.md'), 'w').write(self.person_steps(d, zips, brand))
            status = 'BUILT AND CHECKED' if self.meta.get('notes_complete') else \
                "BUILT AND CHECKED, NOTES INCOMPLETE (Mozilla's advisory was not found yet; release.py notes refreshes them)"
            open(os.path.join(d, 'STATUS'), 'w').write(status + '\n')
            for z in zips:
                if sha256_file(os.path.join(d, z)) != open(os.path.join(d, z + '.sha256')).read().split()[0]:
                    raise Fail('draft', f'{z} in the draft does not match its checksum', [d])
        except OSError as e:
            raise Fail('draft', f'writing the draft folder failed: {e}', [d])
        self.meta['draft'] = d
        st = self.cfg.load_state()
        st.update(built=self.v, built_commit=self.meta['commit'], built_lock=self.p('lock', f'{self.v}.lock'),
                  built_at=time.time(), built_draft=d)
        st.setdefault('history', []).append({'version': self.v, 'draft': d, 'commit': self.meta['commit'],
                                             'secs': round(time.time() - self.meta['started']), 'finished': time.time()})
        st.get('failed', {}).pop(self.v, None)
        st.get('waiting', {}).pop(self.v, None)
        self.cfg.save_state(st)
        tailmod.enqueue(self.cfg, self.v, d, run_dir=self.dir)   # the overnight Mac test, signing and publishing
        if not self.meta.get('notes_complete'):
            open(os.path.join(d, 'STATUS'), 'a').write("NOTES INCOMPLETE: Mozilla's advisory was not found yet; the "
                                                       'sign phase refreshes the notes and waits for it\n')
        notify(self.cfg, 'draft' if self.meta.get('notes_complete') else 'notes-pending', d)
        log(f'draft ready: {d}')

    def timings_tsv(self):
        rows = ['phase\tseconds\twaiting_for_build_lock_s\tstart_utc']
        for ph in PHASES:
            r = self.meta['phases'].get(ph)
            if r and r.get('ok'):
                rows.append(f'{ph}\t{r["secs"]:.0f}\t{r.get("lock_wait_secs", 0):.0f}\t'
                            f'{dt.datetime.fromtimestamp(r["start"], dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}')
        tsv = os.path.join(self.p('build'), 'state', 'times.tsv')
        if os.path.exists(tsv):
            rows.append('\n# build/build.sh steps: name, start, end (epoch s), wall s, user s, sys s, max KB')
            rows += [l.rstrip('\n') for l in open(tsv)]
        return '\n'.join(rows) + '\n'

    def person_steps(self, d, zips, brand):
        main = [z for z in zips if '-macos10.' not in z]
        sha = open(os.path.join(d, main[0] + '.sha256')).read().split()[0] if main else ''
        return '\n'.join([
            f'# What happens next to this draft ({brand.get("BRAND_NAME", "omb")} {self.v})', '',
            'The rest runs nightly through release/release.py tail (docs/UPKEEP.md):', '',
            ("0. The patch series was carried to this release: CARRY-AUDIT.md lists every change to what the patches do "
             "(only in the files that were in conflict).\n" if self.meta.get('carry') else '') +
            '1. mactest: on the next night, while the test Mac is idle, the smoke suite runs on it headless '
            '(and the silent sound check when the sound-output code changed). It fills the "Tested on a real Mac" line '
            'of NOTES.md.',
            f'   zip tested: {main[0] if main else "(none)"}', f'   sha256: {sha}',
            '2. sign: SHA256SUMS over every release file, signed (SHA256SUMS.minisig, keys/minisign.pub).',
            '3. publish: the release on GitHub with NOTES.md as its text, once publishing is switched on (OMB_PUBLISH=1); '
            'until then PUBLISH-PLAN.md says what would go out.',
            '4. The updater: ' + ('built in. The night test also updates the newest published release to this '
                                  'build on the Mac; the sign phase then makes, signs and offers this release\'s '
                                  'complete update once updates are on (docs/UPDATES.md, section 4a), and otherwise '
                                  'keeps the update file empty.' if self.cfg.updater == '1' else
                                  'OFF in this build, so there are no update files.'),
            '', 'A failure stops the tail with FAILED.md in its record folder and wakes '
            'whoever is set up to fix it (OMB_NOTIFY, event failed).',
            '', f'Draft folder: {d}', f'Run folder: {self.dir}', ''])


# ---------------------------------------------------------------------------------------------------------------------
def cleanup_old_runs(cfg, keep_version):
    """Remove the build and source folders of finished runs older than the newest OMB_KEEP_RUNS (drafts stay)."""
    st = cfg.load_state()
    done = {h['version'] for h in st.get('history', [])}
    keep = set(sorted(done, key=vkey)[-cfg.keep_runs:]) | {keep_version}
    for v in done - keep:
        for sub in ('build', 'src', 'snapshot', 'source'):
            p = os.path.join(cfg.home, 'runs', v, sub)
            if os.path.isdir(p):
                log(f'removing {p} (older than the newest {cfg.keep_runs} runs)')
                shutil.rmtree(p, ignore_errors=True)


def cmd_run(a, cfg):
    vkey(a.version)
    lockf = open(os.path.join(cfg.home, 'pipeline.lock'), 'a')
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log(f'another release run holds {cfg.home}/pipeline.lock')
        return EXIT['busy']
    bd = getattr(a, 'build_date', None)
    if bd and not re.fullmatch(r'\d{14}', bd):
        raise ValueError('--build-date takes 14 digits, YYYYMMDDHHMMSS (UTC)')
    rj = os.path.join(cfg.home, 'runs', a.version, 'run.json')
    old_bd = json.load(open(rj)).get('build_date') if os.path.exists(rj) else None
    r = Run(cfg, a.version, prev=a.prev, prev_lock=a.prev_lock, commit=a.commit, build_date=bd)
    moved = r.repo_moved()
    if bd and old_bd and bd != old_bd and not a.fresh:
        r.start_over(f'--build-date changed from {old_bd} to {bd}')
    if a.fresh:
        r.start_over('--fresh')
    elif moved:   # a fix committed after a failure: the build must come from the commit it names
        r.start_over(f'the repository moved from {r.meta["commit"][:12]} to {moved[:12]} after this run took its snapshot')
    only = a.only.split(',') if a.only else None
    try:
        rc = r.run_phases(until=a.until, only=only)
    finally:
        cfg.drop_keyfile(a.version)
    if rc == 0 and r.meta.get('result') == 'ok':
        if not a.keep_src:
            shutil.rmtree(r.p('src'), ignore_errors=True)
        if os.environ.get('OMB_KEEP_BUILD') != '1':  # keep out/ (zips, unstripped binaries) and state/; about 13 GB goes
            b = r.p('build')
            for n in (os.listdir(b) if os.path.isdir(b) else []):
                if n not in ('out', 'state'):
                    p = os.path.join(b, n)
                    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        cleanup_old_runs(cfg, a.version)
        print(json.dumps({'version': a.version, 'draft': r.meta.get('draft'),
                          'phases_s': {k: round(v.get('secs', 0)) for k, v in r.meta['phases'].items()}}, indent=1))
    return rc


def esr_candidates(versions_json, line):
    """ESR versions of one line listed in product-details' firefox_versions.json, and any newer ESR lines."""
    vals = [v for v in versions_json.values() if isinstance(v, str) and re.fullmatch(r'\d+\.\d+(\.\d+)?esr', v)]
    same = sorted((v for v in vals if major(v) == line), key=vkey)
    newer = sorted({major(v) for v in vals if major(v) > line})
    return same, newer


def watch_fail(cfg, cls, what, evidence):
    """A loud end of a watch that has no run folder: state/WATCH-FAILED.md, same layout as a run's FAILED.md."""
    p = os.path.join(cfg.home, 'state', 'WATCH-FAILED.md')
    open(p, 'w').write('\n'.join([
        f'# release/release.py watch: FAILED (exit {EXIT[cls]}, {cls})', '',
        f'Written {dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}. State: {cfg.state_path()}.', '',
        '## What failed', '', what, '', '## Evidence', ''] + [f'- {e}' for e in evidence] + [
        '', '## Usual fix', '', USUAL_FIX[cls], '', '## Where it stands', '',
        'Nothing was built. The next watch looks again; this file is replaced when it fails again.', '']))
    log(f'watch FAILED: {what} (report: {p})')
    notify(cfg, 'failed', p)
    return EXIT[cls]


def cmd_watch(a, cfg):
    os.makedirs(os.path.join(cfg.home, 'state'), exist_ok=True)
    wl = open(os.path.join(cfg.home, 'state', 'watch.lock'), 'a')
    try:
        fcntl.flock(wl, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log('another watch is running (a release run takes hours); this one has nothing to do')
        return 0
    st = cfg.load_state()
    locks = [n[:-5] for n in os.listdir(os.path.join(cfg.repo, 'build', 'locks')) if n.endswith('esr.lock')]
    line = major(max(locks, key=vkey))
    built = st.get('built') or max(locks, key=vkey)
    try:
        pd = json.loads(http_get(f'{PRODUCT_DETAILS}/firefox_versions.json', timeout=60))
    except Fail as f:
        first = st.setdefault('watch_error_since', time.time())
        st['last_watch_error'] = {'at': time.time(), 'what': f.what}
        cfg.save_state(st)
        log(f'product-details unreachable: {f.what}')
        if time.time() - first > 86400:  # one missed look is not news; a day of them is
            return watch_fail(cfg, 'network', f'product-details has not answered for over a day: {f.what}',
                              [f'{PRODUCT_DETAILS}/firefox_versions.json'])
        return 0
    st.pop('watch_error_since', None)
    same, newer = esr_candidates(pd, line)
    st['last_watch'] = {'at': time.time(), 'esr': same, 'newer_lines': newer}
    if newer and st.get('esr_move_noticed') != newer[-1]:
        p = os.path.join(cfg.home, 'state', f'ESR-MOVE-{newer[-1]}.md')
        open(p, 'w').write(f'# A newer ESR line is out: {newer[-1]}\n\nproduct-details firefox_versions.json:\n\n'
                           f'{json.dumps(pd, indent=1)}\n\n{USUAL_FIX["esr_move"]}\n')
        st['esr_move_noticed'] = newer[-1]
        notify(cfg, 'esr-move', p)
        log(f'newer ESR line {newer[-1]} noticed: {p}')
    cfg.save_state(st)
    if not same or vkey(same[-1]) <= vkey(built):
        log(f'nothing new: newest {line} ESR listed is {same[-1] if same else "(none)"}; built {built}')
        hours = float(os.environ.get('OMB_TIP_CHECK_HOURS', '24'))
        if hours and cfg.fx_git and time.time() - st.get('tip_check', {}).get('at', 0) > hours * 3600:
            try:  # early warning only: a failure here is logged, never fatal to the watch
                tip_check(cfg, line)
            except Fail as f:
                log(f'tip check failed: {f.what}')
        return 0
    target = same[-1]
    failed = st.get('failed', {}).get(target)
    if failed and not a.retry:
        transient = failed['code'] in (EXIT['network'], EXIT['busy'])
        if not transient or failed.get('attempts', 0) >= 6:
            log(f'{target} failed before (exit {failed["code"]}, {failed.get("report")}); not retried without --retry')
            return failed['code']
    try:  # product-details can list a release a little before all its files are out
        http_get(f'{ARCHIVE}/{target}/source/firefox-{target}.source.tar.xz.asc', timeout=60)
    except Fail as f:
        seen = st.setdefault('waiting', {}).setdefault(target, time.time())
        cfg.save_state(st)
        if time.time() - seen > 86400:
            return watch_fail(cfg, 'network', f'{target} has been listed on product-details for over a day and its '
                              f'source is still not published: {f.what}', f.evidence)
        log(f'{target}: listed, source not published yet ({f.what}); will look again')
        return 0
    log(f'new release {target} (built: {built}): running the pipeline')
    if a.dry_run:
        print(f'would run: release/release.py run {target} --prev {built}' + (' --commit' if a.commit else ''))
        return 0
    prev_lock = None
    if not os.path.exists(os.path.join(cfg.repo, 'build', 'locks', f'{built}.lock')) and st.get('built_lock'):
        prev_lock = st['built_lock']
    ra = argparse.Namespace(version=target, prev=built, prev_lock=prev_lock, commit=a.commit, fresh=False,
                            until=None, only=None, keep_src=False)
    rc = cmd_run(ra, cfg)
    if rc:
        st = cfg.load_state()
        f = st.setdefault('failed', {}).setdefault(target, {'attempts': 0})
        f.update(code=rc, at=time.time(), attempts=f.get('attempts', 0) + 1,
                 report=os.path.join(cfg.home, 'runs', target, 'FAILED.md'))
        cfg.save_state(st)
    return rc


def tip_check(cfg, line, quiet_if_same=True):
    """Rehearse the series onto Mozilla's live esr<line> branch (what the next point release will be built from) and
    tell when conflicts appear or change: the carry can start weeks before release day. No build."""
    if not cfg.fx_git or not os.path.isdir(cfg.fx_git):
        raise Fail('tool', 'OMB_FX_GIT is not set to a git directory of Mozilla\'s repository (a blobless clone will do: '
                   'git clone --bare --filter=blob:none <MOZILLA_REPO from patches/UPSTREAM>)')
    st = cfg.load_state()
    up = dict(l.strip().split('=', 1) for l in open(os.path.join(cfg.repo, 'patches', 'UPSTREAM'))
              if '=' in l and not l.startswith('#'))
    branch, tag = f'esr{line}', f'OMB_TIP_ESR{line}'
    lp = os.path.join(cfg.home, 'state', 'tip-check.log')
    try:
        run(['git', '--git-dir', cfg.fx_git, 'fetch', '-q', '--filter=blob:none', up['MOZILLA_REPO'],
             f'+refs/heads/{branch}:refs/remotes/mozilla/{branch}'], log_path=lp, timeout=3600)
    except subprocess.CalledProcessError:
        raise Fail('network', f'could not fetch {branch} from {up["MOZILLA_REPO"]}', [lp])
    run(['git', '--git-dir', cfg.fx_git, 'tag', '-f', tag, f'refs/remotes/mozilla/{branch}'], log_path=lp)
    tip = run(['git', '--git-dir', cfg.fx_git, 'rev-parse', tag]).stdout.decode().strip()
    rep = os.path.join(cfg.home, 'state', f'TIP-CHECK-{branch}.txt')
    r = run([sys.executable, '-I', os.path.join(cfg.repo, 'tools', 'series.py'), 'rehearse', '--git', cfg.fx_git,
             '--onto', tag, '--report', rep], log_path=lp, check=False, timeout=7200)
    if r.returncode not in (0, 1) or not os.path.exists(rep):
        raise Fail('tool', f'tools/series.py rehearse onto {branch} failed (exit {r.returncode})', [lp])
    conflicts = sorted(l.split()[0] for l in open(rep) if ' CONFLICT ' in l)
    merged = sorted(l.split()[0] for l in open(rep) if re.search(r'\smerged\s+[1-9]', l))
    # A pre-carried series (patches-next/) for this line: does it apply to the tip? That is what release day needs.
    nxt_ok, nrep = None, os.path.join(cfg.home, 'state', f'TIP-CHECK-{branch}-patches-next.txt')
    c = carry.read_carry(os.path.join(cfg.repo, 'patches-next'))
    if c and c.get('LINE') == str(line):
        rn = run([sys.executable, '-I', os.path.join(cfg.repo, 'tools', 'carry-recheck.py'), '--git', cfg.fx_git,
                  '--report', nrep, tag], log_path=lp, check=False, timeout=7200)
        if rn.returncode not in (0, 1):
            raise Fail('tool', f'tools/carry-recheck.py onto {branch} failed (exit {rn.returncode})', [lp])
        nxt_ok = rn.returncode == 0
    prev = st.get('tip_check', {})
    st['tip_check'] = {'at': time.time(), 'tip': tip, 'conflicts': conflicts, 'merged': merged, 'report': rep,
                       'patches_next_applies': nxt_ok}
    cfg.save_state(st)
    log(f'{branch} tip {tip[:12]}: patches/ has {len(conflicts)} patches in conflict, {len(merged)} merged three-way '
        f'({rep})' + ('' if nxt_ok is None else f'; patches-next/ {"applies" if nxt_ok else "does NOT apply"} ({nrep})'))
    if nxt_ok is None:
        news = (conflicts or merged) and (not quiet_if_same or (conflicts, merged) != (prev.get('conflicts'), prev.get('merged')))
        if news:
            notify(cfg, 'tip-conflicts', rep)
    elif not nxt_ok and (not quiet_if_same or prev.get('patches_next_applies') is not False):
        notify(cfg, 'tip-conflicts', nrep)
    return 0


def cmd_tip(a, cfg):
    locks = [n[:-5] for n in os.listdir(os.path.join(cfg.repo, 'build', 'locks')) if n.endswith('esr.lock')]
    try:
        return tip_check(cfg, major(max(locks, key=vkey)), quiet_if_same=False)
    except Fail as f:
        return watch_fail(cfg, f.cls, f.what, f.evidence)


def cmd_lock(a, cfg):
    """The lock phase alone (with the source and unpack phases it needs)."""
    r = Run(cfg, a.version, prev_lock=a.prev_lock)
    need = [ph for ph in ('preflight', 'source', 'unpack') if not r.meta['phases'].get(ph, {}).get('ok')]
    if need:
        rc = r.run_phases(only=need)
        if rc:
            return rc
    try:
        text, changes = lockgen.make_lock(a.version, a.prev_lock, r.p('src'), r.meta['source'], cfg.dl, r.p('lock'),
                                          log_path=r.p('lock', 'lock.log'))
    except lockgen.LockError as e:
        return r.fail('lock', Fail(e.cls, str(e), [r.p('lock', 'lock.log')] + e.evidence))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, 'w').write(text)
    print(changes)
    return 0


def cmd_notes(a, cfg):
    run_dir = os.path.join(cfg.home, 'runs', a.version)
    meta = json.load(open(os.path.join(run_dir, 'run.json')))
    text, complete = notesmod.write_notes(a.version, a.since or meta.get('prev'), os.path.join(run_dir, 'snapshot'),
                                          os.path.join(run_dir, 'build', 'out'), meta)
    open(os.path.join(a.draft, 'NOTES.md'), 'w').write(text)
    sp = os.path.join(a.draft, 'STATUS')
    if complete and os.path.exists(sp) and 'NOTES INCOMPLETE' in open(sp).read():
        open(sp, 'w').write('\n'.join(l for l in open(sp).read().splitlines() if 'NOTES INCOMPLETE' not in l) + '\n')
    print('notes complete' if complete else "notes still incomplete (Mozilla's advisory not found)")
    return 0


def cmd_status(a, cfg):
    print(json.dumps(cfg.load_state(), indent=1, sort_keys=True))
    return 0


def main():
    # A stop (systemctl stop, kill) ends the run through its finally blocks, so the Safe Browsing key file goes too
    import signal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('run')
    p.add_argument('version'); p.add_argument('--prev'); p.add_argument('--prev-lock')
    p.add_argument('--commit', action='store_true', help='commit the new lock to the repository before building')
    p.add_argument('--fresh', action='store_true'); p.add_argument('--until', choices=PHASES)
    p.add_argument('--only', help='comma-separated phases to (re)run, for testing')
    p.add_argument('--keep-src', action='store_true')
    p.add_argument('--build-date', metavar='YYYYMMDDHHMMSS',
                   help='rebuild this version with a later build id than its lock gives (the committed lock is not '
                        'changed): an update that installed copies of the same version are offered')
    p = sub.add_parser('watch')
    p.add_argument('--dry-run', action='store_true'); p.add_argument('--retry', action='store_true')
    p.add_argument('--commit', action='store_true')
    p = sub.add_parser('lock'); p.add_argument('version'); p.add_argument('--prev-lock', required=True)
    p.add_argument('--out', required=True)
    p = sub.add_parser('notes'); p.add_argument('version'); p.add_argument('--draft', required=True)
    p.add_argument('--since')
    sub.add_parser('status')
    sub.add_parser('tip', help="rehearse the series onto Mozilla's live ESR branch (early warning of conflicts)")
    p = sub.add_parser('tail', help='overnight test on a real Mac, signing, publishing (release/tail.py)')
    p.add_argument('--version'); p.add_argument('--add', metavar='DRAFT'); p.add_argument('--run', metavar='DIR')
    p.add_argument('--list', action='store_true'); p.add_argument('--slot', action='store_true')
    p.add_argument('--only', metavar='PHASE'); p.add_argument('--now', action='store_true')
    p.add_argument('--retry', action='store_true')
    p.add_argument('--update-proof', metavar='DRAFT', help='queue a build only for the update test on the Mac (never '
                   'signed or published): a rebuild with a newer build id (run --build-date)')
    a = ap.parse_args()
    cfg = Config()
    os.makedirs(cfg.home, exist_ok=True)
    try:
        rc = {'run': cmd_run, 'watch': cmd_watch, 'lock': cmd_lock, 'notes': cmd_notes, 'status': cmd_status,
              'tip': cmd_tip, 'tail': tailmod.cmd_tail}[a.cmd](a, cfg)
    except ValueError as e:
        print(f'usage: {e}', file=sys.stderr)
        rc = EXIT['usage']
    sys.exit(rc)


if __name__ == '__main__':
    main()
