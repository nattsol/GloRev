#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Make the browser's art from the SVG sources in brand/art/src/.

    brand/art/src/make.py [--moz MOZILLA_SOURCE_TREE] [--only NAME ...]

Needs inkscape (1.x), Pillow and the Inter font (SIL Open Font License) on the machine that runs it: a maintainer's step,
not part of the build. The build only copies what this writes (brand/render.py, Python standard library). Writes:

  brand/art/          every image brand/render.py puts in the branding folder (app, document and disk icons, window
                      icons, About window and New Tab logo and wordmark, private-window logo, about:logo picture, PDF
                      document icon, disk-image window background), plus repo/ (README heading, link-preview image).
  brand/screens/      with --moz: our pictures for the places inside the app where Mozilla's source shows its fox, Kit
                      or the Firefox logo, each at the path of the Mozilla file it replaces, fitted to the box Mozilla's
                      picture fills there. brand/screens.tsv lists them with the sha256 of the Mozilla file they replace.

Sources: glorev-mark.svg (the icon, the master), glorev-mark-16.svg and glorev-mark-32.svg (the icon drawn for 16 and 32
pixels), glorev-mark-mono.svg, glorev-window-mono.svg, glorev-private-favicon.svg (one-colour and tab-size marks),
illus/*.svg (the illustration family), glyphs/*.svg (neutral one-colour glyphs where a Mozilla logo stood), screens.json (which Mozilla picture gets which of ours, and why).
Run it again after changing a source, and with --moz when a new Firefox ESR line moves or redraws Mozilla's pictures;
commit everything it writes.
"""
import argparse, hashlib, io, json, os, re, shutil, struct, subprocess, sys, tempfile
from PIL import Image

SRC = os.path.dirname(os.path.abspath(__file__))
ART = os.path.dirname(SRC)
BRAND = os.path.dirname(ART)
SCREENS = os.path.join(BRAND, 'screens')
TSV = os.path.join(BRAND, 'screens.tsv')
NAME = 'GloRev'
NAVY_TOP, NAVY_BOTTOM = '#123063', '#081936'
HEADER = ('<!-- This Source Code Form is subject to the terms of the Mozilla Public\n'
          '   - License, v. 2.0. If a copy of the MPL was not distributed with this\n'
          '   - file, You can obtain one at http://mozilla.org/MPL/2.0/. -->\n')
TMP = tempfile.mkdtemp(prefix='glorev-art-')


def src(name):
    return open(os.path.join(SRC, name), encoding='utf-8').read()


def out(rel, data):
    p = os.path.join(ART, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    mode = 'wb' if isinstance(data, bytes) else 'w'
    with open(p, mode) as f:
        f.write(data)
    return p


# ---------------------------------------------------------------- SVG plumbing
_n = [0]


def parse(svg):
    """(root attributes dict, inner markup) of an SVG document."""
    svg = re.sub(r'<\?xml[^>]*>|<!--.*?-->', '', svg, flags=re.S)
    m = re.search(r'<svg\b([^>]*)>(.*)</svg>', svg, re.S)
    attrs = dict(re.findall(r'([\w:-]+)="([^"]*)"', m.group(1)))
    return attrs, m.group(2)


def box(attrs):
    """viewBox of a root, as four floats (from width and height when there is none)."""
    if 'viewBox' in attrs:
        return [float(v) for v in re.split(r'[\s,]+', attrs['viewBox'].strip())]
    return [0, 0, float(re.sub('px', '', attrs.get('width', '16'))), float(re.sub('px', '', attrs.get('height', '16')))]


def nest(svg, x, y, w, h, opacity=None):
    """Place a whole SVG document inside another, in the box x y w h, aspect kept and centred; ids made unique."""
    _n[0] += 1
    p = f'n{_n[0]}-'
    attrs, inner = parse(svg)
    ids = re.findall(r'\bid="([^"]+)"', inner)
    for i in sorted(set(ids), key=len, reverse=True):
        inner = re.sub(r'\bid="%s"' % re.escape(i), f'id="{p}{i}"', inner)
        inner = re.sub(r'url\(#%s\)' % re.escape(i), f'url(#{p}{i})', inner)
        inner = re.sub(r'href="#%s"' % re.escape(i), f'href="#{p}{i}"', inner)
    vb = ' '.join('%g' % v for v in box(attrs))
    keep = ' '.join(f'{k}="{v}"' for k, v in attrs.items()
                    if k in ('fill', 'fill-opacity', 'stroke', 'stroke-opacity', 'stroke-width', 'fill-rule'))
    op = f' opacity="{opacity}"' if opacity is not None else ''
    return (f'<svg x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" viewBox="{vb}" preserveAspectRatio="xMidYMid meet"'
            f' overflow="visible"{op}><g {keep}>{inner}</g></svg>')


def doc(w, h, body, vb=None, extra=''):
    vb = vb or f'0 0 {w:g} {h:g}'
    size = f' width="{w:g}" height="{h:g}"' if w and h else ''
    return (HEADER + f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
            f' viewBox="{vb}"{size}{extra}>{body}</svg>\n')


def render(svg_text, px, height=None):
    """An SVG string rendered by inkscape to an RGBA image px wide (and height tall if given)."""
    _n[0] += 1
    f = os.path.join(TMP, f'r{_n[0]}.svg')
    open(f, 'w', encoding='utf-8').write(svg_text)
    png = f[:-4] + '.png'
    args = ['inkscape', '--export-type=png', f'--export-width={px}', '--export-background-opacity=0',
            f'--export-filename={png}', f]
    if height:
        args.insert(3, f'--export-height={height}')
    subprocess.run(args, check=True, capture_output=True, timeout=300)
    return Image.open(png).convert('RGBA')


def png_bytes(im):
    b = io.BytesIO()
    im.save(b, 'PNG', optimize=True)
    return b.getvalue()


def text_paths(text, weight, size=100):
    """The outlines of text set in Inter, as (path d strings, bbox) in a size-px em."""
    _n[0] += 1
    f = os.path.join(TMP, f't{_n[0]}.svg')
    o = f[:-4] + '-p.svg'
    open(f, 'w').write(f'<svg xmlns="http://www.w3.org/2000/svg" width="2000" height="400"><text x="10" y="{size * 1.5}"'
                       f' font-family="Inter" font-weight="{weight}" font-size="{size}">{text}</text></svg>')
    subprocess.run(['inkscape', '--export-text-to-path', '--export-plain-svg', f'--export-filename={o}', f],
                   check=True, capture_output=True, timeout=300)
    s = open(o).read()
    ds = re.findall(r'\sd="([^"]+)"', s)
    q = subprocess.run(['inkscape', '--query-all', o], capture_output=True, text=True, timeout=300).stdout.splitlines()
    x, y, w, h = [float(v) for v in q[0].split(',')[1:]]
    return ds, (x, y, w, h)


# ---------------------------------------------------------------- the mark and its sizes
def master():
    return src('glorev-mark.svg')


def mark_for(px):
    """The drawing to use at a given pixel size: the hand-drawn 16 and 32 below 40 px, the master above."""
    if px <= 20 and os.path.exists(os.path.join(SRC, 'glorev-mark-16.svg')):
        return src('glorev-mark-16.svg')
    if px <= 40 and os.path.exists(os.path.join(SRC, 'glorev-mark-32.svg')):
        return src('glorev-mark-32.svg')
    return master()


def icon(px):
    return render(mark_for(px), px, px)


def icns_rle(chan):
    """Apple's PackBits variant for is32 and il32 channels."""
    out, i, n = bytearray(), 0, len(chan)
    while i < n:
        j = i
        while j < n and j - i < 130 and chan[j] == chan[i]:
            j += 1
        if j - i >= 3:
            out += bytes([j - i + 125, chan[i]])
            i = j
            continue
        lit = bytearray()
        while i < n and len(lit) < 128:
            if i + 2 < n and chan[i] == chan[i + 1] == chan[i + 2]:
                break
            lit.append(chan[i])
            i += 1
        out += bytes([len(lit) - 1]) + lit
    return bytes(out)


def icns(images):
    """An .icns from {px: RGBA image}: classic 16 and 32 (is32/s8mk, il32/l8mk, read by every OS X) plus PNG sizes."""
    parts = []
    for px, (rgb, mask) in ((16, (b'is32', b's8mk')), (32, (b'il32', b'l8mk'))):
        im = images[px]
        r, g, b, a = im.split()
        rgbdata = b''.join(icns_rle(bytes(c.getdata())) for c in (r, g, b))
        parts.append((rgb, rgbdata))
        parts.append((mask, bytes(a.getdata())))
    for t, px in ((b'ic11', 32), (b'ic12', 64), (b'ic07', 128), (b'ic13', 256), (b'ic08', 256), (b'ic14', 512),
                  (b'ic09', 512), (b'ic10', 1024)):
        parts.append((t, png_bytes(images[px])))
    body = b''.join(t + struct.pack('>I', len(d) + 8) + d for t, d in parts)
    return b'icns' + struct.pack('>I', len(body) + 8) + body


def icon_set(draw):
    """{px: image} for every size an .icns or the window icons need, from draw(px)."""
    return {px: draw(px) for px in (16, 22, 24, 32, 48, 64, 128, 256, 512, 1024)}


# ---------------------------------------------------------------- compositions
def wordmark_svg(fill='context-fill', vb_h=80):
    ds, (x, y, w, h) = text_paths(NAME, 600)
    s = vb_h / h
    paths = ''.join(f'<path d="{d}"/>' for d in ds)
    W = w * s
    return doc(None, None, f'<g fill="{fill}" transform="scale({s:.5f}) translate({-x:.3f} {-y:.3f})">{paths}</g>',
               vb=f'0 0 {W:.2f} {vb_h}'), W


def page_svg(px_hint, inner):
    """A white document page with a folded corner (macOS document icon), inner drawn on it, 1024 box."""
    fold = 170
    page = f'M212 72 H{812 - fold} L812 {72 + fold} V952 H212 Z'
    shade = 'M232 92 H{a} L832 {b} V972 H232 Z'.format(a=812 - fold + 20, b=72 + fold + 20)
    small = px_hint <= 32
    edge = '#B9BEC8' if small else '#C9CDD5'
    sw = 28 if px_hint <= 16 else (18 if small else 6)
    return (f'<path d="{shade}" fill="#000" opacity="{0.0 if small else 0.10}"/>'
            f'<path d="{page}" fill="#FFFFFF" stroke="{edge}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M{812 - fold} 72 V{72 + fold} H812 Z" fill="#E4E7EE" stroke="{edge}" stroke-width="{sw}"'
            f' stroke-linejoin="round"/>' + inner)


def document_icon(px):
    m = mark_for(px if px > 32 else (16 if px <= 16 else 32))
    size = 560 if px <= 32 else 440
    inner = nest(m, 512 - size / 2, 540 - size / 2 + (30 if px > 32 else 40), size, size)
    return render(doc(1024, 1024, page_svg(px, inner)), px, px)


def private_badge():
    if os.path.exists(os.path.join(SRC, 'glorev-private-favicon.svg')):
        return src('glorev-private-favicon.svg')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path fill="#fff" d="M2 6.2C2 5 3 4.4 4.2 4.6'
            'L8 5.3l3.8-.7C13 4.4 14 5 14 6.2v1.2c0 2-1.4 3.4-3.2 3.4-1.2 0-2-.6-2.8-1.6-.8 1-1.6 1.6-2.8 1.6C3.4 10.8 2 9.4'
            ' 2 7.4z"/><ellipse cx="5.2" cy="7.4" rx="1.4" ry="1" fill="#0A1F4A"/><ellipse cx="10.8" cy="7.4" rx="1.4"'
            ' ry="1" fill="#0A1F4A"/></svg>')


def private_logo_svg():
    """The mark with a round private-window badge at its lower right."""
    body = nest(master(), 0, 0, 900, 900)
    body += ('<circle cx="760" cy="760" r="236" fill="#fff"/>'
             '<circle cx="760" cy="760" r="210" fill="url(#pb)"/>')
    body += nest(private_badge(), 760 - 150, 760 - 150, 300, 300)
    defs = (f'<defs><linearGradient id="pb" x1="0" y1="550" x2="0" y2="970" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOTTOM}"/></linearGradient></defs>')
    return doc(1024, 1024, defs + body)


def about_png():
    wm, ww = wordmark_svg('#FFFFFF')
    W, H = 300, 236
    body = (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="{H}" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOTTOM}"/></linearGradient></defs>'
            f'<rect width="{W}" height="{H}" fill="url(#bg)"/>')
    body += nest(master(), (W - 118) / 2, 26, 118, 118)
    wh = 30
    body += nest(wm, (W - ww * wh / 80) / 2, 166, ww * wh / 80, wh)
    return render(doc(W, H, body), W * 2, H * 2).resize((W, H), Image.LANCZOS)


def pdf_svg(moz):
    """Document icon for PDFs: our page, a faint one-colour mark, a red PDF band (Mozilla's file's layout)."""
    vb = '0 0 1024 1024'
    if moz:
        a, _ = parse(open(os.path.join(moz, 'browser/branding/official/content/document_pdf.svg')).read())
        vb = ' '.join('%g' % v for v in box(a))
    v = [float(x) for x in vb.split()]
    ds, (x, y, w, h) = text_paths('PDF', 800)
    mono = src('glorev-mark-mono.svg') if os.path.exists(os.path.join(SRC, 'glorev-mark-mono.svg')) else master()
    faint = nest(mono.replace('context-fill-opacity', '1').replace('context-fill', '#C3C8D2'), 332, 190, 360, 360,
                 opacity=0.9 if 'mono' in mono else 0.25)
    band = '<rect x="168" y="588" width="610" height="230" rx="18" fill="#D7261E"/>'
    s = 150 / h
    txt = (f'<g fill="#fff" transform="translate({473 - w * s / 2:.2f} {703 - h * s / 2:.2f}) scale({s:.4f})'
           f' translate({-x:.2f} {-y:.2f})">' + ''.join(f'<path d="{d}"/>' for d in ds) + '</g>')
    inner = page_svg(1024, faint) + band + txt
    return doc(None, None, f'<g transform="scale({v[2] / 1024:.5f} {v[3] / 1024:.5f})">{inner}</g>', vb=vb)


def dmg_background(moz):
    """1440 x 880 (2x) window background: night navy, a low gold glow where the app sits, an arrow to Applications."""
    W, H = 1440, 880
    app, apps = (170 * 2, 230 * 2), (510 * 2, 230 * 2)
    if moz:
        pos = iloc(os.path.join(moz, 'browser/branding/unofficial/dsstore'))
        a = [v for k, v in pos.items() if k.endswith('.app')]
        b = pos.get('Applications') or pos.get(' ')
        if a and b:
            app, apps = (a[0][0] * 2, a[0][1] * 2), (b[0] * 2, b[1] * 2)
    body = (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="{H}" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOTTOM}"/></linearGradient>'
            f'<radialGradient id="glow" cx="{app[0]}" cy="{app[1]}" r="300" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="#FFC229" stop-opacity=".42"/><stop offset=".5" stop-color="#FF8A12" stop-opacity=".14"/>'
            f'<stop offset="1" stop-color="#FF8A12" stop-opacity="0"/></radialGradient></defs>'
            f'<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{H}" fill="url(#glow)"/>')
    x0, x1, y = app[0] + 190, apps[0] - 190, (app[1] + apps[1]) / 2
    body += (f'<path d="M{x0} {y} H{x1 - 30}" stroke="#FFFFFF" stroke-opacity=".85" stroke-width="14" stroke-linecap="round"/>'
             f'<path d="M{x1 - 58} {y - 40} L{x1} {y} L{x1 - 58} {y + 40}" fill="none" stroke="#FFFFFF" stroke-opacity=".85"'
             f' stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>')
    im = render(doc(W, H, body), W, H).convert('RGB')
    b = io.BytesIO()
    im.save(b, 'PNG', optimize=True, dpi=(144, 144))
    return b.getvalue()


def iloc(path):
    """Icon positions {name: (x, y)} from a .DS_Store's Iloc records."""
    d = open(path, 'rb').read()
    res = {}
    for m in re.finditer(b'Ilocblob', d):
        k = m.start()
        for L in range(1, 80):
            s = k - 2 * L
            if s >= 4 and struct.unpack('>I', d[s - 4:s])[0] == L:
                name = d[s:k].decode('utf-16-be', 'replace')
                x, y = struct.unpack('>II', d[k + 12:k + 20])
                res[name] = (x, y)
                break
    return res


def social():
    """1280 x 640 link-preview image for the repository."""
    W, H = 1280, 640
    wm, ww = wordmark_svg('#FFFFFF')
    l1, b1 = text_paths('A current web browser for older Macs', 400)
    l2, b2 = text_paths('OS X 10.9 to macOS 10.14', 400)
    body = (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="{H}" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOTTOM}"/></linearGradient>'
            f'<radialGradient id="glow" cx="330" cy="320" r="330" gradientUnits="userSpaceOnUse">'
            f'<stop stop-color="#FFB71A" stop-opacity=".22"/><stop offset="1" stop-color="#FFB71A" stop-opacity="0"/>'
            f'</radialGradient></defs><rect width="{W}" height="{H}" fill="url(#bg)"/>'
            f'<rect width="{W}" height="{H}" fill="url(#glow)"/>')
    body += nest(master(), 160, 150, 340, 340)
    wh = 104
    body += nest(wm, 560, 196, ww * wh / 80, wh)

    def line(ds, bb, x, y, size, color):
        s = size / 100
        return (f'<g fill="{color}" transform="translate({x} {y}) scale({s}) translate({-bb[0]:.2f} {-bb[1]:.2f})">'
                + ''.join(f'<path d="{d}"/>' for d in ds) + '</g>')
    body += line(l1, b1, 564, 350, 40, '#E6EAF4') + line(l2, b2, 564, 418, 30, '#AEB9D6')
    return png_bytes(render(doc(W, H, body), W, H).convert('RGB'))


def lockup():
    """README heading: the mark and the name; the name turns white on a dark page."""
    wm, ww = wordmark_svg('currentColor')
    _, inner = parse(wm)
    h = 120
    body = nest(master(), 0, 0, h, h)
    s = 64 / 80
    body += (f'<g class="w" transform="translate({h + 26} {h / 2 - 32}) scale({s})">{inner}</g>')
    style = ('<style>.w{color:#0A1F4A}@media (prefers-color-scheme:dark){.w{color:#F2F4FA}}</style>')
    W = h + 26 + ww * s + 4
    return doc(None, None, style + body, vb=f'0 0 {W:.1f} {h}')


# ---------------------------------------------------------------- inside the app: Mozilla's pictures
def ink_box(path, attrs):
    """The box Mozilla's picture fills, in its viewBox units: rendered from the viewBox alone, alpha bounding box."""
    vb = box(attrs)
    s = open(path, encoding='utf-8').read()
    m = re.search(r'<svg\b[^>]*>', s)
    tag = re.sub(r'\s(width|height)="[^"]*"', '', m.group(0))
    if 'viewBox' not in tag:
        tag = tag.replace('<svg', '<svg viewBox="%g %g %g %g"' % tuple(vb), 1)
    s = s[:m.start()] + tag + s[m.end():]
    k = 600 / max(vb[2], vb[3])
    im = render(s, max(1, round(vb[2] * k)), max(1, round(vb[3] * k)))
    bb = im.getchannel('A').point(lambda a: 255 if a > 8 else 0).getbbox() or (0, 0, im.width, im.height)
    return vb[0] + bb[0] / k, vb[1] + bb[1] / k, (bb[2] - bb[0]) / k, (bb[3] - bb[1]) / k


def root_attrs(attrs):
    keep = {k: v for k, v in attrs.items() if k in ('width', 'height', 'viewBox')}
    return ''.join(f' {k}="{v}"' for k, v in keep.items())


def blank_raster(path):
    im = Image.open(path)
    w, h = im.size
    clear = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    b = io.BytesIO()
    if path.endswith('.webp'):
        clear.save(b, 'WEBP', lossless=True)
    elif path.endswith('.gif'):
        p = Image.new('P', (w, h), 0)
        p.putpalette([0, 0, 0] * 256)
        p.save(b, 'GIF', transparency=0)
    else:
        clear.save(b, 'PNG', optimize=True)
    return b.getvalue()


def screen_file(moz, row):
    """Our replacement for one Mozilla file, as bytes."""
    mp = os.path.join(moz, row['src'])
    act = row['action']
    if act == 'blank':
        if not mp.endswith('.svg'):
            return blank_raster(mp)
        a, _ = parse(open(mp, encoding='utf-8').read())
        return (HEADER + f'<svg xmlns="http://www.w3.org/2000/svg"{root_attrs(a)}/>\n').encode()
    if act == 'copy':
        return open(os.path.join(moz, row['piece']), 'rb').read()
    a, _ = parse(open(mp, encoding='utf-8').read())
    vb = box(a)
    if act in ('mono', 'private-favicon'):
        piece = {'mark-mono': 'glorev-mark-mono.svg', 'window-mono': 'glorev-window-mono.svg',
                 'private-favicon': 'glorev-private-favicon.svg'}[row['piece']]
        inner = nest(src(piece), *vb)
    else:
        x, y, w, h = ink_box(mp, a)
        if act == 'glyph':
            piece, s = src(os.path.join('glyphs', row['piece'] + '.svg')), min(w, h) * float(row.get('scale') or 1)
        elif act == 'mark':
            piece = master() if max(vb[2], vb[3]) > 40 or 'width' not in a else mark_for(int(float(a['width'])))
            s = min(w, h) * float(row.get('scale') or 1)
        elif act == 'private':
            piece, s = private_logo_svg(), min(w, h) * float(row.get('scale') or 1)
        elif act == 'backdrop':
            # A full panel behind something else (Mozilla's fills its whole box): night navy, the piece along the bottom.
            piece = src(os.path.join('illus', row['piece'] + '.svg'))
            pa, _ = parse(piece)
            pb = box(pa)
            k = vb[2] / pb[2]
            g = (f'<defs><linearGradient id="bd" x1="0" y1="{vb[1]:g}" x2="0" y2="{vb[1] + vb[3]:g}" gradientUnits="userSpaceOnUse">'
                 f'<stop stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOTTOM}"/></linearGradient></defs>'
                 f'<rect x="{vb[0]:g}" y="{vb[1]:g}" width="{vb[2]:g}" height="{vb[3]:g}" fill="url(#bd)"/>')
            inner = g + nest(piece, vb[0], vb[1] + vb[3] - pb[3] * k, vb[2], pb[3] * k)
            return (HEADER + f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
                    f'{root_attrs(a)}>{inner}</svg>\n').encode()
        else:
            piece = src(os.path.join('illus', row['piece'] + '.svg'))
            pa, _ = parse(piece)
            pb = box(pa)
            k = min(w / pb[2], h / pb[3]) * float(row.get('scale') or 1)
            inner = nest(piece, x + (w - pb[2] * k) / 2, y + (h - pb[3] * k) / 2, pb[2] * k, pb[3] * k)
            return (HEADER + f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
                    f'{root_attrs(a)}>{inner}</svg>\n').encode()
        inner = nest(piece, x + (w - s) / 2, y + (h - s) / 2, s, s)
    return (HEADER + f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
            f'{root_attrs(a)}>{inner}</svg>\n').encode()


def screens(moz):
    rows = json.load(open(os.path.join(SRC, 'screens.json')))
    if os.path.isdir(SCREENS):
        shutil.rmtree(SCREENS)
    lines = ['# Mozilla source file we replace\tomni.ja path where it ships\twhat replaces it\tsha256 of Mozilla\'s file\t'
             'where it shows']
    for row in rows:
        mp = os.path.join(moz, row['src'])
        if not os.path.isfile(mp):
            print(f'MOVED OR GONE in this Mozilla tree: {row["src"]} (screens.json needs its new path)', file=sys.stderr)
            continue
        if row['action'] == 'keep':
            h = hashlib.sha256(open(mp, 'rb').read()).hexdigest()
            lines.append('\t'.join([row['src'], row['omni'], 'keep', h, row.get('screen', '')]))
            continue
        if row['action'] in ('illus', 'backdrop') and not os.path.exists(os.path.join(SRC, 'illus', row['piece'] + '.svg')):
            print(f'no illus/{row["piece"]}.svg yet: {row["src"]} left out', file=sys.stderr)
            continue
        data = screen_file(moz, row)
        dst = os.path.join(SCREENS, row['src'])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(data)
        what = row['action'] + (':' + row['piece'] if row.get('piece') and row['action'] != 'copy' else '')
        if row['action'] == 'copy':
            what = 'copy:' + row['piece']
        h = hashlib.sha256(open(mp, 'rb').read()).hexdigest()
        lines.append('\t'.join([row['src'], row['omni'], what, h, row.get('screen', '')]))
    open(TSV, 'w').write('\n'.join(lines) + '\n')
    print(f'{len(lines) - 1} screen files in brand/screens, listed in brand/screens.tsv')


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--moz', help='a Mozilla Firefox source tree of the release line (for brand/screens)')
    ap.add_argument('--only', nargs='*', help='parts to make: icons, document, logos, wordmarks, pdf, dmg, repo, screens')
    a = ap.parse_args()
    only = set(a.only or ['icons', 'document', 'logos', 'wordmarks', 'pdf', 'dmg', 'repo'] + (['screens'] if a.moz else []))
    if 'icons' in only:
        ims = icon_set(icon)
        app = icns(ims)
        out('firefox.icns', app)
        out('disk.icns', app)
        for px in (16, 22, 24, 32, 48, 64, 128, 256):
            out(f'default{px}.png', png_bytes(ims[px]))
    if 'document' in only:
        ims = icon_set(document_icon)
        out('document.icns', icns(ims))
        b = io.BytesIO()
        ims[256].save(b, 'ICO', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        out('document.ico', b.getvalue())
    if 'logos' in only:
        out('about-logo.svg', master())
        out('about-logo.png', png_bytes(render(master(), 192, 192)))
        out('about-logo@2x.png', png_bytes(render(master(), 384, 384)))
        p = private_logo_svg()
        out('about-logo-private.png', png_bytes(render(p, 192, 192)))
        out('about-logo-private@2x.png', png_bytes(render(p, 384, 384)))
        out('about.png', png_bytes(about_png()))
    if 'wordmarks' in only:
        wm, _ = wordmark_svg()
        out('about-wordmark.svg', wm)
        out('firefox-wordmark.svg', wm)
    if 'pdf' in only:
        out('document_pdf.svg', pdf_svg(a.moz))
    if 'dmg' in only:
        out('background.png', dmg_background(a.moz))
    if 'repo' in only:
        out('repo/social-preview.png', social())
        out('repo/lockup.svg', lockup())
    if 'screens' in only:
        if not a.moz:
            sys.exit('screens needs --moz MOZILLA_SOURCE_TREE')
        screens(a.moz)
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == '__main__':
    main()
