#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 GROUP USER" >&2
  exit 2
fi

group="$1"
user="$2"

if ! getent group "${group}" >/dev/null 2>&1; then
  groupadd "${group}"
fi

if ! id -nG "${user}" | tr ' ' '\n' | grep -qx "${group}"; then
  usermod -aG "${group}" "${user}"
  echo "added ${user} to ${group}; a re-login may be required"
else
  echo "${user} is already a member of ${group}"
fi
