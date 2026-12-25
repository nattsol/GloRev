# Upkeep: keeping a release current with Mozilla's ESR

Mozilla ships a point release of Firefox ESR about every two weeks, and an unscheduled one when a security fix cannot
wait. A routine release needs no one: the watcher notices it, builds it, checks it, tests it overnight on a real old Mac,
signs it and publishes it. Someone is needed only when a step fails, and for the yearly move to a new ESR line (the
table "What still needs someone, and when" at the end of this page).

    release/release.py watch            # runs when Mozilla has a new point release of our ESR line
    release/release.py run 153.10.0esr  # the same for one version you name
    release/release.py tail             # the rest, for each finished draft: the test on a real Mac, signing, publishing
    release/release.py tail --list      # where each draft stands (status: what was built last, what failed)

Requirements: Linux with Docker, Python 3.9 or later (python3-cryptography for the chain-of-trust check and for
signing), git, gpg, about 45 GB of free disk, and the export lists for the static check (tests/static/fetch_os.py 10.10
10.11 10.12 10.13 10.14 makes them once from Apple's free installers; point OMB_OS_EXPORTS at them). The tail also
needs ssh to a test Mac running OS X 10.10 ("The release tail" below) and, for publishing, gh signed in with write
access to the repository. The other settings are in the docstrings of release/release.py and release/tail.py.

## A routine release

1. **The draft is made for you.** release/release.py watch (run regularly, or by hand) notices the
   release on product-details.mozilla.org, then: downloads Mozilla's source and checks its signature against the key
   the previous lock pins; applies our patch series to it strictly; writes the new lock from Mozilla's own data;
   builds both packages; runs every check that needs no Mac; writes release notes from Mozilla's security advisories;
   and leaves a folder in OMB_RELEASE_HOME/drafts/<Name>-<version>/ whose STATUS says BUILT AND CHECKED. A clean build
   takes 1.5 to 3 hours. The draft is queued for the tail.
2. **The test on a real Mac** (release/release.py tail, phase mactest), on the next night, while the test Mac
   sleeps: the headless smoke suite, and the silent sound check when the sound-output code changed. About 15 to 30
   minutes (the suite took 7 minutes on a 2010 iMac, measured). It fills the "Tested on a real Mac" line of NOTES.md.
3. **Signing** (phase sign): SHA256SUMS over every release file, signed (SHA256SUMS.minisig) with the project's key,
   which is held in memory for the moment of signing and never written anywhere (docs/VERIFY.md, check 2).
4. **Publishing** (phase publish): a GitHub release named v<version>, with NOTES.md as its text and the signed files
   attached, read back and checked. Publishing is switched on by one setting, OMB_PUBLISH=1; while it is off, the
   phase writes PUBLISH-PLAN.md, saying exactly what it would publish, and stops.

The checks, the carry audit (CARRY-AUDIT.md, when the series was
carried) and the test decide; NOTES.md, CHECKS.txt and LOCK-CHANGES.txt stay in the draft for anyone who wants to read
them. When Mozilla's advisory is not out yet, STATUS says NOTES INCOMPLETE; the sign phase refreshes the notes each
night and signs once they are complete.

## Before release day

Mozilla builds each point release from its ESR branch (esr153 for 153.x). release/release.py tip rehearses our series
onto that branch's newest commit, and the watcher runs it once a day when nothing new is out: when a patch stops
applying there, you hear about it (event tip-conflicts, report state/TIP-CHECK-esr<n>.txt) weeks before the release
that will carry the change, so the carry (as for exit 13 below) can be done ahead and the release-day run goes clean.
Carry ahead into patches-next/, never into patches/ (which must keep applying to the release we ship):

1. tools/series.py materialize --git <mozilla.git> --onto <the branch commit> --worktree /tmp/carry; resolve each
   conflicting file by reading both sides; tools/series.py export --git <mozilla.git> --onto <commit> --branch
   "$(git -C /tmp/carry rev-parse HEAD)" --out patches-next (export keeps every patch's original header).
2. Write patches-next/CARRY: LINE (the ESR line), ONTO (the commit), FROM (patches/'s tag), CONFLICTS (the files you
   resolved). Commit.
3. tools/carry-recheck.py --git <mozilla.git> says whether patches-next/ still applies to the branch; the watcher's
   daily tip check runs it and tells you when it stops applying.

On release day, when patches/ no longer applies, release/release.py tries patches-next/ on Mozilla's signed source and
adopts it, as its own commit with --commit, only if every patch applies with no fuzz, every header is complete and
unchanged, the series lists the same patches, and the carry audit (release/carry.py) shows that what the patches add
and remove changed only in the files in conflict. CARRY-AUDIT.md goes into the release draft: it is what a reader of
third-party changes reads for this release. tools/prove-series.py then skips the Momiji equality (it holds at the
commit patches/UPSTREAM's MOMIJI_ANCHOR names, where it still runs); the carry audits carry the proof forward.
Commits the pipeline makes use the repository's configured git identity, with their dates in UTC.

## An unscheduled release

The same steps: the watcher treats 153.5.1esr like any point release. When it skipped one (two releases came out
between two looks), it builds only the newest, and NOTES.md lists the advisories of every release it covers.
Mozilla's advisories mark which fixes are urgent; publish the same day when the advisory says an issue is exploited.

## When a run fails

Every failure ends with an exit code (the docstrings of release/release.py and release/tail.py list them) and a
FAILED.md in the run folder (for the tail: tail/<version>/FAILED.md), and sends the event failed: what failed, where the evidence is, the usual fix, and the command that resumes. Finished phases are kept, so a
resume does not rebuild what already worked. The usual fixes, in the order they are likely:

### A patch no longer applies (exit 13)

Mozilla changed a file one of our patches touches. FAILED.md names the patch; with OMB_FX_GIT set, series-rehearse.txt
in the run folder lists every patch as clean, merged three-way, or in conflict, and carried/ holds the series carried
onto the new release with the conflicting files left out.

    tools/series.py materialize --git <mozilla.git> --onto FIREFOX_153_10_0esr_RELEASE --worktree /tmp/carry
    # fix each conflicting file by reading both sides; git add; git commit (the message is prepared); repeat
    tools/series.py export --git <mozilla.git> --onto FIREFOX_153_10_0esr_RELEASE --branch "$(git -C /tmp/carry rev-parse HEAD)"
    tools/prove-series.py --git <mozilla.git> --tarball <source tarball>
    git commit; release/release.py run 153.10.0esr

A three-way merge that applies cleanly still counts as a change to read: the run stops for it on purpose. Read the
merged hunk against Mozilla's change before committing it. A patch that touches security code (its header says
Security:) gets a second reader.

### A signature or checksum does not verify (exit 12)

Do not work around it. Delete the named files from the run's source/ folder and from the download cache, and run again
once. If it still fails: Mozilla publishes its release key's fingerprint; if Mozilla changed keys, a person checks the
new key through a second channel, puts its fingerprint in the lock (set MOZ_KEY_FPR), and says so in the notes.

### The lock could not be written (exit 14)

Mozilla's data for the release did not read the usual way: a toolchain task missing from the index, an expired
artifact, a renamed build image, a changed SDK. lock/lock.log in the run folder has the command and its output.
Compare the task graph (lock/taskgraph/tasks.json) with the previous release's, then fix build/tools/lock-update.py or
release/lockgen.py. The run also stops when a lock for that version is already committed and the new one differs:
lock/differs-from-committed.diff shows how.

### The build failed (exit 15)

logs/build-<phase>.log in the run folder; FAILED.md quotes its end and names the step. Compile errors after a Mozilla
change are fixed in the patch that touches that code (as for exit 13). A failure in the image phase is usually Debian's
snapshot service; in fetch, the network. Resume with the same command: when nothing was committed since the run's
snapshot it keeps the finished steps; when the repository moved (a fix was committed), the run starts over from the new
commit, so the build always comes from the commit BUILDINFO.txt names. `--fresh` starts over in any case.

### A check failed (exit 16)

checks/CHECKS.txt in the run folder lists every check. Do not publish. The static check (state/static-check-<floor>.txt
in the build folder) names each missing symbol, the binary that binds it, and the macOS version that lacks it: usually
a new Mozilla call to a function old macOS lacks, fixed in a compat patch the way the existing ones do it. A services
check that newly fails means a hardening patch no longer does its job.

### The test on the real Mac failed (exit 18)

tail/<version>/FAILED.md names the records: mac/<night>-<part>/ holds the runner's mac-run.json (step verify-clean
lists anything left behind), smoke.json (every check) and run.log. A check that failed there and passed for the
previous release is a regression: fix it in the patch series, and the pipeline builds again. A failure from outside the
build (a web page the suite loads changed, the Mac's network) is not: release/release.py tail --version <version>
--retry queues the same draft for the next night. Anything left behind on the Mac is removed by hand,
from the exact paths listed, and only then is the hold file removed.

### Signing failed (exit 19), publishing failed (exit 22)

Never worked around. A missing tool or setting is fixed and the phase run again (release/release.py tail --version
<version> --only sign, or --only publish). A key that is not the one in keys/minisign.pub is a key change. A release
that is half up is finished or deleted by hand on its release page first.

### A tool or input is missing (exit 10), the network failed (exit 11)

Install what is named, or wait. The watcher retries network failures on its next run, up to six times.

## The release tail

release/release.py tail runs on the maintainers' machine.
It takes the newest queued draft through three phases, records each in OMB_RELEASE_HOME/tail/<version>/tail.json, and
never redoes a finished one. An older draft that a newer release overtook is marked superseded. At the night's slot,
before the Mac is checked, the command in OMB_TAIL_BEFORE may queue a newer finished build in the draft's place (a
release candidate, marked by CANDIDATE.txt in its folder); that build is the one tested, and a candidate is tested and
signed but never published.

A run that did something ends with one more event, tail-done. Its path, state/TAIL-LAST.txt, starts with one line that
sums up the run (what was tested, signed, held or published, what failed, or why there was no test that night) and
holds the detail below it, so a notify command can send one notice a night and only log the events before it. A run
with nothing to do sends nothing, and a release held because publishing is off is announced once, not every night.

### The test on a real Mac (mactest)

The test Mac is a 2010 iMac on OS X 10.10.5, the oldest macOS we support. It holds none of the project's signing keys
and is sent none: it gets the build under test and the test suite. Tests run only while it is idle (asleep, or awake
and unused for two hours with its display off), and leave nothing behind:

- **When.** Inside a night window (OMB_MAC_WINDOW), at a one-hour slot: the tail picks the hour inside the window
  with the least display activity in the Mac's power log. release/release.py tail --slot shows tonight's slot and why. One try per night.
- **Only while it is idle.** Asleep (pmset -g systemstate shows no Graphics), with nothing having fully woken it or lit
  its display since it last went to sleep; the idle counter says nothing then, because our own connection resets it. Or
  awake, with its display off and no keyboard or mouse input for OMB_MAC_IDLE_MIN seconds (7200): a Mac whose sleep is
  switched off, or that a scheduled power-on woke, stays like that for days. A watcher on the Mac then stops the test
  within about a second of any input.
- **Any doubt means no run that night**, and the next night tries again: the Mac busy, another test browser running, the build not copying cleanly, or the Mac waking fully during
  the run (the runner stops within 15 seconds and cleans up). OMB_MAC_STALL_NIGHTS nights in a row (4) without a result
  send the event mactest-stalled.
- **The headless suite**: tests/runner/mac_runner.py with a decoy home folder, the test copy under its own bundle id,
  the installed browsers recorded before and after (OMB_MAC_RUNNER_ARGS), and every file the run made removed, then a
  second record compared with the first to prove it. Nothing is installed and nothing outside the run's own folder in
  /tmp is written.
- **Not idle at the slot**: the Mac used lately, woken since it last slept, or not answering is looked at again every
  OMB_MAC_RECHECK_MIN minutes (45) while the window still has an hour left.
- **The sound check**, only when the sound-output code changed since the last build that passed it on that Mac. It
  counts as changed when, between the two builds: Mozilla changed a file on the path in release/audio-paths.txt (cubeb,
  CoreAudio, AudioIPC and the mio event loop it waits on, the audio stream and graph driver code, the macOS content
  sandbox); Mozilla changed a preference block naming cubeb or AudioIPC in its default preferences; one of our patches
  that touches that path, or whose added or removed lines name it, was added, removed or changed; build/mozconfig
  changed a sound-related line; or the comparison could not be made (no record, a Mozilla tag that cannot be fetched),
  since a doubt counts as a change. Over ESR 153's ten point releases, Mozilla's changes alone would have called for
  it three times (153.1, 153.2 and 153.9; measured with this rule). It plays only digitally silent files, never changes
  the volume, and puts a Mac it woke back to sleep. Sound is checked only with the audio hardware on:
  in a dark wake ("CPU Network") it is off, CoreAudio can keep a caller waiting for a minute or more, and the headless
  suite skips audio-output and all of about-support that asks for audio devices; the sound check runs both.
  OMB_MAC_SOUND=always or never overrides the rule.
- **A failed suite, or anything left behind on the Mac, stops the release** (exit 18): FAILED.md names the records.
  Anything left behind also sets the hold below, so nothing more runs on that Mac until someone has looked.
- **The hold.** While the file OMB_MAC_HOLD exists (its text says why), no test touches the Mac. Removing it is the
  only way to start again.

What each kind of night does on the Mac:

| Night | What happens on the Mac | What shows |
|:--|:--|:--|
| Nothing queued (most nights) | nothing | nothing |
| No run (any doubt) | one read-only check over ssh, which wakes the Mac with its display off for about a minute | nothing on screen |
| Headless test | the Mac, its display off, for about 15 to 30 minutes: the build copied in, the suite run without windows, everything removed | nothing on screen. If the Mac wakes fully, the run stops and cleans up within seconds |
| Sound check (only when the sound code changed) | the same, then the Mac fully awake for about a minute | on a Mac that was asleep the display lights for about a minute, then it sleeps again; on one that was awake nothing. No sound either way, and the volume unchanged |

### Signing (sign)

The project's release-signing key is an Ed25519 key in minisign's format; its public half is keys/minisign.pub and
docs/VERIFY.md says how anyone checks a release with it. The secret half is kept in the maintainers' secret store, off
GitHub, and is read from it only for the signing step: OMB_SIGN_KEY_CMD prints it, and the sign phase holds it in
memory, checks that it is the key in
keys/minisign.pub (a different key stops the release: exit 19, and a key change goes through docs/VERIFY.md first),
signs, and checks the signature with keys/minisign.pub and, when installed, the minisign tool. The release files, all
listed in SHA256SUMS: both packages and their .sha256 files, the per-file checksums of each app (.app-files.sha256),
BUILDINFO.txt, and a copy of Mozilla's signed source tarball and its signature (OMB_PUBLISH_SOURCE=0 leaves those
two out). The signature's trusted comment names the release, the date and the repository commit.

### Publishing (publish)

With OMB_PUBLISH=1: the release commit is pushed as main to OMB_PUBLISH_GIT (fast-forward only), the tag v<version> is
made there, and gh creates the release in OMB_PUBLISH_REPO with NOTES.md as its text and the release files attached.
The phase then reads the release back: every file's size, SHA256SUMS and its signature. OMB_PUBLISH_MIRRORS names more
git remotes (a mirror) that get the commit and tag. OMB_PUBLISH_DIR instead of OMB_PUBLISH_REPO publishes to a local
folder laid out the same way, to try the phase without publishing anything. A failure here (exit 22) leaves whatever
was already up as it is; FAILED.md says what to finish or delete by hand.

## The yearly ESR move

Once a year Mozilla starts a new ESR line (product-details lists it; the watcher writes ESR-MOVE-<n>.md once and
keeps building the current line). Mozilla supports the old line for about three more months, so the move is planned
work, not an emergency:

1. Carry the series onto the new line's first release: tools/series.py rehearse --onto FIREFOX_<n>_0esr_RELEASE
   --report move.txt shows the size of the job; materialize and export as for exit 13. Expect a few dozen conflicting
   files.
2. Write the new line's first lock: release/release.py lock <n>.0esr --prev-lock build/locks/<last>.lock --out
   build/locks/<n>.0esr.lock, then read every CHANGED line: a new toolchain or SDK can need recipe work in
   build/build.sh or build/mozconfig.
3. Build, check, and test on a real Mac as for a release (the tail does it), plus the full suite (tests/README.md) and a
   soak.
4. Update docs/DIFFERENCES.md for what moved, and patches/UPSTREAM.
5. Keep releasing the old line until its last point release, then stop the watcher's builds for it.

## Rebuilding an old release

build/build.sh <version> with the release's lock rebuilds it byte for byte (docs/VERIFY.md). Mozilla's toolchain
artifacts expire about a year after their release; docs/PROVENANCE.md says how they are kept.

## What still needs someone, and when

| What | Who | How often |
|:--|:--|:--|
| A failed step (FAILED.md, event failed) | whoever OMB_NOTIFY wakes for the failure; the report says what a person must decide (a changed Mozilla signing key, a key of ours, a half-published release) | rarely: a build after Mozilla changes code one of our patches touches, a network outage that lasts |
| A patch that no longer applies with no pre-carried set ready (exit 13) | someone carries it, reading both sides ("Before release day" keeps this off release day) | 153.10: 4 patches in 6 files, carried ahead; most point releases: none |
| The test Mac stays unavailable (event mactest-stalled) | someone looks at why (each night's record in tail.json says) | as it happens |
| The yearly ESR move | planned work ("The yearly ESR move") | once a year (ESR 175: 2027-06-29) |
| Turning publishing on, a new signing key, a new test Mac | the maintainers | once |
| Signed updates for installed copies | no one: the release tail switches them on when its update test first passes on the test Mac, and offers each later release whose own update test did not fail (docs/UPDATES.md section 4a); `OMB_UPDATES=off` pauses them | once, by itself |
| A failed update test (event update-failed; that release went out offering nothing to installed copies) | someone reads the night's records (tail.json, mac/<night>-update/update.json) | as it happens |
