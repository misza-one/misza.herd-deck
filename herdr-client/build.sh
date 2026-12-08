#!/usr/bin/env bash
# Build a separate Linux client. Do not replace /usr/bin/herdr or restart any session.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
output=$(realpath -m -- "${1:-$here/../build/herdr-deck-client}")
commit=2ecf19a92fc3a7fff75b6ce3655ef04f4625ec01 # v0.9.5
sha256=cbd4354f1c44530d9f094c2797380208c50f19b4d6350b6e5206e220133c3168
if [[ $(uname -s) != Linux || $("${ZIG:-zig}" version) != 0.16.0 ]]; then
    echo 'Build on Linux with Rust >=1.96.1, a C toolchain, and Zig 0.16.0 (ZIG may be an absolute path).' >&2
    exit 1
fi
command -v cargo >/dev/null || { echo 'Missing cargo: install a Rust toolchain first.' >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl --fail --location --silent --show-error "https://codeload.github.com/herdrdev/herdr/tar.gz/$commit" -o "$work/source.tar.gz"
(cd "$work" && printf '%s  source.tar.gz\n' "$sha256" | sha256sum --check && tar -xzf source.tar.gz)
cd "$work/herdr-$commit"
patch --fuzz=0 -p1 < "$here/client.patch"
cp -- "$here/deck.rs" src/client/shell/deck.rs
CARGO_TARGET_DIR="$work/target" cargo build --locked --release --bin herdr
mkdir -p -- "$(dirname -- "$output")"
install -m 755 -- "$work/target/release/herdr" "$output"
printf 'Built %s. Attach from your existing terminal: %q client\n' "$output" "$output"
