"""B22 passage-level retrieval (apccs #595). New file; standard library +
SQLite FTS5 only. NOT connected to the live search path: it is kept only
if it beats today's search on the gold set and the new long-document
questions (see test_uclrcde_passages.py for the scores).

What it does:
  - splits each locked document section-first (a line that opens a
    section — "Rule 12.", "Section 5", "[12]", a PART heading — starts a
    new passage; otherwise paragraph breaks), keeping the ORIGINAL
    character offsets, so every passage maps back to the locked text
    exactly;
  - stores one row per passage with tags: jurisdiction, court/tribunal,
    document type, section, in-force from/to (when recorded), source id,
    the document's SHA-256 and certification state;
  - searches passages with plain words (not one exact phrase): FTS5 BM25
    with per-field weights, fused (Reciprocal Rank Fusion) with exact
    legal-term matches from the term catalog;
  - filters: in-force on a date (reusing check_section_in_force_on),
    jurisdiction, and primary-law-only mode, which refuses secondary
    sources in code;
  - never searches a tampered document: the stored SHA-256 is checked
    against the locked text at index time and again at search time.

Term catalog: terms and synonyms tied to passage ids. Only a person can
certify a term (certify_term requires the person's name); uncertified
terms are returned flagged "not checked".
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

import uclrcde_core as core
import uclrcde_sources as sources

_SCHEMA = """
CREATE TABLE IF NOT EXISTS psg_passages (
    passage_id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    section TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    court TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    in_force_from TEXT,
    in_force_to TEXT,
    source_id TEXT NOT NULL,
    doc_sha256 TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS psg_passages_fts USING fts5(
    body, section, doc_id UNINDEXED, passage_id UNINDEXED, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS psg_terms (
    term TEXT NOT NULL,
    synonym TEXT NOT NULL,
    passage_id INTEGER NOT NULL,
    certified INTEGER NOT NULL DEFAULT 0,
    certified_by TEXT
);
CREATE INDEX IF NOT EXISTS psg_terms_lookup ON psg_terms (synonym);
"""

_SECTION_RE = re.compile(
    r"^(?:rule|section|sec\.?|article|part|schedule|form)\s+([0-9]+(?:\.[0-9]+)*[A-Za-z]?)"
    r"|^\[([0-9]+)\]", re.IGNORECASE)
_PRIMARY_TYPES = {"PUBLIC_LAW"}
_RRF_K = 60


def _ensure(db_path) -> sqlite3.Connection:
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def split_passages(text: str) -> list[dict]:
    """Section-first chunking with original offsets.

    A line that opens a section starts a new passage; a blank line ends a
    paragraph passage. Every passage's text is text[start:end] exactly.
    """
    passages = []
    current_start = None
    current_section = ""
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        match = _SECTION_RE.match(stripped)
        if match and current_start is not None and text[current_start:offset].strip():
            passages.append({"start": current_start, "end": offset, "section": current_section})
            current_start = None
        if match:
            if current_start is None:
                current_start = offset
            current_section = (match.group(1) or match.group(2) or stripped[:40])
        elif current_start is None and stripped:
            current_start = offset
            current_section = current_section or ""
        if not stripped and current_start is not None:
            passages.append({"start": current_start, "end": offset, "section": current_section})
            current_start = None
        offset += len(line)
    if current_start is not None and text[current_start:].strip():
        passages.append({"start": current_start, "end": len(text), "section": current_section})
    return [p for p in passages if text[p["start"]:p["end"]].strip()]


def index_document(db_path, case_id: str, doc_id: str) -> dict:
    """Index one locked document's passages. Refuses a tampered document
    (stored hash does not match the locked text) — it is never searched."""
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("doc_id must be non-empty text")
    conn = _ensure(db_path)
    try:
        row = conn.execute(
            "SELECT case_id, source_type, raw_text, sha256 FROM source_documents WHERE doc_id = ?",
            (doc_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown document: {doc_id}")
        doc_case, source_type, raw_text, stored_hash = row
        if _sha256(raw_text) != stored_hash:
            return {"status": "REFUSED", "reason": "document hash mismatch — tampered documents are never searched",
                    "doc_id": doc_id}
        matter = conn.execute(
            "SELECT jurisdiction, court_level FROM matters WHERE matter_id = ?",
            (doc_case,)).fetchone()
        jurisdiction, court = matter if matter else ("", "")
        dates = {}
        if sources is not None:
            try:
                date_rows = conn.execute(
                    "SELECT section_ref, in_force_from, in_force_to FROM law_section_dates WHERE doc_id = ?",
                    (doc_id,)).fetchall()
                dates = {ref: (start, end) for ref, start, end in date_rows}
            except sqlite3.Error:
                dates = {}
        with conn:
            conn.execute("DELETE FROM psg_passages WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM psg_passages_fts WHERE doc_id = ?", (doc_id,))
            for passage in split_passages(raw_text):
                start, end, section = passage["start"], passage["end"], passage["section"]
                in_from, in_to = dates.get(section, (None, None))
                cursor = conn.execute(
                    "INSERT INTO psg_passages (doc_id, case_id, start, end, section, jurisdiction, court,"
                    " doc_type, in_force_from, in_force_to, source_id, doc_sha256)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (doc_id, doc_case, start, end, section, jurisdiction, court, source_type,
                     in_from, in_to, doc_id, stored_hash))
                conn.execute(
                    "INSERT INTO psg_passages_fts (body, section, doc_id, passage_id) VALUES (?, ?, ?, ?)",
                    (raw_text[start:end], section, doc_id, cursor.lastrowid))
        count = conn.execute("SELECT COUNT(*) FROM psg_passages WHERE doc_id = ?", (doc_id,)).fetchone()[0]
        return {"status": "INDEXED", "doc_id": doc_id, "passages": count, "doc_sha256": stored_hash}
    finally:
        conn.close()


def add_term(db_path, term: str, synonyms: list[str], passage_id: int) -> dict:
    """Add a catalog term tied to a passage. Starts UNCERTIFIED: only a
    person can certify (see certify_term); uncertified terms are shown as
    not checked."""
    if not isinstance(term, str) or not term.strip():
        raise ValueError("term must be non-empty text")
    if not isinstance(synonyms, list) or not synonyms:
        raise ValueError("synonyms must be a non-empty list")
    conn = _ensure(db_path)
    try:
        if conn.execute("SELECT 1 FROM psg_passages WHERE passage_id = ?", (passage_id,)).fetchone() is None:
            raise ValueError(f"unknown passage: {passage_id}")
        with conn:
            # One row per catalog word (term words and each synonym's words),
            # so a plain-words query can meet the catalog halfway.
            words = set()
            for phrase in {term, *synonyms}:
                words.update(_words(str(phrase)))
            for word in words:
                conn.execute(
                    "INSERT INTO psg_terms (term, synonym, passage_id, certified, certified_by)"
                    " VALUES (?, ?, ?, 0, NULL)",
                    (term.strip(), word, passage_id))
        return {"status": "ADDED", "term": term, "certified": False, "shown_as": "not checked"}
    finally:
        conn.close()


def certify_term(db_path, term: str, person: str) -> dict:
    """Certify a term. Person only: an empty or missing person name is
    refused — software cannot certify its own catalog."""
    if not isinstance(person, str) or not person.strip():
        raise ValueError("only a person can certify a term: a person's name is required")
    conn = _ensure(db_path)
    try:
        with conn:
            changed = conn.execute(
                "UPDATE psg_terms SET certified = 1, certified_by = ? WHERE term = ?",
                (person.strip(), term)).rowcount
        if not changed:
            raise ValueError(f"unknown term: {term}")
        return {"status": "CERTIFIED", "term": term, "certified_by": person.strip()}
    finally:
        conn.close()


def _words(query: str) -> list[str]:
    return [word for word in re.findall(r"[A-Za-z0-9']+", query.casefold()) if len(word) > 1]


def search_passages(db_path, case_id: str, query: str, *, on_date: str | None = None,
                    jurisdiction: str | None = None, primary_only: bool = False,
                    limit: int = 10) -> dict:
    """Ranked passage search: BM25 (per-field weights) fused with exact
    legal-term matches by Reciprocal Rank Fusion."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be non-empty text")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be a whole number from 1 to 50")
    words = _words(query)
    if not words:
        raise ValueError("query has no searchable words")
    conn = _ensure(db_path)
    try:
        # Tamper guard: a document whose current text no longer matches the
        # indexed hash is excluded from every result.
        tampered = set()
        docs = conn.execute(
            "SELECT p.doc_id, p.doc_sha256, d.raw_text, d.sha256 FROM psg_passages p"
            " JOIN source_documents d ON d.doc_id = p.doc_id WHERE p.case_id = ?"
            " GROUP BY p.doc_id", (case_id,)).fetchall()
        for doc_id, indexed_hash, raw_text, stored_hash in docs:
            if _sha256(raw_text) != stored_hash or stored_hash != indexed_hash:
                tampered.add(doc_id)
        match = " OR ".join(f'"{word}"' for word in words)
        rows = conn.execute(
            "SELECT f.passage_id, bm25(psg_passages_fts, 1.0, 3.0) AS score"
            " FROM psg_passages_fts f WHERE psg_passages_fts MATCH ? ORDER BY score LIMIT 100",
            (match,)).fetchall()
        bm25_rank = {passage_id: rank for rank, (passage_id, _score) in enumerate(rows)}
        term_rows = conn.execute(
            "SELECT passage_id, term, certified FROM psg_terms WHERE synonym IN (%s)"
            % ",".join("?" * len(words)), words).fetchall()
        term_rank: dict[int, int] = {}
        term_info: dict[int, list] = {}
        for rank, (passage_id, term, certified) in enumerate(term_rows):
            term_rank.setdefault(passage_id, rank)
            term_info.setdefault(passage_id, []).append(
                {"term": term, "certified": bool(certified),
                 "shown_as": "certified" if certified else "not checked"})
        fused: dict[int, float] = {}
        for passage_id, rank in bm25_rank.items():
            fused[passage_id] = fused.get(passage_id, 0.0) + 1.0 / (_RRF_K + rank)
        for passage_id, rank in term_rank.items():
            fused[passage_id] = fused.get(passage_id, 0.0) + 1.0 / (_RRF_K + rank)
        results = []
        for passage_id, score in sorted(fused.items(), key=lambda item: -item[1]):
            row = conn.execute(
                "SELECT doc_id, start, end, section, jurisdiction, doc_type, in_force_from, in_force_to"
                " FROM psg_passages WHERE passage_id = ?", (passage_id,)).fetchone()
            if row is None:
                continue
            doc_id, start, end, section, doc_jurisdiction, doc_type, in_from, in_to = row
            if doc_id in tampered:
                continue
            if jurisdiction and doc_jurisdiction != jurisdiction:
                continue
            if primary_only and doc_type not in _PRIMARY_TYPES:
                continue  # secondary sources refused in code, not by prompt
            if on_date:
                verdict = sources.check_section_in_force_on(db_path, doc_id, section, on_date)
                # Only a recorded out-of-force verdict excludes; DATE_NOT_CHECKED stays visible.
                if verdict.get("status") in ("NOT_YET_IN_FORCE", "NO_LONGER_IN_FORCE"):
                    continue
            text = conn.execute("SELECT raw_text FROM source_documents WHERE doc_id = ?",
                                (doc_id,)).fetchone()[0][start:end]
            results.append({
                "passage_id": passage_id, "doc_id": doc_id, "section": section,
                "start": start, "end": end, "text": text,
                "pinpoint": f"{doc_id} section {section}" if section else doc_id,
                "jurisdiction": doc_jurisdiction, "doc_type": doc_type,
                "in_force_from": in_from, "in_force_to": in_to,
                "score": round(score, 6), "terms": term_info.get(passage_id, []),
            })
            if len(results) >= limit:
                break
        return {"status": "OK", "query": query, "results": results,
                "tampered_excluded": sorted(tampered)}
    finally:
        conn.close()
