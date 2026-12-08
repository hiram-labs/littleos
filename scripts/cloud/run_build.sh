#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 BUILD_ID" >&2
  exit 2
fi

build_id="$1"
request="/var/lib/littleos/requests/${build_id}.json"

if [[ ! -f "${request}" ]]; then
  echo "missing request: ${request}" >&2
  exit 1
fi

read -r jobs profile < <(
  python3 - "${request}" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    data = json.load(handle)
print(data.get("jobs", 1), data.get("profile", "development"))
PY
)

export LITTLEOS_ROOT="/opt/littleos"
export LITTLEOS_BUILD_ID="${build_id}"
export LITTLEOS_CONFIG="${LITTLEOS_CONFIG:-/etc/littleos/config-snapshot.json}"

exec /opt/littleos/.venv/bin/littleos build --local --jobs "${jobs}" --profile "${profile}"
