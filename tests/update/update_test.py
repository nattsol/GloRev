#!/usr/bin/env python3
"""The signed-update test: an installed build updates itself to a newer build with its own updater, keeps the
profile's data, and refuses an update signed with another key.

On a test Mac over ssh (release/release.py tail runs it through tests/runner/mac_runner.py --update-test, which
installs the earlier build, gives it its own bundle id and a decoy home, and proves afterwards that the Mac is as it
was):
    update_test.py --ssh HOST --app /tmp/omb-run-X/unpacked/App.app --workdir /tmp/omb-run-X/update \
        --spec SPEC.json --json OUT.json [--env CFFIXED_USER_HOME=...]
On this machine, against another browser as a stand-in for the Mac (--standin: that browser trusts other keys, so
only the refusal can pass; the update the good file offers must then fail at the signature check):
    update_test.py --binary /path/to/firefox --workdir DIR --spec SPEC.json --json OUT.json --standin

SPEC (JSON; the release tail writes it): good_mar (the new build's complete update, signed with our primary key),
bad_mar (an update signed with a throwaway key), app_version and build_id (of the new build), display_version,
from_build_id (of the installed build), tag, mar_name, update_file (the update address's file name, with
%BUILD_TARGET% and %CHANNEL% unexpanded), bundle_id (the test copy's).

  1. serve: the update files and both updates from this machine, laid out like GitHub's releases (a
     releases/latest/download/ address answers with a redirect; downloads honour Range requests), on a port the
     browser reaches as 127.0.0.1 (on a Mac through ssh -R, so nothing is copied to it in advance);
  2. refused: a copy of the app whose policy AppUpdateURL names the bad update file: the browser finds the update and
     downloads it, the updater refuses it (status "failed: 19", CERT_VERIFY_ERROR), the app's files are unchanged,
     and it starts again as the same build;
  3. updated: the app, its policy naming the good update file, a profile with a bookmark, a saved login and a
     setting: the browser finds, downloads, checks and stages the update (READY_FOR_RESTART); the browser quits and
     its updater switches the staged copy in (as at the next start, without the relaunch: see below); started again,
     it is the new build with the profile's data, its update history says "succeeded", its update folder is still
     under the run folder, the app on disk is the new build with the test copy's bundle id, and a page loads.

The relaunch after the switch is left out on purpose: on OS X before 10.15 the updater relaunches the browser through
Launch Services without passing the environment (patches/compat/0021-updater-old-macos.patch), so a relaunched test
copy would run in the real home folder instead of the decoy one, and Launch Services adds it to Recent Items.
Everything stays under --workdir and the app's run folder. Exit 0 pass, 1 fail, 2 setup error.
"""
import argparse
import http.server
import json
import os
import random
import re
import secrets
import shlex
import socketserver
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(TESTS, "smoke"))
from launch import LocalLauncher, SshLauncher, SSH_PATIENT, free_port  # noqa: E402
from marionette import Marionette  # noqa: E402

UPDATE_PREFS = {
    "app.update.disabledForTesting": False,      # the smoke suite's default turns updates off
    "app.update.log": True,
    "app.update.staging.enabled": True,          # as shipped on macOS
    "app.update.checkInstallTime": False,
    "app.update.timerFirstInterval": 3600000,    # no background check racing the test's own
}
STANDIN_XFAIL = {"updated.staged", "updated.switched", "updated.new-build", "updated.history", "updated.on-disk"}
PAGE_TITLE = "omb update test page"

FACTS = r"""
const get = k => { try { return Services.dirsvc.get(k, Ci.nsIFile).path; } catch (e) { return null; } };
const aus = Cc["@mozilla.org/updates/update-service;1"].getService(Ci.nsIApplicationUpdateService);
const ask = k => { try { return aus[k]; } catch (e) { return String(e); } };
return {version: Services.appinfo.version, buildID: Services.appinfo.appBuildID, name: Services.appinfo.name,
        os: Services.appinfo.OS, updateURL: Services.appinfo.updateURL,
        dirs: {Home: get("Home"), UpdRootD: get("UpdRootD"), UAppData: get("UAppData"), ProfD: get("ProfD"), GreD: get("GreD")},
        canCheck: ask("canUsuallyCheckForUpdates"), canApply: ask("canUsuallyApplyUpdates"),
        canStage: ask("canUsuallyStageUpdates"), otherInstance: ask("isOtherInstanceHandlingUpdates"),
        disabled: ask("disabled")};
"""

SEED = r"""
const [token, resolve] = arguments;
(async () => {
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  await PlacesUtils.bookmarks.insert({parentGuid: PlacesUtils.bookmarks.toolbarGuid,
    url: "https://example.invalid/omb-update-test/" + token, title: "omb update test " + token});
  const li = Cc["@mozilla.org/login-manager/loginInfo;1"].createInstance(Ci.nsILoginInfo);
  li.init("https://omb-update-test.example.invalid", "https://omb-update-test.example.invalid", null,
          "omb-" + token, "pw-" + token, "u", "p");
  await Services.logins.addLoginAsync(li);
  Services.prefs.setStringPref("omb.update-test.marker", token);
  Services.prefs.savePrefFile(null);
  return {ok: true};
})().then(resolve, e => resolve({error: String(e)}));
"""

DATA = r"""
const [token, resolve] = arguments;
(async () => {
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  const bm = await PlacesUtils.bookmarks.fetch({url: "https://example.invalid/omb-update-test/" + token});
  let logins = [];
  if (Services.logins.searchLoginsAsync) {
    logins = await Services.logins.searchLoginsAsync({origin: "https://omb-update-test.example.invalid"});
  } else {
    logins = (await Services.logins.getAllLogins()).filter(l => l.origin == "https://omb-update-test.example.invalid");
  }
  return {bookmark: !!bm && bm.title == "omb update test " + token,
          login: logins.some(l => l.username == "omb-" + token && l.password == "pw-" + token),
          setting: Services.prefs.getStringPref("omb.update-test.marker", "") == token};
})().then(resolve, e => resolve({error: String(e)}));
"""

CHECK = r"""
const [limitMs, resolve] = arguments;
const { AppUpdater } = ChromeUtils.importESModule("resource://gre/modules/AppUpdater.sys.mjs");
const au = new AppUpdater(); const trace = []; let done = false;
const names = Object.fromEntries(Object.entries(AppUpdater.STATUS).map(([k, v]) => [v, k]));
const END = ["READY_FOR_RESTART", "MANUAL_UPDATE", "DOWNLOAD_FAILED", "INTERNAL_ERROR", "NO_UPDATES_FOUND",
             "UNSUPPORTED_SYSTEM", "UPDATE_DISABLED_BY_POLICY", "OTHER_INSTANCE_HANDLING_UPDATES", "CHECKING_FAILED",
             "NEVER_CHECKED"];
const finish = why => { if (!done) { done = true; resolve({trace, end: why}); } };
au.addListener(status => {
  const n = names[status] || String(status);
  if (!trace.length || trace[trace.length - 1][1] != n) trace.push([Date.now(), n]);
  if (END.includes(n)) finish(n);
});
au.check();
setTimeout(() => finish("timeout"), limitMs);
"""

STATE = r"""
const resolve = arguments[arguments.length - 1];
(async () => {
  const um = Cc["@mozilla.org/updates/update-manager;1"].getService(Ci.nsIUpdateManager);
  const pick = u => u ? {state: u.state, buildID: u.buildID, appVersion: u.appVersion, errorCode: u.errorCode,
                         statusText: u.statusText} : null;
  const call = async (fn, attr) => { try { return pick(typeof um[fn] == "function" ? await um[fn]() : um[attr]); }
                                     catch (e) { return {error: String(e)}; } };
  let history = [];
  try { history = (await um.getHistory()).map(pick); } catch (e) { history = [{error: String(e)}]; }
  const root = Services.dirsvc.get("UpdRootD", Ci.nsIFile).path;
  const read = async p => { try { return await IOUtils.readUTF8(p); } catch (e) { return null; } };
  const ud = root + "/updates";
  return {ready: await call("getReadyUpdate", "readyUpdate"), downloading: await call("getDownloadingUpdate", "downloadingUpdate"),
          history, root, status0: await read(ud + "/0/update.status"), log0: await read(ud + "/0/update.log"),
          lastLog: await read(ud + "/last-update.log")};
})().then(resolve, e => resolve({error: String(e)}));
"""


class Server:
    """GitHub's release layout on 127.0.0.1: releases/latest/download/<file> redirects to an asset; assets honour Range."""

    def __init__(self, files, page):
        self.files, self.page, self.hits = files, page, []
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                m = re.match(r"^/(good|bad)/releases/latest/download/([^/]+\.xml)$", path)
                n = re.match(r"^/releases/download/[^/]+/([^/]+)$", path)
                if m:
                    srv.hits.append(("redirect", path, m.group(2)))
                    return self.redirect("/assets/%s.xml" % m.group(1))
                if n:
                    srv.hits.append(("redirect", path, n.group(1)))
                    return self.redirect("/assets/" + n.group(1))
                if path == "/page.html":
                    srv.hits.append(("page", path, ""))
                    return self.send_bytes(srv.page.encode(), "text/html")
                if path.startswith("/assets/") and path[8:] in srv.files:
                    srv.hits.append(("asset", path, self.headers.get("Range") or ""))
                    with open(srv.files[path[8:]], "rb") as f:
                        data = f.read()
                    return self.send_bytes(data, "text/xml" if path.endswith(".xml") else "application/octet-stream")
                srv.hits.append(("404", path, ""))
                self.send_response(404)
                self.end_headers()

            def redirect(self, to):
                self.send_response(302)
                self.send_header("Location", "http://%s%s" % (self.headers.get("Host"), to))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def send_bytes(self, data, ctype):
                rng = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "")
                start, end = 0, len(data) - 1
                if rng:
                    start = int(rng.group(1))
                    end = min(int(rng.group(2)), len(data) - 1) if rng.group(2) else len(data) - 1
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", "bytes */%d" % len(data))
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(data)))
                else:
                    self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                try:
                    self.wfile.write(data[start:end + 1])
                except (BrokenPipeError, ConnectionResetError):
                    pass

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.httpd = S(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


class Host:
    """Shell commands where the browser runs: the Mac over ssh, or here."""

    def __init__(self, ssh, ssh_opts=()):
        self.ssh, self.ssh_opts = ssh, list(ssh_opts)
        self.launcher = None

    def sh(self, script, timeout=300):
        if self.ssh:
            return self.launcher.sh(script, timeout=timeout)
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--ssh", metavar="HOST")
    where.add_argument("--binary", help="a browser here (its folder, its executable, or an .app)")
    ap.add_argument("--app", help="with --ssh: the installed earlier build on the Mac (.app)")
    ap.add_argument("--workdir", required=True, help="everything the test makes goes here (on the Mac with --ssh)")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--nice", type=int, default=10)
    ap.add_argument("--standin", action="store_true", help="the browser trusts other keys: the update must be refused")
    ap.add_argument("--ssh-config")
    ap.add_argument("--patience", type=int, default=300,
                    help="seconds to allow each remote-control call, the first one included (a busy machine needs more)")
    a = ap.parse_args()
    spec = json.load(open(a.spec))
    env = dict(e.split("=", 1) for e in a.env)
    opts = ["-F", a.ssh_config] if a.ssh_config else []
    record = {"tool": "update_test", "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": [],
              "from_build_id": spec.get("from_build_id"), "to_build_id": spec.get("build_id"), "standin": a.standin,
              "phases": {}}
    checks = record["checks"]

    def check(cid, ok, detail=""):
        status = "pass" if ok else "fail"
        if a.standin and cid in STANDIN_XFAIL:
            status = "xfail" if not ok else "xpass"
        checks.append({"id": cid, "status": status, "detail": str(detail)[:2000]})
        print("[%s] %s %s %s" % (time.strftime("%H:%M:%S"), status.upper(), cid, str(detail)[:300]), flush=True)
        return ok

    def finish(code):
        record["verdict"] = "pass" if code == 0 else "fail"
        record["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record["server_hits"] = server.hits if server else []
        with open(a.json, "w") as f:
            json.dump(record, f, indent=1)
        sys.exit(code)

    server = None
    host = Host(a.ssh, opts)
    work = a.workdir.rstrip("/")
    run_dir = os.path.dirname(work)
    mac = bool(a.ssh)
    if mac:
        if not a.app:
            ap.error("--ssh needs --app")
        app = a.app.rstrip("/")
    else:
        app = os.path.abspath(a.binary)
        if os.path.isfile(app):
            app = os.path.dirname(app)
    token = secrets.token_hex(6)
    tunnel = None
    launchers = []
    try:
        # the files the browser will be offered
        files = {"good.xml": os.path.join(os.path.dirname(a.json), "update-good.xml"),
                 "bad.xml": os.path.join(os.path.dirname(a.json), "update-bad.xml"),
                 spec["mar_name"]: spec["good_mar"], "refused-" + spec["mar_name"]: spec["bad_mar"]}
        page = "<!doctype html><title>%s</title><p>update test" % PAGE_TITLE
        server = Server(files, page)
        # the browser's 127.0.0.1:port reaches the server
        if mac:
            first = SshLauncher(a.ssh, app, workdir=work + "/ctl", ssh_opts=opts)
            host.launcher = first
            rc, out = first.sh("umask 077; mkdir -p %s && echo ok" % shlex.quote(work + "/ctl"))
            if rc != 0:
                record["setup_error"] = "the work folder could not be made on the Mac: " + out[-300:]
                finish(2)
            for _ in range(5):
                port = random.randint(20000, 60000)
                tunnel = subprocess.Popen(["ssh"] + opts + SSH_PATIENT + ["-N", "-o", "ExitOnForwardFailure=yes",
                                          "-o", "ServerAliveInterval=15", "-R", "%d:127.0.0.1:%d" % (port, server.port),
                                          a.ssh], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                ok = False
                for _ in range(30):
                    time.sleep(1)
                    if tunnel.poll() is not None:
                        break
                    rc, out = host.sh("curl -s -m 10 -o /dev/null -w '%%{http_code}' http://127.0.0.1:%d/page.html" % port)
                    if out.strip().endswith("200"):
                        ok = True
                        break
                if ok:
                    break
                tunnel.terminate()
                tunnel = None
            if not tunnel:
                record["setup_error"] = "no reverse tunnel from the Mac's loopback to the test server"
                finish(2)
            # held awake (dark) for the whole test; the process carries the work folder in its arguments, so the
            # runner's clean-up of the run folder ends it too
            host.sh("nohup caffeinate -s /bin/bash -c 'sleep 3600' %s/hold </dev/null >/dev/null 2>&1 &" % shlex.quote(work))
        else:
            port = server.port
            os.makedirs(work, exist_ok=True)
        record["port"] = port
        base = "http://127.0.0.1:%d" % port
        for which, mar_key in (("good", spec["mar_name"]), ("bad", "refused-" + spec["mar_name"])):
            r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "update", "make-update-xml.py"), "--test-local",
                                "--mar", files[mar_key], "--url", "%s/releases/download/%s/%s" % (base, spec["tag"], mar_key),
                                "--app-version", spec["app_version"], "--display-version", spec["display_version"],
                                "--build-id", spec["build_id"], "--details-url", base + "/page.html",
                                "-o", files[which + ".xml"]], capture_output=True, text=True)
            if r.returncode:
                record["setup_error"] = "make-update-xml.py: " + r.stdout + r.stderr
                finish(2)
        update_file = spec.get("update_file", "update-%BUILD_TARGET%-%CHANNEL%.xml")
        want_name = update_file.replace("%BUILD_TARGET%", "Darwin_x86_64-gcc3").replace("%CHANNEL%", "esr") if mac else None

        def policy(where_app, which):
            pol = {"policies": {"AppUpdateURL": "%s/%s/releases/latest/download/%s" % (base, which, update_file)}}
            d = (where_app + "/Contents/Resources/distribution") if mac else (where_app + "/distribution")
            rc, out = host.sh("mkdir -p %s && cat > %s/policies.json <<'__OMB__'\n%s\n__OMB__\necho ok"
                              % (shlex.quote(d), shlex.quote(d), json.dumps(pol)))
            if rc != 0:
                raise RuntimeError("could not write the policy: " + out[-300:])

        def fingerprint(where_app):
            """Size, time and path of every file of the app, as a list. Left out: the policy this test writes and, here
            on Linux, the browser's update bookkeeping, which lives in the install folder there (on macOS it is in the
            user's Caches folder)."""
            if mac:
                cmd = ("cd %s && find . -type f ! -path './Contents/Resources/distribution/*' -exec stat -f '%%z %%m %%N' {} + "
                       "| LC_ALL=C sort" % shlex.quote(where_app))
            else:
                cmd = ("cd %s && find . -type f ! -path './distribution/*' ! -path './updates/*' ! -name updates.xml "
                       "! -name active-update.xml ! -name update-config.json ! -name .parentlock -printf '%%s %%T@ %%p\\n' "
                       "| LC_ALL=C sort" % shlex.quote(where_app))
            return host.sh(cmd, timeout=600)[1].strip().splitlines()

        def differs(a, b):
            sa, sb = set(a), set(b)
            return sorted(sb - sa)[:5] + ['(gone) ' + x for x in sorted(sa - sb)[:5]]

        def start(where_app, sub, prefs_extra=None):
            if mac:
                L = SshLauncher(a.ssh, where_app, workdir="%s/%s" % (work, sub), ssh_opts=opts, nice=a.nice)
            else:
                exe = os.path.join(where_app, "firefox") if os.path.isdir(where_app) and not where_app.endswith(".app") else where_app
                L = LocalLauncher(exe, workdir=os.path.join(work, sub))
            launchers.append(L)
            if not getattr(L, "port", None):
                L.prepare(extra_prefs=dict(UPDATE_PREFS, **(prefs_extra or {})))
            L.start(headless=True, env=env)
            return L, session(L)

        def session(L):
            m = Marionette(*L.connect_host())
            m.default_timeout = max(300, a.patience)
            m.connect(timeout=max(180, a.patience))
            m.send("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"unhandledPromptBehavior": "dismiss"}}},
                   timeout=a.patience)
            m.set_timeouts(script=1200)
            return m

        def again(L):
            """The same profile, started again (a new tunnel for Marionette: the old one goes first)."""
            if getattr(L, "tunnel", None) is not None and L.tunnel.poll() is None:
                L.tunnel.terminate()
                L.tunnel.wait(10)
            L.start(headless=True, env=env)
            return session(L)

        def quit(L, m):
            m.quit()
            m.close()
            gone = False
            for _ in range(120):
                if mac:
                    rc, _o = host.sh("pgrep -f -- %s >/dev/null" % shlex.quote(L.profile), timeout=60)
                    gone = rc != 0
                else:
                    gone = subprocess.run(["pgrep", "-f", "--", L.profile], capture_output=True).returncode != 0
                if gone:
                    break
                time.sleep(1)
            return gone

        def under_run(path):
            p = (path or "").replace("/private/tmp/", "/tmp/")
            return p.startswith(run_dir.replace("/private/tmp/", "/tmp/") + "/") if mac else True

        # ---- 2. refused ---------------------------------------------------------------------------------------
        neg = (work + "/refused/" + os.path.basename(app)) if mac else os.path.join(work, "refused-app")
        rc, out = host.sh("mkdir -p %s && %s %s %s && echo ok" % (shlex.quote(os.path.dirname(neg)),
                          "ditto" if mac else "cp -a", shlex.quote(app), shlex.quote(neg)), timeout=1200)
        if rc != 0:
            record["setup_error"] = "copying the app failed: " + out[-300:]
            finish(2)
        policy(neg, "bad")
        fp0 = fingerprint(neg)
        L, m = start(neg, "refused-run")
        f = m.execute(FACTS, context="chrome")
        record["phases"]["refused"] = ph = {"facts_before": f}
        check("refused.starts-as-earlier-build", f.get("buildID") == spec["from_build_id"],
              "%s (want %s)" % (f.get("buildID"), spec["from_build_id"]))
        check("refused.update-folder-in-run-folder", under_run(f["dirs"].get("UpdRootD")), f["dirs"].get("UpdRootD"))
        ph["check"] = m.execute_async(CHECK, args=[900000], context="chrome", timeout=960)
        time.sleep(3)
        ph["state"] = m.execute_async(STATE, context="chrome", timeout=120)
        trace = [n for _, n in ph["check"].get("trace", [])]
        got_bad = [h for h in server.hits if h[0] == "asset" and h[1].endswith("refused-" + spec["mar_name"])]
        check("refused.offered-and-downloaded", bool(got_bad) and any(s in trace for s in ("DOWNLOADING", "STAGING",
              "DOWNLOAD_FAILED", "MANUAL_UPDATE")),
              "trace %s; %d download request(s)" % (trace, len(got_bad)))
        st = ph["state"]
        texts = " ".join(str(st.get(k) or "") for k in ("status0", "log0", "lastLog"))
        hist = json.dumps(st.get("history"))
        refused = ("failed: 19" in texts or "CERT_VERIFY_ERROR" in texts or '"errorCode": 19' in hist) \
            and "READY_FOR_RESTART" not in trace
        check("refused.signature-refused", refused, "end %s; status %r; history %s" % (
              ph["check"].get("end"), (st.get("status0") or "").strip(), hist[:400]))
        if want_name:
            asked = [h[2] for h in server.hits if h[0] == "redirect" and h[1].startswith("/bad/")]
            check("refused.asked-the-release-file-name", want_name in asked, "asked %s, each release carries %s" % (asked, want_name))
        quit(L, m)
        fp1 = fingerprint(neg)
        check("refused.app-unchanged", fp1 == fp0 and len(fp0) > 0,
              "%d files, sizes and times unchanged" % len(fp0) if fp1 == fp0 else "changed: %s" % differs(fp0, fp1))
        m = again(L)
        f2 = m.execute(FACTS, context="chrome")
        check("refused.starts-again-as-earlier-build", f2.get("buildID") == spec["from_build_id"], f2.get("buildID"))
        quit(L, m)

        # ---- 3. updated ---------------------------------------------------------------------------------------
        policy(app, "good")
        L, m = start(app, "updated-run")
        f = m.execute(FACTS, context="chrome")
        record["phases"]["updated"] = ph = {"facts_before": f}
        check("updated.starts-as-earlier-build", f.get("buildID") == spec["from_build_id"],
              "%s (want %s)" % (f.get("buildID"), spec["from_build_id"]))
        check("updated.can-apply", f.get("canApply") is True and f.get("otherInstance") is False and not f.get("disabled"),
              "canUsuallyApplyUpdates %s, otherInstance %s, disabled %s" % (f.get("canApply"), f.get("otherInstance"), f.get("disabled")))
        seed = m.execute_async(SEED, args=[token], context="chrome", timeout=120)
        check("updated.data-written", seed.get("ok") is True, seed)
        ph["data_before"] = m.execute_async(DATA, args=[token], context="chrome", timeout=120)
        ph["check"] = m.execute_async(CHECK, args=[1500000], context="chrome", timeout=1560)
        trace = [n for _, n in ph["check"].get("trace", [])]
        got_good = [h for h in server.hits if h[0] == "asset" and h[1].endswith("/" + spec["mar_name"])]
        # (a check the browser started by itself during a slow start may have downloaded it already: the trace then
        # begins at STAGING)
        check("updated.offered-and-downloaded", bool(got_good) and any(s in trace for s in ("DOWNLOADING", "STAGING",
              "READY_FOR_RESTART")), "trace %s; %d download request(s)" % (trace, len(got_good)))
        time.sleep(2)
        ph["state_before_restart"] = m.execute_async(STATE, context="chrome", timeout=120)
        staged = ph["check"].get("end") == "READY_FOR_RESTART"
        check("updated.staged", staged, "end %s; ready %s" % (ph["check"].get("end"), ph["state_before_restart"].get("ready")))
        upd = (ph["state_before_restart"].get("root") or f["dirs"].get("UpdRootD") or "") + "/updates/0"
        quit(L, m)
        # The switch the browser's next start makes: its updater replaces the app with the staged copy. Run here as
        # Firefox runs it (toolkit/xre/nsUpdateDriver.cpp ApplyUpdate: protocol 3, update folder, app, staged copy,
        # "first", <pid>/replace), without the callback that relaunches the browser: on OS X before 10.15 that relaunch
        # goes through Launch Services without the environment, which would take the copy out of its decoy home.
        if mac:
            updater = app + "/Contents/MacOS/updater.app/Contents/MacOS/org.mozilla.updater"
            staged_dir = upd + "/Updated.app"
        else:
            updater = app + "/updater"
            staged_dir = app + "/updated"
        q = shlex.quote
        # MOZ_APP_SILENT_START: no progress window and no elevation prompt (updater.cpp, as for a silent restart)
        rc, out = host.sh("cd %s && MOZ_APP_SILENT_START=1 %s 3 %s %s %s first 0/replace; echo \"updater_exit=$?\"; "
                          "echo \"status=$(cat %s/update.status 2>/dev/null)\"; ls -d %s 2>/dev/null | sed 's/^/left=/'; true"
                          % (q(work), q(updater), q(upd), q(app), q(staged_dir), q(upd), q(staged_dir)), timeout=1800)
        sw = dict(l.split("=", 1) for l in out.splitlines() if "=" in l and l.split("=", 1)[0] in ("updater_exit", "status", "left"))
        ph["switch"] = dict(sw, output=out[-1500:])
        check("updated.switched", sw.get("updater_exit") == "0" and sw.get("status", "").startswith("succeeded")
              and not sw.get("left"), sw)
        m = again(L)
        back = True
        if back:
            if mac:   # held awake (dark) while the new build runs
                host.sh("p=$(pgrep -f -- %s | head -1); [ -n \"$p\" ] && { nohup caffeinate -s -w $p </dev/null >/dev/null 2>&1 & }; true"
                        % shlex.quote(L.profile))
            f = m.execute(FACTS, context="chrome")
            ph["facts_after"] = f
            check("updated.new-build", f.get("buildID") == spec["build_id"] and f.get("version") == spec["app_version"],
                  "%s %s (want %s %s)" % (f.get("version"), f.get("buildID"), spec["app_version"], spec["build_id"]))
            check("updated.update-folder-in-run-folder", under_run(f["dirs"].get("UpdRootD")) and under_run(f["dirs"].get("UAppData")),
                  "%s; %s" % (f["dirs"].get("UpdRootD"), f["dirs"].get("UAppData")))
            d2 = m.execute_async(DATA, args=[token], context="chrome", timeout=120)
            ph["data_after"] = d2
            check("updated.data-after", d2.get("bookmark") is True and d2.get("login") is True and d2.get("setting") is True, d2)
            ph["state_after"] = st = m.execute_async(STATE, context="chrome", timeout=120)
            h = (st.get("history") or [{}])[0] or {}
            check("updated.history", h.get("state") == "succeeded" and h.get("buildID") == spec["build_id"],
                  "history[0] %s; last-update.log ends %r" % (h, (st.get("lastLog") or "")[-200:]))
            try:
                m.navigate(base + "/page.html")
                title = m.execute("return document.title;", context="content")
            except Exception as e:  # noqa: BLE001
                title = "error: %s" % e
            check("updated.page-loads", title == PAGE_TITLE, title)
            quit(L, m)
        if mac:
            rc, out = host.sh("sed -n 's/^BuildID=//p' %s/Contents/Resources/application.ini; "
                              "/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' %s/Contents/Info.plist; "
                              "xattr %s | tr '\\n' ' '; echo; ls -d %s/Contents/MacOS/updated.app 2>/dev/null | wc -l"
                              % tuple(shlex.quote(app) for _ in range(4)))
            lines = (out.strip().splitlines() + ["", "", "", ""])[:4]
            ph["on_disk"] = {"build_id": lines[0].strip(), "bundle_id": lines[1].strip(), "xattr": lines[2].strip(),
                             "updated_app_inside": lines[3].strip()}
            check("updated.on-disk", lines[0].strip() == spec["build_id"] and lines[1].strip() == spec.get("bundle_id")
                  and lines[3].strip() == "0", ph["on_disk"])
        else:
            rc, out = host.sh("sed -n 's/^BuildID=//p' %s/application.ini" % shlex.quote(app))
            check("updated.on-disk", out.strip() == spec["build_id"], out.strip())
        ok = all(c["status"] in ("pass", "xfail") for c in checks)
        finish(0 if ok else 1)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        import traceback
        record["error"] = traceback.format_exc()[-3000:]
        checks.append({"id": "error", "status": "fail", "detail": str(e)[:1000]})
        finish(1)
    finally:
        for L in launchers:
            try:
                L.kill()
            except Exception:  # noqa: BLE001
                pass
        if mac and host.launcher:
            try:
                host.sh("pkill -f -- %s 2>/dev/null; true" % shlex.quote(work + "/hold"))
            except Exception:  # noqa: BLE001
                pass
        if tunnel and tunnel.poll() is None:
            tunnel.terminate()
        for L in launchers + ([host.launcher] if host.launcher else []):
            try:
                subprocess.run(["ssh"] + opts + ["-o", "ControlPath=" + L.ctl, "-O", "exit", a.ssh], capture_output=True) \
                    if mac else None
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    main()
