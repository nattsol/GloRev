#!/bin/bash
# Verifies a signed MAR against one or more certificates (PEM). Passes if the
# signature verifies against any one of them, as the updater accepts a file
# signed by either its primary or its secondary certificate. Prints the product
# information block (MAR channel id and version) the updater also checks.
# Usage: verify-mar.sh <signmar> <file.mar> <cert.pem>...
set -euo pipefail
signmar=$1 mar=$2; shift 2
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
certutil -N -d "sql:$tmp" --empty-password
i=0; for pem in "$@"; do certutil -A -d "sql:$tmp" -n "c$i" -t ",," -a -i "$pem"; i=$((i+1)); done
"$signmar" -T "$mar" | sed -n '1,/^$/p' | head -20
for j in $(seq 0 $((i-1))); do
  if "$signmar" -d "sql:$tmp" -n "c$j" -v "$mar" >/dev/null 2>&1; then
    echo "VERIFIED: $(basename "$mar") against $(basename "${@:$((j+1)):1}")"; exit 0
  fi
done
echo "NOT VERIFIED: $(basename "$mar") matches none of: $*" >&2; exit 1
