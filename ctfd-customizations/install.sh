#!/usr/bin/env bash
# Copies the sambisa theme and the ATLAS plugin (Automated Training Lab Allocation System)
# into a CTFd checkout.
set -euo pipefail
TARGET="${1:?usage: ./install.sh /path/to/CTFd   (the folder that contains CTFd/__init__.py)}"
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$TARGET/CTFd/__init__.py" ] || { echo "error: $TARGET is not a CTFd checkout" >&2; exit 1; }
mkdir -p "$TARGET/CTFd/themes" "$TARGET/CTFd/plugins"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/themes/sambisa/" "$TARGET/CTFd/themes/sambisa/"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/plugins/atlas/" "$TARGET/CTFd/plugins/atlas/"
# Earlier names of this plugin. Remove old copies so two versions don't load at once;
# ATLAS moves their tables and challenges over on first start (data is kept).
for old in proxmox_instances labforge; do
  OLD="$TARGET/CTFd/plugins/$old"
  if [ -d "$OLD" ] && [ -f "$OLD/__init__.py" ]; then
    rm -rf -- "$OLD"
    echo "Removed the old plugin folder $OLD (its data stays in the database)."
  fi
done
echo "Installed theme 'sambisa' and plugin 'atlas' into $TARGET/CTFd"
echo "Next: set the PROXMOX_* variables (see README.md), then rebuild/restart CTFd."
