#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Check that a built macOS browser app carries its own name and art, as docs/TRADEMARK.md requires.

Usage:
  brand_check.py APP [--mozilla-ref FIREFOX_APP ...] [--release-dir DIR] [--screens TSV] [--json OUT]

APP            the built .app bundle (for example obj/dist/<Brand>.app).
--mozilla-ref  a Mozilla-branded Firefox .app (official or unofficial build). Any branding image or .icns in APP that is
               byte-identical to one in a reference app fails. Repeatable.
--release-dir  a folder of release files; any file name containing a Mozilla mark fails.
--screens      the list of Mozilla pictures our build replaces (default: brand/screens.tsv in this repository).
               Any listed picture that still ships byte for byte as Mozilla's fails. Any other image named after
               the fox, Kit or Mozilla's mascot is a warning without --mozilla-ref, and a failure with it when it is
               byte-identical to the reference app's.
--json         write the findings and the verdict as JSON.

Exit 0: no FAIL. Exit 1: at least one FAIL. Exit 2: usage or unreadable input.
Each finding is printed as FAIL, WARN or INFO with the place it was found.
"""
import argparse
import hashlib
import os
import plistlib
import re
import subprocess
import sys
import zipfile

MARKS = re.compile(r"firefox|mozilla|thunderbird|foxkeh|nightly", re.I)
# Brand terms that name the app itself (brand.ftl). None may carry a Mozilla mark.
APP_TERMS = ["-brand-shorter-name", "-brand-short-name", "-brand-shortcut-name", "-brand-full-name", "-brand-product-name"]
# Features of the app itself that Mozilla names with its marks (toolkit brandings.ftl). TRADEMARK.md 2.1: rename.
OWN_FEATURES = ["-firefoxview-brand-name", "-firefox-home-brand-name", "-firefox-suggest-brand-name",
                "-screenshots-brand-name", "-translations-brand-name", "-profiler-brand-name"]
IMAGE_EXT = (".png", ".svg", ".ico", ".icns", ".jpg", ".jpeg", ".gif", ".webp", ".avif")
# File names of Mozilla's mascot art (the fox, Kit, the Firefox mascot) inside the app's omni.ja archives.
FOX_NAME = re.compile(r"fox|(^|[-_/])kit([-_.]|$)|mascot", re.I)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

findings = []


def report(level, where, msg):
    findings.append((level, where, msg))


class Jar:
    """Read a Mozilla omni.ja. Mozilla's optimized jars defeat Python's zipfile; fall back to Info-ZIP unzip."""

    def __init__(self, path):
        self.path = path
        self.z = None
        try:
            self.z = zipfile.ZipFile(path)
            self._names = self.z.namelist()
        except zipfile.BadZipFile:
            out = subprocess.run(["unzip", "-Z1", path], capture_output=True, text=True)
            self._names = [n for n in out.stdout.splitlines() if n and not n.endswith("/")]
            if not self._names:
                raise

    def names(self):
        return self._names

    def read(self, name):
        if self.z is not None:
            return self.z.read(name)
        out = subprocess.run(["unzip", "-p", self.path, name], capture_output=True)
        return out.stdout


def ftl_terms(text):
    """Parse simple single-line Fluent terms and messages: '-id = value' or 'id = value'."""
    terms = {}
    for line in text.splitlines():
        m = re.match(r"^(-?[A-Za-z0-9_-]+)\s*=\s*(.*)$", line)
        if m:
            terms[m.group(1)] = m.group(2).strip()
    return terms


def sha(data):
    return hashlib.sha256(data).hexdigest()


def branding_hashes(app):
    """sha256 -> name for the branding images and .icns of an app."""
    res = os.path.join(app, "Contents", "Resources")
    out = {}
    for f in os.listdir(res):
        if f.endswith(".icns"):
            with open(os.path.join(res, f), "rb") as fh:
                out[sha(fh.read())] = f"Resources/{f}"
    bj = os.path.join(res, "browser", "omni.ja")
    if os.path.exists(bj):
        j = Jar(bj)
        for n in j.names():
            if n.startswith("chrome/browser/content/branding/") and n.lower().endswith(IMAGE_EXT):
                out[sha(j.read(n))] = f"browser/omni.ja:{n}"
    return out


def check_plist(app):
    p = os.path.join(app, "Contents", "Info.plist")
    with open(p, "rb") as fh:
        pl = plistlib.load(fh)
    for key in ["CFBundleName", "CFBundleDisplayName", "CFBundleGetInfoString", "NSHumanReadableCopyright"]:
        v = pl.get(key)
        if v and MARKS.search(str(v)):
            report("FAIL", f"Info.plist {key}", f"{v!r} carries a Mozilla mark")
    bid = str(pl.get("CFBundleIdentifier", ""))
    if bid.lower().startswith("org.mozilla") or MARKS.search(bid):
        report("FAIL", "Info.plist CFBundleIdentifier", f"{bid!r} is in Mozilla's namespace or carries its mark")
    exe = str(pl.get("CFBundleExecutable", ""))
    if MARKS.search(exe):
        report("WARN", "Info.plist CFBundleExecutable", f"{exe!r}: internal name with a Mozilla mark (not shown to users)")
    icon = str(pl.get("CFBundleIconFile", ""))
    if MARKS.search(icon):
        report("INFO", "Info.plist CFBundleIconFile", f"{icon!r}: internal file name; the image itself is checked below")
    if MARKS.search(os.path.basename(app.rstrip("/"))):
        report("FAIL", "bundle folder name", f"{os.path.basename(app)!r} carries a Mozilla mark")


def check_strings(app):
    res = os.path.join(app, "Contents", "Resources")
    bj = Jar(os.path.join(res, "browser", "omni.ja"))
    tj = Jar(os.path.join(res, "omni.ja"))
    for n in bj.names():
        if re.match(r"localization/[^/]+/branding/brand\.ftl$", n):
            t = ftl_terms(bj.read(n).decode("utf-8", "replace"))
            for term in APP_TERMS:
                if term not in t:
                    report("WARN", n, f"{term} missing")
                elif MARKS.search(t[term]):
                    report("FAIL", n, f"{term} = {t[term]!r}")
            v = t.get("-vendor-short-name", "")
            if re.search(r"mozilla", v, re.I):
                report("WARN", n, "-vendor-short-name = 'Mozilla': each string using it must name a Mozilla service "
                               "the app really uses (TRADEMARK.md 2.1)")
            tm = t.get("trademarkInfo", "")
            if MARKS.search(tm):
                report("FAIL", n, f"trademarkInfo = {tm!r}")
        if re.match(r"chrome/[^/]+/locale/branding/brand\.properties$", n):
            for line in bj.read(n).decode("utf-8", "replace").splitlines():
                m = re.match(r"^(brandShortName|brandFullName|brandShorterName)\s*=\s*(.*)$", line)
                if m and MARKS.search(m.group(2)):
                    report("FAIL", n, f"{m.group(1)} = {m.group(2)!r}")
    for n in tj.names():
        if re.match(r"localization/[^/]+/toolkit/branding/brandings\.ftl$", n):
            t = ftl_terms(tj.read(n).decode("utf-8", "replace"))
            for term in OWN_FEATURES:
                v = t.get(term)
                if v and re.search(r"firefox", v, re.I) and not re.search(r"by mozilla", v, re.I):
                    report("FAIL", n, f"{term} = {v!r}: a feature of this app shown under a Mozilla mark")


def check_images(app, refs):
    res = os.path.join(app, "Contents", "Resources")
    ours = branding_hashes(app)
    for ref in refs:
        theirs = branding_hashes(ref)
        for h, where in ours.items():
            if h in theirs:
                report("FAIL", where, f"byte-identical to Mozilla artwork {theirs[h]} in {os.path.basename(ref)}")



def jars(app):
    """{prefix: Jar} for the app's two omni.ja archives; prefixes as brand/screens.tsv writes paths."""
    res = os.path.join(app, "Contents", "Resources")
    out = {}
    for prefix, rel in (("toolkit/", "omni.ja"), ("browser/", os.path.join("browser", "omni.ja"))):
        p = os.path.join(res, rel)
        if os.path.exists(p):
            out[prefix] = Jar(p)
    return out


def read_screens(path):
    rows = []
    if path and os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            if line.strip() and not line.startswith("#"):
                f = line.rstrip("\n").split("\t")
                if len(f) >= 4:
                    rows.append({"src": f[0], "omni": f[1], "what": f[2], "sha": f[3]})
    return rows


def check_screens(app, refs, screens_tsv):
    """Mozilla's fox, Kit and Firefox-logo pictures inside the app: replaced by ours, or a finding."""
    rows = read_screens(screens_tsv)
    js = jars(app)
    listed = {r["omni"] for r in rows}
    replaced, missing = 0, []
    for r in rows:
        prefix = r["omni"].split("/", 1)[0] + "/"
        entry = r["omni"].split("/", 1)[1]
        j = js.get(prefix)
        if j is None or entry not in j.names():
            missing.append(r["omni"])
            continue
        if r["what"].startswith("keep"):
            continue
        if sha(j.read(entry)) == r["sha"]:
            report("FAIL", f"{prefix}omni.ja:{entry}", "Mozilla's picture still ships here (brand/screens.tsv: "
                   f"{r['what']})")
        else:
            replaced += 1
    if rows:
        report("INFO", "brand/screens.tsv", f"{replaced} of Mozilla's pictures replaced by ours; "
               f"{sum(1 for r in rows if r['what'].startswith('keep'))} listed as kept on purpose")
    if missing and len(missing) < len(rows):
        report("WARN", "brand/screens.tsv", f"{len(missing)} listed pictures are not in this app (Mozilla moved or "
               "removed them; rerun brand/art/src/make.py --moz): " + ", ".join(sorted(missing)[:8])
               + (" ..." if len(missing) > 8 else ""))
    ref_jars = [jars(r) for r in refs]
    unlisted = []
    for prefix, j in js.items():
        for n in j.names():
            if not n.lower().endswith(IMAGE_EXT) or not FOX_NAME.search(os.path.basename(n)):
                continue
            if n.startswith("chrome/browser/content/branding/"):
                continue  # the branding folder: checked image by image in check_images
            if prefix + n in listed:
                continue
            same = None
            for rj in ref_jars:
                if prefix in rj and n in rj[prefix].names():
                    same = sha(rj[prefix].read(n)) == sha(j.read(n))
                    break
            if same:
                report("FAIL", f"{prefix}omni.ja:{n}", "named as Mozilla's fox or Kit art and byte-identical to the "
                       "reference app's; not in brand/screens.tsv")
            elif same is None:
                unlisted.append(prefix + n)
    if unlisted:
        report("WARN", "omni.ja", f"{len(unlisted)} images named after the fox or Kit are not in brand/screens.tsv "
               "(check each and list it): " + ", ".join(sorted(unlisted)[:10]) + (" ..." if len(unlisted) > 10 else ""))


def check_release(d):
    for f in sorted(os.listdir(d)):
        if MARKS.search(f) and not re.match(r"^firefox-[0-9.]+esr\.source\.tar\.xz(\.asc)?$", f):
            report("FAIL", f"release file {f}", "file name carries a Mozilla mark")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app")
    ap.add_argument("--mozilla-ref", action="append", default=[])
    ap.add_argument("--release-dir")
    ap.add_argument("--screens", default=os.path.join(REPO, "brand", "screens.tsv"))
    ap.add_argument("--json")
    a = ap.parse_args()
    if not os.path.isfile(os.path.join(a.app, "Contents", "Info.plist")):
        print(f"not an app bundle: {a.app}", file=sys.stderr)
        return 2
    check_plist(a.app)
    check_strings(a.app)
    check_images(a.app, a.mozilla_ref)
    check_screens(a.app, a.mozilla_ref, a.screens)
    if a.release_dir:
        check_release(a.release_dir)
    order = {"FAIL": 0, "WARN": 1, "INFO": 2}
    for level, where, msg in sorted(findings, key=lambda x: order[x[0]]):
        print(f"{level}  {where}: {msg}")
    fails = sum(1 for f in findings if f[0] == "FAIL")
    if a.json:
        import json
        with open(a.json, "w") as fh:
            json.dump({"tool": "brand_check", "app": os.path.basename(a.app.rstrip("/")),
                       "verdict": "fail" if fails else "pass",
                       "findings": [{"level": l, "where": w, "detail": m} for l, w, m in findings]}, fh, indent=1)
    print(f"brand_check: {fails} FAIL, {sum(1 for f in findings if f[0] == 'WARN')} WARN, "
          f"{sum(1 for f in findings if f[0] == 'INFO')} INFO")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
