#!/usr/bin/env python3
"""Run the smoke suite on a test Mac over ssh, and leave the Mac as it was.

Written for a test Mac reached over ssh. It:

  1. starts only when the Mac is idle (asleep, or awake with no keyboard or mouse input for --idle-min seconds)
     and not busy; on a Mac that was awake, a watcher there stops the test browser within about a second of any input;
  2. records the state of every place a browser run can leave something (below);
  3. has the Mac download the app (.zip or .dmg) itself and checks its SHA-256 (nothing big is copied over
     ssh); a .dmg is mounted out of sight (no Finder window), copied and unmounted;
  4. runs the smoke suite with a throwaway profile in one folder under /tmp, always with an explicit
     -profile path, never touching the default-browser setting, the Dock, or any existing profile list;
  5. removes everything the run created and proves it: the second record must match the first,
     except for files the run itself made, which are deleted, and the run folder, which is gone.

Places recorded before and after (in the home folder of the account ssh logs in to), reading metadata only:
  Library/Application Support/<the test app's name>, Library/Caches/<its name and bundle id>,
  Library/Preferences/<its bundle id>.plist, Library/Saved Application State/<its bundle id>.savedState: everything
  Library/Application Support/<each --app-support browser>: which entries exist, and its Crash Reports and
    Pending Pings folders (the browsers' profiles are never read)
  which entries exist in Library/Application Support, Library/Caches, Library/Saved Application State,
    Library/Logs/DiagnosticReports and Library/Application Support/CrashReporter
  fingerprints: the default web browser setting, the Dock's apps, Recent Items, every profiles.ini and
    installs.ini, and the LaunchServices database's records for the run folder.

Default is --plan: print exactly what would run, change nothing. --go runs it.
The record of a run (it holds paths on the Mac) is written only to --out,
outside this repository.
"""
import argparse
import atexit
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMOKE = os.path.join(os.path.dirname(HERE), "smoke", "smoke.py")
UPDATE_TEST = os.path.join(os.path.dirname(HERE), "update", "update_test.py")
LSREGISTER = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
              "/Support/lsregister")


def q(s):
    return shlex.quote(s)


# ---- scripts that run on the Mac (bash, read-only unless named so) ---------------------
PREFLIGHT = r'''
idle_ns=$(ioreg -c IOHIDSystem | awk '/HIDIdleTime/ {print $NF; exit}')
echo "idle_s=$((idle_ns / 1000000000))"
# Asleep and woken in the dark by our own connection: "CPU Network"; fully awake: has "Graphics".
# The idle counter resets on dark wakes, so it is trusted only when the Mac is awake.
echo "caps=$(pmset -g systemstate | sed -n 's/Current System Capabilities are: *//p')"
echo "display_power=$(ioreg -n IODisplayWrangler | grep -o '"CurrentPowerState"=[0-9]' | tail -1 | cut -d= -f2)"
[ -f "__RUN__/used" ] && echo "used=1"   # the watcher (GUARD) saw input
# Other test browsers: any app started from /tmp (another tester's throwaway copy).
ps -axo pid=,command= | awk '$2 ~ /^(\/private)?\/tmp\/.*\.app\/Contents\/MacOS\// {print "other_test=" $1 " " $2}' | grep -v -F "__RUN__"
echo "os=$(sw_vers -productVersion) build=$(sw_vers -buildVersion)"
echo "load=$(sysctl -n vm.loadavg | tr -d '{}' | awk '{print $1}')"
echo "tmp_free_mb=$(df -m /tmp | awk 'NR==2 {print $4}')"
pages_free=$(vm_stat | awk '/Pages free/ {gsub("\\.","",$3); print $3}')
pages_inactive=$(vm_stat | awk '/Pages inactive/ {gsub("\\.","",$3); print $3}')
echo "free_mb=$(( (pages_free + pages_inactive) * 4096 / 1048576 ))"
'''

SCREEN = r'''
# The apps with a normal window on screen, by name only (never window titles): compared before and after the run, so
# a window it leaves open shows, and read for a crash box. Reads only.
/usr/bin/python - <<'PY' 2>/dev/null
import Quartz
for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID):
    if w.get("kCGWindowLayer", 0) == 0:
        print("window=%s" % w.get("kCGWindowOwnerName"))
PY
'''

SNAPSHOT = r'''
# Prints one line per path: kind<TAB>size<TAB>mtime<TAB>fingerprint<TAB>path. Reads metadata only.
# kind "name": presence only (folders other programs also write to); "file"/"dir"/"link": full detail.
emit() {
  local p="$1"
  if [ -L "$p" ]; then printf 'link\t0\t0\t-\t%s\n' "$p"
  elif [ -d "$p" ]; then printf 'dir\t0\t%s\t-\t%s\n' "$(stat -f %m "$p")" "$p"
  elif [ -f "$p" ]; then printf 'file\t%s\t%s\t-\t%s\n' "$(stat -f %z "$p")" "$(stat -f %m "$p")" "$p"
  fi
}
walk() { [ -e "$1" ] || return 0; find "$1" -xdev 2>/dev/null | while IFS= read -r p; do emit "$p"; done; }
names() { [ -d "$1" ] || return 0; ls -1A "$1" 2>/dev/null | while IFS= read -r n; do printf 'name\t0\t0\t-\t%s\n' "$1/$n"; done; }
AS="$HOME/Library/Application Support"
# Installed browsers' folders hold their profiles: only which top-level entries exist, and for the folders a
# foreign run could write into (Crash Reports, Pending Pings) a file count and the newest time. Nothing is opened.
agg() { [ -d "$1" ] || return 0; printf 'fp\t0\t0\t%s\tcount+newest:%s\n' "$(find "$1" -type f 2>/dev/null | wc -l | tr -d ' ')-$(find "$1" -type f -exec stat -f %m {} + 2>/dev/null | sort -n | tail -1)" "$1"; }
for n in __SHALLOW__; do names "$AS/$n"; agg "$AS/$n/Crash Reports"; agg "$AS/$n/Pending Pings"; done
# the app under test: everything (none of it should exist before the run)
for n in __DEEP__; do walk "$AS/$n"; walk "$HOME/Library/Caches/$n"; done
for b in __BUNDLE_IDS__; do
  emit "$HOME/Library/Preferences/$b.plist"
  walk "$HOME/Library/Saved Application State/$b.savedState"
  walk "$HOME/Library/Caches/$b"
done
names "$AS"
names "$HOME/Library/Caches"
names "$HOME/Library/Saved Application State"
names "$HOME/Library/Logs/DiagnosticReports"
names "$AS/CrashReporter"
# fingerprints of settings the run must not change
fp() { printf 'fp\t0\t0\t%s\t%s\n' "$( (eval "$2") 2>/dev/null | shasum -a 256 | cut -c1-16)" "$1"; }
fp default-handlers 'defaults read com.apple.LaunchServices/com.apple.launchservices.secure LSHandlers || defaults read com.apple.LaunchServices LSHandlers'
fp dock-apps 'defaults read com.apple.dock persistent-apps'
fp dock-others 'defaults read com.apple.dock persistent-others'
fp recent-items 'defaults read com.apple.recentitems'
# the effective default handlers, as LaunchServices answers (the plist alone can lag)
fp default-handlers-effective '/usr/bin/python -c "
from LaunchServices import LSCopyDefaultHandlerForURLScheme as S, LSCopyDefaultRoleHandlerForContentType as T, kLSRolesAll
for s in [\"http\", \"https\", \"ftp\", \"file\", \"mailto\"]: print(s, S(s))
for t in [\"public.html\", \"public.xhtml\", \"public.url\", \"com.apple.web-internet-location\"]: print(t, T(t, kLSRolesAll))
"'
# other browsers' app bundles: their Info.plist and executable folder, size and time only (nothing is opened)
for a in __WATCH_APPS__; do
  [ -d "$a" ] && printf 'fp\t0\t0\t%s\tapp:%s\n' "$(stat -f '%z-%m' "$a/Contents/Info.plist" "$a/Contents/MacOS" 2>/dev/null | tr '\n' ' ')" "$a"
done
# the test app's update folder (nsXREDirProvider GetUpdateRootDir): Caches/<vendor>/updates
for v in __VENDORS__; do walk "$HOME/Library/Caches/$v/updates"; done
ls -1A /tmp 2>/dev/null | while IFS= read -r n; do printf 'name\t0\t0\t-\t/tmp/%s\n' "$n"; done
# profile lists: size and time only (never opened)
find "$AS" -maxdepth 3 \( -name profiles.ini -o -name installs.ini \) 2>/dev/null | while IFS= read -r f; do
  printf 'fp\t0\t0\t%s\t%s\n' "$(stat -f '%z-%m' "$f")" "$f"; done
printf 'fp\t0\t0\t%s\tlsregister-run-folder\n' "$(__LSREGISTER__ -dump 2>/dev/null | grep -c -F "__RUN__" )"
'''

FETCH = r'''
set -e
umask 077
mkdir -p "__RUN__" "__RUN__/home/Library"
cd "__RUN__"
# Decoys in the fake home: what the sandbox probes try to reach when the browser believes this is home. If the
# sandbox fails, these made-up files are all a content process can touch.
(cd home && mkdir -p Documents Desktop Library/Mail/V2 Library/Keychains Library/LaunchAgents \
   "Library/Application Support/Firefox" && echo "omb decoy" > Documents/omb-decoy.txt && \
   echo "omb decoy" > Desktop/omb-decoy.txt && echo "omb decoy" > Library/Mail/V2/omb-decoy.txt && \
   echo "omb decoy, not a keychain" > Library/Keychains/login.keychain && \
   printf '[General]\nStartWithLastProfile=1\nVersion=2\n' > "Library/Application Support/Firefox/profiles.ini")
# The SHA-256 below is the check on this download.
[ -f download ] || curl -k -fsSL --retry 3 -o download "__URL__"   # already there when copied with --put
got=$(shasum -a 256 download | cut -d' ' -f1)
if [ "$got" != "__SHA__" ]; then echo "sha256 mismatch: $got"; rm -f download; exit 3; fi
mkdir -p unpacked
case "__URL__" in
  *.dmg)  # mounted out of sight (no Finder window, no Desktop icon), copied, unmounted
    hdiutil attach -nobrowse -noautoopen -readonly -quiet -mountpoint "$PWD/mnt" download
    ditto "$PWD"/mnt/*.app "unpacked/$(basename "$PWD"/mnt/*.app)"
    hdiutil detach -quiet "$PWD/mnt" ;;
  *) ditto -x -k download unpacked ;;
esac
rm -f download
app=$(find unpacked -maxdepth 2 -name '*.app' -type d | head -1)
[ -n "$app" ] || { echo "no .app in the zip"; exit 4; }
echo "app=__RUN__/$app"
sed -n 's/^Vendor=/vendor=/p' "$app/Contents/Resources/application.ini" 2>/dev/null | head -1
# The copy gets its own bundle ID, so its preferences, saved window state and LaunchServices record can never be
# those of an installed copy of the same app.
if [ "__TEST_ID__" = 1 ]; then
  orig=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist")
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $orig.omb-test" "$app/Contents/Info.plist" && echo "bundle_id_from=$orig"
fi
# A shipped policy with DisableDeveloperTools locks remote.policy.disabled, which turns off the remote control the
# tests use. In this throwaway copy only, that one policy is taken out (the original is kept beside it).
pol="$app/Contents/Resources/distribution/policies.json"
if [ -f "$pol" ] && [ "__KEEP_POLICY__" != 1 ] && grep -q DisableDeveloperTools "$pol"; then
  cp "$pol" "$pol.orig"
  /usr/bin/python -c "
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d.get('policies', {}).pop('DisableDeveloperTools', None)
json.dump(d, open(p, 'w'), indent=1)" "$pol" && echo "policy_adjusted=DisableDeveloperTools removed in the test copy"
fi
/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist" | sed 's/^/bundle_id=/'
/usr/libexec/PlistBuddy -c 'Print :CFBundleName' "$app/Contents/Info.plist" | sed 's/^/bundle_name=/'
/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist" | sed 's/^/exe=/'
'''

DENIALS_RAW = r'''
minor=$(sw_vers -productVersion | awk -F. '{ if ($1 == 10) print $2; else print 100 }')
if [ "$minor" -le 11 ]; then
  /usr/bin/syslog -F '$Sender: $Message' -k Time ge "__START__" 2>/dev/null
else
  /usr/bin/log show --style syslog --start "$(date -r __START__ '+%Y-%m-%d %H:%M:%S')" \
    --predicate 'sender == "Sandbox"' 2>/dev/null
fi | grep -E 'Sandbox: (__NAMES__)[^ ]*\([0-9]+\) deny' | head -20000
true
'''

# Since the Mac's last own sleep (not a maintenance sleep): any full wake ("Wake  Wake ...") or display turned on
# means it has not stayed asleep. Our ssh only ever makes dark wakes.
FULL_WAKE_PENDING = []

SINCE_LAST_SLEEP = r'''
pmset -g log | awk '
  $4 == "Sleep" && /Entering Sleep/ && !/Maintenance Sleep/ { last = $1 " " $2; why = $0; n = 0; d = 0; w = "" }
  $4 == "Wake" && $5 == "Wake" { n++; w = $0 }
  $4 == "Notification" && /Display is turned on/ { d++ }
  END { print "last_sleep=" last; print "last_sleep_line=" why; print "full_wakes_since=" n;
        print "last_full_wake=" w; print "display_on_since=" d }'
echo "caps=$(pmset -g systemstate | sed -n 's/Current System Capabilities are: *//p')"
'''

VOLUME = r'''
osascript -e 'get volume settings' 2>&1
'''

FULL_WAKE_START = r'''
# Declare user activity for a few minutes: the display lights and the Mac is fully awake (audio hardware on).
nohup caffeinate -u -t __SECS__ </dev/null >/dev/null 2>&1 &
echo "hold=$!"
for i in $(seq 1 30); do
  pmset -g systemstate | grep -q Audio && break
  sleep 1
done
echo "caps=$(pmset -g systemstate | sed -n 's/Current System Capabilities are: *//p')"
'''

FULL_WAKE_END = r'''
# End the hold and put the Mac back to sleep.
kill __HOLD__ 2>/dev/null
pmset sleepnow >/dev/null 2>&1; echo "sleepnow=$?"
'''

CLOSE_CRASH_BOX = r'''
# Close macOS's "quit unexpectedly" boxes (Problem Reporter) with their default button.
osascript <<'AS' 2>&1
tell application "System Events"
  repeat with p in (every process whose name is "Problem Reporter")
    repeat with w in (every window of p)
      try
        click button "OK" of w
      on error
        try
          click button "Ignore" of w
        end try
      end try
    end repeat
  end repeat
end tell
AS
sleep 1
pgrep -x "Problem Reporter" >/dev/null && echo "still open" || echo "closed"
'''

# On a Mac that was awake when the run began: once a second, any keyboard or mouse input since then (an idle time shorter
# than the run) stops the test browser at once and leaves the file "used", which this script reads.
GUARD = r'''
cat > "__RUN__/guard.sh" <<'EOF'
run="$1"; t0=$(date +%s)
while [ -d "$run" ]; do
  idle=$(( $(ioreg -c IOHIDSystem -d 4 | awk '/HIDIdleTime/ {print $NF; exit}') / 1000000000 ))
  if [ -e "$run/used" ] || [ "$idle" -lt $(( $(date +%s) - t0 - 1 )) ]; then
    : > "$run/used"; pkill -9 -f -- "$(basename "$run")/unpacked/"
  fi
  sleep 1
done
EOF
nohup /bin/bash "__RUN__/guard.sh" "__RUN__" </dev/null >/dev/null 2>&1 &
sleep 3; pgrep -f -- "__RUN__/guard.sh" >/dev/null && echo guard=1
'''

STOP = r'''
# our processes only: every command line that holds the run folder. A browser can start a helper as it quits
# (a background task), so wait until none is left.
for i in 1 2 3 4 5 6 7 8 9 10; do
  pkill -9 -f -- "__RUN__" 2>/dev/null
  sleep 2
  pgrep -f -- "__RUN__" >/dev/null || break
done
pgrep -f -- "__RUN__" >/dev/null && echo "still running" || echo "stopped"
'''

UNREGISTER = r'''
# the app and every app inside it (helpers such as plugin-container.app get records of their own)
find "__RUN__" -name '*.app' -type d 2>/dev/null | while IFS= read -r a; do __LSREGISTER__ -u "$a" 2>/dev/null; done
__LSREGISTER__ -dump 2>/dev/null | grep -F "__RUN__" | head -5
true
'''

REMOVE_RUN = r'''
# Folders created through the fake home carry macOS's "everyone deny delete" ACL: strip ACLs first.
for i in 1 2 3; do
  chmod -R -N "__RUN__" 2>/dev/null; rm -rf "__RUN__" 2>/dev/null
  sleep 5
  [ -e "__RUN__" ] || break
  pkill -9 -f -- "__RUN__" 2>/dev/null
done
[ -e "__RUN__" ] && echo present || echo gone
'''


class Mac:
    def __init__(self, host, dry):
        self.host, self.dry = host, dry
        self.log = []

    def sh(self, script, timeout=600, show=True):
        self.log.append(script)
        if self.dry:
            if show:
                print("\n--- on the Mac (ssh %s /bin/bash -s) ---\n%s" % (self.host, script.strip()))
            return 0, ""
        hold = "command -v caffeinate >/dev/null 2>&1 && { caffeinate -s -w $$ </dev/null >/dev/null 2>&1 & }\n"
        p = subprocess.run(["ssh", "-o", "ConnectTimeout=15", "-o", "ConnectionAttempts=4", "-o", "ServerAliveInterval=15",
                            "-o", "ServerAliveCountMax=4", self.host, "/bin/bash", "-s"],
                           input=hold + script + '\necho "__RC=$?"\n', capture_output=True, text=True, timeout=timeout)
        out, _, tail = p.stdout.rpartition("__RC=")
        rc = int(tail.strip() or "1") if "__RC=" in p.stdout else p.returncode
        return rc, (out if "__RC=" in p.stdout else p.stdout) + p.stderr


def kv(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def parse_snapshot(text):
    snap = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 5:
            kind, size, mtime, fp, path = parts
            snap[path] = {"kind": kind, "size": size, "mtime": mtime, "fp": fp}
    return snap


def compare(before, after):
    new = sorted(set(after) - set(before))
    gone = sorted(set(before) - set(after))
    changed = sorted(p for p in set(before) & set(after)
                     if before[p]["kind"] not in ("dir", "name") and before[p] != after[p])
    return {"new": new, "gone": gone, "changed": changed}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True, help="ssh destination (an alias from ~/.ssh/config)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--url", help="where the Mac downloads the app (.zip, or .dmg)")
    src.add_argument("--put", help="a local .zip or .dmg to copy to the Mac (scp, held awake); for builds with no URL")
    ap.add_argument("--sha256", required=True, help="the download's SHA-256, taken where it was built")
    ap.add_argument("--label", help="expected-failure label for the smoke suite (expectations.json)")
    ap.add_argument("--windowed", action="store_true", help="also the window checks: a window appears on screen")
    ap.add_argument("--idle-min", type=int, default=None,
                    help="seconds without keyboard or mouse before starting (default 300 headless, 900 windowed)")
    ap.add_argument("--max-load", type=float, default=2.0, help="1-minute load average above which not to start")
    ap.add_argument("--min-free-mb", type=int, default=800, help="free plus inactive memory needed to start")
    ap.add_argument("--app-support", default="Firefox Mozilla",
                    help="other browsers' Application Support folders to watch (space-separated); their profiles "
                         "are not read, only which entries exist and their crash and ping folders")
    ap.add_argument("--out", required=True, help="private folder for the run record (outside the repository)")
    ap.add_argument("--smoke-args", default="", help="extra arguments for smoke.py, e.g. '--skip memory'")
    ap.add_argument("--nice", type=int, default=10, help="browser priority on the Mac (0 normal to 20 lowest)")
    ap.add_argument("--watch-apps", nargs="*", default=["/Applications/Firefox.app", "/Applications/Safari.app"],
                    help="other app bundles that must not change (file list, sizes and times are compared)")
    ap.add_argument("--full-wake", type=int, default=0, metavar="SECONDS",
                    help="wake the Mac fully (display lit, audio hardware on) for at most SECONDS while the smoke "
                         "suite runs, then put it back to sleep. Only when nothing has woken it since its last "
                         "sleep; a Mac that is awake and idle is used as it is, its display left off; the volume is read before and after and never changed. Pair with --smoke-args '--sound --only audio-output,...'")
    ap.add_argument("--keep-bundle-id", action="store_true",
                    help="leave the copy's bundle ID (default: append .omb-test, so it never shares preferences, saved "
                         "state or a LaunchServices record with an installed copy of the same app)")
    ap.add_argument("--fake-home", action="store_true",
                    help="start the browser with CFFIXED_USER_HOME pointing into the run folder; the version check "
                         "reports where its app data then went")
    ap.add_argument("--wait-others", type=int, default=30,
                    help="minutes to wait for another test browser (an app running from /tmp) to finish; 0: do not wait")
    ap.add_argument("--allow-inprocess", action="store_true",
                    help="run sandbox-inprocess without --fake-home, where a failing sandbox really opens files in "
                         "the Mac's home folder (with --fake-home it runs against decoys and needs no flag)")
    ap.add_argument("--keep-policy", action="store_true",
                    help="leave a shipped DisableDeveloperTools policy in the test copy (the suite cannot drive it)")
    ap.add_argument("--sandbox-logging", action="store_true",
                    help="start the browser with MOZ_SANDBOX_LOGGING=1 and collect the sandbox's denials afterwards "
                         "(tests/sandbox/denials.sh)")
    ap.add_argument("--update-test", metavar="SPEC",
                    help="run the signed-update test (tests/update/update_test.py) with this spec instead of the smoke "
                         "suite: the app installed here is the earlier build, which updates itself to the spec's build")
    ap.add_argument("--stop-if-active", type=int, default=20,
                    help="stop the run when the Mac wakes fully with its idle time below this many seconds; 0 never")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="print the commands only (the default)")
    mode.add_argument("--go", action="store_true", help="run it")
    args = ap.parse_args()
    dry = not args.go
    if args.put and not os.path.isfile(args.put):
        sys.exit("--put %s: no such file" % args.put)
    idle_min = args.idle_min if args.idle_min is not None else (900 if args.windowed else 300)
    run_dir = "/tmp/omb-run-%s" % time.strftime("%Y%m%d-%H%M%S")
    os.makedirs(args.out, exist_ok=True)
    mac = Mac(args.host, dry)
    record = {"tool": "mac_runner", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "run_dir": run_dir,
              "url": args.url, "put": os.path.basename(args.put) if args.put else None, "sha256": args.sha256, "windowed": args.windowed, "steps": []}

    def step(name, **kw):
        record["steps"].append(dict(name=name, at=time.strftime("%H:%M:%S"), **kw))
        print("[%s] %s %s" % (time.strftime("%H:%M:%S"), name, json.dumps(kw)[:300] if kw else ""), flush=True)

    def finish(code):
        with open(os.path.join(args.out, "mac-run.json"), "w") as f:
            json.dump(record, f, indent=1)
        sys.exit(code)

    awake_since = None   # set when the Mac was already awake (and idle) at the start

    def in_use(k):
        """Has anyone touched the Mac? Our own traffic wakes a sleeping one in the dark and resets its idle counter, so there
        only a full wake counts; one that was awake all along must have been idle for longer than the run has lasted."""
        if k.get("used") == "1":
            return True
        if "Graphics" not in k.get("caps", ""):
            return False
        limit = args.stop_if_active
        if awake_since is not None:
            limit = max(limit, time.monotonic() - awake_since - 5)
        return int(k.get("idle_s") or 999999) < limit

    # 1. idle and not busy
    rc, out = mac.sh(PREFLIGHT.replace("__RUN__", run_dir))
    pre = kv(out)
    step("preflight", **pre)
    if not dry:
        asleep = "Graphics" not in pre.get("caps", "")
        if not asleep and int(pre.get("idle_s", 0)) < idle_min:
            step("stop", why="the Mac is awake and idle for %s s (need %d s)" % (pre.get("idle_s"), idle_min))
            finish(3)
        step("idle", asleep=asleep, note="asleep (the idle counter resets on our dark wakes, so it is not read)"
             if asleep else "awake, idle %s s" % pre.get("idle_s"))
        if not asleep:
            awake_since = time.monotonic()   # from here on, an idle time shorter than the run means input
        if args.full_wake and asleep:
            rc, o = mac.sh(SINCE_LAST_SLEEP, show=False)
            since = kv(o)
            step("since-last-sleep", **since)
            if since.get("full_wakes_since", "1") != "0" or since.get("display_on_since", "1") != "0" \
                    or "Graphics" in since.get("caps", ""):
                step("stop", why="full wake skipped: the Mac has been woken (not in the dark) since its last sleep")
                finish(3)
        elif args.full_wake and "Audio" not in pre.get("caps", ""):
            step("stop", why="the Mac is awake but its audio hardware is not on (%s)" % pre.get("caps"))
            finish(3)
        if args.full_wake:
            rc, o = mac.sh(VOLUME, show=False)
            volume_before = o.strip()
            step("volume-before", settings=volume_before)
        waited = 0
        while [l for l in out.splitlines() if l.startswith("other_test=")]:
            others = [l.split("=", 1)[1] for l in out.splitlines() if l.startswith("other_test=")]
            if waited >= args.wait_others * 60:
                step("stop", why="another test browser is still running: %s" % others)
                finish(3)
            step("waiting", why="another test browser is running", others=others)
            time.sleep(120)
            waited += 120
            rc, out = mac.sh(PREFLIGHT.replace("__RUN__", run_dir), show=False)
        for _ in range(6):  # a short busy spell passes; wait up to 5 minutes
            if float(pre.get("load", 99)) <= args.max_load and int(pre.get("free_mb", 0)) >= args.min_free_mb:
                break
            step("waiting", why="the Mac is busy (load %s, free %s MB)" % (pre.get("load"), pre.get("free_mb")))
            time.sleep(60)
            rc, out = mac.sh(PREFLIGHT.replace("__RUN__", run_dir), show=False)
            pre = kv(out)
        else:
            step("stop", why="the Mac stayed busy (load %s, free %s MB)" % (pre.get("load"), pre.get("free_mb")))
            finish(3)

    # 2. fetch and check the app (on the Mac, from the Mac)
    if args.put:
        # copy first (the Mac stays awake in the dark for the copy), then the same check and unpack as a download
        name = "download" + (".dmg" if args.put.lower().endswith(".dmg") else "")
        if dry:
            print("\n--- here ---\nscp -o ConnectTimeout=15 -o ConnectionAttempts=4 %s %s:%s/download" % (
                q(args.put), args.host, run_dir))
        else:
            rc, out = mac.sh("umask 077; mkdir -p %s; nohup caffeinate -s -t 3600 </dev/null >/dev/null 2>&1 & echo $!"
                             % q(run_dir), show=False)
            hold = out.strip().split()[-1] if out.strip() else ""
            t0 = time.monotonic()
            rc_copy = 1
            try:
                rc_copy = subprocess.run(["scp", "-q", "-o", "ConnectTimeout=15", "-o", "ConnectionAttempts=4",
                                          "-o", "ServerAliveInterval=15", args.put,
                                          "%s:%s/download" % (args.host, run_dir)]).returncode
            finally:  # never leave the awake hold or a half copy behind
                if hold.isdigit():
                    mac.sh("kill %s 2>/dev/null; true" % hold, show=False)
                if rc_copy != 0:
                    mac.sh(REMOVE_RUN.replace("__RUN__", run_dir), show=False)
            step("copied", rc=rc_copy, seconds=round(time.monotonic() - t0), bytes=os.path.getsize(args.put))
            if rc_copy != 0:
                finish(4)
        url = "file.dmg" if name.endswith(".dmg") else "file.zip"
    else:
        url = args.url
    fetch = (FETCH.replace("__RUN__", run_dir).replace("__URL__", url).replace("__SHA__", args.sha256)
             .replace("__KEEP_POLICY__", "1" if args.keep_policy else "0")
             .replace("__TEST_ID__", "0" if args.keep_bundle_id else "1"))
    rc, out = mac.sh(fetch, timeout=1800)
    info = kv(out) if not dry else {"app": run_dir + "/unpacked/<App>.app", "bundle_id": "<bundle id>",
                                    "bundle_name": "<name>", "exe": "<exe>", "vendor": "<vendor>"}
    step("fetch", rc=rc, **info)
    if not dry and (rc != 0 or "app" not in info):
        step("stop", why="download or check failed: %s" % out[-300:])
        mac.sh("rm -rf %s" % q(run_dir))
        finish(4)

    # 3. record before (now that the app's names are known)
    shallow = " ".join(q(n) for n in args.app_support.split())
    deep = {info.get("bundle_name", ""), info.get("exe", "")} - set(args.app_support.split())
    deep = " ".join(q(n) for n in sorted(n for n in deep if n and not n.startswith("<")))
    bids = " ".join(q(b) for b in [info.get("bundle_id", "")] if b and not b.startswith("<"))
    vendors = " ".join(q(v) for v in [info.get("vendor", "")]
                       if v and not v.startswith("<") and v not in args.app_support.split())
    watch = " ".join(q(a) for a in args.watch_apps)
    snap_script = (SNAPSHOT.replace("__SHALLOW__", shallow or "none.invalid")
                   .replace("__VENDORS__", vendors or "none.invalid")
                   .replace("__WATCH_APPS__", watch or "/none.invalid")
                   .replace("__DEEP__", deep or "none.invalid")
                   .replace("__BUNDLE_IDS__", bids or "none.invalid")
                   .replace("__LSREGISTER__", LSREGISTER).replace("__RUN__", run_dir))
    rc, out = mac.sh(snap_script)
    before = parse_snapshot(out)
    if not dry:
        with open(os.path.join(args.out, "before.tsv"), "w") as f:
            f.write(out)
    step("record-before", paths=len(before))

    rc, out = mac.sh(SCREEN, show=False)
    screen_before = out
    rc, out = mac.sh("date +%s", show=False)
    start_epoch = out.strip() or "0"

    hold = None
    if args.full_wake and not dry and awake_since is not None:
        step("full-wake", caps=pre.get("caps"), already_awake=True)   # audio hardware on, display left as it is
    elif args.full_wake and not dry:
        rc, o = mac.sh(FULL_WAKE_START.replace("__SECS__", str(int(args.full_wake))), show=False)
        k = kv(o)
        hold = k.get("hold")
        step("full-wake", caps=k.get("caps"), hold_seconds=args.full_wake)

        def _back_to_sleep():  # if this script dies mid-run, the Mac must not stay awake
            if FULL_WAKE_PENDING:
                mac.sh(FULL_WAKE_END.replace("__RUN__", run_dir).replace("__HOLD__", hold or "0"), show=False)
        FULL_WAKE_PENDING.append(1)
        atexit.register(_back_to_sleep)
        if "Audio" not in (k.get("caps") or ""):
            step("note", why="audio hardware did not come up within 30 s")

    # 4. the smoke suite (or, with --update-test, the signed-update test), from here, over ssh
    if args.update_test:
        smoke_cmd = [sys.executable, UPDATE_TEST, "--ssh", args.host, "--app", info["app"], "--workdir",
                     run_dir + "/update", "--spec", args.update_test, "--json", os.path.join(args.out, "update.json"),
                     "--nice", str(args.nice)]
        if args.fake_home:
            smoke_cmd += ["--env", "CFFIXED_USER_HOME=%s/home" % run_dir]
    else:
        smoke_cmd = [sys.executable, SMOKE, "--ssh", args.host, "--app", info["app"], "--workdir", run_dir + "/smoke",
                     "--json", os.path.join(args.out, "smoke.json"), "--nice", str(args.nice)]
        if args.label:
            smoke_cmd += ["--label", args.label]
        if args.windowed:
            smoke_cmd.append("--windowed")
        if args.sandbox_logging:
            smoke_cmd += ["--env", "MOZ_SANDBOX_LOGGING=1"]
        if args.fake_home:
            smoke_cmd += ["--env", "CFFIXED_USER_HOME=%s/home" % run_dir]
        if not (args.allow_inprocess or args.fake_home):
            # without the decoy home, a failing sandbox would let the in-process test open files in the Mac's home folder
            smoke_cmd += ["--skip", "sandbox-inprocess"]
        smoke_cmd += shlex.split(args.smoke_args)
    if dry:
        print("\n--- here ---\n" + " ".join(q(c) for c in smoke_cmd))
        print("\n--- which starts, on the Mac, after writing the test prefs to %s/smoke/profile/user.js ---" % run_dir)
        print("cd %s/smoke; nohup nice -n %d env MOZ_CRASHREPORTER_NO_REPORT=1 MOZ_DISABLE_AUTO_SAFE_MODE=1 "
              "'%s/Contents/MacOS/<exe>' -marionette -remote-allow-system-access -no-remote -new-instance "
              "-profile %s/smoke/profile%s > browser.log 2>&1 < /dev/null &"
              % (run_dir, args.nice, info["app"], run_dir, "" if args.windowed else " -headless"))
        print("and here: ssh -N -L PORT:127.0.0.1:PORT %s   (Marionette, same port number on both ends)" % args.host)
        smoke_rc = None
        stopped_by_wake = False
    else:
        stopped_by_wake, proc = False, None
        if awake_since is not None:
            rc, o = mac.sh(GUARD.replace("__RUN__", run_dir), show=False)
            rc, p = mac.sh(PREFLIGHT.replace("__RUN__", run_dir), show=False)
            step("guard", running="guard=1" in o, idle_s=kv(p).get("idle_s"))
            if "guard=1" not in o or in_use(kv(p)):
                stopped_by_wake = True
        if not stopped_by_wake:
            proc = subprocess.Popen(smoke_cmd)
        while proc and proc.poll() is None:
            time.sleep(15)
            if args.stop_if_active and proc.poll() is None:
                _rc, o = mac.sh(PREFLIGHT.replace("__RUN__", run_dir), show=False, timeout=90)
                k = kv(o)
                if in_use(k):
                    stopped_by_wake = True
                    step("woke", idle_s=kv(o).get("idle_s"))
                    mac.sh(STOP.replace("__RUN__", run_dir))
                    break
        smoke_rc = proc.wait() if proc else 1
        if awake_since is not None and not stopped_by_wake:   # input in the last seconds, after the loop's last look
            rc, o = mac.sh(PREFLIGHT.replace("__RUN__", run_dir), show=False)
            stopped_by_wake = in_use(kv(o))
            step("still-idle", idle_s=kv(o).get("idle_s"), display_power=kv(o).get("display_power"),
                 display_power_before=pre.get("display_power"))
    step("smoke", rc=smoke_rc, stopped_because_the_mac_woke=stopped_by_wake, suite="update" if args.update_test else "smoke")

    if args.sandbox_logging:
        with open(os.path.join(os.path.dirname(HERE), "sandbox", "denials.sh")) as f:
            den = f.read()
        rc, out = mac.sh("cat > %s/denials.sh <<'__OMB_DEN__'\n%s\n__OMB_DEN__\nbash %s/denials.sh %s '%s|plugin-containe'"
                         % (q(run_dir), den, q(run_dir), q(start_epoch), info.get("exe", "x")[:15]), show=False)
        if not dry:
            with open(os.path.join(args.out, "sandbox-denials.txt"), "w") as f:
                f.write(out)
        # Also read the log directly. On OS X 10.10.5 the kernel itself records denials as
        # "Sandbox: plugin-container(PID) deny OPERATION ARGUMENT" (sender kernel), not in sandboxd's format.
        names = "%s|plugin-contain" % info.get("exe", "x")[:15]
        rc, raw = mac.sh(DENIALS_RAW.replace("__START__", start_epoch).replace("__NAMES__", names), show=False)
        groups = {}
        for line in raw.splitlines():
            m = re.search(r"Sandbox: ([^(]+)\((\d+)\) deny(?:\(\d+\))? (\S+) ?(.*)$", line)
            if m:
                k = (m.group(1), m.group(3), m.group(4).strip())
                groups[k] = groups.get(k, 0) + 1
        if not dry:
            with open(os.path.join(args.out, "sandbox-denials-raw.txt"), "w") as f:
                f.write(raw)
            with open(os.path.join(args.out, "sandbox-denials-grouped.txt"), "w") as f:
                for (proc_name, op, arg), n in sorted(groups.items(), key=lambda kv: -kv[1]):
                    f.write("%6d %s %s %s\n" % (n, proc_name, op, arg))
        step("sandbox-denials", lines=len(out.strip().splitlines()) if not dry else None,
             kernel_lines=sum(groups.values()), kinds=len(groups),
             top=["%d %s %s %s" % (n, a, b, c_) for (a, b, c_), n in
                  sorted(groups.items(), key=lambda kv: -kv[1])[:8]])
    rc, out = mac.sh(SCREEN, show=False)
    if not dry and out != screen_before:
        step("screen-changed", before=screen_before.strip().splitlines(), after=out.strip().splitlines())
    if not dry and ("Problem Reporter" in out or "ReportCrash" in out):
        rc, closed = mac.sh(CLOSE_CRASH_BOX, show=False)
        step("crash-box", closed=closed.strip()[-300:],
             note="a 'quit unexpectedly' box was on screen; report it")

    # 5. remove everything the run made, then prove it
    rc, out = mac.sh(STOP.replace("__RUN__", run_dir))
    step("stop-processes", result=out.strip()[-100:])
    if args.full_wake and awake_since is not None:
        rc, o = mac.sh(VOLUME, show=False)
        step("volume-after", volume_unchanged=(o.strip() == volume_before), settings=o.strip())
    if hold is not None:
        FULL_WAKE_PENDING.clear()
        rc, o = mac.sh(VOLUME, show=False)
        vol_after = o.strip()
        rc, scr = mac.sh(SCREEN, show=False)
        rc, o = mac.sh(FULL_WAKE_END.replace("__HOLD__", hold or "0"), show=False)
        step("full-wake-end", volume_unchanged=(vol_after == volume_before), volume_after=vol_after,
             screen_same_as_before=(scr == screen_before), screen_after=scr.strip().splitlines(), sleep=kv(o))
        time.sleep(45)
        rc, o = mac.sh(SINCE_LAST_SLEEP, show=False)
        step("asleep-again", **kv(o))
    rc, out = mac.sh(UNREGISTER.replace("__LSREGISTER__", LSREGISTER).replace("__RUN__", run_dir))
    step("launchservices-unregister", left=out.strip()[-300:])
    rc, out = mac.sh(snap_script, show=False)
    after = parse_snapshot(out)
    diff = compare(before, after)
    # Files the run made: new paths named for the test app (its bundle id, name or executable).
    # Files the run made: new paths named for the test copy. Never anything inside installed browsers' folders or
    # watched apps (an installed copy of the same app shares names), and a crash report only when it names our run.
    protected = ["%s/Library/Application Support/%s" % ("$HOME", n) for n in args.app_support.split()]
    home = mac.sh('echo "$HOME"', show=False)[1].strip() if not dry else "$HOME"
    protected = [p.replace("$HOME", home) for p in protected] + list(args.watch_apps)
    ours = []
    # A browser built with the updater holds /tmp/<vendor>UpdateLock-<hash of its folder> while it runs and removes it
    # when the last copy quits normally (toolkit/xre/MultiInstanceLock.cpp); a copy stopped with kill -9 (STOP above)
    # leaves it. New since the first snapshot and named for the test app's vendor, it is the run's.
    vendor = info.get("vendor", "")
    update_lock = "/tmp/%sUpdateLock-" % vendor if vendor and not vendor.startswith("<") else None
    for p in ([] if dry else diff["new"]):
        if not (update_lock and p.startswith(update_lock)) and \
                not any(k and k in p for k in (info.get("bundle_id"), info.get("bundle_name"), info.get("exe"))):
            continue
        if any(p == x or p.startswith(x.rstrip("/") + "/") for x in protected):
            continue
        if "DiagnosticReports" in p or "CrashReporter" in p:
            rc, _ = mac.sh("grep -q -F %s %s" % (q(run_dir), q(p)), show=False)
            if rc != 0:
                continue
        ours.append(p)
    crash_copies = []
    for p in ours:  # keep the evidence (private record) before the Mac's copy goes
        if "DiagnosticReports" in p or "CrashReporter" in p or "Crash Reports" in p:
            rc, text = mac.sh("[ -f %s ] && cat %s" % (q(p), q(p)), show=False)
            if rc == 0 and text:
                os.makedirs(os.path.join(args.out, "crash-reports"), exist_ok=True)
                dest = os.path.join(args.out, "crash-reports", os.path.basename(p))
                with open(dest, "w") as f:
                    f.write(text)
                crash_copies.append(dest)
    if crash_copies:
        step("crash-reports-kept", files=crash_copies)
    if ours:
        cmds = []
        for p in sorted(ours, key=len, reverse=True):
            if "/Library/Preferences/" in p and p.endswith(".plist"):
                # through cfprefsd, which caches the domain and, on delete, writes an empty file a moment later
                cmds.append("defaults delete %s >/dev/null 2>&1; sleep 3; rm -f %s; sleep 5; rm -f %s"
                            % (q(os.path.basename(p)[:-6]), q(p), q(p)))
            else:
                cmds.append("rm -rf %s" % q(p))
        mac.sh("\n".join(cmds))
    rc, gone = mac.sh(REMOVE_RUN.replace("__RUN__", run_dir))
    rc, out = mac.sh(snap_script, show=False)
    final = parse_snapshot(out)
    end = compare(before, final)
    clean = not end["new"] and not end["changed"] and (dry or "gone" in gone)
    step("verify-clean", removed=ours, still_new=end["new"], changed=end["changed"], removed_since_before=end["gone"],
         run_dir=gone.strip() if not dry else "(plan)")
    record["clean"] = clean
    record["smoke_rc"] = smoke_rc
    if dry:
        print("\nPlan only. Nothing was run. Add --go to run it.")
        finish(0)
    print("\n%s: %s   traces: %s" % ("update" if args.update_test else "smoke", "PASS" if smoke_rc == 0 else "FAIL (rc %s)" % smoke_rc,
                                       "none left" if clean else "SEE %s/mac-run.json" % args.out))
    finish(0 if (smoke_rc == 0 and clean) else 1)


if __name__ == "__main__":
    main()
