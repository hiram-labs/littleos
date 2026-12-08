#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 BUILD_ID term|kill" >&2
  exit 2
fi

build_id="$1"
mode="$2"
unit="littleos-build-${build_id}"

if [[ ! "${build_id}" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$ ]]; then
  echo "invalid build id" >&2
  exit 2
fi

case "${mode}" in
  term)
    systemctl kill --signal=SIGTERM "${unit}" || true
    ;;
  kill)
    systemctl kill --signal=SIGKILL "${unit}" || true
    systemctl stop "${unit}" || true
    ;;
  *)
    echo "mode must be term or kill" >&2
    exit 2
    ;;
esac
