#!/usr/bin/env python3
"""Open a Firefox 78.15 ESR profile in the build under test and check its data came along.

  check_migration.py --binary /path/to/browser --profile-zip profile78.zip
  check_migration.py --ssh HOST --app /tmp/run/App.app --profile-zip profile78.zip

The profile is a synthetic one from make_profile_78.py (made-up data only); its
<zip>.expected.json says what must be there. The build upgrades the copy one way, as it
would a person's profile. Checked: every bookmark with its folder, every saved login with
its password, cookies, history titles and visit counts, the site zoom level, the default
search engine, the toolbar layout and the bookmarks toolbar staying visible.

Exit code 0 when every item is found, 1 otherwise; --json writes the record.
"""
import argparse
import json
import signal
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "smoke"))
from launch import LocalLauncher, SshLauncher  # noqa: E402
from marionette import Marionette  # noqa: E402

READ_JS = r"""
const [data, resolve] = arguments;
(async () => {
  const out = {items: [], errors: []};
  const ok = (what, pass, detail) => out.items.push({what, pass: !!pass, detail});
  const {PlacesUtils} = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  let CustomizableUI = null;
  for (const u of ["moz-src:///browser/components/customizableui/CustomizableUI.sys.mjs",
                   "resource:///modules/CustomizableUI.sys.mjs"]) {
    try { CustomizableUI = ChromeUtils.importESModule(u).CustomizableUI; break; } catch (e) {}
  }
  const roots = {toolbar: PlacesUtils.bookmarks.toolbarGuid, menu: PlacesUtils.bookmarks.menuGuid,
                 unfiled: PlacesUtils.bookmarks.unfiledGuid};
  async function findIn(parentGuid, pred) {
    const kids = [];
    await PlacesUtils.bookmarks.fetch({parentGuid}, b => kids.push(b), {concurrent: true}).catch(() => {});
    if (!kids.length) {
      const tree = await PlacesUtils.promiseBookmarksTree(parentGuid);
      return (tree.children || []).find(pred);
    }
    return kids.find(pred);
  }
  for (const b of data.bookmarks) {
    try {
      if (b.folder) {
        const tree = await PlacesUtils.promiseBookmarksTree(roots[b.parent]);
        const f = (tree.children || []).find(c => c.title == b.folder && c.children);
        ok("bookmark folder " + b.folder, f, f ? f.children.length + " children" : "missing");
        for (const c of b.children) {
          const hit = f && f.children.find(x => x.uri == c.url && x.title == c.title);
          ok("bookmark " + c.title + " in " + b.folder, hit, hit ? "found" : "missing");
        }
      } else {
        const tree = await PlacesUtils.promiseBookmarksTree(roots[b.parent]);
        const hit = (tree.children || []).find(x => x.uri == b.url && x.title == b.title);
        ok("bookmark " + b.title + " (" + b.parent + ")", hit, hit ? "found" : "missing");
      }
    } catch (e) { ok("bookmark " + (b.title || b.folder), false, String(e)); }
  }
  try {
    const all = await Services.logins.getAllLogins();
    for (const l of data.logins) {
      const hit = all.find(x => x.origin == l.origin && x.username == l.user);
      ok("login " + l.origin, hit && hit.password == l.password,
         hit ? (hit.password == l.password ? "password intact" : "password differs") : "missing");
    }
  } catch (e) { ok("logins", false, String(e)); }
  for (const c of data.cookies) {
    try {
      const host = c.host.replace(/^\./, "");
      const list = Services.cookies.getCookiesFromHost(host, {});
      const hit = list.find(x => x.name == c.name && x.value == c.value);
      ok("cookie " + c.name + "@" + c.host, hit, hit ? "found" : "missing");
    } catch (e) { ok("cookie " + c.name, false, String(e)); }
  }
  for (const h of data.history) {
    try {
      const r = await PlacesUtils.history.fetch(h.url, {includeVisits: true});
      ok("history " + h.url, r && r.title == h.title && r.visits.length == h.visits,
         r ? ("title " + JSON.stringify(r.title) + ", " + r.visits.length + " visits") : "missing");
    } catch (e) { ok("history " + h.url, false, String(e)); }
  }
  try {
    const cps = Cc["@mozilla.org/content-pref/service;1"].getService(Ci.nsIContentPrefService2);
    const v = await new Promise(res => { let got = null;
      cps.getByDomainAndName(data.zoom.site, "browser.content.full-zoom", null,
        {handleResult: p => got = p.value, handleCompletion: () => res(got), handleError: () => res(null)}); });
    ok("zoom " + data.zoom.site, Math.abs((v || 0) - data.zoom.value) < 0.001, "zoom " + v);
  } catch (e) { ok("zoom", false, String(e)); }
  try {
    let search = Services.search;
    if (!search) search = ChromeUtils.importESModule("moz-src:///toolkit/components/search/SearchService.sys.mjs").SearchService;
    await search.init();
    const e = await search.getDefault();
    ok("default search engine", e && e.name == data.search_default, e ? e.name : "none");
  } catch (e) { ok("default search engine", false, String(e)); }
  if (CustomizableUI) {
    for (const [w, area] of Object.entries(data.toolbar)) {
      const p = CustomizableUI.getPlacementOfWidget(w);
      ok("toolbar " + w, p && p.area == area, p ? p.area + " #" + p.position : "not placed");
    }
    out.navbar = CustomizableUI.getWidgetIdsInArea("nav-bar");
    out.areas = {};
    for (const a of CustomizableUI.areas) { try { out.areas[a] = CustomizableUI.getWidgetIdsInArea(a); } catch (e) {} }
    out.sidebarRevamp = Services.prefs.getBoolPref("sidebar.revamp", false);
  } else { ok("toolbar layout", false, "CustomizableUI module not found"); }
  const vis = Services.prefs.getCharPref("browser.toolbars.bookmarks.visibility", "");
  ok("bookmarks toolbar shown", vis == "always", "browser.toolbars.bookmarks.visibility=" + vis);
  out.version = Services.appinfo.version;
  out.profileVersion = Services.prefs.getIntPref("browser.migration.version", -1);
  resolve(out);
})();
"""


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
    ap.add_argument("--profile-zip", required=True)
    ap.add_argument("--expected", help="default: <profile-zip>.expected.json")
    ap.add_argument("--json")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    with open(args.expected or args.profile_zip + ".expected.json") as f:
        expected = json.load(f)
    launcher = SshLauncher(args.ssh, args.app, nice=args.nice, local_port=args.local_port,
                                                     ssh_opts=["-F", args.ssh_config] if args.ssh_config else ()) if args.ssh else LocalLauncher(args.binary)
    record = {"tool": "migration", "made_with": expected.get("made_with"), "items": []}
    rc = 1
    try:
        launcher.prepare()
        launcher.seed_profile(args.profile_zip)
        t0 = time.monotonic()
        launcher.start(headless=True)
        m = Marionette(*launcher.connect_host())
        m.connect(timeout=180, proc_alive=launcher.alive)
        m.new_session()
        record["first_start_s"] = round(time.monotonic() - t0, 1)
        time.sleep(3)  # let the one-time profile upgrade finish
        m.set_timeouts(script=120)
        res = m.execute_async(READ_JS, [expected], context="chrome", timeout=180)
        record.update(res)
        m.quit()
        launcher.wait_exit(60)
        record["crash_files"] = launcher.crash_files()
        known = expected.get("known_upstream", {})
        for i in res["items"]:
            if not i["pass"] and i["what"] in known:
                i["known_upstream"] = known[i["what"]]
        bad = [i for i in res["items"] if not i["pass"] and "known_upstream" not in i]
        record["verdict"] = "fail" if bad or record["crash_files"] else "pass"
        print("Profile from Firefox %s opened in %s (first start %.1f s): %s, %d of %d items intact"
              % (expected.get("made_with"), res.get("version"), record["first_start_s"],
                 record["verdict"].upper(), len(res["items"]) - len(bad), len(res["items"])))
        for i in bad:
            print("  MISSING %s: %s" % (i["what"], i["detail"]))
        for i in res["items"]:
            if i.get("known_upstream"):
                print("  CHANGED %s: %s (%s)" % (i["what"], i["detail"], i["known_upstream"]))
        rc = 0 if record["verdict"] == "pass" else 1
    except Exception as e:
        record["verdict"] = "fail"
        record["error"] = str(e)
        record["log"] = launcher.browser_log()
        print("migration check could not run: %s" % e)
    finally:
        if args.json:
            with open(args.json, "w") as f:
                json.dump(record, f, indent=1, ensure_ascii=False)
        launcher.cleanup(keep=args.keep)
    sys.exit(rc)


if __name__ == "__main__":
    main()
