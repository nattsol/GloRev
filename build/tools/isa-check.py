#!/usr/bin/env python3
"""Check that the Rust standard library's code in a Mach-O binary stays within the Core 2 (Merom) instruction set:
SSE2, SSE3 and SSSE3, nothing newer. The first Intel Macs that run OS X 10.9 to 10.11 (Core 2 "Merom" CPUs) stop with
an illegal-instruction crash on anything newer. Gecko's own code chooses newer instructions at run time after asking
the CPU; Rust's prebuilt standard library for x86_64-apple-darwin is compiled for Penryn (SSE4.1) and does not ask.
Run on an unstripped binary (the build's obj dir), since stripped binaries have no function names.
usage: isa-check.py <binary or object> ...   (llvm-objdump from PATH; exit 1 when a standard-library function uses newer instructions)"""
import re, subprocess, sys, collections

NEWER = re.compile(r'^\s*[0-9a-f]+:\s+(pblendw|pblendvb|blendps|blendpd|blendvps|blendvpd|dpps|dppd|insertps|extractps|'
                   r'pextrb|pextrd|pextrq|pinsrb|pinsrd|pinsrq|pmaxsb|pmaxsd|pmaxud|pmaxuw|pminsb|pminsd|pminud|pminuw|'
                   r'pmovsx\w\w|pmovzx\w\w|pmuldq|pmulld|ptest|round[ps][sd]|mpsadbw|phminposuw|packusdw|pcmpeqq|movntdqa|'
                   r'pcmpgtq|pcmp[ei]str[im]|popcnt|crc32\w*|lzcnt|tzcnt|v[a-z]\w+|andn|bextr|blsi|blsmsk|blsr|bzhi|pdep|'
                   r'pext|rorx|sarx|shlx|shrx|movbe)\b')
FN = re.compile(r'^[0-9a-f]+ <(.*)>:$')
# Functions of the standard library's own crates (legacy and v0 Rust mangling)
STD = re.compile(r'^_?_ZN(4core|3std|5alloc|17compiler_builtins|9hashbrown|6memchr|11miniz_oxide|5gimli|6object|'
                 r'10addr2line|14rustc_demangle|10std_detect|6adler2)|^_?_RN\w*?(4core|3std|5alloc)')
# Code that runs only after a CPU check (target_feature functions in std's runtime dispatch)
DISPATCHED = re.compile(r'avx|sse4|sse42|popcnt|bmi|lzcnt|detect')

import os
fn, bad, seen = '?', collections.defaultdict(set), 0
for path in sys.argv[1:]:
    if not os.path.isfile(path):
        sys.exit(f'isa-check: {path}: no such file')
    dis = subprocess.Popen(['llvm-objdump', '-d', '--no-show-raw-insn', path], stdout=subprocess.PIPE, text=True)
    for line in dis.stdout:
        m = FN.match(line)
        if m:
            fn = m.group(1); seen += bool(STD.search(fn)); continue
        m = NEWER.match(line)
        if m and STD.search(fn) and not DISPATCHED.search(fn):
            bad[fn].add(m.group(1).split()[0])
    if dis.wait() != 0:
        sys.exit(f'isa-check: llvm-objdump failed on {path}')
if seen == 0:
    sys.exit(f'isa-check: found no standard-library functions in {" ".join(sys.argv[1:])} (stripped, or not a Rust binary?)')
print(f'{len(bad)} of {seen} standard-library functions use instructions newer than Core 2')
for f, ins in sorted(bad.items()):
    print(f'  {f[:160]}  {" ".join(sorted(ins))}')
sys.exit(1 if bad else 0)
