# Build recipe

`build/build.sh <version>` turns a Firefox ESR version into the finished app for old Macs, from inputs that are all
pinned in `build/locks/<version>.lock`. It needs Linux, Docker, about 40 GB of free disk and 1.5 to 3 hours.

    build/build.sh 153.9.0esr                 # everything
    build/build.sh 153.9.0esr fetch           # only download (the one phase with network)
    FORCE=1 build/build.sh 153.9.0esr package # redo one phase

Output in `<work>/out/`: `<Name>-<version>-macos-x86_64.zip` (macOS 10.10 and later) and
`<Name>-<version>-macos10.9-x86_64.zip` (the same app with legacy-support built for 10.9), each with its `.sha256` and
an `.app-files.sha256` list, `BUILDINFO.txt`, and `unstripped/` (the binaries before stripping, for naming crash
and hang samples). `<work>` defaults to `../omb-work/<version>`
next to the repository (`OMB_WORK` to change it); downloads are kept in `../omb-dl` (`OMB_DL`).

| File | What it is |
|:--|:--|
| `build.sh` | The recipe. Phases: image, fetch (network on), prepare, compile, package (network off). |
| `Containerfile` | The build environment: Debian 12 at a fixed snapshot, plumbing only. |
| `mozconfig` | Firefox build options. Every tool by path; names from `brand/brand.conf`. |
| `locks/<version>.lock` | Every input, with sha256 or commit. |
| `tools/lock-update.py` | Writes the toolchain lines of a lock from Mozilla's task data for a release. |
| `tools/cot-verify.py` | Checks Mozilla's signed chain-of-trust records for the locked toolchains. |
| `tools/isa-check.py` | Checks that Rust standard-library code in a binary stays within the Core 2 instruction set. |
| `tools/detzip.py` | Writes the zip with fixed order, times and modes. |
| `tools/build-report.py` | Prints each step's wall time, CPU time, memory and disk. |
| `tools/compare-builds.sh` | Compares two builds file by file, with diffoscope for each difference. |
| `rust-std/Cargo.toml` | Settings for rebuilding Rust's standard library for Core 2 (step rust_std). |
| `shim/omb_ccrandom.c` | `CCRandomGenerateBytes` for the 10.9 legacy-support library. |

Where each input comes from and how to check it: `docs/PROVENANCE.md`.

## A new Mozilla ESR point release

1. Unpack its source tarball and run `./mach taskgraph tasks -k fetch -k toolchain -J --output-file tasks.json -p params.json`
   (`params.json`: `{"level":"3","files_changed":[]}`) in it.
2. `python3 build/tools/lock-update.py tasks.json` prints the toolchain and SDK lines; `--std-crates
   <rustc>/lib/rustlib/src/rust/library/Cargo.lock` prints the Rust standard library's crates.
3. Copy the previous lock to `locks/<new version>.lock`, replace those lines, and update the source lines (URL, sha256
   of the tarball, `.asc` and `KEY`), `MOZ_TAG`, `MOZ_COMMIT`, `SOURCE_DATE_EPOCH` and `BUILD_DATE`.
4. `build/build.sh <new version>`.
