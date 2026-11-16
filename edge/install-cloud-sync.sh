#!/usr/bin/env bash
# Run on the Pi: sudo bash /home/admin/cap-ai-scanner/edge/install-cloud-sync.sh
set -Eeuo pipefail
umask 077
if [[ $EUID -ne 0 ]]; then
  echo 'Run this installer with sudo; it must restart cap-edge.service.' >&2
  exit 1
fi
project=/home/admin/cap-ai-scanner
release=/home/admin/cap-cloud-sync-release.tar.gz
stamp=$(date -u +%Y%m%d-%H%M%S)
backup="$project/edge/data/backups/cloud-sync-$stamp"
[[ -f $release && -f "$project/edge/data/scanner_local.db" ]]
mkdir -p "$backup"
staging=$(mktemp -d /home/admin/cap-cloud-release.XXXXXX)
tar -xzf "$release" --no-same-owner -C "$staging"
chown -R admin:admin "$staging"
# Check all source imports against a separate environment before stopping capture.
runuser -u admin -- bash -c 'cd "$1/edge" && /home/admin/.local/bin/uv sync --locked --no-dev && /home/admin/.local/bin/uv run --locked --no-sync python -c "from edge_node.api import create_app; from edge_node.config import Settings"' bash "$staging"
systemctl stop cap-edge.service
rollback() {
  echo "Deployment failed. Restoring code from $backup; database is retained." >&2
  trap - ERR
  if [[ -f "$backup/source.tar.gz" ]]; then
    tar -xzf "$backup/source.tar.gz" -C "$project"
    cp -p "$backup/edge.env" "$project/edge/.env"
  fi
  systemctl start cap-edge.service || true
  exit 1
}
trap rollback ERR
python3 - "$project/edge/data/scanner_local.db" "$backup" <<'PY'
import hashlib, json, sqlite3, sys
from pathlib import Path
source, backup = Path(sys.argv[1]), Path(sys.argv[2])
with sqlite3.connect(source) as db, sqlite3.connect(backup / 'scanner_local.db') as target:
    db.backup(target)
    assert target.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
    reports = [(uid, hashlib.sha256(raw.encode()).hexdigest()) for uid, raw in db.execute('SELECT id,report_json FROM local_submissions')]
    images = [(uid, name, hashlib.sha256(raw).hexdigest()) for uid, name, raw in db.execute('SELECT submission_id,name,jpeg FROM local_images')]
    (backup / 'evidence-hashes.json').write_text(json.dumps({'reports': reports, 'images': images}, indent=2))
PY
tar -czf "$backup/source.tar.gz" -C "$project" edge/edge_node edge/pyproject.toml edge/uv.lock templates/layouts templates/answer_keys
cp -p "$project/edge/.env" "$backup/edge.env"
cp -a "$staging/edge/edge_node/." "$project/edge/edge_node/"
cp -a "$staging/templates/layouts/." "$project/templates/layouts/"
cp -a "$staging/templates/answer_keys/." "$project/templates/answer_keys/"
cp -a "$staging/edge/pyproject.toml" "$staging/edge/uv.lock" "$project/edge/"
chown -R admin:admin "$project/edge/edge_node"
runuser -u admin -- bash -c 'cd "$1/edge" && /home/admin/.local/bin/uv sync --locked --inexact --no-dev && /home/admin/.local/bin/uv run --locked --no-sync python -c "import lgpio, spidev, httpx"' bash "$project"
python3 - "$project/edge/.env" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
lines = p.read_text().splitlines()
for key, value in {'SYNC_ENABLED': 'true', 'CLOUD_BRIDGE_ENABLED': 'true', 'SCANNER_ID': 'cap-scanner'}.items():
    lines = [line for line in lines if not line.startswith(key + '=')]
    lines.append(f'{key}={value}')
p.write_text('\n'.join(lines) + '\n')
PY
# Only one relay may consume this scanner's requests. Staging never replaces its DB.
runuser -u admin -- env XDG_RUNTIME_DIR=/run/user/1000 systemctl --user stop cap-cloud-stage.service
systemctl start cap-edge.service
python3 - <<'PY'
import json, time, urllib.request
for attempt in range(20):
    try:
        with urllib.request.urlopen('http://127.0.0.1:8001/sync/status', timeout=3) as response:
            status = json.load(response)
        assert status['configured'] and status['enabled']
        print('Sync API ready:', json.dumps(status))
        break
    except Exception:
        if attempt == 19:
            raise
        time.sleep(1)
PY
trap - ERR
rm -rf "$staging"
echo "Installed. Original database and capture hashes backed up at: $backup"
echo 'Camera availability is independent of cloud sync; check /sync/status for upload progress.'
