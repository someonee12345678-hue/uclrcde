"""Check a quotation against its locked source document (apccs #538).

The method, borrowed from the ALR Quote Verifier's approach as picked by
the T6 tool test: compare the supplied wording with the stored wording
and with both paragraph locations, because a correct quotation at the
wrong paragraph needs a different edit from a changed quotation. No code
is copied from any outside tool.

The comparison reuses what the engine already has:
`uclrcde_sources.verify_quote_in_passage` (typography and spacing
normalisation that keeps the original offsets) and the numbered
paragraph anchors of `uclrcde_cards.index_paragraph_anchors` (stored
anchors are used when a document card exists; otherwise the same
numbered-paragraph pattern is applied to the locked text). Documents
that cannot be anchored -- scanned pages, or text with no numbered
paragraphs -- go to a person, never to a guess.

Python 3.11+ standard library only. No network. Never imports APCCS
code. Made-up data only in tests.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

import uclrcde_core as core
import uclrcde_sources as sources

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quote_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    snapshot_sha256 TEXT,
    quoted_text TEXT NOT NULL,
    claimed_pinpoint TEXT NOT NULL,
    result TEXT NOT NULL,
    char_offset INTEGER,
    end_offset INTEGER,
    actual_pinpoint TEXT,
    checked_at TEXT NOT NULL
);
"""

# The same numbered-paragraph shape uclrcde_cards indexes with.
_PARAGRAPH_START = re.compile(r"^[^\S\n]*([0-9]{1,9})\. ", re.MULTILINE)
_PINPOINT_RE = re.compile(r"para(?:graph)?\s*(\d+)", re.IGNORECASE)
_BARE_NUMBER_RE = re.compile(r"\s*(\d{1,9})\s*")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _open(db_path) -> sqlite3.Connection:
    """Open the shared database (through `open_uclrcde_db` only) and add the check log table."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _claimed_paragraph(claimed_pinpoint) -> int:
    if not isinstance(claimed_pinpoint, str) or not claimed_pinpoint.strip():
        raise ValueError("claimed_pinpoint must be a non-empty string naming a paragraph, for example 'para 2'")
    match = _PINPOINT_RE.search(claimed_pinpoint)
    if match:
        return int(match.group(1))
    bare = _BARE_NUMBER_RE.fullmatch(claimed_pinpoint)
    if bare:
        return int(bare.group(1))
    raise ValueError("claimed_pinpoint must name a paragraph number, for example 'para 2'")


def _computed_paragraphs(text: str) -> dict[int, tuple[int, int]]:
    """Numbered-paragraph spans of a text, keyed by paragraph number."""
    starts = [(m.start(1), int(m.group(1))) for m in _PARAGRAPH_START.finditer(text)]
    spans: dict[int, tuple[int, int]] = {}
    for index, (start, number) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        spans[number] = (start, end)
    return spans


def _paragraphs(conn: sqlite3.Connection, doc_id: str, text: str) -> dict[int, tuple[int, int]] | None:
    """Paragraph spans for a document, or None when it must go to a person.

    Stored anchors from a document card win when they exist. A card that
    says the text was scanned means the paragraph structure is not
    trusted, so the check goes to a person. With no card, the numbered
    paragraphs are computed from the locked text; a document with no
    numbered paragraphs has no anchors and goes to a person.
    """
    card = None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'document_cards'"
    ).fetchone():
        card = conn.execute(
            "SELECT card_id, text_status FROM document_cards WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    if card is not None:
        card_id, text_status = card
        if text_status == "scanned":
            return None
        rows = conn.execute(
            "SELECT para_num, char_offset, end_offset FROM paragraph_anchors WHERE card_id = ? ORDER BY para_num",
            (card_id,),
        ).fetchall()
        if rows:
            return {number: (start, end) for number, start, end in rows}
        return None
    spans = _computed_paragraphs(text)
    return spans if spans else None


def _words(normalized: str) -> list[str]:
    return [word for word in normalized.split(" ") if word]


def _word_spans(normalized: str, index_map: list[int], original: str) -> list[tuple[str, int, int]]:
    """(word, original_start, original_end) for each word of a normalized text."""
    spans = []
    position = 0
    for word in normalized.split(" "):
        if not word:
            position += 1
            continue
        start_norm = position
        end_norm = start_norm + len(word)
        original_start = index_map[start_norm]
        minimum_end = index_map[end_norm - 1] + 1
        original_end = minimum_end
        for candidate_end in range(minimum_end, len(original) + 1):
            candidate, _ = sources.normalize_for_quote_match(original[original_start:candidate_end])
            if candidate == normalized[start_norm:end_norm]:
                original_end = candidate_end
                break
        spans.append((word, original_start, original_end))
        position = end_norm + 1
    return spans


def _lcs_pairs(left: list[str], right: list[str]) -> list[tuple[int, int]]:
    """Longest-common-subsequence alignment of two word lists, as index pairs."""
    rows = [[0] * (len(right) + 1) for _ in range(len(left) + 1)]
    for i, word in enumerate(left, 1):
        for j, other in enumerate(right, 1):
            rows[i][j] = rows[i - 1][j - 1] + 1 if word == other else max(rows[i - 1][j], rows[i][j - 1])
    pairs = []
    i, j = len(left), len(right)
    while i > 0 and j > 0:
        if left[i - 1] == right[j - 1]:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif rows[i - 1][j] >= rows[i][j - 1]:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs


def _closest_passage(text: str, spans: dict[int, tuple[int, int]], quoted_text: str) -> dict | None:
    """The stored passage closest to a quote that matched nowhere exactly.

    Returns None when no paragraph shares at least half of the quote's
    words in order; the caller then reports NOT_FOUND. Otherwise returns
    the paragraph number, the passage's original offsets and text, and
    the first differing word on each side.
    """
    normalized_quote, _ = sources.normalize_for_quote_match(quoted_text)
    quote_words = _words(normalized_quote)
    if not quote_words:
        return None
    best = None
    for number in sorted(spans):
        start, end = spans[number]
        paragraph_text = text[start:end]
        normalized_para, index_map = sources.normalize_for_quote_match(paragraph_text)
        para_words = _word_spans(normalized_para, index_map, paragraph_text)
        if para_words and re.fullmatch(r"\d+\.", para_words[0][0]):
            para_words = para_words[1:]  # the paragraph's own number is not a stored word
        pairs = _lcs_pairs(quote_words, [word for word, _, _ in para_words])
        if best is None or len(pairs) > best[0]:
            best = (len(pairs), number, pairs, para_words, start)
    matched, number, pairs, para_words, para_start = best
    if matched < max(1, -(-len(quote_words) // 2)):
        return None
    matched_q = {q for q, _ in pairs}
    matched_p = {p for _, p in pairs}
    first_q = next((q for q in range(len(quote_words)) if q not in matched_q), None)
    p_anchor = max((p for q, p in pairs if first_q is not None and q < first_q), default=-1)
    first_p = next((p for p in range(len(para_words)) if p not in matched_p and p > p_anchor), None)
    passage_start = para_start + para_words[pairs[0][1]][1]
    passage_end = para_start + para_words[pairs[-1][1]][2]
    return {
        "pinpoint": f"para {number}",
        "char_offset": passage_start,
        "end_offset": passage_end,
        "stored_text": text[passage_start:passage_end],
        "first_difference": {
            "word_index": first_q,
            "quoted_word": quote_words[first_q] if first_q is not None else None,
            "stored_word": para_words[first_p][0] if first_p is not None else None,
        },
    }


def check_quote(db_path, doc_id, quoted_text, claimed_pinpoint) -> dict:
    """Check a quotation against the locked text of one stored document.

    Inputs: db_path (the UCLRCDE database), doc_id (a locked source
        document), quoted_text (the wording being checked) and
        claimed_pinpoint (the paragraph the quote is claimed to come
        from, for example "para 2").
    Outputs: a dict with status -- exactly one of MATCH (same words at
        the claimed paragraph), MATCH_OTHER_PARAGRAPH (same words at a
        different paragraph, whose pinpoint is given), CHANGED (the
        closest stored passage differs; both texts and the first
        differing word are given), NOT_FOUND, NO_SOURCE (the document
        is not stored and verified) or NEEDS_PERSON_REVIEW (scanned
        pages or a document without paragraph anchors) -- plus the
        document snapshot hash, the original char offsets of the match
        or closest passage in the stored text, and the legal
        information notice. Every check is recorded, append-only, in
        the quote_checks table with its snapshot hash, offsets, result
        and time.
    Errors: ValueError for a bad doc_id, an empty or non-string
        quoted_text, or a claimed_pinpoint that names no paragraph.
    """
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("doc_id must be a non-empty string")
    if not isinstance(quoted_text, str) or not quoted_text.strip():
        raise ValueError("quoted_text must be a non-empty string")
    claimed_number = _claimed_paragraph(claimed_pinpoint)
    conn = _open(db_path)
    try:
        row = conn.execute(
            "SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        snapshot = row[1] if row else None
        result: dict = {
            "status": "NO_SOURCE",
            "doc_id": doc_id,
            "snapshot_sha256": snapshot,
            "quoted_text": quoted_text,
            "claimed_pinpoint": claimed_pinpoint,
            "pinpoint": None,
            "char_offset": None,
            "end_offset": None,
            "stored_text": None,
            "first_difference": None,
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
        doc = None
        if row is not None:
            try:
                doc = core._verified_document(conn, doc_id)
            except ValueError:
                doc = None
        if doc is not None:
            text = doc["raw_text"]
            result["snapshot_sha256"] = doc["sha256"]
            spans = _paragraphs(conn, doc_id, text)
            if spans is None:
                result["status"] = "NEEDS_PERSON_REVIEW"
            else:
                matches = []
                for number in sorted(spans):
                    start, end = spans[number]
                    try:
                        found = sources.verify_quote_in_passage(quoted_text, text[start:end])
                    except ValueError:
                        found = {"verified": False}
                    if found.get("verified"):
                        matches.append((number, start + found["char_offset"], start + found["end_offset"]))
                if matches:
                    chosen = next((m for m in matches if m[0] == claimed_number), matches[0])
                    result["status"] = "MATCH" if chosen[0] == claimed_number else "MATCH_OTHER_PARAGRAPH"
                    result["pinpoint"] = f"para {chosen[0]}"
                    result["char_offset"], result["end_offset"] = chosen[1], chosen[2]
                    result["stored_text"] = text[chosen[1]:chosen[2]]
                else:
                    closest = _closest_passage(text, spans, quoted_text)
                    if closest is None:
                        result["status"] = "NOT_FOUND"
                    else:
                        result["status"] = "CHANGED"
                        result["pinpoint"] = closest["pinpoint"]
                        result["char_offset"] = closest["char_offset"]
                        result["end_offset"] = closest["end_offset"]
                        result["stored_text"] = closest["stored_text"]
                        result["first_difference"] = closest["first_difference"]
        with conn:
            conn.execute(
                "INSERT INTO quote_checks (doc_id, snapshot_sha256, quoted_text, claimed_pinpoint, result,"
                " char_offset, end_offset, actual_pinpoint, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc_id, result["snapshot_sha256"], quoted_text, claimed_pinpoint, result["status"],
                 result["char_offset"], result["end_offset"], result["pinpoint"], _now()),
            )
        return result
    finally:
        conn.close()
