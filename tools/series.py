#!/usr/bin/env python3
"""Work with the patch series: apply it, check it, carry it to another Mozilla release.

  tools/series.py check SRC
      Apply patches/series to a scratch copy of the files it touches in SRC (an unpacked Mozilla source tree).
      SRC is not changed. Exit 0 when every patch applies with no fuzz.

  tools/series.py apply SRC
      Apply patches/series to SRC in place (what build/build.sh does).

  tools/series.py rehearse --git DIR --onto TAG [--report FILE] [--export DIR]
      Carry the series to another Mozilla tag without a checkout. Each patch is applied to TAG's tree in a
      private index: strictly first; where a file does not apply, by a three-way merge from the blob the patch
      was made against; where that fails too, the file is recorded as a conflict and its change left out. Prints
      (and with --report writes) a table: patch, result, files merged, files in conflict. With --export, writes
      the carried series (every patch re-made against TAG) into DIR in the same layout, ready to review and copy
      over patches/ when no conflict is left. DIR must be a blobless or full git directory that has TAG and the
      blobs the patches were made against (git fetch --filter=blob:none fetches them on demand).

  tools/series.py materialize --git DIR --onto TAG --worktree PATH
      For hand work on conflicts: checks TAG out into PATH (a git worktree) and applies the series one commit per
      patch, three-way. Stops at the first conflict: fix the files, `git add` them, `git commit` (the message is
      prepared), then run the same command again; it skips the patches already committed. Each commit message
      ends with an "Omb-Patch: <path>" line that export uses.

  tools/series.py export --git DIR --onto TAG --branch BRANCH [--out PATCHES_DIR]
      Write every commit on BRANCH since TAG back to its patch file (path from its Omb-Patch line), format-patch
      style, and rewrite patches/series in branch order. Default out: this repository's patches/.

Python standard library and git only.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import serieslib as sl
ATTR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'patch.gitattributes')


def load(patches_dir):
    entries = sl.series_entries(patches_dir)
    return [(e, open(os.path.join(patches_dir, e), 'rb').read()) for e in entries]


def git_apply(cwd, data, extra=()):
    r = subprocess.run(['git', 'apply', '--binary', '--whitespace=nowarn', '-p1', *extra, '-'], cwd=cwd, input=data,
                       capture_output=True)
    return r.returncode == 0, r.stderr.decode(errors='replace').strip()


def cmd_check(a, in_place=False):
    patches = load(a.patches)
    if not patches:  # an empty series would "apply" and build a browser with none of the old-Mac fixes
        print(f'FAIL no patches listed in {os.path.join(a.patches, "series")}')
        return 1
    if in_place:
        work = a.src
    else:
        work = tempfile.mkdtemp(prefix='omb-check-')
        for e, data in patches:
            for p in sl.touched_paths(data.decode('utf-8', 'surrogateescape')):
                s = os.path.join(a.src, p)
                if os.path.isfile(s) and not os.path.exists(os.path.join(work, p)):
                    os.makedirs(os.path.dirname(os.path.join(work, p)), exist_ok=True)
                    shutil.copy2(s, os.path.join(work, p))
    try:
        for n, (e, data) in enumerate(patches, 1):
            ok, err = git_apply(work, data)
            if not ok:
                print(f'FAIL {e}\n{err}')
                return 1
        print(f'{"applied" if in_place else "OK"}: {len(patches)} patches {"to" if in_place else "apply to"} {a.src}')
        return 0
    finally:
        if not in_place:
            shutil.rmtree(work)


def cmd_rehearse(a):
    patches = load(a.patches)
    g = sl.Git(a.git)
    rows, exported = [], []
    try:
        g.read_tree(a.onto)
        parent = g.out('rev-parse', a.onto + '^{commit}')
        for e, data in patches:
            text = data.decode('utf-8', 'surrogateescape')
            head, diff = sl.split_patch(text)
            ok, err = g.apply_cached(data)
            merged, conflicts = [], []
            if not ok:
                for path, fdiff in sl.per_file(diff):
                    fdata = fdiff.encode('utf-8', 'surrogateescape')
                    if g.apply_cached(fdata)[0]:
                        continue
                    ok3, _ = g.apply_cached(fdata, three_way=True)
                    if ok3 and not g.out('ls-files', '-u', '--', path):
                        merged.append(path)
                        continue
                    # Leave the file as it was before this patch and record the conflict.
                    zero = '0' * 40
                    info = ''.join(f'0 {zero} {st}\t{path}\n' for st in (1, 2, 3)) + f'0 {zero}\t{path}\n'
                    prev = g.out('ls-tree', parent, '--', path)
                    if prev:
                        mode, _typ, blob = prev.split('\t')[0].split()
                        info += f'{mode} {blob}\t{path}\n'
                    g.run('update-index', '--index-info', input=info.encode())
                    conflicts.append(path)
            result = 'clean' if ok else ('merged' if not conflicts else 'CONFLICT')
            rows.append((e, result, merged, conflicts))
            info = sl.header_info(text)
            tree = g.write_tree()
            msg = (info['subject'] + '\n\n' + info['body']).rstrip('\n') + f'\n\nOmb-Patch: {e}\n'
            parent = g.commit(tree, parent, msg, info['author'], info['date'])
            exported.append((e, parent))
        width = max(len(r[0]) for r in rows)
        lines = [f'{"patch":{width}}  result    merged  conflicts']
        for e, res, m, c in rows:
            lines.append(f'{e:{width}}  {res:8}  {len(m):6}  {", ".join(c) if c else "-"}')
            for p in m:
                lines.append(f'{"":{width}}    merged: {p}')
        n_conf = sum(1 for r in rows if r[1] == 'CONFLICT')
        lines.append(f'\n{len(rows)} patches onto {a.onto}: {sum(r[1] == "clean" for r in rows)} clean, '
                     f'{sum(r[1] == "merged" for r in rows)} merged three-way, {n_conf} with conflicts')
        print('\n'.join(lines))
        if a.report:
            open(a.report, 'w').write('\n'.join(lines) + '\n')
        if a.export:
            export.series_text = open(os.path.join(a.patches, 'series')).read()
            export(g, a.onto, [c for _, c in exported], a.export, origs=dict(patches))
        g.run('update-ref', f'refs/heads/omb-rehearse/{a.onto}', parent)
        return 1 if n_conf else 0
    finally:
        g.close()


def keep_header(orig, exported):
    """The exported patch with the original patch's header: format-patch writes a From/Date/[PATCH] header from the
    commit, which carries the committer's identity and loses headers of another shape (hardening/: Subject:
    [hardening] ..., no From line). Everything before the first '---' line (or before the first diff) is the header."""
    for sep in (b'\n---\n', b'\ndiff --git '):
        oi, xi = orig.find(sep), exported.find(sep)
        if oi >= 0 and xi >= 0:
            return orig[:oi] + exported[xi:]
    return exported


def export(g, base, commits, out, origs=None):
    """origs: {series entry: the original patch's bytes}, whose headers the exported patches keep."""
    entries = []
    for c in commits:
        msg = g.out('log', '-1', '--format=%B', c)
        m = re.search(r'(?m)^Omb-Patch: (\S+)$', msg)
        if not m:
            sys.exit(f'commit {c} has no Omb-Patch line')
        path = m.group(1)
        patch = g.run('-c', f'core.attributesFile={ATTR}', 'format-patch', '-1', c, '--stdout', '--no-signature', '--zero-commit', '--full-index',
                      '--no-renames', '--stat=100', '--stat-graph-width=20', '--no-numbered').stdout
        patch = re.sub(rb'\n\nOmb-Patch: \S+\n---\n', b'\n---\n', patch, count=1)
        if origs and path in origs:
            patch = keep_header(origs[path], patch)
        os.makedirs(os.path.dirname(os.path.join(out, path)), exist_ok=True)
        open(os.path.join(out, path), 'wb').write(patch)
        entries.append(path)
    series_path = os.path.join(out, 'series')
    if origs is not None and list(origs) == entries and getattr(export, 'series_text', None):
        open(series_path, 'w').write(export.series_text)   # the original series file, comments where they were
    else:
        head = []
        if os.path.exists(series_path):
            head = [l for l in open(series_path) if l.startswith('#')]
        with open(series_path, 'w') as f:
            f.writelines(head)
            f.write('\n'.join(entries) + '\n')
    print(f'exported {len(entries)} patches to {out}')


def cmd_export(a):
    g = sl.Git(a.git)
    try:
        commits = g.out('rev-list', '--reverse', f'{a.onto}..{a.branch}').split()
        origs = None
        if os.path.exists(os.path.join(a.patches, 'series')):
            origs = dict(load(a.patches))
            export.series_text = open(os.path.join(a.patches, 'series')).read()
        export(g, a.onto, commits, a.out or a.patches, origs=origs)
    finally:
        g.close()


def cmd_materialize(a):
    patches = load(a.patches)
    wt = a.worktree
    git = ['git', '--git-dir', a.git]
    if not os.path.isdir(wt):
        subprocess.run(git + ['worktree', 'add', '--detach', wt, a.onto], check=True)
    done = set(re.findall(r'(?m)^Omb-Patch: (\S+)$', subprocess.run(
        ['git', '-C', wt, 'log', '--format=%B', f'{a.onto}..HEAD'], capture_output=True, text=True).stdout))
    for e, data in patches:
        if e in done:
            continue
        text = data.decode('utf-8', 'surrogateescape')
        info = sl.header_info(text)
        msg = (info['subject'] + '\n\n' + info['body']).rstrip('\n') + f'\n\nOmb-Patch: {e}\n'
        r = subprocess.run(['git', 'apply', '--3way', '--index', '--binary', '--whitespace=nowarn', '-'],
                           cwd=wt, input=data, capture_output=True)
        env = dict(os.environ)
        if info['author']:
            m = re.match(r'(.*?)\s*<([^>]*)>', info['author'])
            if m:
                env.update(GIT_AUTHOR_NAME=m.group(1), GIT_AUTHOR_EMAIL=m.group(2))
        if info['date']:
            env['GIT_AUTHOR_DATE'] = info['date']
        if r.returncode:
            p = subprocess.run(['git', '-C', wt, 'rev-parse', '--git-path', 'MERGE_MSG'], capture_output=True,
                               text=True).stdout.strip()
            open(p if os.path.isabs(p) else os.path.join(wt, p), 'w').write(msg)
            print(f'CONFLICT in {e}:\n{r.stderr.decode(errors="replace")}\n'
                  f'Fix the files in {wt}, `git add` them, `git commit` (message prepared), then run this again.')
            return 1
        subprocess.run(['git', '-C', wt, 'commit', '-q', '-F', '-'], input=msg.encode(), env=env, check=True)
        print(f'applied {e}')
    print(f'all {len(patches)} patches committed on top of {a.onto} in {wt}')
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--patches', default=sl.PATCHES, help='patches folder (default: this repository\'s)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('check'); p.add_argument('src')
    p = sub.add_parser('apply'); p.add_argument('src')
    p = sub.add_parser('rehearse'); p.add_argument('--git', required=True); p.add_argument('--onto', required=True)
    p.add_argument('--report'); p.add_argument('--export')
    p = sub.add_parser('materialize'); p.add_argument('--git', required=True); p.add_argument('--onto', required=True)
    p.add_argument('--worktree', required=True)
    p = sub.add_parser('export'); p.add_argument('--git', required=True); p.add_argument('--onto', required=True)
    p.add_argument('--branch', required=True); p.add_argument('--out')
    a = ap.parse_args()
    rc = {'check': lambda: cmd_check(a), 'apply': lambda: cmd_check(a, in_place=True), 'rehearse': lambda: cmd_rehearse(a),
          'materialize': lambda: cmd_materialize(a), 'export': lambda: cmd_export(a)}[a.cmd]()
    sys.exit(rc or 0)


if __name__ == '__main__':
    main()
