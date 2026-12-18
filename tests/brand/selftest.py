#!/usr/bin/env python3
"""Prove brand_check.py both ways on made-up apps (no Mozilla files needed).

Builds a minimal clean app (our own names, our own bundle ID) and checks that it passes, then
variants that must fail: a Mozilla bundle ID, a brand name carrying "Firefox", a feature shown as
"Firefox View", and a release file named after Firefox. Exit 0 when every case comes out as expected.
"""
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BRAND_FTL = ("-brand-shorter-name = Omb\n-brand-short-name = Omb\n-brand-shortcut-name = Omb\n"
             "-brand-full-name = Omb Browser\n-brand-product-name = Omb\n-vendor-short-name = Omb Project\n"
             "trademarkInfo = Omb is a community build.\n")
BRANDINGS_FTL = "-firefoxview-brand-name = Overview\n-translations-brand-name = Translations\n"


def make_app(root, name="Omb.app", bundle_id="org.example.omb", brand=BRAND_FTL, brandings=BRANDINGS_FTL):
    app = os.path.join(root, name)
    res = os.path.join(app, "Contents", "Resources")
    os.makedirs(os.path.join(res, "browser"))
    with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleName": "Omb", "CFBundleIdentifier": bundle_id, "CFBundleExecutable": "omb",
                       "CFBundleIconFile": "omb.icns"}, f)
    with open(os.path.join(res, "omb.icns"), "wb") as f:
        f.write(b"icns-placeholder-" + os.urandom(8))
    with zipfile.ZipFile(os.path.join(res, "browser", "omni.ja"), "w") as z:
        z.writestr("localization/en-US/branding/brand.ftl", brand)
        z.writestr("chrome/browser/content/branding/icon64.png", b"png-placeholder")
    with zipfile.ZipFile(os.path.join(res, "omni.ja"), "w") as z:
        z.writestr("localization/en-US/toolkit/branding/brandings.ftl", brandings)
    return app


def run(app, *extra):
    p = subprocess.run([sys.executable, os.path.join(HERE, "brand_check.py"), app] + list(extra),
                       capture_output=True, text=True)
    return p.returncode, p.stdout


def main():
    cases = []
    with tempfile.TemporaryDirectory() as td:
        def case(name, want_rc, **kw):
            d = os.path.join(td, name)
            os.makedirs(d)
            extra = kw.pop("extra", [])
            rc, out = run(make_app(d, **kw), *extra)
            cases.append((name, want_rc, rc, out.strip().splitlines()[-1] if out.strip() else ""))
        case("clean", 0)
        case("mozilla-bundle-id", 1, bundle_id="org.mozilla.omb")
        case("brand-name-firefox", 1, brand=BRAND_FTL.replace("-brand-short-name = Omb", "-brand-short-name = Firefox"))
        case("feature-firefox-view", 1, brandings="-firefoxview-brand-name = Firefox View\n")
        # A listed Mozilla picture that still ships byte for byte fails; one replaced by ours passes.
        tsv = os.path.join(td, "screens.tsv")
        import hashlib
        with open(tsv, "w") as f:
            f.write("# src\tomni\twhat\tsha\twhere\n")
            f.write("x/kit.svg\tbrowser/chrome/browser/content/kit.svg\tblank\t%s\ttest\n"
                    % hashlib.sha256(b"<svg>mozilla kit</svg>").hexdigest())
        def with_pic(data):
            def mk(d):
                app = make_app(d)
                with zipfile.ZipFile(os.path.join(app, "Contents", "Resources", "browser", "omni.ja"), "a") as z:
                    z.writestr("chrome/browser/content/kit.svg", data)
                return app
            return mk
        for name, data, want in (("screens-mozilla-left", b"<svg>mozilla kit</svg>", 1), ("screens-replaced", b"<svg/>", 0)):
            d = os.path.join(td, name)
            os.makedirs(d)
            rc, out = run(with_pic(data)(d), "--screens", tsv)
            cases.append((name, want, rc, out.strip().splitlines()[-1] if out.strip() else ""))
        rel = os.path.join(td, "release")
        os.makedirs(rel)
        open(os.path.join(rel, "Firefox-legacy.dmg"), "w").close()
        case("release-file-name", 1, extra=["--release-dir", rel])
    ok = True
    for name, want, got, last in cases:
        good = want == got
        ok &= good
        print("%-22s %s  (exit %d, expected %d; %s)" % (name, "ok" if good else "WRONG", got, want, last))
    print("selftest: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
