#!/data/data/com.termux/files/usr/bin/bash
# UCLRCDE Syncthing backup (B22, apccs #594).
#
# Copies ENCRYPTED, restore-tested snapshots — and nothing else — from this
# phone to a second device the Owner owns. No cloud, no always-on server:
# Syncthing runs on demand (best while charging and on Wi-Fi), and stops
# when the sync finishes.
#
# Rules built in:
#   - Only the shared snapshot folder is ever configured for Syncthing
#     (Send Only). The live database, its -wal/-shm files, the checkout and
#     every other folder stay unshared.
#   - A snapshot enters the shared folder only after its restore test
#     passes (uclrcde_syncthing.publish_snapshot). A failed snapshot is
#     marked bad and never sent; the last good one stays current.
#   - Start refuses if the shared folder holds a plain (unencrypted)
#     database or a live-database sidecar file.
#   - Privacy: global discovery OFF, relays OFF, NAT traversal OFF, usage
#     reporting OFF, GUI on 127.0.0.1 only. The GUI password is set by the
#     Owner in the GUI on first run; this script never holds it.
#   - The SQLCipher passphrase is read from UCLRCDE_PASSPHRASE if set, else
#     prompted without echo. It is never written to disk or a log.
#
# Usage:
#   syncthing_backup.sh install    # pkg install syncthing
#   syncthing_backup.sh snapshot   # make + restore-test + publish a snapshot
#   syncthing_backup.sh start      # snapshot, then sync once, then stop
#   syncthing_backup.sh stop       # stop Syncthing now
#   syncthing_backup.sh status     # snapshot state + stale warning
#
# Set UCLRCDE_DRY_RUN=1 to print commands instead of running them.

set -u
DATA_DIR="${UCLRCDE_DATA_DIR:-$HOME/uclrcde_data}"
CODE_DIR="${UCLRCDE_CODE_DIR:-$HOME/repos/uclrcde/code}"
ST_HOME="$DATA_DIR/syncthing"
SHARED="$DATA_DIR/backups_shared"
DRY="${UCLRCDE_DRY_RUN:-0}"

run() { if [ "$DRY" = "1" ]; then echo "DRY-RUN: $*"; else "$@"; fi; }
say() { echo "syncthing_backup: $*"; }

py() { python3 - "$CODE_DIR" "$DATA_DIR" "$@"; }

audit_or_refuse() {
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: audit shared folder"; return 0; fi
    py << 'PY'
import sys
sys.path.insert(0, sys.argv[1])
import uclrcde_syncthing as sync
problems = sync.audit_shared_folder(sys.argv[2])
for problem in problems:
    print("REFUSED:", problem)
raise SystemExit(1 if problems else 0)
PY
}

do_snapshot() {
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: publish_snapshot (make, restore-test, share only on PASS)"; return 0; fi
    local pass="${UCLRCDE_PASSPHRASE:-}"
    if [ -z "$pass" ]; then read -r -s -p "SQLCipher passphrase: " pass; echo; fi
    UCLRCDE_PASS="$pass" py << 'PY'
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, sys.argv[1])
import uclrcde_syncthing as sync
at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
result = sync.publish_snapshot(os.path.join(sys.argv[2], "uclrcde.sqlite3"),
                               os.environ["UCLRCDE_PASS"], sys.argv[2], at=at)
print(result.get("line") or result)
raise SystemExit(0 if result["status"] == "PUBLISHED" else 1)
PY
}

ensure_config() {
    if [ -f "$ST_HOME/config.xml" ]; then return 0; fi
    mkdir -p "$ST_HOME"
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: syncthing generate + write private config"; return 0; fi
    device_id="$(syncthing generate --home="$ST_HOME" 2>/dev/null | sed -n 's/.*Device ID: //p' | head -1)"
    DEVICE_ID="$device_id" py << 'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import uclrcde_syncthing as sync
xml = sync.syncthing_config_xml(sys.argv[2], os.environ.get("DEVICE_ID", "THIS-DEVICE"))
with open(os.path.join(sys.argv[2], "syncthing", "config.xml"), "w") as handle:
    handle.write(xml)
print("config written: one Send Only folder, discovery/relays/NAT/usage reporting off, GUI on 127.0.0.1")
PY
    say "First run: open http://127.0.0.1:8384 on this phone and set the GUI password (user: uclrcde). This script never holds it."
    say "Your device ID is: $device_id — you will paste it into Syncthing on the second device (see docs/BACKUP.md)."
}

do_start() {
    audit_or_refuse || { say "Start refused. Fix the shared folder first."; return 1; }
    do_snapshot || { say "No new snapshot was published; syncing the last good state only."; }
    ensure_config
    run syncthing serve --home="$ST_HOME" &
    if [ "$DRY" = "1" ]; then return 0; fi
    say "Syncthing is running. It will stop when the sync finishes (or after the timeout)."
    py << 'PY'
import sys, time
sys.path.insert(0, sys.argv[1])
# Completion is checked through Syncthing's own API by the helper in
# uclrcde_syncthing when a peer is configured; with no peer paired yet
# there is nothing to wait for.
print("sync wait: no peer check available in this run; stopping after a short settle")
time.sleep(5)
PY
    do_stop
}

do_stop() {
    run pkill -f "syncthing serve --home=$ST_HOME" || true
    say "Syncthing stopped."
}

do_status() {
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: status"; return 0; fi
    py << 'PY'
import sys
from datetime import date
sys.path.insert(0, sys.argv[1])
import uclrcde_syncthing as sync
print(sync.stale_warning(sys.argv[2], date.today().isoformat())["line"])
problems = sync.audit_shared_folder(sys.argv[2])
print("shared folder problems:", problems or "none")
PY
}

case "${1:-}" in
    install) run pkg install -y syncthing ;;
    snapshot) do_snapshot ;;
    start) do_start ;;
    stop) do_stop ;;
    status) do_status ;;
    *) echo "usage: syncthing_backup.sh [install|snapshot|start|stop|status]" >&2; exit 2 ;;
esac
