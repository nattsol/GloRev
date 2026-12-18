#!/usr/bin/env bash
# Tests for build/build.sh's guards against silent skips (no toolchains or network needed).
#   build/tests/silent-skips.sh
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(dirname "$(dirname "$here")")"
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
fails=0
ok(){ echo "ok    $*"; }
bad(){ echo "FAIL  $*"; fails=$((fails + 1)); }
# build.sh's functions without its last line (the dispatch)
sed '$d' "$repo/build/build.sh" > "$t/fns.sh"
run(){ bash -c 'set -euo pipefail; . "$1"; shift; R="$1"; shift; VERSION="$1"; shift; OMB_INNER="$1"; shift; "$@"' _ "$t/fns.sh" "$@"; }

# 1. A lock without LEGACY_MIN stops every step (it used to give zero floors: no zip, and success).
mkdir -p "$t/r/build/locks" "$t/w"
grep -v '^set LEGACY_MIN ' "$repo/build/locks/153.9.0esr.lock" > "$t/r/build/locks/153.9.0esr.lock"
if out=$(run "$t/r" 153.9.0esr "$t/w" step_env 2>&1); then bad "step_env accepted a lock with no LEGACY_MIN"
else grep -q 'no LEGACY_MIN' <<<"$out" && ok "a lock with no LEGACY_MIN stops the step" || bad "wrong message: $out"; fi

# 2. floors: both floors from the real lock, in order
cp "$repo/build/locks/153.9.0esr.lock" "$t/r/build/locks/153.9.0esr.lock"
f=$(run "$t/r" 153.9.0esr "$t/w" eval 'step_env; floors' 2>&1)
[ "$f" = "10.10 10.9" ] && ok "floors: $f" || bad "floors gave '$f'"

# 3. is_macho: 64-bit Intel and universal magic yes, text no, empty no
printf '\xcf\xfa\xed\xfe rest' > "$t/m64"; printf '\xca\xfe\xba\xbe rest' > "$t/fat"; echo hello > "$t/txt"; : > "$t/empty"
for f in m64 fat; do run "$t/r" 153.9.0esr "$t/w" is_macho "$t/$f" && ok "is_macho $f" || bad "is_macho $f"; done
for f in txt empty; do run "$t/r" 153.9.0esr "$t/w" is_macho "$t/$f" && bad "is_macho said yes to $f" || ok "is_macho no for $f"; done

# 4. p_verify refuses a lock whose toolchains have no chain-of-trust records (the guard, run on such a lock)
grep -v ' provenance ' "$repo/build/locks/153.9.0esr.lock" > "$t/r/build/locks/153.9.0esr.lock"
guard=$(grep -A2 'Every toolchain must have had its record checked' "$repo/build/build.sh" | tail -2)
[ -n "$guard" ] || bad "p_verify lost its record count guard"
if out=$(run "$t/r" 153.9.0esr "$t/w" eval "g(){ local ncot=0; $guard; }; step_env; g" 2>&1); then bad "the record count guard passed with no records"
else grep -q 'chain-of-trust records checked for 7 toolchains' <<<"$out" && ok "0 records for 7 toolchains stops verify" || bad "guard message: $out"; fi

[ "$fails" -eq 0 ] && echo "ALL PASS" || { echo "$fails FAILED"; exit 1; }
