"""The court route screen: route notes, flowchart, Verify, filing assistant, proof of service and urgent-help signs (Batch UI-4).

A person's plain-English notes sit on top of a recorded procedure map. The screen shows where the
person is, what comes next and why, which steps are proven, what to file, when and where, and
flags urgent signs. Costs and penalties appear only with the words of a locked source. Every date
count comes from the checked court-day table; a date the person types is shown as entered.
Information only: no AI model is used and nothing is written to a file.

Inputs: a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with an RT_ code; PE_ and CD_ errors pass through unchanged.
"""

from __future__ import annotations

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
NOT_SET = "NOT SET"
NO_COST_LINE = "No cost or penalty is stated in the notes for this step."
NOT_IN_NOTES = "Not in the route notes yet: NOT CHECKED."
NO_NOTES_LINE = "NOT CHECKED: no route notes are recorded for this map."
NO_DEADLINE_LINE = "No deadline is set for this step in the map."
UNSIGNED_NOTES_LINE = "Not checked by a lawyer: these route notes have no lawyer sign-off."
URGENT_QUESTIONS = {
    "liberty": "Could you be held in custody or jailed, for example because of a warrant or a contempt application?",
    "children": "Is there an urgent matter about children, such as parenting time, child protection or a removal?",
    "contempt": "Has someone applied to find you in contempt of court?",
    "strike": "Has someone applied to strike out or dismiss your case or your reply?",
}
URGENT_YES_LINE = "Duty counsel and legal aid can help with this. Contact them before your next step."
URGENT_NONE_LINE = "No urgent sign was found in these answers. This is not a check of your whole case."

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rt_route_notes (
    row_id INTEGER PRIMARY KEY, notes_id TEXT NOT NULL, version INTEGER NOT NULL, map_id TEXT NOT NULL,
    map_version INTEGER NOT NULL, notes_json TEXT NOT NULL, notes_sha256 TEXT NOT NULL, review TEXT NOT NULL,
    recorded_at TEXT NOT NULL, UNIQUE(notes_id, version));
CREATE TABLE IF NOT EXISTS rt_done_steps (
    event_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, map_id TEXT NOT NULL, kind TEXT NOT NULL,
    step_id TEXT NOT NULL, done_on TEXT, proof_doc_id TEXT, proof_quote TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rt_service_proofs (
    proof_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, map_id TEXT NOT NULL, proof_json TEXT NOT NULL,
    proof_sha256 TEXT NOT NULL UNIQUE, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rt_urgent_checks (
    check_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, answers_json TEXT NOT NULL, level TEXT NOT NULL,
    flags_json TEXT NOT NULL, today TEXT NOT NULL, at TEXT NOT NULL);
"""
_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_LETTERS = re.compile(r"^[A-Za-z]{1,8}$")
_NOTE_KEYS = {"notes_id", "version", "map_id", "written_by", "written_on", "reviewer", "steps"}
_STEP_NOTE_KEYS = {"step_id", "phase", "explain", "file_what", "file_where", "file_how",
                   "serve_methods", "costs_and_penalties", "if_unfair"}
_EVENT_KEYS = {"kind", "step_id", "done_on", "proof_doc_id", "proof_quote"}
_PROOF_KEYS = {"step_id", "document_doc_id", "method", "served_on", "served_by", "recipient_role"}


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: an RT_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: lowercase SHA-256 hex of its UTF-8 bytes. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _real_date(value: object) -> date | None:
    """Inputs: a value. Outputs: a date if it is a real YYYY-MM-DD date, else None. Errors: none."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _whole(value: object) -> bool:
    """Inputs: a value. Outputs: True for a whole number that is not a bool. Errors: none."""
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: object, low: int, high: int) -> bool:
    """Inputs: a value and length limits. Outputs: True for text within them (not only spaces). Errors: none."""
    return isinstance(value, str) and low <= len(value) <= high and (low == 0 or bool(value.strip()))


def _exact(value: object, keys: set) -> bool:
    """Inputs: a value and a key set. Outputs: True for a dict with exactly those keys. Errors: none."""
    return isinstance(value, dict) and set(value) == keys


def _now() -> str:
    """Inputs: none. Outputs: the current UTC time as ISO text. Errors: none."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the same text. Errors: RT_BAD_TIME without an offset."""
    if not isinstance(at, str):
        raise _bad("RT_BAD_TIME", "the time must be text with an offset")
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        raise _bad("RT_BAD_TIME", "the time must be ISO 8601 with an offset") from None
    if moment.tzinfo is None:
        raise _bad("RT_BAD_TIME", "the time needs an offset such as -08:00")
    return at


def _open(db_path: str):
    """Inputs: a database path. Outputs: an open connection with this batch's tables. Errors: ValueError."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _map_of(db_path: str, map_id: object) -> dict:
    """Read the newest version of a recorded PE-1 map, read only (rule 21).

    Inputs: a database path and a map id. Outputs: the map dict. Errors: PE_UNKNOWN_MAP.
    """
    with closing(core.open_uclrcde_db(db_path)) as conn:
        has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pe_procedure_maps'").fetchone()
        row = None
        if has_table and isinstance(map_id, str):
            row = conn.execute("SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY version DESC LIMIT 1", (map_id,)).fetchone()
    if row is None:
        raise ValueError(f"PE_UNKNOWN_MAP: no procedure map {map_id!r} is recorded")
    return json.loads(row[0])


def _review_line(notes: dict | None) -> str:
    """Inputs: parsed notes or None. Outputs: their review line. Errors: none."""
    if notes is None:
        return NO_NOTES_LINE
    reviewer = notes["reviewer"]
    if reviewer["signed_off_by"] is None:
        return UNSIGNED_NOTES_LINE
    return f"Signed off by lawyer {reviewer['signed_off_by']} on {reviewer['signed_off_on']}."


def _newest_notes(db_path: str, map_id: str) -> dict | None:
    """Inputs: a database path and a map id. Outputs: the newest parsed notes for the map, or None. Errors: none."""
    with closing(_open(db_path)) as conn:
        row = conn.execute("SELECT notes_json FROM rt_route_notes WHERE map_id = ? ORDER BY row_id DESC LIMIT 1", (map_id,)).fetchone()
    return json.loads(row[0]) if row else None


def _step_note(notes: dict | None, step_id: str) -> dict | None:
    """Inputs: parsed notes and a step id. Outputs: that step's note or None. Errors: none."""
    if notes is None:
        return None
    return next((item for item in notes["steps"] if item["step_id"] == step_id), None)


# ---------------------------------------------------------------- UI-4-01

def _check_step_note(item: object, known: set, seen: set) -> dict:
    """Inputs: one step note, the map's step ids and those already seen. Outputs: the note. Errors: RT_BAD_NOTES, RT_UNKNOWN_STEP."""
    if not _exact(item, _STEP_NOTE_KEYS):
        raise _bad("RT_BAD_NOTES", "a step note needs exactly step_id, phase, explain, file_what, file_where, file_how, "
                                   "serve_methods, costs_and_penalties and if_unfair")
    if not isinstance(item["step_id"], str):
        raise _bad("RT_BAD_NOTES", "step_id must be text")
    if item["step_id"] not in known:
        raise _bad("RT_UNKNOWN_STEP", f"{item['step_id']!r} is not a step of the map")
    if item["step_id"] in seen:
        raise _bad("RT_BAD_NOTES", f"step {item['step_id']!r} has two notes")
    if item["phase"] not in PHASES:
        raise _bad("RT_BAD_NOTES", "phase must be BEGINNING, MIDDLE or END")
    explain = item["explain"]
    if not isinstance(explain, list) or not 1 <= len(explain) <= 3 or not all(_text(t, 1, 600) for t in explain):
        raise _bad("RT_BAD_NOTES", "explain is 1 to 3 texts of at most 600 characters")
    for field, high in (("file_what", 300), ("file_where", 300), ("file_how", 600)):
        if item[field] is not None and not _text(item[field], 1, high):
            raise _bad("RT_BAD_NOTES", f"{field} is text of at most {high} characters, or null")
    methods = item["serve_methods"]
    if not isinstance(methods, list) or len(methods) > 6 or not all(_text(t, 1, 120) for t in methods):
        raise _bad("RT_BAD_NOTES", "serve_methods is 0 to 6 texts of at most 120 characters")
    costs = item["costs_and_penalties"]
    if not isinstance(costs, list) or len(costs) > 6 or not all(
            _exact(c, {"text", "doc_id", "quote"}) and _text(c["text"], 1, 300) and _text(c["doc_id"], 1, 64)
            and _text(c["quote"], 1, 600) for c in costs):
        raise _bad("RT_BAD_NOTES", "costs_and_penalties is 0 to 6 of {text, doc_id, quote}")
    unfair = item["if_unfair"]
    if not isinstance(unfair, list) or len(unfair) > 4 or not all(
            _exact(u, {"text", "next_map_id"}) and _text(u["text"], 1, 300)
            and (u["next_map_id"] is None or isinstance(u["next_map_id"], str)) for u in unfair):
        raise _bad("RT_BAD_NOTES", "if_unfair is 0 to 4 of {text, next_map_id}")
    seen.add(item["step_id"])
    return item


def record_route_notes(db_path: str, notes_json: str) -> dict:
    """Record a person's route notes on a recorded map, add-only and versioned.

    Inputs: a database path and the notes as JSON text with exactly notes_id, version, map_id, written_by,
    written_on, reviewer and steps (each step note has step_id, phase, explain, file_what, file_where, file_how,
    serve_methods, costs_and_penalties and if_unfair). Every text passes the clerk check, and every cost or
    penalty needs a quote found in a locked original.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "notes_id", "version", "map_id", "map_version",
    "review", "review_line"}.
    Errors: RT_BAD_NOTES, RT_VERSION_TAKEN, RT_VERSION_GAP, RT_UNKNOWN_STEP, RT_NOT_CLERK, RT_UNSOURCED, PE_UNKNOWN_MAP.
    """
    try:
        notes = json.loads(notes_json)
    except (TypeError, ValueError):
        raise _bad("RT_BAD_NOTES", "the notes must be JSON text") from None
    if not _exact(notes, _NOTE_KEYS):
        raise _bad("RT_BAD_NOTES", "the notes need exactly notes_id, version, map_id, written_by, written_on, reviewer and steps")
    if not isinstance(notes["notes_id"], str) or not _ID.match(notes["notes_id"]):
        raise _bad("RT_BAD_NOTES", "notes_id is 1 to 64 letters, digits, dot, underscore or hyphen")
    if not _whole(notes["version"]) or notes["version"] < 1:
        raise _bad("RT_BAD_NOTES", "version is a whole number from 1")
    if not isinstance(notes["written_by"], str) or not _LETTERS.match(notes["written_by"]) or _real_date(notes["written_on"]) is None:
        raise _bad("RT_BAD_NOTES", "written_by is 1 to 8 letters and written_on a real date")
    reviewer = notes["reviewer"]
    if not _exact(reviewer, {"signed_off_by", "signed_off_on"}) or (reviewer["signed_off_by"] is None) != (reviewer["signed_off_on"] is None):
        raise _bad("RT_BAD_NOTES", "reviewer is signed_off_by and signed_off_on, both null or both set")
    if reviewer["signed_off_by"] is not None and (not isinstance(reviewer["signed_off_by"], str)
                                                 or not _LETTERS.match(reviewer["signed_off_by"])
                                                 or _real_date(reviewer["signed_off_on"]) is None):
        raise _bad("RT_BAD_NOTES", "signed_off_by is 1 to 8 letters and signed_off_on a real date")
    procedure_map = _map_of(db_path, notes["map_id"])
    known = {step["step_id"] for step in procedure_map["steps"]}
    if not isinstance(notes["steps"], list) or len(notes["steps"]) > len(known):
        raise _bad("RT_BAD_NOTES", "steps is a list with at most one note per step of the map")
    seen: set = set()
    for item in notes["steps"]:
        _check_step_note(item, known, seen)
    for item in notes["steps"]:
        texts = list(item["explain"]) + list(item["serve_methods"]) + [item[f] for f in ("file_what", "file_where", "file_how") if item[f]]
        texts += [c["text"] for c in item["costs_and_penalties"]] + [u["text"] for u in item["if_unfair"]]
        for text in texts:
            if clerk.check_clerk_text(text)["status"] != "CLERK_SAFE":
                raise _bad("RT_NOT_CLERK", "a note predicts an outcome, profiles a judge or gives advice")
        for cost in item["costs_and_penalties"]:
            try:
                found = sources.verify_quote_in_locked_document(db_path, cost["doc_id"], cost["quote"])["verified"]
            except ValueError:
                found = False
            if not found:
                raise _bad("RT_UNSOURCED", "a cost or penalty needs a quote found in a locked document")
        for unfair in item["if_unfair"]:
            if unfair["next_map_id"] is not None:
                _map_of(db_path, unfair["next_map_id"])
    digest = _sha(_canonical(notes))
    review = "NOT CHECKED" if reviewer["signed_off_by"] is None else "SIGNED"
    with closing(_open(db_path)) as conn:
        newest = conn.execute("SELECT MAX(version) FROM rt_route_notes WHERE notes_id = ?", (notes["notes_id"],)).fetchone()[0] or 0
        existing = conn.execute("SELECT notes_sha256, map_version FROM rt_route_notes WHERE notes_id = ? AND version = ?",
                                (notes["notes_id"], notes["version"])).fetchone()
        if existing is not None and existing[0] != digest:
            raise _bad("RT_VERSION_TAKEN", "that notes id and version are already recorded with other content")
        if existing is None and notes["version"] != newest + 1:
            raise _bad("RT_VERSION_GAP", f"the next version of these notes is {newest + 1}")
        status, map_version = "ALREADY_RECORDED", existing[1] if existing else procedure_map["version"]
        if existing is None:
            conn.execute("INSERT INTO rt_route_notes (notes_id, version, map_id, map_version, notes_json, notes_sha256, review, recorded_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (notes["notes_id"], notes["version"], notes["map_id"], map_version, _canonical(notes), digest, review, _now()))
            conn.commit()
            status = "RECORDED"
    return {"status": status, "notes_id": notes["notes_id"], "version": notes["version"], "map_id": notes["map_id"],
            "map_version": map_version, "review": review, "review_line": _review_line(notes)}


# ---------------------------------------------------------------- UI-4-02

def _done_list(db_path: str, case_id: str, map_id: str) -> list:
    """Replay the done-step events of a matter on a map. Inputs: db path, matter, map. Outputs: a PE-1 done list. Errors: none."""
    done: list = []
    with closing(_open(db_path)) as conn:
        rows = conn.execute("SELECT kind, step_id, done_on, proof_doc_id, proof_quote FROM rt_done_steps "
                            "WHERE case_id = ? AND map_id = ? ORDER BY event_id", (case_id, map_id)).fetchall()
    for kind, step_id, done_on, doc_id, quote in rows:
        position = next((i for i, item in enumerate(done) if item["step_id"] == step_id), None)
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


def record_done_step(db_path: str, case_id: str, map_id: str, event: dict, at: str) -> dict:
    """Keep a matter's progress on a map, so the route remembers where the person is (add-only).

    Inputs: a database path, a registered matter id, a map id, an event exactly
    {"kind": "DONE" or "UNDONE", "step_id", "done_on", "proof_doc_id", "proof_quote"} (the last three null for UNDONE)
    and a time with an offset. The new done list is checked by the procedure checker before anything is stored.
    Outputs: {"event_id", "done_steps"}.
    Errors: RT_BAD_EVENT, RT_BAD_TIME, and PE_ errors from the procedure checker unchanged.
    """
    procedure_map = _map_of(db_path, map_id)
    if not _exact(event, _EVENT_KEYS) or event["kind"] not in ("DONE", "UNDONE") or not isinstance(event["step_id"], str):
        raise _bad("RT_BAD_EVENT", "an event is exactly kind, step_id, done_on, proof_doc_id and proof_quote")
    if event["step_id"] not in {step["step_id"] for step in procedure_map["steps"]}:
        raise _bad("RT_BAD_EVENT", "that step is not in the map")
    _check_time(at)
    current = _done_list(db_path, case_id, map_id)
    if event["kind"] == "UNDONE":
        if any(event[key] is not None for key in ("done_on", "proof_doc_id", "proof_quote")):
            raise _bad("RT_BAD_EVENT", "an UNDONE event has null done_on, proof_doc_id and proof_quote")
        if not any(item["step_id"] == event["step_id"] for item in current):
            raise _bad("RT_BAD_EVENT", "that step is not marked done")
        proposed = [item for item in current if item["step_id"] != event["step_id"]]
    else:
        if _real_date(event["done_on"]) is None:
            raise _bad("RT_BAD_EVENT", "done_on must be a real date written YYYY-MM-DD")
        if any(event[key] is not None and not isinstance(event[key], str) for key in ("proof_doc_id", "proof_quote")):
            raise _bad("RT_BAD_EVENT", "proof_doc_id and proof_quote are text or null")
        entry = {key: event[key] for key in ("step_id", "done_on", "proof_doc_id", "proof_quote")}
        proposed = [entry if item["step_id"] == event["step_id"] else item for item in current]
        if not any(item["step_id"] == event["step_id"] for item in current):
            proposed.append(entry)
    procedure.check_procedure_progress(db_path, case_id, map_id, proposed)
    with closing(_open(db_path)) as conn:
        cursor = conn.execute("INSERT INTO rt_done_steps (case_id, map_id, kind, step_id, done_on, proof_doc_id, proof_quote, at) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                              (case_id, map_id, event["kind"], event["step_id"], event["done_on"], event["proof_doc_id"], event["proof_quote"], at))
        conn.commit()
        event_id = cursor.lastrowid
    return {"event_id": event_id, "done_steps": proposed}


def _document_title(db_path: str, doc_id: str) -> str:
    """Inputs: a database path and a document id. Outputs: the document's title, or the id if it is not found. Errors: none."""
    with closing(core.open_uclrcde_db(db_path)) as conn:
        row = conn.execute("SELECT title FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return row[0] if row else doc_id


def _state_of(step_id: str, progress: dict, done_ids: set) -> str:
    """Inputs: a step id, PE-1's result and the done ids. Outputs: DONE, NEXT, LATER, MISSING, OUT_OF_ORDER or UNPROVEN. Errors: none."""
    if step_id in done_ids:
        if any(item["step_id"] == step_id for item in progress["out_of_order"]):
            return "OUT_OF_ORDER"
        if any(item["step_id"] == step_id for item in progress["unproven"]):
            return "UNPROVEN"
        return "DONE"
    if step_id in progress["missing"]:
        return "MISSING"
    if progress["next_step"] and progress["next_step"]["step_id"] == step_id:
        return "NEXT"
    return "LATER"


def _flowchart(steps: list) -> dict:
    """Lay out the three-band flowchart. Inputs: the view's step entries in map order. Outputs: the flowchart dict. Errors: none."""
    boxes: list = []
    bottom = None
    for phase in PHASES:
        members = [s for s in steps if (s["phase"] if s["phase"] != NOT_SET else "MIDDLE") == phase]
        for index, step in enumerate(members):
            if bottom is None:
                top = 16
            elif index == 0:
                top = bottom + 32
            else:
                top = bottom + 16
            bottom = top + 48
            boxes.append({"step_id": step["step_id"], "x": 30, "y": top, "w": 300, "h": 48,
                          "label": f"{step['name']} ({step['state']})", "state": step["state"]})
    arrows = [{"from": steps[i]["step_id"], "to": steps[i + 1]["step_id"]} for i in range(len(steps) - 1)]
    return {"width": 360, "height": (bottom + 16) if bottom is not None else 32, "boxes": boxes, "arrows": arrows}


def build_route_view(db_path: str, case_id: str, map_id: str) -> dict:
    """Show a matter's route: where the person is, each step, a flowchart and the Verify list.

    Inputs: a database path, a registered matter id and a map id.
    Outputs: {"where_you_are", "steps", "flowchart", "verify", "map_review_line", "notes_review_line", "notice", "ai_used": False}.
    Errors: PE_ errors from the procedure checker unchanged (for example PE_UNKNOWN_MAP, PE_UNKNOWN_MATTER).
    """
    procedure_map = _map_of(db_path, map_id)
    done = _done_list(db_path, case_id, map_id)
    progress = procedure.check_procedure_progress(db_path, case_id, map_id, done)
    notes = _newest_notes(db_path, map_id)
    done_ids = {item["step_id"] for item in done}
    steps = []
    for step in procedure_map["steps"]:
        note = _step_note(notes, step["step_id"])
        costs = [{"text": c["text"], "document_title": _document_title(db_path, c["doc_id"]), "quote": c["quote"]}
                 for c in (note["costs_and_penalties"] if note else [])]
        steps.append({
            "step_id": step["step_id"], "name": step["name"], "phase": note["phase"] if note else NOT_SET,
            "state": _state_of(step["step_id"], progress, done_ids),
            "explain": list(note["explain"]) if note else [],
            "costs_and_penalties": costs or [{"line": NO_COST_LINE}],
            "if_unfair": [dict(u) for u in note["if_unfair"]] if note else [],
        })
    verify_done = []
    for item in done:
        step = next(s for s in procedure_map["steps"] if s["step_id"] == item["step_id"])
        gap = next((u["reason"] for u in progress["unproven"] if u["step_id"] == item["step_id"]), None)
        if step["proof"] != "DOCUMENT":
            result, reason = "NO PROOF NEEDED", ""
        elif gap is None:
            result, reason = "PROVEN", ""
        else:
            result, reason = "NOT PROVEN", gap
        verify_done.append({"step_id": item["step_id"], "result": result, "reason": reason,
                            "line": f"{item['step_id']}: {result}" + (f" ({reason})" if reason else "")})
    return {
        "where_you_are": progress["next_step"] if progress["next_step"] else "All steps are done.",
        "steps": steps,
        "flowchart": _flowchart(steps),
        "verify": {"done": verify_done, "lines": [v["line"] for v in verify_done], "missing": progress["missing"],
                   "out_of_order": progress["out_of_order"], "all_steps_checked": progress["status"] == "COMPLETE"},
        "map_review_line": progress["review_line"], "notes_review_line": _review_line(notes),
        "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }


# ---------------------------------------------------------------- UI-4-03

def _filing_base_items(db_path: str, case_id: str, map_id: str, step_id: str) -> tuple:
    """The base checklist items of a step's filing checklist.

    Inputs: a database path, a matter, a map and a step id.
    Outputs: a tuple of (item_id, text): N1, N2... for PE-1's needs, then SV when the notes list a service method.
    Errors: RT_UNKNOWN_STEP and PE_ errors unchanged.
    """
    procedure_map = _map_of(db_path, map_id)
    if step_id not in {step["step_id"] for step in procedure_map["steps"]}:
        raise _bad("RT_UNKNOWN_STEP", f"{step_id!r} is not a step of the map")
    progress = procedure.check_procedure_progress(db_path, case_id, map_id, _done_list(db_path, case_id, map_id))
    needs = [item["need"] for item in progress["needs_to_confirm"] if item["step_id"] == step_id]
    base = [(f"N{index}", need) for index, need in enumerate(needs, start=1)]
    note = _step_note(_newest_notes(db_path, map_id), step_id)
    if note and note["serve_methods"]:
        base.append(("SV", "Proof of service is recorded."))
    return tuple(base)


def build_filing_guide(db_path: str, case_id: str, map_id: str, step_id: str | None = None) -> dict:
    """Tell the person what to file, when, where and how for a step, with a checklist.

    Inputs: a database path, a registered matter id, a map id and an optional step id (the next step if omitted).
    Outputs: {"status": "ALL_DONE"} when every step is done, else {"status": "OK", "step_id", "name", "what", "where",
    "how", "when", "next_after", "needs", "checklist", "explore", "review_lines", "notice", "ai_used": False}.
    Only the checked court-day count gives a date; otherwise "when" says it is NOT_CHECKED.
    Errors: RT_UNKNOWN_STEP; PE_ and CD_ errors unchanged.
    """
    procedure_map = _map_of(db_path, map_id)
    done = _done_list(db_path, case_id, map_id)
    progress = procedure.check_procedure_progress(db_path, case_id, map_id, done)
    names = [step["step_id"] for step in procedure_map["steps"]]
    if step_id is None:
        if progress["next_step"] is None:
            return {"status": "ALL_DONE"}
        step_id = progress["next_step"]["step_id"]
    if step_id not in names:
        raise _bad("RT_UNKNOWN_STEP", f"{step_id!r} is not a step of the map")
    index = names.index(step_id)
    notes = _newest_notes(db_path, map_id)
    note = _step_note(notes, step_id)
    counted = court_days.count_court_day_deadlines(db_path, map_id, done)
    entry = next((d for d in counted["deadlines"] if d["step_id"] == step_id), None)
    if entry is None:
        when = {"status": "NO_DEADLINE", "line": NO_DEADLINE_LINE}
    elif entry["status"] == "COUNTED":
        extra = next((u["lines"] for u in counted["uncertain_in_period"] if u["step_id"] == step_id), [])
        when = {"status": "COUNTED", "line": entry["line"], "uncertain_lines": list(extra)}
    else:
        when = {"status": entry["status"], "line": entry["reason"]}
    base = _filing_base_items(db_path, case_id, map_id, step_id)
    following = procedure_map["steps"][index + 1] if index + 1 < len(names) else None
    return {
        "status": "OK", "step_id": step_id, "name": procedure_map["steps"][index]["name"],
        "what": (note or {}).get("file_what") or NOT_IN_NOTES,
        "where": (note or {}).get("file_where") or NOT_IN_NOTES,
        "how": (note or {}).get("file_how") or NOT_IN_NOTES,
        "when": when,
        "next_after": {"step_id": following["step_id"], "name": following["name"]} if following else None,
        "needs": [item["need"] for item in progress["needs_to_confirm"] if item["step_id"] == step_id],
        "checklist": ui.build_checklist_state(db_path, case_id, "filing-" + step_id, base),
        "explore": list(note["explain"]) if note else [],
        "review_lines": [progress["review_line"], _review_line(notes)],
        "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }


# ---------------------------------------------------------------- UI-4-04

def _matter_exists(db_path: str, case_id: object) -> bool:
    """Inputs: a database path and a matter id. Outputs: True when the matter is registered. Errors: none."""
    if not isinstance(case_id, str):
        return False
    with closing(core.open_uclrcde_db(db_path)) as conn:
        return conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone() is not None


def record_service_proof(db_path: str, case_id: str, map_id: str, proof: dict, at: str) -> dict:
    """Record one service the person did, exactly as entered (add-only); no service date is ever worked out.

    Inputs: a database path, a registered matter id, a map id, a proof exactly {"step_id", "document_doc_id", "method",
    "served_on", "served_by", "recipient_role"} and a time with an offset. The method must be one the newest route
    notes list for that step, and the document must be locked in this matter.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "proof_id", "line"}.
    Errors: RT_BAD_PROOF, RT_UNKNOWN_DOC, RT_BAD_METHOD, RT_BAD_TIME, RT_UNKNOWN_MATTER, PE_UNKNOWN_MAP.
    """
    procedure_map = _map_of(db_path, map_id)
    if not _exact(proof, _PROOF_KEYS):
        raise _bad("RT_BAD_PROOF", "a proof is exactly step_id, document_doc_id, method, served_on, served_by and recipient_role")
    if (not isinstance(proof["step_id"], str) or proof["step_id"] not in {s["step_id"] for s in procedure_map["steps"]}
            or not _text(proof["document_doc_id"], 1, 64) or not _text(proof["method"], 1, 120)
            or _real_date(proof["served_on"]) is None or not isinstance(proof["served_by"], str)
            or not _LETTERS.match(proof["served_by"]) or not _text(proof["recipient_role"], 1, 60)):
        raise _bad("RT_BAD_PROOF", "check the step, document, method, date (YYYY-MM-DD), 1 to 8 letters for served_by and the role")
    _check_time(at)
    if not _matter_exists(db_path, case_id):
        raise _bad("RT_UNKNOWN_MATTER", "that matter is not registered")
    with closing(core.open_uclrcde_db(db_path)) as conn:
        document = conn.execute("SELECT title FROM source_documents WHERE doc_id = ? AND case_id = ?",
                                (proof["document_doc_id"], case_id)).fetchone()
    if document is None:
        raise _bad("RT_UNKNOWN_DOC", "that document is not locked in this matter")
    note = _step_note(_newest_notes(db_path, map_id), proof["step_id"])
    if not note or not note["serve_methods"]:
        raise _bad("RT_BAD_METHOD", "the route notes list no service method for this step")
    if proof["method"] not in note["serve_methods"]:
        raise _bad("RT_BAD_METHOD", "that method is not one the route notes list for this step")
    text = _canonical({"case_id": case_id, "map_id": map_id, "proof": proof})
    digest = _sha(text)
    line = (f"You entered: {document[0]} was served by {proof['method']} on {proof['served_on']} "
            f"to the {proof['recipient_role']}, by {proof['served_by']}.\n"
            "To count what follows, mark the step done in the court route.")
    with closing(_open(db_path)) as conn:
        found = conn.execute("SELECT proof_id FROM rt_service_proofs WHERE proof_sha256 = ?", (digest,)).fetchone()
        if found:
            return {"status": "ALREADY_RECORDED", "proof_id": found[0], "line": line}
        cursor = conn.execute("INSERT INTO rt_service_proofs (case_id, map_id, proof_json, proof_sha256, at) VALUES (?, ?, ?, ?, ?)",
                              (case_id, map_id, _canonical(proof), digest, at))
        conn.commit()
        return {"status": "RECORDED", "proof_id": cursor.lastrowid, "line": line}


def list_service_proofs(db_path: str, case_id: str) -> dict:
    """List every service proof of a matter, in order.

    Inputs: a database path and a registered matter id.
    Outputs: {"case_id", "proofs": [{"proof_id", "map_id", "proof", "at"}]}.
    Errors: RT_UNKNOWN_MATTER.
    """
    if not _matter_exists(db_path, case_id):
        raise _bad("RT_UNKNOWN_MATTER", "that matter is not registered")
    with closing(_open(db_path)) as conn:
        rows = conn.execute("SELECT proof_id, map_id, proof_json, at FROM rt_service_proofs WHERE case_id = ? ORDER BY proof_id", (case_id,)).fetchall()
    return {"case_id": case_id, "proofs": [{"proof_id": r[0], "map_id": r[1], "proof": json.loads(r[2]), "at": r[3]} for r in rows]}


# ---------------------------------------------------------------- UI-4-05

def _years_text(years: list) -> str:
    """Inputs: a list of years. Outputs: text such as '2026 and 2027'. Errors: none."""
    names = [str(year) for year in years]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _court_days_left(db_path: str, jurisdiction: str, today: date, last_day: date) -> tuple:
    """Count the court days after today up to the last day, an uncertain day counting as closed.

    Inputs: a database path, a jurisdiction, today and a last day on or after it.
    Outputs: (count, None) or (None, years text) when no complete court-day check covers the period.
    Errors: none.
    """
    years = list(range(today.year, last_day.year + 1))
    try:
        built = court_days.build_court_day_table(db_path, jurisdiction, today.isoformat(), last_day.isoformat())
    except ValueError:
        return None, _years_text(years)
    if built["status"] != "VERIFIED":
        return None, _years_text(built["missing_years"] or years)
    table = built["table"]
    closed = set(table["closed_dates"]) | {item["date"] for item in built["uncertain_dates"]}
    count, day = 0, today
    while day < last_day:
        day += timedelta(days=1)
        if day.weekday() not in table["closed_weekdays"] and day.isoformat() not in closed:
            count += 1
    return count, None


def check_urgent_help(db_path: str, case_id: str, map_id: str, answers: dict, today: str, settings: dict) -> dict:
    """Flag urgent signs and close deadlines in plain words.

    Inputs: a database path, a registered matter id, a map id, answers with exactly the four keys of URGENT_QUESTIONS
    (each YES, NO or NOT_SURE; NOT_SURE counts like YES), today as a real date and settings, {} or {"warn_court_days": 1 to 30}
    (default 7). A counted last day is flagged when the court days left are at most the setting (an uncertain day counts as
    closed) or when it has passed, or when the days left cannot be counted.
    Outputs: {"check_id", "level": "URGENT" or "NONE", "flags": [{"code", "line"}], "line", "notice", "ai_used": False}.
    Errors: RT_BAD_ANSWERS, RT_BAD_SETTINGS, RT_BAD_DATE; PE_ and CD_ errors unchanged.
    """
    if not _exact(answers, set(URGENT_QUESTIONS)) or any(value not in ("YES", "NO", "NOT_SURE") for value in answers.values()):
        raise _bad("RT_BAD_ANSWERS", "answer liberty, children, contempt and strike with YES, NO or NOT_SURE")
    if not isinstance(settings, dict) or set(settings) - {"warn_court_days"}:
        raise _bad("RT_BAD_SETTINGS", 'settings is {} or {"warn_court_days": 1 to 30}')
    warn = settings.get("warn_court_days", 7)
    if not _whole(warn) or not 1 <= warn <= 30:
        raise _bad("RT_BAD_SETTINGS", "warn_court_days is a whole number from 1 to 30")
    today_date = _real_date(today)
    if today_date is None:
        raise _bad("RT_BAD_DATE", "today must be a real date written YYYY-MM-DD")
    procedure_map = _map_of(db_path, map_id)
    done = _done_list(db_path, case_id, map_id)
    procedure.check_procedure_progress(db_path, case_id, map_id, done)
    flags = [{"code": key, "line": f'Urgent sign: "{URGENT_QUESTIONS[key]}" You answered {answers[key]}.'}
             for key in URGENT_QUESTIONS if answers[key] in ("YES", "NOT_SURE")]
    names = {step["step_id"]: step["name"] for step in procedure_map["steps"]}
    for entry in court_days.count_court_day_deadlines(db_path, map_id, done)["deadlines"]:
        if entry["status"] != "COUNTED":
            continue
        last_day = date.fromisoformat(entry["last_day"])
        label = f"{names[entry['step_id']]} ({entry['step_id']})"
        if last_day < today_date:
            flags.append({"code": "DEADLINE_PASSED", "line": f"{label}: the counted last day {entry['last_day']} has passed. Check the court's own rule {entry['rule_ref']}."})
            continue
        left, missing = _court_days_left(db_path, procedure_map["jurisdiction"], today_date, last_day)
        if left is None:
            flags.append({"code": "DEADLINE_NOT_COUNTED", "line": f"{label}: the court days left before {entry['last_day']} could not be counted (no complete court-day check for {missing})."})
        elif left <= warn:
            flags.append({"code": "DEADLINE_NEAR", "line": f"{label}: {left} court days are left before {entry['last_day']} (an uncertain day counts as closed). Check the court's own rule {entry['rule_ref']}."})
    level = "URGENT" if flags else "NONE"
    with closing(_open(db_path)) as conn:
        cursor = conn.execute("INSERT INTO rt_urgent_checks (case_id, answers_json, level, flags_json, today, at) VALUES (?, ?, ?, ?, ?, ?)",
                              (case_id, _canonical(answers), level, _canonical(flags), today, _now()))
        conn.commit()
        check_id = cursor.lastrowid
    return {"check_id": check_id, "level": level, "flags": flags, "line": URGENT_YES_LINE if flags else URGENT_NONE_LINE,
            "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}


def _reply(status: int, body: object) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, "body": data}


def _query_of(request: dict, required: tuple, optional: tuple = ()) -> dict:
    """Inputs: a request, required and optional query keys. Outputs: the query. Errors: ValueError for a missing or extra key."""
    query = request.get("query") or {}
    if not isinstance(query, dict) or not set(required) <= set(query) or set(query) - set(required) - set(optional):
        raise ValueError("the request needs exactly these query keys: " + ", ".join(required + optional))
    return query


def _body_of(request: dict, keys: tuple) -> dict:
    """Inputs: a request and the exact body keys. Outputs: the body. Errors: ValueError for a missing or extra key."""
    body = request.get("body")
    if not isinstance(body, dict) or set(body) != set(keys):
        raise ValueError("the request needs exactly these keys: " + ", ".join(keys))
    return body


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/route/.

    Inputs: the config (db_path) and a request {"method", "path" (after /api/legal/route), "query", "body"}:
    GET view, POST done, POST notes, GET filing, POST checklist, POST service, GET service and POST urgent.
    Outputs: {"http_status", "headers", "body"}; 400 for a ValueError, 404 for an unknown path, 405 for a wrong method.
    Errors: none raised for bad input.
    """
    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    gets, posts = ("/view", "/filing", "/service"), ("/done", "/notes", "/checklist", "/service", "/urgent")
    if path not in gets and path not in posts:
        return _reply(404, {"status": "NOT_FOUND", "reason": "no such route address"})
    if not (method == "GET" and path in gets or method == "POST" and path in posts):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + str(method)})
    try:
        if method == "GET":
            if path == "/view":
                query = _query_of(request, ("case_id", "map_id"))
                result = build_route_view(db, query["case_id"], query["map_id"])
            elif path == "/filing":
                query = _query_of(request, ("case_id", "map_id"), ("step_id",))
                result = build_filing_guide(db, query["case_id"], query["map_id"], query.get("step_id") or None)
            else:
                result = list_service_proofs(db, _query_of(request, ("case_id",))["case_id"])
        elif path == "/done":
            body = _body_of(request, ("case_id", "map_id", "event", "at"))
            result = record_done_step(db, body["case_id"], body["map_id"], body["event"], body["at"])
        elif path == "/notes":
            result = record_route_notes(db, _body_of(request, ("notes_json",))["notes_json"])
        elif path == "/checklist":
            body = _body_of(request, ("case_id", "map_id", "step_id", "event", "at"))
            base = _filing_base_items(db, body["case_id"], body["map_id"], body["step_id"])
            result = ui.record_checklist_event(db, body["case_id"], "filing-" + body["step_id"], body["event"], body["at"], base)
        elif path == "/service":
            body = _body_of(request, ("case_id", "map_id", "proof", "at"))
            result = record_service_proof(db, body["case_id"], body["map_id"], body["proof"], body["at"])
        else:
            body = _body_of(request, ("case_id", "map_id", "answers", "today", "settings"))
            result = check_urgent_help(db, body["case_id"], body["map_id"], body["answers"], body["today"], body["settings"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)


# ---------------------------------------------------------------- B25 job 1: urgent help never needs a court route
# Existing bytes above are unchanged; this later definition replaces the earlier one when the module loads.
# On a fresh install there is no court route, and the check ended in PE_UNKNOWN_MAP for a person who had just said
# they could be jailed. The four answers are now always answered; only the deadline part needs a route.

DEADLINES_NOT_CHECKED_LINE = "Deadlines were NOT CHECKED: no court route is loaded for this case. Check your papers for a date."
_B25_PREV_URGENT = check_urgent_help


def check_urgent_help(db_path: str, case_id: str, map_id: str, answers: dict, today: str, settings: dict) -> dict:
    """Flag urgent signs in plain words, with or without a court route.

    Inputs: as the earlier check_urgent_help; map_id may also be blank or name no recorded map.
    Outputs: as before, plus "deadlines_checked". With no route, only the four answers are used and "line" says so.
    Errors: RT_BAD_ANSWERS, RT_BAD_SETTINGS, RT_BAD_DATE; RT_UNKNOWN_MATTER for a case that is not registered.
    """
    try:
        return {**_B25_PREV_URGENT(db_path, case_id, map_id, answers, today, settings), "deadlines_checked": True}
    except ValueError as error:
        if not str(error).startswith("PE_UNKNOWN_MAP"):
            raise
    flags = [{"code": key, "line": f'Urgent sign: "{URGENT_QUESTIONS[key]}" You answered {answers[key]}.'}
             for key in URGENT_QUESTIONS if answers[key] in ("YES", "NOT_SURE")]
    level = "URGENT" if flags else "NONE"
    if not _matter_exists(db_path, case_id):
        raise _bad("RT_UNKNOWN_MATTER", f"no matter {case_id!r} is registered")
    with closing(_open(db_path)) as conn:
        cursor = conn.execute("INSERT INTO rt_urgent_checks (case_id, answers_json, level, flags_json, today, at) VALUES (?, ?, ?, ?, ?, ?)",
                              (case_id, _canonical(answers), level, _canonical(flags), today, _now()))
        conn.commit()
        check_id = cursor.lastrowid
    line = (URGENT_YES_LINE if flags else URGENT_NONE_LINE) + " " + DEADLINES_NOT_CHECKED_LINE
    return {"check_id": check_id, "level": level, "flags": flags, "line": line, "deadlines_checked": False,
            "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}
