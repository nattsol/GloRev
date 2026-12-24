"""Release notes for a GloRev release, generated from Mozilla's own records. Used by release/release.py (phase notes).

Sources, all public and read without an account:
  product-details.mozilla.org/1.0/firefox.json     which ESR point releases came out between our previous release
                                                   and this one, and their dates
  github.com/mozilla/foundation-security-advisories   announce/<year>/mfsa<year>-<n>.yml: Mozilla's security advisories,
                                                   the source of mozilla.org/security/advisories/; each names the
                                                   releases it was "fixed_in" and lists its CVEs
The notes are complete when every ESR release covered has its advisory. When one is not published yet, the notes say
so and release/release.py notes VERSION --draft DIR fills them in later.
"""
import datetime as dt, json, os, re, subprocess, urllib.error, urllib.request

PD = os.environ.get('OMB_PRODUCT_DETAILS', 'https://product-details.mozilla.org/1.0')
ADV_API = os.environ.get('OMB_ADVISORY_API', 'https://api.github.com/repos/mozilla/foundation-security-advisories/contents/announce')
ADV_RAW = os.environ.get('OMB_ADVISORY_RAW', 'https://raw.githubusercontent.com/mozilla/foundation-security-advisories/main/announce')
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


class NetError(Exception):
    pass


def _get(url, timeout=60, api=False):
    h = {'User-Agent': 'omb-release/1'}
    if api and os.environ.get('GITHUB_TOKEN'):
        h['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read()


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1]
    return v


def parse_advisory(text):
    """The parts of an MFSA YAML file the notes need: title, announced, impact, fixed_in, and each CVE's title and
    impact. A small reader for the layout these files use (Python's standard library has no YAML)."""
    adv = {'title': '', 'announced': '', 'impact': '', 'fixed_in': [], 'advisories': []}
    lines = [l.rstrip('\n') for l in text.splitlines()]
    i, top, cur, field = 0, None, None, None
    while i < len(lines):
        l = lines[i]
        i += 1
        if not l.strip() or l.lstrip().startswith('#'):
            continue
        ind = len(l) - len(l.lstrip(' '))
        s = l.strip()
        if ind == 0 and not s.startswith('- '):
            m = re.match(r'([\w-]+):\s*(.*)$', s)
            if not m:
                continue
            top, val = m.group(1), m.group(2)
            cur, field = None, None
            if val in ('|', '>', '|-', '>-', '|+', '>+'):
                while i < len(lines) and (not lines[i].strip() or lines[i].startswith(' ')):
                    i += 1
                continue
            if top in ('title', 'announced', 'impact'):
                adv[top] = _unquote(val)
                field = top
            elif top == 'fixed_in' and val.startswith('['):
                adv['fixed_in'] = [_unquote(x) for x in val.strip('[]').split(',') if x.strip()]
            continue
        if top == 'fixed_in' and s.startswith('- '):
            adv['fixed_in'].append(_unquote(s[2:]))
            continue
        if top in ('title',) and field == 'title' and ind > 0:
            adv['title'] += ' ' + _unquote(s)
            continue
        if top == 'advisories':
            m = re.match(r'([^\s:][^:]*):\s*(.*)$', s)
            if ind == 2 and m:
                cur = {'id': m.group(1).strip().strip('\'"'), 'title': '', 'impact': ''}
                adv['advisories'].append(cur)
                field = None
                continue
            if cur is not None and ind == 4 and m:
                key, val = m.group(1), m.group(2)
                field = None
                if val in ('|', '>', '|-', '>-', '|+', '>+'):
                    while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(' ')) > 4):
                        i += 1
                    continue
                if key in ('title', 'impact'):
                    cur[key] = _unquote(val)
                    field = key
                continue
            if cur is not None and field and ind > 4:
                # a plain or quoted value folded onto the next line
                cont = s
                if cur[field].startswith("'") or cur[field].startswith('"'):
                    cur[field] = _unquote(cur[field] + ' ' + cont)
                else:
                    cur[field] = (cur[field] + ' ' + _unquote(cont)).strip()
    return adv


def esr_label(v):
    """'153.9.0esr' -> ['Firefox ESR 153.9', 'Firefox ESR 153.9.0']; '153.0esr' -> ['Firefox ESR 153', ...]."""
    n = v[:-3]
    parts = n.split('.')
    out = {f'Firefox ESR {n}'}
    while len(parts) > 1 and parts[-1] == '0':
        parts = parts[:-1]
        out.add('Firefox ESR ' + '.'.join(parts))
    return sorted(out, key=len)


def _vkey(v):
    return tuple(int(x) for x in re.findall(r'\d+', v))


def releases_between(prev, version, log):
    """ESR releases of version's line in (prev, version], with their dates, from product-details."""
    try:
        rel = json.loads(_get(f'{PD}/firefox.json', timeout=120))['releases']
    except Exception as e:
        log(f'product-details firefox.json unreadable ({e}); notes cover {version} only')
        return [(version, None)]
    line = _vkey(version)[0]
    out = []
    for k, r in rel.items():
        if r.get('category') != 'esr':
            continue
        v = r['version'] + 'esr'
        if _vkey(v)[0] != line or _vkey(v) > _vkey(version) or (prev and _vkey(v) <= _vkey(prev)):
            continue
        out.append((v, r.get('date')))
    if version not in [v for v, _ in out]:
        out.append((version, None))
    return sorted(out, key=lambda x: _vkey(x[0]))


def find_advisories(versions, log, scan=60):
    """{version: [advisory, ...]} for each ESR version, from the newest advisory files of the years concerned."""
    years = set()
    for v, date in versions:
        y = int(date[:4]) if date else dt.date.today().year
        years.add(y)
        if not date or date[5:7] == '01':
            years.add(y - 1)
    found = {v: [] for v, _ in versions}
    labels = {v: esr_label(v) for v, _ in versions}
    for y in sorted(years, reverse=True):
        try:
            names = [e['name'] for e in json.loads(_get(f'{ADV_API}/{y}', api=True)) if e['name'].endswith('.yml')]
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            log(f'advisory list for {y}: {e}')
            raise NetError(f'advisory list for {y}: {e}')
        except Exception as e:
            log(f'advisory list for {y}: {e}')
            raise NetError(f'advisory list for {y}: {e}')
        names.sort(key=lambda n: int(re.search(r'-(\d+)\.yml$', n).group(1)) if re.search(r'-(\d+)\.yml$', n) else 0,
                   reverse=True)
        for n in names[:scan]:
            try:
                adv = parse_advisory(_get(f'{ADV_RAW}/{y}/{n}').decode('utf-8', 'replace'))
            except Exception as e:
                log(f'{n}: {e}')
                continue
            adv['file'] = n
            adv['id'] = n[:-4].upper().replace('MFSA', 'MFSA ', 1)
            for v in found:
                if any(fx.strip() in labels[v] for fx in adv['fixed_in']):
                    found[v].append(adv)
    return found


def _url_ok(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method='HEAD', headers={'User-Agent': 'omb-release/1'}),
                                    timeout=30) as r:
            return r.status == 200
    except Exception:
        return False


def write_notes(version, prev, snapshot, out_dir, meta, log_path=None):
    """Returns (markdown text, complete). complete is False when an advisory is not published yet."""
    def log(m):
        if log_path:
            with open(log_path, 'a') as f:
                f.write(f'[{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}] {m}\n')

    brand = {}
    bc = os.path.join(snapshot, 'brand', 'brand.conf')
    if os.path.exists(bc):
        for l in open(bc):
            m = re.match(r'\s*([A-Z_]+)="?([^"\n]*)"?\s*$', l)
            if m:
                brand[m.group(1)] = m.group(2)
    name = brand.get('BRAND_NAME', 'omb')
    versions = releases_between(prev, version, log)
    complete, adv_err = True, None
    try:
        found = find_advisories(versions, log)
    except NetError as e:
        found, complete, adv_err = {v: [] for v, _ in versions}, False, str(e)
    date = dict(versions).get(version)
    L = [f'# {name} {version}', '',
         f'{name} {version} is Mozilla Firefox {version}' + (f', released by Mozilla on {date},' if date else ',') +
         f' with the {name} patches for Macs on OS X 10.10 to 10.14, and a separate package for OS X 10.9.', '']
    if len(versions) > 1:
        L += [f'It also carries the fixes of ' + ', '.join(v for v, _ in versions[:-1]) +
              f', released since {prev}, which had no {name} release of their own.', '']
    L += ['## Security fixes from Mozilla', '']
    for v, d in versions:
        advs = found.get(v, [])
        if not advs:
            complete = False
            L += [f"Mozilla's advisory for Firefox ESR {v[:-3]} was not found yet"
                  + (f' ({adv_err})' if adv_err else '') +
                  '. Mozilla usually publishes it on the day of the release. (These notes will be filled in from it.)', '']
            continue
        for a in advs:
            imp = {}
            for c in a['advisories']:
                imp[c['impact'] or 'unrated'] = imp.get(c['impact'] or 'unrated', 0) + 1
            order = ['critical', 'high', 'moderate', 'low', 'unrated']
            counts = ', '.join(f'{imp[k]} {k}' for k in order if k in imp)
            url = f'https://www.mozilla.org/en-US/security/advisories/{a["file"][:-4]}/'
            L += [f'Mozilla\'s advisory {a["id"]}, "{a["title"]}" ({a.get("announced", "")}), lists '
                  f'{len(a["advisories"])} vulnerabilities ({counts}). Mozilla fixed them in Firefox ESR {v[:-3]}; '
                  f'this release carries those fixes. Advisory: {url}', '',
                  '| CVE | Impact | What |', '|:--|:--|:--|']
            for c in a['advisories']:
                cid = c['id']
                link = f'[{cid}](https://www.cve.org/CVERecord?id={cid})' if cid.startswith('CVE-') else cid
                L.append(f'| {link} | {c["impact"]} | {c["title"].replace("|", "/")} |')
            L.append('')
    rn = f'https://www.firefox.com/en-US/firefox/{version[:-3]}/releasenotes/'
    if _url_ok(rn):
        L += [f"Mozilla's release notes for {version[:-3]}: {rn}", '']
    L += ['## Downloads', '', '| File | For | SHA-256 |', '|:--|:--|:--|']
    zips = sorted(z for z in os.listdir(out_dir) if z.endswith('.zip')) if os.path.isdir(out_dir) else []
    for z in zips:
        m = re.search(r'-macos(10\.\d+)-', z)
        who = f'OS X {m.group(1)} (not yet tested on a real {m.group(1)} Mac)' if m else 'OS X 10.10 and later'
        sha = open(os.path.join(out_dir, z + '.sha256')).read().split()[0]
        L.append(f'| {z} | {who} | {sha} |')
    L += ['', 'Tested on a real Mac: (filled in by the overnight test on a real OS X 10.10 Mac, release/release.py tail; '
          'until then, this release is a draft)', '']
    L += [f'## What changed in {name} itself', '']
    pc = meta.get('prev_commit')
    if pc and meta.get('commit'):
        r = subprocess.run(['git', '-C', REPO, 'log', '--format=- %s', f'{pc}..{meta["commit"]}', '--',
                            'patches', 'build', 'brand'], capture_output=True, text=True)
        L += [r.stdout.strip() or f'Nothing: the same patches and build recipe as {prev}.'] if r.returncode == 0 else \
             [f'(the repository history between {pc[:12]} and {meta["commit"][:12]} could not be read)']
    else:
        L += [f'(the commit of the previous release{" " + prev if prev else ""} is not recorded, so changes to the '
              'patches are not listed here)']
    L.append('')
    ch = meta.get('lock_changes', '').strip().splitlines()
    if ch:
        L += ['Build inputs, compared with the previous release:', ''] + [f'- {c}' for c in ch] + ['']
    src = meta.get('source', {})
    L += ['## How to check this release', '',
          f"Source: Mozilla's {os.path.basename(src.get('url', ''))} (sha256 {src.get('sha256', '?')}), signed by "
          f"Mozilla's release key {src.get('key_fpr', '?')} on "
          + (dt.datetime.fromtimestamp(src['sig_epoch'], dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC') if src.get('sig_epoch') else '?')
          + '.',
          f'Built from repository commit {meta.get("commit", "?")} with build/build.sh and build/locks/{version}.lock '
          f'(sha256 {meta.get("lock_sha256", "?")}). docs/VERIFY.md says how to check the files and rebuild them.', '']
    return '\n'.join(L), complete
