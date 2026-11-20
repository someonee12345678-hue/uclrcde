"""Procedure checker, A to Z (Batch PE-1).

Keeps person-written procedure maps (plain JSON shaped like a DMN 1.6 model),
reads their decision tables, checks a matter's done steps against a map for
order and proof, and counts court days only from a person-verified table.
The tool gives legal information only, never advice or a predicted outcome.
No AI model is called, no network is opened and no file is written here.

Inputs: a database path and plain values, as each function says.
Outputs: plain dicts. Errors: bad input raises ValueError whose message
starts with a PE_ code; check results are returned, not raised.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_sources as sources

UNSIGNED_REVIEW_LINE = "Not checked by a lawyer: this procedure map has no lawyer sign-off."

_ID = re.compile(r"[A-Za-z0-9._-]+")
_LETTERS = re.compile(r"[A-Za-z]{1,8}")
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")
_MAP_KEYS = {
    "map_id", "version", "matter_type", "jurisdiction", "title", "written_by",
    "written_on", "reviewer", "steps", "decision_tables",
}
_TYPE_REFS = ("string", "boolean", "number")
_TABLE_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS pe_procedure_maps("
    "row_id INTEGER PRIMARY KEY, map_id TEXT NOT NULL, version INTEGER NOT NULL, "
    "matter_type TEXT NOT NULL, map_json TEXT NOT NULL, map_sha256 TEXT NOT NULL, "
    "review TEXT NOT NULL, recorded_at TEXT NOT NULL, UNIQUE(map_id, version))"
)
_COURT_TABLE_KEYS = {
    "status", "jurisdiction", "source", "verified_by", "verified_on",
    "covers_from", "covers_to", "closed_weekdays", "closed_dates",
}


def _bad(code: str, detail: str) -> ValueError:
    """Build the ValueError for a PE_ code. Inputs: code and detail. Outputs: the error."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Canonical JSON text. Inputs: a JSON value. Outputs: text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _is_whole(value: object) -> bool:
    """True for a whole number that is not a bool. Inputs: any value."""
    return type(value) is int


def _is_number(value: object) -> bool:
    """True for a finite number that is not a bool. Inputs: any value."""
    return type(value) in (int, float) and math.isfinite(value)


def _is_text(value: object, low: int, high: int) -> bool:
    """True for non-blank text whose length is low..high. Inputs: any value and limits."""
    return isinstance(value, str) and low <= len(value) <= high and bool(value.strip())


def _real_date(value: object) -> date | None:
    """A real date written YYYY-MM-DD, or None. Inputs: any value."""
    if not isinstance(value, str) or not _DATE_TEXT.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _exact_keys(value: object, keys: set[str], optional: set[str] | None = None) -> bool:
    """True when value is a dict with exactly keys (plus any optional ones)."""
    if not isinstance(value, dict):
        return False
    found = set(value)
    return keys <= found <= (keys | (optional or set()))


def _reject_constant(name: str) -> None:
    """Refuse NaN and Infinity in JSON text. Inputs: the constant. Errors: ValueError."""
    raise ValueError(f"{name} is not allowed")


def _check_steps(steps: object) -> None:
    """Check the step list of a map. Inputs: the value. Errors: PE_BAD_MAP."""
    if not isinstance(steps, list) or not 2 <= len(steps) <= 60:
        raise _bad("PE_BAD_MAP", "steps must be a list of 2 to 60 steps")
    seen_ids: list[str] = []
    seen_names: set[str] = set()
    for step in steps:
        if not _exact_keys(step, {"step_id", "name", "needs", "proof"}, {"deadline"}):
            raise _bad("PE_BAD_MAP", "a step must have exactly step_id, name, needs, proof and an optional deadline")
        step_id = step["step_id"]
        if not isinstance(step_id, str) or len(step_id) > 32 or not _ID.fullmatch(step_id):
            raise _bad("PE_BAD_MAP", "step_id must be 1 to 32 letters, digits, '.', '_' or '-'")
        if step_id in seen_ids:
            raise _bad("PE_BAD_MAP", f"step_id {step_id!r} is used twice")
        name = step["name"]
        if not _is_text(name, 1, 120) or name != name.strip():
            raise _bad("PE_BAD_MAP", "a step name must be 1 to 120 characters with no leading or trailing spaces")
        if name in seen_names:
            raise _bad("PE_BAD_MAP", f"step name {name!r} is used twice")
        needs = step["needs"]
        if not isinstance(needs, list) or len(needs) > 10:
            raise _bad("PE_BAD_MAP", "needs must be a list of 0 to 10 texts")
        for need in needs:
            if not _is_text(need, 1, 120):
                raise _bad("PE_BAD_MAP", "each need must be 1 to 120 characters")
            if need.startswith("step:") and need[5:] not in seen_ids:
                raise _bad("PE_BAD_MAP", f"need {need!r} does not name an earlier step")
        if step["proof"] not in ("DOCUMENT", "NONE"):
            raise _bad("PE_BAD_MAP", "proof must be DOCUMENT or NONE")
        if "deadline" in step:
            deadline = step["deadline"]
            if not _exact_keys(deadline, {"counted_from", "court_days", "rule_ref"}):
                raise _bad("PE_BAD_MAP", "a deadline must have exactly counted_from, court_days and rule_ref")
            if deadline["counted_from"] not in seen_ids:
                raise _bad("PE_BAD_MAP", "counted_from must name an earlier step")
            if not _is_whole(deadline["court_days"]) or not 1 <= deadline["court_days"] <= 365:
                raise _bad("PE_BAD_MAP", "court_days must be a whole number from 1 to 365")
            if not _is_text(deadline["rule_ref"], 1, 120):
                raise _bad("PE_BAD_MAP", "rule_ref must be 1 to 120 characters")
        seen_ids.append(step_id)
        seen_names.add(name)


def _check_entry(entry: object, type_ref: str) -> bool:
    """True when a rule input entry is '-' or one value of its type."""
    if entry == "-" and isinstance(entry, str):
        return True
    if type_ref == "string":
        return isinstance(entry, str)
    if type_ref == "boolean":
        return isinstance(entry, bool)
    return _is_number(entry)


def _check_table(table: object) -> None:
    """Check one decision table. Inputs: the value. Errors: PE_BAD_MAP."""
    if not _exact_keys(table, {"id", "name", "hitPolicy", "inputs", "outputs", "rules"}):
        raise _bad("PE_BAD_MAP", "a table must have exactly id, name, hitPolicy, inputs, outputs and rules")
    if not _is_text(table["id"], 1, 120) or not _is_text(table["name"], 1, 120):
        raise _bad("PE_BAD_MAP", "a table needs an id and a name of 1 to 120 characters")
    if table["hitPolicy"] not in ("FIRST", "UNIQUE"):
        raise _bad("PE_BAD_MAP", "hitPolicy must be FIRST or UNIQUE")
    inputs, outputs, rules = table["inputs"], table["outputs"], table["rules"]
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 10:
        raise _bad("PE_BAD_MAP", "a table needs 1 to 10 inputs")
    if not isinstance(outputs, list) or not 1 <= len(outputs) <= 5:
        raise _bad("PE_BAD_MAP", "a table needs 1 to 5 outputs")
    for column, allowed in [(item, _TYPE_REFS) for item in inputs] + [(item, ("string",)) for item in outputs]:
        if not _exact_keys(column, {"id", "name", "typeRef"}):
            raise _bad("PE_BAD_MAP", "an input or output must have exactly id, name and typeRef")
        if not _is_text(column["id"], 1, 120) or not _is_text(column["name"], 1, 120):
            raise _bad("PE_BAD_MAP", "an input or output needs an id and a name of 1 to 120 characters")
        if column["typeRef"] not in allowed:
            raise _bad("PE_BAD_MAP", f"typeRef {column['typeRef']!r} is not allowed here")
    for columns, label in ((inputs, "input"), (outputs, "output")):
        if len({item["name"] for item in columns}) != len(columns):
            raise _bad("PE_BAD_MAP", f"{label} names must be different within a table")
    if not isinstance(rules, list) or not 1 <= len(rules) <= 100:
        raise _bad("PE_BAD_MAP", "a table needs 1 to 100 rules")
    rule_ids: set[str] = set()
    for rule in rules:
        if not _exact_keys(rule, {"id", "inputEntries", "outputEntries"}, {"description"}):
            raise _bad("PE_BAD_MAP", "a rule must have exactly id, inputEntries, outputEntries and an optional description")
        if not _is_text(rule["id"], 1, 120) or rule["id"] in rule_ids:
            raise _bad("PE_BAD_MAP", "rule ids must be different within a table")
        rule_ids.add(rule["id"])
        if "description" in rule and not isinstance(rule["description"], str):
            raise _bad("PE_BAD_MAP", "a rule description must be text")
        entries_in, entries_out = rule["inputEntries"], rule["outputEntries"]
        if not isinstance(entries_in, list) or len(entries_in) != len(inputs):
            raise _bad("PE_BAD_MAP", "a rule needs one input entry per input")
        if not isinstance(entries_out, list) or len(entries_out) != len(outputs):
            raise _bad("PE_BAD_MAP", "a rule needs one output entry per output")
        for entry, column in zip(entries_in, inputs):
            if not _check_entry(entry, column["typeRef"]):
                raise _bad("PE_BAD_MAP", f"an input entry does not fit the {column['typeRef']} input {column['name']!r}")
        for entry in entries_out:
            if not _is_text(entry, 1, 500):
                raise _bad("PE_BAD_MAP", "each output entry must be text")


def _check_shape(value: object) -> None:
    """Check the whole map shape. Inputs: the parsed map. Errors: PE_BAD_MAP."""
    if not _exact_keys(value, _MAP_KEYS):
        raise _bad("PE_BAD_MAP", "the map must have exactly the fields of the procedure map shape")
    if not isinstance(value["map_id"], str) or len(value["map_id"]) > 64 or not _ID.fullmatch(value["map_id"]):
        raise _bad("PE_BAD_MAP", "map_id must be 1 to 64 letters, digits, '.', '_' or '-'")
    if not _is_whole(value["version"]) or value["version"] < 1:
        raise _bad("PE_BAD_MAP", "version must be a whole number of 1 or more")
    matter_type = value["matter_type"]
    if not _is_text(matter_type, 1, 64) or matter_type != matter_type.strip():
        raise _bad("PE_BAD_MAP", "matter_type must be 1 to 64 characters with no leading or trailing spaces")
    if value["jurisdiction"] not in core.SUPPORTED_JURISDICTIONS:
        raise _bad("PE_BAD_MAP", "jurisdiction is not a supported jurisdiction")
    if not _is_text(value["title"], 1, 200):
        raise _bad("PE_BAD_MAP", "title must be 1 to 200 characters")
    if not isinstance(value["written_by"], str) or not _LETTERS.fullmatch(value["written_by"]):
        raise _bad("PE_BAD_MAP", "written_by must be 1 to 8 letters")
    if _real_date(value["written_on"]) is None:
        raise _bad("PE_BAD_MAP", "written_on must be a real date written YYYY-MM-DD")
    reviewer = value["reviewer"]
    if not _exact_keys(reviewer, {"role", "signed_off_by", "signed_off_on"}) or reviewer["role"] != "lawyer":
        raise _bad("PE_BAD_MAP", "reviewer must be exactly role 'lawyer', signed_off_by and signed_off_on")
    signer, signed_on = reviewer["signed_off_by"], reviewer["signed_off_on"]
    if (signer is None) != (signed_on is None):
        raise _bad("PE_BAD_MAP", "a sign-off needs both signed_off_by and signed_off_on, or neither")
    if signer is not None:
        if not isinstance(signer, str) or not _LETTERS.fullmatch(signer):
            raise _bad("PE_BAD_MAP", "signed_off_by must be 1 to 8 letters")
        if signer.lower() == value["written_by"].lower():
            raise _bad("PE_BAD_MAP", "the person who signs off cannot be the person who wrote the map")
        signed_date = _real_date(signed_on)
        if signed_date is None or signed_date < _real_date(value["written_on"]):
            raise _bad("PE_BAD_MAP", "signed_off_on must be a real date not before written_on")
    _check_steps(value["steps"])
    tables = value["decision_tables"]
    if not isinstance(tables, list) or len(tables) > 20:
        raise _bad("PE_BAD_MAP", "decision_tables must be a list of 0 to 20 tables")
    for table in tables:
        _check_table(table)
    if len({table["id"] for table in tables}) != len(tables):
        raise _bad("PE_BAD_MAP", "table ids must be different")


def _review_of(procedure_map: dict) -> tuple[str, str]:
    """The review label and line of a checked map. Inputs: a map. Outputs: (review, review_line)."""
    reviewer = procedure_map["reviewer"]
    if reviewer["signed_off_by"] is None:
        return "NOT CHECKED", UNSIGNED_REVIEW_LINE
    return "SIGNED", f"Signed off by lawyer {reviewer['signed_off_by']} on {reviewer['signed_off_on']}."


def _clerk_texts(procedure_map: dict) -> list[str]:
    """Every text a map holds that must never predict or advise. Inputs: a checked map."""
    texts = [procedure_map["title"]]
    for step in procedure_map["steps"]:
        texts.append(step["name"])
        texts.extend(step["needs"])
    for table in procedure_map["decision_tables"]:
        for rule in table["rules"]:
            texts.extend(rule["outputEntries"])
    return texts


def check_procedure_map(map_json: str) -> dict:
    """Check a procedure map written as JSON text and label its review.

    Inputs: map_json, the map as JSON text.
    Outputs: {"status": "OK", "map", "map_sha256", "review", "review_line"}.
    Errors: PE_BAD_MAP for anything outside the shape; PE_NOT_CLERK, with the
    refusal status, when a text predicts or advises.
    """
    if not isinstance(map_json, str):
        raise _bad("PE_BAD_MAP", "the map must be JSON text")
    try:
        parsed = json.loads(map_json, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise _bad("PE_BAD_MAP", "the map is not valid JSON") from None
    _check_shape(parsed)
    checked = copy.deepcopy(parsed)
    for text in _clerk_texts(checked):
        outcome = clerk.check_clerk_text(text)
        if outcome["status"] != "CLERK_SAFE":
            raise _bad("PE_NOT_CLERK", f"{outcome['status']}: a procedure map must never predict or advise")
    review, review_line = _review_of(checked)
    return {
        "status": "OK",
        "map": checked,
        "map_sha256": hashlib.sha256(_canonical(checked).encode("utf-8")).hexdigest(),
        "review": review,
        "review_line": review_line,
    }


def record_procedure_map(db_path: str, map_json: str) -> dict:
    """Keep one version of a procedure map and its person-written step order.

    Inputs: db_path, the database file; map_json, the map as JSON text.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "map_id", "version",
    "review", "review_line", "step_list"}.
    Errors: PE_VERSION_TAKEN, PE_VERSION_GAP, PE_MATTER_TYPE_TAKEN, the
    refusals of check_procedure_map, and errors from clerk.record_matter_steps.
    """
    checked = check_procedure_map(map_json)
    procedure_map = checked["map"]
    map_id, version, matter_type = procedure_map["map_id"], procedure_map["version"], procedure_map["matter_type"]
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_TABLE_SCHEMA)
        same = conn.execute(
            "SELECT map_sha256 FROM pe_procedure_maps WHERE map_id = ? AND version = ?", (map_id, version)
        ).fetchone()
        if same is not None:
            if same[0] == checked["map_sha256"]:
                return {
                    "status": "ALREADY_RECORDED", "map_id": map_id, "version": version,
                    "review": checked["review"], "review_line": checked["review_line"], "step_list": None,
                }
            raise _bad("PE_VERSION_TAKEN", f"version {version} of {map_id} is already recorded with different content")
        if conn.execute(
            "SELECT 1 FROM pe_procedure_maps WHERE matter_type = ? AND map_id != ?", (matter_type, map_id)
        ).fetchone():
            raise _bad("PE_MATTER_TYPE_TAKEN", f"another map already holds matter type {matter_type!r}")
        latest = conn.execute("SELECT MAX(version) FROM pe_procedure_maps WHERE map_id = ?", (map_id,)).fetchone()[0]
        expected = 1 if latest is None else latest + 1
        if version != expected:
            raise _bad("PE_VERSION_GAP", f"the next version of {map_id} is {expected}, not {version}")
        step_list = clerk.record_matter_steps(
            db_path, matter_type, [step["name"] for step in procedure_map["steps"]],
            procedure_map["written_by"], procedure_map["written_on"],
        )
        with conn:
            conn.execute(
                "INSERT INTO pe_procedure_maps (map_id, version, matter_type, map_json, map_sha256, review, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    map_id, version, matter_type, _canonical(procedure_map), checked["map_sha256"],
                    checked["review"], datetime.now(timezone.utc).isoformat(),
                ),
            )
    finally:
        conn.close()
    return {
        "status": "RECORDED", "map_id": map_id, "version": version,
        "review": checked["review"], "review_line": checked["review_line"], "step_list": step_list,
    }


def _latest_map(db_path: str, map_id: str) -> dict:
    """Read the latest recorded version of a map. Inputs: db_path, map_id. Errors: PE_UNKNOWN_MAP."""
    conn = core.open_uclrcde_db(db_path)
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pe_procedure_maps'"
        ).fetchone()
        row = None
        if has_table and isinstance(map_id, str):
            row = conn.execute(
                "SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY version DESC LIMIT 1", (map_id,)
            ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise _bad("PE_UNKNOWN_MAP", f"no procedure map {map_id!r} is recorded")
    return json.loads(row[0])


def _result_base(procedure_map: dict) -> dict:
    """The fields every check result carries. Inputs: a map. Outputs: a dict."""
    review, review_line = _review_of(procedure_map)
    return {
        "map_id": procedure_map["map_id"], "map_version": procedure_map["version"],
        "review": review, "review_line": review_line,
        "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }


def _fact_fits(value: object, type_ref: str) -> bool:
    """True when a fact has the type of its input. Inputs: value and typeRef."""
    if type_ref == "string":
        return isinstance(value, str)
    if type_ref == "boolean":
        return isinstance(value, bool)
    return _is_number(value)


def evaluate_map_table(db_path: str, map_id: str, table_id: str, facts: dict) -> dict:
    """Decide what a table says for the given facts; never guess a missing fact.

    Inputs: db_path; map_id; table_id; facts, a dict of input name to value.
    Outputs: a dict with status MATCHED, NO_RULE_MATCHED, UNIQUE_VIOLATION or
    NOT_CHECKED, plus map_id, map_version, table_id, review, review_line,
    notice and ai_used (always False).
    Errors: PE_UNKNOWN_MAP, PE_UNKNOWN_TABLE, PE_BAD_FACTS.
    """
    procedure_map = _latest_map(db_path, map_id)
    table = next((item for item in procedure_map["decision_tables"] if item["id"] == table_id), None)
    if table is None:
        raise _bad("PE_UNKNOWN_TABLE", f"the map has no table {table_id!r}")
    if not isinstance(facts, dict):
        raise _bad("PE_BAD_FACTS", "facts must be a dict")
    types = {item["name"]: item["typeRef"] for item in table["inputs"]}
    for name, value in facts.items():
        if name not in types:
            raise _bad("PE_BAD_FACTS", f"{name!r} is not an input of table {table_id!r}")
        if not _fact_fits(value, types[name]):
            raise _bad("PE_BAD_FACTS", f"the fact for {name!r} must be a {types[name]}")
    result = {**_result_base(procedure_map), "table_id": table_id}
    missing = sorted(name for name in types if name not in facts)
    if missing:
        return {**result, "status": "NOT_CHECKED", "missing_inputs": missing}
    matched = []
    for rule in table["rules"]:
        fits = all(
            entry == "-" and isinstance(entry, str) or entry == facts[column["name"]]
            for entry, column in zip(rule["inputEntries"], table["inputs"])
        )
        if fits:
            matched.append(rule)
            if table["hitPolicy"] == "FIRST":
                break
    if not matched:
        return {**result, "status": "NO_RULE_MATCHED"}
    if len(matched) > 1:
        return {**result, "status": "UNIQUE_VIOLATION", "matched_rule_ids": [rule["id"] for rule in matched]}
    outputs = {column["name"]: entry for column, entry in zip(table["outputs"], matched[0]["outputEntries"])}
    return {**result, "status": "MATCHED", "rule_id": matched[0]["id"], "outputs": outputs}


def _check_done_steps(procedure_map: dict, done_steps: object) -> list[dict]:
    """Check the done steps against a map. Inputs: a map and the list. Errors: PE_BAD_STEPS, PE_UNKNOWN_STEP."""
    if not isinstance(done_steps, list):
        raise _bad("PE_BAD_STEPS", "done_steps must be a list")
    known = {step["step_id"] for step in procedure_map["steps"]}
    seen: set[str] = set()
    last: date | None = None
    for item in done_steps:
        if not _exact_keys(item, {"step_id", "done_on", "proof_doc_id", "proof_quote"}):
            raise _bad("PE_BAD_STEPS", "a done step must have exactly step_id, done_on, proof_doc_id and proof_quote")
        if not isinstance(item["step_id"], str):
            raise _bad("PE_BAD_STEPS", "step_id must be text")
        if item["step_id"] not in known:
            raise _bad("PE_UNKNOWN_STEP", f"{item['step_id']!r} is not a step on the map")
        if item["step_id"] in seen:
            raise _bad("PE_BAD_STEPS", f"step {item['step_id']!r} is listed twice")
        done_on = _real_date(item["done_on"])
        if done_on is None:
            raise _bad("PE_BAD_STEPS", "done_on must be a real date written YYYY-MM-DD")
        if last is not None and done_on < last:
            raise _bad("PE_BAD_STEPS", "done_on dates must not go backwards")
        for field in ("proof_doc_id", "proof_quote"):
            if item[field] is not None and not isinstance(item[field], str):
                raise _bad("PE_BAD_STEPS", f"{field} must be text or None")
        seen.add(item["step_id"])
        last = done_on
    return done_steps


def _proof_gap(db_path: str, case_id: str, item: dict) -> str | None:
    """Why a done step's document proof fails, or None. Inputs: db_path, case_id, done step."""
    doc_id, quote = item["proof_doc_id"], item["proof_quote"]
    if not doc_id or not quote or not doc_id.strip() or not quote.strip():
        return "no document and quote were given as proof"
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute("SELECT 1 FROM source_documents WHERE doc_id = ? AND case_id = ?", (doc_id, case_id)).fetchone()
    finally:
        conn.close()
    if row is None:
        return "the document is not locked in this matter"
    try:
        verdict = sources.verify_quote_in_locked_document(db_path, doc_id, quote)
    except ValueError as error:
        return str(error)
    if not verdict.get("verified"):
        return "the quote is not in the locked document"
    return None


def check_procedure_progress(db_path: str, case_id: str, map_id: str, done_steps: list) -> dict:
    """Check a matter's done steps against its procedure map, from A to Z.

    Inputs: db_path; case_id, a registered matter; map_id; done_steps, a list
    of {"step_id", "done_on", "proof_doc_id", "proof_quote"} in the order done.
    Outputs: {"status": "COMPLETE" or "GAPS_FOUND", "order_warnings",
    "out_of_order", "missing", "not_yet_done", "unproven", "needs_to_confirm",
    "next_step", "map_id", "map_version", "review", "review_line", "notice",
    "ai_used"}. Nothing is stored.
    Errors: PE_UNKNOWN_MATTER, PE_WRONG_JURISDICTION, PE_UNKNOWN_MAP,
    PE_UNKNOWN_STEP, PE_BAD_STEPS.
    """
    procedure_map = _latest_map(db_path, map_id)
    conn = core.open_uclrcde_db(db_path)
    try:
        matter = conn.execute(
            "SELECT jurisdiction FROM matters WHERE matter_id = ?", (case_id if isinstance(case_id, str) else "",)
        ).fetchone()
    finally:
        conn.close()
    if matter is None:
        raise _bad("PE_UNKNOWN_MATTER", f"{case_id!r} is not a registered matter")
    if matter[0] != procedure_map["jurisdiction"]:
        raise _bad("PE_WRONG_JURISDICTION", "the matter is not in the jurisdiction of the map")
    done = _check_done_steps(procedure_map, done_steps)
    steps = procedure_map["steps"]
    position = {step["step_id"]: index for index, step in enumerate(steps)}
    names = {step["step_id"]: step["name"] for step in steps}
    done_index = {item["step_id"]: index for index, item in enumerate(done)}
    furthest = max((position[item["step_id"]] for item in done), default=-1)
    order = clerk.check_step_order(db_path, procedure_map["matter_type"], [names[item["step_id"]] for item in done])
    out_of_order = []
    for item in done:
        later_earlier = [
            step["step_id"] for step in steps
            if position[step["step_id"]] < position[item["step_id"]]
            and done_index.get(step["step_id"], -1) > done_index[item["step_id"]]
        ]
        if later_earlier:
            out_of_order.append({"step_id": item["step_id"], "done_before": later_earlier})
    not_done = [step for step in steps if step["step_id"] not in done_index]
    missing = [step["step_id"] for step in not_done if position[step["step_id"]] < furthest]
    not_yet_done = [step["step_id"] for step in not_done if position[step["step_id"]] > furthest]
    unproven = []
    for item in done:
        if steps[position[item["step_id"]]]["proof"] == "DOCUMENT":
            reason = _proof_gap(db_path, case_id, item)
            if reason is not None:
                unproven.append({"step_id": item["step_id"], "reason": reason})
    next_step = {"step_id": not_done[0]["step_id"], "name": not_done[0]["name"]} if not_done else None
    confirm_ids = set(done_index) | ({next_step["step_id"]} if next_step else set())
    needs_to_confirm = [
        {"step_id": step["step_id"], "need": need}
        for step in steps if step["step_id"] in confirm_ids
        for need in step["needs"] if not need.startswith("step:")
    ]
    order_warnings = list(order.get("warnings", []))
    complete = not not_done and not out_of_order and not unproven and not order_warnings
    return {
        **_result_base(procedure_map),
        "status": "COMPLETE" if complete else "GAPS_FOUND",
        "order_warnings": order_warnings,
        "out_of_order": out_of_order,
        "missing": missing,
        "not_yet_done": not_yet_done,
        "unproven": unproven,
        "needs_to_confirm": needs_to_confirm,
        "next_step": next_step,
    }


def _plus_three_years(start: date) -> date:
    """The date three calendar years after start. Inputs: a date. Outputs: a date."""
    try:
        return start.replace(year=start.year + 3)
    except ValueError:
        return start.replace(year=start.year + 3, day=28)


def _check_court_table(table: dict, jurisdiction: str) -> tuple[date, date, set[int], set[date]]:
    """Check a VERIFIED court-day table. Inputs: the table and the map's jurisdiction. Errors: PE_BAD_COURT_DAYS."""
    if set(table) != _COURT_TABLE_KEYS:
        raise _bad("PE_BAD_COURT_DAYS", "a VERIFIED table must have exactly the court-day table fields")
    if table["jurisdiction"] != jurisdiction:
        raise _bad("PE_BAD_COURT_DAYS", "the table's jurisdiction is not the map's jurisdiction")
    if not _is_text(table["source"], 1, 200):
        raise _bad("PE_BAD_COURT_DAYS", "source must be 1 to 200 characters")
    if not isinstance(table["verified_by"], str) or not _LETTERS.fullmatch(table["verified_by"]):
        raise _bad("PE_BAD_COURT_DAYS", "verified_by must be 1 to 8 letters")
    start, end = _real_date(table["covers_from"]), _real_date(table["covers_to"])
    if _real_date(table["verified_on"]) is None or start is None or end is None:
        raise _bad("PE_BAD_COURT_DAYS", "verified_on, covers_from and covers_to must be real dates written YYYY-MM-DD")
    if end < start or end > _plus_three_years(start):
        raise _bad("PE_BAD_COURT_DAYS", "the table must cover at most 3 years, in order")
    weekdays, dates = table["closed_weekdays"], table["closed_dates"]
    if not isinstance(weekdays, list) or any(not _is_whole(day) or not 0 <= day <= 6 for day in weekdays) or len(set(weekdays)) != len(weekdays):
        raise _bad("PE_BAD_COURT_DAYS", "closed_weekdays must be distinct whole numbers from 0 to 6")
    if not isinstance(dates, list) or len(set(dates)) != len(dates):
        raise _bad("PE_BAD_COURT_DAYS", "closed_dates must be distinct real dates")
    closed: set[date] = set()
    for text in dates:
        closed_day = _real_date(text)
        if closed_day is None or not start <= closed_day <= end:
            raise _bad("PE_BAD_COURT_DAYS", "each closed date must be a real date inside the cover")
        closed.add(closed_day)
    return start, end, set(weekdays), closed


def check_step_deadlines(db_path: str, map_id: str, done_steps: list, court_day_table: dict | None = None) -> dict:
    """Count a step's court-day deadline only from a person-verified table.

    Inputs: db_path; map_id; done_steps as in check_procedure_progress;
    court_day_table, a dict marked VERIFIED, or None.
    Outputs: {"deadlines": [{"step_id", "status": "WAITING", "COUNTED" or
    "NOT_CHECKED", ...}], "map_id", "map_version", "review", "review_line",
    "notice", "ai_used": False}. There is never a calendar-day fallback.
    Errors: PE_BAD_COURT_DAYS, PE_UNKNOWN_MAP, PE_UNKNOWN_STEP, PE_BAD_STEPS.
    """
    procedure_map = _latest_map(db_path, map_id)
    done = _check_done_steps(procedure_map, done_steps)
    verified = isinstance(court_day_table, dict) and court_day_table.get("status") == "VERIFIED"
    cover = _check_court_table(court_day_table, procedure_map["jurisdiction"]) if verified else None
    done_on = {item["step_id"]: _real_date(item["done_on"]) for item in done}
    deadlines = []
    for step in procedure_map["steps"]:
        rule = step.get("deadline")
        if rule is None:
            continue
        entry = {"step_id": step["step_id"]}
        if rule["counted_from"] not in done_on:
            deadlines.append({**entry, "status": "WAITING", "reason": "the step it counts from is not done yet"})
            continue
        if cover is None:
            deadlines.append({
                **entry, "status": "NOT_CHECKED",
                "reason": "No court-day table marked VERIFIED was supplied; no date is counted.",
            })
            continue
        start, end, closed_weekdays, closed_dates = cover
        from_date = done_on[rule["counted_from"]]
        current, counted = from_date, 0
        while from_date >= start and counted < rule["court_days"]:
            current += timedelta(days=1)
            if current > end:
                break
            if current.weekday() not in closed_weekdays and current not in closed_dates:
                counted += 1
        if from_date < start or counted < rule["court_days"]:
            deadlines.append({
                **entry, "status": "NOT_CHECKED", "reason": "the court-day table does not cover the whole period",
            })
            continue
        line = (
            f"Information only: counting {rule['court_days']} court days from {from_date.isoformat()} "
            f"with the table from {court_day_table['source']} gives {current.isoformat()}. "
            f"Check the court's own rule {rule['rule_ref']}."
        )
        deadlines.append({
            **entry, "status": "COUNTED", "counted_from": rule["counted_from"], "from_date": from_date.isoformat(),
            "court_days": rule["court_days"], "last_day": current.isoformat(), "rule_ref": rule["rule_ref"], "line": line,
        })
    return {**_result_base(procedure_map), "deadlines": deadlines}
