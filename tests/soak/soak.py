#!/usr/bin/env python3
"""Soak: hours of ordinary browsing, watching memory, hangs and crashes.

  soak.py --binary /path/to/browser --hours 4
  soak.py --ssh HOST --app /tmp/run/App.app --hours 8 --log soak.jsonl

Keeps --tabs tabs open and, every --interval seconds, loads the next page from the list in
the next tab and scrolls it; every few rounds it plays a short video and opens and closes a
tab. Every --sample seconds it records the browser's own memory count, resident memory of
all its processes, process count, crashed tabs and crash files, and how long the browser
takes to answer a trivial request. Samples are appended to --log as they are taken, so a
cut-off run keeps what it saw.

Passes when, over the whole run: the browser never exits on its own, no crash files appear,
no tab crashes, no request takes longer than --hang seconds, peak memory stays under
--memory-budget MB, and settled memory grows less than --growth-budget MB per hour after the first
--warmup minutes (least-squares slope). Settled memory is read at each sample with every tab but one
closed, that one blank with its history purged, garbage collected and memory minimized ("tabs closed"), so it
measures what stays behind (leaks), not the page mix or the tabs' history.
Exit 0 on pass, 1 on fail.
"""
import argparse
import json
import signal
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "smoke"))
import checks  # noqa: E402
from launch import LocalLauncher, SshLauncher  # noqa: E402
from marionette import Marionette, MarionetteError  # noqa: E402

SAMPLE_JS = """
const resolve = arguments[arguments.length - 1];
const crashed = gBrowser.tabs.filter(t => {
  const u = t.linkedBrowser.documentURI; return u && u.spec.startsWith("about:tabcrashed"); }).length;
ChromeUtils.requestProcInfo().then(i => resolve({
  memory: i.memory + i.children.reduce((n, c) => n + (c.memory || 0), 0),
  children_memory: i.children.map(c => c.memory), memsize: Services.sysinfo.getProperty("memsize"),
  children: i.children.length, tabs: gBrowser.tabs.length, crashedTabs: crashed}),
  e => resolve({error: String(e)}));
"""


SETTLE_JS = """
const [ntabs, resolve] = arguments;
// "tabs closed": every tab but the first closed, the first made blank with its history purged
const keep = gBrowser.tabs[0];
gBrowser.selectedTab = keep;
for (const t of [...gBrowser.tabs]) if (t !== keep) gBrowser.removeTab(t, {skipPermitUnload: true});
keep.linkedBrowser.loadURI(Services.io.newURI("about:blank"),
    {triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()});
setTimeout(() => {
  try { const sh = keep.linkedBrowser.browsingContext.sessionHistory;
        if (sh && sh.count > 1) sh.purgeHistory(sh.count - 1); } catch (e) {}
  for (let k = 0; k < 3; k++) { Cu.forceGC(); Cu.forceCC(); }
  Services.obs.notifyObservers(null, "memory-pressure", "heap-minimize");
  setTimeout(() => ChromeUtils.requestProcInfo().then(i => {
    const total = i.memory + i.children.reduce((n, c) => n + (c.memory || 0), 0);
    for (let k = 1; k < ntabs; k++) gBrowser.addTrustedTab("about:blank");
    resolve(total);
  }, e => resolve(null)), 8000);
}, 3000);
"""


def plausible(total, kids, memsize=4 << 30):
    """On OS X 10.10 the browser's per-process memory figure is not a memory size (every process reports the same)."""
    kids = kids or []
    return bool(total) and not (len(kids) > 3 and len(set(kids)) == 1)


def slope_mb_per_hour(samples, warmup_s, key="settled_mb"):
    pts = [(s["t"], s[key]) for s in samples if s["t"] >= warmup_s and s.get(key) is not None]
    if len(pts) < 3:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    den = sum((p[0] - mx) ** 2 for p in pts)
    if not den:
        return None
    return round(sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 3600, 1)


def main():
    # a stop request runs the clean-up below (no browser or temp folder left behind)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--binary")
    where.add_argument("--ssh", metavar="HOST")
    ap.add_argument("--app")
    ap.add_argument("--ssh-config", help="with --ssh: an ssh config file (ssh -F)")
    ap.add_argument("--local-port", type=int, help="with --ssh: local tunnel port (default: same as on the Mac)")
    ap.add_argument("--nice", type=int, default=0, help="with --ssh: browser priority on the Mac (0 to 20)")
    ap.add_argument("--hours", type=float, default=4)
    ap.add_argument("--tabs", type=int, default=4)
    ap.add_argument("--interval", type=int, default=45, help="seconds between page loads")
    ap.add_argument("--sample", type=int, default=300, help="seconds between memory samples")
    ap.add_argument("--warmup", type=int, default=30, help="minutes before memory growth is measured")
    ap.add_argument("--hang", type=int, default=120, help="seconds a request may take before it counts as a hang")
    ap.add_argument("--memory-budget", type=int, default=2000)
    ap.add_argument("--growth-budget", type=int, default=150, help="MB per hour")
    ap.add_argument("--pages", default=os.path.join(os.path.dirname(HERE), "smoke", "pages.txt"))
    ap.add_argument("--windowed", action="store_true")
    ap.add_argument("--log", help="append samples here as JSON lines")
    ap.add_argument("--json", help="write the summary record here")
    args = ap.parse_args()
    with open(args.pages) as f:
        pages = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    launcher = SshLauncher(args.ssh, args.app, nice=args.nice, local_port=args.local_port,
                                                     ssh_opts=["-F", args.ssh_config] if args.ssh_config else ()) if args.ssh else LocalLauncher(args.binary)
    run = argparse.Namespace(launcher=launcher, m=None)
    log = open(args.log, "a") if args.log else None
    samples, events = [], []
    summary = {"tool": "soak", "hours_planned": args.hours, "tabs": args.tabs}
    t0 = time.monotonic()

    def event(kind, **kw):
        e = dict(kind=kind, t=round(time.monotonic() - t0, 1), **kw)
        events.append(e)
        if log:
            log.write(json.dumps(e) + "\n")
            log.flush()
        print("[%6.0fs] %s %s" % (e["t"], kind, json.dumps(kw)[:200]), flush=True)

    failed = None
    try:
        launcher.prepare()
        launcher.start(headless=not args.windowed)
        m = Marionette(*launcher.connect_host())
        m.connect(timeout=180, proc_alive=launcher.alive)
        m.new_session()
        m.default_timeout = args.hang
        m.sock.settimeout(args.hang)
        run.m = m
        for _ in range(args.tabs - 1):
            m.new_tab()
        handles = m.handles()
        event("started", tabs=len(handles))
        end = t0 + args.hours * 3600
        next_sample = time.monotonic()
        i = 0
        while time.monotonic() < end:
            if not launcher.alive():
                failed = "the browser exited"
                event("browser-exited")
                break
            try:
                if time.monotonic() >= next_sample:
                    a = time.monotonic()
                    s = m.execute_async(SAMPLE_JS, context="chrome")
                    rtt = round(time.monotonic() - a, 2)
                    rss, nproc = launcher.tree_rss_mb()
                    private = launcher.tree_private_mb()
                    crashes = launcher.crash_files()
                    # the leak measure: every tab blank, garbage collected, memory minimized
                    m.switch_to(m.handles()[0])  # the driver stays on the tab that is kept
                    settled = m.execute_async(SETTLE_JS, [args.tabs], context="chrome", timeout=60)
                    if not plausible(s.get("memory"), s.get("children_memory")):
                        # OS X 10.10: the browser's per-process figure is not a memory size; use the OS's own
                        settled = (launcher.tree_private_mb() or 0) * 1048576.0 or None
                    sample = {"kind": "sample", "t": round(time.monotonic() - t0, 1),
                              "memory_mb": round(s.get("memory", 0) / 1048576.0, 1)
                              if plausible(s.get("memory"), s.get("children_memory")) else private,
                              "rss_mb": rss, "private_mb": private,
                              "settled_mb": round(settled / 1048576.0, 1) if settled else None,
                              "processes": nproc, "tabs": s.get("tabs"), "crashed_tabs": s.get("crashedTabs"),
                              "crash_files": len(crashes), "answer_s": rtt, "pages_loaded": i}
                    samples.append(sample)
                    if log:
                        log.write(json.dumps(sample) + "\n")
                        log.flush()
                    print("[%6.0fs] memory %.0f MB busy, %s MB settled (resident %.0f MB, %d processes), crashed tabs "
                          "%s, crash files %d" % (sample["t"], sample["memory_mb"], sample["settled_mb"], rss, nproc,
                                                  sample["crashed_tabs"], len(crashes)), flush=True)
                    if crashes or s.get("crashedTabs"):
                        failed = "crash: %s" % (crashes or "%s tabs" % s.get("crashedTabs"))
                        break
                    next_sample += args.sample
                k = i % args.tabs
                m.execute("gBrowser.selectedTab = gBrowser.tabs[Math.min(arguments[0], gBrowser.tabs.length - 1)];",
                          [k], context="chrome")
                handles = m.handles()
                m.switch_to(handles[min(k, len(handles) - 1)])
                url = pages[i % len(pages)]
                dt, st, err = checks.load(run, url, timeout=90)
                if checks.is_error_page(st.get("uri")):
                    event("error-page", url=url, page=st.get("uri"))
                for _ in range(3):
                    m.execute("window.scrollBy(0, 700);")
                    time.sleep(1)
                if i % 7 == 6:
                    m.navigate(checks.BLANK)
                    m.execute_async(checks.MEDIA_JS, [checks.b64file("h264-aac.mp4"), "video/mp4", "video"], timeout=60)
                if i % 11 == 10:
                    m.new_tab()
                    checks.load(run, pages[(i * 3) % len(pages)], timeout=90)
                    m.switch_to(m.handles()[0])  # leave the extra tab before it goes
                    m.execute("gBrowser.removeTab(gBrowser.tabs[gBrowser.tabs.length - 1], {skipPermitUnload: true});",
                              context="chrome")
                i += 1
            except socket.timeout:
                failed = "the browser did not answer within %d s" % args.hang
                event("hang")
                break
            except (MarionetteError, OSError) as e:
                event("driver-error", error=str(e)[:300])
                if not launcher.alive():
                    failed = "the browser exited"
                    break
                try:  # back onto a live tab, and the planned number of tabs
                    hs = m.handles()
                    m.switch_to(hs[0])
                    for _ in range(args.tabs - len(hs)):
                        m.new_tab()
                    i += 1
                except (MarionetteError, OSError) as e2:
                    event("driver-error", error="recovery: " + str(e2)[:300])
                    errors_in_a_row = getattr(run, "errors", 0) + 1
                    run.errors = errors_in_a_row
                    if errors_in_a_row > 5:
                        failed = "the driver lost the browser: %s" % e2
                        break
            time.sleep(max(0, args.interval - 4))
        summary["pages_loaded"] = i
        if run.m and launcher.alive():
            run.m.default_timeout = 120
            run.m.sock.settimeout(120)
            run.m.quit()
            rc = launcher.wait_exit(60)
            summary["quit_exit_code"] = rc
            if rc is None:
                failed = failed or "did not quit within 60 s"
        crashes = launcher.crash_files()
        if crashes:
            failed = failed or "crash files: %s" % crashes
        summary["crash_files"] = crashes
    except Exception as e:
        failed = "could not run: %s" % e
        summary["log"] = launcher.browser_log()
    finally:
        launcher.cleanup()
    mem = [s["memory_mb"] for s in samples]
    summary.update({
        "hours_run": round((time.monotonic() - t0) / 3600, 2), "samples": len(samples),
        "memory_first_mb": mem[0] if mem else None, "memory_peak_mb": max(mem) if mem else None,
        "memory_last_mb": mem[-1] if mem else None,
        "growth_mb_per_hour": slope_mb_per_hour(samples, args.warmup * 60),
        "busy_trend_mb_per_hour": slope_mb_per_hour(samples, args.warmup * 60, "memory_mb"),
        "settled_first_mb": next((s["settled_mb"] for s in samples if s.get("settled_mb")), None),
        "settled_last_mb": next((s["settled_mb"] for s in reversed(samples) if s.get("settled_mb")), None),
        "slowest_answer_s": max((s["answer_s"] for s in samples), default=None),
        "events": events})
    if not failed and summary["memory_peak_mb"] and summary["memory_peak_mb"] > args.memory_budget:
        failed = "peak memory %.0f MB over the %d MB budget" % (summary["memory_peak_mb"], args.memory_budget)
    g = summary["growth_mb_per_hour"]
    if not failed and g is not None and g > args.growth_budget:
        failed = "memory grew %.0f MB per hour (budget %d)" % (g, args.growth_budget)
    summary["verdict"] = "fail" if failed else "pass"
    summary["why"] = failed
    if args.json:
        with open(args.json, "w") as f:
            json.dump(summary, f, indent=1)
    print("soak %s: %.2f h, %d pages, memory %s to %s MB (peak %s), growth %s MB/h%s" % (
        summary["verdict"].upper(), summary["hours_run"], summary.get("pages_loaded", 0), summary["memory_first_mb"],
        summary["memory_last_mb"], summary["memory_peak_mb"], g, "; " + failed if failed else ""))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()
