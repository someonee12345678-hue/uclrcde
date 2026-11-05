"""UCLRCDE Batch LS-F: evidence map, court-ready drawing and the request size limit.

A link joins one locked document of a matter to a point, a document card or a
citation, and carries an exact quote as proof. A link never becomes
VERIFIED_BY_PERSON by itself: a person adds a review row. Every table here is
add-only: no function updates or deletes a row. A link's current status is its
latest review, or UNVERIFIED when it has none. Warnings are worked out when
asked for and are never stored.

Python 3.11+ standard library only. No network. Never imports APCCS code.
Every refusal raises ValueError whose message starts with a code.
"""

from __future__ import annotations

import hashlib
import html
import re
import sqlite3
import textwrap

import uclrcde_core as core
import uclrcde_sources as sources

LINK_TYPES = (
    "cites", "follows", "distinguishes", "overrules", "reverses",
    "applies", "supports_point", "contradicts_point", "exhibit_of",
)
OVERRULING_TYPES = ("overrules", "reverses")
_REQUIRED_LINK_FIELDS = ("matter_id", "from_doc_id", "to_ref", "link_type", "pinpoint", "basis_quote")
_INITIALS = re.compile(r"^[A-Za-z]{1,8}$")

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
_MARGIN = 36
_BOTTOM = 756
_LINE = 14
_WRAP = 78

_SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_map_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    matter_id TEXT NOT NULL,
    from_doc_id TEXT NOT NULL,
    to_ref TEXT NOT NULL,
    link_type TEXT NOT NULL,
    page_num INTEGER,
    pinpoint TEXT NOT NULL,
    basis_quote TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_link_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id TEXT NOT NULL,
    status TEXT NOT NULL,
    checked_by TEXT NOT NULL,
    checked_on TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_request_size_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    matter_id TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    char_count INTEGER NOT NULL,
    max_chars INTEGER NOT NULL,
    status TEXT NOT NULL,
    logged_at TEXT NOT NULL
);
"""


def _refuse(code: str, message: str) -> ValueError:
    return ValueError(f"{code}: {message}")


def _open(db_path) -> sqlite3.Connection:
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _matter(conn: sqlite3.Connection, matter_id, code: str = "INVALID_MATTER_ID") -> str:
    if not _is_text(matter_id):
        raise _refuse(code, "matter_id must be a non-empty string")
    row = conn.execute("SELECT matter_id FROM matters WHERE matter_id = ?", (matter_id.strip(),)).fetchone()
    if row is None:
        raise _refuse(code, f"matter_id {matter_id!r} is not a registered matter")
    return row[0]


def _require_doc_in_matter(conn: sqlite3.Connection, matter_id: str, doc_id: str) -> None:
    row = conn.execute("SELECT case_id FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if row is None or row[0] != matter_id:
        raise _refuse("DOCUMENT_NOT_IN_MATTER", f"doc_id {doc_id!r} is not a locked document of this matter")


def _check_quote(db_path, doc_id: str, quote: str, code: str) -> dict:
    try:
        checked = sources.verify_quote_in_locked_document(db_path, doc_id, quote)
    except ValueError as exc:
        raise _refuse(code, str(exc)) from exc
    if not checked.get("verified"):
        raise _refuse(code, "the quote is not found word for word in the locked document")
    return checked


def _link_id(row_id: int) -> str:
    return f"LINK-{row_id}"


def _row_id(link_id) -> int | None:
    if isinstance(link_id, str) and re.fullmatch(r"LINK-[1-9][0-9]*", link_id):
        return int(link_id[5:])
    return None


_LINK_COLUMNS = "id, matter_id, from_doc_id, to_ref, link_type, page_num, pinpoint, basis_quote, created_at"


def _latest_review(conn: sqlite3.Connection, link_id: str) -> dict | None:
    row = conn.execute(
        "SELECT status, checked_by, checked_on FROM evidence_link_reviews WHERE link_id = ? ORDER BY id DESC LIMIT 1",
        (link_id,),
    ).fetchone()
    if row is None:
        return None
    return {"status": row[0], "checked_by": row[1], "checked_on": row[2]}


def _link_view(conn: sqlite3.Connection, row) -> dict:
    link_id = _link_id(row[0])
    review = _latest_review(conn, link_id)
    view = {
        "link_id": link_id,
        "matter_id": row[1],
        "from_doc_id": row[2],
        "to_ref": row[3],
        "link_type": row[4],
        "page_num": row[5],
        "pinpoint": row[6],
        "basis_quote": row[7],
        "created_at": row[8],
        "link_status": review["status"] if review else "UNVERIFIED",
        "checked_by": review["checked_by"] if review else "",
        "checked_on": review["checked_on"] if review else "",
    }
    return view


def _find_same(conn: sqlite3.Connection, matter_id, from_doc_id, to_ref, link_type, pinpoint, basis_quote):
    return conn.execute(
        f"SELECT {_LINK_COLUMNS} FROM evidence_map_links WHERE matter_id = ? AND from_doc_id = ? "
        "AND to_ref = ? AND link_type = ? AND pinpoint = ? AND basis_quote = ? ORDER BY id LIMIT 1",
        (matter_id, from_doc_id, to_ref, link_type, pinpoint, basis_quote),
    ).fetchone()


# LS-F01
def create_evidence_map_link(db_path, link_dict) -> dict:
    """Store one link with its exact quote proof. It always starts UNVERIFIED."""
    if not isinstance(link_dict, dict):
        raise _refuse("MISSING_LINK_FIELD", "link_dict must be a dict")
    for field in _REQUIRED_LINK_FIELDS:
        if not _is_text(link_dict.get(field)):
            raise _refuse("MISSING_LINK_FIELD", f"{field} is required and must be non-empty text")
    link_type = link_dict["link_type"].strip()
    if link_type not in LINK_TYPES:
        raise _refuse("INVALID_LINK_TYPE", f"link_type must be one of {', '.join(LINK_TYPES)}")
    page_num = link_dict.get("page_num")
    if page_num is not None and (isinstance(page_num, bool) or not isinstance(page_num, int) or page_num < 1):
        raise _refuse("INVALID_PAGE_NUM", "page_num must be None or a whole number of at least 1")
    from_doc_id = link_dict["from_doc_id"].strip()
    to_ref = link_dict["to_ref"].strip()
    pinpoint = link_dict["pinpoint"].strip()
    basis_quote = link_dict["basis_quote"]
    conn = _open(db_path)
    try:
        matter_id = _matter(conn, link_dict["matter_id"], "MATTER_NOT_FOUND")
        _require_doc_in_matter(conn, matter_id, from_doc_id)
        _check_quote(db_path, from_doc_id, basis_quote, "QUOTE_CHECK_FAILED")
        same = _find_same(conn, matter_id, from_doc_id, to_ref, link_type, pinpoint, basis_quote)
        if same is not None:
            out = _link_view(conn, same)
            out["status"] = "ALREADY_LINKED"
            return out
        with conn:
            cursor = conn.execute(
                "INSERT INTO evidence_map_links (matter_id, from_doc_id, to_ref, link_type, page_num, pinpoint, "
                "basis_quote, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (matter_id, from_doc_id, to_ref, link_type, page_num, pinpoint, basis_quote, core._now()),
            )
        row = conn.execute(f"SELECT {_LINK_COLUMNS} FROM evidence_map_links WHERE id = ?", (cursor.lastrowid,)).fetchone()
        out = _link_view(conn, row)
        out["status"] = "UNVERIFIED"
        return out
    finally:
        conn.close()


# LS-F02
def confirm_evidence_map_link(db_path, link_id, reviewer_initials, checked_on) -> dict:
    """A person confirms a link. The link row is never changed: a review row is added."""
    conn = _open(db_path)
    try:
        row_id = _row_id(link_id)
        row = None
        if row_id is not None:
            row = conn.execute(f"SELECT {_LINK_COLUMNS} FROM evidence_map_links WHERE id = ?", (row_id,)).fetchone()
        if row is None:
            raise _refuse("LINK_NOT_FOUND", "no link has that link_id")
        if not _is_text(reviewer_initials):
            raise _refuse("MISSING_INITIALS", "reviewer_initials is required")
        initials = reviewer_initials.strip()
        if not _INITIALS.match(initials):
            raise _refuse("INVALID_INITIALS", "reviewer_initials must be 1 to 8 letters")
        try:
            core._parse_iso_date(checked_on, "checked_on")
        except ValueError as exc:
            raise _refuse("INVALID_ISO_DATE", str(exc)) from exc
        if not _is_text(row[7]):
            raise _refuse("MISSING_BASIS_QUOTE", "this link has no basis quote, so a person cannot confirm it")
        _check_quote(db_path, row[2], row[7], "QUOTE_CHECK_FAILED")
        with conn:
            conn.execute(
                "INSERT INTO evidence_link_reviews (link_id, status, checked_by, checked_on, recorded_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (link_id, "VERIFIED_BY_PERSON", initials, checked_on, core._now()),
            )
        out = _link_view(conn, row)
        out["treatment_label"] = f"treatment checked by {initials} on {checked_on}"
        return out
    finally:
        conn.close()


def _warnings_for_matter(conn: sqlite3.Connection, matter_id: str) -> tuple[dict, list]:
    """Return ({link_id: warning record}, [overruling link views]) worked out now."""
    rows = conn.execute(
        f"SELECT {_LINK_COLUMNS} FROM evidence_map_links WHERE matter_id = ? ORDER BY id", (matter_id,)
    ).fetchall()
    views = [_link_view(conn, r) for r in rows]
    overruling = {}
    for view in views:
        if view["link_type"] in OVERRULING_TYPES:
            overruling.setdefault(view["to_ref"], []).append(view)
    warnings = {}
    for view in views:
        if view["link_type"] in OVERRULING_TYPES or view["to_ref"] not in overruling:
            continue
        causes = overruling[view["to_ref"]]
        warnings[view["link_id"]] = {
            "link_id": view["link_id"],
            "to_ref": view["to_ref"],
            "warning": "OVERRULED_WARNING",
            "overruling_link_ids": [c["link_id"] for c in causes],
            "overruling_link_verified": any(c["link_status"] == "VERIFIED_BY_PERSON" for c in causes),
        }
    return warnings, [c for group in overruling.values() for c in group]


# LS-F03
def seed_citing_links_and_overruled_warning(db_path, matter_id, cited_ref, citing_ids) -> dict:
    """Seed UNVERIFIED `cites` links, then report an overruled warning on every other use."""
    if not _is_text(matter_id) or not _is_text(cited_ref):
        raise _refuse("INVALID_IDENTIFIER", "matter_id and cited_ref must be non-empty text")
    if not isinstance(citing_ids, (list, tuple)) or not all(_is_text(item) for item in citing_ids):
        raise _refuse("INVALID_CITING_LIST", "citing_ids must be a list of non-empty text")
    conn = _open(db_path)
    try:
        matter = _matter(conn, matter_id, "INVALID_IDENTIFIER")
        cited = cited_ref.strip()
        seeded = []
        with conn:
            for item in citing_ids:
                citing = item.strip()
                if _find_same(conn, matter, citing, cited, "cites", "", "") is not None:
                    continue
                cursor = conn.execute(
                    "INSERT INTO evidence_map_links (matter_id, from_doc_id, to_ref, link_type, page_num, pinpoint, "
                    "basis_quote, created_at) VALUES (?, ?, ?, 'cites', NULL, '', '', ?)",
                    (matter, citing, cited, core._now()),
                )
                seeded.append(_link_id(cursor.lastrowid))
        warnings, _ = _warnings_for_matter(conn, matter)
        flagged = [w for w in warnings.values() if w["to_ref"] == cited]
        return {
            "matter_id": matter,
            "cited_ref": cited,
            "seeded_count": len(seeded),
            "seeded_link_ids": seeded,
            "flagged_link_ids": [w["link_id"] for w in flagged],
            "warnings": flagged,
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
    finally:
        conn.close()


def get_link_warnings(db_path, matter_id) -> dict:
    """Worked out when asked for, never stored: every link whose target was overruled or reversed."""
    conn = _open(db_path)
    try:
        matter = _matter(conn, matter_id, "INVALID_IDENTIFIER")
        warnings, _ = _warnings_for_matter(conn, matter)
        return {"matter_id": matter, "warnings": list(warnings.values())}
    finally:
        conn.close()


def _link_number(view: dict) -> int:
    return int(view["link_id"][5:])


# LS-F04
def render_court_ready_evidence_svg(db_path, matter_id, events_list) -> dict:
    """Draw a one-page timeline and evidence map from checked data only."""
    if not isinstance(events_list, (list, tuple)):
        raise _refuse("MISSING_EVENT_FIELD", "events_list must be a list of events")
    conn = _open(db_path)
    try:
        matter = _matter(conn, matter_id)
        events = []
        for event in events_list:
            if not isinstance(event, dict):
                raise _refuse("MISSING_EVENT_FIELD", "each event must be a dict")
            if not _is_text(event.get("event_date")) or not _is_text(event.get("label")):
                raise _refuse("MISSING_EVENT_FIELD", "each event needs event_date and label")
            if not _is_text(event.get("doc_id")):
                raise _refuse("MISSING_SOURCE_TRACE", "each event needs the doc_id it comes from")
            try:
                core._parse_iso_date(event["event_date"], "event_date")
            except ValueError as exc:
                raise _refuse("INVALID_ISO_DATE", str(exc)) from exc
            doc_id = event["doc_id"].strip()
            _require_doc_in_matter(conn, matter, doc_id)
            checked = _check_quote(db_path, doc_id, event["label"], "LABEL_QUOTE_CHECK_FAILED")
            events.append({
                "date": event["event_date"], "label": event["label"], "doc_id": doc_id,
                "start": checked["char_offset"], "end": checked["end_offset"],
            })
        events.sort(key=lambda e: (e["date"], e["label"]))
        link_rows = conn.execute(
            f"SELECT {_LINK_COLUMNS} FROM evidence_map_links WHERE matter_id = ?", (matter,)
        ).fetchall()
        links = sorted((_link_view(conn, r) for r in link_rows), key=_link_number)
        for link in links:
            link["start"] = link["end"] = None
            if link["basis_quote"]:
                checked = _check_quote(db_path, link["from_doc_id"], link["basis_quote"], "LABEL_QUOTE_CHECK_FAILED")
                link["start"], link["end"] = checked["char_offset"], checked["end_offset"]
        warnings, _ = _warnings_for_matter(conn, matter)
    finally:
        conn.close()

    parts = []
    y = 40
    parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="14" font-weight="bold">{html.escape("Evidence map and timeline (checked data only)")}</text>')
    y += 18
    parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="9">{html.escape("Matter " + matter)}</text>')
    y += 24
    parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="11" font-weight="bold">Timeline</text>')
    y += _LINE
    if not events:
        parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="10">No events.</text>')
        y += _LINE
    for event in events:
        href = f"uclrcde:doc/{event['doc_id']}?start={event['start']}&end={event['end']}"
        lines = textwrap.wrap(f"{event['date']}  {event['label']}", _WRAP) or [event["date"]]
        body = []
        for i, line in enumerate(lines):
            body.append(f'<text x="{_MARGIN}" y="{y + i * _LINE}" font-size="10">{html.escape(line)}</text>')
        parts.append(
            f'<a href="{html.escape(href)}" data-doc-id="{html.escape(event["doc_id"])}" '
            f'data-start="{event["start"]}" data-end="{event["end"]}">' + "".join(body) + "</a>"
        )
        y += _LINE * len(lines)
    y += 10
    parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="11" font-weight="bold">Evidence map</text>')
    y += _LINE
    if not links:
        parts.append(f'<text x="{_MARGIN}" y="{y}" font-size="10">No links.</text>')
        y += _LINE
    for link in links:
        verified = link["link_status"] == "VERIFIED_BY_PERSON"
        text = f"{link['link_id']}  {link['from_doc_id']}  {link['link_type']}  {link['to_ref']}"
        if link["pinpoint"]:
            text += f"  at {link['pinpoint']}"
        if link["page_num"] is not None:
            text += f"  p. {link['page_num']}"
        text += (f"  [treatment checked by {link['checked_by']} on {link['checked_on']}]" if verified else "  [UNVERIFIED]")
        if link["link_id"] in warnings:
            text += "  [OVERRULED_WARNING]"
        if link["start"] is not None:
            href = f"uclrcde:doc/{link['from_doc_id']}?start={link['start']}&end={link['end']}"
            trace = f'data-start="{link["start"]}" data-end="{link["end"]}"'
        else:
            href = f"uclrcde:doc/{link['from_doc_id']}"
            trace = ""
        lines = textwrap.wrap(text, _WRAP)
        dash = "" if verified else ' stroke-dasharray="4 3"'
        body = [f'<line x1="{_MARGIN}" y1="{y - 3}" x2="{_MARGIN + 18}" y2="{y - 3}" stroke="black" stroke-width="1"{dash}/>']
        for i, line in enumerate(lines):
            body.append(f'<text x="{_MARGIN + 24}" y="{y + i * _LINE}" font-size="10">{html.escape(line)}</text>')
        parts.append(
            f'<a href="{html.escape(href)}" data-doc-id="{html.escape(link["from_doc_id"])}" {trace}>'.replace(" >", ">")
            + "".join(body) + "</a>"
        )
        y += _LINE * len(lines)
    y += 10
    notice_lines = textwrap.wrap(core.LEGAL_INFORMATION_NOTICE, 100)
    for i, line in enumerate(notice_lines):
        parts.append(f'<text x="{_MARGIN}" y="{y + i * 11}" font-size="8">{html.escape(line)}</text>')
    y += 11 * len(notice_lines)
    if y > _BOTTOM:
        raise _refuse("TOO_MUCH_FOR_ONE_PAGE", "the timeline and evidence map do not fit on one Letter page")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_WIDTH}" height="{PAGE_HEIGHT}" '
        f'viewBox="0 0 {PAGE_WIDTH} {PAGE_HEIGHT}" font-family="sans-serif">\n'
        + "\n".join(parts) + "\n</svg>\n"
    )
    return {"matter_id": matter, "svg": svg, "sha256": hashlib.sha256(svg.encode("utf-8")).hexdigest()}


# LS-F05
def enforce_ai_request_char_limit(db_path, matter_id, evidence_items, max_chars, max_items=8) -> dict:
    """Refuse an AI request that is over its size limit. Never trims. Logs sizes, never text."""
    for name, value in (("max_chars", max_chars), ("max_items", max_items)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise _refuse("INVALID_LIMIT", f"{name} must be a whole number of at least 1")
    if not isinstance(evidence_items, (list, tuple)) or not all(isinstance(i, str) for i in evidence_items):
        raise _refuse("INVALID_EVIDENCE_ITEMS", "evidence_items must be a list of text")
    char_count = sum(len(item) for item in evidence_items)
    item_count = len(evidence_items)
    if char_count > max_chars:
        status = "CHAR_LIMIT_EXCEEDED"
    elif item_count > max_items:
        status = "ITEM_LIMIT_EXCEEDED"
    else:
        status = "OK"
    conn = _open(db_path)
    try:
        matter = _matter(conn, matter_id)
        with conn:
            cursor = conn.execute(
                "INSERT INTO ai_request_size_log (matter_id, item_count, char_count, max_chars, status, logged_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (matter, item_count, char_count, max_chars, status, core._now()),
            )
    finally:
        conn.close()
    if status == "CHAR_LIMIT_EXCEEDED":
        raise _refuse(status, f"the request has {char_count} characters; the limit is {max_chars}")
    if status == "ITEM_LIMIT_EXCEEDED":
        raise _refuse(status, f"the request has {item_count} items; the limit is {max_items}")
    return {
        "status": "OK", "log_id": cursor.lastrowid, "matter_id": matter, "items": evidence_items,
        "item_count": item_count, "char_count": char_count, "max_chars": max_chars, "max_items": max_items,
    }
