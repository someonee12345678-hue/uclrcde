"""The review screen: lawyer review page, two-sided issue table, numbered exhibit book, case binder and the reading-scope rule (Batch UI-5).

Everything here is plain code. A lawyer review is one short page built from the matter's own records. An issue
table puts both sides' points side by side and keeps only quotes that were found word for word in a locked
document of the matter. An exhibit book letters and pages the exhibits and fingerprints each one. A case binder
returns the whole case as one checked text with a manifest. A hidden rule works out how much an AI helper
should read. No AI is used, nothing is written to a file (the browser saves the text), and every result is
information only; this is not legal advice.

Inputs: a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with an RV_ code; errors from the code reused here pass through unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from datetime import datetime

import uclrcde_blocks as blocks
import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_sources as sources
import uclrcde_ui_route as route

SCREEN_ID = "review"
MAX_SCOPE_LINES = 90
DEFAULT_BUNDLE_PAGES = 20
DEFAULT_MODEL_TOKENS = 1_000_000
DEFAULT_BASIS_POINTS = 300
IMPORTANCE_LEVELS = ("HIGH", "NORMAL", "LOW")
REDACTED = "[REDACTED]"
WORDS_WARNING = "Your words in {where}: this reads like a prediction or advice. Courts expect facts. Change it if you can."

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rv_issue_tables (
    row_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, issue_id TEXT NOT NULL, version INTEGER NOT NULL,
    table_json TEXT NOT NULL, table_sha256 TEXT NOT NULL, at TEXT NOT NULL, UNIQUE(case_id, issue_id, version));
CREATE TABLE IF NOT EXISTS rv_exhibit_books (
    book_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, issue_id TEXT NOT NULL, issue_version INTEGER NOT NULL,
    draft_number INTEGER NOT NULL, book_json TEXT NOT NULL, book_sha256 TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rv_binders (
    binder_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, manifest_json TEXT NOT NULL, binder_sha256 TEXT NOT NULL,
    redacted INTEGER NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rv_importance (
    row_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, doc_id TEXT NOT NULL, mark_json TEXT NOT NULL, at TEXT NOT NULL);
"""
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"\(\d{3}\)\s?\d{3}-\d{4}|(?<!\d)\d{3}-\d{3}-\d{4}(?!\d)")
_POSTAL = re.compile(r"\b[A-Za-z]\d[A-Za-z][ -]?\d[A-Za-z]\d\b")


def _bad(code: str, detail: str) -> ValueError:
    """Make an RV_ error. Inputs: an RV_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: lowercase SHA-256 hex of its UTF-8 bytes. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _open(db_path: str):
    """Open the database and make this batch's tables. Inputs: a database path. Outputs: a connection. Errors: none."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the time. Errors: RV_BAD_TIME when it is not ISO 8601 text with an offset."""
    try:
        if isinstance(at, str) and datetime.fromisoformat(at).tzinfo is not None:
            return at
    except ValueError:
        pass
    raise _bad("RV_BAD_TIME", "the time is ISO 8601 text with an offset")


def _matter(conn, case_id: object) -> tuple:
    """Inputs: a connection and a matter id. Outputs: the matters row. Errors: RV_UNKNOWN_MATTER."""
    row = conn.execute("SELECT matter_id, title, jurisdiction, court_level, filing_role, registered_at FROM matters WHERE matter_id = ?",
                       (case_id if isinstance(case_id, str) else "",)).fetchone()
    if row is None:
        raise _bad("RV_UNKNOWN_MATTER", "that matter is not registered")
    return row


def _locked_ids(conn, case_id: str) -> set:
    """Inputs: a connection and a matter id. Outputs: the doc ids locked for that matter. Errors: none."""
    return {row[0] for row in conn.execute("SELECT doc_id FROM source_documents WHERE case_id = ?", (case_id,))}


def _is_text(value: object, low: int, high: int) -> bool:
    """Inputs: a value and length limits. Outputs: True for text whose stripped length is in range. Errors: none."""
    return isinstance(value, str) and low <= len(value.strip()) and len(value) <= high


def _whole(value: object) -> bool:
    """Inputs: a value. Outputs: True for a whole number that is not a bool. Errors: none."""
    return isinstance(value, int) and not isinstance(value, bool)


def _exact(value: object, keys: set) -> bool:
    """Inputs: a value and a key set. Outputs: True for a dict with exactly those keys. Errors: none."""
    return isinstance(value, dict) and set(value) == keys


def _block_map_of(conn, case_id: str, doc_id: str) -> str | None:
    """Find the newest block map of a document, read only. Inputs: a connection, a matter and a document. Outputs: its map id or None. Errors: none."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'bl_block_maps'").fetchone() is None:
        return None
    row = conn.execute("SELECT map_id FROM bl_block_maps WHERE case_id = ? AND doc_id = ? ORDER BY rowid DESC LIMIT 1", (case_id, doc_id)).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------- UI-5-01

def _check_questionnaire(conn, case_id: str, questionnaire: object) -> dict:
    """Check the lawyer-review questionnaire. Inputs: a connection, a matter and the questionnaire. Outputs: it. Errors: RV_BAD_QUESTIONNAIRE."""
    if not _exact(questionnaire, {"dealing_with", "doc_ids", "question_for_lawyer", "map_id"}):
        raise _bad("RV_BAD_QUESTIONNAIRE", "the questionnaire is exactly dealing_with, doc_ids, question_for_lawyer and map_id")
    if not _is_text(questionnaire["dealing_with"], 1, 200) or not _is_text(questionnaire["question_for_lawyer"], 1, 500):
        raise _bad("RV_BAD_QUESTIONNAIRE", "dealing_with is 1 to 200 characters and question_for_lawyer 1 to 500")
    ids = questionnaire["doc_ids"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 10 or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise _bad("RV_BAD_QUESTIONNAIRE", "doc_ids is 1 to 10 different document ids")
    if not set(ids) <= _locked_ids(conn, case_id):
        raise _bad("RV_BAD_QUESTIONNAIRE", "every document must be locked for this matter")
    if questionnaire["map_id"] is not None and not isinstance(questionnaire["map_id"], str):
        raise _bad("RV_BAD_QUESTIONNAIRE", "map_id is text or null")
    return questionnaire


def _map_row(conn, map_id: str) -> dict:
    """Read the newest row of a PE-1 map, read only. Inputs: a connection and a map id. Outputs: the parsed map. Errors: PE_UNKNOWN_MAP."""
    found = None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pe_procedure_maps'").fetchone() is not None:
        found = conn.execute("SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY rowid DESC LIMIT 1", (map_id,)).fetchone()
    if found is None:
        raise ValueError(f"PE_UNKNOWN_MAP: no procedure map {map_id!r} is recorded")
    return json.loads(found[0])


def build_lawyer_review(db_path: str, case_id: str, questionnaire: dict, level: str = "BEGINNER") -> dict:
    """Build one short page a lawyer would want to read about exactly the thing the person is dealing with.

    Inputs: a database path, a registered matter id, a questionnaire exactly {"dealing_with" (1-200 characters),
    "doc_ids" (1 to 10 documents locked for this matter), "question_for_lawyer" (1-500) and "map_id" (a recorded
    map or None)} and a triage level (BEGINNER, NOVICE or EXPERT).
    Outputs: {"text", "text_sha256", "line_count", "warnings", "verified_citations", "open_points", "notice"}. The
    person's own words are kept; if they read like a prediction or advice a warning is added. Over 90 lines, the
    document lines are shortened to titles only.
    Errors: RV_BAD_QUESTIONNAIRE; RV_UNKNOWN_MATTER; PE_UNKNOWN_MAP; the triage brief's errors unchanged (a bad level).
    """
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        asked = _check_questionnaire(conn, matter[0], questionnaire)
        where = None
        if asked["map_id"] is not None:
            _map_row(conn, asked["map_id"])
            where = route.build_route_view(db_path, matter[0], asked["map_id"])["where_you_are"]
        docs = []
        for doc_id in asked["doc_ids"]:
            row = conn.execute("SELECT title, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
            map_id = _block_map_of(conn, matter[0], doc_id)
            count = None
            if map_id is not None:
                count = len(blocks.list_blocks(db_path, map_id, "PARAGRAPH")["blocks"])
            docs.append((row[0], doc_id, row[1][:12], count))
    try:
        brief = core.export_lawyer_triage_brief(db_path, matter[0], level)
    except RuntimeError:
        raise _bad("RV_BRIEF_TOO_LONG", "the triage brief would not fit on one page") from None

    def build(full: bool) -> list:
        """Inputs: whether to give full document lines. Outputs: the lines of the page. Errors: none."""
        lines = [f"Lawyer review: {matter[1]} ({matter[0]})", f"Dealing with: {asked['dealing_with']}",
                 f"Question for you: {asked['question_for_lawyer']}", "Documents in scope:"]
        for title, doc_id, short, count in docs:
            if full:
                extra = f", {count} numbered paragraphs" if count is not None else ""
                lines.append(f"- {title} ({doc_id}, SHA-256 {short}{extra})")
            else:
                lines.append(f"- {title}")
        if where is not None:
            lines.append(f"Where the case is: {where}" if isinstance(where, str) else f"Where the case is: {where.get('name') or where.get('step_id')}")
        lines += brief["text"].rstrip("\n").split("\n")
        if lines[-1] != core.LEGAL_INFORMATION_NOTICE:
            lines.append(core.LEGAL_INFORMATION_NOTICE)
        return lines

    lines = build(True)
    if len(lines) > MAX_SCOPE_LINES:
        lines = build(False)
    warnings = [WORDS_WARNING.format(where=name) for name, text in (("Dealing with", asked["dealing_with"]),
                                                                    ("Question for you", asked["question_for_lawyer"]))
                if clerk.check_clerk_text(text)["status"] != "CLERK_SAFE"]
    text = "\n".join(lines) + "\n"
    return {"text": text, "text_sha256": _sha(text), "line_count": len(lines), "warnings": warnings,
            "verified_citations": brief["verified_citations"], "open_points": brief["open_points"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- UI-5-02

def _check_points(conn, db_path: str, case_id: str, side: str, points: object) -> list:
    """Check one side's points and every ref in them. Inputs: a connection, a database path, a matter, a side name and the points. Outputs: points with checked refs. Errors: RV_BAD_TABLE; RV_UNVERIFIED_REF."""
    if not isinstance(points, list) or not 1 <= len(points) <= 30:
        raise _bad("RV_BAD_TABLE", f"{side}_points is 1 to 30 points")
    locked = _locked_ids(conn, case_id)
    checked = []
    for number, point in enumerate(points, start=1):
        if not _exact(point, {"text", "refs"}) or not _is_text(point["text"], 1, 600) or not isinstance(point["refs"], list) or len(point["refs"]) > 5:
            raise _bad("RV_BAD_TABLE", f"{side} point {number} is exactly text (1-600 characters) and refs (0 to 5)")
        refs = []
        for position, ref in enumerate(point["refs"], start=1):
            if not _exact(ref, {"doc_id", "quote"}) or not isinstance(ref["doc_id"], str) or not isinstance(ref["quote"], str):
                raise _bad("RV_BAD_TABLE", f"{side} point {number} ref {position} is exactly doc_id and quote")
            found = None
            if ref["doc_id"] in locked:
                try:
                    found = sources.verify_quote_in_locked_document(db_path, ref["doc_id"], ref["quote"])
                except ValueError:
                    found = None
            if not found or not found.get("verified"):
                raise _bad("RV_UNVERIFIED_REF", f"{side} point {number} ref {position}: the quote was not found word for word in a locked document of this matter")
            refs.append({"doc_id": ref["doc_id"], "quote": ref["quote"], "char_offset": found["char_offset"], "end_offset": found["end_offset"]})
        checked.append({"text": point["text"], "refs": refs})
    return checked


def _pair_rows(claimant: list, respondent: list) -> list:
    """Put two lists side by side. Inputs: two lists. Outputs: rows with None where one list is shorter. Errors: none."""
    rows = []
    for index in range(max(len(claimant), len(respondent))):
        rows.append({"row": index + 1, "claimant": claimant[index] if index < len(claimant) else None,
                     "respondent": respondent[index] if index < len(respondent) else None})
    return rows


def record_issue_table(db_path: str, case_id: str, table: dict, at: str) -> dict:
    """Keep a two-sided issue table, with every quote checked word for word (add-only, versioned).

    Inputs: a database path, a registered matter id, a table exactly {"issue_id", "title" (1-200),
    "claimant_points", "respondent_points"} (each 1 to 30 points {"text" (1-600), "refs": [{"doc_id", "quote"}]
    with 0 to 5 refs}) and a time with an offset. A ref must be found by the locked-document quote check in a
    document locked for this matter; one that is not is refused and nothing is stored.
    Outputs: {"issue_id", "version", "rows": [{"row", "claimant", "respondent"}], "refs_checked"}; each checked
    ref has its character offsets. The table never says which side is stronger.
    Errors: RV_BAD_TABLE; RV_UNVERIFIED_REF (naming the side, point and ref); RV_BAD_TIME; RV_UNKNOWN_MATTER.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        if not _exact(table, {"issue_id", "title", "claimant_points", "respondent_points"}):
            raise _bad("RV_BAD_TABLE", "the table is exactly issue_id, title, claimant_points and respondent_points")
        if not isinstance(table["issue_id"], str) or not _ID_PATTERN.match(table["issue_id"]) or not _is_text(table["title"], 1, 200):
            raise _bad("RV_BAD_TABLE", "issue_id is 1 to 40 letters, digits, dot, underscore or hyphen, and title 1 to 200 characters")
        claimant = _check_points(conn, db_path, matter[0], "claimant", table["claimant_points"])
        respondent = _check_points(conn, db_path, matter[0], "respondent", table["respondent_points"])
        stored = {"issue_id": table["issue_id"], "title": table["title"], "claimant_points": claimant, "respondent_points": respondent}
        text = _canonical(stored)
        version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM rv_issue_tables WHERE case_id = ? AND issue_id = ?",
                               (matter[0], table["issue_id"])).fetchone()[0]
        conn.execute("INSERT INTO rv_issue_tables (case_id, issue_id, version, table_json, table_sha256, at) VALUES (?, ?, ?, ?, ?, ?)",
                     (matter[0], table["issue_id"], version, text, _sha(text), at))
        conn.commit()
    refs = sum(len(p["refs"]) for p in claimant + respondent)
    return {"issue_id": table["issue_id"], "version": version, "rows": _pair_rows(claimant, respondent), "refs_checked": refs}


def _newest_issue(conn, case_id: str, issue_id: object) -> tuple:
    """Find the newest version of an issue table. Inputs: a connection, a matter and an issue id. Outputs: (version, parsed table). Errors: RV_UNKNOWN_ISSUE."""
    row = conn.execute("SELECT version, table_json FROM rv_issue_tables WHERE case_id = ? AND issue_id = ? ORDER BY version DESC LIMIT 1",
                       (case_id, issue_id if isinstance(issue_id, str) else "")).fetchone()
    if row is None:
        raise _bad("RV_UNKNOWN_ISSUE", "no issue table is recorded for that issue")
    return row[0], json.loads(row[1])


# ---------------------------------------------------------------- UI-5-03

def _bundle_settings(settings: object) -> int:
    """Inputs: settings. Outputs: the page limit of a bundle. Errors: RV_BAD_SETTINGS."""
    if not isinstance(settings, dict) or set(settings) - {"max_pages_per_bundle"}:
        raise _bad("RV_BAD_SETTINGS", "settings is {} or {\"max_pages_per_bundle\": 1 to 500}")
    limit = settings.get("max_pages_per_bundle", DEFAULT_BUNDLE_PAGES)
    if not _whole(limit) or not 1 <= limit <= 500:
        raise _bad("RV_BAD_SETTINGS", "max_pages_per_bundle is a whole number from 1 to 500")
    return limit


def _fill_bundles(exhibits: list, limit: int) -> tuple:
    """Fill bundles in order, never splitting an exhibit. Inputs: stamped exhibits and the page limit. Outputs: (bundles, warnings). Errors: none."""
    bundles: list = []
    warnings: list = []
    current = None
    for item in exhibits:
        if item["pages"] > limit:
            warnings.append(f"Exhibit {item['stamp']} has {item['pages']} pages, more than {limit}; it is a bundle by itself.")
            bundles.append({"bundle": len(bundles) + 1, "stamps": [item["stamp"]], "pages": item["pages"]})
            current = None
        elif current is not None and current["pages"] + item["pages"] <= limit:
            current["stamps"].append(item["stamp"])
            current["pages"] += item["pages"]
        else:
            current = {"bundle": len(bundles) + 1, "stamps": [item["stamp"]], "pages": item["pages"]}
            bundles.append(current)
    return bundles, warnings


def build_exhibit_book(db_path: str, case_id: str, issue_id: str, exhibits: list, settings: dict, at: str) -> dict:
    """Letter and page the exhibits of an issue, fingerprint each one and group them into bundles.

    Inputs: a database path, a matter id, an issue id with a recorded issue table, exhibits [{"exhibit_id" (locked for
    this matter), "title", "pages", "linked_point"}], settings {} or {"max_pages_per_bundle": 1 to 500} (default 20) and
    a time with an offset. Claimant point n is paired with respondent point n, so the two lists must be as long as each other.
    Outputs: {"book_id", "draft_number", "exhibits": [{"stamp", "exhibit_id", "title", "pages", "page_range", "sha256",
    "linked_point"}], "bundles": [{"bundle", "stamps", "pages"}], "warnings", "response_text"}. One exhibit is never split.
    Errors: RV_UNPAIRED; RV_UNKNOWN_DOC; RV_BAD_SETTINGS; RV_UNKNOWN_ISSUE; RV_BAD_TIME; RV_UNKNOWN_MATTER; the draft
    builder's errors unchanged (for example zero pages).
    """
    _check_time(at)
    limit = _bundle_settings(settings)
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        version, table = _newest_issue(conn, matter[0], issue_id)
        if len(table["claimant_points"]) != len(table["respondent_points"]):
            raise _bad("RV_UNPAIRED", "the claimant and respondent lists differ in length; add No response. where needed")
        hashes = {}
        for item in exhibits if isinstance(exhibits, list) else []:
            if isinstance(item, dict) and isinstance(item.get("exhibit_id"), str):
                row = conn.execute("SELECT sha256 FROM source_documents WHERE doc_id = ? AND case_id = ?", (item["exhibit_id"], matter[0])).fetchone()
                if row is None:
                    raise _bad("RV_UNKNOWN_DOC", f"{item['exhibit_id']!r} is not locked for this matter")
                hashes[item["exhibit_id"]] = row[0]
    draft = core.draft_point_by_point_response(db_path, matter[0], [p["text"] for p in table["claimant_points"]],
                                               [p["text"] for p in table["respondent_points"]], exhibits)
    stamped = [{"stamp": e["label"].replace("Exhibit ", "", 1), "exhibit_id": e["exhibit_id"], "title": e["title"], "pages": e["pages"],
                "page_range": f"{e['page_start']} to {e['page_end']}", "sha256": hashes[e["exhibit_id"]], "linked_point": e["linked_point"]}
               for e in draft["exhibits"]]
    bundles, warnings = _fill_bundles(stamped, limit)
    book = {"exhibits": stamped, "bundles": bundles, "warnings": warnings, "response_text": draft["text"]}
    text = _canonical(book)
    with closing(_open(db_path)) as conn:
        cursor = conn.execute("INSERT INTO rv_exhibit_books (case_id, issue_id, issue_version, draft_number, book_json, book_sha256, at) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)", (matter[0], issue_id, version, draft["draft_number"], text, _sha(text), at))
        conn.commit()
        book_id = cursor.lastrowid
    return {"book_id": book_id, "draft_number": draft["draft_number"], **book}


# ---------------------------------------------------------------- UI-5-04

def _redact(text: str) -> tuple:
    """Hide email addresses, phone numbers and Canadian postal codes. Inputs: text. Outputs: (new text, count). Errors: none."""
    count = 0
    for pattern in (_EMAIL, _PHONE, _POSTAL):
        text, found = pattern.subn(REDACTED, text)
        count += found
    return text, count


def _receipts(db_path: str, table: dict) -> list:
    """Check every ref of an issue table again now. Inputs: a database path and the table. Outputs: receipt lines. Errors: RV_UNVERIFIED_REF."""
    lines = []
    for side in ("claimant", "respondent"):
        for number, point in enumerate(table[f"{side}_points"], start=1):
            for ref in point["refs"]:
                try:
                    found = sources.verify_quote_in_locked_document(db_path, ref["doc_id"], ref["quote"])
                except ValueError:
                    found = None
                if not found or not found.get("verified"):
                    raise _bad("RV_UNVERIFIED_REF", f"{side} point {number}: the quote from {ref['doc_id']} no longer matches its locked document")
                lines.append(f"{side.capitalize()} point {number}: {ref['doc_id']} characters {found['char_offset']} to {found['end_offset']}: \"{ref['quote']}\"")
    return lines


def build_case_binder(db_path: str, case_id: str, issue_id: str, settings: dict, at: str) -> dict:
    """Return the whole case as one checked bundle of text parts with a manifest and a fingerprint.

    Inputs: a database path, a matter id, an issue id, settings {} or {"redact": bool} and a time with an offset.
    The parts, in order: Matter, Timeline, Exhibit index, Point-by-point response, Issue table, Quote receipts,
    Service and Lawyer brief. With redact, the parts except Quote receipts have email addresses, phone numbers and
    postal codes replaced by [REDACTED]. A binder is never built with a quote that no longer matches.
    Outputs: {"binder_id", "parts": [{"part", "text"}], "manifest": [{"part", "sha256", "line_count"}],
    "binder_sha256", "redactions": {part: count}, "file_name", "notice"}. Nothing is written to a file.
    Errors: RV_BAD_SETTINGS; RV_UNKNOWN_ISSUE; RV_NO_EXHIBIT_BOOK; RV_UNVERIFIED_REF; RV_BAD_TIME; RV_UNKNOWN_MATTER.
    """
    _check_time(at)
    if not isinstance(settings, dict) or set(settings) - {"redact"} or not isinstance(settings.get("redact", False), bool):
        raise _bad("RV_BAD_SETTINGS", "settings is {} or {\"redact\": true or false}")
    redact = settings.get("redact", False)
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        _, table = _newest_issue(conn, matter[0], issue_id)
        book_row = conn.execute("SELECT book_json FROM rv_exhibit_books WHERE case_id = ? AND issue_id = ? ORDER BY book_id DESC LIMIT 1",
                                (matter[0], issue_id)).fetchone()
        if book_row is None:
            raise _bad("RV_NO_EXHIBIT_BOOK", "build the exhibit book for this issue first")
        receipts = _receipts(db_path, table)
        events = conn.execute("SELECT event_date, filing_type, title FROM docket_events WHERE case_id = ? ORDER BY event_date, id", (matter[0],)).fetchall()
        draft_row = conn.execute("SELECT draft_json FROM response_drafts WHERE case_id = ? ORDER BY draft_number DESC LIMIT 1", (matter[0],)).fetchone()
    book = json.loads(book_row[0])
    proofs = route.list_service_proofs(db_path, matter[0])["proofs"]
    brief = core.export_lawyer_triage_brief(db_path, matter[0], "BEGINNER")["text"]
    index_lines = [f"Exhibit {e['stamp']} (Page {e['page_range']}): {e['title']} ({e['exhibit_id']}, SHA-256 {e['sha256']})" for e in book["exhibits"]]
    table_lines = [f"Row {r['row']}: Claimant: {r['claimant']['text'] if r['claimant'] else '-'} | Respondent: {r['respondent']['text'] if r['respondent'] else '-'}"
                   for r in _pair_rows(table["claimant_points"], table["respondent_points"])]
    service_lines = [f"{p['proof']['step_id']}: {p['proof']['method']} on {p['proof']['served_on']} by {p['proof']['served_by']} to the {p['proof']['recipient_role']}"
                     for p in proofs]
    texts = [
        ("Matter", "\n".join([f"Matter: {matter[0]}", f"Title: {matter[1]}", f"Jurisdiction: {matter[2]}", f"Court level: {matter[3]}", f"Role: {matter[4]}"])),
        ("Timeline", "\n".join(f"{d}: {t}: {title}" for d, t, title in events) or "No docket events recorded."),
        ("Exhibit index", "\n".join(index_lines) or "No exhibits."),
        ("Point-by-point response", json.loads(draft_row[0])["text"].rstrip("\n") if draft_row else "No response drafted."),
        ("Issue table", f"{table['title']}\n" + "\n".join(table_lines)),
        ("Quote receipts", "\n".join(receipts) or "No quotes in the issue table."),
        ("Service", "\n".join(service_lines) or "No service recorded."),
        ("Lawyer brief", brief.rstrip("\n")),
    ]
    parts, manifest, redactions = [], [], {}
    for name, text in texts:
        if redact and name != "Quote receipts":
            text, redactions[name] = _redact(text)
        parts.append({"part": name, "text": text})
        manifest.append({"part": name, "sha256": _sha(text), "line_count": len(text.split("\n"))})
    binder_sha = _sha(_canonical(manifest))
    with closing(_open(db_path)) as conn:
        cursor = conn.execute("INSERT INTO rv_binders (case_id, manifest_json, binder_sha256, redacted, at) VALUES (?, ?, ?, ?, ?)",
                              (matter[0], _canonical(manifest), binder_sha, 1 if redact else 0, at))
        conn.commit()
        binder_id = cursor.lastrowid
    return {"binder_id": binder_id, "parts": parts, "manifest": manifest, "binder_sha256": binder_sha, "redactions": redactions,
            "file_name": f"{matter[0]}-binder.txt", "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- UI-5-05

def _check_mark(conn, db_path: str, case_id: str, mark: object) -> dict:
    """Check an importance mark. Inputs: a connection, a database path, a matter and the mark. Outputs: the mark. Errors: RV_BAD_MARK."""
    if not _exact(mark, {"importance", "finished", "refers_to", "passage"}):
        raise _bad("RV_BAD_MARK", "a mark is exactly importance, finished, refers_to and passage")
    if mark["importance"] not in IMPORTANCE_LEVELS or not isinstance(mark["finished"], bool):
        raise _bad("RV_BAD_MARK", "importance is HIGH, NORMAL or LOW and finished is true or false")
    refers = mark["refers_to"]
    locked = _locked_ids(conn, case_id)
    if not isinstance(refers, list) or len(refers) > 10 or not all(isinstance(r, str) for r in refers) or len(set(refers)) != len(refers):
        raise _bad("RV_BAD_MARK", "refers_to is 0 to 10 different document ids")
    if not set(refers) <= locked:
        raise _bad("RV_BAD_MARK", "refers_to may only name documents locked for this matter")
    passage = mark["passage"]
    if passage is not None:
        if not _exact(passage, {"doc_id", "quote"}) or not isinstance(passage["doc_id"], str) or not _is_text(passage["quote"], 1, 600) \
                or passage["doc_id"] not in locked:
            raise _bad("RV_BAD_MARK", "a passage is null or exactly doc_id (locked here) and quote (1 to 600 characters)")
        try:
            found = sources.verify_quote_in_locked_document(db_path, passage["doc_id"], passage["quote"])
        except ValueError:
            found = None
        if not found or not found.get("verified"):
            raise _bad("RV_BAD_MARK", "the passage was not found word for word in its document")
    return mark


def record_importance(db_path: str, case_id: str, doc_id: str, mark: dict, at: str) -> dict:
    """Keep what the person says about a document: how important it is, whether it is finished and what it refers to (add-only).

    Inputs: a database path, a matter id, a document locked for it, a mark exactly {"importance" (HIGH, NORMAL or LOW),
    "finished" (bool), "refers_to" (0 to 10 locked documents), "passage" (None, or {"doc_id", "quote"} of at most 600
    characters found word for word)} and a time with an offset. The newest mark of a document is current.
    Outputs: {"mark_id", "doc_id", "mark"}.
    Errors: RV_BAD_MARK; RV_BAD_TIME; RV_UNKNOWN_MATTER.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        if not isinstance(doc_id, str) or doc_id not in _locked_ids(conn, matter[0]):
            raise _bad("RV_BAD_MARK", "the document must be locked for this matter")
        checked = _check_mark(conn, db_path, matter[0], mark)
        cursor = conn.execute("INSERT INTO rv_importance (case_id, doc_id, mark_json, at) VALUES (?, ?, ?, ?)",
                              (matter[0], doc_id, _canonical(checked), at))
        conn.commit()
    return {"mark_id": cursor.lastrowid, "doc_id": doc_id, "mark": checked}


def _tokens(text: str) -> int:
    """Estimate tokens as characters divided by four, rounded up. Inputs: text. Outputs: a whole number. Errors: none."""
    return -(-len(text) // 4)


def _scope_settings(settings: object) -> tuple:
    """Inputs: settings. Outputs: (model tokens, basis points). Errors: RV_BAD_SETTINGS."""
    if not isinstance(settings, dict) or set(settings) - {"model_total_tokens", "full_read_basis_points"}:
        raise _bad("RV_BAD_SETTINGS", "settings is {} or has model_total_tokens and full_read_basis_points")
    total = settings.get("model_total_tokens", DEFAULT_MODEL_TOKENS)
    points = settings.get("full_read_basis_points", DEFAULT_BASIS_POINTS)
    if not _whole(total) or total < 1000 or not _whole(points) or not 1 <= points <= 5000:
        raise _bad("RV_BAD_SETTINGS", "model_total_tokens is a whole number of at least 1,000 and full_read_basis_points 1 to 5,000")
    return total, points


def _newest_marks(conn, case_id: str) -> dict:
    """Inputs: a connection and a matter. Outputs: {doc id: newest parsed mark}. Errors: none."""
    marks: dict = {}
    for doc_id, mark_json in conn.execute("SELECT doc_id, mark_json FROM rv_importance WHERE case_id = ? ORDER BY row_id", (case_id,)):
        marks[doc_id] = json.loads(mark_json)
    return marks


def _linked_docs(conn, case_id: str, focus: str, locked: set) -> list:
    """Find documents linked to a focus document in the evidence map, read only. Inputs: a connection, a matter, a focus document and the locked ids. Outputs: doc ids. Errors: none."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'evidence_map_links'").fetchone() is None:
        return []
    found = []
    for from_doc, to_ref in conn.execute("SELECT from_doc_id, to_ref FROM evidence_map_links WHERE matter_id = ? AND (from_doc_id = ? OR to_ref = ?) ORDER BY id",
                                         (case_id, focus, focus)):
        other = to_ref if from_doc == focus else from_doc
        if other in locked and other != focus:
            found.append(other)
    return found


def decide_reading_scope(db_path: str, case_id: str, focus_doc_ids: list, settings: dict) -> dict:
    """Work out how much an AI helper should read, by itself and by plain arithmetic.

    Inputs: a database path, a matter id, 1 to 10 focus documents locked for it and settings {} or
    {"model_total_tokens" (at least 1,000; default 1,000,000), "full_read_basis_points" (1 to 5,000; default 300)}. The
    limit is model_total_tokens times full_read_basis_points divided by 10,000, rounded down. Tokens are characters
    divided by four, rounded up, over every locked document, every thread note and every passage.
    At or under the limit: READ_ALL. Over it: READ_LINKED, filling to the limit in this order: the focus documents, the
    documents they refer to, the documents linked to them in the evidence map, every HIGH document and every passage.
    Documents marked finished are left out unless they are focus documents. The thread notes are read first.
    Outputs: {"decision", "limit_tokens", "total_tokens", "read": [{"doc_id", "why"}], "left_out": [{"doc_id", "why"}],
    "line", "ai_used": False}.
    Errors: RV_BAD_SETTINGS; RV_BAD_FOCUS; RV_UNKNOWN_MATTER.
    """
    model_tokens, points = _scope_settings(settings)
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        if not isinstance(focus_doc_ids, list) or not 1 <= len(focus_doc_ids) <= 10 or not all(isinstance(i, str) for i in focus_doc_ids) \
                or len(set(focus_doc_ids)) != len(focus_doc_ids) or not set(focus_doc_ids) <= _locked_ids(conn, matter[0]):
            raise _bad("RV_BAD_FOCUS", "the focus is 1 to 10 different documents locked for this matter")
        docs = {row[0]: row[1] for row in conn.execute("SELECT doc_id, raw_text FROM source_documents WHERE case_id = ? ORDER BY doc_id", (matter[0],))}
        notes = [row[0] for row in conn.execute("SELECT text FROM ui_thread_notes WHERE case_id = ?", (matter[0],))] \
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ui_thread_notes'").fetchone() else []
        marks = _newest_marks(conn, matter[0])
        linked = {focus: _linked_docs(conn, matter[0], focus, set(docs)) for focus in focus_doc_ids}
    cost = {doc_id: _tokens(text) for doc_id, text in docs.items()}
    passages = [(doc_id, m["passage"]["doc_id"], _tokens(m["passage"]["quote"])) for doc_id, m in marks.items() if m["passage"]]
    notes_tokens = sum(_tokens(note) for note in notes)
    total = sum(cost.values()) + notes_tokens + sum(p[2] for p in passages)
    limit = model_tokens * points // 10_000
    if total <= limit:
        read = [{"doc_id": doc_id, "why": "the whole case fits under the limit"} for doc_id in docs]
        return {"decision": "READ_ALL", "limit_tokens": limit, "total_tokens": total, "read": read, "left_out": [],
                "line": f"The case is {total:,} tokens, within the {limit:,} limit, so read everything.", "ai_used": False}
    wanted: list = []
    for focus in focus_doc_ids:
        wanted.append((focus, "focus document"))
    for focus in focus_doc_ids:
        for other in (marks.get(focus) or {"refers_to": []})["refers_to"]:
            wanted.append((other, f"{focus} refers to it"))
    for focus in focus_doc_ids:
        for other in linked[focus]:
            wanted.append((other, f"linked to {focus} in the evidence map"))
    for doc_id, mark in marks.items():
        if mark["importance"] == "HIGH" and doc_id in docs:
            wanted.append((doc_id, "marked HIGH"))
    read, left_out, seen = [], [], set()
    budget = limit - notes_tokens
    for doc_id, why in wanted:
        if doc_id in seen or doc_id not in docs:
            continue
        seen.add(doc_id)
        if marks.get(doc_id, {}).get("finished") and doc_id not in focus_doc_ids:
            left_out.append({"doc_id": doc_id, "why": "marked finished"})
        elif cost[doc_id] <= budget:
            budget -= cost[doc_id]
            read.append({"doc_id": doc_id, "why": why})
        else:
            left_out.append({"doc_id": doc_id, "why": "over the limit"})
    for from_doc, doc_id, tokens in passages:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        if tokens <= budget:
            budget -= tokens
            read.append({"doc_id": doc_id, "why": f"marked passage (from {from_doc})"})
        else:
            left_out.append({"doc_id": doc_id, "why": "over the limit"})
    left_out += [{"doc_id": doc_id, "why": "marked finished" if marks.get(doc_id, {}).get("finished") else "not linked to the focus documents"}
                 for doc_id in docs if doc_id not in seen]
    count = len(read)
    line = f"The case is {total:,} tokens, over the {limit:,} limit, so read the {count} linked documents and the notes first."
    return {"decision": "READ_LINKED", "limit_tokens": limit, "total_tokens": total, "read": read, "left_out": left_out,
            "line": line, "ai_used": False}


def list_review_documents(db_path: str, case_id: str) -> dict:
    """List a matter's locked documents with the newest mark of each, for the cross-document linker.

    Inputs: a database path and a registered matter id.
    Outputs: {"documents": [{"doc_id", "title", "mark"}]} where mark is None until the person sets one.
    Errors: RV_UNKNOWN_MATTER.
    """
    with closing(_open(db_path)) as conn:
        matter = _matter(conn, case_id)
        marks = _newest_marks(conn, matter[0])
        rows = conn.execute("SELECT doc_id, title FROM source_documents WHERE case_id = ? ORDER BY doc_id", (matter[0],)).fetchall()
    return {"documents": [{"doc_id": doc_id, "title": title, "mark": marks.get(doc_id)} for doc_id, title in rows]}


# ---------------------------------------------------------------- screen

def _reply(status: int, body: object) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, "body": data}


def _keys_of(source: object, keys: tuple, what: str) -> dict:
    """Inputs: a query or body, the exact keys and a word for the message. Outputs: it. Errors: ValueError for a missing or extra key."""
    if not isinstance(source, dict) or set(source) != set(keys):
        raise ValueError(f"the request needs exactly these {what} keys: " + ", ".join(keys))
    return source


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/review/.

    Inputs: the config (db_path) and a request {"method", "path" (after /api/legal/review), "query", "body"}:
    POST lawyer, POST issue, POST exhibits, POST binder, POST importance and POST scope, and GET documents?case_id=
    (the documents the linker lists). A body holds the other parameters of the function the address calls; the database
    path comes from the config.
    Outputs: {"http_status", "headers", "body"}; 400 for a ValueError, 404 for an unknown path, 405 for a wrong method.
    Errors: none raised for bad input.
    """
    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    gets, posts = ("/documents",), ("/lawyer", "/issue", "/exhibits", "/binder", "/importance", "/scope")
    if path not in gets and path not in posts:
        return _reply(404, {"status": "NOT_FOUND", "reason": "no such review address"})
    if not (method == "GET" and path in gets or method == "POST" and path in posts):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + str(method)})
    try:
        if path == "/documents":
            result = list_review_documents(db, _keys_of(request.get("query") or {}, ("case_id",), "query")["case_id"])
        else:
            body = request.get("body")
            if path == "/lawyer":
                body = _keys_of(body, ("case_id", "questionnaire", "level"), "body")
                result = build_lawyer_review(db, body["case_id"], body["questionnaire"], body["level"])
            elif path == "/issue":
                body = _keys_of(body, ("case_id", "table", "at"), "body")
                result = record_issue_table(db, body["case_id"], body["table"], body["at"])
            elif path == "/exhibits":
                body = _keys_of(body, ("case_id", "issue_id", "exhibits", "settings", "at"), "body")
                result = build_exhibit_book(db, body["case_id"], body["issue_id"], body["exhibits"], body["settings"], body["at"])
            elif path == "/binder":
                body = _keys_of(body, ("case_id", "issue_id", "settings", "at"), "body")
                result = build_case_binder(db, body["case_id"], body["issue_id"], body["settings"], body["at"])
            elif path == "/importance":
                body = _keys_of(body, ("case_id", "doc_id", "mark", "at"), "body")
                result = record_importance(db, body["case_id"], body["doc_id"], body["mark"], body["at"])
            else:
                body = _keys_of(body, ("case_id", "focus_doc_ids", "settings"), "body")
                result = decide_reading_scope(db, body["case_id"], body["focus_doc_ids"], body["settings"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)
