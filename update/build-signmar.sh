#!/bin/bash
# Builds Mozilla's MAR tool with signing support (signmar) on Linux, from the
# Firefox source tree the release is built from, against the system's NSS.
# Usage: build-signmar.sh <firefox source dir> <output dir>
# Needs: gcc, g++, pkg-config, NSS and NSPR headers (Debian/Ubuntu: libnss3-dev libnspr4-dev).
set -euo pipefail
src=$(cd "$1" && pwd); out=$(mkdir -p "$2" && cd "$2" && pwd)
lib="$src/modules/libmar"; city="$src/other-licenses/nsis/Contrib/CityHash/cityhash"
cflags="-O2 -DMAR_NSS -I$lib/src -I$lib/sign -I$lib/verify -I$city $(pkg-config --cflags nss nspr)"
# MAR_CHANNEL_ID and MOZ_APP_VERSION are only defaults for "mar --version"; every
# command this project runs passes -H and -V explicitly.
defs=(-DMAR_CHANNEL_ID='"unset"' -DMOZ_APP_VERSION='"unset"')
objs=()
for f in src/mar_create.c src/mar_extract.c src/mar_read.c sign/mar_sign.c \
         sign/nss_secutil.c verify/mar_verify.c verify/cryptox.c tool/mar.c; do
  o="$out/$(basename "$f").o"; gcc -c $cflags "${defs[@]}" "$lib/$f" -o "$o"; objs+=("$o")
done
g++ -c -O2 -I"$city" "$city/city.cpp" -o "$out/city.o"; objs+=("$out/city.o")
g++ -o "$out/signmar" "${objs[@]}" $(pkg-config --libs nss nspr) -lnssutil3 -lsmime3
rm -f "${objs[@]}"
echo "$out/signmar"
