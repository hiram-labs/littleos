#!/usr/bin/env bash
set -Eeuo pipefail

state_file="/etc/littleos/idle.json"
if [[ -f "${state_file}" ]]; then
  cat "${state_file}"
  exit 0
fi

printf '{"enabled":true,"idle_minutes":60,"last_activity_epoch":0}\n'
