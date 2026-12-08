#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")" && pwd)"
data="${STREAMCONTROLLER_DATA:-$HOME/.var/app/com.core447.StreamController/data}"
dest="$data/plugins/com_misza_herd"
binary="$root/build/herdr-deck-client"

if [[ ! -x $binary ]]; then
  "$root/herdr-client/build.sh"
fi

mkdir -p "$dest" "$data/pages" "$HOME/.local/bin"
install -m 755 "$binary" "$HOME/.local/bin/herdr-deck-client"
rsync -a --exclude __pycache__ --exclude '*.pyc' "$root/com_misza_herd/" "$dest/"
if [[ ! -e $data/pages/HERD.json ]]; then
  cp "$root/pages/HERD.json" "$data/pages/"
fi
echo "Installed $dest and ~/.local/bin/herdr-deck-client"

echo "Reload StreamController when ready. In the existing Herdr terminal, detach the client, then run: herdr-deck-client client"
