#!/usr/bin/env python3
"""Check that each Mozilla toolchain in a lock file is the artifact Mozilla's CI says it built, by signature.

For every toolchain line (role "toolchains") the lock pins a task's artifact by sha256, and for each one a
chain-of-trust record (role "provenance"). This tool downloads each record and its .sig, checks the Ed25519
signature against the worker keys Mozilla publishes in its scriptworker repository, and checks that the signed
record names the same sha256 as the lock. Needs python3-cryptography; reads only what the lock names.

usage: cot-verify.py build/locks/<version>.lock"""
import base64, hashlib, json, sys, urllib.request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# github.com/mozilla-releng/scriptworker, src/scriptworker/constants.py, "ed25519_public_keys" for firefox CI
# (commit cited in docs/PROVENANCE.md). docker-worker and generic-worker keys of the December 2023 rotation.
KEYS = {
    'docker-worker (2023-12)': 'kni6ts7z/MRkvs7i6+SF/T6UWj0hAJoHEcrgHB8BBR0=',
    'generic-worker / d2g (2023-12)': 'Kz/aZIVeR6NP8gQU1U+2CCIZqvbd+4QCP6J63lflwik=',
}

def fetch(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()

lines = [l.split() for l in open(sys.argv[1]) if l.startswith('file ')]
want = {l[1]: l[2] for l in lines}
bad = 0
for l in lines:
    if len(l) < 6 or l[4] != 'provenance':
        continue
    name, sha, url, of = l[1], l[2], l[3], l[5]
    data = fetch(url)
    if hashlib.sha256(data).hexdigest() != sha:
        print(f'FAIL {of}: chain-of-trust record differs from the lock'); bad += 1; continue
    sig = fetch(url + '.sig')
    signer = None
    for k_name, k in KEYS.items():
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(sig, data); signer = k_name; break
        except Exception:
            pass
    cot = json.loads(data)
    built = [v['sha256'] for k, v in cot['artifacts'].items() if k.startswith('public/build/')]
    if not signer:
        print(f'FAIL {of}: signature does not verify with any published key'); bad += 1
    elif built != [want[of]]:
        print(f'FAIL {of}: signed record names {built}, lock pins {want[of]}'); bad += 1
    else:
        print(f'ok   {of}: task {cot["taskId"]}, artifact sha256 {want[of][:16]}..., signed by {signer}')
# A lock with no records, or fewer records than toolchains, would pass the loop above unchecked.
n_tc = sum(1 for l in lines if len(l) >= 5 and l[4] == 'toolchains')
n_pv = sum(1 for l in lines if len(l) >= 6 and l[4] == 'provenance')
if n_tc == 0 or n_pv != n_tc:
    print(f'FAIL the lock lists {n_tc} toolchains and {n_pv} chain-of-trust records; each toolchain needs one'); bad += 1
sys.exit(1 if bad else 0)
