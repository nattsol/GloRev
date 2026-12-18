# Where every part of the build comes from

This page follows each compiler, tool and library that goes into an omb build back to public source, says who built
each binary, and shows how you can check it yourself. The build recipe is `build/build.sh`; the exact inputs of a
release are in `build/locks/<version>.lock`, each one pinned by sha256 (or, for a git repository, by commit).

Release covered here: Mozilla Firefox 153.9.0esr.

## The short version

| Input | Comes from | Built by | Tied to public source by | You check it with |
|:--|:--|:--|:--|:--|
| Firefox source | archive.mozilla.org, `firefox-153.9.0esr.source.tar.xz` | Mozilla | Mozilla's GPG signature (key `14F2 6682 D091 6CDD 81E3 7B6D 61B7 B526 D98F 0353`) | `build.sh` checks it on every build |
| clang 21.1.8 and LLVM tools | Mozilla CI task `KUdA07noR7u4qBzp-t09ow` | Mozilla, from llvm-project `2078da43e25a` | Signed chain-of-trust record + public task definition and log | `build/tools/cot-verify.py` |
| Rust 1.94.1 (rustc, cargo, standard library sources) | Mozilla CI task `T1kGd6cqTyK729BuejAeaA` | rust-lang (official release), repacked by Mozilla | Mozilla checks rust-lang's GPG signature while repacking; the macOS standard library inside is byte-identical to rust-lang's `rust-std-1.94.1-x86_64-apple-darwin` | `cot-verify.py`; compare with static.rust-lang.org |
| Rust standard library for macOS, rebuilt for Core 2 | Built during our build | Our recipe, with the stock Rust 1.94.1 compiler above | rust-src 1.94.1 (inside the toolchain) + 40 crates from crates.io pinned by the checksums in Rust's own `library/Cargo.lock` | The lock lists every crate; `build.sh` checks each |
| cbindgen 0.29.4 | Mozilla CI task `ZAS6rL0tQAWASvF5R4USdA` | Mozilla, from github.com/mozilla/cbindgen `b826cb891148` | Signed chain-of-trust record | `cot-verify.py` |
| nasm 3.01 | Mozilla CI task `HYEOKHflRY6PfsTW_KPxoA` | Mozilla, from nasm.us `nasm-3.01.tar.xz` (sha256 `b7324cbe...`) | Signed chain-of-trust record | `cot-verify.py` |
| Node.js 22.16.0 (build scripts only; nothing of it ships) | Mozilla CI task `WQDMkfyOR2mM2TM-Ltv9mA` | Mozilla, from nodejs.org `node-v22.16.0.tar.gz` (sha256 `108f250f...`) | Signed chain-of-trust record | `cot-verify.py` |
| Linux sysroot (headers and libraries the build tools compile against) | Mozilla CI task `SH-2F_YZSVuPpF5BVODeUw` | Mozilla, from Debian packages at snapshot.debian.org | Signed chain-of-trust record | `cot-verify.py` |
| WebAssembly sysroot (for the libraries Firefox isolates with RLBox) | Mozilla CI task `Ok7X5fkVThygrnJkkMuTFw` | Mozilla, from wasi-sdk `935fe1acd2fc` and clang 21 | Signed chain-of-trust record | `cot-verify.py` |
| macOS 26.5 SDK | Apple, `CLTools_macOSNMOS_SDK.pkg` from swcdn.apple.com | Apple | sha512 pinned by Mozilla in `taskcluster/kinds/toolchain/macos-sdk.yml`; unpacked with Mozilla's `unpack-sdk.py` from the source tarball | `build.sh` checks sha256 and sha512 |
| MacPorts legacy-support v1.5.2 | github.com/macports/macports-legacy-support, commit `f89c155cbc2c` | Our recipe, with clang above | The git commit hash | `git` |
| Build container | Debian 12 image `debian@sha256:268fb24c...`, packages from snapshot.debian.org at `20261104T203743Z` | Debian | Debian's archive signatures; the same base and snapshot Mozilla's own build images use in this release | `build/Containerfile` |
| Compatibility patches | `patches/series` in this repository | Momiji (the old-macOS work, read in full: docs/THIRD-PARTY.md) and us, split into documented patches | Each patch's header names its origin; `patches/` and `docs/DIFFERENCES.md` | `git log patches/`; the patch files themselves |

The source tree a build compiles is Mozilla's tarball, with `patches/series` applied in order, plus what
`brand/render.py` writes from `brand/`: the branding folder (name, icon, art) and our pictures in place of Mozilla's at
the paths `brand/screens.tsv` lists, each with the sha256 of the Mozilla file it replaces.

Nothing else is read during the build: every step after the download runs in a container with the network
switched off, so an input missing from the lock stops the build.

## How our chain is pinned

Momiji's column, for comparison, is read from `.github/workflows/build-momiji.yml` and `build-momiji.conf.sh` at tag
`v153.9.0-1.esr-mj` of github.com/aobaharuki2005/firefox.

| | GloRev | Momiji 153.9.0-1 |
|:--|:--|:--|
| C and C++ compiler | Mozilla's clang, from the CI task that built it, checked against Mozilla's signed record | Mozilla's clang (`build-momiji.yml`, lines 28 to 64) |
| Rust compiler | Rust 1.94.1 as rust-lang released it (the version Mozilla ships this ESR with), unmodified | Momiji's own 1.90 build (`build-momiji.yml`, lines 81 to 86) |
| Rust standard library | Rebuilt by our recipe from rust-lang's sources with the stock compiler, for the Core 2 baseline, no source changes | Built with that compiler, for the Core 2 baseline |
| macOS SDK | Apple's package at the URL and hash Mozilla pins | Xcode on the GitHub runner (`build-momiji.conf.sh`, line 16) |
| Compiled objects | Compiled from scratch every time | Cached between runs (`build-momiji.yml`, lines 20 to 26) |
| legacy-support | A fixed commit | Its `master` branch (`build-momiji.yml`, line 119) |
| Build machine | Any Linux machine with Docker (cross-compiled, as Mozilla builds its own macOS Firefox) | A GitHub-hosted macOS runner (`build-momiji.yml`, line 11) |

## Each part in detail

### Firefox source
Mozilla publishes the source tarball and a detached GPG signature for every release. `build.sh` imports Mozilla's
`KEY` file and accepts the tarball only when the signature's primary key fingerprint is the one in the lock. The
tarball's files match Mozilla's git tag `FIREFOX_153_9_0esr_RELEASE` (commit `ddb95fa1bb32`) except for four
version-control files left out (`.gitattributes`, `.hgignore`, `.hgtags`, `.hg-annotate-ignore-revs`), an added
`sourcestamp.txt`, and one WebGPU test configuration file (`dom/webgpu/tests/cts/checkout/node.tsconfig.json`), found
by indexing the unpacked tarball against the tag with git.

### Mozilla's toolchains
Mozilla's own macOS Firefox is cross-compiled on Linux with toolchains its CI builds from source. Each toolchain is a
task whose definition lives in the Firefox source tree (`taskcluster/kinds/toolchain/*.yml`) and whose source inputs
are pinned there too (`taskcluster/kinds/fetch/*.yml`: a git revision or a URL with sha256). The task that built each
artifact is found through an index route that is a hash of its definition; `build/tools/lock-update.py` resolves those
routes the same way Mozilla's build does, so the lock names exactly the artifacts Mozilla's build of this release uses.

Each of those tasks publishes a chain-of-trust record (`public/chain-of-trust.json`) naming the sha256 of every artifact
it produced, signed by the worker that ran it (`chain-of-trust.json.sig`, Ed25519). The worker keys are published in
github.com/mozilla-releng/scriptworker, `src/scriptworker/constants.py` (read at commit `be2e0a7df577`, 2026-12-17).
`build/tools/cot-verify.py <lock>` downloads each record, checks the signature against those keys, and checks that
the signed sha256 is the one in the lock. Result for 153.9.0esr: all 7 records verify, signed by the
generic-worker key of the December 2023 rotation. `build.sh` also checks, offline, that each downloaded toolchain's
sha256 equals the one in its record.

To read a task: `https://firefox-ci-tc.services.mozilla.com/tasks/<taskId>` shows its definition, its dependencies
(the fetch tasks with the source revisions above) and its full log. The clang task, for example, was created from
mozilla-esr153 revision `edda2c7134b6`; its build script is `taskcluster/scripts/misc/build-clang.sh` with
`build/build-clang/clang-21.json` and the patches listed there.

What this establishes: the binaries are the ones Mozilla's CI produced from the public sources and scripts named in
the task definitions. What it does not: that Mozilla's CI machines were not tampered with. Mozilla ships its own
Firefox built with these same binaries, so trusting them is the same trust every Firefox user already gives Mozilla.

Rust: Mozilla's `linux64-rust-macos-1.94` task runs `taskcluster/scripts/misc/repack_rust.py`, which downloads
rust-lang's official 1.94.1 packages from static.rust-lang.org, checks rust-lang's sha256 files and GPG signatures,
and repacks them. We compared the result with rust-lang's own `rust-std-1.94.1-x86_64-apple-darwin.tar.xz`
(sha256 `15fea4fd...0a2419`, from static.rust-lang.org): all 59 files of the macOS standard library are byte-identical,
and the bundled `rust-src` is identical to rust-lang's `rust-src-1.94.1.tar.xz`. rustc reports commit `e408947bfd20`
of github.com/rust-lang/rust.

### Rust's standard library, rebuilt for Core 2
Rust's prebuilt standard library for macOS (x86_64-apple-darwin) is compiled for Penryn CPUs, which have SSE4.1. We
found SSE4.1 instructions in functions every Rust program runs, such as `core::fmt::Formatter::pad_integral` (integer
formatting). The first Intel Macs that run OS X 10.9 to 10.11 (Mid 2007 iMac, Late 2007 MacBook Pro) have Core 2
"Merom" CPUs without SSE4.1 and would stop with an illegal-instruction crash. Momiji solved this with a custom compiler.

We rebuild the library instead, with no change to the compiler or the library's source: the build step `rust_std`
runs the stock Rust 1.94.1 `cargo build -Zbuild-std` over the rust-src that ships inside the same toolchain, with
`-C target-cpu=core2` and the per-crate settings Rust's own `library/Cargo.toml` gives (`build/rust-std/Cargo.toml`:
`panic_abort` built with `-Cpanic=abort`, `compiler_builtins` in many codegen units), and puts the result in place of
the prebuilt library for this one target. Measured on every object of both libraries with `build/tools/isa-check.py`:
the prebuilt one has 20 of 1,548 standard-library functions using instructions newer than Core 2, the rebuilt one
0 of 1,769. Its 40 crates.io
dependencies are listed in the lock with the sha256 values from Rust's own `library/Cargo.lock`. `build/tools/isa-check.py`
then checks that no standard-library function in the finished `XUL` uses an instruction newer than Core 2.
`RUSTC_BOOTSTRAP=1` is set for that one step: it lets the stock compiler accept the unstable `-Zbuild-std` flag, the same
mechanism Mozilla uses to build parts of Firefox.

What OS X 10.10 lacks in Rust's library: two functions, `clock_gettime` and `fclonefileat` (both added in 10.12).
legacy-support supplies both (`fclonefileat` reports "not supported", and Rust's file copy then falls back to
`fcopyfile`, as it does on any disk without clone support).

### macOS SDK
Apple's licence does not allow redistributing the SDK, and Mozilla's own copy is private to its CI. Mozilla's build
definition for this release pins Apple's Command Line Tools package by URL and sha512, and its bootstrap unpacks that
package with `taskcluster/scripts/misc/unpack-sdk.py`. We do the same: `fetch` downloads the package from Apple, the
lock pins its sha256, `build.sh` checks Mozilla's sha512 as well, and Mozilla's script (from the verified source
tarball) unpacks it. Every builder downloads the SDK from Apple.

### legacy-support
MacPorts' legacy-support library adds functions that newer code expects and older macOS lacks. The build compiles it
from the pinned commit with Mozilla's clang, ships it next to the app as `libMacportsLegacySystem.B.dylib`, and points
each binary that needs one of its functions at it (`state/relinked-<floor>.txt` lists them with the functions each
one uses). The library chooses its functions when it is compiled, by the oldest macOS it is built for, and then
stands in for the system's own versions of them. So the build makes it twice: once for 10.10 (the main zip, for
10.10 and later, which keeps the system's own `openat` family and random number function), and once for 10.9 (a
second zip, `-macos10.9-`), which also carries `openat`, `fstatat`, `unlinkat`, `fdopendir` and one function of ours,
`CCRandomGenerateBytes` (`build/shim/omb_ccrandom.c`, which reads the kernel's random device), since Rust's standard
library calls it and 10.9 does not have it. The app's own binaries are the same in both zips.
Which of its functions our binaries use, and that each has been read, is recorded in `docs/THIRD-PARTY.md`.

### Build container
`build/Containerfile` starts from the Debian 12 image Mozilla's own build images use for this release (pinned by
digest) and installs plumbing only (python3, make, git, gpg, xz, zstd, zip) from Debian's snapshot archive at a fixed
date, so the same package versions install every time; `state/image-packages.txt` lists them. No compiler from the
container is used: the build names every tool by path.

## Keeping old releases rebuildable

Mozilla's CI keeps toolchain artifacts for about a year: the 153.9.0esr artifacts expire on 2027-11-28 (the Rust,
clang and other task artifacts all show that date). After that the URLs in the lock stop working, while the sha256
values stay valid. To keep a release rebuildable past that date, its toolchain files have to be kept somewhere: they
are all under open-source licences (clang: Apache 2.0 with LLVM exception; Rust: MIT/Apache 2.0; nasm: BSD; Node.js:
MIT; the sysroots: the licences of the Debian and wasi packages in them), so they can be mirrored next to each release
with the lock unchanged except for the URL. The SDK cannot be mirrored (Apple's licence); Apple's package URL has
stayed live for older SDKs for years, and Mozilla's definition keeps pinning it.

## Reproducibility

A build of a release commit with `build/build.sh` gives the same bytes in any folder: the zips, every file in the app,
the unstripped binaries and BUILDINFO.txt (measured on one machine; a second machine is below, under "Not yet tested"). What makes it so:

- Every input is pinned by checksum in the lock and the build runs offline, in a container made from a pinned Debian
  snapshot; times come from the lock's SOURCE_DATE_EPOCH and BUILD_DATE; `build/tools/detzip.py` writes the zips with
  fixed order, times and permissions.
- The build's own folder stays out of the app. Mozilla's path remapping (`--enable-path-remapping=c,rust`) names the
  source, object and SDK folders `/topsrcdir/`, `/topobjdir/` and `/sysroot/` in compiled code. Our recipe adds two
  things Mozilla's builds do not need, because Mozilla always builds at one path:
  - `build/mozconfig` names the Rust toolchain's standard-library source `/rustc/<commit>/`, as Rust's own builds do.
    rustc otherwise writes that folder's real path into the panic locations of standard-library code compiled into our
    crates (it maps the library's `/rustc/<commit>/` paths back to the toolchain's rust-src folder when it exists).
  - `patches/ours/0008-build-folder-out-of-app-files.patch`: about:buildconfig prints the build folder as `/omb/w`,
    the recipe's own path, and a generated file (`RFPTargetConstants.sys.mjs`) names its inputs relative to the source.

### Measured

All on one Linux machine. "Folder" is the work folder's path inside the build container
(`OMB_INNER`); each build also had its own folder on the machine and its own copy of the repository.

| Builds | Source | Folders | Result |
|:--|:--|:--|:--|
| b5, and the update pipeline's replay about four hours later | one commit, before the two fixes below | /omb/w both | zips identical: 8cb8cca8... (10.10 and later), 78ee7d81... (10.9) |
| b5, b6 | same | /omb/w and a second folder (b6) | 3 of 73 files differed in each zip (below); everything else identical |
| b7, b8 | one commit, with the two fixes below (build/mozconfig, ours/0008) | /omb/w and a second folder (b8) | zips identical: ca3adbe7... (10.10 and later), c7017514... (10.9); all 21 unstripped binaries and BUILDINFO.txt identical |

What differed between b5 and b6, and what removed it:

| File | Why it differed | Removed by |
|:--|:--|:--|
| `Contents/MacOS/XUL` | 45 paths of Rust standard-library source files, in the build's folder. The 7 extra bytes per path moved every later section of the file by one page, so the code differs only by addresses (both builds have the same 454,522 symbol names). | build/mozconfig (above) |
| `Contents/MacOS/nmhproxy` | the same, 4 paths | build/mozconfig |
| `Contents/Resources/omni.ja` | two entries: about:buildconfig (compiler paths and configure options, 18 paths) and `modules/RFPTargetConstants.sys.mjs` (a comment naming 3 input files) | ours/0008 |

`build/tools/compare-outputs.py` makes these comparisons in a few minutes (zips, files, omni.ja entries, unstripped
binaries, BUILDINFO, and how often each build's folder appears in a differing file); `build/tools/compare-builds.sh`
explains a single file's bytes with diffoscope, which takes hours on XUL.

### Not yet tested
- A second machine: other CPU counts, kernels and Docker versions. All the pairs above ran on one machine.
- The updater (`updater.app`, built since 153.9.0esr's release build): not yet built twice and compared.
- A release built with the Safe Browsing key: its omni.ja holds the key (`modules/AppConstants.sys.mjs`), so a rebuild
  matches only when given the same key, which the release itself contains (docs/VERIFY.md, section 4).

## Checking a release yourself

1. `build/build.sh <version>` on any Linux machine with Docker. It needs about 40 GB of disk.
2. `sha256sum` the zip it writes and compare with the release's published checksum.
3. `python3 build/tools/cot-verify.py build/locks/<version>.lock` to check Mozilla's signed records for the toolchains.
4. A release built with the Safe Browsing key matches only a rebuild given the same key: docs/VERIFY.md, section 4.
