"""UCLRCDE Batch LS-K: backup helper routes by role, public or made-up text only.

A small copy of the route idea so UCLRCDE can run alone. Routes are named in
settings (company names may appear there, never here). Case files never go to
an online route, and the built-in "No AI" route is always last.

Python 3.11+ standard library only. No network. Never imports APCCS code.
Every refusal raises ValueError whose message starts with a code.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timezone

import uclrcde_core as core

ROLES = ("Finder", "Critic", "Builder", "Inspector")
DATA_CLASSES = ("MADE_UP", "PUBLIC", "CASE_FILE")
ACCESS_TYPES = ("app", "official_cli", "api_key", "self_hosted", "on_device", "none")
FORBIDDEN_ACCESS_TYPES = ("browser_automation", "session_harvesting")
NO_AI_NAME = "No AI"
_ROUTE_FIELDS = (
    "name", "roles", "access_type", "cost", "allowed_data", "online", "daily_cap", "healthy", "request_options",
)

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+?\(?\d(?:[\s.\-()\[\]]*\d){6,}")
_PRIVATE_MARKER = re.compile(r"private\s*[—–\-]+\s*don[’'`]?t\s+share", re.IGNORECASE)


def _refuse(code: str, detail: str = ""):
    raise ValueError(f"{code}: {detail}" if detail else code)


def _no_ai_route() -> dict:
    return {
        "name": NO_AI_NAME,
        "roles": list(ROLES),
        "access_type": "none",
        "cost": 0,
        "allowed_data": list(DATA_CLASSES),
        "online": False,
        "daily_cap": 0,
        "healthy": True,
        "request_options": {},
        "built_in": True,
    }


def _check_route(route, index: int) -> dict:
    if not isinstance(route, dict):
        _refuse("INVALID_ROUTE", f"route {index} is not an object")
    for field in _ROUTE_FIELDS:
        if field not in route:
            _refuse("MISSING_ROUTE_FIELD", f"route {index} lacks {field}")
    name = route["name"]
    if not isinstance(name, str) or not name.strip():
        _refuse("INVALID_ROUTE_FIELD", f"route {index} name must be a non-empty string")
    if name.strip().casefold() == NO_AI_NAME.casefold():
        _refuse("RESERVED_ROUTE_NAME", f"{NO_AI_NAME!r} is built in and cannot be set in settings")
    roles = route["roles"]
    if not isinstance(roles, list) or not roles:
        _refuse("INVALID_ROUTE_FIELD", f"route {index} roles must be a non-empty list")
    for role in roles:
        if role not in ROLES:
            _refuse("UNKNOWN_ROLE", f"route {index} has role {role!r}")
    access = route["access_type"]
    if access in FORBIDDEN_ACCESS_TYPES:
        _refuse("FORBIDDEN_ACCESS_TYPE", f"route {index} uses {access}")
    if access not in ACCESS_TYPES:
        _refuse("INVALID_ACCESS_TYPE", f"route {index} has access_type {access!r}")
    cost = route["cost"]
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        _refuse("INVALID_ROUTE_FIELD", f"route {index} cost must be a number")
    if cost != 0:
        _refuse("NON_ZERO_COST_REFUSED", f"route {index} costs money")
    allowed = route["allowed_data"]
    if not isinstance(allowed, list):
        _refuse("INVALID_ROUTE_FIELD", f"route {index} allowed_data must be a list")
    for item in allowed:
        if item not in DATA_CLASSES:
            _refuse("INVALID_DATA_CLASS", f"route {index} allows {item!r}")
    for flag in ("online", "healthy"):
        if not isinstance(route[flag], bool):
            _refuse("INVALID_ROUTE_FIELD", f"route {index} {flag} must be true or false")
    cap = route["daily_cap"]
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
        _refuse("INVALID_ROUTE_FIELD", f"route {index} daily_cap must be a whole number, 0 or more")
    if not isinstance(route["request_options"], dict):
        _refuse("INVALID_ROUTE_FIELD", f"route {index} request_options must be an object")
    if route["online"] and "CASE_FILE" in allowed:
        _refuse("CASE_FILE_ONLINE_ROUTE_FORBIDDEN", f"route {index} is online and allows CASE_FILE")
    clean = {field: copy.deepcopy(route[field]) for field in _ROUTE_FIELDS}
    clean["name"] = name.strip()
    return clean


def load_helper_routes_by_role(settings_json) -> dict:
    """Check a settings file and return the route table, with "No AI" always last."""
    try:
        settings = json.loads(settings_json)
    except (TypeError, ValueError):
        _refuse("INVALID_SETTINGS_JSON", "settings are not valid JSON")
    if not isinstance(settings, dict) or not isinstance(settings.get("routes"), list):
        _refuse("INVALID_SETTINGS_JSON", 'settings must be an object with a "routes" list')
    routes = [_check_route(route, i) for i, route in enumerate(settings["routes"])]
    names = [r["name"].casefold() for r in routes]
    if len(set(names)) != len(names):
        _refuse("DUPLICATE_ROUTE_NAME", "two routes share a name")
    routes.append(_no_ai_route())
    return {"roles": list(ROLES), "routes": routes}


def _is_offline_safe(route: dict) -> bool:
    return route.get("online") is False and (
        route.get("access_type") == "on_device" or (route.get("built_in") is True and route.get("access_type") == "none")
    )


def pick_helper_route_for_data_class(routes_table, role_name, data_class, used_today=None) -> dict:
    """Pick the first usable route for a role; "No AI" if none qualifies."""
    if data_class not in DATA_CLASSES:
        _refuse("INVALID_DATA_CLASS", f"{data_class!r} is not a data class")
    if role_name not in ROLES:
        _refuse("UNKNOWN_ROLE", f"{role_name!r} is not a role")
    if not isinstance(routes_table, dict) or not isinstance(routes_table.get("routes"), list):
        _refuse("INVALID_ROUTE_TABLE", "routes_table must come from load_helper_routes_by_role")
    used = {} if used_today is None else used_today
    if not isinstance(used, dict) or any(
        not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, int) or v < 0 for k, v in used.items()
    ):
        _refuse("INVALID_USED_TODAY", "used_today must map route names to counts of 0 or more")
    routes = routes_table["routes"]
    for route in routes:
        if not isinstance(route, dict):
            _refuse("INVALID_ROUTE_TABLE", "a route is not an object")
        if route.get("online") is True and "CASE_FILE" in (route.get("allowed_data") or []):
            _refuse("CASE_FILE_ONLINE_ROUTE_FORBIDDEN", f"route {route.get('name')!r} is online and allows CASE_FILE")
    for route in routes:
        if route.get("built_in") is True:
            continue
        if role_name not in (route.get("roles") or []) or route.get("healthy") is not True:
            continue
        if data_class not in (route.get("allowed_data") or []):
            continue
        if used.get(route.get("name"), 0) >= route.get("daily_cap", 0):
            continue
        if data_class == "CASE_FILE" and not _is_offline_safe(route):
            continue
        return copy.deepcopy(route)
    return _no_ai_route()


def _contains_personal_details(text: str) -> bool:
    return bool(_EMAIL.search(text) or _PHONE.search(text) or _PRIVATE_MARKER.search(text))


def prepare_public_helper_request(route_dict, payload_text, data_class, approved_by_person, max_chars) -> dict:
    """Build a request for made-up or public text. Nothing is sent."""
    if data_class == "CASE_FILE":
        _refuse("CASE_FILE_OFF_PHONE_REFUSED", "case files never go to a helper request")
    if data_class not in ("MADE_UP", "PUBLIC"):
        _refuse("INVALID_DATA_CLASS", f"{data_class!r} is not MADE_UP or PUBLIC")
    if not isinstance(route_dict, dict) or not isinstance(route_dict.get("online"), bool):
        _refuse("INVALID_ROUTE", "route_dict must be a route with an online flag")
    if not isinstance(payload_text, str) or not payload_text.strip():
        _refuse("INVALID_PAYLOAD_TEXT", "payload_text must be a non-empty string")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        _refuse("INVALID_MAX_CHARS", "max_chars must be a whole number, 1 or more")
    if len(payload_text) > max_chars:
        _refuse("CHAR_LIMIT_EXCEEDED", f"{len(payload_text)} characters is over the limit of {max_chars}")
    if _contains_personal_details(payload_text):
        _refuse("PII_IN_PUBLIC_REQUEST", "the text holds an email, a phone number or a private marker")
    if data_class not in (route_dict.get("allowed_data") or []):
        _refuse("DATA_CLASS_NOT_ALLOWED_FOR_ROUTE", f"route does not allow {data_class}")
    if route_dict["online"] and approved_by_person is not True:
        _refuse("PERSON_APPROVAL_REQUIRED", "a person must approve before anything goes to an online route")
    return {
        "route_name": route_dict.get("name"),
        "data_class": data_class,
        "payload_text": payload_text,
        "char_count": len(payload_text),
        "online": route_dict["online"],
        "approved_by_person": approved_by_person is True,
        "request_options": copy.deepcopy(route_dict.get("request_options") or {}),
        "sent": False,
        "not_checked": ["street addresses are not scanned"],
    }


_AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS helper_route_audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_name TEXT NOT NULL,
    role_name TEXT NOT NULL,
    access_type TEXT NOT NULL,
    data_class TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    char_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    logged_at TEXT NOT NULL
)
"""


def log_helper_route_call_hash_only(db_path, role_name, access_type, data_class, payload_text, status, route_name="") -> dict:
    """Add one audit row holding only a SHA-256 fingerprint and a character count."""
    for field, value in (("role_name", role_name), ("status", status)):
        if not isinstance(value, str) or not value.strip():
            _refuse("MISSING_AUDIT_FIELD", f"{field} must be a non-empty string")
    if data_class not in DATA_CLASSES:
        _refuse("INVALID_DATA_CLASS", f"{data_class!r} is not a data class")
    if not isinstance(payload_text, str):
        _refuse("INVALID_PAYLOAD_TEXT", "payload_text must be a string")
    if access_type not in ACCESS_TYPES:
        _refuse("INVALID_ACCESS_TYPE", f"{access_type!r} is not an access type")
    if not isinstance(route_name, str):
        _refuse("MISSING_AUDIT_FIELD", "route_name must be a string")
    record = {
        "route_name": route_name.strip(),
        "role_name": role_name.strip(),
        "access_type": access_type,
        "data_class": data_class,
        "payload_sha256": hashlib.sha256(payload_text.encode("utf-8")).hexdigest(),
        "char_count": len(payload_text),
        "status": status.strip(),
        "logged_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_AUDIT_SCHEMA)
            cursor = conn.execute(
                "INSERT INTO helper_route_audit (route_name, role_name, access_type, data_class, payload_sha256, char_count, status, logged_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(record[k] for k in (
                    "route_name", "role_name", "access_type", "data_class", "payload_sha256", "char_count", "status", "logged_at",
                )),
            )
            record["audit_id"] = cursor.lastrowid
    finally:
        conn.close()
    return record


def execute_no_ai_role_fallback(db_path, case_id, query_words) -> dict:
    """Search a case's locked documents with no AI and no network."""
    if not isinstance(case_id, str) or not case_id.strip():
        _refuse("INVALID_CASE_ID", "case_id must be a non-empty string")
    if not isinstance(query_words, str) or not query_words.strip():
        _refuse("EMPTY_QUERY_WORDS", "query_words must be a non-empty string")
    words = query_words.strip()
    try:
        doc_ids = core.search_locked_documents(db_path, case_id, words)
    except ValueError as exc:
        _refuse("INVALID_CASE_ID", str(exc))
    passages = []
    conn = core.open_uclrcde_db(db_path)
    try:
        titles = {
            doc_id: conn.execute("SELECT title FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()[0]
            for doc_id in doc_ids
        }
    finally:
        conn.close()
    for doc_id in doc_ids:
        for hit in core.find_literal_in_locked_document(db_path, doc_id, words):
            passages.append({
                "doc_id": doc_id,
                "title": titles[doc_id],
                "char_offset": hit["char_offset"],
                "end_offset": hit["end_offset"],
                "line": hit["line"],
            })
    return {
        "route_role": "No_AI",
        "ai_used": False,
        "case_id": case_id.strip(),
        "query_words": words,
        "document_ids": doc_ids,
        "passages": passages,
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }
