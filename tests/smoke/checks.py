"""The smoke suite's checks. Each takes a Run and returns (status, detail, data).

status: "pass", "fail" or "skip". The runner turns fail into xfail when the expectations
file says so. Checks are independent where they can be; startup and quit are the bookends.
"""
import base64
import io
import json
import os
import time
import zipfile

from marionette import MarionetteError

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
BLANK = "data:text/html;charset=utf-8,<!doctype html><title>omb</title><body></body>"


def b64file(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


ERROR_PAGE_JS = """
const b = gBrowser.selectedBrowser;
return {uri: b.documentURI ? b.documentURI.spec : null, current: b.currentURI.spec,
        title: b.contentTitle, remoteType: b.remoteType};
"""


def page_state(run):
    return run.m.execute(ERROR_PAGE_JS, context="chrome")


def is_error_page(uri):
    return bool(uri) and uri.split("?")[0] in ("about:neterror", "about:certerror", "about:blocked",
                                               "about:tabcrashed", "about:httpsonlyerror")


def load(run, url, timeout=45):
    """Navigate the current tab; return (seconds, state, error text or None)."""
    run.m.set_timeouts(page_load=timeout)
    t0 = time.monotonic()
    err = None
    try:
        run.m.navigate(url)
    except MarionetteError as e:
        err = str(e)
    dt = round(time.monotonic() - t0, 2)
    try:
        st = page_state(run)
    except MarionetteError as e:
        st = {"uri": None, "error": str(e)}
    return dt, st, err


# ---------------------------------------------------------------------------
def check_startup(run):
    info = run.m.execute("""
      const s = Services.startup.getStartupInfo();
      const out = {};
      for (const k of Object.keys(s)) { if (s[k] && s.process) out[k] = s[k] - s.process; }
      return out;""", context="chrome")
    data = {"connect_s": run.t_connect, "session_s": run.t_session, "startup_ms_from_process_start": info}
    limit = run.opts.startup_budget
    # The browser's own clock (process start to session restored) is the start time; the driver's time adds the
    # ssh tunnel and the remote launch, which over ssh to a remote Mac can be several times longer.
    own = info.get("sessionRestored") or info.get("firstPaint2") or info.get("firstPaint")
    t = own / 1000.0 if own else run.t_session
    data["start_s"] = round(t, 2)
    status = "pass" if t <= limit else "fail"
    return status, "ready %.1f s after its process started; driver session at %.1f s (budget %d s)" % (
        t, run.t_session, limit), data


def check_version(run):
    d = run.m.execute("""
      const {AppConstants} = ChromeUtils.importESModule("resource://gre/modules/AppConstants.sys.mjs");
      const ai = Services.appinfo;
      const sys = {};
      for (const k of ["version", "kernel_version", "arch", "name", "memsize", "cpucount", "cpuname"]) {
        try { sys[k] = Services.sysinfo.getProperty(k); } catch (e) {}
      }
      let distribution = "";
      try { distribution = Services.prefs.getDefaultBranch("").getCharPref("distribution.id", ""); } catch (e) {}
      return {name: ai.name, vendor: ai.vendor, version: ai.version, buildID: ai.appBuildID,
              platformVersion: ai.platformVersion, os: ai.OS, abi: ai.XPCOMABI, widget: ai.widgetToolkit,
              channel: AppConstants.MOZ_UPDATE_CHANNEL, sandboxCompiled: AppConstants.MOZ_SANDBOX,
              updater: AppConstants.MOZ_UPDATER, crashreporter: AppConstants.MOZ_CRASHREPORTER,
              debug: AppConstants.DEBUG, sourceURL: AppConstants.SOURCE_REVISION_URL || "",
              distribution, sys,
              appDir: Services.dirsvc.get("GreD", Ci.nsIFile).path,
              profileDir: Services.dirsvc.get("ProfD", Ci.nsIFile).path,
              dirs: Object.fromEntries(["Home", "UAppData", "ProfLD", "UpdRootD", "DefProfRt"].map(k => {
                try { return [k, Services.dirsvc.get(k, Ci.nsIFile).path]; } catch (e) { return [k, null]; } }))};""",
                      context="chrome")
    run.facts.update(d)
    problems = []
    if run.opts.expect_version and d["version"] != run.opts.expect_version:
        problems.append("version %s, expected %s" % (d["version"], run.opts.expect_version))
    if d["debug"]:
        problems.append("a debug build")
    want_profile = os.path.normpath(run.launcher.profile)
    if os.path.normpath(d["profileDir"]).rstrip("/").split("/")[-1] != want_profile.rstrip("/").split("/")[-1]:
        problems.append("running on profile %s, not the test profile" % d["profileDir"])
    detail = "%s %s (build %s, %s, %s)" % (d["name"], d["version"], d["buildID"], d["os"], d["abi"])
    return ("fail" if problems else "pass"), detail + ("; " + "; ".join(problems) if problems else ""), d


SANDBOX_PROBE = r"""
const [canary, resolve] = arguments;
const results = [];
const name = "omb-sandbox-probe-" + Math.random().toString(36).slice(2);
const listener = {receiveMessage(m) { results.push(m.data); }};
Services.ppmm.addMessageListener(name, listener);
const script = "data:,(" + encodeURIComponent(String(async function(canary, name) {
  let out = {pid: Services.appinfo.processID, remoteType: Services.appinfo.remoteType};
  try {
    // an ordinary open() from this process, which the OS sandbox decides
    const f = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
    f.initWithPath(canary);
    const s = Cc["@mozilla.org/network/file-input-stream;1"].createInstance(Ci.nsIFileInputStream);
    s.init(f, 0x01, 0, 0);
    const sis = Cc["@mozilla.org/scriptableinputstream;1"].createInstance(Ci.nsIScriptableInputStream);
    sis.init(s);
    const text = sis.read(64);
    s.close();
    out.read = "allowed"; out.bytes = text.length;
  } catch (e) { out.read = "denied"; out.error = String(e).slice(0, 200); }
  sendAsyncMessage(name, out);
})) + ")(" + JSON.stringify(canary) + "," + JSON.stringify(name) + ")";
Services.ppmm.loadProcessScript(script, false);
setTimeout(() => {
  Services.ppmm.removeMessageListener(name, listener);
  Services.ppmm.removeDelayedProcessScript(script);
  resolve(results);
}, 4000);
"""


def check_sandbox(run):
    cfg = run.m.execute("""
      const {AppConstants} = ChromeUtils.importESModule("resource://gre/modules/AppConstants.sys.mjs");
      const out = {compiled: !!AppConstants.MOZ_SANDBOX, prefs: {}};
      for (const k of Services.prefs.getChildList("security.sandbox.")) {
        const t = Services.prefs.getPrefType(k);
        out.prefs[k] = t == Services.prefs.PREF_INT ? Services.prefs.getIntPref(k)
                     : t == Services.prefs.PREF_BOOL ? Services.prefs.getBoolPref(k)
                     : Services.prefs.getStringPref(k);
      }
      if (out.compiled) {
        try {
          const s = Cc["@mozilla.org/sandbox/sandbox-settings;1"].getService(Ci.mozISandboxSettings);
          out.effectiveContentSandboxLevel = s.effectiveContentSandboxLevel;
        } catch (e) { out.settingsError = String(e); }
      }
      return out;""", context="chrome")
    # A file the parent can read, outside every content-sandbox read rule: the work folder.
    canary = run.launcher.workdir + "/sandbox-canary.txt"
    run.m.execute_async("""
      const [p, resolve] = arguments;
      IOUtils.writeUTF8(p, "omb sandbox canary\\n").then(() => resolve(true), e => resolve(String(e)));""",
                        [canary], context="chrome")
    # Make sure at least one web content process exists.
    run.m.navigate(BLANK)
    probes = run.m.execute_async(SANDBOX_PROBE, [canary], context="chrome", timeout=30)
    content = [p for p in probes if p.get("remoteType") and p["remoteType"] != "extension"]
    data = dict(cfg, probes=probes)
    level = cfg.get("effectiveContentSandboxLevel", 0)
    allowed = [p for p in content if p.get("read") == "allowed"]
    denied = [p for p in content if p.get("read") == "denied"]
    problems = []
    if not cfg["compiled"]:
        problems.append("sandbox not compiled into this build (MOZ_SANDBOX off)")
    elif level < 1:
        problems.append("content sandbox level %s" % level)
    if not content:
        problems.append("no content process answered the file-read probe")
    if allowed:
        problems.append("%d of %d content processes READ a file outside the sandbox (%s)"
                        % (len(allowed), len(content), ", ".join(sorted({p["remoteType"] for p in allowed}))))
    detail = "compiled %s; content level %s; file read denied in %d of %d content processes" % (
        "in" if cfg["compiled"] else "OUT", level, len(denied), len(content))
    return ("fail" if problems else "pass"), detail + ("; " + "; ".join(problems) if problems else ""), data


def check_sandbox_per_process(run):
    """Ask macOS itself which child processes are sandboxed (tests/sandbox/probe.py, sandbox_check())."""
    if run.launcher.platform != "mac":
        return "skip", "macOS only: asks the kernel which child processes are sandboxed", {}
    probe = os.path.join(os.path.dirname(HERE), "sandbox", "probe.py")
    if not os.path.exists(probe) or not run.launcher.app:
        return "skip", "tests/sandbox/probe.py or the .app path is not available", {}
    load(run, "https://www.mozilla.org/", timeout=60)  # make sure web content, RDD and others are running
    out_file = run.launcher.workdir + "/sandbox-probe.json"
    args = ["--app", run.launcher.app, "--profile", run.launcher.profile, "--json", out_file]
    if run.launcher.home:
        args += ["--home", run.launcher.home]  # the home the browser (and its sandbox policy) sees
    rc, out, res = run.launcher.run_python(probe, args, result_file=out_file)
    try:
        report = json.loads(res) if res else {}
    except ValueError:
        report = {}
    kids = report.get("children", [])
    types = {}
    for k in kids:
        t = types.setdefault(k["type"], [0, 0])
        t[0] += 1
        t[1] += 1 if k["sandboxed"] else 0
    detail = ", ".join("%s %d/%d sandboxed" % (t, v[1], v[0]) for t, v in sorted(types.items())) or out.strip()[-200:]
    fails = report.get("failures", [])
    if fails:
        detail += "; " + "; ".join(fails[:3]) + (" (+%d more)" % (len(fails) - 3) if len(fails) > 3 else "")
    return ("pass" if rc == 0 else "fail"), detail, {"report": report, "output": out[-2000:]}


SERVICES_JS = """
const [names, providers] = arguments; const out = {prefs: {}, providers: {}};
const d = Services.prefs.getDefaultBranch("");
for (const n of names) {
  const t = Services.prefs.getPrefType(n); let v = null;
  try {
    if (t == Services.prefs.PREF_BOOL) v = d.getBoolPref(n);
    else if (t == Services.prefs.PREF_INT) v = d.getIntPref(n);
    else if (t == Services.prefs.PREF_STRING) v = d.getCharPref(n);
  } catch (e) { v = null; }
  out.prefs[n] = {default: v, user: Services.prefs.prefHasUserValue(n), locked: Services.prefs.prefIsLocked(n)};
}
for (const p of providers) {
  try { out.providers[p] = JSON.parse(Services.prefs.getCharPref(p)).enabled; } catch (e) { out.providers[p] = "missing"; }
}
return out;
"""


def check_services_defaults(run):
    """Default preferences our build ships (tests/services/expected-prefs.json; docs/SERVICES.md)."""
    with open(os.path.join(os.path.dirname(HERE), "services", "expected-prefs.json")) as f:
        spec = json.load(f)
    r = run.m.execute(SERVICES_JS, [list(spec["prefs"]), spec["asrouter_providers_off"]], context="chrome")
    bad = []
    for n, (want, lock) in spec["prefs"].items():
        got = r["prefs"][n]
        if got["default"] != want or got["user"] or got["locked"] != lock:
            bad.append("%s: default %r%s%s (want %r%s)" % (n, got["default"], ", user-set" if got["user"] else "",
                                                       ", locked" if got["locked"] else "", want,
                                                       ", locked" if lock else ""))
    for p, enabled in r["providers"].items():
        if enabled is not False:
            bad.append("%s enabled=%r" % (p.split(".")[-1], enabled))
    total = len(spec["prefs"]) + len(r["providers"])
    detail = "%d of %d defaults as our build sets them" % (total - len(bad), total)
    if bad:
        detail += "; differ: " + "; ".join(bad[:4]) + (" (+%d more)" % (len(bad) - 4) if len(bad) > 4 else "")
    return ("fail" if bad else "pass"), detail, dict(r, differ=bad)


def check_sandbox_inprocess(run):
    """The in-process sandbox probe: each content process tries to read the profile's secrets and the
    user's folders and to write a login item; the operating system must refuse every one."""
    script = os.path.join(os.path.dirname(HERE), "sandbox", "inprocess.js")
    if not os.path.exists(script):
        return "skip", "tests/sandbox/inprocess.js is not available", {}
    run.m.navigate(BLANK)
    with open(script) as f:
        src = f.read()
    cfg = {"home": run.launcher.home, "profile": run.launcher.profile, "app": run.launcher.app or run.launcher.binary}
    if run.launcher.platform != "mac":
        cfg["assumeExists"] = True  # linux's sandbox refuses even stat; the macOS paths below do not exist there
    r = run.m.execute_async(src, [cfg], context="chrome", timeout=60)
    procs = r.get("processes", [])
    fails = r.get("failures", [])
    if run.launcher.platform != "mac":
        # the two macOS control reads (allowed files) cannot pass off macOS; judge the refusals only
        fails = [f for f in fails if "control:" not in f]
    detail = "%d content processes; %d refusals failed%s" % (len(procs), len(fails),
                                                            ": " + "; ".join(fails[:3]) if fails else "")
    if r.get("inconclusive"):
        detail += "; %d inconclusive" % len(r["inconclusive"])
    status = "pass" if procs and not fails else "fail"
    return status, detail, r


def troubleshoot(run):
    if run.snapshot is None:
        run.snapshot = run.m.execute_async("""
          const resolve = arguments[arguments.length - 1];
          const {Troubleshoot} = ChromeUtils.importESModule("resource://gre/modules/Troubleshoot.sys.mjs");
          Promise.resolve(Troubleshoot.snapshot()).then(s => resolve(JSON.parse(JSON.stringify(s))),
                                                          e => resolve({error: String(e)}));""",
                                           context="chrome", timeout=60)
    return run.snapshot


def check_multiprocess(run):
    run.m.navigate(BLANK)
    procs = run.m.execute_async("""
      const resolve = arguments[arguments.length - 1];
      ChromeUtils.requestProcInfo().then(i => resolve({type: i.type, count: i.children.length,
          types: i.children.map(c => c.type)}), e => resolve({error: String(e)}));""", context="chrome")
    ai = run.m.execute("return {e10s: Services.appinfo.browserTabsRemoteAutostart, "
                       "fission: Services.appinfo.fissionAutostart, "
                       "maxContent: Services.prefs.getIntPref('dom.ipc.processCount', -1)};", context="chrome")
    data = dict(ai, processes=procs)
    types = procs.get("types", [])
    web = [t for t in types if t.startswith("web") or t in ("webIsolated", "webServiceWorker", "withCoopCoep",
                                                             "prealloc", "privilegedabout", "file")]
    ok = ai["e10s"] and len(web) >= 1
    return ("pass" if ok else "fail"), "multiprocess %s, fission %s, child processes: %s" % (
        ai["e10s"], ai["fission"], ", ".join(sorted(set(types)))), data


COMPOSITOR_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const u = win.windowUtils;
const gfx = Cc["@mozilla.org/gfx/info;1"].getService(Ci.nsIGfxInfo);
let features = [];
try { features = (gfx.getFeatureLog().features || []).slice(0, 20)
        .map(f => ({name: f.name, status: f.status, description: f.description})); } catch (e) {}
return {windowLayerManagerType: u.layerManagerType, windowLayerManagerRemote: u.layerManagerRemote,
        features};
"""


def check_compositor(run, need_hardware=False):
    # Read directly: Troubleshoot.snapshot() (about:support) is its own check, last, because it can hang.
    data = run.m.execute(COMPOSITOR_JS, context="chrome")
    lm = data.get("windowLayerManagerType") or ""
    remote = data.get("windowLayerManagerRemote")
    if need_hardware:
        ok = lm.startswith("WebRender") and "Software" not in lm and remote
        return ("pass" if ok else "fail"), "compositor %r, remote %s" % (lm, remote), data
    ok = bool(lm) and lm != "None"
    return ("pass" if ok else "fail"), "compositor %r, remote %s" % (lm, remote), data


TLS_INFO_JS = """
const si = gBrowser.securityUI && gBrowser.securityUI.secInfo;
if (!si) return null;
const names = {1: "TLS 1.0", 2: "TLS 1.1", 3: "TLS 1.2", 4: "TLS 1.3"};
let issuer = null;
try { issuer = si.serverCert && (si.serverCert.issuerOrganization || si.serverCert.issuerCommonName); } catch (e) {}
return {protocol: names[si.protocolVersion] || si.protocolVersion, cipher: si.cipherName,
        issuer, errorCode: si.errorCodeString || null};
"""


def check_tls(run):
    rows, bad = [], []
    for url in run.opts.tls_sites:
        dt, st, err = load(run, url)
        info = None
        try:
            info = run.m.execute(TLS_INFO_JS, context="chrome")
        except MarionetteError:
            pass
        ok = not is_error_page(st.get("uri")) and info and info.get("protocol") in ("TLS 1.2", "TLS 1.3")
        rows.append({"url": url, "seconds": dt, "ok": bool(ok), "tls": info, "page": st.get("uri"),
                     "error": err})
        if not ok:
            bad.append(url)
    detail = "%d of %d sites over TLS 1.2+" % (len(rows) - len(bad), len(rows))
    return ("fail" if bad else "pass"), detail + (": failed " + ", ".join(bad) if bad else ""), {"sites": rows}


def check_tls_refuses_bad(run):
    rows, wrong = [], []
    for url in run.opts.bad_tls_sites:
        dt, st, err = load(run, url, timeout=30)
        refused = is_error_page(st.get("uri")) or (err is not None and "error page" in err.lower())
        rows.append({"url": url, "refused": refused, "page": st.get("uri"), "error": err})
        if not refused:
            wrong.append(url)
    return ("fail" if wrong else "pass"), ("accepted: " + ", ".join(wrong)) if wrong else \
        "%d broken-TLS sites refused" % len(rows), {"sites": rows}


def check_pages(run):
    rows, bad = [], []
    for url in run.opts.pages:
        dt, st, err = load(run, url, timeout=60)
        timing = None
        try:
            timing = run.m.execute("""
              const n = performance.getEntriesByType("navigation")[0];
              return n ? {domContentLoaded: Math.round(n.domContentLoadedEventEnd), load: Math.round(n.loadEventEnd),
                          transfer: n.transferSize} : null;""")
        except MarionetteError:
            pass
        ok = not is_error_page(st.get("uri")) and (err is None or "timeout" in err.lower())
        rows.append({"url": url, "seconds": dt, "ok": ok, "title": st.get("title"), "page": st.get("uri"),
                     "timing": timing, "error": err})
        if not ok:
            bad.append(url)
    slowest = max(rows, key=lambda r: r["seconds"]) if rows else None
    detail = "%d of %d loaded" % (len(rows) - len(bad), len(rows))
    if slowest:
        detail += "; slowest %s %.1f s" % (slowest["url"], slowest["seconds"])
    if bad:
        detail += "; failed: " + ", ".join(bad)
    # one failing site in a long list is the internet, not the build
    status = "fail" if len(bad) > max(1, len(rows) // 10) else "pass"
    return status, detail, {"pages": rows}


MEDIA_JS = r"""
const [b64, type, kind, sound, resolve] = arguments;
const bin = atob(b64); const u = new Uint8Array(bin.length);
for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
const el = document.createElement(kind);
// muted unless a sound check, whose files are digitally silent: the output stream opens, nothing is heard
el.muted = !sound; el.volume = 1; el.playsInline = true;
document.body.appendChild(el);
el.src = URL.createObjectURL(new Blob([u], {type}));
const types = {};
for (const t of ['video/mp4; codecs="avc1.42E01E"', 'video/mp4; codecs="avc1.64001F"', 'audio/mp4; codecs="mp4a.40.2"',
                 'video/webm; codecs="vp9"', 'video/mp4; codecs="av01.0.05M.08"', 'audio/webm; codecs="opus"']) {
  types[t] = {canPlayType: el.canPlayType(t), mse: window.MediaSource ? MediaSource.isTypeSupported(t) : null};
}
const start = performance.now();
let played = null;
el.play().then(() => played = "ok", e => played = String(e));
const timer = setInterval(() => {
  const done = el.currentTime > 1.0 || el.error || performance.now() - start > 12000;
  if (!done) return;
  clearInterval(timer);
  const q = el.getVideoPlaybackQuality ? el.getVideoPlaybackQuality() : null;
  resolve({currentTime: el.currentTime, played, readyState: el.readyState,
           error: el.error ? el.error.code + " " + el.error.message : null,
           videoWidth: el.videoWidth || null, videoHeight: el.videoHeight || null,
           frames: q ? {total: q.totalVideoFrames, dropped: q.droppedVideoFrames} : null,
           types, ms: Math.round(performance.now() - start)});
}, 100);
"""


def check_media(run, fixture, mime, kind, label, sound=False):
    run.m.navigate(BLANK)
    if sound:
        run.m.execute("""Services.prefs.setIntPref("media.autoplay.default", 0);""", context="chrome")
        run.m.navigate(BLANK)
        before = run.launcher.browser_log(tail=400000) or ""
    r = run.m.execute_async(MEDIA_JS, [b64file(fixture), mime, kind, sound], timeout=40)
    ok = r.get("currentTime", 0) > 1.0 and not r.get("error")
    if kind == "video":
        ok = ok and (r.get("videoWidth") or 0) > 0
    detail = "%s: currentTime %.2f s after %d ms%s" % (label, r.get("currentTime", 0), r.get("ms", 0),
                                                        ", error " + r["error"] if r.get("error") else "")
    if sound:
        # Proof that an output stream really ran, from Firefox's own audio log (needs MOZ_LOG with AudioStream:4)
        time.sleep(1)
        after = run.launcher.browser_log(tail=400000) or ""
        started = after.count("started, state STARTED") - before.count("started, state STARTED")
        failed = (after.count("failed to init cubeb") + after.count("cubeb error")) - \
            (before.count("failed to init cubeb") + before.count("cubeb error"))
        r["audio_stream_started"], r["audio_stream_errors"] = started, failed
        if "AudioStream" not in os.environ.get("OMB_SMOKE_MOZ_LOG", "") and "AudioStream" not in after:
            detail += "; no AudioStream log (start with --env MOZ_LOG=AudioStream:4,cubeb:4 to prove the output)"
        else:
            detail += "; output stream started %d time(s), %d audio error(s)" % (started, failed)
            ok = ok and started > 0 and failed == 0
    return ("pass" if ok else "fail"), detail, r


def check_h264(run):
    return check_media(run, "h264-aac.mp4", "video/mp4", "video", "H.264 + AAC video")


def check_aac(run):
    return check_media(run, "aac.m4a", "audio/mp4", "audio", "AAC audio")


def check_h264_sound(run):
    return check_media(run, "h264-silent.mp4", "video/mp4", "video", "H.264 + AAC video, sound on (silent track)",
                       sound=True)


def check_aac_sound(run):
    return check_media(run, "aac-silent.m4a", "audio/mp4", "audio", "AAC audio, sound on (silent)", sound=True)


AUDIO_OUT_JS = r"""
const resolve = arguments[arguments.length - 1];
const t0 = performance.now();
let ctx;
try { ctx = new AudioContext(); } catch (e) { resolve({error: String(e)}); return; }
ctx.resume().catch(() => {});
const step = () => {
  const ms = performance.now() - t0;
  if (ctx.currentTime > 0.5) {
    // never read ctx.outputLatency here: on Linux with PulseAudio that read can deadlock stock Firefox (153.9.0esr)
    const r = {state: ctx.state, currentTime: ctx.currentTime, sampleRate: ctx.sampleRate, baseLatency: ctx.baseLatency,
               ms: Math.round(ms)};
    ctx.close().catch(() => {});
    resolve(r);
  } else if (ms > 15000) {
    resolve({state: ctx.state, currentTime: ctx.currentTime, ms: Math.round(ms), stalled: true});
  } else {
    setTimeout(step, 100);
  }
};
step();
"""


def audio_hardware(run):
    """(the Mac's power capabilities or None, whether its audio hardware is off). It is off on a Mac asleep and woken in
    the dark ("CPU Network"): CoreAudio then keeps a caller waiting, 30 seconds a question or minutes, whatever the
    build. The checks that need it skip then; the sound check asks them again with the hardware on."""
    caps = run.launcher.system_caps() if hasattr(run.launcher, "system_caps") else None
    return caps, caps is not None and "Audio" not in caps


def check_audio_output(run):
    """A page's sound output opens: a Web Audio context with no sources (digital silence, nothing to hear) must run
    its clock past 0.5 s. That needs a real output stream from the page's content process, which the muted media
    checks may never open."""
    run.m.execute("""Services.prefs.setIntPref("media.autoplay.default", 0);
                     Services.prefs.setBoolPref("media.autoplay.block-webaudio", false);""", context="chrome")
    caps, off = audio_hardware(run)
    if off:
        return "skip", "no audio hardware while the Mac sleeps (%s)" % caps, {"system_caps": caps}
    run.m.navigate(BLANK)
    r = run.m.execute_async(AUDIO_OUT_JS, timeout=40)
    if r.get("error"):
        return "fail", "no audio context: %s" % r["error"], r
    if r.get("stalled"):
        try:
            r["browser_log_tail"] = run.launcher.browser_log(tail=6000)
        except Exception:
            pass
        r["system_caps"] = caps
        return "fail", "audio output did not start: clock at %.2f s after 15 s (state %s)" % (
            r.get("currentTime") or 0, r.get("state")), r
    return "pass", "audio output runs: clock %.2f s after %d ms at %d Hz (silence)" % (
        r["currentTime"], r["ms"], r.get("sampleRate") or 0), r


def check_audio_repeat(run, rounds=12):
    """Sound output opened in one new tab after another (each a page of its own, most in a content process of their own): a
    stream that starts once and hangs now and then would not show in a single try. The tabs are silent, as in
    check_audio_output, and stay open until the browser quits."""
    times = []
    for i in range(rounds):
        run.m.new_tab()
        status, detail, r = check_audio_output(run)
        if status != "pass":
            return status, "tab %d of %d: %s" % (i + 1, rounds, detail), {"tabs_ms": times, "last": r}
        times.append(r["ms"])
    return "pass", "%d tabs in a row opened sound output, slowest %d ms (silence)" % (rounds, max(times)), \
        {"tabs_ms": times}


NEWTAB_JS = """
const root = document.getElementById("root");
return {blocks: root ? root.childElementCount : -1,
        search: !!document.querySelector(".search-wrapper, content-search-handoff-ui"),
        sites: !!document.querySelector(".top-sites, .top-sites-list, .top-site-outer")};
"""


def check_new_tab(run):
    """The New Tab page and the home page (what a first window shows) draw their search box and shortcuts. Their content
    comes from services started with the browser: when one is missing the page opens, passes for loaded, and is blank."""
    out = {}
    for url in ("about:newtab", "about:home"):
        run.m.navigate(url)
        end, r = time.monotonic() + 45, {}
        while time.monotonic() < end:
            r = run.m.execute(NEWTAB_JS)
            if r.get("blocks", 0) > 0 and r.get("search") and r.get("sites"):
                break
            time.sleep(1)
        out[url] = r
    bad = [u for u, r in out.items() if not (r.get("blocks", 0) > 0 and r.get("search") and r.get("sites"))]
    if bad:
        return "fail", "blank or incomplete: %s" % ", ".join("%s %s" % (u, json.dumps(out[u])) for u in bad), out
    return "pass", "New Tab and home draw the search box and shortcuts", out


WEBGL_JS = r"""
const out = {};
for (const kind of ["webgl", "webgl2"]) {
  const c = document.createElement("canvas"); c.width = 64; c.height = 64;
  const gl = c.getContext(kind, {preserveDrawingBuffer: true});
  if (!gl) { out[kind] = {context: false}; continue; }
  const r = {context: true, renderer: gl.getParameter(gl.RENDERER), vendor: gl.getParameter(gl.VENDOR),
             version: gl.getParameter(gl.VERSION)};
  const ext = gl.getExtension("WEBGL_debug_renderer_info");
  if (ext) r.unmasked = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
  const vs = gl.createShader(gl.VERTEX_SHADER);
  gl.shaderSource(vs, "attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }"); gl.compileShader(vs);
  const fs = gl.createShader(gl.FRAGMENT_SHADER);
  gl.shaderSource(fs, "precision mediump float; void main(){ gl_FragColor = vec4(0.0, 1.0, 0.0, 1.0); }"); gl.compileShader(fs);
  const pr = gl.createProgram(); gl.attachShader(pr, vs); gl.attachShader(pr, fs); gl.linkProgram(pr);
  r.linked = !!gl.getProgramParameter(pr, gl.LINK_STATUS);
  gl.useProgram(pr);
  const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 3,-1, -1,3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(pr, "p"); gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  gl.clearColor(1, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  const px = new Uint8Array(4); gl.readPixels(32, 32, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
  r.pixel = Array.from(px); r.drew = px[0] < 10 && px[1] > 245 && px[2] < 10;
  r.error = gl.getError();
  out[kind] = r;
}
return out;
"""


WEBGL_WHY_JS = """
const doc = new DOMParser().parseFromString("<html/>", "text/html");
const out = {};
for (const [key, type] of [["webgl1Renderer", "webgl"], ["webgl2Renderer", "webgl2"]]) {
  const canvas = doc.createElement("canvas");
  canvas.width = canvas.height = 1;
  let msg = "";
  canvas.addEventListener("webglcontextcreationerror", e => { msg = e.statusMessage; });
  let gl = null;
  try { gl = canvas.getContext(type); } catch (e) { msg = String(e); }
  if (gl) {
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    out[key] = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) + " -- " +
      gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  } else {
    out[key] = msg.startsWith("WebGL creation failed") ? msg : "WebGL creation failed: " + msg;
  }
}
return out;
"""


def check_webgl(run, need_hardware=False):
    run.m.navigate(BLANK)
    r = run.m.execute(WEBGL_JS)
    ok1 = r.get("webgl", {}).get("drew")
    ok2 = r.get("webgl2", {}).get("drew")
    renderer = r.get("webgl", {}).get("unmasked") or r.get("webgl", {}).get("renderer")
    if not (ok1 and ok2):  # say why: the browser's own context-creation message, as about:support shows it
        g = run.m.execute(WEBGL_WHY_JS, context="chrome")
        r["why"] = g
        renderer = renderer or g.get("webgl1Renderer")
    detail = "WebGL 1 %s, WebGL 2 %s, renderer %r" % ("draws" if ok1 else "FAILS", "draws" if ok2 else "FAILS",
                                                     renderer)
    ok = bool(ok1 and ok2)
    why2 = str((r.get("why") or {}).get("webgl2Renderer") or "")
    if ok1 and not ok2 and ("requires support for the following features" in why2 or "WEBGL2_OCCL" in why2):
        ok = True  # the GPU lacks what WebGL 2 needs: a limit of the machine, not of the build
        detail = "WebGL 1 draws; WebGL 2 unavailable on this GPU (%s), renderer %r" % (
            why2.split("\n")[-1].strip(" *"), renderer)
    if need_hardware:
        soft = any(s in (renderer or "") for s in ("llvmpipe", "SwiftShader", "Software", "softpipe"))
        ok = ok and not soft
    return ("pass" if ok else "fail"), detail, r


FONTS_JS = r"""
const [staticB64, varB64, resolve] = arguments;
function buf(b64) { const s = atob(b64); const u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u.buffer; }
function ink(font) {
  const c = document.createElement("canvas"); c.width = 160; c.height = 140;
  const x = c.getContext("2d"); x.fillStyle = "#fff"; x.fillRect(0, 0, 160, 140);
  x.fillStyle = "#000"; x.font = font; x.textBaseline = "alphabetic"; x.fillText("A", 10, 110);
  const d = x.getImageData(0, 0, 160, 140).data; let n = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i] < 128) n++;
  return n;
}
(async () => {
  const out = {};
  try {
    const fs = new FontFace("OMBTest", buf(staticB64));
    const fv = new FontFace("OMBTestVar", buf(varB64), {weight: "100 900"});
    document.fonts.add(fs); document.fonts.add(fv);
    await fs.load(); await fv.load();
    out.loaded = [fs.status, fv.status];
    out.fallbackInk = ink("100px serif");
    out.staticInk = ink("100px OMBTest");
    out.var100Ink = ink("100 100px OMBTestVar");
    out.var900Ink = ink("900 100px OMBTestVar");
    // the same check through CSS on the page
    const span = document.createElement("span");
    span.style.cssText = "font: 100px OMBTestVar; font-variation-settings: 'wght' 900";
    span.textContent = "A"; document.body.appendChild(span);
    out.cssWidth = span.getBoundingClientRect().width;
  } catch (e) { out.error = String(e); }
  resolve(out);
})();
"""


def fonts(run):
    if run.fonts is None:
        run.m.navigate(BLANK)
        run.fonts = run.m.execute_async(FONTS_JS, [b64file("OMBTest.ttf"), b64file("OMBTestVar.ttf")], timeout=30)
    return run.fonts


def check_webfonts(run):
    r = fonts(run)
    # The static font's "A" is a 100 x 70 px box (7000 px of ink); a fallback "A" has far less.
    ok = not r.get("error") and r.get("staticInk", 0) > 5000 and r.get("staticInk", 0) > 2 * r.get("fallbackInk", 0)
    return ("pass" if ok else "fail"), "web font ink %s px (fallback font %s px)%s" % (
        r.get("staticInk"), r.get("fallbackInk"), ", error " + r["error"] if r.get("error") else ""), r


def check_variable_fonts(run):
    r = fonts(run)
    lo, hi = r.get("var100Ink", 0), r.get("var900Ink", 0)
    # wght 100 draws a 20 px wide box, wght 900 a 100 px wide one
    ok = not r.get("error") and lo > 500 and hi > 3 * lo
    return ("pass" if ok else "fail"), "variable font ink at weight 100: %s px, at 900: %s px" % (lo, hi), r


DOWNLOAD_JS = r"""
const a = document.createElement("a");
a.id = "omb-download"; a.textContent = "download"; a.style.cssText = "display:block;font-size:40px";
a.download = "omb-quarantine-test.txt";
a.href = URL.createObjectURL(new Blob(["omb download check\n"], {type: "text/plain"}));
document.body.appendChild(a);
return true;
"""


def check_download_quarantine(run):
    run.m.navigate(BLANK)
    run.m.execute(DOWNLOAD_JS)
    el = run.m.send("WebDriver:FindElement", {"using": "css selector", "value": "#omb-download"})
    ref = list(el.values())[0] if isinstance(el, dict) else el
    run.m.send("WebDriver:ElementClick", {"id": ref})
    path, seen = None, []
    for _ in range(40):
        seen = run.launcher.listdir(run.launcher.downloads)
        done = [f for f in seen if f.startswith("omb-quarantine-test") and not f.endswith(".part")]
        if done:
            path = run.launcher.downloads + "/" + done[0]
            break
        time.sleep(0.5)
    if not path:
        return "fail", "the download did not arrive in the download folder (saw %s)" % seen, {"seen": seen}
    if run.launcher.platform != "mac":
        return "skip", "downloaded; the quarantine attribute exists only on macOS", {"file": path}
    q = run.launcher.xattr(path, "com.apple.quarantine")
    data = {"file": path, "com.apple.quarantine": q}
    return ("pass" if q else "fail"), ("quarantine attribute %r" % q) if q else "no quarantine attribute", data


SB_STATE_JS = """
const out = {};
for (const p of ["browser.safebrowsing.malware.enabled", "browser.safebrowsing.phishing.enabled",
                 "browser.safebrowsing.downloads.enabled"]) out[p] = Services.prefs.getBoolPref(p, false);
// ESR 153 updates Google's lists through Safe Browsing v5 (google5); google4 stays as the fallback reading
for (const p of ["google5", "google4"]) {
  const b = "browser.safebrowsing.provider." + p + ".";
  out[p + "_last"] = Services.prefs.getCharPref(b + "lastupdatetime", "");
  let u = "";
  try { u = Services.urlFormatter.formatURLPref(b + "updateURL"); } catch (e) {}
  const m = /[?&]key=([^&]*)/.exec(u);
  out[p + "_key"] = m ? (m[1] && !m[1].includes("no-google") ? "present" : "empty") : "none";
}
out.google_last = out.google5_last || out.google4_last;
out.google_key = out.google5_key == "present" || out.google4_key == "present" ? "present"
               : (out.google5_key != "none" ? out.google5_key : out.google4_key);
return out;
"""


def blocked(run, url):
    dt, st, err = load(run, url, timeout=30)
    uri = st.get("uri") or ""
    return uri.startswith("about:blocked"), {"url": url, "page": uri, "error": err, "seconds": dt}


def check_safebrowsing_builtin(run):
    state = run.m.execute(SB_STATE_JS, context="chrome")
    rows = []
    for path in ("its-an-attack.html", "its-a-trap.html"):
        ok, row = blocked(run, "http://itisatrap.org/firefox/" + path)
        rows.append(row)
    ok = all(r["page"].startswith("about:blocked") for r in rows)
    return ("pass" if ok else "fail"), "built-in test pages %s" % ("blocked" if ok else "NOT blocked"), \
        {"state": state, "pages": rows}


def check_safebrowsing_google(run):
    state = run.m.execute(SB_STATE_JS, context="chrome")
    if state["google_key"] != "present":
        return "fail", "no Google Safe Browsing key in this build (update URL key %s)" % state["google_key"], \
            {"state": state}
    # ask for an update now, then wait for it to land
    run.m.execute("""
      try {
        const lm = Cc["@mozilla.org/url-classifier/listmanager;1"].getService(Ci.nsIUrlListManager);
        return lm.forceUpdates("goog-phish-proto,goog-malware-proto,goog-unwanted-proto,goog-badbinurl-proto,googpub-phish-proto");
      } catch (e) { return String(e); }""", context="chrome")
    deadline = time.monotonic() + run.opts.safebrowsing_wait
    while time.monotonic() < deadline:
        state = run.m.execute(SB_STATE_JS, context="chrome")
        if state["google_last"]:
            break
        time.sleep(3)
    rows = []
    # each page must be blocked for its own reason (that also proves the full-hash lookup works)
    for path, reason in (("phishing.html", "deceptiveBlocked"), ("malware.html", "malwareBlocked"),
                         ("unwanted.html", "unwantedBlocked")):
        ok, row = blocked(run, "https://testsafebrowsing.appspot.com/s/" + path)
        row["expected_reason"] = reason
        row["ok"] = row["page"].startswith("about:blocked") and ("e=" + reason) in row["page"]
        rows.append(row)
    ok = all(r["ok"] for r in rows)
    return ("pass" if ok else "fail"), "Google test pages %s (lists updated: %s)" % (
        "blocked" if ok else "NOT blocked", "yes" if state["google_last"] else "no"), {"state": state, "pages": rows}


INSTALL_JS = r"""
const [path, b64, resolve] = arguments;
(async () => {
  const {AddonManager} = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
  const names = {};
  for (const k of Object.keys(AddonManager)) if (k.startsWith("ERROR_")) names[AddonManager[k]] = k;
  const s = atob(b64); const u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  await IOUtils.write(path, u);
  const f = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile); f.initWithPath(path);
  const out = {signaturesRequired: Services.prefs.getBoolPref("xpinstall.signatures.required", true)};
  try {
    const install = await AddonManager.getInstallForFile(f);
    out.state = install.state; out.error = install.error ? (names[install.error] || install.error) : null;
    if (!install.error) {
      try {
        const addon = await install.install();
        out.installed = !!addon; out.id = addon && addon.id;
        out.signedState = addon && addon.signedState;
        if (addon) await addon.uninstall();
      } catch (e) {
        out.installed = false; out.error = install.error ? (names[install.error] || install.error) : String(e);
      }
    } else { out.installed = false; }
  } catch (e) { out.exception = String(e); out.installed = false; }
  resolve(out);
})();
"""


def unsigned_xpi():
    buf = io.BytesIO()
    manifest = {"manifest_version": 2, "name": "omb unsigned test", "version": "1.0",
                "browser_specific_settings": {"gecko": {"id": "omb-unsigned-test@example.invalid"}}}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def check_extension_unsigned(run):
    r = run.m.execute_async(INSTALL_JS, [run.launcher.workdir + "/unsigned.xpi", unsigned_xpi()],
                            context="chrome", timeout=60)
    refused = not r.get("installed")
    return ("pass" if refused else "fail"), ("unsigned extension refused (%s)" % r.get("error")) if refused \
        else "unsigned extension INSTALLED (signatures required: %s)" % r.get("signaturesRequired"), r


def check_extension_signed(run):
    xpi = run.signed_xpi()
    if xpi is None:
        return "skip", "signed test extension not available (no network to addons.mozilla.org?)", {}
    r = run.m.execute_async(INSTALL_JS, [run.launcher.workdir + "/signed.xpi", xpi], context="chrome", timeout=90)
    ok = r.get("installed") and (r.get("signedState") or 0) >= 2
    return ("pass" if ok else "fail"), ("signed extension installed (signedState %s) and removed" %
                                        r.get("signedState")) if ok else "signed extension not installed (%s)" % (
        r.get("error") or r.get("exception")), r


def check_memory(run):
    pages = run.opts.memory_pages
    opened = []
    for url in pages:
        h = run.m.new_tab()
        opened.append(h)
        load(run, url, timeout=60)
    time.sleep(run.opts.memory_settle)
    info = run.m.execute_async("""
      const resolve = arguments[arguments.length - 1];
      ChromeUtils.requestProcInfo().then(i => resolve({parent: i.memory,
        children: i.children.map(c => ({type: c.type, memory: c.memory}))}), e => resolve({error: String(e)}));""",
                               context="chrome")
    total = (info.get("parent") or 0) + sum(c.get("memory") or 0 for c in info.get("children", []))
    total_mb = round(total / 1048576.0, 1)
    rss_mb, nproc = run.launcher.tree_rss_mb()
    private_mb = run.launcher.tree_private_mb()
    sys_free_mb = run.launcher.system_free_mb()
    kids = [c.get("memory") for c in info.get("children", [])]
    memsize = run.facts.get("sys", {}).get("memsize") or 0
    # On OS X 10.10 the browser's per-process figure is not a memory size (every process reports the same value).
    plausible = total > 0 and (not memsize or total < memsize) and not (len(kids) > 3 and len(set(kids)) == 1)
    # close every tab but the first (tab handles can change when a site switches processes)
    run.m.execute("""
      const keep = gBrowser.tabs[0];
      for (const t of [...gBrowser.tabs]) if (t !== keep) gBrowser.removeTab(t, {skipPermitUnload: true});
      gBrowser.selectedTab = keep;""", context="chrome")
    run.m.switch_to(run.m.handles()[0])
    if plausible:
        judged, how = total_mb, "by the browser's count"
    elif private_mb:
        judged, how = private_mb, "own memory per process (top's MEM, as Activity Monitor shows it)"
    else:
        judged, how = rss_mb, "resident, shared pages counted in every process (an overcount)"
    data = {"tabs": len(pages), "processes": nproc, "browser_reported_mb": total_mb if plausible else None,
            "browser_count_plausible": plausible, "private_sum_mb": private_mb, "rss_sum_mb": rss_mb,
            "system_free_mb_with_tabs": sys_free_mb, "judged_mb": judged, "judged_as": how,
            "by_process": info.get("children"), "budget_mb": run.opts.memory_budget}
    ok = judged <= run.opts.memory_budget
    return ("pass" if ok else "fail"), "%d tabs: %.0f MB %s; %.0f MB resident across %d processes; %s MB of the " \
        "machine left free (budget %d MB)" % (len(pages), judged, how, rss_mb, nproc,
                                              "?" if sys_free_mb is None else "%.0f" % sys_free_mb,
                                              run.opts.memory_budget), data


# ---- windowed-only ----------------------------------------------------------
def check_window_shown(run):
    w = run.m.execute("""return {state: window.windowState, w: window.outerWidth, h: window.outerHeight,
                                 x: window.screenX, y: window.screenY, active: document.hasFocus()};""",
                      context="chrome")
    shot = run.m.screenshot()
    data = dict(w, screenshot_bytes=len(shot or ""))
    ok = w["w"] > 200 and w["h"] > 200 and len(shot or "") > 2000
    return ("pass" if ok else "fail"), "window %dx%d at %d,%d, state %s" % (w["w"], w["h"], w["x"], w["y"],
                                                                          w["state"]), data


VIDEO_FRAMES_JS = r"""
const [b64, resolve] = arguments;
const s = atob(b64); const u = new Uint8Array(s.length);
for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
const v = document.createElement("video"); v.muted = true; v.loop = true; v.width = 320; v.height = 180;
document.body.style.margin = "0"; document.body.appendChild(v);
v.src = URL.createObjectURL(new Blob([u], {type: "video/mp4"}));
v.play().then(() => setTimeout(() => resolve({ok: true, t: v.currentTime}), 1000), e => resolve({ok: false, e: String(e)}));
"""


def check_video_on_screen(run):
    run.m.navigate(BLANK)
    r = run.m.execute_async(VIDEO_FRAMES_JS, [b64file("h264-aac.mp4")], timeout=30)
    if not r.get("ok"):
        return "fail", "video did not start: %s" % r.get("e"), r
    a = run.m.screenshot()
    time.sleep(0.7)
    b = run.m.screenshot()
    differ = a != b
    return ("pass" if differ else "fail"), "screen pixels %s between two captures 0.7 s apart" % (
        "change" if differ else "DO NOT change"), {"bytes": [len(a or ""), len(b or "")]}


# about:support's data, one call at a time, so a hang names its cause. Each step is its own driver call with
# its own time limit; the first one that does not answer is the finding. All but the first ask CoreAudio something.
ABOUT_SUPPORT_STEPS = [
    ("graphics info", 60, """
const g = Cc["@mozilla.org/gfx/info;1"].getService(Ci.nsIGfxInfo);
const i = g.getInfo(); g.getFeatureLog(); g.getActiveCrashGuards();
resolve({adapter: g.adapterDescription, info: Object.keys(i).length});"""),
    ("audio backend", 60, """
const u = Services.wm.getMostRecentWindow("navigator:browser").windowUtils;
resolve({backend: u.currentAudioBackend, channels: u.currentMaxAudioChannels,
         rate: u.currentPreferredSampleRate});"""),
    ("audio output devices", 60, """
const u = Services.wm.getMostRecentWindow("navigator:browser").windowUtils;
const d = u.audioDevices(Ci.nsIDOMWindowUtils.AUDIO_OUTPUT).QueryInterface(Ci.nsIArray);
resolve({count: d.length});"""),
    ("audio input devices", 60, """
const u = Services.wm.getMostRecentWindow("navigator:browser").windowUtils;
const d = u.audioDevices(Ci.nsIDOMWindowUtils.AUDIO_INPUT).QueryInterface(Ci.nsIArray);
resolve({count: d.length});"""),
    ("full snapshot (about:support)", 120, """
const {Troubleshoot} = ChromeUtils.importESModule("resource://gre/modules/Troubleshoot.sys.mjs");
Promise.resolve(Troubleshoot.snapshot()).then(s => resolve({
  sections: Object.keys(s).length, sandbox: s.sandbox || null,
  graphics: s.graphics ? {windowLayerManagerType: s.graphics.windowLayerManagerType,
                          webgl1Renderer: s.graphics.webgl1Renderer, webgl2Renderer: s.graphics.webgl2Renderer}
                        : null,
  media: s.media ? {currentAudioBackend: s.media.currentAudioBackend,
                    outputs: (s.media.audioOutputDevices || []).length} : null}),
  e => resolve({error: String(e)}));"""),
]


def check_about_support(run):
    steps = []
    caps, off = audio_hardware(run)
    for name, limit, body in ABOUT_SUPPORT_STEPS[:1] if off else ABOUT_SUPPORT_STEPS:
        t = time.monotonic()
        try:
            r = run.m.execute_async("const resolve = arguments[arguments.length - 1];\n" + body,
                                    context="chrome", timeout=limit)
        except Exception as e:
            steps.append({"step": name, "seconds": round(time.monotonic() - t, 1),
                          "error": "%s: %s" % (type(e).__name__, str(e)[:200])})
            try:
                tail = run.launcher.browser_log(tail=8000)
            except Exception:
                tail = None
            return "fail", "about:support data does not come back: stuck at %s (no answer in %d s)" % (
                name, limit), {"steps": steps, "hung_at": name, "browser_log_tail": tail}
        steps.append({"step": name, "seconds": round(time.monotonic() - t, 1), "result": r})
    if off:
        return "skip", "graphics info answers; the rest asks for audio devices, and there is no audio hardware while " \
            "the Mac sleeps (%s)" % caps, {"steps": steps, "system_caps": caps}
    snap = steps[-1]["result"] or {}
    if snap.get("error"):
        return "fail", "about:support data failed: %s" % snap["error"], {"steps": steps}
    run.facts["about_support_sandbox"] = snap.get("sandbox")
    sb = snap.get("sandbox") or {}
    return "pass", "about:support data in %.1f s; sandbox section %s" % (
        steps[-1]["seconds"], json.dumps(sb, sort_keys=True)[:200]), {"steps": steps}


HEADLESS = [
    ("startup", check_startup),
    ("version", check_version),
    ("sandbox", check_sandbox),
    ("sandbox-per-process", check_sandbox_per_process),
    ("sandbox-inprocess", check_sandbox_inprocess),
    ("multiprocess", check_multiprocess),
    ("compositor", check_compositor),
    ("tls", check_tls),
    ("tls-bad-refused", check_tls_refuses_bad),
    ("pages", check_pages),
    ("media-h264", check_h264),
    ("media-aac", check_aac),
    ("audio-output", check_audio_output),
    ("webgl", check_webgl),
    ("webfonts", check_webfonts),
    ("variable-fonts", check_variable_fonts),
    ("download-quarantine", check_download_quarantine),
    ("safebrowsing-builtin", check_safebrowsing_builtin),
    ("safebrowsing-google", check_safebrowsing_google),
    ("services-defaults", check_services_defaults),
    ("new-tab", check_new_tab),
    ("extension-unsigned-refused", check_extension_unsigned),
    ("extension-signed-installs", check_extension_signed),
    ("memory", check_memory),
    ("about-support", check_about_support),  # last: a hang here costs no other check
]
WINDOWED = [
    ("window-shown", check_window_shown),
    ("compositor-hardware", lambda run: check_compositor(run, need_hardware=True)),
    ("webgl-hardware", lambda run: check_webgl(run, need_hardware=True)),
    ("video-on-screen", check_video_on_screen),
]
# Sound on, digitally silent files (--sound): the media checks again with an audio output stream open. For a
# Mac fully awake (a sleeping one has no audio hardware); on linux any time.
SOUND = [
    ("media-h264-sound", check_h264_sound),
    ("media-aac-sound", check_aac_sound),
    ("audio-output-repeat", check_audio_repeat),
]
# clean-quit and no-crashes are run by the runner after everything else
