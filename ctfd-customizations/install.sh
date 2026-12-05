#!/usr/bin/env bash
# Copies the sambisa theme and the proxmox_instances plugin into a CTFd checkout.
set -euo pipefail
TARGET="${1:?usage: ./install.sh /path/to/CTFd   (the folder that contains CTFd/__init__.py)}"
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$TARGET/CTFd/__init__.py" ] || { echo "error: $TARGET is not a CTFd checkout" >&2; exit 1; }
mkdir -p "$TARGET/CTFd/themes" "$TARGET/CTFd/plugins"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/themes/sambisa/" "$TARGET/CTFd/themes/sambisa/"
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' \
  "$HERE/plugins/proxmox_instances/" "$TARGET/CTFd/plugins/proxmox_instances/"
echo "Installed theme 'sambisa' and plugin 'proxmox_instances' into $TARGET/CTFd"
echo "Next: set the PROXMOX_* variables (see README.md), then rebuild/restart CTFd."
