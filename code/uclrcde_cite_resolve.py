"""Resolve a citation into separate stored fields (apccs #539).

The design, borrowed from Cite Counsel's approach as picked by the T7
tool test: return the matched record, the source link and the proposed
citation as separate fields, so a reviewer can fix formatting without
losing the source, and keep an unresolved state visible -- an unresolved
citation is never filled in from memory. The regression method (change
one field at a time in synthetic examples) is borrowed from the Legal
Citation Verification Lab's approach. No code is copied from any
outside tool.

What the engine already had: `uclrcde_oracle.find_canadian_citations`
finds neutral-citation-shaped strings and marks bad shapes, and
`check_citations_in_library` reports whether a citation string appears
in the library's provenance. What was missing is a stored record that
keeps court, year, number and language as separate fields next to the
stored source link and the document snapshot hash; this module adds
that record (`citation_records`) and resolves against it, cross-checking
the stored source link against the document's provenance row so a wrong
source identity is caught too. Citation links stay separate from
treatment: nothing here says a case was followed, distinguished or
overruled.

Python 3.11+ standard library only. No network. Never imports APCCS
code. Made-up data only in tests.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

import uclrcde_core as core
import uclrcde_oracle as oracle

_SCHEMA = """
CREATE TABLE IF NOT EXISTS citation_records (
    doc_id TEXT PRIMARY KEY REFERENCES source_documents(doc_id),
    court TEXT NOT NULL,
    year INTEGER NOT NULL,
    number INTEGER NOT NULL,
    language TEXT NOT NULL,
    source_url TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
"""

_PINPOINT_RE = re.compile(r"\bat\s+para(?:graph)?\s*(\d{1,9})", re.IGNORECASE)
_PARAGRAPH_START = re.compile(r"^[^\S\n]*([0-9]{1,9})\. ", re.MULTILINE)
_RECORD_COLUMNS = ("doc_id", "court", "year", "number", "language", "source_url", "snapshot_sha256")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _open(db_path) -> sqlite3.Connection:
    """Open the shared database (through `open_uclrcde_db` only) and add the citation record table."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def _provenance_url(conn: sqlite3.Connection, doc_id: str) -> str | None:
    if not _table_exists(conn, "source_provenance"):
        return None
    row = conn.execute("SELECT source_url FROM source_provenance WHERE doc_id = ?", (doc_id,)).fetchone()
    return row[0] if row else None


def _parse_single(citation_text) -> dict:
    """Parse exactly one well-formed neutral citation, or raise ValueError."""
    if not isinstance(citation_text, str) or not citation_text.strip():
        raise ValueError("citation_text must be a non-empty string")
    found = oracle.find_canadian_citations(citation_text)
    distinct = {item["normalized"] for item in found}
    if len(found) != 1 or len(distinct) != 1:
        raise ValueError("citation_text must contain exactly one citation")
    if found[0]["status"] != "FORMAT_OK":
        raise ValueError(f"citation is not well-formed: {found[0]['citation']!r}")
    return found[0]


def record_citation(db_path, doc_id, citation_text, language, source_url=None) -> dict:
    """Store the separate fields of one document's citation.

    Inputs: db_path (the UCLRCDE database), doc_id (a locked source
        document), citation_text (text holding exactly one well-formed
        neutral citation), language (the stored document's language,
        for example "en" or "fr") and source_url (the stored source
        link; when omitted, the document's source_provenance link is
        used).
    Outputs: the stored record as a dict with doc_id, court, year,
        number, language, source_url and snapshot_sha256 (the verified
        document's hash at record time), plus already_recorded -- True
        when the identical record was already stored.
    Errors: ValueError when the document is not stored and verified,
        the citation text does not hold exactly one well-formed
        citation, the language is empty, no source link is available,
        or a different record is already stored for the document.
    """
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("doc_id must be a non-empty string")
    if not isinstance(language, str) or not language.strip() or len(language.strip()) > 20:
        raise ValueError("language must be a non-empty string of at most 20 characters")
    parsed = _parse_single(citation_text)
    conn = _open(db_path)
    try:
        doc = core._verified_document(conn, doc_id)
        url = source_url if source_url is not None else _provenance_url(conn, doc_id)
        if not isinstance(url, str) or not url.strip():
            raise ValueError("a stored source link is required: pass source_url or store provenance first")
        record = {
            "doc_id": doc_id,
            "court": parsed["court"],
            "year": parsed["year"],
            "number": parsed["number"],
            "language": language.strip(),
            "source_url": url.strip(),
            "snapshot_sha256": doc["sha256"],
        }
        existing = conn.execute(
            "SELECT " + ", ".join(_RECORD_COLUMNS) + " FROM citation_records WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        if existing is not None:
            stored = dict(zip(_RECORD_COLUMNS, existing))
            if stored == record:
                return {**stored, "already_recorded": True}
            raise ValueError(f"doc_id {doc_id!r} already has a different citation record stored")
        with conn:
            conn.execute(
                "INSERT INTO citation_records (doc_id, court, year, number, language, source_url,"
                " snapshot_sha256, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*[record[column] for column in _RECORD_COLUMNS], _now()),
            )
        return {**record, "already_recorded": False}
    finally:
        conn.close()


def _paragraph_numbers(text: str) -> set[int]:
    return {int(m.group(1)) for m in _PARAGRAPH_START.finditer(text)}


def resolve_citation(db_path, citation_text) -> dict:
    """Resolve one citation against the stored citation records.

    Inputs: db_path (the UCLRCDE database) and citation_text (text
        holding one neutral citation, optionally with an
        "at para N" pinpoint).
    Outputs: a dict with status -- RESOLVED, UNRESOLVED (well-formed
        but not in the library, or caught by a cross-check, with the
        reason), MALFORMED, or AMBIGUOUS (more than one stored match,
        whose doc_ids are listed in candidates) -- plus, when resolved,
        matched_record (doc_id, court, year, number, language, stored
        source URL and snapshot hash as separate fields), source_link
        and proposed_citation as their own fields, the pinpoint and its
        pinpoint_status, and the legal information notice. An
        unresolved citation is reported, never filled from memory.
    Errors: ValueError for an empty or non-string citation_text.
    """
    if not isinstance(citation_text, str) or not citation_text.strip():
        raise ValueError("citation_text must be a non-empty string")
    result: dict = {
        "status": "MALFORMED",
        "matched_record": None,
        "source_link": None,
        "proposed_citation": None,
        "pinpoint": None,
        "pinpoint_status": None,
        "reason": None,
        "candidates": [],
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }
    pinpoint_match = _PINPOINT_RE.search(citation_text)
    if pinpoint_match:
        result["pinpoint"] = int(pinpoint_match.group(1))
    found = oracle.find_canadian_citations(citation_text)
    distinct = {item["normalized"] for item in found}
    if len(found) != 1 or len(distinct) != 1:
        result["reason"] = "the text does not hold exactly one citation"
        return result
    parsed = found[0]
    if parsed["status"] != "FORMAT_OK":
        result["reason"] = "the citation is not well-formed (unknown court code or out-of-range year/number)"
        return result
    conn = _open(db_path)
    try:
        rows = conn.execute(
            "SELECT " + ", ".join(_RECORD_COLUMNS) + " FROM citation_records"
            " WHERE court = ? AND year = ? AND number = ? ORDER BY doc_id",
            (parsed["court"], parsed["year"], parsed["number"]),
        ).fetchall()
        records = [dict(zip(_RECORD_COLUMNS, row)) for row in rows]
        if not records:
            result["status"] = "UNRESOLVED"
            result["reason"] = "well-formed, but no stored record matches it in the library"
            return result
        if len(records) > 1:
            result["status"] = "AMBIGUOUS"
            result["candidates"] = [record["doc_id"] for record in records]
            result["reason"] = "more than one stored record matches this citation"
            return result
        record = records[0]
        try:
            doc = core._verified_document(conn, record["doc_id"])
        except ValueError:
            result["status"] = "UNRESOLVED"
            result["reason"] = "the stored record's document is no longer stored and verified"
            return result
        if doc["sha256"] != record["snapshot_sha256"]:
            result["status"] = "UNRESOLVED"
            result["reason"] = "the stored document no longer matches the record's snapshot hash"
            return result
        provenance_url = _provenance_url(conn, record["doc_id"])
        if provenance_url is not None and provenance_url != record["source_url"]:
            result["status"] = "UNRESOLVED"
            result["reason"] = "the record's source link does not match the stored provenance source identity"
            return result
        if result["pinpoint"] is not None:
            if result["pinpoint"] in _paragraph_numbers(doc["raw_text"]):
                result["pinpoint_status"] = "OK"
            else:
                result["status"] = "UNRESOLVED"
                result["pinpoint_status"] = "NOT_IN_DOCUMENT"
                result["reason"] = f"pinpoint para {result['pinpoint']} is not in the stored document"
                return result
        proposed = f"{record['year']} {record['court']} {record['number']}"
        if result["pinpoint"] is not None:
            proposed += f" at para {result['pinpoint']}"
        result["status"] = "RESOLVED"
        result["matched_record"] = record
        result["source_link"] = record["source_url"]
        result["proposed_citation"] = proposed
        return result
    finally:
        conn.close()
