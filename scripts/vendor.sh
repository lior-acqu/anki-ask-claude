#!/bin/sh
# Downloads the Anthropic Python SDK into anki_ai/vendor (needed only for the API-key backend).
# Defaults match Anki 25.x on Apple Silicon; override e.g. PLATFORM=macosx_10_13_x86_64.
set -e
cd "$(dirname "$0")/.."
PYVER="${PYVER:-3.13}"
PLATFORM="${PLATFORM:-macosx_11_0_arm64}"
rm -rf anki_ai/vendor
python3 -m pip install --quiet --target anki_ai/vendor --only-binary=:all: \
  --python-version "$PYVER" --platform "$PLATFORM" --implementation cp anthropic
rm -rf anki_ai/vendor/bin anki_ai/vendor/__pycache__
echo "Vendored anthropic for Python $PYVER / $PLATFORM"
