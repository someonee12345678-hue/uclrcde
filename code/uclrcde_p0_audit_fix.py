"""Independent restore search probe for UCLRCDE (Batch UAF-1).

Inputs: made-up synthetic matters, SQLite connections opened by the caller and run ids.
Outputs: result dicts with a status of OK or BLOCKED, an operation name and a reason when blocked.
Errors: bad input gives a BLOCKED result; nothing here raises for bad input.
The expected search hit is fixed from the original before the restore runs. No legal text is
generated, no file is written, and a synthetic restore is never reported as live proof.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3

import uclrcde_p0_search as p0

_CASE_PREFIX = "MATTER-SYNTH-"
_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")
_HASH_PATTERN = re.compile(r"[0-9a-f]{64}")


def _blocked(operation: str, reason: str) -> dict:
    """Inputs: operation name and reason. Outputs: a BLOCKED result. Errors: none."""
    return {"status": "BLOCKED", "operation": operation, "reason": reason}


def _canonical(value: object) -> str:
    """Inputs: any JSON value. Outputs: canonical JSON text. Errors: none for plain data."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _content(conn: sqlite3.Connection) -> dict:
    """Inputs: a connection. Outputs: each table's rows as sorted canonical JSON. Errors: sqlite3.Error."""
    names = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    result = {}
    for name in names:
        quoted = '"' + name.replace('"', '""') + '"'
        rows = [_canonical([v.hex() if isinstance(v, bytes) else v for v in row])
                for row in conn.execute(f"SELECT * FROM {quoted}")]
        result[name] = sorted(rows)
    return result


def build_restore_probe(fixture_case_id, fixture_doc_id, query, expected_source_sha256) -> dict:
    """Fix the restore search probe before the restore runs.

    Inputs: a made-up case id starting MATTER-SYNTH-, a document id of 1 to 64 letters, digits,
    dot, dash or underscore, a one-line query of 1 to 200 characters and a lowercase SHA-256.
    Outputs: {"status": "OK", "operation": "probe", "probe": {case_id, doc_id, query, expected_sha256}}.
    Errors: none raised; a bad value gives a BLOCKED result.
    """
    if not isinstance(fixture_case_id, str) or not fixture_case_id.startswith(_CASE_PREFIX) \
            or not _ID_PATTERN.fullmatch(fixture_case_id) or fixture_case_id == _CASE_PREFIX:
        return _blocked("probe", "case id must be a made-up id starting MATTER-SYNTH-")
    if not isinstance(fixture_doc_id, str) or not _ID_PATTERN.fullmatch(fixture_doc_id):
        return _blocked("probe", "doc id must be 1-64 letters, digits, dot, dash or underscore")
    if not isinstance(query, str) or not query.strip() or len(query) > 200 or "\n" in query or "\r" in query:
        return _blocked("probe", "query must be one non-empty line of at most 200 characters")
    if not isinstance(expected_source_sha256, str) or not _HASH_PATTERN.fullmatch(expected_source_sha256):
        return _blocked("probe", "expected hash must be 64 lowercase hex characters")
    return {"status": "OK", "operation": "probe",
            "probe": {"case_id": fixture_case_id, "doc_id": fixture_doc_id, "query": query,
                      "expected_sha256": expected_source_sha256}}


def _valid_probe(probe: object) -> bool:
    """Inputs: any value. Outputs: True when it is a probe built by build_restore_probe. Errors: none."""
    if not isinstance(probe, dict):
        return False
    rebuilt = build_restore_probe(probe.get("case_id"), probe.get("doc_id"), probe.get("query"),
                                  probe.get("expected_sha256"))
    return rebuilt["status"] == "OK"


def check_restore_fixture_input(probe, original_evidence) -> dict:
    """Check that the expected hit was recorded from the original, before the snapshot.

    Inputs: the probe dict and original_evidence {"stage": "pre_restore", "case_id", "doc_id", "sha256"}.
    Outputs: {"status": "OK", "operation": "probe_binding"} when the stage and all three values match.
    Errors: none raised; another stage, a mismatch or a non-dict gives a BLOCKED result.
    """
    if not _valid_probe(probe) or not isinstance(original_evidence, dict):
        return _blocked("probe_binding", "probe and original evidence must be valid dicts")
    if original_evidence.get("stage") != "pre_restore":
        return _blocked("probe_binding", "evidence must be recorded from the original (stage pre_restore)")
    if (original_evidence.get("case_id") != probe["case_id"] or original_evidence.get("doc_id") != probe["doc_id"]
            or original_evidence.get("sha256") != probe["expected_sha256"]):
        return _blocked("probe_binding", "original evidence does not match the probe")
    return {"status": "OK", "operation": "probe_binding"}


def check_expected_restore_hit(restored_conn, probe) -> dict:
    """Search the restored copy for the document the probe named in advance.

    Inputs: the restored sqlite3 connection and a probe dict.
    Outputs: {"status": "OK", "operation": "restore_probe", "hit": True} when the document is found
    and its text hashes to both the stored digest and the expected digest.
    Errors: none raised; a missing hit, a different digest, a bad input or an SQLite error is BLOCKED.
    """
    if not isinstance(restored_conn, sqlite3.Connection) or not _valid_probe(probe):
        return _blocked("restore_probe", "need a sqlite3 connection and a valid probe")
    phrase = '"' + probe["query"].replace('"', '""') + '"'
    try:
        hits = [row[0] for row in restored_conn.execute(
            "SELECT doc_id FROM source_documents_fts WHERE source_documents_fts MATCH ? AND case_id = ?",
            (phrase, probe["case_id"]))]
        if probe["doc_id"] not in hits:
            return _blocked("restore_probe", "the expected document was not found by the search")
        row = restored_conn.execute("SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ?",
                                    (probe["doc_id"],)).fetchone()
    except sqlite3.Error as error:
        return _blocked("restore_probe", f"search failed: {error}")
    if row is None:
        return _blocked("restore_probe", "the expected document is not in the restored copy")
    digest = hashlib.sha256(row[0].encode("utf-8")).hexdigest()
    if digest != row[1] or digest != probe["expected_sha256"]:
        return _blocked("restore_probe", "the restored text has a different digest")
    return {"status": "OK", "operation": "restore_probe", "hit": True}


def build_checked_restore(snapshot_conn, restored_conn, manifest, probe, original_evidence) -> dict:
    """Restore a snapshot and prove it with the independently fixed search probe.

    Inputs: snapshot and empty restore sqlite3 connections, the snapshot manifest, a probe and the
    original evidence recorded before the snapshot.
    Outputs: {"status": "OK", "operation": "restore", "evidence_kind": "fixture", "live_proof": False,
    "restored_digests", "probe_hit": True, "probe"}; the probe stays on the device.
    Errors: none raised; the first failing step is returned as its own BLOCKED result.
    """
    first = check_restore_fixture_input(probe, original_evidence)
    if first["status"] != "OK":
        return first
    if not isinstance(snapshot_conn, sqlite3.Connection) or not isinstance(restored_conn, sqlite3.Connection):
        return _blocked("restore", "snapshot and restored must be sqlite3 connections")
    try:
        before = _content(snapshot_conn)
    except sqlite3.Error as error:
        return _blocked("restore", f"snapshot could not be read: {error}")
    restore = p0.check_p0_sqlite_restore(snapshot_conn, restored_conn, manifest)
    if restore.get("status") != "OK":
        return restore
    hit = check_expected_restore_hit(restored_conn, probe)
    if hit["status"] != "OK":
        return hit
    try:
        unchanged = _content(snapshot_conn) == before
    except sqlite3.Error as error:
        return _blocked("restore", f"snapshot could not be read again: {error}")
    if not unchanged:
        return _blocked("restore", "the snapshot changed during the restore")
    return {"status": "OK", "operation": "restore", "evidence_kind": "fixture", "live_proof": False,
            "restored_digests": copy.deepcopy(restore["restored_digests"]), "probe_hit": True,
            "probe": copy.deepcopy(probe)}


def build_restore_audit_status(result, public_run_id) -> dict:
    """Give the server a status only: no case, document, query, digest or count.

    Inputs: a result dict from build_checked_restore and a public run id.
    Outputs: the server-control receipt from uclrcde_p0_search with device_acceptance NOT_CHECKED added.
    Errors: none raised; a run id with private text or a result that is not a result dict is BLOCKED.
    """
    receipt = p0.build_p0_search_control_receipt(result, p0.SERVER_CONTROL_DESTINATION, public_run_id)
    if receipt.get("status") != "OK":
        return receipt
    answer = copy.deepcopy(receipt)
    answer["device_acceptance"] = "NOT_CHECKED"
    return answer
