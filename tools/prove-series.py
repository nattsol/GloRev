#!/usr/bin/env python3
"""Prove what our patch series is, mechanically.

    tools/prove-series.py --git DIR [--fetch] [--tarball FILE] [--src DIR]

Checks, each printed as PASS or FAIL; exit 0 only when every check passes:

 1. headers   every patch the series lists exists and opens with a full header (what, why, OS range, origin,
              security, how to test); every file in compat/ and ours/ is in the series; every patch in excluded/
              has its reason and origin and is listed in excluded/series.
 2. momiji    Mozilla's tag + the compat/ patches + the excluded/ patches + the whole files in excluded/MANIFEST
              gives exactly Momiji's tag, tree for tree. So the only ways our compat/ set differs from Momiji are
              the documented exclusions. Once the series has been carried to a later Mozilla release (UPSTREAM's
              MOMIJI_BASE differs from MOZILLA_TAG), this holds at the commit MOMIJI_ANCHOR names, where it is run
              (SKIP here); each carry since is proved by release/carry.py's audit in that release's draft.
 3. applies   the whole series (compat/, ours/, hardening/) applies in order to Mozilla's tag with no fuzz.
 4. tarball   (with --tarball) every file the series touches is byte-identical in Mozilla's signed source tarball
              and in Mozilla's git tag, so step 3 holds for the tarball too. Check the tarball's signature first
              (build/build.sh does).
 5. docs      docs/DIFFERENCES.md names every patch in ours/, hardening/ and excluded/ and every MANIFEST group.
 6. branding  (with --src, an unpacked Mozilla tree) brand/render.py renders from brand/brand.conf.

--git is a git directory holding both tags (a blobless clone is enough: git clone --bare --filter=blob:none).
--fetch creates or updates it from the repositories named in patches/UPSTREAM.
"""
import argparse, os, re, subprocess, sys, tarfile, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import serieslib as sl

ok_all = True


def report(name, ok, detail=''):
    global ok_all
    ok_all &= ok
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'\n      ' + detail.replace('\n', '\n      ') if detail else ''))


def upstream():
    v = {}
    for line in open(os.path.join(sl.PATCHES, 'UPSTREAM'), encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#'):
            k, _, val = line.partition('=')
            v[k.strip()] = val.strip()
    return v


def fetch(gitdir, up):
    if not os.path.isdir(gitdir):
        subprocess.run(['git', 'init', '-q', '--bare', gitdir], check=True)
    for name, url in (('mozilla', up['MOZILLA_REPO']), ('momiji', up['MOMIJI_REPO'])):
        subprocess.run(['git', '--git-dir', gitdir, 'remote', 'remove', name], capture_output=True)
        subprocess.run(['git', '--git-dir', gitdir, 'remote', 'add', name, url], check=True)
        for k, v in (('promisor', 'true'), ('partialclonefilter', 'blob:none'), ('tagOpt', '--no-tags')):
            subprocess.run(['git', '--git-dir', gitdir, 'config', f'remote.{name}.{k}', v], check=True)
    for remote, tag, depth in (('mozilla', up['MOZILLA_TAG'], '1'), ('momiji', up['MOMIJI_TAG'], up.get('MOMIJI_DEPTH', '40'))):
        subprocess.run(['git', '--git-dir', gitdir, 'fetch', '-q', '--filter=blob:none', f'--depth={depth}', remote,
                        f'+refs/tags/{tag}:refs/tags/{tag}'], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--git', required=True)
    ap.add_argument('--fetch', action='store_true')
    ap.add_argument('--tarball')
    ap.add_argument('--src')
    a = ap.parse_args()
    up = upstream()
    if a.fetch:
        fetch(a.git, up)
    base, tip = up['MOZILLA_TAG'], up['MOMIJI_TAG']
    series = sl.series_entries()
    excluded = sl.excluded_entries()
    texts = {}

    # 1. headers
    problems = []
    for e in series + excluded:
        p = os.path.join(sl.PATCHES, e)
        if not os.path.isfile(p):
            problems.append(f'{e}: listed but missing'); continue
        texts[e] = open(p, encoding='utf-8', errors='surrogateescape').read()
        fields = sl.EXCLUDED_FIELDS if e.startswith('excluded/') else sl.FIELDS
        miss = sl.missing_fields(texts[e], fields)
        if miss:
            problems.append(f'{e}: header lacks {", ".join(miss)}')
        if not sl.header_info(texts[e])['subject']:
            problems.append(f'{e}: no Subject line')
    for d in ('compat', 'ours'):
        dd = os.path.join(sl.PATCHES, d)
        for f in sorted(os.listdir(dd)) if os.path.isdir(dd) else []:
            if f.endswith('.patch') and f'{d}/{f}' not in series:
                problems.append(f'{d}/{f}: not in patches/series')
    for f in sorted(os.listdir(os.path.join(sl.PATCHES, 'excluded'))):
        if f.endswith('.patch') and f'excluded/{f}' not in excluded:
            problems.append(f'excluded/{f}: not in excluded/series')
    report('headers', not problems, '\n'.join(problems) or
           f'{len(series)} series patches and {len(excluded)} excluded patches carry full headers')

    g = sl.Git(a.git)
    try:
        for t in (base, tip):
            if g.run('rev-parse', '-q', '--verify', f'refs/tags/{t}', check=False).returncode:
                report('momiji', False, f'tag {t} is not in {a.git} (use --fetch)')
                return

        # 2. Mozilla + compat + excluded + manifest == Momiji (only on the release the import was made against)
        anchor_base = up.get('MOMIJI_BASE', base)
        if anchor_base != base:
            print(f'SKIP  momiji\n      the series was carried from {anchor_base} to {base}; the Momiji equality is proved '
                  f'at repository commit {up.get("MOMIJI_ANCHOR", "?")} (run this tool there), and each carry since by '
                  f'the carry audit in its release draft')
        g.read_tree(base)
        failed = None
        compat = [e for e in series if e.startswith('compat/')]
        for e in (compat + excluded if anchor_base == base else []):
            ok, err = g.apply_cached(texts[e].encode('utf-8', 'surrogateescape'))
            if not ok:
                failed = f'{e} does not apply: {err}'; break
        if anchor_base != base:
            pass
        elif not failed:
            man = sl.manifest()
            info = ''.join(f'{mode} {blob}\t{path}\n' for mode, blob, path in man)
            g.run('update-index', '--add', '--index-info', input=info.encode())
            tree = g.write_tree()
            tip_tree = g.out('rev-parse', f'{tip}^{{tree}}')
            if tree == tip_tree:
                report('momiji', True, f'{base} + {len(compat)} compat + {len(excluded)} excluded patches + '
                       f'{len(man)} manifest files = {tip} (tree {tip_tree[:12]})')
            else:
                diff = g.out('diff-tree', '-r', '--name-status', '--no-renames', tree, tip_tree)
                report('momiji', False, 'differs from Momiji in:\n' + diff[:4000])
        else:
            report('momiji', False, failed)

        # 3. the full series applies to Mozilla's tag
        g.read_tree(base)
        failed = None
        for e in series:
            ok, err = g.apply_cached(texts[e].encode('utf-8', 'surrogateescape'))
            if not ok:
                failed = f'{e}: {err}'; break
        report('applies', failed is None, failed or f'all {len(series)} patches apply in order to {base}, no fuzz')

        # 4. tarball
        if a.tarball:
            touched = set()
            for e in series:
                touched.update(sl.touched_paths(texts[e]))
            ls = {}
            out = g.run('ls-tree', '-r', '-z', '--full-tree', base).stdout
            for ent in out.split(b'\0'):
                if ent:
                    meta, path = ent.split(b'\t', 1)
                    ls[path.decode()] = meta.split()[2].decode()
            seen, bad = set(), []
            with tarfile.open(a.tarball, 'r|*') as tf:
                for m in tf:
                    path = m.name.split('/', 1)[1] if '/' in m.name else m.name
                    if path in touched and m.isfile():
                        data = tf.extractfile(m).read()
                        blob = subprocess.run(['git', 'hash-object', '--stdin'], input=data,
                                              capture_output=True).stdout.decode().strip()
                        seen.add(path)
                        if ls.get(path) != blob:
                            bad.append(f'{path}: tarball {blob[:12]} != tag {str(ls.get(path))[:12]}')
            absent = sorted(p for p in touched if p in ls and p not in seen)
            new = sorted(p for p in touched if p not in ls and p in seen)
            bad += [f'{p}: in the tag, missing from the tarball' for p in absent]
            bad += [f'{p}: created by the series but already in the tarball' for p in new]
            report('tarball', not bad, '\n'.join(bad) or
                   f'{len(seen)} files the series touches are identical in the tarball and {base}')

        # 5. docs
        doc = os.path.join(sl.REPO, 'docs', 'DIFFERENCES.md')
        text = open(doc, encoding='utf-8').read() if os.path.exists(doc) else ''
        need = [e for e in series if not e.startswith('compat/')] + excluded
        need += sorted({line.split(None, 4)[3] for line in open(os.path.join(sl.PATCHES, 'excluded', 'MANIFEST'))
                        if line.strip() and not line.startswith('#')})
        missing = [n for n in need if os.path.basename(n) not in text]
        report('docs', bool(text) and not missing,
               ('docs/DIFFERENCES.md does not name: ' + ', '.join(missing)) if missing else
               f'docs/DIFFERENCES.md names all {len(need)} additions and exclusions')
    finally:
        g.close()

    # 6. branding renders
    if a.src:
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([sys.executable, os.path.join(sl.REPO, 'brand', 'render.py'), '--src', a.src,
                                '--out', t], capture_output=True, text=True)
            report('branding', r.returncode == 0, (r.stdout + r.stderr).strip())

    print('ALL PASS' if ok_all else 'SOME CHECKS FAILED')
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
