#!/usr/bin/env bash
# Build the mio wake-up test for macOS against the mio a Firefox source tree vendors.
#   build.sh SRC OUT        SRC: a Firefox tree (patched or Mozilla's own), OUT: the binary to write
# Needs rustc/cargo with the x86_64-apple-darwin target, and a macOS linker: set OMB_MAC_LINKER to a script that
# runs clang --target=x86_64-apple-macos10.9 -isysroot <SDK> -fuse-ld=lld "$@" (the build recipe's toolchains have
# all three). Builds offline from SRC/third_party/rust.
set -euo pipefail
src=$(cd "$1" && pwd); out=$2
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -r "$here/Cargo.toml" "$here/src" "$work/"
cat >> "$work/Cargo.toml" <<EOT
[patch.crates-io]
wasi_0_11 = { package = "wasi", path = "$src/build/rust/wasi" }
windows-targets = { path = "$src/build/rust/windows-targets" }
windows-link = { path = "$src/build/rust/windows-link" }
EOT
mkdir -p "$work/.cargo"
cat > "$work/.cargo/config.toml" <<EOT
[source.crates-io]
replace-with = "vendored"
[source.vendored]
directory = "$src/third_party/rust"
EOT
(cd "$work" && CARGO_HOME="$work/cargo-home" CARGO_TARGET_X86_64_APPLE_DARWIN_LINKER="${OMB_MAC_LINKER:?set OMB_MAC_LINKER}" \
  cargo build --offline --release --target x86_64-apple-darwin -q)
cp "$work/target/x86_64-apple-darwin/release/waker-test" "$out"
echo "$out from $(sha256sum "$src/third_party/rust/mio/src/sys/unix/selector/kqueue.rs" | cut -c1-12) kqueue.rs"
