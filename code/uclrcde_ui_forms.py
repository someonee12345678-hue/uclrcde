"""The court forms screen: forms built only from prescribed regulation text, filled in, previewed and printed (Batch LS-J).

A form template is plain JSON. Its fixed wording must be found word for word in a locked copy of the
regulation that prescribes it; the person's answers go into the fields. The King's Printer Licence
statement is added once to every printed copy. The Province's own fillable files are never copied:
the screen only shows their page address as text. Nothing is written to a file: the browser saves
the text the server returns. Information only; this is not legal advice.

Inputs: a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with an FM_ code.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources

SCREEN_ID = "forms"
COURTS = ("BC_SUPREME", "BC_PROVINCIAL", "OTHER")
ANSWER_KINDS = ("TEXT", "DATE", "LIST")
SOURCE_HOSTS = ("www.bclaws.gov.bc.ca", "free.bcpublications.ca")
OFFICIAL_PAGE_HOST = "www2.gov.bc.ca"
OFFICIAL_WORDS = ("official version", "official form", "endorsed", "approved by the province")
NOT_REVIEWED_LINE = "NOT CHECKED: no person has reviewed this form template."
PROVINCIAL_LINE = "NOT CHECKED: whether this Provincial Court form is prescribed in its regulation's text."
REPRODUCTION_LINE = ('NOT CHECKED: the BC Laws "Important Information" page and the King\'s Printer Licence disagree '
                     "about reproduction; a one-line question to the Province's Intellectual Property Program would settle it.")
MARGINS_LINE = "NOT CHECKED: margins other than the page-1 blank area; Rule 22-3 as read sets only that area."
OTHER_COURT_LINE = "NOT CHECKED: this court's paper and margin rules."
MISSING_MARK = "________"
HEADING_LABEL = "Style of proceeding (as you entered it)"
WARNING_TEMPLATE = "Field {id}: this reads like a prediction or advice. Courts expect facts. Change it if you can."

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fm_templates (
    row_id INTEGER PRIMARY KEY, form_id TEXT NOT NULL, template_json TEXT NOT NULL,
    template_sha256 TEXT NOT NULL UNIQUE, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fm_filled (
    filled_id INTEGER PRIMARY KEY, form_id TEXT NOT NULL, template_sha256 TEXT NOT NULL, case_id TEXT NOT NULL,
    version INTEGER NOT NULL, answers_json TEXT NOT NULL, complete INTEGER NOT NULL, at TEXT NOT NULL,
    UNIQUE(case_id, form_id, version));
CREATE TABLE IF NOT EXISTS fm_saved_copies (
    copy_id INTEGER PRIMARY KEY, filled_id INTEGER NOT NULL, text_sha256 TEXT NOT NULL, at TEXT NOT NULL);
"""
_TEMPLATE_KEYS = {"form_id", "title", "court", "regulation_name", "form_number", "regulation_doc_id", "source_url",
                  "official_page_url", "written_by", "written_on", "reviewed_by", "parts"}
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FIELD_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_LETTERS = re.compile(r"^[A-Za-z]{1,8}$")


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: an FM_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: lowercase SHA-256 hex of its UTF-8 bytes. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _real_date(value: object) -> bool:
    """Inputs: a value. Outputs: True for a real YYYY-MM-DD date. Errors: none."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _whole(value: object) -> bool:
    """Inputs: a value. Outputs: True for a whole number that is not a bool. Errors: none."""
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: object, low: int, high: int) -> bool:
    """Inputs: a value and length limits. Outputs: True for text within them (not only spaces). Errors: none."""
    return isinstance(value, str) and low <= len(value) <= high and bool(value.strip())


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the same text. Errors: FM_BAD_TIME without an offset."""
    if not isinstance(at, str):
        raise _bad("FM_BAD_TIME", "the time must be text with an offset")
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        raise _bad("FM_BAD_TIME", "the time must be ISO 8601 with an offset") from None
    if moment.tzinfo is None:
        raise _bad("FM_BAD_TIME", "the time needs an offset such as -08:00")
    return at


def _open(db_path: str):
    """Inputs: a database path. Outputs: an open connection with this batch's tables. Errors: ValueError."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _address_ok(value: object, hosts: tuple) -> bool:
    """Inputs: a value and the allowed hosts. Outputs: True for an https address on one of them. Errors: none."""
    if not isinstance(value, str) or len(value) > 300 or not value.isascii() or any(c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname in hosts and port is None and "@" not in parts.netloc


def _all_strings(value: object) -> list:
    """Inputs: a JSON-ready value. Outputs: every text inside it. Errors: none."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _all_strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _all_strings(item)]
    return []


def _check_part(part: object, seen: set) -> None:
    """Inputs: one template part and the field ids seen. Outputs: none. Errors: FM_BAD_TEMPLATE."""
    if not isinstance(part, dict):
        raise _bad("FM_BAD_TEMPLATE", "each part must be an object")
    if part.get("kind") == "PRESCRIBED":
        if set(part) != {"kind", "text"} or not _text(part["text"], 1, 2000):
            raise _bad("FM_BAD_TEMPLATE", "a PRESCRIBED part has exactly kind and text of 1 to 2,000 characters")
        return
    if part.get("kind") != "FIELD" or set(part) != {"kind", "field_id", "label", "answer", "required"}:
        raise _bad("FM_BAD_TEMPLATE", "a part is PRESCRIBED or FIELD with exactly its own keys")
    if not isinstance(part["field_id"], str) or not _FIELD_PATTERN.match(part["field_id"]):
        raise _bad("FM_BAD_TEMPLATE", "a field id is 1 to 40 letters, digits, dots, underscores or hyphens")
    if part["field_id"] in seen:
        raise _bad("FM_BAD_TEMPLATE", f"the field id {part['field_id']} is repeated")
    seen.add(part["field_id"])
    if not _text(part["label"], 1, 200) or part["answer"] not in ANSWER_KINDS or not isinstance(part["required"], bool):
        raise _bad("FM_BAD_TEMPLATE", f"the field {part['field_id']} needs a label, an answer kind and required true or false")


def _check_template(value: object) -> dict:
    """Inputs: a parsed template. Outputs: the same dict. Errors: FM_BAD_TEMPLATE."""
    if not isinstance(value, dict) or set(value) != _TEMPLATE_KEYS:
        raise _bad("FM_BAD_TEMPLATE", "a template is one JSON object with exactly the template keys")
    if not isinstance(value["form_id"], str) or not _ID_PATTERN.match(value["form_id"]):
        raise _bad("FM_BAD_TEMPLATE", "form_id is 1 to 64 letters, digits, dots, underscores or hyphens")
    checks = (("title", 120), ("regulation_name", 160), ("form_number", 20), ("regulation_doc_id", 128))
    for name, high in checks:
        if not _text(value[name], 1, high):
            raise _bad("FM_BAD_TEMPLATE", f"{name} must be text of 1 to {high} characters")
    if value["court"] not in COURTS:
        raise _bad("FM_BAD_TEMPLATE", "court must be BC_SUPREME, BC_PROVINCIAL or OTHER")
    if not _address_ok(value["source_url"], SOURCE_HOSTS):
        raise _bad("FM_BAD_TEMPLATE", "source_url must be https on www.bclaws.gov.bc.ca or free.bcpublications.ca")
    if value["official_page_url"] is not None and not _address_ok(value["official_page_url"], (OFFICIAL_PAGE_HOST,)):
        raise _bad("FM_BAD_TEMPLATE", "official_page_url must be null or https on www2.gov.bc.ca")
    if not isinstance(value["written_by"], str) or not _LETTERS.match(value["written_by"]):
        raise _bad("FM_BAD_TEMPLATE", "written_by is 1 to 8 letters")
    if value["reviewed_by"] is not None and (not isinstance(value["reviewed_by"], str) or not _LETTERS.match(value["reviewed_by"])):
        raise _bad("FM_BAD_TEMPLATE", "reviewed_by is null or 1 to 8 letters")
    if not _real_date(value["written_on"]):
        raise _bad("FM_BAD_TEMPLATE", "written_on must be a real date written YYYY-MM-DD")
    parts = value["parts"]
    if not isinstance(parts, list) or not 1 <= len(parts) <= 200:
        raise _bad("FM_BAD_TEMPLATE", "parts is a list of 1 to 200 parts")
    seen: set = set()
    for part in parts:
        _check_part(part, seen)
    return value


# ---------------------------------------------------------------- LS-J-01

def load_form_template(template_json: str) -> dict:
    """Read a form template from JSON text and check it.

    Inputs: JSON text of one template (form id, title, court, regulation, addresses, authorship and 1 to 200 parts).
    Outputs: {"status": "OK", "template", "template_sha256", "field_ids"}; field ids are in the order of the parts.
    Errors: FM_BAD_TEMPLATE (shape, a repeated field id, an address on another host); FM_CLAIMS_OFFICIAL; FM_NOT_CLERK.
    """
    try:
        value = json.loads(template_json) if isinstance(template_json, str) else None
    except ValueError:
        value = None
    template = _check_template(value)
    for text in _all_strings(template):
        lowered = text.lower()
        if any(word in lowered for word in OFFICIAL_WORDS):
            raise _bad("FM_CLAIMS_OFFICIAL", "no text may claim the form is official, endorsed or approved by the Province")
    fields = [p for p in template["parts"] if p["kind"] == "FIELD"]
    for field in fields:
        if clerk.check_clerk_text(field["label"]).get("status") != "CLERK_SAFE":
            raise _bad("FM_NOT_CLERK", f"the label of field {field['field_id']} reads like advice or a prediction")
    return {"status": "OK", "template": template, "template_sha256": _sha(_canonical(template)),
            "field_ids": [f["field_id"] for f in fields]}


# ---------------------------------------------------------------- LS-J-02

def _licence_lines(template: dict) -> list:
    """Inputs: a template. Outputs: its licence lines in order. Errors: none."""
    lines = [f"Built from the prescribed wording in {template['regulation_name']}, {template['form_number']}, under the "
             "King's Printer Licence – British Columbia. This is not an official version."]
    if template["court"] == "BC_PROVINCIAL":
        lines.append(PROVINCIAL_LINE)
    lines.append(REPRODUCTION_LINE)
    return lines


def _review_line(reviewed_by: object) -> str:
    """Inputs: the reviewer letters or None. Outputs: the review line. Errors: none."""
    return NOT_REVIEWED_LINE if reviewed_by is None else f"Reviewed by {reviewed_by}."


def record_form_template(db_path: str, template_json: str) -> dict:
    """Keep a template, but only when every prescribed text is in the locked regulation word for word.

    Inputs: a database path and template JSON text.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "form_id", "licence_lines", "review_line"}; the newest row of a form is current.
    Errors: FM_UNKNOWN_REGULATION; FM_NOT_PRESCRIBED naming the part number; the errors of load_form_template.
    """
    loaded = load_form_template(template_json)
    template = loaded["template"]
    with closing(_open(db_path)) as conn:
        found = conn.execute("SELECT 1 FROM source_documents WHERE doc_id = ?", (template["regulation_doc_id"],)).fetchone()
        if found is None:
            raise _bad("FM_UNKNOWN_REGULATION", "the regulation text is not locked in this database")
        for number, part in enumerate(template["parts"], start=1):
            if part["kind"] != "PRESCRIBED":
                continue
            try:
                verified = sources.verify_quote_in_locked_document(db_path, template["regulation_doc_id"], part["text"]).get("verified")
            except ValueError:
                verified = False
            if verified is not True:
                raise _bad("FM_NOT_PRESCRIBED", f"part {number} is not found word for word in the locked regulation")
        same = conn.execute("SELECT 1 FROM fm_templates WHERE template_sha256 = ?", (loaded["template_sha256"],)).fetchone()
        if same is None:
            recorded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            conn.execute("INSERT INTO fm_templates (form_id, template_json, template_sha256, recorded_at) VALUES (?, ?, ?, ?)",
                         (template["form_id"], _canonical(template), loaded["template_sha256"], recorded_at))
            conn.commit()
    return {"status": "ALREADY_RECORDED" if same else "RECORDED", "form_id": template["form_id"],
            "licence_lines": _licence_lines(template), "review_line": _review_line(template["reviewed_by"])}


# ---------------------------------------------------------------- LS-J-03

def _current_template(conn, form_id: object) -> dict:
    """Inputs: a connection and a form id. Outputs: the newest template with its sha. Errors: FM_UNKNOWN_FORM."""
    row = None
    if isinstance(form_id, str):
        row = conn.execute("SELECT template_json, template_sha256 FROM fm_templates WHERE form_id = ? ORDER BY row_id DESC LIMIT 1",
                           (form_id,)).fetchone()
    if row is None:
        raise _bad("FM_UNKNOWN_FORM", "no template is recorded for that form")
    return {"template": json.loads(row[0]), "template_sha256": row[1]}


def _clean_answer(field_id: str, kind: str, value: object) -> object:
    """Inputs: a field id, its kind and a value. Outputs: the cleaned value. Errors: FM_BAD_ANSWERS."""
    if kind == "TEXT":
        if _text(value, 1, 4000):
            return value
    elif kind == "DATE":
        if _real_date(value):
            return value
    else:
        lines = value.split("\n") if isinstance(value, str) else value
        if isinstance(lines, list):
            lines = [line for line in lines if not isinstance(line, str) or line.strip()]
            if 1 <= len(lines) <= 30 and all(_text(line, 1, 300) and "\n" not in line for line in lines):
                return list(lines)
    raise _bad("FM_BAD_ANSWERS", f"the answer to {field_id} is not a valid {kind} answer")


def _form_blocks(template: dict, title: str, answers: dict) -> list:
    """Inputs: a template, the matter title and clean answers. Outputs: the fill's blocks in order. Errors: none."""
    blocks = [{"kind": "HEADING", "text": f"{HEADING_LABEL}: {title}"}]
    for part in template["parts"]:
        if part["kind"] == "PRESCRIBED":
            blocks.append({"kind": "PRESCRIBED", "text": part["text"]})
            continue
        answer = answers.get(part["field_id"])
        shown = MISSING_MARK if answer is None else "\n".join(answer) if isinstance(answer, list) else answer
        blocks.append({"kind": "FIELD", "text": f"{part['label']}: {shown}"})
    return blocks


def fill_form(db_path: str, form_id: str, case_id: str, answers: dict, at: str) -> dict:
    """Fill in a form for a matter and keep the fill as a new version.

    Inputs: a database path, a recorded form id, a registered matter id, answers {field id: value} and a time with an offset.
    Outputs: {"filled_id", "version", "complete", "missing", "warnings", "blocks"}; each block is {"kind": "HEADING", "PRESCRIBED" or "FIELD", "text"}.
    Errors: FM_BAD_TIME; FM_UNKNOWN_FORM; FM_UNKNOWN_MATTER; FM_BAD_ANSWERS.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        current = _current_template(conn, form_id)
        matter = None
        if isinstance(case_id, str):
            matter = conn.execute("SELECT title FROM matters WHERE matter_id = ?", (case_id,)).fetchone()
        if matter is None:
            raise _bad("FM_UNKNOWN_MATTER", "that matter is not registered")
        fields = {p["field_id"]: p for p in current["template"]["parts"] if p["kind"] == "FIELD"}
        if not isinstance(answers, dict) or not set(answers) <= set(fields):
            raise _bad("FM_BAD_ANSWERS", "answers must be an object that names only fields of this form")
        clean = {fid: _clean_answer(fid, fields[fid]["answer"], answers[fid]) for fid in fields if fid in answers}
        missing = [fid for fid, field in fields.items() if field["required"] and fid not in clean]
        warnings = []
        for fid, answer in clean.items():
            pieces = answer if isinstance(answer, list) else [answer] if fields[fid]["answer"] == "TEXT" else []
            if any(clerk.check_clerk_text(piece).get("status") != "CLERK_SAFE" for piece in pieces):
                warnings.append(WARNING_TEMPLATE.format(id=fid))
        row = conn.execute("SELECT MAX(version) FROM fm_filled WHERE case_id = ? AND form_id = ?", (case_id, form_id)).fetchone()
        version = (row[0] or 0) + 1
        cursor = conn.execute(
            "INSERT INTO fm_filled (form_id, template_sha256, case_id, version, answers_json, complete, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (form_id, current["template_sha256"], case_id, version, _canonical(clean), 0 if missing else 1, at))
        conn.commit()
        filled_id = cursor.lastrowid
    return {"filled_id": filled_id, "version": version, "complete": not missing, "missing": missing, "warnings": warnings,
            "blocks": _form_blocks(current["template"], matter[0], clean)}


# ---------------------------------------------------------------- LS-J-04

def _fill_row(conn, filled_id: object) -> dict:
    """Inputs: a connection and a fill id. Outputs: the fill with its template and matter title. Errors: FM_UNKNOWN_FILL."""
    row = None
    if _whole(filled_id):
        row = conn.execute("SELECT filled_id, form_id, template_sha256, case_id, version, answers_json, complete "
                           "FROM fm_filled WHERE filled_id = ?", (filled_id,)).fetchone()
    if row is None:
        raise _bad("FM_UNKNOWN_FILL", "no fill has that id")
    stored = conn.execute("SELECT template_json FROM fm_templates WHERE template_sha256 = ?", (row[2],)).fetchone()
    matter = conn.execute("SELECT title FROM matters WHERE matter_id = ?", (row[3],)).fetchone()
    if stored is None or matter is None:
        raise _bad("FM_UNKNOWN_FILL", "the fill's template or matter is missing")
    return {"filled_id": row[0], "form_id": row[1], "case_id": row[3], "version": row[4], "answers": json.loads(row[5]),
            "template": json.loads(stored[0]), "title": matter[0]}


def _print_layout(template: dict) -> tuple:
    """Inputs: a template. Outputs: the print values and the extra NOT CHECKED lines. Errors: none."""
    if template["court"] == "BC_SUPREME":
        return ({"paper": "8.5 x 11 in", "paper_colour": "white or off-white", "first_page_blank_cm": 5, "margins_cm": None},
                [MARGINS_LINE])
    return ({"paper": "8.5 x 11 in", "paper_colour": None, "first_page_blank_cm": None, "margins_cm": None}, [OTHER_COURT_LINE])


def _print_parts(fill: dict) -> tuple:
    """Inputs: a fill. Outputs: the printed blocks and their text. Errors: none."""
    blocks = _form_blocks(fill["template"], fill["title"], fill["answers"])
    blocks.append({"kind": "STATEMENT", "text": oracle.BC_KPL_STATEMENT})
    blocks.append({"kind": "NOTICE", "text": core.LEGAL_INFORMATION_NOTICE})
    return blocks, "\n".join(block["text"] for block in blocks)


def build_form_print(db_path: str, filled_id: int) -> dict:
    """Lay a fill out for printing with the licence statement once. No logo or image is ever added.

    Inputs: a database path and a fill id.
    Outputs: {"blocks", "text", "text_sha256", "print", "licence_lines", "official_page_line", "notice", "review_line"}.
    Errors: FM_UNKNOWN_FILL.
    """
    with closing(_open(db_path)) as conn:
        fill = _fill_row(conn, filled_id)
    template = fill["template"]
    blocks, text = _print_parts(fill)
    layout, extra = _print_layout(template)
    page = template["official_page_url"]
    line = None if page is None else (f"The government's own fillable file is on its court forms page: {page}. "
                                      "Open it there yourself if you want the official file.")
    return {"blocks": blocks, "text": text, "text_sha256": _sha(text), "print": layout,
            "licence_lines": _licence_lines(template) + extra, "official_page_line": line,
            "notice": core.LEGAL_INFORMATION_NOTICE, "review_line": _review_line(template["reviewed_by"])}


# ---------------------------------------------------------------- LS-J-05

def build_form_copy(db_path: str, filled_id: int, at: str) -> dict:
    """Return a fill's print text with a file name, and record a receipt. The browser saves the file.

    Inputs: a database path, a fill id and a time with an offset.
    Outputs: {"file_name", "text", "text_sha256"}.
    Errors: FM_BAD_TIME; FM_UNKNOWN_FILL.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        fill = _fill_row(conn, filled_id)
        text = _print_parts(fill)[1]
        digest = _sha(text)
        conn.execute("INSERT INTO fm_saved_copies (filled_id, text_sha256, at) VALUES (?, ?, ?)", (fill["filled_id"], digest, at))
        conn.commit()
    name = re.sub(r"[^A-Za-z0-9._-]", "-", f"{fill['case_id']}-{fill['form_id']}-v{fill['version']}.txt")
    return {"file_name": name, "text": text, "text_sha256": digest}


def _list_templates(db_path: str) -> dict:
    """Inputs: a database path. Outputs: {"templates": the newest template of each form with its lines}. Errors: none."""
    with closing(_open(db_path)) as conn:
        rows = conn.execute("SELECT template_json, template_sha256 FROM fm_templates WHERE row_id IN "
                            "(SELECT MAX(row_id) FROM fm_templates GROUP BY form_id) ORDER BY form_id").fetchall()
    found = []
    for stored, digest in rows:
        template = json.loads(stored)
        found.append({"form_id": template["form_id"], "title": template["title"], "court": template["court"],
                      "template": template, "template_sha256": digest, "licence_lines": _licence_lines(template),
                      "review_line": _review_line(template["reviewed_by"])})
    return {"templates": found}


def _reply(status: int, body: object) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, "body": data}


def _query_of(request: dict, required: tuple) -> dict:
    """Inputs: a request and the exact query keys. Outputs: the query. Errors: ValueError for a missing or extra key."""
    query = request.get("query") or {}
    if not isinstance(query, dict) or set(query) != set(required):
        raise ValueError("the request needs exactly these query keys: " + (", ".join(required) or "none"))
    return query


def _body_of(request: dict, keys: tuple) -> dict:
    """Inputs: a request and the exact body keys. Outputs: the body. Errors: ValueError for a missing or extra key."""
    body = request.get("body")
    if not isinstance(body, dict) or set(body) != set(keys):
        raise ValueError("the request needs exactly these keys: " + ", ".join(keys))
    return body


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/forms/.

    Inputs: the config (db_path) and a request {"method", "path" (after /api/legal/forms), "query", "body"}:
    GET templates, POST template, POST fill, GET print and POST save.
    Outputs: {"http_status", "headers", "body"}; 400 for a ValueError, 404 for an unknown path, 405 for a wrong method.
    Errors: none raised for bad input.
    """
    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    gets, posts = ("/templates", "/print"), ("/template", "/fill", "/save")
    if path not in gets and path not in posts:
        return _reply(404, {"status": "NOT_FOUND", "reason": "no such forms address"})
    if not (method == "GET" and path in gets or method == "POST" and path in posts):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + str(method)})
    try:
        if path == "/templates":
            _query_of(request, ())
            result = _list_templates(db)
        elif path == "/print":
            filled_id = _query_of(request, ("filled_id",))["filled_id"]
            if not isinstance(filled_id, str) or not filled_id.isascii() or not filled_id.isdigit():
                raise _bad("FM_UNKNOWN_FILL", "the fill id is digits only")
            result = build_form_print(db, int(filled_id))
        elif path == "/template":
            result = record_form_template(db, _body_of(request, ("template_json",))["template_json"])
        elif path == "/fill":
            body = _body_of(request, ("form_id", "case_id", "answers", "at"))
            result = fill_form(db, body["form_id"], body["case_id"], body["answers"], body["at"])
        else:
            body = _body_of(request, ("filled_id", "at"))
            result = build_form_copy(db, body["filled_id"], body["at"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)


# ---------------------------------------------------------------- B25 job 4: finished Word documents (apccs #600)
# Existing bytes above are unchanged; this later definition replaces the earlier one when the module loads.
# New addresses on the forms screen: POST /save_docx (finished or draft Word, read back before hand-over),
# GET /print_document (the full-size Letter page the phone's Print turns into a PDF), GET /versions,
# GET /open_version (never writes) and POST /restore (bringing a version back makes a new version).

_B25D_PREV_HANDLE = handle_screen_request


def _b25d_filled_id(value: object) -> int:
    """Inputs: a query value. Outputs: the fill id. Errors: FM_UNKNOWN_FILL unless it is digits only."""
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise _bad("FM_UNKNOWN_FILL", "the fill id is digits only")
    return int(value)


def _b25d_docx_reply(result: dict) -> dict:
    """Inputs: a saved or opened document. Outputs: its JSON-ready form (bytes as base64). Errors: none."""
    import base64

    return {"file_name": result["file_name"], "docx_base64": base64.b64encode(result["docx_bytes"]).decode("ascii"),
            "docx_sha256": result["docx_sha256"], "draft": result.get("draft", False),
            "failed": result.get("failed", []), "version": result["version"]}


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/forms/, including the B25 job 4 document addresses.

    Inputs and outputs: as the earlier handle_screen_request, plus POST /save_docx with body
    {"filled_id", "at", "approved", "draft", "quotes", "cases", "lawyer_reviewed_by"},
    GET /print_document and /open_version with query {"filled_id"}, GET /versions with
    query {"case_id", "form_id"}, and POST /restore with body {"filled_id", "at"}.
    Errors: none raised for bad input; a refused save is a 400 whose reason names the failed checks.
    """
    import uclrcde_document as document

    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    routes = {("POST", "/save_docx"), ("GET", "/print_document"), ("GET", "/versions"),
              ("GET", "/open_version"), ("POST", "/restore")}
    if (method, path) not in routes:
        return _B25D_PREV_HANDLE(config, request)
    try:
        if path == "/save_docx":
            body = _body_of(request, ("filled_id", "at", "approved", "draft", "quotes", "cases", "lawyer_reviewed_by"))
            saved = document.save_document(db, body["filled_id"], body["at"], draft=body["draft"] is True,
                                           approved=body["approved"] is True, quotes=body["quotes"] or (),
                                           cases=body["cases"] or (), lawyer_reviewed_by=body["lawyer_reviewed_by"])
            result = _b25d_docx_reply(saved)
        elif path == "/print_document":
            filled_id = _b25d_filled_id(_query_of(request, ("filled_id",))["filled_id"])
            result = document.build_print_document(db, filled_id)
        elif path == "/versions":
            query = _query_of(request, ("case_id", "form_id"))
            result = document.list_document_versions(db, query["case_id"], query["form_id"])
        elif path == "/open_version":
            filled_id = _b25d_filled_id(_query_of(request, ("filled_id",))["filled_id"])
            result = _b25d_docx_reply(document.open_document_version(db, filled_id))
        else:
            body = _body_of(request, ("filled_id", "at"))
            result = document.restore_document_version(db, body["filled_id"], body["at"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)
