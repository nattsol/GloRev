# Sandbox tests

Our build runs Firefox's macOS sandbox (Seatbelt) on, at Mozilla's levels, on OS X 10.9 and later
(patches/hardening/sandbox-01 and sandbox-02). These tools show that the policies can work on each macOS version
before a build exists, and that a running build is confined.

| Tool | Runs on | Needs a build | Proves |
|:--|:--|:--|:--|
| `sbpl.py check` | any machine | no | every policy uses only sandbox names that version defines |
| `sbpl.py same` | any machine | no | on macOS 10.15 and later our policies are Mozilla's, rule for rule |
| `sbnames.py` | any machine | no | builds the name list for a version from Apple's free installer |
| `compile-on-target.sh` | the Mac | no | the Mac's own Seatbelt compiler accepts every policy |
| `probe.py` | the Mac | yes | every child process is sandboxed; its policy refuses the user's secrets |
| `inprocess.js` | the Mac (Marionette) | yes | content processes really fail to open those files |
| `denials.sh` | the Mac | yes | what the sandbox refused during a run, counted |
| `waker/` | the Mac | no (a Firefox source tree) | the audio event loop's wake-ups arrive (patches/hardening/sandbox-03) |
| `xul_waker.py` | any machine | yes (the XUL, stripped is fine) | the build's machine code carries sandbox-03's wake-up, not mio 1.2.4's |

## Why a policy can fail on an old macOS

A Seatbelt policy is a small Scheme program that the system compiles each time a process starts its sandbox. If it
names an operation, filter or constant the running system does not define, compiling fails, and Firefox ends that
child process on purpose ("Sandbox initialization failed"). Mozilla's 153 policies name `nvram*` (every process type),
`xpc-service-name`, `with-filter` and `iokit-registry-entry-class`, none of which OS X 10.10 defines. Mozilla's own
Firefox 115 ESR and 78 ESR guarded or version-gated exactly these names; our sandbox-01 patch restores those guards.

## Static checks (no Mac needed)

The exact vocabulary of a macOS version comes from that version's own compiler
(`/usr/lib/libsandbox.1.dylib`, whose embedded Scheme prelude defines every filter and constant) and kernel extension
(`Sandbox.kext`, whose table lists every operation). `sbnames.py` reads both out of Apple's free installer:

    python3 tests/sandbox/sbnames.py extract InstallMacOSX.dmg --os 10.10 --out os/10.10
    python3 tests/sandbox/sbnames.py names os/10.10 --json os/names-10.10.json

Then, for a Firefox source tree with our patches applied:

    python3 tests/sandbox/sbpl.py check SRC --names os/names-10.10.json --os 1010
    python3 tests/sandbox/sbpl.py same MOZILLA_SRC SRC --os 1015 --os 1100 --os 1300 --os 1500 --os 2600

`check` evaluates each process type's policy the way `Sandbox.mm` assembles it (content with and without the audio
and file addends, RDD, GPU, socket, utility with and without the Apple-media addend, media plugin), with the
parameters `Sandbox.mm` passes to that type, and reports every name it would evaluate that the version does not
define. A name used under `(defined? 'name)` is followed down both branches. Without `--names`, `--ref TREE` takes
the names a release that shipped sandboxed on that version evaluates there (Firefox 78 ESR for 10.9 to 10.11, 115 ESR
for 10.12 to 10.14).

Results on 153.9.0esr:

| macOS | Sandbox compiler | Our policies | Mozilla's unpatched policies |
|:--|:--|:--|:--|
| 10.10.5 | Sandbox-358.20.5 (Scheme prelude, exact vocabulary) | every name defined | every process type uses `nvram*`, which 10.10 lacks; content, RDD and GPU also `xpc-service-name`, `with-filter`, `iokit-registry-entry-class` |
| 10.11.6 | Sandbox-460.60.2 (string table) | every name defined | content, RDD and GPU: `xpc-service-name`, `with-filter`, `iokit-registry-entry-class` |
| 10.13.6, 10.14.6 | Sandbox-765.70.1, 851.270.1 | every name defined | every name defined |
| 10.9 | no free installer | only names Firefox 78 ESR used on 10.9 | |
| 10.15 and later | | equal to Mozilla's, rule for rule (`same`) | |

From 10.11 on, Apple's compiler is a C implementation whose filter names are a string table and whose `-regex` and
`-prefix` forms are generated; `sbnames.py` takes every identifier-like string from it, a superset, and the check
for those versions also passes `--ref` with the Firefox release that shipped there, for generated core names such
as `subpath`.

Defining a name is necessary, not sufficient: argument forms and filter-operation pairs are checked only by the real
compiler, which `compile-on-target.sh` runs.

## On the Mac, without a build

    python3 tests/sandbox/sbpl.py emit SRC --os 1010 --no-log --out policies       # on the build machine
    bash compile-on-target.sh policies                                             # on the Mac, about 20 s

Each policy is compiled by `sandbox-exec` with the parameters Firefox passes and applied to `/usr/bin/true`, which
every Firefox policy refuses to start; exit 71 with "/usr/bin/true ... Operation not permitted" therefore means
"compiled", and a compile error exits 65 with the compiler's message. Emitting Mozilla's unpatched tree the same way
gives a control set that should fail on 10.10.

Measured on OS X 10.10.5: all 19
of our policy variants compiled; all 19 of Mozilla's unpatched variants failed with "unbound variable: nvram*", in
every process type.

## On the Mac, with a build

Start the build from a temporary folder with a throwaway profile, denial logging on, and Marionette:

    START=$(date +%s)
    MOZ_SANDBOX_LOGGING=1 /private/tmp/omb/Browser.app/Contents/MacOS/<exe> -profile /private/tmp/omb/profile \
      -no-remote -new-instance -headless -marionette &

Put a placeholder `logins.json` in the profile before starting, so the profile-secret checks have a file to refuse.
Then:

1. The smoke suite (tests/smoke) with its sandbox check, plus `inprocess.js` run through Marionette in the chrome
   context (`{"home": ..., "profile": ..., "app": ...}`): every content process must fail to read the profile's
   logins, keys, cookies and history, list Documents, Desktop and Mail, read the login keychain, and write anywhere;
   and must succeed reading the two control files.
2. `python probe.py --app /private/tmp/omb/Browser.app --profile /private/tmp/omb/profile`: every child process
   sandboxed (content, RDD, GPU, socket, utility, media plugin when present), the same refusals checked from outside
   by the kernel's own evaluation, per process type.
3. Ordinary use while denials are recorded: a list of ordinary pages, an H.264 and AAC MP4, a VP9 video, a playback-rate
   change on audio (SoundTouch, which runs inside RLBox's wasm sandbox in the content process), web fonts and
   variable fonts, WebGL, a download, print to PDF.
4. `bash denials.sh $START plugin-contain`: every denial, counted. Each one is explained in docs/DIFFERENCES.md or
   fixed.
5. about:support (or `Troubleshoot.snapshot()` through Marionette): "Content Process Sandbox Level" 3 and "Effective
   Content Process Sandbox Level" 3.

Where denials are recorded: OS X 10.9 to 10.11, the system log (`/var/log/system.log`): on 10.9 lines from
`sandboxd` ("([PID]) name(PID) deny OP ARG"), on OS X 10.10.5 lines from the kernel itself ("Sandbox:
plugin-container(PID) deny OP ARG"); macOS 10.12 and later, the unified log (`log show --predicate 'sender ==
"Sandbox"'`). `denials.sh` reads all three. A child process's name in those lines is `plugin-container` (the
kernel's 16-character name; some tools cut it to 15), so match `plugin-contain`. Under heavy logging the kernel's
lines can interleave character by character; such lines do not parse and are left out of the counts.

`probe.py` asks about two homes when the browser was given a decoy one (the test runner's `CFFIXED_USER_HOME`). The
policies' home is the browser's `HOME` environment variable (Sandbox.mm passes `getenv("HOME")`), so the socket
process may read the real home's login keychain (Mozilla's `home-subpath "/Library/Keychains"` rule) and no
process may read the decoy's. `sandbox_check` only evaluates the policy: no file in either home is opened.

A child process turns its sandbox on while it starts, before it is given any content. `probe.py` asks again, for up to
15 seconds in all, about a child it finds unsandboxed, and fails it only if it stays so (`test_probe.py`).

## The audio event loop on 10.12 and earlier (`waker/`)

With the content sandbox on, Firefox plays page audio in the main process through AudioIPC, whose event loop runs on
the mio crate. `waker/build.sh SRC OUT` builds a six-wake test against the mio a Firefox tree vendors (needs the
build recipe's rustc, macOS SDK and clang; see the script). On a Mac before 10.13, mio 1.2.4 as Mozilla vendors it
delivers wakes 2, 4 and 6 only (the kernel drops the trigger of an event added in the same call); with
patches/hardening/sandbox-03 all six arrive. The program prints `RESULT n of 6 wakes delivered` and exits 0 only for
6 of 6. It reads and writes nothing. Measured on a 2010 iMac on OS X 10.10.5: unpatched 3 of 6 (wakes 1,
3 and 5 lost), patched 6 of 6.

`xul_waker.py XUL` checks a build without a Mac: mio builds each of its kevents as one 64-bit constant, so the
unpatched trigger (EV_ADD|EV_ONESHOT) and the patched registration and trigger are byte patterns in the machine
code. Measured on 153.9.0esr: a XUL built without sandbox-03 has the unpatched trigger in 4 places and fails; the
waker test built with and without the patch passes and fails as expected.

## What OS X 10.10.5 refuses in a normal run

Measured on the test Mac (a GloRev build with patches/hardening/, the full smoke suite, `MOZ_SANDBOX_LOGGING=1`):
about 2,100 kernel lines in five groups. Each is a refusal the policies intend; none matches a function the suite
found missing.

| Group | Processes | What is refused | Why it happens |
|:--|:--|:--|:--|
| The probes | content | the profile's logins, keys, cookies and history; the decoy home's Documents, Desktop, Mail, keychain, profile list; writes to LaunchAgents, Documents and /private/tmp | `inprocess.js` and the smoke suite's canary asking for them on purpose |
| Process start-up | every sandboxed process | `com.apple.system.logger` (system log), `com.apple.windowserver.active` (content), `com.apple.distributed_notifications@Uv3`, shared memory `/tmp/com.apple.csseed.N`, `sysctl-read kern.proc.pid.<own pid>`, `/private/var/db/DetachedSignatures` | frameworks reaching for services that neither Firefox 78 ESR's 10.10 policy nor Mozilla's 153 policy allows; the callers treat the failure as "unknown" (process start time, "is a debugger attached?") |
| LaunchServices without its server | socket (about 340 lines), Apple media utility | `com.apple.CoreServices.coreservicesd`, then LaunchServices' preference files, every application bundle in /Applications (file-read-data in the socket process, metadata in the utility), /Volumes, `com.apple.SecurityServer`, `com.apple.system.opendirectoryd.membership` | with its server refused, 10.10's LaunchServices scans /Applications itself, and every read of it is refused too; what in these processes calls LaunchServices is not pinned down |
| Path metadata | utility (about 200 lines each) | metadata of `/System`, `/tmp`, `/`, `/etc`, `/var`, `/Library` | Mozilla's utility policy reads under /System/Library and /usr/lib but, unlike the content, RDD, GPU and socket policies, grants no metadata on their parent folders; 10.10's path resolution asks for them. AAC decoding works regardless |
| Garbled | any | a few lines | two kernel messages printed at once; they do not parse |

A tab that hangs makes thousands of `kern.proc.pid.<own pid>` lines (its hang monitor asks about a debugger about
once a second): a count far above about 25 for one process points at a hang, not at the policy.

## What we expect on OS X 10.10, per process type

| Process | Policy on 10.10 | Expected | What to watch |
|:--|:--|:--|:--|
| Content (web pages), level 3 | Firefox 78 ESR's 10.10 rules plus Mozilla's later string-only additions | works; no functional denials | audio: with `media.cubeb.sandbox` false the content process opens CoreAudio itself (Firefox 78's setup); with Mozilla's default true, audio is played by the parent, to be tested |
| RDD (video and audio decoding) | Mozilla's 153 rules, 10.12-and-earlier gates from 115 ESR | VP8, VP9, AV1 (software, no system services) work | H.264 through VideoToolbox: codec loading may consult the Security framework's MDS files; Momiji's tree allows them below 10.15 |
| Utility (Apple AAC decoding) | Mozilla's 153 rules | works | same codec-loading question as RDD |
| GPU (compositing, WebGL) | Mozilla's 153 rules, newer-only rules gated | most uncertain: Mozilla never sandboxed it below 10.15 | a crash at start falls back to compositing in the main process, so the probe must find the GPU process alive and sandboxed |
| Socket (networking) | Mozilla's 153 rules; Apple's 10.10 profiles use the same socket rules | works | |
| Media plugin (OpenH264) | Firefox 78 ESR's rules | works | Widevine itself does not run on 10.10 |

The legacy IPC and the compatibility library do not change this. Each child does its Mach check-in (sending its task
port to the parent) before it starts its sandbox; the IPC channel is a socket the child inherits at launch, which the
sandbox does not mediate (Mozilla's own 153 uses the same socket channel on macOS by default); and the compatibility
library is loaded by dyld from inside the app bundle when the child starts, before the sandbox, from a folder every
policy may read. Its functions that run inside sandboxed children read `/dev/urandom` and the sysctl values
`hw.ncpu`, `hw.activecpu` and `hw.memsize`, all allowed. Its one read the policies do not allow, `kern.boottime`
(for its `mach_continuous_time`), happens in a load-time constructor: the child's `main()` loads XUL and the library
before `XRE_InitChildProcess` starts the sandbox (ipc/app/MozillaRuntimeMain.cpp), so it runs unsandboxed and is
not retried. A `sysctl-read kern.boottime` line in `denials.sh` output would mean the library was loaded after the
sandbox started, which is worth a look.
