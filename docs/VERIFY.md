# Checking that a release is genuine

Every GloRev release can be checked three ways. Each one guards against a different failure, and they are
independent: someone who broke into one of them still fails the others.

| Check | Who it is for | What it proves | What it guards against |
|:--|:--|:--|:--|
| 1. Checksum | Everyone (two minutes in Terminal) | Your file is byte for byte the file on the release page. | A damaged download, a fake copy from another site. |
| 2. Signature | Anyone who installs minisign | These are exactly the files the release pipeline signed on the maintainers' build machine after the checks and the real-Mac test passed, with a key that is never stored on GitHub. | A takeover of the GitHub account or repository that swaps the files. |
| 3. Rebuild | Builders with a Linux machine and a few hours | Building the tagged source yourself gives the same app, file for file. | Anything added during the build that is not in the source: a tampered compiler, cache or build machine. |

A release is published only after it has passed every check that needs no Mac and a test on a real Mac running OS X
10.10, and the release pipeline has signed it with the maintainers' key (check 2). Releases built on the maintainers' machine carry no build
attestation, and their notes do not claim one. Check 3 works for every release.

## What each release contains

| File | What it is |
|:--|:--|
| `GloRev-<version>-macos-x86_64.zip` | The app, for OS X 10.10 to macOS 10.14. |
| `GloRev-<version>-macos10.9-x86_64.zip` | The same app for OS X 10.9: its compatibility library and two helper programs are built for 10.9. |
| `update-Darwin_x86_64-gcc3-esr.xml` | The file the browser's updater reads once a day. It offers nothing until signed updates are switched on (UPDATES.md). |
| `<each zip>.sha256` | That zip's SHA-256 checksum on its own. |
| `SHA256SUMS` | The SHA-256 checksum of every other file in the release. |
| `SHA256SUMS.minisig` | The maintainers' signature over `SHA256SUMS`. Its trusted comment names the release, the date and the repository commit. |
| `GloRev-<version>.app-files.sha256`, `GloRev-<version>-macos10.9.app-files.sha256` | The checksum of every file inside each app, in sorted order: what a rebuild must match (check 3). |
| `BUILDINFO.txt` | Exactly what went in: Mozilla's source tarball (URL and SHA-256), this repository's tag and commit, the lock-file checksum, the build container's digest. |
| `firefox-<esr version>.source.tar.xz` and `.asc` | A copy of Mozilla's signed source release this build started from, kept with the release so the source stays available (MPL 2.0, section 3.2). |

## 1. Checksum (on your Mac)

Download `SHA256SUMS` from the same release into your Downloads folder, open Terminal (Applications > Utilities) and run:

    cd ~/Downloads
    grep ' GloRev-<version>-macos-x86_64.zip$' SHA256SUMS | shasum -a 256 -c

It must print `GloRev-<version>-macos-x86_64.zip: OK` (for the OS X 10.9 package, the same with
`-macos10.9-x86_64.zip`). Anything else: delete the file and do not open it.

## 2. Signature

Install minisign (version 0.11 or later; on macOS 10.13 or later `brew install minisign`, on Debian or Ubuntu
`apt install minisign`). Then, in the folder with the release files:

    minisign -Vm SHA256SUMS -P RWRJzYa3ZeWRzElKxea0lq6uczbvpCmswLv0JpnVl3bxuW6oYG25tL+O
    sha256sum -c --ignore-missing SHA256SUMS

The first command must print `Signature and comment signature verified` and a trusted comment naming this release
(`GloRev <version> ...`); check that the version matches the file you have, so an older signed release cannot be
passed off as a new one. The second must print `OK` for each file you downloaded. (On a Mac without `sha256sum`, use
`shasum -a 256 -c` as in check 1.)

### The public key

    RWRJzYa3ZeWRzElKxea0lq6uczbvpCmswLv0JpnVl3bxuW6oYG25tL+O

Key ID `CC91E565B786CD49`. The same key is printed in this file, in `keys/minisign.pub`, and in the notes of every
release. It is an Ed25519 key, readable by every minisign version and by other minisign-compatible tools. If these places
ever disagree, do not trust the release, and report it (SECURITY.md).

### Where the secret key lives

The secret key never touches GitHub: not in the repository, not in GitHub's secret store, not on GitHub's build
machines. It is kept in the maintainers' secret store, off GitHub, and it is never written to disk. It is read from that
store only for the signing step, into memory, after the release has passed its checks and its test on a real Mac (docs/UPKEEP.md, "The release tail"). The signature is checked against `keys/minisign.pub` before anything is published.

### If the key changes

A planned change: the new public key is signed with the old key (`keys/minisign-<new key id>.pub.minisig`) and announced
in a release note and in this file at least one release ahead. A suspected compromise: we publish a security advisory,
mark the releases signed after the suspected date, publish a new key, and sign it with nothing (a stolen key cannot
vouch for its replacement); check the advisory and the repository history to see that the change came from the
maintainers.

## 3. Rebuild

The build recipe in `build/` pins every input by checksum and builds with the network turned off. To rebuild a release:

1. Clone this repository and check out the commit `BUILDINFO.txt` names (the release tag `v<version>` points at it;
   `BUILDINFO.txt` is listed in `SHA256SUMS`, so the signature in check 2 covers which commit it is).
2. Follow the rebuild steps in [PROVENANCE.md](PROVENANCE.md). They fetch exactly the inputs in the lock file and check
   each one's checksum before use.
3. Compare: `diff <(cd <your build>/GloRev.app/.. && find GloRev.app -type f -print0 | sort -z | xargs -0 sha256sum) GloRev-<version>.app-files.sha256`.
   No output means your build matches the release, file for file.

This holds in whatever folder you build: the recipe keeps its own folder out of the app, so the files match, and so does the zip
`build.sh` writes, whose sha256 the release's `BUILDINFO.txt` lists. [PROVENANCE.md](PROVENANCE.md), "Reproducibility",
has what was measured and what has not been tested yet.

A release carries the project's Google Safe Browsing key inside the app (in `omni.ja`), so a rebuild matches it only
when built with the same key. The release holds it: read it out and give it to the build in step 2.

    unzip -p GloRev.app/Contents/Resources/omni.ja modules/AppConstants.sys.mjs \
      | sed -n 's/^ *MOZ_GOOGLE_SAFEBROWSING_API_KEY: "\(.*\)",$/\1/p' > safebrowsing.key
    OMB_SAFEBROWSING_KEYFILE=safebrowsing.key build/build.sh <version>

If the key read out is `no-google-safebrowsing-api-key`, that release was built without one: build without
`OMB_SAFEBROWSING_KEYFILE`.

We compare the files inside the app, not the disk image, because a disk image also records times and layout that
differ between machines without changing what runs. [PROVENANCE.md](PROVENANCE.md) records which releases have
matched and any file that does not yet, with the reason.

## Apple's Developer ID: what it would add

The app is not signed with an Apple Developer ID, which is why the first opening needs the Control-click step in the
README. A Developer ID would:

- Remove that step on OS X 10.9 to 10.14, once the app is signed and (for 10.14.5 and later) notarized by Apple. On
  OS X 10.10 this should hold with a Developer ID certificate issued today, which chains to Apple's 2006 root
  through Apple's newer "G2" intermediate; it has to be proven on a 10.10 Mac before relying on it.
- Add a second publisher identity that macOS itself checks, and let Apple revoke a stolen signing certificate.
- Be doable from Linux with the open-source `rcodesign` tool (signing and notarization), so no Mac is needed in the
  release process.

It is listed here as an option. The checks above do not depend on it.
