#!/bin/sh
# Symlinks the add-on into Anki's add-ons folder for development. Restart Anki afterwards.
set -e
SRC="$(cd "$(dirname "$0")/.." && pwd)/anki_ai"
DEST="$HOME/Library/Application Support/Anki2/addons21/anki_ai"
if [ -e "$DEST" ] && [ ! -L "$DEST" ]; then echo "$DEST exists and is not a symlink; remove it first."; exit 1; fi
ln -sfn "$SRC" "$DEST"
echo "Linked $DEST -> $SRC"
