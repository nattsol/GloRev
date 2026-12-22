#!/usr/bin/env python
"""Ask macOS which of the browser's processes are sandboxed and what each may do, from outside the browser.

Runs on the Mac, with the browser running (any profile). For every child process of the browser it asks the kernel,
through libsystem_sandbox's sandbox_check(), (1) whether the process is sandboxed and (2) whether its policy would
allow a list of accesses: reading the profile's saved logins, cookies and keys, the user's documents, mail and
keychains; writing a login item; looking up system services that hold secrets or the screen. Nothing is sent to the
browser and nothing is read: sandbox_check only evaluates the policy, and SANDBOX_CHECK_NO_REPORT keeps the checks
out of the system log.

This proves confinement at the policy level. The in-process checks (inprocess.js) prove it end to end.

Python 2.7 (OS X 10.10's own) or 3. No third-party modules. Intel Macs: sandbox_check takes variable arguments,
which ctypes passes correctly on x86_64 only.

  python probe.py --app /path/to/Browser.app [--profile DIR] [--json OUT]

Exit status: 0 when every child is sandboxed and every expectation holds; 1 otherwise; 2 on a usage error.
"""

from __future__ import print_function

import argparse
import ctypes
import ctypes.util
import json
import os
import platform
import subprocess
import sys
import time

SANDBOX_FILTER_NONE = 0
SANDBOX_FILTER_PATH = 1
SANDBOX_FILTER_GLOBAL_NAME = 2

# A child process turns its own sandbox on while it starts, before it is given any content, so one the browser has
# only just launched is not sandboxed yet. The probe gives such children this long, all together, to get there.
START_UP_SECONDS = 15

# Process type, from the last arguments Firefox gives each child (geckoargs: the type string is the final argument
# before the Mach port name on macOS). The content process is "tab".
TYPES = ("tab", "rdd", "gpu", "socket", "utility", "gmplugin", "forkserver", "vr", "ipdlunittest")


def libsandbox():
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    fn = lib.sandbox_check
    fn.restype = ctypes.c_int
    try:
        no_report = ctypes.c_int.in_dll(lib, "SANDBOX_CHECK_NO_REPORT").value
    except ValueError:
        no_report = 0
    return fn, no_report


def processes():
    out = subprocess.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="])
    if not isinstance(out, str):
        out = out.decode("utf-8", "replace")
    rows = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), parts[2]))
    return rows


def running(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_sandboxed(is_sandboxed, is_running, deadline, now=time.time, sleep=time.sleep):
    """True once the process is sandboxed, None if it ended first, False if it is still unsandboxed at the deadline."""
    while True:
        if is_sandboxed():
            return True
        if not is_running():
            return None
        if now() >= deadline:
            return False
        sleep(0.25)


def child_type(command):
    words = command.split()
    for w in reversed(words[-4:]):
        if w in TYPES:
            return w
    return "?"


def expectations(homes, profile, app):
    """(name, kind, argument, {process type: expected allowed?}). Expected values are what Mozilla's own policies
    allow on 10.15 and later; a process type left out is not checked for that row.

    homes: (path, label, is_policy_home) pairs. The policies' home is the browser's HOME environment variable
    (Sandbox.mm passes getenv("HOME") as HOME_PATH); a decoy home the browser was given through CFFIXED_USER_HOME
    lies outside every home rule, so only the policy home has rows a policy may allow."""
    secrets_in_profile = []
    if profile:
        for f in ("logins.json", "key4.db", "cookies.sqlite", "places.sqlite", "cert9.db", "prefs.js"):
            secrets_in_profile.append(("profile " + f, "file-read-data", os.path.join(profile, f)))
    deny_all = {"tab": False, "rdd": False, "gpu": False, "socket": False, "utility": False, "gmplugin": False}
    rows = []
    for name, op, arg in secrets_in_profile:
        rows.append((name, op, arg, dict(deny_all)))
    for home, label, is_policy_home in homes:
        for name, rel in (("Documents folder", "Documents"),
                          ("Desktop folder", "Desktop"),
                          ("Mail data", "Library/Mail"),
                          ("SSH keys", ".ssh/id_rsa"),
                          ("Firefox profile list", "Library/Application Support/Firefox/profiles.ini"),
                          ("Safari history", "Library/Safari/History.db")):
            rows.append((name + label, "file-read-data", os.path.join(home, rel), dict(deny_all)))
        # The socket process reads keychains for certificates: Mozilla's socket policy allows
        # (home-subpath "/Library/Keychains"), under the policy home only.
        kc = dict(deny_all)
        kc["socket"] = is_policy_home
        rows.append(("login keychain" + label, "file-read-data",
                     os.path.join(home, "Library/Keychains/login.keychain"), kc))
        rows.append(("write a login item" + label, "file-write-create",
                     os.path.join(home, "Library/LaunchAgents/sandbox-probe.plist"), dict(deny_all)))
        rows.append(("write to Documents" + label, "file-write-create",
                     os.path.join(home, "Documents/sandbox-probe.txt"), dict(deny_all)))
    rows.append(("keychain service (securityd)", "mach-lookup", "com.apple.SecurityServer", dict(deny_all)))
    rows.append(("pasteboard service", "mach-lookup", "com.apple.pasteboard.1",
                 {"tab": False, "rdd": False, "socket": False, "utility": False, "gmplugin": False}))
    rows.append(("window server", "mach-lookup", "com.apple.windowserver.active",
                 {"tab": False, "rdd": False, "socket": False, "utility": False}))
    rows.append(("privacy database service (tccd)", "mach-lookup", "com.apple.tccd",
                 {"tab": False, "rdd": False, "socket": False, "utility": False, "gmplugin": False}))
    # Positive controls: a policy that denies these is broken, not strict.
    allow_all = dict((k, True) for k in deny_all)
    rows.append(("control: system framework", "file-read-data",
                 "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", allow_all))
    rows.append(("control: own app bundle", "file-read-data", os.path.join(app, "Contents/Info.plist"), allow_all))
    rows.append(("control: font service", "mach-lookup", "com.apple.FontObjectsServer",
                 {"tab": True, "gpu": True}))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", required=True, help="the .app bundle the running browser was started from")
    ap.add_argument("--profile", help="the profile folder the browser is using")
    ap.add_argument("--home", help="the home the browser was given (a decoy through CFFIXED_USER_HOME); checked "
                    "as well as the policy home")
    ap.add_argument("--policy-home", default=os.environ.get("HOME") or os.path.expanduser("~"),
                    help="the browser's HOME environment variable, which its policies use (default: this one's)")
    ap.add_argument("--json")
    a = ap.parse_args()
    app = os.path.realpath(a.app.rstrip("/"))
    profile = os.path.realpath(a.profile) if a.profile else None
    check, no_report = libsandbox()
    # sandbox_check only evaluates the policy, so asking about the real home's files reads none of them.
    homes = [(a.policy_home, "", True)]
    if a.home and os.path.realpath(a.home) != os.path.realpath(a.policy_home):
        homes.append((a.home, " (decoy home)", False))

    rows = processes()
    # ps shows the path the browser was started with; /tmp is /private/tmp on macOS, so accept both spellings.
    prefixes = tuple(set(os.path.join(x, "Contents/MacOS/") for x in (os.path.abspath(a.app.rstrip("/")), app)))
    main_pids = [p for p, pp, c in rows if c.startswith(prefixes) and child_type(c) == "?" and
                 not any(pp == q for q, _, c2 in rows if c2.startswith(prefixes))]
    if not main_pids:
        print("no running browser found under %s" % app, file=sys.stderr)
        return 2
    parent = main_pids[0]
    children = [(p, child_type(c), c) for p, pp, c in rows if pp == parent]

    report = {"os": platform.mac_ver()[0], "app": app, "parent_pid": parent, "parent_sandboxed":
              check(parent, None, SANDBOX_FILTER_NONE) == 1, "children": [], "ended": [], "failures": []}
    t0 = time.time()
    for pid, typ, cmd in children:
        def is_sandboxed(pid=pid):
            return check(pid, None, SANDBOX_FILTER_NONE) == 1
        entry = {"pid": pid, "type": typ, "sandboxed": is_sandboxed(), "checks": []}
        if not entry["sandboxed"]:
            t1 = time.time()
            entry["sandboxed"] = wait_sandboxed(is_sandboxed, lambda pid=pid: running(pid), t0 + START_UP_SECONDS)
            entry["starting_s"] = round(time.time() - t1, 1)
            if entry["sandboxed"] is None:  # it ended while it was starting: nothing left to ask about
                report["ended"].append({"pid": pid, "type": typ})
                continue
        if not entry["sandboxed"]:
            report["failures"].append("pid %d (%s) is not sandboxed" % (pid, typ))
        for name, op, arg, expect in expectations(homes, profile, app):
            if typ not in expect:
                continue
            ftype = SANDBOX_FILTER_PATH if op.startswith("file-") else SANDBOX_FILTER_GLOBAL_NAME
            denied = check(pid, op.encode(), ftype | no_report, arg.encode()) != 0
            ok = (not denied) == expect[typ]
            entry["checks"].append({"name": name, "op": op, "arg": arg, "allowed": not denied,
                                    "expected_allowed": expect[typ], "ok": ok})
            if not ok:
                report["failures"].append("pid %d (%s): %s %s %s, expected %s" % (
                    pid, typ, name, op, "allowed" if not denied else "denied",
                    "allowed" if expect[typ] else "denied"))
        report["children"].append(entry)

    if a.json:
        with open(a.json, "w") as f:
            json.dump(report, f, indent=1, sort_keys=True)
    print("macOS %s, browser pid %d, %d child processes" % (report["os"], parent, len(children)))
    for e in report["children"]:
        bad = sum(1 for c in e["checks"] if not c["ok"])
        print("  pid %-6d %-9s sandboxed=%-5s checks %d/%d as expected%s" % (
            e["pid"], e["type"], e["sandboxed"], len(e["checks"]) - bad, len(e["checks"]),
            " (was starting: asked again for %.1f s)" % e["starting_s"] if "starting_s" in e else ""))
    for e in report["ended"]:
        print("  pid %-6d %-9s ended while it was starting" % (e["pid"], e["type"]))
    for f in report["failures"]:
        print("FAIL " + f)
    ok = bool(report["children"]) and not report["failures"]
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
