"""Recompute every number in an answer and block a mismatch (apccs #540).

The method, borrowed from Research Gate's approach as picked by the T5
tool test: a correct quotation can still sit beside an incorrect
percentage, so for a calculated number, record the units, the inputs
and the rounding, recompute from the stored inputs, and compare with
the displayed value. No model's vote overrides a failed arithmetic
check. No code is copied from any outside tool.

Only three engines may be recomputed, the ones named in the job:
`uclrcde_law_math.child_support_estimate` (the value is its
monthly_amount), and `uclrcde_court_days.count_calendar_deadline` /
`uclrcde_law_math.deadline_for` (the value is the number of calendar
days the checked count actually spans, from the trigger date to the
counted last day -- so an answer that states the wrong number of days
is caught even when its date arithmetic was done by hand).

When the stored source behind a claim changes (its snapshot hash no
longer matches the document's), the claim's checks are marked stale;
the claim is still recomputed on the next check run, and the stale
claims are listed, never hidden. Claims that cannot be recomputed are
listed separately too.

Python 3.11+ standard library only. No network. Never imports APCCS
code. Made-up data only in tests.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_law_math as law_math

FUNCTION_CHILD_SUPPORT = "uclrcde_law_math.child_support_estimate"
FUNCTION_COUNT_DEADLINE = "uclrcde_court_days.count_calendar_deadline"
FUNCTION_DEADLINE_FOR = "uclrcde_law_math.deadline_for"
ALLOWED_FUNCTIONS = (FUNCTION_CHILD_SUPPORT, FUNCTION_COUNT_DEADLINE, FUNCTION_DEADLINE_FOR)
ROUNDING_RULES = ("NONE", "CENTS", "WHOLE")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS number_claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES matters(matter_id),
    claim_text TEXT NOT NULL,
    value_shown TEXT NOT NULL,
    units TEXT NOT NULL,
    function_name TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    rounding TEXT NOT NULL,
    source_doc_id TEXT,
    source_sha256 TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS number_claim_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL REFERENCES number_claims(id),
    expected TEXT,
    observed TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    stale INTEGER NOT NULL,
    checked_at TEXT NOT NULL
);
"""

_CLAIM_FIELDS = ("claim_text", "value", "units", "function", "inputs", "rounding")
_CLAIM_COLUMNS = ("id", "case_id", "claim_text", "value_shown", "units", "function_name",
                  "inputs_json", "rounding", "source_doc_id", "source_sha256")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _open(db_path) -> sqlite3.Connection:
    """Open the shared database (through `open_uclrcde_db` only) and add the claim tables."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _decimal(value, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError(f"{field} must be a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{field} must be a number") from None
    if not number.is_finite():
        raise ValueError(f"{field} must be a finite number")
    return number


def _rounded(value: Decimal, rounding: str) -> Decimal:
    if rounding == "CENTS":
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if rounding == "WHOLE":
        return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return value


def record_number_claim(db_path, case_id, claim) -> dict:
    """Store one number claim with the inputs needed to recompute it.

    Inputs: db_path (the UCLRCDE database), case_id (a registered
        matter) and claim, a dict with exactly claim_text (the text
        shown), value (the value shown), units, function (one of
        uclrcde_law_math.child_support_estimate,
        uclrcde_court_days.count_calendar_deadline or
        uclrcde_law_math.deadline_for), inputs (the function's exact
        inputs: {"request": {...}} for child_support_estimate,
        {"jurisdiction": ..., "request": {...}} for
        count_calendar_deadline, {"deadline_id": ..., "trigger_date":
        ..., "jurisdiction": ...} for deadline_for), rounding (NONE,
        CENTS or WHOLE) and optionally source_doc_id (a locked source
        document behind the claim; its snapshot hash is stored with
        the claim).
    Outputs: the stored claim as a dict, including its claim_id.
    Errors: ValueError for an unregistered matter, a claim with
        missing or extra fields, a function outside the allowed list,
        an unknown rounding rule, non-numeric value, inputs that are
        not a JSON-serializable dict, or a source_doc_id that is not a
        locked document.
    """
    if not isinstance(claim, dict):
        raise ValueError("claim must be a dict")
    keys = set(claim) - {"source_doc_id"}
    if keys != set(_CLAIM_FIELDS):
        raise ValueError(f"claim must have exactly the fields {_CLAIM_FIELDS} plus optional source_doc_id")
    if not isinstance(claim["claim_text"], str) or not claim["claim_text"].strip():
        raise ValueError("claim_text must be a non-empty string")
    if not isinstance(claim["units"], str) or not claim["units"].strip():
        raise ValueError("units must be a non-empty string")
    if claim["function"] not in ALLOWED_FUNCTIONS:
        raise ValueError(f"function must be one of {ALLOWED_FUNCTIONS}")
    if claim["rounding"] not in ROUNDING_RULES:
        raise ValueError(f"rounding must be one of {ROUNDING_RULES}")
    if not isinstance(claim["inputs"], dict):
        raise ValueError("inputs must be a dict of the function's exact inputs")
    try:
        inputs_json = json.dumps(claim["inputs"], sort_keys=True)
    except (TypeError, ValueError):
        raise ValueError("inputs must be JSON-serializable") from None
    value = _decimal(claim["value"], "value")
    conn = _open(db_path)
    try:
        case_id = core._require_matter(conn, case_id)["matter_id"]
        source_doc_id = claim.get("source_doc_id")
        source_sha256 = None
        if source_doc_id is not None:
            source_sha256 = core._verified_document(conn, source_doc_id)["sha256"]
        with conn:
            cursor = conn.execute(
                "INSERT INTO number_claims (case_id, claim_text, value_shown, units, function_name,"
                " inputs_json, rounding, source_doc_id, source_sha256, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (case_id, claim["claim_text"], str(value), claim["units"].strip(), claim["function"],
                 inputs_json, claim["rounding"], source_doc_id, source_sha256, _now()),
            )
        return {
            "claim_id": cursor.lastrowid,
            "case_id": case_id,
            "claim_text": claim["claim_text"],
            "value": str(value),
            "units": claim["units"].strip(),
            "function": claim["function"],
            "inputs": claim["inputs"],
            "rounding": claim["rounding"],
            "source_doc_id": source_doc_id,
            "source_sha256": source_sha256,
        }
    finally:
        conn.close()


def _recompute(db_path, function_name: str, inputs: dict) -> tuple[Decimal | None, str | None]:
    """Run one allowed function from its stored inputs.

    Returns (expected value, None) or (None, reason it cannot be recomputed).
    """
    try:
        if function_name == FUNCTION_CHILD_SUPPORT:
            result = law_math.child_support_estimate(db_path, inputs["request"])
            if result.get("status") != "INFORMATION ONLY" or "monthly_amount" not in result:
                return None, f"child_support_estimate did not calculate: {result.get('status')} ({result.get('reason', 'no reason given')})"
            return _decimal(result["monthly_amount"], "monthly_amount"), None
        if function_name == FUNCTION_COUNT_DEADLINE:
            request = inputs["request"]
            result = court_days.count_calendar_deadline(db_path, inputs["jurisdiction"], request)
            if result.get("status") != "COUNTED" or not result.get("last_day"):
                return None, f"count_calendar_deadline did not count: {result.get('status')} ({result.get('reason', 'no reason given')})"
            start = date.fromisoformat(request["from_date"])
            last = date.fromisoformat(result["last_day"])
            return Decimal((last - start).days if request["direction"] == "AFTER" else (start - last).days), None
        if function_name == FUNCTION_DEADLINE_FOR:
            result = law_math.deadline_for(
                db_path, inputs["deadline_id"], inputs["trigger_date"], inputs["jurisdiction"]
            )
            if not result.get("date"):
                return None, f"deadline_for did not count a date: {result.get('status')} ({result.get('reason', 'no date counted')})"
            start = date.fromisoformat(inputs["trigger_date"])
            return Decimal((date.fromisoformat(result["date"]) - start).days), None
    except KeyError as error:
        return None, f"stored inputs are missing the field {error}"
    except (ValueError, TypeError, AttributeError) as error:
        return None, f"the stored inputs could not be recomputed: {error}"
    return None, f"function {function_name!r} is not in the allowed list"


def _is_stale(conn: sqlite3.Connection, row: dict) -> bool:
    if row["source_doc_id"] is None:
        return False
    current = conn.execute(
        "SELECT sha256 FROM source_documents WHERE doc_id = ?", (row["source_doc_id"],)
    ).fetchone()
    return current is None or current[0] != row["source_sha256"]


def check_number_claims(db_path, case_id) -> dict:
    """Recompute every stored number claim for one matter.

    Inputs: db_path (the UCLRCDE database) and case_id (a registered
        matter).
    Outputs: a dict with one entry per claim -- claim_id, claim_text,
        units, function, expected (the recomputed value, or None),
        observed (the value shown), status MATCH, MISMATCH or
        CANNOT_RECOMPUTE (with the reason), and stale (True when the
        stored source behind the claim has changed since the claim was
        recorded; a stale claim is still recomputed) -- plus overall
        BLOCK when any claim mismatches (otherwise CLEAR), the
        unchecked claim ids (CANNOT_RECOMPUTE), the stale claim ids,
        and the legal information notice. Unchecked and stale items
        are listed separately, never hidden. Every check is recorded
        in the number_claim_checks table.
    Errors: ValueError for an unregistered matter.
    """
    conn = _open(db_path)
    try:
        case_id = core._require_matter(conn, case_id)["matter_id"]
        rows = [
            dict(zip(_CLAIM_COLUMNS, row))
            for row in conn.execute(
                "SELECT " + ", ".join(_CLAIM_COLUMNS) + " FROM number_claims WHERE case_id = ? ORDER BY id",
                (case_id,),
            ).fetchall()
        ]
        checked = []
        unchecked = []
        stale_ids = []
        blocked = False
        for row in rows:
            stale = _is_stale(conn, row)
            if stale:
                stale_ids.append(row["id"])
            expected, problem = _recompute(db_path, row["function_name"], json.loads(row["inputs_json"]))
            observed = Decimal(row["value_shown"])
            if expected is None:
                status, reason, expected_text = "CANNOT_RECOMPUTE", problem, None
                unchecked.append(row["id"])
            else:
                reason = None
                expected_text = str(expected)
                if _rounded(expected, row["rounding"]) == _rounded(observed, row["rounding"]):
                    status = "MATCH"
                else:
                    status = "MISMATCH"
                    blocked = True
            checked.append({
                "claim_id": row["id"],
                "claim_text": row["claim_text"],
                "units": row["units"],
                "function": row["function_name"],
                "expected": expected_text,
                "observed": row["value_shown"],
                "status": status,
                "reason": reason,
                "stale": stale,
            })
            with conn:
                conn.execute(
                    "INSERT INTO number_claim_checks (claim_id, expected, observed, status, reason, stale,"
                    " checked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (row["id"], expected_text, row["value_shown"], status, reason, 1 if stale else 0, _now()),
                )
        return {
            "case_id": case_id,
            "claims": checked,
            "overall": "BLOCK" if blocked else "CLEAR",
            "blocked": blocked,
            "unchecked": unchecked,
            "stale": stale_ids,
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
    finally:
        conn.close()
