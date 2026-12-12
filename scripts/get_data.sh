#!/usr/bin/env bash
# Download the knowledge base (jo.zip) and the search index (chroma.zip), check them, extract them.
#
#   bash scripts/get_data.sh
#
# Result: data/db/jo.sqlite and data/chroma/  (what the workbench reads, see SETUP.md).
# The zips come from the repository's GitHub Release "data-v1"; set DATA_URL to use another place.
# A zip already in data/ is reused (no download) when its checksum is right.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$ROOT/data"
BASE_URL="${DATA_URL:-https://github.com/AhlemToubrinet/algerian-legal-workbench/releases/download/data-v1}"
BASE_URL="${BASE_URL%/}"

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

mkdir -p "$DATA"
while read -r name want; do
  zip="$DATA/$name"
  if [ -f "$zip" ] && [ "$(sha "$zip")" = "$want" ]; then
    echo "$name : already here, checksum OK"; continue
  fi
  echo "$name : downloading from $BASE_URL/$name ..."
  curl -fL --retry 3 -o "$zip.part" "$BASE_URL/$name"
  got="$(sha "$zip.part")"
  if [ "$got" != "$want" ]; then
    rm -f "$zip.part"
    echo "$name : wrong checksum ($got). The download is incomplete or the file changed." >&2; exit 1
  fi
  mv -f "$zip.part" "$zip"
  echo "$name : downloaded, checksum OK"
done <<'EOF'
jo.zip e74fd01b4d59762f502b4ec2e582c33180f8a8e7739744cd7eb9180919877072
chroma.zip ae75ac52cd44be598abcdb3611289a55758282f9926cdaa34392d7e3bd0aee4d
EOF

echo "extracting ..."
mkdir -p "$DATA/db"
unzip -oq "$DATA/jo.zip" -d "$DATA/db"
unzip -oq "$DATA/chroma.zip" -d "$DATA"
[ -f "$DATA/db/jo.sqlite" ] && [ -f "$DATA/chroma/chroma.sqlite3" ] \
  || { echo "extraction failed: data/db/jo.sqlite or data/chroma/ is missing" >&2; exit 1; }
echo "done: data/db/jo.sqlite and data/chroma/ are ready"
