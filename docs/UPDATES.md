# Updates

GloRev uses Mozilla's own updater. The browser checks this project's releases once a day, downloads a new
version in the background, checks that it was signed by this project, and installs it the next time it restarts. If
it cannot install the update itself (for example, the app sits in a folder the user cannot write to), it shows
"GloRev couldn't update automatically. Download the new version" with a link to the releases page. Both
behaviours are Mozilla's code and wording; we change only where updates come from and whose signature they need.

## 1. What ships at the first public release

| Part | At first publish | Why |
|:--|:--|:--|
| Updater built into the app, trusting only our two signing certificates | Yes | Every copy downloaded before the updater exists would need a manual reinstall to join. Shipping it in release 1 avoids that. |
| Update address pointing at our releases | Yes | |
| Signing keys made and stored (section 5) | Yes (made before the first published build) | The certificates are compiled into the app |
| A signed update offered to users | No, until one signed update has installed on a real OS X 10.10 machine | The updater is Mozilla's code with compatibility edits for old macOS that nobody has yet run on 10.10 |

Until then each release carries an update file that offers nothing (`update/make-update-xml.py --empty`, written into
every release draft by `release/release.py`), so the browser checks, finds nothing, and changes nothing. The file has
to be there: if the address answers with an error, Firefox counts failed checks and after 10 in a row shows its
"couldn't update" notice.

## 2. How the pieces fit

**In the app** (patches/hardening/):

- `services-mar-certs-pem.patch` and `services-mar-certs.patch`: the updater compiles in
  `update_primary.pem` and `update_secondary.pem` instead of Mozilla's certificates. It installs an update only if
  its signature matches one of the two (`toolkit/mozapps/update/updater/archivereader.cpp`, `VerifySignature`).
- `services.mozconfig`: update channel `esr`; MAR channel id `OMB_MAR_CHANNEL_ID`, ours `nattsol-browser-esr`. The
  updater also refuses an update whose channel id is not ours (`MAR_CHANNEL_MISMATCH_ERROR`) or whose version is older
  than the running one (`VERSION_DOWNGRADE_ERROR`). The channel id must never change once a release is out. It names the
  publisher and the channel, not the browser's name or its ESR line, so a new name or the yearly move to a new ESR line
  ships through it unchanged.
- `services-update-url.patch`: the address the browser asks, `OMB_UPDATE_URL`. Ours, compiled into every release
  since the first: `https://github.com/nattsol/GloRev/releases/latest/download/update-%BUILD_TARGET%-%CHANNEL%.xml`
  (on these Macs `%BUILD_TARGET%` is `Darwin_x86_64-gcc3` and `%CHANNEL%` is `esr`, so the file is
  `update-Darwin_x86_64-gcc3-esr.xml`). Installed copies ask this address for as long as they run, so the
  repository `nattsol/GloRev` must keep this name and owner and never be deleted.
- The update agent (Mozilla's checker that runs while the browser is closed) is not built: upstream it works on
  Windows only, and leaving it out keeps any scheduled job off the Mac.

**On GitHub, attached to each release:**

| File | Made by |
|:--|:--|
| The app as a zip, for new installs | recipe |
| `<name>-<version>.complete.mar`, the signed update file | Mozilla's `tools/update-packaging/make_full_update.sh`, then `update/sign-mar.sh` |
| `update-Darwin_x86_64-gcc3-esr.xml`, offering that MAR (or nothing, `--empty`, as every release does until updates are switched on) | `update/make-update-xml.py` |

GitHub's address `releases/latest/download/<file>` always redirects to the file in the newest full release ("The
latest release is the most recent non-prerelease, non-draft release, sorted by the created_at attribute.", GitHub
REST API docs, read 2026-12-17). Publishing a release therefore publishes its update; no server of ours is involved.
A browser ignores an offer of the version and build it already runs, so one file serves every older install.

## 3. Release steps (after the recipe has built and checked the app)

```sh
# once per machine that signs: Mozilla's MAR tool with signing, from the same source tree
update/build-signmar.sh <firefox source> <tools dir>
# package the app as a complete update
MAR=<tools dir>/signmar MOZ_PRODUCT_VERSION=153.9.0 MAR_CHANNEL_ID=<channel id> \
  <firefox source>/tools/update-packaging/make_full_update.sh <name>-153.9.0.complete.mar <App>.app
# load the primary key into memory, straight from the maintainers' secret store (section 5)
keydb=$(<read the primary key's entry from the secret store> | update/load-mar-key.sh -)
# sign, verify, refuse to keep an unverified file
update/sign-mar.sh <tools dir>/signmar "$keydb" update-primary \
  <name>-153.9.0.complete.mar signed.mar update_primary.pem update_secondary.pem < "$keydb/pw"
# the update file for the release
update/make-update-xml.py --mar signed.mar \
  --url https://github.com/nattsol/GloRev/releases/download/<tag>/<name>-153.9.0.complete.mar \
  --app-version 153.9.0 --display-version 153.9.0esr --build-id <build id of the app> \
  --details-url https://github.com/nattsol/GloRev/releases/tag/<tag> -o update-Darwin_x86_64-gcc3-esr.xml
rm -rf "$keydb"
```

A complete update replaces the whole app, so it works from any older version. Mozilla's smaller partial updates are
optional and can come later. One update address serves both packages, and they differ in three files (the
legacy-support library and the two helper programs, each built for its package's oldest macOS; the file lists are the
same). Before the first update is offered, either prove that the OS X 10.9 package runs on 10.10 to 10.14 and make the
update from it, or first ship a release whose update address tells 10.9 apart (section 7).

## 4. What the updater needs on OS X 10.10

- The compatibility edits the community build carries for `launchchild_osx.mm` (relaunch with APIs from before
  10.13 and 10.15), `progressui_osx.mm` (window loading from before 10.8) and `updater-common.build` (finding the
  legacy-support library) stay in the compatibility series. The community build carried them but never built the
  updater, so they have never run.
- The static check in `tests/` must pass for `updater.app` like every other program in the bundle.
- Patches of ours: `ours/0009-updater-helper-install-log-before-10.11.patch`, in the series since the first
  release, because a failed helper install would otherwise crash on 10.9 and 10.10 through os_log, which the static
  check cannot see (weak imports); `ours/0010-dmg-install-no-elevated-copy.patch`, also since the first release,
  because the run-from-disk-image install carried from Momiji asked for an administrator password for an elevated copy
  that 153.9.0esr's updater no longer makes (and called a helper function Firefox has renamed, so it did not compile
  with the updater built), and Mozilla's disk-image install helper, which nothing starts, needs macOS 10.12; and `ours/0011-updater-xpc-before-10.12.patch`, in the series carried ahead for
  153.10.0esr (`patches-next/`, listed as NEW in its `CARRY`), because from 153.10.0esr on Mozilla's new XPC helper
  code binds a symbol 10.9 to 10.11 lack (the static check would stop that build) and calls a method 10.9 and 10.10
  lack.
- Signature checking on macOS uses Security framework calls that exist since 10.7
  (`modules/libmar/verify/MacVerifyCrypto.cpp`: `SecVerifyTransformCreate`, `SecCertificateCopyPublicKey`).
- The app must be writable by the user who runs it. In `/Applications`, that holds when the user is an administrator
  and the app was copied as that user. Otherwise Firefox needs an "elevated" update through a helper that macOS
  starts only for apps signed with Mozilla's Apple developer team id (`build/moz.configure/update-programs.configure`),
  which this unsigned app cannot do; the user then gets the "download the new version" notice instead.
- The updater removes the quarantine flag from the updated app, so Gatekeeper does not ask again after an update.

## 5. Keys

Two RSA 4096 keys, made once by `update/make-mar-keys.sh`. The updater accepts a file signed by either
one. The public halves are the two `.pem` files in `patches/hardening/services-mar-certs.patch` (SHA-256 of the DER
certificates: primary `5ef60e7e94102f72b37ef882f72a41eee9fbc7087908c9fc8b56078c2dc39f06`, secondary
`cc19d48c9320ca0ee34a834c289b60c07cbe020446b3eca024badc04a5c97302`). Each private half is kept in the
maintainers' secret store, off GitHub, and never written to disk; `update/load-mar-key.sh -` reads it from standard
input. Neither is ever in this repository, on GitHub or in CI.

| Key | Used | Kept |
|:--|:--|:--|
| Primary | Signs each release's update file, after the release has passed its checks and its test on a real Mac | Off GitHub, in the maintainers' secret store |
| Secondary | Only to sign a release that replaces a lost or stolen primary | Off GitHub, in the maintainers' secret store, kept apart from the primary |

To sign, `update/load-mar-key.sh` loads one key into a memory-backed folder (`/dev/shm`) for the length of the
signing step and nothing is written to disk. Both stored keys were loaded this way after they were made, and each
signed a test update that `update/verify-mar.sh` accepted against its own certificate and refused against the other.

Signing off GitHub, outside CI, is the point: whoever gets into the GitHub account or a CI runner can still publish
files, but cannot make a single installed browser accept them.

## 6. Rollback and pausing

- **Pause:** publish the next release without its update file, or with an empty one. Browsers keep their version.
- **Bad release:** the updater cannot go back to an older version (it refuses a lower version). Fix forward: rebuild
  the same version with the faulty change reverted; a new build id with the same version is accepted.
- **Failed install:** the updater backs up each file it replaces and restores them if the install fails
  (`backup_create` / `backup_restore` in `updater.cpp`); staging happens in a copy first.
- Profiles are protected against being opened by an older version (stock `MOZ_BLOCK_PROFILE_DOWNGRADE`).

## 7. Across an ESR line change (next line: ESR 175 on 2027-06-29; ESR 153 ends with 153.27 on 2027-09-07)

The next line ships through the same channel as a complete update with a higher version. The plan, as Mozilla does
for its ESR users: keep publishing 153 security releases until the old line ends, and offer the new line only after
its compatibility series has passed on a real old Mac. The new version must keep every macOS version the old one
supports: the update file is the same for every Mac, and an update to an app that no longer starts on a user's
system would leave them with a browser that does not open. If a future line has to drop a macOS version, first ship
a 153 release whose update address includes the system version (`%OS_VERSION%`), so each system can be offered the
newest line it can run.

## 8. If the release channel is compromised

| Attacker has | They can | They cannot |
|:--|:--|:--|
| The GitHub account or organisation | Withhold updates; replace the app zip new users download (VERIFY.md's signature check catches this; few people run it); point the "what's new" link elsewhere; offer an older signed build of the same version | Make any installed browser accept a file we did not sign |
| CI | The same as above, plus build files we never reviewed | The same: CI never holds a signing key |
| The primary key | Sign files that every installed browser would accept | Deliver them: browsers fetch updates only from our GitHub releases, over HTTPS |
| A key and the GitHub account | Install their code in every browser at its next daily check | Anything after users reinstall a clean copy by hand |

After a stolen primary key: publish, signed by the secondary key, a release whose updater trusts the secondary and a
new key, and say so on the releases page.

## 9. How other rebuilt Firefoxes handle updates (read 2026-12-17)

| Build | Updates | Signing |
|:--|:--|:--|
| Waterfox | Mozilla's updater, its own update server (`aus.waterfox.com`) | Own certificates in its branding folder, `toolkit/mozapps/update/updater/moz.build` pointed at them; "Either corresponding private key can sign an update" (its `mar-signing/README.md`); signing in its release workflow |
| Zen | Mozilla's updater, a static `update.xml` per target and channel, update files on GitHub releases | One RSA 4096 key copied over both of Mozilla's certificates; private key kept as a CI secret (`scripts/mar_sign.sh`) |
| LibreWolf, Debian, Arch, Fedora | Updater not built; package managers or a manual download | |
| The community build we started from | None | |

## 10. Tests

Done on Linux (153.9.0esr source, Mozilla's tools built from it):

- Patches apply to Mozilla's 153.9.0esr source tarball with `git apply` and `patch`.
- Patched `gen_cert_header.py` turns each `.pem` into exactly the certificate bytes `openssl` gives.
- A complete update made by Mozilla's `make_full_update.sh`, signed with test keys, run through the updater's own
  verification code (`mar_verify_signatures` with the compiled-in certificate bytes, as `archivereader.cpp` does):
  primary-signed passes; secondary-signed passes; unsigned, tampered by one byte, or signed by any other key fails
  with `CERT_VERIFY_ERROR`; our channel id passes and Mozilla's fails with `MAR_CHANNEL_MISMATCH_ERROR`.
- Mozilla's Firefox 153.9.0esr for Linux, pointed at a local copy of the GitHub layout: found the update through
  `releases/latest/download`-style redirects, downloaded the update file through a redirect, ran its updater, which
  refused the file at the signature check (`failed: 19`, `CERT_VERIFY_ERROR`, since that build trusts Mozilla's
  keys). This proves the update file format, the GitHub hosting and the refusal path on the real updater.

Still to do, on a Mac running OS X 10.10, from a throwaway copy of the app: install build N; serve build N+1 signed
with the real key through an enterprise policy `AppUpdateURL` pointing at a test update file; check that N+1 is
running after one restart, the profile is intact, the app still opens without a Gatekeeper prompt, and an update
signed with another key is refused.
