#!/bin/bash
# Makes the project's two update-signing keys and writes the patch that compiles
# their certificates into the updater.
#
# Usage: make-mar-keys.sh <key folder> <name for the certificates>
#   e.g. make-mar-keys.sh /dev/shm/update-keys "Example Browser"
#
# Creates, in <key folder>:
#   primary/, secondary/   NSS databases holding each key (each asks for its own password)
#   update_primary.p12, update_secondary.p12
#                          each private key and its certificate as one password-protected
#                          file, for the maintainers' secret store (asks for a password)
#   update_primary.pem, update_secondary.pem   public certificates
#   services-mar-certs.patch                   adds the two certificates to the tree
# Put the .p12 files in the secret store, the secondary held separately from the
# primary, then delete the folder (shred it if it was not on a memory-backed disk:
# make it under /dev/shm). Only the .pem files and the patch are public.
# MAR_KEYS_PWFILE=<file> supplies the database password without a prompt (tests only).
set -euo pipefail
pw=(); [ -n "${MAR_KEYS_PWFILE:-}" ] && pw=(-f "$MAR_KEYS_PWFILE")
dir=$1; name=$2
command -v certutil >/dev/null || { echo "needs certutil (Debian/Ubuntu: libnss3-tools)" >&2; exit 1; }
[ -e "$dir/primary" ] && { echo "$dir/primary exists; refusing to overwrite a key" >&2; exit 1; }
mkdir -p "$dir"; chmod 700 "$dir"
for role in primary secondary; do
  db="$dir/$role"; mkdir -m 700 "$db"
  echo "== $role key: choose a password for this database"
  certutil -N -d "sql:$db" "${pw[@]}"
  head -c 2048 /dev/urandom > "$db/noise"
  # RSA 4096, SHA-384: the signature type Mozilla's updater verifies. The
  # updater reads only the public key; it never checks the validity dates.
  certutil -S -d "sql:$db" -n "update-$role" -s "CN=$name update signing ($role)" \
    -x -t ",," -k rsa -g 4096 -Z SHA384 -v 1200 -z "$db/noise" "${pw[@]}"
  rm -f "$db/noise"
  certutil -L -d "sql:$db" -n "update-$role" -a > "$dir/update_$role.pem"
  echo "== $role key: choose a password for update_$role.p12"
  p12pw=(); [ -n "${MAR_KEYS_PWFILE:-}" ] && p12pw=(-k "$MAR_KEYS_PWFILE" -w "$MAR_KEYS_PWFILE")
  pk12util -o "$dir/update_$role.p12" -n "update-$role" -d "sql:$db" "${p12pw[@]}"
done
python3 - "$dir" <<'PY'
import sys, os
d = sys.argv[1]
out = []
for role in ("primary", "secondary"):
    lines = open(os.path.join(d, f"update_{role}.pem")).read().strip().splitlines()
    path = f"toolkit/mozapps/update/updater/update_{role}.pem"
    out += [f"diff --git a/{path} b/{path}", "new file mode 100644", "--- /dev/null",
            f"+++ b/{path}", f"@@ -0,0 +1,{len(lines)} @@"] + ["+" + l for l in lines]
header = """Subject: [hardening] The project's update-signing certificates

What: Adds update_primary.pem and update_secondary.pem, the public certificates
  of the project's update-signing keys, which services-mar-certs-pem.patch
  compiles into the updater. Written by update/make-mar-keys.sh.
Why an old macOS needs it: it does not; see services-mar-certs-pem.patch.
OS versions: all.
Origin: ours.
Security-relevant: yes. Only update files signed by one of these two keys install.
How to tell it works: see services-mar-certs-pem.patch.
---
"""
open(os.path.join(d, "services-mar-certs.patch"), "w").write(header + "\n".join(out) + "\n")
PY
for role in primary secondary; do
  echo "update_$role.pem sha256: $(openssl x509 -in "$dir/update_$role.pem" -outform DER | sha256sum | cut -d' ' -f1)"
done
echo "Copy $dir/services-mar-certs.patch to patches/hardening/ and list it in patches/series after services-mar-certs-pem.patch."
