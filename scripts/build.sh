#!/bin/sh
# Builds dist/ask_claude.ankiaddon (install via Tools → Add-ons → Install from file, or double-click).
set -e
cd "$(dirname "$0")/.."
[ -d anki_ai/vendor/anthropic ] || ./scripts/vendor.sh
mkdir -p dist
rm -f dist/ask_claude.ankiaddon
cd anki_ai
zip -qr ../dist/ask_claude.ankiaddon . -x "*__pycache__*" "*.pyc" "meta.json" "user_files/api_key.txt" ".DS_Store" "._*" "*/._*"
cd ..
echo "Built dist/ask_claude.ankiaddon ($(du -h dist/ask_claude.ankiaddon | cut -f1))"
