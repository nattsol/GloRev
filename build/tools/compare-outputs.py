#!/usr/bin/env python3
"""Compare two builds' out/ folders in minutes (diffoscope on XUL takes hours): the zips, every file in them, the
entries of omni.ja, the unstripped binaries and BUILDINFO.txt. For each differing file it counts how often each build's
own folder appears in it, the usual cause of a difference between two builds of one commit.

    build/tools/compare-outputs.py <a>/out <b>/out <a's OMB_INNER> <b's OMB_INNER>

Last line: VERDICT. Exit 0 when the zips are byte-identical, 1 when they differ. For the bytes of a difference, run
build/tools/compare-builds.sh (diffoscope) on that file."""
import hashlib, os, subprocess, sys, tempfile, zipfile
a_out, b_out, a_in, b_in = sys.argv[1:5]

def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()

def tree(d):
    out = {}
    for root, _, names in os.walk(d):
        for n in names:
            p = os.path.join(root, n)
            if os.path.isfile(p) and not os.path.islink(p):
                out[os.path.relpath(p, d)] = p
    return out

def count(p, s):
    return open(p, 'rb').read().count(s.encode())

ok = True
zips = sorted(z for z in os.listdir(a_out) if z.endswith('.zip'))
print('zips: %d' % len(zips))
for z in zips:
    ha, hb = sha(os.path.join(a_out, z)), sha(os.path.join(b_out, z))
    print('== %s\n  a %s\n  b %s\n  %s' % (z, ha, hb, 'IDENTICAL' if ha == hb else 'DIFFER'))
    if ha == hb:
        continue
    ok = False
    with tempfile.TemporaryDirectory() as t:
        for s, o in (('a', a_out), ('b', b_out)):
            zipfile.ZipFile(os.path.join(o, z)).extractall(os.path.join(t, s))
        ta, tb = tree(os.path.join(t, 'a')), tree(os.path.join(t, 'b'))
        only = sorted(set(ta) ^ set(tb))
        diff = sorted(k for k in set(ta) & set(tb) if sha(ta[k]) != sha(tb[k]))
        print('  files %d / %d, only in one %d, differ %d' % (len(ta), len(tb), len(only), len(diff)))
        for k in only:
            print('  ONLY ' + k)
        for k in diff:
            print('  DIFF %s: a has %r %d times, b has %r %d times' % (k, a_in, count(ta[k], a_in + '/'), b_in, count(tb[k], b_in + '/')))
            if k.endswith('omni.ja'):
                for s, p in (('a', ta[k]), ('b', tb[k])):
                    subprocess.run(['unzip', '-q', '-o', p, '-d', os.path.join(t, 'omni-' + s)], capture_output=True)
                oa, ob = tree(os.path.join(t, 'omni-a')), tree(os.path.join(t, 'omni-b'))
                for e in sorted(set(oa) | set(ob)):
                    if e not in oa or e not in ob or sha(oa[e]) != sha(ob[e]):
                        print('    omni entry differs: %s (a has %r %d, b has %r %d)' % (e, a_in, count(oa[e], a_in) if e in oa else -1, b_in, count(ob[e], b_in) if e in ob else -1))
print('== unstripped')
for n in sorted(os.listdir(os.path.join(a_out, 'unstripped'))):
    pa, pb = os.path.join(a_out, 'unstripped', n), os.path.join(b_out, 'unstripped', n)
    same = os.path.exists(pb) and sha(pa) == sha(pb)
    print('  %s %s' % ('same' if same else 'DIFF', n) + ('' if same else ' (a %r %d, b %r %d)' % (a_in, count(pa, a_in + '/'), b_in, count(pb, b_in + '/') if os.path.exists(pb) else -1)))
print('== BUILDINFO')
ba, bb = open(os.path.join(a_out, 'BUILDINFO.txt')).read(), open(os.path.join(b_out, 'BUILDINFO.txt')).read()
print('  identical' if ba == bb else '  differ:\n' + '\n'.join('    a: ' + x for x in set(ba.splitlines()) - set(bb.splitlines())) + '\n' + '\n'.join('    b: ' + x for x in set(bb.splitlines()) - set(ba.splitlines())))
print('VERDICT: ' + ('the zips are byte-identical' if ok else 'the zips differ'))
sys.exit(0 if ok else 1)
