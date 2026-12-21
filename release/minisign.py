#!/usr/bin/env python3
"""minisign-compatible Ed25519 signing, with the secret key held only in memory.

The release signature (docs/VERIFY.md, check 2) is a minisign signature over SHA256SUMS. This module makes and checks
the same files the minisign tool does (https://jedisct1.github.io/minisign/), so anyone can verify a release with
minisign 0.11 or later, while the release pipeline signs without writing the secret key anywhere: the key text comes
from a command's standard output (OMB_SIGN_KEY_CMD, for example a secret store's read command) into this process.

    release/minisign.py keygen --pub keys/minisign.pub        secret key text on stdout (pipe it into the store)
    release/minisign.py pubkey < secret.key                    the public key file for a secret key
    release/minisign.py sign --key-cmd CMD -m FILE -t "COMMENT" [-x FILE.minisig]
    release/minisign.py verify -p keys/minisign.pub -m FILE [-x FILE.minisig]

Formats (minisign 0.11): public key "Ed" + key id (8) + Ed25519 public key (32); secret key "Ed" + kdf "\\0\\0" (none;
the store protects it) + "B2" + salt (32) + opslimit (8) + memlimit (8) + key id (8) + Ed25519 secret (64) + checksum
(32, BLAKE2b-256 of "Ed" + key id + secret); signature "ED" + key id + Ed25519 over BLAKE2b-512 of the file, then a
global signature over that signature and the trusted comment. Needs python3-cryptography (Ed25519).
"""
import argparse, base64, hashlib, os, subprocess, sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature


class KeyError_(Exception):
    pass


def _b64line(lines, i, what):
    try:
        return base64.b64decode(lines[i].strip(), validate=True)
    except Exception:
        raise KeyError_(f'{what}: line {i + 1} is not base64')


def key_id_hex(keynum):
    """minisign prints the key id as the little-endian 64-bit number, upper-case hex."""
    return keynum[::-1].hex().upper()


class Secret:
    def __init__(self, keynum, seed):
        self.keynum, self._seed = keynum, seed
        self._sk = Ed25519PrivateKey.from_private_bytes(seed)
        self.pk = self._sk.public_key().public_bytes_raw()

    def sign_raw(self, data):
        return self._sk.sign(data)

    def public_text(self):
        return (f'untrusted comment: minisign public key {key_id_hex(self.keynum)}\n'
                + base64.b64encode(b'Ed' + self.keynum + self.pk).decode() + '\n')

    def secret_text(self):
        sk64 = self._seed + self.pk
        chk = hashlib.blake2b(b'Ed' + self.keynum + sk64, digest_size=32).digest()
        blob = b'Ed' + b'\0\0' + b'B2' + bytes(32) + bytes(8) + bytes(8) + self.keynum + sk64 + chk
        return 'untrusted comment: minisign secret key\n' + \
            base64.b64encode(blob).decode() + '\n'


def generate():
    return Secret(os.urandom(8), os.urandom(32))


def parse_secret(text):
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2 or not lines[0].startswith('untrusted comment:'):
        raise KeyError_('not a minisign secret key (no "untrusted comment:" line, then the key)')
    blob = _b64line(lines, 1, 'secret key')
    if len(blob) != 2 + 2 + 2 + 32 + 8 + 8 + 8 + 64 + 32:
        raise KeyError_(f'secret key is {len(blob)} bytes, not 158')
    sig_alg, kdf, chk_alg = blob[0:2], blob[2:4], blob[4:6]
    if sig_alg != b'Ed' or chk_alg != b'B2':
        raise KeyError_(f'secret key algorithms {sig_alg!r}/{chk_alg!r}, expected Ed/B2')
    if kdf != b'\0\0':
        raise KeyError_('secret key is password-encrypted (kdf scrypt); the pipeline expects an unencrypted key '
                        'held in the secret store')
    keynum, sk64 = blob[54:62], blob[62:126]
    # The integrity check: the Ed25519 public half stored in the key must be the one its seed makes. (minisign 0.11's
    # own -W keys do not carry the checksum this module writes, so the checksum is not required.)
    s = Secret(keynum, sk64[:32])
    if s.pk != sk64[32:]:
        raise KeyError_('secret key is damaged: its public half is not the one its seed makes')
    return s


def parse_public(text):
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) == 1:  # a bare key, as minisign -P takes it
        lines = ['untrusted comment: (none)'] + lines
    blob = _b64line(lines, 1, 'public key')
    if len(blob) != 42 or blob[:2] != b'Ed':
        raise KeyError_('not a minisign Ed25519 public key')
    return blob[2:10], blob[10:42]


def sign(secret, data, trusted_comment, untrusted_comment=None):
    if '\n' in trusted_comment or '\r' in trusted_comment:
        raise ValueError('a trusted comment is one line')
    digest = hashlib.blake2b(data, digest_size=64).digest()
    sig = secret.sign_raw(digest)
    glob = secret.sign_raw(sig + trusted_comment.encode())
    uc = untrusted_comment or f'signature from minisign secret key {key_id_hex(secret.keynum)}'
    return (f'untrusted comment: {uc}\n' + base64.b64encode(b'ED' + secret.keynum + sig).decode() + '\n'
            f'trusted comment: {trusted_comment}\n' + base64.b64encode(glob).decode() + '\n')


def verify(pub_text, data, sig_text):
    """Returns the trusted comment; raises KeyError_ when anything does not verify."""
    keynum, pk = parse_public(pub_text)
    lines = sig_text.splitlines()
    if len(lines) < 4 or not lines[2].startswith('trusted comment: '):
        raise KeyError_('not a minisign signature file')
    blob = _b64line(lines, 1, 'signature')
    if len(blob) != 74:
        raise KeyError_('signature has the wrong length')
    alg, knum, sig = blob[:2], blob[2:10], blob[10:]
    if knum != keynum:
        raise KeyError_(f'signed by key {key_id_hex(knum)}, not {key_id_hex(keynum)}')
    if alg == b'ED':
        msg = hashlib.blake2b(data, digest_size=64).digest()
    elif alg == b'Ed':
        msg = data
    else:
        raise KeyError_(f'unknown signature algorithm {alg!r}')
    key = Ed25519PublicKey.from_public_bytes(pk)
    try:
        key.verify(sig, msg)
    except InvalidSignature:
        raise KeyError_('signature does not verify: the file differs from what was signed')
    tc = lines[2][len('trusted comment: '):]
    try:
        key.verify(_b64line(lines, 3, 'global signature'), sig + tc.encode())
    except InvalidSignature:
        raise KeyError_('the trusted comment does not verify: it was changed after signing')
    return tc


def secret_from_cmd(cmd):
    """Run cmd (a shell command line) and read a secret key from its standard output, in memory only."""
    try:   # a secret store's command line tool can take minutes on a busy machine
        r = subprocess.run(cmd, shell=True, capture_output=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise KeyError_('the key command did not answer within 900 s')
    if r.returncode or not r.stdout.strip():
        raise KeyError_(f'the key command exited {r.returncode} with {len(r.stdout)} bytes of output: '
                        f'{r.stderr.decode(errors="replace")[-400:]}')
    try:
        return parse_secret(r.stdout.decode())
    finally:
        r = None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('keygen'); p.add_argument('--pub', required=True)
    sub.add_parser('pubkey')
    p = sub.add_parser('sign'); p.add_argument('--key-cmd', required=True); p.add_argument('-m', required=True)
    p.add_argument('-t', required=True); p.add_argument('-x')
    p = sub.add_parser('verify'); p.add_argument('-p', required=True); p.add_argument('-m', required=True)
    p.add_argument('-x')
    a = ap.parse_args()
    try:
        if a.cmd == 'keygen':
            if os.path.exists(a.pub):
                sys.exit(f'{a.pub} exists; refusing to replace a public key')
            s = generate()
            open(a.pub, 'w').write(s.public_text())
            sys.stdout.write(s.secret_text())
            print(f'key id {key_id_hex(s.keynum)}; public key written to {a.pub}', file=sys.stderr)
        elif a.cmd == 'pubkey':
            sys.stdout.write(parse_secret(sys.stdin.read()).public_text())
        elif a.cmd == 'sign':
            s = secret_from_cmd(a.key_cmd)
            open(a.x or a.m + '.minisig', 'w').write(sign(s, open(a.m, 'rb').read(), a.t))
        elif a.cmd == 'verify':
            tc = verify(open(a.p).read(), open(a.m, 'rb').read(), open(a.x or a.m + '.minisig').read())
            print(f'Signature and comment signature verified\nTrusted comment: {tc}')
    except KeyError_ as e:
        sys.exit(f'minisign.py: {e}')


if __name__ == '__main__':
    main()
