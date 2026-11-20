"""The court route screen (Batch UI-4): route notes, route view, filing guide, proof of service and urgent help.

The module keeps a person's route notes, the steps they have done, their proof of
service and their urgent-help checks in add-only SQLite tables. It builds the route
view, the flowchart data, the Verify list and the filing guide from them, and it
answers the screen's requests under /api/legal/route/. Everything is information
only. No AI model is used and nothing is written to a file.

Inputs: a database path and the values named in each function.
Outputs: plain dicts (and bytes in screen replies).
Errors: ValueError whose message starts with an RT_ code; PE_ and CD_ errors pass through unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_procedure as procedure
import uclrcde_sources as sources
import uclrcde_ui as ui

SCREEN_ID = "route"
PHASES = ("BEGINNING", "MIDDLE", "END")
NOT_IN_NOTES_LINE = "Not in the route notes yet: NOT CHECKED."
NO_COST_LINE = "No cost or penalty is stated in the notes for this step."
NO_DEADLINE_LINE = "No deadline is set for this step in the map."
NO_NOTES_REVIEW_LINE = "No route notes are recorded for this map yet: NOT CHECKED."
UNSIGNED_NOTES_LINE = "Not checked by a lawyer: these route notes have no lawyer sign-off."
URGENT_QUESTIONS = {
    "liberty": "Could you be held in custody or jailed, for example because of a warrant or a contempt application?",
    "children": "Is there an urgent matter about children, such as parenting time, child protection or a removal?",
    "contempt": "Has someone applied to find you in contempt of court?",
    "strike": "Has someone applied to strike out or dismiss your case or your reply?",
}
URGENT_LINE = "Duty counsel and legal aid can help with this. Contact them before your next step."
NOT_URGENT_LINE = "No urgent sign was found in these answers. This is not a check of your whole case."
CANARY_LINE = "Canary check: ROUTE = SHOWN -> signpost"

_ID_TEXT = re.compile(r"[A-Za-z0-9._-]{1,64}")
_LETTERS = re.compile(r"[A-Za-z]{1,8}")
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")
_NOTES_KEYS = {"notes_id", "version", "map_id", "written_by", "written_on", "reviewer", "steps"}
_STEP_KEYS = {"step_id", "phase", "explain", "file_what", "file_where", "file_how",
              "serve_methods", "costs_and_penalties", "if_unfair"}
_EVENT_KEYS = {"kind", "step_id", "done_on", "proof_doc_id", "proof_quote"}
_PROOF_KEYS = {"step_id", "document_doc_id", "method", "served_on", "served_by", "recipient_role"}
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS rt_route_notes(row_id INTEGER PRIMARY KEY, notes_id TEXT NOT NULL, "
    "version INTEGER NOT NULL, map_id TEXT NOT NULL, map_version INTEGER NOT NULL, notes_json TEXT NOT NULL, "
    "notes_sha256 TEXT NOT NULL, review TEXT NOT NULL, recorded_at TEXT NOT NULL, UNIQUE(notes_id, version))",
    "CREATE TABLE IF NOT EXISTS rt_done_steps(event_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, "
    "map_id TEXT NOT NULL, kind TEXT NOT NULL, step_id TEXT NOT NULL, done_on TEXT, proof_doc_id TEXT, "
    "proof_quote TEXT, at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS rt_service_proofs(proof_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, "
    "map_id TEXT NOT NULL, proof_json TEXT NOT NULL, proof_sha256 TEXT NOT NULL UNIQUE, at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS rt_urgent_checks(check_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, "
    "answers_json TEXT NOT NULL, level TEXT NOT NULL, flags_json TEXT NOT NULL, today TEXT NOT NULL, at TEXT NOT NULL)",
)


def _bad(code: str, detail: str) -> ValueError:
    """Make an RT_ error.

    Inputs: a code and a detail text.
    Outputs: a ValueError whose message starts with the code.
    Errors: none.
    """
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Write a value as canonical JSON text.

    Inputs: a JSON-ready value.
    Outputs: the canonical JSON text.
    Errors: ValueError for a value JSON cannot hold.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Hash text.

    Inputs: text.
    Outputs: the lowercase hex SHA-256 of its UTF-8 bytes.
    Errors: none.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _real_date(value: object) -> date | None:
    """Read a date written YYYY-MM-DD.

    Inputs: any value.
    Outputs: the date, or None when it is not a real calendar date in that form.
    Errors: none.
    """
    if not isinstance(value, str) or not _DATE_TEXT.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _is_text(value: object, low: int, high: int) -> bool:
    """Check a text length.

    Inputs: any value and the length bounds.
    Outputs: True for a text of low to high characters that is not blank.
    Errors: none.
    """
    return isinstance(value, str) and low <= len(value) <= high and bool(value.strip())


def _is_whole(value: object) -> bool:
    """Check for a whole number that is not a bool.

    Inputs: any value.
    Outputs: True for an int that is not a bool.
    Errors: none.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _now_text() -> str:
    """Give the current UTC time.

    Inputs: none.
    Outputs: an ISO 8601 time with an offset.
    Errors: none.
    """
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_at(at: object) -> str:
    """Check a time with an offset.

    Inputs: a time.
    Outputs: the same text.
    Errors: RT_BAD_TIME when it is not ISO 8601 with an offset.
    """
    if isinstance(at, str):
        try:
            if datetime.fromisoformat(at).tzinfo is not None:
                return at
        except ValueError:
            pass
    raise _bad("RT_BAD_TIME", "the time must be ISO 8601 with an offset such as -08:00")


def _open(db_path: str):
    """Open the database with this batch's tables.

    Inputs: a database path.
    Outputs: an open connection.
    Errors: ValueError from the engine for a bad path.
    """
    conn = core.open_uclrcde_db(db_path)
    for statement in _SCHEMA:
        conn.execute(statement)
    conn.commit()
    return conn


def _read_map(db_path: str, map_id: object) -> dict:
    """Read the newest version of a procedure map, read only.

    Inputs: a database path and a map id.
    Outputs: the map as a dict.
    Errors: PE_UNKNOWN_MAP when the table or the map is missing.
    """
    row = None
    with closing(core.open_uclrcde_db(db_path)) as conn:
        found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pe_procedure_maps'").fetchone()
        if found and isinstance(map_id, str):
            row = conn.execute(
                "SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY version DESC LIMIT 1", (map_id,)
            ).fetchone()
    if row is None:
        raise _bad("PE_UNKNOWN_MAP", f"no procedure map {map_id!r} is recorded")
    return json.loads(row[0])


def _matter_exists(conn, case_id: object) -> bool:
    """Check that a matter is registered.

    Inputs: a connection and a case id.
    Outputs: True when the matter exists.
    Errors: none.
    """
    if not isinstance(case_id, str):
        return False
    return conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone() is not None


def _newest_notes(db_path: str, map_id: str) -> dict | None:
    """Read the newest recorded route notes for a map.

    Inputs: a database path and a map id.
    Outputs: {"notes", "review", "review_line", "notes_id", "version"} or None when there are none.
    Errors: none.
    """
    with closing(_open(db_path)) as conn:
        row = conn.execute(
            "SELECT notes_json, review, notes_id, version FROM rt_route_notes WHERE map_id = ? ORDER BY row_id DESC LIMIT 1",
            (map_id,),
        ).fetchone()
    if row is None:
        return None
    notes = json.loads(row[0])
    return {"notes": notes, "review": row[1], "review_line": _notes_review_line(notes), "notes_id": row[2], "version": row[3]}


def _notes_review_line(notes: dict) -> str:
    """Give the review line of a set of notes.

    Inputs: checked notes.
    Outputs: the unsigned line or the signed-off line.
    Errors: none.
    """
    reviewer = notes["reviewer"]
    if reviewer["signed_off_by"] is None:
        return UNSIGNED_NOTES_LINE
    return f"Signed off by lawyer {reviewer['signed_off_by']} on {reviewer['signed_off_on']}."


def _step_notes(found: dict | None, step_id: str) -> dict | None:
    """Pick one step's notes out of the newest notes.

    Inputs: the result of _newest_notes (or None) and a step id.
    Outputs: that step's note dict, or None.
    Errors: none.
    """
    if found is None:
        return None
    return next((item for item in found["notes"]["steps"] if item["step_id"] == step_id), None)


def _check_texts(texts: list) -> None:
    """Run the clerk check on every text.

    Inputs: a list of texts.
    Outputs: none.
    Errors: RT_NOT_CLERK when a text predicts an outcome, profiles a judge or gives advice.
    """
    for text in texts:
        if clerk.check_clerk_text(text)["status"] != "CLERK_SAFE":
            raise _bad("RT_NOT_CLERK", "a text predicts an outcome, profiles a judge or gives advice")


def _check_note_step(db_path: str, item: object, step_ids: set, texts: list, seen: set) -> None:
    """Check one step's notes and collect its texts for the clerk check.

    Inputs: a database path, one step note, the map's step ids, the list of texts and the step ids seen so far.
    Outputs: none (texts and seen grow).
    Errors: RT_BAD_NOTES, RT_UNKNOWN_STEP, RT_UNSOURCED, PE_UNKNOWN_MAP.
    """
    if not isinstance(item, dict) or set(item) != _STEP_KEYS:
        raise _bad("RT_BAD_NOTES", "a step note must have exactly the fields of the route notes shape")
    if not isinstance(item["step_id"], str) or item["step_id"] not in step_ids:
        raise _bad("RT_UNKNOWN_STEP", f"{item['step_id']!r} is not a step of the map")
    if item["step_id"] in seen or item["phase"] not in PHASES:
        raise _bad("RT_BAD_NOTES", "each step is noted once, with phase BEGINNING, MIDDLE or END")
    seen.add(item["step_id"])
    explain = item["explain"]
    if not isinstance(explain, list) or not 1 <= len(explain) <= 3 or not all(_is_text(text, 1, 600) for text in explain):
        raise _bad("RT_BAD_NOTES", "explain must be 1 to 3 texts of at most 600 characters")
    texts.extend(explain)
    for field, limit in (("file_what", 300), ("file_where", 300), ("file_how", 600)):
        if item[field] is not None:
            if not _is_text(item[field], 1, limit):
                raise _bad("RT_BAD_NOTES", f"{field} must be text of at most {limit} characters, or null")
            texts.append(item[field])
    methods = item["serve_methods"]
    if not isinstance(methods, list) or len(methods) > 6 or not all(_is_text(text, 1, 120) for text in methods):
        raise _bad("RT_BAD_NOTES", "serve_methods must be 0 to 6 texts of at most 120 characters")
    texts.extend(methods)
    costs = item["costs_and_penalties"]
    if not isinstance(costs, list) or len(costs) > 6:
        raise _bad("RT_BAD_NOTES", "costs_and_penalties must be 0 to 6 entries")
    for cost in costs:
        if not isinstance(cost, dict) or set(cost) != {"text", "doc_id", "quote"} or not _is_text(cost["text"], 1, 600):
            raise _bad("RT_BAD_NOTES", "a cost or penalty is exactly text, doc_id and quote")
        texts.append(cost["text"])
    unfair = item["if_unfair"]
    if not isinstance(unfair, list) or len(unfair) > 4:
        raise _bad("RT_BAD_NOTES", "if_unfair must be 0 to 4 entries")
    for option in unfair:
        if not isinstance(option, dict) or set(option) != {"text", "next_map_id"} or not _is_text(option["text"], 1, 600):
            raise _bad("RT_BAD_NOTES", "an if_unfair entry is exactly text and next_map_id")
        texts.append(option["text"])
        if option["next_map_id"] is not None:
            _read_map(db_path, option["next_map_id"])


def _check_sources(db_path: str, notes: dict) -> None:
    """Find every cost or penalty quote in a locked original.

    Inputs: a database path and checked notes.
    Outputs: none.
    Errors: RT_UNSOURCED when a quote is not found.
    """
    for item in notes["steps"]:
        for cost in item["costs_and_penalties"]:
            try:
                verdict = sources.verify_quote_in_locked_document(db_path, cost["doc_id"], cost["quote"])
            except ValueError:
                raise _bad("RT_UNSOURCED", "a cost or penalty quote is not in a locked document") from None
            if not verdict.get("verified"):
                raise _bad("RT_UNSOURCED", "a cost or penalty quote is not in a locked document")


def _check_notes(db_path: str, notes_json: object) -> tuple:
    """Check route notes from their JSON text.

    Inputs: a database path and the notes as JSON text.
    Outputs: (notes dict, the map's newest dict).
    Errors: RT_BAD_NOTES, RT_UNKNOWN_STEP, RT_NOT_CLERK, RT_UNSOURCED, PE_UNKNOWN_MAP.
    """
    try:
        notes = json.loads(notes_json) if isinstance(notes_json, str) else None
    except ValueError:
        notes = None
    if not isinstance(notes, dict) or set(notes) != _NOTES_KEYS:
        raise _bad("RT_BAD_NOTES", "the notes must be one JSON object with exactly the route notes fields")
    if not isinstance(notes["notes_id"], str) or not _ID_TEXT.fullmatch(notes["notes_id"]):
        raise _bad("RT_BAD_NOTES", "notes_id must be 1 to 64 letters, digits, '.', '_' or '-'")
    if not _is_whole(notes["version"]) or notes["version"] < 1:
        raise _bad("RT_BAD_NOTES", "version must be a whole number from 1")
    if not isinstance(notes["written_by"], str) or not _LETTERS.fullmatch(notes["written_by"]) or _real_date(notes["written_on"]) is None:
        raise _bad("RT_BAD_NOTES", "written_by must be 1 to 8 letters and written_on a real date")
    reviewer = notes["reviewer"]
    if not isinstance(reviewer, dict) or set(reviewer) != {"signed_off_by", "signed_off_on"}:
        raise _bad("RT_BAD_NOTES", "reviewer must be exactly signed_off_by and signed_off_on")
    signer, signed_on = reviewer["signed_off_by"], reviewer["signed_off_on"]
    if (signer is None) != (signed_on is None):
        raise _bad("RT_BAD_NOTES", "a sign-off needs both a name and a date, or neither")
    if signer is not None and (not isinstance(signer, str) or not _LETTERS.fullmatch(signer) or _real_date(signed_on) is None):
        raise _bad("RT_BAD_NOTES", "signed_off_by must be 1 to 8 letters and signed_off_on a real date")
    procedure_map = _read_map(db_path, notes["map_id"])
    if not isinstance(notes["steps"], list):
        raise _bad("RT_BAD_NOTES", "steps must be a list")
    step_ids = {step["step_id"] for step in procedure_map["steps"]}
    texts: list = []
    seen: set = set()
    for item in notes["steps"]:
        _check_note_step(db_path, item, step_ids, texts, seen)
    _check_texts(texts)
    _check_sources(db_path, notes)
    return notes, procedure_map


def record_route_notes(db_path: str, notes_json: str) -> dict:
    """Keep one version of a person's route notes on a procedure map.

    Inputs: a database path and the notes as JSON text (notes_id, version, map_id, written_by, written_on,
    reviewer, steps).
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "notes_id", "version", "map_id", "map_version",
    "review", "review_line"}.
    Errors: RT_BAD_NOTES, RT_VERSION_TAKEN, RT_VERSION_GAP, RT_UNKNOWN_STEP, RT_NOT_CLERK, RT_UNSOURCED, PE_UNKNOWN_MAP.
    """
    notes, procedure_map = _check_notes(db_path, notes_json)
    text = _canonical(notes)
    digest = _sha(text)
    with closing(_open(db_path)) as conn:
        same = conn.execute(
            "SELECT notes_sha256, map_id, map_version, review FROM rt_route_notes WHERE notes_id = ? AND version = ?",
            (notes["notes_id"], notes["version"]),
        ).fetchone()
        if same is not None:
            if same[0] != digest:
                raise _bad("RT_VERSION_TAKEN", "this notes id and version were recorded with other content")
            status, map_id, map_version, review = "ALREADY_RECORDED", same[1], same[2], same[3]
        else:
            newest = conn.execute("SELECT MAX(version) FROM rt_route_notes WHERE notes_id = ?", (notes["notes_id"],)).fetchone()[0]
            if notes["version"] != (newest or 0) + 1:
                raise _bad("RT_VERSION_GAP", "versions come in order, with no gap")
            review = "SIGNED" if notes["reviewer"]["signed_off_by"] is not None else "NOT CHECKED"
            map_id, map_version = notes["map_id"], procedure_map["version"]
            conn.execute(
                "INSERT INTO rt_route_notes (notes_id, version, map_id, map_version, notes_json, notes_sha256, review, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (notes["notes_id"], notes["version"], map_id, map_version, text, digest, review, _now_text()),
            )
            conn.commit()
            status = "RECORDED"
    return {"status": status, "notes_id": notes["notes_id"], "version": notes["version"], "map_id": map_id,
            "map_version": map_version, "review": review, "review_line": _notes_review_line(notes)}


def _current_done(conn, case_id: str, map_id: str) -> list:
    """Replay the done-step events of a matter on a map.

    Inputs: a connection, a case id and a map id.
    Outputs: the done list, shaped like the procedure checker's done_steps.
    Errors: none.
    """
    done: list = []
    rows = conn.execute(
        "SELECT kind, step_id, done_on, proof_doc_id, proof_quote FROM rt_done_steps "
        "WHERE case_id = ? AND map_id = ? ORDER BY event_id", (case_id, map_id),
    ).fetchall()
    for kind, step_id, done_on, doc_id, quote in rows:
        position = next((index for index, item in enumerate(done) if item["step_id"] == step_id), None)
        if kind == "UNDONE":
            if position is not None:
                del done[position]
            continue
        item = {"step_id": step_id, "done_on": done_on, "proof_doc_id": doc_id, "proof_quote": quote}
        if position is None:
            done.append(item)
        else:
            done[position] = item
    return done


def _done_list(db_path: str, case_id: object, map_id: object) -> list:
    """Read the current done list of a matter on a map.

    Inputs: a database path, a case id and a map id.
    Outputs: the done list.
    Errors: none.
    """
    with closing(_open(db_path)) as conn:
        return _current_done(conn, str(case_id), str(map_id))


def _check_event(event: object, step_ids: set) -> dict:
    """Check one done-step event.

    Inputs: an event and the map's step ids.
    Outputs: the event.
    Errors: RT_BAD_EVENT.
    """
    if not isinstance(event, dict) or set(event) != _EVENT_KEYS:
        raise _bad("RT_BAD_EVENT", "an event is exactly kind, step_id, done_on, proof_doc_id and proof_quote")
    if event["kind"] not in ("DONE", "UNDONE") or event["step_id"] not in step_ids:
        raise _bad("RT_BAD_EVENT", "the kind must be DONE or UNDONE and the step must be a step of the map")
    if event["kind"] == "UNDONE":
        if event["done_on"] is not None or event["proof_doc_id"] is not None or event["proof_quote"] is not None:
            raise _bad("RT_BAD_EVENT", "an UNDONE event has null done_on, proof_doc_id and proof_quote")
    else:
        if _real_date(event["done_on"]) is None:
            raise _bad("RT_BAD_EVENT", "done_on must be a real date written YYYY-MM-DD")
        for field in ("proof_doc_id", "proof_quote"):
            if event[field] is not None and not isinstance(event[field], str):
                raise _bad("RT_BAD_EVENT", f"{field} must be text or null")
    return event


def record_done_step(db_path: str, case_id: str, map_id: str, event: dict, at: str) -> dict:
    """Keep a matter's progress on a route, one done or undone step at a time.

    Inputs: a database path, a case id, a map id, an event {"kind": "DONE" or "UNDONE", "step_id", "done_on",
    "proof_doc_id", "proof_quote"} and a time with an offset.
    Outputs: {"status": "RECORDED", "event_id", "done_steps", "next_step"}.
    Errors: RT_BAD_EVENT, RT_BAD_TIME, and the PE_ errors of the procedure checker, unchanged (nothing is stored then).
    """
    _check_at(at)
    procedure_map = _read_map(db_path, map_id)
    event = _check_event(event, {step["step_id"] for step in procedure_map["steps"]})
    with closing(_open(db_path)) as conn:
        done = _current_done(conn, str(case_id), map_id)
        position = next((index for index, item in enumerate(done) if item["step_id"] == event["step_id"]), None)
        if event["kind"] == "UNDONE":
            if position is None:
                raise _bad("RT_BAD_EVENT", "that step is not done, so it cannot be undone")
            del done[position]
        else:
            item = {"step_id": event["step_id"], "done_on": event["done_on"],
                    "proof_doc_id": event["proof_doc_id"], "proof_quote": event["proof_quote"]}
            if position is None:
                done.append(item)
            else:
                done[position] = item
        progress = procedure.check_procedure_progress(db_path, case_id, map_id, copy.deepcopy(done))
        cursor = conn.execute(
            "INSERT INTO rt_done_steps (case_id, map_id, kind, step_id, done_on, proof_doc_id, proof_quote, at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (case_id, map_id, event["kind"], event["step_id"], event["done_on"], event["proof_doc_id"], event["proof_quote"], at),
        )
        conn.commit()
    return {"status": "RECORDED", "event_id": cursor.lastrowid, "done_steps": done, "next_step": progress["next_step"]}


def _step_state(step_id: str, progress: dict, done_ids: set) -> str:
    """Name a step's state from the procedure checker's lists.

    Inputs: a step id, the checker's result and the ids of the done steps.
    Outputs: DONE, NEXT, LATER, MISSING, OUT_OF_ORDER or UNPROVEN.
    Errors: none.
    """
    if step_id in done_ids:
        if any(item["step_id"] == step_id for item in progress["out_of_order"]):
            return "OUT_OF_ORDER"
        if any(item["step_id"] == step_id for item in progress["unproven"]):
            return "UNPROVEN"
        return "DONE"
    if step_id in progress["missing"]:
        return "MISSING"
    if progress["next_step"] is not None and progress["next_step"]["step_id"] == step_id:
        return "NEXT"
    return "LATER"


def _document_title(db_path: str, doc_id: object) -> str | None:
    """Look up a locked document's title, read only.

    Inputs: a database path and a document id.
    Outputs: the title, or None when the document is not found.
    Errors: none.
    """
    with closing(core.open_uclrcde_db(db_path)) as conn:
        row = conn.execute("SELECT title FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return row[0] if row else None


def _cost_entries(db_path: str, note: dict | None) -> list:
    """List a step's costs and penalties with their sources.

    Inputs: a database path and the step's note (or None).
    Outputs: a list of {"text", "doc_id", "document_title", "quote"}; with none, one entry holding the no-cost line.
    Errors: none.
    """
    costs = note["costs_and_penalties"] if note else []
    if not costs:
        return [{"text": NO_COST_LINE, "doc_id": None, "document_title": None, "quote": None}]
    return [{"text": cost["text"], "doc_id": cost["doc_id"], "document_title": _document_title(db_path, cost["doc_id"]),
             "quote": cost["quote"]} for cost in costs]


def _flowchart(steps: list) -> dict:
    """Lay out the flowchart boxes and arrows.

    Inputs: the view's step list (step_id, name, phase, state).
    Outputs: {"width": 360, "height", "boxes", "arrows"} with three bands, BEGINNING, MIDDLE and END, top to bottom.
    Errors: none.
    """
    boxes: list = []
    bottom = 0
    for band in PHASES:
        members = [step for step in steps if (step["phase"] if step["phase"] in PHASES else "MIDDLE") == band]
        for index, step in enumerate(members):
            if not boxes:
                top = 16
            elif index == 0:
                top = bottom + 32
            else:
                top = bottom + 16
            boxes.append({"step_id": step["step_id"], "x": 30, "y": top, "w": 300, "h": 48,
                          "label": f"{step['name']} - {step['state']}", "state": step["state"]})
            bottom = top + 48
    arrows = [{"from": steps[i]["step_id"], "to": steps[i + 1]["step_id"]} for i in range(len(steps) - 1)]
    return {"width": 360, "height": bottom + 16, "boxes": boxes, "arrows": arrows}


def _verify(procedure_map: dict, progress: dict, done: list) -> dict:
    """Build the Verify list.

    Inputs: the map, the procedure checker's result and the done list.
    Outputs: {"lines", "missing", "out_of_order", "all_steps_checked"}.
    Errors: none.
    """
    proof = {step["step_id"]: step["proof"] for step in procedure_map["steps"]}
    reasons = {item["step_id"]: item["reason"] for item in progress["unproven"]}
    lines = []
    for item in done:
        step_id = item["step_id"]
        if proof[step_id] != "DOCUMENT":
            lines.append({"step_id": step_id, "status": "NO PROOF NEEDED", "line": f"{step_id}: NO PROOF NEEDED."})
        elif step_id in reasons:
            lines.append({"step_id": step_id, "status": "NOT PROVEN", "line": f"{step_id}: NOT PROVEN ({reasons[step_id]})."})
        else:
            lines.append({"step_id": step_id, "status": "PROVEN", "line": f"{step_id}: PROVEN by a quote found in a locked document."})
    return {"lines": lines, "missing": progress["missing"], "out_of_order": progress["out_of_order"],
            "all_steps_checked": progress["status"] == "COMPLETE"}


def _review_lines(progress: dict, found: dict | None) -> list:
    """Give the map's and the notes' review lines.

    Inputs: the procedure checker's result and the newest notes (or None).
    Outputs: a list of two lines.
    Errors: none.
    """
    return [progress["review_line"], found["review_line"] if found else NO_NOTES_REVIEW_LINE]


def build_route_view(db_path: str, case_id: str, map_id: str) -> dict:
    """Show where a person is on a court route, with a flowchart and a Verify list.

    Inputs: a database path, a case id and a map id.
    Outputs: {"where_you_are", "steps", "flowchart", "verify", "review_lines", "notice", "ai_used", "case_id",
    "map_id", "map_version"}.
    Errors: the PE_ errors of the procedure checker, unchanged (for example PE_UNKNOWN_MATTER and PE_UNKNOWN_MAP).
    """
    procedure_map = _read_map(db_path, map_id)
    done = _done_list(db_path, case_id, map_id)
    progress = procedure.check_procedure_progress(db_path, case_id, map_id, done)
    found = _newest_notes(db_path, map_id)
    done_ids = {item["step_id"] for item in done}
    steps = []
    for step in procedure_map["steps"]:
        note = _step_notes(found, step["step_id"])
        steps.append({
            "step_id": step["step_id"], "name": step["name"], "phase": note["phase"] if note else "NOT SET",
            "state": _step_state(step["step_id"], progress, done_ids),
            "explain": list(note["explain"]) if note else [],
            "costs_and_penalties": _cost_entries(db_path, note),
            "if_unfair": copy.deepcopy(note["if_unfair"]) if note else [],
        })
    return {
        "case_id": case_id, "map_id": map_id, "map_version": procedure_map["version"],
        "where_you_are": progress["next_step"] if progress["next_step"] is not None else "All steps are done.",
        "steps": steps, "flowchart": _flowchart(steps), "verify": _verify(procedure_map, progress, done),
        "review_lines": _review_lines(progress, found), "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }


def _deadline_entry(db_path: str, map_id: str, done: list, step_id: str) -> dict:
    """Describe the deadline of one step from the court-day counts.

    Inputs: a database path, a map id, the done list and a step id.
    Outputs: {"status": "COUNTED", "WAITING", "NOT_CHECKED" or "NO_DEADLINE", "line", "uncertain_lines"}.
    Errors: PE_ and CD_ errors, unchanged.
    """
    counted = court_days.count_court_day_deadlines(db_path, map_id, done)
    entry = next((item for item in counted["deadlines"] if item["step_id"] == step_id), None)
    if entry is None:
        return {"status": "NO_DEADLINE", "line": NO_DEADLINE_LINE, "uncertain_lines": []}
    if entry["status"] == "COUNTED":
        lines = next((item["lines"] for item in counted["uncertain_in_period"] if item["step_id"] == step_id), [])
        return {"status": "COUNTED", "line": entry["line"], "uncertain_lines": list(lines)}
    return {"status": entry["status"], "line": entry["reason"], "uncertain_lines": []}


def _guide_parts(db_path: str, case_id: str, map_id: str, step_id: str | None) -> tuple:
    """Build the filing guide and its base checklist items.

    Inputs: a database path, a case id, a map id and a step id or None.
    Outputs: (the guide dict, the base items as a tuple of (item_id, text) pairs).
    Errors: RT_UNKNOWN_STEP and the PE_ and CD_ errors, unchanged.
    """
    procedure_map = _read_map(db_path, map_id)
    ids = [step["step_id"] for step in procedure_map["steps"]]
    if step_id is not None and step_id not in ids:
        raise _bad("RT_UNKNOWN_STEP", f"{step_id!r} is not a step of the map")
    done = _done_list(db_path, case_id, map_id)
    progress = procedure.check_procedure_progress(db_path, case_id, map_id, done)
    if step_id is None:
        if progress["next_step"] is None:
            return {"status": "ALL_DONE"}, ()
        step_id = progress["next_step"]["step_id"]
    found = _newest_notes(db_path, map_id)
    note = _step_notes(found, step_id)
    position = ids.index(step_id)
    step = procedure_map["steps"][position]
    needs = [item["need"] for item in progress["needs_to_confirm"] if item["step_id"] == step_id]
    base = [(f"N{index}", need) for index, need in enumerate(needs, start=1)]
    if note and note["serve_methods"]:
        base.append(("SV", "Proof of service is recorded."))
    after = procedure_map["steps"][position + 1] if position + 1 < len(ids) else None
    guide = {
        "status": "OK", "step_id": step_id, "name": step["name"],
        "what": (note["file_what"] if note and note["file_what"] else NOT_IN_NOTES_LINE),
        "where": (note["file_where"] if note and note["file_where"] else NOT_IN_NOTES_LINE),
        "how": (note["file_how"] if note and note["file_how"] else NOT_IN_NOTES_LINE),
        "when": _deadline_entry(db_path, map_id, done, step_id),
        "next_after": {"step_id": after["step_id"], "name": after["name"]} if after else None,
        "needs": needs, "checklist": None, "explore": list(note["explain"]) if note else [],
        "review_lines": _review_lines(progress, found), "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }
    guide["checklist"] = ui.build_checklist_state(db_path, case_id, "filing-" + step_id, tuple(base))
    return guide, tuple(base)


def build_filing_guide(db_path: str, case_id: str, map_id: str, step_id: str | None = None) -> dict:
    """Tell a person what to file, when, where and how, with a checklist they can change.

    Inputs: a database path, a case id, a map id and an optional step id (the next step when None).
    Outputs: {"status": "ALL_DONE"} or {"status": "OK", "step_id", "name", "what", "where", "how", "when",
    "next_after", "needs", "checklist", "explore", "review_lines", "notice", "ai_used"}.
    Errors: RT_UNKNOWN_STEP; PE_ and CD_ errors unchanged.
    """
    return _guide_parts(db_path, case_id, map_id, step_id)[0]


def record_service_proof(db_path: str, case_id: str, map_id: str, proof: dict, at: str) -> dict:
    """Keep a proof of service exactly as the person entered it.

    Inputs: a database path, a case id, a map id, a proof {"step_id", "document_doc_id", "method", "served_on",
    "served_by", "recipient_role"} and a time with an offset.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "proof_id", "line"}.
    Errors: RT_BAD_PROOF, RT_UNKNOWN_DOC, RT_BAD_METHOD, RT_BAD_TIME, RT_UNKNOWN_MATTER, PE_UNKNOWN_MAP.
    """
    _check_at(at)
    procedure_map = _read_map(db_path, map_id)
    with closing(_open(db_path)) as conn:
        if not _matter_exists(conn, case_id):
            raise _bad("RT_UNKNOWN_MATTER", f"{case_id!r} is not a registered matter")
    if not isinstance(proof, dict) or set(proof) != _PROOF_KEYS:
        raise _bad("RT_BAD_PROOF", "a proof is exactly step_id, document_doc_id, method, served_on, served_by and recipient_role")
    if proof["step_id"] not in {step["step_id"] for step in procedure_map["steps"]}:
        raise _bad("RT_BAD_PROOF", "step_id is not a step of the map")
    if _real_date(proof["served_on"]) is None:
        raise _bad("RT_BAD_PROOF", "served_on must be a real date written YYYY-MM-DD")
    if not isinstance(proof["served_by"], str) or not _LETTERS.fullmatch(proof["served_by"]):
        raise _bad("RT_BAD_PROOF", "served_by must be 1 to 8 letters")
    if not _is_text(proof["recipient_role"], 1, 60) or not _is_text(proof["method"], 1, 120) or not isinstance(proof["document_doc_id"], str):
        raise _bad("RT_BAD_PROOF", "recipient_role, method and document_doc_id must be text of the right length")
    note = _step_notes(_newest_notes(db_path, map_id), proof["step_id"])
    if not note or not note["serve_methods"]:
        raise _bad("RT_BAD_METHOD", "the route notes list no service method for this step")
    if proof["method"] not in note["serve_methods"]:
        raise _bad("RT_BAD_METHOD", "the method is not one the route notes list for this step")
    with closing(_open(db_path)) as conn:
        row = conn.execute("SELECT title FROM source_documents WHERE doc_id = ? AND case_id = ?",
                           (proof["document_doc_id"], case_id)).fetchone()
        if row is None:
            raise _bad("RT_UNKNOWN_DOC", "that is not a locked document of this matter")
        digest = _sha(_canonical({"case_id": case_id, "map_id": map_id, "proof": proof}))
        existing = conn.execute("SELECT proof_id FROM rt_service_proofs WHERE proof_sha256 = ?", (digest,)).fetchone()
        if existing is not None:
            status, proof_id = "ALREADY_RECORDED", existing[0]
        else:
            cursor = conn.execute(
                "INSERT INTO rt_service_proofs (case_id, map_id, proof_json, proof_sha256, at) VALUES (?, ?, ?, ?, ?)",
                (case_id, map_id, _canonical(proof), digest, at),
            )
            conn.commit()
            status, proof_id = "RECORDED", cursor.lastrowid
    line = (f"You entered: {row[0]} was served by {proof['method']} on {proof['served_on']} to the "
            f"{proof['recipient_role']}, by {proof['served_by']}.\nTo count what follows, mark the step done in the court route.")
    return {"status": status, "proof_id": proof_id, "line": line}


def list_service_proofs(db_path: str, case_id: str) -> dict:
    """List every proof of service of a matter, in order.

    Inputs: a database path and a case id.
    Outputs: {"case_id", "count", "proofs": [{"proof_id", "map_id", "proof", "at"}]}.
    Errors: RT_UNKNOWN_MATTER.
    """
    with closing(_open(db_path)) as conn:
        if not _matter_exists(conn, case_id):
            raise _bad("RT_UNKNOWN_MATTER", f"{case_id!r} is not a registered matter")
        rows = conn.execute("SELECT proof_id, map_id, proof_json, at FROM rt_service_proofs WHERE case_id = ? ORDER BY proof_id",
                            (case_id,)).fetchall()
    proofs = [{"proof_id": row[0], "map_id": row[1], "proof": json.loads(row[2]), "at": row[3]} for row in rows]
    return {"case_id": case_id, "count": len(proofs), "proofs": proofs}


def _check_urgent_inputs(answers: object, today: object, settings: object) -> tuple:
    """Check the urgent-help inputs.

    Inputs: the answers, today's date and the settings.
    Outputs: (today as a date, the warning limit in court days).
    Errors: RT_BAD_ANSWERS, RT_BAD_SETTINGS, RT_BAD_DATE.
    """
    if not isinstance(answers, dict) or set(answers) != set(URGENT_QUESTIONS) or any(
            value not in ("YES", "NO", "NOT_SURE") for value in answers.values()):
        raise _bad("RT_BAD_ANSWERS", "answers need exactly liberty, children, contempt and strike, each YES, NO or NOT_SURE")
    if not isinstance(settings, dict) or set(settings) - {"warn_court_days"}:
        raise _bad("RT_BAD_SETTINGS", "settings are {} or {\"warn_court_days\": 1 to 30}")
    limit = settings.get("warn_court_days", 7)
    if not _is_whole(limit) or not 1 <= limit <= 30:
        raise _bad("RT_BAD_SETTINGS", "warn_court_days must be a whole number from 1 to 30")
    today_date = _real_date(today)
    if today_date is None:
        raise _bad("RT_BAD_DATE", "today must be a real date written YYYY-MM-DD")
    return today_date, limit


def _court_days_left(db_path: str, jurisdiction: str, today: date, last_day: date) -> tuple:
    """Count the court days after today up to a last day, treating uncertain days as closed.

    Inputs: a database path, a jurisdiction, today and the last day.
    Outputs: (the count or None, the years text used for a message).
    Errors: CD_ errors unchanged.
    """
    first_year, last_year = today.year, last_day.year
    years = ", ".join(str(year) for year in range(first_year, last_year + 1))
    built = court_days.build_court_day_table(db_path, jurisdiction, date(first_year, 1, 1).isoformat(), date(last_year, 12, 31).isoformat())
    if built["status"] != "VERIFIED":
        return None, years
    table = built["table"]
    closed = set(table["closed_dates"]) | {item["date"] for item in built["uncertain_dates"]}
    left, day = 0, today
    while day < last_day:
        day += timedelta(days=1)
        if day.weekday() not in table["closed_weekdays"] and day.isoformat() not in closed:
            left += 1
    return left, years


def _deadline_flags(db_path: str, case_id: str, map_id: str, today: date, limit: int) -> list:
    """Flag close or passed deadlines of the steps not yet done.

    Inputs: a database path, a case id, a map id, today and the warning limit in court days.
    Outputs: a list of {"code", "line"}.
    Errors: PE_ and CD_ errors, unchanged.
    """
    procedure_map = _read_map(db_path, map_id)
    done = _done_list(db_path, case_id, map_id)
    done_ids = {item["step_id"] for item in done}
    names = {step["step_id"]: step["name"] for step in procedure_map["steps"]}
    counted = court_days.count_court_day_deadlines(db_path, map_id, done)
    flags = []
    for entry in counted["deadlines"]:
        if entry["status"] != "COUNTED" or entry["step_id"] in done_ids:
            continue
        last_day = date.fromisoformat(entry["last_day"])
        label = f"{entry['step_id']} {names[entry['step_id']]}"
        if last_day < today:
            flags.append({"code": "deadline:" + entry["step_id"],
                          "line": f"{label}: the last day, {entry['last_day']}, has passed. Check the court's own rule {entry['rule_ref']}."})
            continue
        if last_day.year - today.year > 2:
            continue
        left, years = _court_days_left(db_path, procedure_map["jurisdiction"], today, last_day)
        if left is None:
            flags.append({"code": "deadline:" + entry["step_id"],
                          "line": f"{label}: the court days left before {entry['last_day']} could not be counted "
                                  f"(no complete court-day check for {years})."})
        elif left <= limit:
            flags.append({"code": "deadline:" + entry["step_id"],
                          "line": f"{label}: the last day is {entry['last_day']} and {left} court days are left "
                                  f"(uncertain days counted as closed). Check the court's own rule {entry['rule_ref']}."})
    return flags


def check_urgent_help(db_path: str, case_id: str, map_id: str, answers: dict, today: str, settings: dict) -> dict:
    """Flag urgent signs in four answers and in close deadlines, and keep the check.

    Inputs: a database path, a case id, a map id, answers (liberty, children, contempt, strike: YES, NO or
    NOT_SURE), today's date and settings ({} or {"warn_court_days": 1 to 30}, default 7).
    Outputs: {"level": "URGENT" or "NONE", "flags": [{"code", "line"}], "line", "notice", "ai_used"}.
    Errors: RT_BAD_ANSWERS, RT_BAD_SETTINGS, RT_BAD_DATE; PE_ and CD_ errors unchanged.
    """
    today_date, limit = _check_urgent_inputs(answers, today, settings)
    procedure.check_procedure_progress(db_path, case_id, map_id, _done_list(db_path, case_id, map_id))
    flags = []
    for key, question in URGENT_QUESTIONS.items():
        if answers[key] != "NO":
            flags.append({"code": key, "line": f"You answered {answers[key].replace('_', ' ')} to: \"{question}\""})
    flags += _deadline_flags(db_path, case_id, map_id, today_date, limit)
    level = "URGENT" if flags else "NONE"
    with closing(_open(db_path)) as conn:
        conn.execute(
            "INSERT INTO rt_urgent_checks (case_id, answers_json, level, flags_json, today, at) VALUES (?, ?, ?, ?, ?, ?)",
            (case_id, _canonical(answers), level, _canonical(flags), today, _now_text()),
        )
        conn.commit()
    return {"level": level, "flags": flags, "line": URGENT_LINE if flags else NOT_URGENT_LINE,
            "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}


def _reply(status: int, body: object) -> dict:
    """Make a screen reply.

    Inputs: an HTTP status and a JSON-ready body.
    Outputs: {"http_status", "headers", "body"} with the body as UTF-8 JSON bytes.
    Errors: none.
    """
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")}


def _exact(values: object, keys: tuple) -> dict:
    """Check that a request holds exactly the named keys.

    Inputs: the query or body and the keys.
    Outputs: the same dict.
    Errors: ValueError when it is not a dict, or a key is missing or extra.
    """
    if not isinstance(values, dict) or set(values) != set(keys):
        raise ValueError("RT_BAD_REQUEST: the request needs exactly these keys: " + ", ".join(keys))
    return values


def _answer(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    """Run one screen action.

    Inputs: the config, a method, an action name, the query and the body.
    Outputs: the result dict.
    Errors: ValueError for a bad request or a refused value.
    """
    db = config["db_path"]
    if method == "GET" and action == "view":
        _exact(query, ("case_id", "map_id"))
        return build_route_view(db, query["case_id"], query["map_id"])
    if method == "GET" and action == "filing":
        _exact(query, ("case_id", "map_id", "step_id"))
        return build_filing_guide(db, query["case_id"], query["map_id"], query["step_id"] or None)
    if method == "GET":
        _exact(query, ("case_id",))
        return list_service_proofs(db, query["case_id"])
    if action == "done":
        _exact(body, ("case_id", "map_id", "event", "at"))
        return record_done_step(db, body["case_id"], body["map_id"], body["event"], body["at"])
    if action == "notes":
        _exact(body, ("notes_json",))
        return record_route_notes(db, body["notes_json"])
    if action == "checklist":
        _exact(body, ("case_id", "map_id", "step_id", "event", "at"))
        guide, base = _guide_parts(db, body["case_id"], body["map_id"], body["step_id"])
        if guide["status"] != "OK":
            raise _bad("RT_UNKNOWN_STEP", "there is no step to keep a checklist for")
        return ui.record_checklist_event(db, body["case_id"], "filing-" + guide["step_id"], body["event"], body["at"], base)
    if action == "service":
        _exact(body, ("case_id", "map_id", "proof", "at"))
        return record_service_proof(db, body["case_id"], body["map_id"], body["proof"], body["at"])
    _exact(body, ("case_id", "map_id", "answers", "settings"))
    return check_urgent_help(db, body["case_id"], body["map_id"], body["answers"], date.today().isoformat(), body["settings"])


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/route/.

    Inputs: the config (it needs db_path) and a request {"method", "path", "query", "body"}. GET: view, filing,
    service. POST: done, notes, checklist, service, urgent.
    Outputs: {"http_status", "headers", "body"}; 200 with the result, 400 for a ValueError, 404 for an unknown
    path and 405 for the wrong method.
    Errors: none raised.
    """
    gets, posts = ("view", "filing", "service"), ("done", "notes", "checklist", "service", "urgent")
    action = str(request.get("path", "")).strip("/")
    method = str(request.get("method", "")).upper()
    if action not in gets and action not in posts:
        return _reply(404, {"status": "REFUSED", "reason": "no such address"})
    if method == "GET" and action not in gets or method == "POST" and action not in posts or method not in ("GET", "POST"):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + method})
    try:
        return _reply(200, _answer(config, method, action, request.get("query") or {}, request.get("body")))
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
