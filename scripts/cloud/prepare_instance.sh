#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 CONFIG_B64" >&2
  exit 2
fi

config_b64="$1"
install -d -m 0755 /opt/littleos /var/lib/littleos/requests /etc/littleos
printf '%s' "${config_b64}" | base64 -d > /etc/littleos/config-snapshot.json
chmod 0640 /etc/littleos/config-snapshot.json

python3 - /etc/littleos/config-snapshot.json /etc/littleos/idle.json <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    config = json.load(handle)
config.setdefault("project", {})["workspace"] = "/mnt/littleos/workspace"
android = config.setdefault("android", {})
android["source_directory"] = "/mnt/littleos/workspace/android"
android.setdefault("ccache", {})["directory"] = "/mnt/littleos/workspace/cache/ccache"
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(config, handle, indent=2)
minutes = config.get("cloud", {}).get("idle_shutdown_minutes", 0)
with open(sys.argv[2], "w", encoding="utf-8") as handle:
    json.dump({"enabled": bool(minutes), "idle_minutes": minutes}, handle)
PY
chmod 0644 /etc/littleos/idle.json

export DEBIAN_FRONTEND=noninteractive
mapfile -t packages < <(python3 - /etc/littleos/config-snapshot.json <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    config = json.load(handle)
for package in config.get("host", {}).get("packages", []):
    print(package)
PY
)

apt-get update
apt-get install -y --no-install-recommends software-properties-common ca-certificates curl
add-apt-repository -y multiverse >/dev/null
apt-get update
if ((${#packages[@]})); then
  apt-get install -y --no-install-recommends "${packages[@]}"
fi
apt-get install -y --no-install-recommends python3-venv python3-pip awscli repo

for tool in git java repo make ccache aws; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "missing required build tool: ${tool}" >&2
    exit 1
  fi
done

if ! id littleos >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash littleos
fi

if [[ ! -x /opt/littleos/.venv/bin/python ]]; then
  python3 -m venv /opt/littleos/.venv
fi
/opt/littleos/.venv/bin/pip install --require-hashes -r /opt/littleos/requirements/lock.txt
/opt/littleos/.venv/bin/pip install --no-deps -e /opt/littleos
chown -R littleos:littleos /opt/littleos/.venv

install -d -o littleos -g littleos /mnt/littleos/workspace
for sub in android vendor out artifacts cache logs state terraform; do
  install -d -o littleos -g littleos "/mnt/littleos/workspace/${sub}"
done

cat > /etc/systemd/system/littleos-idle.service <<'EOF'
[Unit]
Description=LittleOS idle shutdown agent
After=network-online.target

[Service]
Type=simple
ExecStart=/opt/littleos/scripts/cloud/idle_shutdown_agent.sh
Restart=always

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now littleos-idle.service
