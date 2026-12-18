# Moving to the next ESR line

Mozilla starts a new Extended Support Release line about once a year; ESR 153 followed ESR 140 by 13 releases, when
Mozilla released every 4 weeks. Since Firefox 155 (2026-09-01) Mozilla releases every 2 weeks, and ESR point releases
ship on the same days, so a year now holds about 22 to 26 releases. Mozilla's release calendar lists 175.0 as the next
ESR, on 2027-06-29, and the last ESR 153 release, 153.27, on 2027-09-07 (https://whattrainisitnow.com/calendar/, read
2026-12-17; past release dates: https://product-details.mozilla.org/1.0/firefox.json, read the same day). The ten weeks
of overlap let the move be planned rather than rushed. This page says which of our patches will be hard to
carry, how that was measured, and what each would cost to redo.

## How it was measured (2026-12-17)

Three measurements, on the series as committed that day (32 patches; the series has grown since):

1. **Churn over one ESR cycle.** For the files each patch touches, the lines Mozilla changed between the ESR 140
   and ESR 153 release tags (`FIREFOX_140_0esr_RELEASE` to `FIREFOX_153_0esr_RELEASE`), and the share of the
   patch's hunks that sit on or within three lines of a line Mozilla changed. A hunk Mozilla touched in the last
   cycle is likely to be touched again in the next.
2. **A forward rehearsal.** `tools/series.py rehearse --onto FIREFOX_162_0_1_RELEASE`: the series carried to the
   newest Mozilla release today, nine releases past 153: 9 of the 22 releases between ESR 153 and ESR 175, about
   40% of the way. Expect more conflicts by 175 than this rehearsal shows. Each patch
   is applied strictly, then file by file with a three-way merge, and every file that still conflicts is listed.
3. **What the community build already had to do.** Momiji keeps a second branch that follows Mozilla's regular
   releases (tags `v156.0-mj` to `v160.0.2-mj`). Its port to Firefox 158 to 160 shows work that a clean text apply
   cannot show.

A patch-level rehearsal was also run backwards, onto 153.8.0esr (the routine-update case): 31 of 32
patches apply cleanly. The one conflict is in `compat/0004` (`xpcom/base/nsMacPreferencesReader.mm`): Momiji
rewrites, for OS X 10.7, code that Mozilla only added in 153.9.0, so going backwards it has nothing to apply to.
Routine point releases inside one ESR line are cheap. They come every 2 weeks: 25 scheduled in 2027, plus
unscheduled fix releases (5 on the ESR lines of the last 12 months: 140.7.1, 140.9.1, 140.10.1, 140.10.2, 153.5.1).

## Results

Ordered by expected cost at the next ESR, highest first. "Hunks hit" is measurement 1; "Conflicting files" is
measurement 2 (files that neither applied nor merged three-way). Cost is our estimate of the time to carry the
patch, including reading Mozilla's change and a build; it is derived, not measured.

| Patch | Hunks hit (140→153) | Churn (lines) | Conflicting files onto 162.0.1 | Cost to redo | Why |
|:--|:--|:--|:--|:--|:--|
| compat/0012-native-aqua-theme-coreui | 82 of 111 (74%) | 3,336 | 3: nsNativeThemeCocoa.mm, nsLookAndFeel.mm, browser.css | 1 to 3 days | 2,500 restored lines in the file Mozilla edits most among ours; nothing upstream to compare with |
| compat/0006-ipc-socket-transport-and-process-launch | 24 of 34 (71%) | 919 | 0 | 1 to 2 days | Applies cleanly onto 162, but Momiji's port to 158 to 160 had to add `ipc/chromium/src/base/shared_memory_posix.cc` (647 lines): Mozilla changed shared memory on macOS after 153. Expect a build failure, not a text conflict |
| compat/0013-windows-menus-input-appkit-old-macos | 60 of 162 (37%) | 4,299 | 6: nsCocoaWindow.mm, nsCocoaUtils.mm, VibrancyManager.mm, nsDragService.mm, nsMacSharingService.mm, SharingUtils.sys.mjs | 4 to 16 hours | Many small guards in busy files |
| compat/0009-graphics-opengl-compositor-webgl | 32 of 68 (47%) | 3,508 | 4: NativeLayerCA.mm, CompositorOGL.cpp, MacIOSurfaceImage.cpp, webrender gl.rs | 4 to 16 hours | Mozilla keeps reworking the macOS compositor; if it drops the OpenGL compositor, this becomes a port, not a rebase |
| compat/0010-fonts-coretext-old-macos and 0011-fonts-variable-instancing-before-10.13 | 6 of 59, 5 of 34 | 1,535, 4,817 | 4 each (ScaledFontMac.cpp in both; gfxCoreTextShaper, font.rs, gfxMacFont.cpp, gfx/2d/moz.build, StaticPrefList.yaml) | 4 to 12 hours | Few hunks hit, but the files move; 0011 is new code with one upstream author to ask |
| compat/0004-runtime-locks-threads-files-old-macos | 23 of 38 (61%) | 7,183 | 4: memory/build Mutex.cpp, Mutex.h, RadixTree.h; MacStringHelpers.mm | 2 to 6 hours | jemalloc's lock code is reworked often |
| compat/0017-media-videotoolbox-runtime-linking-and-vda | 24 of 68 (35%) | 412 | 3: AppleDecoderModule.cpp, AppleVTDecoder.cpp, AppleVTEncoder.cpp | 2 to 8 hours | Less if the 10.7-only VDA decoder (1,035 lines) is dropped first |
| compat/0016-app-startup-launch-services-old-macos | 8 of 28 (29%) | 2,680 | 2: nsCommandLineServiceMac.mm, nsOSHelperAppService.mm | 1 to 3 hours | |
| compat/0018, 0019 (capture, screen capture) | 2 of 20, 0 of 1 | 208, 177 | 1 each: nsCocoaUtils.mm | 1 to 2 hours | Same file as 0013 |
| compat/0001-build-old-macos-deployment-target | 9 of 12 (75%) | 1,695 | 1: cc crate checksum (regenerate) | 1 to 3 hours | The framework list in toolkit/library/moz.build moves often |
| compat/0020-audio-midi-coreaudio-old-macos | 10 of 43 (23%) | 1,559 | 3, all `.cargo-checksum.json` (regenerate) | 1 to 4 hours | Mozilla re-vendors these crates; the edits must be redone on each new version |
| compat/0002, 0021; ours/0002, 0005, 0006 | | | 1 each, small | under 1 hour each | Makefile.in, launchchild_osx.mm, brandings.ftl, rust.mk lines |
| hardening/sandbox-01, sandbox-02 | | | 3: Sandbox.mm, SandboxPolicySocket.h, SandboxSettings.cpp | part of the sandbox upkeep | |
| Clean onto 162.0.1 | | | 0 | | compat/0003, 0005, 0007, 0008, 0015; ours/0001, 0004; services patches; ours/0003 and services-update-url merged three-way |

Totals onto 162.0.1 (measured): 11 patches clean, 2 merged three-way, 19 with at least one conflicting file. The
rehearsal's full report and the carried patches are reproducible with the command above.

## What lowers the cost

- **Drop the 10.7 and 10.8 code first** (DIFFERENCES.md section 3). Our builds target 10.9, so none of it runs.
  It removes about 1,250 lines from what has to be carried and read, including the VDA decoder, and the
  Objective-C subscript rewrites that caused the one conflict going back to 153.8.
- **Start from Momiji's release-following branch.** It carries the same work to Mozilla's regular releases (tags
  `v156.0-mj` to `v160.0.2-mj`). When the
  next ESR ships, compare our carried series with Momiji's tag for it (`tools/series.py rehearse` to carry ours,
  then read Momiji's diff for the conflicting files) before writing anything new. Every change taken from there is
  read in full first, as for this line (THIRD-PARTY.md).
- **Rehearse early and often.** Run `tools/series.py rehearse --onto <newest Mozilla release tag>` every few
  releases (every 4 to 8 weeks at the 2-week rhythm) between now and June 2027, so conflicts arrive a few at a time.

## The yearly move, step by step

1. Fetch the new ESR tag into a blobless clone (`tools/prove-series.py --fetch` does this for the current tags; the
   same `git fetch --filter=blob:none` works for any tag).
2. `tools/series.py rehearse --git DIR --onto <new tag> --report rehearsal.txt --export carried/`.
3. For each conflicting file: `tools/series.py materialize --git DIR --onto <new tag> --worktree WT`, fix the file,
   commit, rerun until every patch is committed; then `tools/series.py export` writes the patches back.
4. Update `patches/UPSTREAM` (Mozilla tag and commit; Momiji's tag for the same release, if any), rebuild
   `excluded/` against Momiji's new tag, and run `tools/prove-series.py` until it passes.
5. Build, run the static checks for every supported macOS version, then the smoke tests on a real 10.10 Mac.
