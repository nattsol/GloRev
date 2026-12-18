#!/usr/bin/env python3
"""Pull the Seatbelt sandbox compiler and Apple's own sandbox profiles out of a macOS installer, and list the names
the sandbox language defines on that version.

Seatbelt profiles are compiled at run time by /usr/lib/libsandbox.1.dylib. Every operation (file-read*, mach-lookup,
...) and every filter and constant a profile can name is defined there, so its strings are the authoritative list for
that macOS version. Apple's own profiles (/usr/share/sandbox, /System/Library/Sandbox/Profiles) show the names used
in practice on that version.

Uses the installer reader in ../static/osexports.py (Apple's free installers, read as a stream; nothing of Apple's is
written into this repository). Needs 7z on the PATH.

  sbnames.py extract INSTALLER --os 10.10 --out DIR     write DIR/<files> (libsandbox, kext, *.sb)
  sbnames.py names DIR [--json OUT]                       list the operations, filters and constants libsandbox
                                                          defines, and every name Apple's profiles use
"""

import argparse
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "static"))

WANT = (
    "usr/lib/libsandbox.1.dylib",
    "System/Library/Extensions/Sandbox.kext/Contents/MacOS/Sandbox",
    "usr/share/sandbox/",
    "System/Library/Sandbox/Profiles/",
)


def extract(installer, out):
    import osexports  # tests/static's reader

    os.makedirs(out, exist_ok=True)
    saved = []

    def want(path):
        p = path.lstrip("./")
        return any(p == w or (w.endswith("/") and p.startswith(w)) for w in WANT)

    def walk(stream):
        # Same cpio formats as osexports.cpio_walk, but keeps text files (profiles) too.
        r = osexports.Reader(stream)
        while True:
            magic = r.read(6)
            if len(magic) < 6:
                return
            if magic == b"070707":
                h = r.read(70)
                mode, namesize, filesize = int(h[12:18], 8), int(h[53:59], 8), int(h[59:70], 8)
                name = r.read(namesize)[:-1].decode("utf-8", "replace")
                pad_name = pad_data = 0
            elif magic in (b"070701", b"070702"):
                h = r.read(104)
                fields = [int(h[i:i + 8], 16) for i in range(0, 104, 8)]
                mode, filesize, namesize = fields[1], fields[6], fields[11]
                name = r.read(namesize)[:-1].decode("utf-8", "replace")
                pad_name = (4 - (110 + namesize) % 4) % 4
                pad_data = (4 - filesize % 4) % 4
            else:
                raise ValueError("bad cpio header %r" % magic)
            r.read(pad_name)
            if name == "TRAILER!!!":
                return
            path = name[2:] if name.startswith("./") else name.lstrip("/")
            if (mode & 0o170000) == 0o100000 and (want(path) or path == osexports.VERSION_PLIST):
                yield path, r.read(filesize)
            else:
                r.skip(filesize)
            r.read(pad_data)

    def read_payload_into(db, archive, member, log):
        proc = osexports.z_stream(archive, member, xar=True)
        n = 0
        for p, data in walk(osexports.payload_stream(proc.stdout)):
            dest = os.path.join(out, p)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            saved.append(p)
            n += 1
        proc.stdout.close()
        proc.wait()
        log("  %s: %d sandbox files" % (member, n))

    class StubDB:
        # walk_installer may ask for the product version and hand over SystemVersion.plist; we keep neither.
        product = None

        def add_version(self, data):
            self.product = "seen"

        def add_alias(self, *a):
            pass

        def add_macho(self, *a):
            pass

    osexports.read_payload_into = read_payload_into
    with tempfile.TemporaryDirectory(dir=out, prefix="tmp-") as td:
        osexports.walk_installer(StubDB(), os.path.abspath(installer), td, lambda m: print(m, flush=True))
    with open(os.path.join(out, "FILES"), "w") as f:
        f.write("\n".join(sorted(saved)) + "\n")
    print("saved %d files to %s" % (len(saved), out))
    return 0 if saved else 1


OP_RE = re.compile(r"^[a-z][a-z0-9*\-]*$")


def strings(path, minlen=3):
    with open(path, "rb") as f:
        data = f.read()
    return [m.group().decode("ascii", "replace") for m in re.finditer(rb"[\x09\x0a\x20-\x7e]{%d,}" % minlen, data)]


def kext_operations(kext):
    """The kernel's operation table: a run of operation-name strings that starts with "default"."""
    s = [t.strip() for t in strings(kext, 3)]
    for i, t in enumerate(s):
        if t == "default" and i + 1 < len(s) and OP_RE.match(s[i + 1]) and "file-read*" in s[i:i + 200]:
            ops = []
            for u in s[i:]:
                if not OP_RE.match(u):
                    break
                ops.append(u)
            return ops
    return []


def prelude_names(lib):
    """Every name the Scheme prelude embedded in libsandbox defines."""
    text = "\n".join(strings(lib, 3))
    names = set(re.findall(r"\(define\s+\(?([^\s()]+)", text))
    names |= set(re.findall(r"\(macro\s+\(?([^\s()]+)", text))
    for m in re.finditer(r"\(%string-filter\s+([^)]*)\)", text):
        words = m.group(1).split()
        names.update(w for w in words[1:] if not w.startswith(";"))
    return names


def names(d, out_json=None):
    lib = os.path.join(d, "usr/lib/libsandbox.1.dylib")
    kext = os.path.join(d, "System/Library/Extensions/Sandbox.kext/Contents/MacOS/Sandbox")
    if not os.path.exists(lib) or not os.path.exists(kext):
        print("need usr/lib/libsandbox.1.dylib and Sandbox.kext in %s" % d, file=sys.stderr)
        return 2
    ops = kext_operations(kext)
    defined = prelude_names(lib)
    # OS X 10.11 and later compile profiles with a C implementation ("sbpl1"): filter, modifier and constant names are
    # plain strings in a table, and each string filter also gets NAME-regex and NAME-prefix forms. Take every
    # identifier-like string as defined (a superset: a name found only this way is marked "table" below).
    table = set()
    if "(define subpath" not in "\n".join(strings(lib, 12)):
        for t in strings(lib, 2):
            t = t.strip()
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_*\-]*", t):
                table.add(t)
        table |= {t + "-regex" for t in table} | {t + "-prefix" for t in table}
    defined |= table
    version = None
    for t in strings(lib, 6):
        m = re.search(r"Sandbox-(\d+(?:\.\d+)*)", t)
        if m:
            version = m.group(1)
            break
    res = {"sandbox_version": version, "operations": sorted(set(ops)), "prelude": sorted(defined),
           "method": "string table (sbpl1)" if table else "scheme prelude"}
    if out_json:
        with open(out_json, "w") as f:
            json.dump(res, f, indent=1, sort_keys=True)
    print("Sandbox-%s: %d operations, %d names defined by the prelude" % (version, len(ops), len(defined)))
    return 0 if ops and defined else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("installer")
    e.add_argument("--os", required=True)
    e.add_argument("--out", required=True)
    n = sub.add_parser("names")
    n.add_argument("dir")
    n.add_argument("--json")
    a = ap.parse_args()
    if a.cmd == "extract":
        return extract(a.installer, a.out)
    return names(a.dir, a.json)


if __name__ == "__main__":
    sys.exit(main())
