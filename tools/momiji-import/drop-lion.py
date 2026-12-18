#!/usr/bin/env python3
"""Drop the code that only serves OS X 10.7 and 10.8 from compat/ (one command).

    tools/momiji-import/drop-lion.py --git DIR

DIR: a git directory with the Mozilla and Momiji tags named in patches/UPSTREAM (tools/prove-series.py --fetch
makes one). The script
  1. sets DROP_LION = True in rules.py (the blocks are listed there),
  2. regenerates patches/compat/ and patches/excluded/ (the dropped code becomes
     excluded/0012-code-only-for-os-x-10.7-10.8.patch; compat/0014, the printer list, empties and goes),
     with the headers of the patches that change rewritten below,
  3. rewrites the compat/ lines of patches/series and the parts of docs/DIFFERENCES.md that describe the code,
  4. runs tools/prove-series.py.
Review `git diff`, build, and commit. Every text replacement below must match, or the script stops before
writing anything.
"""
import argparse, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import serieslib as sl

# (patch slug, [(old text, new text), ...]) applied to that patch's current header.
HEADER_EDITS = {
    'media-videotoolbox-runtime-linking-and-vda': [
        ('Video decoding: VideoToolbox linked at run time, and VDA on 10.7', 'Video decoding: VideoToolbox linked at run time'),
        ('  (10.13+), and restores the VideoDecodeAcceleration (VDA) H.264 decoder,\n'
         '  used only when VideoToolbox is missing (10.7).', '  (10.13+).'),
        ('  VDA decoder (AppleVDA* files, about 1,000 lines): 10.7 only.\n', ''),
        ('  Mozilla removed the VDA decoder in bug 1287370 (Firefox 50) and the run-\n  time linkers later',
         '  The 10.7-only VDA decoder Momiji also restores is not carried\n  (excluded/0012). Mozilla removed the run-time linkers'),
        ('  The VDA path is reachable only on 10.7.\n', ''),
    ],
    'build-old-macos-deployment-target': [
        ('error into a warning, lets the vendored cc crate default to 10.7, and', 'error into a warning, and'),
    ],
    'runtime-locks-threads-files-old-macos': [
        (' initialisations old toolchains rejected, and handles Lion\'s\n  realloc(NULL) zone call.', ' initialisations old toolchains rejected.'),
        ('  Launch Services whether a file is an application. Objective-C\n'
         '  dictionary subscripts are written as objectForKey: (Lion\'s Foundation\n'
         '  lacks subscripting). The code-signing flag key is looked up at run time.',
         '  Launch Services whether a file is an application. The code-signing flag\n  key is looked up at run time.'),
        ('  10.7 only: the zone realloc and subscript rewrites. 10.9 and older:', '  10.9 and older:'),
    ],
    'accessibility-old-macos': [
        ('  actions only on 10.13 and later, Objective-C subscripts written as\n  method calls, older NSAccessibility calls.',
         '  actions only on 10.13 and later, older NSAccessibility calls.'),
    ],
    'app-startup-launch-services-old-macos': [
        (' hanging when process info cannot be read, and rewrites Objective-C\n'
         '  subscripts in the remote server, WebAuthn and Entra SSO code.',
         ' hanging when process info cannot be read.'),
    ],
    'updater-old-macos': [
        ('What: NSTask, NSWorkspace and nib-loading fallbacks in the updater,', 'What: NSTask and NSWorkspace fallbacks in the updater,'),
    ],
}
LION_HEADER = """Not carried: code that only serves OS X 10.7 and 10.8

Excluded: The parts of Momiji's old-macOS work that only run on OS X 10.7
  and 10.8: the VideoDecodeAcceleration (VDA) H.264 decoder (used only
  where VideoToolbox is missing), the printer list through cupsGetDests,
  Lion's realloc(NULL) zone fix, nib loading before 10.8 in the updater, the
  cc crate's 10.7 floor, and Objective-C dictionary and array subscripts
  rewritten as method calls (Lion's Foundation lacks subscripting; each
  block checked mechanically to be a pure rewrite). Our builds target 10.9
  (Info.plist says so), so none of it could run.
Kept in compat on purpose: 10.7 and 10.8 branches interleaved with code newer
  systems run (IPC fallbacks in compat/0006, GL workarounds in 0009,
  OnLion/OnMountainLion branches in 0012 and 0013).
Origin: Momiji commit 2f997ded7351. Mozilla removed the VDA decoder in bug
  1287370 (Firefox 50).
"""


def run(cmd, **kw):
    print('+', ' '.join(cmd))
    return subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--git', required=True)
    a = ap.parse_args()
    up = dict(l.strip().split('=', 1) for l in open(os.path.join(sl.PATCHES, 'UPSTREAM')) if '=' in l and not l.startswith('#'))
    rules_py = os.path.join(HERE, 'rules.py')
    rules_text = open(rules_py).read()
    if 'DROP_LION = True' in rules_text:
        sys.exit('rules.py already has DROP_LION = True')
    # Headers first, so a mismatch stops before anything is written.
    hdir = tempfile.mkdtemp(prefix='omb-lion-headers-')
    sys.path.insert(0, HERE)
    import rules
    for slug, edits in HEADER_EDITS.items():
        tid = next(t[0] for t in rules.TOPICS if t[2] == slug)
        f = next(f for f in os.listdir(os.path.join(sl.PATCHES, 'compat')) if f.endswith('-' + slug + '.patch'))
        info = sl.header_info(open(os.path.join(sl.PATCHES, 'compat', f), encoding='utf-8').read())
        text = info['subject'] + '\n\n' + info['body']
        for old, new in edits:
            if old not in text:
                sys.exit(f'{f}: header text not found, update HEADER_EDITS: {old[:60]!r}')
            text = text.replace(old, new)
        open(os.path.join(hdir, tid + '.txt'), 'w').write(text)
    open(os.path.join(hdir, 'x-lion.txt'), 'w').write(LION_HEADER)
    diff_md = os.path.join(REPO, 'docs', 'DIFFERENCES.md')
    doc = open(diff_md, encoding='utf-8').read()
    doc_edits = [
        ('These 22 patches make it build for', 'These 21 patches make it build for'),
        ('| 0014-printing-cups-10.7-10.8 | Printer list through older CUPS calls | 10.7-10.8 | no |\n', ''),
        ('| 0017-media-videotoolbox-runtime-linking-and-vda | VideoToolbox, CoreMedia and CoreVideo loaded at run time; VDA decoder for 10.7 | all | yes |',
         '| 0017-media-videotoolbox-runtime-linking-and-vda | VideoToolbox, CoreMedia and CoreVideo loaded at run time | all | yes |'),
        ('| excluded/0006-crashreporter-old-macos.patch | Crash reporter compatibility | The crash reporter is not built |\n',
         '| excluded/0006-crashreporter-old-macos.patch | Crash reporter compatibility | The crash reporter is not built |\n'
         '| excluded/0012-code-only-for-os-x-10.7-10.8.patch | The VDA video decoder, the old printer list, Lion and Mountain Lion fixes, Objective-C subscript rewrites | Our builds target 10.9, so this code could never run (section 3) |\n'),
    ]
    for old, new in doc_edits:
        if old not in doc:
            sys.exit(f'docs/DIFFERENCES.md: text not found, update doc_edits: {old[:60]!r}')
        doc = doc.replace(old, new)
    start = doc.index('## 3. Code that serves only 10.7 and 10.8')
    doc = doc[:start] + """## 3. Code for OS X 10.7 and 10.8

Our builds target 10.9. The parts of Momiji's work that could only run on 10.7 and 10.8 are not carried
(`excluded/0012-code-only-for-os-x-10.7-10.8.patch`): the VDA video decoder, the printer list through older CUPS
calls, Lion's realloc fix, the updater's pre-10.8 nib loading, the cc crate's 10.7 floor, and the Objective-C
subscript rewrites. Still in the series, because they sit inside code newer systems run: the 10.7 process-launch
fallbacks (compat 0006), the Lion and Mountain Lion OpenGL and WebGL workarounds (0009), the version branches in
the theme and window code (0012, 0013), and the run-time sandbox switch for 10.7 and 10.8 (hardening/sandbox-02).
"""
    # Write: rules flag, patches, series, doc.
    open(rules_py, 'w').write(rules_text.replace('DROP_LION = False', 'DROP_LION = True'))
    try:
        run([sys.executable, '-I', os.path.join(HERE, 'gen.py'), '--git', a.git, '--base', up['MOZILLA_TAG'],
             '--tip', up['MOMIJI_TAG'], '--out', sl.PATCHES, '--headers', hdir,
             '--series', os.path.join(sl.PATCHES, 'series')])
    except subprocess.CalledProcessError:
        open(rules_py, 'w').write(rules_text)
        sys.exit('gen.py failed; rules.py restored, patches/ may be partly rewritten: git checkout patches/')
    open(diff_md, 'w', encoding='utf-8').write(doc)
    r = subprocess.run([sys.executable, '-I', os.path.join(REPO, 'tools', 'prove-series.py'), '--git', a.git])
    sys.exit(r.returncode)


if __name__ == '__main__':
    main()
