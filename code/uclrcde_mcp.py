"""UCLRCDE Batch MCP-U1: read-only public-law tool core, plain /api door and receipt log.

Inputs: the path to a UCLRCDE database and plain request dictionaries.
Outputs: plain dictionaries. Every tool answer, including a refusal, carries
a receipt (tool, inputs, result fingerprint, UTC time, code version and the
SHA-256 fingerprint of the stored data used), and the same receipt is written
as one new row of the add-only table mcp_tool_receipts.
Errors: bad input becomes a REJECTED answer or a JSON-RPC error, never a guess.

Only stored public law is ever served. A document counts as public law only
when it has a source_provenance or official_law_provenance row and no
document_cards row with private_flag other than 0; anything else is refused as
possible case-file data. Quotes are inert data: they are only compared to
stored text, never run or followed. Standard library only. Nothing here opens
a network connection, and no function updates or deletes a stored row.
Hosting is not part of this batch.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from uclrcde_core import open_uclrcde_db
from uclrcde_decisions import CASE_FILE, PUBLIC_LAW
from uclrcde_oracle import KNOWN_COURT_CODES, find_canadian_citations
from uclrcde_sources import (
    check_section_in_force_on,
    verify_quote_in_locked_document,
    verify_quote_in_passage,
)


MCP_PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-03-26")
STATELESS_PROTOCOL_VERSION = MCP_PROTOCOL_VERSIONS[0]
NEUTRAL_CITATION_RE = re.compile(r"(?P<year>\d{4}) (?P<court>[A-Z]{2,10}) (?P<number>\d{1,5})")
API_RATE_LIMIT_MAX_REQUESTS = 60
API_RATE_LIMIT_WINDOW_SECONDS = 3600
TOOLS_LIST_TTL_MS = 300000
TOOLS_LIST_CACHE_SCOPE = "public"
SERVER_NAME = "uclrcde-mcp"
LOCAL_ORIGIN_HOSTS = ("127.0.0.1", "localhost")
SERVED_DATA_CLASS = PUBLIC_LAW.value
REFUSED_DATA_CLASS = CASE_FILE.value

_RECEIPTS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS mcp_tool_receipts ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_sha256 TEXT, tool_name TEXT, "
    "inputs_json TEXT, result_json TEXT, code_version TEXT, data_sha256 TEXT, called_at TEXT)"
)
_MARKER_RE = re.compile(r"\[(\d+)\]")

_NO_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": False}


def _string_arguments(*names: str) -> dict:
    return {
        "type": "object",
        "properties": {name: {"type": "string"} for name in names},
        "required": list(names),
        "additionalProperties": False,
    }


UCLRCDE_MCP_TOOLS = (
    {
        "name": "check_rule_quote",
        "description": "Check a rule quote word for word against the stored public copy and that the section was in force on the material date.",
        "inputSchema": _string_arguments("rule_id", "section_ref", "quote", "material_date"),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "check_citation_format",
        "description": "Check that the whole input is one Canadian neutral citation (year, known court, number).",
        "inputSchema": _string_arguments("citation"),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "check_case_quote",
        "description": "Check a quote against one numbered paragraph of a stored public judgment.",
        "inputSchema": _string_arguments("citation", "paragraph", "quote"),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_sources",
        "description": "List the stored public-law sources with dates and SHA-256 fingerprints. Never lists case files.",
        "inputSchema": _NO_ARGUMENTS,
        "annotations": {"readOnlyHint": True},
    },
)
_TOOL_ARGUMENTS = {tool["name"]: tuple(tool["inputSchema"]["properties"]) for tool in UCLRCDE_MCP_TOOLS}
_RATE_STATE: dict[str, list[datetime]] = {}


def _utc(now: datetime | None) -> datetime:
    """Inputs: an aware datetime or None. Outputs: that time, or now, in UTC. Errors: none."""
    moment = now if now is not None else datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc)


def _canonical_json(value: Any) -> str:
    """Inputs: JSON-ready value. Outputs: sorted, compact JSON text. Errors: TypeError."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _receipt(tool: str, inputs: dict, result: dict, code_version: str,
             data_sha256: str | None, now: datetime | None) -> dict:
    """Inputs: tool, inputs, result, version, data hash, time. Outputs: receipt dict. Errors: none."""
    body = {
        "tool": tool,
        "inputs": inputs,
        "result_status": result.get("status"),
        "result_sha256": _sha256_text(_canonical_json(result)),
        "called_at": _utc(now).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_version": code_version,
        "data_sha256": data_sha256,
    }
    body["receipt_sha256"] = _sha256_text(_canonical_json(body))
    return body


def _record_receipt(db_path, result: dict, receipt: dict) -> None:
    """Inputs: database path, result, receipt. Outputs: none. Adds exactly one new row; never updates or deletes."""
    conn = open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_RECEIPTS_SCHEMA)
            conn.execute(
                "INSERT INTO mcp_tool_receipts "
                "(receipt_sha256, tool_name, inputs_json, result_json, code_version, data_sha256, called_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    receipt["receipt_sha256"], receipt["tool"], _canonical_json(receipt["inputs"]),
                    _canonical_json(result), receipt["code_version"], receipt["data_sha256"], receipt["called_at"],
                ),
            )
    finally:
        conn.close()


def _answer(db_path, tool: str, inputs: dict, result: dict, code_version: str,
            data_sha256: str | None, now: datetime | None) -> dict:
    """Inputs: a finished result and its context. Outputs: the result plus a logged receipt.

    Errors: sqlite3.Error or ValueError when the receipt row cannot be written.
    """
    receipt = _receipt(tool, inputs, result, code_version, data_sha256, now)
    _record_receipt(db_path, result, receipt)
    answer = dict(result)
    answer["receipt"] = receipt
    return answer


def _rejected(reason: str, **fields: Any) -> dict:
    return {"status": "REJECTED", "verified": False, "reason": reason, **fields}


def _public_law_document(conn: sqlite3.Connection, doc_id: str) -> tuple[dict | None, str]:
    """Inputs: open database, document id. Outputs: (document, "") if it is stored public law, else (None, reason).

    Deny by default: public law needs a provenance row and no private card.
    """
    row = conn.execute(
        "SELECT doc_id, title, raw_text, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    if row is None:
        return None, "no stored source has this id"
    document = {"doc_id": row[0], "title": row[1], "raw_text": row[2], "sha256": row[3]}
    has_provenance = any(
        _table_exists(conn, table)
        and conn.execute(f"SELECT 1 FROM {table} WHERE doc_id = ?", (doc_id,)).fetchone() is not None
        for table in ("source_provenance", "official_law_provenance")
    )
    if not has_provenance:
        return None, f"not proven {SERVED_DATA_CLASS}: refused as possible {REFUSED_DATA_CLASS} data"
    if _table_exists(conn, "document_cards") and conn.execute(
        "SELECT 1 FROM document_cards WHERE doc_id = ? AND private_flag != 0", (doc_id,)
    ).fetchone() is not None:
        return None, f"private {REFUSED_DATA_CLASS} document: never served"
    if _sha256_text(document["raw_text"]) != document["sha256"]:
        return None, "stored text does not match its sealed fingerprint"
    return document, ""


def check_rule_quote(db_path, rule_id, section_ref, quote, material_date, code_version,
                     *, now: datetime | None = None) -> dict:
    """MCP-U101. Inputs: database, rule id, section, quote, material date (YYYY-MM-DD), code version.

    Outputs: OK with verified True only for an exact quote of a stored public rule that was in
    force on the material date; otherwise REJECTED with the reason. Always carries a logged receipt.
    Errors: none raised for bad input; sqlite3.Error only if the receipt cannot be saved.
    """
    inputs = {"rule_id": rule_id, "section_ref": section_ref, "quote": quote, "material_date": material_date}
    if not all(_nonempty(value) for value in inputs.values()):
        result = _rejected("rule_id, section_ref, quote and material_date must all be non-empty text")
        return _answer(db_path, "check_rule_quote", inputs, result, code_version, None, now)
    rule_id, section_ref, material_date = rule_id.strip(), section_ref.strip(), material_date.strip()
    conn = open_uclrcde_db(db_path)
    try:
        document, reason = _public_law_document(conn, rule_id)
    finally:
        conn.close()
    if document is None:
        return _answer(db_path, "check_rule_quote", inputs, _rejected(reason), code_version, None, now)
    fingerprint = document["sha256"]
    try:
        quote_check = verify_quote_in_locked_document(db_path, rule_id, quote)
        if not quote_check["verified"]:
            return _answer(db_path, "check_rule_quote", inputs,
                           _rejected("quote does not match the stored copy word for word", source_sha256=fingerprint),
                           code_version, fingerprint, now)
        in_force = check_section_in_force_on(db_path, rule_id, section_ref, material_date)
    except ValueError as error:
        return _answer(db_path, "check_rule_quote", inputs, _rejected(str(error), source_sha256=fingerprint),
                       code_version, fingerprint, now)
    if in_force["status"] != "IN_FORCE":
        reason = (
            "no person-checked in-force dates are recorded for this section" if in_force["status"] == "DATE_NOT_CHECKED"
            else f"section was not in force on the material date ({in_force['status']})"
        )
        return _answer(db_path, "check_rule_quote", inputs,
                       _rejected(reason, in_force_status=in_force["status"], source_sha256=fingerprint),
                       code_version, fingerprint, now)
    result = {
        "status": "OK", "verified": True, "rule_id": rule_id, "section_ref": section_ref,
        "material_date": in_force["event_date"], "in_force_status": "IN_FORCE",
        "char_offset": quote_check["char_offset"], "end_offset": quote_check["end_offset"],
        "source_sha256": fingerprint,
    }
    return _answer(db_path, "check_rule_quote", inputs, result, code_version, fingerprint, now)


def check_citation_format(db_path, citation, code_version, *, now: datetime | None = None) -> dict:
    """MCP-U102. Inputs: database, citation text, code version.

    Outputs: OK with valid True when the whole stripped input is one neutral citation with a
    known court code; otherwise REJECTED "invalid neutral citation shape". Receipt always logged.
    Errors: none raised for bad input.
    """
    inputs = {"citation": citation}
    shape_reason = "invalid neutral citation shape"
    if not isinstance(citation, str):
        result = {"status": "REJECTED", "valid": False, "reason": shape_reason}
        return _answer(db_path, "check_citation_format", inputs, result, code_version, None, now)
    stripped = citation.strip()
    valid = False
    if NEUTRAL_CITATION_RE.fullmatch(stripped):
        try:
            found = find_canadian_citations(stripped)
        except ValueError:
            found = []
        valid = (
            len(found) == 1 and found[0]["status"] == "FORMAT_OK"
            and found[0]["start"] == 0 and found[0]["end"] == len(stripped)
            and found[0]["court"] in KNOWN_COURT_CODES
        )
    if valid:
        result = {"status": "OK", "valid": True, "citation": stripped}
    else:
        result = {"status": "REJECTED", "valid": False, "reason": shape_reason}
    return _answer(db_path, "check_citation_format", inputs, result, code_version, None, now)


def _paragraph_text(conn: sqlite3.Connection, document: dict, number: int) -> str | None:
    """Inputs: open database, public document, paragraph number. Outputs: locked paragraph text or None.

    Uses paragraph_anchors when they exist for the document; otherwise the locked text after the
    marker [N] up to the next [number] marker or the end (architect ruling 2).
    """
    raw = document["raw_text"]
    if _table_exists(conn, "paragraph_anchors") and _table_exists(conn, "document_cards"):
        anchors = conn.execute(
            "SELECT a.para_num, a.char_offset, a.end_offset FROM paragraph_anchors a "
            "JOIN document_cards c ON c.card_id = a.card_id WHERE c.doc_id = ? AND c.private_flag = 0",
            (document["doc_id"],),
        ).fetchall()
        if anchors:
            for para_num, start, end in anchors:
                if para_num == number and 0 <= start < end <= len(raw):
                    return raw[start:end]
            return None
    markers = list(_MARKER_RE.finditer(raw))
    for index, marker in enumerate(markers):
        if int(marker.group(1)) == number:
            end = markers[index + 1].start() if index + 1 < len(markers) else len(raw)
            return raw[marker.end():end].strip()
    return None


def check_case_quote(db_path, citation, paragraph, quote, code_version, *, now: datetime | None = None) -> dict:
    """MCP-U103. Inputs: database, neutral citation, paragraph number (text), quote, code version.

    Outputs: OK with verified True only for an exact quote of that paragraph of a stored public
    judgment; otherwise REJECTED with the reason. The quote is inert data. Receipt always logged.
    Errors: none raised for bad input.
    """
    inputs = {"citation": citation, "paragraph": paragraph, "quote": quote}
    if not all(_nonempty(value) for value in inputs.values()):
        return _answer(db_path, "check_case_quote", inputs,
                       _rejected("citation, paragraph and quote must all be non-empty text"), code_version, None, now)
    paragraph_text = paragraph.strip()
    if not (paragraph_text.isascii() and paragraph_text.isdigit() and int(paragraph_text) >= 1):
        return _answer(db_path, "check_case_quote", inputs,
                       _rejected("paragraph must be a whole number of at least 1"), code_version, None, now)
    number = int(paragraph_text)
    wanted = " ".join(citation.split())
    conn = open_uclrcde_db(db_path)
    try:
        row = None
        if _table_exists(conn, "source_provenance"):
            row = conn.execute(
                "SELECT doc_id FROM source_provenance WHERE citation = ? COLLATE NOCASE", (wanted,)
            ).fetchone()
        if row is None:
            return _answer(db_path, "check_case_quote", inputs,
                           _rejected("no stored public judgment has this citation"), code_version, None, now)
        document, reason = _public_law_document(conn, row[0])
        if document is None:
            return _answer(db_path, "check_case_quote", inputs, _rejected(reason), code_version, None, now)
        passage = _paragraph_text(conn, document, number)
    finally:
        conn.close()
    fingerprint = document["sha256"]
    if passage is None:
        return _answer(db_path, "check_case_quote", inputs,
                       _rejected(f"paragraph {number} was not found in the stored judgment", source_sha256=fingerprint),
                       code_version, fingerprint, now)
    try:
        checked = verify_quote_in_passage(quote, passage)
    except ValueError as error:
        return _answer(db_path, "check_case_quote", inputs, _rejected(str(error), source_sha256=fingerprint),
                       code_version, fingerprint, now)
    if not checked["verified"]:
        return _answer(db_path, "check_case_quote", inputs,
                       _rejected(f"quote does not match paragraph {number} word for word", source_sha256=fingerprint),
                       code_version, fingerprint, now)
    result = {
        "status": "OK", "verified": True, "citation": wanted, "paragraph": number,
        "doc_id": document["doc_id"], "original_text": checked["original_text"], "source_sha256": fingerprint,
    }
    return _answer(db_path, "check_case_quote", inputs, result, code_version, fingerprint, now)


def list_sources(db_path, code_version, *, now: datetime | None = None) -> dict:
    """MCP-U104. Inputs: database, code version.

    Outputs: OK with every stored public-law source (doc_id, title, citation, consolidated_to,
    saved_at, sha256). Private case files and anything without provenance are never listed.
    """
    conn = open_uclrcde_db(db_path)
    try:
        found: dict[str, dict] = {}
        for table, query in (
            ("source_provenance",
             "SELECT d.doc_id, d.title, p.citation, NULL, p.fetched_at, d.sha256 "
             "FROM source_provenance p JOIN source_documents d ON d.doc_id = p.doc_id"),
            ("official_law_provenance",
             "SELECT d.doc_id, d.title, p.short_title, p.consolidated_to, p.fetched_at, d.sha256 "
             "FROM official_law_provenance p JOIN source_documents d ON d.doc_id = p.doc_id"),
        ):
            if not _table_exists(conn, table):
                continue
            for doc_id, title, citation, consolidated_to, saved_at, digest in conn.execute(query).fetchall():
                found[doc_id] = {
                    "doc_id": doc_id, "title": title, "citation": citation, "consolidated_to": consolidated_to,
                    "saved_at": saved_at, "sha256": digest, "data_class": SERVED_DATA_CLASS,
                }
        if _table_exists(conn, "document_cards"):
            for (doc_id,) in conn.execute("SELECT doc_id FROM document_cards WHERE private_flag != 0").fetchall():
                found.pop(doc_id, None)
    finally:
        conn.close()
    sources = [found[key] for key in sorted(found)]
    result = {"status": "OK", "count": len(sources), "sources": sources}
    return _answer(db_path, "list_sources", {}, result, code_version, _sha256_text(_canonical_json(sources)), now)


def _run_tool(name: str, arguments: Any, context: dict, now: datetime) -> dict:
    """Inputs: tool name, caller arguments, server context, time. Outputs: the tool's logged answer.

    Errors: missing, extra or non-text arguments give a REJECTED answer with a receipt.
    """
    expected = _TOOL_ARGUMENTS[name]
    db_path, version = context["db_path"], context["code_version"]
    if not isinstance(arguments, dict) or set(arguments) != set(expected) or not all(
            isinstance(arguments[key], str) for key in expected):
        rejected = _rejected("missing or unexpected arguments", expected_arguments=list(expected))
        inputs = arguments if isinstance(arguments, dict) else {"arguments": repr(arguments)}
        return _answer(db_path, name, inputs, rejected, version, None, now)
    if name == "check_rule_quote":
        return check_rule_quote(db_path, arguments["rule_id"], arguments["section_ref"], arguments["quote"],
                                arguments["material_date"], version, now=now)
    if name == "check_citation_format":
        return check_citation_format(db_path, arguments["citation"], version, now=now)
    if name == "check_case_quote":
        return check_case_quote(db_path, arguments["citation"], arguments["paragraph"], arguments["quote"],
                                version, now=now)
    return list_sources(db_path, version, now=now)


def _http(status: int, body: Any, extra_headers: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    headers.update(extra_headers or {})
    return {"http_status": status, "headers": headers, "body": body}


def _rpc_error(message_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _origin_allowed(origin: str) -> bool:
    """Inputs: Origin header value. Outputs: True for http(s) origins on 127.0.0.1 or localhost."""
    try:
        parts = urlsplit(origin)
        return parts.scheme in ("http", "https") and parts.hostname in LOCAL_ORIGIN_HOSTS
    except ValueError:
        return False


def _rate_allowed(state: dict, client_ip: str, now: datetime) -> bool:
    """Inputs: in-memory state, client IP, time. Outputs: False after 60 requests in an hour."""
    recent = [moment for moment in state.get(client_ip, [])
              if (now - moment).total_seconds() < API_RATE_LIMIT_WINDOW_SECONDS]
    if len(recent) >= API_RATE_LIMIT_MAX_REQUESTS:
        state[client_ip] = recent
        return False
    recent.append(now)
    state[client_ip] = recent
    return True


def _server_details(code_version: str) -> dict:
    return {"capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": code_version}}


def _handle_mcp(http_method: str, request_dict: dict, headers: dict, context: dict, now: datetime) -> dict:
    """Inputs: HTTP method, request, lower-cased headers, context, time. Outputs: /mcp response.

    Errors: protocol problems become JSON-RPC errors with matching HTTP status codes.
    """
    version_header = headers.get("mcp-protocol-version")
    if version_header is not None and version_header not in MCP_PROTOCOL_VERSIONS:
        return _http(400, _rpc_error(None, -32600, "Unsupported MCP-Protocol-Version"))
    stateless = version_header == STATELESS_PROTOCOL_VERSION
    if http_method in ("GET", "DELETE"):
        if stateless:
            reason = "Stateless 2026-07-28 requests use POST only on /mcp."
        elif http_method == "GET":
            reason = "This server offers no SSE stream on /mcp (legacy clients may receive 405 for GET)."
        else:
            reason = "This server does not use sessions, so there is no session to end."
        return _http(405, {"status": "REJECTED", "reason": reason}, {"Allow": "POST"})
    if http_method != "POST":
        return _http(405, {"status": "REJECTED", "reason": "/mcp accepts POST"}, {"Allow": "POST"})
    body = request_dict.get("body")
    if isinstance(body, (str, bytes)):
        try:
            body = json.loads(body)
        except ValueError:
            return _http(400, _rpc_error(None, -32700, "Parse error"))
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        return _http(400, _rpc_error(None, -32600, "Invalid Request"))
    method, message_id = body["method"], body.get("id")
    params = body.get("params", {})
    if not isinstance(params, dict):
        return _http(400, _rpc_error(message_id, -32602, "Invalid params"))
    if stateless:
        meta = params.get("_meta")
        declared = meta.get("io.modelcontextprotocol/protocolVersion") if isinstance(meta, dict) else None
        if declared is not None and declared != version_header:
            return _http(400, _rpc_error(message_id, -32600, "Protocol version header and _meta disagree"))
        if method == "tools/call" and (headers.get("mcp-method") != method
                                       or headers.get("mcp-name") != params.get("name")):
            return _http(400, _rpc_error(message_id, -32600, "Mcp-Method and Mcp-Name must match the request"))
    if "id" not in body:
        if method.startswith("notifications/"):
            return _http(202, None)
        return _http(400, _rpc_error(None, -32600, "Requests other than notifications need an id"))
    if method == "initialize":
        requested = params.get("protocolVersion")
        chosen = requested if requested in MCP_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSIONS[0]
        result = {"protocolVersion": chosen, **_server_details(context["code_version"])}
    elif method == "server/discover":
        result = {"supportedVersions": list(MCP_PROTOCOL_VERSIONS), **_server_details(context["code_version"])}
    elif method == "tools/list":
        result = {"tools": list(UCLRCDE_MCP_TOOLS), "ttlMs": TOOLS_LIST_TTL_MS, "cacheScope": TOOLS_LIST_CACHE_SCOPE}
    elif method == "tools/call":
        name = params.get("name")
        if name not in _TOOL_ARGUMENTS:
            return _http(200, _rpc_error(message_id, -32602, "Unknown tool"))
        try:
            answer = _run_tool(name, params.get("arguments", {}), context, now)
        except (sqlite3.Error, ValueError, OSError):
            return _http(500, _rpc_error(message_id, -32603, "Receipt log failed; no answer given"))
        result = {"content": [{"type": "text", "text": _canonical_json(answer)}],
                  "structuredContent": answer, "isError": answer["status"] != "OK"}
    else:
        return _http(200, _rpc_error(message_id, -32601, "Method not found"))
    return _http(200, {"jsonrpc": "2.0", "id": message_id, "result": result})


def _handle_api(http_method: str, path: str, request_dict: dict, context: dict, now: datetime) -> dict:
    """Inputs: HTTP method, /api path, request, context, time. Outputs: plain JSON response.

    Errors: wrong method 405, unknown tool 404, bad query 400, receipt failure 500.
    """
    if http_method != "GET":
        return _http(405, {"status": "REJECTED", "reason": "/api accepts GET only"}, {"Allow": "GET"})
    name = path[len("/api/"):]
    if name not in _TOOL_ARGUMENTS:
        return _http(404, {"status": "REJECTED", "reason": "unknown tool", "allowed_tools": sorted(_TOOL_ARGUMENTS)})
    query = request_dict.get("query", {})
    if not isinstance(query, dict):
        return _http(400, {"status": "REJECTED", "reason": "query must be a dictionary"})
    try:
        return _http(200, _run_tool(name, query, context, now))
    except (sqlite3.Error, ValueError, OSError):
        return _http(500, {"status": "REJECTED", "reason": "receipt log failed; no answer given"})


def handle_uclrcde_mcp_request(db_path, request_dict: dict, headers_dict: dict, code_version: str,
                               rate_state: dict | None = None, *, now: datetime | None = None) -> dict:
    """MCP-U105. Inputs: database plus one request {path, method, body|query, client_ip}.

    Outputs: {"http_status", "headers", "body"} for the /mcp JSON-RPC door or the /api GET door.
    Errors: invalid Origin 403, rate limit 429 (60 per IP per hour, in-memory), bad requests 400,
    unknown JSON-RPC methods -32601. Both doors run the same tool functions and save a receipt row
    for every tool call. Case files stay on 127.0.0.1 and are never served here.
    """
    moment = _utc(now)
    if not isinstance(request_dict, dict) or not isinstance(headers_dict, dict):
        return _http(400, _rpc_error(None, -32600, "Invalid Request"))
    headers = {str(key).casefold(): str(value) for key, value in headers_dict.items()}
    if "origin" in headers and not _origin_allowed(headers["origin"]):
        return _http(403, _rpc_error(None, -32600, "Forbidden: invalid Origin"))
    state = _RATE_STATE if rate_state is None else rate_state
    if not isinstance(state, dict):
        return _http(400, _rpc_error(None, -32600, "Invalid rate state"))
    if not _rate_allowed(state, str(request_dict.get("client_ip") or "unknown"), moment):
        return _http(429, _rpc_error(None, -32600, "Rate limit: 60 requests per hour"), {"Retry-After": "3600"})
    context = {"db_path": db_path, "code_version": code_version}
    http_method = str(request_dict.get("method", "")).upper()
    path = request_dict.get("path")
    if path == "/mcp":
        return _handle_mcp(http_method, request_dict, headers, context, moment)
    if isinstance(path, str) and path.startswith("/api/"):
        return _handle_api(http_method, path, request_dict, context, moment)
    return _http(404, {"status": "REJECTED", "reason": "unknown path; use /mcp or /api/<tool>"})


# OP-1-05: offer a separate, read-only view of the local case memory.
from contextlib import closing
from pathlib import Path

from uclrcde_core import LEGAL_INFORMATION_NOTICE, _require_matter


def _op1_memory_snapshot(conn: sqlite3.Connection, case_id: str) -> list[dict]:
    """Read the OP-1 evidence view and verify each fact against its locked original."""
    if not conn.execute("SELECT 1 FROM sqlite_schema WHERE type = 'view' AND name = 'op1_memory_evidence'").fetchone():
        return []
    rows = conn.execute(
        "SELECT doc_id, source_type, raw_text, sha256, fact_id, quote, added_at, replaces_fact_id "
        "FROM op1_memory_evidence WHERE case_id = ? ORDER BY event_date = '', event_date, fact_id",
        (case_id,),
    ).fetchall()
    superseded = {row[-1] for row in rows}
    items = []
    for doc_id, source_type, raw_text, digest, fact_id, quote, added_at, replaces in rows:
        if source_type != "OP1_PERSON_MESSAGE":
            raise ValueError("Case memory requires a locked, sorted message from the person.")
        verified_quote = None
        if quote.strip() and _sha256_text(raw_text) == digest:
            search = verify_quote_in_passage(quote, raw_text)
            if search["verified"]:
                verified_quote = search["original_text"]
        status = "SUPPORTED" if verified_quote is not None else "UNSUPPORTED"
        if fact_id in superseded:
            status = "SUPERSEDED"
        text = verified_quote if verified_quote is not None else quote
        items.append({"fact_id": fact_id, "fact": text, "doc_id": doc_id, "quote": text,
                      "added_at": added_at, "status": status, "replaces_fact_id": replaces})
    return items


_CASE_MEMORY_TOOL = {
    "name": "case_memory",
    "description": "Read the verified memory and history of a case on this device.",
    "inputSchema": _string_arguments("case_id"),
    "annotations": {"readOnlyHint": True},
}
_TOOL_ARGUMENTS = {**_TOOL_ARGUMENTS, "case_memory": ("case_id",)}
_PUBLIC_RUN_TOOL = _run_tool
_PUBLIC_HANDLE_MCP = _handle_mcp
_PUBLIC_HANDLE_API = _handle_api


def _case_memory_answer(arguments: Any, context: dict) -> dict:
    notice = LEGAL_INFORMATION_NOTICE
    if not context.get("case_memory_local"):
        return _rejected("Private case memory can only be read on 127.0.0.1.", notice=notice)
    if not isinstance(arguments, dict) or set(arguments) != {"case_id"} or not _nonempty(arguments["case_id"]):
        return _rejected("Case memory takes only a case_id to read.", notice=notice)
    try:
        database = Path(context["db_path"]).resolve(strict=True)
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
            case_id = _require_matter(conn, arguments["case_id"])["matter_id"]
            items = _op1_memory_snapshot(conn, case_id)
    except (TypeError, ValueError, OSError, sqlite3.Error):
        return _rejected("This case's memory could not be checked.", notice=notice)
    return {"status": "OK", "case_id": case_id, "items": items, "notice": notice}


def _run_tool(name: str, arguments: Any, context: dict, now: datetime) -> dict:
    if name != "case_memory":
        return _PUBLIC_RUN_TOOL(name, arguments, context, now)
    # The existing receipt can travel with the answer without writing a case-file log.
    result = _case_memory_answer(arguments, context)
    inputs = {"case_id": result["case_id"]} if result["status"] == "OK" else {}
    digest = _sha256_text(_canonical_json(result["items"])) if result["status"] == "OK" else None
    receipt = _receipt(name, inputs, result, context["code_version"], digest, now)
    return {**result, "receipt": receipt}


def _handle_mcp(http_method: str, request_dict: dict, headers: dict, context: dict, now: datetime) -> dict:
    local = request_dict.get("client_ip") == "127.0.0.1"
    reply = _PUBLIC_HANDLE_MCP(http_method, request_dict, headers, {**context, "case_memory_local": local}, now)
    if isinstance(reply["body"], dict):
        result = reply["body"].get("result", {})
        if local and "tools" in result:
            result["tools"].append(_CASE_MEMORY_TOOL)
            result["cacheScope"] = "private"
            reply["headers"]["Cache-Control"] = "no-store"
        if result.get("structuredContent", {}).get("receipt", {}).get("tool") == "case_memory":
            reply["headers"]["Cache-Control"] = "no-store"
    return reply


def _handle_api(http_method: str, path: str, request_dict: dict, context: dict, now: datetime) -> dict:
    local = request_dict.get("client_ip") == "127.0.0.1"
    reply = _PUBLIC_HANDLE_API(http_method, path, request_dict, {**context, "case_memory_local": local}, now)
    if path == "/api/case_memory":
        reply["headers"]["Cache-Control"] = "no-store"
        reply["body"].setdefault("notice", LEGAL_INFORMATION_NOTICE)
    return reply


# ---------------------------------------------------------------------------
# B22 MCP (apccs #592): the local-trust fix, auth on every HTTP request, the
# checker tools, the gate tool, and the stdio door. Corrections first:
# a network address is never proof of anything. case_memory is not served
# over HTTP at all unless the request carries the separate local-only token
# AND no forwarding headers; the HTTP door below never sets case_memory_local
# from client_ip again.
# ---------------------------------------------------------------------------

import hashlib as _hashlib_b22
import hmac as _hmac_b22
import os as _os_b22
import secrets as _secrets_b22
import stat as _stat_b22
from pathlib import Path as _Path_b22

_FORWARDING_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
                       "forwarded", "x-tailscale-user-login", "cf-connecting-ip")
_LOCAL_TOKEN_HEADER = "x-uclrcde-local-token"
_B22_PREV_HANDLE = handle_uclrcde_mcp_request
_B22_PREV_RUN_TOOL = _run_tool
_B22_PREV_HANDLE_MCP = _handle_mcp
_B22_PREV_HANDLE_API = _handle_api

B22_EXTRA_TOOLS: dict = {}


def register_extra_tool(spec: dict, runner) -> None:
    """Register one B22 tool (spec + runner(db_path, arguments)) from
    uclrcde_mcp_tools. This module stays free of new imports: the pinned
    import list in test_uclrcde_mcp.py is part of the module's contract."""
    B22_EXTRA_TOOLS[spec["name"]] = (spec, runner)
    _TOOL_ARGUMENTS[spec["name"]] = tuple(spec["inputSchema"]["properties"])


def _b22_token_path(db_path) -> _Path_b22:
    """The MCP token lives beside the database, in the private workspace, never in the checkout."""
    return _Path_b22(db_path).resolve().parent / "mcp_token.txt"


def create_mcp_token(db_path) -> str:
    """Create the bearer token on this device and store it with mode 600.
    Returns the token once, for the person to put into their local client."""
    path = _b22_token_path(db_path)
    token = _secrets_b22.token_hex(32)
    path.write_text(token + "\n")
    _os_b22.chmod(path, 0o600)
    return token


def _b22_stored_token(db_path) -> str | None:
    path = _b22_token_path(db_path)
    if not path.is_file():
        return None
    if _os_b22.name == "posix" and _stat_b22.S_IMODE(path.stat().st_mode) != 0o600:
        return None  # fail closed: a token file anyone can read is no token
    return path.read_text().strip() or None


def _b22_forwarded(headers: dict) -> bool:
    return any(name in headers for name in _FORWARDING_HEADERS)


def _b22_bearer_ok(headers: dict, db_path) -> bool:
    stored = _b22_stored_token(db_path)
    if not stored:
        return False
    given = headers.get("authorization", "")
    if not given.startswith("Bearer "):
        return False
    return _hmac_b22.compare_digest(given[len("Bearer "):].strip(), stored)


def _b22_local_token_ok(headers: dict, db_path) -> bool:
    """The separate local-only token: accepted only with no forwarding headers."""
    if _b22_forwarded(headers):
        return False
    stored = _b22_stored_token(db_path)
    given = headers.get(_LOCAL_TOKEN_HEADER, "")
    return bool(stored) and _hmac_b22.compare_digest(given.strip(), stored)


def _run_tool(name: str, arguments: Any, context: dict, now: datetime) -> dict:
    if name not in B22_EXTRA_TOOLS:
        return _B22_PREV_RUN_TOOL(name, arguments, context, now)
    spec, runner = B22_EXTRA_TOOLS[name]
    expected = _TOOL_ARGUMENTS[name]
    db_path, version = context["db_path"], context["code_version"]
    if not isinstance(arguments, dict) or set(arguments) != set(expected) or not all(
            isinstance(arguments[key], str) for key in expected):
        rejected = _rejected("missing or unexpected arguments", expected_arguments=list(expected))
        inputs = arguments if isinstance(arguments, dict) else {"arguments": repr(arguments)}
        return _answer(db_path, name, inputs, rejected, version, None, now)
    try:
        result = runner(db_path, arguments)
    except (ValueError, TypeError, KeyError) as error:
        result = _rejected(str(error))
    return _answer(db_path, name, arguments, result, version, None, now)


def _handle_mcp(http_method: str, request_dict: dict, headers: dict, context: dict, now: datetime) -> dict:
    """HTTP door: case_memory_local comes only from the local-only token, never from the address.
    This calls the original public handler directly: the OP-1 wrapper above
    derived 'local' from client_ip, which is exactly the flaw being fixed.
    In-process calls (no transport marker) keep the earlier behaviour: code
    that can import this module is already inside the trust boundary."""
    if request_dict.get("transport") not in ("http", "stdio"):
        return _B22_PREV_HANDLE_MCP(http_method, request_dict, headers, context, now)
    if request_dict.get("client_ip") == "stdio":
        local = bool(context.get("case_memory_local"))  # the person's local-only switch, set by run_stdio
    else:
        local = _b22_local_token_ok(headers, context["db_path"])
    context = {**context, "case_memory_local": local}
    reply = _PUBLIC_HANDLE_MCP(http_method, request_dict, headers, context, now)
    if isinstance(reply.get("body"), dict):
        result = reply["body"].get("result", {})
        if "tools" in result:
            result["tools"].extend(spec for spec, _runner in B22_EXTRA_TOOLS.values())
        if context["case_memory_local"] and "tools" in result:
            result["tools"].append(_CASE_MEMORY_TOOL)
            result["cacheScope"] = "private"
            reply["headers"]["Cache-Control"] = "no-store"
        if result.get("structuredContent", {}).get("receipt", {}).get("tool") == "case_memory":
            reply["headers"]["Cache-Control"] = "no-store"
    return reply


def _handle_api(http_method: str, path: str, request_dict: dict, context: dict, now: datetime) -> dict:
    if request_dict.get("transport") not in ("http", "stdio"):
        return _B22_PREV_HANDLE_API(http_method, path, request_dict, context, now)
    context = {**context, "case_memory_local": _b22_local_token_ok(headers, context["db_path"])}
    reply = _PUBLIC_HANDLE_API(http_method, path, request_dict, context, now)
    if path == "/api/case_memory":
        reply["headers"]["Cache-Control"] = "no-store"
        if isinstance(reply.get("body"), dict):
            reply["body"].setdefault("notice", LEGAL_INFORMATION_NOTICE)
    return reply


def handle_uclrcde_mcp_request(db_path, request_dict: dict, headers_dict: dict, code_version: str,
                               rate_state: dict | None = None, *, now: datetime | None = None) -> dict:
    """B22 door: auth is required on every HTTP request, before anything else.
    A valid bearer token (created on the phone, stored mode 600 beside the
    database) is the only way in; the local-only token additionally unlocks
    case_memory, and never on a forwarded request."""
    headers = {str(key).casefold(): str(value) for key, value in (headers_dict or {}).items()}
    if request_dict.get("transport") == "http" and not _b22_bearer_ok(headers, db_path):
        return _http(401, {"status": "REJECTED", "reason": "Authentication required: send the bearer "
                                                          "token created on this device."},
                     {"WWW-Authenticate": "Bearer"})
    return _B22_PREV_HANDLE(db_path, request_dict, headers_dict, code_version, rate_state, now=now)


def handle_stdio_message(db_path, message: dict, code_version: str, *, allow_case_memory: bool = False,
                         now: datetime | None = None) -> dict:
    """One JSON-RPC message over the stdio door (Hermes on the same phone).
    case_memory is available only when the person turned the local-only switch
    on (allow_case_memory); there is no network and no address to trust."""
    moment = _utc(now)
    context = {"db_path": db_path, "code_version": code_version,
               "case_memory_local": bool(allow_case_memory)}
    request = {"method": "POST", "path": "/mcp", "client_ip": "stdio", "transport": "stdio", "body": message}
    return _handle_mcp("POST", request, {}, context, moment)


def run_stdio(db_path, code_version: str, instream, outstream, *, allow_case_memory: bool = False) -> None:
    """Serve JSON-RPC lines on stdio until EOF. The local-only switch comes
    from the UCLRCDE_MCP_CASE_MEMORY environment variable when the caller
    leaves allow_case_memory unset at the command line (see uclrcde_mcp_server)."""
    for line in instream:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = handle_stdio_message(db_path, message, code_version, allow_case_memory=allow_case_memory)
        outstream.write(_canonical_json(reply["body"]) + "\n")
        outstream.flush()


# ---------------------------------------------------------------- B25 job 6 (apccs #602, step 6)
# Existing bytes above are unchanged. _case_memory_answer opened the
# database file directly with sqlite3 in read-only mode, which can never
# open a SQLCipher vault. It now goes through the one opener in
# uclrcde_core (imported above as open_uclrcde_db), which uses the vault
# when the file is encrypted; plain files keep the read-only connection.

_B25_PREV_CASE_MEMORY_ANSWER = _case_memory_answer


def _case_memory_answer(arguments: Any, context: dict) -> dict:
    database = None
    try:
        database = Path(context["db_path"]).resolve(strict=True)
    except (KeyError, TypeError, ValueError, OSError):
        database = None
    if database is None or not _is_encrypted_db(database):
        return _B25_PREV_CASE_MEMORY_ANSWER(arguments, context)
    notice = LEGAL_INFORMATION_NOTICE
    if not context.get("case_memory_local"):
        return _rejected("Private case memory can only be read on 127.0.0.1.", notice=notice)
    if not isinstance(arguments, dict) or set(arguments) != {"case_id"} or not _nonempty(arguments["case_id"]):
        return _rejected("Case memory takes only a case_id to read.", notice=notice)
    try:
        with closing(open_uclrcde_db(database)) as conn:
            case_id = _require_matter(conn, arguments["case_id"])["matter_id"]
            items = _op1_memory_snapshot(conn, case_id)
    except (TypeError, ValueError, OSError, sqlite3.Error):
        return _rejected("This case's memory could not be checked.", notice=notice)
    return {"status": "OK", "case_id": case_id, "items": items, "notice": notice}


def _is_encrypted_db(database: Path) -> bool:
    """Inputs: a database path. Outputs: True when it is a SQLCipher vault file. Errors: none."""
    try:
        if not database.is_file() or database.stat().st_size == 0:
            return False
        with open(database, "rb") as handle:
            return handle.read(16) != b"SQLite format 3\x00"
    except OSError:
        return False
