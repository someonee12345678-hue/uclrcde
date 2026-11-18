"""Phase 0 local search and safe SQLite snapshots for UCLRCDE (Batch P0-6).

Everything here is offline, standard library only, and works on the local
device. Search reuses the existing locked-source FTS5 index in
`uclrcde_core`; snapshots use the SQLite backup API; nothing private is ever
sent to a server. Every public function returns a dict whose `status` is
`OK`, `BLOCKED` or `NOT_CHECKED`, with a `reason` on refusal. Invalid input
changes nothing.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime

import uclrcde_core as core

LOCAL_DESTINATION = "127.0.0.1"
SERVER_CONTROL_DESTINATION = "server-control"
OPERATION_KINDS = frozenset({"capability", "search", "snapshot", "restore"})
_REQUIRED_COLUMNS = {
    "source_documents": {"doc_id", "case_id", "title", "source_type", "raw_text", "sha256", "locked_at"},
}
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _blocked(operation: str, reason: str) -> dict:
    return {"status": "BLOCKED", "operation": operation, "reason": reason}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _db_file(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    return row[2] if row and row[2] else ""


def _same_database(first: sqlite3.Connection, second: sqlite3.Connection) -> bool:
    if first is second:
        return True
    a, b = _db_file(first), _db_file(second)
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


def _is_empty(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0


def _logical_digests(conn: sqlite3.Connection) -> dict:
    """Return schema and per-table content digests for a database."""
    schema_rows = conn.execute(
        "SELECT type, name, COALESCE(sql, '') FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    tables = {}
    for kind, name, _sql in schema_rows:
        if kind != "table":
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        rows = sorted(_canonical_json([v.hex() if isinstance(v, bytes) else v for v in row]) for row in conn.execute(f"SELECT * FROM {quoted}"))
        tables[name] = {"rows": len(rows), "sha256": _sha256_text("\n".join(rows))}
    return {"schema_sha256": _sha256_text(_canonical_json(schema_rows)), "tables": tables}


def _integrity_ok(conn: sqlite3.Connection) -> bool:
    rows = conn.execute("PRAGMA integrity_check").fetchall()
    return len(rows) == 1 and rows[0][0] == "ok"


def _valid_time(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


# P0-6-01
def check_p0_search_capability(conn) -> dict:
    """Observe whether the accepted local database can do FTS5 search.

    Inputs: an open sqlite3.Connection to the local UCLRCDE database.
    Outputs: {"status", "operation", "available", "sqlite_version"} and a
    `reason` when unavailable. Nothing is installed, created or changed.
    Errors: a wrong schema or missing FTS5 gives BLOCKED, never a silent
    keyword fallback.
    """
    if not isinstance(conn, sqlite3.Connection):
        return _blocked("capability", "conn must be an open sqlite3 connection")
    version = sqlite3.sqlite_version
    try:
        for table, needed in _REQUIRED_COLUMNS.items():
            found = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if not found:
                return {**_blocked("capability", f"table {table} is missing"), "available": False, "sqlite_version": version}
            missing = sorted(needed - found)
            if missing:
                return {**_blocked("capability", f"table {table} lacks columns {missing}"), "available": False, "sqlite_version": version}
        fts = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'source_documents_fts' AND type = 'table'"
        ).fetchone()
        if fts is None or "fts5" not in (fts[0] or "").lower():
            return {**_blocked("capability", "FTS5 index source_documents_fts is missing"), "available": False, "sqlite_version": version}
        conn.execute("SELECT COUNT(*) FROM source_documents_fts WHERE source_documents_fts MATCH ?", ('"probe"',)).fetchone()
    except sqlite3.Error as error:
        return {**_blocked("capability", f"FTS5 query failed: {error}"), "available": False, "sqlite_version": version}
    return {"status": "OK", "operation": "capability", "available": True, "sqlite_version": version}


# P0-6-02
def _excerpt(text: str, words: str) -> str:
    """Return the exact stored line containing the words (or the first line)."""
    match = re.search(re.escape(words.strip()), text, re.IGNORECASE)
    start = match.start() if match else 0
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", start)
    line_end = len(text) if line_end == -1 else line_end
    return text[line_start:line_end][:300]


def build_p0_local_search(db_path, case_id, words, limit=20) -> dict:
    """Search one matter's locked documents with the existing FTS5 index.

    Inputs: database path, matter id, search words, limit (integer 1-100).
    Outputs: {"status": "OK", "hits": [{"doc_id", "sha256", "excerpt"}],
    "notice"} where each excerpt is a slice of the stored text whose SHA-256
    was re-checked. Errors: unknown matter, empty words, bad limit, or a
    tampered or cross-matter document gives BLOCKED. No answers are generated.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        return _blocked("search", "limit must be an integer from 1 to 100")
    try:
        doc_ids = core.search_locked_documents(db_path, case_id, words)
    except (ValueError, sqlite3.Error) as error:
        return _blocked("search", str(error))
    scoped_case = case_id.strip()
    conn = core.open_uclrcde_db(db_path)
    try:
        hits = []
        for doc_id in doc_ids[:limit]:
            row = conn.execute(
                "SELECT case_id, raw_text, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if row is None or row[0] != scoped_case:
                return _blocked("search", f"document {doc_id} is not in this matter")
            if _sha256_text(row[1]) != row[2]:
                return _blocked("search", f"document {doc_id} no longer matches its sealed SHA-256")
            hits.append({"doc_id": doc_id, "sha256": row[2], "excerpt": _excerpt(row[1], words)})
    finally:
        conn.close()
    return {"status": "OK", "operation": "search", "hits": hits, "notice": core.LEGAL_INFORMATION_NOTICE}


# P0-6-03
def build_p0_sqlite_snapshot(source_conn, destination_conn, manifest_id, now) -> dict:
    """Copy a live database into an empty destination with the backup API.

    Inputs: source connection, empty caller-opened destination connection,
    manifest id (non-empty text), `now` (ISO 8601 time with offset).
    Outputs: {"status": "OK", "manifest", "manifest_json"}; the manifest holds
    schema and content digests, the id and the time. Errors: self-backup, an
    occupied destination, a failed backup or a failed integrity check gives
    BLOCKED. A live database file is never copied byte for byte.
    """
    if not isinstance(source_conn, sqlite3.Connection) or not isinstance(destination_conn, sqlite3.Connection):
        return _blocked("snapshot", "source and destination must be sqlite3 connections")
    if not isinstance(manifest_id, str) or not manifest_id.strip():
        return _blocked("snapshot", "manifest_id must be a non-empty string")
    if not _valid_time(now):
        return _blocked("snapshot", "now must be an ISO 8601 time with a UTC offset")
    if _same_database(source_conn, destination_conn):
        return _blocked("snapshot", "destination is the source database")
    try:
        if not _is_empty(destination_conn):
            return _blocked("snapshot", "destination is not empty")
        source_conn.backup(destination_conn)
        if not _integrity_ok(destination_conn):
            return _blocked("snapshot", "snapshot failed the integrity check")
        digests = _logical_digests(destination_conn)
        source_digests = _logical_digests(source_conn)
    except sqlite3.Error as error:
        return _blocked("snapshot", f"backup was busy or incomplete: {error}")
    if digests != source_digests:
        return _blocked("snapshot", "snapshot content differs from the source")
    manifest = {
        "schema_version": 1,
        "manifest_id": manifest_id.strip(),
        "created_at": now,
        "schema_sha256": digests["schema_sha256"],
        "tables": digests["tables"],
    }
    manifest["manifest_sha256"] = _sha256_text(_canonical_json(manifest))
    return {"status": "OK", "operation": "snapshot", "manifest": manifest, "manifest_json": _canonical_json(manifest)}


# P0-6-04
def check_p0_sqlite_restore(snapshot_conn, restored_conn, manifest) -> dict:
    """Restore a snapshot into an empty isolated connection and prove it works.

    Inputs: snapshot connection, empty restore connection, manifest dict from
    `build_p0_sqlite_snapshot`. Outputs: {"status": "OK", "restored_digests",
    "search_proof"} after integrity, manifest digests and a real FTS5 search
    over the restored copy all pass. Errors: an occupied destination, the
    working database as destination, a changed manifest or content, or a failed
    search proof gives BLOCKED. Original locked texts are never altered.
    """
    if not isinstance(snapshot_conn, sqlite3.Connection) or not isinstance(restored_conn, sqlite3.Connection):
        return _blocked("restore", "snapshot and restored must be sqlite3 connections")
    if not isinstance(manifest, dict):
        return _blocked("restore", "manifest must be a dict")
    claimed = manifest.get("manifest_sha256")
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    if claimed != _sha256_text(_canonical_json(body)) or not isinstance(body.get("tables"), dict):
        return _blocked("restore", "manifest has been changed or is incomplete")
    if _same_database(snapshot_conn, restored_conn):
        return _blocked("restore", "restore target is the snapshot itself")
    try:
        if not _is_empty(restored_conn):
            return _blocked("restore", "restore target is not empty")
        expected = {"schema_sha256": body.get("schema_sha256"), "tables": body["tables"]}
        if _logical_digests(snapshot_conn) != expected:
            return _blocked("restore", "snapshot content does not match the manifest")
        snapshot_conn.backup(restored_conn)
        if not _integrity_ok(restored_conn):
            return _blocked("restore", "restored copy failed the integrity check")
        restored = _logical_digests(restored_conn)
        if restored != expected:
            return _blocked("restore", "restored content does not match the manifest")
        proof = _search_proof(restored_conn)
    except sqlite3.Error as error:
        return _blocked("restore", f"restore failed: {error}")
    if proof is None:
        return _blocked("restore", "restored copy holds no locked document to search")
    if not proof["hit"]:
        return _blocked("restore", "search proof failed on the restored copy")
    return {"status": "OK", "operation": "restore", "restored_digests": restored, "search_proof": proof}


def _search_proof(conn: sqlite3.Connection):
    """Search the restored copy for words taken from its first locked document."""
    row = conn.execute(
        "SELECT doc_id, case_id, raw_text, sha256 FROM source_documents ORDER BY doc_id LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    doc_id, case_id, text, sealed = row
    tokens = re.findall(r"[A-Za-z0-9]+", text)[:3]
    if not tokens or _sha256_text(text) != sealed:
        return {"doc_id": doc_id, "hit": False}
    query = '"' + " ".join(tokens) + '"'
    found = [
        r[0]
        for r in conn.execute(
            "SELECT doc_id FROM source_documents_fts WHERE source_documents_fts MATCH ? AND case_id = ?", (query, case_id)
        )
    ]
    return {"doc_id": doc_id, "hit": doc_id in found}


# P0-6-05
def _private_strings(value) -> list:
    found = []
    if isinstance(value, str):
        if len(value) >= 3:
            found.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            found.extend(_private_strings(key))
            found.extend(_private_strings(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_private_strings(item))
    return found


def build_p0_search_control_receipt(result, destination, public_run_id) -> dict:
    """Return a result to this device, or only a minimal public status elsewhere.

    Inputs: a result dict from this module, a destination (`127.0.0.1` or
    `server-control`) and a public run id. Outputs: for `127.0.0.1` a copy of
    the full result; for `server-control` only {public_run_id, operation,
    outcome} with no identifiers, queries, excerpts, paths, names, counts or
    digests. Errors: any other destination, a bad result, or a run id that
    embeds private text gives BLOCKED and exports nothing.
    """
    if not isinstance(result, dict) or result.get("status") not in {"OK", "BLOCKED", "NOT_CHECKED"}:
        return _blocked("receipt", "result must be a result dict with a valid status")
    operation = result.get("operation")
    if operation not in OPERATION_KINDS:
        return _blocked("receipt", "result has an unknown operation kind")
    if destination == LOCAL_DESTINATION:
        return {"status": "OK", "operation": "receipt", "destination": destination, "result": copy.deepcopy(result)}
    if destination != SERVER_CONTROL_DESTINATION:
        return _blocked("receipt", "unsupported destination; private data stays on this device")
    if not isinstance(public_run_id, str) or not _RUN_ID_PATTERN.match(public_run_id):
        return _blocked("receipt", "public_run_id must be 1-64 letters, digits, dot, dash or underscore")
    lowered = public_run_id.lower()
    for private in _private_strings({k: v for k, v in result.items() if k not in {"status", "operation"}}):
        if private.lower() in lowered:
            return _blocked("receipt", "public_run_id must not contain private result text")
    outcome = "success" if result["status"] == "OK" else "blocked"
    return {
        "status": "OK",
        "operation": "receipt",
        "destination": destination,
        "receipt": {"public_run_id": public_run_id, "operation": operation, "outcome": outcome},
    }
