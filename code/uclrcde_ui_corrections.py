"""Corrected creator, guide and review screens, served by a new entry (Batch UAF-3).

Audit part 3 found one miss each in the creator screen (UI-2), the guide screen (UI-3) and the review
screen (UI-5). The screen scripts in ui/ cannot change, so each correction is a server-side wrapper around
the existing screen handler. A new handler set holds the three wrappers beside every other screen, and a new
entry runs the legal page with that set. Everything is information only; no AI model is used, nothing is
stored and no file is written.

Inputs: a config with db_path (and ui_dir for the server), request dicts and the values named in each function.
Outputs: plain dicts, and replies shaped {"http_status", "headers", "body"}.
Errors: ValueError whose message starts with a UF_ code.
"""

from __future__ import annotations

import http.server
import inspect
import json
import re
import threading
from contextlib import closing

import uclrcde_core as core
import uclrcde_ui as ui
import uclrcde_ui_creator as creator
import uclrcde_ui_guide as guide
import uclrcde_ui_review as review
import uclrcde_ui_route as route

CORRECTED_SCREENS = {"creator": "UI-2", "guide": "UI-3", "review": "UI-5"}
_FLAG_ORDER = ("EXTRA", "MISSING", "NO_REASON", "NEW_FACT", "NOT_CLERK")
_JSON_HEADERS = {"Content-Type": "application/json; charset=utf-8", "X-Content-Type-Options": "nosniff",
                 "Cache-Control": "no-store"}

_MONTH = (r"(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\b"
          r"|(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b\.?)")
_DAY = r"\d{1,2}(?:st|nd|rd|th)?(?!\d)"
_YEAR_AFTER = r"(?:,?\s+\d{4})?"
_DATE = re.compile(
    r"(?<![A-Za-z0-9/-])(?:"
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|\d{1,2}[-/]\d{1,2}[-/]\d{4}"
    r"|\d{1,2}/\d{1,2}/\d{2}(?!\d)"
    + r"|" + _DAY + r"\s+(?:of\s+)?" + _MONTH + _YEAR_AFTER
    + r"|" + _MONTH + r"\s+" + _DAY + _YEAR_AFTER
    + r"|" + _MONTH + r"\s+\d{4}"
    + r")(?![A-Za-z0-9/])")


def _bad(code: str, detail: str) -> ValueError:
    """Make a UF_ error. Inputs: a code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _encode(body: object) -> bytes:
    """Encode a body as the screens do. Inputs: a JSON-ready value. Outputs: UTF-8 bytes. Errors: none."""
    return json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _new_reply(status: int, body: object, headers: dict | None = None) -> dict:
    """Build a reply. Inputs: a status, a JSON-ready body and optional headers to copy. Outputs: a reply dict. Errors: none."""
    return {"http_status": status, "headers": dict(headers if headers is not None else _JSON_HEADERS), "body": _encode(body)}


def _table_exists(conn, name: str) -> bool:
    """Inputs: a connection and a table name. Outputs: True when the table exists. Errors: none."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _whole_number(value: object) -> bool:
    """Inputs: any value. Outputs: True for a whole number that is not a bool. Errors: none."""
    return type(value) is int


# ---------------------------------------------------------------- UAF-3-01

def _dates_of(text: str) -> list:
    """Find the whole dates of a text. Inputs: a text. Outputs: dates in order of first appearance, each once. Errors: none."""
    found: list = []
    for match in _DATE.finditer(text):
        date = " ".join(match.group(0).split())
        if date.endswith("."):
            date = date[:-1]
        if date not in found:
            found.append(date)
    return found


def find_changed_dates(original: str, suggested: str) -> dict:
    """Compare the whole dates of an original text and a suggestion; a date is the same only when its text is the same.

    Inputs: an original text and a suggested text.
    Outputs: {"status": "CHANGED" or "SAME", "original_dates", "suggested_dates", "new_dates", "missing_dates"}.
    Errors: UF_BAD_TEXT when either is not text.
    """
    if not isinstance(original, str) or not isinstance(suggested, str):
        raise _bad("UF_BAD_TEXT", "original and suggested must be text")
    before, after = _dates_of(original), _dates_of(suggested)
    new_dates = [date for date in after if date not in before]
    missing_dates = [date for date in before if date not in after]
    return {"status": "CHANGED" if new_dates else "SAME", "original_dates": before, "suggested_dates": after,
            "new_dates": new_dates, "missing_dates": missing_dates}


def _paragraph_changes_date(paragraph: object) -> bool:
    """Inputs: one paragraph of a stored or fresh check. Outputs: True when its suggestion changes a date. Errors: none."""
    if not isinstance(paragraph, dict):
        return False
    original, suggested = paragraph.get("original"), paragraph.get("suggested")
    if not isinstance(original, str) or not isinstance(suggested, str):
        return False
    return find_changed_dates(original, suggested)["status"] == "CHANGED"


def _correct_return_reply(reply: dict) -> dict:
    """Add the date flags to a checked return. Inputs: creator's 200 reply. Outputs: the corrected reply. Errors: none."""
    result = json.loads(reply["body"].decode("utf-8"))
    flagged = []
    for paragraph in result["paragraphs"]:
        if _paragraph_changes_date(paragraph):
            flags = set(paragraph["flags"]) | {"NEW_FACT"}
            paragraph["flags"] = [flag for flag in _FLAG_ORDER if flag in flags]
            flagged.append(paragraph["number"])
    result["ready_to_accept"] = [number for number in result["ready_to_accept"] if number not in flagged]
    result["dates_flagged"] = sorted(flagged)
    return _new_reply(200, result, reply["headers"])


def _stored_check(db_path: str, draft_id: int) -> dict | None:
    """Read the newest stored check of a draft, read only. Inputs: a database path and a draft id. Outputs: the check or None. Errors: none."""
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            if not _table_exists(conn, "dc_rewording_checks"):
                return None
            row = conn.execute("SELECT result_json FROM dc_rewording_checks WHERE draft_id = ? ORDER BY check_id DESC LIMIT 1",
                               (draft_id,)).fetchone()
        return json.loads(row[0]) if row is not None else None
    except (ValueError, OSError):
        return None


def _accept_changes_a_date(config: dict, body: dict) -> list:
    """Find accepted paragraphs that change a date. Inputs: the config and an /accept body. Outputs: their numbers, sorted. Errors: none."""
    check = _stored_check(config["db_path"], body["draft_id"])
    if not isinstance(check, dict) or not isinstance(check.get("paragraphs"), list):
        return []
    wanted = {number for number in body["accepted"] if _whole_number(number)}
    return sorted(paragraph["number"] for paragraph in check["paragraphs"]
                  if isinstance(paragraph, dict) and paragraph.get("number") in wanted and _paragraph_changes_date(paragraph))


def handle_creator_request(config: dict, request: dict) -> dict:
    """Answer a creator request as the creator screen does, but flag and refuse rewordings that change a date.

    Inputs: the config (db_path) and a request {"method", "path", "query", "body"}.
    Outputs: {"http_status", "headers", "body"}; POST /return adds NEW_FACT for a changed date and a dates_flagged list;
    POST /accept gives 400 UF_DATE_CHANGED when an accepted paragraph changes a date; every other request gets creator's reply unchanged.
    Errors: none raised for bad input.
    """
    method, path = request.get("method"), request.get("path")
    if method == "POST" and path == "/return":
        reply = creator.handle_screen_request(config, request)
        return _correct_return_reply(reply) if reply["http_status"] == 200 else reply
    body = request.get("body")
    if method == "POST" and path == "/accept" and isinstance(body, dict) and set(body) == {"draft_id", "accepted", "at"} \
            and _whole_number(body["draft_id"]) and isinstance(body["accepted"], list):
        changed = _accept_changes_a_date(config, body)
        if changed:
            numbers = ", ".join(str(number) for number in changed)
            return _new_reply(400, {"status": "ERROR", "paragraphs": changed, "reason":
                                    f"UF_DATE_CHANGED: these paragraphs change a date and cannot be accepted: {numbers}. "
                                    "Keep every date exactly as it is."})
    return creator.handle_screen_request(config, request)


# ---------------------------------------------------------------- UAF-3-02

_DONE_STATES = ("DONE", "UNPROVEN", "OUT_OF_ORDER")


def _methods_by_step(db_path: str, map_id: str) -> dict:
    """Read the newest route notes of a map, read only. Inputs: a database path and a map id. Outputs: {step id: service methods}. Errors: none."""
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if not _table_exists(conn, "rt_route_notes"):
            return {}
        row = conn.execute("SELECT notes_json FROM rt_route_notes WHERE map_id = ? ORDER BY row_id DESC LIMIT 1", (map_id,)).fetchone()
    if row is None:
        return {}
    return {item["step_id"]: list(item["serve_methods"]) for item in json.loads(row[0])["steps"]}


def check_service_recorded(db_path: str, case_id: str, map_id: str) -> dict:
    """Check that every step recorded as done, proven or not and in order or not, has the service proof its notes list.

    Inputs: a database path, a matter id and a map id (each text of 1 to 64 characters).
    Outputs: {"code_check": "YES" or "NO", "evidence", "done_steps", "needs_service", "missing"}, steps in map order.
    Errors: UF_BAD_ID; PE_ and RT_ errors from the route code unchanged.
    """
    for value in (case_id, map_id):
        if not isinstance(value, str) or not 1 <= len(value) <= 64:
            raise _bad("UF_BAD_ID", "case_id and map_id are texts of 1 to 64 characters")
    view = route.build_route_view(db_path, case_id, map_id)
    methods = _methods_by_step(db_path, map_id)
    proofs = route.list_service_proofs(db_path, case_id)["proofs"]
    proven = {item["proof"]["step_id"] for item in proofs if item["map_id"] == map_id}
    done_steps = [step["step_id"] for step in view["steps"] if step["state"] in _DONE_STATES]
    needs_service = [step_id for step_id in done_steps if methods.get(step_id)]
    missing = [step_id for step_id in needs_service if step_id not in proven]
    if missing:
        code_check, evidence = "NO", "No service proof is recorded for: " + ", ".join(missing) + "."
    elif needs_service:
        code_check, evidence = "YES", "Every done step that needs service has a service proof."
    else:
        code_check, evidence = "YES", "No done step needs a service proof."
    return {"code_check": code_check, "evidence": evidence, "done_steps": done_steps,
            "needs_service": needs_service, "missing": missing}


def _print_text_of(first_line: str, items: list, notice: str) -> str:
    """Lay the list out for printing as the guide screen does. Inputs: its first line, the items and the notice. Outputs: the text. Errors: none."""
    lines = [first_line]
    for item in items:
        lines.append(("[x] " if item["done"] else "[ ] ") + item["text"])
        if item["code_check"] is not None:
            lines.append(f"    Code check: {item['code_check']}. {item['evidence']}")
    lines += ["", notice]
    return "\n".join(lines)


def _ids_of_guide_request(request: dict) -> tuple:
    """Find the case id and map id of a guide request. Inputs: a request. Outputs: (case id, map id) or (None, None). Errors: none."""
    method, path = request.get("method"), request.get("path")
    if method == "GET" and path == "/check":
        source = request.get("query")
    elif method == "POST" and path == "/checklist":
        source = request.get("body")
    else:
        return None, None
    if not isinstance(source, dict):
        return None, None
    case_id, map_id = source.get("case_id"), source.get("map_id")
    if method == "GET" and map_id == "":
        map_id = None
    return case_id, map_id


def handle_guide_request(config: dict, request: dict) -> dict:
    """Answer a guide request as the guide screen does, but make the "every service is recorded" line count every done step.

    Inputs: the config (db_path) and a request {"method", "path", "query", "body"}.
    Outputs: {"http_status", "headers", "body"}; only the E5 line of GET /check and POST /checklist replies can change;
    every other reply, and every refusal, is the guide screen's own, unchanged.
    Errors: none raised for bad input.
    """
    reply = guide.handle_screen_request(config, request)
    case_id, map_id = _ids_of_guide_request(request)
    if reply["http_status"] != 200 or map_id is None:
        return reply
    try:
        found = check_service_recorded(config["db_path"], case_id, map_id)
    except ValueError as error:
        return _new_reply(400, {"status": "ERROR", "reason": str(error)}, reply["headers"])
    result = json.loads(reply["body"].decode("utf-8"))
    for item in result["items"]:
        if item["item_id"] == "E5":
            item["code_check"], item["evidence"] = found["code_check"], found["evidence"]
    result["code_checks_yes"] = sum(1 for item in result["items"] if item["code_check"] == "YES")
    result["print_text"] = _print_text_of(result["print_text"].split("\n")[0], result["items"], result["notice"])
    return _new_reply(200, result, reply["headers"])


# ---------------------------------------------------------------- UAF-3-03

def _clean_id(value: str) -> str:
    """Shorten an id for the list. Inputs: a text. Outputs: it on one line, at most 24 characters. Errors: none."""
    text = " ".join(value.split())
    return text if len(text) <= 24 else text[:23] + "…"


def build_mark_label(mark: dict | None) -> str:
    """Say a document's current mark in plain words, for the linker's Document list.

    Inputs: None, or a mark exactly {"importance", "finished", "refers_to", "passage"}.
    Outputs: "no mark yet", or "<importance>, <finished or not finished>, refers to <ids>; <passage>"; the quoted words are never shown.
    Errors: UF_BAD_MARK for a mark that is not shaped like the review screen's marks.
    """
    if mark is None:
        return "no mark yet"
    if not isinstance(mark, dict) or set(mark) != {"importance", "finished", "refers_to", "passage"}:
        raise _bad("UF_BAD_MARK", "a mark is exactly importance, finished, refers_to and passage")
    refers, passage = mark["refers_to"], mark["passage"]
    if mark["importance"] not in review.IMPORTANCE_LEVELS or not isinstance(mark["finished"], bool):
        raise _bad("UF_BAD_MARK", "importance is HIGH, NORMAL or LOW and finished is true or false")
    if not isinstance(refers, list) or len(refers) > 10 or not all(isinstance(item, str) and item for item in refers):
        raise _bad("UF_BAD_MARK", "refers_to is 0 to 10 non-empty texts")
    if passage is not None and (not isinstance(passage, dict) or set(passage) != {"doc_id", "quote"}
                                or not isinstance(passage["doc_id"], str) or not passage["doc_id"]
                                or not isinstance(passage["quote"], str)):
        raise _bad("UF_BAD_MARK", "a passage is null or exactly doc_id and quote")
    shown = ", ".join(_clean_id(item) for item in refers[:3]) or "none"
    if len(refers) > 3:
        shown += f" and {len(refers) - 3} more"
    where = "no passage" if passage is None else "passage from " + _clean_id(passage["doc_id"])
    return f"{mark['importance']}, {'finished' if mark['finished'] else 'not finished'}, refers to {shown}; {where}"


def _short_title(title: object) -> str:
    """Inputs: a stored title. Outputs: it on one line, at most 80 characters. Errors: none."""
    text = " ".join(str(title).split())
    return text if len(text) <= 80 else text[:79] + "…"


def handle_review_request(config: dict, request: dict) -> dict:
    """Answer a review request as the review screen does, but show each document's mark in the linker's Document list.

    Inputs: the config (db_path) and a request {"method", "path", "query", "body"}.
    Outputs: {"http_status", "headers", "body"}; for GET /documents each title becomes "<short title> — <mark label>";
    every other reply, and every refusal, is the review screen's own, unchanged.
    Errors: none raised for bad input.
    """
    reply = review.handle_screen_request(config, request)
    if request.get("method") != "GET" or request.get("path") != "/documents" or reply["http_status"] != 200:
        return reply
    result = json.loads(reply["body"].decode("utf-8"))
    for document in result["documents"]:
        try:
            label = build_mark_label(document["mark"])
        except ValueError:
            label = "mark could not be read; keep a new mark to replace it"
        document["title"] = f"{_short_title(document['title'])} — {label}"
    return _new_reply(200, result, reply["headers"])


# ---------------------------------------------------------------- UAF-3-04

def _swap_handlers(handlers: dict) -> dict:
    """Put the three corrected handlers in a copy of a handler set. Inputs: {screen id: function}. Outputs: a new dict, same keys and order. Errors: UF_BAD_HANDLERS."""
    if not isinstance(handlers, dict) or not all(isinstance(key, str) for key in handlers) \
            or not all(inspect.isfunction(value) for value in handlers.values()):
        raise _bad("UF_BAD_HANDLERS", "handlers must be a dict of screen id to function")
    wrappers = {"creator": handle_creator_request, "guide": handle_guide_request, "review": handle_review_request}
    return {key: wrappers[key] if key in CORRECTED_SCREENS else value for key, value in handlers.items()}


def build_corrected_screen_handlers() -> dict:
    """Give UI-1's screen handlers with the creator, guide and review screens corrected.

    Inputs: none.
    Outputs: {screen id: function} with the same keys, in the same order, as ui.build_screen_handlers(); a screen that is not built stays absent.
    Errors: UI_BAD_SCREEN and import errors from ui.build_screen_handlers(), unchanged.
    """
    return _swap_handlers(ui.build_screen_handlers())


# ---------------------------------------------------------------- UAF-3-05

def handle_corrected_request(config: dict, request: dict, handlers: dict | None = None) -> dict:
    """Answer one request exactly as the legal page does, with the three corrected screens in place.

    Inputs: the config, a request {"method", "path", "headers", "body", "client_ip"} and optional handlers (None means the corrected set).
    Outputs: UI-1's reply, {"http_status", "headers", "body"}.
    Errors: none raised for bad input; every refusal is UI-1's own reply.
    """
    return ui.handle_legal_request(config, request, build_corrected_screen_handlers() if handlers is None else handlers)


def _make_request_handler(config: dict, handlers: dict):
    """Inputs: the config and the handlers. Outputs: a request handler class. Errors: none."""

    class CorrectedRequestHandler(http.server.BaseHTTPRequestHandler):
        """Passes each HTTP request to handle_corrected_request. Inputs: HTTP requests. Outputs: replies. Errors: none."""

        def _serve(self) -> None:
            """Answer the request. Inputs: none. Outputs: none. Errors: OSError if the client has gone away."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            body = self.rfile.read(min(max(length, 0), ui.MAX_BODY_BYTES + 1)) if length > 0 else b""
            reply = handle_corrected_request(config, {
                "method": self.command, "path": self.path, "headers": dict(self.headers.items()),
                "body": body, "client_ip": self.client_address[0]}, handlers)
            data = reply["body"] if isinstance(reply["body"], bytes) else str(reply["body"]).encode("utf-8")
            self.send_response(reply["http_status"])
            for name, value in reply["headers"].items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.connection.sendall(data)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _serve

        def log_message(self, format: str, *args: object) -> None:
            """Keep the console quiet. Inputs: a format and arguments. Outputs: none. Errors: none."""

    return CorrectedRequestHandler


def run_corrected_legal_server(config: dict, host: str = "127.0.0.1", port: int = 8530,
                               ready_event: threading.Event | None = None) -> None:
    """Run the legal page server with the corrected screens on this computer only, until shutdown or a keyboard interrupt.

    Inputs: a config with db_path and ui_dir (config["port"] is set to the port really used), a host (127.0.0.1 or
    localhost), a port from 0 to 65535 (0 picks a free one) and an optional Event that gets server_port and server
    attributes before it is set.
    Outputs: none.
    Errors: UF_HOST_REFUSED, UF_BAD_CONFIG, UF_BAD_PORT, raised in that order before any socket is opened.
    """
    if host not in ui.ALLOWED_HOSTS:
        raise _bad("UF_HOST_REFUSED", "the server only listens on 127.0.0.1 or localhost")
    if not isinstance(config, dict) or not config.get("db_path") or not config.get("ui_dir"):
        raise _bad("UF_BAD_CONFIG", "config needs db_path and ui_dir")
    if type(port) is not int or not 0 <= port <= 65535:
        raise _bad("UF_BAD_PORT", "port must be a whole number from 0 to 65535")
    handlers = build_corrected_screen_handlers()
    server = http.server.ThreadingHTTPServer((host, port), _make_request_handler(config, handlers))
    server.daemon_threads = True
    config["port"] = server.server_address[1]
    try:
        if ready_event is not None:
            ready_event.server_port = server.server_address[1]  # type: ignore[attr-defined]
            ready_event.server = server  # type: ignore[attr-defined]
            ready_event.set()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ---------------------------------------------------------------------------
# B22 MCP route (apccs #592): /mcp is served by the corrected server so the
# tailnet/Funnel door (part 5) reaches the same port. The MCP door does its
# own auth on every request; the page server's host-header rule does not
# apply here because tunnel callers arrive with a public host name. The MCP
# handler itself refuses anything without the device bearer token, and
# case_memory is never served from an address (see uclrcde_mcp).
# ---------------------------------------------------------------------------

_B22_PREV_HANDLE_CORRECTED = handle_corrected_request


def handle_corrected_request(config: dict, request: dict, handlers: dict | None = None) -> dict:
    """B22: route /mcp to the MCP door; everything else is the previous handler."""
    path = str(request.get("path") or "").split("?", 1)[0]
    if path == "/mcp":
        import uclrcde_mcp as _mcp
        import uclrcde_mcp_tools  # noqa: F401  (registers the B22 tools)
        body = request.get("body") or b""
        if isinstance(body, (bytes, bytearray)):
            try:
                parsed = json.loads(body) if body else {}
            except ValueError:
                parsed = {}
        else:
            parsed = body
        mcp_request = {"method": request.get("method", "POST"), "path": "/mcp",
                       "client_ip": request.get("client_ip", ""), "transport": "http", "body": parsed}
        reply = _mcp.handle_uclrcde_mcp_request(config["db_path"], mcp_request,
                                                dict(request.get("headers") or {}), "b22-mcp")
        return {"http_status": reply["status"], "headers": reply["headers"],
                "body": reply["body"] if reply["body"] is not None else {}}
    return _B22_PREV_HANDLE_CORRECTED(config, request, handlers)
