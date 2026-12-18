#!/usr/bin/env python3
"""Make a synthetic Firefox 78.15 ESR profile with the real Firefox 78.15 ESR, for the migration test.

The profile holds made-up data only: bookmarks (toolbar, menu, other, a nested folder), saved
logins (no primary password), cookies, history with visits, a changed toolbar layout with the
bookmarks toolbar shown, a site zoom level and a non-default search engine. It is written by
78.15 itself, so its databases have exactly the format a person's 78.15 profile has.

  make_profile_78.py --firefox78 /path/to/firefox-78.15.0esr/firefox --out profile78.zip

Firefox 78.15 ESR for linux: https://archive.mozilla.org/pub/firefox/releases/78.15.0esr/linux-x86_64/en-US/
(firefox-78.15.0esr.tar.bz2, sha256 cf45a90b68a3f1cd7d7496792b85eb5e61b34718a752e54f4a849e46ce20f193).
A profile made on linux opens on a Mac: the profile formats do not depend on the operating system.

Writes the zipped profile and, beside it, <out>.expected.json: what the migration check must find.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "smoke"))
from launch import LocalLauncher  # noqa: E402
from marionette import Marionette  # noqa: E402

REBUILT = {"startupCache", "safebrowsing", "OfflineCache", "cache2", "crashes", "datareporting",
           "saved-telemetry-pings", "shader-cache", "thumbnails", "minidumps"}

DATA = {
    "bookmarks": [
        {"parent": "toolbar", "title": "Example News", "url": "https://news.example.org/"},
        {"parent": "toolbar", "title": "Clinic portal", "url": "https://portal.example.net/login"},
        {"parent": "toolbar", "folder": "Saved Pictures", "children": [
            {"title": "Album one", "url": "https://photos.example.com/album/1"},
            {"title": "Album two", "url": "https://photos.example.com/album/2"}]},
        {"parent": "menu", "title": "Recipes", "url": "https://recipes.example.com/soup"},
        {"parent": "unfiled", "title": "Card games", "url": "https://games.example.com/freecell"},
        {"parent": "unfiled", "title": "Unicode title \u00e9\u00e8\u4e2d", "url": "https://example.com/u?x=1&y=2"},
    ],
    "logins": [
        {"origin": "https://accounts.example.com", "user": "first.user@example.com", "password": "correct horse 1"},
        {"origin": "https://shop.example.net", "user": "shopper", "password": "p\u00e4ss-w\u00f6rd-2"},
        {"origin": "https://portal.example.net", "user": "patient42", "password": "S3cret!three"},
    ],
    "cookies": [
        {"host": ".example.com", "name": "session", "value": "abc123", "secure": True},
        {"host": "shop.example.net", "name": "cart", "value": "3-items", "secure": True},
    ],
    "history": [
        {"url": "https://news.example.org/story/1", "title": "Story one", "visits": 3},
        {"url": "https://games.example.com/freecell", "title": "FreeCell", "visits": 12},
        {"url": "https://example.com/u?x=1&y=2", "title": "Unicode page", "visits": 1},
    ],
    "zoom": {"site": "games.example.com", "value": 1.1},
    "search_default": "DuckDuckGo",
    "toolbar": {"home-button": "nav-bar", "sidebar-button": "nav-bar", "bookmarks-menu-button": "nav-bar",
                "library-button": "nav-bar"},
    # Changes Firefox's own profile upgrade makes, seen with Mozilla's Firefox 153.9.0esr for linux on
    # 2026-12-17. Reported, not failed: a build that keeps them is better, one that loses more is worse.
    "known_upstream": {
        "toolbar sidebar-button": "Firefox 153 removes the sidebar button from a 78 toolbar (sidebar.revamp off)",
        "toolbar library-button": "Firefox 153 removes the Library button from a 78 toolbar",
    },
}

FILL_JS = r"""
const [data, resolve] = arguments;
(async () => {
  const out = {errors: []};
  const {PlacesUtils} = ChromeUtils.import("resource://gre/modules/PlacesUtils.jsm");
  const {CustomizableUI} = ChromeUtils.import("resource:///modules/CustomizableUI.jsm");
  const parents = {toolbar: PlacesUtils.bookmarks.toolbarGuid, menu: PlacesUtils.bookmarks.menuGuid,
                   unfiled: PlacesUtils.bookmarks.unfiledGuid};
  for (const b of data.bookmarks) {
    try {
      if (b.folder) {
        const f = await PlacesUtils.bookmarks.insert({parentGuid: parents[b.parent], type: PlacesUtils.bookmarks.TYPE_FOLDER, title: b.folder});
        for (const c of b.children) await PlacesUtils.bookmarks.insert({parentGuid: f.guid, url: c.url, title: c.title});
      } else {
        await PlacesUtils.bookmarks.insert({parentGuid: parents[b.parent], url: b.url, title: b.title});
      }
    } catch (e) { out.errors.push("bookmark " + e); }
  }
  for (const l of data.logins) {
    try {
      const li = Cc["@mozilla.org/login-manager/loginInfo;1"].createInstance(Ci.nsILoginInfo);
      li.init(l.origin, l.origin, null, l.user, l.password, "username", "password");
      Services.logins.addLogin(li);
    } catch (e) { out.errors.push("login " + e); }
  }
  for (const c of data.cookies) {
    try {
      const expiry = Math.floor(Date.now() / 1000) + 3 * 365 * 86400;
      Services.cookies.add(c.host, "/", c.name, c.value, c.secure, false, false, expiry, {},
                           Ci.nsICookie.SAMESITE_NONE, Ci.nsICookie.SCHEME_HTTPS);
    } catch (e) { out.errors.push("cookie " + e); }
  }
  for (const h of data.history) {
    try {
      const visits = [];
      for (let i = 0; i < h.visits; i++) visits.push({date: new Date(Date.now() - (i + 1) * 86400000), transition: PlacesUtils.history.TRANSITIONS.TYPED});
      await PlacesUtils.history.insert({url: h.url, title: h.title, visits});
    } catch (e) { out.errors.push("history " + e); }
  }
  try {
    const cps = Cc["@mozilla.org/content-pref/service;1"].getService(Ci.nsIContentPrefService2);
    await new Promise((res, rej) => cps.set(data.zoom.site, "browser.content.full-zoom", data.zoom.value, null,
                                            {handleCompletion: res, handleError: rej}));
  } catch (e) { out.errors.push("zoom " + e); }
  try {
    await Services.search.init();
    const e = Services.search.getEngineByName(data.search_default);
    if (e) await Services.search.setDefault(e); else out.errors.push("no engine " + data.search_default);
  } catch (e) { out.errors.push("search " + e); }
  try {
    for (const [w, area] of Object.entries(data.toolbar)) CustomizableUI.addWidgetToArea(w, area);
    CustomizableUI.setToolbarVisibility("PersonalToolbar", true);
    out.placements = {};
    for (const w of Object.keys(data.toolbar)) out.placements[w] = CustomizableUI.getPlacementOfWidget(w);
    out.navbar = CustomizableUI.getWidgetIdsInArea("nav-bar");
  } catch (e) { out.errors.push("toolbar " + e); }
  // read back what 78 stored, for the expected file
  out.bookmarkCount = (await PlacesUtils.promiseBookmarksTree(PlacesUtils.bookmarks.rootGuid)).children
      .reduce((n, r) => n + JSON.stringify(r).split('"uri"').length - 1, 0);
  out.version = Services.appinfo.version;
  resolve(out);
})();
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--firefox78", required=True, help="path to the Firefox 78.15 ESR executable")
    ap.add_argument("--out", required=True, help="zip file to write")
    args = ap.parse_args()
    work = tempfile.mkdtemp(prefix="omb-make78-")
    launcher = LocalLauncher(args.firefox78, workdir=work)
    try:
        launcher.prepare(extra_prefs={"remote.prefs.recommended": True})
        # 78 has no -remote-allow-system-access flag; start it without
        args78 = [launcher.binary, "-marionette", "-no-remote", "-new-instance", "-profile", launcher.profile,
                  "-headless"]
        import subprocess
        log = open(os.path.join(work, "browser.log"), "wb")
        launcher.proc = subprocess.Popen(args78, stdout=log, stderr=subprocess.STDOUT,
                                         env=dict(os.environ, MOZ_CRASHREPORTER_NO_REPORT="1"),
                                         start_new_session=True)
        m = Marionette("127.0.0.1", launcher.port)
        m.connect(timeout=120, proc_alive=launcher.alive)
        m.new_session()
        m.set_context("chrome")
        m.set_timeouts(script=120)
        res = m.execute_async(FILL_JS, [DATA], timeout=180)
        if res.get("errors"):
            print("78.15 reported errors while filling the profile: %s" % res["errors"], file=sys.stderr)
            sys.exit(1)
        if not res.get("version", "").startswith("78."):
            print("that browser is %s, not 78.x" % res.get("version"), file=sys.stderr)
            sys.exit(1)
        time.sleep(2)
        m.quit()
        launcher.wait_exit(60)
        # the user.js holds test-only prefs; the profile must not carry them into the migration
        os.remove(os.path.join(launcher.profile, "user.js"))
        for junk in ("parent.lock", ".parentlock", "lock", "minidumps"):
            p = os.path.join(launcher.profile, junk)
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.lexists(p):
                os.remove(p)
        with zipfile.ZipFile(args.out, "w", zipfile.ZIP_DEFLATED) as z:
            for root, dirs, files in os.walk(launcher.profile):
                if root == launcher.profile:  # caches a browser rebuilds; a person's profile has them too
                    dirs[:] = [d for d in dirs if d not in REBUILT]
                for fn in files:
                    p = os.path.join(root, fn)
                    z.write(p, os.path.relpath(p, launcher.profile))
        expected = dict(DATA, made_with=res["version"], toolbar_after=res.get("placements"), navbar=res.get("navbar"))
        with open(args.out + ".expected.json", "w") as f:
            json.dump(expected, f, indent=1, ensure_ascii=False)
        print("wrote %s (%d bytes) made with Firefox %s, and %s.expected.json"
              % (args.out, os.path.getsize(args.out), res["version"], args.out))
    finally:
        launcher.cleanup()


if __name__ == "__main__":
    main()
