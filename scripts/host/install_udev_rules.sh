#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: $0 RULES_PATH GROUP [VENDOR_ID...]" >&2
  exit 2
fi

rules_path="$1"
group="$2"
shift 2

content="# Managed by LittleOS: USB access for Android ADB/Fastboot devices.
"
for vendor in "$@"; do
  content+="SUBSYSTEM==\"usb\", ATTR{idVendor}==\"${vendor}\", MODE=\"0666\", GROUP=\"${group}\"
"
done

printf '%s' "${content}" > "${rules_path}"
chmod 0644 "${rules_path}"

if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules
  udevadm trigger
fi
