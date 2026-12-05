#!/usr/bin/env bash
# Copies the sambisa theme and the LabForge plugin into a CTFd checkout.
set -euo pipefail
TARGET="${1:?usage: ./install.sh /path/to/CTFd   (the folder that contains CTFd/__init__.py)}"
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$TARGET/CTFd/__init__.py" ] || { echo "error: $TARGET is not a CTFd checkout" >&2; exit 1; }
mkdir -p "$TARGET/CTFd/themes" "$TARGET/CTFd/plugins"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/themes/sambisa/" "$TARGET/CTFd/themes/sambisa/"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/plugins/labforge/" "$TARGET/CTFd/plugins/labforge/"
# The plugin used to be called proxmox_instances. Remove the old copy so both don't load;
# LabForge migrates its tables and challenges on first start.
OLD="$TARGET/CTFd/plugins/proxmox_instances"
if [ -d "$OLD" ] && [ -f "$OLD/__init__.py" ]; then
  rm -rf -- "$OLD"
  echo "Removed the old plugin folder $OLD (data is kept in the database)."
fi
echo "Installed theme 'sambisa' and plugin 'labforge' into $TARGET/CTFd"
echo "Next: set the PROXMOX_* variables (see README.md), then rebuild/restart CTFd."
