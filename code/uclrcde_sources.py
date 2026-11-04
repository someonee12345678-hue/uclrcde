"""Evidence-first legal search helpers for UCLRCDE.

The module uses only Python's standard library and UCLRCDE's sealed local
document store. Remote public-law lookup is disabled until a person enables
it, records a terms-check date, and approves each request.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import uclrcde_core as core


A2AJ_BASE_URL = "https://api.a2aj.ca"
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
_ADDRESS_RE = re.compile(
    r"(?i)\b\d{1,6}\s+[A-Z0-9.'-]+(?:\s+[A-Z0-9.'-]+){0,5}\s+"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|"
    r"Drive|Dr\.?|Lane|Ln\.?|Court|Ct\.?|Crescent|Way|Terrace|Place|Pl\.?)\b"
)
_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9])/(?:[^\s<>\"']+/)*[^\s<>\"']*")
_WINDOWS_PATH_RE = re.compile(r"(?i)\b[A-Z]:\\(?:[^\s<>\"']+\\)*[^\s<>\"']*")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)
_MARKER_RE = re.compile(r"\[(\d+)\]")
_QUOTE_RE = re.compile(r'"([^"\n]+)"')

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS law_section_dates ("
    "doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), "
    "section_ref TEXT NOT NULL, in_force_from TEXT NOT NULL, in_force_to TEXT, "
    "source_url TEXT NOT NULL, entered_by TEXT NOT NULL, entered_at TEXT NOT NULL, "
    "PRIMARY KEY (doc_id, section_ref, in_force_from))",
    "CREATE TABLE IF NOT EXISTS act_summaries ("
    "act_id TEXT PRIMARY KEY, short_title TEXT NOT NULL, summary TEXT NOT NULL, "
    "written_by TEXT NOT NULL, written_at TEXT NOT NULL)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS act_summaries_fts USING fts5(act_id UNINDEXED, body)",
    "CREATE TABLE IF NOT EXISTS act_documents ("
    "act_id TEXT NOT NULL REFERENCES act_summaries(act_id), "
    "doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), PRIMARY KEY (act_id, doc_id))",
    "CREATE TABLE IF NOT EXISTS source_provenance ("
    "doc_id TEXT PRIMARY KEY REFERENCES source_documents(doc_id), citation TEXT NOT NULL, "
    "dataset TEXT NOT NULL, source_url TEXT NOT NULL, upstream_license TEXT NOT NULL, "
    "license_layers TEXT NOT NULL, noncommercial INTEGER NOT NULL, label TEXT NOT NULL, fetched_at TEXT NOT NULL)",
)

_RATE_LOCK = threading.Lock()
_RATE_STATE = {"day": None, "count": 0, "last_request": None}


def _ensure_tables(db_path) -> None:
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            for statement in _SCHEMA:
                conn.execute(statement)
    finally:
        conn.close()


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _nfkc_with_map(text: str) -> tuple[str, list[int]]:
    """Normalize starter-plus-mark clusters and retain source character indexes."""
    chunks: list[tuple[str, int]] = []
    index = 0
    while index < len(text):
        start = index
        index += 1
        while index < len(text) and unicodedata.combining(text[index]) != 0:
            index += 1
        # Hangul L+V(+T) sequences also compose despite combining class zero.
        while index < len(text) and _hangul_can_continue(text[start:index], text[index]):
            index += 1
            while index < len(text) and unicodedata.combining(text[index]) != 0:
                index += 1
        normalized = unicodedata.normalize("NFKC", text[start:index])
        chunks.extend((char, start) for char in normalized)
    return "".join(char for char, _ in chunks), [source_index for _, source_index in chunks]


def _hangul_can_continue(prefix: str, following: str) -> bool:
    last = ord(prefix[-1])
    nxt = ord(following)
    is_l = 0x1100 <= last <= 0x1112 or 0xA960 <= last <= 0xA97C
    is_v = 0x1161 <= last <= 0x1175 or 0xD7B0 <= last <= 0xD7C6
    is_lv = 0xAC00 <= last <= 0xD7A3 and (last - 0xAC00) % 28 == 0
    next_v = 0x1161 <= nxt <= 0x1175 or 0xD7B0 <= nxt <= 0xD7C6
    next_t = 0x11A8 <= nxt <= 0x11C2 or 0xD7CB <= nxt <= 0xD7FB
    return (is_l and next_v) or ((is_v or is_lv) and next_t)


def normalize_for_quote_match(text: str) -> tuple[str, list[int]]:
    """Return conservative normalized text and an output-to-original index map."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    normalized, index_map = _nfkc_with_map(text)
    single_quotes = "\u2018\u2019\u201a\u201b\u2032"
    double_quotes = "\u201c\u201d\u201e\u201f\u2033"
    dashes = set("\u2010\u2011\u2012\u2013\u2014\u2015\u2212")
    transformed = []
    transformed_map = []
    for char, source_index in zip(normalized, index_map):
        if char in single_quotes:
            char = "'"
        elif char in double_quotes:
            char = '"'
        elif char in dashes:
            char = "-"
        if char.isspace():
            char = " "
        transformed.append(char)
        transformed_map.append(source_index)

    collapsed = []
    collapsed_map = []
    for char, source_index in zip(transformed, transformed_map):
        if char == " " and collapsed and collapsed[-1] == " ":
            continue
        collapsed.append(char)
        collapsed_map.append(source_index)
    while collapsed and collapsed[0] == " ":
        collapsed.pop(0)
        collapsed_map.pop(0)
    while collapsed and collapsed[-1] == " ":
        collapsed.pop()
        collapsed_map.pop()

    folded = []
    folded_map = []
    for char, source_index in zip(collapsed, collapsed_map):
        expansion = char.casefold()
        folded.extend(expansion)
        folded_map.extend([source_index] * len(expansion))
    return "".join(folded), folded_map


def verify_quote_in_passage(quote: str, passage: str) -> dict:
    """Match exact words after specified typography/spacing normalization."""
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be a non-empty string")
    if not isinstance(passage, str):
        raise ValueError("passage must be a string")
    normalized_quote, _ = normalize_for_quote_match(quote)
    normalized_passage, index_map = normalize_for_quote_match(passage)
    if not normalized_quote:
        raise ValueError("quote must contain non-whitespace text")
    search_from = 0
    while True:
        match_at = normalized_passage.find(normalized_quote, search_from)
        if match_at < 0:
            return {"verified": False, "status": "NOT_FOUND"}
        match_end = match_at + len(normalized_quote)
        original_start = index_map[match_at]
        minimum_end = index_map[match_end - 1] + 1
        original_end = None
        for candidate_end in range(minimum_end, len(passage) + 1):
            candidate, _ = normalize_for_quote_match(passage[original_start:candidate_end])
            if candidate == normalized_quote:
                original_end = candidate_end
                break
        if original_end is not None:
            original_text = passage[original_start:original_end]
            return {
                "verified": True,
                "char_offset": original_start,
                "end_offset": original_end,
                "original_text": original_text,
            }
        search_from = match_at + 1


def _locked_text(db_path, doc_id: str) -> str:
    conn = core.open_uclrcde_db(db_path)
    try:
        return core._verified_document(conn, _required_text(doc_id, "doc_id"))["raw_text"]
    finally:
        conn.close()


def verify_quote_in_locked_document(db_path, doc_id: str, quote: str) -> dict:
    """Check a quote against a sealed document; core verifies the stored hash."""
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be a non-empty string")
    return verify_quote_in_passage(quote, _locked_text(db_path, doc_id))


def _base_result(status: str, reason: str, **fields) -> dict:
    return {"status": status, "reason": reason, **fields}


def build_evidence_first_answer(
    db_path,
    case_id: str,
    phrases,
    points_to_cover=(),
    writer: Callable | None = None,
    max_items: int = 8,
    context_chars: int = 120,
) -> dict:
    """Collect locked quotations before optionally asking a writer for a draft."""
    if not isinstance(phrases, (list, tuple)) or not phrases:
        raise ValueError("phrases must be a non-empty list or tuple")
    phrase_list = [_required_text(item, "phrase") for item in phrases]
    if not isinstance(points_to_cover, (list, tuple)):
        raise ValueError("points_to_cover must be a list or tuple")
    points = [_required_text(item, "point_to_cover") for item in points_to_cover]
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise ValueError("max_items must be a positive integer")
    if isinstance(context_chars, bool) or not isinstance(context_chars, int) or context_chars < 0:
        raise ValueError("context_chars must be a non-negative integer")
    if writer is not None and not callable(writer):
        raise ValueError("writer must be callable or None")
    _required_text(case_id, "case_id")
    evidence = []
    seen = set()
    for phrase in phrase_list:
        for doc_id in core.search_locked_documents(db_path, case_id, phrase):
            if (doc_id, phrase) in seen:
                continue
            checked = verify_quote_in_locked_document(db_path, doc_id, phrase)
            if not checked["verified"]:
                continue
            text = _locked_text(db_path, doc_id)
            start, end = checked["char_offset"], checked["end_offset"]
            doc = _locked_document_metadata(db_path, doc_id)
            snippet = text[max(0, start - context_chars):min(len(text), end + context_chars)]
            evidence.append(
                {
                    "n": len(evidence) + 1,
                    "doc_id": doc_id,
                    "title": doc["title"],
                    "char_offset": start,
                    "end_offset": end,
                    "snippet": snippet,
                }
            )
            seen.add((doc_id, phrase))
            if len(evidence) >= max_items:
                break
        if len(evidence) >= max_items:
            break
    does_not_address = [point for point in points if not core.search_locked_documents(db_path, case_id, point)]
    required = {
        "evidence": evidence,
        "does_not_address": does_not_address,
        "writer_calls": 0,
        "needs_person_confirmation": True,
        "notice": core.LEGAL_INFORMATION_NOTICE,
        "removed_markers": [],
        "unverified_quotes": [],
    }
    if not evidence:
        return _base_result("REFUSED_NO_EVIDENCE", "No locked source supports the requested phrases.", **required)
    if writer is None:
        return _base_result("EVIDENCE_READY", "Evidence collected; no writer was called.", **required)
    try:
        draft = writer(evidence, phrase_list)
    except Exception as exc:
        return _base_result("NEEDS_REVIEW", "Writer failed: " + type(exc).__name__, **required)
    required["writer_calls"] = 1
    if not isinstance(draft, str):
        return _base_result("NEEDS_REVIEW", "Writer did not return text.", **required)
    valid_numbers = {str(item["n"]) for item in evidence}
    removed = []

    def keep_valid_marker(match):
        marker = match.group(0)
        if match.group(1) in valid_numbers:
            return marker
        removed.append(marker)
        return ""

    checked_draft = _MARKER_RE.sub(keep_valid_marker, draft)
    required["removed_markers"] = removed
    cited_numbers = {match.group(1) for match in _MARKER_RE.finditer(checked_draft)}
    cited_docs = [item["doc_id"] for item in evidence if str(item["n"]) in cited_numbers]
    unverified = []
    for quoted in _QUOTE_RE.findall(checked_draft):
        if not any(verify_quote_in_locked_document(db_path, doc_id, quoted)["verified"] for doc_id in cited_docs):
            unverified.append(quoted)
    required["unverified_quotes"] = unverified
    if not cited_numbers:
        return _base_result("NOT_FOUND", "No valid evidence marker remains; no draft text is returned.", **required)
    if unverified:
        return _base_result("NEEDS_REVIEW", "One or more quoted passages are not verified in cited evidence.", **required)
    return _base_result("OK", "Draft contains cited evidence and needs a person's confirmation.", draft=checked_draft, **required)


def _locked_document_metadata(db_path, doc_id: str) -> dict:
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute("SELECT title, raw_text, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if row is None:
            raise ValueError("document is not locked")
        if hashlib.sha256(row[1].encode("utf-8")).hexdigest() != row[2]:
            raise ValueError("locked document no longer matches its sealed SHA-256")
        return {"title": row[0]}
    finally:
        conn.close()


def _parse_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        raise ValueError(f"{field} must use ISO YYYY-MM-DD format")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} is not a real calendar date") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must use ISO YYYY-MM-DD format")
    return parsed


def record_law_section_dates(
    db_path,
    doc_id: str,
    section_ref: str,
    in_force_from: str,
    in_force_to: str | None = None,
    source_url: str = "",
    entered_by: str = "",
) -> dict:
    """Record a person's point-in-time source dates for one locked section."""
    doc_id = _required_text(doc_id, "doc_id")
    section_ref = _required_text(section_ref, "section_ref")
    first = _parse_date(in_force_from, "in_force_from")
    last = _parse_date(in_force_to, "in_force_to") if in_force_to is not None else None
    if last is not None and last < first:
        raise ValueError("in_force_to cannot be earlier than in_force_from")
    source_url = _required_text(source_url, "source_url")
    parsed_url = urllib.parse.urlsplit(source_url)
    if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username or parsed_url.password:
        raise ValueError("source_url must be an HTTPS source page")
    entered_by = _required_text(entered_by, "entered_by")
    _locked_text(db_path, doc_id)
    _ensure_tables(db_path)
    conn = core.open_uclrcde_db(db_path)
    try:
        rows = conn.execute(
            "SELECT in_force_from, in_force_to FROM law_section_dates WHERE doc_id = ? AND section_ref = ?",
            (doc_id, section_ref),
        ).fetchall()
        for existing_from, existing_to in rows:
            old_start = date.fromisoformat(existing_from)
            old_end = date.fromisoformat(existing_to) if existing_to else date.max
            new_end = last or date.max
            if first <= old_end and old_start <= new_end:
                raise ValueError("in-force date period overlaps an existing period")
        entered_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with conn:
            conn.execute(
                "INSERT INTO law_section_dates (doc_id, section_ref, in_force_from, in_force_to, source_url, entered_by, entered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (doc_id, section_ref, first.isoformat(), last.isoformat() if last else None, source_url, entered_by, entered_at),
            )
    finally:
        conn.close()
    return {
        "doc_id": doc_id,
        "section_ref": section_ref,
        "in_force_from": first.isoformat(),
        "in_force_to": last.isoformat() if last else None,
        "source_url": source_url,
        "entered_by": entered_by,
        "entered_at": entered_at,
    }


def check_section_in_force_on(db_path, doc_id: str, section_ref: str, event_date: str) -> dict:
    """Report only the status supported by recorded dates; never interpolate."""
    doc_id = _required_text(doc_id, "doc_id")
    section_ref = _required_text(section_ref, "section_ref")
    event = _parse_date(event_date, "event_date")
    _locked_text(db_path, doc_id)
    _ensure_tables(db_path)
    conn = core.open_uclrcde_db(db_path)
    try:
        rows = conn.execute(
            "SELECT in_force_from, in_force_to, source_url, entered_by FROM law_section_dates "
            "WHERE doc_id = ? AND section_ref = ? ORDER BY in_force_from",
            (doc_id, section_ref),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        status = "DATE_NOT_CHECKED"
        warning = "No person-checked in-force dates are recorded for this section."
    elif any(date.fromisoformat(start) <= event and (end is None or event <= date.fromisoformat(end)) for start, end, _, _ in rows):
        status = "IN_FORCE"
        warning = None
    elif event < min(date.fromisoformat(start) for start, _, _, _ in rows):
        status = "NOT_YET_IN_FORCE"
        warning = "The recorded periods begin after this event date; confirm the official point-in-time source."
    else:
        status = "NO_LONGER_IN_FORCE"
        warning = "The recorded periods end before this event date; confirm the official point-in-time source."
    return {"status": status, "warning": warning, "event_date": event.isoformat(), "doc_id": doc_id, "section_ref": section_ref}


def register_act(db_path, act_id: str, short_title: str, person_written_summary: str, written_by: str, doc_ids) -> dict:
    """Register a person-written Act summary and its already-locked documents."""
    act_id = _required_text(act_id, "act_id")
    short_title = _required_text(short_title, "short_title")
    summary = _required_text(person_written_summary, "person_written_summary")
    written_by = _required_text(written_by, "written_by")
    if not isinstance(doc_ids, (list, tuple)) or not doc_ids:
        raise ValueError("doc_ids must be a non-empty list of locked documents")
    docs = [_required_text(doc_id, "doc_id") for doc_id in doc_ids]
    if len(set(docs)) != len(docs):
        raise ValueError("doc_ids cannot contain duplicates")
    for doc_id in docs:
        _locked_text(db_path, doc_id)
    _ensure_tables(db_path)
    written_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO act_summaries (act_id, short_title, summary, written_by, written_at) VALUES (?, ?, ?, ?, ?)",
                (act_id, short_title, summary, written_by, written_at),
            )
            conn.execute("INSERT INTO act_summaries_fts (act_id, body) VALUES (?, ?)", (act_id, short_title + " " + summary))
            conn.executemany("INSERT INTO act_documents (act_id, doc_id) VALUES (?, ?)", [(act_id, item) for item in docs])
    finally:
        conn.close()
    return {"act_id": act_id, "short_title": short_title, "doc_ids": docs, "written_by": written_by, "written_at": written_at}


def _fts_terms(words: str) -> str:
    tokens = _TOKEN_RE.findall(words)
    if not tokens:
        raise ValueError("words must contain at least one searchable term")
    return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)


def two_step_law_search(db_path, case_id: str, words: str, top_acts: int = 2, tie_ratio: float = 0.9) -> dict:
    """Rank Acts first, ask one clarification on near ties, then search sections."""
    case_id = _required_text(case_id, "case_id")
    words = _required_text(words, "words")
    if isinstance(top_acts, bool) or not isinstance(top_acts, int) or top_acts < 1:
        raise ValueError("top_acts must be a positive integer")
    if isinstance(tie_ratio, bool) or not isinstance(tie_ratio, (int, float)) or not 0 < tie_ratio <= 1:
        raise ValueError("tie_ratio must be greater than 0 and at most 1")
    expression = _fts_terms(words)
    _ensure_tables(db_path)
    conn = core.open_uclrcde_db(db_path)
    try:
        core._require_matter(conn, case_id)
        rows = conn.execute(
            "SELECT s.act_id, s.short_title, bm25(act_summaries_fts, 5.0, 1.0) AS score "
            "FROM act_summaries_fts JOIN act_summaries AS s ON s.act_id = act_summaries_fts.act_id "
            "WHERE act_summaries_fts MATCH ? ORDER BY score LIMIT ?",
            (expression, top_acts),
        ).fetchall()
        ranked = [(row[0], row[1], float(row[2])) for row in rows]
    finally:
        conn.close()
    if not ranked:
        return {"status": "NO_ACT_MATCH", "act_id": None, "question": None, "doc_ids": []}
    if len(ranked) > 1:
        best_strength = abs(ranked[0][2])
        next_strength = abs(ranked[1][2])
        if best_strength == 0 or next_strength >= best_strength * tie_ratio:
            return {
                "status": "CLARIFY",
                "act_id": None,
                "question": f"Is this about {ranked[0][1]} or {ranked[1][1]}?",
                "doc_ids": [],
                "candidate_act_ids": [ranked[0][0], ranked[1][0]],
            }
    selected_act = ranked[0][0]
    conn = core.open_uclrcde_db(db_path)
    try:
        act_docs = [row[0] for row in conn.execute(
            "SELECT ad.doc_id FROM act_documents AS ad JOIN source_documents AS d ON d.doc_id = ad.doc_id "
            "WHERE ad.act_id = ? AND d.case_id = ? ORDER BY ad.doc_id",
            (selected_act, case_id),
        ).fetchall()]
    finally:
        conn.close()
    case_matches = set(core.search_locked_documents(db_path, case_id, words))
    matched = [doc_id for doc_id in act_docs if doc_id in case_matches]
    return {"status": "OK", "act_id": selected_act, "question": None, "doc_ids": matched}


def check_public_law_query(text: str, blocked_terms=(), data_class="PUBLIC_LAW") -> dict:
    """Refuse private or oversized text before it can reach a public-law API."""
    if not isinstance(text, str) or not text.strip():
        return {"allowed": False, "reason": "Query must be non-empty text."}
    if data_class == "CASE_FILE" or getattr(data_class, "value", None) == "CASE_FILE":
        return {"allowed": False, "reason": "CASE_FILE data cannot be sent to a public-law provider."}
    if data_class not in ("PUBLIC_LAW", "MADE_UP") and getattr(data_class, "value", None) not in ("PUBLIC_LAW", "MADE_UP"):
        return {"allowed": False, "reason": "Only public-law or made-up search words are allowed."}
    if len(text) > 200:
        return {"allowed": False, "reason": "Query exceeds the 200-character limit."}
    for pattern, label in ((_EMAIL_RE, "email address"), (_PHONE_RE, "phone number"), (_ADDRESS_RE, "street address"), (_WINDOWS_PATH_RE, "file path"), (_UNIX_PATH_RE, "file path")):
        if pattern.search(text):
            return {"allowed": False, "reason": f"Query contains a {label}."}
    if isinstance(blocked_terms, (str, bytes)) or not hasattr(blocked_terms, "__iter__"):
        return {"allowed": False, "reason": "blocked_terms must be a list of person-kept terms."}
    folded_text = text.casefold()
    for term in blocked_terms:
        if not isinstance(term, str) or not term.strip():
            return {"allowed": False, "reason": "blocked_terms entries must be non-empty text."}
        if term.casefold() in folded_text:
            return {"allowed": False, "reason": "Query contains a person-kept blocked term."}
    return {"allowed": True, "query": text.strip(), "reason": None}


def _request_parameters(doc_type: str, size: int, dataset: str | None, query: str) -> dict:
    if doc_type not in {"cases", "laws"}:
        raise ValueError("doc_type must be cases or laws")
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 50:
        raise ValueError("size must be a whole number from 1 to 50")
    params = {"query": query, "search_type": "full_text", "doc_type": doc_type, "size": size}
    if dataset is not None:
        params["dataset"] = _required_text(dataset, "dataset")
    return params


def _allowed_base_url(base_url: str) -> tuple[str | None, str | None]:
    if not isinstance(base_url, str) or not base_url.strip():
        return None, "base_url must be a non-empty URL."
    parsed = urllib.parse.urlsplit(base_url.strip())
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None, "base_url must be an HTTPS origin without credentials or query data."
    local = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if not local and parsed.scheme != "https":
        return None, "Only HTTPS is allowed, except for the 127.0.0.1 test server."
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "")), None


def _request_gate(settings, approved_by_person: bool, would_send: dict) -> dict | None:
    if not isinstance(settings, dict) or settings.get("a2aj_enabled") is not True:
        return _base_result("DISABLED", "A2AJ public-law lookup is disabled by default.", would_send=would_send)
    try:
        _parse_date(settings.get("a2aj_terms_checked_on"), "a2aj_terms_checked_on")
    except ValueError:
        return _base_result("NEEDS_APPROVAL", "The owner must record an ISO date after checking A2AJ terms.", would_send=would_send)
    if approved_by_person is not True:
        return _base_result("NEEDS_APPROVAL", "A person must approve each individual public-law request.", would_send=would_send)
    return None


def _reserve_request_slot(settings, clock: Callable, sleep: Callable) -> dict | None:
    now = float(clock())
    today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    cap = settings.get("a2aj_daily_cap", 200)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        return _base_result("REFUSED", "a2aj_daily_cap must be a positive whole number.")
    with _RATE_LOCK:
        if _RATE_STATE["day"] != today:
            _RATE_STATE.update(day=today, count=0, last_request=None)
        if _RATE_STATE["count"] >= cap:
            return _base_result("DAILY_CAP_REACHED", "The configured A2AJ daily request cap has been reached.")
        previous = _RATE_STATE["last_request"]
        delay = max(0.0, 1.0 - (now - previous)) if previous is not None else 0.0
        if delay:
            sleep(delay)
            now = max(float(clock()), previous + 1.0)
        _RATE_STATE["count"] += 1
        _RATE_STATE["last_request"] = now
    return None


def _fetch_json(url: str, timeout: float, clock: Callable, sleep: Callable, settings: dict):
    limited = _reserve_request_slot(settings, clock, sleep)
    if limited is not None:
        return limited
    request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
        payload = json.loads(body)
    except (urllib.error.URLError, UnicodeDecodeError, json.JSONDecodeError, TimeoutError, OSError) as exc:
        return _base_result("REFUSED", "A2AJ request failed or returned invalid JSON: " + type(exc).__name__)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return _base_result("REFUSED", "A2AJ reply did not contain a results list.")
    return payload


def _result_to_search_item(item: dict, doc_type: str) -> dict | None:
    if not isinstance(item, dict):
        return None
    citation = item.get("citation_en")
    name = item.get("name_en")
    doc_date = item.get("document_date_en")
    url = item.get("url_en") if doc_type == "cases" else item.get("source_url_en")
    dataset = item.get("dataset")
    license_text = item.get("upstream_license")
    if not all(isinstance(value, str) and value.strip() for value in (citation, name, url, dataset, license_text)):
        return None
    return {
        "citation": citation,
        "name": name,
        "date": doc_date if isinstance(doc_date, str) else "",
        "url": url,
        "dataset": dataset,
        "upstream_license": license_text,
    }


def a2aj_search(
    query: str,
    settings: dict,
    approved_by_person: bool = False,
    doc_type: str = "cases",
    dataset: str | None = None,
    size: int = 10,
    base_url: str = A2AJ_BASE_URL,
    timeout: float = 20,
    *,
    blocked_terms=(),
    data_class="PUBLIC_LAW",
    clock: Callable = time.time,
    sleep: Callable = time.sleep,
):
    """Search A2AJ only after privacy, terms, and per-request approval gates."""
    privacy = check_public_law_query(query, blocked_terms=blocked_terms, data_class=data_class)
    if not privacy["allowed"]:
        return _base_result("REFUSED", privacy["reason"], would_send=None)
    try:
        params = _request_parameters(doc_type, size, dataset, privacy["query"])
    except ValueError as exc:
        return _base_result("REFUSED", str(exc), would_send=None)
    origin, url_error = _allowed_base_url(base_url)
    if url_error:
        return _base_result("REFUSED", url_error, would_send=None)
    url = origin + "/search?" + urllib.parse.urlencode(params)
    would_send = {"method": "GET", "url": url, "params": params}
    gate = _request_gate(settings, approved_by_person, would_send)
    if gate is not None:
        return gate
    response = _fetch_json(url, timeout, clock, sleep, settings)
    if isinstance(response, dict) and response.get("status"):
        return response
    items = [_result_to_search_item(item, doc_type) for item in response["results"]]
    if any(item is None for item in items):
        return _base_result("REFUSED", "A2AJ reply contained a result with missing required fields.", would_send=would_send)
    return items


def fetch_and_lock_a2aj_document(
    db_path,
    library_case_id: str,
    citation: str,
    settings: dict,
    approved_by_person: bool = False,
    doc_type: str = "cases",
    section: str | None = None,
    base_url: str = A2AJ_BASE_URL,
    timeout: float = 20,
    *,
    blocked_terms=(),
    data_class="PUBLIC_LAW",
    clock: Callable = time.time,
    sleep: Callable = time.sleep,
) -> dict:
    """Fetch one public-law document, validate it, and lock it as unofficial."""
    citation = _required_text(citation, "citation")
    if doc_type not in {"cases", "laws"}:
        return _base_result("REFUSED", "doc_type must be cases or laws.", would_send=None)
    params = {"citation": citation, "doc_type": doc_type, "output_language": "en"}
    if doc_type == "laws" and section is not None:
        try:
            params["section"] = _required_text(section, "section")
        except ValueError as exc:
            return _base_result("REFUSED", str(exc), would_send=None)
    privacy = check_public_law_query(citation, blocked_terms=blocked_terms, data_class=data_class)
    if not privacy["allowed"]:
        return _base_result("REFUSED", privacy["reason"], would_send=None)
    origin, url_error = _allowed_base_url(base_url)
    if url_error:
        return _base_result("REFUSED", url_error, would_send=None)
    url = origin + "/fetch?" + urllib.parse.urlencode(params)
    would_send = {"method": "GET", "url": url, "params": params}
    gate = _request_gate(settings, approved_by_person, would_send)
    if gate is not None:
        return gate
    response = _fetch_json(url, timeout, clock, sleep, settings)
    if isinstance(response, dict) and response.get("status"):
        return response
    results = response["results"]
    if len(results) != 1 or not isinstance(results[0], dict):
        return _base_result("REFUSED", "A2AJ fetch must return exactly one document result.", would_send=would_send)
    item = results[0]
    text = item.get("unofficial_text_en")
    name = item.get("name_en")
    returned_citation = item.get("citation_en")
    dataset = item.get("dataset")
    license_text = item.get("upstream_license")
    source_url = item.get("url_en") if doc_type == "cases" else item.get("source_url_en")
    if not all(isinstance(value, str) and value.strip() for value in (text, name, returned_citation, dataset, license_text, source_url)):
        return _base_result("REFUSED", "A2AJ fetch result is missing text or provenance fields.", would_send=would_send)
    if returned_citation != citation:
        return _base_result("REFUSED", "A2AJ returned a different citation than requested.", would_send=would_send)
    if section is not None and doc_type == "laws":
        doc_id = "A2AJ:" + citation + ":s" + section
    else:
        doc_id = "A2AJ:" + citation
    title = name + " (" + citation + ")"
    try:
        locked = core.ingest_and_lock_legal_source_document(
            db_path, library_case_id, doc_id, title, text, "UNOFFICIAL_COPY_A2AJ"
        )
    except (ValueError, sqlite3.Error) as exc:
        return _base_result("REFUSED", "Fetched document could not be safely locked: " + str(exc), would_send=would_send)
    _ensure_tables(db_path)
    layers = {
        "text": license_text,
        "compilation": "A2AJ dataset; see upstream_license",
        "code": "MIT (A2AJ code)",
    }
    noncommercial = any(re.search(r"non[\s-]?commercial", layer, re.IGNORECASE) for layer in layers.values())
    provenance = {
        "doc_id": doc_id,
        "citation": citation,
        "dataset": dataset,
        "source_url": source_url,
        "upstream_license": license_text,
        "license_layers": json.dumps(layers, ensure_ascii=False, sort_keys=True),
        "noncommercial": int(noncommercial),
        "label": "Unofficial copy — check against the court or BC Laws page.",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    conn = core.open_uclrcde_db(db_path)
    try:
        existing = conn.execute("SELECT citation, dataset, source_url, upstream_license FROM source_provenance WHERE doc_id = ?", (doc_id,)).fetchone()
        expected = (citation, dataset, source_url, license_text)
        if existing is not None and tuple(existing) != expected:
            return _base_result("REFUSED", "Existing provenance for this locked document does not match.", would_send=would_send)
        if existing is None:
            with conn:
                conn.execute(
                    "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, license_layers, noncommercial, label, fetched_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    tuple(provenance.values()),
                )
    except sqlite3.Error as exc:
        return _base_result("REFUSED", "Provenance could not be stored: " + type(exc).__name__, would_send=would_send)
    finally:
        conn.close()
    return {"status": "LOCKED", "document": locked, "provenance": provenance, "would_send": would_send}


__all__ = [
    "A2AJ_BASE_URL",
    "normalize_for_quote_match",
    "verify_quote_in_passage",
    "verify_quote_in_locked_document",
    "build_evidence_first_answer",
    "record_law_section_dates",
    "check_section_in_force_on",
    "register_act",
    "two_step_law_search",
    "check_public_law_query",
    "a2aj_search",
    "fetch_and_lock_a2aj_document",
]


def verify_quote_in_passage(quote: str, passage: str) -> dict:
    """Verify the first normalized match whose edges are whole-word boundaries.

    This LS-B definition intentionally replaces the earlier function at
    runtime while retaining its normalization, original-index map and result
    shape. Only adjacent letters and digits make a boundary invalid.
    """
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be a non-empty string")
    if not isinstance(passage, str):
        raise ValueError("passage must be a string")
    normalized_quote, _ = normalize_for_quote_match(quote)
    normalized_passage, index_map = normalize_for_quote_match(passage)
    if not normalized_quote:
        raise ValueError("quote must contain non-whitespace text")
    search_from = 0
    while True:
        match_at = normalized_passage.find(normalized_quote, search_from)
        if match_at < 0:
            return {"verified": False, "status": "NOT_FOUND"}
        match_end = match_at + len(normalized_quote)
        starts_word = normalized_quote[0].isalnum()
        ends_word = normalized_quote[-1].isalnum()
        left_ok = not starts_word or match_at == 0 or not normalized_passage[match_at - 1].isalnum()
        right_ok = not ends_word or match_end == len(normalized_passage) or not normalized_passage[match_end].isalnum()
        if left_ok and right_ok:
            original_start = index_map[match_at]
            minimum_end = index_map[match_end - 1] + 1
            for original_end in range(minimum_end, len(passage) + 1):
                candidate, _ = normalize_for_quote_match(passage[original_start:original_end])
                if candidate == normalized_quote:
                    return {
                        "verified": True,
                        "char_offset": original_start,
                        "end_offset": original_end,
                        "original_text": passage[original_start:original_end],
                    }
        search_from = match_at + 1
