#!/usr/bin/env bash
# Build omb (Firefox ESR for old Macs) from pinned public inputs.
#
#   build/build.sh <version> [phase ...]          e.g. build/build.sh 153.9.0esr
#
# Every input is named with its sha256 in build/locks/<version>.lock. The "fetch" phase downloads them (network on);
# every other phase runs in a container with the network off, so a build that passes proves the lock is complete.
#
# Phases (default: all, in this order):
#   image     build the container image from build/Containerfile
#   fetch     download every input in the lock and check its sha256              (network on)
#   prepare   verify the GPG signature, unpack source and toolchains, apply patches, write mozconfig, configure
#   compile   mach build
#   package   stage the .app, build legacy-support, link it where needed, check imports, write the zip
#
# Environment (all optional):
#   OMB_WORK   work folder for this build (default: <repo>/../omb-work/<version>); must be outside the repository
#   OMB_DL     download cache shared between builds (default: <repo>/../omb-dl)
#   OMB_INNER  path of the work folder inside the container (default /omb/w); change it to test path independence
#   OMB_JOBS   parallel jobs for mach (default: all cores)
#   FORCE=1    redo phases that already finished
#   OMB_REPO_COMMIT  repository commit for BUILDINFO.txt when building from an exported copy (default: git HEAD)
#   OMB_OS_EXPORTS, OMB_CHECK_OS: export lists for tests/static/check_app.py, and the macOS versions to check
#   OMB_SAFEBROWSING_KEYFILE, OMB_UPDATER, OMB_MAR_CHANNEL_ID, OMB_UPDATE_URL: passed to patches/hardening/services.mozconfig
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
here="$REPO/build"

log(){ echo "[$(date -u +%FT%TZ)] $*" >&2; }
die(){ log "ERROR: $*"; exit 1; }

# ---------------------------------------------------------------------------------------------------------------------
# Lock file: lines are "set NAME VALUE", "file NAME SHA256 URL [ROLE [OF]]", "git NAME COMMIT URL"
lock_set(){ awk -v n="$2" '$1=="set" && $2==n {print $3; f=1} END{exit !f}' "$1"; }
lock_lines(){ awk -v k="$2" '$1==k' "$1"; }
dl_name(){ local sha="$1" url="$2"; echo "${sha:0:16}-$(basename "${url%%\?*}")"; }

# =====================================================================================================================
# Host side
# =====================================================================================================================
host_main(){
  local version="${1:?usage: build/build.sh <version> [phase ...]}"; shift
  local lock="$here/locks/$version.lock"
  [ -f "$lock" ] || die "no lock file $lock"
  local work="${OMB_WORK:-$(dirname "$REPO")/omb-work/$version}" dl="${OMB_DL:-$(dirname "$REPO")/omb-dl}"
  local inner="${OMB_INNER:-/omb/w}"
  case "$work/" in "$REPO"/*) die "OMB_WORK must be outside the repository";; esac
  mkdir -p "$work/state" "$dl"
  local phases=("$@"); [ ${#phases[@]} -gt 0 ] || phases=(image fetch prepare compile package)
  local base snap image
  base="$(lock_set "$lock" CONTAINER_BASE)"; snap="$(lock_set "$lock" DEBIAN_SNAPSHOT)"
  image="omb-build:$(cat "$here/Containerfile" <(echo "$base $snap") | sha256sum | cut -c1-12)"
  for p in "${phases[@]}"; do
    case "$p" in
      image)
        if [ -n "${FORCE:-}" ] || ! docker image inspect "$image" >/dev/null 2>&1; then
          log "building container image $image"
          docker pull -q "$base" >&2
          docker build -t "$image" --build-arg BASE_IMAGE="$base" --build-arg SNAPSHOT="$snap" \
            -f "$here/Containerfile" "$here/tools" >&2
        fi
        docker image inspect --format '{{.Id}}' "$image" > "$work/state/image-id.txt"
        docker run --rm "$image" cat /etc/omb-packages.txt > "$work/state/image-packages.txt" ;;
      fetch)  run_in "$image" on  "$work" "$dl" "$inner" "$version" fetch ;;
      prepare|compile|package) run_in "$image" off "$work" "$dl" "$inner" "$version" "$p" ;;
      *) die "unknown phase $p" ;;
    esac
  done
  log "done: ${phases[*]}"
}

run_in(){
  local image="$1" net="$2" work="$3" dl="$4" inner="$5" version="$6" phase="$7"
  local netflag=(--network none) dlmode=ro
  [ "$net" = on ] && { netflag=(); dlmode=rw; }
  log "phase $phase (network $net)"
  # Inputs for patches/**/*.mozconfig (docs/SERVICES.md, docs/UPDATES.md); the key file is mounted read-only.
  local commit="${OMB_REPO_COMMIT:-$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)}"
  [ -z "$(git -C "$REPO" status --porcelain 2>/dev/null)" ] || commit="$commit (with uncommitted changes)"
  if [ "${OMB_UPDATER:-0}" = 1 ] && { [ -z "${OMB_MAR_CHANNEL_ID:-}" ] || [ -z "${OMB_UPDATE_URL:-}" ]; }; then
    die "OMB_UPDATER=1 needs OMB_MAR_CHANNEL_ID and OMB_UPDATE_URL (docs/UPDATES.md); refusing to build an updater without them"
  fi
  local extra=(-e OMB_REPO_COMMIT="$commit" -e OMB_UPDATER="${OMB_UPDATER:-0}" -e OMB_MAR_CHANNEL_ID="${OMB_MAR_CHANNEL_ID:-}" -e OMB_UPDATE_URL="${OMB_UPDATE_URL:-}")
  # Export lists of old macOS versions for the static check (tests/static; built from Apple's installers, not shipped)
  if [ -n "${OMB_OS_EXPORTS:-}" ]; then
    extra+=(-v "$(realpath "$OMB_OS_EXPORTS"):/omb/osexports:ro" -e OMB_CHECK_OS="${OMB_CHECK_OS:-10.10}")
  fi
  if [ -n "${OMB_SAFEBROWSING_KEYFILE:-}" ]; then
    extra+=(-v "$(realpath "$OMB_SAFEBROWSING_KEYFILE"):/omb/secrets/safebrowsing.key:ro" -e OMB_SAFEBROWSING_KEYFILE=/omb/secrets/safebrowsing.key)
  fi
  docker run --rm "${netflag[@]}" --user "$(id -u):$(id -g)" "${extra[@]}" \
    -e HOME="$inner/home" -e OMB_INNER="$inner" -e OMB_JOBS="${OMB_JOBS:-}" -e FORCE="${FORCE:-}" \
    -v "$REPO:/omb/repo:ro" -v "$dl:/omb/dl:$dlmode" -v "$work:$inner" \
    -w "$inner" "$image" nice -n 10 bash /omb/repo/build/build.sh --inside "$version" "$phase"
}

# =====================================================================================================================
# Container side
# =====================================================================================================================
R=/omb/repo; DL=/omb/dl
inside_main(){
  local version="$1" phase="$2"
  W="${OMB_INNER:-/omb/w}"; LOCK="$R/build/locks/$version.lock"; ST="$W/state"
  SRC="$W/src"; OBJ="$W/obj"; T="$W/toolchains"; STAGE="$W/stage"; OUT="$W/out"
  mkdir -p "$ST" "$HOME"
  export VERSION="$version"
  start_sampler "$phase"
  case "$phase" in
    fetch) ph fetch p_fetch ;;
    prepare) ph verify p_verify; ph unpack p_unpack; ph sdk p_sdk; ph rust_std p_rust_std; ph patch p_patch; ph configure p_configure ;;
    compile) ph compile p_compile ;;
    package) ph stage p_stage; ph legacy p_legacy; ph relink p_relink; ph check p_check; ph zip p_zip ;;
  esac
  stop_sampler "$phase"
}

# Each step runs once (FORCE=1 redoes it) and records wall, CPU and peak memory of its largest process.
ph(){
  local name="$1" fn="$2"
  [ -z "${FORCE:-}" ] && [ -f "$ST/$name.ok" ] && { log "step $name: already done"; return 0; }
  log "step $name"
  local t0; t0=$(date +%s)
  /usr/bin/time -f "%e\t%U\t%S\t%M" -o "$ST/$name.time" bash "$R/build/build.sh" --step "$VERSION" "$fn"
  printf '%s\t%s\t%s\t%s\n' "$name" "$t0" "$(date +%s)" "$(cat "$ST/$name.time")" >> "$ST/times.tsv"
  du -sk "$SRC" "$OBJ" "$T" "$STAGE" "$OUT" 2>/dev/null | awk -v s="$name" '{print s"\t"$0}' >> "$ST/disk.tsv" || true
  touch "$ST/$name.ok"
}

# Container memory: the largest anonymous (program) memory and page-cache use seen, sampled every 5 seconds.
start_sampler(){
  local cg=/sys/fs/cgroup
  [ -r "$cg/memory.stat" ] || return 0
  ( max_anon=0; max_all=0
    while sleep 5; do
      read -r anon file < <(awk '$1=="anon"{a=$2} $1=="file"{f=$2} END{print a+0, f+0}' "$cg/memory.stat")
      [ "$anon" -gt "$max_anon" ] && max_anon=$anon
      [ $((anon + file)) -gt "$max_all" ] && max_all=$((anon + file))
      printf 'anon_max_mb\t%d\tanon_plus_cache_max_mb\t%d\n' $((max_anon >> 20)) $((max_all >> 20)) > "$ST/mem-$1.tsv"
    done ) &
  SAMPLER=$!
}
stop_sampler(){ [ -n "${SAMPLER:-}" ] && kill "$SAMPLER" 2>/dev/null || true; }

step_env(){
  W="${OMB_INNER:-/omb/w}"; LOCK="$R/build/locks/$VERSION.lock"; ST="$W/state"
  SRC="$W/src"; OBJ="$W/obj"; T="$W/toolchains"; STAGE="$W/stage"; OUT="$W/out"
  MOZ_VER="$(lock_set "$LOCK" MOZ_VERSION)"
  # The macOS floors to package. Read here, where a missing LEGACY_MIN stops the build: inside "for f in $(floors)"
  # a failure would only give an empty list, and every package step would then do nothing and succeed.
  local extra
  FLOORS="$(lock_set "$LOCK" LEGACY_MIN)" || die "the lock has no LEGACY_MIN line"
  extra="$(lock_set "$LOCK" LEGACY_MIN_EXTRA 2>/dev/null)" || extra=""
  FLOORS="$FLOORS${extra:+ $extra}"
}
dlfile(){ # path of the downloaded file for lock entry NAME
  local line; line=$(awk -v n="$1" '$1=="file" && $2==n' "$LOCK") || true
  [ -n "$line" ] || die "no lock entry $1"
  set -- $line; echo "$DL/$(dl_name "$3" "$4")"
}

# ---- fetch ----------------------------------------------------------------------------------------------------------
p_fetch(){
  local kind name sha url rest f
  while read -r kind name sha url rest; do
    f="$DL/$(dl_name "$sha" "$url")"
    if [ -f "$f" ] && echo "$sha  $f" | sha256sum -c --status; then log "have $name"; continue; fi
    log "fetch $name <- $url"
    curl -fL --retry 5 --retry-delay 10 -o "$f.part" "$url"
    echo "$sha  $f.part" | sha256sum -c --status || die "sha256 mismatch for $name ($url): got $(sha256sum < "$f.part" | cut -c1-64)"
    mv "$f.part" "$f"
  done < <(lock_lines "$LOCK" file)
  while read -r kind name commit url rest; do
    local g="$DL/$name.git"
    [ -d "$g" ] || git init -q --bare "$g"
    if ! git -C "$g" cat-file -e "$commit^{commit}" 2>/dev/null; then
      log "fetch $name $commit <- $url"
      git -C "$g" fetch -q --depth=1 "$url" "$commit"
    fi
    [ "$(git -C "$g" rev-parse "$commit^{commit}")" = "$commit" ] || die "$name: commit $commit missing"
  done < <(lock_lines "$LOCK" git)
}

# ---- prepare --------------------------------------------------------------------------------------------------------
p_verify(){
  local kind name sha url rest f n=0
  while read -r kind name sha url rest; do
    f="$DL/$(dl_name "$sha" "$url")"
    echo "$sha  $f" | sha256sum -c --status || die "$name: missing or wrong sha256 ($f); run the fetch phase"
    n=$((n + 1))
  done < <(lock_lines "$LOCK" file)
  log "sha256 ok for $n files"
  # Each Mozilla toolchain must be the artifact its build task recorded in its chain-of-trust record.
  local role of cot want ncot=0
  while read -r kind name sha url role of rest; do
    [ "$role" = provenance ] || continue
    cot="$DL/$(dl_name "$sha" "$url")"
    want=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(*[v["sha256"] for k,v in d["artifacts"].items() if k.startswith("public/build/")])' "$cot")
    [ "$want" = "$(awk -v n="$of" '$1=="file" && $2==n {print $3}' "$LOCK")" ] || die "$of: sha256 differs from its chain-of-trust record"
    log "$of: matches task $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["taskId"])' "$cot") chain of trust"
    ncot=$((ncot + 1))
  done < <(lock_lines "$LOCK" file)
  # Every toolchain must have had its record checked: a lock without provenance lines would otherwise pass this loop.
  local ntc; ntc=$(awk '$1=="file" && $5=="toolchains"' "$LOCK" | wc -l)
  [ "$ntc" -gt 0 ] && [ "$ncot" -eq "$ntc" ] || die "$ncot chain-of-trust records checked for $ntc toolchains in the lock"
  # Mozilla's signature on the source tarball, from the key whose fingerprint the lock pins.
  local g; g=$(mktemp -d); local fpr; fpr="$(lock_set "$LOCK" MOZ_KEY_FPR)"
  gpg -q --homedir "$g" --import "$(dlfile mozilla-key)" 2>/dev/null
  gpg --homedir "$g" --status-fd 1 --verify "$(dlfile firefox-source-sig)" "$(dlfile firefox-source)" 2>/dev/null \
    | grep VALIDSIG > "$ST/gpg-status.txt" || true
  rm -rf "$g"
  [ "$(awk '{print $NF}' "$ST/gpg-status.txt")" = "$fpr" ] || die "source tarball is not signed by Mozilla key $fpr"
  log "GPG: source tarball signed by $fpr"
}

p_unpack(){
  rm -rf "$SRC" "$SRC.tmp" "$T"; mkdir -p "$SRC.tmp" "$T"
  tar -xf "$(dlfile firefox-source)" -C "$SRC.tmp"
  mv "$SRC.tmp"/firefox-*/ "$SRC"; rmdir "$SRC.tmp"
  local kind name sha url into rest
  while read -r kind name sha url into rest; do
    [ "$into" = toolchains ] || continue
    log "unpack $name"
    tar --zstd -xf "$DL/$(dl_name "$sha" "$url")" -C "$T"
  done < <(lock_lines "$LOCK" file)
  ls "$T" > "$ST/toolchains.txt"
  [ -s "$ST/toolchains.txt" ] || die "no toolchains unpacked (the lock lists no file with role toolchains)"
}

# The macOS SDK: Apple's Command Line Tools package (Mozilla pins the same URL and hash for this release), unpacked
# with Mozilla's own script from the source tree. Apple's licence does not allow passing the SDK on, so every builder
# fetches it from Apple.
p_sdk(){
  local sdkdir; sdkdir="$(lock_set "$LOCK" MACOS_SDK_PREFIX)"
  local out="$T/$(basename "$sdkdir")"
  rm -rf "$out"; mkdir -p "$out"
  local sha512; sha512="$(lock_set "$LOCK" MACOS_SDK_PKG_SHA512)"
  PYTHONPATH="$SRC/python/mozbuild" python3 -c '
import sys; sys.path.insert(0, sys.argv[1])
from importlib.machinery import SourceFileLoader
m = SourceFileLoader("unpack_sdk", sys.argv[1] + "/taskcluster/scripts/misc/unpack-sdk.py").load_module()
m.unpack_sdk("file://" + sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
' "$SRC" "$(dlfile macos-sdk-pkg)" "$sha512" "$sdkdir" "$out"
  [ -f "$out/SDKSettings.json" ] || [ -f "$out/SDKSettings.plist" ] || die "SDK unpack produced no SDKSettings"
}

# Rust's prebuilt standard library for x86_64-apple-darwin is compiled for Penryn CPUs (SSE4.1); the first Intel Macs
# that run 10.9 to 10.11 have Core 2 "Merom" CPUs without it. With RUST_STD=core2 this step rebuilds the standard
# library from the rust-src inside Mozilla's Rust toolchain, with that same stock compiler, for Core 2, and puts it in
# place of the prebuilt one. Its crates.io dependencies come from the lock (role stdcrate), checked by sha256.
p_rust_std(){
  local mode; mode="$(lock_set "$LOCK" RUST_STD)"
  [ "$mode" = core2 ] || { log "RUST_STD=$mode: using Rust's prebuilt standard library"; echo stock > "$ST/rust-std.txt"; return 0; }
  local rs="$T/rustc" b="$W/rust-std" v="$W/rust-std/vendor"
  local src="$rs/lib/rustlib/src/rust" lib="$rs/lib/rustlib/x86_64-apple-darwin/lib"
  rm -rf "$b"; mkdir -p "$v" "$b/crate/src" "$b/crate/.cargo" "$b/cargo-home"
  local kind name sha url role rest dir
  while read -r kind name sha url role rest; do
    [ "$role" = stdcrate ] || continue
    dir="$v/${name#crate-}"; mkdir -p "$dir"
    tar -xzf "$DL/$(dl_name "$sha" "$url")" -C "$dir" --strip-components=1
    python3 - "$dir" "$sha" <<'PY'
import hashlib, json, os, sys
d, pkg = sys.argv[1], sys.argv[2]
files = {}
for root, _, names in os.walk(d):
    for n in names:
        p = os.path.join(root, n)
        files[os.path.relpath(p, d)] = hashlib.sha256(open(p, 'rb').read()).hexdigest()
json.dump({'files': files, 'package': pkg}, open(os.path.join(d, '.cargo-checksum.json'), 'w'), sort_keys=True)
PY
  done < <(lock_lines "$LOCK" file)
  cp "$R/build/rust-std/Cargo.toml" "$b/crate/Cargo.toml"
  echo '#![no_std]' > "$b/crate/src/lib.rs"
  printf '[source.crates-io]\nreplace-with = "vendored"\n[source.vendored]\ndirectory = "%s"\n' "$v" > "$b/crate/.cargo/config.toml"
  # Build scripts run on Linux: link them with Mozilla's clang against Mozilla's Linux sysroot (the container has no cc).
  printf '#!/bin/sh\nexec "%s" --sysroot="%s" -fuse-ld=lld "$@"\n' "$T/clang/bin/clang" "$T/sysroot-x86_64-linux-gnu" > "$b/host-cc"
  chmod +x "$b/host-cc"
  local commit; commit=$("$rs/bin/rustc" -vV | awk '/^commit-hash:/{print $2}')
  ( cd "$b/crate"
    export CARGO_HOME="$b/cargo-home" RUSTC="$rs/bin/rustc" RUSTC_BOOTSTRAP=1 CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$b/host-cc" \
      MACOSX_DEPLOYMENT_TARGET="$(lock_set "$LOCK" DEPLOYMENT_TARGET)" \
      RUSTFLAGS="-C target-cpu=core2 -C embed-bitcode=yes -Z force-unstable-if-unmarked --remap-path-prefix=$src=/rustc/$commit --remap-path-prefix=$v=/rust/deps"
    "$rs/bin/cargo" build --offline --release --target x86_64-apple-darwin \
      -Zbuild-std=std,panic_abort,panic_unwind,proc_macro,test > "$ST/rust-std-build.log" 2>&1 ) \
    || { tail -30 "$ST/rust-std-build.log"; die "rebuilding the Rust standard library failed"; }
  ls "$lib" > "$ST/rust-std-prebuilt-files.txt"
  # Replace the prebuilt Rust libraries for this target (the sanitizer runtimes stay; they are not Rust code)
  find "$lib" -maxdepth 1 \( -name '*.rlib' -o -name '*.rmeta' -o -name 'libstd-*.dylib' \) -delete
  cp "$b/crate/target/x86_64-apple-darwin/release/deps/"lib*.rlib "$b/crate/target/x86_64-apple-darwin/release/deps/"lib*.rmeta "$lib/"
  rm -f "$lib"/libomb_std-*
  (cd "$lib" && sha256sum *.rlib) > "$ST/rust-std.txt"
  log "Rust standard library rebuilt for Core 2: $(ls "$lib"/*.rlib | wc -l) crates"
}

p_patch(){
  cd "$SRC"
  [ -f "$R/patches/series" ] || die "no patches/series"
  local p n=0
  while read -r p; do
    case "$p" in ''|'#'*) continue;; esac
    git apply --binary --whitespace=nowarn -p1 "$R/patches/$p" || die "patch $p does not apply"
    n=$((n + 1))
  done < "$R/patches/series"
  log "applied $n patches from patches/series"
  echo "series $(sha256sum "$R/patches/series" | cut -c1-64) $n" > "$ST/patches.txt"
  # Branding: brand/render.py writes browser/branding/omb from brand/brand.conf and brand/template.
  if [ -f "$R/brand/render.py" ]; then
    rm -rf browser/branding/omb; python3 -I "$R/brand/render.py" --src "$SRC" || die "brand/render.py failed"
  fi
}

p_configure(){
  cd "$SRC"
  brand_env
  export OMB_TOOLCHAINS="$T" OMB_OBJ="$OBJ" OMB_SDK="$T/$(basename "$(lock_set "$LOCK" MACOS_SDK_PREFIX)")" OMB_BUILD_ROOT="$W"
  export MOZ_BUILD_DATE="$(lock_set "$LOCK" BUILD_DATE)" OMB_DEPLOYMENT_TARGET="$(lock_set "$LOCK" DEPLOYMENT_TARGET)"
  export MOZCONFIG="$R/build/mozconfig" MOZBUILD_STATE_PATH="$W/mozbuild" MACH_BUILD_PYTHON_NATIVE_PACKAGE_SOURCE=none OMB_REPO="$R"
  export DISABLE_TELEMETRY=1
  ./mach --no-interactive configure
  python3 - "$OBJ/config.status" > "$ST/config-summary.txt" <<'PY' || true
import re, sys
s = open(sys.argv[1]).read()
for k in ['MOZ_APP_NAME', 'MOZ_APP_DISPLAYNAME', 'MOZ_MACBUNDLE_ID', 'MOZ_APP_PROFILE', 'MOZ_APP_VENDOR',
          'MOZ_BRANDING_DIRECTORY', 'MOZ_SANDBOX', 'MOZ_REQUIRE_SIGNING', 'MOZ_UPDATER', 'MOZ_UPDATE_CHANNEL',
          'MOZ_CRASHREPORTER', 'MOZ_USING_WASM_SANDBOXING', 'MOZ_LEGACY_MACOS', 'MACOS_SDK_DIR']:
    m = re.search(r"'%s': (.*?),\n" % k, s)
    print(k, m.group(1) if m else '(unset)')
PY
}

# Names come from brand/brand.conf; brand/render.py writes the branding folder from it in the patch step.
brand_env(){
  [ -f "$R/brand/brand.conf" ] && [ -f "$R/brand/render.py" ] || die "brand/brand.conf or brand/render.py missing"
  set -a; . "$R/brand/brand.conf"; set +a
  export OMB_BRANDING_DIR="browser/branding/omb"
  export OMB_APP_NAME="$(echo "${APP_NAME:-$BRAND_SHORT}" | tr 'A-Z ' 'a-z-')"
}

# ---- compile --------------------------------------------------------------------------------------------------------
mach_env(){
  cd "$SRC"; brand_env
  export OMB_TOOLCHAINS="$T" OMB_OBJ="$OBJ" OMB_SDK="$T/$(basename "$(lock_set "$LOCK" MACOS_SDK_PREFIX)")" OMB_BUILD_ROOT="$W"
  export MOZ_BUILD_DATE="$(lock_set "$LOCK" BUILD_DATE)" OMB_DEPLOYMENT_TARGET="$(lock_set "$LOCK" DEPLOYMENT_TARGET)"
  export MOZCONFIG="$R/build/mozconfig" MOZBUILD_STATE_PATH="$W/mozbuild" MACH_BUILD_PYTHON_NATIVE_PACKAGE_SOURCE=none OMB_REPO="$R"
  export DISABLE_TELEMETRY=1
}
p_compile(){ mach_env; ./mach --no-interactive build ${OMB_JOBS:+-j"$OMB_JOBS"}; }

# ---- package --------------------------------------------------------------------------------------------------------
# One compiled app, packaged once per legacy-support floor: LEGACY_MIN (the main zip) and, when set, LEGACY_MIN_EXTRA
# (a second zip for an older macOS). The app's own binaries are the same in both; only the shim and which binaries
# load it differ. $STAGE keeps the app as Mozilla's packager staged it; $W/app-<floor> holds each finished copy.
floors(){ echo "$FLOORS"; }   # set in step_env
appdir(){ echo "$W/app-$1"; }
zipbase(){ # file-name stem for a floor's release files
  if [ "$1" = "$(lock_set "$LOCK" LEGACY_MIN)" ]; then echo "${BRAND_SHORT}-${MOZ_VER}"; else echo "${BRAND_SHORT}-${MOZ_VER}-macos$1"; fi
}

p_stage(){
  mach_env
  make -C "$OBJ/browser/installer" stage-package >"$ST/stage-package.log" 2>&1 || { tail -40 "$ST/stage-package.log"; die "stage-package failed"; }
  local app; app=$(ls -d "$OBJ"/dist/"$OMB_APP_NAME"/*.app 2>/dev/null | head -1) || true
  [ -n "$app" ] || die "no .app staged under $OBJ/dist/$OMB_APP_NAME"
  rm -rf "$STAGE"; mkdir -p "$STAGE"; cp -a "$app" "$STAGE/"
  basename "$app" > "$ST/app-name.txt"
}

llvm(){ echo "$T/clang/bin/llvm-$1"; }
p_legacy(){
  local g="$DL/legacy-support.git" commit sdk floor
  commit="$(awk '$1=="git" && $2=="legacy-support"{print $3}' "$LOCK")"
  sdk="$T/$(basename "$(lock_set "$LOCK" MACOS_SDK_PREFIX)")"
  for floor in $(floors); do
    local ls="$W/legacy-support-$floor"; rm -rf "$ls"; mkdir -p "$ls"
    git -C "$g" archive "$commit" | tar -x -C "$ls"
    # Below 10.10 the shim also supplies CCRandomGenerateBytes, which Rust's standard library calls (build/shim/).
    if [ "$(printf '%s\n' "$floor" 10.10 | sort -V | head -1)" != 10.10 ]; then cp "$R/build/shim/omb_ccrandom.c" "$ls/src/"; fi
    local x="--target=x86_64-apple-macos$floor -isysroot $sdk -ffile-prefix-map=$ls=/legacy-support"
    # The install name is set at link time: llvm-install-name-tool cannot rewrite a library that re-exports another
    # (LC_REEXPORT_DYLIB), which this one does with libSystem.
    make -C "$ls" -j"$(nproc)" syslib CC="$T/clang/bin/clang $x" CXX="$T/clang/bin/clang++ $x" CFLAGS="-Os" CXXFLAGS="-Os" \
      LDFLAGS="$x -fuse-ld=lld" SYSREEXPORTFLAG="-Wl,-reexport_library,$sdk/usr/lib/libSystem.B.tbd" \
      BUILDSYSLIBFLAGS="-dynamiclib -headerpad_max_install_names -install_name @loader_path/libMacportsLegacySystem.B.dylib -current_version 1.0 -compatibility_version 1.0" \
      ARX="$(llvm ar)" SED=sed GREP=grep CP=cp > "$ST/legacy-build-$floor.log" 2>&1 \
      || { tail -40 "$ST/legacy-build-$floor.log"; die "legacy-support build for $floor failed"; }
    mkdir -p "$W/shim-$floor"; cp "$ls/lib/libMacportsLegacySystem.B.dylib" "$W/shim-$floor/"
  done
}

# Link the shim into each binary that imports a function the shim itself defines (legacy-support defines exactly the
# functions its target OS lacks, so that list needs no copy of Apple's libraries).
p_relink(){
  local floor name; name="$(cat "$ST/app-name.txt")"
  for floor in $(floors); do
    local dir; dir="$(appdir "$floor")"; rm -rf "$dir"; mkdir -p "$dir"; cp -a "$STAGE/$name" "$dir/"
    local app="$dir/$name" macos="$dir/$name/Contents/MacOS" out="$ST/relinked-$floor.txt"
    cp "$W/shim-$floor/libMacportsLegacySystem.B.dylib" "$macos/"
    "$(llvm nm)" -g --defined-only -j "$macos/libMacportsLegacySystem.B.dylib" | sort -u > "$ST/shim-defines-$floor.txt"
    : > "$out"
    while IFS= read -r -d '' bin; do
      [ "$bin" = "$macos/libMacportsLegacySystem.B.dylib" ] && continue
      is_macho "$bin" || continue
      # Read the list first, then search it: with pipefail, "objdump | grep -q" fails whenever grep exits at its first
      # match while objdump is still writing (SIGPIPE), and the binary was then skipped without a word. XUL, which
      # loads the most libraries, lost that race in the 10.10 package of 2026-12-18 and kept binding libSystem.
      local deps; deps=$("$(llvm objdump)" --macho --dylibs-used "$bin") || die "llvm-objdump cannot read $bin"
      grep -q '/usr/lib/libSystem.B.dylib' <<<"$deps" || continue
      local need
      need=$("$(llvm nm)" -u -j "$bin" | sort -u | comm -12 - "$ST/shim-defines-$floor.txt" | tr '\n' ' ') \
        || die "listing what $bin imports failed (llvm-nm, or comm: both lists must sort in the same locale)"
      [ -n "$need" ] || continue
      local rel; rel=$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], os.path.dirname(sys.argv[2])))' "$macos" "$bin")
      local to="@loader_path/libMacportsLegacySystem.B.dylib"; [ "$rel" = "." ] || to="@loader_path/$rel/libMacportsLegacySystem.B.dylib"
      "$(llvm install-name-tool)" -change /usr/lib/libSystem.B.dylib "$to" "$bin"
      printf '%s\t%s\n' "${bin#$app/}" "$need" >> "$out"
    done < <(find "$app" -type f -print0 | sort -z)
    log "macOS $floor: legacy-support linked into $(wc -l < "$out") binaries (state/relinked-$floor.txt)"
    relink_verify "$app" "$floor"
  done
}

# Checked afresh after relinking, not trusting the loop above: no Mach-O file in the package may still bind, through
# libSystem, a function the shim defines (those are the functions macOS $floor lacks). Catches any skipped binary.
relink_verify(){
  local app="$1" floor="$2" bin n=0 bad=0
  while IFS= read -r -d '' bin; do
    [ "$(basename "$bin")" = libMacportsLegacySystem.B.dylib ] && continue
    is_macho "$bin" || continue
    n=$((n + 1))
    local deps; deps=$("$(llvm objdump)" --macho --dylibs-used "$bin") || die "llvm-objdump cannot read $bin"
    grep -q '/usr/lib/libSystem.B.dylib' <<<"$deps" || continue
    local need
    need=$("$(llvm nm)" -u -j "$bin" | sort -u | comm -12 - "$ST/shim-defines-$floor.txt" | tr '\n' ' ') \
      || die "listing what $bin imports failed (llvm-nm, or comm: both lists must sort in the same locale)"
    if [ -n "$need" ]; then log "STILL BOUND TO libSystem in the $floor package: ${bin#$app/}: $need"; bad=$((bad + 1)); fi
  done < <(find "$app" -type f -print0 | sort -z)
  [ "$n" -gt 0 ] || die "no Mach-O files found in $app"
  [ "$bad" -eq 0 ] || die "$bad binaries in the $floor package still import from libSystem functions macOS $floor lacks"
  log "macOS $floor: verified: none of $n Mach-O files binds a shim function to libSystem"
}

# A Mach-O file (64-bit Intel, or universal). The magic goes into a variable first: no early-exiting reader in a pipe.
is_macho(){
  local magic; magic=$(head -c4 "$1" | od -An -tx1)
  case "$magic" in *"cf fa ed fe"*|*"ca fe ba be"*) return 0 ;; *) return 1 ;; esac
}

# Checks built into the build: Rust standard-library code must stay within the Core 2 instruction set, and every binary
# the static checker (tests/static) knows how to read must find every symbol it binds on the OS versions checked.
p_check(){
  local xul="$OBJ/dist/bin/XUL"   # the unstripped XUL; the app's copy is stripped
  if PATH="$T/clang/bin:$PATH" python3 "$R/build/tools/isa-check.py" "$xul" > "$ST/isa-check.txt"; then
    log "isa-check: Rust standard-library code in XUL stays within Core 2"
  elif [ "$(cat "$ST/rust-std.txt" 2>/dev/null)" = stock ]; then
    log "isa-check: $(head -1 "$ST/isa-check.txt") (expected with RUST_STD=stock: the app needs SSE4.1, so no Core 2 Macs)"
  else
    cat "$ST/isa-check.txt"; die "instructions above the Core 2 baseline in Rust standard-library code"
  fi
  # Audio remoting's wake-up (patches/hardening/sandbox-03) must be in the machine code: without it audio and
  # about:support hang on macOS 10.12 and earlier with the sandbox on.
  [ -f "$R/tests/sandbox/xul_waker.py" ] || die "tests/sandbox/xul_waker.py is missing; the audio wake-up check cannot run"
  local w=0; python3 "$R/tests/sandbox/xul_waker.py" "$xul" > "$ST/xul-waker.txt" 2>&1 || w=$?
  case "$w" in
    0) log "xul-waker: sandbox-03's wake-up is in XUL" ;;
    1) cat "$ST/xul-waker.txt"; die "XUL lacks sandbox-03's wake-up (audio remoting would hang on 10.12 and earlier)" ;;
    *) cat "$ST/xul-waker.txt"; die "xul_waker.py could not find mio's wake-up code in XUL; read tests/sandbox/xul_waker.py" ;;
  esac
  if [ -d /omb/osexports ] && [ -f "$R/tests/static/check_app.py" ]; then
    local os floor args=(); for os in ${OMB_CHECK_OS:-10.10}; do args+=(--os "$os"); done
    for floor in $(floors); do
      python3 "$R/tests/static/check_app.py" "$(appdir "$floor")/$(cat "$ST/app-name.txt")" "${args[@]}" --db /omb/osexports \
        --json "$ST/static-check-$floor.json" > "$ST/static-check-$floor.txt" 2>&1 \
        || { tail -40 "$ST/static-check-$floor.txt"; die "static check failed for the $floor package on macOS ${OMB_CHECK_OS:-10.10}"; }
      log "static check passed for the $floor package on macOS ${OMB_CHECK_OS:-10.10}"
    done
  else
    [ -f "$R/tests/static/check_app.py" ] || die "tests/static/check_app.py is missing"
    log "WARNING: static check NOT RUN: set OMB_OS_EXPORTS to a folder of export lists (tests/static/README.md)"
    echo "not run: no export lists were given (OMB_OS_EXPORTS)" > "$ST/static-check-not-run.txt"
  fi
}

p_zip(){
  brand_env
  local name epoch floor app; name="$(cat "$ST/app-name.txt")"
  epoch="$(lock_set "$LOCK" SOURCE_DATE_EPOCH)"
  rm -rf "$OUT"; mkdir -p "$OUT"
  for floor in $(floors); do
    local base zip dir; base="$(zipbase "$floor")"; zip="$base-macos-x86_64.zip"; dir="$(appdir "$floor")"
    [ "$floor" = "$(lock_set "$LOCK" LEGACY_MIN)" ] || zip="$base-x86_64.zip"
    python3 "$R/build/tools/detzip.py" "$dir" "$name" "$OUT/$zip" "$epoch"
    (cd "$OUT" && sha256sum "$zip" > "$zip.sha256")
    # What a rebuild must match, file by file (docs/VERIFY.md, check 3)
    (cd "$dir" && find "$name" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$OUT/$base.app-files.sha256"
    log "wrote $OUT/$zip (macOS $floor and later)"
  done
  # The same binaries before stripping, so crash and hang samples from the shipped app can be named (same LC_UUID).
  mkdir -p "$OUT/unstripped"
  local f
  for f in "$OBJ"/dist/bin/*; do
    if [ -f "$f" ] && is_macho "$f"; then cp "$f" "$OUT/unstripped/"; fi
  done
  [ -f "$OUT/unstripped/XUL" ] || die "no unstripped XUL copied to out/unstripped"
  {
    echo "app: $name from Mozilla Firefox $MOZ_VER"
    echo "source: $(awk '$1=="file" && $2=="firefox-source" {print $4" sha256 "$3}' "$LOCK")"
    echo "repository commit: ${OMB_REPO_COMMIT:-unknown}"
    echo "lock: build/locks/$VERSION.lock sha256 $(sha256sum < "$LOCK" | cut -c1-64)"
    echo "patch series: $(cat "$ST/patches.txt")"
    echo "container: $(lock_set "$LOCK" CONTAINER_BASE) + Debian snapshot $(lock_set "$LOCK" DEBIAN_SNAPSHOT), packages sha256 $(sha256sum < /etc/omb-packages.txt | cut -c1-64)"
    echo "rust standard library: $(lock_set "$LOCK" RUST_STD)"
    for floor in $(floors); do
      if [ -f "$ST/static-check-$floor.json" ]; then echo "static check, $floor package: passed on macOS ${OMB_CHECK_OS:-10.10}"
      else echo "static check, $floor package: NOT RUN"; fi
    done
    for floor in $(floors); do
      echo "legacy-support floor $floor: $(sha256sum "$W/shim-$floor/libMacportsLegacySystem.B.dylib" | cut -c1-64)"
    done
    (cd "$OUT" && cat ./*.zip.sha256 | sed 's/^/zip sha256: /')
  } > "$OUT/BUILDINFO.txt"
  du -sk "$(appdir "$(lock_set "$LOCK" LEGACY_MIN)")/$name" "$OUT"/*.zip > "$ST/sizes.txt"
}

# =====================================================================================================================
dispatch(){
  case "${1:-}" in
    --inside) shift; inside_main "$@" ;;
    --step) shift; VERSION="$1"; step_env; "$2" ;;
    *) host_main "$@" ;;
  esac
}
# One line, so a running build never reads past it even if this file is edited meanwhile (bash reads scripts lazily).
dispatch "$@"; exit $?
