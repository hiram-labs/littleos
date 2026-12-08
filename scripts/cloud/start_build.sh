#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 BUILD_ID REQUEST_B64" >&2
  exit 2
fi

build_id="$1"
request_b64="$2"

if [[ ! "${build_id}" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$ ]]; then
  echo "invalid build id" >&2
  exit 2
fi

unit="littleos-build-${build_id}"
if systemctl is-active --quiet "${unit}"; then
  echo "build unit already active: ${unit}" >&2
  exit 1
fi

install -d -m 0755 /var/lib/littleos/requests
printf '%s' "${request_b64}" | base64 -d > "/var/lib/littleos/requests/${build_id}.json"
chown littleos:littleos "/var/lib/littleos/requests/${build_id}.json"

systemd-run \
  --unit="${unit}" \
  --uid=littleos \
  --gid=littleos \
  --collect \
  --property=WorkingDirectory=/opt/littleos \
  --property=StandardOutput=journal \
  --property=StandardError=journal \
  bash /opt/littleos/scripts/cloud/run_build.sh "${build_id}"
