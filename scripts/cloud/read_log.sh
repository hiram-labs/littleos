#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 BUILD_ID OFFSET LIMIT" >&2
  exit 2
fi

build_id="$1"
offset="$2"
limit="$3"

if [[ ! "${build_id}" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$ ]]; then
  echo "invalid build id" >&2
  exit 2
fi
if [[ ! "${offset}" =~ ^[0-9]+$ || ! "${limit}" =~ ^[0-9]+$ ]]; then
  echo "offset and limit must be integers" >&2
  exit 2
fi

python3 - "${build_id}" "${offset}" "${limit}" <<'PY'
import base64
import json
import os
import sys

build_id, offset, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
path = f"/mnt/littleos/workspace/logs/builds/{build_id}.log"
if not os.path.exists(path):
    print(json.dumps({"data": "", "next_offset": offset, "eof": True}))
    raise SystemExit(0)
size = os.path.getsize(path)
with open(path, "rb") as handle:
    handle.seek(offset)
    data = handle.read(limit)
next_offset = offset + len(data)
print(json.dumps({
    "data": base64.b64encode(data).decode("ascii"),
    "next_offset": next_offset,
    "eof": next_offset >= size,
}))
PY
