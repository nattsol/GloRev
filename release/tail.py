#!/usr/bin/env python3
"""The release tail: a finished draft is tested overnight on a real old Mac, signed and published, unattended.
Run through release/release.py:

    release/release.py tail                         the next due phase for each queued draft (the nightly timer runs this)
    release/release.py tail --add DRAFT [--run DIR] queue a draft made elsewhere (DIR: the run folder that made it)
    release/release.py tail --list                  the queue, each draft's phases, the last build tested on the Mac
    release/release.py tail --slot                  tonight's test slot on the Mac and the record it was learned from
    release/release.py tail --version V --only PHASE [--now]   one phase (--now: ignore the night window)
    release/release.py tail --version V --retry     run a failed Mac test again on the next night

Phases, per draft, in order. tail/<version>/tail.json in OMB_RELEASE_HOME records each; a finished one is not redone.

  mactest  At night, on a real Mac running the oldest macOS the release supports. Waits for the test slot inside the
           night window (OMB_MAC_WINDOW, read in the zone OMB_MAC_TZ; the tail picks the hour inside the window with the
           least display activity in the Mac's power log, OMB_MAC_PREFER until there is a record).
           Proves the Mac is idle: asleep, with nothing having fully woken it or lit its display since it last went to
           sleep; or awake with its display off and no keyboard or mouse input for OMB_MAC_IDLE_MIN seconds. Then runs the headless smoke suite through tests/runner/mac_runner.py (decoy home, the test copy
           under its own bundle id, every trace removed and the removal proved). When the sound-output code changed
           since the last build tested on that Mac (release/audio-paths.txt says what counts), it also runs the silent
           sound check: digitally silent files play, the volume is never changed. A sleeping Mac is woken for it (the
           display lights for about a minute) and put back to sleep; one that is awake keeps its display off. Any doubt
           (awake and used lately, woken since its last sleep, unreachable) is looked at again every OMB_MAC_RECHECK_MIN
           minutes while the window has room; a doubt that lasts, another test running, or input or a full wake mid-run
           ends the night with no result and the next night tries again; OMB_MAC_STALL_NIGHTS nights in a row without a result is a notice. A failed suite, or anything left
           behind on the Mac, fails the release (exit 18).
           The update part (docs/UPDATES.md, "Switching updates on"): when an earlier build exists (the newest published
           release, else the newest draft that passed this test) and the updater is built, the earlier build is
           installed on the Mac and offered this draft's complete update from the Mac's loopback address: it must
           install, keep a profile's bookmark, login and setting, and start as the new build, and an update signed
           with a throwaway key must be refused. The test update is made from the package for the oldest macOS, under
           the test copy's own bundle id, and signed with the primary update key just before it runs. Its first pass
           switches updates on (state/tail-state.json "updates"); a failed update test does not fail the release: the
           release then offers nothing to installed copies (event update-failed). release/release.py tail
           --update-proof DRAFT queues a build only for this test (a rebuild with a newer build id), run on a night
           when no queued draft needs the Mac, never signed or published.
  sign     Fills the "Tested on a real Mac" line of NOTES.md, gathers the release files in the draft's release/
           folder, writes SHA256SUMS over them and signs it (SHA256SUMS.minisig, release/minisign.py) with the key
           OMB_SIGN_KEY_CMD prints. The key is read into this process's memory and never written anywhere. The
           signature is checked against keys/minisign.pub before the phase passes (exit 19 otherwise). Once updates
           are on (and OMB_UPDATES is not off), it also makes the complete update (<name>-<version>.complete.mar) from
           the package for the oldest macOS, signs it with the primary update key (OMB_MAR_PRIMARY_KEY_CMD, loaded into
           /dev/shm only), checks it against our certificate, its file list and its channel and version, and writes
           update-<target>-<channel>.xml offering it; otherwise the update file stays empty (offers nothing).
  publish  With OMB_PUBLISH=1: runs OMB_PUBLISH_GATE <commit> (a check of everything the push makes public; a non-zero
           exit stops the publish, exit 22), pushes the release commit and a tag v<version>, creates the release (GitHub through gh,
           OMB_PUBLISH_REPO; or a local folder standing in for it, OMB_PUBLISH_DIR) with NOTES.md as its text and the
           release/ folder's files attached, then reads the release back and checks every file and the signature
           (exit 22 otherwise). With OMB_PUBLISH unset or 0 (the default) it writes PUBLISH-PLAN.md, saying exactly
           what it would publish, and stops: the draft is complete and signed.

Settings (environment): OMB_MAC_HOST (ssh destination of the test Mac), OMB_MAC_TZ (the IANA zone the window is read in, default UTC),
OMB_MAC_WINDOW (the night window, HH:MM-HH:MM), OMB_MAC_PREFER (the slot until there is a record), OMB_MAC_LEARN (1: learn the slot),
OMB_MAC_RUNNER_ARGS (extra mac_runner.py arguments, e.g. --watch-apps; OMB_MAC_RUNNER_ARGS_FILE: the same, one
argument per line), OMB_MAC_HOLD (a file whose presence stops
every Mac test; default <OMB_RELEASE_HOME>/state/MAC-HOLD), OMB_MAC_SOUND (auto, always or never), OMB_MAC_LABEL
(smoke expectations label, default omb), OMB_MAC_STALL_NIGHTS (default 4),
OMB_MAC_IDLE_MIN (default 7200), OMB_MAC_RECHECK_MIN (default 45), OMB_MAC_RUNNER (the runner; for tests),
OMB_SIGN_KEY_CMD, OMB_MAR_PRIMARY_KEY_CMD (prints the update key's secret-store entry), OMB_MAR_CHANNEL_ID, OMB_UPDATE_URL,
OMB_UPDATES (auto: offer each release once the update test has passed; off: every release offers nothing),
OMB_MAC_UPDATE_TEST (auto, or never), OMB_PUBLISH_GATE, OMB_PUBLISH, OMB_PUBLISH_REPO, OMB_PUBLISH_DIR, OMB_PUBLISH_GIT (git remote to push to),
OMB_PUBLISH_MIRRORS (more remotes), OMB_PUBLISH_SOURCE (0: leave out Mozilla's source tarball), OMB_TAIL_BEFORE (a
command run at the night's slot, before the Mac is checked, that may queue a newer build in the draft's place with
tail --add; the tail then tests that one), OMB_NOW and
OMB_TAIL_NO_SLEEP=1 (a fake clock, for tests).

Events for OMB_NOTIFY: mactest-passed, mactest-skipped, mactest-stalled, update-passed, update-failed, signed,
publish-held, published, failed, notes-pending; then tail-done, once, at the end of a run that sent any of those (or stopped with an error): its path is
state/TAIL-LAST.txt, whose first line sums up the whole run in one line and whose rest is the detail. A notify command
that wants one notice a night sends tail-done and only logs the others.
"""
import datetime as dt, fcntl, fnmatch, hashlib, json, os, re, shlex, shutil, signal, subprocess, sys, time, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import minisign  # noqa: E402
import updates  # noqa: E402

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8
    ZoneInfo = None

PHASES = ['mactest', 'sign', 'publish']
EXIT = dict(ok=0, usage=2, tool=10, mactest=18, sign=19, publish=22)
FENCE = chr(96) * 3
RUN_BUDGET_MIN = 60          # a night's test (copy, suite, sound check) must start this long before the window ends
SOUND_ONLY = 'audio-output,media-h264-sound,media-aac-sound,audio-output-repeat,about-support'

USUAL_FIX = {
    'mactest': "The smoke suite failed on the real Mac, or the runner left something behind there. Do not publish. "
               "Read the run records named below (mac-run.json: step verify-clean lists anything left behind; "
               "smoke.json: each check). A check that fails on the Mac and passed on the previous release is a "
               "regression: fix it in the patch series and let the pipeline build again. A test that failed for a "
               "reason outside the build (the Mac's network, a page that changed) can be tried again on the next "
               "night with: release/release.py tail --version VERSION --retry. Anything left behind on the Mac is "
               "removed by hand, from the exact paths listed; never by guesswork.",
    'sign': "Signing failed: the key command printed no key, the key is not the one in keys/minisign.pub, or a file "
            "changed after it was checked. Do not work around it. If the key in the store was replaced, that is a "
            "key change (docs/VERIFY.md, 'If the key changes').",
    'publish': "Publishing failed or the published files do not read back as signed. Read the evidence; nothing is "
               "rolled back on its own. A release that is half up is finished or deleted by hand on the release "
               "page, then: release/release.py tail --version VERSION --only publish.",
    'tool': "A tool or setting the tail needs is missing (named below). Install or set it and run the same command.",
}


class TailFail(Exception):
    def __init__(self, cls, what, evidence=(), detail=''):
        super().__init__(what)
        self.cls, self.what, self.evidence, self.detail = cls, what, list(evidence), detail


class Doubt(Exception):
    """Not tonight: something about the Mac is not certain. No result; the next night tries again."""


def log(msg):
    print(f'[{dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}] tail: {msg}', file=sys.stderr, flush=True)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def write_text(path, text):
    """A new file in place of the old one (a draft's files can be hard links shared with another folder)."""
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        f.write(text)
    os.replace(tmp, path)


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


# ---- the tail's own state: the queue, the last builds tested on the Mac, what was published ----------------------
# Kept apart from release.py's state.json, which the watcher holds in memory through a long tip check.
def load_t(cfg):
    p = os.path.join(cfg.home, 'state', 'tail-state.json')
    try:
        return json.load(open(p))
    except FileNotFoundError:
        return {}


def save_t(cfg, st):
    save_json(os.path.join(cfg.home, 'state', 'tail-state.json'), st)


# ---- settings and clock --------------------------------------------------------------------------------------------
def _hm(s):
    h, m = s.strip().split(':')
    return int(h) * 60 + int(m)


class Settings:
    def __init__(self, home):
        e = os.environ
        self.mac_host = e.get('OMB_MAC_HOST', '')
        self.tzname = e.get('OMB_MAC_TZ', 'UTC')
        w = (e.get('OMB_MAC_WINDOW') or '00:00-05:00').split('-')
        p = (e.get('OMB_MAC_PREFER') or '02:00-03:00').split('-')
        self.window = (_hm(w[0]), _hm(w[1]))
        self.prefer = (_hm(p[0]), _hm(p[1]))
        if not (0 <= self.window[0] < self.window[1] <= 24 * 60) or self.window[1] - self.window[0] < RUN_BUDGET_MIN:
            raise ValueError('OMB_MAC_WINDOW must be HH:MM-HH:MM within one day and at least an hour long')
        self.learn = e.get('OMB_MAC_LEARN', '1') != '0'
        self.runner_args = shlex.split(e.get('OMB_MAC_RUNNER_ARGS', ''))
        af = e.get('OMB_MAC_RUNNER_ARGS_FILE', '')   # one argument per line (paths with spaces, from a unit's env file)
        if af:
            self.runner_args += [l.rstrip('\n') for l in open(af) if l.strip() and not l.startswith('#')]
        self.runner = e.get('OMB_MAC_RUNNER') or os.path.join(REPO, 'tests', 'runner', 'mac_runner.py')
        self.hold = e.get('OMB_MAC_HOLD') or os.path.join(home, 'state', 'MAC-HOLD')
        self.sound = e.get('OMB_MAC_SOUND', 'auto')
        self.label = e.get('OMB_MAC_LABEL', 'omb')
        self.stall_nights = int(e.get('OMB_MAC_STALL_NIGHTS', '4'))
        self.idle_min = int(e.get('OMB_MAC_IDLE_MIN', '7200'))
        self.recheck_min = int(e.get('OMB_MAC_RECHECK_MIN', '45'))
        self.key_cmd = e.get('OMB_SIGN_KEY_CMD', '')
        self.mar_key_cmd = e.get('OMB_MAR_PRIMARY_KEY_CMD', '')
        self.mar_channel = e.get('OMB_MAR_CHANNEL_ID', '')
        self.update_url = e.get('OMB_UPDATE_URL', '')
        self.updates = e.get('OMB_UPDATES', 'auto')
        self.update_test = e.get('OMB_MAC_UPDATE_TEST', 'auto')
        self.publish_gate = e.get('OMB_PUBLISH_GATE', '')
        self.publish = e.get('OMB_PUBLISH', '0') == '1'
        self.pub_repo = e.get('OMB_PUBLISH_REPO', '')
        self.pub_dir = e.get('OMB_PUBLISH_DIR', '')
        self.pub_git = e.get('OMB_PUBLISH_GIT', '')
        self.mirrors = e.get('OMB_PUBLISH_MIRRORS', '').split()
        self.pub_source = e.get('OMB_PUBLISH_SOURCE', '1') != '0'
        self.fake = e.get('OMB_TAIL_NO_SLEEP') == '1'
        now = e.get('OMB_NOW')
        self._now = None
        if now:
            self._now = float(now) if re.fullmatch(r'\d+(\.\d+)?', now) else dt.datetime.fromisoformat(now).timestamp()

    def tz(self):
        if self.tzname == 'UTC' or ZoneInfo is None:
            return dt.timezone.utc
        return ZoneInfo(self.tzname)

    def now(self):
        return self._now if self._now is not None else time.time()

    def local(self, t=None):
        return dt.datetime.fromtimestamp(self.now() if t is None else t, self.tz())

    def sleep_until(self, t, check=None):
        while self.now() < t:
            if check:
                check()
            if self.fake:
                self._now = t
                return
            time.sleep(min(60, max(1, t - self.now())))


# ---- the Mac's sleep and wake record: asleep now, display activity over time ---------------------------------------
EV = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([+-]\d{4}) (\S+)\s+(.*?)\s*$')


def classify(line):
    """One line of pmset -g log as (epoch, kind, detail), or None. Kinds: display_on, display_off, full_wake,
    dark_wake, maint_sleep, own_sleep (a sleep from the Apple menu or power button), cmd_sleep
    (a command's sleep, like ours), idle_sleep, sleep."""
    m = EV.match(line.strip())
    if not m:
        return None
    when, tz, typ, rest = m.groups()
    t = dt.datetime.strptime(f'{when} {tz}', '%Y-%m-%d %H:%M:%S %z').timestamp()
    rest = re.sub(r'\s+', ' ', rest)
    if typ == 'Notification':
        if 'Display is turned on' in rest:
            return t, 'display_on', ''
        if 'Display is turned off' in rest:
            return t, 'display_off', ''
        return None
    if typ == 'Sleep':
        if 'Maintenance Sleep' in rest:
            return t, 'maint_sleep', ''
        sp = re.search(r'Software Sleep pid=(\d+)', rest)
        if sp:  # loginwindow (the Apple menu's Sleep) starts early at boot, so its pid is small; a command's is not
            return t, ('own_sleep' if int(sp.group(1)) < 200 else 'cmd_sleep'), f'pid={sp.group(1)}'
        if 'Power Button' in rest or 'Clamshell' in rest:
            return t, 'own_sleep', 'button'
        if 'Idle Sleep' in rest:
            return t, 'idle_sleep', ''
        return t, 'sleep', rest[:60]
    if typ == 'Wake':
        if rest.startswith('Requests'):
            # "Wake Requests [...]": the wakes scheduled when the Mac went to sleep (10.10 logs one after each sleep),
            # not a wake
            return None
        due = re.search(r'due to (.*?)(?: Using| \d+ secs|$)', rest)
        return t, 'full_wake', (due.group(1).strip() if due else rest[:60])
    if typ == 'DarkWake':
        return t, 'dark_wake', ''
    return None


SLEEPS = ('own_sleep', 'cmd_sleep', 'idle_sleep', 'sleep')


def still_asleep(events, caps):
    """(ok, why): asleep, and nothing fully woke it or lit its display since it last went to sleep."""
    if 'Graphics' in (caps or ''):
        return False, f'the Mac is awake (capabilities "{caps}")'
    if not caps:
        return False, 'the Mac did not say whether it is asleep'
    last = [e for e in events if e[1] in SLEEPS]
    if not last:
        return False, 'no sleep in its record: cannot tell whether it has stayed asleep'
    t0 = last[-1][0]
    since = [e for e in events if e[0] > t0 and e[1] in ('full_wake', 'display_on')]
    if since:
        return False, f'something woke it or lit its display since it last went to sleep: {since[-1][1]} ' \
                      f'{since[-1][2]} at {dt.datetime.fromtimestamp(since[-1][0], dt.timezone.utc):%H:%M}Z'
    return True, f'asleep since {dt.datetime.fromtimestamp(t0, dt.timezone.utc):%Y-%m-%d %H:%M}Z ({last[-1][1]}), ' \
                 'nothing woke it fully or lit its display since'


def idle_awake(events, kvs, now, idle_min):
    """(ok, why): awake with nobody at it. The display is off, nothing lit it and no key or mouse was touched for
    idle_min seconds. (Awake, the idle counter can be trusted: our own connections reset it only in a dark wake.)"""
    caps, idle = kvs.get('caps', ''), kvs.get('idle_s', '')
    if kvs.get('display') != '0':
        return False, f'the Mac is awake with its display on (capabilities "{caps}")'
    if not idle.isdigit() or int(idle) < idle_min:
        return False, f'the Mac is awake and was used {idle or "?"} s ago (an idle Mac is one unused for {idle_min} s)'
    lit = [e[0] for e in events if e[1] == 'display_on' and now - idle_min < e[0] <= now]
    if lit:
        return False, f'the Mac is awake and its display was lit at {dt.datetime.fromtimestamp(lit[-1], dt.timezone.utc):%H:%M}Z'
    return True, f'awake, display off, no input for {int(idle) // 60} minutes'


class Activity:
    """The record of the Mac's sleep and wake events, kept here (state/mac-activity.tsv) across nights, plus our own
    runs (kinds ours_start, ours_end) so our sound checks never count as display activity."""

    def __init__(self, home):
        self.path = os.path.join(home, 'state', 'mac-activity.tsv')

    def load(self):
        out = []
        if os.path.exists(self.path):
            for l in open(self.path):
                p = l.rstrip('\n').split('\t')
                if len(p) >= 3 and not (p[1] == 'full_wake' and p[2].startswith('Requests')):
                    out.append((float(p[0]), p[1], p[2]))   # (records kept before classify knew "Wake Requests")
        return sorted(set(out))

    def merge(self, new):
        have = set(self.load())
        add = sorted(set(new) - have)
        if add:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, 'a') as f:
                for t, k, d in add:
                    f.write(f'{t:.0f}\t{k}\t{d}\n')
        return len(add)

    def since_text(self, tz, days=40, now=None):
        ev = self.load()
        start = (ev[-1][0] - 6 * 3600) if ev else ((now or time.time()) - days * 86400)
        return dt.datetime.fromtimestamp(start, tz).strftime('%Y-%m-%d %H:%M:%S')


def display_spans(events):
    """Spans of display activity: display on to display off or sleep, leaving out the display lit by a scheduled
    wake (an RTC alarm) and by our own runs."""
    ours, spans, start, sched = [], [], None, False
    o0 = None
    for t, k, d in events:
        if k == 'ours_start':
            o0 = t
        elif k == 'ours_end' and o0 is not None:
            ours.append((o0, t)); o0 = None
    # a scheduled wake can be logged a few seconds before or after the display it lights
    rtc = [t for t, k, d in events if k == 'full_wake' and ('RTC' in d or 'Alarm' in d)]
    for t, k, d in events:
        if k == 'display_on' and start is None:
            start = t
            sched = any(abs(t - r) < 120 for r in rtc)
        elif k in ('display_off',) + SLEEPS and start is not None:
            if not sched and not any(a - 60 <= start <= b + 60 for a, b in ours):
                spans.append((start, t))
            start = None
        if k == 'own_sleep':  # a sleep from the Apple menu or power button: display activity that minute
            spans.append((t - 60, t))
    return spans


def choose_slot(settings, events, night_start_local, days=28):
    """The hour inside the window with the fewest nights of display activity around it; ties go to the
    preferred hour. Returns (start_min, end_min, why). night_start_local: the local midnight that begins the night."""
    pref = settings.prefer
    if not settings.learn:
        return pref[0], pref[1], 'learning is off (OMB_MAC_LEARN=0): the preferred hours'
    spans = display_spans(events)
    nights = []
    for i in range(1, days + 1):
        d0 = night_start_local - dt.timedelta(days=i)
        lo, hi = d0.timestamp() - 6 * 3600, d0.timestamp() + 30 * 3600
        if any(lo <= t <= hi for t, _, _ in events):
            nights.append(d0)
    if len(nights) < 3:
        return pref[0], pref[1], f'the preferred hours (only {len(nights)} nights in the Mac\'s record so far)'
    best = None
    w0, w1 = settings.window
    for s in range(w0, w1 - 60 + 1, 30):
        busy = 0
        for d0 in nights:
            a = d0.timestamp() + (s - 60) * 60
            b = d0.timestamp() + (s + 60 + 30) * 60
            if any(x < b and y > a for x, y in spans):
                busy += 1
        key = (busy, abs(s - pref[0]))
        if best is None or key < best[0]:
            best = (key, s)
    (busy, _), s = best
    return s, s + 60, f'{busy} of the last {len(nights)} nights had display activity between an hour before and ' \
                       f'half an hour after this hour (the fewest in the window)'


# ---- the audio decision ---------------------------------------------------------------------------------------------
AUDIO_WORDS = re.compile(r'(?i)cubeb|audioipc|coreaudio|AudioStream|audio_thread_priority')


def audio_paths(repo):
    p = os.path.join(repo, 'release', 'audio-paths.txt')
    return [l.strip() for l in open(p) if l.strip() and not l.startswith('#')]


def path_matches(path, pats):
    for p in pats:
        if p.endswith('/') and path.startswith(p):
            return True
        if fnmatch.fnmatchcase(path, p):
            return True
    return False


PREF_FILES = ('modules/libpref/init/StaticPrefList.yaml', 'modules/libpref/init/all.js')


def patch_is_audio(text, pats):
    """A diff touches the sound path: a file on it, an added or removed line naming it, or a changed hunk in a
    preference file whose lines (context too: a pref's name sits above the value that changes) name it."""
    files = re.findall(r'^diff --git a/(\S+) b/(\S+)', text, re.M)
    if any(path_matches(a, pats) or path_matches(b, pats) for a, b in files):
        return True
    cur, hunk = None, []
    for l in text.splitlines() + ['diff --git a/ b/']:
        if l.startswith(('diff --git ', '@@')):
            if cur in PREF_FILES and any(h[:1] in '+-' for h in hunk) and any(AUDIO_WORDS.search(h) for h in hunk):
                return True
            hunk = []
            m = re.match(r'diff --git a/(\S+) b/', l)
            if m:
                cur = m.group(1)
            continue
        if l.startswith(('+++', '---')):
            continue
        hunk.append(l)
        if l[:1] in '+-' and AUDIO_WORDS.search(l):
            return True
    return False


def git(args, **kw):
    return subprocess.run(['git'] + args, capture_output=True, text=True, **kw)


def outside_history(repo, commit):
    """True when a draft's commit is not in the history of the repository's HEAD: it was built before the history was
    rewritten, or from another line of commits. Such a draft is never tested, signed or published."""
    if not re.fullmatch(r'[0-9a-f]{40}', commit or '') or git(['-C', repo, 'rev-parse', '--verify', '-q', 'HEAD']).returncode:
        return False
    return git(['-C', repo, 'merge-base', '--is-ancestor', commit, 'HEAD']).returncode != 0


def audio_decision(repo, fx_git, old, new, pats):
    """(needed, reasons). old, new: dicts with commit and mozilla_tag. Any doubt counts as a change."""
    if not old:
        return True, ['no build has had the sound check on this Mac yet']
    reasons = []
    if old.get('mozilla_tag') != new.get('mozilla_tag'):
        if not fx_git or not os.path.isdir(fx_git):
            return True, ['Mozilla versions differ and OMB_FX_GIT is not set, so the change cannot be read']
        for tag in (old['mozilla_tag'], new['mozilla_tag']):
            if git(['--git-dir', fx_git, 'rev-parse', '-q', '--verify', f'refs/tags/{tag}']).returncode:
                up = dict(l.strip().split('=', 1) for l in open(os.path.join(repo, 'patches', 'UPSTREAM'))
                          if '=' in l and not l.startswith('#'))
                f = git(['--git-dir', fx_git, 'fetch', '-q', '--filter=blob:none', '--depth=1', up.get('MOZILLA_REPO', ''),
                         f'+refs/tags/{tag}:refs/tags/{tag}'], timeout=1800)
                if f.returncode:
                    return True, [f'could not fetch Mozilla tag {tag}: {f.stderr.strip()[-200:]}']
        d = git(['--git-dir', fx_git, 'diff', '--name-only', old['mozilla_tag'], new['mozilla_tag'], '--'] + pats)
        if d.returncode:
            return True, [f'could not compare Mozilla {old["mozilla_tag"]} and {new["mozilla_tag"]}: {d.stderr.strip()[-200:]}']
        files = d.stdout.split()
        if files:
            reasons.append(f'Mozilla changed {len(files)} file(s) on the sound path between {old["mozilla_tag"]} and '
                           f'{new["mozilla_tag"]}: {", ".join(files[:8])}' + (' ...' if len(files) > 8 else ''))
        pr = git(['--git-dir', fx_git, 'diff', '-U6', old['mozilla_tag'], new['mozilla_tag'], '--'] + list(PREF_FILES),
                 timeout=1800)
        if pr.returncode:
            return True, [f'could not read Mozilla\'s preference changes: {pr.stderr.strip()[-200:]}']
        if patch_is_audio(pr.stdout, []):
            reasons.append('Mozilla changed a sound preference (a media.cubeb or AudioIPC block) in the default preferences')
    if old.get('commit') != new.get('commit'):
        d = git(['-C', repo, 'diff', '--no-renames', '--name-status', old['commit'], new['commit'], '--', 'patches/',
                 'build/mozconfig'])
        if d.returncode:
            return True, [f'could not compare our commits {old["commit"][:12]} and {new["commit"][:12]}: {d.stderr.strip()[-200:]}']
        for line in d.stdout.splitlines():
            st, path = line.split('\t', 1)
            if path == 'build/mozconfig':
                diff = git(['-C', repo, 'diff', old['commit'], new['commit'], '--', path]).stdout
                if patch_is_audio(diff, []):
                    reasons.append('build/mozconfig changed a sound-related line')
                continue
            if not path.endswith('.patch') or path.startswith('patches/excluded/'):
                continue  # excluded/ is not applied; taking a patch out of the series shows as its deletion
            texts = []
            for c in (old['commit'], new['commit']):
                s = git(['-C', repo, 'show', f'{c}:{path}'])
                if s.returncode == 0:
                    texts.append(s.stdout)
            if any(patch_is_audio(t, pats) for t in texts):
                what = {'A': 'added', 'D': 'removed', 'M': 'changed'}.get(st[:1], st)
                reasons.append(f'our patch {path[len("patches/"):]} ({what}) touches the sound path')
    return bool(reasons), reasons


# ---- one draft -----------------------------------------------------------------------------------------------------
def read_buildinfo(draft):
    info = {}
    p = os.path.join(draft, 'BUILDINFO.txt')
    for l in open(p):
        if l.startswith('repository commit:'):
            info['commit'] = l.split(':', 1)[1].strip().split()[0]
        elif l.startswith('source:'):
            m = re.match(r'source: (\S+) sha256 ([0-9a-f]{64})', l.strip())
            if m:
                info['source_url'], info['source_sha256'] = m.groups()
        elif l.startswith('app:'):
            m = re.search(r'Firefox (\S+esr)', l)
            if m:
                info['version'] = m.group(1)
    return info


def moz_tag(v):
    return 'FIREFOX_' + v[:-3].replace('.', '_') + 'esr_RELEASE'


def brand(repo):
    out = {}
    p = os.path.join(repo, 'brand', 'brand.conf')
    if os.path.exists(p):
        for l in open(p):
            m = re.match(r'\s*([A-Z_]+)="?([^"\n]*)"?\s*$', l)
            if m:
                out[m.group(1)] = m.group(2)
    return out


class Draft:
    def __init__(self, ctx, version):
        self.ctx, self.v = ctx, version
        self.dir = os.path.join(ctx.home, 'tail', version)
        self.path = os.path.join(self.dir, 'tail.json')
        self.rec = json.load(open(self.path)) if os.path.exists(self.path) else {'version': version, 'phases': {}}

    def save(self):
        save_json(self.path, self.rec)

    @property
    def draft(self):
        return self.rec['draft']

    def p(self, *parts):
        return os.path.join(self.dir, *parts)

    def main_zip(self):
        zips = sorted(z for z in os.listdir(self.draft) if z.endswith('.zip'))
        main = [z for z in zips if '-macos10.' not in z]
        if len(main) != 1:
            raise TailFail('tool', f'the draft {self.draft} does not hold exactly one package for the oldest tested '
                           f'macOS (zips: {zips})')
        return main[0]

    def status(self, text):
        write_text(os.path.join(self.draft, 'STATUS'), text + '\n')

    def fail(self, phase, f):
        lines = [f'# {self.v}: the release tail FAILED in phase "{phase}" (exit {EXIT[f.cls]}, {f.cls})', '',
                 f'Written {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M UTC} by release/release.py tail. '
                 f'Draft: {self.draft}. Records: {self.dir}.', '', '## What failed', '', f.what, '']
        if f.detail:
            lines += [FENCE, f.detail.strip()[-6000:], FENCE, '']
        lines += ['## Evidence', ''] + [f'- {e}' for e in (f.evidence or [self.dir])] + ['']
        lines += ['## Usual fix', '', USUAL_FIX[f.cls].replace('VERSION', self.v), '',
                  '## Where it stands', '', 'Phases finished: ' + (', '.join(p for p in PHASES
                  if self.rec['phases'].get(p, {}).get('ok')) or 'none') + '. Nothing was published.', '']
        os.makedirs(self.dir, exist_ok=True)
        open(self.p('FAILED.md'), 'w').write('\n'.join(lines))
        self.rec['phases'].setdefault(phase, {}).update(ok=False, failed=f.cls, what=f.what, at=time.time())
        self.rec['result'] = f'failed:{f.cls}:{phase}'
        self.save()
        self.status(f'FAILED in {phase}: {f.what[:300]} (see {self.p("FAILED.md")})')
        log(f'{self.v}: FAILED in {phase}: {f.what}')
        self.ctx.notify('failed', self.p('FAILED.md'))
        return EXIT[f.cls]


class Ctx:
    def __init__(self, cfg):
        self.cfg, self.home, self.repo = cfg, cfg.home, cfg.repo
        self.s = Settings(cfg.home)
        self.act = Activity(cfg.home)
        self.sent = []      # (event, path, version) sent in this run: its end sums them up (event tail-done)
        self.cur = None     # the version being worked on
        self.crash = None   # an unexpected error that ended the run

    def notify(self, event, path):
        self.sent.append((event, path, self.cur))
        self._send(event, path)

    def _send(self, event, path):
        if not self.cfg.notify:
            return
        q = lambda s: "'" + s.replace("'", "'\\''") + "'"
        try:
            r = subprocess.run(f'{self.cfg.notify} {q(event)} {q(path)}', shell=True, timeout=120)
            if r.returncode:
                log(f'notify command exited {r.returncode}')
        except Exception as e:
            log(f'notify command failed: {e}')

    def mac(self, script, timeout=300):
        """A read-only script on the test Mac (held awake in the dark while it runs). Doubt when it does not answer."""
        hold = "command -v caffeinate >/dev/null 2>&1 && { caffeinate -s -w $$ </dev/null >/dev/null 2>&1 & }\n"
        try:
            r = subprocess.run(['ssh', '-o', 'ConnectTimeout=15', '-o', 'ConnectionAttempts=4', '-o', 'BatchMode=yes',
                                '-o', 'ServerAliveInterval=15', self.s.mac_host, '/bin/bash', '-s'],
                               input=hold + script, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Doubt(f'the Mac did not answer within {timeout} s')
        if r.returncode:
            raise Doubt(f'the Mac did not answer (ssh exit {r.returncode}: {r.stderr.strip()[-200:]})')
        return r.stdout


PROBE = r'''
echo "caps=$(pmset -g systemstate | sed -n 's/Current System Capabilities are: *//p')"
echo "os=$(sw_vers -productVersion)"
idle_ns=$(ioreg -c IOHIDSystem | awk '/HIDIdleTime/ {print $NF; exit}'); echo "idle_s=$((idle_ns / 1000000000))"
echo "display=$(ioreg -n IODisplayWrangler | grep -o '"CurrentPowerState"=[0-9]' | tail -1 | cut -d= -f2)"
pmset -g log | awk -v since="__SINCE__" '($1 " " $2) >= since && ($4 == "Sleep" || $4 == "Wake" || $4 == "DarkWake" || ($4 == "Notification" && /Display is turned/))' | tail -n 50000 | sed 's/^/ev=/'
'''

SWEEP = r'''
# After a runner that ended without its record: stop and remove whatever a test run left in /tmp, by its folder name.
pkill -9 -f -- "/tmp/omb-run-" 2>/dev/null; sleep 2
for d in /tmp/omb-run-*; do [ -e "$d" ] || continue
  find "$d" -name '*.app' -type d 2>/dev/null | while IFS= read -r a; do __LSREGISTER__ -u "$a" 2>/dev/null; done
  chmod -R -N "$d" 2>/dev/null; rm -rf "$d"; done
ls -d /tmp/omb-run-* 2>/dev/null | sed 's/^/left=/'
echo done=1
'''
LSREGISTER = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework'
              '/Support/lsregister')


# ---- phase: mactest -------------------------------------------------------------------------------------------------
def night_of(s, now_local):
    """The window that is open now or comes next: (night key, window start, window end, local midnight)."""
    mid = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if now_local >= mid + dt.timedelta(minutes=s.window[1]):
        mid = (mid + dt.timedelta(days=1, hours=2)).replace(hour=0)   # DST-safe next midnight
    return mid.strftime('%Y-%m-%d'), mid + dt.timedelta(minutes=s.window[0]), mid + dt.timedelta(minutes=s.window[1]), mid


def ph_mactest(ctx, D, force_now=False, retry=False):
    s = ctx.s
    if not s.mac_host:
        raise TailFail('tool', 'OMB_MAC_HOST is not set: there is no test Mac to run on')
    rec = D.rec['phases'].setdefault('mactest', {})
    nights = rec.setdefault('nights', [])
    proof = D.rec.get('kind') == 'update-proof'
    if retry:
        rec.pop('failed', None); rec['ok'] = False
        if proof:
            rec.get('parts', {}).pop('update', None)
        elif D.rec.get('result', '').startswith('failed'):   # or the nightly runs, which do not retry, would skip it
            D.rec['result'] = 'queued for the overnight Mac test'
            D.status('BUILT AND CHECKED; NEXT: the overnight test on a real Mac again (release/release.py tail)')
        D.save()
    zipn = D.main_zip()
    zpath = os.path.join(D.draft, zipn)
    zsha = open(zpath + '.sha256').read().split()[0]
    if sha256_file(zpath) != zsha:
        raise TailFail('mactest', f'{zipn} in the draft does not match its .sha256', [zpath])
    bi = read_buildinfo(D.draft)
    new = {'version': D.v, 'commit': bi.get('commit', ''), 'mozilla_tag': '' if proof else moz_tag(D.v), 'zip_sha256': zsha}
    st = load_t(ctx.cfg)
    mac = st.get('mac', {})
    parts = rec.setdefault('parts', {})
    if proof:
        rec['sound_needed'], rec['sound_reasons'] = False, ['a build for the update test only']
    elif 'sound_needed' not in rec or retry:
        if s.sound == 'never':
            need, why = False, ['OMB_MAC_SOUND=never']
        elif s.sound == 'always':
            need, why = True, ['OMB_MAC_SOUND=always']
        else:
            need, why = audio_decision(ctx.repo, ctx.cfg.fx_git, mac.get('last_sound'), new, audio_paths(ctx.repo))
        rec['sound_needed'], rec['sound_reasons'] = need, why
        rec['sound_against'] = mac.get('last_sound')
        D.save()
        log(f'{D.v}: sound check {"needed" if need else "not needed"}: {"; ".join(why) or "no sound-path change"}')
    todo = [] if proof else ['headless'] + (['sound'] if rec['sound_needed'] else [])
    plan = None
    if s.update_test != 'never' and parts.get('update', {}).get('outcome') not in ('passed', 'failed'):
        plan = update_plan(ctx, D)
        if plan:
            todo.append('update')
        D.save()
    todo = [p for p in todo if not parts.get(p, {}).get('ok')]
    if not todo:
        return True
    prep = None
    if 'update' in todo:
        # The slow part (making the test updates, about an hour of one core on a busy machine) happens whenever the
        # tail first sees the draft, hours before the slot, and is kept for later nights; it never touches the Mac.
        try:
            prep = prepare_update(ctx, D, plan)
        except (updates.UpdateError, TailFail, OSError, subprocess.SubprocessError) as e:
            res = {'part': 'update', 'outcome': 'failed', 'ok': False, 'at': time.time(), 'prepare': True,
                   'why': f'the test update could not be made: {getattr(e, "what", None) or e}',
                   'detail': str(getattr(e, 'detail', ''))[-2000:], 'from_version': plan['from']['version']}
            parts['update'] = res
            D.save()
            log(f'{D.v}: {res["why"]}')
            ctx.notify('update-failed', D.path)
            todo.remove('update')
            if not todo:   # nothing else was left to run: the Mac test is complete without the update part
                return mactest_done(ctx, D, new)

    now_l = s.local()
    key, w0, w1, mid = night_of(s, now_l)
    if any(n['night'] == key and n['outcome'] in ('passed', 'doubt', 'interrupted', 'failed') for n in nights) and not force_now:
        log(f'{D.v}: the Mac test already had its try for the night of {key}')
        return False
    events = ctx.act.load()
    a, b, why = choose_slot(s, events, mid)
    slot0, slot1 = mid + dt.timedelta(minutes=a), mid + dt.timedelta(minutes=b)
    latest = w1 - dt.timedelta(minutes=RUN_BUDGET_MIN)
    rec['slot'] = {'night': key, 'start': slot0.isoformat(), 'end': slot1.isoformat(), 'why': why}
    D.save()
    night = {'night': key, 'slot': slot0.strftime('%H:%M'), 'outcome': None, 'at': None}

    def hold_check():
        if os.path.exists(s.hold):
            raise Doubt(f'a hold is set ({s.hold}): {open(s.hold).read().strip()[:200]}')

    try:
        hold_check()
        if not force_now:
            if now_l < slot0:
                if (slot0 - now_l).total_seconds() > 8 * 3600:
                    log(f'{D.v}: tonight\'s slot {slot0:%Y-%m-%d %H:%M} is more than 8 hours away; the nightly timer starts it')
                    return False
            elif s.local() > latest:
                log(f'{D.v}: past the latest start ({latest:%H:%M}) of tonight\'s window; the next night tries')
                return False
        if not force_now:
            if s.local() < slot0:
                log(f'{D.v}: waiting for the slot {slot0:%H:%M} {s.tzname} ({why})')
                s.sleep_until(slot0.timestamp(), hold_check)
            elif s.local() > latest:
                log(f'{D.v}: past the latest start ({latest:%H:%M}) of tonight\'s window; the next night tries')
                return False
        night['at'] = s.now()
        # 0. a newer build may have finished since the draft was queued: the hook queues it, and that one is tested
        hook = os.environ.get('OMB_TAIL_BEFORE', '')
        if hook and not proof:
            try:
                h = subprocess.run(hook, shell=True, capture_output=True, text=True, timeout=1800)
                log(f'OMB_TAIL_BEFORE exited {h.returncode}: {(h.stdout + h.stderr).strip()[-600:]}')
            except subprocess.TimeoutExpired:
                log('OMB_TAIL_BEFORE took more than 30 minutes; going on with the queued draft')
            q = load_t(ctx.cfg).get('tail', {})
            newest = max(q, key=vkey) if q else D.v
            if newest != D.v or q.get(D.v, {}).get('draft') != D.draft:
                log(f'{D.v}: a newer build was queued ({newest}: {q.get(newest, {}).get("draft")}); testing that one')
                return 'repick'
        # 1. idle? And the Mac's power log, from which the slot is chosen. A doubt is looked at again later in the window
        while True:
            hold_check()
            try:
                out = ctx.mac(PROBE.replace('__SINCE__', ctx.act.since_text(s.tz(), now=s.now())), timeout=600)
                kvs = dict(l.split('=', 1) for l in out.splitlines() if '=' in l and not l.startswith('ev='))
                evs = [c for c in (classify(l[3:]) for l in out.splitlines() if l.startswith('ev=')) if c]
                night['events_added'] = night.get('events_added', 0) + ctx.act.merge(evs)
                night['caps'], night['os'] = kvs.get('caps', ''), kvs.get('os', '')
                awake = 'Graphics' in night['caps']
                if awake:
                    ok, pwhy = idle_awake(ctx.act.load(), kvs, s.now(), s.idle_min)
                else:
                    ok, pwhy = still_asleep(ctx.act.load(), night['caps'])
            except Doubt as e:
                ok, pwhy = False, str(e)
            night['idle'] = pwhy
            if ok:
                night['at'] = s.now()
                break
            again = s.local() + dt.timedelta(minutes=s.recheck_min)
            if force_now or again > latest:
                raise Doubt(pwhy)
            log(f'{D.v}: not now: {pwhy}; looking again at {again:%H:%M}')
            s.sleep_until(again.timestamp(), hold_check)
        # 2. each part through the runner
        for part in todo:
            hold_check()
            if part == 'update':
                res = run_update_part(ctx, D, plan, prep, key, awake=awake)
            else:
                res = run_part(ctx, D, part, zpath, zsha, key, awake=awake)
            parts[part] = res
            D.save()
            if res['outcome'] == 'doubt':
                raise Doubt(f'{part}: {res["why"]}')
            if res['outcome'] == 'interrupted':
                night['outcome'], night['why'] = 'interrupted', res['why']
                break
            if res['outcome'] == 'failed':
                if part == 'update' and not res.get('trace'):
                    # the release is still good for new installs: it goes out offering nothing to installed copies
                    log(f'{D.v}: the update test failed: {res["why"]}')
                    ctx.notify('update-failed', res.get('records') or D.path)
                    continue
                night['outcome'], night['why'] = 'failed', res['why']
                nights.append(night); D.save()
                raise TailFail('mactest', f'{part} on the Mac: {res["why"]}', res.get('evidence', []))
            if part == 'update':
                update_passed(ctx, D, plan, res)
        else:
            night['outcome'] = 'passed'
    except Doubt as e:
        night['outcome'], night['why'] = 'doubt', str(e)
    nights.append(night)
    D.save()
    if night['outcome'] != 'passed':
        streak = 0
        for n in reversed(nights):
            if n['outcome'] in ('doubt', 'interrupted'):
                streak += 1
            else:
                break
        log(f'{D.v}: no Mac result for the night of {key}: {night.get("why")}')
        ctx.notify('mactest-skipped', D.path)
        if streak >= s.stall_nights:
            ctx.notify('mactest-stalled', D.path)
        return False
    return mactest_done(ctx, D, new)


def mactest_done(ctx, D, new):
    rec = D.rec['phases']['mactest']
    parts = rec.get('parts', {})
    rec['ok'] = True
    rec['passed_at'] = time.time()
    if D.rec.get('kind') == 'update-proof':   # a build for the update test only: never signed or published
        u = parts.get('update', {})
        D.rec['result'] = 'update test passed: updates are on' if u.get('ok') else f'update test failed: {u.get("why")}'
        D.save()
        return True
    # passed: record the build as the last one tested there (and with sound, when the sound check ran)
    D.save()
    st = load_t(ctx.cfg)
    m = st.setdefault('mac', {})
    m['last_tested'] = dict(new, at=time.time(), parts=list(parts))
    if parts.get('sound', {}).get('ok'):
        m['last_sound'] = dict(new, at=time.time())
    save_t(ctx.cfg, st)
    ctx.notify('mactest-passed', D.path)
    return True


def run_part(ctx, D, part, zpath, zsha, key, spec=None, awake=False):
    s = ctx.s
    out = D.p('mac', f'{key}-{part}')
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    cmd = [sys.executable, s.runner, '--host', s.mac_host, '--put', zpath, '--sha256', zsha, '--label', s.label,
           '--out', out, '--go', '--fake-home', '--idle-min', str(s.idle_min) if awake else '99999999', '--wait-others', '0'] + s.runner_args
    if part == 'headless':
        cmd += ['--sandbox-logging', '--smoke-args', '--env MOZ_LOG=timestamp,cubeb:4']
    elif part == 'sound':
        cmd += ['--full-wake', '240', '--smoke-args', f'--sound --only {SOUND_ONLY} --env MOZ_LOG=AudioStream:4,cubeb:4']
    elif part == 'update':
        cmd += ['--update-test', spec]
    if part == 'sound':
        ctx.act.merge([(s.now(), 'ours_start', D.v)])
    log(f'{D.v}: {part} test on the Mac: {" ".join(shlex.quote(c) for c in cmd)}')
    t0 = time.time()
    with open(os.path.join(out, 'run.log'), 'w') as lf:
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, cwd=out)
        try:
            rc = p.wait(timeout=150 * 60)
        except subprocess.TimeoutExpired:
            p.send_signal(signal.SIGINT)   # the runner's exit handler puts a fully woken Mac back to sleep
            try:
                rc = p.wait(timeout=180)
            except subprocess.TimeoutExpired:
                p.kill(); rc = p.wait()
            rc = 'timeout'
    if part == 'sound':
        ctx.act.merge([(s.now(), 'ours_end', D.v)])
    res = {'part': part, 'rc': rc, 'secs': round(time.time() - t0), 'records': out, 'at': time.time()}
    rj = os.path.join(out, 'mac-run.json')
    if not os.path.exists(rj):
        sweep = ''
        try:
            sweep = ctx.mac(SWEEP.replace('__LSREGISTER__', LSREGISTER), timeout=600)
        except Doubt as e:
            sweep = f'(sweep could not run: {e})'
        open(os.path.join(out, 'sweep.txt'), 'w').write(sweep)
        res.update(outcome='failed', trace=True, why=f'the runner ended ({rc}) without its record, so what it left on the '
                   'Mac is not proven; a sweep of its run folders ran (sweep.txt)', evidence=[out])
        return res
    m = json.load(open(rj))
    steps = {x['name']: x for x in m.get('steps', [])}
    smoke = {}
    if os.path.exists(os.path.join(out, 'smoke.json')):
        sj = json.load(open(os.path.join(out, 'smoke.json')))
        smoke = {'verdict': sj.get('verdict'), 'counts': sj.get('counts', {}),
                 'failed': [r.get('id') for r in sj.get('results', []) if r.get('status') in ('fail', 'error')]}
    res['smoke'] = smoke
    if part == 'update' and os.path.exists(os.path.join(out, 'update.json')):
        uj = json.load(open(os.path.join(out, 'update.json')))
        res['update'] = {'verdict': uj.get('verdict'), 'failed': [c.get('id') for c in uj.get('checks', [])
                                                                  if c.get('status') != 'pass'],
                         'from_build_id': uj.get('from_build_id'), 'to_build_id': uj.get('to_build_id')}
    res['clean'] = m.get('clean')
    if 'verify-clean' in steps:
        vc = steps['verify-clean']
        res['left'] = vc.get('still_new', []) + vc.get('changed', [])
    if rc == 3 or (rc != 0 and 'stop' in steps and 'smoke' not in steps):
        res.update(outcome='doubt', why=steps.get('stop', {}).get('why', f'the runner stopped before the suite (exit {rc})'))
        if m.get('clean') is False:
            res.update(outcome='failed', trace=True, why=res['why'] + '; and it left something on the Mac', evidence=[out])
        return res
    if rc == 4:
        res.update(outcome='doubt', why='copying or unpacking the build on the Mac failed: ' +
                   steps.get('stop', {}).get('why', '(see run.log)')[:300])
        return res
    if m.get('clean') is not True:
        res.update(outcome='failed', trace=True, why=f'the runner left something on the Mac: {res.get("left")}', evidence=[rj])
        return res
    if steps.get('smoke', {}).get('stopped_because_the_mac_woke'):
        res.update(outcome='interrupted', why='the Mac woke fully or was used during the test; the run stopped and cleaned up')
        return res
    if rc == 0 and m.get('smoke_rc') == 0:
        if part == 'sound' and 'full-wake' not in steps:
            res.update(outcome='doubt', why='the sound check did not wake the Mac fully (no full-wake step)')
            return res
        if part == 'update' and res.get('update', {}).get('verdict') != 'pass':
            res.update(outcome='failed', why='the runner passed but update.json does not say pass', evidence=[out])
            return res
        res.update(outcome='passed', ok=True, why='')
        return res
    if part == 'update':
        res.update(outcome='failed', why=f'the update test failed (exit {m.get("smoke_rc")}; failed checks: '
                   f'{res.get("update", {}).get("failed") or "no update.json"})',
                   evidence=[os.path.join(out, 'update.json'), rj, os.path.join(out, 'run.log')])
        return res
    res.update(outcome='failed', why=f'the smoke suite failed (exit {m.get("smoke_rc")}; failed checks: '
               f'{smoke.get("failed") or smoke.get("counts")})', evidence=[os.path.join(out, 'smoke.json'), rj,
                                                                         os.path.join(out, 'run.log')])
    return res


# ---- the update part: an earlier build updated to this one on the Mac ---------------------------------------------
def source_tarball(ctx, D):
    """(path, sha256) of Mozilla's verified source tarball this draft was built from (run folder or download cache)."""
    bi = read_buildinfo(D.draft)
    if not bi.get('source_sha256'):
        raise TailFail('sign', 'BUILDINFO.txt names no source tarball and sha256', [os.path.join(D.draft, 'BUILDINFO.txt')])
    base = os.path.basename(bi['source_url'])
    cands = []
    run_dir = D.rec.get('run_dir')
    if run_dir:
        cands.append(os.path.join(run_dir, 'source', base))
    cands.append(os.path.join(ctx.cfg.dl, bi['source_sha256'][:16] + '-' + base))
    tar = next((c for c in cands if os.path.exists(c)), None)
    if not tar or sha256_file(tar) != bi['source_sha256']:
        raise TailFail('sign', f'Mozilla\'s source tarball {base} with sha256 {bi["source_sha256"][:16]}... is not '
                       'in the run folder or the download cache', cands)
    return tar, bi['source_sha256']


def mar_tools(ctx, D):
    tar, sha = source_tarball(ctx, D)
    return updates.Tools(os.path.join(ctx.home, 'tools', 'mar'), tar, sha, ctx.repo).make()


def our_certs(ctx, D):
    """Our two update certificates as the draft's own commit compiles them in (services-mar-certs.patch)."""
    commit = read_buildinfo(D.draft).get('commit', '')
    r = git(['-C', ctx.repo, 'show', f'{commit}:patches/hardening/services-mar-certs.patch'])
    if r.returncode:
        p = os.path.join(ctx.repo, 'patches', 'hardening', 'services-mar-certs.patch')
        if not os.path.exists(p):
            raise TailFail('sign', 'no services-mar-certs.patch to read our update certificates from', [p])
        text = open(p).read()
    else:
        text = r.stdout
    return updates.certs_from_patch(text, D.p('certs'))


def display_version(D):
    return D.rec.get('display_version') or D.v


def update_from(ctx, D, to):
    """The earlier build the update part installs first: the newest published release, else the newest draft that
    passed its Mac test, older than this draft (or the same version with an older build id). Its package for the
    oldest tested macOS (main_zip), checked against its .sha256. None when there is none."""
    st = load_t(ctx.cfg)
    cands = []
    for v, p in st.get('published', {}).items():
        cands.append((v, 'published', p))
    for v in st.get('tail', {}):
        X = Draft(ctx, v)
        if X.rec.get('phases', {}).get('mactest', {}).get('ok') and not X.rec.get('result', '').startswith('superseded'):
            cands.append((v, 'tested', {}))
    best = None
    for v, how, p in cands:
        X = Draft(ctx, v)
        dr = p.get('draft') or X.rec.get('draft')
        if not dr or not os.path.isdir(dr) or os.path.abspath(dr) == os.path.abspath(D.draft):
            continue
        try:
            X.rec['draft'] = dr
            z = X.main_zip()
            zp = next((c for c in (os.path.join(dr, 'release', z), os.path.join(dr, z)) if os.path.exists(c)), None)
            want = open(os.path.join(dr, z + '.sha256')).read().split()[0]
            if not zp or (p.get('zip_sha256') and p['zip_sha256'] != want) or sha256_file(zp) != want:
                continue
            info = updates.app_info(zp)
        except (TailFail, OSError, IndexError, updates.UpdateError, zipfile.BadZipFile):
            continue
        if vkey(v) > vkey(display_version(D)) or (vkey(v) == vkey(display_version(D)) and info['build_id'] >= to['build_id']):
            continue
        k = (vkey(v), how == 'published', info['build_id'])
        if best is None or k > best[0]:
            best = (k, {'version': v, 'how': how, 'zip': zp, 'zip_sha256': want, 'build_id': info['build_id'],
                        'app_version': info['version'], 'channels': info['channels'], 'bundle_id': info['bundle_id']})
    return best[1] if best else None


def update_plan(ctx, D):
    """What the update part tests: the earlier build installed first and this draft's update; None (and why, in the
    record) when there is nothing to test."""
    rec = D.rec['phases']['mactest']
    try:
        pkg = updates.oldest_package(D.draft)
        to = updates.app_info(os.path.join(D.draft, pkg))
    except (updates.UpdateError, OSError, KeyError, zipfile.BadZipFile) as e:
        rec['update_skip'] = f'this draft\'s package cannot be read: {e}'
        return None
    if not to['updater']:
        rec['update_skip'] = 'the updater is not built into this draft'
        return None
    fr = update_from(ctx, D, to)
    if not fr:
        rec['update_skip'] = 'no earlier build to update from yet (none published or tested on the Mac)'
        return None
    rec.pop('update_skip', None)
    channel = ctx.s.mar_channel or (to['channels'][:1] or [''])[0]
    plan = {'from': fr, 'to': {'package': pkg, 'version': to['version'], 'build_id': to['build_id'],
                                'bundle_id': to['bundle_id'], 'display_version': display_version(D)},
            'channel': channel}
    rec['update_plan'] = plan
    return plan


def prepare_update(ctx, D, plan):
    """Before the slot: the tools, this draft's test update (unsigned; signed just before it runs), an update signed
    with a throwaway key (refused), and, when updates may be offered, the release's own update (unsigned)."""
    t = mar_tools(ctx, D)
    certs = our_certs(ctx, D)
    d = D.p('update')
    os.makedirs(d, exist_ok=True)
    to, fr, ch = plan['to'], plan['from'], plan['channel']
    pkgzip = os.path.join(D.draft, to['package'])
    info = updates.app_info(pkgzip)
    if ch not in info['channels'] or ch not in fr['channels']:
        raise TailFail('mactest', f'the update channel {ch!r} is not accepted by both builds (this draft '
                       f'{info["channels"]}, the earlier build {fr["channels"]})')
    if fr['bundle_id'] != info['bundle_id']:
        raise TailFail('mactest', f'the bundle ids differ (earlier build {fr["bundle_id"]}, this draft {info["bundle_id"]})')
    prep = D.rec['phases']['mactest'].get('update_prep') or {}
    ident = f'{sha256_file(pkgzip)} {ch}'
    if prep.get('ident') != ident or not all(os.path.exists(prep.get(k, '')) for k in ('unsigned', 'refused')):
        test_id = info['bundle_id'] + '.omb-test'   # the runner's test copy has this id (tests/runner/mac_runner.py)
        # the release's own update (the slow part, kept for the sign phase), and from it the test update: the same
        # bytes but for Contents/Info.plist, which carries the test copy's bundle id
        rel = release_mar_unsigned(ctx, D, t, info, ch)
        unsigned = updates.rebrand_mar(t, rel, os.path.join(d, 'test.unsigned.mar'), info['version'], ch, test_id,
                                       os.path.join(d, 'work'))
        updates.check_mar(t, unsigned, info, ch)
        db, nick, cert = updates.throwaway_key(t)
        try:
            tiny = updates.tiny_mar(t, os.path.join(d, 'refused.unsigned.mar'), info['version'], ch, os.path.join(d, 'work'))
            refused = updates.sign_throwaway(t, tiny, os.path.join(d, 'refused.mar'), db, nick, cert)
            os.remove(tiny)
        finally:
            shutil.rmtree(db, ignore_errors=True)
        ok, out = updates.verify(t, refused, [certs['primary'], certs['secondary']])
        if ok:
            raise TailFail('mactest', 'the update signed with a throwaway key verifies against our certificates', [refused], out)
        prep = {'ident': ident, 'unsigned': unsigned, 'refused': refused, 'test_bundle_id': test_id,
                'unsigned_sha256': sha256_file(unsigned), 'made_at': time.time()}
        D.rec['phases']['mactest']['update_prep'] = prep
        D.save()
    return dict(prep, tools=t, certs=certs, info=info)


def release_mar_name(ctx, D):
    return f'{brand(ctx.repo).get("BRAND_SHORT", "omb")}-{display_version(D)}.complete.mar'


def release_mar_unsigned(ctx, D, t, info, channel):
    """The release's complete update, unsigned (D.p('mar')), made once per package."""
    pkg = updates.oldest_package(D.draft)
    pkgzip = os.path.join(D.draft, pkg)
    out = D.p('mar', release_mar_name(ctx, D) + '.unsigned')
    rec = D.rec.setdefault('release_mar', {})
    ident = f'{sha256_file(pkgzip)} {channel}'
    if rec.get('ident') == ident and os.path.exists(out) and sha256_file(out) == rec.get('sha256'):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    updates.make_mar(t, pkgzip, out, info['version'], channel, D.p('mar', 'work'))
    updates.check_mar(t, out, info, channel)
    D.rec['release_mar'] = {'ident': ident, 'sha256': sha256_file(out), 'package': pkg, 'path': out}
    D.save()
    return out


def run_update_part(ctx, D, plan, prep, key, awake=False):
    """Sign this draft's test update with the primary key, run the update test through the runner, then remove the
    signed test file (its sha256 stays in the record)."""
    s = ctx.s
    base = {'part': 'update', 'at': time.time(), 'from_version': plan['from']['version'],
            'from_build_id': plan['from']['build_id'], 'to_build_id': plan['to']['build_id']}
    if not s.mar_key_cmd:
        return dict(base, outcome='failed', ok=False, why='OMB_MAR_PRIMARY_KEY_CMD is not set: no key to sign the test update')
    d = D.p('update')
    signed = os.path.join(d, 'test.mar')
    try:
        updates.sign(prep['tools'], prep['unsigned'], signed, s.mar_key_cmd, [prep['certs']['primary']])
        ok, vout = updates.verify(prep['tools'], signed, [prep['certs']['primary']])
        if not ok:
            raise updates.UpdateError('the signed test update does not verify against our primary certificate', [signed], vout)
    except (updates.UpdateError, subprocess.SubprocessError, OSError) as e:
        if os.path.exists(signed):
            os.remove(signed)
        return dict(base, outcome='failed', ok=False, why=f'signing the test update failed: {getattr(e, "what", None) or e}',
                    detail=str(getattr(e, 'detail', ''))[-1500:])
    to = plan['to']
    upd_name = (s.update_url.rstrip('/').rsplit('/', 1)[-1] or 'update-%BUILD_TARGET%-%CHANNEL%.xml')
    spec = {'good_mar': signed, 'bad_mar': prep['refused'], 'app_version': to['version'],
            'display_version': to['display_version'], 'build_id': to['build_id'],
            'from_build_id': plan['from']['build_id'], 'from_version': plan['from']['version'],
            'channel': plan['channel'], 'tag': 'v' + to['display_version'], 'mar_name': release_mar_name(ctx, D),
            'update_file': upd_name, 'bundle_id': prep['test_bundle_id'], 'test_mar_sha256': sha256_file(signed)}
    sp = os.path.join(d, 'spec.json')
    save_json(sp, spec)
    try:
        res = run_part(ctx, D, 'update', plan['from']['zip'], plan['from']['zip_sha256'], key, spec=sp, awake=awake)
    finally:
        if os.path.exists(signed):
            os.remove(signed)
    res.update({k: v for k, v in base.items() if k not in res}, test_mar_sha256=spec['test_mar_sha256'])
    return res


def update_passed(ctx, D, plan, res):
    """The update part passed: updates are on for this release and every later one (OMB_UPDATES=off pauses them)."""
    st = load_t(ctx.cfg)
    u = st.setdefault('updates', {})
    rec = {'at': time.time(), 'draft': D.draft, 'version': display_version(D), 'kind': D.rec.get('kind', 'release'),
           'from': {k: plan['from'][k] for k in ('version', 'build_id', 'how')}, 'to_build_id': plan['to']['build_id'],
           'records': res.get('records')}
    if not u.get('proven'):
        u['proven'] = rec
        log(f'{D.v}: the signed update installed on the Mac: updates are on from now on')
    u['last_pass'] = rec
    save_t(ctx.cfg, st)
    ctx.notify('update-passed', res.get('records') or D.path)


# ---- phase: sign ----------------------------------------------------------------------------------------------------
def tested_line(D):
    rec = D.rec['phases']['mactest']
    parts = rec.get('parts', {})
    h = parts.get('headless', {})
    c = h.get('smoke', {}).get('counts', {})
    night = [n for n in rec.get('nights', []) if n['outcome'] == 'passed']
    osv = (night[-1].get('os') if night else '') or '10.10'
    line = (f'Tested on a real Mac: OS X {osv}; the headless suite passed '
            f'({c.get("pass", "?")} checks passed, {c.get("xfail", 0)} known gaps, {c.get("skip", 0)} skipped, '
            f'0 failed)')
    if parts.get('sound', {}).get('ok'):
        line += '; sound output played through the sandbox (the silent sound check)'
    else:
        line += '; the sound check was not needed (no sound-path change since the last build that passed it)'
    u = parts.get('update', {})
    if u.get('ok'):
        line += (f'; {u.get("from_version", "the previous release")} updated itself to this release with its built-in '
                 'updater, kept its bookmarks, saved logins and settings, and refused an update signed with another key')
    elif u.get('outcome') == 'failed':
        line += '; the update test did not pass, so this release is not offered to installed copies'
    return line + '.'


def release_files(ctx, D):
    """The files a release carries: both packages and their checksums, the per-file checksums of each app, the update
    file the browser asks for (update-<target>-<channel>.xml, when the updater is built) and the signed complete update
    it offers (once updates are on), BUILDINFO.txt, and (unless OMB_PUBLISH_SOURCE=0) Mozilla's signed source tarball
    and its signature."""
    d = D.draft
    names = sorted(f for f in os.listdir(d) if f.endswith(('.zip', '.zip.sha256', '.app-files.sha256', '.complete.mar'))
                   or (f.startswith('update-') and f.endswith('.xml')))
    names.append('BUILDINFO.txt')
    src = []
    if ctx.s.pub_source:
        tar, _ = source_tarball(ctx, D)
        base = os.path.basename(read_buildinfo(d)['source_url'])
        ascs = [os.path.join(os.path.dirname(tar), base + '.asc')] + \
            [os.path.join(ctx.cfg.dl, f) for f in sorted(os.listdir(ctx.cfg.dl)) if f.endswith('-' + base + '.asc')]
        asc = next((a for a in ascs if os.path.exists(a)), None)
        if not asc:
            raise TailFail('sign', f'Mozilla\'s signature {base}.asc is not in the run folder or the download cache', ascs)
        src = [(tar, base), (asc, base + '.asc')]
    return [(os.path.join(d, n), n) for n in names] + src


def offer_refusal(ctx, D):
    """Why this release does not offer itself to installed copies, or None when it does."""
    st = load_t(ctx.cfg)
    if ctx.s.updates == 'off':
        return 'updates are paused'
    if not st.get('updates', {}).get('proven'):
        return 'not yet'
    u = D.rec['phases'].get('mactest', {}).get('parts', {}).get('update', {})
    if u.get('outcome') == 'failed':
        return 'its update test did not pass'
    return None


def update_files(ctx, D):
    """The update file the release carries (update-<target>-<channel>.xml, written empty by release.py's draft phase),
    and, once updates are on, the signed complete update it offers. Returns what the sign phase records."""
    d = D.draft
    for f in os.listdir(d):   # a previous attempt's update, never carried over
        if f.endswith('.complete.mar'):
            os.remove(os.path.join(d, f))
    xmls = sorted(f for f in os.listdir(d) if f.startswith('update-') and f.endswith('.xml'))
    if not xmls:
        return {'offered': False, 'why': 'the updater is not built into this release (no update file)'}
    xml = os.path.join(d, xmls[0])
    why = offer_refusal(ctx, D)
    if why:
        updates.empty_xml(xml + '.tmp', ctx.repo)
        os.replace(xml + '.tmp', xml)
        log(f'{D.v}: the update file offers nothing: {why}')
        return {'offered': False, 'why': why, 'xml': xmls[0]}
    s = ctx.s
    if not s.mar_key_cmd:
        raise TailFail('tool', 'updates are on but OMB_MAR_PRIMARY_KEY_CMD is not set: no key to sign the update with')
    try:
        base = updates.release_base(s.update_url)
        t = mar_tools(ctx, D)
        certs = our_certs(ctx, D)
        pkg = updates.oldest_package(d)
        info = updates.app_info(os.path.join(d, pkg))
        channel = s.mar_channel or (info['channels'][:1] or [''])[0]
        if channel not in info['channels']:
            raise updates.UpdateError(f'the channel {channel!r} is not one the app accepts ({info["channels"]})')
        unsigned = release_mar_unsigned(ctx, D, t, info, channel)
        name = release_mar_name(ctx, D)
        signed = os.path.join(d, name)
        updates.sign(t, unsigned, signed, s.mar_key_cmd, [certs['primary']])
        ok, vout = updates.verify(t, signed, [certs['primary']])
        if not ok or updates.product_info(t, signed) != (channel, info['version']):
            os.remove(signed)
            raise updates.UpdateError('the signed update does not verify against our primary certificate, or names '
                                      'another channel or version', [unsigned], vout)
        tag = f'v{display_version(D)}'
        updates.update_xml(xml + '.tmp', signed, f'{base}/download/{tag}/{name}', info['version'], display_version(D),
                           info['build_id'], f'{base}/tag/{tag}', repo=ctx.repo)
        os.replace(xml + '.tmp', xml)
    except updates.UpdateError as e:
        raise TailFail('sign', f'making or signing the update failed: {e.what}', e.evidence, e.detail)
    except (subprocess.SubprocessError, OSError) as e:
        raise TailFail('sign', f'making or signing the update failed: {e}')
    rec = {'offered': True, 'mar': name, 'sha256': sha256_file(signed), 'size': os.path.getsize(signed),
           'package': pkg, 'build_id': info['build_id'], 'app_version': info['version'], 'channel': channel,
           'xml': xmls[0], 'url': f'{base}/download/{tag}/{name}', 'verified': vout.splitlines()[-1]}
    log(f'{D.v}: signed update {name} ({rec["size"]:,} bytes, from {pkg}) offered by {xmls[0]}')
    return rec


def update_line(ctx, D, upd):
    """The "Updates:" line of NOTES.md."""
    if upd.get('offered'):
        return (f'Updates: installed copies update themselves to this release ({upd["mar"]}, made from {upd["package"]}, '
                'signed with our update key; docs/UPDATES.md).')
    if upd.get('why') == 'not yet':
        return ('Updates: the built-in updater is switched on once a signed update has installed on a real OS X 10.10 '
                'Mac (docs/UPDATES.md); until then, download each release from this page.')
    if upd.get('xml'):
        return f'Updates: installed copies are not offered this release ({upd["why"]}); download it from this page.'
    return ''


def ph_sign(ctx, D):
    if not D.rec['phases'].get('mactest', {}).get('ok'):
        raise TailFail('sign', 'the Mac test has not passed; nothing is signed before it does')
    if not ctx.s.key_cmd:
        raise TailFail('tool', 'OMB_SIGN_KEY_CMD is not set: no command to read the release-signing key from')
    pubp = os.path.join(ctx.repo, 'keys', 'minisign.pub')
    if not os.path.exists(pubp):
        raise TailFail('sign', f'{pubp} is missing: the public half the signature is checked against')
    # NOTES.md: complete (Mozilla's advisory can come out after the release), then the tested line
    notes = os.path.join(D.draft, 'NOTES.md')
    text = open(notes).read()
    if 'was not found yet' in text:
        rel = os.path.join(HERE, 'release.py')
        r = subprocess.run([sys.executable, rel, 'notes', D.v, '--draft', D.draft], capture_output=True, text=True,
                           timeout=900)
        text = open(notes).read()
        if 'was not found yet' in text:
            log(f'{D.v}: Mozilla\'s advisory is still not out; signing waits for complete notes ({r.stdout.strip()[-200:]})')
            ctx.notify('notes-pending', notes)
            return False
    line = tested_line(D)
    if not re.search(r'^Tested on a real Mac:.*$', text, re.M):
        raise TailFail('sign', 'NOTES.md has no "Tested on a real Mac:" line to fill', [notes])
    text = re.sub(r'^Tested on a real Mac:.*$', lambda m: line, text, count=1, flags=re.M)
    upd = update_files(ctx, D)
    uline = update_line(ctx, D, upd)
    text = re.sub(r'^Updates: .*\n?', '', text, flags=re.M)
    if uline:
        text = re.sub(r'^(Tested on a real Mac:.*)$', lambda m: m.group(1) + '\n\n' + uline, text, count=1, flags=re.M)
    pub_key = [l for l in open(pubp).read().splitlines() if l.strip()][-1]
    if pub_key not in text:   # docs/VERIFY.md: the key is printed in the notes of every release
        text = text.rstrip('\n') + ('\n\nSigned: SHA256SUMS.minisig, with the minisign key ' + pub_key + ' (key id ' +
                                     minisign.key_id_hex(minisign.parse_public(open(pubp).read())[0]) +
                                     '; keys/minisign.pub; docs/VERIFY.md, check 2).\n')
    write_text(notes, text)
    # the release folder
    rd = os.path.join(D.draft, 'release')
    shutil.rmtree(rd, ignore_errors=True)
    os.makedirs(rd)
    files = release_files(ctx, D)
    for src, name in files:
        link_or_copy(src, os.path.join(rd, name))
    for z in [n for _, n in files if n.endswith('.zip')]:
        want = open(os.path.join(rd, z + '.sha256')).read().split()[0]
        if sha256_file(os.path.join(rd, z)) != want:
            raise TailFail('sign', f'{z} does not match its .sha256 at signing time', [rd])
    sums = ''.join(f'{sha256_file(os.path.join(rd, n))}  {n}\n' for _, n in sorted(files, key=lambda x: x[1]))
    open(os.path.join(rd, 'SHA256SUMS'), 'w').write(sums)
    b = brand(ctx.repo)
    commit = read_buildinfo(D.draft).get('commit', '')
    tc = f'{b.get("BRAND_NAME", "omb")} {D.v} SHA256SUMS, {dt.datetime.now(dt.timezone.utc):%Y-%m-%d}, commit {commit[:12]}'
    try:
        key = minisign.secret_from_cmd(ctx.s.key_cmd)
        pub = open(pubp).read()
        if minisign.parse_public(pub) != (key.keynum, key.pk):
            raise TailFail('sign', f'the key OMB_SIGN_KEY_CMD gives (id {minisign.key_id_hex(key.keynum)}) is not the '
                           f'one in keys/minisign.pub; a key change goes through docs/VERIFY.md first', [pubp])
        sig = minisign.sign(key, sums.encode(), tc)
        key = None
    except minisign.KeyError_ as e:
        raise TailFail('sign', f'reading the signing key failed: {e}')
    open(os.path.join(rd, 'SHA256SUMS.minisig'), 'w').write(sig)
    try:
        got = minisign.verify(pub, open(os.path.join(rd, 'SHA256SUMS'), 'rb').read(), sig)
    except minisign.KeyError_ as e:
        raise TailFail('sign', f'the new signature does not verify with keys/minisign.pub: {e}', [rd])
    if shutil.which('minisign'):   # the reference tool too, when present
        r = subprocess.run(['minisign', '-Vm', os.path.join(rd, 'SHA256SUMS'), '-p', pubp], capture_output=True, text=True)
        if r.returncode:
            raise TailFail('sign', 'minisign does not verify the signature', [rd], r.stdout + r.stderr)
    link_or_copy(os.path.join(rd, 'SHA256SUMS'), os.path.join(D.draft, 'SHA256SUMS.tmp'))
    os.replace(os.path.join(D.draft, 'SHA256SUMS.tmp'), os.path.join(D.draft, 'SHA256SUMS'))
    D.rec['phases']['sign'] = {'ok': True, 'at': time.time(), 'trusted_comment': got,
                               'key_id': minisign.key_id_hex(minisign.parse_public(pub)[0]),
                               'files': [n for _, n in files], 'sums_sha256': hashlib.sha256(sums.encode()).hexdigest(),
                               'update': upd}
    D.save()
    D.status('TESTED ON A REAL MAC AND SIGNED')
    log(f'{D.v}: signed: {len(files)} files, key {D.rec["phases"]["sign"]["key_id"]}, "{got}"')
    ctx.notify('signed', D.path)
    return True


# ---- phase: publish -------------------------------------------------------------------------------------------------
class DirTarget:
    """A folder standing in for GitHub: <dir>/git (a bare repository the commit and tag are pushed to) and
    <dir>/releases/<tag>/ (release.json and the files); releases/latest names the newest."""
    kind = 'dir'

    def __init__(self, path):
        self.root = os.path.abspath(path)
        self.git = os.path.join(self.root, 'git')

    def describe(self):
        return f'the local folder {self.root} (standing in for GitHub)'

    def ensure_git(self):
        if not os.path.isdir(self.git):
            subprocess.run(['git', 'init', '-q', '--bare', self.git], check=True)
        return self.git

    def release(self, tag):
        p = os.path.join(self.root, 'releases', tag, 'release.json')
        return json.load(open(p)) if os.path.exists(p) else None

    def create(self, tag, title, notes, files, commit):
        d = os.path.join(self.root, 'releases', tag)
        os.makedirs(d)
        assets = []
        for src, name in files:
            shutil.copy2(src, os.path.join(d, name))
            assets.append({'name': name, 'size': os.path.getsize(src)})
        save_json(os.path.join(d, 'release.json'), {'tag': tag, 'title': title, 'body': open(notes).read(),
                                                    'target': commit, 'assets': assets, 'created': time.time()})
        latest = os.path.join(self.root, 'releases', 'latest')
        if os.path.islink(latest):
            os.remove(latest)
        os.symlink(tag, latest)

    def assets(self, tag):
        return {a['name']: a['size'] for a in self.release(tag)['assets']}

    def fetch(self, tag, name, dest):
        shutil.copy2(os.path.join(self.root, 'releases', 'latest' if tag == 'latest' else tag, name), dest)


class GitHubTarget:
    kind = 'github'

    def __init__(self, repo):
        self.repo = repo

    def describe(self):
        return f'GitHub, https://github.com/{self.repo}/releases'

    def gh(self, args, check=True, timeout=1800):
        r = subprocess.run(['gh'] + args + ['--repo', self.repo], capture_output=True, text=True, timeout=timeout)
        if check and r.returncode:
            raise TailFail('publish', f'gh {" ".join(args[:3])} failed (exit {r.returncode})', [], r.stdout + r.stderr)
        return r

    def release(self, tag):
        r = self.gh(['release', 'view', tag, '--json', 'tagName,assets,isDraft,url,targetCommitish'], check=False)
        return json.loads(r.stdout) if r.returncode == 0 else None

    def create(self, tag, title, notes, files, commit):
        self.gh(['release', 'create', tag, '--verify-tag', '--title', title, '--notes-file', notes] +
                [f'{src}#{name}' if os.path.basename(src) != name else src for src, name in files], timeout=7200)

    def assets(self, tag):
        return {a['name']: a['size'] for a in self.release(tag)['assets']}

    def fetch(self, tag, name, dest):
        d = os.path.dirname(dest)
        self.gh(['release', 'download', tag, '--pattern', name, '--dir', d, '--clobber'])
        if os.path.join(d, name) != dest:
            os.replace(os.path.join(d, name), dest)


def publish_plan(ctx, D, tag, title, files, commit, target):
    lines = [f'# Would publish {title}', '',
             f'Publishing is off (OMB_PUBLISH is not 1), so nothing went out. With it on, this phase would:', '',
             f'1. Push repository commit {commit} to ' + (ctx.s.pub_git or '(OMB_PUBLISH_GIT, not set)') +
             ' as the main branch (fast-forward only), and the tag ' + tag + ' at that commit.',
             f'2. Create the release {tag} on {target.describe() if target else "(no target set: OMB_PUBLISH_REPO or OMB_PUBLISH_DIR)"}, '
             f'titled "{title}", with NOTES.md as its text and these {len(files)} files:', '',
             '| File | Bytes | SHA-256 |', '|:--|--:|:--|']
    for src, name in files:
        lines.append(f'| {name} | {os.path.getsize(src):,} | {sha256_file(src)} |')
    lines += ['', '3. Read the release back: every file\'s size, SHA256SUMS and its signature against keys/minisign.pub.']
    if ctx.s.mirrors:
        lines.append(f'4. Push the commit and tag to the mirrors: {", ".join(ctx.s.mirrors)}.')
    lines += ['', 'To publish this draft once publishing is switched on: release/release.py tail --version '
              f'{D.v} --only publish', '']
    return '\n'.join(lines)


def publish_gate(ctx, D, commit):
    """OMB_PUBLISH_GATE <commit>: a check of everything the push makes public (the commit's tree and its history).
    Nothing is pushed unless it exits 0."""
    gate = ctx.s.publish_gate
    if not gate:
        return
    gl = D.p('publish-gate.log')
    t0 = time.time()
    try:
        r = subprocess.run(f'{gate} {shlex.quote(commit)}', shell=True, capture_output=True, text=True, timeout=3 * 3600)
        rc, out = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        rc, out = 'timeout', f'{e}'
    open(gl, 'w').write(f'$ {gate} {commit}\n{out}\nexit {rc} after {time.time() - t0:.0f} s\n')
    if rc != 0:
        raise TailFail('publish', f'the publish gate (OMB_PUBLISH_GATE) refused commit {commit[:12]} (exit {rc}); nothing '
                       'was pushed or published', [gl], out[-3000:])
    D.rec['phases'].setdefault('publish', {})['gate'] = {'ok': True, 'at': time.time(), 'secs': round(time.time() - t0),
                                                         'log': gl}
    D.save()
    log(f'{D.v}: the publish gate passed commit {commit[:12]} in {time.time() - t0:.0f} s')


def ph_publish(ctx, D):
    sg = D.rec['phases'].get('sign', {})
    if not sg.get('ok'):
        raise TailFail('publish', 'the draft is not signed; nothing is published before it is')
    rd = os.path.join(D.draft, 'release')
    files = [(os.path.join(rd, n), n) for n in sg['files'] + ['SHA256SUMS', 'SHA256SUMS.minisig']]
    sums = open(os.path.join(rd, 'SHA256SUMS')).read()
    for line in sums.splitlines():
        h, n = line.split('  ', 1)
        if sha256_file(os.path.join(rd, n)) != h:
            raise TailFail('publish', f'{n} changed after signing', [rd])
    pub = open(os.path.join(ctx.repo, 'keys', 'minisign.pub')).read()
    try:
        minisign.verify(pub, sums.encode(), open(os.path.join(rd, 'SHA256SUMS.minisig')).read())
    except minisign.KeyError_ as e:
        raise TailFail('publish', f'the signature no longer verifies: {e}', [rd])
    b = brand(ctx.repo)
    tag, title = f'v{D.v}', f'{b.get("BRAND_NAME", "omb")} {D.v}'
    commit = read_buildinfo(D.draft).get('commit', '')
    target = GitHubTarget(ctx.s.pub_repo) if ctx.s.pub_repo else DirTarget(ctx.s.pub_dir) if ctx.s.pub_dir else None
    notes = os.path.join(D.draft, 'NOTES.md')
    candidate = os.path.exists(os.path.join(D.draft, 'CANDIDATE.txt'))
    if not ctx.s.publish or candidate:
        was_held = D.rec['phases'].get('publish', {}).get('held')
        plan = publish_plan(ctx, D, tag, title, files, commit, target)
        if candidate:   # a build made outside release.py run (no release checks, no release notes) is never published
            plan = plan.replace('Publishing is off (OMB_PUBLISH is not 1), so nothing went out.',
                                'This draft is a release candidate built outside release/release.py run (CANDIDATE.txt): '
                                'it is tested and signed, and never published.')
        open(os.path.join(D.draft, 'PUBLISH-PLAN.md'), 'w').write(plan)
        D.rec['phases']['publish'] = {'ok': False, 'held': True, 'at': time.time(),
                                      'plan': os.path.join(D.draft, 'PUBLISH-PLAN.md')}
        D.rec['result'] = 'signed; publishing is off'
        D.save()
        D.status('TESTED ON A REAL MAC AND SIGNED; NOT PUBLISHED: publishing is off (PUBLISH-PLAN.md says what would go out)')
        log(f'{D.v}: publishing is off; PUBLISH-PLAN.md written')
        if not was_held:   # news the first night it is held, not every night after
            ctx.notify('publish-held', os.path.join(D.draft, 'PUBLISH-PLAN.md'))
        return False
    if target is None:
        raise TailFail('tool', 'OMB_PUBLISH=1 but neither OMB_PUBLISH_REPO nor OMB_PUBLISH_DIR names where to publish')
    if not ctx.s.pub_git:
        raise TailFail('tool', 'OMB_PUBLISH=1 but OMB_PUBLISH_GIT names no git remote to push the release commit to')
    if git(['-C', ctx.repo, 'cat-file', '-e', f'{commit}^{{commit}}']).returncode:
        raise TailFail('publish', f'the release commit {commit} is not in this repository (history rewritten after the '
                       'build?); build the release again from the current history')
    if outside_history(ctx.repo, commit):
        raise TailFail('publish', f'the release commit {commit} is not in the history of the repository\'s HEAD (history '
                       'rewritten after the build?); build the release again from the current history')
    remote = target.ensure_git() if target.kind == 'dir' and ctx.s.pub_git == 'scratch' else ctx.s.pub_git
    lp = D.p('publish.log')
    publish_gate(ctx, D, commit)

    def g(args, what):
        r = git(['-C', ctx.repo] + args, timeout=3600)
        open(lp, 'a').write(f'$ git {" ".join(args)}\n{r.stdout}{r.stderr}\n')
        if r.returncode:
            raise TailFail('publish', f'{what} failed (git exit {r.returncode})', [lp], r.stderr[-2000:])
        return r
    existing = target.release(tag)
    if existing is None:
        # the tag is made on the remote only (no local ref is left behind by a failed or test publish)
        have = g(['ls-remote', remote, f'refs/tags/{tag}'], 'reading the remote\'s tags').stdout.split()
        if have and have[0] != commit:
            raise TailFail('publish', f'the tag {tag} already exists on {remote} at another commit ({have[0][:12]})')
        g(['push', remote, f'{commit}:refs/heads/main'], 'pushing the release commit as main (fast-forward only)')
        if not have:
            g(['push', remote, f'{commit}:refs/tags/{tag}'], f'pushing the tag {tag}')
        target.create(tag, title, notes, files, commit)
    # read back
    got = target.assets(tag)
    want = {n: os.path.getsize(p) for p, n in files}
    if got != want:
        raise TailFail('publish', f'the release {tag} does not hold exactly the signed files: missing '
                       f'{sorted(set(want) - set(got))}, extra {sorted(set(got) - set(want))}, size differs '
                       f'{sorted(n for n in set(got) & set(want) if got[n] != want[n])}')
    chk = D.p('readback')
    shutil.rmtree(chk, ignore_errors=True); os.makedirs(chk)
    for n in ('SHA256SUMS', 'SHA256SUMS.minisig'):
        target.fetch(tag, n, os.path.join(chk, n))
    rs = open(os.path.join(chk, 'SHA256SUMS'), 'rb').read()
    if rs != sums.encode():
        raise TailFail('publish', 'SHA256SUMS read back from the release differs from the signed one', [chk])
    try:
        minisign.verify(pub, rs, open(os.path.join(chk, 'SHA256SUMS.minisig')).read())
    except minisign.KeyError_ as e:
        raise TailFail('publish', f'the signature read back from the release does not verify: {e}', [chk])
    for m in ctx.s.mirrors:
        g(['push', m, f'{commit}:refs/heads/main'], f'pushing to the mirror {m}')
        g(['push', m, f'{commit}:refs/tags/{tag}'], f'pushing the tag to the mirror {m}')
    D.rec['phases']['publish'] = {'ok': True, 'at': time.time(), 'tag': tag, 'target': target.describe(),
                                  'commit': commit, 'mirrors': ctx.s.mirrors,
                                  'gate': D.rec['phases'].get('publish', {}).get('gate')}
    D.rec['result'] = 'published'
    D.save()
    D.status(f'PUBLISHED as {tag} on {target.describe()}')
    st = load_t(ctx.cfg)
    main = D.main_zip()
    st.setdefault('published', {})[D.v] = {'tag': tag, 'at': time.time(), 'target': target.describe(), 'commit': commit,
                                           'draft': D.draft, 'zip': os.path.join(rd, main),
                                           'zip_sha256': open(os.path.join(D.draft, main + '.sha256')).read().split()[0],
                                           'update': sg.get('update', {})}
    save_t(ctx.cfg, st)
    log(f'{D.v}: published as {tag} on {target.describe()}; read back and verified')
    ctx.notify('published', D.path)
    return True


# ---- queue and command ----------------------------------------------------------------------------------------------
def draft_ident(draft):
    """What makes a draft one build: its repository commit and the SHA-256 of each package. A new build written into
    the same folder is a new draft, and its tail starts afresh."""
    try:
        commit = read_buildinfo(draft).get('commit', '')
        shas = [open(os.path.join(draft, f)).read().split()[0] for f in sorted(os.listdir(draft))
                if f.endswith('.zip.sha256')]
    except (OSError, IndexError):
        return ''
    return ' '.join([commit] + shas)


def enqueue(cfg, version, draft, run_dir=None, source='run'):
    """Called when a draft is written (release.py run) or added by hand: the tail picks it up on its next run."""
    st = load_t(cfg)
    q = st.setdefault('tail', {})
    q[version] = {'draft': os.path.abspath(draft), 'added': time.time(), 'source': source}
    if run_dir:
        q[version]['run_dir'] = os.path.abspath(run_dir)
    save_t(cfg, st)
    D = Draft(Ctx(cfg), version)
    ident = draft_ident(q[version]['draft'])
    # a new draft for this version starts its tail afresh: another folder, or a new build in the same folder (a test
    # passed by the build it replaces never counts for it)
    if D.rec.get('draft') != q[version]['draft'] or D.rec.get('ident') != ident:
        D.rec = {'version': version, 'phases': {}}
    D.rec.update(draft=q[version]['draft'], run_dir=q[version].get('run_dir'), queued=time.time(), ident=ident)
    D.rec['result'] = 'queued for the overnight Mac test'
    D.save()
    try:
        D.status('BUILT AND CHECKED; NEXT: the overnight test on a real Mac (release/release.py tail)')
    except OSError:
        pass
    return D


def add_external(cfg, src, version=None, run_dir=None):
    """Queue a draft made elsewhere: it is linked (hard links, same bytes) into this home's drafts/."""
    src = os.path.abspath(src)
    bi = read_buildinfo(src)
    v = version or bi.get('version')
    if not v:
        raise ValueError(f'cannot tell the version of {src}; give --version')
    dst = os.path.join(cfg.home, 'drafts', os.path.basename(src.rstrip('/')))
    if os.path.abspath(dst) != src:
        if os.path.exists(dst):
            shutil.rmtree(dst)
        os.makedirs(dst)
        for f in sorted(os.listdir(src)):
            sp = os.path.join(src, f)
            if os.path.isfile(sp):   # the packages are linked (same bytes, no space); text files are copied
                (link_or_copy if os.path.getsize(sp) > 1 << 20 else shutil.copy2)(sp, os.path.join(dst, f))
        open(os.path.join(dst, 'ORIGIN.txt'), 'w').write(f'Linked from {src} on {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M UTC} '
                                                        '(release/release.py tail --add).\n')
    return enqueue(cfg, v, dst, run_dir=run_dir, source='add')


def vkey(v):
    m = re.fullmatch(r'(\d+)\.(\d+)(?:\.(\d+))?esr', v or '')
    return tuple(int(x or 0) for x in m.groups()) if m else (0,)


def run_tail(cfg, version=None, only=None, force_now=False, retry=False):
    ctx = Ctx(cfg)
    os.makedirs(os.path.join(cfg.home, 'state'), exist_ok=True)
    lf = open(os.path.join(cfg.home, 'state', 'tail.lock'), 'a')
    try:
        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lf.close()
        log('another tail run holds state/tail.lock; nothing to do')
        return 0
    try:
        return _run_tail(ctx, cfg, version, only, force_now, retry)
    except Exception as e:
        ctx.crash = f'{type(e).__name__}: {e}'
        raise
    finally:
        try:
            run_notice(ctx)
        except Exception as e:  # noqa: BLE001  the run's one-line notice never changes its outcome
            log(f'the run summary (event tail-done) failed: {e}')
        lf.close()


def _run_tail(ctx, cfg, version, only, force_now, retry):
    try:
        for p in updates.sweep_stale_keys():
            log(f'removed a key database a killed signing step left in memory: {p}')
    except OSError:
        pass
    for _ in range(3):   # a newer build queued at the slot (OMB_TAIL_BEFORE) starts the pass again
        rc = _tail_pass(ctx, cfg, version, only, force_now, retry)
        if rc != 'repick':
            return rc
        version = None
    return 0


def _tail_pass(ctx, cfg, version, only, force_now, retry):
    st = load_t(cfg)
    q = st.get('tail', {})
    vs = [version] if version else sorted(q, key=vkey)
    if version and version not in q:
        print(f'usage: {version} is not queued (release/release.py tail --list)', file=sys.stderr)
        return EXIT['usage']
    # Only the newest queued version is tested: an older draft is superseded by a newer release.
    live = [v for v in vs if Draft(ctx, v).rec.get('result') not in ('published', 'superseded')]
    if not version and len(live) > 1:
        for v in live[:-1]:
            D = Draft(ctx, v)
            D.rec['result'] = f'superseded by {live[-1]}'
            D.save()
        live = live[-1:]
    rc = 0
    for v in live:
        ctx.cur = v
        D = Draft(ctx, v)
        # a newer build of this version took the queue's place, in another folder or in the same one: start afresh
        if D.rec.get('draft') != q[v]['draft'] or (D.rec.get('ident') and D.rec['ident'] != draft_ident(q[v]['draft'])):
            D.rec = {'version': v, 'phases': {}, 'draft': q[v]['draft'], 'run_dir': q[v].get('run_dir'),
                     'result': 'queued for the overnight Mac test', 'ident': draft_ident(q[v]['draft'])}
            D.save()
        c = read_buildinfo(D.draft).get('commit', '') if D.rec.get('draft') and os.path.isdir(D.draft) else ''
        if outside_history(ctx.repo, c):
            if not D.rec.get('result', '').startswith('superseded'):
                D.rec['result'] = 'superseded: built from a commit outside the current history'
                D.save()
                log(f'{v}: its draft was built from {c[:12]}, which is not in the history of the repository\'s HEAD; it is '
                    'not tested, signed or published (build it again from the current history)')
            continue
        if D.rec.get('result', '').startswith('failed') and not retry and not only:
            log(f'{v}: failed before ({D.p("FAILED.md")}); --retry runs it again')
            rc = rc or EXIT.get(D.rec['result'].split(':')[1], 1)
            continue
        for ph in PHASES:
            if only and ph != only:
                continue
            done = D.rec['phases'].get(ph, {}).get('ok')
            if done and not only:
                continue
            try:
                fn = {'mactest': lambda: ph_mactest(ctx, D, force_now=force_now, retry=retry),
                      'sign': lambda: ph_sign(ctx, D), 'publish': lambda: ph_publish(ctx, D)}[ph]
                got = fn()
                if got == 'repick':
                    return 'repick'
                if not got:
                    break     # waits for a later night, or publishing is off
            except TailFail as f:
                rc = D.fail(ph, f)
                break
    if not version and not only:
        got = proof_pass(ctx, cfg, force_now, retry)
        if got == 'repick':
            return 'repick'
        rc = rc or got
    return rc


def register_update_proof(cfg, src):
    """release.py tail --update-proof DRAFT: a build only for the update part (docs/UPDATES.md: a rebuild of a
    published commit with a newer build id), linked into <home>/proof/. It runs on a night when no queued draft needs
    the Mac, until it passes or fails once; it is never signed or published."""
    src = os.path.abspath(src)
    bi = read_buildinfo(src)
    v = bi.get('version')
    if not v:
        raise ValueError(f'cannot tell the version of {src} (BUILDINFO.txt)')
    dst = os.path.join(cfg.home, 'proof', os.path.basename(src.rstrip('/')))
    if os.path.abspath(dst) != src:
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        for f in sorted(os.listdir(src)):
            sp = os.path.join(src, f)
            if os.path.isfile(sp) and (f.endswith(('.zip', '.sha256')) or f in ('BUILDINFO.txt',)):
                (link_or_copy if os.path.getsize(sp) > 1 << 20 else shutil.copy2)(sp, os.path.join(dst, f))
        open(os.path.join(dst, 'ORIGIN.txt'), 'w').write(
            f'Linked from {src} on {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M UTC} for the update test only '
            '(release/release.py tail --update-proof). Never signed or published.\n')
    st = load_t(cfg)
    st['update_proof'] = {'draft': dst, 'version': v, 'added': time.time(), 'source': src}
    save_t(cfg, st)
    D = Draft(Ctx(cfg), 'update-proof')
    D.rec = {'version': 'update-proof', 'kind': 'update-proof', 'display_version': v, 'draft': dst, 'phases': {},
             'result': 'queued for the update test on the Mac', 'ident': draft_ident(dst)}
    D.save()
    return D


def proof_pass(ctx, cfg, force_now, retry):
    """The update-proof build's one part, on a night when no queued draft still needs the Mac."""
    st = load_t(cfg)
    pr = st.get('update_proof')
    if not pr:
        return 0
    D = Draft(ctx, 'update-proof')
    if D.rec.get('draft') != pr['draft'] or D.rec.get('ident') != draft_ident(pr['draft']):
        return 0   # registered by hand and changed since: register it again
    mt = D.rec.get('phases', {}).get('mactest', {})
    if (mt.get('ok') or D.rec.get('result', '').startswith('failed')) and not retry:
        return 0
    if st.get('updates', {}).get('proven') and not mt.get('ok'):
        D.rec['result'] = f'not needed: updates were switched on by {st["updates"]["proven"].get("version")}'
        D.save()
        return 0
    for v in st.get('tail', {}):
        X = Draft(ctx, v)
        r = X.rec.get('result', '')
        if not X.rec.get('phases', {}).get('mactest', {}).get('ok') and not r.startswith(('failed', 'superseded', 'published')):
            log(f'update-proof: waits while {v} still needs its Mac test')
            if ctx.s.update_test != 'never' and not D.rec.get('phases', {}).get('mactest', {}).get('update_prep'):
                D.rec['phases'].setdefault('mactest', {})
                plan = update_plan(ctx, D)   # meanwhile, make its test updates (no Mac involved)
                if plan:
                    try:
                        prepare_update(ctx, D, plan)
                    except (updates.UpdateError, TailFail, OSError, subprocess.SubprocessError) as e:
                        log(f'update-proof: its test update could not be made yet: {getattr(e, "what", None) or e}')
                D.save()
            return 0
    ctx.cur = 'update-proof'
    try:
        got = ph_mactest(ctx, D, force_now=force_now, retry=retry)
    except TailFail as f:
        return D.fail('mactest', f)
    return 'repick' if got == 'repick' else 0


def _night_phrase(D, ev, path):
    m = D.rec.get('phases', {}).get('mactest', {})
    n = (m.get('nights') or [{}])[-1]
    when = f"the night of {n.get('night')}" + (f" at {n['slot']}" if n.get('slot') else '')
    if ev == 'mactest-passed':
        parts = ', '.join(f"{k} {r.get('outcome') or ('passed' if r.get('ok') else 'not run')}"
                          for k, r in m.get('parts', {}).items())
        return f'tested on the Mac in {when}: {parts or "passed"}' + (
            '' if m.get('sound_needed') else ' (sound check not needed)')
    if ev == 'mactest-skipped':
        return f'no test on the Mac in {when}: {n.get("why") or "no result"}; the next night tries again'
    if ev == 'mactest-stalled':
        streak = 0
        for x in reversed(m.get('nights', [])):
            if x.get('outcome') not in ('doubt', 'interrupted'):
                break
            streak += 1
        return f'{streak} nights in a row without a result on the Mac (stalled)'
    if ev == 'update-passed':
        u = m.get('parts', {}).get('update', {})
        return f'update test passed on the Mac ({u.get("from_version")} updated itself to this build): updates are on'
    if ev == 'update-failed':
        u = m.get('parts', {}).get('update', {})
        what = 'updates stay off' if D.rec.get('kind') == 'update-proof' else 'this release offers nothing to installed copies'
        return f'update test FAILED: {" ".join(str(u.get("why", "")).split())[:240]}; {what} ({path})'
    if ev == 'signed':
        u = D.rec.get('phases', {}).get('sign', {}).get('update', {})
        return 'signed' + ('; its update is offered to installed copies' if u.get('offered') else '')
    if ev == 'publish-held':
        return 'publishing is off, so nothing went out (PUBLISH-PLAN.md says what would have)'
    if ev == 'published':
        return 'published'
    if ev == 'notes-pending':
        return "release notes still incomplete (Mozilla's advisory not found yet)"
    if ev == 'failed':
        ph = D.rec.get('result', '').split(':')
        what = D.rec.get('phases', {}).get(ph[2] if len(ph) > 2 else '', {}).get('what', '')
        return (f'FAILED in {ph[2]} (exit {EXIT.get(ph[1], ph[1])})' if len(ph) > 2 else 'FAILED') + \
            (f': {" ".join(what.split())[:240]}' if what else '') + f' ({path})'
    return ev


def run_summary(ctx):
    """(one line, detail text) for everything this run sent, or None when it sent nothing and ended normally."""
    if not ctx.sent and not ctx.crash:
        return None
    order, by = [], {}
    for ev, path, v in ctx.sent:
        if v not in by:
            order.append(v)
            by[v] = []
        by[v].append((ev, path))
    items = []
    for v in order:
        if v is None:
            items.append('; '.join(f'{ev} {p}' for ev, p in by[v]))
            continue
        D = Draft(ctx, v)
        dr = D.rec.get('draft') or ''
        cand = ', a candidate' if dr and os.path.exists(os.path.join(dr, 'CANDIDATE.txt')) else ''
        phrases = []
        for ev, p in by[v]:
            ph = _night_phrase(D, ev, p)
            if ph not in phrases:
                phrases.append(ph)
        items.append(f'{v} ({os.path.basename(dr.rstrip("/")) or "no draft"}{cand}): ' + '; '.join(phrases))
    if ctx.crash:
        items.append(f'the tail stopped with an error: {" ".join(ctx.crash.split())[:300]}')
    line = 'release tail: ' + ' | '.join(items)
    detail = [line, '', f'Run ended {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M UTC}. Notices it sent:', '']
    detail += [f'- {ev} {p}' for ev, p, _ in ctx.sent] or ['- (none)']
    detail += ['', 'Where each draft stands (release/release.py tail --list):', '', list_text(ctx.cfg), '']
    return line, '\n'.join(detail)


def run_notice(ctx):
    """The run's one notice: state/TAIL-LAST.txt (its first line sums up the run) and the event tail-done."""
    s = run_summary(ctx)
    if not s:
        return None
    line, detail = s
    p = os.path.join(ctx.home, 'state', 'TAIL-LAST.txt')
    write_text(p, detail)
    with open(os.path.join(ctx.home, 'state', 'tail-runs.log'), 'a') as f:
        f.write(f'{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ} {line}\n')
    log(line)
    ctx._send('tail-done', p)
    return p


def list_text(cfg):
    ctx = Ctx(cfg)
    st = load_t(cfg)
    out = []
    for v in sorted(st.get('tail', {}), key=vkey):
        D = Draft(ctx, v)
        ph = D.rec.get('phases', {})
        m = ph.get('mactest', {})
        out.append(f'{v}: {D.rec.get("result", "?")}; draft {D.rec.get("draft")}')
        out.append(f'  mactest: {"passed" if m.get("ok") else "not yet"}; sound check '
                   f'{"needed" if m.get("sound_needed") else "not needed" if "sound_needed" in m else "not decided yet"}'
                   + (f' ({"; ".join(m.get("sound_reasons", []))})' if m.get('sound_reasons') else ''))
        for n in m.get('nights', [])[-5:]:
            out.append(f'    night {n["night"]} slot {n.get("slot")}: {n["outcome"]} {n.get("why", "")}')
        for p in ('sign', 'publish'):
            r = ph.get(p, {})
            out.append(f'  {p}: {"done" if r.get("ok") else "held (publishing is off)" if r.get("held") else "not yet"}')
    pr = st.get('update_proof')
    if pr:
        P = Draft(ctx, 'update-proof')
        u = P.rec.get('phases', {}).get('mactest', {}).get('parts', {}).get('update', {})
        out.append(f'update-proof ({pr.get("version")}): {P.rec.get("result", "?")}; draft {pr.get("draft")}'
                   + (f'; last outcome {u.get("outcome")}' if u else ''))
    up = st.get('updates', {})
    s = Settings(cfg.home)
    if s.updates == 'off':
        out.append('updates: paused (OMB_UPDATES=off): every release offers nothing')
    elif up.get('proven'):
        p = up['proven']
        out.append(f'updates: on since {dt.datetime.fromtimestamp(p["at"], dt.timezone.utc):%Y-%m-%d %H:%M}Z, when '
                   f'{p.get("from", {}).get("version")} updated to {p.get("version")} (build {p.get("to_build_id")}) on the Mac')
    else:
        out.append('updates: not on yet (no update test has passed on the Mac); releases offer nothing')
    mac = st.get('mac', {})
    for k in ('last_tested', 'last_sound'):
        if mac.get(k):
            r = mac[k]
            out.append(f'{k}: {r.get("version")} commit {r.get("commit", "")[:12]} zip {r.get("zip_sha256", "")[:12]} at '
                       f'{dt.datetime.fromtimestamp(r.get("at", 0), dt.timezone.utc):%Y-%m-%d %H:%M}Z')
    return '\n'.join(out) or '(nothing queued)'


def slot_text(cfg):
    ctx = Ctx(cfg)
    s = ctx.s
    key, w0, w1, mid = night_of(s, s.local())
    ev = ctx.act.load()
    a, b, why = choose_slot(s, ev, mid)
    return (f'night of {key} ({s.tzname}): window {w0:%H:%M}-{w1:%H:%M}, slot {(mid + dt.timedelta(minutes=a)):%H:%M}-'
            f'{(mid + dt.timedelta(minutes=b)):%H:%M}: {why}\nrecord: {len(ev)} events in {ctx.act.path}'
            + (f', {dt.datetime.fromtimestamp(ev[0][0], s.tz()):%Y-%m-%d} to {dt.datetime.fromtimestamp(ev[-1][0], s.tz()):%Y-%m-%d}' if ev else ''))


def cmd_tail(a, cfg):
    if a.add:
        D = add_external(cfg, a.add, a.version, a.run)
        print(f'queued {D.v}: {D.draft}')
        return 0
    if getattr(a, 'update_proof', None):
        D = register_update_proof(cfg, a.update_proof)
        print(f'queued for the update test only: {D.draft}')
        return 0
    if a.list:
        print(list_text(cfg)); return 0
    if a.slot:
        print(slot_text(cfg)); return 0
    if a.only and a.only not in PHASES:
        print(f'usage: --only takes one of {PHASES}', file=sys.stderr); return EXIT['usage']
    return run_tail(cfg, a.version, a.only, a.now, a.retry)
