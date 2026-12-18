# GloRev's art

The icon is an ember-coloured diamond with four warm faces (gold, amber, orange, ember red), real thickness, and a folded
night-navy ribbon across it that shows a lighter blue underside where it turns. "Glo" means ember glow; the publisher,
Nattsol, is named for the midnight sun. The name is set in Inter (SIL Open Font License 1.1), converted to outlines.

## Where things are

| Path | What it is |
|:--|:--|
| `src/glorev-mark.svg` | The icon, the master. |
| `src/glorev-mark-16.svg`, `src/glorev-mark-32.svg` | The icon drawn for 16 and 32 pixels (Finder lists, the Dock), not shrunk. |
| `src/glorev-mark-mono.svg`, `src/glorev-window-mono.svg`, `src/glorev-private-favicon.svg` | One-colour marks for places the theme tints, and the private-window tab icon. |
| `src/illus/` | The illustration family for screens inside the app: caution (certificate error), unplugged (no connection), the lantern trio (site privacy panel), dusk, cabin, devices, tiles, keep, quiet. |
| `src/glyphs/` | Neutral one-colour glyphs (account, phone, grid) where a Mozilla service's logo marked a place a screen needs. |
| `src/screens.json` | Which Mozilla picture inside the app gets which of ours, and where it shows. |
| `src/make.py` | Makes every file in this folder, `repo/` and `../screens/` from the sources. Needs inkscape, Pillow and Inter; the build does not run it. |
| `*.icns`, `*.png`, `*.svg`, `document.ico` | What `../render.py` puts in the branding folder. |
| `repo/` | The README heading (`lockup.svg`) and the repository's link-preview image (`social-preview.png`, 1280 x 640). |
| `../screens/`, `../screens.tsv` | Our pictures at the paths of the Mozilla files they replace, and the list with the sha256 of each Mozilla file. |

## Changing the art

Edit a source, run `python3 brand/art/src/make.py --moz <unpacked Mozilla source tree>`, look at the results, commit
everything it wrote. On a new Firefox ESR line, run it the same way: it names any listed Mozilla picture that moved, and
`tests/brand/brand_check.py` on the built app names any new fox- or Kit-named picture to add to `src/screens.json`.

## Never

A fox or any animal, Kit, a flame or flame-tail sweep, a globe or planet, Firefox's orange-to-purple, a shield, any
other browser's or Mozilla's logo, text inside an illustration. See `LICENSE` for who may use the name and the art.
