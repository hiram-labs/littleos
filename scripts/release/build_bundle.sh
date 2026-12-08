#!/usr/bin/env bash
set -Eeuo pipefail

version="${1:-}"
repo="${REPO:-${GITHUB_REPOSITORY:-}}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
dist="${DIST_DIR:-${root}/dist}"
stage="${root}/build/release/littleos-${version}"

if [[ -z "${version}" ]]; then
  echo "usage: $0 VERSION" >&2
  exit 2
fi
if [[ ! "${version}" =~ ^[0-9]+(\.[0-9]+)+([.-][0-9A-Za-z.-]+)?$ ]]; then
  echo "invalid version: ${version}" >&2
  exit 2
fi
if [[ -z "${repo}" ]]; then
  echo "REPO or GITHUB_REPOSITORY must be set" >&2
  exit 2
fi
if [[ ! -f "${root}/device-manager/frontend/dist/index.html" ]]; then
  echo "frontend dist is missing; run 'npm ci && npm run build' in device-manager/frontend" >&2
  exit 1
fi

rm -rf "${stage}"
mkdir -p "${stage}" "${dist}"

copy() {
  mkdir -p "$(dirname "${stage}/${1}")"
  cp -a "${root}/${1}" "${stage}/${1}"
}

for path in \
  cli \
  device-manager/frontend/dist \
  contracts \
  scripts/cloud \
  scripts/host \
  scripts/android \
  infrastructure \
  docs \
  apps; do
  copy "${path}"
done

for path in \
  device-manager/backend/pyproject.toml \
  device-manager/backend/littleos_device_api \
  config/default.json \
  config/project.example.json \
  config/profiles \
  config/devices/device.example.json \
  requirements/lock.txt \
  requirements/ui-lock.txt \
  pyproject.toml \
  littleos \
  README.md \
  LICENSE; do
  copy "${path}"
done

find "${stage}" -type d \( -name '__pycache__' -o -name '*.egg-info' \) -prune -exec rm -rf {} +

sed -i -E "s/^version = \".*\"/version = \"${version}\"/" "${stage}/pyproject.toml"
sed -i -E "s/^__version__ = \".*\"/__version__ = \"${version}\"/" \
  "${stage}/cli/littleos/__init__.py"

cat > "${stage}/release.json" <<JSON
{
  "version": "${version}",
  "repo": "${repo}",
  "commit": "${GITHUB_SHA:-unknown}"
}
JSON

archive="${dist}/littleos-${version}.tar.gz"
tar -czf "${archive}" -C "${stage}" .

sed -e "s|@REPO@|${repo}|g" -e "s|@VERSION@|${version}|g" \
  "${root}/scripts/release/install.sh" > "${dist}/install.sh"
chmod +x "${dist}/install.sh"

(
  cd "${dist}"
  sha256sum "littleos-${version}.tar.gz" install.sh > SHA256SUMS
)

printf 'Wrote %s\n' "${archive}"
printf 'Wrote %s\n' "${dist}/install.sh"
printf 'Wrote %s\n' "${dist}/SHA256SUMS"
