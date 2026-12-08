#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 BUILD_ID" >&2
  exit 2
fi

build_id="$1"
unit="littleos-build-${build_id}"
state_file="/mnt/littleos/workspace/state/builds/${build_id}.json"

active="false"
if systemctl is-active --quiet "${unit}"; then
  active="true"
fi

python3 - "${active}" "${state_file}" <<'PY'
import json
import sys

active = sys.argv[1] == "true"
record = {}
try:
    with open(sys.argv[2], encoding="utf-8") as handle:
        record = json.load(handle)
except (FileNotFoundError, json.JSONDecodeError):
    record = {}
print(json.dumps({"active": active, "record": record}))
PY
