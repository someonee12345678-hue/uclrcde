"""UCLRCDE core: the Canadian legal research engine's own standalone library.

A separate project from APCCS (Constitution Amendment 1): this module never
imports APCCS code. Python 3.11+ standard library only. It runs locally with
no AI and no internet.

Everything this engine produces is procedural legal information, not legal
advice. It never invents a law, rule, case or citation: it only reports what
is stored and verified in its own SQLite database.

Batch 29 (instructions 141-145), Canary: T = W -> compass
- 141 init_uclrcde_db_and_register_matter
- 142 add_and_list_legal_docket_events
- 143 draft_point_by_point_response
- 144 export_lawyer_triage_brief
- 145 ingest_and_lock_legal_source_document
       (with find_literal_in_locked_document and search_locked_documents)
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

LEGAL_INFORMATION_NOTICE = (
    "Notice: this is procedural legal information, not legal advice. "
    "Check every step and deadline against the court's own rules, "
    "and speak to a lawyer, duty counsel or legal aid where you can."
)

SUPPORTED_JURISDICTIONS = frozenset(
    {"BC", "AB", "SK", "MB", "ON", "QC", "NB", "NS", "PE", "NL", "YT", "NT", "NU", "FEDERAL"}
)
SUPPORTED_FILING_ROLES = frozenset(
    {"APPLICANT", "RESPONDENT", "PLAINTIFF", "DEFENDANT", "APPELLANT", "CLAIMANT", "PETITIONER"}
)

_DENIED_AUTHORIZER_ACTIONS = frozenset(
    {sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_DROP_TEMP_TABLE, sqlite3.SQLITE_ALTER_TABLE}
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matters (
    matter_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    court_level TEXT NOT NULL,
    filing_role TEXT NOT NULL,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS docket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES matters(matter_id),
    event_date TEXT NOT NULL,
    filing_type TEXT NOT NULL,
    title TEXT NOT NULL,
    quote_ref TEXT NOT NULL,
    entry_sha256 TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS response_drafts (
    case_id TEXT NOT NULL REFERENCES matters(matter_id),
    draft_number INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    draft_json TEXT NOT NULL,
    draft_sha256 TEXT NOT NULL,
    PRIMARY KEY (case_id, draft_number)
);
CREATE TABLE IF NOT EXISTS source_documents (
    doc_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES matters(matter_id),
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    locked_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS source_documents_fts USING fts5(doc_id UNINDEXED, case_id UNINDEXED, body);
"""


def _uclrcde_authorizer(action, arg1, arg2, db_name, trigger):
    """SQLite authorizer: deny dropping or altering tables, allow everything else."""
    if action in _DENIED_AUTHORIZER_ACTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _require_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def open_uclrcde_db(db_path) -> sqlite3.Connection:
    """Open (and create if needed) the standalone UCLRCDE database.

    WAL mode, foreign keys on, and the authorizer that denies dropping or
    altering tables installed after the schema exists.
    """
    if db_path is None or not str(db_path).strip():
        raise ValueError("db_path must be a non-empty path")
    path = Path(db_path)
    if path.exists() and path.is_dir():
        raise ValueError("db_path points to a folder, not a database file")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(f"could not switch database to WAL mode (got {mode!r})")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(_SCHEMA)
        conn.set_authorizer(_uclrcde_authorizer)
    except Exception:
        conn.close()
        raise
    return conn


def _require_matter(conn: sqlite3.Connection, case_id) -> dict:
    case_id = _require_text(case_id, "case_id")
    row = conn.execute(
        "SELECT matter_id, title, jurisdiction, court_level, filing_role, registered_at FROM matters WHERE matter_id = ?",
        (case_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"case_id {case_id!r} is not a registered matter")
    keys = ("matter_id", "title", "jurisdiction", "court_level", "filing_role", "registered_at")
    return dict(zip(keys, row))


# INST-0141: UCLRCDE_STANDALONE_DB_AND_MATTER_REGISTRY
def init_uclrcde_db_and_register_matter(db_path, matter_id, title, jurisdiction, court_level, filing_role):
    """Initialise the standalone database and register one legal matter.

    Rejects empty IDs, unsupported jurisdictions or filing roles, and any
    attempt to register a matter ID that already exists (no overwrites).
    """
    matter_id = _require_text(matter_id, "matter_id")
    title = _require_text(title, "title")
    court_level = _require_text(court_level, "court_level")
    jurisdiction = _require_text(jurisdiction, "jurisdiction").upper()
    filing_role = _require_text(filing_role, "filing_role").upper()
    if jurisdiction not in SUPPORTED_JURISDICTIONS:
        raise ValueError(f"unsupported jurisdiction {jurisdiction!r}")
    if filing_role not in SUPPORTED_FILING_ROLES:
        raise ValueError(f"unsupported filing role {filing_role!r}")
    conn = open_uclrcde_db(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        exists = conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (matter_id,)).fetchone()
        if exists:
            raise ValueError(f"matter {matter_id!r} is already registered; it will not be overwritten")
        registered_at = _now()
        with conn:
            conn.execute(
                "INSERT INTO matters (matter_id, title, jurisdiction, court_level, filing_role, registered_at) VALUES (?, ?, ?, ?, ?, ?)",
                (matter_id, title, jurisdiction, court_level, filing_role, registered_at),
            )
    finally:
        conn.close()
    return {
        "matter_id": matter_id,
        "title": title,
        "jurisdiction": jurisdiction,
        "court_level": court_level,
        "filing_role": filing_role,
        "registered_at": registered_at,
        "journal_mode": str(mode).lower(),
        "denied_actions": ["SQLITE_DROP_TABLE", "SQLITE_DROP_TEMP_TABLE", "SQLITE_ALTER_TABLE"],
    }


def _parse_iso_date(value, field: str = "event_date") -> date:
    if not isinstance(value, str) or not _ISO_DATE.match(value):
        raise ValueError(f"{field} must be a date written YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} {value!r} is not a real calendar date") from exc


def _docket_timeline(conn: sqlite3.Connection, case_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT event_date, filing_type, title, quote_ref, entry_sha256 FROM docket_events "
        "WHERE case_id = ? ORDER BY event_date, id",
        (case_id,),
    ).fetchall()
    return [
        {"event_date": r[0], "filing_type": r[1], "title": r[2], "quote_ref": r[3], "entry_sha256": r[4]}
        for r in rows
    ]


# INST-0142: UCLRCDE_CASE_DOCKET_AND_TIMELINE
def add_and_list_legal_docket_events(db_path, case_id, event_date, filing_type, title, quote_ref):
    """Store one docket event and return the case's date-ordered timeline.

    Identical entries are deduplicated by their SHA-256. Malformed dates,
    unregistered case IDs and empty titles are rejected.
    """
    event_day = _parse_iso_date(event_date)
    title = _require_text(title, "title")
    filing_type = _require_text(filing_type, "filing_type")
    if quote_ref is None:
        quote_ref = ""
    if not isinstance(quote_ref, str):
        raise ValueError("quote_ref must be a string or None")
    quote_ref = quote_ref.strip()
    conn = open_uclrcde_db(db_path)
    try:
        case_id = _require_matter(conn, case_id)["matter_id"]
        canonical = json.dumps(
            [case_id, event_day.isoformat(), filing_type, title, quote_ref], ensure_ascii=False, separators=(",", ":")
        )
        entry_sha = _sha256_text(canonical)
        with conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO docket_events (case_id, event_date, filing_type, title, quote_ref, entry_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, event_day.isoformat(), filing_type, title, quote_ref, entry_sha),
            )
        added = cursor.rowcount == 1
        timeline = _docket_timeline(conn, case_id)
    finally:
        conn.close()
    return {"case_id": case_id, "added": added, "entry_sha256": entry_sha, "timeline": timeline}


def _exhibit_label(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA, 27 -> AB, like spreadsheet columns."""
    if not isinstance(index, int) or index < 0:
        raise ValueError("exhibit index must be a non-negative integer")
    letters = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


# INST-0143: UCLRCDE_EXHIBIT_STAMP_AND_RESPONSE_DRAFTER
def draft_point_by_point_response(db_path, case_id, claim_points_list, responses_list, exhibits_list):
    """Pair each opposing claim paragraph with a response and stamp exhibits.

    `claim_points_list` and `responses_list` are equal-length lists of
    non-empty strings (point 1 answers claim 1, and so on). Each item of
    `exhibits_list` is a dict with `exhibit_id`, `title`, `pages` (a whole
    number above zero) and `linked_point` (the 1-based claim point it
    supports). Exhibits are stamped Exhibit A, B, C... in the order given,
    with running page ranges Page 1 to N. The draft is stored in SQLite.
    """
    if not isinstance(claim_points_list, list) or not isinstance(responses_list, list):
        raise ValueError("claim_points_list and responses_list must be lists")
    if not claim_points_list:
        raise ValueError("at least one claim point is required")
    if len(claim_points_list) != len(responses_list):
        raise ValueError("every claim point needs exactly one response (the lists differ in length)")
    claims = [_require_text(c, f"claim point {i}") for i, c in enumerate(claim_points_list, 1)]
    answers = [_require_text(r, f"response {i}") for i, r in enumerate(responses_list, 1)]
    if exhibits_list is None:
        exhibits_list = []
    if not isinstance(exhibits_list, list):
        raise ValueError("exhibits_list must be a list")

    exhibits = []
    seen_ids = set()
    next_page = 1
    for position, item in enumerate(exhibits_list):
        if not isinstance(item, dict):
            raise ValueError(f"exhibit {position + 1} must be a dict")
        exhibit_id = _require_text(item.get("exhibit_id"), f"exhibit {position + 1} exhibit_id")
        if exhibit_id in seen_ids:
            raise ValueError(f"exhibit_id {exhibit_id!r} is listed twice")
        seen_ids.add(exhibit_id)
        exhibit_title = _require_text(item.get("title"), f"exhibit {exhibit_id} title")
        pages = item.get("pages")
        if isinstance(pages, bool) or not isinstance(pages, int) or pages <= 0:
            raise ValueError(f"exhibit {exhibit_id} must have a whole number of pages above zero")
        linked = item.get("linked_point")
        if isinstance(linked, bool) or not isinstance(linked, int) or not 1 <= linked <= len(claims):
            raise ValueError(f"exhibit {exhibit_id} is not linked to an existing claim point")
        label = _exhibit_label(position)
        start, end = next_page, next_page + pages - 1
        next_page = end + 1
        exhibits.append(
            {
                "label": f"Exhibit {label}",
                "exhibit_id": exhibit_id,
                "title": exhibit_title,
                "pages": pages,
                "page_start": start,
                "page_end": end,
                "stamp": f"Exhibit {label} (Page {start} to {end})",
                "linked_point": linked,
            }
        )

    points = []
    for number, (claim, answer) in enumerate(zip(claims, answers), 1):
        points.append(
            {
                "point": number,
                "claim": claim,
                "response": answer,
                "exhibits": [e["stamp"] for e in exhibits if e["linked_point"] == number],
            }
        )

    conn = open_uclrcde_db(db_path)
    try:
        matter = _require_matter(conn, case_id)
        case_id = matter["matter_id"]
        lines = [f"# Point-by-point response: {matter['title']} ({case_id})", ""]
        for p in points:
            lines.append(f"## Point {p['point']}")
            lines.append(f"Claim: {p['claim']}")
            lines.append(f"Response: {p['response']}")
            if p["exhibits"]:
                lines.append("See " + "; ".join(p["exhibits"]) + ".")
            lines.append("")
        if exhibits:
            lines.append("## Table of exhibits")
            lines += [f"- {e['stamp']}: {e['title']}" for e in exhibits]
            lines.append("")
        lines.append(LEGAL_INFORMATION_NOTICE)
        text = "\n".join(lines) + "\n"
        payload = {"points": points, "exhibits": exhibits, "total_pages": next_page - 1, "text": text}
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with conn:
            current = conn.execute(
                "SELECT COALESCE(MAX(draft_number), 0) FROM response_drafts WHERE case_id = ?", (case_id,)
            ).fetchone()[0]
            draft_number = current + 1
            conn.execute(
                "INSERT INTO response_drafts (case_id, draft_number, created_at, draft_json, draft_sha256) VALUES (?, ?, ?, ?, ?)",
                (case_id, draft_number, _now(), payload_json, _sha256_text(payload_json)),
            )
    finally:
        conn.close()
    return {"case_id": case_id, "draft_number": draft_number, **payload}


_TRIAGE_CHECKLISTS = {
    "BEGINNER": [
        "Write down every date the court or the other side has given you, and keep them in one list.",
        "Find the court's own rules and forms for your type of case before you file anything.",
        "Keep a copy of every paper you file or receive, in date order.",
        "Label your evidence as exhibits (Exhibit A, B, C...) and number the pages.",
        "Answer the other side's points one by one, using only facts you can show with evidence.",
        "Ask duty counsel or legal aid to look at this brief before your next deadline.",
    ],
    "NOVICE": [
        "Confirm each deadline against the governing court rules.",
        "Check service and filing requirements for the next step.",
        "Organise exhibits with page ranges and cross-reference them in the response.",
        "Close the evidence gaps listed above before the next filing.",
        "Get the brief reviewed by duty counsel or a lawyer.",
    ],
    "EXPERT": [
        "Verify deadlines and service against the rules.",
        "Resolve open points and evidence gaps.",
        "Confirm exhibit pagination and citations.",
    ],
}
TRIAGE_BRIEF_MAX_LINES = 60
_TRIAGE_MAX_DOCKET_LINES = 12


# INST-0144: UCLRCDE_ONE_PAGE_LAWYER_TRIAGE_BRIEF
def export_lawyer_triage_brief(db_path, case_id, level="BEGINNER"):
    """Build a one-page brief for handing the case to a lawyer.

    Sections: chronological case summary (the docket), point-by-point
    response digest (the latest stored draft), verified quote citations
    (only docket quote references that name a locked source document of this
    case), open points and evidence gaps, and a procedural checklist for the
    BEGINNER, NOVICE or EXPERT level. Always carries the legal-information
    notice. Rejects unknown cases and invalid levels.
    """
    if not isinstance(level, str) or level.strip().upper() not in _TRIAGE_CHECKLISTS:
        raise ValueError("level must be BEGINNER, NOVICE or EXPERT")
    level = level.strip().upper()
    conn = open_uclrcde_db(db_path)
    try:
        matter = _require_matter(conn, case_id)
        case_id = matter["matter_id"]
        timeline = _docket_timeline(conn, case_id)
        draft_row = conn.execute(
            "SELECT draft_number, draft_json FROM response_drafts WHERE case_id = ? ORDER BY draft_number DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        locked = {
            r[0]: {"title": r[1], "sha256": r[2], "raw_text": r[3]}
            for r in conn.execute(
                "SELECT doc_id, title, sha256, raw_text FROM source_documents WHERE case_id = ? ORDER BY doc_id",
                (case_id,),
            )
        }
    finally:
        conn.close()

    verified, unverified = [], []
    for event in timeline:
        ref = event["quote_ref"]
        if not ref:
            continue
        doc = locked.get(ref)
        if doc is not None and _sha256_text(doc["raw_text"]) == doc["sha256"]:
            verified.append((event, ref, doc))
        else:
            unverified.append((event, ref))

    lines = [
        f"# Lawyer triage brief: {matter['title']}",
        f"Matter {case_id} | {matter['jurisdiction']} | {matter['court_level']} | Role: {matter['filing_role']} | Level: {level}",
        "",
        "## Case timeline",
    ]
    if timeline:
        shown = timeline[-_TRIAGE_MAX_DOCKET_LINES:]
        hidden = len(timeline) - len(shown)
        if hidden:
            lines.append(f"- ({hidden} earlier events not shown)")
        lines += [f"- {e['event_date']}: {e['filing_type']}: {e['title']}" for e in shown]
    else:
        lines.append("- No docket events recorded yet.")

    open_points = []
    if draft_row is not None:
        draft = json.loads(draft_row[1])
        lines += ["", f"## Point-by-point digest (draft {draft_row[0]})"]
        for p in draft["points"][:10]:
            exhibits = f" [{'; '.join(p['exhibits'])}]" if p["exhibits"] else ""
            lines.append(f"- Point {p['point']}: {p['response'][:140]}{exhibits}")
            if not p["exhibits"]:
                open_points.append(f"Point {p['point']} has no supporting exhibit.")
        if len(draft["points"]) > 10:
            lines.append(f"- ({len(draft['points']) - 10} more points in the full draft)")
    else:
        open_points.append("No point-by-point response has been drafted yet.")

    if verified:
        lines += ["", "## Verified quote citations"]
        lines += [
            f"- {e['event_date']} {e['title']}: source {ref} \"{doc['title']}\" (SHA-256 {doc['sha256'][:12]})"
            for e, ref, doc in verified[:8]
        ]
    open_points += [f"Quote reference {ref!r} ({e['event_date']}) is not a verified locked source." for e, ref in unverified]
    if not locked:
        open_points.append("No source documents have been locked for this case.")

    if open_points:
        lines += ["", "## Open points and evidence gaps"]
        lines += [f"- {item}" for item in open_points[:8]]
        if len(open_points) > 8:
            lines.append(f"- ({len(open_points) - 8} more)")

    lines += ["", f"## Procedural checklist ({level})"]
    lines += [f"- [ ] {step}" for step in _TRIAGE_CHECKLISTS[level]]
    lines += ["", LEGAL_INFORMATION_NOTICE]
    if len(lines) > TRIAGE_BRIEF_MAX_LINES:
        raise RuntimeError("triage brief would exceed one page")
    text = "\n".join(lines) + "\n"
    return {
        "case_id": case_id,
        "level": level,
        "text": text,
        "line_count": len(lines),
        "verified_citations": [ref for _, ref, _ in verified],
        "open_points": open_points,
        "notice": LEGAL_INFORMATION_NOTICE,
    }


def _verified_document(conn: sqlite3.Connection, doc_id: str) -> dict:
    row = conn.execute(
        "SELECT doc_id, case_id, title, source_type, raw_text, sha256 FROM source_documents WHERE doc_id = ?",
        (doc_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"doc_id {doc_id!r} is not a locked source document")
    doc = dict(zip(("doc_id", "case_id", "title", "source_type", "raw_text", "sha256"), row))
    if _sha256_text(doc["raw_text"]) != doc["sha256"]:
        raise ValueError(f"locked document {doc_id!r} no longer matches its sealed SHA-256")
    return doc


# INST-0145: UCLRCDE_SOURCE_DOCUMENT_AND_FTS5_LOCKER
def ingest_and_lock_legal_source_document(db_path, case_id, doc_id, title, raw_text, source_type):
    """Seal a source document with SHA-256 and index its text in FTS5.

    Uploading the same text again for the same doc_id is harmless and
    returns `already_locked=True`. Uploading different text under a locked
    doc_id (a tampered re-upload) is rejected, as are empty documents.
    Use `find_literal_in_locked_document` for exact line and character
    lookups and `search_locked_documents` for full-text search.
    """
    doc_id = _require_text(doc_id, "doc_id")
    title = _require_text(title, "title")
    source_type = _require_text(source_type, "source_type").upper()
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("raw_text must be a non-empty document")
    digest = _sha256_text(raw_text)
    conn = open_uclrcde_db(db_path)
    try:
        case_id = _require_matter(conn, case_id)["matter_id"]
        existing = conn.execute("SELECT case_id, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if existing is not None:
            if existing[0] != case_id or existing[1] != digest:
                raise ValueError(f"doc_id {doc_id!r} is already locked with different content; re-upload rejected")
            return {"doc_id": doc_id, "case_id": case_id, "sha256": digest, "already_locked": True}
        with conn:
            conn.execute(
                "INSERT INTO source_documents (doc_id, case_id, title, source_type, raw_text, sha256, locked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (doc_id, case_id, title, source_type, raw_text, digest, _now()),
            )
            conn.execute(
                "INSERT INTO source_documents_fts (doc_id, case_id, body) VALUES (?, ?, ?)", (doc_id, case_id, raw_text)
            )
    finally:
        conn.close()
    return {
        "doc_id": doc_id,
        "case_id": case_id,
        "sha256": digest,
        "already_locked": False,
        "line_count": raw_text.count("\n") + 1,
        "char_count": len(raw_text),
    }


def find_literal_in_locked_document(db_path, doc_id, phrase):
    """Find every exact, case-sensitive occurrence of `phrase` in a locked document.

    Returns a list of {"line", "column", "char_offset", "end_offset"}: line
    and column are 1-based; char_offset is the 0-based offset in the whole
    text and end_offset is one past the last character. Refuses documents
    whose stored text no longer matches the sealed SHA-256.
    """
    doc_id = _require_text(doc_id, "doc_id")
    if not isinstance(phrase, str) or not phrase.strip():
        raise ValueError("phrase must be a non-empty string")
    conn = open_uclrcde_db(db_path)
    try:
        text = _verified_document(conn, doc_id)["raw_text"]
    finally:
        conn.close()
    matches = []
    start = text.find(phrase)
    while start != -1:
        line_start = text.rfind("\n", 0, start) + 1
        matches.append(
            {
                "line": text.count("\n", 0, start) + 1,
                "column": start - line_start + 1,
                "char_offset": start,
                "end_offset": start + len(phrase),
            }
        )
        start = text.find(phrase, start + 1)
    return matches


def search_locked_documents(db_path, case_id, words):
    """Full-text search (SQLite FTS5) over one case's locked documents.

    `words` are matched as a quoted phrase, so search syntax in the input is
    treated as plain text. Returns matching doc_ids in relevance order.
    """
    if not isinstance(words, str) or not words.strip():
        raise ValueError("words must be a non-empty string")
    phrase = '"' + words.strip().replace('"', '""') + '"'
    conn = open_uclrcde_db(db_path)
    try:
        case_id = _require_matter(conn, case_id)["matter_id"]
        rows = conn.execute(
            "SELECT doc_id FROM source_documents_fts WHERE source_documents_fts MATCH ? AND case_id = ? ORDER BY rank",
            (phrase, case_id),
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


# ---------------------------------------------------------------- B25 job 6: the vault connection (apccs #602, steps 6-7)
# Existing bytes above are unchanged. open_uclrcde_db is now the one opener:
# when the file on disk is a SQLCipher vault, it opens through
# uclrcde_vault with the person's passphrase and hands back a connection
# whose SQLCipher errors are translated into the matching sqlite3 errors,
# so the engine's 37 existing `except sqlite3...` catches (13 modules) work
# unchanged on encrypted cases. Plain files open exactly as before. There
# is no silent fallback: an encrypted file with no passphrase, or a wrong
# one, opens nothing and says why in plain words.

_B25_PREV_OPEN_UCLRCDE_DB = open_uclrcde_db
_B25_VAULT_PASSPHRASES: dict = {}

_SQLITE_ERROR_BY_NAME = {
    name: getattr(sqlite3, name) for name in (
        "Error", "InterfaceError", "DatabaseError", "DataError",
        "OperationalError", "IntegrityError", "InternalError",
        "ProgrammingError", "NotSupportedError")
    if isinstance(getattr(sqlite3, name, None), type)
}


def _b25_as_sqlite_error(error):
    """Translate one SQLCipher error into the matching sqlite3 error class.

    Inputs: an exception raised by a SQLCipher connection or cursor.
    Outputs: a sqlite3 error with the same message, or the original error
    when it is not a SQLCipher error. Errors: none."""
    if isinstance(error, sqlite3.Error):
        return error
    module = type(error).__module__ or ""
    if "sqlcipher" not in module and "pysqlcipher" not in module:
        return error
    translated = _SQLITE_ERROR_BY_NAME.get(type(error).__name__)
    if translated is None:
        return error
    return translated(str(error))


def _b25_db_key(db_path) -> str:
    """The registry key for one database path. Inputs: a path. Outputs: its resolved text form."""
    return str(Path(db_path).resolve())


def remember_vault_passphrase(db_path, passphrase) -> None:
    """Hold one database's passphrase in memory only, for this process.

    Inputs: the database path and the passphrase the person typed.
    Outputs: none. The passphrase is never written to disk or logged.
    Errors: ValueError when the passphrase is not a string of 8+ characters."""
    if not isinstance(passphrase, str) or len(passphrase) < 8:
        raise ValueError("The passphrase must be at least 8 characters. Nothing was opened.")
    _B25_VAULT_PASSPHRASES[_b25_db_key(db_path)] = passphrase


def forget_vault_passphrase(db_path) -> None:
    """Drop one database's remembered passphrase (locking the vault). Inputs: the path. Outputs: none."""
    _B25_VAULT_PASSPHRASES.pop(_b25_db_key(db_path), None)


def vault_passphrase_remembered(db_path) -> bool:
    """Inputs: a database path. Outputs: True when this process holds its passphrase."""
    return _b25_db_key(db_path) in _B25_VAULT_PASSPHRASES


def is_encrypted_db_file(db_path) -> bool:
    """Inputs: a database path. Outputs: True when the file exists and does
    not start with the plain SQLite header (a SQLCipher vault). Errors: none."""
    try:
        path = Path(db_path)
        if not path.is_file() or path.stat().st_size == 0:
            return False
        with open(path, "rb") as handle:
            return handle.read(16) != b"SQLite format 3\x00"
    except OSError:
        return False


class _VaultCursor:
    """A SQLCipher cursor that raises sqlite3 errors instead of SQLCipher's own."""

    def __init__(self, raw):
        object.__setattr__(self, "_raw", raw)

    def execute(self, sql, parameters=()):
        try:
            self._raw.execute(sql, parameters)
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None
        return self

    def executemany(self, sql, seq_of_parameters):
        try:
            self._raw.executemany(sql, seq_of_parameters)
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None
        return self

    def executescript(self, sql_script):
        try:
            self._raw.executescript(sql_script)
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None
        return self

    def fetchone(self):
        return self._raw.fetchone()

    def fetchmany(self, size=None):
        return self._raw.fetchmany() if size is None else self._raw.fetchmany(size)

    def fetchall(self):
        return self._raw.fetchall()

    def __iter__(self):
        return iter(self._raw)

    def __next__(self):
        return next(self._raw)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_raw"), name)

    def __setattr__(self, name, value):
        if name == "_raw":
            object.__setattr__(self, name, value)
        else:
            setattr(object.__getattribute__(self, "_raw"), name, value)


class _VaultConnection:
    """A SQLCipher connection that behaves like a sqlite3 connection.

    Every operation translates SQLCipher's error classes into the matching
    sqlite3 ones (apccs #602 step 7), so existing engine code that catches
    sqlite3 errors handles an encrypted case the same way as a plain one."""

    def __init__(self, raw):
        object.__setattr__(self, "_raw", raw)

    def execute(self, sql, parameters=()):
        try:
            return _VaultCursor(self._raw.execute(sql, parameters))
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def executemany(self, sql, seq_of_parameters):
        try:
            return _VaultCursor(self._raw.executemany(sql, seq_of_parameters))
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def executescript(self, sql_script):
        try:
            return _VaultCursor(self._raw.executescript(sql_script))
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def cursor(self):
        return _VaultCursor(self._raw.cursor())

    def commit(self):
        try:
            self._raw.commit()
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def rollback(self):
        try:
            self._raw.rollback()
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def close(self):
        self._raw.close()

    def backup(self, target, *args, **kwargs):
        raw_target = target._raw if isinstance(target, _VaultConnection) else target
        try:
            return self._raw.backup(raw_target, *args, **kwargs)
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None

    def set_authorizer(self, authorizer_callback):
        return self._raw.set_authorizer(authorizer_callback)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        except Exception as error:
            raise _b25_as_sqlite_error(error) from None
        return False

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_raw"), name)

    def __setattr__(self, name, value):
        if name == "_raw":
            object.__setattr__(self, name, value)
        else:
            setattr(object.__getattribute__(self, "_raw"), name, value)


def open_uclrcde_db(db_path, passphrase=None):
    """Open the case database: plain files as before, vaults through SQLCipher.

    Inputs: the database path and, for an encrypted file, the passphrase
    (or one remembered earlier in this process by remember_vault_passphrase).
    Outputs: a connection. For a vault the connection translates SQLCipher
    errors into sqlite3 errors. Errors: ValueError in plain words when an
    encrypted file has no passphrase or the passphrase is wrong; nothing is
    opened then, and there is never a silent fallback to a plain database."""
    if db_path is None or not str(db_path).strip() or Path(db_path).is_dir():
        return _B25_PREV_OPEN_UCLRCDE_DB(db_path)
    if not is_encrypted_db_file(db_path):
        return _B25_PREV_OPEN_UCLRCDE_DB(db_path)
    key = passphrase if passphrase is not None else _B25_VAULT_PASSPHRASES.get(_b25_db_key(db_path))
    if key is None:
        raise ValueError(
            "This case database is encrypted. Type its passphrase to open it. Nothing was opened.")
    import uclrcde_vault as vault

    raw = vault.open_vault(db_path, key)
    conn = _VaultConnection(raw)
    try:
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(f"could not switch database to WAL mode (got {mode!r})")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(_SCHEMA)
        conn.set_authorizer(_uclrcde_authorizer)
    except Exception:
        conn.close()
        raise
    _B25_VAULT_PASSPHRASES[_b25_db_key(db_path)] = key
    return conn
