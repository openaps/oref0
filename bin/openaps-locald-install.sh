#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
MYOPENAPS_DIR="${1:-/root/myopenaps}"
HOST="${2:-127.0.0.1}"
PORT="${3:-8787}"
AUTH_TOKEN="${4:-}"
LOGGER_DIR="${OPENAPS_LOGGER_DIR:-/root/src/Logger}"

CONFIG_FILE="${MYOPENAPS_DIR}/openaps-locald.json"
UNIT_FILE="/etc/systemd/system/openaps-locald.service"

mkdir -p "${MYOPENAPS_DIR}"

PYTHONPATH="${ROOT_DIR}/openaps-locald" CONFIG_FILE="${CONFIG_FILE}" MYOPENAPS_DIR="${MYOPENAPS_DIR}" HOST_BIND="${HOST}" PORT_BIND="${PORT}" AUTH_TOKEN="${AUTH_TOKEN}" python3 - <<'PY'
import json, os
from openaps_locald.install_config import build_install_config

path = os.environ["CONFIG_FILE"]
myopenaps_dir = os.environ["MYOPENAPS_DIR"]
host = os.environ["HOST_BIND"]
port = int(os.environ["PORT_BIND"])
auth_token = os.environ.get("AUTH_TOKEN", "")
config = {}
if os.path.exists(path):
    with open(path) as f:
        try:
            config = json.load(f)
        except Exception:
            config = {}
config = build_install_config(config, myopenaps_dir, host, port, auth_token)
if auth_token:
    config["auth_token"] = auth_token
with open(path + ".new", "w") as f:
    json.dump(config, f, sort_keys=True, indent=2)
    f.write("\n")
os.rename(path + ".new", path)
PY

install -m 0755 "${ROOT_DIR}/bin/openaps-locald" /usr/local/bin/openaps-locald
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-merge-carbs" /usr/local/bin/openaps-locald-merge-carbs
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-ble" /usr/local/bin/openaps-locald-ble
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-advertise" /usr/local/bin/openaps-locald-advertise
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-sync-xdripjs" /usr/local/bin/openaps-locald-sync-xdripjs
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-replay-cgm-config" /usr/local/bin/openaps-locald-replay-cgm-config
install -m 0755 "${ROOT_DIR}/bin/openaps-locald-bootstrap-logger.sh" /usr/local/bin/openaps-locald-bootstrap-logger.sh
install -m 0644 "${ROOT_DIR}/openaps-locald/systemd/openaps-locald.service" "${UNIT_FILE}"
install -m 0644 "${ROOT_DIR}/openaps-locald/systemd/openaps-locald-ble.service" /etc/systemd/system/openaps-locald-ble.service
install -m 0644 "${ROOT_DIR}/openaps-locald/systemd/openaps-locald-advertise.service" /etc/systemd/system/openaps-locald-advertise.service
install -m 0644 "${ROOT_DIR}/openaps-locald/systemd/openaps-locald-sync-xdripjs.service" /etc/systemd/system/openaps-locald-sync-xdripjs.service
install -m 0644 "${ROOT_DIR}/openaps-locald/systemd/openaps-locald-sync-xdripjs.timer" /etc/systemd/system/openaps-locald-sync-xdripjs.timer
install -m 0644 "${ROOT_DIR}/openaps-locald/dbus/com.openaps.locald.conf" /etc/dbus-1/system.d/com.openaps.locald.conf

systemctl daemon-reload
systemctl enable openaps-locald
systemctl restart openaps-locald
systemctl enable openaps-locald-advertise
systemctl restart openaps-locald-advertise
systemctl enable openaps-locald-sync-xdripjs.timer
systemctl restart openaps-locald-sync-xdripjs.timer

if [ -x /usr/local/bin/openaps-locald-bootstrap-logger.sh ]; then
  /usr/local/bin/openaps-locald-bootstrap-logger.sh "${LOGGER_DIR}"
fi

echo "Installed openaps-locald config at ${CONFIG_FILE}"
echo "Installed systemd unit at ${UNIT_FILE}"
echo "Bind host: ${HOST}:${PORT}"
