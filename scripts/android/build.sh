#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 7 ]]; then
  echo "usage: $0 SOURCE_DIR LUNCH_TARGET JOBS OUT_DIR CCACHE_ENABLED CCACHE_DIR CCACHE_MAX_GB" >&2
  exit 2
fi

source_dir="$1"
lunch_target="$2"
jobs="$3"
out_dir="$4"
ccache_enabled="$5"
ccache_dir="$6"
ccache_max_gb="$7"

if [[ ! -d "${source_dir}" ]]; then
  echo "source directory not found: ${source_dir}" >&2
  exit 1
fi

cd "${source_dir}"
export OUT_DIR="${out_dir}"

if [[ "${ccache_enabled}" == "1" ]]; then
  export USE_CCACHE=1
  export CCACHE_DIR="${ccache_dir}"
  export CCACHE_MAXSIZE="${ccache_max_gb}G"
  ccache_path="$(command -v ccache || true)"
  export CCACHE_EXEC="${ccache_path}"
  mkdir -p "${CCACHE_DIR}"
fi

# shellcheck disable=SC1091
source build/envsetup.sh
lunch "${lunch_target}"
make -j"${jobs}"
