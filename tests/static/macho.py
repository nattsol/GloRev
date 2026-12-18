"""Minimal Mach-O reader for compatibility checks. Pure Python 3, no dependencies.

Reads what an old dyld looks at when it loads a file:
  - fat (universal) and thin files, 32- and 64-bit; callers pick a slice by CPU
  - load commands: linked dylibs (strong, weak, re-export, upward, lazy) with their
    compatibility versions, the dylib's own id, rpaths, minimum OS, entry point kind
  - imports with their library ordinal and weak flag, from dyld's bind opcodes
    (classic LC_DYLD_INFO), from the chained-fixups import table, or from the
    symbol table when neither exists
  - exports: the export trie (including re-exported names) or, failing that,
    the symbol table's external definitions

Nothing here executes or loads the file; it only parses bytes.
"""
import struct

CPU_X86_64 = 0x01000007
CPU_I386 = 7
CPU_ARM64 = 0x0100000C
CPU_NAMES = {CPU_X86_64: "x86_64", CPU_I386: "i386", CPU_ARM64: "arm64"}

MH_EXECUTE, MH_DYLIB, MH_DYLINKER, MH_BUNDLE, MH_DYLIB_STUB = 2, 6, 7, 8, 9
FILETYPES = {1: "object", 2: "execute", 6: "dylib", 7: "dylinker", 8: "bundle",
             9: "dylib_stub", 10: "dsym", 11: "kext"}
MH_TWOLEVEL = 0x80

LC_REQ_DYLD = 0x80000000
LC = {
    0x1: "LC_SEGMENT", 0x2: "LC_SYMTAB", 0x4: "LC_THREAD", 0x5: "LC_UNIXTHREAD",
    0xB: "LC_DYSYMTAB", 0xC: "LC_LOAD_DYLIB", 0xD: "LC_ID_DYLIB", 0xE: "LC_LOAD_DYLINKER",
    0xF: "LC_ID_DYLINKER", 0x10: "LC_PREBOUND_DYLIB", 0x11: "LC_ROUTINES", 0x12: "LC_SUB_FRAMEWORK",
    0x13: "LC_SUB_UMBRELLA", 0x14: "LC_SUB_CLIENT", 0x15: "LC_SUB_LIBRARY",
    0x16: "LC_TWOLEVEL_HINTS", 0x17: "LC_PREBIND_CKSUM", 0x80000018: "LC_LOAD_WEAK_DYLIB",
    0x19: "LC_SEGMENT_64", 0x1A: "LC_ROUTINES_64", 0x1B: "LC_UUID", 0x8000001C: "LC_RPATH",
    0x1D: "LC_CODE_SIGNATURE", 0x1E: "LC_SEGMENT_SPLIT_INFO", 0x8000001F: "LC_REEXPORT_DYLIB",
    0x20: "LC_LAZY_LOAD_DYLIB", 0x21: "LC_ENCRYPTION_INFO", 0x22: "LC_DYLD_INFO",
    0x80000022: "LC_DYLD_INFO_ONLY", 0x80000023: "LC_LOAD_UPWARD_DYLIB",
    0x24: "LC_VERSION_MIN_MACOSX", 0x25: "LC_VERSION_MIN_IPHONEOS", 0x26: "LC_FUNCTION_STARTS",
    0x27: "LC_DYLD_ENVIRONMENT", 0x80000028: "LC_MAIN", 0x29: "LC_DATA_IN_CODE",
    0x2A: "LC_SOURCE_VERSION", 0x2B: "LC_DYLIB_CODE_SIGN_DRS", 0x2C: "LC_ENCRYPTION_INFO_64",
    0x2D: "LC_LINKER_OPTION", 0x2E: "LC_LINKER_OPTIMIZATION_HINT", 0x2F: "LC_VERSION_MIN_TVOS",
    0x30: "LC_VERSION_MIN_WATCHOS", 0x31: "LC_NOTE", 0x32: "LC_BUILD_VERSION",
    0x80000033: "LC_DYLD_EXPORTS_TRIE", 0x80000034: "LC_DYLD_CHAINED_FIXUPS",
    0x80000035: "LC_FILESET_ENTRY", 0x36: "LC_ATOM_INFO",
}
DYLIB_KINDS = {0xC: "load", 0x80000018: "weak", 0x8000001F: "reexport",
               0x80000023: "upward", 0x20: "lazy"}

# Special library ordinals (signed) used in bind info and chained fixups.
ORD_SELF, ORD_MAIN, ORD_FLAT, ORD_WEAK_LOOKUP = 0, -1, -2, -3

EXPORT_REEXPORT, EXPORT_STUB_AND_RESOLVER, EXPORT_WEAK = 0x08, 0x10, 0x04


def ver(v):
    """Decode a packed X.Y.Z version (X<<16 | Y<<8 | Z)."""
    return "%d.%d.%d" % (v >> 16, (v >> 8) & 0xFF, v & 0xFF)


def ver_tuple(s):
    parts = [int(x) for x in str(s).split(".") if x != ""]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def is_macho_bytes(head):
    if len(head) < 8:
        return False
    if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return True
    if head[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        # Java class files share the fat magic; a fat header has a small arch count.
        n = struct.unpack(">I", head[4:8])[0]
        return 0 < n < 20
    return False


def is_macho(path):
    try:
        with open(path, "rb") as f:
            return is_macho_bytes(f.read(8))
    except OSError:
        return False


def slices(data):
    """Return [(cputype, offset, size)] for a fat or thin file."""
    magic = data[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        is64 = magic == b"\xca\xfe\xba\xbf"
        n = struct.unpack_from(">I", data, 4)[0]
        out, off = [], 8
        for _ in range(n):
            if is64:
                cpu, sub, o, sz, al, _r = struct.unpack_from(">iiQQII", data, off)
                off += 32
            else:
                cpu, sub, o, sz, al = struct.unpack_from(">iiIII", data, off)
                off += 20
            out.append((cpu & 0xFFFFFFFF, o, sz))
        return out
    if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        cpu = struct.unpack_from("<I", data, 4)[0]
        return [(cpu, 0, len(data))]
    raise ValueError("not a Mach-O file")


def uleb(buf, i):
    result = shift = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return result, i


def sleb(buf, i):
    result = shift = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            if b & 0x40:
                result -= 1 << shift
            return result, i


def cstr(buf, i):
    j = buf.index(b"\0", i)
    return buf[i:j].decode("utf-8", "replace"), j + 1


class MachO:
    """One architecture slice of a Mach-O file."""

    def __init__(self, data, offset=0, size=None):
        self.data = data
        self.base = offset
        self.size = size if size is not None else len(data) - offset
        magic = data[offset:offset + 4]
        if magic == b"\xcf\xfa\xed\xfe":
            self.is64 = True
            hdr = struct.unpack_from("<IiiIIIII", data, offset)
            hsize = 32
        elif magic == b"\xce\xfa\xed\xfe":
            self.is64 = False
            hdr = struct.unpack_from("<IiiIIII", data, offset)
            hsize = 28
        else:
            raise ValueError("not a thin Mach-O slice")
        _, cpu, _sub, self.filetype, ncmds, _sz, self.flags = hdr[:7]
        self.cpu = cpu & 0xFFFFFFFF
        self.arch = CPU_NAMES.get(self.cpu, hex(self.cpu))
        self.load_commands = []   # (cmd, name)
        self.dylibs = []          # dicts: kind, name, current, compat (in ordinal order)
        self.id = None            # dict: name, current, compat
        self.rpaths = []
        self.min_os = None        # "X.Y.Z" from LC_VERSION_MIN_MACOSX or LC_BUILD_VERSION
        self.sdk = None
        self.platform = None
        self.entry = None         # "LC_MAIN" | "LC_UNIXTHREAD" | None
        self.symtab = None
        self.dyld_info = None     # (rebase, bind, weak_bind, lazy_bind, export) as (off, size)
        self.exports_trie = None  # (off, size)
        self.chained_fixups = None
        self.segments = []
        off = offset + hsize
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", data, off)
            name = LC.get(cmd, "0x%x" % cmd)
            self.load_commands.append((cmd, name))
            if cmd in DYLIB_KINDS or cmd == 0xD:
                stroff, _ts, cur, compat = struct.unpack_from("<IIII", data, off + 8)
                dname, _ = cstr(data, off + stroff)
                rec = {"name": dname, "current": ver(cur), "compat": ver(compat)}
                if cmd == 0xD:
                    self.id = rec
                else:
                    rec["kind"] = DYLIB_KINDS[cmd]
                    self.dylibs.append(rec)
            elif cmd == 0x8000001C:
                (stroff,) = struct.unpack_from("<I", data, off + 8)
                self.rpaths.append(cstr(data, off + stroff)[0])
            elif cmd == 0x24:
                v, s = struct.unpack_from("<II", data, off + 8)
                self.min_os, self.sdk, self.platform = ver(v), ver(s), 1
            elif cmd == 0x32:
                plat, minos, sdk = struct.unpack_from("<III", data, off + 8)
                self.platform = plat
                if plat == 1:  # PLATFORM_MACOS
                    self.min_os, self.sdk = ver(minos), ver(sdk)
            elif cmd == 0x80000028:
                self.entry = "LC_MAIN"
            elif cmd in (0x5, 0x4):
                self.entry = self.entry or "LC_UNIXTHREAD"
            elif cmd == 0x2:
                self.symtab = struct.unpack_from("<IIII", data, off + 8)
            elif cmd in (0x22, 0x80000022):
                v = struct.unpack_from("<10I", data, off + 8)
                self.dyld_info = [(v[i], v[i + 1]) for i in range(0, 10, 2)]
            elif cmd == 0x80000033:
                self.exports_trie = struct.unpack_from("<II", data, off + 8)
            elif cmd == 0x80000034:
                self.chained_fixups = struct.unpack_from("<II", data, off + 8)
            elif cmd in (0x19, 0x1):
                segname = data[off + 8:off + 24].split(b"\0")[0].decode("ascii", "replace")
                if cmd == 0x19:
                    vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, flags = \
                        struct.unpack_from("<QQQQiiII", data, off + 24)
                    sect_off, sect_size = off + 72, 80
                else:
                    vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, flags = \
                        struct.unpack_from("<IIIIiiII", data, off + 24)
                    sect_off, sect_size = off + 56, 68
                sects = []
                for k in range(nsects):
                    so = sect_off + k * sect_size
                    sname = data[so:so + 16].split(b"\0")[0].decode("ascii", "replace")
                    if cmd == 0x19:
                        addr, ssize, foff = struct.unpack_from("<QQI", data, so + 32)
                    else:
                        addr, ssize, foff = struct.unpack_from("<III", data, so + 32)
                    sects.append((sname, addr, ssize, foff))
                self.segments.append({"name": segname, "vmaddr": vmaddr, "vmsize": vmsize,
                                      "fileoff": fileoff, "filesize": filesize, "sections": sects})
            off += cmdsize

    # ---- helpers -------------------------------------------------------
    def _blob(self, off, size):
        return self.data[self.base + off:self.base + off + size]

    def required_unknown_commands(self):
        """Load commands with the 'required by dyld' bit, by name."""
        return [n for c, n in self.load_commands if c & LC_REQ_DYLD]

    def two_level(self):
        return bool(self.flags & MH_TWOLEVEL)

    # ---- symbol table --------------------------------------------------
    def _nlists(self):
        if not self.symtab:
            return
        symoff, nsyms, stroff, strsize = self.symtab
        strtab = self._blob(stroff, strsize)
        fmt, step = ("<IBBHQ", 16) if self.is64 else ("<IBBHI", 12)
        base = self.base + symoff
        for k in range(nsyms):
            strx, ntype, nsect, ndesc, nvalue = struct.unpack_from(fmt, self.data, base + k * step)
            if ntype & 0xE0:  # debugging (stab) entry
                continue
            end = strtab.find(b"\0", strx)
            name = strtab[strx:end].decode("utf-8", "replace")
            yield name, ntype, nsect, ndesc, nvalue

    def symtab_undefined(self):
        """[(symbol, ordinal, weak)] from undefined external symbol-table entries."""
        out = []
        for name, ntype, _s, ndesc, nvalue in self._nlists():
            if (ntype & 0x0E) == 0 and (ntype & 0x01):
                if nvalue != 0:
                    continue  # common symbol, defined at load
                o = (ndesc >> 8) & 0xFF
                ordinal = {0: ORD_SELF, 0xFE: ORD_MAIN, 0xFF: ORD_FLAT}.get(o, o)
                out.append((name, ordinal, bool(ndesc & 0x40)))
        return out

    def symtab_exports(self):
        out = set()
        for name, ntype, _s, _d, _v in self._nlists():
            if (ntype & 0x01) and not (ntype & 0x10) and (ntype & 0x0E) != 0:
                out.add(name)
        return out

    # ---- imports -------------------------------------------------------
    def _parse_bind(self, buf, lazy):
        out = []
        i, n = 0, len(buf)
        ordinal, sym, flags = 0, None, 0
        ptr = 8 if self.is64 else 4
        while i < n:
            b = buf[i]
            i += 1
            op, imm = b & 0xF0, b & 0x0F
            if op == 0x00:
                if not lazy:
                    break
            elif op == 0x10:
                ordinal = imm
            elif op == 0x20:
                ordinal, i = uleb(buf, i)
            elif op == 0x30:
                ordinal = 0 if imm == 0 else imm - 16
            elif op == 0x40:
                sym, i = cstr(buf, i)
                flags = imm
            elif op == 0x50:
                pass
            elif op == 0x60:
                _, i = sleb(buf, i)
            elif op == 0x70:
                _, i = uleb(buf, i)
            elif op == 0x80:
                _, i = uleb(buf, i)
            elif op == 0x90:
                out.append((sym, ordinal, bool(flags & 0x1)))
            elif op == 0xA0:
                out.append((sym, ordinal, bool(flags & 0x1)))
                _, i = uleb(buf, i)
            elif op == 0xB0:
                out.append((sym, ordinal, bool(flags & 0x1)))
            elif op == 0xC0:
                _, i = uleb(buf, i)
                _, i = uleb(buf, i)
                out.append((sym, ordinal, bool(flags & 0x1)))
            elif op == 0xD0:
                if imm == 0x00:
                    _, i = uleb(buf, i)
                # imm 0x01 (apply) carries no operand
                self.threaded_binds = True
            else:
                raise ValueError("unknown bind opcode 0x%x" % b)
        return out

    def _parse_chained_imports(self):
        off, size = self.chained_fixups
        buf = self._blob(off, size)
        (_ver, _starts, imp_off, sym_off, count, imp_fmt, sym_fmt) = struct.unpack_from("<7I", buf, 0)
        if sym_fmt != 0:
            raise ValueError("compressed chained-fixup symbol names are not supported")
        out = []
        for k in range(count):
            if imp_fmt == 1:
                (v,) = struct.unpack_from("<I", buf, imp_off + 4 * k)
                lib, weak, name_off = v & 0xFF, (v >> 8) & 1, v >> 9
                lib = lib - 256 if lib > 0xF0 else lib
            elif imp_fmt == 2:
                (v, _add) = struct.unpack_from("<Ii", buf, imp_off + 8 * k)
                lib, weak, name_off = v & 0xFF, (v >> 8) & 1, v >> 9
                lib = lib - 256 if lib > 0xF0 else lib
            elif imp_fmt == 3:
                (v, _add) = struct.unpack_from("<QQ", buf, imp_off + 16 * k)
                lib, weak, name_off = v & 0xFFFF, (v >> 16) & 1, v >> 32
                lib = lib - 65536 if lib > 0xFFF0 else lib
            else:
                raise ValueError("unknown chained import format %d" % imp_fmt)
            name, _ = cstr(buf, sym_off + name_off)
            out.append((name, lib, bool(weak)))
        return out

    def imports(self):
        """Every symbol dyld binds: [(symbol, ordinal, weak)], with the source used.

        ordinal: 1..n index into self.dylibs, or ORD_SELF / ORD_MAIN / ORD_FLAT / ORD_WEAK_LOOKUP.
        Weak-binding entries (C++ coalescing, no library) are left out."""
        self.threaded_binds = False
        if self.chained_fixups:
            return self._parse_chained_imports(), "chained-fixups"
        if self.dyld_info:
            seen = {}
            for idx in (1, 3):  # bind, lazy bind
                off, size = self.dyld_info[idx]
                if size:
                    for sym, o, w in self._parse_bind(self._blob(off, size), lazy=(idx == 3)):
                        key = (sym, o)
                        # a symbol is weak only if every bind of it is weak
                        seen[key] = seen.get(key, True) and w
            return [(s, o, w) for (s, o), w in seen.items()], "bind-opcodes"
        if not self.two_level():
            return [(s, ORD_FLAT, w) for s, _o, w in self.symtab_undefined()], "symtab-flat"
        return self.symtab_undefined(), "symtab"

    def special_ordinals_in_binds(self):
        """Special (negative) library ordinals used anywhere in bind info."""
        found = set()
        if self.chained_fixups:
            for _s, o, _w in self._parse_chained_imports():
                if o < 0:
                    found.add(o)
        elif self.dyld_info:
            for idx in (1, 3):
                off, size = self.dyld_info[idx]
                if size:
                    for _s, o, _w in self._parse_bind(self._blob(off, size), lazy=(idx == 3)):
                        if o < 0:
                            found.add(o)
        return sorted(found)

    # ---- exports -------------------------------------------------------
    def exports(self):
        """(names, reexported) where names is a set of exported symbols and reexported maps
        a name to (library ordinal, imported name) for symbols re-exported by name."""
        trie = None
        if self.exports_trie:
            trie = self._blob(*self.exports_trie)
        elif self.dyld_info and self.dyld_info[4][1]:
            trie = self._blob(*self.dyld_info[4])
        if not trie:
            return self.symtab_exports(), {}
        names, reexp = set(), {}
        stack = [(0, "")]
        visited = set()
        while stack:
            node, prefix = stack.pop()
            if node in visited or node >= len(trie):
                continue
            visited.add(node)
            term, i = uleb(trie, node)
            if term:
                flags, j = uleb(trie, i)
                if flags & EXPORT_REEXPORT:
                    lib, j = uleb(trie, j)
                    imp, j = cstr(trie, j)
                    reexp[prefix] = (lib, imp or prefix)
                names.add(prefix)
            i += term
            nchild = trie[i]
            i += 1
            for _ in range(nchild):
                edge, i = cstr(trie, i)
                child, i = uleb(trie, i)
                stack.append((child, prefix + edge))
        return names, reexp

    # ---- Objective-C ---------------------------------------------------
    def section(self, segname, sectname):
        for seg in self.segments:
            if seg["name"] == segname:
                for s in seg["sections"]:
                    if s[0] == sectname:
                        return s
        return None

    def objc_method_names(self):
        """Selector strings this image carries (its __objc_methname section)."""
        s = self.section("__TEXT", "__objc_methname")
        if not s:
            return set()
        _n, _addr, size, foff = s
        blob = self.data[self.base + foff:self.base + foff + size]
        return {x.decode("utf-8", "replace") for x in blob.split(b"\0") if x}

    def objc_selector_refs(self):
        """Selectors this image sends: strings pointed to by __objc_selrefs (best effort)."""
        refs = self.section("__DATA", "__objc_selrefs") or self.section("__DATA_CONST", "__objc_selrefs")
        mn = self.section("__TEXT", "__objc_methname")
        if not refs or not mn:
            return set()
        _n, _a, size, foff = refs
        step = 8 if self.is64 else 4
        fmt = "<Q" if self.is64 else "<I"
        _mn, mn_addr, mn_size, mn_foff = mn
        out = set()
        for k in range(size // step):
            (p,) = struct.unpack_from(fmt, self.data, self.base + foff + k * step)
            p &= 0x000FFFFFFFFFFFFF  # drop chained-fixup bits if any
            if mn_addr <= p < mn_addr + mn_size:
                o = self.base + mn_foff + (p - mn_addr)
                end = self.data.find(b"\0", o)
                out.add(self.data[o:end].decode("utf-8", "replace"))
        return out


    def vm_to_off(self, addr):
        for seg in self.segments:
            if seg["vmaddr"] <= addr < seg["vmaddr"] + seg["filesize"] and seg["filesize"]:
                return self.base + seg["fileoff"] + (addr - seg["vmaddr"])
        return None

    def _ptr(self, off):
        fmt = "<Q" if self.is64 else "<I"
        (p,) = struct.unpack_from(fmt, self.data, off)
        return p & 0x000FFFFFFFFFFFFF

    def _cstr_at_vm(self, addr):
        o = self.vm_to_off(addr)
        if o is None:
            return None
        end = self.data.find(b"\0", o)
        return self.data[o:end].decode("utf-8", "replace")

    def _method_names(self, list_addr):
        out = []
        o = self.vm_to_off(list_addr) if list_addr else None
        if o is None:
            return out
        entsize_flags, count = struct.unpack_from("<II", self.data, o)
        if count > 100000:
            return out
        if entsize_flags & 0x80000000:  # relative method list
            ent = entsize_flags & 0xFFFC
            for k in range(count):
                eo = o + 8 + k * ent
                (rel,) = struct.unpack_from("<i", self.data, eo)
                # name field points at a selector reference
                ref_vm = None
                for seg in self.segments:
                    if seg["fileoff"] + self.base <= eo < seg["fileoff"] + self.base + seg["filesize"]:
                        ref_vm = seg["vmaddr"] + (eo - self.base - seg["fileoff"]) + rel
                ro = self.vm_to_off(ref_vm) if ref_vm is not None else None
                if ro is not None:
                    s = self._cstr_at_vm(self._ptr(ro))
                    if s:
                        out.append(s)
            return out
        ent = entsize_flags & 0xFFFC
        for k in range(count):
            s = self._cstr_at_vm(self._ptr(o + 8 + k * ent))
            if s:
                out.append(s)
        return out

    def objc_defined_selectors(self):
        """Selectors this image implements: methods of its classes, metaclasses and categories."""
        if not self.is64:
            return set()
        out = set()
        ps = 8

        def ro_methods(cls_addr):
            co = self.vm_to_off(cls_addr) if cls_addr else None
            if co is None:
                return []
            data = self._ptr(co + 4 * ps) & ~0x7
            ro = self.vm_to_off(data) if data else None
            if ro is None:
                return []
            base_methods = self._ptr(ro + 8 + 8 + 2 * ps)  # flags, starts, sizes(+pad), layout, name
            return self._method_names(base_methods)

        cl = self.section("__DATA", "__objc_classlist") or self.section("__DATA_CONST", "__objc_classlist")
        if cl:
            _n, _a, size, foff = cl
            for k in range(size // ps):
                cls = self._ptr(self.base + foff + k * ps)
                out.update(ro_methods(cls))
                co = self.vm_to_off(cls)
                if co is not None:
                    out.update(ro_methods(self._ptr(co)))  # metaclass
        cat = self.section("__DATA", "__objc_catlist") or self.section("__DATA_CONST", "__objc_catlist")
        if cat:
            _n, _a, size, foff = cat
            for k in range(size // ps):
                c = self.vm_to_off(self._ptr(self.base + foff + k * ps))
                if c is None:
                    continue
                out.update(self._method_names(self._ptr(c + 2 * ps)))
                out.update(self._method_names(self._ptr(c + 3 * ps)))
        return out


def open_slice(path, arch="x86_64"):
    """Return MachO for the requested arch of a file, or None if the file has no such slice."""
    with open(path, "rb") as f:
        data = f.read()
    want = {v: k for k, v in CPU_NAMES.items()}[arch]
    for cpu, off, size in slices(data):
        if cpu == want:
            return MachO(data, off, size)
    return None


def archs(path):
    with open(path, "rb") as f:
        head = f.read(4096)
    try:
        # slices() needs the fat header only
        return [CPU_NAMES.get(c, hex(c)) for c, _o, _s in slices(head)]
    except (ValueError, struct.error):
        return []
