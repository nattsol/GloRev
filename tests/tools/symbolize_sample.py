#!/usr/bin/env python3
"""Name the unnamed frames in a macOS `sample` report from unstripped binaries.

`sample` on a stripped build prints frames as "??? (in XUL)  load address 0x1140e1000 + 0x60bc9f0". Given the
same build's unstripped images, this rewrites them as "function (in XUL) + offset".

    symbolize_sample.py SAMPLE.txt --image XUL=/path/to/unstripped/XUL [--image omb=/path/omb ...]
                        [--thread main] [--symbolizer llvm-symbolizer] [--out NAMED.txt]

--thread keeps only threads whose header contains the text (for example "main-thread" or "AudioIPC").
The offset printed by `sample` is from the image's load address, so the address looked up is the image's
__TEXT vmaddr plus that offset (0 for most dylibs, 0x100000000 for executables).
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static"))
import macho  # noqa: E402

FRAME = re.compile(r"\?\?\?  \(in ([^)]+)\)  load address (0x[0-9a-f]+) \+ (0x[0-9a-f]+)")


def text_vmaddr(path):
    m = macho.open_slice(path, "x86_64")
    for seg in m.segments:
        if seg.get("name") == "__TEXT":
            return seg.get("vmaddr", 0)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sample")
    ap.add_argument("--image", action="append", default=[], metavar="NAME=PATH")
    ap.add_argument("--thread", help="keep only threads whose header line contains this text")
    ap.add_argument("--symbolizer", default="llvm-symbolizer")
    ap.add_argument("--out")
    args = ap.parse_args()
    images = dict(i.split("=", 1) for i in args.image)
    base = {}
    for name, path in images.items():
        try:
            base[name] = text_vmaddr(path)
        except Exception:
            base[name] = 0

    for name, path in images.items():
        try:
            symtab = macho.open_slice(path, "x86_64").symtab
            nsyms = symtab[1] if isinstance(symtab, tuple) and len(symtab) > 1 else None
        except Exception:
            nsyms = None
        if nsyms is not None and nsyms < 5000:
            print("warning: %s has only %d symbols (stripped?): names are the nearest exported symbol and "
                  "usually wrong" % (name, nsyms), file=sys.stderr)

    lines = open(args.sample, errors="replace").read().split("\n")
    want = {}
    for line in lines:
        m = FRAME.search(line)
        if m and m.group(1) in images:
            want.setdefault(m.group(1), set()).add(int(m.group(3), 16))
    names = {}
    for img, offs in want.items():
        offs = sorted(offs)
        query = "\n".join(hex(base[img] + o) for o in offs) + "\n"
        p = subprocess.run([args.symbolizer, "--obj=" + images[img], "--functions=linkage", "--demangle",
                            "--inlining=false", "--output-style=GNU"], input=query, capture_output=True, text=True)
        out = [l for l in p.stdout.split("\n")]
        # GNU style: two lines per address (function, file:line)
        for i, o in enumerate(offs):
            fn = out[2 * i] if 2 * i < len(out) else "??"
            loc = out[2 * i + 1] if 2 * i + 1 < len(out) else ""
            names[(img, o)] = fn + ("" if loc.startswith("??") or not loc else "  " + loc)

    keep = args.thread is None
    result = []
    for line in lines:
        if re.match(r"\s+\d+ Thread_\d+", line):
            keep = args.thread is None or args.thread in line
        if not keep and args.thread is not None and not line.startswith(("Call graph", "Process", "Path")):
            continue
        m = FRAME.search(line)
        if m and (m.group(1), int(m.group(3), 16)) in names:
            line = line[:m.start()] + "%s  (in %s) + %s" % (names[(m.group(1), int(m.group(3), 16))], m.group(1),
                                                            m.group(3)) + line[m.end():]
        result.append(line)
    text = "\n".join(result)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
