#!/usr/bin/env python3
"""Write the toolchain part of a lock file from Mozilla's own task data, for one Firefox ESR release.

Mozilla's build fetches each toolchain (clang, Rust, cbindgen, nasm, node, sysroots) from its CI by an index route that
is a hash of the toolchain's definition in the source tree. This tool asks the same question: it reads the toolchain
task definitions of the release (`./mach taskgraph tasks -k fetch -k toolchain -J` in that source tree), resolves each
route to the task that built the artifact, and takes the artifact's sha256 from that task's signed chain-of-trust
record. The macOS SDK is Apple's package at the URL and sha512 that Mozilla's definition pins.

It also lists, from Rust's own library/Cargo.lock, the crates.io packages the Rust standard library is built from,
for the step that rebuilds that library for the Core 2 instruction set (build.sh, step rust_std).

usage: lock-update.py <toolchain-tasks.json> > lines-for-the-lock     (network: firefox-ci-tc.services.mozilla.com)
       lock-update.py --std-crates <rustc>/lib/rustlib/src/rust/library/Cargo.lock > lines-for-the-lock"""
import json, sys, urllib.request

TC = 'https://firefox-ci-tc.services.mozilla.com/api'
# (lock name, toolchain alias the macOS cross build uses: taskcluster/kinds/build/macosx.yml and configure's bootstrap)
WANT = [
    ('clang', 'toolchain-linux64-clang'),
    ('rustc', 'toolchain-linux64-rust-macos'),
    ('cbindgen', 'toolchain-linux64-cbindgen'),
    ('nasm', 'toolchain-linux64-nasm'),
    ('node', 'toolchain-linux64-node'),
    ('sysroot-x86_64-linux-gnu', 'toolchain-sysroot-x86_64-linux-gnu'),
    ('sysroot-wasm32-wasi', 'toolchain-sysroot-wasm32-wasi'),
]

def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)

if sys.argv[1] == '--std-crates':
    import tomllib
    lock = tomllib.load(open(sys.argv[2], 'rb'))
    print(f'# Rust standard library dependencies (library/Cargo.lock of the Rust release above), from crates.io')
    for p in lock['package']:
        if p.get('source') == 'registry+https://github.com/rust-lang/crates.io-index':
            n, v = p['name'], p['version']
            print(f'file crate-{n}-{v} {p["checksum"]} https://static.crates.io/crates/{n}/{n}-{v}.crate stdcrate')
    sys.exit(0)

tasks = json.load(open(sys.argv[1]))
alias = {}
for label, t in tasks.items():
    kind = t['attributes']['kind']
    names = t['attributes'].get(f'{kind}-alias') or []
    for n in [names] if isinstance(names, str) else names:
        alias[f'{kind}-{n}'] = label

for name, want in WANT:
    label = alias.get(want, want)
    t = tasks[label]
    route = t['optimization']['index-search'][0]
    artifact = t['attributes']['toolchain-artifact']
    task_id = get(f'{TC}/index/v1/task/{route}')['taskId']
    cot_url = f'{TC}/queue/v1/task/{task_id}/artifacts/public/chain-of-trust.json'
    cot = get(cot_url)
    sha = cot['artifacts'][artifact]['sha256']
    expires = next(a['expires'] for a in get(f'{TC}/queue/v1/task/{task_id}/artifacts')['artifacts'] if a['name'] == artifact)
    print(f'# {label}: task {task_id}, index {route}, expires {expires[:10]}')
    print(f'file {name} {sha} {TC}/queue/v1/task/{task_id}/artifacts/{artifact} toolchains')
    cot_sha = __import__('hashlib').sha256(urllib.request.urlopen(cot_url, timeout=60).read()).hexdigest()
    print(f'file {name}-cot {cot_sha} {cot_url} provenance {name}')

# The SDK the macOS builds fetch (taskcluster/kinds/build/macosx.yml: toolchain macosx64-sdk), whatever its version
sdk = tasks[alias['toolchain-macosx64-sdk']]
cmd = sdk['task']['payload']['command']
i = cmd.index('unpack-sdk.py')
url, sha512, prefix = cmd[i + 1:i + 4]
print(f'# {sdk["label"]}: Apple Command Line Tools package, as pinned by Mozilla (sha512 {sha512[:16]}...)')
print(f'set MACOS_SDK_PREFIX {prefix}')
print(f'set MACOS_SDK_PKG_SHA512 {sha512}')
print(f'file macos-sdk-pkg <sha256-of-download> {url} sdk')
