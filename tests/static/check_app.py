#!/usr/bin/env python3
"""Will this Mac app load on an older macOS? A static check, no Mac needed.

For every Mach-O file in an app bundle (its Intel slice) and every macOS version asked for,
this models what that version's dynamic loader (dyld) does at launch and when the browser
starts its helper processes, and reports what would stop it:

  minimum-OS      Info.plist LSMinimumSystemVersion (Launch Services refuses to open the app),
                  and each binary's minimum-OS load command (the compiler may have dropped
                  run-time OS checks below that version)
  load-commands   load commands the old dyld cannot read (chained fixups, export trie,
                  LC_MAIN before 10.8), special bind ordinals it rejects
  libraries       every dylib and framework each binary links, strong or weak: is it there on
                  that version, is its version new enough (compatibility version), and for
                  bundled ones, does the path resolve the way dyld resolves it
  symbols         every imported function, variable and Objective-C class: does the library
                  it is bound to (or what that library re-exports) export it on that version
  selectors       (report only, --selectors) Objective-C messages sent whose selector no
                  library of that version and nothing in the app defines

Missing strong things fail. Missing weak things are listed as warnings: the code gets NULL
and must check before use.

The export lists are built by osexports.py from Apple's own installers (see README.md);
they are not part of this repository.

Usage:
  check_app.py APP --os 10.10 [--os 10.11 ...] [--db DIR] [--json OUT] [--selectors]
APP may be a .app folder, a folder holding one, a .zip, a .pkg or a .dmg.
Exit code: 0 when every target passes, 1 when any fails, 2 on a usage or setup error.
"""
import argparse
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import macho  # noqa: E402
from macho import ver_tuple  # noqa: E402
import osexports  # noqa: E402

# First macOS version whose dyld understands each load command that has the
# "required" bit set (older dyld refuses the file with "unknown required load command").
REQUIRED_LC_SINCE = {
    "LC_LOAD_WEAK_DYLIB": "10.2", "LC_RPATH": "10.5", "LC_REEXPORT_DYLIB": "10.5",
    "LC_DYLD_INFO_ONLY": "10.6", "LC_LOAD_UPWARD_DYLIB": "10.7", "LC_MAIN": "10.8",
    # Newer than every version this tool targets; the exact first version does not matter here.
    "LC_DYLD_EXPORTS_TRIE": "11.0", "LC_DYLD_CHAINED_FIXUPS": "11.0", "LC_FILESET_ENTRY": "11.0",
}
SPECIAL_ORDINAL_NAMES = {macho.ORD_MAIN: "main executable", macho.ORD_FLAT: "flat lookup",
                         macho.ORD_WEAK_LOOKUP: "weak lookup (-3)"}

DEFAULT_DB = os.environ.get("OMB_OS_EXPORTS") or os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "omb-tests", "os-exports")


def symbol_kind(sym):
    for p, k in (("_OBJC_CLASS_$_", "objc-class"), ("_OBJC_METACLASS_$_", "objc-metaclass"),
                 ("_OBJC_EHTYPE_$_", "objc-ehtype"), ("_OBJC_IVAR_$_", "objc-ivar")):
        if sym.startswith(p):
            return k
    return "symbol"


# ---- unpacking the input ------------------------------------------------
def find_app(path, workdir):
    """Return the path of the .app to check, unpacking a zip or dmg into workdir."""
    if os.path.isdir(path):
        if path.rstrip("/").endswith(".app"):
            return path
        for root, dirs, _files in os.walk(path):
            for d in sorted(dirs):
                if d.endswith(".app"):
                    return os.path.join(root, d)
        raise SystemExit("no .app found under %s" % path)
    low = path.lower()
    if low.endswith(".zip"):
        subprocess.run(["unzip", "-q", path, "-d", workdir], check=True)
    elif low.endswith(".pkg"):
        if osexports.extract_pkg(path, workdir) == 0:
            raise SystemExit("no files found in the package %s" % path)
    elif low.endswith(".dmg"):
        z = osexports.sevenzip()
        p = subprocess.run([z, "x", "-y", "-o" + workdir, path], capture_output=True, text=True)
        if p.returncode not in (0, 2):  # 2: 7z warns about HFS+ extras it skips
            raise SystemExit("7z could not open %s: %s" % (path, p.stderr[-300:]))
        # 7z may stop at the partition level; open the HFS+ partition it wrote
        for fn in sorted(os.listdir(workdir)):
            if fn.endswith((".hfs", ".hfsx")):
                part = os.path.join(workdir, fn)
                q = subprocess.run([z, "x", "-y", "-o" + workdir, part], capture_output=True, text=True)
                os.remove(part)
                if q.returncode not in (0, 2):
                    raise SystemExit("7z cannot read the %s volume in %s (p7zip 16 has no HFSX support). "
                                     "Use the .pkg of the same release, or mount the .dmg and pass the .app."
                                     % (fn, os.path.basename(path)))
    else:
        raise SystemExit("APP must be a .app folder, a folder, a .zip, a .pkg or a .dmg")
    return find_app(workdir, workdir)


def plist_at(path):
    try:
        with open(path, "rb") as f:
            return plistlib.load(f)
    except Exception:
        return None


# ---- the app's binaries ---------------------------------------------------
class Image:
    def __init__(self, path, app):
        self.path = path
        self.rel = os.path.relpath(path, app)
        self.m = macho.open_slice(path, "x86_64")
        self.archs = macho.archs(path)
        if self.m:
            self.kind = macho.FILETYPES.get(self.m.filetype, str(self.m.filetype))
            self.id = self.m.id["name"] if self.m.id else None
            names, _re = self.m.exports()
            self.own_exports = names
            self.imports, self.import_source = self.m.imports()


class SystemLib:
    def __init__(self, name, rec):
        self.name = name
        self.rec = rec
        self.kind = "system"
        self.rel = name


class Checker:
    def __init__(self, app, db, helper_library_path=True, selectors=False):
        self.app = os.path.abspath(app)
        self.db = db
        self.helper_library_path = helper_library_path
        self.want_selectors = selectors
        self.libs = db["libs"]
        self.by_path = {("/" + r["path"]): n for n, r in self.libs.items()}
        self._flat = {}
        self.images = {}
        for root, _dirs, files in os.walk(self.app):
            for fn in files:
                p = os.path.join(root, fn)
                if os.path.islink(p) or not macho.is_macho(p):
                    continue
                self.images[os.path.realpath(p)] = Image(os.path.realpath(p), self.app)
        self.findings = []
        self._keys = set()

    # -- findings
    def add(self, severity, check, image, detail, **extra):
        key = (severity, check, image, extra.get("library"), extra.get("symbol"), extra.get("selector"),
               extra.get("command"), None if extra.get("library") or extra.get("symbol") else detail)
        if key in self._keys:
            return
        self._keys.add(key)
        f = {"severity": severity, "check": check, "image": image, "detail": detail}
        f.update(extra)
        self.findings.append(f)

    # -- system library exports, following re-exports
    def system_flat(self, name, seen=None):
        if name in self._flat:
            return self._flat[name]
        seen = seen or set()
        if name in seen:
            return set()
        seen.add(name)
        rec = self.libs.get(name)
        if rec is None:
            return set()
        out = set(rec["exports"])
        for r in rec.get("reexports", []):
            out |= self.system_flat(r, seen)
        self._flat[name] = out
        return out

    def lookup_system(self, path):
        for p in (path, self.os_realpath(path)):
            if p in self.libs:
                return p
            if p in self.by_path:
                return self.by_path[p]
        return None

    def os_realpath(self, path):
        """Resolve symlinks the target system has in its library folders."""
        aliases = self.db.get("aliases") or {}
        parts = [x for x in path.split("/") if x]
        for _ in range(40):
            changed = False
            for i in range(1, len(parts) + 1):
                prefix = "/" + "/".join(parts[:i])
                tgt = aliases.get(prefix)
                if tgt is None:
                    continue
                base = tgt if tgt.startswith("/") else os.path.join("/" + "/".join(parts[:i - 1]), tgt)
                parts = [x for x in os.path.normpath(base).split("/") if x] + parts[i:]
                changed = True
                break
            if not changed:
                break
        return "/" + "/".join(parts)

    # -- path resolution, the way dyld 10.x does it
    def expand(self, path, loader, exe):
        for prefix, base in (("@executable_path", exe), ("@loader_path", loader)):
            if path == prefix or path.startswith(prefix + "/"):
                return [os.path.join(os.path.dirname(base.path), path[len(prefix):].lstrip("/"))]
        return [path]

    def to_local(self, p):
        """Map a path to a file in the bundle (an Image) or to a system library name."""
        p = os.path.normpath(p)
        if p.startswith(self.app + os.sep) or p == self.app:
            rp = os.path.realpath(p)
            img = self.images.get(rp)
            return ("bundle", img) if img and img.m else None
        name = self.lookup_system(p)
        return ("system", name) if name else None

    def resolve(self, dep, loader, exe, rpath_stack, env_dirs, loaded):
        name = dep["name"]
        tried = []
        leaf = os.path.basename(name)
        for d in env_dirs:  # DYLD_LIBRARY_PATH is searched first, by leaf name
            c = os.path.join(d, leaf)
            tried.append(c)
            r = self.to_local(c)
            if r:
                return r + ("DYLD_LIBRARY_PATH",)
        if name.startswith("@rpath/"):
            rest = name[7:]
            for img in loaded:  # dyld matches @rpath/... against loaded install names
                if getattr(img, "id", None) == name:
                    return ("bundle", img, "already loaded")
            for owner, rp in rpath_stack:
                for base in self.expand(rp, owner, exe):
                    c = os.path.join(base, rest)
                    tried.append(c)
                    r = self.to_local(c)
                    if r:
                        return r + ("@rpath via %s" % owner.rel,)
        else:
            for c in self.expand(name, loader, exe):
                tried.append(c)
                r = self.to_local(c)
                if r:
                    return r + ("path",)
        # dyld's default fallback: the leaf name in /usr/local/lib, /lib, /usr/lib
        for d in ("/usr/local/lib", "/lib", "/usr/lib"):
            r = self.to_local(os.path.join(d, leaf))
            if r and r[0] == "system":
                return r + ("fallback /usr/lib",)
        return ("missing", [os.path.relpath(t, self.app) if t.startswith(self.app) else t for t in tried])

    # -- one process: an executable and everything dyld loads for it
    def process(self, exe, env_dirs, extra_roots=()):
        loaded = [exe]
        res = {}  # (image path, ordinal) -> resolution
        queue = [(exe, [(exe, rp) for rp in exe.m.rpaths])]
        queue += [(r, [(exe, rp) for rp in exe.m.rpaths] + [(r, rp) for rp in r.m.rpaths]) for r in extra_roots]
        for r in extra_roots:
            loaded.append(r)
        seen = {exe.path} | {r.path for r in extra_roots}
        while queue:
            img, stack = queue.pop(0)
            stack = stack + [(img, rp) for rp in img.m.rpaths if (img, rp) not in stack]
            for i, dep in enumerate(img.m.dylibs, 1):
                r = self.resolve(dep, img, exe, stack, env_dirs, loaded)
                if env_dirs and r[0] != "missing" and r[2] == "DYLD_LIBRARY_PATH":
                    r2 = self.resolve(dep, img, exe, stack, [], loaded)
                    if r2[0] != "missing":
                        r = r2  # resolves without the environment too
                res[(img.path, i)] = r
                if r[0] == "bundle" and r[1].path not in seen:
                    seen.add(r[1].path)
                    loaded.append(r[1])
                    queue.append((r[1], stack))
        return loaded, res

    def bundle_flat(self, img, res, seen=None):
        seen = seen or set()
        if img.path in seen:
            return set()
        seen.add(img.path)
        out = set(img.own_exports)
        for i, dep in enumerate(img.m.dylibs, 1):
            if dep["kind"] != "reexport":
                continue
            r = res.get((img.path, i))
            if not r or r[0] == "missing":
                continue
            out |= self.bundle_flat(r[1], res, seen) if r[0] == "bundle" else self.system_flat(r[1])
        return out

    def provided(self, r, res):
        if r[0] == "bundle":
            return self.bundle_flat(r[1], res)
        return self.system_flat(r[1])

    # -- the whole check for one target version
    def run(self, target_full):
        t = ver_tuple(target_full)
        tmm = "%d.%d" % t[:2]
        # 1. Info.plist minimum versions
        for root, dirs, _files in os.walk(self.app):
            for d in dirs:
                if d.endswith(".app") or root == self.app:
                    pass
            if os.path.basename(root) == "Contents" and os.path.exists(os.path.join(root, "Info.plist")):
                bundle = os.path.relpath(os.path.dirname(root), self.app) or "."
                pl = plist_at(os.path.join(root, "Info.plist"))
                if pl is None:  # unreadable: its minimum macOS would otherwise go unchecked without a word
                    self.add("fail", "minimum-os", bundle + "/Contents/Info.plist",
                             "Info.plist cannot be read, so the macOS version it requires is unknown")
                    pl = {}
                mins = []
                if "LSMinimumSystemVersion" in pl:
                    mins.append(("LSMinimumSystemVersion", pl["LSMinimumSystemVersion"]))
                by_arch = pl.get("LSMinimumSystemVersionByArchitecture") or {}
                if "x86_64" in by_arch:
                    mins.append(("LSMinimumSystemVersionByArchitecture.x86_64", by_arch["x86_64"]))
                for key, v in mins:
                    if ver_tuple(v) > t:
                        self.add("fail", "minimum-os", bundle + "/Contents/Info.plist",
                                 "%s is %s; macOS %s will refuse to open it" % (key, v, tmm), value=v)
        # 2. each binary on its own (an app with none would otherwise pass every check below)
        if not self.images:
            self.add("fail", "architecture", ".", "no Mach-O files found in the app")
        execs = []
        for img in sorted(self.images.values(), key=lambda i: i.rel):
            if not img.m:
                self.add("fail", "architecture", img.rel, "no Intel (x86_64) code; has %s" % ",".join(img.archs))
                continue
            if img.kind == "execute":
                execs.append(img)
            if img.m.min_os and ver_tuple(img.m.min_os) > t:
                self.add("fail", "minimum-os", img.rel,
                         "built for macOS %s or later (minimum-OS load command); the compiler may have "
                         "removed run-time checks for older versions" % img.m.min_os, value=img.m.min_os)
            for c, n in img.m.load_commands:
                if not c & macho.LC_REQ_DYLD:
                    continue
                since = REQUIRED_LC_SINCE.get(n)
                if since is None or ver_tuple(since) > t:
                    self.add("fail", "load-commands", img.rel,
                             "%s needs a newer dyld (%s); macOS %s refuses the file"
                             % (n, "macOS %s" % since if since else "unknown", tmm), command=n)
            if img.kind == "execute" and img.m.entry == "LC_MAIN" and t < (10, 8, 0):
                pass  # reported by the LC_MAIN rule above
            try:
                specials = img.m.special_ordinals_in_binds()
            except Exception as e:
                specials = []
                self.add("warn", "load-commands", img.rel, "could not read bind info: %s" % e)
            if macho.ORD_WEAK_LOOKUP in specials:
                self.add("fail", "load-commands", img.rel,
                         "binds with the weak-lookup special ordinal (-3), which dyld before macOS 11 rejects")
            if getattr(img.m, "threaded_binds", False):
                self.add("fail", "load-commands", img.rel, "uses threaded binds (arm64e only)")
        # 3. processes: each executable, plus images loaded later by dlopen
        main = self.main_executable(execs)
        macos_dir = os.path.join(self.app, "Contents", "MacOS")
        processes = {}
        execs = sorted(execs, key=lambda e: (e is not main, e.rel))
        for exe in execs:
            helper = exe is not main and os.path.dirname(exe.path) != macos_dir
            env = [macos_dir] if (helper and self.helper_library_path) else []
            processes[exe.rel] = (exe, env) + self.process(exe, env)
        reached = set()
        for exe, env, loaded, res in processes.values():
            reached |= {i.path for i in loaded}
        dl_roots = [i for i in self.images.values() if i.m and i.path not in reached and i.kind != "execute"]
        # dlopen: try each process; keep the first where it resolves fully
        for root in sorted(dl_roots, key=lambda i: i.rel):
            best = None
            for exe, env, loaded, res in processes.values():
                _l2, res2 = self.process_dlopen(exe, env, loaded, res, root)
                miss = [k for k, v in res2.items() if v[0] == "missing" and k[0] == root.path]
                if best is None or len(miss) < best[0]:
                    best = (len(miss), exe, env, _l2, res2)
            if best:
                processes["dlopen " + root.rel] = (best[1], best[2], best[3], best[4])
        # 4. libraries and symbols, per process
        checked = set()
        self.linkage = {}
        for pname, (exe, env, loaded, res) in processes.items():
            for img in loaded:
                key = img.path
                for i, dep in enumerate(img.m.dylibs, 1):
                    r = res.get((img.path, i))
                    if r is None:
                        continue
                    self.linkage.setdefault(img.rel, {})[dep["name"]] = {
                        "kind": dep["kind"], "compat": dep["compat"],
                        "resolved": (r[1].rel if r[0] == "bundle" else r[1]) if r[0] != "missing" else None,
                        "how": r[2] if r[0] != "missing" else "missing"}
                    weak = dep["kind"] == "weak"
                    if r[0] == "missing":
                        if (img.rel, dep["name"]) in checked:
                            continue
                        checked.add((img.rel, dep["name"]))
                        sev = "warn" if weak else "fail"
                        self.add(sev, "libraries", img.rel,
                                 "%s %s not found on macOS %s (in the %s process)"
                                 % ("weak-linked" if weak else "required", dep["name"], tmm, exe.rel),
                                 library=dep["name"], tried=r[1], process=exe.rel)
                    elif r[0] == "system":
                        rec = self.libs[r[1]]
                        if ver_tuple(dep["compat"]) > ver_tuple(rec["current"]):
                            self.add("fail", "libraries", img.rel,
                                     "%s: needs compatibility version %s, macOS %s has %s"
                                     % (dep["name"], dep["compat"], tmm, rec["current"]), library=dep["name"])
                    elif r[2] == "DYLD_LIBRARY_PATH" and not dep["name"].startswith("/"):
                        tag = (img.rel, dep["name"], "env")
                        if tag not in checked:
                            checked.add(tag)
                            self.add("info", "libraries", img.rel,
                                     "%s resolves in the %s process only through the DYLD_LIBRARY_PATH the "
                                     "browser sets for its child processes" % (dep["name"], exe.rel),
                                     library=dep["name"], process=exe.rel)
                if key in checked:
                    continue
                checked.add(key)
                self.check_symbols(img, exe, loaded, res, tmm)
        if self.want_selectors:
            self.check_selectors(tmm)
        fails = [f for f in self.findings if f["severity"] == "fail"]
        return {
            "target": target_full,
            "verdict": "fail" if fails else "pass",
            "counts": {s: sum(1 for f in self.findings if f["severity"] == s) for s in ("fail", "warn", "info")},
            "processes": {k: {"executable": v[0].rel,
                              "env_DYLD_LIBRARY_PATH": [os.path.relpath(d, self.app) for d in v[1]],
                              "images": [i.rel for i in v[2]]} for k, v in processes.items()},
            "findings": self.findings,
        }

    def process_dlopen(self, exe, env, loaded, res, root):
        loaded = list(loaded)
        res = dict(res)
        stack = [(exe, rp) for rp in exe.m.rpaths]
        queue = [(root, stack)]
        loaded.append(root)
        seen = {i.path for i in loaded}
        while queue:
            img, st = queue.pop(0)
            st = st + [(img, rp) for rp in img.m.rpaths]
            for i, dep in enumerate(img.m.dylibs, 1):
                r = None
                for li in loaded:  # dlopen matches already-loaded images by install name
                    if getattr(li, "id", None) == dep["name"] and li is not img:
                        r = ("bundle", li, "already loaded")
                        break
                if r is None:
                    r = self.resolve(dep, img, exe, st, env, loaded)
                    if env and r[0] != "missing" and r[2] == "DYLD_LIBRARY_PATH":
                        r2 = self.resolve(dep, img, exe, st, [], loaded)
                        if r2[0] != "missing":
                            r = r2
                res[(img.path, i)] = r
                if r[0] == "bundle" and r[1].path not in seen:
                    seen.add(r[1].path)
                    loaded.append(r[1])
                    queue.append((r[1], st))
        return loaded, res

    def main_executable(self, execs):
        pl = plist_at(os.path.join(self.app, "Contents", "Info.plist")) or {}
        name = pl.get("CFBundleExecutable")
        for e in execs:
            if name and e.rel == os.path.join("Contents", "MacOS", name):
                return e
        return execs[0] if execs else None

    def check_symbols(self, img, exe, loaded, res, tmm):
        cache = {}
        missing, weak_missing = {}, {}
        for sym, ordinal, weak in img.imports:
            if ordinal >= 1:
                if ordinal > len(img.m.dylibs):
                    self.add("fail", "symbols", img.rel, "%s bound to library #%d, which does not exist"
                             % (sym, ordinal))
                    continue
                dep = img.m.dylibs[ordinal - 1]
                r = res.get((img.path, ordinal))
                if r is None or r[0] == "missing":
                    continue  # reported under libraries
                if ordinal not in cache:
                    cache[ordinal] = self.provided(r, res)
                if sym in cache[ordinal]:
                    continue
                lib = dep["name"]
            elif ordinal == macho.ORD_SELF:
                continue
            elif ordinal == macho.ORD_MAIN:
                if sym in exe.own_exports:
                    continue
                lib = "(main executable)"
            elif ordinal == macho.ORD_FLAT:
                if "flat" not in cache:
                    s = set()
                    for li in loaded:
                        s |= li.own_exports
                    for (p, i), r in res.items():
                        if r[0] == "system":
                            s |= self.system_flat(r[1])
                    cache["flat"] = s
                if sym in cache["flat"]:
                    continue
                lib = "(flat lookup)"
            else:
                continue  # reported under load-commands
            (weak_missing if weak else missing).setdefault(lib, []).append(sym)
        for lib, syms in sorted(missing.items()):
            for s in sorted(syms):
                self.add("fail", "symbols", img.rel, "%s from %s is not on macOS %s" % (s, lib, tmm),
                         symbol=s, library=lib, kind=symbol_kind(s))
        for lib, syms in sorted(weak_missing.items()):
            for s in sorted(syms):
                self.add("warn", "symbols", img.rel, "%s from %s (weak) is not on macOS %s: NULL at run time"
                         % (s, lib, tmm), symbol=s, library=lib, kind=symbol_kind(s), weak=True)

    def check_selectors(self, tmm):
        known = set(self.db.get("selectors", []))
        if not known:
            self.add("info", "selectors", ".", "no selector list for macOS %s (its libraries keep selector names "
                     "where this tool does not read them); selector report skipped" % tmm)
            return
        for img in self.images.values():
            if img.m:
                known |= img.m.objc_defined_selectors()
        for img in sorted(self.images.values(), key=lambda i: i.rel):
            if not img.m:
                continue
            unknown = sorted(s for s in img.m.objc_selector_refs() if s not in known)
            for s in unknown:
                self.add("info", "selectors", img.rel,
                         "sends -%s, which no library of macOS %s defines (safe only behind a "
                         "respondsToSelector: or version check)" % (s, tmm), selector=s)


def summarize(result, out=sys.stdout):
    print("%s %s (%s)" % (result["app"]["name"], result["app"].get("version", ""), result["app"].get("bundle_id", "")),
          file=out)
    for tgt in result["targets"]:
        c = tgt["counts"]
        print("  macOS %-8s %s   fail %d, warn %d, info %d" % (tgt["target"], tgt["verdict"].upper(),
                                                             c["fail"], c["warn"], c["info"]), file=out)
        by = {}
        for f in tgt["findings"]:
            if f["severity"] != "fail":
                continue
            k = (f["check"], f.get("library") or "")
            by.setdefault(k, []).append(f)
        for (check, lib), fs in sorted(by.items()):
            if check == "libraries" and lib:
                imgs = sorted({f["image"].split("/")[-1] for f in fs})
                print("    %-13s %s missing (linked by %s)" % (check, lib, ", ".join(imgs)), file=out)
            elif check == "symbols":
                syms = sorted({f["symbol"] for f in fs})
                imgs = sorted({f["image"].split("/")[-1] for f in fs})
                print("    %-13s %s: %d missing (%s%s) in %s" % (check, lib, len(syms), ", ".join(syms[:6]),
                                                                ", ..." if len(syms) > 6 else "", ", ".join(imgs)),
                      file=out)
            else:
                for f in fs[:8]:
                    print("    %-13s %s: %s" % (check, f["image"], f["detail"]), file=out)
                if len(fs) > 8:
                    print("    %-13s ... %d more" % (check, len(fs) - 8), file=out)
    print("verdict: %s" % result["verdict"].upper(), file=out)


def markdown(result):
    out = ["# %s %s: static check" % (result["app"]["name"], result["app"].get("version") or ""), ""]
    for tgt in result["targets"]:
        c = tgt["counts"]
        out += ["## macOS %s: %s (fail %d, warn %d)" % (tgt["target"], tgt["verdict"].upper(), c["fail"], c["warn"]), ""]
        for sev, title in (("fail", "Failures"), ("warn", "Warnings (weak: NULL at run time unless checked)")):
            rows = {}
            for f in tgt["findings"]:
                if f["severity"] != sev:
                    continue
                key = (f["check"], f.get("library") or f.get("command") or "")
                rows.setdefault(key, {"items": set(), "images": set(), "details": set()})
                rows[key]["images"].add(f["image"].split("/")[-1])
                if f.get("symbol"):
                    rows[key]["items"].add(f["symbol"])
                else:
                    rows[key]["details"].add(f["detail"])
            if not rows:
                continue
            out += ["### " + title, "", "| Check | Library or command | What | In |", "|:--|:--|:--|:--|"]
            for (check, lib), r in sorted(rows.items()):
                what = "<br>".join(sorted(r["items"])) if r["items"] else "<br>".join(sorted(r["details"]))
                out.append("| %s | %s | %s | %s |" % (check, lib.replace("|", "\\|"), what.replace("|", "\\|"),
                                                    "<br>".join(sorted(r["images"]))))
            out.append("")
    return "\n".join(out) + "\n"


def db_file(db_dir, target):
    t = ver_tuple(target)
    return os.path.join(db_dir, "macos-%d.%d.json.gz" % t[:2])


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app")
    ap.add_argument("--os", action="append", required=True, help="target macOS version, e.g. 10.10 (repeatable)")
    ap.add_argument("--db", default=DEFAULT_DB, help="folder of macos-X.Y.json.gz export lists (default %(default)s)")
    ap.add_argument("--json", help="write the full record here")
    ap.add_argument("--markdown", help="write failures and warnings grouped by library, as a Markdown table")
    ap.add_argument("--selectors", action="store_true", help="also list Objective-C selectors unknown to the target")
    ap.add_argument("--no-helper-library-path", action="store_true",
                    help="do not assume the browser sets DYLD_LIBRARY_PATH=Contents/MacOS for helper processes")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="check-app-") as td:
        app = find_app(args.app, td)
        info = plist_at(os.path.join(app, "Contents", "Info.plist")) or {}
        result = {"tool": "check_app", "format": 1,
                  "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "input": {"name": os.path.basename(args.app),
                            "sha256": sha256(args.app) if os.path.isfile(args.app) else None},
                  "app": {"name": os.path.basename(app), "bundle_id": info.get("CFBundleIdentifier"),
                          "version": info.get("CFBundleShortVersionString")},
                  "assumptions": {"helper_DYLD_LIBRARY_PATH": not args.no_helper_library_path},
                  "targets": []}
        for target in args.os:
            path = db_file(args.db, target)
            if not os.path.exists(path):
                print("No export list for macOS %s at %s.\nBuild it once with: tests/static/fetch_os.py %s"
                      % (target, path, target), file=sys.stderr)
                sys.exit(2)
            db = osexports.load_db(path)
            chk = Checker(app, db, helper_library_path=not args.no_helper_library_path, selectors=args.selectors)
            res = chk.run(db["os"])
            res["export_list"] = {"os": db["os"], "source": db["source"], "libraries": db.get("libraries")}
            res["linkage"] = chk.linkage
            result["targets"].append(res)
            if "binaries" not in result:
                result["binaries"] = {i.rel: {"archs": i.archs, "kind": getattr(i, "kind", None),
                                              "min_os": i.m.min_os if i.m else None,
                                              "sdk": i.m.sdk if i.m else None,
                                              "imports": len(i.imports) if i.m else 0,
                                              "import_source": getattr(i, "import_source", None)}
                                      for i in chk.images.values()}
        result["verdict"] = "fail" if any(t["verdict"] == "fail" for t in result["targets"]) else "pass"
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=1, sort_keys=True)
    if args.markdown:
        with open(args.markdown, "w") as f:
            f.write(markdown(result))
    if not args.quiet:
        summarize(result)
    sys.exit(0 if result["verdict"] == "pass" else 1)


if __name__ == "__main__":
    main()
