#!/usr/bin/env bash
# Compare two builds of the same release, file by file, and explain each difference with diffoscope.
#   build/tools/compare-builds.sh <a.zip> <b.zip> <out-dir>
# Writes <out-dir>/files-a.sha256, files-b.sha256, differing.txt and, for each differing file, a diffoscope text
# report (diffoscope runs from Debian's reproducible-builds image, DIFFOSCOPE_IMAGE to change it).
set -euo pipefail
a="$(realpath "$1")" b="$(realpath "$2")" out="$3"
img="${DIFFOSCOPE_IMAGE:-registry.salsa.debian.org/reproducible-builds/diffoscope:latest}"
mkdir -p "$out"; out="$(realpath "$out")"
rm -rf "$out/a" "$out/b"; mkdir -p "$out/a" "$out/b"
(cd "$out/a" && unzip -q "$a"); (cd "$out/b" && unzip -q "$b")
for s in a b; do (cd "$out/$s" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$out/files-$s.sha256"; done
if cmp -s "$a" "$b"; then echo "zips identical: $(sha256sum < "$a" | cut -c1-64)"; else echo "zips differ"; fi
# sha256sum lines are "<64 hex>  <path>"; paths can hold spaces (an app's "<Name> GPU Helper"), so split by position
diff <(cut -c67- "$out/files-a.sha256") <(cut -c67- "$out/files-b.sha256") > "$out/only-in-one.txt" || true
python3 - "$out/files-a.sha256" "$out/files-b.sha256" > "$out/differing.txt" <<'PY'
import sys
a, b = ({l[66:].rstrip('\n'): l[:64] for l in open(p)} for p in sys.argv[1:3])
for path in sorted(set(a) & set(b)):
    if a[path] != b[path]:
        print(path)
PY
echo "files: $(wc -l < "$out/files-a.sha256") in a, $(wc -l < "$out/files-b.sha256") in b; $(wc -l < "$out/differing.txt") differ; $(grep -c '^[<>]' "$out/only-in-one.txt" || true) only in one"
mkdir -p "$out/diffoscope"
errors=0
while read -r f; do
  name=$(echo "${f#./}" | tr '/' '_')
  rc=0
  docker run --rm --network none -v "$out:/w:ro" -v "$out/diffoscope:/o" "$img" \
    --text "/o/$name.txt" --max-report-size 20000000 "/w/a/$f" "/w/b/$f" > "$out/diffoscope/$name.log" 2>&1 || rc=$?
  # diffoscope exits 1 when it found differences, as expected here; above 1 it could not compare (missing image, crash)
  if [ "$rc" -gt 1 ]; then
    echo "  $f: DIFFOSCOPE FAILED (exit $rc), no explanation: $out/diffoscope/$name.log"; errors=$((errors + 1))
  elif [ -f "$out/diffoscope/$name.txt" ]; then
    echo "  $f: $(wc -l < "$out/diffoscope/$name.txt") report lines"
  else
    echo "  $f: diffoscope (exit $rc) wrote no report"; errors=$((errors + 1))
  fi
done < "$out/differing.txt"
[ "$errors" -eq 0 ] || { echo "$errors differing files have no diffoscope explanation"; exit 3; }
