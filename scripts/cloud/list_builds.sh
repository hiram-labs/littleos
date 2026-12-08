#!/usr/bin/env bash
set -Eeuo pipefail

systemctl list-units --type=service --state=active --no-legend --plain 'littleos-build-*' \
  | awk '{print $1}' \
  | sed -e 's/^littleos-build-//' -e 's/\.service$//' \
  | grep -E '^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$' || true
