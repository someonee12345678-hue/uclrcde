"""UCLRCDE Batch LS-E: document cards for a person's own case documents.

A card says what a document is, where it came from and what its fingerprint
(SHA-256) was when it arrived. The card never stores a second copy of the
text: the document is the locked `source_documents` row named by `doc_id`.
Every table here is add-only: no function updates or deletes a row.
Nothing on a card may leave the phone (see `guard_card_destination`).

Python 3.11+ standard library only. No network. Never imports APCCS code.
Every refusal raises ValueError whose message starts with a code.
"""

from __future__ import annotations

import re
import sqlite3

import uclrcde_core as core

DOC_SOURCES = ("court_registry", "other_side", "me")
TEXT_STATUSES = ("typed", "scanned", "ocr")
LOCAL_DESTINATIONS = ("local_screen", "local_sqlite")

_REQUIRED_CARD_FIELDS = (
    "doc_id", "matter_id", "doc_type", "court", "jurisdiction",
    "author_or_deponent", "date_received", "source", "text_status", "pages",
)
_CARD_COLUMNS = (
    "card_id", "doc_id", "matter_id", "doc_type", "court", "jurisdiction",
    "author_or_deponent", "date_signed", "date_received", "source",
    "text_status", "pages", "private_flag", "sha256_at_receipt", "created_at",
)
_PARAGRAPH_START = re.compile(r"^[^\S\n]*([0-9]{1,9})\. ", re.MULTILINE)
_EXHIBIT_MENTION = re.compile(r"(?<![A-Za-z0-9_])Exhibit ([A-Z]{1,2})(?![A-Za-z0-9_])")
_HEARING_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

_CARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS document_cards (
    card_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL UNIQUE REFERENCES source_documents(doc_id),
    matter_id TEXT NOT NULL REFERENCES matters(matter_id),
    doc_type TEXT NOT NULL,
    court TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    author_or_deponent TEXT NOT NULL,
    date_signed TEXT,
    date_received TEXT NOT NULL,
    source TEXT NOT NULL,
    text_status TEXT NOT NULL,
    pages INTEGER NOT NULL,
    private_flag INTEGER NOT NULL,
    sha256_at_receipt TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS custody_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL REFERENCES document_cards(card_id),
    candidate_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paragraph_anchors (
    anchor_id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES document_cards(card_id),
    para_num INTEGER NOT NULL,
    page_num INTEGER NOT NULL,
    char_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    snippet TEXT NOT NULL,
    pinpoint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS anchor_exhibits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    anchor_id TEXT NOT NULL REFERENCES paragraph_anchors(anchor_id),
    exhibit_letter TEXT NOT NULL,
    exhibit_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hearing_notices (
    card_id TEXT PRIMARY KEY REFERENCES document_cards(card_id),
    hearing_date TEXT NOT NULL,
    hearing_time TEXT NOT NULL,
    place TEXT NOT NULL,
    relief_sought TEXT NOT NULL,
    prepared_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS card_destination_refusals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL REFERENCES document_cards(card_id),
    destination_kind TEXT NOT NULL,
    sha256_at_receipt TEXT NOT NULL,
    refused_at TEXT NOT NULL
);
"""


def _open(db_path) -> sqlite3.Connection:
    """Open the shared database (through `open_uclrcde_db` only) and add the card tables."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_CARD_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _stored_card(conn: sqlite3.Connection, card_id) -> dict | None:
    if not isinstance(card_id, str) or not card_id:
        return None
    row = conn.execute(
        "SELECT " + ", ".join(_CARD_COLUMNS) + " FROM document_cards WHERE card_id = ?", (card_id,)
    ).fetchone()
    return None if row is None else dict(zip(_CARD_COLUMNS, row))


def _need_card(conn: sqlite3.Connection, card_id) -> dict:
    card = _stored_card(conn, card_id)
    if card is None:
        raise ValueError("CARD_NOT_FOUND: no document card has that card_id")
    return card


def _check_date(value, field: str) -> None:
    try:
        core._parse_iso_date(value, field)
    except ValueError as exc:
        raise ValueError(f"INVALID_ISO_DATE: {exc}") from exc


# LS-E01: CREATE_DOCUMENT_CARD
def create_document_card(db_path, card, allowed_doc_types) -> dict:
    """Seal a card for a locked document, copying the document's fingerprint."""
    if (
        not isinstance(allowed_doc_types, (list, tuple))
        or not allowed_doc_types
        or not all(_is_text(item) for item in allowed_doc_types)
    ):
        raise ValueError("INVALID_DOC_TYPE: allowed_doc_types must be a non-empty list of non-empty strings")
    if not isinstance(card, dict):
        raise ValueError("MISSING_REQUIRED_FIELD: card must be a dict")
    for field in _REQUIRED_CARD_FIELDS:
        if field not in card or card[field] is None:
            raise ValueError(f"MISSING_REQUIRED_FIELD: {field} is required")
        if field != "pages" and not _is_text(card[field]):
            raise ValueError(f"MISSING_REQUIRED_FIELD: {field} must be a non-empty string")
    if card["doc_type"] not in allowed_doc_types:
        raise ValueError("INVALID_DOC_TYPE: doc_type is not in allowed_doc_types")
    if card["source"] not in DOC_SOURCES:
        raise ValueError("INVALID_ENUM: source must be court_registry, other_side or me")
    if card["text_status"] not in TEXT_STATUSES:
        raise ValueError("INVALID_ENUM: text_status must be typed, scanned or ocr")
    _check_date(card["date_received"], "date_received")
    date_signed = card.get("date_signed")
    if date_signed is not None:
        _check_date(date_signed, "date_signed")
    pages = card["pages"]
    if not isinstance(pages, int) or isinstance(pages, bool) or pages < 1:
        raise ValueError("INVALID_PAGES: pages must be a whole number of at least 1")

    conn = _open(db_path)
    try:
        if conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (card["matter_id"],)).fetchone() is None:
            raise ValueError("UNKNOWN_MATTER: matter_id is not a registered matter")
        try:
            doc = core._verified_document(conn, card["doc_id"])
        except ValueError as exc:
            raise ValueError(f"DOC_NOT_LOCKED: {exc}") from exc
        if doc["case_id"] != card["matter_id"]:
            raise ValueError("DOC_NOT_LOCKED: the locked document belongs to another matter")
        card_id = "CARD:" + card["doc_id"]
        wanted = {
            "card_id": card_id,
            "doc_id": card["doc_id"],
            "matter_id": card["matter_id"],
            "doc_type": card["doc_type"],
            "court": card["court"],
            "jurisdiction": card["jurisdiction"],
            "author_or_deponent": card["author_or_deponent"],
            "date_signed": date_signed,
            "date_received": card["date_received"],
            "source": card["source"],
            "text_status": card["text_status"],
            "pages": pages,
            "private_flag": 1,
            "sha256_at_receipt": doc["sha256"],
        }
        existing = _stored_card(conn, card_id)
        if existing is not None:
            same = all(existing[key] == value for key, value in wanted.items())
            if not same:
                raise ValueError("CARD_EXISTS: a different card already exists for this doc_id; nothing was changed")
            return dict(existing, status="ALREADY_CARDED")
        row = dict(wanted, created_at=core._now())
        with conn:
            conn.execute(
                "INSERT INTO document_cards (" + ", ".join(_CARD_COLUMNS) + ") VALUES ("
                + ", ".join("?" for _ in _CARD_COLUMNS) + ")",
                tuple(row[column] for column in _CARD_COLUMNS),
            )
        return dict(row, status="SEALED")
    finally:
        conn.close()


# LS-E02: VERIFY_DOCUMENT_CUSTODY
def verify_document_custody(db_path, card_id, candidate_text) -> dict:
    """Compare a later copy with the fingerprint taken when the document arrived."""
    if not isinstance(card_id, str) or not card_id.strip():
        raise ValueError("INVALID_CARD_ID: card_id must be a non-empty string")
    if not isinstance(candidate_text, str):
        raise ValueError("INVALID_TEXT_INPUT: candidate_text must be a string")
    try:
        candidate_sha256 = core._sha256_text(candidate_text)
    except UnicodeEncodeError as exc:
        raise ValueError("INVALID_TEXT_INPUT: candidate_text cannot be written as UTF-8 text") from exc
    conn = _open(db_path)
    try:
        card = _need_card(conn, card_id)
        status = "CUSTODY_OK" if candidate_sha256 == card["sha256_at_receipt"] else "CUSTODY_MISMATCH"
        with conn:
            conn.execute(
                "INSERT INTO custody_checks (card_id, candidate_sha256, status, checked_at) VALUES (?, ?, ?, ?)",
                (card_id, candidate_sha256, status, core._now()),
            )
        return {
            "card_id": card_id,
            "sha256_at_receipt": card["sha256_at_receipt"],
            "candidate_sha256": candidate_sha256,
            "status": status,
        }
    finally:
        conn.close()


def _stored_anchors(conn: sqlite3.Connection, card_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT anchor_id, card_id, para_num, page_num, char_offset, end_offset, snippet, pinpoint "
        "FROM paragraph_anchors WHERE card_id = ? ORDER BY para_num",
        (card_id,),
    ).fetchall()
    anchors = []
    for row in rows:
        anchor = dict(zip(
            ("anchor_id", "card_id", "para_num", "page_num", "char_offset", "end_offset", "snippet", "pinpoint"), row
        ))
        anchor["exhibits"] = [
            {"exhibit_letter": letter, "exhibit_id": exhibit_id}
            for letter, exhibit_id in conn.execute(
                "SELECT exhibit_letter, exhibit_id FROM anchor_exhibits WHERE anchor_id = ? ORDER BY id",
                (anchor["anchor_id"],),
            )
        ]
        anchors.append(anchor)
    return anchors


def _unstamped(anchors: list[dict]) -> list[str]:
    return sorted({e["exhibit_letter"] for a in anchors for e in a["exhibits"] if not e["exhibit_id"]})


# LS-E03: INDEX_PARAGRAPH_ANCHORS
def index_paragraph_anchors(db_path, card_id, doc_label, exhibit_stamps) -> dict:
    """Find numbered paragraphs, give each a pinpoint, and link exhibit mentions to stamps."""
    conn = _open(db_path)
    try:
        card = _need_card(conn, card_id)
        if not _is_text(doc_label):
            raise ValueError("INVALID_DOC_LABEL: doc_label must be a non-empty string")
        if not isinstance(exhibit_stamps, dict) or not all(
            _is_text(key) and _is_text(value) for key, value in exhibit_stamps.items()
        ):
            raise ValueError("INVALID_EXHIBIT_STAMPS: exhibit_stamps must be a dict of non-empty strings")
        stored = _stored_anchors(conn, card_id)
        if stored:
            return {
                "card_id": card_id,
                "anchors": stored,
                "unstamped_exhibits": _unstamped(stored),
                "status": "ALREADY_INDEXED",
            }
        text = core._verified_document(conn, card["doc_id"])["raw_text"]
        starts = [(m.start(1), int(m.group(1))) for m in _PARAGRAPH_START.finditer(text)]
        if not starts:
            raise ValueError("NO_PARAGRAPHS_FOUND: no numbered paragraphs were found in the document")
        numbers = [number for _, number in starts]
        if len(set(numbers)) != len(numbers):
            raise ValueError("DUPLICATE_PARAGRAPH_NUMBER: the same paragraph number appears twice")
        anchors = []
        for index, (start, number) in enumerate(starts):
            end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
            mentions = [
                {"exhibit_letter": letter, "exhibit_id": exhibit_stamps.get(letter, "")}
                for letter in _EXHIBIT_MENTION.findall(text[start:end])
            ]
            anchors.append({
                "anchor_id": f"{card_id}:para{number}",
                "card_id": card_id,
                "para_num": number,
                "page_num": 1 + text.count("\f", 0, start),
                "char_offset": start,
                "end_offset": end,
                "snippet": text[start:start + 80],
                "pinpoint": f"{doc_label}, para {number}",
                "exhibits": mentions,
            })
        with conn:
            for anchor in anchors:
                conn.execute(
                    "INSERT INTO paragraph_anchors (anchor_id, card_id, para_num, page_num, char_offset, "
                    "end_offset, snippet, pinpoint) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (anchor["anchor_id"], card_id, anchor["para_num"], anchor["page_num"],
                     anchor["char_offset"], anchor["end_offset"], anchor["snippet"], anchor["pinpoint"]),
                )
                for mention in anchor["exhibits"]:
                    conn.execute(
                        "INSERT INTO anchor_exhibits (anchor_id, exhibit_letter, exhibit_id) VALUES (?, ?, ?)",
                        (anchor["anchor_id"], mention["exhibit_letter"], mention["exhibit_id"]),
                    )
        anchors.sort(key=lambda a: a["para_num"])
        missing = _unstamped(anchors)
        return {
            "card_id": card_id,
            "anchors": anchors,
            "unstamped_exhibits": missing,
            "status": "NEEDS_A_PERSON" if missing else "INDEXED",
        }
    finally:
        conn.close()


# LS-E04: RECORD_NOTICE_OF_HEARING
def record_notice_of_hearing(db_path, card_id, hearing) -> dict:
    """Save what a person types in from a notice of hearing (nothing is read from the document)."""
    conn = _open(db_path)
    try:
        card = _need_card(conn, card_id)
        if card["doc_type"] != "notice_of_hearing":
            raise ValueError("NOT_A_HEARING_NOTICE: the card's doc_type is not notice_of_hearing")
        fields = ("hearing_date", "hearing_time", "place", "relief_sought", "prepared_by")
        if not isinstance(hearing, dict):
            raise ValueError("MISSING_HEARING_FIELD: hearing must be a dict")
        for field in fields:
            if field not in hearing or hearing[field] is None:
                raise ValueError(f"MISSING_HEARING_FIELD: {field} is required")
        for field in ("place", "relief_sought", "prepared_by"):
            if not _is_text(hearing[field]):
                raise ValueError(f"MISSING_HEARING_FIELD: {field} must be a non-empty string")
        try:
            core._parse_iso_date(hearing["hearing_date"], "hearing_date")
        except ValueError as exc:
            raise ValueError(f"INVALID_DATETIME: {exc}") from exc
        if not isinstance(hearing["hearing_time"], str) or not _HEARING_TIME.match(hearing["hearing_time"]):
            raise ValueError("INVALID_DATETIME: hearing_time must be 24-hour HH:MM from 00:00 to 23:59")
        if conn.execute("SELECT 1 FROM hearing_notices WHERE card_id = ?", (card_id,)).fetchone() is not None:
            raise ValueError("ALREADY_RECORDED: this notice is already recorded; nothing was changed")
        saved = {field: hearing[field] for field in fields}
        with conn:
            conn.execute(
                "INSERT INTO hearing_notices (card_id, hearing_date, hearing_time, place, relief_sought, "
                "prepared_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (card_id, *(saved[field] for field in fields), core._now()),
            )
        return dict(saved, card_id=card_id, status="RECORDED")
    finally:
        conn.close()


# LS-E05: GUARD_CARD_STAYS_ON_PHONE
def guard_card_destination(db_path, card_id, destination_kind) -> dict:
    """The gate every future export or send must call first: only local destinations pass."""
    if not isinstance(destination_kind, str) or not destination_kind.strip():
        raise ValueError("INVALID_DESTINATION: destination_kind must be a non-empty string")
    conn = _open(db_path)
    try:
        card = _need_card(conn, card_id)
        if destination_kind in LOCAL_DESTINATIONS:
            summary = {key: card[key] for key in (
                "card_id", "matter_id", "doc_type", "date_signed", "date_received",
                "author_or_deponent", "pages", "sha256_at_receipt",
            )}
            return dict(summary, status="LOCAL_OK")
        with conn:
            conn.execute(
                "INSERT INTO card_destination_refusals (card_id, destination_kind, sha256_at_receipt, refused_at) "
                "VALUES (?, ?, ?, ?)",
                (card_id, destination_kind, card["sha256_at_receipt"], core._now()),
            )
        return {"card_id": card_id, "destination_kind": destination_kind, "status": "CASE_FILE_OFF_PHONE_REFUSED"}
    finally:
        conn.close()
