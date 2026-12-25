# Inputs that are neither Mozilla's nor ours

Most of the browser is Mozilla's source, taken from Mozilla's signed release tarball, and the toolchains are
Mozilla's own builds (PROVENANCE.md). This page lists everything else that ends up in, or changes, the app, and
whether each piece has been read in full before a build containing it was published.

Rule: a third-party change is read in full before any build that contains it goes to users. A new release of
any input below means reading what changed in it, all of it, before it enters the series or the lock file.

| Input | What we use | Pinned at | Read in full? | By whom, when |
|:--|:--|:--|:--|:--|
| Momiji's old-Mac changes | `patches/compat/` (20 patches), and `patches/excluded/` for reference | `v153.9.0-1.esr-mj` = `9dbe8be31f32593fce1c72b5d41ae1042067013f`, github.com/aobaharuki2005/firefox | Yes: all 11 commits, every line (338 files) | The maintainers, 2026-12-17, and again while splitting it into these patches |
| One later Momiji fix | `ours/0012` (video encoder) | `16ed37e41e2c3bf895c6045923372136e7cdab9a`, same repository | Yes, every line | The maintainers, 2026-12-25 |
| The variable-font code inside Momiji's changes | `compat/0011` (`gfx/2d/LegacyMacFont.cpp` and its callers), Momiji pull request #55 | as above | Yes | as above; it is the one new parser of web content in the series, so it is read again on every change |
| macports-legacy-support | `libMacportsLegacySystem.B.dylib`, linked into the binaries that call functions OS X 10.10 lacks | `v1.5.2` = `f89c155cbc2ca8714e4ada66c11b222353e8d87a`, github.com/macports/macports-legacy-support | The functions our binaries can bind: yes (below). The rest of the library: no, and no build of ours binds it | 2026-12-17 |
| Rust's standard library, rebuilt for the Core 2 instruction set | Linked into every Rust crate | The Rust release Mozilla's toolchain ships (build/locks) | Not ours to read: it is the Rust project's source, compiled unchanged by our recipe | PROVENANCE.md |
| Apple's macOS SDK | Headers and link stubs | build/locks | Apple's; not shipped in the app | PROVENANCE.md |
| Mozilla's unofficial-branding images | Placeholder app icons until our own art exists | in Mozilla's tarball | Mozilla's (MPL) | |

## macports-legacy-support v1.5.2: what our binaries can bind

The library is built for OS X 10.10 (`LEGACY_MIN` in the lock file). For that target it defines only functions
10.10 lacks (thresholds in `include/MacportsLegacySupport.h`) and passes every other call through to the system's
own libSystem, which it re-exports. Our build links it only into binaries that import one of its own functions.

Known callers before the first build of ours:

- Rust's standard library 1.94.1 imports `clock_gettime` and `fclonefileat` (both macOS 10.12), measured on the
  library Mozilla's toolchain ships.
- `compat/0006` calls `pthread_chdir_np` and `pthread_fchdir_np` when it starts a child process in a working
  directory on macOS before 10.15.
- Momiji's own build, targeting 10.7, also bound `clock_gettime_nsec_np`, `getentropy` and `sysconf`.

Read in full at `f89c155`, with what each does on 10.10:

| Function (file) | What it does on 10.10 | Notes |
|:--|:--|:--|
| `clock_gettime`, `clock_gettime_nsec_np`, `clock_getres`, `clock_settime`, `timespec_get` (`src/time.c`) | `CLOCK_REALTIME` from `gettimeofday` (microseconds); process and thread CPU time from `getrusage` and the kernel's `__thread_selfusage`; `CLOCK_UPTIME_RAW` (what Rust's `Instant` uses) from `mach_absolute_time`; `CLOCK_MONOTONIC` and `_RAW` from the emulated `mach_continuous_time` below; unknown clocks fail with `EINVAL` | Plain arithmetic, a checked 64x64 multiply for the mach time scale. `clock_settime` only sets `CLOCK_REALTIME` through `settimeofday`, which needs root |
| `mach_continuous_time`, `mach_continuous_approximate_time` (`src/time.c`) | Uptime plus an estimated sleep offset: boot time (`sysctl kern.boottime`) subtracted from the time of day, minus mach time, sampled five times | Runs once as a load-time constructor in every process that loads the library. If `sysctl kern.boottime` is refused (a sandbox policy that does not allow it), the offset stays zero and is recomputed on each later call until it succeeds. Sandbox: allow that read or expect repeated denials from any `CLOCK_MONOTONIC` caller |
| `getentropy` (`src/getentropy.c`) | Reads the requested bytes from `/dev/urandom` in a loop, retrying on `EINTR`; if the device cannot be opened or read, prints an error and ends the process | Never returns weak or partial randomness. The descriptor is opened once, without close-on-exec, and kept open; child processes do not inherit it because `compat/0006` spawns children with Apple's close-by-default flag on 10.8 and later |
| `pthread_chdir_np`, `pthread_fchdir_np` (`src/pthread_chdir.c`) | Direct system calls `__pthread_chdir` and `__pthread_fchdir`, present in the kernel since 10.5 | Change only the calling thread's working directory |
| `fclonefileat`, `clonefileat`, `clonefile` (`src/clonefile.c`) | Always fail with `ENOTSUP` (no copy-on-write cloning before APFS) | Rust's `std::fs::copy` treats `ENOTSUP` as "fall back to `fcopyfile`" (library/std/src/sys/fs/unix.rs at Rust 1.94.1), so copies still work |
| `sysconf` (`src/sysconf.c`) | Answers `_SC_PHYS_PAGES` from `sysctl hw.memsize` divided by the page size; every other name goes to the system's own `sysconf`, found with `dlsym(RTLD_NEXT)` (the library aborts if it cannot find it) | Wraps every `sysconf` call in a relinked binary, not only the one name |
| `os_unfair_lock_lock`, `_trylock`, `_unlock` (`src/os_unfair_lock.c`) | Forward to `OSSpinLock` | Only matters if a binary imports them; none known |
| dispatch helper `GET_OS_FUNC` (`src/util.h`) | `dlsym(RTLD_NEXT, name)` once, cached; `abort()` if missing | Used by `sysconf` |

Defined for a 10.10 target but not read, because nothing known calls them: `fsgetpath`, `setattrlistat`,
`utimensat`, `futimens`, `open_memstream`, `fmemopen`. Before a release, the recipe's relink step lists each
binary's actual imports from the library (`shim-defines.txt` and the binaries it relinks); any function not in
the table above is read before that build ships.

Our build uses `v1.5.2`, without `-D_MACPORTS_LEGACY_ALLOW_INSECURE_CCRANDOM=1`.
