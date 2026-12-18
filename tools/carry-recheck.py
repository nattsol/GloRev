#!/usr/bin/env python3
"""Does the pre-carried series (patches-next/) still apply, with no fuzz, to Mozilla's ESR branch as it is now?

    tools/carry-recheck.py --git DIR [--patches DIR] [--report FILE] [REV]

DIR: a git directory of Mozilla's repository (a blobless clone will do). REV: a commit or tag; default the esr<LINE>
branch named by patches-next/CARRY, fetched first from patches/UPSTREAM's MOZILLA_REPO. Every patch must apply
strictly (no three-way merge): tools/series.py rehearse decides, the same test the build makes.

Exit 0: every patch applies. Exit 1: some do not (the table names their files). Exit 2: setup problem.
Also lists the files the carried series touches that Mozilla changed since the commit it was carried onto (ONTO).
"""
import argparse, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, 'release'))
sys.path.insert(0, HERE)
import carry, serieslib  # noqa: E402


def git(g, *a, check=True):
    r = subprocess.run(['git', '--git-dir', g, *a], capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f'git {" ".join(a)}: {r.stderr.strip()}')
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--git', required=True)
    ap.add_argument('--patches', default=os.path.join(REPO, 'patches-next'))
    ap.add_argument('--report')
    ap.add_argument('rev', nargs='?')
    a = ap.parse_args()
    c = carry.read_carry(a.patches)
    if not c or not c.get('LINE'):
        print(f'no CARRY file with LINE= in {a.patches}', file=sys.stderr)
        return 2
    rev = a.rev
    if not rev:
        up = dict(l.strip().split('=', 1) for l in open(os.path.join(REPO, 'patches', 'UPSTREAM'))
                  if '=' in l and not l.startswith('#'))
        branch = f'esr{c["LINE"]}'
        git(a.git, 'fetch', '-q', '--filter=blob:none', up['MOZILLA_REPO'], f'+refs/heads/{branch}:refs/remotes/mozilla/{branch}')
        rev = f'refs/remotes/mozilla/{branch}'
    sha = git(a.git, 'rev-parse', f'{rev}^{{commit}}')
    touched = set()
    for e in serieslib.read_series(os.path.join(a.patches, 'series')):
        touched.update(serieslib.touched_paths(open(os.path.join(a.patches, e), encoding='utf-8', errors='surrogateescape').read()))
    since = []
    if c.get('ONTO'):
        changed = set(git(a.git, 'diff', '--name-only', c['ONTO'], sha, check=False).split())
        since = sorted(touched & changed)
        ahead = git(a.git, 'rev-list', '--count', f'{c["ONTO"]}..{sha}', check=False)
        print(f'target {sha[:12]}: {ahead or "?"} commits past ONTO {c["ONTO"][:12]}; '
              f'{len(since)} of the {len(touched)} files the series touches changed since' + (':' if since else ''))
        for p in since:
            print(f'  {p}')
    tag = 'OMB_CARRY_RECHECK'
    git(a.git, 'tag', '-f', tag, sha)
    rep = a.report or tempfile.mktemp(prefix='carry-recheck-', suffix='.txt')
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'series.py'), '--patches', a.patches, 'rehearse',
                        '--git', a.git, '--onto', tag, '--report', rep], capture_output=True, text=True)
    if r.returncode not in (0, 1) or not os.path.exists(rep):
        print(r.stdout[-2000:] + r.stderr[-2000:], file=sys.stderr)
        return 2
    rows = [l for l in open(rep) if re.match(r'\S+\.patch\s', l)]
    bad = [l.rstrip() for l in rows if l.split()[1] != 'clean']
    print(f'{len(rows) - len(bad)} of {len(rows)} patches apply with no fuzz' + ('' if not bad else '; not cleanly:'))
    for l in bad:
        print('  ' + l)
    print(f'report: {rep}')
    return 0 if rows and not bad else 1


if __name__ == '__main__':
    sys.exit(main())
