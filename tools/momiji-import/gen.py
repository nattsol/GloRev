#!/usr/bin/env python3
"""Split Momiji's diff into topic patches.

Usage: gen.py --git FX.git --base FIREFOX_153_9_0esr_RELEASE --tip v153.9.0-1.esr-mj
              --varfont-patch FILE --out REPO_PATCHES_DIR [--headers DIR] [--series FILE] [--dry] [--report FILE]

Topics and the block of Momiji's diff each one takes are in rules.py (block numbers are per file, from
difflib's -U0 split; check them against a new Momiji release before reuse). A topic's header comes from
--headers/<topic>.txt when present, otherwise from the header of the existing patch of the same name in
--out (so a re-import keeps today's headers). --varfont-patch is Momiji's
ff-patch/patch-collections/legacy-macos-fonts-153esr/0001-legacy-macos-font-rendering.patch, used to tell
its blocks from the other font changes.

Builds one commit per topic on top of --base (compat topics first, then excluded, then manifest files),
checks that the last commit's tree equals --tip's tree exactly, then writes:
  OUT/compat/NNNN-<slug>.patch, OUT/excluded/NNNN-<slug>.patch, OUT/excluded/MANIFEST, OUT/excluded/series,
  and prints the compat list for OUT/series.
"""
import argparse, fnmatch, os, re, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blocks import Repo, blocks, splice, is_binary
import rules
ATTR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'patch.gitattributes')

ap = argparse.ArgumentParser()
ap.add_argument('--git', required=True); ap.add_argument('--base', required=True); ap.add_argument('--tip', required=True)
ap.add_argument('--headers', default=''); ap.add_argument('--varfont-patch')
ap.add_argument('--out'); ap.add_argument('--dry', action='store_true'); ap.add_argument('--report')
ap.add_argument('--series', help='series file whose compat/ lines are replaced with the new list')
a = ap.parse_args()
r = Repo(a.git)
topics = {t[0]: t for t in rules.TOPICS}
order = [t[0] for t in rules.TOPICS]

# Added lines of the legacy font patch, for the 'varfont' selector.
vf_added = set()
if not a.varfont_patch:   # default: our own compat patch for it carries exactly those added lines
    d = os.path.join(a.out or '', 'compat')
    a.varfont_patch = os.path.join(d, next(f for f in os.listdir(d) if f.endswith('-fonts-variable-instancing-before-10.13.patch')))
for l in open(a.varfont_patch, 'rb').read().splitlines():
    if l.startswith(b'+') and not l.startswith(b'+++'):
        s = l[1:].strip()
        if s: vf_added.add(s)

def block_is_varfont(nl):
    lines = [x.strip() for x in nl if x.strip()]
    return bool(lines) and sum(1 for x in lines if x in vf_added) * 2 > len(lines)

lb, lt = r.ls(a.base), r.ls(a.tip)
changes = r.changed(a.base, a.tip)
assign = {}      # path -> list of (block, topic)  or ('whole', topic)
unassigned = []
for st, path in changes:
    old = r.blob(lb[path][1]) if path in lb else b''
    new = r.blob(lt[path][1]) if path in lt else b''
    whole = is_binary(old) or is_binary(new) or st in ('A', 'D')
    if whole:
        bl = [(0, None, None)]
        lines = None
    else:
        lines, bl = blocks(old, new)
    out = []
    for n, b in enumerate(bl):
        topic = None
        for (t, glob, sel) in rules.RULES:
            if not fnmatch.fnmatch(path, glob): continue
            if sel is None: topic = t
            elif sel == 'varfont':
                if not whole and block_is_varfont(b[2]): topic = t
            elif sel == 'not-varfont':
                if not whole and not block_is_varfont(b[2]): topic = t
            elif n in sel: topic = t
            if topic: break
        if not topic: unassigned.append(f'{path} block {n}')
        out.append((n, b, topic))
    assign[path] = dict(status=st, whole=whole, lines=lines, blocks=out, old=old, new=new)
if unassigned:
    print('UNASSIGNED:\n  ' + '\n  '.join(unassigned)); sys.exit(2)

# Per topic: which paths it touches
by_topic = {t: [] for t in order}
for path, info in assign.items():
    for n, b, t in info['blocks']:
        if path not in by_topic[t]: by_topic[t].append(path)

def content_after(path, upto_index):
    """File content after applying all topics with order index <= upto_index. None = file absent."""
    info = assign[path]
    done = set(order[:upto_index + 1])
    if info['whole']:
        t = info['blocks'][0][2]
        if t in done: return None if info['status'] == 'D' else info['new']
        return None if info['status'] == 'A' else info['old']
    chosen = []
    for n, b, t in info['blocks']:
        i1, i2, nl = b
        if t in done:
            chosen.append(b)
        else:
            for (st_topic, stage) in rules.STAGES.get((path, n), []):
                if st_topic in done:
                    chosen.append((i1, i2, staged(nl, stage)))
                    break
    return splice(info['lines'], chosen)

def staged(nl, stage):
    """The new lines an earlier topic takes from a block that belongs to a later one."""
    if isinstance(stage, str):                      # prefix up to (not including) a marker line
        cut = next(k for k, x in enumerate(nl) if x.lstrip().startswith(stage.encode()))
        return nl[:cut]
    if isinstance(stage, tuple) and stage[0] == 'drop':          # all lines but those matching
        pats = [re.compile(x.encode()) for x in stage[1]]
        return [x for x in nl if not any(p.search(x) for p in pats)]
    if isinstance(stage, tuple) and stage[0] == 'drop-range':    # all lines but one start..end run
        st = next(k for k, x in enumerate(nl) if re.search(stage[1].encode(), x))
        en = next(k for k, x in enumerate(nl) if k >= st and re.search(stage[2].encode(), x))
        return nl[:st] + nl[en + 1:]
    return [x.encode() for x in stage]              # explicit lines


def header(tid):
    p = os.path.join(a.headers, tid + '.txt') if a.headers else ''
    if p and os.path.exists(p):
        return open(p).read().strip() + '\n'
    kind, slug = topics[tid][1], topics[tid][2]
    d = os.path.join(a.out or '', kind)
    for f in (sorted(os.listdir(d)) if a.out and os.path.isdir(d) else []):
        if f.endswith('-' + slug + '.patch'):
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
            import serieslib
            info = serieslib.header_info(open(os.path.join(d, f), encoding='utf-8').read())
            return info['subject'] + '\n\n' + info['body']
    return f'{slug}\n\nHEADER MISSING\n'

idx = tempfile.mktemp(prefix='omb-idx-')
env = dict(os.environ, GIT_INDEX_FILE=idx,
           GIT_AUTHOR_NAME='omb patch series', GIT_AUTHOR_EMAIL='noreply@omb.invalid',
           GIT_COMMITTER_NAME='omb patch series', GIT_COMMITTER_EMAIL='noreply@omb.invalid',
           GIT_AUTHOR_DATE='2026-12-14T02:07:33Z', GIT_COMMITTER_DATE='2026-12-14T02:07:33Z')
r.git('read-tree', a.base, env=env)
parent = r.git('rev-parse', a.base + '^{commit}').decode().strip()
commits = []
for k, tid in enumerate(order):
    paths = by_topic[tid]
    if not paths:
        print(f'note: topic {tid} has no blocks'); continue
    info_lines = []
    for path in paths:
        c = content_after(path, k)
        mode = (lt.get(path) or lb.get(path))[0]
        if c is None:
            info_lines.append(f'0 {"0"*40}\t{path}')
        else:
            sha = r.git('hash-object', '-w', '--stdin', input=c).decode().strip()
            info_lines.append(f'{mode} {sha}\t{path}')
    r.git('update-index', '--index-info', input=('\n'.join(info_lines) + '\n').encode(), env=env)
    tree = r.git('write-tree', '--missing-ok', env=env).decode().strip()
    commit = r.git('commit-tree', tree, '-p', parent, input=header(tid).encode(), env=env).decode().strip()
    commits.append((tid, commit)); parent = commit
    if topics[tid][1] == 'compat':
        r.git('update-ref', 'refs/heads/omb-compat', commit)
os.unlink(idx)

tip_tree = r.git('rev-parse', a.tip + '^{tree}').decode().strip()
final_tree = r.git('rev-parse', parent + '^{tree}').decode().strip()
print('final tree', final_tree, 'tip tree', tip_tree, 'EQUAL' if final_tree == tip_tree else 'DIFFERENT')
if final_tree != tip_tree:
    print(r.git('diff', '--stat', parent, a.tip).decode()); sys.exit(3)
r.git('update-ref', 'refs/heads/omb-import', parent)

# Report
rep = []
for tid in order:
    files = by_topic[tid]
    nblocks = sum(1 for p in files for n, b, t in assign[p]['blocks'] if t == tid)
    rep.append(f'{tid:14s} {topics[tid][1]:9s} files={len(files):3d} blocks={nblocks:4d}  {topics[tid][2]}')
print('\n'.join(rep))
if a.report:
    with open(a.report, 'w') as f:
        for tid in order:
            f.write(f'## {tid} {topics[tid][1]} {topics[tid][2]}\n')
            for p in by_topic[tid]:
                ns = [str(n) for n, b, t in assign[p]['blocks'] if t == tid]
                f.write(f'  {p}  blocks {",".join(ns)}{" (whole file)" if assign[p]["whole"] else ""}\n')
if a.dry or not a.out: sys.exit(0)

os.makedirs(os.path.join(a.out, 'compat'), exist_ok=True)
os.makedirs(os.path.join(a.out, 'excluded'), exist_ok=True)
for d in ('compat', 'excluded'):
    for f in os.listdir(os.path.join(a.out, d)):
        if f.endswith('.patch') or f in ('MANIFEST', 'series'): os.unlink(os.path.join(a.out, d, f))
num = {'compat': 0, 'excluded': 0}
series = {'compat': [], 'excluded': []}
manifest = []
for tid, commit in commits:
    kind = topics[tid][1]
    if kind == 'manifest':
        for p in by_topic[tid]:
            mode, sha = lt[p]
            size = r.git('cat-file', '-s', sha).decode().strip()
            manifest.append(f'{mode} {sha} {size:>8s} {topics[tid][2]} {p}')
        continue
    pos = [t[0] for t in rules.TOPICS if t[1] == kind].index(tid) + 1
    name = f'{pos:04d}-{topics[tid][2]}.patch'
    patch = r.git('-c', f'core.attributesFile={ATTR}', 'format-patch', '-1', commit, '--stdout', '--no-signature', '--zero-commit', '--full-index',
                  '--no-renames', '--stat=100', '--stat-graph-width=20', '--no-numbered')
    open(os.path.join(a.out, kind, name), 'wb').write(patch)
    series[kind].append(f'{kind}/{name}')
with open(os.path.join(a.out, 'excluded', 'MANIFEST'), 'w') as f:
    f.write('# Whole files in Momiji\'s tag that our series does not carry: mode, git blob id, size, group, path.\n')
    f.write('# tools/prove-series.py checks that Momiji\'s tree has exactly these blobs at these paths.\n')
    f.write('\n'.join(manifest) + '\n')
with open(os.path.join(a.out, 'excluded', 'series'), 'w') as f:
    f.write('# Momiji changes we do not carry, applied after ../series compat/ entries only by the proof.\n')
    f.write('\n'.join(x.split('/', 1)[1] for x in series['excluded']) + '\n')
print('\n'.join(series['compat']))
if a.series:
    lines = open(a.series).read().split('\n')
    first = next(k for k, l in enumerate(lines) if l.startswith('compat/'))
    rest = [l for l in lines if not l.startswith('compat/')]
    rest[first:first] = series['compat']
    open(a.series, 'w').write('\n'.join(rest))
    print(f'rewrote the compat/ entries of {a.series}')
