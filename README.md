<h1 align="center"><img src="brand/art/repo/lockup.svg" alt="GloRev" width="340"></h1>

A current web browser for older Macs that today's browsers no longer support. It carries the security fixes from
Mozilla's Firefox ESR, so the websites you use every day keep working and the browser keeps getting fixed.

GloRev is built from Mozilla's Firefox ESR source code. GloRev is not officially associated with Mozilla or
its products.

---

## Will it run on my Mac?

Click the Apple menu at the top left of the screen and choose About This Mac. The version number is under the name of
your macOS.

| Your Mac runs | GloRev |
|:--|:--|
| OS X 10.10 Yosemite | Yes. Tested on a 2010 iMac. |
| OS X 10.9 Mavericks, OS X 10.11 El Capitan, macOS 10.12 Sierra, 10.13 High Sierra, 10.14 Mojave | Yes. Checked by our automated tests; not yet tried on each of these Macs. Please tell us how it goes. |
| OS X 10.8 or older | No. |
| A newer macOS that Mozilla's Firefox still supports | Use Mozilla's Firefox from firefox.com. |

Like every current browser it needs plenty of memory: 4 GB or more is comfortable.

## Download and install

1. In **Firefox**, the browser you have now, open https://github.com/nattsol/GloRev/releases/latest and click the
   file for your Mac under Assets:
   - OS X 10.10 to macOS 10.14: `GloRev-<version>-macos-x86_64.zip`
   - OS X 10.9: `GloRev-<version>-macos10.9-x86_64.zip`

   (Safari on OS X 10.11 and older will likely refuse GitHub's download links, because the security certificates those
   Macs trust are too old. Any Firefox from 2017 or later can. If you only have Safari, download it on another computer and
   copy it over on a USB stick.)
2. In your Downloads folder, double-click the zip file. It turns into **GloRev**; drag that into **Applications**.
3. The first time only: in Applications, hold the **Control** key and click **GloRev**, choose **Open**, then click
   **Open** in the message that appears. Your Mac asks this for any app that is not signed through Apple's paid
   developer program. From then on, open it the usual way.

GloRev keeps its own settings and bookmarks, apart from your old Firefox, so you can try it without changing
anything you have now. To bring your bookmarks across, in your old Firefox choose Bookmarks > Show All Bookmarks > Import
and Backup > Export Bookmarks to HTML, then in GloRev choose Bookmarks > Manage Bookmarks > Import and Backup >
Import Bookmarks from HTML.

### Check your download (optional)

Each release lists a long code called a SHA-256 checksum. To make sure your file is exactly the one we published, open
Terminal (in Applications > Utilities) and type:

    shasum -a 256 ~/Downloads/GloRev-*-x86_64.zip

The code it prints must match the one on the release page, letter for letter. If it does not, delete the file and do
not open it. For stronger checks, see [docs/VERIFY.md](docs/VERIFY.md).

## Updates

Mozilla publishes a Firefox ESR security update about every two weeks. We build each one, test it, and publish it here.
GloRev has Mozilla's updater built in: it checks this page once a day, downloads a new version, and installs it
the next time you start the browser. Your settings, bookmarks and passwords stay. We switch automatic updates on once
they have been tested on a real old Mac. Until then, install each new version the same way as the first time; to get
an email when one comes out, click Watch at the top of this page, then Custom, then Releases (this needs a free GitHub
account).

## What protects you, and what does not

| | In GloRev |
|:--|:--|
| Mozilla's security fixes for the browser | Yes, every Firefox ESR release. |
| Secure connections and certificate checks | Yes. They use Mozilla's own up-to-date code and certificate list, independent of the old ones in your Mac. |
| Warnings before dangerous and fake sites (Google Safe Browsing) | Yes. |
| Only extensions signed by Mozilla's add-ons site can be installed | Yes. |
| The sandbox that limits what a hacked web page can reach on your Mac | Yes on OS X 10.9 and later. |
| Updates install themselves | Built in, and switched on once tested on a real old Mac. Until then you install each new version (see Updates above). |
| Signed by Apple | No (see step 3 above). |
| Your Mac's operating system | Not protected by us. Apple stopped security updates for these versions years ago (OS X 10.10 in 2017, macOS 10.14 in 2021). The browser is the program most exposed to the internet, so it matters most, but the rest of your Mac stays as Apple left it. |

The warnings before dangerous sites come from Google Safe Browsing. Google works to provide the most accurate and
up-to-date information about unsafe web resources. However, Google cannot guarantee that its information is
comprehensive and error-free: some risky sites may not be identified, and some safe sites may be identified in error.

For your email account, turn on two-step sign-in with your phone. It protects your account even if something on your
Mac goes wrong.

## How it differs from Firefox

- It runs on these older Macs. The changes that make that possible are listed one by one in
  [docs/DIFFERENCES.md](docs/DIFFERENCES.md).
- Its own name and icon, as Mozilla asks of anyone who rebuilds Firefox ([docs/TRADEMARK.md](docs/TRADEMARK.md)).
- It does not send usage reports or run studies. Every outside service it talks to, and why, is in
  [docs/SERVICES.md](docs/SERVICES.md).
- Updates come from this page.

## Who makes it

An independent project by Alex Harrison, unconnected to Mozilla or Apple. It began with a 2010 iMac that current
browsers had left behind, and is published for everyone with a Mac like it. Everything we change is public in this repository, and each
release can be checked against it.

The old-Mac compatibility work comes from [Momiji](https://github.com/aobaharuki2005/firefox) and the projects it
builds on; [docs/DIFFERENCES.md](docs/DIFFERENCES.md) lists what we carry and what we do not.

Found a security problem? See [SECURITY.md](SECURITY.md). Anything else: open an issue.

---

## For builders

The repository is a patch queue on Mozilla's signed Firefox ESR source release, plus the recipe that builds it.

| Folder | What it holds |
|:--|:--|
| `build/` | The build recipe: pinned inputs (lock file), Mozilla's own toolchain, cross-compiled on Linux. See [docs/PROVENANCE.md](docs/PROVENANCE.md). |
| `patches/` | Every change to Mozilla's source, one documented patch each, applied in the order in `patches/series`. `patches/compat/` makes it run on older macOS; `patches/hardening/` sets stock-equal security defaults. |
| `brand/` | Name, bundle ID and vendor in one file (`brand/brand.conf`) and the artwork (`brand/art/`). |
| `tests/` | Static checks of the built app against each macOS version's system libraries, and the run tests. |
| `docs/` | [DIFFERENCES.md](docs/DIFFERENCES.md) (what we change and why), [THIRD-PARTY.md](docs/THIRD-PARTY.md) (code from outside Mozilla), [SERVICES.md](docs/SERVICES.md), [VERIFY.md](docs/VERIFY.md), [TRADEMARK.md](docs/TRADEMARK.md), [ESR-NEXT.md](docs/ESR-NEXT.md). |

To check a release you downloaded against this repository, follow [docs/VERIFY.md](docs/VERIFY.md).

To publish your own build from this repository, change the name and icon first: set your values in `brand/brand.conf` and
replace `brand/art/`. The code is yours to use under the MPL; the GloRev name and icon are not (see
[brand/art/LICENSE](brand/art/LICENSE)).

### Licence

The code here is under the [Mozilla Public License 2.0](LICENSE), the same licence as most of Firefox. Patches to files
under another licence (some of Firefox's third-party libraries) carry that file's licence. Our own files carry
`SPDX-License-Identifier: MPL-2.0`.

Mozilla and Firefox are trademarks of Mozilla.org in the U.S. and other countries. Mac, macOS, OS X and Safari are
trademarks of Apple Inc., registered in the U.S. and other countries. GloRev is not officially associated with Mozilla or Apple or their products.
