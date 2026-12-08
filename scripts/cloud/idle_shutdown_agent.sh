#!/usr/bin/env bash
set -Eeuo pipefail

state_file="/etc/littleos/idle.json"
idle_minutes=60
if [[ -f "${state_file}" ]]; then
  configured="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("idle_minutes", 60))' "${state_file}")"
  idle_minutes="${configured}"
fi

if [[ "${idle_minutes}" -le 0 ]]; then
  echo "idle shutdown disabled"
  exit 0
fi

while true; do
  active_builds="$(systemctl list-units --type=service --state=active --no-legend --plain 'littleos-build-*' | wc -l)"
  ssm_sessions="$(pgrep -fc 'session-manager-plugin|ssm-session-worker' || true)"
  if [[ "${active_builds}" -eq 0 && "${ssm_sessions}" -eq 0 ]]; then
    if [[ -f /run/littleos-idle-since ]]; then
      since="$(cat /run/littleos-idle-since)"
    else
      since="$(date +%s)"
      echo "${since}" > /run/littleos-idle-since
    fi
    now="$(date +%s)"
    if (( now - since >= idle_minutes * 60 )); then
      echo "idle threshold reached; stopping instance"
      shutdown -h now
    fi
  else
    rm -f /run/littleos-idle-since
  fi
  sleep 60
done
