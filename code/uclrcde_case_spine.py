"""Case spine, Batch O7: timeline rows, issue threads, gap records and a traced summary.

The spine is a record of what happened in a case, one row at a time, each row
resting on exact words from a locked document (or marked as a note). Rows are
tagged to issue threads. Software finds the quiet stretches (gaps) and states
them in fixed words. An AI summary may only repeat the threads and the gap
sentences, and software checks that every sentence leads back to a row or a gap.

Inputs: a UCLRCDE database file, a registered case, and rows entered by a person.
Outputs: stored rows, threads and gaps, a summary packet and a summary check.
Errors: every refusal raises ValueError whose message starts with an O7_ code.
Standard library only. No network and no AI calls. Nothing is written to a file.
The notice that this is information, not legal advice, comes from uclrcde_core.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timezone

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_oracle_engine as engine
import uclrcde_sources as sources

_DOC_TYPES = ("pleading", "email", "affidavit", "exhibit", "order", "transcript", "note")
_CERTAINTIES = ("exact", "approximate", "unknown")
_THREAD_KINDS = ("claim", "defence", "issue", "relationship")
_ROW_FIELDS = (
    "event_date", "date_certainty", "doc_date", "source_ref", "verbatim_quote",
    "doc_type", "parties", "threads", "significance", "links",
)
_ISO_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_THREAD_ID = re.compile(r"^TH-\d{2,}$")
_ROW_ID = re.compile(r"^T-\d{4,}$")
_THREAD_TRACE = re.compile(r"\[THREAD (TH-\d{2,}) ROW (T-\d{4,})\]\s*[.!?]?$")
_GAP_TRACE = re.compile(r"\[GAP (G-\d{3,})\]\s*[.!?]?$")
_TRACE_ONLY = re.compile(r"^\[(?:THREAD|GAP)[^\]]*\]\s*[.!?]?$")
_MAX_SIGNIFICANCE = 300
_PACKET_INSTRUCTION = (
    "Write a summary using only the threads below. End every sentence with "
    "[THREAD <id> ROW <row_id>] or [GAP <gap_id>]. State each gap with its sentence "
    "exactly as given. No advice, no predictions, no date counting."
)


def _real_date(value: object) -> bool:
    """Say whether a value is a real calendar date written YYYY-MM-DD.

    Inputs: value, anything.
    Outputs: True for a real date in that exact form, otherwise False.
    Errors: none.
    """
    if not isinstance(value, str) or not _ISO_DATE_ONLY.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _ensure_spine_tables(conn: sqlite3.Connection) -> None:
    """Create the add-only spine tables when they are not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS spine_threads ("
            "case_id TEXT NOT NULL, thread_id TEXT NOT NULL, kind TEXT NOT NULL, "
            "title TEXT NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (case_id, thread_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS spine_rows ("
            "case_id TEXT NOT NULL, row_id TEXT NOT NULL, row_number INTEGER NOT NULL, "
            "event_date TEXT NOT NULL, date_certainty TEXT NOT NULL, doc_date TEXT NOT NULL, "
            "source_ref TEXT NOT NULL, verbatim_quote TEXT NOT NULL, doc_type TEXT NOT NULL, "
            "parties_json TEXT NOT NULL, threads_json TEXT NOT NULL, significance TEXT NOT NULL, "
            "links_json TEXT NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (case_id, row_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS spine_gaps ("
            "case_id TEXT NOT NULL, gap_id TEXT NOT NULL, gap_number INTEGER NOT NULL, "
            "date_from TEXT NOT NULL, date_to TEXT NOT NULL, threads_json TEXT NOT NULL, "
            "missing TEXT NOT NULL, statement TEXT NOT NULL, found_at TEXT NOT NULL, "
            "PRIMARY KEY (case_id, gap_id))"
        )


def _spine_case(conn: sqlite3.Connection, case_id: object) -> str:
    """Check that a case is a registered matter and return its ID.

    Inputs: conn, an open database connection; case_id, anything.
    Outputs: the case ID.
    Errors: O7_UNKNOWN_CASE.
    """
    try:
        return core._require_matter(conn, case_id)["matter_id"]
    except ValueError as error:
        raise ValueError("O7_UNKNOWN_CASE: the case is not a registered matter") from error


def _row_dict(record: tuple) -> dict:
    """Turn one stored spine row into the dict the functions return.

    Inputs: record, a tuple of the spine_rows columns in the order the code selects them.
    Outputs: the row dict, with list fields read back from JSON.
    Errors: none.
    """
    keys = (
        "row_id", "event_date", "date_certainty", "doc_date", "source_ref", "verbatim_quote",
        "doc_type", "parties", "threads", "significance", "links",
    )
    row = dict(zip(keys, record))
    for name in ("parties", "threads", "links"):
        row[name] = json.loads(row[name])
    return row


_ROW_COLUMNS = (
    "row_id, event_date, date_certainty, doc_date, source_ref, verbatim_quote, "
    "doc_type, parties_json, threads_json, significance, links_json"
)


def _rows_of_case(conn: sqlite3.Connection, case_id: str) -> list:
    """Read every row of a case in row order.

    Inputs: conn, an open database connection; case_id, a known case.
    Outputs: list of row dicts.
    Errors: none.
    """
    cursor = conn.execute(
        f"SELECT {_ROW_COLUMNS} FROM spine_rows WHERE case_id = ? ORDER BY row_number", (case_id,)
    )
    return [_row_dict(record) for record in cursor.fetchall()]


def _date_order(row: dict) -> tuple:
    """Give the sort key for date order: dated rows first by date, unknown dates last, then row ID.

    Inputs: row, a row dict.
    Outputs: a tuple to sort by.
    Errors: none.
    """
    return (row["event_date"] == "", row["event_date"], row["row_id"])


def _check_row_fields(conn: sqlite3.Connection, case_id: str, row: object) -> None:
    """Check every field of a new timeline row except the quote.

    Inputs: conn, an open database connection; case_id, a known case; row, anything.
    Outputs: None.
    Errors: O7_BAD_DATE, O7_BAD_CERTAINTY, O7_BAD_DOC_TYPE, O7_LONG_SIGNIFICANCE,
        O7_UNKNOWN_THREAD, O7_UNKNOWN_LINK.
    """
    if not isinstance(row, dict) or any(name not in row for name in _ROW_FIELDS):
        raise ValueError("O7_BAD_DATE: the row must be a dict holding every timeline field")
    if row["doc_type"] not in _DOC_TYPES:
        raise ValueError(f"O7_BAD_DOC_TYPE: doc_type must be one of {', '.join(_DOC_TYPES)}")
    if row["date_certainty"] not in _CERTAINTIES:
        raise ValueError(f"O7_BAD_CERTAINTY: date_certainty must be one of {', '.join(_CERTAINTIES)}")
    for name in ("event_date", "doc_date"):
        value = row[name]
        if value != "" and not _real_date(value):
            raise ValueError(f"O7_BAD_DATE: {name} must be empty or a real YYYY-MM-DD date")
    if row["date_certainty"] == "unknown" and row["event_date"] != "":
        raise ValueError("O7_BAD_DATE: an unknown date must leave event_date empty")
    if row["date_certainty"] != "unknown" and row["event_date"] == "":
        raise ValueError("O7_BAD_DATE: an exact or approximate date needs an event_date")
    if not isinstance(row["significance"], str) or len(row["significance"]) > _MAX_SIGNIFICANCE:
        raise ValueError(f"O7_LONG_SIGNIFICANCE: significance must be text of at most {_MAX_SIGNIFICANCE} characters")
    if not isinstance(row["parties"], list) or not all(isinstance(p, str) for p in row["parties"]):
        raise ValueError("O7_BAD_DOC_TYPE: parties must be a list of role tags")
    threads = row["threads"]
    if not isinstance(threads, list) or not threads or not all(isinstance(t, str) for t in threads):
        raise ValueError("O7_UNKNOWN_THREAD: threads must be a list of at least one thread ID")
    for thread_id in threads:
        found = conn.execute(
            "SELECT 1 FROM spine_threads WHERE case_id = ? AND thread_id = ?", (case_id, thread_id)
        ).fetchone()
        if found is None:
            raise ValueError(f"O7_UNKNOWN_THREAD: no thread {thread_id!r} in this case")
    links = row["links"]
    if not isinstance(links, list) or not all(isinstance(link, str) for link in links):
        raise ValueError("O7_UNKNOWN_LINK: links must be a list of earlier row IDs")
    for link in links:
        found = conn.execute(
            "SELECT 1 FROM spine_rows WHERE case_id = ? AND row_id = ?", (case_id, link)
        ).fetchone()
        if found is None:
            raise ValueError(f"O7_UNKNOWN_LINK: no earlier row {link!r} in this case")


def _check_row_quote(db_path: str, case_id: str, row: dict) -> None:
    """Check that the row's quote is exact words from a locked document of the case.

    Inputs: db_path, a UCLRCDE database file; case_id, a known case; row, a row with checked fields.
    Outputs: None.
    Errors: O7_QUOTE_NOT_FOUND.
    """
    source_ref = row["source_ref"]
    quote = row["verbatim_quote"]
    if row["doc_type"] == "note" and source_ref == "NONE":
        if quote != "":
            raise ValueError("O7_QUOTE_NOT_FOUND: a note with source_ref NONE must have an empty quote")
        return
    if not isinstance(source_ref, str) or not isinstance(quote, str) or not quote.strip():
        raise ValueError("O7_QUOTE_NOT_FOUND: give a source_ref and a quote from a locked document")
    parts = source_ref.split(" ", 1)
    if len(parts) != 2 or not parts[1].strip():
        raise ValueError("O7_QUOTE_NOT_FOUND: source_ref must be '<doc_id> <page or paragraph>'")
    conn = core.open_uclrcde_db(db_path)
    try:
        owner = conn.execute("SELECT case_id FROM source_documents WHERE doc_id = ?", (parts[0],)).fetchone()
    finally:
        conn.close()
    if owner is None or owner[0] != case_id:
        raise ValueError("O7_QUOTE_NOT_FOUND: the document is not a locked document of this case")
    try:
        checked = sources.verify_quote_in_locked_document(db_path, parts[0], quote)
    except ValueError as error:
        raise ValueError("O7_QUOTE_NOT_FOUND: the locked document could not be checked") from error
    if not checked.get("verified"):
        raise ValueError("O7_QUOTE_NOT_FOUND: the quote is not in the locked document")


# INST-O7-01: ADD_A_TIMELINE_ROW
def add_timeline_row(db_path: str, case_id: str, row: dict) -> dict:
    """Add one timeline row whose quote is checked against a locked document.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter; row, a dict
        with event_date, date_certainty, doc_date, source_ref ("<doc_id> <page or paragraph>",
        or NONE for a note), verbatim_quote, doc_type, parties, threads, significance, links.
    Outputs: the stored row with its new row_id (T-0001, T-0002 and so on, counted per case).
        One row goes into table spine_rows; nothing is ever updated or deleted.
    Errors: O7_UNKNOWN_CASE, O7_BAD_DATE, O7_BAD_CERTAINTY, O7_BAD_DOC_TYPE,
        O7_QUOTE_NOT_FOUND, O7_UNKNOWN_THREAD, O7_UNKNOWN_LINK, O7_LONG_SIGNIFICANCE.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
        _check_row_fields(conn, case_id, row)
    finally:
        conn.close()
    _check_row_quote(db_path, case_id, row)
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            count = conn.execute("SELECT COUNT(*) FROM spine_rows WHERE case_id = ?", (case_id,)).fetchone()[0]
            number = count + 1
            row_id = f"T-{number:04d}"
            conn.execute(
                "INSERT INTO spine_rows (case_id, row_id, row_number, event_date, date_certainty, doc_date, "
                "source_ref, verbatim_quote, doc_type, parties_json, threads_json, significance, links_json, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    case_id, row_id, number, row["event_date"], row["date_certainty"], row["doc_date"],
                    row["source_ref"], row["verbatim_quote"], row["doc_type"],
                    json.dumps(row["parties"]), json.dumps(row["threads"]), row["significance"],
                    json.dumps(row["links"]), datetime.now(timezone.utc).isoformat(),
                ),
            )
    finally:
        conn.close()
    stored = {name: row[name] for name in _ROW_FIELDS}
    stored["row_id"] = row_id
    return stored


# INST-O7-02: THREADS
def add_thread(db_path: str, case_id: str, thread_id: str, kind: str, title: str) -> dict:
    """Add an issue thread to a case.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter; thread_id,
        like TH-01; kind, claim, defence, issue or relationship; title, non-blank text.
    Outputs: {"thread_id", "kind", "title"}. One row goes into table spine_threads.
    Errors: O7_UNKNOWN_CASE, O7_BAD_THREAD (bad ID, kind or blank title), O7_DUPLICATE_THREAD.
    """
    if not isinstance(thread_id, str) or not _THREAD_ID.match(thread_id):
        raise ValueError("O7_BAD_THREAD: thread_id must look like TH-01")
    if kind not in _THREAD_KINDS:
        raise ValueError(f"O7_BAD_THREAD: kind must be one of {', '.join(_THREAD_KINDS)}")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("O7_BAD_THREAD: the title must not be blank")
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
        found = conn.execute(
            "SELECT 1 FROM spine_threads WHERE case_id = ? AND thread_id = ?", (case_id, thread_id)
        ).fetchone()
        if found is not None:
            raise ValueError(f"O7_DUPLICATE_THREAD: thread {thread_id} already exists in this case")
        with conn:
            conn.execute(
                "INSERT INTO spine_threads (case_id, thread_id, kind, title, added_at) VALUES (?, ?, ?, ?, ?)",
                (case_id, thread_id, kind, title.strip(), datetime.now(timezone.utc).isoformat()),
            )
    finally:
        conn.close()
    return {"thread_id": thread_id, "kind": kind, "title": title.strip()}


def _thread_view_in(conn: sqlite3.Connection, case_id: str, thread_id: object) -> dict:
    """Build one thread's view from an open connection.

    Inputs: conn, an open database connection; case_id, a known case; thread_id, anything.
    Outputs: the thread view dict described in thread_view.
    Errors: O7_UNKNOWN_THREAD.
    """
    head = conn.execute(
        "SELECT kind, title FROM spine_threads WHERE case_id = ? AND thread_id = ?", (case_id, thread_id)
    ).fetchone()
    if head is None:
        raise ValueError(f"O7_UNKNOWN_THREAD: no thread {thread_id!r} in this case")
    tagged = [row for row in _rows_of_case(conn, case_id) if thread_id in row["threads"]]
    tagged.sort(key=_date_order)
    rows = [
        {
            "row_id": row["row_id"],
            "event_date": row["event_date"],
            "date_certainty": row["date_certainty"],
            "significance": row["significance"],
            "source_ref": row["source_ref"],
        }
        for row in tagged
    ]
    return {"thread_id": thread_id, "kind": head[0], "title": head[1], "rows": rows}


def thread_view(db_path: str, case_id: str, thread_id: str) -> dict:
    """Read one thread as its own story, row by row, in date order.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter; thread_id, a thread of the case.
    Outputs: {"thread_id", "kind", "title", "rows": [{row_id, event_date, date_certainty,
        significance, source_ref}]}. Dated rows come first by date, unknown dates last, then by row ID.
        Each row's significance is its one-line note. Nothing is written except missing empty tables.
    Errors: O7_UNKNOWN_CASE, O7_UNKNOWN_THREAD.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
        return _thread_view_in(conn, case_id, thread_id)
    finally:
        conn.close()


def _stored_gaps(conn: sqlite3.Connection, case_id: str) -> list:
    """Read every stored gap of a case in ID order.

    Inputs: conn, an open database connection; case_id, a known case.
    Outputs: list of gap dicts {gap_id, date_from, date_to, threads, missing, statement}.
    Errors: none.
    """
    cursor = conn.execute(
        "SELECT gap_id, date_from, date_to, threads_json, missing, statement FROM spine_gaps "
        "WHERE case_id = ? ORDER BY gap_number",
        (case_id,),
    )
    return [
        {
            "gap_id": gap_id, "date_from": date_from, "date_to": date_to,
            "threads": json.loads(threads_json), "missing": missing, "statement": statement,
        }
        for gap_id, date_from, date_to, threads_json, missing, statement in cursor.fetchall()
    ]


def _record_gap(conn: sqlite3.Connection, case_id: str, date_from: str, date_to: str, threads: list, missing: str) -> None:
    """Store one gap unless the same gap is already stored.

    Inputs: conn, an open database connection; case_id, a known case; date_from and date_to,
        the dates the gap spans; threads, the thread IDs it belongs to; missing, what the record lacks.
    Outputs: None.
    Errors: none.
    """
    threads_json = json.dumps(threads)
    found = conn.execute(
        "SELECT 1 FROM spine_gaps WHERE case_id = ? AND threads_json = ? AND date_from = ? "
        "AND date_to = ? AND missing = ?",
        (case_id, threads_json, date_from, date_to, missing),
    ).fetchone()
    if found is not None:
        return
    number = conn.execute("SELECT COUNT(*) FROM spine_gaps WHERE case_id = ?", (case_id,)).fetchone()[0] + 1
    statement = f"The record does not establish {missing} between {date_from} and {date_to}."
    with conn:
        conn.execute(
            "INSERT INTO spine_gaps (case_id, gap_id, gap_number, date_from, date_to, threads_json, "
            "missing, statement, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                case_id, f"G-{number:03d}", number, date_from, date_to, threads_json, missing,
                statement, datetime.now(timezone.utc).isoformat(),
            ),
        )


# INST-O7-03: GAP_RECORDS
def find_spine_gaps(db_path: str, case_id: str, quiet_days: int = 120, today: str | None = None) -> dict:
    """Find the holes in the record and store them as gap records.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter; quiet_days, a whole
        number of at least 1 (120 is a starting value, NOT CHECKED); today, None or a YYYY-MM-DD date.
    Outputs: {"gaps": [...]} holding every stored gap of the case in ID order, each
        {gap_id, date_from, date_to, threads, missing, statement}. Per thread, two neighbouring
        exact or approximate dated rows more than quiet_days apart make a gap, and with today the
        last row to today is checked too. A note row with source_ref NONE makes a gap of its own.
        Software counts the days. A gap is never stored twice for the same thread and dates.
    Errors: O7_UNKNOWN_CASE, O7_BAD_QUIET_DAYS, O7_BAD_DATE.
    """
    if isinstance(quiet_days, bool) or not isinstance(quiet_days, int) or quiet_days < 1:
        raise ValueError("O7_BAD_QUIET_DAYS: quiet_days must be a whole number of at least 1")
    if today is not None and not _real_date(today):
        raise ValueError("O7_BAD_DATE: today must be None or a real YYYY-MM-DD date")
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
        rows = _rows_of_case(conn, case_id)
        thread_ids = [r[0] for r in conn.execute(
            "SELECT thread_id FROM spine_threads WHERE case_id = ? ORDER BY thread_id", (case_id,)
        ).fetchall()]
        for thread_id in thread_ids:
            dated = [
                row for row in rows
                if thread_id in row["threads"] and row["date_certainty"] in ("exact", "approximate") and row["event_date"]
            ]
            dated.sort(key=_date_order)
            stops = [row["event_date"] for row in dated]
            if today is not None and stops:
                stops.append(today)
            for earlier, later in zip(stops, stops[1:]):
                days = (date.fromisoformat(later) - date.fromisoformat(earlier)).days
                if days > quiet_days:
                    _record_gap(conn, case_id, earlier, later, [thread_id], f"what happened in thread {thread_id}")
        for row in rows:
            if row["doc_type"] == "note" and row["source_ref"] == "NONE":
                when = row["event_date"] or "unknown"
                _record_gap(conn, case_id, when, when, list(row["threads"]), f"a document behind row {row['row_id']}")
        return {"gaps": _stored_gaps(conn, case_id)}
    finally:
        conn.close()


# INST-O7-04: SUMMARY_PACKET
def build_summary_packet(db_path: str, case_id: str) -> dict:
    """Build the only text an AI may use to write a summary of the case.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter with at least one thread.
    Outputs: {"packet_text", "packet_sha256", "thread_ids", "gap_ids"}. The text holds the
        instruction, then each thread with its rows (ID, date, quote, significance), then each
        gap with its statement. It works with no network and no AI.
    Errors: O7_UNKNOWN_CASE, O7_NO_THREADS.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
        thread_ids = [r[0] for r in conn.execute(
            "SELECT thread_id FROM spine_threads WHERE case_id = ? ORDER BY thread_id", (case_id,)
        ).fetchall()]
        if not thread_ids:
            raise ValueError("O7_NO_THREADS: the case has no threads to summarise")
        views = [_thread_view_in(conn, case_id, thread_id) for thread_id in thread_ids]
        quotes = {row["row_id"]: row["verbatim_quote"] for row in _rows_of_case(conn, case_id)}
    finally:
        conn.close()
    gaps = find_spine_gaps(db_path, case_id)["gaps"]
    lines = [_PACKET_INSTRUCTION, ""]
    for view in views:
        lines.append(f"THREAD {view['thread_id']} ({view['kind']}): {view['title']}")
        for row in view["rows"]:
            when = row["event_date"] or "unknown"
            lines.append(
                f"ROW {row['row_id']} | date {when} ({row['date_certainty']}) | "
                f"quote \"{quotes[row['row_id']]}\" | {row['significance']}"
            )
        lines.append("")
    for gap in gaps:
        lines.append(f"GAP {gap['gap_id']} | {gap['statement']}")
    packet_text = "\n".join(lines).rstrip() + "\n"
    return {
        "packet_text": packet_text,
        "packet_sha256": hashlib.sha256(packet_text.encode("utf-8")).hexdigest(),
        "thread_ids": thread_ids,
        "gap_ids": [gap["gap_id"] for gap in gaps],
    }


def _summary_sentences(summary_text: str) -> list:
    """Split a summary into sentences as in O3-03, keeping a trace marker with its sentence.

    Inputs: summary_text, the summary.
    Outputs: list of sentences. A piece holding only a trace marker joins the sentence before it.
    Errors: none.
    """
    sentences: list = []
    for piece in engine._split_sentences(summary_text):
        if sentences and _TRACE_ONLY.match(piece):
            sentences[-1] = sentences[-1] + " " + piece
        else:
            sentences.append(piece)
    return sentences


# INST-O7-05: CHECK_THE_SUMMARY
def check_spine_summary(db_path: str, case_id: str, summary_text: str) -> dict:
    """Check that every sentence of a summary leads back to a row or a stated gap.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter; summary_text, the summary.
    Outputs: {"status": "ACCEPTED" or "REJECTED", "reasons": [{"kind", "text"}], "notice"}.
        Reasons: NO_TRACE (a sentence not ending in [THREAD <id> ROW <row_id>] for a row tagged
        with that thread, or in [GAP <gap_id>]), GAP_CHANGED (a gap sentence without the gap's
        statement word for word), GAP_NOT_STATED (a stored gap never stated), PREDICTION,
        COUNTED_DATE and DATE_NOT_IN_PACKET (from engine.check_reply_dates).
    Errors: O7_UNKNOWN_CASE, O7_BAD_TEXT (not text, or blank).
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = _spine_case(conn, case_id)
        _ensure_spine_tables(conn)
    finally:
        conn.close()
    if not isinstance(summary_text, str) or not summary_text.strip():
        raise ValueError("O7_BAD_TEXT: the summary must be non-blank text")
    try:
        packet_text = build_summary_packet(db_path, case_id)["packet_text"]
    except ValueError as error:
        if not str(error).startswith("O7_NO_THREADS"):
            raise
        packet_text = ""
    conn = core.open_uclrcde_db(db_path)
    try:
        rows = {row["row_id"]: row for row in _rows_of_case(conn, case_id)}
        gaps = {gap["gap_id"]: gap for gap in _stored_gaps(conn, case_id)}
    finally:
        conn.close()
    reasons: list = []
    stated: set = set()
    for sentence in _summary_sentences(summary_text):
        thread_match = _THREAD_TRACE.search(sentence)
        gap_match = _GAP_TRACE.search(sentence)
        if thread_match is not None:
            row = rows.get(thread_match.group(2))
            if row is None or thread_match.group(1) not in row["threads"]:
                reasons.append({"kind": "NO_TRACE", "text": sentence})
        elif gap_match is not None:
            gap = gaps.get(gap_match.group(1))
            if gap is None:
                reasons.append({"kind": "NO_TRACE", "text": sentence})
            elif gap["statement"] not in sentence:
                reasons.append({"kind": "GAP_CHANGED", "text": sentence})
            else:
                stated.add(gap["gap_id"])
        else:
            reasons.append({"kind": "NO_TRACE", "text": sentence})
    for gap_id, gap in gaps.items():
        if gap_id not in stated:
            reasons.append({"kind": "GAP_NOT_STATED", "text": gap["statement"]})
    if oracle.is_prediction_request(summary_text):
        reasons.append({"kind": "PREDICTION", "text": "The summary predicts an outcome."})
    for flag in engine.check_reply_dates(summary_text, packet_text)["flags"]:
        reasons.append({"kind": flag["kind"], "text": flag["text"]})
    return {
        "status": "REJECTED" if reasons else "ACCEPTED",
        "reasons": reasons,
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }
