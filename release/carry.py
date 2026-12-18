"""Pre-carried patch series: patches-next/ and the carry audit. Used by release/release.py (phase series) and
tools/carry-recheck.py.

patches-next/ holds the whole series re-made against a newer Mozilla commit on the same ESR branch, carried ahead of
the release that will contain that commit, plus a CARRY file:

    LINE=153                      the ESR line
    ONTO=<40-hex commit>          the Mozilla commit the set was carried onto (on the esr<LINE> branch)
    FROM=FIREFOX_153_9_0esr_RELEASE   the tag patches/ was made against
    CONFLICTS=<path> <path> ...   the files whose hunks had to be resolved by hand (the only files allowed to change)
    NEW=<entry> <entry> ...       patches only the carried series has, because they fix Mozilla code that exists only
                                  after the release patches/ was made against (each touches only CONFLICTS files)

When patches/ no longer applies strictly to a new release, release.py tries patches-next/ on the same verified source.
It is adopted only when every patch applies with no fuzz, every header is complete, the series lists the same patches
in the same order (apart from the NEW patches, which only the carried series lists), and the audit shows that what
the patches add and remove changed only in the CONFLICTS files.
"""
import difflib, os, re, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def read_carry(d):
    p = os.path.join(d, 'CARRY')
    if not os.path.exists(p):
        return None
    out = {}
    for l in open(p, encoding='utf-8'):
        l = l.strip()
        if l and not l.startswith('#') and '=' in l:
            k, v = l.split('=', 1)
            out[k.strip()] = v.strip()
    out['CONFLICTS'] = out.get('CONFLICTS', '').split()
    out['NEW'] = out.get('NEW', '').split()
    return out


def entries(d):
    return [l.strip() for l in open(os.path.join(d, 'series'), encoding='utf-8') if l.strip() and not l.startswith('#')]


def header(text):
    m = re.search(r'(?m)^diff --git ', text)
    head = text[:m.start()] if m else text
    sep = re.search(r'(?m)^---\n', head)
    return head[:sep.start()] if sep else head


def substance(text):
    """{path: (the lines the patch removes and adds, in order; (before blob, after blob); binary)}: what a patch does,
    without line numbers or context, which a carry re-makes for every file."""
    out, cur = {}, None
    for l in text.split('\n'):
        m = re.match(r'diff --git a/(\S+) b/(\S+)$', l)
        if m:
            cur = m.group(2)
            out[cur] = ([], None, False)
            continue
        if cur is None or l.startswith(('+++ ', '--- ')):
            continue
        lines, idx, binary = out[cur]
        m = re.match(r'index ([0-9a-f]+)\.\.([0-9a-f]+)', l)
        if m:
            out[cur] = (lines, (m.group(1)[:7], m.group(2)[:7]), binary)
        elif l.startswith(('new file mode', 'deleted file mode', 'old mode', 'new mode', 'rename ', 'copy ')):
            lines.append('#' + l)
        elif l.startswith('GIT binary patch') or l.startswith('Binary files '):
            out[cur] = (lines, idx, True)
        elif l.startswith(('+', '-')) and not l.startswith(('+++', '---')):
            lines.append(l)
    return out


def same(a, b):
    """Does one file's change do the same thing in both patches? A binary-form hunk (git writes one for some text
    files) is compared by its before and after blobs, which name the exact file contents."""
    if a is None or b is None:
        return a is b
    if a[2] or b[2]:
        return a[1] is not None and a[1] == b[1]
    return a[0] == b[0]


def audit(old_dir, new_dir, conflicts, missing_fields=None):
    """(ok, problems, markdown report). conflicts: the files the previous series failed on."""
    problems, rows, details = [], [], []
    oe, ne = entries(old_dir), entries(new_dir)
    added = (read_carry(new_dir) or {}).get('NEW', [])
    for e in added:
        if e in oe:
            problems.append(f'{e} is listed as NEW in CARRY but patches/ has it too')
        elif e not in ne:
            problems.append(f'{e} is listed as NEW in CARRY but the carried series does not list it')
    core = [e for e in ne if e not in added or e in oe]
    if oe != core:
        problems.append('the series lists different patches: only before ' + ', '.join(sorted(set(oe) - set(core)) or ['-'])
                        + '; only after ' + ', '.join(sorted(set(core) - set(oe)) or ['-'])
                        + ('; or a different order' if set(oe) == set(core) else ''))
    changed_all = set()
    for e in ne:
        new = open(os.path.join(new_dir, e), encoding='utf-8', errors='surrogateescape').read()
        if missing_fields:
            miss = missing_fields(new)
            if miss:
                problems.append(f'{e}: header lacks {", ".join(miss)}')
        if e not in oe:
            touched = sorted(substance(new))
            outside = [p for p in touched if p not in conflicts]
            if e in added and not outside:
                rows.append(f'| {e} | new patch (CARRY NEW), only for code Mozilla changed after the previous release: '
                            f'{", ".join(touched)} | {len(touched)} files |')
            elif e in added:
                problems.append(f'{e} (CARRY NEW) touches files that were not in conflict: {", ".join(outside)}')
            else:
                rows.append(f'| {e} | new patch | |')
            continue
        old = open(os.path.join(old_dir, e), encoding='utf-8', errors='surrogateescape').read()
        if header(old) != header(new):
            problems.append(f'{e}: its header changed')
        so, sn = substance(old), substance(new)
        changed = sorted(p for p in set(so) | set(sn) if not same(so.get(p), sn.get(p)))
        changed_all |= set(changed)
        rows.append(f'| {e} | {"unchanged" if not changed else "changed: " + ", ".join(changed)} | '
                    f'{len(so)} files |')
        for p in changed:
            a, b = so.get(p) or ([], None, False), sn.get(p) or ([], None, False)
            d = '\n'.join(difflib.unified_diff(a[0], b[0], f'{e} before: {p}', f'{e} after: {p}', lineterm='', n=2))
            if a[2] or b[2]:
                d += f'\n(binary form: blobs before {a[1]}, after {b[1]})'
            details.append(f'### {e}: {p}\n\nThe lines the patch removes (-) and adds (+), before and after the carry '
                           f'(a diff of those lines; context and line numbers left out):\n\n' + chr(96) * 3 + 'diff\n'
                           + d + '\n' + chr(96) * 3 + '\n')
    outside = sorted(changed_all - set(conflicts))
    if outside:
        problems.append('changed outside the files that were in conflict: ' + ', '.join(outside))
    ok = not problems
    md = ['# Carry audit', '',
          f'Previous series: {old_dir}', f'Carried series: {new_dir}', '',
          'Files in conflict (allowed to change): ' + (', '.join(conflicts) or 'none'), '',
          f'Verdict: {"PASS" if ok else "FAIL"}: ' + (
              f'{len(changed_all)} files changed, all among the files in conflict; every other file\'s hunks add and '
              'remove exactly the same lines as before.' if ok else '; '.join(problems)), '',
          '| Patch | What changed | Files it touches |', '|:--|:--|:--|'] + rows + [''] + details
    return ok, problems, '\n'.join(md) + '\n'


def adopt(next_dir, patches_dir):
    """Copy the carried series over patches/ (the files the series lists, and series itself). Other files in patches/
    (excluded/, UPSTREAM, mozconfig fragments) stay."""
    for e in entries(next_dir):
        dst = os.path.join(patches_dir, e)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(next_dir, e), dst)
    shutil.copy2(os.path.join(next_dir, 'series'), os.path.join(patches_dir, 'series'))
