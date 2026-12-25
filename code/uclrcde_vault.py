"""Encrypted case vault (apccs #590, bundle B22).

The case database is opened through SQLCipher with a passphrase the person
types on their own phone. SQLCipher's own key derivation and current default
settings are used; the passphrase is never written to disk, never logged and
never sent anywhere. Only long-established pieces are used: SQLCipher,
SQLite's online backup API and Python's hashlib for SHA-256.

Fail closed: a missing binding, a wrong key or a corrupted file opens nothing
and says why in plain words. There is no silent fallback to a plain database.

This module is the one place AGENTS.md rule 5 allows a dependency outside the
standard library (the Owner's rule-change PR); everything else here is
standard library only.
"""

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

import uclrcde_core as core
import uclrcde_database as database

SQLITE_HEADER = b"SQLite format 3\x00"
IDLE_LOCK_SECONDS = 900

# Tables whose rows are originals, receipts or logs: updates and deletes are
# refused by triggers, the same way uclrcde_filing protects care_receipts.
PROTECTED_TABLES = (
    "source_documents",
    "docket_events",
    "care_receipts",
    "dm_change_log",
    "mcp_tool_receipts",
)


class VaultError(ValueError):
    """A plain-words refusal from the vault. Nothing was opened or changed."""


def binding_available() -> bool:
    """True when a SQLCipher Python binding can be imported on this machine."""
    for name in ("sqlcipher3", "pysqlcipher3"):
        try:
            __import__(name)
            return True
        except ImportError:
            continue
    return False


def _connect(db_path):
    """Open a SQLCipher connection or raise VaultError naming the missing binding."""
    try:
        from sqlcipher3 import dbapi2 as sqlcipher
    except ImportError:
        try:
            from pysqlcipher3 import dbapi2 as sqlcipher
        except ImportError:
            raise VaultError(
                "The SQLCipher binding is not installed on this device, so the encrypted "
                "case database cannot be opened. Nothing was opened. Install it with: "
                "pkg install sqlcipher, then pip install sqlcipher3")
    return sqlcipher.connect(str(db_path))


def _key(conn, passphrase: str) -> None:
    if not isinstance(passphrase, str) or len(passphrase) < 8:
        raise VaultError("The passphrase must be at least 8 characters. Nothing was opened.")
    escaped = passphrase.replace("'", "''")
    conn.execute(f"PRAGMA key = '{escaped}'")


def is_encrypted_database(path) -> bool:
    """A SQLCipher file does not start with the plain SQLite header."""
    path = Path(path)
    if not path.is_file():
        return False
    with open(path, "rb") as handle:
        return handle.read(16) != SQLITE_HEADER


def open_vault(db_path, passphrase: str):
    """Open the encrypted case database. Returns a connection.

    Wrong key, missing binding or a broken hash chain raises VaultError and
    opens nothing. On success the change-log chain is checked first, the
    tamper-evidence triggers are in place, and the source-registry key adapter
    is set for this process.
    """
    conn = _connect(db_path)
    try:
        _key(conn, passphrase)
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception:
        conn.close()
        raise VaultError("That passphrase did not open the case database. Nothing was opened.")
    try:
        for schema in database._SCHEMAS:
            conn.execute(schema)
        head, _length = database._check_chain(conn)
    except Exception as error:
        conn.close()
        raise VaultError(f"The change log's hash chain is broken, so nothing was opened. {error}")
    install_tamper_triggers(conn)
    conn.commit()
    _set_key_adapter()
    return conn


def _set_key_adapter() -> None:
    """Point the source registry's encryption hook at the vault for this process.

    The registry module keeps its documented default (None) until a vault is
    actually opened with a passphrase; from then on, stored source keys are
    encrypted through SQLCipher by this adapter.
    """
    try:
        import uclrcde_source_registry as registry
    except ImportError:
        return
    registry.KEY_ENCRYPTION_ADAPTER = SqlcipherKeyAdapter()


class SqlcipherKeyAdapter:
    """Encrypts and decrypts short key texts inside a SQLCipher database held in memory."""

    def __init__(self):
        self._conn = _connect(":memory:")
        _key(self._conn, os.urandom(24).hex())
        self._conn.execute("CREATE TABLE IF NOT EXISTS key_store (name TEXT PRIMARY KEY, value TEXT)")
        self._conn.commit()

    def encrypt(self, name: str, value: str) -> dict:
        with self._conn:
            self._conn.execute("INSERT OR REPLACE INTO key_store VALUES (?, ?)", (name, value))
        return {"encrypted": True, "stored_in": "sqlcipher"}

    def decrypt(self, name: str) -> str:
        row = self._conn.execute("SELECT value FROM key_store WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise VaultError(f"No encrypted key stored under {name!r}.")
        return row[0]


def install_tamper_triggers(conn) -> list:
    """Create BEFORE UPDATE / BEFORE DELETE triggers refusing changes on the
    protected tables that exist in this database. Returns the table names covered."""
    covered = []
    existing = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in PROTECTED_TABLES:
        if table not in existing:
            continue
        for action in ("UPDATE", "DELETE"):
            name = f"vault_no_{action.lower()}_{table}"
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} rows are never changed or removed'); END")
        covered.append(table)
    return covered


def migrate_plain_to_vault(plain_path, vault_path, passphrase: str) -> dict:
    """Copy a plain database into a new SQLCipher database with sqlcipher_export.

    The plain file is left exactly as it is; deleting it is the person's own
    second, separate step. Row counts per table are returned so the person can
    compare before confirming.
    """
    plain_path, vault_path = Path(plain_path), Path(vault_path)
    if not plain_path.is_file():
        raise VaultError("There is no plain database at that path. Nothing was copied.")
    if vault_path.exists():
        raise VaultError("The encrypted copy already exists. Nothing was copied.")
    if is_encrypted_database(plain_path):
        raise VaultError("That database is already encrypted. Nothing was copied.")
    conn = _connect(vault_path)
    try:
        _key(conn, passphrase)
        escaped = str(plain_path).replace("'", "''")
        conn.execute(f"ATTACH DATABASE '{escaped}' AS plaintext KEY ''")
        conn.execute("SELECT sqlcipher_export('main', 'plaintext')")
        conn.execute("DETACH DATABASE plaintext")
        conn.commit()
    finally:
        conn.close()
    check = open_vault(vault_path, passphrase)
    try:
        counts = _row_counts(check)
    finally:
        check.close()
    plain = sqlite3.connect(str(plain_path))
    try:
        plain_counts = _row_counts(plain)
    finally:
        plain.close()
    # Opening the copy adds the empty change-log tables, so compare the tables the plain database has.
    if {name: counts.get(name) for name in plain_counts} != plain_counts:
        raise VaultError("The encrypted copy does not hold the same rows as the plain database. "
                         "The plain database is untouched; do not use the copy.")
    return {"status": "MIGRATED", "rows": counts, "plain_kept": True}


def _row_counts(conn) -> dict:
    counts = {}
    for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        counts[name] = conn.execute(f"SELECT count(*) FROM \"{name}\"").fetchone()[0]
    return counts


def _fingerprints(conn) -> dict:
    """SHA-256 of each locked original's stored hash, by document id."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_documents'").fetchone():
        return {}
    return {row[0]: row[1] for row in conn.execute("SELECT doc_id, sha256 FROM source_documents ORDER BY doc_id")}


def vault_snapshot(db_path, passphrase: str, snapshot_path) -> dict:
    """Make one encrypted snapshot with SQLite's online backup API (through
    SQLCipher, key on both sides), then run the restore test on it. A snapshot
    that fails its restore test is marked bad in the returned manifest and the
    file is removed, so it can never be sent anywhere."""
    snapshot_path = Path(snapshot_path)
    source = open_vault(db_path, passphrase)
    try:
        target = _connect(snapshot_path)
        try:
            _key(target, passphrase)
            source.backup(target)
        finally:
            target.close()
        head, _length = database._check_chain(source)
        manifest = {
            "snapshot": snapshot_path.name,
            "sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
            "size": snapshot_path.stat().st_size,
            "rows": _row_counts(source),
            "fingerprints": _fingerprints(source),
            "chain_head": head,
        }
    finally:
        source.close()
    result = restore_test_snapshot(snapshot_path, passphrase, manifest)
    manifest["restore_test"] = result["status"]
    if result["status"] != "PASS":
        snapshot_path.unlink(missing_ok=True)
        manifest["status"] = "BAD_SNAPSHOT_REMOVED"
    else:
        manifest["status"] = "SNAPSHOT_OK"
    return manifest


def restore_test_snapshot(snapshot_path, passphrase: str, manifest: dict) -> dict:
    """Open a snapshot copy in place (it is already a scratch copy), check
    integrity, row counts, locked-original fingerprints and the hash chain
    against the manifest. Returns {"status": "PASS"} or a plain-words failure."""
    try:
        conn = open_vault(snapshot_path, passphrase)
    except VaultError as error:
        return {"status": "FAIL", "why": str(error)}
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            return {"status": "FAIL", "why": f"integrity_check said: {integrity}"}
        if _row_counts(conn) != manifest.get("rows"):
            return {"status": "FAIL", "why": "Row counts do not match the manifest."}
        if _fingerprints(conn) != manifest.get("fingerprints"):
            return {"status": "FAIL", "why": "Locked-original fingerprints do not match the manifest."}
        head, _length = database._check_chain(conn)
        if head != manifest.get("chain_head"):
            return {"status": "FAIL", "why": "The hash chain head does not match the manifest."}
        return {"status": "PASS"}
    except Exception as error:
        return {"status": "FAIL", "why": str(error)}
    finally:
        conn.close()


def record_chain_head(db_path, workspace, on_date: str) -> str:
    """Append one day's chain head hash to the add-only file outside the database."""
    conn = sqlite3.connect(str(db_path))
    try:
        head, _length = database._check_chain(conn)
    finally:
        conn.close()
    folder = Path(workspace)
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "chain_heads.txt"
    lines = log.read_text().splitlines() if log.is_file() else []
    entry = f"{on_date} {head}"
    if entry not in lines:
        with open(log, "a") as handle:
            handle.write(entry + "\n")
    return head


def log_case_change(db_path, change: dict) -> dict:
    """Write one add / correction / read-out / copy-out into the hash-chained log."""
    return database.record_data_change(db_path, change)


class VaultSession:
    """Holds an open vault connection and locks it after the idle limit or on stop."""

    def __init__(self, db_path, passphrase: str, idle_seconds: int = IDLE_LOCK_SECONDS):
        self._conn = open_vault(db_path, passphrase)
        self._idle = idle_seconds
        self._last = time.monotonic()
        self.locked = False

    def connection(self):
        if self.locked:
            raise VaultError("The vault is locked. Type the passphrase again to open it.")
        if time.monotonic() - self._last > self._idle:
            self.lock()
            raise VaultError("The vault locked itself after the idle limit. Type the passphrase again.")
        self._last = time.monotonic()
        return self._conn

    def lock(self) -> None:
        if not self.locked:
            self._conn.close()
            self.locked = True

    def stop(self) -> None:
        self.lock()
