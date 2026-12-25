"""B22 Syncthing backup glue (apccs #594, Owner update 25 Dec 2026).

Only long-established software does the real work: SQLite's online backup
API through SQLCipher (uclrcde_vault), SHA-256 from hashlib, and Syncthing
from its official release. This module is glue only:

  - a snapshot is made into a STAGING folder and restore-tested there;
  - only a snapshot that PASSES its restore test is moved into the SHARED
    folder that Syncthing sends (Send Only, one way);
  - a failed snapshot is marked bad, never shared, and the last good
    snapshot stays the current backup;
  - each published snapshot is recorded in the add-only manifest
    (manifest.jsonl in the shared folder): SHA-256, size, per-table row
    counts, locked-original fingerprints and the hash-chain head;
  - the shared folder is audited before every start: if it holds a plain
    (unencrypted) database, starting is refused — the live database and
    its -wal/-shm files are never shared;
  - a stale warning when no good snapshot exists in 7 days.

DM-2's uclrcde_backup (three checked copies, yearly match check, monthly
reminder, "if everything breaks" page) stays the record keeper for copies;
syncthing_backup_status() surfaces its status beside the snapshot state.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import date, timedelta
from pathlib import Path

import uclrcde_backup as backup
import uclrcde_vault as vault

STALE_DAYS = 7
_PLAIN_SQLITE_HEADER = b"SQLite format 3\x00"


def staging_dir(workspace) -> Path:
    return Path(workspace) / "backups_staging"


def shared_dir(workspace) -> Path:
    return Path(workspace) / "backups_shared"


def manifest_path(workspace) -> Path:
    return shared_dir(workspace) / "manifest.jsonl"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(workspace) -> list[dict]:
    path = manifest_path(workspace)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def audit_shared_folder(workspace) -> list[str]:
    """Problems that must stop a start: any plain database in the shared folder."""
    problems = []
    folder = shared_dir(workspace)
    if not folder.is_dir():
        return problems
    for item in sorted(folder.iterdir()):
        if item.is_file() and item.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            with open(item, "rb") as handle:
                header = handle.read(16)
            if header == _PLAIN_SQLITE_HEADER:
                problems.append(f"{item.name} is a PLAIN (unencrypted) database — refused")
        if item.name.endswith(("-wal", "-shm")):
            problems.append(f"{item.name} is a live-database sidecar file — refused")
    return problems


def publish_snapshot(db_path, passphrase, workspace, *, at: str,
                     maker=None, tester=None) -> dict:
    """Make one snapshot, restore-test it, and share it only if it passes.

    maker(db_path, passphrase, path) -> manifest dict (default: the vault's
    encrypted snapshot); tester(path, passphrase, manifest) -> result dict
    (default: the vault's restore test). Both are injectable so the publish
    gate itself is testable where no SQLCipher binding exists.
    """
    maker = maker or backup.write_encrypted_backup
    tester = tester or vault.restore_test_snapshot
    staging = staging_dir(workspace)
    shared = shared_dir(workspace)
    staging.mkdir(parents=True, exist_ok=True)
    shared.mkdir(parents=True, exist_ok=True)
    stamp = at.replace(":", "").replace("-", "")
    staged = staging / f"snapshot-{stamp}.db"
    try:
        manifest = maker(db_path, passphrase, staged)
    except Exception as error:  # binding missing, wrong key, snapshot failed
        return {"status": "SNAPSHOT_FAILED", "reason": str(error), "shared": False}
    if manifest.get("status") != "SNAPSHOT_OK":
        # The vault's own restore test already failed and removed the file.
        return {"status": "RESTORE_FAILED", "reason": "the snapshot failed its restore test",
                "shared": False,
                "line": "The newest snapshot FAILED its restore test and was not shared. "
                        "The last good snapshot is still your current backup."}
    result = tester(staged, passphrase, manifest)
    entry = {
        "snapshot": staged.name, "at": at,
        "sha256": _sha256_file(staged), "size": staged.stat().st_size,
        "row_counts": manifest.get("rows"), "fingerprints": manifest.get("fingerprints"),
        "chain_head": manifest.get("chain_head"),
    }
    if result.get("status") != "PASS":
        bad = staging / (staged.name + ".BAD")
        os.replace(staged, bad)
        return {"status": "RESTORE_FAILED", "reason": result.get("why", "restore test failed"),
                "shared": False, "marked_bad": bad.name,
                "line": "The newest snapshot FAILED its restore test and was not shared. "
                        "The last good snapshot is still your current backup."}
    target = shared / staged.name
    os.replace(staged, target)
    entry["status"] = "PASS"
    with open(manifest_path(workspace), "a") as handle:  # add-only manifest
        handle.write(json.dumps(entry, sort_keys=True) + "\n")
    return {"status": "PUBLISHED", "shared": True, "snapshot": target.name,
            "sha256": entry["sha256"], "size": entry["size"], "chain_head": entry["chain_head"],
            "line": f"Snapshot {target.name} passed its restore test and is in the shared folder."}


def stale_warning(workspace, today: str) -> dict:
    """A backup is stale when the newest good snapshot is over 7 days old (or none exists)."""
    entries = [entry for entry in read_manifest(workspace) if entry.get("status") == "PASS"]
    today_date = date.fromisoformat(today)
    if not entries:
        return {"stale": True, "last_good": None,
                "line": "No backup has passed its restore test yet. Nothing is being copied to the second device."}
    last = max(entry["at"][:10] for entry in entries)
    age = (today_date - date.fromisoformat(last)).days
    if age > STALE_DAYS:
        return {"stale": True, "last_good": last,
                "line": f"Warning: the newest good backup is {age} days old ({last}). Run a backup soon."}
    return {"stale": False, "last_good": last,
            "line": f"Newest good backup: {last} ({age} day(s) old)."}


def syncthing_config_xml(workspace, device_id: str, peer_id: str = "", peer_address: str = "") -> str:
    """The phone's Syncthing config: privacy first, one folder, Send Only.

    Global discovery OFF, relays OFF, NAT traversal OFF, usage reporting
    OFF, GUI on 127.0.0.1 only. Local discovery stays on so the two devices
    find each other on the same Wi-Fi; a fixed peer address (for example a
    Tailscale address) can be added by the Owner. The GUI password is set
    by Syncthing itself on first run (see phone/syncthing_backup.sh); it is
    never written by this code.
    """
    folder = shared_dir(workspace)
    peer = ""
    if peer_id:
        address = f"<address>{peer_address}</address>" if peer_address else "<address>dynamic</address>"
        peer = f'<device id="{peer_id}">{address}</device>'
    return f"""<configuration version="37">
    <folder id="uclrcde-backups" label="UCLRCDE encrypted backups" path="{folder}" type="sendonly">
        <device id="{device_id}"></device>
        {peer}
        <versioning><type></type></versioning>
        <ignoreDelete>false</ignoreDelete>
    </folder>
    <device id="{device_id}"><address>dynamic</address></device>
    {peer}
    <gui enabled="true" tls="false"><address>127.0.0.1:8384</address><user>uclrcde</user></gui>
    <options>
        <localAnnounceEnabled>true</localAnnounceEnabled>
        <globalAnnounceEnabled>false</globalAnnounceEnabled>
        <relaysEnabled>false</relaysEnabled>
        <natEnabled>false</natEnabled>
        <urAccepted>-1</urAccepted>
        <releasesURL></releasesURL>
        <autoUpgradeIntervalH>0</autoUpgradeIntervalH>
    </options>
</configuration>
"""


def syncthing_backup_status(db_path, workspace, settings: dict, at: str) -> dict:
    """Snapshot state + DM-2 copy status, for the app's backup warning."""
    status = {"snapshots": stale_warning(workspace, at[:10]),
              "shared_folder_problems": audit_shared_folder(workspace),
              "manifest_entries": len(read_manifest(workspace))}
    try:
        status["dm2"] = backup.build_backup_status(db_path, settings, at)
    except Exception as error:  # DM-2 settings not configured yet
        status["dm2"] = {"error": str(error)}
    return status
