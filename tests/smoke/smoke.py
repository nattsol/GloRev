#!/usr/bin/env python3
"""Smoke suite: start the browser with a throwaway profile, drive it, and say whether it works.

Here (linux, or a Mac you are at):
  smoke.py --binary /path/to/firefox            (or /path/to/App.app on a Mac)
On a Mac over ssh:
  smoke.py --ssh HOST --app /tmp/omb-run/App.app

The browser runs headless by default (nothing on screen). --windowed adds the checks only a
window can answer (window, hardware compositing, WebGL on the GPU, video on screen).

Each check passes, fails, or is skipped where it cannot apply (the quarantine attribute exists
only on macOS). --label NAME applies the expected failures listed for NAME in expectations.json:
a listed check that fails is reported as xfail with the work that will fix it; one that
passes is reported as xpass so the entry can be removed.

Output: a short summary on stdout and, with --json, the full record. Exit code 0 when no
check failed or errored (xfail and skip are fine; --strict also fails on xpass), 1 otherwise,
2 for a setup error.
"""
import argparse
import atexit
import base64
import hashlib
import json
import signal
import os
import sys
import threading
import time
import traceback
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checks  # noqa: E402
from launch import LocalLauncher, SshLauncher  # noqa: E402
from marionette import Marionette  # noqa: E402

SLOW_START_S = 10  # a start is 3 to 7 s on the test Mac; one still going after this is worth evidence

DEFAULT_TLS = ["https://www.mozilla.org/", "https://www.google.com/", "https://en.wikipedia.org/",
               "https://github.com/", "https://letsencrypt.org/", "https://www.apple.com/"]
DEFAULT_BAD_TLS = ["https://expired.badssl.com/", "https://self-signed.badssl.com/",
                   "https://untrusted-root.badssl.com/", "https://tls-v1-0.badssl.com:1010/"]
DEFAULT_MEMORY_PAGES = ["https://www.youtube.com/", "https://www.nytimes.com/", "https://en.wikipedia.org/wiki/Mac_OS_X_Yosemite",
                        "https://www.amazon.com/", "https://www.facebook.com/"]
CACHE = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))


def read_list(path):
    with open(path) as f:
        return [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]


class Run:
    def __init__(self, launcher, opts):
        self.launcher = launcher
        self.opts = opts
        self.m = None
        self.facts = {}
        self.snapshot = None
        self.fonts = None
        self._xpi = False

    def signed_xpi(self):
        if self._xpi is not False:
            return self._xpi
        with open(os.path.join(HERE, "signed-extension.json")) as f:
            spec = json.load(f)
        path = os.path.join(CACHE, "omb-tests", os.path.basename(spec["url"]))
        data = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
        if data is None or hashlib.sha256(data).hexdigest() != spec["sha256"]:
            try:
                with urllib.request.urlopen(spec["url"], timeout=60) as r:
                    data = r.read()
            except OSError:
                data = None
            if data is not None and hashlib.sha256(data).hexdigest() == spec["sha256"]:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
            else:
                data = None
        self._xpi = base64.b64encode(data).decode("ascii") if data else None
        return self._xpi


def policy_hint(launcher):
    """A shipped policies.json with DisableDeveloperTools locks remote.policy.disabled, which turns off Marionette."""
    app = getattr(launcher, "app", None)
    if not app or launcher.where != "local":
        return ""
    for p in (os.path.join(app, "Contents", "Resources", "distribution", "policies.json"),
              os.path.join(os.path.dirname(launcher.binary), "distribution", "policies.json")):
        try:
            with open(p) as f:
                pol = json.load(f).get("policies", {})
        except (OSError, ValueError):
            continue
        if pol.get("DisableDeveloperTools"):
            return ("; %s sets DisableDeveloperTools, which locks remote.policy.disabled and so turns off the "
                    "remote control this suite uses: test a copy without that policy (runner/mac_runner.py does)" % p)
    return ""


def apply_expectations(results, label, path, strict, mode=None, platform=None):
    exp = {}
    if label:
        with open(path) as f:
            all_exp = json.load(f)
        if label not in all_exp.get("labels", {}):
            raise SystemExit("label %r is not in %s (have: %s)" % (label, path, ", ".join(all_exp.get("labels", {}))))
        exp = all_exp["labels"][label].get("expected_failures", {})
    for r in results:
        e = exp.get(r["id"])
        if not e:
            continue
        if e.get("mode") and e["mode"] != mode:
            continue
        if e.get("platform") and e["platform"] != platform:
            continue
        r["expected_failure"] = e
        if r["status"] in ("fail", "error"):
            r["status"] = "xfail"
        elif r["status"] == "pass":
            r["status"] = "xpass"
    bad = {"fail", "error"} | ({"xpass"} if strict else set())
    return "fail" if any(r["status"] in bad for r in results) else "pass"


def main():
    # a stop request runs the clean-up below (no browser or temp folder left behind)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--binary", help="browser executable or .app on this machine")
    where.add_argument("--ssh", metavar="HOST", help="run on this Mac over ssh (needs --app)")
    ap.add_argument("--app", help="with --ssh: path of the .app on that Mac")
    ap.add_argument("--ssh-config", help="with --ssh: an ssh config file to use (ssh -F)")
    ap.add_argument("--local-port", type=int, help="with --ssh: tunnel from this local port (default: the same "
                    "number as on the Mac; needed only when testing over ssh to this same machine)")
    ap.add_argument("--windowed", action="store_true", help="show a window and add the window-only checks")
    ap.add_argument("--only", help="comma-separated check ids to run (startup, version and the quit checks always run)")
    ap.add_argument("--skip", help="comma-separated check ids to leave out")
    ap.add_argument("--label", help="apply the expected failures for this label in expectations.json")
    ap.add_argument("--expectations", default=os.path.join(HERE, "expectations.json"))
    ap.add_argument("--strict", action="store_true", help="an unexpected pass (xpass) also fails the run")
    ap.add_argument("--pages", default=os.path.join(HERE, "pages.txt"), help="file of page URLs, one per line")
    ap.add_argument("--expect-version", help="fail the version check unless the browser reports this version")
    ap.add_argument("--memory-budget", type=int, default=2000,
                    help="MB the browser may use with the five memory tabs open (default 2000)")
    ap.add_argument("--startup-budget", type=int, default=20,
                    help="seconds from the browser's process start to its session being ready (default from a 2010 "
                         "iMac on 10.10.5: 2.3 to 2.7 s headless with the app just unpacked; room for a cold "
                         "spinning disk)")
    ap.add_argument("--json", help="write the full record here")
    ap.add_argument("--keep", action="store_true", help="keep the work folder (profile, logs) afterwards")
    ap.add_argument("--workdir", help="work folder to use (default: a new one under /tmp)")
    ap.add_argument("--nice", type=int, default=0, help="with --ssh: run the browser at this lower priority (0 to 20)")
    ap.add_argument("--sound", action="store_true",
                    help="also play the media checks with sound on (digitally silent files) and prove the output "
                         "stream started from the browser's audio log; pass --env MOZ_LOG=AudioStream:4,cubeb:4")
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                    help="environment for the browser (repeatable), e.g. MOZ_LOG=...")
    args = ap.parse_args()
    if args.ssh and not args.app:
        ap.error("--ssh needs --app")

    opts = argparse.Namespace(
        pages=read_list(args.pages), tls_sites=DEFAULT_TLS, bad_tls_sites=DEFAULT_BAD_TLS,
        memory_pages=DEFAULT_MEMORY_PAGES, memory_budget=args.memory_budget, memory_settle=10,
        startup_budget=args.startup_budget, safebrowsing_wait=120, expect_version=args.expect_version)

    launcher = SshLauncher(args.ssh, args.app, args.workdir, nice=args.nice, local_port=args.local_port,
                           ssh_opts=["-F", args.ssh_config] if args.ssh_config else ()) if args.ssh \
        else LocalLauncher(args.binary, args.workdir)
    run = Run(launcher, opts)
    atexit.register(lambda: launcher.cleanup(keep=args.keep))  # also on a stop request or a crash of this script
    selected = checks.HEADLESS + (checks.WINDOWED if args.windowed else []) + (checks.SOUND if args.sound else [])
    if args.only:
        keep = set(args.only.split(",")) | {"startup", "version"}
        selected = [c for c in selected if c[0] in keep]
    if args.skip:
        drop = set(args.skip.split(","))
        selected = [c for c in selected if c[0] not in drop]

    results = []
    record = {"tool": "smoke", "format": 1, "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "mode": "windowed" if args.windowed else "headless", "where": launcher.where,
              "label": args.label, "results": results}
    env = dict(e.split("=", 1) for e in args.env)

    def slow_start(up):
        """Runs beside a start: when it is still going after SLOW_START_S, write down what else the machine is doing,
        and past the budget what the browser is doing. A slow start leaves nothing to read afterwards."""
        if up.wait(SLOW_START_S):
            return
        try:
            with open(os.path.join(out_dir, "slow-start.txt"), "a") as f:
                f.write("# %d s after the start, the browser is not up\n%s\n" % (SLOW_START_S, launcher.machine_state()))
            if not up.wait(max(0, args.startup_budget - SLOW_START_S)):
                launcher.hang_sample(os.path.join(out_dir, "slow-start-sample.txt"))
        except Exception as e:
            print("  (slow start: no evidence kept: %s)" % str(e)[:200], flush=True)

    def boot():
        t0 = time.monotonic()
        launcher.start(headless=not args.windowed, env=env)
        up = threading.Event()
        watch = threading.Thread(target=slow_start, args=(up,), daemon=True)
        watch.start()
        try:
            host, port = launcher.connect_host()
            run.m = Marionette(host, port)
            run.m.connect(timeout=max(120, args.startup_budget * 2), proc_alive=launcher.alive)
            run.t_connect = round(time.monotonic() - t0, 2)
            run.m.new_session({"pageLoadStrategy": "normal"})
            run.m.navigate("about:blank")
            run.t_session = round(time.monotonic() - t0, 2)
        finally:
            up.set()
            watch.join(150)

    def start_again(r):
        """A start over budget is a slow build or a slow minute on the machine, and one number cannot say which. Start
        once more on the same profile and put that time beside the first. The check stays failed. False when the
        browser does not come back."""
        try:
            run.m.quit()
            run.m.close()
            if launcher.wait_exit(60) is None:
                launcher.kill()
            boot()
            restarts.append("startup")
            _, again, r["data"]["second_start"] = checks.check_startup(run)
            r["detail"] += "; started again at once: " + again
            return True
        except Exception as e:
            r["detail"] += "; started again at once: it did not come up: %s" % str(e)[:200]
            run.m = None
            return False

    def answering():
        try:
            return run.m.send("WebDriver:GetWindowHandles", timeout=20) is not None
        except Exception:
            return False

    def tab_pid():
        try:
            return run.m.execute("""
              const b = Services.wm.getMostRecentWindow("navigator:browser").gBrowser.selectedBrowser;
              return b.frameLoader && b.frameLoader.remoteTab ? b.frameLoader.remoteTab.osPid : null;""",
                                 context="chrome", timeout=20)
        except Exception:
            return None

    def tab_answering():
        try:
            run.m.set_timeouts(page_load=20)
            run.m.navigate("about:blank")
            return True
        except Exception:
            return False
        finally:
            try:
                run.m.set_timeouts(page_load=60)
            except Exception:
                pass

    restarts = []
    out_dir = os.path.dirname(os.path.abspath(args.json)) if args.json else launcher.workdir
    try:
        launcher.prepare()
        boot()
    except Exception as e:
        results.append({"id": "startup", "status": "fail", "seconds": None,
                        "detail": "browser did not come up: %s%s" % (e, policy_hint(launcher)),
                        "data": {"log": launcher.browser_log()}})
        selected = []

    def recover(cid, status, detail, data, hung):
        """The browser, or the tab a check used, no longer answers: a hang. Keep a sample of every thread of the
        hung process, and for a tab of the browser process too (a tab often waits for it: sound, network, windows),
        and the browser's log; then start the browser again on the same profile so the remaining checks still say
        something. Returns (status, detail, data, ok)."""
        pid = tab_pid() if hung == "tab" else None
        detail += " (the %s stopped answering: hung)" % (
            "browser" if hung == "browser" else "tab's content process%s" % (" %s" % pid if pid else ""))
        kept = {"hang_sample": launcher.hang_sample(os.path.join(out_dir, "hang-%s.txt" % cid), pid=pid)}
        if pid:
            kept["hang_sample_browser"] = launcher.hang_sample(os.path.join(out_dir, "hang-%s-browser.txt" % cid))
        text = launcher.browser_log(tail=1000000)
        if text:
            kept["hang_log"] = os.path.join(out_dir, "hang-%s-log.txt" % cid)
            with open(kept["hang_log"], "w") as f:
                f.write(text)
        data = dict(data or {}, hung=hung, **kept)
        try:
            run.m.close()
        except Exception:
            pass
        launcher.kill()
        launcher.wait_exit(30)
        try:
            boot()
            restarts.append(cid)
            run.snapshot = None
            return "fail", detail, data, True
        except Exception as e:
            run.m = None
            return "fail", detail + "; restart failed: %s" % e, data, False

    def which_hung():
        if not launcher.alive():
            return None
        if not answering():
            return "browser"
        if not tab_answering():
            return "tab"
        return None

    for cid, fn in selected:
        t = time.monotonic()
        try:
            status, detail, data = fn(run)
        except Exception as e:
            status, detail, data = "error", "%s: %s" % (type(e).__name__, str(e)[:300]), \
                {"traceback": traceback.format_exc()[-2000:]}
            if not launcher.alive():
                results.append({"id": cid, "status": status, "seconds": round(time.monotonic() - t, 2),
                                "detail": detail + " (the browser is no longer running)", "data": data})
                break
        hung = which_hung() if status in ("error", "fail") else None
        if hung:
            status, detail, data, ok = recover(cid, status, detail, data, hung)
            if not ok:
                results.append({"id": cid, "status": status, "seconds": round(time.monotonic() - t, 2),
                                "detail": detail, "data": data})
                print("  %-28s %-5s %s" % (cid, status, detail), flush=True)
                break
        results.append({"id": cid, "status": status, "seconds": round(time.monotonic() - t, 2),
                        "detail": detail, "data": data})
        try:  # back to one tab on a blank page for the next check
            hs = run.m.handles()
            run.m.switch_to(hs[0])
        except Exception:
            pass
        if not hung:  # a check that passed can still leave its tab frozen (a page that plays sound, say)
            hung = which_hung()
            if hung:
                status, detail, data, ok = recover(cid, "fail", detail + "; then", data, hung)
                results[-1].update(status=status, detail=detail, data=data)
                if not ok:
                    print("  %-28s %-5s %s" % (cid, status, detail), flush=True)
                    break
        back = start_again(results[-1]) if cid == "startup" and status == "fail" and not hung else True
        print("  %-28s %-5s %s" % (cid, results[-1]["status"], results[-1]["detail"]), flush=True)
        if not back:
            break

    if restarts:
        run.facts["restarted_after"] = restarts
    # Quit cleanly, then look for crashes.
    if run.m and run.m.sock:
        t = time.monotonic()
        run.m.quit()
        rc = launcher.wait_exit(60)
        time.sleep(2)
        left = launcher.leftover_processes()
        ok = rc is not None and rc == 0 and not left
        results.append({"id": "clean-quit", "status": "pass" if ok else "fail",
                        "seconds": round(time.monotonic() - t, 2),
                        "detail": "exited %s in %.1f s%s%s" % (rc, time.monotonic() - t,
                                                               ", %d processes left behind" % len(left) if left else "",
                                                               " (after restarts: %s)" % ", ".join(restarts)
                                                               if restarts else ""),
                        "data": {"exit_code": rc, "left": left}})
    crashes = launcher.crash_files()
    results.append({"id": "no-crashes", "status": "fail" if crashes else "pass", "seconds": 0,
                    "detail": ("crash files: " + ", ".join(crashes)) if crashes else "no crash files",
                    "data": {"files": crashes}})
    for r in results[-2:]:
        print("  %-28s %-5s %s" % (r["id"], r["status"], r["detail"]), flush=True)

    record["facts"] = run.facts
    record["platform"] = launcher.platform
    record["verdict"] = apply_expectations(results, args.label, args.expectations, args.strict,
                                           mode=record["mode"], platform=launcher.platform)
    record["counts"] = {s: sum(1 for r in results if r["status"] == s)
                        for s in ("pass", "fail", "error", "xfail", "xpass", "skip")}
    record["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=1, sort_keys=True)

    print("%s %s on %s (%s): %s  %s" % (run.facts.get("name", "?"), run.facts.get("version", "?"),
                                        run.facts.get("sys", {}).get("version", "?"), record["mode"],
                                        record["verdict"].upper(),
                                        ", ".join("%s %d" % kv for kv in record["counts"].items() if kv[1])))
    for r in results:
        if r["status"] in ("fail", "error", "xpass", "xfail"):
            extra = ""
            if r.get("expected_failure"):
                extra = "  [expected until %s: %s]" % (r["expected_failure"].get("until"), r["expected_failure"].get("why"))
            print("  %-6s %-28s %s%s" % (r["status"].upper(), r["id"], r["detail"], extra))
    sys.exit(0 if record["verdict"] == "pass" else 1)


if __name__ == "__main__":
    main()
