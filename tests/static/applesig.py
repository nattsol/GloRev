"""Check that an OS X installer package is signed by Apple (certificate chain to Apple Root CA).

A flat installer package (xar) carries an RSA signature over the SHA-1 checksum of its table of
contents, which lists the SHA-1 of every file in it. This verifies, with openssl:
  1. the table of contents matches its checksum;
  2. the signature over that checksum is valid for the package's own certificate;
  3. that certificate chains to the root certificate in the package, and that root is Apple Root CA
     (pinned below by its SHA-256 fingerprint). Expiry is not checked: old installers outlive their certificates.
For a disk image (InstallMacOSX.dmg, InstallOS.dmg) the package inside it is read, only its first few MB.
"""
import base64
import hashlib
import os
import struct
import subprocess
import tempfile
import zlib

import osexports

# Apple Root CA, https://www.apple.com/appleca/AppleIncRootCertificate.cer
APPLE_ROOT_CA_SHA256 = "b0b1730ecbc7ff4505142c49f1295e6eda6bcaed7e2c68c5be91b5a11001f024"


APPLE_ROOT_CA_URL = "https://www.apple.com/appleca/AppleIncRootCertificate.cer"
_root = None


def apple_root():
    global _root
    if _root is None:
        import urllib.request
        with urllib.request.urlopen(APPLE_ROOT_CA_URL, timeout=60) as r:
            der = r.read()
        if hashlib.sha256(der).hexdigest() != APPLE_ROOT_CA_SHA256:
            raise ValueError("the certificate at %s is not the pinned Apple Root CA" % APPLE_ROOT_CA_URL)
        _root = der
    return _root


def package_head(path, nbytes=8 << 20):
    with open(path, "rb") as f:
        head = f.read(4)
    if head == b"xar!":
        with open(path, "rb") as f:
            return f.read(nbytes), os.path.basename(path)
    for e in osexports.z_list(path):
        n = e.get("Path", "")
        if n.endswith(".pkg") and n.count("/") <= 1 and e.get("Folder") != "+":
            p = osexports.z_stream(path, n)
            data = p.stdout.read(nbytes)
            p.stdout.close()
            p.wait()
            return data, n
    raise ValueError("no installer package found in %s" % path)


def check(path):
    data, member = package_head(path)
    magic, hsize, _ver, toc_c, _toc_u, alg = struct.unpack(">4sHHQQI", data[:28])
    if magic != b"xar!":
        raise ValueError("%s is not a flat package" % member)
    toc_z = data[hsize:hsize + toc_c]
    toc = zlib.decompress(toc_z).decode("utf-8")
    heap = hsize + toc_c

    def field(block, name):
        i = toc.find("<%s" % block)
        j = toc.find("</%s>" % block, i)
        seg = toc[i:j]
        a = seg.find("<%s>" % name) + len(name) + 2
        return int(seg[a:seg.find("</%s>" % name, a)])

    ck = data[heap + field("checksum", "offset"):heap + field("checksum", "offset") + field("checksum", "size")]
    sig = data[heap + field("signature", "offset"):heap + field("signature", "offset") + field("signature", "size")]
    certs = []
    i = toc.find("<signature")
    j = toc.find("</signature>", i)
    seg = toc[i:j]
    for part in seg.split("<X509Certificate>")[1:]:
        certs.append(base64.b64decode(part.split("</X509Certificate>")[0]))
    out = {"package": member, "toc_checksum_ok": hashlib.sha1(toc_z).digest() == ck,
           "certificates": len(certs)}
    if len(certs) < 2:
        out["ok"] = False
        out["why"] = "unsigned or no chain"
        return out
    with tempfile.TemporaryDirectory() as td:
        pem = []
        for k, der in enumerate(certs):
            p = os.path.join(td, "c%d.pem" % k)
            with open(p, "w") as f:
                f.write("-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n"
                        % base64.encodebytes(der).decode().strip())
            pem.append(p)
        root_fp = hashlib.sha256(certs[-1]).hexdigest()
        if root_fp != APPLE_ROOT_CA_SHA256:
            # the package stops below the root (Lion and Mountain Lion): add Apple's root from apple.com
            root = apple_root()
            p = os.path.join(td, "root.pem")
            with open(p, "w") as f:
                f.write("-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n"
                        % base64.encodebytes(root).decode().strip())
            pem.append(p)
            root_fp = hashlib.sha256(root).hexdigest()
            out["root_from"] = APPLE_ROOT_CA_URL
        subj = subprocess.run(["openssl", "x509", "-noout", "-subject", "-in", pem[0]],
                              capture_output=True, text=True).stdout.strip()
        with open(os.path.join(td, "ck"), "wb") as f:
            f.write(ck)
        with open(os.path.join(td, "sig"), "wb") as f:
            f.write(sig)
        subprocess.run(["openssl", "x509", "-pubkey", "-noout", "-in", pem[0], "-out", os.path.join(td, "pub")],
                       check=True, capture_output=True)
        v = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", os.path.join(td, "pub"),
                            "-in", os.path.join(td, "ck"), "-sigfile", os.path.join(td, "sig"),
                            "-pkeyopt", "digest:sha1"], capture_output=True, text=True)
        chain = ["openssl", "verify", "-no_check_time", "-CAfile", pem[-1]]
        if len(pem) > 2:
            with open(os.path.join(td, "mid.pem"), "w") as f:
                for p in pem[1:-1]:
                    f.write(open(p).read())
            chain += ["-untrusted", os.path.join(td, "mid.pem")]
        c = subprocess.run(chain + [pem[0]], capture_output=True, text=True)
        out.update({"signer": subj, "signature_ok": v.returncode == 0, "chain_ok": c.returncode == 0,
                    "root_is_apple_root_ca": root_fp == APPLE_ROOT_CA_SHA256})
    out["ok"] = all(out[k] for k in ("toc_checksum_ok", "signature_ok", "chain_ok", "root_is_apple_root_ca"))
    return out


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        print(os.path.basename(p), json.dumps(check(p)))
