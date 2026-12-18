#!/usr/bin/env python3
"""Write the browser's branding folder from brand/brand.conf.

    brand/render.py --src SOURCE_TREE [--out DIR] [--check]

Writes SOURCE_TREE/browser/branding/omb (or --out DIR): the text files from brand/template/ with every @KEY@
replaced from brand/brand.conf, and the art. Art comes from brand/art/ when a file is there; otherwise the two
wordmarks are drawn as text from BRAND_SHORT, and the remaining images are copied from Mozilla's generic
browser/branding/unofficial in SOURCE_TREE (a plain blue sphere, MPL, made for builds without official branding).

Then the pictures inside the app: every file listed in brand/screens.tsv (Mozilla's fox, Kit and Firefox-logo
pictures on built-in screens) is replaced in SOURCE_TREE by ours from brand/screens/ at the same path. A listed file
that is not in SOURCE_TREE is named on stderr and left out (Mozilla moved or removed it: rerun brand/art/src/make.py
--moz on the new tree). With --out, SOURCE_TREE is only read: the replacements are counted, not written.
--check compares instead of writing and exits 1 on any difference.

Refuses names that carry Mozilla's marks, a bundle ID under org.mozilla, and Mozilla as vendor.
Python standard library only.
"""
import argparse, os, re, shlex, shutil, sys, filecmp, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REQUIRED = ['BRAND_NAME', 'BRAND_SHORT', 'BUNDLE_ID', 'VENDOR']
OUR_KEYS = ('BRAND_', 'BUNDLE_', 'VENDOR', 'APP_NAME', 'PROFILE_DIR', 'HOMEPAGE_URL', 'GH_', 'UPDATE_PAGE_URL')
MARKS = re.compile(r'firefox|mozilla|thunderbird|nightly|iceweasel', re.I)

# Every image the macOS build reads from the branding folder (moz.build, content/jar.mn, browser/app/Makefile.in
# and the DMG packager). Paths are relative to the branding folder.
ART = ['firefox.icns', 'document.icns', 'disk.icns', 'background.png', 'dsstore',
       'default16.png', 'default22.png', 'default24.png', 'default32.png', 'default48.png', 'default64.png',
       'default128.png', 'default256.png', 'document.ico',
       'content/about.png', 'content/about-logo.png', 'content/about-logo@2x.png', 'content/about-logo.svg',
       'content/about-logo-private.png', 'content/about-logo-private@2x.png',
       'content/about-wordmark.svg', 'content/firefox-wordmark.svg', 'content/document_pdf.svg']
WORDMARKS = ['content/about-wordmark.svg', 'content/firefox-wordmark.svg']
# Placeholder images taken from a different unofficial file because the original carries a name in its pixels.
TEXT_FREE = {'content/about.png': 'content/about-logo.png'}


def read_env(path):
    env = {}
    for n, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        m = re.match(r'([A-Z_][A-Z0-9_]*)=(.*)$', line)
        if not m:
            sys.exit(f'{path}:{n}: not KEY=value: {line}')
        parts = shlex.split(m.group(2), comments=True)
        env[m.group(1)] = parts[0] if parts else ''
    return env


def check_env(env):
    errors = [f'{k} missing' for k in REQUIRED if not env.get(k)]
    if errors:
        return errors
    for k in ('BRAND_NAME', 'BRAND_SHORT', 'VENDOR', 'BUNDLE_ID', 'APP_NAME', 'PROFILE_DIR'):
        if env.get(k) and MARKS.search(env[k]):
            errors.append(f'{k}={env[k]!r} carries a Mozilla mark')
    if ' ' in env['BRAND_SHORT'] or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', env['BRAND_SHORT']):
        errors.append('BRAND_SHORT must be letters, digits, dots or hyphens (it names the .app and is used unquoted)')
    if not re.fullmatch(r'[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+', env['BUNDLE_ID']):
        errors.append(f'BUNDLE_ID={env["BUNDLE_ID"]!r} is not reverse-DNS (a.b.c)')
    if env['BUNDLE_ID'].lower().startswith('org.mozilla'):
        errors.append('BUNDLE_ID may not be under org.mozilla')
    if env['VENDOR'].strip().lower() == 'mozilla':
        errors.append('VENDOR may not be Mozilla')
    return errors


def values(env):
    v = dict(env)
    v.setdefault('APP_NAME', env['BRAND_SHORT'].lower().replace(' ', '-'))
    v.setdefault('PROFILE_DIR', env['BRAND_SHORT'])
    v.setdefault('HOMEPAGE_URL', '')
    v.setdefault('GH_OWNER', ''); v.setdefault('GH_REPO', '')
    # Where to download a release by hand: HOMEPAGE_URL if set, else the GitHub releases page.
    if v['HOMEPAGE_URL']:
        v['UPDATE_PAGE_URL'] = v['HOMEPAGE_URL']
    elif v['GH_OWNER'] and v['GH_REPO']:
        v['UPDATE_PAGE_URL'] = f'https://github.com/{v["GH_OWNER"]}/{v["GH_REPO"]}/releases'
    else:
        v['UPDATE_PAGE_URL'] = ''
    v['BUNDLE_LEAF'] = env['BUNDLE_ID'].rsplit('.', 1)[1]
    v['BUNDLE_PREFIX'] = env['BUNDLE_ID'].rsplit('.', 1)[0]
    return v


def wordmark(text):
    # A text wordmark until real art exists. context-fill lets the About window colour it like Mozilla's.
    width = max(60, int(len(text) * 56))
    esc = text.replace('&', '&amp;').replace('<', '&lt;')
    return ('<!-- This Source Code Form is subject to the terms of the Mozilla Public\n'
            '   - License, v. 2.0. If a copy of the MPL was not distributed with this\n'
            '   - file, You can obtain one at http://mozilla.org/MPL/2.0/. -->\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 99">\n'
            f'  <text x="0" y="78" fill="context-fill" font-family="Helvetica Neue, Helvetica, Arial, sans-serif"'
            f' font-size="92" font-weight="600">{esc}</text>\n</svg>\n')


def render(src, out, env_path, art_dir):
    env = read_env(env_path)
    errors = check_env(env)
    if errors:
        sys.exit('brand.conf: ' + '; '.join(errors))
    v = values(env)
    tdir = os.path.join(HERE, 'template')
    for root, _, files in os.walk(tdir):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), tdir)
            text = open(os.path.join(root, f), encoding='utf-8').read()
            text = re.sub(r'@([A-Z_]+)@', lambda m: v[m.group(1)] if m.group(1) in v else m.group(0), text)
            # @AB_CD@ and other Mozilla preprocessor names stay; only our own keys must all have values.
            left = [x for x in re.findall(r'@([A-Z_]+)@', text) if x.startswith(OUR_KEYS)]
            if left:
                sys.exit(f'template/{rel}: no value for {", ".join(sorted(set(left)))}')
            os.makedirs(os.path.dirname(os.path.join(out, rel)), exist_ok=True)
            open(os.path.join(out, rel), 'w', encoding='utf-8').write(text)
    sources = {}
    unofficial = os.path.join(src, 'browser', 'branding', 'unofficial')
    for rel in ART:
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        mine = os.path.join(art_dir, os.path.basename(rel))
        if os.path.isfile(mine):
            shutil.copyfile(mine, dst); sources[rel] = 'brand/art'
        elif rel in WORDMARKS:
            open(dst, 'w', encoding='utf-8').write(wordmark(v['BRAND_SHORT'])); sources[rel] = 'text wordmark'
        elif rel in TEXT_FREE:
            # Mozilla's unofficial about.png has "Nightly" written under the sphere (docs/TRADEMARK.md section 4);
            # the same sphere without words stands in until real art exists.
            shutil.copyfile(os.path.join(unofficial, TEXT_FREE[rel]), dst)
            sources[rel] = f'unofficial placeholder ({TEXT_FREE[rel]}, no text)'
        elif os.path.isfile(os.path.join(unofficial, rel)):
            shutil.copyfile(os.path.join(unofficial, rel), dst); sources[rel] = 'unofficial placeholder'
        else:
            sys.exit(f'no art for {rel}: put it in brand/art/ or pass --src with Mozilla\'s tree')
    with open(os.path.join(out, 'ART-SOURCES.txt'), 'w') as f:
        f.write('# Where each image in this folder came from (brand/render.py).\n')
        for rel in ART:
            f.write(f'{rel}\t{sources[rel]}\n')
    return v


SCREENS_TSV = os.path.join(HERE, 'screens.tsv')
SCREENS_DIR = os.path.join(HERE, 'screens')


def read_screens():
    """Rows of brand/screens.tsv: (Mozilla source path, omni.ja path, what replaces it, sha256 of Mozilla's file)."""
    rows = []
    if os.path.isfile(SCREENS_TSV):
        for line in open(SCREENS_TSV, encoding='utf-8'):
            if line.strip() and not line.startswith('#'):
                f = line.rstrip('\n').split('\t')
                rows.append(f[:4])
    return rows


def screens(src, write, check=False):
    """Put our pictures in place of Mozilla's in the source tree. Returns (replaced, missing, differing)."""
    done, missing, differ = 0, [], []
    for rel, _omni, what, _sha in read_screens():
        if what.startswith('keep'):
            continue
        target = os.path.join(src, rel)
        ours = os.path.join(SCREENS_DIR, rel)
        if not os.path.isfile(ours):
            sys.exit(f'brand/screens.tsv lists {rel} but brand/screens/{rel} is missing')
        if not os.path.isfile(target):
            missing.append(rel)
            continue
        if check:
            if not filecmp.cmp(ours, target, shallow=False):
                differ.append(rel)
            continue
        if write:
            shutil.copyfile(ours, target)
        done += 1
    for rel in missing:
        print(f'brand/screens: {rel} is not in this Mozilla tree; left out', file=sys.stderr)
    return done, missing, differ


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--src', required=True, help="Mozilla source tree (placeholder art is read from it)")
    ap.add_argument('--out', help='branding folder to write (default SRC/browser/branding/omb)')
    ap.add_argument('--conf', '--env', dest='env', default=os.path.join(HERE, 'brand.conf'))
    ap.add_argument('--art', default=os.path.join(HERE, 'art'))
    ap.add_argument('--check', action='store_true', help='compare with --out instead of writing')
    a = ap.parse_args()
    out = a.out or os.path.join(a.src, 'browser', 'branding', 'omb')
    if not a.check:
        if os.path.isdir(out):
            shutil.rmtree(out)
        v = render(a.src, out, a.env, a.art)
        print(f'branding written to {out}: {v["BRAND_NAME"]} ({v["BUNDLE_ID"]}), profile folder {v["PROFILE_DIR"]}')
        n, missing, _ = screens(a.src, write=not a.out)
        verb = 'replaced in' if not a.out else 'would be replaced in (not written: --out given)'
        print(f'{n} of Mozilla\'s pictures {verb} {a.src} from brand/screens'
              + (f'; {len(missing)} listed files not in this tree' if missing else ''))
        return
    with tempfile.TemporaryDirectory() as t:
        render(a.src, t, a.env, a.art)
        diff = []
        def walk(d1, d2, rel=''):
            c = filecmp.dircmp(d1, d2)
            diff.extend(os.path.join(rel, x) for x in c.left_only + c.right_only + c.diff_files)
            for s in c.common_dirs:
                walk(os.path.join(d1, s), os.path.join(d2, s), os.path.join(rel, s))
        walk(t, out)
        if not a.out:
            _, _, differ = screens(a.src, write=False, check=True)
            diff.extend('screens:' + d for d in differ)
        if diff:
            print('branding differs from brand.conf: ' + ', '.join(sorted(diff)))
            sys.exit(1)
        print('branding matches brand.conf')


if __name__ == '__main__':
    main()
