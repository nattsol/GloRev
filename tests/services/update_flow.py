#!/usr/bin/env python3
"""Live test of the update flow, served the way a GitHub release serves it.

  update_flow.py --app-dir COPY_OF_FIREFOX_DIR --mar SIGNED.mar --out result.json [--expect STATUS]

A local web server answers update.xml and the MAR each through an HTTP 302, as GitHub's
releases/latest/download/... links do. A policy (distribution/policies.json in the app folder,
so use a COPY of the browser folder: this test writes into it) points the browser's update URL at
that server; the browser checks, downloads through the redirect and stages the MAR.

Expected outcomes:
  READY_FOR_RESTART  our build with a MAR signed by our key (docs/UPDATES.md)
  DOWNLOAD_FAILED    any build with a MAR signed by a key it does not trust (the updater refuses it at
                     signature check; Mozilla's linux 153.9.0esr with our test key: update.status "failed: 19")
Exit 0 when the final status equals --expect (default READY_FOR_RESTART), 1 otherwise.
Linux build of the browser (it runs the browser here); uses update/make-update-xml.py from this repository.
"""
import argparse
import http.server
import json
import os
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "smoke"))
from launch import LocalLauncher, free_port  # noqa: E402
from marionette import Marionette  # noqa: E402

FINAL = ["READY_FOR_RESTART", "MANUAL_UPDATE", "DOWNLOAD_FAILED", "INTERNAL_ERROR", "NO_UPDATES_FOUND",
         "UNSUPPORTED_SYSTEM", "UPDATE_DISABLED_BY_POLICY", "OTHER_INSTANCE_HANDLING_UPDATES", "CHECKING_FAILED",
         "NEVER_CHECKED"]

CHECK_JS = """
const done = arguments[arguments.length - 1];
const { AppUpdater } = ChromeUtils.importESModule("resource://gre/modules/AppUpdater.sys.mjs");
const au = new AppUpdater(); const trace = [];
const names = Object.fromEntries(Object.entries(AppUpdater.STATUS).map(([k, v]) => [v, k]));
const final = %s;
let finished = false;
const finish = () => { if (!finished) { finished = true; done({trace}); } };
au.addListener(status => { trace.push([Date.now(), names[status] || status]);
  if (final.includes(names[status])) finish(); });
au.check(); setTimeout(finish, 240000);
""" % json.dumps(FINAL)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app-dir", required=True, help="a COPY of the browser folder (this test writes a policy into it)")
    ap.add_argument("--mar", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--expect", default="READY_FOR_RESTART")
    ap.add_argument("--app-version", default="153.9.0")
    args = ap.parse_args()

    work = tempfile.mkdtemp(prefix="omb-update-")
    files = os.path.join(work, "files")
    os.makedirs(files)
    shutil.copy(args.mar, os.path.join(files, "test.complete.mar"))
    port = free_port()
    base = "http://127.0.0.1:%d" % port
    subprocess.run([sys.executable, "-I", os.path.join(REPO, "update", "make-update-xml.py"),
                    "--mar", os.path.join(files, "test.complete.mar"), "--url", "https://placeholder.invalid/x.mar",
                    "--app-version", args.app_version, "--display-version", args.app_version + "esr",
                    "--build-id", "29991231000000", "--details-url", "https://placeholder.invalid/notes",
                    "-o", os.path.join(files, "update.xml")], check=True)
    # make-update-xml.py insists on https; the local server is http, so the MAR URL is swapped afterwards.
    with open(os.path.join(files, "update.xml")) as f:
        xml = f.read().replace("https://placeholder.invalid/x.mar", base + "/latest/download/test.complete.mar")
    with open(os.path.join(files, "update.xml"), "w") as f:
        f.write(xml)
    hits = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=files, **k)

        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append(self.path)
            if self.path.startswith("/latest/download/"):  # GitHub answers these with a redirect
                name = self.path.split("/latest/download/")[1].split("?")[0]
                self.send_response(302)
                self.send_header("Location", base + "/assets/" + name)
                self.end_headers()
                return
            if self.path.startswith("/assets/"):
                self.path = "/" + self.path.split("/assets/")[1].split("?")[0]
            return super().do_GET()

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dist = os.path.join(args.app_dir, "distribution")
    os.makedirs(dist, exist_ok=True)
    with open(os.path.join(dist, "policies.json"), "w") as f:
        json.dump({"policies": {"AppUpdateURL": base + "/latest/download/update-%BUILD_TARGET%-%CHANNEL%.xml"}}, f)

    launcher = LocalLauncher(os.path.join(args.app_dir, "firefox"))
    launcher.prepare(extra_prefs={"app.update.disabledForTesting": False, "app.update.log": True,
                                  "app.update.auto": True, "app.update.download.maxAttempts": 1,
                                  "app.update.staging.enabled": True})
    res = {"server_hits": hits, "expect": args.expect}
    try:
        launcher.start(headless=True)
        m = Marionette(*launcher.connect_host())
        m.connect(proc_alive=launcher.alive)
        m.new_session()
        m.set_timeouts(script=300)
        url = m.execute_async("""
          const resolve = arguments[arguments.length - 1];
          Cc["@mozilla.org/updates/update-checker;1"].getService(Ci.nsIUpdateChecker)
            .getUpdateURL(Ci.nsIUpdateChecker.FOREGROUND_CHECK).then(resolve);""", context="chrome")
        res["update_url"] = url
        name = url.split("/latest/download/")[1].split("?")[0]
        for n in {name, urllib.parse.unquote(name)}:
            shutil.copy(os.path.join(files, "update.xml"), os.path.join(files, n))
        res["status_trace"] = m.execute_async(CHECK_JS, context="chrome", timeout=300)["trace"]
        time.sleep(5)
        m.quit()
        launcher.wait_exit(60)
    finally:
        log = launcher.browser_log(tail=200000)
        res["log_lines"] = [l for l in log.splitlines() if "AUS:" in l or "updater" in l.lower()
                            or "CERT" in l or "MAR" in l][-60:]
        for root in (launcher.workdir, args.app_dir, os.path.expanduser("~/.cache/mozilla/firefox")):
            for r, _d, fs in os.walk(root):
                for fn in ("update.status", "last-update.log"):
                    if fn in fs:
                        with open(os.path.join(r, fn), errors="replace") as f:
                            res.setdefault("update_files", {})[os.path.join(r, fn)] = f.read()[-3000:]
        launcher.cleanup()
        srv.shutdown()
        shutil.rmtree(work, ignore_errors=True)
    final = res["status_trace"][-1][1] if res.get("status_trace") else None
    res["final_status"] = final
    res["verdict"] = "pass" if final == args.expect else "fail"
    with open(args.out, "w") as f:
        json.dump(res, f, indent=1)
    print("update flow: %s (final status %s, expected %s); server saw %s"
          % (res["verdict"].upper(), final, args.expect, ", ".join(hits)))
    sys.exit(0 if res["verdict"] == "pass" else 1)


if __name__ == "__main__":
    main()
