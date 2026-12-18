#!/usr/bin/env python3
"""Download Apple's free OS X installers and build the export lists check_app.py reads.

  fetch_os.py 10.10            one version
  fetch_os.py all              every version in os-sources.json
  fetch_os.py 10.12 --installer ~/Downloads/InstallOS.dmg    use a file you already have

Each installer is 4.5 to 6.2 GB, comes straight from Apple, and is checked against the size
and SHA-256 pinned in os-sources.json, and for Apple's signature on its installer package
(certificate chain to Apple Root CA, applesig.py), before it is read. Building a list takes 2 to 5 minutes
and about 12 GB of temporary space; the list itself is 4 to 6 MB. The installer is deleted
afterwards unless you pass --keep.

Lists go to $OMB_OS_EXPORTS, else ~/.cache/omb-tests/os-exports (check_app.py's default).
OS X 10.9 has no free download from Apple; build its list from a 10.9 Mac or a 10.9 SDK:
  osexports.py root /Volumes/Mac-10.9 --os 10.9 --out ~/.cache/omb-tests/os-exports/macos-10.9.json.gz
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import applesig  # noqa: E402
import osexports  # noqa: E402
from check_app import DEFAULT_DB  # noqa: E402


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest):
    if shutil.which("aria2c"):
        cmd = ["aria2c", "-c", "-x", "8", "-s", "8", "--file-allocation=none", "--console-log-level=warn",
               "-d", os.path.dirname(dest), "-o", os.path.basename(dest), url]
    else:
        cmd = ["curl", "-fL", "-C", "-", "--retry", "5", "-o", dest, url]
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("versions", nargs="+", help="e.g. 10.10 10.11, or all")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--dl", default=None, help="download folder (default: <db>/../downloads)")
    ap.add_argument("--installer", help="an installer you already downloaded (one version only)")
    ap.add_argument("--keep", action="store_true", help="keep the installer after building")
    ap.add_argument("--tmp", help="temporary folder (needs about 12 GB)")
    ap.add_argument("--no-signature-check", action="store_true",
                    help="skip checking Apple's signature on the installer package (needs openssl)")
    args = ap.parse_args()
    with open(os.path.join(HERE, "os-sources.json")) as f:
        sources = json.load(f)["sources"]
    wanted = list(sources) if args.versions == ["all"] else args.versions
    dl = args.dl or os.path.join(os.path.dirname(os.path.abspath(args.db)), "downloads")
    os.makedirs(dl, exist_ok=True)
    os.makedirs(args.db, exist_ok=True)
    failed = []
    for v in wanted:
        src = sources.get(v)
        if not src:
            print("No Apple download is listed for %s. %s" % (v, json.dumps(sorted(sources))), file=sys.stderr)
            failed.append(v)
            continue
        path = args.installer or os.path.join(dl, src["file"])
        if not args.installer and not (os.path.exists(path) and os.path.getsize(path) == src["size"]):
            download(src["url"], path)
        size = os.path.getsize(path)
        digest = sha256(path)
        if size != src["size"] or digest != src["sha256"]:
            print("%s: %s does not match os-sources.json (size %d, sha256 %s); not used"
                  % (v, path, size, digest), file=sys.stderr)
            failed.append(v)
            continue
        print("%s: %s matches os-sources.json (sha256 %s)" % (v, os.path.basename(path), digest), flush=True)
        if not args.no_signature_check:
            sig = applesig.check(path)
            if not sig.get("ok"):
                print("%s: %s is not signed by Apple: %s" % (v, path, json.dumps(sig)), file=sys.stderr)
                failed.append(v)
                continue
            print("%s: signed by Apple (%s, chain to Apple Root CA)" % (v, sig.get("signer")), flush=True)
        db = osexports.DB(src["version"], {"kind": "installer", "file": src["file"], "url": src["url"],
                                           "sha256": digest, "build": src.get("build")})
        osexports.build_from_installer(db, path, args.tmp)
        if not db.libs:
            print("%s: no libraries found" % v, file=sys.stderr)
            failed.append(v)
            continue
        db.write(os.path.join(args.db, "macos-%s.json.gz" % v))
        if not args.keep and not args.installer:
            os.remove(path)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
