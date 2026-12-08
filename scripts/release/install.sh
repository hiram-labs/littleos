#!/usr/bin/env bash
set -Eeuo pipefail

REPO="${LITTLEOS_REPO:-@REPO@}"
VERSION="${LITTLEOS_VERSION:-@VERSION@}"
HOME_DIR="${LITTLEOS_ROOT:-${HOME}/.littleos}"
ARCHIVE=""

usage() {
  cat <<'EOF'
usage: install.sh [--home DIR] [--repo OWNER/REPO] [--version VERSION] [--archive FILE]

Downloads a LittleOS release from GitHub, verifies its checksum, extracts the
runtime bundle into the home directory, and installs the CLI into a virtual
environment there.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --home)
      HOME_DIR="${2:?--home requires a directory}"
      shift 2
      ;;
    --repo)
      REPO="${2:?--repo requires OWNER/REPO}"
      shift 2
      ;;
    --version)
      VERSION="${2:?--version requires a version}"
      shift 2
      ;;
    --archive)
      ARCHIVE="${2:?--archive requires a file}"
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "${VERSION}" || ! "${VERSION}" =~ ^[0-9]+(\.[0-9]+)+([.-][0-9A-Za-z.-]+)?$ ]]; then
  echo "a valid release version is required; pass --version" >&2
  exit 2
fi
if [[ -z "${REPO}" || "${REPO}" != */* ]]; then
  echo "a repository is required; pass --repo OWNER/REPO" >&2
  exit 2
fi
for tool in python3 curl tar sha256sum; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "${tool} is required" >&2
    exit 1
  fi
done

tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT

archive="${ARCHIVE}"
if [[ -z "${archive}" ]]; then
  archive="${tmp}/littleos-${VERSION}.tar.gz"
  base="https://github.com/${REPO}/releases/download/v${VERSION}"
  curl -fsSL "${base}/littleos-${VERSION}.tar.gz" -o "${archive}"
  curl -fsSL "${base}/SHA256SUMS" -o "${tmp}/SHA256SUMS"
  (
    cd "${tmp}"
    grep -F "  littleos-${VERSION}.tar.gz" SHA256SUMS | sha256sum -c -
  )
fi

if [[ ! -f "${archive}" ]]; then
  echo "archive not found: ${archive}" >&2
  exit 1
fi

mkdir -p "${HOME_DIR}"
tar -xzf "${archive}" -C "${HOME_DIR}"

if ! python3 -m venv "${HOME_DIR}/.venv"; then
  echo "python3 -m venv failed; install the Python venv package" >&2
  exit 1
fi
"${HOME_DIR}/.venv/bin/python" -m pip install --require-hashes \
  -r "${HOME_DIR}/requirements/lock.txt"
"${HOME_DIR}/.venv/bin/python" -m pip install --no-deps -e "${HOME_DIR}"

mkdir -p "${HOME_DIR}/bin"
cat > "${HOME_DIR}/bin/littleos" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export LITTLEOS_ROOT="${root}"
exec "${root}/.venv/bin/littleos" "$@"
WRAPPER
chmod +x "${HOME_DIR}/bin/littleos"
"${HOME_DIR}/bin/littleos" --version

cat <<EOF
Installed LittleOS ${VERSION} in ${HOME_DIR}

Add it to PATH:
  export PATH="${HOME_DIR}/bin:\$PATH"

Next:
  littleos init
  littleos config validate
  littleos doctor

Defaults work for the generic platform. Edit only what you use:
  ${HOME_DIR}/config/devices/device.json   # build/flash facts
  ${HOME_DIR}/config/project.json          # cloud/AWS settings

Docs: ${HOME_DIR}/docs/device-playbook.md
EOF
