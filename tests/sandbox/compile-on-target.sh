#!/bin/bash
# Compile every sandbox policy of a build with the Mac's own Seatbelt compiler, without starting the browser.
#
# On a build machine:   python3 tests/sandbox/sbpl.py emit <firefox source tree> --os 1010 --out policies/
# Copy policies/ to the Mac, then on the Mac:
#                       bash compile-on-target.sh policies/
#
# For each NAME.sb with its NAME.params (KEY=VALUE lines, the parameters Sandbox.mm passes), it runs
#   sandbox-exec -f NAME.sb -D KEY=VALUE ... /usr/bin/true
# A policy that compiles is applied and then refuses to start /usr/bin/true (every Firefox policy denies
# process-exec), so exit 71 with "/usr/bin/true ... Operation not permitted" means compiled. Any other result is
# the compiler's error (exit 65, e.g. "unbound variable: nvram*") and is printed. Writes nothing outside the folder given; runs in about a second per policy.
# bash 3.2 (OS X's own) compatible.
#
# Exit status: 0 when every policy compiled, 1 when any failed, 2 on a usage error.

set -u
dir="${1:-}"
if [ -z "$dir" ] || [ ! -d "$dir" ]; then
  echo "usage: $0 POLICY_DIR" >&2
  exit 2
fi
SANDBOX_EXEC="${SANDBOX_EXEC:-/usr/bin/sandbox-exec}"
if [ ! -x "$SANDBOX_EXEC" ]; then
  echo "no $SANDBOX_EXEC on this system" >&2
  exit 2
fi
os="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
out="$dir/compile-results.txt"
: > "$out"
pass=0
fail=0
for sb in "$dir"/*.sb; do
  [ -e "$sb" ] || continue
  name="$(basename "$sb" .sb)"
  args=()
  if [ -f "$dir/$name.params" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      [ -n "$line" ] && args+=("-D" "$line")
    done < "$dir/$name.params"
  fi
  msg="$("$SANDBOX_EXEC" -f "$sb" ${args[@]+"${args[@]}"} /usr/bin/true 2>&1)"
  rc=$?
  # Compiled: the policy was applied and refused to start /usr/bin/true. OS X 10.10 says
  # "sandbox-exec: /usr/bin/true: Operation not permitted" (exit 71); later systems say
  # "execvp() of '/usr/bin/true' failed: Operation not permitted". A compile error exits 65 with the
  # compiler's message, e.g. "line 31: unbound variable: nvram*".
  if [ $rc -eq 0 ] || { [ $rc -eq 71 ] && echo "$msg" | grep -q "/usr/bin/true.*Operation not permitted"; }; then
    echo "OK   $name" >> "$out"
    pass=$((pass + 1))
  else
    echo "FAIL $name (exit $rc): $(echo "$msg" | tr '\n' ' ' | cut -c1-400)" >> "$out"
    fail=$((fail + 1))
  fi
done
cat "$out"
echo "macOS $os: $pass compiled, $fail failed"
[ $fail -eq 0 ] && [ $pass -gt 0 ]
