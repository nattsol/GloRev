#!/bin/bash
# Signs an update file (MAR) with one key, then verifies the result against the
# certificate(s) given, the same way the updater does, and refuses to leave an
# unverified file behind.
# Usage: sign-mar.sh <signmar> <key database> <nickname> <in.mar> <out.mar> <cert.pem>...
#   nickname: update-primary or update-secondary (from make-mar-keys.sh)
# The database password is read from the terminal, or from stdin when piped.
set -euo pipefail
signmar=$1 db=$2 nick=$3 in=$4 out=$5; shift 5
[ $# -ge 1 ] || { echo "give at least one certificate to verify against" >&2; exit 2; }
"$signmar" -d "sql:$db" -n "$nick" -s "$in" "$out"
here=$(cd "$(dirname "$0")" && pwd)
if ! "$here/verify-mar.sh" "$signmar" "$out" "$@"; then rm -f "$out"; echo "signed file failed verification; removed" >&2; exit 1; fi
