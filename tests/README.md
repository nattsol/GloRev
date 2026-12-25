# Tests

Checks that say whether a build will start and work on an old Mac before a person tries it.
They need Python 3.6 or later and nothing outside the standard library, except where noted.

| What | Command | Needs a Mac | Ends with |
|:--|:--|:--|:--|
| Static check: will every binary load on macOS 10.x? | `static/check_app.py APP --os 10.10` | no | pass or fail, `--json` record |
| Smoke suite: does the browser start and work? | `smoke/smoke.py --binary BROWSER` or `--ssh HOST --app APP` | for the Mac result | pass or fail, `--json` record |
| Migration: does a Firefox 78 ESR profile open with its data? | `migration/check_migration.py ...` | for the Mac result | pass or fail, `--json` record |
| Soak: hours of ordinary browsing | `soak/soak.py ... --hours 4` | for the Mac result | pass or fail, `--json` record |
| Run the above on a test Mac over ssh, leaving it as it was | `runner/mac_runner.py --host HOST ... --go` | yes | pass or fail, private record |
| The sandbox in depth: policies per macOS version, confinement on the Mac | `sandbox/` (its own README) | some | per tool |
| Services hardening in a built app: signing, Safe Browsing key, telemetry, updater trust | `services/check_services.py APP` | no | pass or fail, `--json` record |
| Update flow: found, downloaded through GitHub-style redirects, accepted or refused | `services/update_flow.py --app-dir COPY --mar M --out F` | no (linux build) | pass or fail, JSON record |
| Our own name and art, no Mozilla marks (docs/TRADEMARK.md) | `brand/brand_check.py APP --json F` (`brand/selftest.py` proves it) | no | pass or fail, `--json` record |

Exit codes everywhere: 0 pass, 1 fail, 2 setup problem.

## Static check

`static/check_app.py` reads every Mach-O file in an app bundle (its Intel slice) and, for each macOS version
asked for, models what that version's dynamic loader does when the browser and each of its helper processes
start:

- **minimum OS**: `LSMinimumSystemVersion` in every `Info.plist` (Launch Services refuses to open the app), and
  each binary's minimum-OS load command (above the target, the compiler may have removed run-time version checks).
- **load commands** the old loader cannot read: chained fixups, the separate export trie, `LC_MAIN` before 10.8,
  the weak-lookup bind ordinal.
- **libraries**: every dylib and framework each binary links, strong or weak, resolved the way that version's
  loader resolves `@rpath`, `@executable_path` and `@loader_path` in each process; present on that version, and
  new enough (compatibility version).
- **symbols**: every imported function, variable and Objective-C class, checked against what the library it is
  bound to exports on that version, following re-exports.
- **selectors** (`--selectors`, report only): Objective-C messages sent whose selector no library of that version
  implements. Safe only when the code checks first.

Missing strong things fail. Missing weak things are warnings: the code gets NULL and must check before use.

```
static/check_app.py Momiji-Stable.app --os 10.10 --os 10.11 --json result.json
static/check_app.py "Firefox 153.9.0esr.pkg" --os 10.10
```

`APP` may be a `.app`, a folder holding one, a `.zip`, a `.pkg`, or a `.dmg` (p7zip 16 cannot read HFSX
volumes; use the `.pkg` of the same release, or mount the `.dmg`).

Helper processes. Momiji's child-process patch sets `DYLD_LIBRARY_PATH` to `Contents/MacOS` for every
helper, and its binaries rely on that to find the bundled legacy-support library. The check assumes that
by default and lists each library found only that way; `--no-helper-library-path` shows the result without it.

### Export lists: what each macOS version provides

The check compares against a list of every library, its version and its exported symbols for each macOS
version. The lists are built on your machine from Apple's own free installers and are **not part of this
repository**: Apple's licences cover those files. We publish the tool, the download addresses and their
checksums (`static/os-sources.json`); you download from Apple.

```
static/fetch_os.py 10.10            # one version: about 5.5 GB download, 2 to 5 minutes, about 12 GB temporary space
static/fetch_os.py all              # 10.7, 10.8, 10.10, 10.11, 10.12, 10.13, 10.14
```

Before reading an installer, `fetch_os.py` checks its size and SHA-256 against `os-sources.json` and checks that
its installer package is signed by Apple (`static/applesig.py`: the signature over the package's table of contents
is valid and its certificate chains to Apple Root CA, pinned by fingerprint; needs `openssl`). All seven pinned
installers passed.

Lists go to `$OMB_OS_EXPORTS`, else `~/.cache/omb-tests/os-exports/`, as `macos-10.10.json.gz` (1 to 9 MB
each). Building needs `7z` (p7zip). Sources:

| macOS | From Apple | Build |
|:--|:--|:--|
| 10.7.5, 10.8.5, 10.10.5, 10.11.6, 10.12.6 | the installer images on Apple's "download older versions of macOS" page | in `os-sources.json` |
| 10.13.6, 10.14.6 | `InstallESDDmg.pkg` from Apple's public software-update catalog | 17G66, 18G103 |
| 10.9 | Apple offers no free download | build from a 10.9 Mac or a 10.9 SDK (below) |

From a real Mac (most exact: includes its security updates) or an SDK folder:

```
osexports.py root /Volumes/Disk --os 10.9.5 --out ~/.cache/omb-tests/os-exports/macos-10.9.json.gz
osexports.py root MacOSX10.9.sdk --os 10.9 --out ...        # stub libraries and .tbd files both work
osexports.py diff A.json.gz B.json.gz                        # what differs between two lists
```

A list built from Apple's 10.10.5 installer was compared, export by export, with libSystem and libc++ copied
from a real 2010 iMac on 10.10.5: the exported names were identical in all 40
libraries; only their patch versions differed.

### Results for the two reference apps

| App | 10.7.5 | 10.8.5 | 10.10.5 | 10.11.6 | 10.12.6 | 10.13.6 | 10.14.6 |
|:--|:--|:--|:--|:--|:--|:--|:--|
| Momiji 153.9.0-1 (community build, labelled 10.7 to 10.11) | fail 4 | fail 3 | pass | pass | pass | pass | pass |
| Mozilla Firefox 153.9.0esr (official, needs 10.15) | fail 296 | fail 251 | fail 181 | fail 152 | fail 89 | fail 76 | fail 69 |

Momiji passes 10.10 and later with 44 weak imports on 10.10 that are NULL there (they need a run-time check).
On 10.7 and 10.8 its XUL strongly imports `objc_alloc`, `SecTrustSetNetworkFetchAllowed` and `AudioDeviceDuck`
(and on 10.7 `SecTaskCreateFromSelf`), which those versions do not export. We have not run it on 10.7 or 10.8.

Mozilla's failures on 10.10 are the list of what a patch set for these Macs has to fix: 26 minimum-OS settings,
4 frameworks 10.10 does not have (Metal, Vision, MediaPlayer, AuthenticationServices), a library that only loads
on macOS 11 (libonnxruntime: chained fixups), and 148 symbols in AppKit, AVFoundation, Security, CoreText,
CoreVideo, CoreGraphics, AudioToolbox, libSystem (os_log, clock_gettime), libobjc and libc++. One example of why
the check follows the loader exactly: Mozilla's XUL binds `AudioComponentFindNext` and 14 more to AudioToolbox,
while 10.10 exports them from AudioUnit, so the 10.10 loader would refuse XUL.

## Smoke suite

`smoke/smoke.py` starts the browser with a throwaway profile in one folder under `/tmp`, always with an explicit
`-profile` path, drives it over Marionette (Firefox's built-in remote control, no other software needed), and
removes the folder afterwards. Headless by default: nothing appears on screen.

| Check | Passes when |
|:--|:--|
| startup | ready (session restored, by the browser's own clock from its process start) within `--startup-budget` seconds (default 20; a 2010 iMac on 10.10.5 measured 2.3 to 3.9 s headless). A start still going after 10 s has the machine's load, busiest processes and disk written to `slow-start.txt`, and past the budget a thread sample to `slow-start-sample.txt` (Mac). A start over budget fails, and the browser is started once more so the second time stands beside the first |
| version | name, version, build ID and OS are read; not a debug build; running on the test profile |
| sandbox | sandbox compiled in, content level at least 1, and every content process is refused when it tries to open a file the main process can read (with the sandbox turned off, the same probe reads it and the check fails) |
| sandbox-per-process | (macOS) the kernel says every child process is sandboxed and its policy refuses the user's secrets: runs `tests/sandbox/probe.py` on the Mac |
| sandbox-inprocess | every content process is refused when it tries to read the profile's logins, keys, cookies and history, list the user's folders, or write a login item (`tests/sandbox/inprocess.js`; the profile gets a placeholder `logins.json`) |
| multiprocess | multiprocess on, at least one web content process |
| compositor | a compositor is in use (headless: software is fine) |
| tls | six current sites load over TLS 1.2 or 1.3 |
| tls-bad-refused | expired, self-signed, untrusted-root and TLS 1.0 sites are refused |
| pages | the sites in `smoke/pages.txt` load (one failure in ten is allowed: that is the internet) |
| media-h264, media-aac | H.264 + AAC video and AAC audio play and their clocks advance (muted) |
| webgl | WebGL 1 and 2 contexts draw a triangle and read it back; a GPU that lacks what WebGL 2 needs (transform_feedback2, on the test Mac) passes with that noted |
| webfonts, variable-fonts | a web font draws (ink matches its box glyph, not a fallback); a variable font draws thin at weight 100 and wide at 900 |
| download-quarantine | a download arrives and carries `com.apple.quarantine` (macOS only; skipped elsewhere) |
| safebrowsing-builtin | Firefox's built-in test pages are blocked |
| safebrowsing-google | Google's phishing, malware and unwanted-software test pages are blocked (needs a Safe Browsing key; ESR 153 updates through Safe Browsing v5) |
| services-defaults | the default preferences our build ships (`services/expected-prefs.json`, docs/SERVICES.md): value, not user-set, lock state; message providers off |
| new-tab | the New Tab page and the home page draw their search box and shortcuts (a missing start-up service leaves them blank) |
| extension-unsigned-refused | an unsigned extension is refused |
| extension-signed-installs | a signed extension from addons.mozilla.org installs, then is removed |
| memory | memory with five busy tabs stays under `--memory-budget` MB (default 2000). Judged by the browser's own count where it is a real size; on OS X 10.10 it is not (every process reports the same figure), so by each process's own memory as `top` and Activity Monitor give it. |
| audio-output | a page's sound output opens: a Web Audio context with no sources (digital silence) runs its clock past 0.5 s. On a Mac asleep in a dark wake the audio hardware is off ("CPU Network" only) and CoreAudio can block for minutes, so the check skips; a tab that freezes with the hardware on fails it |
| audio-output-repeat | `--sound` only: audio-output in twelve new tabs in a row, so a stream that hangs only now and then shows |
| about-support | the data about:support shows (Troubleshoot.snapshot()) comes back within 120 s; asked step by step (graphics info, audio backend, audio devices, then the whole snapshot), so a hang names its step. With the audio hardware off (see audio-output) only graphics info is asked and the check skips; the sound check asks for all of it. Run last |
| clean-quit | the browser quits when asked and leaves no process behind |
| no-crashes | no crash dump in the profile and no new macOS crash report |
| window-shown, compositor-hardware, webgl-hardware, video-on-screen | `--windowed` only |

`tools/symbolize_sample.py SAMPLE --image XUL=/path/to/unstripped/XUL [--thread main-thread]` names the frames of a
hang sample from the same build's unstripped binaries (llvm-symbolizer); on a stripped build it warns, because the
nearest exported name is usually wrong.

After every check the suite asks whether the browser and its tab still answer. A browser or tab that no longer
answers is a hang: the check fails, a sample of every thread of the hung process is kept beside the JSON record
(macOS, `hang-<check>.txt`; for a tab also the browser process it may be waiting for, `hang-<check>-browser.txt`) with
the browser's log (`hang-<check>-log.txt`), and the browser starts again on the same profile so the rest of the suite
still runs.
`clean-quit` then names the checks that needed a restart.

Expected failures: `smoke/expectations.json` lists, per build label, the checks expected to fail and the work
that will fix them (`until`). With `--label NAME`, such a failure is reported as `xfail`, and a pass as `xpass`
so the entry can be removed (`--strict` makes `xpass` fail the run). An entry can be limited to a `mode`
(headless or windowed) or `platform` (linux or mac).

```
smoke/smoke.py --binary firefox/firefox --label linux-reference --json run.json         # linux, to develop the suite
smoke/smoke.py --ssh HOST --app /tmp/run/App.app --label omb --json run.json            # a Mac over ssh
smoke/smoke.py ... --windowed                                                           # adds the window checks
smoke/smoke.py ... --only sandbox,tls --env MOZ_LOG=...                                 # a subset, extra environment
```

Over ssh, the Mac needs only its own tools (bash, curl, ditto, PlistBuddy); the suite forwards the Marionette
port through ssh using the same port number on both ends.

Fixtures (`smoke/fixtures/`) are made here by `smoke/make_fixtures.py`: two tiny fonts (a box glyph, and the same
with a weight axis) and a 3-second test pattern with a tone, encoded H.264 + AAC. The signed extension is
Mozilla's Facebook Container 2.3.12 (MPL-2.0), fetched from addons.mozilla.org and checked against the SHA-256 in
`smoke/signed-extension.json`.

## Migration

`migration/make_profile_78.py` drives the real Firefox 78.15 ESR to make a profile full of made-up data:
bookmarks in the toolbar, menu and other bookmarks (with a nested folder and a non-ASCII title), saved logins
(no primary password), cookies, history with visit counts, a site zoom level, a non-default search engine, and
a changed toolbar with the bookmarks toolbar shown. `migration/check_migration.py` opens a copy in the build
under test and checks every item.

```
migration/make_profile_78.py --firefox78 firefox-78.15.0esr/firefox --out profile78.zip
migration/check_migration.py --binary BROWSER --profile-zip profile78.zip
migration/check_migration.py --ssh HOST --app /tmp/run/App.app --profile-zip profile78.zip
```

Firefox's own upgrade from 78 to 153 removes the sidebar and Library buttons from a 78 toolbar (seen with
Mozilla's 153.9.0esr). The check reports those as `CHANGED` without failing; anything else missing fails.

## Soak

`soak/soak.py` browses for `--hours` in `--tabs` tabs (pages, scrolling, a video every few rounds, a tab
opened and closed), and every `--sample` seconds records memory twice: busy (as a user would see it) and
settled (every tab closed and replaced by a blank one, garbage collected, memory minimized: what stays behind
is what a leak looks like), plus crashed tabs, crash files and response time, written to `--log` as it goes.
It fails on any crash or crashed tab, a request slower than `--hang` seconds, busy memory over
`--memory-budget`, or settled memory growing faster than `--growth-budget` MB per hour after `--warmup` minutes.
A growth figure needs a run of hours: in the first half hour settled memory still rises as caches fill.

## Running on a test Mac over ssh

`runner/mac_runner.py` wraps the smoke suite for a Mac reached over ssh and leaves the Mac as it was:

1. Starts only when the Mac is idle (asleep, or awake with no keyboard or mouse input for `--idle-min` seconds: 300
   headless, 900 windowed) and not busy. On a Mac that was awake, a small watcher runs there for the length of the test:
   any input stops the test browser within about a second, and the run cleans up and counts as no result.
2. The Mac downloads the app zip itself and checks its SHA-256; nothing large is copied over ssh.
3. Records, before and after, every place a browser run can leave something: the app's Application Support,
   Preferences, Saved Application State and Caches entries, crash reports, every `profiles.ini` and `installs.ini`,
   the LaunchServices database, the default web browser setting, the Dock and Recent Items.
4. Runs the smoke suite with a throwaway profile under `/tmp`, an explicit `-profile`, never the default browser
   or the Dock.
5. Stops its processes, removes the app's LaunchServices record, deletes what the run created, deletes the run
   folder, records again, and reports anything still different.

Also recorded: the effective default handlers (asked of LaunchServices), the Dock, other browsers' app bundles
(`--watch-apps`, file by file), the test app's update folder, `/tmp`, and the apps with windows on screen before and after (names only), so a window the run leaves open or a crash box shows.
A shipped policy with `DisableDeveloperTools` locks `remote.policy.disabled` and so turns off the remote control the
tests use; the runner takes that one policy out of the throwaway copy and says so (`--keep-policy` leaves it).
`--sandbox-logging` starts the browser with `MOZ_SANDBOX_LOGGING=1` and collects the sandbox's denials afterwards
(`sandbox/denials.sh`). Test profiles are always throwaway: Marionette's recommended preferences, when used, are
written into a profile's prefs.js, so an existing profile is never driven.

Learned on the test iMac (OS X 10.10.5):
- A sleeping Mac answers ssh only after a dark wake (network on, display off): ssh retries its connect, and
  `caffeinate -s` holds the Mac awake in the dark while a command or the test browser runs. The idle counter resets on
  those dark wakes, so "idle" is read from the sleep state (`pmset -g systemstate` without Graphics);
  the idle time counts only when the Mac is fully awake. The watcher that stops a run (`--stop-if-active`) likewise acts
  only on a full wake.
- The run waits while another test browser (an app running from /tmp) is up, and while the Mac is busy.
- The throwaway copy gets its own bundle ID (`.omb-test` appended), so it never shares preferences, saved state or a
  LaunchServices record with an installed copy of the same app.
- `--fake-home` starts the browser with `CFFIXED_USER_HOME` inside the run folder. On 10.10.5 this moved the
  browser's whole app data folder there (an app whose data folder is named "Firefox" would otherwise write into the
  installed Firefox's folder; a helper the browser starts as it quits did write there, into the fake home).
- Installed browsers are recorded by metadata only: which entries exist, file counts and newest times of their
  crash and ping folders, size and time of their profile lists and app bundles. Nothing of theirs is opened, and the
  clean-up never deletes inside their folders; a crash report is removed only when it names the run folder.
- Clean-up waits for every process from the run folder (including the one started at quit), unregisters the app and
  every app inside it from LaunchServices, removes a preferences file through `defaults delete` (cfprefsd caches it),
  and strips ACLs before deleting the run folder (folders created through the fake home get "everyone deny delete").
- `sandbox-inprocess` runs only with `--fake-home` (against decoys) or `--allow-inprocess`: without the decoy
  home, a failing sandbox really opens files in the Mac's home folder.

## The signed-update test

`update/update_test.py` proves that an installed build updates itself with its own updater (docs/UPDATES.md, section
4a). On a test Mac it runs through the runner, which installs the earlier build and keeps every rule above:
`runner/mac_runner.py --host H --put EARLIER.zip --sha256 ... --fake-home --update-test SPEC --go`. SPEC names the new
build's signed complete update, an update signed with a throwaway key, and the build ids; the release tail writes it.
The test serves both updates from the machine running it to the Mac's `127.0.0.1` through ssh, so nothing is copied
in advance, and everything it makes stays under the run folder. Its record is `update.json`, one entry per check
(`refused.*` for the throwaway key's update, `updated.*` for the real one).

The updater's switch of the staged copy runs as the browser's next start would run it, without the relaunch after it:
on OS X before 10.15 that relaunch goes through Launch Services without the environment, which would take the test copy
out of its decoy home and add it to Recent Items.

Here, against another browser: `update/update_test.py --binary /path/to/firefox --workdir DIR --spec SPEC --json OUT`
(`--standin` when that browser trusts other keys: the update it is offered must then be refused).

- `--full-wake SECONDS` (with `--smoke-args '--sound --only audio-output,media-h264-sound,media-aac-sound,audio-output-repeat,about-support --env
  MOZ_LOG=AudioStream:4,cubeb:4'`) is for hearing that sound can play, which a sleeping Mac cannot show: it runs only
  when the Mac is asleep and nothing has fully woken it or lit its display since its last sleep, or when it is awake and
  idle (then its audio hardware is on, and nothing below about waking applies). It declares user
  activity for at most SECONDS (the display lights, the audio hardware comes on), runs the sound checks on digitally
  silent files, reads the volume before and after without changing it, and puts the Mac back to sleep, also if the
  runner dies (atexit).

It prints the exact commands and changes nothing unless given `--go`. Its record goes only to `--out`, outside
the repository, because it holds paths on the Mac.
