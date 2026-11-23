"""Database management: migration plan with verify steps, change log, case roles and a read-only view (Batch DM-1).

The module reads an ordered plan of add-only layout changes, deploys each change
with its own check (a change that fails leaves nothing behind), keeps a
hash-chained log of who added, corrected, read or copied out which row, records
who may see or change each case, and gives a read-only view of one case's rows.
Everything is kept in the engine's own database, add-only, opened only through
uclrcde_core.open_uclrcde_db.

Inputs: a database path and the plans, changes, grants and queries named in each function.
Outputs: plain dicts. Nothing is written to a file and no AI model is used.
Errors: ValueError whose message starts with a DM_ code; errors from uclrcde_core pass through unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime

import uclrcde_core as core

_PLAN_ID = re.compile(r"[A-Za-z0-9._-]{1,80}")
_CHANGE_ID = re.compile(r"[a-z0-9_]{1,60}")
_TABLE_NAME = re.compile(r"[a-z0-9_]{1,60}")
_BANNED_WORDS = (
    "UPDATE", "DELETE", "DROP", "ALTER", "REPLACE", "INSERT", "ATTACH", "DETACH", "PRAGMA", "VACUUM", "TRIGGER",
)
_BANNED = re.compile(r"\b(?:" + "|".join(_BANNED_WORDS) + r")\b", re.IGNORECASE)
_DEPLOY_START = re.compile(
    r"\s*CREATE\s+(?:TABLE|INDEX|UNIQUE\s+INDEX|VIEW|VIRTUAL\s+TABLE)\s+IF\s+NOT\s+EXISTS\b", re.IGNORECASE
)
_VERIFY_START = re.compile(r"\s*SELECT\b", re.IGNORECASE)
_CHANGE_KEYS = {"change_id", "requires", "deploy_sql", "verify_sql", "note"}
_LOG_KEYS = {"case_id", "table", "row_key", "action", "by", "why", "at"}
_GRANT_KEYS = {"case_id", "person", "role", "granted_by", "at"}
_QUERY_KEYS = {"table", "columns", "where", "limit"}
_ACTIONS = ("ADD", "CORRECT", "READ", "COPY_OUT")
_ROLES = ("OWNER", "EDITOR", "READER", "NONE")
_READ_ROLES = ("OWNER", "EDITOR", "READER")
_ZERO_HASH = "0" * 64

_SCHEMAS = (
    "CREATE TABLE IF NOT EXISTS dm_deployed_changes("
    "row_id INTEGER PRIMARY KEY, plan_id TEXT NOT NULL, change_id TEXT NOT NULL, deploy_sha256 TEXT NOT NULL, "
    "result TEXT NOT NULL, verify_rows INTEGER NOT NULL, at TEXT NOT NULL, row_sha256 TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS dm_change_log("
    "seq INTEGER PRIMARY KEY, case_id TEXT NOT NULL, table_name TEXT NOT NULL, row_key TEXT NOT NULL, "
    "action TEXT NOT NULL, by_person TEXT NOT NULL, why TEXT NOT NULL, at TEXT NOT NULL, "
    "prev_sha256 TEXT NOT NULL, entry_sha256 TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS dm_case_roles("
    "row_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, person TEXT NOT NULL, role TEXT NOT NULL, "
    "granted_by TEXT NOT NULL, at TEXT NOT NULL)",
)


def _bad(code: str, detail: str) -> ValueError:
    """Make a DM_ error. Inputs: a DM_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: its SHA-256 as lowercase hex. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the time. Errors: DM_BAD_TIME when it is not ISO 8601 text with an offset."""
    try:
        if isinstance(at, str) and "T" in at and datetime.fromisoformat(at).tzinfo is not None:
            return at
    except ValueError:
        pass
    raise _bad("DM_BAD_TIME", "the time must be ISO 8601 text with an offset")


def _text_between(value: object, low: int, high: int) -> bool:
    """Inputs: a value and a length range. Outputs: True when it is text of that length. Errors: none."""
    return isinstance(value, str) and low <= len(value) <= high


def _split_at_semicolons(chunk: str) -> list:
    """Inputs: one complete chunk of SQL. Outputs: its statements, split at each semicolon that is not inside quotes or a comment. Errors: none."""
    pieces: list = []
    current = ""
    quote = ""
    index = 0
    while index < len(chunk):
        char = chunk[index]
        if quote:
            current += char
            if char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
            current += char
        elif char == "[":
            quote = "]"
            current += char
        elif chunk.startswith("--", index):
            end = chunk.find("\n", index)
            end = len(chunk) if end == -1 else end
            current += chunk[index:end]
            index = end - 1
        elif chunk.startswith("/*", index):
            end = chunk.find("*/", index + 2)
            end = len(chunk) if end == -1 else end + 1
            current += chunk[index:end + 1]
            index = end
        elif char == ";":
            pieces.append(current.strip() + ";")
            current = ""
        else:
            current += char
        index += 1
    if current.strip():
        pieces.append(current.strip())
    return pieces


def _split_statements(sql: str) -> list | None:
    """Inputs: SQL text. Outputs: its statements (lines are added until a statement is complete, then split at each real semicolon), or None when the end is unfinished. Errors: none."""
    statements: list = []
    pending = ""
    for line in sql.split("\n"):
        pending = pending + line + "\n"
        if sqlite3.complete_statement(pending):
            statements.extend(_split_at_semicolons(pending))
            pending = ""
    rest = pending.strip()
    if rest:
        if not sqlite3.complete_statement(rest + ";"):
            return None
        statements.extend(_split_at_semicolons(rest))
    return [item for item in statements if item.strip(";").strip()]


def _check_change(change: object, position: int, earlier: set) -> dict:
    """Inputs: one raw change, its place and the earlier change ids. Outputs: the change with its statements and hash. Errors: DM_BAD_PLAN."""
    where = f"change {position + 1}"
    if not isinstance(change, dict) or set(change) != _CHANGE_KEYS:
        raise _bad("DM_BAD_PLAN", f"{where} must hold exactly change_id, requires, deploy_sql, verify_sql and note")
    change_id = change["change_id"]
    if not isinstance(change_id, str) or not _CHANGE_ID.fullmatch(change_id):
        raise _bad("DM_BAD_PLAN", f"{where} has a bad change_id")
    if change_id in earlier:
        raise _bad("DM_BAD_PLAN", f"change {change_id} is used twice")
    requires = change["requires"]
    if not isinstance(requires, list) or any(not isinstance(item, str) or item not in earlier for item in requires):
        raise _bad("DM_BAD_PLAN", f"change {change_id} requires a change that does not come earlier")
    deploy, verify = change["deploy_sql"], change["verify_sql"]
    if not _text_between(deploy, 1, 20000) or not _text_between(verify, 1, 2000) or not _text_between(change["note"], 0, 500):
        raise _bad("DM_BAD_PLAN", f"change {change_id} has a text of the wrong length")
    for label, sql in (("deploy_sql", deploy), ("verify_sql", verify)):
        found = _BANNED.search(sql)
        if found:
            raise _bad("DM_BAD_PLAN", f"change {change_id} {label} holds the banned word {found.group().upper()}")
    statements = _split_statements(deploy)
    if not statements or any(not _DEPLOY_START.match(item) for item in statements):
        raise _bad("DM_BAD_PLAN", f"change {change_id} may only add: each statement starts with CREATE ... IF NOT EXISTS")
    checks = _split_statements(verify)
    if not checks or len(checks) != 1 or not _VERIFY_START.match(checks[0]):
        raise _bad("DM_BAD_PLAN", f"change {change_id} verify_sql must be exactly one SELECT")
    return {
        "change_id": change_id, "requires": list(requires), "deploy_sql": deploy, "verify_sql": verify,
        "note": change["note"], "statements": statements, "deploy_sha256": _sha(deploy),
    }


def _check_plan(raw: object) -> dict:
    """The one shared plan checker. Inputs: {"plan_id", "changes"}. Outputs: the checked plan with hashes. Errors: DM_BAD_PLAN."""
    if not isinstance(raw, dict) or set(raw) != {"plan_id", "changes"}:
        raise _bad("DM_BAD_PLAN", "a plan is exactly plan_id and changes")
    if not isinstance(raw["plan_id"], str) or not _PLAN_ID.fullmatch(raw["plan_id"]):
        raise _bad("DM_BAD_PLAN", "plan_id is 1 to 80 letters, digits, . _ or -")
    changes = raw["changes"]
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise _bad("DM_BAD_PLAN", "a plan holds 1 to 100 changes")
    checked: list = []
    earlier: set = set()
    for position, change in enumerate(changes):
        item = _check_change(change, position, earlier)
        earlier.add(item["change_id"])
        checked.append(item)
    plain = {"plan_id": raw["plan_id"], "changes": [{key: change[key] for key in _CHANGE_KEYS} for change in changes]}
    return {"plan_id": raw["plan_id"], "changes": checked, "plan_sha256": _sha(_canonical(plain))}


def load_migration_plan(plan_json: str) -> dict:
    """Read an ordered plan of add-only layout changes (DM-1-01).

    Inputs: one JSON object {"plan_id", "changes"}; each change is {"change_id", "requires", "deploy_sql", "verify_sql", "note"}.
    Outputs: {"plan_id", "changes" (each with "statements" and "deploy_sha256"), "plan_sha256"}.
    Errors: DM_BAD_PLAN naming the change and the reason.
    """
    try:
        raw = json.loads(plan_json) if isinstance(plan_json, str) else None
    except ValueError:
        raw = None
    if raw is None:
        raise _bad("DM_BAD_PLAN", "the plan must be one JSON object")
    return _check_plan(raw)


def _open(db_path: str) -> sqlite3.Connection:
    """Inputs: a database path. Outputs: a connection from core with the DM tables ready, in manual transaction mode. Errors: core's ValueErrors unchanged."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.isolation_level = None
        for schema in _SCHEMAS:
            conn.execute(schema)
    except Exception:
        conn.close()
        raise
    return conn


def _row_hash(row: dict) -> str:
    """Inputs: a row without its own hash. Outputs: the SHA-256 of its canonical JSON. Errors: none."""
    return _sha(_canonical(row))


def _add_deploy_row(conn: sqlite3.Connection, plan_id: str, change: dict, result: str, rows: int, at: str) -> None:
    """Inputs: a connection, a plan id, a change, a result, a row count and a time. Outputs: none. Errors: none; adds one row in its own transaction."""
    row = {
        "plan_id": plan_id, "change_id": change["change_id"], "deploy_sha256": change["deploy_sha256"],
        "result": result, "verify_rows": rows, "at": at,
    }
    conn.execute("BEGIN")
    conn.execute(
        "INSERT INTO dm_deployed_changes(plan_id, change_id, deploy_sha256, result, verify_rows, at, row_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (plan_id, change["change_id"], change["deploy_sha256"], result, rows, at, _row_hash(row)),
    )
    conn.execute("COMMIT")


def _try_change(conn: sqlite3.Connection, change: dict) -> int | None:
    """Inputs: a connection and a change. Outputs: the number of rows the verify gave, or None when the change failed and was rolled back. Errors: none."""
    try:
        conn.execute("BEGIN")
        for statement in change["statements"]:
            conn.execute(statement)
        found = conn.execute(change["verify_sql"]).fetchall()
        if not found:
            raise sqlite3.DatabaseError("the verify gave no row")
        conn.execute("COMMIT")
        return len(found)
    except sqlite3.Error:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return None


def deploy_migration_plan(db_path: str, plan: dict, at: str) -> dict:
    """Deploy each change in order with its own check (DM-1-02).

    Inputs: a database path, the result of load_migration_plan (checked again, hashes worked out again) and a time.
    Outputs: {"plan_id", "results": [{"change_id", "result", "verify_rows"}], "deployed", "stopped_at"}; results are VERIFIED, FAILED, SKIPPED or NOT_DEPLOYED.
    Errors: DM_BAD_PLAN; DM_BAD_TIME; DM_CHANGE_REWORKED; core's errors unchanged.
    """
    if not isinstance(plan, dict) or set(plan) != {"plan_id", "changes", "plan_sha256"}:
        raise _bad("DM_BAD_PLAN", "the plan must be the result of load_migration_plan")
    if not isinstance(plan["changes"], list) or any(not isinstance(item, dict) or not _CHANGE_KEYS <= set(item) for item in plan["changes"]):
        raise _bad("DM_BAD_PLAN", "the plan's changes are the wrong shape")
    raw = {"plan_id": plan["plan_id"], "changes": [{key: item[key] for key in _CHANGE_KEYS} for item in plan["changes"]]}
    checked = _check_plan(raw)
    if checked != plan:
        raise _bad("DM_BAD_PLAN", "the plan does not match its own hashes")
    _check_time(at)
    plan_id = checked["plan_id"]
    conn = _open(db_path)
    results: list = []
    deployed = 0
    stopped_at = None
    try:
        blocked = False
        for change in checked["changes"]:
            name = change["change_id"]
            verified = {
                row[0] for row in conn.execute(
                    "SELECT deploy_sha256 FROM dm_deployed_changes WHERE plan_id = ? AND change_id = ? AND result = 'VERIFIED'",
                    (plan_id, name),
                )
            }
            if verified and change["deploy_sha256"] not in verified:
                raise _bad("DM_CHANGE_REWORKED", f"change {name} was deployed with other SQL; add a new change instead")
            if verified:
                results.append({"change_id": name, "result": "SKIPPED", "verify_rows": 0})
                continue
            ready = not blocked
            for needed in change["requires"]:
                known = conn.execute(
                    "SELECT 1 FROM dm_deployed_changes WHERE plan_id = ? AND change_id = ? AND result = 'VERIFIED'", (plan_id, needed)
                ).fetchone()
                ready = ready and known is not None
            if not ready:
                blocked = True
                results.append({"change_id": name, "result": "NOT_DEPLOYED", "verify_rows": 0})
                continue
            rows = _try_change(conn, change)
            if rows is None:
                _add_deploy_row(conn, plan_id, change, "FAILED", 0, at)
                results.append({"change_id": name, "result": "FAILED", "verify_rows": 0})
                stopped_at = name
                blocked = True
                continue
            _add_deploy_row(conn, plan_id, change, "VERIFIED", rows, at)
            deployed += 1
            results.append({"change_id": name, "result": "VERIFIED", "verify_rows": rows})
    finally:
        conn.close()
    return {"plan_id": plan_id, "results": results, "deployed": deployed, "stopped_at": stopped_at}


def _check_chain(conn: sqlite3.Connection) -> tuple:
    """Inputs: a connection. Outputs: (the newest entry hash or the zero hash, the chain length). Errors: DM_LOG_BROKEN naming the first bad seq."""
    previous = _ZERO_HASH
    length = 0
    for row in conn.execute(
        "SELECT seq, case_id, table_name, row_key, action, by_person, why, at, prev_sha256, entry_sha256 FROM dm_change_log ORDER BY seq"
    ).fetchall():
        body = {
            "seq": row[0], "case_id": row[1], "table_name": row[2], "row_key": row[3], "action": row[4],
            "by_person": row[5], "why": row[6], "at": row[7], "prev_sha256": row[8],
        }
        if row[8] != previous or row[9] != _row_hash(body):
            raise _bad("DM_LOG_BROKEN", f"the change log is broken at seq {row[0]}")
        previous = row[9]
        length += 1
    return previous, length


def _add_log_entry(conn: sqlite3.Connection, change: object) -> dict:
    """Inputs: a connection inside a transaction and a change. Outputs: the DM-1-03 result. Errors: DM_BAD_CHANGE; DM_UNKNOWN_MATTER; DM_BAD_TIME; DM_LOG_BROKEN."""
    if not isinstance(change, dict) or set(change) != _LOG_KEYS:
        raise _bad("DM_BAD_CHANGE", "a change is exactly case_id, table, row_key, action, by, why and at")
    if change["action"] not in _ACTIONS:
        raise _bad("DM_BAD_CHANGE", "action is ADD, CORRECT, READ or COPY_OUT")
    table = change["table"]
    if not isinstance(table, str) or not _TABLE_NAME.fullmatch(table):
        raise _bad("DM_BAD_CHANGE", "table must be 1 to 60 lowercase letters, digits or _")
    if not _text_between(change["row_key"], 1, 200) or not _text_between(change["by"], 1, 80) or not _text_between(change["why"], 1, 500):
        raise _bad("DM_BAD_CHANGE", "row_key, by or why has the wrong length")
    _check_time(change["at"])
    if not isinstance(change["case_id"], str) or not conn.execute(
        "SELECT 1 FROM matters WHERE matter_id = ?", (change["case_id"],)
    ).fetchone():
        raise _bad("DM_UNKNOWN_MATTER", "the matter is not registered")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        raise _bad("DM_BAD_CHANGE", "the table is not in the database")
    previous, length = _check_chain(conn)
    body = {
        "seq": length + 1, "case_id": change["case_id"], "table_name": table, "row_key": change["row_key"],
        "action": change["action"], "by_person": change["by"], "why": change["why"], "at": change["at"],
        "prev_sha256": previous,
    }
    entry = _row_hash(body)
    conn.execute(
        "INSERT INTO dm_change_log(seq, case_id, table_name, row_key, action, by_person, why, at, prev_sha256, entry_sha256) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (body["seq"], body["case_id"], table, body["row_key"], body["action"], body["by_person"], body["why"], body["at"], previous, entry),
    )
    return {"seq": body["seq"], "entry_sha256": entry, "prev_sha256": previous, "chain_length": length + 1, "chain_ok": True}


def _run_in_transaction(db_path: str, work) -> object:
    """Inputs: a database path and a function that takes a connection. Outputs: what the function returns, after commit. Errors: whatever the function raises, after rollback."""
    conn = _open(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = work(conn)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return result
    finally:
        conn.close()


def record_data_change(db_path: str, change: dict) -> dict:
    """Write down one addition, correction, read or copy-out of case data in a hash chain (DM-1-03).

    Inputs: a database path and {"case_id", "table", "row_key", "action", "by", "why", "at"}.
    Outputs: {"seq", "entry_sha256", "prev_sha256", "chain_length", "chain_ok": True}.
    Errors: DM_BAD_CHANGE; DM_UNKNOWN_MATTER; DM_BAD_TIME; DM_LOG_BROKEN naming the first bad seq (nothing is added to a broken log).
    """
    return _run_in_transaction(db_path, lambda conn: _add_log_entry(conn, change))


def _current_roles(conn: sqlite3.Connection, case_id: str) -> dict:
    """Inputs: a connection and a case id. Outputs: every person's newest role, sorted by person. Errors: none."""
    roles: dict = {}
    for person, role in conn.execute("SELECT person, role FROM dm_case_roles WHERE case_id = ? ORDER BY row_id", (case_id,)):
        roles[person] = role
    return dict(sorted(roles.items()))


def _check_grant(grant: object) -> dict:
    """Inputs: a grant. Outputs: the grant. Errors: DM_BAD_GRANT; DM_BAD_TIME."""
    if not isinstance(grant, dict) or set(grant) != _GRANT_KEYS:
        raise _bad("DM_BAD_GRANT", "a grant is exactly case_id, person, role, granted_by and at")
    if not _text_between(grant["person"], 1, 80) or not _text_between(grant["granted_by"], 1, 80) or grant["role"] not in _ROLES:
        raise _bad("DM_BAD_GRANT", "person, granted_by or role is wrong")
    if not grant["person"].strip() or not grant["granted_by"].strip():
        raise _bad("DM_BAD_GRANT", "person and granted_by must not be blank")
    _check_time(grant["at"])
    return grant


def record_case_role(db_path: str, grant: dict) -> dict:
    """Record who may see or change a case, and log it (DM-1-04).

    Inputs: a database path and {"case_id", "person", "role", "granted_by", "at"}; role is OWNER, EDITOR, READER or NONE.
    Outputs: {"case_id", "person", "role", "granted_by", "roles"}, where roles is every person's current role, sorted by person.
    Errors: DM_BAD_GRANT; DM_UNKNOWN_MATTER; DM_NOT_OWNER; DM_LAST_OWNER; DM_BAD_TIME.
    """
    checked = _check_grant(grant)

    def work(conn: sqlite3.Connection) -> dict:
        """Inputs: a connection in a transaction. Outputs: the result. Errors: as record_case_role."""
        case_id = checked["case_id"]
        if not isinstance(case_id, str) or not conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone():
            raise _bad("DM_UNKNOWN_MATTER", "the matter is not registered")
        roles = _current_roles(conn, case_id)
        person, granter, role = checked["person"], checked["granted_by"], checked["role"]
        if not roles:
            if role != "OWNER" or granter != person:
                raise _bad("DM_BAD_GRANT", "the first grant for a case is OWNER, given by the person to themself")
        elif roles.get(granter) != "OWNER":
            raise _bad("DM_NOT_OWNER", "only a current OWNER may grant")
        elif roles.get(person) == "OWNER" and role != "OWNER" and list(roles.values()).count("OWNER") == 1:
            raise _bad("DM_LAST_OWNER", "the last OWNER of a case cannot be given another role")
        conn.execute(
            "INSERT INTO dm_case_roles(case_id, person, role, granted_by, at) VALUES (?, ?, ?, ?, ?)",
            (case_id, person, role, granter, checked["at"]),
        )
        _add_log_entry(conn, {
            "case_id": case_id, "table": "dm_case_roles", "row_key": f"{case_id}:{person}", "action": "ADD",
            "by": granter, "why": f"role {role} for {person}", "at": checked["at"],
        })
        return {"case_id": case_id, "person": person, "role": role, "granted_by": granter, "roles": _current_roles(conn, case_id)}

    return _run_in_transaction(db_path, work)


def _read_only_authorizer(action: int, arg1, arg2, db_name, trigger) -> int:
    """SQLite authorizer for the view. Inputs: SQLite's five authorizer arguments. Outputs: SQLITE_OK for SELECT, READ and FUNCTION, otherwise SQLITE_DENY. Errors: none."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _check_query(query: object) -> dict:
    """Inputs: a query. Outputs: the query. Errors: DM_BAD_QUERY for the wrong shape."""
    if not isinstance(query, dict) or set(query) != _QUERY_KEYS:
        raise _bad("DM_BAD_QUERY", "a query is exactly table, columns, where and limit")
    columns, where, limit = query["columns"], query["where"], query["limit"]
    if not isinstance(query["table"], str) or not query["table"]:
        raise _bad("DM_BAD_QUERY", "table must be text")
    if not isinstance(columns, list) or not 1 <= len(columns) <= 30 or any(not isinstance(item, str) for item in columns) or len(set(columns)) != len(columns):
        raise _bad("DM_BAD_QUERY", "columns is a list of 1 to 30 column names, each once")
    if not isinstance(where, dict) or len(where) > 5 or any(
        isinstance(value, bool) or not isinstance(value, (str, int)) for value in where.values()
    ):
        raise _bad("DM_BAD_QUERY", "where is an object of at most 5 columns, each equal to a text or a whole number")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise _bad("DM_BAD_QUERY", "limit is a whole number from 1 to 500")
    return query


def _quote(name: str) -> str:
    """Inputs: a checked column or table name. Outputs: the name in double quotes. Errors: none."""
    return '"' + name.replace('"', '""') + '"'


def run_read_only_view(db_path: str, case_id: str, person: str, query: dict, at: str) -> dict:
    """Look at one case's rows without any way to change them, and log the look (DM-1-05).

    Inputs: a database path, a registered matter id, a person with a READER, EDITOR or OWNER role, a query {"table", "columns", "where", "limit"} and a time.
    Outputs: {"table", "columns", "rows", "row_count", "truncated", "logged_seq"}.
    Errors: DM_NO_ACCESS; DM_NOT_CASE_TABLE; DM_BAD_QUERY; DM_NOT_READ_ONLY; DM_UNKNOWN_MATTER; DM_BAD_TIME; core's errors unchanged.
    """
    _check_time(at)
    if not isinstance(person, str) or not person.strip():
        raise _bad("DM_NO_ACCESS", "person must be text")
    setup = _open(db_path)
    try:
        if not isinstance(case_id, str) or not setup.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone():
            raise _bad("DM_UNKNOWN_MATTER", "the matter is not registered")
        role = _current_roles(setup, case_id).get(person)
    finally:
        setup.close()
    if role not in _READ_ROLES:
        raise _bad("DM_NO_ACCESS", f"{person} has no access to this case")
    checked = _check_query(query)
    table, columns, where, limit = checked["table"], checked["columns"], checked["where"], checked["limit"]
    reader = core.open_uclrcde_db(db_path)
    try:
        if not reader.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            raise _bad("DM_NOT_CASE_TABLE", "the table has no case_id column")
        known = [row[1] for row in reader.execute(f"PRAGMA table_info({_quote(table)})")]
        if "case_id" not in known:
            raise _bad("DM_NOT_CASE_TABLE", "the table has no case_id column")
        if any(name not in known for name in columns) or any(name not in known for name in where):
            raise _bad("DM_BAD_QUERY", "a column is not in the table")
        statement = (
            "SELECT " + ", ".join(_quote(name) for name in columns) + " FROM " + _quote(table) + " WHERE case_id = ?"
            + "".join(f" AND {_quote(name)} = ?" for name in where) + " ORDER BY rowid LIMIT ?"
        )
        values = [case_id, *where.values(), limit + 1]
        reader.set_authorizer(_read_only_authorizer)
        try:
            fetched = reader.execute(statement, values).fetchall()
        except sqlite3.DatabaseError as error:
            if "not authorized" in str(error):
                raise _bad("DM_NOT_READ_ONLY", "the view may only read") from error
            raise
    finally:
        reader.close()
    rows = [dict(zip(columns, row)) for row in fetched[:limit]]
    logged = record_data_change(db_path, {
        "case_id": case_id, "table": table, "row_key": f"{table}:{len(rows)}", "action": "READ",
        "by": person, "why": f"read-only view by {person}", "at": at,
    })
    return {
        "table": table, "columns": list(columns), "rows": rows, "row_count": len(rows),
        "truncated": len(fetched) > limit, "logged_seq": logged["seq"],
    }
