#!/usr/bin/env python3
"""Build the list of what one macOS version exports, for check_app.py.

The list is built on your machine from Apple's own files and is never shipped with this
repository (Apple's licences cover those files; we publish only the tool). Sources:

  installer  Apple's free OS X installer image (InstallMacOSX.dmg, InstallOS.dmg or
             InstallESDDmg.pkg), as listed in os-sources.json. Read as a stream: the
             system's packages are decompressed in memory and only the libraries'
             symbol tables are kept. Needs 7z (p7zip) on the PATH.
  root       A directory laid out like a Mac's disk (usr/lib, System/Library/...):
             a real Mac's / mounted or copied, or an SDK folder (MacOSX10.x.sdk) with
             stub libraries or .tbd files.

Output: <out>.json.gz with, per library install name: current and compatibility
version, the libraries it re-exports, and every symbol it exports. Also every
Objective-C selector name the system's libraries carry (used for a report only).

Usage:
  osexports.py installer FILE --os 10.10.5 --out DIR/macos-10.10.json.gz
  osexports.py root DIR [DIR ...] --os 10.10.5 --out DIR/macos-10.10.json.gz
  osexports.py diff A.json.gz B.json.gz      # what differs between two lists
"""
import argparse
import gzip
import io
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macho  # noqa: E402

VERSION_PLIST = "System/Library/CoreServices/SystemVersion.plist"
KEEP_PREFIXES = ("usr/lib/", "System/Library/Frameworks/", "System/Library/PrivateFrameworks/")


class DB:
    def __init__(self, os_version, source):
        self.os = os_version
        self.source = source
        self.libs = {}
        self.selectors = set()
        self.files_seen = 0
        self.aliases = {}
        self.product = None

    def add_macho(self, relpath, data):
        self.files_seen += 1
        try:
            sl = macho.slices(data)
        except (ValueError, struct.error):
            return
        m = None
        for cpu, off, size in sl:
            if cpu == macho.CPU_X86_64:
                try:
                    m = macho.MachO(data, off, size)
                except (ValueError, struct.error, IndexError):
                    return  # a static archive slice or a damaged file
        if m is None:
            return
        if m.filetype not in (macho.MH_DYLIB, macho.MH_DYLIB_STUB) or not m.id:
            # still harvest selectors from executables and bundles
            try:
                self.selectors |= m.objc_method_names()
            except Exception:
                pass
            return
        try:
            names, reexp = m.exports()
        except (ValueError, struct.error, IndexError) as e:
            print("  warning: cannot read exports of %s: %s" % (relpath, e), flush=True)
            return
        named = {}
        for sym, (ordinal, imp) in reexp.items():
            if 1 <= ordinal <= len(m.dylibs):
                named[sym] = [m.dylibs[ordinal - 1]["name"], imp]
        rec = {
            "path": relpath,
            "current": m.id["current"],
            "compat": m.id["compat"],
            "reexports": [d["name"] for d in m.dylibs if d["kind"] == "reexport"],
            "exports": sorted(names),
        }
        if named:
            rec["reexported_by_name"] = named
        idname = m.id["name"]
        old = self.libs.get(idname)
        # prefer the file whose path is its install name (introspection copies exist); keep every other
        # path that holds the same library reachable, since dyld loads by path (10.8 keeps CoreGraphics at
        # both the top-level and the ApplicationServices path under one install name)
        if old is None or ("/" + relpath) == idname:
            if old is not None and old["path"] != relpath:
                self.aliases.setdefault("/" + old["path"], "/" + relpath)
            self.libs[idname] = rec
        elif old["path"] != relpath:
            self.aliases.setdefault("/" + relpath, "/" + old["path"])
        try:
            self.selectors |= m.objc_method_names()
        except Exception:
            pass

    def add_alias(self, relpath, target):
        """Record a symlink inside the library folders (dyld follows these when it opens a path)."""
        self.aliases["/" + relpath] = target

    def add_version(self, data):
        import plistlib
        try:
            pl = plistlib.loads(data)
        except Exception:
            return
        self.product = {"version": pl.get("ProductVersion"), "build": pl.get("ProductBuildVersion")}

    def add_tbd(self, relpath, text):
        import yaml  # optional; only SDK .tbd files need it
        text = re.sub(r"^--- ?!tapi-tbd(-v\d)?\s*$", "---", text, flags=re.M)
        docs = [d for d in yaml.safe_load_all(text) if d]
        for d in docs:
            if "x86_64" not in str(d.get("archs", d.get("targets", ""))):
                continue
            ver = d.get("tbd-version", 1)
            name = d.get("install-name")
            exports, reexports = set(), []
            for block in d.get("exports", []) or []:
                if "x86_64" not in str(block.get("archs", block.get("targets", ""))):
                    continue
                for s in block.get("symbols", []) or []:
                    exports.add(s)
                for s in block.get("weak-def-symbols", []) or []:
                    exports.add(s)
                for s in block.get("thread-local-symbols", []) or []:
                    exports.add(s)
                for c in block.get("objc-classes", []) or []:
                    c = c[1:] if (ver in (1, 2) and c.startswith("_")) else c
                    exports.add("_OBJC_CLASS_$_" + c)
                    exports.add("_OBJC_METACLASS_$_" + c)
                for c in block.get("objc-eh-types", []) or []:
                    exports.add("_OBJC_EHTYPE_$_" + c)
                for c in block.get("objc-ivars", []) or []:
                    c = c[1:] if (ver in (1, 2) and c.startswith("_")) else c
                    exports.add("_OBJC_IVAR_$_" + c)
                reexports += block.get("re-exports", []) or []
            self.libs[name] = {
                "path": relpath,
                "current": str(d.get("current-version", "1.0.0")),
                "compat": str(d.get("compatibility-version", "1.0.0")),
                "reexports": reexports,
                "exports": sorted(exports),
                "from_tbd": True,
            }

    def write(self, out):
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        if self.product and self.product.get("version") and self.product["version"] != self.os:
            print("note: the installer's SystemVersion.plist says %s (build %s); using that instead of %s"
                  % (self.product["version"], self.product.get("build"), self.os))
            self.os = self.product["version"]
        doc = {"format": 2, "os": self.os, "build": (self.product or {}).get("build"),
               "source": self.source, "libraries": len(self.libs), "libs": self.libs,
               "aliases": self.aliases, "selectors": sorted(self.selectors)}
        tmp = out + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(doc, f, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, out)
        print("wrote %s: %d libraries, %d exported names, %d selectors"
              % (out, len(self.libs), sum(len(v["exports"]) for v in self.libs.values()),
                 len(self.selectors)))


def load_db(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


# ---- reading a directory -------------------------------------------------
def build_from_roots(db, roots):
    for root in roots:
        root = os.path.abspath(root)
        vp = os.path.join(root, VERSION_PLIST)
        if os.path.isfile(vp):
            with open(vp, "rb") as f:
                db.add_version(f.read())
        for prefix in KEEP_PREFIXES:
            top = os.path.join(root, prefix)
            if not os.path.isdir(top):
                continue
            for dirpath, dirs, files in os.walk(top):
                for d in dirs:
                    dp = os.path.join(dirpath, d)
                    if os.path.islink(dp):
                        db.add_alias(os.path.relpath(dp, root), os.readlink(dp))
                for fn in files:
                    p = os.path.join(dirpath, fn)
                    if os.path.islink(p):
                        db.add_alias(os.path.relpath(p, root), os.readlink(p))
                        continue
                    if not os.path.isfile(p):
                        continue
                    rel = os.path.relpath(p, root)
                    if fn.endswith(".tbd"):
                        with open(p, encoding="utf-8", errors="replace") as f:
                            db.add_tbd(rel, f.read())
                    elif macho.is_macho(p):
                        with open(p, "rb") as f:
                            db.add_macho(rel, f.read())


# ---- reading Apple's installer images -----------------------------------
def sevenzip():
    for name in ("7z", "7zz", "7za"):
        p = shutil.which(name)
        if p:
            return p
    sys.exit("7z not found: install p7zip (Debian/Ubuntu: apt install p7zip-full)")


def z_list(archive, xar=False):
    cmd = [sevenzip(), "l", "-slt", "-ba"] + (["-txar"] if xar else []) + [archive]
    out = subprocess.run(cmd, capture_output=True, text=True)
    entries, cur = [], {}
    for line in out.stdout.splitlines():
        if not line.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if " = " in line:
            k, v = line.split(" = ", 1)
            cur[k] = v
    if cur:
        entries.append(cur)
    return entries


def z_stream(archive, member, xar=False):
    return subprocess.Popen([sevenzip(), "e", "-so"] + (["-txar"] if xar else []) + [archive, member],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def z_extract(archive, member, dest, xar=False):
    with open(dest, "wb") as f:
        p = subprocess.run([sevenzip(), "e", "-so"] + (["-txar"] if xar else []) + [archive, member],
                           stdout=f, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("7z could not extract %s from %s: %s" % (member, archive, p.stderr[-400:]))


class Reader:
    """Exact-size reads from a file-like object, without quadratic copying."""

    def __init__(self, f):
        self.f = f
        self.buf = bytearray()
        self.pos = 0

    def read(self, n):
        avail = len(self.buf) - self.pos
        if avail < n:
            if self.pos:
                del self.buf[:self.pos]
                self.pos = 0
            while len(self.buf) < n:
                chunk = self.f.read(max(n - len(self.buf), 4 << 20))
                if not chunk:
                    break
                self.buf += chunk
        out = bytes(self.buf[self.pos:self.pos + n])
        self.pos += len(out)
        return out

    def skip(self, n):
        while n:
            got = len(self.read(min(n, 16 << 20)))
            if not got:
                return
            n -= got


class PbzxStream(io.RawIOBase):
    """Decode Apple's pbzx payload format (a series of xz chunks) as a stream."""

    def __init__(self, raw):
        self.r = Reader(raw)
        if self.r.read(4) != b"pbzx":
            raise ValueError("not pbzx")
        (self.flags,) = struct.unpack(">Q", self.r.read(8))
        self.pending = b""
        self.off = 0
        self.done = False

    def readable(self):
        return True

    def _next_chunk(self):
        if not (self.flags & 0x01000000):
            self.done = True
            return
        hdr = self.r.read(16)
        if len(hdr) < 16:
            self.done = True
            return
        self.flags, length = struct.unpack(">QQ", hdr)
        data = self.r.read(length)
        self.pending = lzma.decompress(data) if data[:6] == b"\xfd7zXZ\x00" else data
        self.off = 0

    def readinto(self, b):
        while self.off >= len(self.pending) and not self.done:
            self._next_chunk()
        n = min(len(b), len(self.pending) - self.off)
        b[:n] = self.pending[self.off:self.off + n]
        self.off += n
        return n


class _Prefixed(io.RawIOBase):
    def __init__(self, prefix, f):
        self.prefix, self.f = prefix, f

    def readable(self):
        return True

    def readinto(self, b):
        if self.prefix:
            n = min(len(b), len(self.prefix))
            b[:n] = self.prefix[:n]
            self.prefix = self.prefix[n:]
            return n
        data = self.f.read(len(b))
        b[:len(data)] = data
        return len(data)


def payload_stream(raw):
    """Wrap a package Payload (pbzx, gzip, bzip2 or plain cpio) as a decompressed stream."""
    head = raw.read(6)
    rest = io.BufferedReader(_Prefixed(head, raw), 4 << 20)
    if head[:4] == b"pbzx":
        return io.BufferedReader(PbzxStream(rest), 4 << 20)
    if head[:2] == b"\x1f\x8b":
        return gzip.GzipFile(fileobj=rest)
    if head[:3] == b"BZh":
        import bz2
        return bz2.BZ2File(rest)
    return rest


def cpio_walk(stream, want):
    """Yield (path, data) for regular files in an odc or newc cpio stream for which want(path)."""
    r = Reader(stream)
    while True:
        magic = r.read(6)
        if len(magic) < 6:
            return
        if magic == b"070707":
            h = r.read(70)
            mode = int(h[12:18], 8)
            namesize = int(h[53:59], 8)
            filesize = int(h[59:70], 8)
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
        kind = mode & 0o170000
        if kind == 0o100000 and path == VERSION_PLIST:
            yield path, r.read(filesize)
        elif kind == 0o100000 and want(path):
            head = r.read(min(filesize, 8))
            if macho.is_macho_bytes(head):
                yield path, head + r.read(filesize - len(head))
            else:
                r.skip(filesize - len(head))
        elif kind == 0o120000 and path.startswith(KEEP_PREFIXES):
            yield path, ("symlink", r.read(filesize).decode("utf-8", "replace"))
        else:
            r.skip(filesize)
        r.read(pad_data)


def cpio_extract(stream, dest):
    """Unpack a whole odc or newc cpio stream into dest (files, folders, symlinks). Returns file count."""
    r = Reader(stream)
    dest = os.path.abspath(dest)
    n = 0
    while True:
        magic = r.read(6)
        if len(magic) < 6:
            return n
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
            return n
        out = os.path.normpath(os.path.join(dest, name))
        if not (out == dest or out.startswith(dest + os.sep)):
            raise ValueError("cpio entry escapes the destination: %r" % name)
        kind = mode & 0o170000
        if kind == 0o040000:
            os.makedirs(out, exist_ok=True)
            r.skip(filesize)
        elif kind == 0o120000:
            target = r.read(filesize).decode("utf-8", "replace")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            if os.path.lexists(out):
                os.remove(out)
            os.symlink(target, out)
        elif kind == 0o100000:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                left = filesize
                while left:
                    chunk = r.read(min(left, 16 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            os.chmod(out, mode & 0o755 | 0o600)
            n += 1
        else:
            r.skip(filesize)
        r.read(pad_data)


def extract_pkg(pkg, dest):
    """Unpack every Payload of a flat installer package (xar) into dest."""
    n = 0
    for e in z_list(pkg, xar=True):
        p = e.get("Path", "")
        if p == "Payload" or p.endswith("/Payload"):
            proc = z_stream(pkg, p, xar=True)
            n += cpio_extract(payload_stream(proc.stdout), dest)
            proc.stdout.close()
            proc.wait()
    return n


def want_path(path):
    return path.startswith(KEEP_PREFIXES) and not path.endswith((".plist", ".strings", ".nib",
                                                                 ".png", ".tiff", ".icns", ".car"))


def read_payload_into(db, archive, member, log):
    p = z_stream(archive, member, xar=True)
    n = 0
    for path, data in cpio_walk(payload_stream(p.stdout), want_path):
        if isinstance(data, tuple):
            db.add_alias(path, data[1])
        elif path == VERSION_PLIST:
            db.add_version(data)
        else:
            db.add_macho(path, data)
            n += 1
    p.stdout.close()
    p.wait()
    log("  %s: %d Mach-O files in the library folders" % (member, n))


def kind_of(path):
    with open(path, "rb") as f:
        head = f.read(4)
        f.seek(-512, 2)
        tail = f.read(4)
    if head == b"xar!":
        return "xar"
    if tail == b"koly":
        return "dmg"
    return "other"


SKIP_IMAGES = ("BaseSystem.dmg", "AppleDiagnostics.dmg")


def walk_installer(db, path, tmpdir, log, depth=0):
    """Find the system packages inside an installer image and read their payloads."""
    kind = kind_of(path)
    pad = "  " * depth
    if kind == "xar":
        entries = z_list(path, xar=True)
        for e in entries:
            n = e.get("Path", "")
            if n == "Payload" or n.endswith("/Payload"):
                log("%sreading %s" % (pad, n))
                read_payload_into(db, path, n, log)
        for e in entries:
            n = e.get("Path", "")
            if n.endswith(".dmg") and os.path.basename(n) not in SKIP_IMAGES:
                dest = os.path.join(tmpdir, "d%d.dmg" % depth)
                log("%sunpacking %s (%s bytes)" % (pad, n, e.get("Size", "?")))
                z_extract(path, n, dest, xar=True)
                walk_installer(db, dest, tmpdir, log, depth + 1)
                os.remove(dest)
    elif kind == "dmg":
        entries = z_list(path)
        for e in entries:  # a disk image that holds the system's own version file
            n = e.get("Path", "")
            if n.endswith(VERSION_PLIST) and db.product is None:
                p = z_stream(path, n)
                db.add_version(p.stdout.read())
                p.wait()
        for e in entries:
            n = e.get("Path", "")
            base = os.path.basename(n)
            if base == "BaseSystem.dmg" and db.product is None:
                dest = os.path.join(tmpdir, "basesystem.dmg")
                log("%sreading the version from %s" % (pad, n))
                z_extract(path, n, dest)
                walk_version_only(db, dest)
                os.remove(dest)
                continue
            if e.get("Folder") == "+" or "EFIPayloads" in n or base in SKIP_IMAGES:
                continue
            if base.endswith((".pkg", ".dmg")):
                ext = base[-4:]
                dest = os.path.join(tmpdir, "d%d%s" % (depth, ext))
                log("%sunpacking %s (%s bytes)" % (pad, n, e.get("Size", "?")))
                z_extract(path, n, dest)
                if kind_of(dest) in ("xar", "dmg"):
                    walk_installer(db, dest, tmpdir, log, depth + 1)
                os.remove(dest)


def walk_version_only(db, path, depth=0):
    entries = z_list(path)
    for e in entries:
        n = e.get("Path", "")
        if n.endswith(VERSION_PLIST):
            p = z_stream(path, n)
            db.add_version(p.stdout.read())
            p.wait()
            return
    if depth:
        return
    # 7z may list the image's partitions instead of its files: open the HFS+ one
    for e in entries:
        n = e.get("Path", "")
        if n.endswith((".hfs", ".hfsx")):
            dest = path + ".part"
            z_extract(path, n, dest)
            try:
                walk_version_only(db, dest, depth + 1)
            finally:
                os.remove(dest)
            return


def build_from_installer(db, path, tmpdir=None):
    def log(msg):
        print(msg, flush=True)
    with tempfile.TemporaryDirectory(dir=tmpdir, prefix="osexports-") as td:
        walk_installer(db, os.path.abspath(path), td, log)


def diff(a_path, b_path):
    a, b = load_db(a_path), load_db(b_path)
    out = {"a": a["source"], "b": b["source"], "only_in_a": [], "only_in_b": [], "symbols": {}}
    for name in sorted(set(a["libs"]) | set(b["libs"])):
        la, lb = a["libs"].get(name), b["libs"].get(name)
        if la is None:
            out["only_in_b"].append(name)
            continue
        if lb is None:
            out["only_in_a"].append(name)
            continue
        ea, eb = set(la["exports"]), set(lb["exports"])
        if ea != eb or la["current"] != lb["current"]:
            out["symbols"][name] = {"current": [la["current"], lb["current"]],
                                    "only_in_a": sorted(ea - eb), "only_in_b": sorted(eb - ea)}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    a = sub.add_parser("installer")
    a.add_argument("file")
    a.add_argument("--os", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--tmp", help="folder for temporary files (needs about 6 GB free)")
    b = sub.add_parser("root")
    b.add_argument("dirs", nargs="+")
    b.add_argument("--os", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--label", default="")
    c = sub.add_parser("diff")
    c.add_argument("a")
    c.add_argument("b")
    args = ap.parse_args()
    if args.mode == "installer":
        db = DB(args.os, {"kind": "installer", "file": os.path.basename(args.file)})
        build_from_installer(db, args.file, args.tmp)
        if not db.libs:
            sys.exit("no libraries found in %s" % args.file)
        db.write(args.out)
    elif args.mode == "root":
        db = DB(args.os, {"kind": "root", "label": args.label or "directory"})
        build_from_roots(db, args.dirs)
        if not db.libs:
            sys.exit("no libraries found under %s" % " ".join(args.dirs))
        db.write(args.out)
    else:
        json.dump(diff(args.a, args.b), sys.stdout, indent=1)
        print()


if __name__ == "__main__":
    main()
