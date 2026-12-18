#!/usr/bin/env python3
"""Static check of the services hardening in a finished macOS app (docs/SERVICES.md, docs/UPDATES.md). Needs no Mac.

Usage: check_services.py <App.app> [--certs DIR] [--mar-channel ID] [--update-url URL]
         [--prefs-file 00-hardening.js] [--json out.json]

--certs DIR      folder with update_primary.pem and update_secondary.pem
--mar-channel    the MAR channel id the build must accept
--update-url     the [AppUpdate] URL the build must use
--prefs-file     the hardening prefs source; the packaged copy must match it
--mozilla-certs   folder with Mozilla's release_primary.der and release_secondary.der
Exit 0 only when every check passes. Checks that need an input you did not give
are reported as "skipped". Reads Mozilla's optimized omni.ja jars with unzip (Info-ZIP),
which Python's zipfile refuses.
"""
import argparse, base64, json, os, re, subprocess, sys

def jar_names(jar):
    # unzip reads Mozilla's optimized jars (central directory first), which
    # Python's zipfile refuses.
    out = subprocess.run(["unzip", "-Z1", jar], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if l]


def jar_read(jar, name):
    return subprocess.run(["unzip", "-p", jar, name], capture_output=True).stdout.decode()


def appconstants(omni):
    name = next(n for n in jar_names(omni) if n.endswith("modules/AppConstants.sys.mjs"))
    return jar_read(omni, name)


def const(src, key):
    m = re.search(r"^\s*%s:\s*(.+?),?\s*$" % re.escape(key), src, re.M)
    if not m:
        return None
    v = m.group(1).rstrip(",").strip()
    if v in ("true", "false"):
        return v == "true"
    if v.startswith('"'):
        return v.strip('"')
    return v


def pem_der(path):
    lines = open(path).read().strip().splitlines()
    return base64.b64decode("".join(lines[1:-1]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app")
    ap.add_argument("--certs")
    ap.add_argument("--mozilla-certs", help="folder with Mozilla's release_primary.der and release_secondary.der")
    ap.add_argument("--mar-channel")
    ap.add_argument("--update-url")
    ap.add_argument("--prefs-file")
    ap.add_argument("--json")
    a = ap.parse_args()
    c = os.path.join(a.app, "Contents")
    res = {}

    def check(name, ok, detail=""):
        res[name] = "pass" if ok else ("FAIL " + detail).strip()

    def skip(name, why):
        res[name] = "skipped: " + why

    ac = appconstants(os.path.join(c, "Resources", "omni.ja"))
    check("extension signing compiled in (MOZ_REQUIRE_SIGNING)", const(ac, "MOZ_REQUIRE_SIGNING") is True,
          "MOZ_REQUIRE_SIGNING=%r" % const(ac, "MOZ_REQUIRE_SIGNING"))
    check("not built as a Mozilla official build (MOZILLA_OFFICIAL)", const(ac, "MOZILLA_OFFICIAL") is False,
          "MOZILLA_OFFICIAL=%r" % const(ac, "MOZILLA_OFFICIAL"))
    key = const(ac, "MOZ_GOOGLE_SAFEBROWSING_API_KEY")
    check("Safe Browsing key compiled in", key not in (None, "no-google-safebrowsing-api-key"), "key=%r" % key)
    tm = re.search(r"MOZ_TELEMETRY_REPORTING:\s*(true|false)", ac)
    tel = tm and tm.group(1) == "true"
    check("telemetry upload off (MOZ_TELEMETRY_REPORTING, MOZ_DATA_REPORTING)",
          not tel and const(ac, "MOZ_DATA_REPORTING") is False,
          "MOZ_TELEMETRY_REPORTING=%r MOZ_DATA_REPORTING=%r" % (tel, const(ac, "MOZ_DATA_REPORTING")))
    check("updater built (MOZ_UPDATER)", const(ac, "MOZ_UPDATER") is True, "MOZ_UPDATER=%r" % const(ac, "MOZ_UPDATER"))
    check("update channel esr", const(ac, "MOZ_UPDATE_CHANNEL") == "esr", "channel=%r" % const(ac, "MOZ_UPDATE_CHANNEL"))
    check("no crash reporter (MOZ_CRASHREPORTER)", const(ac, "MOZ_CRASHREPORTER") is False,
          "MOZ_CRASHREPORTER=%r" % const(ac, "MOZ_CRASHREPORTER"))

    bomni = os.path.join(c, "Resources", "browser", "omni.ja")
    names = jar_names(bomni)
    hp = "defaults/preferences/00-hardening.js"
    if hp in names:
        packaged = jar_read(bomni, hp)
        if a.prefs_file:
            check("hardening prefs packaged unchanged", packaged.strip() == open(a.prefs_file).read().strip(),
                  "packaged file differs from %s" % a.prefs_file)
        else:
            check("hardening prefs packaged", "devtools.selfxss.count" in packaged)
        later = sorted(n for n in names if n.startswith("defaults/preferences/") and n.endswith(".js"))
        check("hardening prefs read last (sorts first)", later and later[0] == hp, "order %r" % later)
    else:
        check("hardening prefs packaged", False, "%s missing from browser/omni.ja" % hp)

    exe_dir = os.path.join(c, "MacOS")
    upd = os.path.join(exe_dir, "updater.app", "Contents", "MacOS", "org.mozilla.updater")
    if not os.path.exists(upd):
        check("updater binary present", False, "no %s" % upd)
    else:
        blob = open(upd, "rb").read()
        if a.certs:
            for role in ("primary", "secondary"):
                der = pem_der(os.path.join(a.certs, "update_%s.pem" % role))
                check("updater trusts our %s certificate" % role, der in blob, "DER bytes not found")
        else:
            skip("updater trusts our certificates", "--certs not given")
        if a.mozilla_certs:
            for role in ("primary", "secondary"):
                der = open(os.path.join(a.mozilla_certs, "release_%s.der" % role), "rb").read()
                check("updater does not trust Mozilla's %s certificate" % role, der not in blob, "Mozilla's DER found")
        else:
            skip("updater does not trust Mozilla's certificates", "--mozilla-certs not given")
        us = os.path.join(exe_dir, "updater.app", "Contents", "Frameworks", "UpdateSettings.framework", "UpdateSettings")
        if not os.path.exists(us):
            check("updater channel settings present", False, "no %s" % us)
        elif a.mar_channel:
            # UpdateSettings.mm formats "ACCEPTED_MAR_CHANNEL_IDS=%s" with the
            # configured ids, which sit in the binary as a plain C string.
            sb = open(us, "rb").read()
            strings = set(re.findall(rb"[\x20-\x7e]{6,}", sb))
            check("updater accepts our MAR channel", a.mar_channel.encode() in strings, "%r not in UpdateSettings" % a.mar_channel)
            moz = sorted(s.decode() for s in strings if s.startswith(b"firefox-mozilla"))
            check("updater accepts no Mozilla MAR channel", not moz, "found %r" % moz)
        else:
            skip("updater MAR channel", "--mar-channel not given")

    ini = os.path.join(c, "Resources", "application.ini")
    url = None
    if os.path.exists(ini):
        m = re.search(r"^\[AppUpdate\]\s*\nURL=(.*)$", open(ini).read(), re.M)
        url = m.group(1).strip() if m else None
    if a.update_url:
        check("update URL is ours", url == a.update_url, "application.ini URL=%r" % url)
    else:
        check("update URL is not Mozilla's", url is not None and "aus5.mozilla.org" not in url, "URL=%r" % url)

    out = {"app": a.app, "checks": res, "pass": all(v == "pass" or v.startswith("skipped") for v in res.values())}
    if a.json:
        json.dump(out, open(a.json, "w"), indent=2)
    for k, v in res.items():
        print(("ok    " if v == "pass" else ("skip  " if v.startswith("skipped") else "FAIL  ")) + k + ("" if v == "pass" else "  (" + v + ")"))
    print("PASS" if out["pass"] else "FAIL")
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
