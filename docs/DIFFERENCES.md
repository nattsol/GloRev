# How our source differs from Firefox and from Momiji

Our browser is Mozilla's Firefox 153.9.0 ESR, built from Mozilla's signed source tarball, plus the patches listed
in [`patches/series`](../patches/series), applied in that order, plus our branding folder. Nothing else in the
source is changed. This page lists every change and why it is there.

Each patch opens with its own header: what it does, why an old Mac needs it, which macOS versions it serves, where
it came from, whether it touches anything security-relevant, and how to tell it works. Read the header for detail;
this page is the map.

[`tools/prove-series.py`](../tools/prove-series.py) checks the claims on this page mechanically:

- the series applies, in order and with no fuzz, to Mozilla's release, and every file it touches is identical in
  Mozilla's signed tarball and in Mozilla's git tag;
- Mozilla's release, plus our `compat/` patches, plus the Momiji changes listed below as not carried, gives exactly
  Momiji's tagged source, tree for tree. So `compat/` holds Momiji's old-Mac work and nothing else, and the list
  of what we leave out is complete;
- every patch has a full header, and this page names every patch that is not in `compat/`.

The OS-version tags used below:

| Tag | Releases | Our support |
|:--|:--|:--|
| 10.7-10.8 | OS X Lion, Mountain Lion | Not supported: our builds target 10.9 and later, so this code is compiled but never runs |
| 10.9-10.11 | Mavericks, Yosemite, El Capitan | 10.10 is tested on a real Mac; 10.9 and 10.11 by static checks |
| 10.12-10.14 | Sierra, High Sierra, Mojave | Static checks |

## 1. Differences from Mozilla's Firefox 153.9.0 ESR

### 1.1 Old-Mac compatibility carried from Momiji (`patches/compat/`)

Firefox requires macOS 10.15. These 20 patches make it build for, load on, and work on older systems. All of it is
Momiji's work on top of Mozilla's release (much of it Mozilla's own older code, restored), split by topic so each
part can be read and carried on its own. The hunks are Momiji's exactly; anything we change in them is a separate
patch in `ours/`.

| Patch | What it does | macOS | Security-relevant |
|:--|:--|:--|:--|
| 0001-build-old-macos-deployment-target | Configure, compile and link for a target below 10.15; weak-link newer frameworks; link CoreUI | all three tags | low |
| 0002-app-icon-from-icns-only | App icon from the .icns file only (no Xcode asset catalog) | all | no |
| 0003-cocoa-os-version-checks-and-sdk-declarations | Restores the OS-version helpers and SDK declarations later patches use | all | no |
| 0004-runtime-locks-threads-files-old-macos | Allocator lock, thread priorities, download quarantine key, file checks | all | low |
| 0005-js-jit-executable-memory-intel-macs | JIT memory through the generic mmap path on Intel Macs; write-xor-execute kept | all | yes |
| 0006-ipc-socket-transport-and-process-launch | Socket IPC transport and older child-process launch below 10.12 | all | yes |
| 0007-rlbox-shared-lock-10.9-10.11 | Firefox's own lock for RLBox where std::shared_mutex is missing | 10.9-10.11 | low |
| 0008-osclientcerts-old-security-apis | Keychain client certificates with run-time loading of 10.12 APIs | 10.7-10.8, 10.9-10.11 | yes |
| 0009-graphics-opengl-compositor-webgl | OpenGL compositor and WebGL fallbacks, old GPU driver workarounds | all | moderate |
| 0010-fonts-coretext-old-macos | Web fonts and system fonts through older CoreText and Skia paths | all | moderate |
| 0011-fonts-variable-instancing-before-10.13 | New code: variable web fonts instanced with HarfBuzz before 10.13 | all | yes |
| 0012-native-aqua-theme-coreui | Native Aqua controls drawn through Apple's CoreUI | all | no |
| 0013-windows-menus-input-appkit-old-macos | Windows, menus, input, clipboard and other AppKit calls guarded by version | all | low |
| 0015-accessibility-old-macos | Accessibility without newer AppKit calls | all | no |
| 0016-app-startup-launch-services-old-macos | Apple Events URL opening, Launch Services, about:support, profile manager | all | low |
| 0017-media-videotoolbox-runtime-linking-and-vda | VideoToolbox, CoreMedia and CoreVideo loaded at run time | all | yes |
| 0018-camera-microphone-capture-old-macos | Camera listing and capture permission without 10.14 and 10.15 APIs | all | yes (privacy) |
| 0019-screen-capture-permission-before-10.15 | Screen sharing allowed to ask the user on 10.14, which has no OS permission | 10.12-10.14 | yes (privacy) |
| 0020-audio-midi-coreaudio-old-macos | CoreAudio, dispatch and CoreMIDI calls in the Rust audio crates | all | low |
| 0021-updater-old-macos | Updater fallbacks (compiled only when the updater is built) | all | yes, when built |

### 1.2 Our own changes (`patches/ours/`)

| Patch | What it does | Why |
|:--|:--|:--|
| ours/0001-cargo-lock-foreign-types.patch | Adds the Cargo.lock lines for the dependencies the font and client-certificate patches add | Momiji's tree lacks it and lets cargo rewrite Cargo.lock during the build; we keep Mozilla's `--frozen` |
| ours/0002-minimum-macos-follows-deployment-target.patch | Info.plist's minimum macOS follows the real build target | Momiji says 10.7 for every build; a 10.9 build would launch on 10.7 and crash |
| ours/0003-restore-widget-listener-null-check.patch | Puts back a null check compat 0013 drops | A crash on display changes |
| ours/0004-brand-vendor-and-profile-folder.patch | Vendor and profile folder from our branding | Never share, upgrade or lock another Firefox's profile |
| ours/0005-brand-own-feature-names.patch | "Firefox View" and five other features named after our browser | Mozilla's trademark policy (TRADEMARK.md) |
| ours/0006-rust-feature-gates-for-stock-compiler.patch | The audio crates build with Mozilla's stock Rust | Momiji uses a custom compiler; we use Mozilla's |
| ours/0007-rlbox-lock-from-mozglue.patch | The RLBox lock for macOS before 10.12 (compat 0007) is built on mozglue's read-write lock instead of libxul's | SoundTouch stays in the WebAssembly sandbox, as in stock Firefox (Momiji's tree moves it out; with it in, the build failed to link until this patch) |
| ours/0008-build-folder-out-of-app-files.patch | about:buildconfig names the build folder /omb/w wherever the build ran; a generated file names its inputs relative to the source | Two builds of one release in different folders give the same bytes (PROVENANCE.md, "Reproducibility") |
| ours/0009-updater-helper-install-log-before-10.11.patch | When installing the update helper fails, the browser logs it with NSLog on OS X 10.9 and 10.10 and with os_log from 10.11 on | 10.9 and 10.10 have no os_log: the call would crash the browser where it should show the "download the new version" notice (UPDATES.md, section 4) |
| ours/0010-dmg-install-no-elevated-copy.patch | A copy started from a disk image that cannot be copied into Applications shows Firefox's "install failed" dialog instead of asking for an administrator password; Mozilla's disk-image install helper is left out of the app | The elevated copy carried from Momiji calls a function Firefox has renamed (it did not compile with the updater built), and 153.9.0esr's updater no longer does that copy, so the password would be asked for nothing. Nothing starts the helper, and it needs macOS 10.12 (the static check fails 10.10 and 10.11 on it) |
| ours/0012-video-encoder-media-frameworks.patch | CoreMedia and CoreVideo are loaded before the video encoder uses them | Without it a page that encodes video (WhatsApp Web, some video calls) crashes its tab. Momiji's fix, newer than the release compat/ comes from |
| ours/0013-updater-system-log-before-10.11.patch | The updater writes to the system log only on macOS 10.11 and later | 10.9 and 10.10 have no os_log, and the updater called it before anything else, so it crashed at every start. The published 153.9.0esr has this fault: it offers no updates and must be replaced by hand once (UPDATES.md, section 4b) |
| ours/0015-video-color-constants-before-10.14.patch | Color constants for HDR and wide-gamut video are read only on the macOS versions that have them | On older ones reading them crashes the tab: BT.2020 video on 10.10, video with HDR metadata up to 10.12 |

The series carried ahead for 153.10.0esr (`patches-next/`, docs/UPKEEP.md) adds two more, for updater code Mozilla
changed after 153.9.0esr. `ours/0011-updater-xpc-before-10.12.patch`: the new helper code links to a symbol that
exists from macOS 10.12 and calls a method from 10.11, so without it the updater would not load on 10.9 to 10.11.
`ours/0014-updater-log-file-before-10.13.patch`: the updater opens its log with a function macOS has from 10.13 on, so
without it the updater would crash on 10.9 to 10.12.

`patches/ours/brand.mozconfig` passes the names from `brand/brand.conf` to the build.

### 1.3 Security and services (`patches/hardening/`)

Written and kept by the sandbox and services work; their headers and [SERVICES.md](SERVICES.md) give detail.

| Patch | What it does |
|:--|:--|
| hardening/sandbox-01-policies-old-macos.patch | The macOS sandbox policies, with Mozilla's own rules for 10.9 to 10.14 restored, so the sandbox runs on these systems |
| hardening/sandbox-02-off-before-10.9.patch | Sandbox off only on 10.7 and 10.8, where Mozilla never shipped policies |
| hardening/sandbox-03-audio-remoting-wakeup-before-10.13.patch | Audio played for sandboxed pages works on 10.12 and earlier: the event-loop library under Firefox's audio remoting registers its wake-up event once on macOS, as it did until July 2026 |
| hardening/services-default-prefs.patch | Stock protections as default preferences |
| hardening/services-normandy-healthreport-off.patch | Normandy and the health report compiled out, and with them Mozilla's data-reporting code (MOZ_DATA_REPORTING); Nimbus, which Normandy starts in Firefox, is started without it, because New Tab waits for it |
| hardening/services-mar-certs-pem.patch | The updater trusts our signing certificates, not Mozilla's |
| hardening/services-mar-certs.patch | Our two update-signing certificates (public halves; written by `update/make-mar-keys.sh`) |
| hardening/services-update-url.patch | Configurable update address |

`patches/hardening/services.mozconfig` sets the matching build options (extension signing required, Safe Browsing
key, updater, update channel id and update address).

#### Operating-system sandbox, by macOS version

Stock Firefox confines web pages, media decoding, graphics, networking and helper processes with macOS's sandbox
(Seatbelt). Momiji builds with the sandbox compiled out. Ours has it on.

| macOS | Processes sandboxed | Level | Differences from Mozilla's policies |
|:--|:--|:--|:--|
| 10.15 and later | content, RDD, GPU, socket, utility, media plugin | Mozilla's: content 3, GPU 1, the others always on | none: every policy evaluates to Mozilla's rules, checked by tests/sandbox/sbpl.py same |
| 10.12 to 10.14 | all of the above | same | the rules Firefox 115 ESR used on these releases: names these systems lack are guarded; video-decoder XPC rules only on 10.13 and later, Metal compiler only on 10.14, audio component registrar only on 10.13 and later; rules Mozilla added after dropping 10.14 apply on 10.15 and later only |
| 10.10 and 10.11 | all of the above | same | as for 10.12 to 10.14, plus, as Firefox 78 ESR had: the font service and font-file read rule (the font server issues no sandbox extensions for fonts on 10.11 and earlier) in the content and GPU policies |
| 10.9 | all of the above | same | as for 10.10, plus, as Firefox 78 ESR had: every sysctl read allowed (10.9 has no sysctl-name filter) in the content, RDD and GPU policies, xpcd for video decoding, no TCSM sysctl write |
| 10.7 and 10.8 | none | 0 | the sandbox is off at run time on these releases only. Mozilla never shipped these policies there, there is no test machine, so it is untested there |

Audio, on every macOS version where the sandbox is on: Mozilla's design, unchanged. Pages never open the audio
hardware themselves; the browser's main process plays their sound for them ("audio remoting", AudioIPC), and
Firefox turns remoting on whenever the content sandbox is on, whatever `media.cubeb.sandbox` says
(dom/media/CubebUtils.cpp). On 10.9 to 10.12 that needed one fix, hardening/sandbox-03. The vendored mio 1.2.4 crate,
which AudioIPC's event loop runs on, adds and triggers its wake-up event (kqueue EVFILT_USER with NOTE_TRIGGER) in one
call on macOS. Kernels before macOS 10.13 clear the trigger flag before the event's attach routine reads it
(xnu-2782 to xnu-3789, bsd/kern/kern_event.c; xnu-4570 for 10.13 reads the saved flag), so the first request to the
audio loop was never seen: on OS X 10.10 about:support froze the browser when it listed audio devices, and pages with
audio or video never finished loading. The patch restores mio 1.2.2's macOS code, which mio shipped on every macOS
from 2019 to July 2026: register the event once, then trigger it. It changes nothing in what any process may do.
mio itself restored the same registration for FreeBSD for the same reason. Momiji's
`media.cubeb.sandbox` change is not carried (excluded/0013).

Relaxed compared with Mozilla's own policies, and only on the versions named: the font rules on 10.9 to 10.11 and
the sysctl and xpcd rules on 10.9, all as Mozilla itself shipped them for those releases; the GPU process gets the
same font rules on 10.9 to 10.11 (Mozilla began sandboxing the GPU process after it dropped 10.14). Narrowed: the
rules for services those releases do not have.

Evidence: tests/sandbox/README.md. Static: every policy uses only names that the sandbox compilers of
OS X 10.10.5, 10.11.6, 10.12.6, 10.13.6 and 10.14.6 define (read from Apple's installers), and only names Firefox 78
ESR used on 10.9. On a 2010 iMac on OS X 10.10.5: the system's own sandbox compiler accepts all 19 of
our policy variants and rejects all 19 of Mozilla's unpatched ones ("unbound variable: nvram*"). A build with the
sandbox on (a GloRev build with patches/hardening/, headless, the Mac asleep): the test suite passes; every child
process is sandboxed (content level 3, RDD, socket, utility), content processes are refused the profile's secrets
and the home folder's files, about:support answers in 0.5 s with the effective level 3 and lists the same audio devices
through audio remoting as an unsandboxed build, and H.264 with AAC and AAC alone play.
With the Mac fully awake, sound output starts through audio remoting: the audio clock runs at 44,100 Hz and H.264
with AAC and AAC alone each open one output stream with no audio error. The wake-up test (tests/sandbox/waker/) on the
same Mac: mio 1.2.4 as Mozilla ships it delivers 3 of 6 wakes (the first, third and fifth are lost), with
hardening/sandbox-03 6 of 6. Every sandbox refusal logged in these runs is one the policies intend;
tests/sandbox/README.md lists the kinds. Not yet run on hardware: the GPU and media-plugin processes (a headless
browser starts neither, so their policies are proven on 10.10 only by the system's compiler accepting them), a
windowed session, and OS X 10.9 and 10.11 to macOS 10.14 (static checks only).

### 1.4 Branding (`brand/`)

Not a patch: `brand/render.py` writes a branding folder (`browser/branding/omb`) from `brand/brand.conf`, starting
from Mozilla's `browser/branding/unofficial` text files. The app's name, bundle ID, vendor and profile folder come
from `brand/brand.conf`. Every image comes from `brand/art/`: the GloRev icon, wordmark, document and disk icons and
logos, made from one SVG by `brand/art/src/make.py`. In the same step it replaces, at their paths in Mozilla's tree, the
115 pictures inside the app that show Mozilla's fox, Kit, the Firefox logo or the logo of another Mozilla product or
service (`brand/screens/`, listed with the sha256 of each Mozilla file in `brand/screens.tsv`): with an illustration of
ours that does that screen's job, the mark where the picture stands for the browser itself, a neutral one-colour glyph,
or an empty picture of the same size. Compared with Mozilla's unofficial branding it leaves out `devtools.selfxss.count`, so the developer
console's "paste" guard stays on, and turns on the two legacy font preferences compat 0011 needs.

### 1.5 Build options

`build/mozconfig` differs from Mozilla's release configuration where an old Mac needs it (deployment target 10.9,
Core 2 instruction set) and where Mozilla's own services would not fit a non-Mozilla build (no crash reporter).
See [build/README.md](../build/README.md).

## 2. Differences from Momiji 153.9.0-1

Momiji ([github.com/aobaharuki2005/firefox](https://github.com/aobaharuki2005/firefox), tag `v153.9.0-1.esr-mj`) is
Mozilla's same release plus 11 commits. We carry its old-Mac work (`compat/`, section 1.1) hunk for hunk. Below is
everything else in Momiji's tag, and why we do not carry it. Each item is kept in `patches/excluded/` so it can be
read, restored or compared; whole files we do not carry are listed with their git blob IDs in
`patches/excluded/MANIFEST`.

### 2.1 Defaults we keep at Mozilla's values (not carried)

| Not carried | What Momiji does | Why not |
|:--|:--|:--|
| excluded/0002-extension-signing-off.patch | Lets unsigned extensions install | Signing stays required (services) |
| excluded/0003-healthreport-normandy-downgrade-off.patch | Turns off the health report, Normandy and profile-downgrade protection | The health report and Normandy are compiled out by hardening/services-normandy-healthreport-off; downgrade protection stays on because it guards the profile |
| excluded/0004-soundtouch-outside-rlbox.patch | Runs the SoundTouch audio library as native code instead of inside RLBox's WebAssembly sandbox | No old-Mac reason found; restored only if a build or run on 10.10 shows the stock layout fails |
| excluded/0013-audio-remoting-off-macos.patch | Pages play audio from the content process (`media.cubeb.sandbox` false on macOS) | No effect with the sandbox on, which every macOS version we run on has; Mozilla's audio remoting works there with hardening/sandbox-03 |
| excluded/0001-sandbox-policies-momiji.patch | Sandbox policy edits, compiled out in Momiji | Replaced by hardening/sandbox-01, which restores Mozilla's own rules and widens nothing on newer systems |

Also not carried, from Momiji's build file (`.github/workflows/build-momiji.conf.sh`, part of `momiji-ci` below):
`--disable-sandbox`, `MOZ_REQUIRE_SIGNING=` (signing off), `--disable-updater` as a permanent choice, a custom Rust
compiler, and a moving branch of macports-legacy-support. Our recipe pins every input (PROVENANCE.md).

### 2.2 Build-host and tooling changes (not carried)

| Not carried | What it is | Why not |
|:--|:--|:--|
| excluded/0005-child-dyld-library-path.patch | Sets DYLD_LIBRARY_PATH for every child process | Needed by Momiji's packaging; ours links the legacy library with loader-relative names |
| excluded/0007-build-host-macos-ld-classic.patch | Apple's ld-classic linker, host-tool and run-path changes | Momiji builds on a Mac; we cross-compile on Linux with Mozilla's clang and lld |
| excluded/0008-old-rust-compiler-shims.patch | Shims for Rust older than 1.81 | Firefox 153 needs a far newer Rust; they cannot take effect |
| excluded/0009-momiji-build-tooling.patch | cargo `--offline` in cbindgen, git source stamp, mach telemetry forced off | ours/0001 makes `--offline` unnecessary; we build from the tarball; the recipe sets DISABLE_TELEMETRY |
| excluded/0010-no-effect-changes.patch | 10.6-only code, rewritten checksum files, an unused include | No effect on any build; one of them (`quinn-udp`) switches off cargo's file check |
| excluded/0006-crashreporter-old-macos.patch | Crash reporter compatibility | The crash reporter is not built |
| excluded/0012-code-only-for-os-x-10.7-10.8.patch | The VDA video decoder, the old printer list, Lion and Mountain Lion fixes, Objective-C subscript rewrites | Our builds target 10.9, so this code could never run (section 3) |

### 2.3 Momiji's own identity (not carried)

| Not carried | What it is |
|:--|:--|
| excluded/0011-momiji-version-and-about-text.patch | Momiji's version string (153.9.0-1.esr-mj) and About-window wording. Our displayed version stays 153.9.0esr: a version not ending in "esr" makes Firefox stop treating the build as an ESR, which changes extension, search and Remote Settings defaults |
| `momiji-branding` (MANIFEST, 64 files) | Momiji's name, icons and branding preferences |
| `momiji-ci` (MANIFEST, 2 files) | Momiji's GitHub Actions workflow and build configuration |
| `legacy-font-tests` (MANIFEST, 9 files) | A test harness and font fixtures for the variable-font patch, not used by the build |

### 2.4 What we have that Momiji does not

- Everything in `ours/` and `hardening/` (sections 1.2 and 1.3): among them the macOS sandbox on 10.9 and later,
  extension signing required, and the means for Safe Browsing with a key of our own and for signed updates
  (SERVICES.md and UPDATES.md say which of these a given release has on).
- A build from pinned inputs with Mozilla's own toolchains (`build/`, PROVENANCE.md).
- This page, the per-patch headers, and the proof script.

## 3. Code for OS X 10.7 and 10.8

Our builds target 10.9. The parts of Momiji's work that could only run on 10.7 and 10.8 are not carried
(`excluded/0012-code-only-for-os-x-10.7-10.8.patch`): the VDA video decoder, the printer list through older CUPS
calls, Lion's realloc fix, the updater's pre-10.8 nib loading, the cc crate's 10.7 floor, and the Objective-C
subscript rewrites. Still in the series, because they sit inside code newer systems run: the 10.7 process-launch
fallbacks (compat 0006), the Lion and Mountain Lion OpenGL and WebGL workarounds (0009), the version branches in
the theme and window code (0012, 0013), and the run-time sandbox switch for 10.7 and 10.8 (hardening/sandbox-02).
