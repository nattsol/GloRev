#!/bin/bash
# Loads one update-signing key into a temporary NSS database in memory (/dev/shm), for one signing session. Prints the
# database folder; pass it to sign-mar.sh and delete it when done (rm -rf). Nothing is written to disk.
# Usage: load-mar-key.sh <update_primary.p12 | update_secondary.p12>
#          asks for a password for the temporary database, then the .p12 password;
#          MAR_KEYS_PWFILE=<file> answers both without a prompt (tests only)
#        load-mar-key.sh -
#          reads the key as stored in the maintainers' secret store from stdin: JSON {"p12_base64", "password",
#          "nickname"}, e.g. <your secret store's read command> | load-mar-key.sh -
#          The database gets the same password, written to <database>/pw (in memory, removed with the folder);
#          sign-mar.sh reads it from there.
set -euo pipefail
p12=$1
[ -d /dev/shm ] || { echo "needs a memory-backed /dev/shm" >&2; exit 1; }
db=$(mktemp -d /dev/shm/mar-key.XXXXXX); chmod 700 "$db"
trap '[ "${ok:-}" = 1 ] || rm -rf "$db"' EXIT
pw=(); p12pw=()
if [ "$p12" = - ]; then
  umask 077
  python3 -c 'import base64,json,sys
d = json.load(sys.stdin)
open(sys.argv[1] + "/key.p12", "wb").write(base64.b64decode(d["p12_base64"]))
open(sys.argv[1] + "/pw", "w").write(d["password"])' "$db"
  p12="$db/key.p12"
  pw=(-f "$db/pw"); p12pw=(-k "$db/pw" -w "$db/pw")
elif [ -n "${MAR_KEYS_PWFILE:-}" ]; then
  pw=(-f "$MAR_KEYS_PWFILE"); p12pw=(-k "$MAR_KEYS_PWFILE" -w "$MAR_KEYS_PWFILE")
fi
certutil -N -d "sql:$db" "${pw[@]}" >&2
pk12util -i "$p12" -d "sql:$db" "${p12pw[@]}" >&2
rm -f "$db/key.p12"
ok=1
echo "$db"
