"""One unified legal page on 127.0.0.1 (Batch UI-1).

The module holds the page-file checker, the safe request handler, the welcome
text, the add-only checklist engine, the main and burner notes, the cases-by-type
list, the screen plug-ins and the local server. Everything is information only;
no AI model is used and nothing is written to a file.

Inputs: a database path, a folder of page files, request dicts and the values named in each function.
Outputs: plain dicts (and bytes in HTTP replies).
Errors: ValueError whose message starts with a UI_ code.
"""

from __future__ import annotations

import hashlib
import html
import inspect
import json
import re
import threading
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import uclrcde_clerk as clerk
import uclrcde_core as core

PAGE_FILES = ("index.html", "app.js", "style.css", "manifest.webmanifest", "sw.js", "icon.svg")
TAB_PLAN = (
    ("Main", "tab-main"), ("Burner", "tab-burner"),
    ("Legal prep", "tab-prep"), ("Cases by type", "tab-cases"),
)
SCREEN_PLAN = (
    {"screen_id": "route", "title": "Court route and filing", "tab": "prep",
     "module": "uclrcde_ui_route", "script": "screen_route.js", "batch": "UI-4"},
    {"screen_id": "creator", "title": "Document creator", "tab": "main",
     "module": "uclrcde_ui_creator", "script": "screen_creator.js", "batch": "UI-2"},
    {"screen_id": "forms", "title": "Court forms", "tab": "prep",
     "module": "uclrcde_ui_forms", "script": "screen_forms.js", "batch": "LS-J"},
    {"screen_id": "guide", "title": "Help guide and question generators", "tab": "prep",
     "module": "uclrcde_ui_guide", "script": "screen_guide.js", "batch": "UI-3"},
    {"screen_id": "review", "title": "Lawyer review", "tab": "side",
     "module": "uclrcde_ui_review", "script": "screen_review.js", "batch": "UI-5"},
)
INSTRUCTION_SET = (
    "You are helping a person who represents themselves. Give legal information, never advice, and never predict an outcome.",
    "Keep the main topic in the Main tab. Put side questions in the Burner tab, so the main thread stays clean.",
    "Quote only from documents locked in this engine, word for word, and name the document.",
    "Never count a deadline yourself. Use the engine's court-day count and say: check the court's own rule.",
    "Say NOT CHECKED when you cannot check something. Never guess.",
    "Finish every question in the document creator before anything is sent to an AI.",
    "Use plain English and always say the next step.",
)
PRINCIPAL_CHECKLIST = (
    ("P1", "Register your matter and choose its case type."),
    ("P2", "Lock every document you have, so the engine keeps an untouched copy."),
    ("P3", "Add every date you know to the timeline."),
    ("P4", "Open the court route for your case and see where you are."),
    ("P5", "Answer every question in the document creator before anything is sent anywhere."),
    ("P6", "Check every quote against your locked documents."),
    ("P7", "Count deadlines only with the court-day table, and check the court's own rule."),
    ("P8", "Print your filing checklist and take it to the registry."),
    ("P9", "Run the help guide's \"did we check everything\" list before you file."),
    ("P10", "Ask duty counsel, legal aid or a lawyer to look at it where you can."),
)
WALKTHROUGH = (
    {"step": 1, "title": "Register the matter and pick its case type",
     "why": "Every other screen works on one matter, and cases of different types are kept apart."},
    {"step": 2, "title": "Lock your documents",
     "why": "The engine keeps an untouched copy, so every quote can be checked word for word."},
    {"step": 3, "title": "Add the dates you know",
     "why": "A timeline shows where you are and what comes next."},
    {"step": 4, "title": "Open the court route",
     "why": "The route shows the steps of your kind of case and the next one."},
    {"step": 5, "title": "Build documents in the creator",
     "why": "Answering every question first means nothing is sent anywhere half finished."},
    {"step": 6, "title": "Check everything and print the filing checklist",
     "why": "A last check, with a printed list to take to the registry."},
)
SLASH_COMMANDS = ("/features", "/checklist", "/route", "/creator", "/forms", "/guide", "/review", "/control panel")

MAX_BODY_BYTES = 65536
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
}
ALLOWED_HOSTS = ("127.0.0.1", "localhost")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ui_checklist_events (
    event_id INTEGER PRIMARY KEY, scope TEXT NOT NULL, checklist_id TEXT NOT NULL,
    kind TEXT NOT NULL, item_id TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ui_thread_notes (
    note_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, thread TEXT NOT NULL,
    text TEXT NOT NULL, text_sha256 TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ui_case_types (
    row_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, case_type TEXT NOT NULL, at TEXT NOT NULL);
"""
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_EVENT_KINDS = ("ADD", "EDIT", "REMOVE", "TICK", "UNTICK", "RESET", "RETIRE")


def _error(code: str, message: str) -> ValueError:
    """Inputs: a UI_ code and a message. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {message}")


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the same text. Errors: UI_BAD_TIME without an offset."""
    if not isinstance(at, str):
        raise _error("UI_BAD_TIME", "the time must be text with an offset")
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        raise _error("UI_BAD_TIME", "the time must be ISO 8601 with an offset") from None
    if moment.tzinfo is None:
        raise _error("UI_BAD_TIME", "the time needs an offset such as -08:00")
    return at


def _open(db_path: str):
    """Inputs: a database path. Outputs: an open connection with the UI tables. Errors: ValueError."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _matter_exists(conn, matter_id: object) -> bool:
    """Inputs: a connection and an id. Outputs: True when the matter is registered. Errors: none."""
    if not isinstance(matter_id, str):
        return False
    return conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (matter_id,)).fetchone() is not None


# ---------------------------------------------------------------- UI-1-01

def _line_of(text: str, position: int) -> int:
    """Inputs: text and an offset. Outputs: a 1-based line number. Errors: none."""
    return text.count("\n", 0, position) + 1


def _check_index(page: str) -> list:
    """Inputs: the index.html text. Outputs: problem lines. Errors: none."""
    problems = []
    name = "index.html"
    if not re.search(r'<html[^>]*\blang="en"', page):
        problems.append(f'{name}: the <html> tag needs lang="en"')
    if not re.search(r"<title>\s*UCLRCDE legal workspace\s*</title>", page):
        problems.append(f"{name}: the title must be UCLRCDE legal workspace")
    if not re.search(r'<meta[^>]*name="viewport"', page):
        problems.append(f"{name}: the viewport meta tag is missing")
    headings = re.findall(r"<h([1-6])\b[^>]*>(.*?)</h\1>", page, re.S)
    h1s = [text for level, text in headings if level == "1"]
    if len(h1s) != 1 or h1s[0].strip() != "Legal workspace":
        problems.append(f"{name}: there must be exactly one <h1> reading Legal workspace")
    previous = 0
    for level, _text in headings:
        if int(level) > previous + 1:
            problems.append(f"{name}: heading levels skip (an <h{level}> follows h{previous})")
            break
        previous = int(level)
    nav = re.search(r'<nav[^>]*\bid="tabs"[^>]*>(.*?)</nav>', page, re.S)
    if not nav:
        problems.append(f'{name}: <nav id="tabs"> is missing')
    else:
        found = [(re.sub(r"\s+", " ", label).strip(), control) for control, label in re.findall(
            r'<button[^>]*\baria-controls="([^"]*)"[^>]*>(.*?)</button>', nav.group(1), re.S)]
        if found != list(TAB_PLAN):
            problems.append(f"{name}: the four tabs must be Main, Burner, Legal prep and Cases by type, in that order, "
                            "each with aria-controls naming tab-main, tab-burner, tab-prep and tab-cases")
    for _label, section_id in TAB_PLAN:
        if not re.search(rf'<section[^>]*\bid="{section_id}"', page):
            problems.append(f'{name}: <section id="{section_id}"> is missing')
    if not re.search(r'<aside[^>]*\bid="side"[^>]*\bhidden\b', page):
        problems.append(f'{name}: <aside id="side" hidden> is missing or not closed by default')
    if not re.search(r"<button[^>]*>\s*More\s*</button>", page):
        problems.append(f"{name}: the small More button is missing")
    notice = re.search(r'<p[^>]*\bid="notice"[^>]*>(.*?)</p>', page, re.S)
    if not notice or re.sub(r"\s+", " ", html.unescape(notice.group(1))).strip() != core.LEGAL_INFORMATION_NOTICE:
        problems.append(f'{name}: <p id="notice"> must hold the legal information notice word for word')
    if re.search(r"<[^>]*\son[a-z]+\s*=", page):
        problems.append(f"{name}: an inline on...= handler is not allowed")
    if re.search(r"<script(?![^>]*\bsrc=)", page):
        problems.append(f"{name}: inline scripts are not allowed")
    label_targets = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', page))
    for tag in re.finditer(r"<(input|select|textarea)\b([^>]*)>", page):
        attrs = tag.group(2)
        kind = re.search(r'\btype="([^"]*)"', attrs)
        if tag.group(1) == "input" and kind and kind.group(1) in ("button", "submit", "hidden"):
            continue
        ident = re.search(r'\bid="([^"]+)"', attrs)
        if not ident or ident.group(1) not in label_targets:
            problems.append(f"{name}: line {_line_of(page, tag.start())}: a {tag.group(1)} has no matching <label for>")
    return problems


def _check_script(name: str, text: str) -> list:
    """Inputs: a .js file name and text. Outputs: problem lines. Errors: none."""
    problems = []
    forbidden = (
        (r"\binnerHTML\b", "innerHTML"), (r"\bouterHTML\b", "outerHTML"),
        (r"\binsertAdjacentHTML\b", "insertAdjacentHTML"), (r"document\s*\.\s*write\b", "document.write"),
        (r"\beval\s*\(", "eval"), (r"\bnew\s+Function\b", "new Function"),
    )
    for pattern, label in forbidden:
        if re.search(pattern, text):
            problems.append(f"{name}: {label} is not allowed")
    if re.search(r"https?:", text):
        problems.append(f"{name}: an http: or https: address is not allowed")
    for call in re.finditer(r"(?<![\w.$])fetch\s*\(\s*([^)]*)\)", text):
        argument = call.group(1).strip()
        if name == "sw.js":
            if argument != "event.request":
                problems.append(f"{name}: only fetch(event.request) is allowed")
        elif not (re.match(r"""^["'`]/api/""", argument) or re.match(r"^[A-Za-z_$][\w$]*\b", argument)):
            problems.append(f"{name}: fetch may only call a relative /api/ address")
    return problems


def _check_style(text: str) -> list:
    """Inputs: the style.css text. Outputs: problem lines. Errors: none."""
    problems = []
    name = "style.css"
    if "@media print" not in text:
        problems.append(f"{name}: print styles (@media print) are missing")
    for size in re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", text):
        if float(size) < 14:
            problems.append(f"{name}: font size {size}px is under 14px")
    for width in re.findall(r"(?<![-\w])width\s*:\s*(\d+(?:\.\d+)?)px", text):
        if float(width) > 360:
            problems.append(f"{name}: a fixed width of {width}px is over 360px")
    if "@import" in text:
        problems.append(f"{name}: @import is not allowed")
    if re.search(r"url\(\s*[\"']?(?:https?:)?//", text):
        problems.append(f"{name}: url() to another site is not allowed")
    return problems


def _check_texts(files: dict) -> dict:
    """Inputs: a dict of file name to text. Outputs: the checker result. Errors: none (nothing is written)."""
    problems = []
    for name in PAGE_FILES:
        if name not in files:
            problems.append(f"{name}: file is missing")
    if "index.html" in files:
        problems += _check_index(files["index.html"])
    if "style.css" in files:
        problems += _check_style(files["style.css"])
    for name in sorted(files):
        if name.endswith(".js"):
            problems += _check_script(name, files[name])
    if "manifest.webmanifest" in files:
        try:
            manifest = json.loads(files["manifest.webmanifest"])
        except ValueError:
            manifest = None
        icons = manifest.get("icons") if isinstance(manifest, dict) else None
        icon_ok = isinstance(icons, list) and any(isinstance(i, dict) and i.get("src") == "icon.svg" for i in icons)
        if not (isinstance(manifest, dict) and manifest.get("name") == "Legal workspace"
                and manifest.get("start_url") == "." and manifest.get("display") == "standalone" and icon_ok):
            problems.append("manifest.webmanifest: needs name Legal workspace, start_url ., display standalone and icon.svg")
    if "app.js" in files:
        script = files["app.js"]
        for needle, label in (("window.uclrcdeScreens", "window.uclrcdeScreens"), ("register", "register"),
                              ("/api/legal/screens", "the /api/legal/screens call"), ("screen_", "screen_<id>.js loading"),
                              ("serviceWorker", "the service worker registration"), ("offline", "the word offline")):
            if needle not in script:
                problems.append(f"app.js: {label} is missing")
    if "sw.js" in files and "fetch(event.request)" not in files["sw.js"]:
        problems.append("sw.js: it must answer the page's own requests with fetch(event.request)")
    return {"status": "FAIL" if problems else "PASS", "problems": problems, "files_checked": sorted(files)}


def check_legal_ui_files(ui_dir: str) -> dict:
    """Check the six page files, and any screen_<id>.js, against the page rules.

    Inputs: the path of the ui folder.
    Outputs: {"status": "PASS" or "FAIL", "problems": [lines], "files_checked": [sorted names]}.
    Errors: none raised; a missing folder gives FAIL with "ui_dir: folder not found". Nothing is rendered or written.
    """
    folder = Path(str(ui_dir))
    if not folder.is_dir():
        return {"status": "FAIL", "problems": ["ui_dir: folder not found"], "files_checked": []}
    files = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and (path.name in PAGE_FILES or re.fullmatch(r"screen_[a-z]+\.js", path.name)):
            try:
                files[path.name] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                files[path.name] = ""
    return _check_texts(files)


# ---------------------------------------------------------------- UI-1-02

def _json_reply(status: int, body: object, extra: dict | None = None) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    headers = {"Content-Type": "application/json; charset=utf-8", "X-Content-Type-Options": "nosniff",
               "Cache-Control": "no-store"}
    headers.update(extra or {})
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": headers, "body": data}


def _refused(status: int, reason: str, extra: dict | None = None) -> dict:
    """Inputs: a status and a reason. Outputs: a reply dict. Errors: none."""
    return _json_reply(status, {"status": "REFUSED", "reason": reason}, extra)


def _plain(headers: object) -> dict:
    """Inputs: request headers. Outputs: a dict with lower-case names. Errors: none."""
    if not isinstance(headers, dict):
        return {}
    return {str(name).lower(): str(value) for name, value in headers.items()}


def _body_bytes(body: object) -> bytes:
    """Inputs: a request body. Outputs: bytes. Errors: none."""
    if body is None:
        return b""
    if isinstance(body, bytes):
        return body
    return str(body).encode("utf-8")


def _unsafe_path(path: str) -> bool:
    """Inputs: the path part of a request. Outputs: True when rule 14 refuses it. Errors: none."""
    return (".." in path or "\\" in path or "//" in path or "%" in path
            or any(ord(char) < 32 or ord(char) == 127 for char in path))


def _config_problem(config: object) -> str:
    """Inputs: a config. Outputs: a problem line, or an empty string. Errors: none."""
    if not isinstance(config, dict):
        return "config must be a dict"
    for key in ("db_path", "ui_dir", "port"):
        if key not in config:
            return f"config needs {key}"
    if type(config["port"]) is not int:
        return "config port must be a whole number"
    return ""


def _screen_built(config: dict, screen: dict, handlers: dict) -> bool:
    """Inputs: the config, a plan entry and the handlers. Outputs: True when its script and handler exist. Errors: none."""
    return screen["screen_id"] in handlers and (Path(str(config["ui_dir"])) / screen["script"]).is_file()


def _serve_file(config: dict, name: str, handlers: dict) -> dict:
    """Inputs: the config, a file name and the handlers. Outputs: a reply dict. Errors: none."""
    scripts = {screen["script"] for screen in SCREEN_PLAN}
    if name not in PAGE_FILES and name not in scripts:
        return _refused(404, "no such page file")
    folder = Path(str(config["ui_dir"]))
    path = folder / name
    if path.is_symlink():
        return _refused(403, "a symbolic link is not served")
    if not path.is_file():
        return _refused(404, "no such page file")
    try:
        if folder.resolve() not in path.resolve().parents:
            return _refused(403, "the file is outside the ui folder")
        data = path.read_bytes()
    except OSError:
        return _refused(404, "no such page file")
    suffix = path.suffix
    headers = {"Content-Type": CONTENT_TYPES[suffix], "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if suffix == ".html":
        headers["Content-Security-Policy"] = CSP
    return {"http_status": 200, "headers": headers, "body": data}


def _exact_keys(body: dict, keys: tuple) -> None:
    """Inputs: a body and the exact keys. Outputs: none. Errors: ValueError for a missing or extra key."""
    if set(body) != set(keys):
        raise ValueError("the request needs exactly these keys: " + ", ".join(keys))


def _app_action(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    """Inputs: the config and one /api/legal/app/<action> request. Outputs: a reply dict. Errors: ValueError becomes 400."""
    db_path = config["db_path"]
    gets = ("welcome", "checklist", "cases")
    posts = ("checklist", "slash", "notes", "burner_handoff", "case_type")
    if action not in gets and action not in posts:
        return _refused(404, "no such action")
    if method == "GET" and action not in gets or method == "POST" and action not in posts:
        return _refused(405, "that action does not take " + method, {"Allow": "GET" if action in gets else "POST"})
    try:
        if action == "welcome":
            result = build_welcome(db_path)
        elif action == "cases":
            result = list_cases_by_type(db_path)
        elif method == "GET":
            _exact_keys(query, ("scope", "checklist_id"))
            result = build_checklist_state(db_path, query["scope"], query["checklist_id"], _base_for(query["scope"], query["checklist_id"]))
        elif action == "checklist":
            _exact_keys(body, ("scope", "checklist_id", "event", "at"))
            result = record_checklist_event(db_path, body["scope"], body["checklist_id"], body["event"], body["at"])
        elif action == "slash":
            _exact_keys(body, ("text",))
            result = run_slash_command(db_path, body["text"])
        elif action == "notes":
            _exact_keys(body, ("case_id", "thread", "text", "at"))
            result = add_thread_note(db_path, body["case_id"], body["thread"], body["text"], body["at"])
        elif action == "burner_handoff":
            _exact_keys(body, ("case_id", "settings"))
            result = build_burner_handoff(db_path, body["case_id"], body["settings"])
        else:
            _exact_keys(body, ("case_id", "case_type", "at"))
            result = record_case_type(db_path, body["case_id"], body["case_type"], body["at"])
    except ValueError as error:
        return _json_reply(400, {"status": "ERROR", "reason": str(error)})
    return _json_reply(200, result)


def _screen_request(config: dict, screen: dict, handlers: dict, method: str, rest: str, query: dict, body: dict | None) -> dict:
    """Inputs: a plan entry, the handlers and the sub-request parts. Outputs: a reply dict. Errors: none raised."""
    if not _screen_built(config, screen, handlers):
        return _json_reply(404, {"status": "NOT_BUILT",
                                 "reason": f"the {screen['title']} screen is not built yet (batch {screen['batch']})"})
    sub = {"method": method, "path": rest, "query": query, "body": body}
    try:
        reply = handlers[screen["screen_id"]](config, sub)
    except ValueError as error:
        return _json_reply(400, {"status": "ERROR", "reason": str(error)})
    except Exception:
        return _json_reply(500, {"status": "ERROR", "reason": "internal error"})
    headers = dict(reply["headers"])
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Cache-Control", "no-store")
    return {"http_status": reply["http_status"], "headers": headers, "body": reply["body"]}


def handle_legal_request(config: dict, request: dict, handlers: dict | None = None) -> dict:
    """Answer one request for the legal page, applying the local-server safety rules first.

    Inputs: the config (db_path, ui_dir, port, optional settings), a request
    {"method", "path", "headers", "body", "client_ip"} and an optional dict of screen id to handle_screen_request.
    Outputs: {"http_status", "headers", "body"}.
    Errors: none raised; every refusal is an HTTP reply (403, 405, 400, 413, 415) and an unexpected error is a 500.
    """
    handlers = handlers or {}
    problem = _config_problem(config)
    if problem:
        return _refused(500, problem)
    if not isinstance(request, dict) or not isinstance(request.get("path"), str):
        return _refused(400, "the request needs a text path")
    try:
        return _answer(config, request, handlers)
    except Exception:
        return _json_reply(500, {"status": "ERROR", "reason": "internal error"})


def _answer(config: dict, request: dict, handlers: dict) -> dict:
    """Inputs: a checked config, a request and the handlers. Outputs: a reply dict. Errors: any error is caught by the caller."""
    port = config["port"]
    headers = _plain(request.get("headers"))
    method = str(request.get("method", "")).upper()
    if request.get("client_ip") != "127.0.0.1":
        return _refused(403, "only this computer may call this server")
    if headers.get("host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
        return _refused(403, "the Host header is not this server's own address")
    if method not in ("GET", "POST"):
        return _refused(405, "this server only answers GET and POST", {"Allow": "GET, POST"})
    raw_path, _mark, raw_query = request["path"].partition("?")
    if _unsafe_path(raw_path) or any(ord(char) < 32 or ord(char) == 127 for char in raw_query):
        return _refused(400, "unsafe path refused")
    body = None
    if method == "POST":
        origin = headers.get("origin")
        if origin is not None and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return _refused(403, "the Origin header is not this server's own address")
        if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _refused(415, "a POST must be application/json")
        data = _body_bytes(request.get("body"))
        if len(data) > MAX_BODY_BYTES:
            return _refused(413, "the body is over 65,536 bytes")
        try:
            body = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            return _refused(400, "the body must be one JSON object")
    query = dict(parse_qsl(raw_query, keep_blank_values=True))
    if raw_path == "/" and method == "GET":
        return _serve_file(config, "index.html", handlers)
    if raw_path == "/api/legal/screens":
        if method != "GET":
            return _refused(405, "this address only answers GET", {"Allow": "GET"})
        screens = [{"screen_id": s["screen_id"], "title": s["title"], "tab": s["tab"], "batch": s["batch"],
                    "built": _screen_built(config, s, handlers)} for s in SCREEN_PLAN]
        return _json_reply(200, {"screens": screens})
    if raw_path.startswith("/api/legal/"):
        parts = raw_path[len("/api/legal/"):].split("/", 1)
        first, rest = parts[0], "/" + (parts[1] if len(parts) > 1 else "")
        if first == "app":
            return _app_action(config, method, rest.lstrip("/"), query, body)
        for screen in SCREEN_PLAN:
            if screen["screen_id"] == first:
                return _screen_request(config, screen, handlers, method, rest, query, body)
        return _refused(404, "no such screen")
    if method == "GET" and raw_path.startswith("/") and "/" not in raw_path[1:]:
        return _serve_file(config, raw_path[1:], handlers)
    return _refused(404, "no such address")


# ---------------------------------------------------------------- UI-1-03

def _base_for(scope: str, checklist_id: str) -> tuple:
    """Inputs: a scope and a checklist id. Outputs: the base items for that list. Errors: none."""
    return PRINCIPAL_CHECKLIST if scope == "APP" and checklist_id == "principal" else ()


def _check_scope(conn, scope: object) -> str:
    """Inputs: a connection and a scope. Outputs: the scope. Errors: UI_BAD_SCOPE."""
    if scope == "APP" or _matter_exists(conn, scope):
        return scope
    raise _error("UI_BAD_SCOPE", "the scope must be APP or a registered matter id")


def _check_checklist_id(checklist_id: object) -> str:
    """Inputs: a checklist id. Outputs: the id. Errors: UI_BAD_CHECKLIST."""
    if not isinstance(checklist_id, str) or not _ID_PATTERN.match(checklist_id):
        raise _error("UI_BAD_CHECKLIST", "a checklist id is 1 to 40 letters, digits, dot, underscore or hyphen")
    return checklist_id


def _check_base(base_items: object) -> tuple:
    """Inputs: base items. Outputs: the same tuple. Errors: UI_BAD_CHECKLIST."""
    if not isinstance(base_items, tuple) or any(
            not isinstance(item, tuple) or len(item) != 2 or not all(isinstance(part, str) for part in item)
            for item in base_items):
        raise _error("UI_BAD_CHECKLIST", "base items must be a tuple of (item_id, text) pairs")
    return base_items


def _new_state(base_items: tuple) -> dict:
    """Inputs: base items. Outputs: an empty replay state. Errors: none."""
    return {"order": [item_id for item_id, _ in base_items], "text": dict(base_items),
            "known": {item_id for item_id, _ in base_items}, "removed": set(), "done": set(), "retired": False}


def _apply_event(state: dict, event: object) -> None:
    """Check one event against the state and apply it.

    Inputs: a replay state and an event {"kind", "item_id", "text"}.
    Outputs: none (the state changes).
    Errors: UI_BAD_EVENT; UI_NOT_CLERK when added or edited text predicts or advises.
    """
    if not isinstance(event, dict) or set(event) != {"kind", "item_id", "text"}:
        raise _error("UI_BAD_EVENT", "an event is exactly kind, item_id and text")
    kind, item_id, text = event["kind"], event["item_id"], event["text"]
    if kind not in _EVENT_KINDS or not isinstance(item_id, str) or not isinstance(text, str):
        raise _error("UI_BAD_EVENT", "unknown kind, or item_id and text are not text")
    if state["retired"]:
        raise _error("UI_BAD_EVENT", "the list is retired; no event may follow")
    if kind in ("RESET", "RETIRE"):
        if item_id or text:
            raise _error("UI_BAD_EVENT", f"{kind} takes an empty item_id and text")
        if kind == "RESET":
            state["done"].clear()
        else:
            state["retired"] = True
        return
    if kind == "ADD":
        if not _ID_PATTERN.match(item_id) or item_id in state["known"]:
            raise _error("UI_BAD_EVENT", "ADD needs a new item id of 1 to 40 letters, digits, dot, underscore or hyphen")
    elif item_id not in state["known"] or item_id in state["removed"]:
        raise _error("UI_BAD_EVENT", f"{kind} needs an existing item")
    if kind in ("ADD", "EDIT"):
        if not 1 <= len(text) <= 300 or not text.strip():
            raise _error("UI_BAD_EVENT", "the text must be 1 to 300 characters")
        if clerk.check_clerk_text(text)["status"] != "CLERK_SAFE":
            raise _error("UI_NOT_CLERK", "the text predicts an outcome, profiles a judge or gives advice")
        if kind == "ADD":
            state["order"].append(item_id)
            state["known"].add(item_id)
        state["text"][item_id] = text
        return
    if text:
        raise _error("UI_BAD_EVENT", f"{kind} takes an empty text")
    if kind == "REMOVE":
        state["removed"].add(item_id)
        state["done"].discard(item_id)
    elif kind == "TICK":
        state["done"].add(item_id)
    else:
        state["done"].discard(item_id)


def _state_result(state: dict, checklist_id: str, scope: str) -> dict:
    """Inputs: a replay state, a checklist id and a scope. Outputs: the public state dict. Errors: none."""
    items = [{"item_id": i, "text": state["text"][i], "done": i in state["done"]}
             for i in state["order"] if i not in state["removed"]]
    lines = [f"Checklist {checklist_id} ({scope})" + (" - retired" if state["retired"] else "")]
    lines += [("[x] " if item["done"] else "[ ] ") + item["text"] for item in items]
    lines += ["", core.LEGAL_INFORMATION_NOTICE]
    return {"items": items, "done_count": sum(1 for item in items if item["done"]), "total": len(items),
            "retired": state["retired"], "print_text": "\n".join(lines)}


def _replay(conn, scope: str, checklist_id: str, base_items: tuple) -> dict:
    """Inputs: a connection, a scope, an id and base items. Outputs: the replay state. Errors: UI_BAD_EVENT."""
    state = _new_state(base_items)
    rows = conn.execute("SELECT kind, item_id, text FROM ui_checklist_events WHERE scope = ? AND checklist_id = ? "
                        "ORDER BY event_id", (scope, checklist_id)).fetchall()
    for kind, item_id, text in rows:
        _apply_event(state, {"kind": kind, "item_id": item_id, "text": text})
    return state


def record_checklist_event(db_path: str, scope: str, checklist_id: str, event: dict, at: str,
                           base_items: tuple | None = None) -> dict:
    """Add one event to a checklist's add-only history and return the new state.

    Inputs: a database path, a scope (APP or a registered matter id), a checklist id, an event
    {"kind", "item_id", "text"} (ADD, EDIT, REMOVE, TICK, UNTICK, RESET or RETIRE), a time with an offset and
    optional base items (the principal list is used for APP and principal).
    Outputs: the state of build_checklist_state plus "event_id".
    Errors: UI_BAD_SCOPE, UI_BAD_CHECKLIST, UI_BAD_EVENT, UI_NOT_CLERK, UI_BAD_TIME.
    """
    checklist_id = _check_checklist_id(checklist_id)
    base = _check_base(_base_for(scope, checklist_id) if base_items is None else base_items)
    with closing(_open(db_path)) as conn:
        _check_scope(conn, scope)
        _check_time(at)
        state = _replay(conn, scope, checklist_id, base)
        _apply_event(state, event)
        cursor = conn.execute("INSERT INTO ui_checklist_events (scope, checklist_id, kind, item_id, text, at) "
                              "VALUES (?, ?, ?, ?, ?, ?)",
                              (scope, checklist_id, event["kind"], event["item_id"], event["text"], at))
        conn.commit()
        result = _state_result(state, checklist_id, scope)
        result["event_id"] = cursor.lastrowid
        return result


def build_checklist_state(db_path: str, scope: str, checklist_id: str, base_items: tuple = ()) -> dict:
    """Replay a checklist's events over its base items.

    Inputs: a database path, a scope, a checklist id and base items, a tuple of (item_id, text) pairs that are never stored.
    Outputs: {"items": [{"item_id", "text", "done"}], "done_count", "total", "retired", "print_text"}.
    Errors: UI_BAD_SCOPE, UI_BAD_CHECKLIST, UI_BAD_EVENT.
    """
    checklist_id = _check_checklist_id(checklist_id)
    base = _check_base(base_items)
    with closing(_open(db_path)) as conn:
        _check_scope(conn, scope)
        return _state_result(_replay(conn, scope, checklist_id, base), checklist_id, scope)


def build_welcome(db_path: str) -> dict:
    """Build the welcome: instruction set, walkthrough, principal checklist, slash commands and notice.

    Inputs: a database path.
    Outputs: {"instruction_set", "walkthrough", "principal_checklist", "slash_commands", "notice"}.
    Errors: ValueError if the database path is bad.
    """
    return {
        "instruction_set": list(INSTRUCTION_SET),
        "walkthrough": [dict(step) for step in WALKTHROUGH],
        "principal_checklist": build_checklist_state(db_path, "APP", "principal", PRINCIPAL_CHECKLIST),
        "slash_commands": list(SLASH_COMMANDS),
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def run_slash_command(db_path: str, text: str) -> dict:
    """Answer a slash command such as /features or /route.

    Inputs: a database path and the command text.
    Outputs: {"command", "open_tab", "open_screen", "text"}.
    Errors: UI_UNKNOWN_COMMAND for any other text.
    """
    command = " ".join(text.split()).lower() if isinstance(text, str) else ""
    if command not in SLASH_COMMANDS:
        raise _error("UI_UNKNOWN_COMMAND", "try /features, /checklist, /route, /creator, /forms, /guide, /review or /control panel")
    if command == "/features":
        built = build_screen_handlers()
        lines = [f"{s['title']}: " + ("built" if s["screen_id"] in built else "not built") for s in SCREEN_PLAN]
        return {"command": command, "open_tab": "main", "open_screen": "", "text": "\n".join(lines)}
    if command == "/checklist":
        state = build_checklist_state(db_path, "APP", "principal", PRINCIPAL_CHECKLIST)
        return {"command": command, "open_tab": "main", "open_screen": "", "text": state["print_text"]}
    if command == "/control panel":
        return {"command": command, "open_tab": "main", "open_screen": "",
                "text": "The control panel is the APCCS app. Open it from its own home-screen icon; the two projects stay separate."}
    screen = next(s for s in SCREEN_PLAN if "/" + s["screen_id"] == command)
    return {"command": command, "open_tab": screen["tab"], "open_screen": screen["screen_id"],
            "text": f"Opening the {screen['title']} screen."}


# ---------------------------------------------------------------- UI-1-04

def add_thread_note(db_path: str, case_id: str, thread: str, text: str, at: str) -> dict:
    """Keep one note in the MAIN or BURNER thread of a matter (add-only).

    Inputs: a database path, a registered matter id, MAIN or BURNER, note text of 1 to 4,000 characters and a time with an offset.
    Outputs: {"note_id", "thread", "count_in_thread"}.
    Errors: UI_BAD_THREAD, UI_BAD_NOTE, UI_UNKNOWN_MATTER, UI_BAD_TIME.
    """
    if thread not in ("MAIN", "BURNER"):
        raise _error("UI_BAD_THREAD", "the thread must be MAIN or BURNER")
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise _error("UI_BAD_NOTE", "a note is 1 to 4,000 characters")
    _check_time(at)
    with closing(_open(db_path)) as conn:
        if not _matter_exists(conn, case_id):
            raise _error("UI_UNKNOWN_MATTER", "that matter is not registered")
        cursor = conn.execute("INSERT INTO ui_thread_notes (case_id, thread, text, text_sha256, at) VALUES (?, ?, ?, ?, ?)",
                              (case_id, thread, text, hashlib.sha256(text.encode("utf-8")).hexdigest(), at))
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM ui_thread_notes WHERE case_id = ? AND thread = ?", (case_id, thread)).fetchone()[0]
        return {"note_id": cursor.lastrowid, "thread": thread, "count_in_thread": count}


def build_burner_handoff(db_path: str, case_id: str, settings: dict) -> dict:
    """Build the text a person pastes into a separate chat for side questions.

    Inputs: a database path, a registered matter id and settings, {} or {"max_tokens": a whole number from 500 to 100000}
    (default 8000). The size estimate is characters divided by 4, rounded up. Over the limit the oldest burner notes go first.
    Outputs: {"status": "READY", "text", "text_sha256", "tokens_estimate", "left_out", "ai_used": False}. Nothing is sent anywhere.
    Errors: UI_BAD_SETTINGS, UI_UNKNOWN_MATTER.
    """
    if not isinstance(settings, dict) or set(settings) - {"max_tokens"}:
        raise _error("UI_BAD_SETTINGS", "settings is {} or {\"max_tokens\": a whole number}")
    limit = settings.get("max_tokens", 8000)
    if type(limit) is not int or not 500 <= limit <= 100000:
        raise _error("UI_BAD_SETTINGS", "max_tokens is a whole number from 500 to 100000")
    with closing(_open(db_path)) as conn:
        if not _matter_exists(conn, case_id):
            raise _error("UI_UNKNOWN_MATTER", "that matter is not registered")
        notes = conn.execute("SELECT note_id, text FROM ui_thread_notes WHERE case_id = ? AND thread = 'BURNER' "
                             "ORDER BY note_id", (case_id,)).fetchall()
    left_out = []
    kept = list(notes)
    while True:
        lines = list(INSTRUCTION_SET) + ["", f"Burner notes for matter {case_id}:"]
        lines += [f"Note {note_id}: {text}" for note_id, text in kept]
        lines += ["", "Main-thread notes are left out on purpose.", core.LEGAL_INFORMATION_NOTICE]
        text = "\n".join(lines)
        tokens = -(-len(text) // 4)
        if tokens <= limit or not kept:
            break
        left_out.append(kept.pop(0)[0])
    return {"status": "READY", "text": text, "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "tokens_estimate": tokens, "left_out": left_out, "ai_used": False}


def _current_types(conn) -> dict:
    """Inputs: a connection. Outputs: {matter id: newest case type}. Errors: none."""
    current = {}
    for case_id, case_type in conn.execute("SELECT case_id, case_type FROM ui_case_types ORDER BY row_id"):
        current[case_id] = case_type
    return current


def record_case_type(db_path: str, case_id: str, case_type: str, at: str) -> dict:
    """Give a matter a case type of the person's own naming (add-only; the newest row is current).

    Inputs: a database path, a registered matter id, a type of 1 to 40 characters and a time with an offset.
    Outputs: {"row_id", "case_id", "case_type"}.
    Errors: UI_BAD_TYPE (empty, too long, or an 11th distinct current type), UI_UNKNOWN_MATTER, UI_BAD_TIME.
    """
    if not isinstance(case_type, str) or not case_type.strip() or len(case_type.strip()) > 40:
        raise _error("UI_BAD_TYPE", "a case type is 1 to 40 characters")
    case_type = case_type.strip()
    _check_time(at)
    with closing(_open(db_path)) as conn:
        if not _matter_exists(conn, case_id):
            raise _error("UI_UNKNOWN_MATTER", "that matter is not registered")
        current = _current_types(conn)
        current[case_id] = case_type
        if len(set(current.values())) > 10:
            raise _error("UI_BAD_TYPE", "at most 10 different case types are kept")
        cursor = conn.execute("INSERT INTO ui_case_types (case_id, case_type, at) VALUES (?, ?, ?)", (case_id, case_type, at))
        conn.commit()
        return {"row_id": cursor.lastrowid, "case_id": case_id, "case_type": case_type}


def list_cases_by_type(db_path: str) -> dict:
    """List every registered matter under exactly one case type, types in alphabetical order.

    Inputs: a database path.
    Outputs: {"types": [{"case_type", "cases": [{"case_id", "title", "court_level"}]}], "untyped": [...]}.
    Errors: ValueError if the database path is bad.
    """
    with closing(_open(db_path)) as conn:
        current = _current_types(conn)
        matters = conn.execute("SELECT matter_id, title, court_level FROM matters ORDER BY matter_id").fetchall()
    groups: dict = {}
    untyped = []
    for matter_id, title, court_level in matters:
        entry = {"case_id": matter_id, "title": title, "court_level": court_level}
        if matter_id in current:
            groups.setdefault(current[matter_id], []).append(entry)
        else:
            untyped.append(entry)
    return {"types": [{"case_type": name, "cases": groups[name]} for name in sorted(groups)], "untyped": untyped}


# ---------------------------------------------------------------- UI-1-05

def _load_screen_modules() -> dict:
    """Import each planned screen module by its exact name. Inputs: none. Outputs: {screen id: module or None}. Errors: ImportError other than a missing screen module."""
    found: dict = {}
    try:
        import uclrcde_ui_route as route_module
        found["route"] = route_module
    except ModuleNotFoundError as error:
        if error.name != "uclrcde_ui_route":
            raise
    try:
        import uclrcde_ui_creator as creator_module
        found["creator"] = creator_module
    except ModuleNotFoundError as error:
        if error.name != "uclrcde_ui_creator":
            raise
    try:
        import uclrcde_ui_forms as forms_module
        found["forms"] = forms_module
    except ModuleNotFoundError as error:
        if error.name != "uclrcde_ui_forms":
            raise
    try:
        import uclrcde_ui_guide as guide_module
        found["guide"] = guide_module
    except ModuleNotFoundError as error:
        if error.name != "uclrcde_ui_guide":
            raise
    try:
        import uclrcde_ui_review as review_module
        found["review"] = review_module
    except ModuleNotFoundError as error:
        if error.name != "uclrcde_ui_review":
            raise
    return found


def build_screen_handlers() -> dict:
    """Find the screen modules that exist and collect their request handlers.

    Inputs: none.
    Outputs: {screen_id: handle_screen_request} for each planned screen whose module exists.
    Errors: UI_BAD_SCREEN when a module's SCREEN_ID is not its planned id or it has no handle_screen_request function;
    any import error other than the planned module being absent is raised unchanged.
    """
    modules = _load_screen_modules()
    handlers = {}
    for screen in SCREEN_PLAN:
        module = modules.get(screen["screen_id"])
        if module is None:
            continue
        try:
            module_id, handler = module.SCREEN_ID, module.handle_screen_request
        except AttributeError:
            raise _error("UI_BAD_SCREEN", f"{screen['module']} needs SCREEN_ID and handle_screen_request") from None
        if module_id != screen["screen_id"] or not inspect.isfunction(handler):
            raise _error("UI_BAD_SCREEN", f"{screen['module']} does not match its plan entry")
        handlers[screen["screen_id"]] = handler
    return handlers


def _make_handler(config: dict, handlers: dict):
    """Inputs: the config and the handlers. Outputs: a request handler class. Errors: none."""

    class LegalRequestHandler(BaseHTTPRequestHandler):
        """Passes each HTTP request to handle_legal_request. Inputs: HTTP requests. Outputs: replies. Errors: none."""

        def _serve(self) -> None:
            """Answer the request. Inputs: none. Outputs: none. Errors: OSError if the client has gone away."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            body = self.rfile.read(min(max(length, 0), MAX_BODY_BYTES + 1)) if length > 0 else b""
            reply = handle_legal_request(config, {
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

    return LegalRequestHandler


def run_legal_server(config: dict, host: str = "127.0.0.1", port: int = 8530,
                     ready_event: threading.Event | None = None) -> None:
    """Run the legal page server on this computer only, until shutdown or a keyboard interrupt.

    Inputs: a config with db_path and ui_dir (config["port"] is set to the port really used), a host (127.0.0.1 or
    localhost), a port from 0 to 65535 (0 picks a free one) and an optional Event that gets server_port and server
    attributes before it is set.
    Outputs: none.
    Errors: UI_HOST_REFUSED, UI_BAD_PORT, UI_BAD_CONFIG, raised before any socket is opened.
    """
    if host not in ALLOWED_HOSTS:
        raise _error("UI_HOST_REFUSED", "the server only listens on 127.0.0.1 or localhost")
    if not isinstance(config, dict) or not config.get("db_path") or not config.get("ui_dir"):
        raise _error("UI_BAD_CONFIG", "config needs db_path and ui_dir")
    if type(port) is not int or not 0 <= port <= 65535:
        raise _error("UI_BAD_PORT", "port must be a whole number from 0 to 65535")
    handlers = build_screen_handlers()
    server = ThreadingHTTPServer((host, port), _make_handler(config, handlers))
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


# SR-4: the source page and APIs use the existing local request boundary.
PAGE_FILES = (*PAGE_FILES, "keys.html", "keys.js")
_UI1_ANSWER = _answer
_UI1_APP_ACTION = _app_action
_UI1_CHECK_TEXTS = _check_texts
_SOURCE_ROUTE_MARKER = object()
_SOURCE_ROUTES = {"/api/legal/sources": "sources", "/api/legal/keys": "keys"}


def _check_texts(files: dict) -> dict:
    result = _UI1_CHECK_TEXTS(files)
    if "keys.html" not in files:
        return result
    page = files["keys.html"]
    problems = result["problems"]
    if (not re.search(r'<html[^>]*\blang="en"', page) or not re.search(r'<meta[^>]*name="viewport"', page)
            or re.findall(r"<h1\b[^>]*>(.*?)</h1>", page, re.S) != ["Your sources and free keys"]):
        problems.append("keys.html: use an English page, a viewport and the source setup heading")
    notice = re.search(r'<p[^>]*\bid="notice"[^>]*>(.*?)</p>', page, re.S)
    if not notice or re.sub(r"\s+", " ", html.unescape(notice[1])).strip() != core.LEGAL_INFORMATION_NOTICE:
        problems.append("keys.html: include the legal information notice word for word")
    if re.search(r"<[^>]*\son[a-z]+\s*=|<script(?![^>]*\bsrc=)", page):
        problems.append("keys.html: use local scripts without inline handlers")
    labels = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', page))
    inputs = re.findall(r"<input\b[^>]*>", page)
    if any(not any(f'id="{label}"' in tag for label in labels) for tag in inputs):
        problems.append("keys.html: inputs need matching labels")
    return {**result, "status": "FAIL" if problems else "PASS"}


def _app_action(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    if config.get("_source_route") is _SOURCE_ROUTE_MARKER:
        import uclrcde_source_registry as sources

        if action == "sources" and method != "GET":
            return _refused(405, "This address only answers GET.", {"Allow": "GET"})
        status, result = sources._source_screen_action(config, method, action, query, body)
        return _json_reply(status, result)
    return _UI1_APP_ACTION(config, method, action, query, body)


def _answer(config: dict, request: dict, handlers: dict) -> dict:
    path, mark, query = request["path"].partition("?")
    action = _SOURCE_ROUTES.get(path)
    if action is not None:
        method = str(request.get("method", "")).upper()
        if action == "keys" and method == "POST" and _plain(request.get("headers")).get("host") != f'127.0.0.1:{config["port"]}':
            return _refused(403, "Open the key screen at the server's 127.0.0.1 address to use keys.")
        routed = {**request, "path": "/api/legal/app/" + action + mark + query}
        return _UI1_ANSWER({**config, "_source_route": _SOURCE_ROUTE_MARKER}, routed, handlers)

    # Owner, 17 Dec 2026: "they need a clean install. And it starts with just software."
    # The root address always serves the legal workspace, first run included. Everything the
    # workspace does without a key - court days, forms from prescribed text, the procedure
    # checker, the evidence map - works on a clean install with no provider and no network, so
    # a key screen is not a gate in front of it. Source setup stays one link away, from the
    # workspace header, for anyone who wants a provider. It was a first-run redirect to
    # keys.html before, which meant every clean device opened on a key form.
    return _UI1_ANSWER(config, request, handlers)


# Optional five-tab workspace. Keep the original entry point and request checks.
PAGE_FILES = (*PAGE_FILES, "app2.html", "app2.js", "app2.css")
_previous_app_action = _app_action


def _workspace(config: dict, data: dict) -> dict:
    """Inputs: local config and command. Outputs: workspace data. Errors: ValueError for invalid requests."""
    import uclrcde_packet as packet
    import uclrcde_oracle as oracle
    import uclrcde_law_math as law
    import uclrcde_sources as sources
    import uclrcde_court_days as days
    import uclrcde_case_spine as spine

    db, op = config["db_path"], data["op"]
    if op == "law":
        lookup = law.federal_version_on if data["library"] == "Federal" else sources.check_section_in_force_on
        return lookup(db, data["document"], data["section"], data["date"])
    if op == "support":
        return law.child_support_estimate(db, data["request"])
    if op == "days":
        return days.count_court_day_deadlines(db, data["map"], [])
    if op == "deadline":
        return law.deadline_for(db, data["rule"], data["date"], data["jurisdiction"])
    if op == "cite":
        return {"citations": oracle.check_citations_in_library(db, data["text"])}

    case = data["case_id"]
    with closing(_open(db)) as conn:
        if not _matter_exists(conn, case):
            raise ValueError("Choose a registered matter.")
        conn.execute("CREATE TABLE IF NOT EXISTS workspace_links (note_id INTEGER PRIMARY KEY, message_id TEXT UNIQUE)")
        notes = conn.execute(
            "SELECT n.note_id, n.text, l.message_id FROM ui_thread_notes n LEFT JOIN workspace_links l "
            "ON n.note_id=l.note_id WHERE n.case_id=? AND n.thread='BURNER' ORDER BY n.note_id", (case,)
        ).fetchall()
        messages = {m["message_id"]: m for m in packet._message_rows(conn, case)}
    if op == "sort":
        note, content, mid = next(row for row in notes if row[0] == data["note"])
        choice = data["choice"]
        if choice not in ("NEW_FACT", "CORRECTION", "MORE_COMING", "QUESTION"):
            raise ValueError("Choose a message type.")
        result = packet.sort_incoming_message(db, case, {
            "text": content, "message_id": mid, "replaces_fact_id": data.get("target")
        }, choice)
        if not mid and result.get("message_id"):
            with closing(_open(db)) as conn, conn:
                conn.execute("INSERT INTO workspace_links VALUES (?, ?)", (note, result["message_id"]))
        return result

    items = [{"id": n, "text": t, "kind": messages.get(mid, {}).get("classification"),
              "fact": messages.get(mid, {}).get("fact_id"), "choices": packet._choices(t)}
             for n, t, mid in notes]
    gate = packet.ready_to_answer(db, case)
    ready = gate["ready"] and all(item["kind"] for item in items)
    if op == "collect":
        return {"items": items, "ready": ready, "reason": gate.get("reason")}
    if op not in ("prepare", "preview", "check"):
        raise ValueError("Unknown workspace action.")
    packet.consolidate_case_memory(db, case)
    summary = packet.case_summary(db, case)
    if summary["status"] != "OK":
        raise ValueError(summary["reason"])
    sections = summary["sections"]
    sections.pop("Next deadlines", None)
    if summary["thread_ids"]:
        sections["Case spine"] = spine.build_summary_packet(db, case)["packet_text"]
    clean = json.dumps({k: v for k, v in sections.items() if v and k != "Open questions"},
                       ensure_ascii=False, indent=2)
    revision = hashlib.sha256(json.dumps([items, sections], sort_keys=True).encode()).hexdigest()
    if op == "prepare":
        return {"ready": ready, "sections": sections, "revision": revision, "reason": gate.get("reason")}
    if not ready or data.get("revision") != revision:
        raise ValueError("Sort all items and confirm the current case in Prepare.")
    question = data["question"].strip()
    package = oracle.build_prompt_package(db, case, config.get("guide_folder", Path(__file__).parent / "local-review"),
                                          data["phrases"], question)
    if package["status"] != "READY":
        return package
    if any(p["doc_id"] in messages for p in package["passages"]):
        raise ValueError("Choose evidence from locked documents outside Collect.")
    prefix = package["package_text"].removesuffix("\n\nQUESTION\n" + question + "\n\nANSWER FORM\n" + oracle.ANSWER_FORM)
    preview = (prefix + "\n\nANSWER FORM\n" + oracle.ANSWER_FORM + "\n\nCONFIRMED CASE\n" + clean
               + "\n\nQUESTION\n" + question)
    if len(preview) > 24000:
        raise ValueError("The confirmed packet exceeds 24,000 characters.")
    if op == "check":
        if data["preview"] != preview:
            raise ValueError("The packet changed. Preview it again.")
        return oracle.check_answer(db, package, data["reply"])
    return {"preview": preview, "passages": package["passages"]}


def _app_action(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    """Inputs: checked application request. Outputs: JSON reply. Errors: invalid commands return 400."""
    if action != "workspace":
        return _previous_app_action(config, method, action, query, body)
    if method != "POST":
        return _refused(405, "Use POST.")
    try:
        return _json_reply(200, {**_workspace(config, body), "notice": core.LEGAL_INFORMATION_NOTICE})
    except (ValueError, TypeError, KeyError, StopIteration, AttributeError) as error:
        return _json_reply(400, {"reason": str(error) or "Invalid workspace request.",
                                 "notice": core.LEGAL_INFORMATION_NOTICE})


_workspace_command = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """Inputs: command and local settings. Outputs: matter-aware results. Errors: invalid matter or map."""
    if data["op"] == "days":
        import uclrcde_ui_route as route
        import uclrcde_court_days as days

        db = config["db_path"]
        with closing(_open(db)) as conn:
            if not _matter_exists(conn, data["case_id"]):
                raise ValueError("Choose a registered matter.")
        completed = route._done_list(db, data["case_id"], data["map"])
        return days.count_court_day_deadlines(db, data["map"], completed)
    result = _workspace_command(config, data)
    if data["op"] == "prepare":
        import uclrcde_packet as packet

        memory = packet.consolidate_case_memory(config["db_path"], data["case_id"])
        result["sections"]["Memory status (local only)"] = memory.get("items", [])
    return result


# ---------------------------------------------------------------- B22 install (apccs #589)
# Start a case from the page, the five-tab page at /, and pick-list data for Steps.
# Existing bytes above are unchanged; this layer only adds routes and ops.

_B22_PREV_APP_ACTION = _app_action
_B22_PREV_ANSWER = _answer
_B22_PREV_WORKSPACE = _workspace

_B22_PROVINCES = sorted(core.SUPPORTED_JURISDICTIONS)
_B22_ROLES = sorted(core.SUPPORTED_FILING_ROLES)
_B22_COURT_LEVELS = ("Provincial", "Supreme", "Court of Appeal", "Small Claims", "Tribunal", "Federal Court")


def _b22_new_case(config: dict, method: str, body: dict | None) -> dict:
    """Create one practice case with a generated matter ID. Inputs: the config, the method and the JSON body
    {title, province, court_level, role}. Outputs: a JSON reply with the new matter_id and the practice line.
    Errors: refusals are JSON replies (405, 400); nothing is written on a refusal."""
    if method != "POST":
        return _refused(405, "Use POST.", {"Allow": "POST"})
    if not isinstance(body, dict) or set(body) != {"title", "province", "court_level", "role"}:
        raise ValueError("Send exactly title, province, court_level and role.")
    title = body["title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Give the case a title.")
    province = str(body["province"]).upper() if isinstance(body["province"], str) else ""
    if province not in core.SUPPORTED_JURISDICTIONS:
        raise ValueError("Choose a province or territory from the supported list.")
    role = str(body["role"]).upper() if isinstance(body["role"], str) else ""
    if role not in core.SUPPORTED_FILING_ROLES:
        raise ValueError("Choose a role from the supported list.")
    court_level = body["court_level"]
    if court_level not in _B22_COURT_LEVELS:
        raise ValueError("Choose a court level from the list.")
    db = config["db_path"]
    core.open_uclrcde_db(db).close()
    stamp = _now_stamp()
    with closing(_open(db)) as conn:
        rows = conn.execute("SELECT matter_id FROM matters WHERE matter_id LIKE ?", (f"MATTER-{stamp}-%",)).fetchall()
    used = {row[0] for row in rows}
    number = 1
    while f"MATTER-{stamp}-{number}" in used:
        number += 1
    result = core.init_uclrcde_db_and_register_matter(db, f"MATTER-{stamp}-{number}", title.strip(), province, court_level, role)
    return _json_reply(200, {**result, "practice": "Practice mode: use made-up details only.",
                             "notice": core.LEGAL_INFORMATION_NOTICE})


def _now_stamp() -> str:
    """Outputs: today's date as YYYYMMDD for a generated matter ID. Errors: none."""
    import datetime as _dt
    return _dt.date.today().strftime("%Y%m%d")


def _app_action(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    """B22 layer: the cases/new action; every other action goes to the previous layer unchanged."""
    if action == "cases/new":
        try:
            return _b22_new_case(config, method, body)
        except (ValueError, TypeError, KeyError) as error:
            return _json_reply(400, {"reason": str(error) or "Invalid new-case request.",
                                     "notice": core.LEGAL_INFORMATION_NOTICE})
    return _B22_PREV_APP_ACTION(config, method, action, query, body)


def _answer(config: dict, request: dict, handlers: dict) -> dict:
    """B22 layer: / serves the five-tab page and /classic.html serves the older page; all safety
    checks of the previous layer still run because the request is only renamed before it is passed on."""
    path, mark, query = str(request.get("path", "")).partition("?")
    if str(request.get("method", "")).upper() == "GET" and path == "/":
        return _B22_PREV_ANSWER(config, {**request, "path": "/app2.html" + mark + query}, handlers)
    if str(request.get("method", "")).upper() == "GET" and path == "/classic.html":
        return _B22_PREV_ANSWER(config, {**request, "path": "/index.html" + mark + query}, handlers)
    return _B22_PREV_ANSWER(config, request, handlers)


def _b22_choices(config: dict, data: dict) -> dict:
    """Pick lists for Steps: procedure maps, the steps of one map, and the matter's locked documents.
    Inputs: the config and {case_id, map?}. Outputs: {maps, steps, documents, court_level}. Errors: ValueError."""
    import uclrcde_procedure as procedure

    db = config["db_path"]
    with closing(_open(db)) as conn:
        if not _matter_exists(conn, data["case_id"]):
            raise ValueError("Choose a registered matter.")
        matter = conn.execute("SELECT court_level FROM matters WHERE matter_id = ?", (data["case_id"],)).fetchone()
        maps = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pe_procedure_maps'").fetchone():
            seen = set()
            for map_id, map_json in conn.execute(
                    "SELECT map_id, map_json FROM pe_procedure_maps ORDER BY version DESC").fetchall():
                if map_id in seen:
                    continue
                seen.add(map_id)
                try:
                    parsed = json.loads(map_json)
                except ValueError:
                    continue
                maps.append({"id": map_id, "title": parsed.get("title", map_id),
                             "matter_type": parsed.get("matter_type", "")})
        documents = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_documents'").fetchone():
            documents = [{"id": row[0], "title": row[1]} for row in conn.execute(
                "SELECT doc_id, title FROM source_documents WHERE case_id = ? ORDER BY doc_id",
                (data["case_id"],)).fetchall()]
    steps = []
    chosen = data.get("map")
    if chosen:
        match = next((m for m in maps if m["id"] == chosen), None)
        if match is None:
            raise ValueError("Choose a procedure map from the list.")
        with closing(_open(db)) as conn:
            row = conn.execute(
                "SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY version DESC LIMIT 1",
                (chosen,)).fetchone()
        parsed = json.loads(row[0])
        steps = [{"id": step.get("step_id", step.get("id", "")), "title": step.get("title", step.get("name", ""))}
                 for step in parsed.get("steps", [])]
    return {"maps": maps, "steps": steps, "documents": documents,
            "court_level": matter[0] if matter else ""}


def _workspace(config: dict, data: dict) -> dict:
    """B22 layer: Steps pick lists, the library provision lookup and the court AI-rule cards;
    every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op == "choices":
        return _b22_choices(config, data)
    if op == "law_lookup":
        import uclrcde_library as library
        return library.look_up_provision(config["db_path"], data["expression_uri"], data["eid"],
                                         data.get("on_date") or None)
    if op == "court_cards":
        import uclrcde_courts as courts
        return {"cards": courts.load_verified_bc_court_ai_cards(config["db_path"])}
    return _B22_PREV_WORKSPACE(config, data)

# ---------------------------------------------------------------- B22 gate (apccs #591)
# The Ask tab's Check button goes through the fail-closed quality gate: the
# O3-connected gate in uclrcde_quality_gate, never the old check alone.

_B22G_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B22 gate layer: op gate_check rebuilds the preview, then runs the
    quality gate on the two pasted answers. Other ops are unchanged."""
    if data.get("op") != "gate_check":
        return _B22G_PREV_WORKSPACE(config, data)
    preview = _B22G_PREV_WORKSPACE(config, {**data, "op": "preview"})
    if not preview.get("preview"):
        raise ValueError(preview.get("reason") or preview.get("status") or "Preview the packet first.")
    import uclrcde_quality_gate as gate

    packet = {"passages": preview["passages"], "package_text": preview["preview"]}
    answers = [data.get("reply") or "", data.get("reply2") or ""]
    result = gate.gate_answer(config["db_path"], packet, answers, data.get("on_date") or None)
    return {"gate": result, "passages": preview["passages"]}


# ---------------------------------------------------------------- B25 job 2: the way in for papers and laws (apccs #598)
# Existing bytes above are unchanged. The lesson screen frames BC Laws (the
# one source that allows framing); Justice Laws, CanLII and gov.bc.ca refuse
# framing, so the pad opens those beside it instead.
CSP = CSP.replace("default-src 'self';", "default-src 'self'; frame-src https://www.bclaws.gov.bc.ca;")

_B25_PREV_WORKSPACE = _workspace
_B25_UPLOAD_PATH = "/api/legal/app/upload"


def _b25_workspace_dir(config: dict) -> Path:
    """Inputs: the config. Outputs: the workspace folder holding originals/. Errors: none."""
    return Path(str(config.get("workspace_dir") or Path(str(config["db_path"])).parent / "workspace"))


def _workspace(config: dict, data: dict) -> dict:
    """B25 layer: law-lesson and paper ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op == "law_lesson_plan":
        import uclrcde_intake as intake

        return intake.lesson_for_url(data["source_url"])
    if op == "law_lesson":
        import uclrcde_intake as intake

        return intake.add_law_lesson(
            config["db_path"], data["case_id"], rule_name=data["rule_name"], rule_number=data["rule_number"],
            source_url=data["source_url"], paste_text=data["paste"], paste_date_line=data["paste_date_line"],
            official_date_line=data["official_date_line"], fetched_on=data["fetched_on"], today=data["today"],
            approved_by_person=bool(data.get("approved")), base_url=data.get("base_url"),
            document=tuple(data["document"]) if data.get("document") else None,
            online=bool(data.get("online", True)), heading=data.get("heading"), twin=data.get("twin"),
            in_force_from=data.get("in_force_from") or None, in_force_to=data.get("in_force_to") or None)
    if op == "papers":
        import uclrcde_intake as intake

        db = config["db_path"]
        with closing(_open(db)) as conn:
            if not _matter_exists(conn, data["case_id"]):
                raise ValueError("Choose a registered matter.")
        return {"papers": intake.list_papers(db, data["case_id"]),
                "counts": intake.paper_counts(db, data["case_id"]),
                "lessons": intake.list_law_lessons(db, data["case_id"])}
    if op == "add_paper_text":
        import uclrcde_intake as intake

        name = str(data.get("filename") or "pasted paper.txt")
        return intake.add_paper_bytes(config["db_path"], data["case_id"], _b25_workspace_dir(config), name,
                                      str(data["text"]).encode("utf-8"), str(data.get("from_whom") or ""),
                                      str(data.get("how_arrived") or ""), "", str(data.get("title") or ""))
    if op == "add_paper_typed":
        import uclrcde_intake as intake

        return intake.add_typed_words(config["db_path"], data["case_id"], data["paper_id"],
                                      data["words"], data["page_number"])
    return _B25_PREV_WORKSPACE(config, data)


def handle_upload_request(config: dict, request: dict) -> dict:
    """Answer one paper upload whose body is the file's raw bytes.

    The normal door stops at MAX_BODY_BYTES, so files use this address.
    Same safety checks as the rest of the server: this computer only
    (127.0.0.1), the server's own Host header, POST only. The limit here is
    the intake limit of 25 MB. Metadata rides in headers: X-Case-Id,
    X-File-Name, and optionally X-Plain-Title, X-From-Whom, X-How-Arrived.
    """
    import uclrcde_intake as intake

    problem = _config_problem(config)
    if problem:
        return _refused(500, problem)
    headers = _plain(request.get("headers"))
    if request.get("client_ip") != "127.0.0.1":
        return _refused(403, "only this computer may call this server")
    if headers.get("host") not in (f"127.0.0.1:{config['port']}", f"localhost:{config['port']}"):
        return _refused(403, "the Host header is not this server's own address")
    if str(request.get("method", "")).upper() != "POST":
        return _refused(405, "this address only answers POST", {"Allow": "POST"})
    from urllib.parse import unquote

    case_id = headers.get("x-case-id", "")
    name = unquote(headers.get("x-file-name", ""))
    if not case_id or not name:
        return _refused(400, "the upload needs X-Case-Id and X-File-Name headers")
    data = _body_bytes(request.get("body"))
    if len(data) > intake.MAX_UPLOAD_BYTES:
        return _refused(413, "the file is over the 25 MB limit")
    try:
        result = intake.add_paper_bytes(config["db_path"], case_id, _b25_workspace_dir(config), name, data,
                                        unquote(headers.get("x-from-whom", "")), unquote(headers.get("x-how-arrived", "")),
                                        "", unquote(headers.get("x-plain-title", "")))
    except ValueError as error:
        return _json_reply(400, {"status": "ERROR", "reason": str(error), "notice": core.LEGAL_INFORMATION_NOTICE})
    return _json_reply(200, {**result, "notice": core.LEGAL_INFORMATION_NOTICE})


def handle_upload_stream(config: dict, headers: dict, client_ip: str, chunks) -> dict:
    """The streaming twin of handle_upload_request: bytes go to disk as they arrive."""
    import uclrcde_intake as intake

    plain = _plain(headers)
    if client_ip != "127.0.0.1":
        return _refused(403, "only this computer may call this server")
    if plain.get("host") not in (f"127.0.0.1:{config['port']}", f"localhost:{config['port']}"):
        return _refused(403, "the Host header is not this server's own address")
    from urllib.parse import unquote

    case_id = plain.get("x-case-id", "")
    name = unquote(plain.get("x-file-name", ""))
    if not case_id or not name:
        return _refused(400, "the upload needs X-Case-Id and X-File-Name headers")
    try:
        result = intake.add_paper_stream(config["db_path"], case_id, _b25_workspace_dir(config), name, chunks,
                                         unquote(plain.get("x-from-whom", "")), unquote(plain.get("x-how-arrived", "")),
                                         "", unquote(plain.get("x-plain-title", "")))
    except ValueError as error:
        return _json_reply(400, {"status": "ERROR", "reason": str(error), "notice": core.LEGAL_INFORMATION_NOTICE})
    return _json_reply(200, {**result, "notice": core.LEGAL_INFORMATION_NOTICE})


_B25_PREV_ANSWER = _answer


def _answer(config: dict, request: dict, handlers: dict) -> dict:
    """B25 layer: the upload address is answered before the JSON door can cap its body."""
    path = str(request.get("path", "")).partition("?")[0]
    if path == _B25_UPLOAD_PATH:
        return handle_upload_request(config, request)
    return _B25_PREV_ANSWER(config, request, handlers)


_B25_PREV_MAKE_HANDLER = _make_handler


def _make_handler(config: dict, handlers: dict):
    """B25 layer: on the upload address the socket handler streams the body to disk in chunks,
    instead of reading it into memory under the normal door's cap. All other requests are unchanged."""
    base = _B25_PREV_MAKE_HANDLER(config, handlers)

    class B25UploadHandler(base):
        """Passes uploads to handle_upload_stream chunk by chunk. Inputs: HTTP requests. Outputs: replies."""

        def do_POST(self) -> None:
            """Answer a POST; stream when the path is the upload address. Errors: OSError if the client leaves."""
            if self.path.partition("?")[0] != _B25_UPLOAD_PATH:
                return super()._serve()
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0

            def chunks():
                remaining = length
                while remaining > 0:
                    block = self.rfile.read(min(65536, remaining))
                    if not block:
                        break
                    remaining -= len(block)
                    yield block

            reply = handle_upload_stream(config, dict(self.headers.items()), self.client_address[0], chunks())
            data = reply["body"] if isinstance(reply["body"], bytes) else str(reply["body"]).encode("utf-8")
            self.send_response(reply["http_status"])
            for name, value in reply["headers"].items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.connection.sendall(data)

    return B25UploadHandler


# ---------------------------------------------------------------- B25 job 3: the claim gate behind Ask (apccs #599)
# Existing bytes above are unchanged. gate_check now also runs the claim
# gates last: the result carries "claim_gate", a fixed-table "label" and a
# "display" (exact words first, plain reading under them, marked
# "meaning not checked" until the claim gate opens). When the person
# supplies the claim-gate context (the two AI companies and their side-by-
# side yes), a closed claim gate also closes the Ask gate, so one door
# decides the reading. New ops: keep_answer (saves an opened answer with
# uclrcde_oracle.save_verified_note), split_status, write_work and
# read_locked for the locked/ + work/ split.

_B25C_PREV_WORKSPACE = _workspace


def _b25c_context(data: dict) -> dict:
    """Claim-gate context from a gate_check request. Inputs: the request
    data. Outputs: the context dict for uclrcde_claim_gate.gate_answer."""
    return {"companies": [data.get("company"), data.get("second_company")],
            "company": data.get("company"), "second_company": data.get("second_company"),
            "person_confirmed": data.get("person_confirmed") is True,
            "second_reader_objections": data.get("second_reader_objections") or [],
            "label": data.get("label")}


def _b25c_has_context(data: dict) -> bool:
    return any(data.get(key) not in (None, "", []) for key in
               ("company", "second_company", "person_confirmed", "second_reader_objections", "label"))


def _workspace(config: dict, data: dict) -> dict:
    """B25 job 3 layer: claim gate on gate_check, keep_answer, and the split ops."""
    op = data.get("op")
    if op == "split_status":
        import uclrcde_claim_gate as claim_gate

        return claim_gate.split_status(_b25_workspace_dir(config))
    if op == "write_work":
        import uclrcde_claim_gate as claim_gate

        return claim_gate.write_work(_b25_workspace_dir(config), data["name"], data["text"])
    if op == "read_locked":
        import uclrcde_claim_gate as claim_gate

        found = claim_gate.read_locked(_b25_workspace_dir(config), data["name"])
        return {key: value for key, value in found.items() if key != "data"}
    if op == "keep_answer":
        import uclrcde_claim_gate as claim_gate

        preview = _B25C_PREV_WORKSPACE(config, {**data, "op": "preview"})
        if not preview.get("preview"):
            raise ValueError(preview.get("reason") or preview.get("status") or "Preview the packet first.")
        packet = {"passages": preview["passages"], "package_text": preview["preview"]}
        answers = [data.get("reply") or "", data.get("reply2") or ""]
        return claim_gate.keep_answer(config["db_path"], data["case_id"], packet, answers,
                                      data.get("on_date") or None, _b25c_context(data),
                                      confirmed_by=str(data.get("confirmed_by") or ""))
    if op != "gate_check":
        return _B25C_PREV_WORKSPACE(config, data)
    result = _B25C_PREV_WORKSPACE(config, data)
    import uclrcde_claim_gate as claim_gate

    packet = {"passages": result["passages"]}
    answers = [data.get("reply") or "", data.get("reply2") or ""]
    claim_result = claim_gate.gate_answer(config["db_path"], packet, answers,
                                          data.get("on_date") or None, _b25c_context(data))
    gate = result["gate"]
    gate["claim_gate"] = claim_result
    gate["label"] = claim_result["label"]
    gate["display"] = claim_result["display"]
    gate["meaning_checked"] = claim_result["meaning_checked"]
    if _b25c_has_context(data) and claim_result["status"] == "CLOSED" and gate.get("status") == "OPEN":
        gate["status"] = "CLOSED"
        gate["failed"] = gate.get("failed", []) + claim_result["failed"]
        gate.pop("answer", None)
    return result


# ---------------------------------------------------------------- B25 job 5a: papers, links and search (apccs #601)
# Existing bytes above are unchanged. Rows 10a/10b (passage search in Ask,
# each paper indexed when it is added), 11a/11b (evidence links on a paper,
# amended papers show which version is current), 4c (document card and the
# custody compare on a paper) and 9a/9b (the scanned-page check: blank pages
# are flagged now; weak scan lines wait for a scan reader this app does not
# have, and the result says so).

_B25A_PREV_WORKSPACE = _workspace
_B25A_PREV_UPLOAD_REQUEST = handle_upload_request
_B25A_PREV_UPLOAD_STREAM = handle_upload_stream

_B25A_CARD_TYPES = ["affidavit", "notice_of_hearing", "letter", "notice", "reply", "order",
                    "contract", "invoice", "email", "form", "other"]
_B25A_SCAN_NOTE = ("Weak scan lines are NOT CHECKED: this app has no scan reader yet, so no weak "
                   "line can be flagged from a real scan. Only the pages and lines typed or "
                   "pasted here were checked, and blank pages among them are flagged.")


def _b25a_require_case(config: dict, data: dict) -> str:
    """Inputs: the config and a workspace command. Outputs: the registered case_id.
    Errors: ValueError when the case is not registered."""
    case = data.get("case_id")
    with closing(_open(config["db_path"])) as conn:
        if not _matter_exists(conn, case):
            raise ValueError("Choose a registered matter.")
    return case


def _b25a_index(config: dict, case_id: str, doc_id) -> dict | None:
    """Index one paper's passages for Ask's search (rows 10a/10b).

    Inputs: the config, the case and a document ID (or None). Outputs: the
    index result, or None when there is no document to index. Errors: none;
    a refusal from the indexer is returned, never hidden."""
    if not doc_id:
        return None
    import uclrcde_passages as passages

    try:
        return passages.index_document(config["db_path"], case_id, doc_id)
    except ValueError as error:
        return {"status": "REFUSED", "reason": str(error), "doc_id": doc_id}


def _b25a_doc_case(config: dict, doc_id) -> str | None:
    """Inputs: the config and a document ID. Outputs: the case that owns the
    document, or None. Errors: none."""
    if not isinstance(doc_id, str) or not doc_id:
        return None
    with closing(_open(config["db_path"])) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_documents'").fetchone():
            return None
        row = conn.execute("SELECT case_id FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return row[0] if row else None


def _b25a_card_for(config: dict, case_id: str, doc_id: str, card_fields: dict | None) -> dict:
    """Make sure a document card exists for a paper, creating it from the
    given fields when it does not. Inputs: the config, case, document ID and
    the card fields a person gave (doc_id and matter_id are filled in).
    Outputs: the card result. Errors: ValueError from the card maker."""
    import uclrcde_cards as cards

    card = dict(card_fields or {})
    card.update({"doc_id": doc_id, "matter_id": case_id})
    return cards.create_document_card(config["db_path"], card, _B25A_CARD_TYPES)


def _b25a_paper_version(config: dict, case_id: str, doc_id: str) -> dict:
    """Which version of a paper is current (row 11b). Inputs: the config, the
    case and a document ID. Outputs: {doc_id, card_id, current, replaced_by_doc_id}.
    Errors: none; a paper with no card simply has no version record."""
    out = {"doc_id": doc_id, "card_id": None, "current": True, "replaced_by_doc_id": None}
    with closing(_open(config["db_path"])) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_cards'").fetchone():
            row = conn.execute("SELECT card_id FROM document_cards WHERE doc_id = ? AND matter_id = ?",
                               (doc_id, case_id)).fetchone()
            if row:
                out["card_id"] = row[0]
        if out["card_id"] and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_card_versions'").fetchone():
            row = conn.execute(
                "SELECT replaced_by FROM document_card_versions WHERE card_id = ? AND version_status = 'replaced' "
                "ORDER BY rowid DESC LIMIT 1", (out["card_id"],)).fetchone()
            if row:
                out["current"] = False
                newer = conn.execute("SELECT doc_id FROM document_cards WHERE card_id = ?", (row[0],)).fetchone()
                out["replaced_by_doc_id"] = newer[0] if newer else None
    return out


def _workspace(config: dict, data: dict) -> dict:
    """B25 job 5a layer: passage search, paper links, cards, custody and the
    scanned-page check; papers are indexed as they are added. Every other op
    goes to the previous layer unchanged."""
    op = data.get("op")
    if op in ("add_paper_text", "add_paper_typed"):
        result = _B25A_PREV_WORKSPACE(config, data)
        if isinstance(result, dict) and result.get("doc_id"):
            indexed = _b25a_index(config, data["case_id"], result["doc_id"])
            if indexed is not None:
                result = {**result, "passage_index": indexed}
        return result
    if op not in ("passage_search", "paper_link", "paper_links", "paper_amend",
                  "paper_card", "paper_custody", "paper_scan_check"):
        return _B25A_PREV_WORKSPACE(config, data)
    db = config["db_path"]
    case = _b25a_require_case(config, data)
    if op == "passage_search":
        import uclrcde_passages as passages

        result = passages.search_passages(db, case, data["query"], on_date=data.get("on_date") or None,
                                          limit=data.get("limit", 10))
        # search_passages ranks every indexed passage in the database; the
        # screen must only ever show this case's own papers, so results are
        # scoped to the case here before anything reaches the person.
        result = {**result, "results": [hit for hit in result["results"]
                                         if _b25a_doc_case(config, hit["doc_id"]) == case]}
        return result
    if op == "paper_link":
        import uclrcde_evidence as evidence

        if _b25a_doc_case(config, data.get("to_doc_id")) != case:
            raise ValueError("That paper belongs to another case, so it cannot be linked here.")
        return evidence.create_evidence_map_link(db, {
            "matter_id": case, "from_doc_id": data["from_doc_id"], "to_ref": data["to_doc_id"],
            "link_type": data.get("link_type") or "supports_point",
            "pinpoint": data.get("pinpoint") or "whole document",
            "basis_quote": data["quote"], "page_num": data.get("page_num")})
    if op == "paper_links":
        doc_id = data["doc_id"]
        if _b25a_doc_case(config, doc_id) != case:
            raise ValueError("That paper belongs to another case.")
        links = []
        with closing(_open(db)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_map_links'").fetchone():
                rows = conn.execute(
                    "SELECT id, from_doc_id, to_ref, link_type, pinpoint, basis_quote FROM evidence_map_links "
                    "WHERE matter_id = ? AND (from_doc_id = ? OR to_ref = ?) ORDER BY id",
                    (case, doc_id, doc_id)).fetchall()
                links = [{"link_id": f"LINK-{row[0]}", "from_doc_id": row[1], "to_ref": row[2],
                          "link_type": row[3], "pinpoint": row[4], "basis_quote": row[5]} for row in rows]
        return {"doc_id": doc_id, "links": links, "version": _b25a_paper_version(config, case, doc_id)}
    if op == "paper_amend":
        import uclrcde_evidence as evidence

        for doc_id in (data["new_doc_id"], data["prior_doc_id"]):
            if _b25a_doc_case(config, doc_id) != case:
                raise ValueError("That paper belongs to another case.")
        _b25a_card_for(config, case, data["prior_doc_id"], data.get("prior_card") or data.get("card"))
        _b25a_card_for(config, case, data["new_doc_id"], data.get("new_card") or data.get("card"))
        result = evidence.handle_amended_document_links(
            db, case, "CARD:" + data["new_doc_id"], "CARD:" + data["prior_doc_id"],
            data["initials"], data["confirmed_on"])
        return {**result, "version": _b25a_paper_version(config, case, data["prior_doc_id"]),
                "new_version": _b25a_paper_version(config, case, data["new_doc_id"])}
    if op == "paper_card":
        return _b25a_card_for(config, case, data["doc_id"], data.get("card"))
    if op == "paper_custody":
        import uclrcde_cards as cards

        card = _b25a_card_for(config, case, data["doc_id"], data.get("card"))
        return cards.verify_document_custody(db, card["card_id"], data["candidate_text"])
    import uclrcde_blocks as blocks

    result = blocks.check_scanned_pages(data["pages"], data.get("settings") or {})
    blank = [page["page_index"] for page in data["pages"] if not page.get("lines")]
    return {**result, "blank_pages": blank, "scan_reader": "NOT CHECKED", "scan_note": _B25A_SCAN_NOTE}


def _b25a_index_reply(config: dict, reply: dict) -> dict:
    """Add the passage-index result to an upload reply (rows 10a/10b: a paper
    is indexed when it is added, whichever door it came through)."""
    body = reply.get("body")
    if reply.get("http_status") != 200 or not isinstance(body, (str, bytes)):
        return reply
    try:
        result = json.loads(body)
    except ValueError:
        return reply
    if not isinstance(result, dict) or not result.get("doc_id"):
        return reply
    with closing(_open(config["db_path"])) as conn:
        row = conn.execute("SELECT case_id FROM source_documents WHERE doc_id = ?", (result["doc_id"],)).fetchone()
    if row is None:
        return reply
    indexed = _b25a_index(config, row[0], result["doc_id"])
    if indexed is not None:
        result["passage_index"] = indexed
    encoded = json.dumps(result)
    return {**reply, "body": encoded.encode("utf-8") if isinstance(body, bytes) else encoded}


def handle_upload_request(config: dict, request: dict) -> dict:
    """B25 job 5a layer: an uploaded paper is indexed when it is added."""
    return _b25a_index_reply(config, _B25A_PREV_UPLOAD_REQUEST(config, request))


def handle_upload_stream(config: dict, headers: dict, client_ip: str, chunks) -> dict:
    """B25 job 5a layer: a streamed upload is indexed when it is added."""
    return _b25a_index_reply(config, _B25A_PREV_UPLOAD_STREAM(config, headers, client_ip, chunks))


# ---------------------------------------------------------------- B25 job 5b: the rest of the table (apccs #601)
# Existing bytes above are unchanged. Rows: 13d (BC law currency on a law),
# 2a (deadline rules in Tools, NOT CHECKED until a lawyer's signature is
# recorded), 16a (fact conflicts in Prepare, behind the front check the
# issue's warning demands), 20b/20c (privacy, release and redaction before
# "Copy for manual sending"), 22a (the case spine timeline), 23c ("Load a
# court route"), 24b ("Test my backup" — the check is wired; its one-tap
# button goes live with job 6), 1b (the case owner record and the read-only
# view gate), and the shipped BC court-day table, loaded the first time the
# app starts.

import re as _b25b_re
from datetime import date as _b25b_date
from datetime import datetime as _b25b_datetime
from datetime import timezone as _b25b_timezone

_B25B_PREV_WORKSPACE = _workspace
_B25B_PREV_APP_ACTION = _app_action
_B25B_PREV_HANDLE = handle_legal_request
_B25B_PREV_SERVER = run_legal_server
_B25B_LOADED_COURT_DAYS: set = set()
_B25B_MARKS = ("explained", "disputed", "misread", "still_open")
_B25B_READ_ROLES = ("OWNER", "EDITOR", "READER")
_B25B_WRITE_ROLES = ("OWNER", "EDITOR")


def _b25b_now() -> str:
    """Outputs: the current UTC time as ISO text with an offset. Errors: none."""
    return _b25b_datetime.now(_b25b_timezone.utc).isoformat(timespec="seconds")


def _b25b_load_bc_court_days(db_path: str) -> dict:
    """Load the shipped BC court-day table once (issue #601: nothing loaded
    it). Inputs: the database path. Outputs: the record result, or
    ALREADY_LOADED when this process already loaded it for this database.
    Errors: none; a refusal is reported, never hidden."""
    import uclrcde_court_days as court_days

    if db_path in _B25B_LOADED_COURT_DAYS:
        with closing(_open(db_path)) as conn:
            row = conn.execute("SELECT COUNT(*) FROM cd_court_days WHERE jurisdiction = 'BC'").fetchone()
        return {"status": "ALREADY_LOADED", "rows": row[0] if row else 0}
    _B25B_LOADED_COURT_DAYS.add(db_path)
    try:
        with closing(_open(db_path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cd_court_days'").fetchone():
                row = conn.execute("SELECT COUNT(*) FROM cd_court_days WHERE jurisdiction = 'BC'").fetchone()
                if row and row[0]:
                    return {"status": "ALREADY_RECORDED", "rows": row[0]}
        result = court_days.record_court_days(db_path, "BC", list(court_days.BC_COURT_DAY_ROWS),
                                               court_days.BC_COURT_DAY_CHECK)
        return {"status": result["status"], "rows": len(court_days.BC_COURT_DAY_ROWS)}
    except Exception as error:  # the loader must never stop the app from answering
        return {"status": "REFUSED", "reason": str(error)}


def _b25b_roles(db_path: str, case_id: str) -> dict:
    """Inputs: the database and a case. Outputs: {person: role} from the
    owner record (row 1b), or {} when no role was ever recorded. Errors: none."""
    with closing(_open(db_path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dm_case_roles'").fetchone():
            return {}
        roles = {}
        for person, role in conn.execute(
                "SELECT person, role FROM dm_case_roles WHERE case_id = ? ORDER BY row_id", (case_id,)):
            roles[person] = role
    return roles


def _b25b_gate(db_path: str, case_id: str, data: dict, write: bool = False) -> None:
    """The read-only view gate (row 1b): once a case has an owner record,
    every door wired here asks that table before showing anything. A case
    with no recorded roles yet is not gated. Inputs: the database, the case,
    the command (its "person" names who is asking) and whether the door
    changes anything. Outputs: none. Errors: ValueError when the person has
    no role that allows the door."""
    roles = _b25b_roles(db_path, case_id)
    if not roles:
        return
    person = data.get("person")
    role = roles.get(person) if isinstance(person, str) else None
    if role not in _B25B_READ_ROLES:
        raise ValueError("This case has an owner record. Say who you are (person) with a role "
                         "on this case before anything is shown.")
    if write and role not in _B25B_WRITE_ROLES:
        raise ValueError(f"{person} may look at this case but not change it (role {role}).")


def _b25b_ensure_conflicts(db_path: str) -> None:
    """Make the conflict-marks table (row 16a) if it is missing. Errors: none."""
    with closing(_open(db_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS b25_conflicts (conflict_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, "
            "intake_id INTEGER NOT NULL, fact_id INTEGER NOT NULL, other_fact_id INTEGER NOT NULL, "
            "kind TEXT NOT NULL, mark TEXT, marked_by TEXT, marked_at TEXT)")


def _b25b_tokens(text: str) -> tuple:
    """Split a fact's words from its dates and numbers (the issue's warning).
    Inputs: the fact text. Outputs: (words with dates/numbers blanked out,
    the dates found, the numbers found). Errors: none."""
    dates = _b25b_re.findall(r"\d{4}-\d{2}-\d{2}", text)
    rest = _b25b_re.sub(r"\d{4}-\d{2}-\d{2}", " <date> ", text.lower())
    numbers = _b25b_re.findall(r"\$?\d[\d,]*(?:\.\d+)?", rest)
    words = _b25b_re.sub(r"\$?\d[\d,]*(?:\.\d+)?", " <num> ", rest)
    words = " ".join(_b25b_re.sub(r"[^a-z0-9<>]+", " ", words).split())
    return words, dates, numbers


def _b25b_front_check(new_text: str, other_text: str) -> str | None:
    """The check in front of the contradiction finder (issue #601 warning):
    the same words with a different date, number or amount is a CONFLICT,
    never a REPEAT. Inputs: two fact texts. Outputs: "CONFLICT" or None.
    Errors: none."""
    import difflib

    new_words, new_dates, new_numbers = _b25b_tokens(new_text)
    old_words, old_dates, old_numbers = _b25b_tokens(other_text)
    if new_dates == old_dates and new_numbers == old_numbers:
        return None
    if new_words == old_words or difflib.SequenceMatcher(None, new_words, old_words).ratio() >= 0.9:
        return "CONFLICT"
    return None


def _b25b_fact_view(db_path: str, fact_id: int) -> dict:
    """Inputs: the database and a fact ID. Outputs: the fact's text and
    source, for showing both sides of a conflict. Errors: none."""
    with closing(_open(db_path)) as conn:
        row = conn.execute("SELECT text, event_date, source_ref FROM intake_facts WHERE fact_id = ?",
                           (fact_id,)).fetchone()
    if row is None:
        return {"fact_id": fact_id, "text": None, "event_date": None, "source_ref": None}
    return {"fact_id": fact_id, "text": row[0], "event_date": row[1], "source_ref": row[2]}


def _b25b_conflict_rows(db_path: str, case_id: str, intake_id=None) -> list:
    """Inputs: the database, a case and an optional intake. Outputs: every
    recorded conflict of the case with both sides shown. Errors: none."""
    _b25b_ensure_conflicts(db_path)
    with closing(_open(db_path)) as conn:
        if intake_id is None:
            rows = conn.execute(
                "SELECT conflict_id, intake_id, fact_id, other_fact_id, kind, mark, marked_by "
                "FROM b25_conflicts WHERE case_id = ? ORDER BY conflict_id", (case_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT conflict_id, intake_id, fact_id, other_fact_id, kind, mark, marked_by "
                "FROM b25_conflicts WHERE case_id = ? AND intake_id = ? ORDER BY conflict_id",
                (case_id, intake_id)).fetchall()
    return [{"conflict_id": row[0], "intake_id": row[1], "kind": row[4],
             "mark": row[5], "marked_by": row[6],
             "side_a": _b25b_fact_view(db_path, row[2]), "side_b": _b25b_fact_view(db_path, row[3])}
            for row in rows]


def _b25b_open_conflict(db_path: str, case_id: str) -> bool:
    """Inputs: the database and a case. Outputs: True when a conflict exists
    that nobody has marked yet — "Ready to ask" stays off while one does.
    Errors: none."""
    _b25b_ensure_conflicts(db_path)
    with closing(_open(db_path)) as conn:
        row = conn.execute("SELECT 1 FROM b25_conflicts WHERE case_id = ? AND mark IS NULL LIMIT 1",
                           (case_id,)).fetchone()
    return row is not None


def _workspace(config: dict, data: dict) -> dict:
    """B25 job 5b layer: currency, deadline rules, conflicts, privacy, the
    spine, court routes, the backup check and the owner gate. Every other
    op goes to the previous layer unchanged, except that Prepare's ready
    flag also answers to unmarked conflicts and, once a case has an owner
    record, to the view gate."""
    op = data.get("op")
    db = config["db_path"]
    if op in ("collect", "prepare"):
        case = _b25a_require_case(config, data)
        _b25b_gate(db, case, data)
        result = _B25B_PREV_WORKSPACE(config, data)
        if isinstance(result, dict) and result.get("ready") and _b25b_open_conflict(db, case):
            result = {**result, "ready": False,
                      "reason": "A fact conflict has not been looked at yet. Mark each conflict "
                                "explained, disputed, misread or still open in Prepare first."}
        return result
    if op not in ("startup_check", "law_currency", "deadline_rule_record", "deadline_rule_sign",
                  "deadline_rules", "conflict_start", "conflict_add_fact", "conflict_list",
                  "conflict_mark", "privacy_check", "privacy_release", "privacy_redact",
                  "spine_add_thread", "spine_add_row", "spine_thread", "spine_summary_check",
                  "route_load", "route_service_proof", "backup_record", "backup_test",
                  "case_owner", "case_grant", "case_view"):
        return _B25B_PREV_WORKSPACE(config, data)
    if op == "startup_check":
        return _b25b_load_bc_court_days(db)
    if op in ("deadline_rule_record", "deadline_rule_sign", "deadline_rules",
              "backup_record", "backup_test"):
        case = None
    else:
        case = _b25a_require_case(config, data)
    if op == "law_currency":
        import uclrcde_oracle as oracle

        if _b25a_doc_case(config, data.get("doc_id")) != case:
            raise ValueError("That law belongs to another case.")
        found = oracle.latest_bc_law_currency(db, data["doc_id"])
        if found is None:
            return {"status": "NOT_RECORDED", "doc_id": data["doc_id"],
                    "line": "No currency check has been recorded for this law yet."}
        checked_on = None
        with closing(_open(db)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bc_law_currency'").fetchone():
                row = conn.execute(
                    "SELECT recorded_at FROM bc_law_currency WHERE doc_id = ? AND current_to = ? "
                    "ORDER BY recorded_at DESC LIMIT 1", (data["doc_id"], found["current_to"])).fetchone()
                checked_on = row[0][:10] if row else None
        today = data.get("today") or _b25b_date.today().isoformat()
        days_ago = None
        if checked_on:
            days_ago = (_b25b_date.fromisoformat(today) - _b25b_date.fromisoformat(checked_on)).days
        return {"status": "OK", "doc_id": data["doc_id"], "current_to": found["current_to"],
                "source_url": found["source_url"], "checked_on": checked_on, "days_since_checked": days_ago,
                "line": f"Current to {found['current_to']}, checked on {checked_on} "
                        f"({days_ago} days ago)." if checked_on else
                        f"Current to {found['current_to']}; when it was checked is NOT RECORDED."}
    if op == "deadline_rule_record":
        import uclrcde_law_math as law_math

        return law_math.record_deadline_rule(db, data["entry"], data["written_by"])
    if op == "deadline_rule_sign":
        import uclrcde_law_math as law_math

        return law_math.sign_deadline_rule(db, data["deadline_id"], data["version"],
                                           data["signed_by"], data["signed_on"])
    if op == "deadline_rules":
        rules = []
        with closing(_open(db)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deadline_rules'").fetchone():
                signed = {}
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lc1_signatures'").fetchone():
                    signed = {(row[0], row[1]): (row[2], row[3]) for row in conn.execute(
                        "SELECT item_id, version, signed_by, signed_on FROM lc1_signatures "
                        "WHERE item_type = 'deadline'")}
                rules = [{"deadline_id": row[0], "version": row[1], "rule_citation": row[2],
                          "status": "SIGNED" if (row[0], row[1]) in signed else "NOT CHECKED",
                          "signed_by": signed.get((row[0], row[1]), (None, None))[0],
                          "signed_on": signed.get((row[0], row[1]), (None, None))[1]}
                         for row in conn.execute(
                             "SELECT deadline_id, version, rule_citation FROM deadline_rules "
                             "ORDER BY deadline_id, version")]
        return {"rules": rules}
    if op == "conflict_start":
        import uclrcde_oracle_engine as engine

        _b25b_gate(db, case, data, write=True)
        return engine.start_fact_intake(db, case, data["questions"])
    if op == "conflict_add_fact":
        import uclrcde_oracle_engine as engine

        _b25b_gate(db, case, data, write=True)
        _b25b_ensure_conflicts(db)
        intake_id = data["intake_id"]
        with closing(_open(db)) as conn:
            owner = conn.execute("SELECT case_id FROM intake_sessions WHERE intake_id = ?",
                                 (intake_id,)).fetchone()
        if owner is None or owner[0] != case:
            raise ValueError("That intake belongs to another case.")
        result = engine.add_intake_fact(db, intake_id, data["fact"])
        new_id = result["fact_id"]
        with closing(_open(db)) as conn:
            earlier = conn.execute(
                "SELECT fact_id, text FROM intake_facts WHERE intake_id = ? AND fact_id < ? ORDER BY fact_id",
                (intake_id, new_id)).fetchall()
            new_text = conn.execute("SELECT text FROM intake_facts WHERE fact_id = ?", (new_id,)).fetchone()[0]
        engine_kinds = {flag["other_fact_id"]: flag["kind"] for flag in result.get("flags", [])}
        flags = []
        with closing(_open(db)) as conn, conn:
            for other_id, other_text in earlier:
                kind = _b25b_front_check(new_text, other_text) or engine_kinds.get(other_id)
                if kind is None or kind == "REPEAT":
                    if kind == "REPEAT":
                        flags.append({"kind": "REPEAT", "other_fact_id": other_id, "conflict_id": None})
                    continue
                cursor = conn.execute(
                    "INSERT INTO b25_conflicts (case_id, intake_id, fact_id, other_fact_id, kind) "
                    "VALUES (?, ?, ?, ?, ?)", (case, intake_id, new_id, other_id, kind))
                flags.append({"kind": kind, "other_fact_id": other_id, "conflict_id": cursor.lastrowid})
        return {"fact_id": new_id, "flags": flags,
                "conflicts": [row for row in _b25b_conflict_rows(db, case, intake_id)
                              if row["side_a"]["fact_id"] == new_id]}
    if op == "conflict_list":
        _b25b_gate(db, case, data)
        return {"conflicts": _b25b_conflict_rows(db, case, data["intake_id"])}
    if op == "conflict_mark":
        _b25b_gate(db, case, data, write=True)
        mark = data.get("mark")
        if mark not in _B25B_MARKS:
            raise ValueError("Mark the conflict explained, disputed, misread or still_open.")
        _b25b_ensure_conflicts(db)
        with closing(_open(db)) as conn, conn:
            changed = conn.execute(
                "UPDATE b25_conflicts SET mark = ?, marked_by = ?, marked_at = ? "
                "WHERE conflict_id = ? AND case_id = ?",
                (mark, str(data.get("marked_by") or "person"), _b25b_now(), data["conflict_id"], case)).rowcount
        if not changed:
            raise ValueError("No conflict with that ID in this case.")
        return {"conflict_id": data["conflict_id"], "mark": mark,
                "note": "Marked by a person. The two facts were not merged and no winner was picked."}
    if op in ("privacy_check", "privacy_release", "privacy_redact"):
        import uclrcde_privacy as privacy

        settings = privacy.load_privacy_settings(data.get("settings_json") or "{}")
        if op == "privacy_redact":
            _b25b_gate(db, case, data)
            return privacy.build_redacted_copy(data["text"], settings, data.get("keep_kinds") or [])
        if op == "privacy_check":
            _b25b_gate(db, case, data, write=True)
            found = privacy.find_personal_information(data["text"], settings)
            recorded = privacy.record_release_request(
                db, case, {"what": data.get("what") or "Ask packet", "destination": "manual sending",
                           "text": data["text"]}, settings, data.get("at") or _b25b_now())
            return {**recorded, "findings": found["findings"]}
        _b25b_gate(db, case, data, write=True)
        return privacy.decide_release(
            db, data["request_id"],
            {"decision": "RELEASE", "reviewed_by": data["reviewed_by"],
             "accept_findings": bool(data.get("accept_findings")), "at": data.get("at") or _b25b_now()},
            data["text"])
    if op in ("spine_add_thread", "spine_add_row", "spine_thread", "spine_summary_check"):
        import uclrcde_case_spine as spine

        if op == "spine_add_thread":
            _b25b_gate(db, case, data, write=True)
            return spine.add_thread(db, case, data["thread_id"], data["kind"], data["title"])
        if op == "spine_add_row":
            _b25b_gate(db, case, data, write=True)
            return spine.add_timeline_row(db, case, data["row"])
        if op == "spine_thread":
            _b25b_gate(db, case, data)
            view = spine.thread_view(db, case, data["thread_id"])
            with closing(_open(db)) as conn:
                rows = conn.execute(
                    "SELECT row_id, verbatim_quote, source_ref FROM spine_rows WHERE case_id = ?",
                    (case,)).fetchall()
            quotes = {row[0]: {"verbatim_quote": row[1], "source_ref": row[2]} for row in rows}
            view = {**view, "rows": [{**row, **quotes.get(row["row_id"], {})} for row in view["rows"]]}
            return view
        _b25b_gate(db, case, data)
        return spine.check_spine_summary(db, case, data["summary"])
    if op == "route_load":
        import uclrcde_procedure as procedure
        import uclrcde_ui_route as route
        import uclrcde_law_math as law_math

        _b25b_gate(db, case, data, write=True)
        loaded_map = procedure.record_procedure_map(db, data["map_json"])
        notes = route.record_route_notes(db, data["notes_json"]) if data.get("notes_json") else None
        deadlines = [law_math.record_deadline_rule(db, item["entry"], item["written_by"])
                     for item in data.get("deadline_rules") or []]
        return {"status": "NOT CHECKED", "map": loaded_map, "notes": notes, "deadline_rules": deadlines,
                "line": "Loaded. The steps, notes, forms and deadline rules are all NOT CHECKED "
                        "until a lawyer signs them."}
    if op == "route_service_proof":
        import uclrcde_ui_route as route

        _b25b_gate(db, case, data, write=True)
        return route.record_service_proof(db, case, data["map_id"], data["proof"],
                                          data.get("at") or _b25b_now())
    if op in ("backup_record", "backup_test"):
        import uclrcde_backup as backup

        settings = backup.load_backup_settings(data["settings_json"])
        if op == "backup_record":
            return backup.record_folder_fingerprints(db, data["place"], data["folder"], settings,
                                                     data.get("at") or _b25b_now())
        result = backup.check_backup_copy(db, data["manifest_id"], data["place"], data["copy_folder"],
                                          settings, data.get("at") or _b25b_now())
        return {**result, "button_live": False,
                "button_note": "The one-tap 'Test my backup' button goes live with job 6. "
                               "The check itself is wired and just ran."}
    if op in ("case_owner", "case_grant"):
        import uclrcde_database as database

        return database.record_case_role(db, {"case_id": case, "person": data["person"],
                                              "role": "OWNER" if op == "case_owner" else data["role"],
                                              "granted_by": data.get("granted_by") or data["person"],
                                              "at": data.get("at") or _b25b_now()})
    import uclrcde_database as database

    _b25b_gate(db, case, data)
    return database.run_read_only_view(db, case, data["person"], data["query"],
                                       data.get("at") or _b25b_now())


def _app_action(config: dict, method: str, action: str, query: dict, body: dict | None) -> dict:
    """B25 job 5b layer: a new case may name its owner in the same request
    (owner_person / owner_at ride along and are taken out before the
    previous layer's exact-keys check); the owner is recorded when the case
    starts (row 1b). Every other action is unchanged."""
    if action != "cases/new" or not isinstance(body, dict) or "owner_person" not in body:
        return _B25B_PREV_APP_ACTION(config, method, action, query, body)
    body = dict(body)
    owner = body.pop("owner_person")
    at = body.pop("owner_at", None) or _b25b_now()
    reply = _B25B_PREV_APP_ACTION(config, method, action, query, body)
    if reply.get("http_status") != 200 or not isinstance(owner, str) or not owner.strip():
        return reply
    try:
        result = json.loads(reply["body"])
        import uclrcde_database as database

        recorded = database.record_case_role(
            config["db_path"], {"case_id": result["matter_id"], "person": owner.strip(),
                                "role": "OWNER", "granted_by": owner.strip(), "at": at})
        result = {**result, "owner": recorded}
    except (ValueError, KeyError) as error:
        result = {**result, "owner": {"status": "REFUSED", "reason": str(error)}}
    encoded = json.dumps(result)
    body_out = reply["body"]
    return {**reply, "body": encoded.encode("utf-8") if isinstance(body_out, bytes) else encoded}


def handle_legal_request(config: dict, request: dict, handlers: dict | None = None) -> dict:
    """B25 job 5b layer: the first request the app answers loads the shipped
    BC court-day table for its database. Everything else is unchanged."""
    if isinstance(config, dict) and config.get("db_path"):
        _b25b_load_bc_court_days(config["db_path"])
    return _B25B_PREV_HANDLE(config, request, handlers)


def run_legal_server(config: dict, host: str = "127.0.0.1", port: int = 8530,
                     ready_event=None) -> None:
    """B25 job 5b layer: starting the app loads the shipped BC court-day
    table first. Everything else is unchanged."""
    if isinstance(config, dict) and config.get("db_path"):
        _b25b_load_bc_court_days(config["db_path"])
    return _B25B_PREV_SERVER(config, host, port, ready_event)
# ---------------------------------------------------------------------------
# B22 backup status (apccs #594): the workspace can ask for the backup
# state so a failed restore test or a stale backup (none in 7 days) shows
# as a warning in the app. Reads only; never starts or stops anything.
# ---------------------------------------------------------------------------

_B25_BACKUP_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    if isinstance(data, dict) and data.get("op") == "backup_status":
        import uclrcde_syncthing as _sync
        from datetime import date as _date
        from pathlib import Path as _Path
        workspace = _Path(config["db_path"]).resolve().parent
        status = {"stale": _sync.stale_warning(workspace, _date.today().isoformat()),
                  "shared_folder_problems": _sync.audit_shared_folder(workspace),
                  "manifest_entries": len(_sync.read_manifest(workspace))}
        status["warning"] = bool(status["stale"]["stale"] or status["shared_folder_problems"])
        return status
    return _B25_BACKUP_PREV_WORKSPACE(config, data)


# ---------------------------------------------------------------- B25 job 6: the passphrase screen and the vault (apccs #602, steps 6, 8, 9)
# Existing bytes above are unchanged. When the case database is a SQLCipher
# vault and this process does not hold its passphrase, the app serves only
# the passphrase page (ui/vault.html + ui/vault.js) and the vault ops below;
# every other request is refused as locked. The passphrase is held in memory
# only (uclrcde_core.remember_vault_passphrase), never written anywhere.
# Backup answers say exactly how far the backup got: saved, read back, or
# restore tested — never one word for all three (step 8).

PAGE_FILES = (*PAGE_FILES, "vault.html", "vault.js")

_B25V_PREV_HANDLE = handle_legal_request
_VAULT_OPS = ("vault_status", "vault_unlock", "vault_lock", "vault_backup")


def _b25_vault_state(config: dict) -> dict:
    """Inputs: the config. Outputs: {encrypted, unlocked, practice_mode} for the workspace database."""
    db = config["db_path"]
    encrypted = core.is_encrypted_db_file(db)
    unlocked = (not encrypted) or core.vault_passphrase_remembered(db)
    practice = True
    if encrypted and unlocked:
        try:
            import uclrcde_start_corrected as start_corrected

            practice = start_corrected.practice_notice_for(db) == "Practice mode: use made-up details only."
        except Exception:
            practice = True
    return {"encrypted": encrypted, "unlocked": unlocked, "practice_mode": practice}


def _b25_vault_workspace(config: dict, data: dict):
    """Run one vault op, or return None when the op is not a vault op.

    Inputs: the config and the workspace data. Outputs: a result dict for
    vault_status / vault_unlock / vault_lock / vault_backup, else None.
    Errors: ValueError in plain words (a wrong passphrase opens nothing)."""
    if not isinstance(data, dict) or data.get("op") not in _VAULT_OPS:
        return None
    db = config["db_path"]
    op = data["op"]
    if op == "vault_status":
        return {"status": "OK", **_b25_vault_state(config)}
    if op == "vault_lock":
        core.forget_vault_passphrase(db)
        return {"status": "LOCKED", **_b25_vault_state(config)}
    if op == "vault_unlock":
        passphrase = data.get("passphrase")
        if not core.is_encrypted_db_file(db):
            return {"status": "PLAIN", "encrypted": False, "unlocked": True,
                    "line": "This case database is not encrypted yet, so no passphrase is needed."}
        conn = core.open_uclrcde_db(db, passphrase=passphrase)
        conn.close()
        return {"status": "OPEN", **_b25_vault_state(config),
                "line": "The encrypted case database is open."}
    # vault_backup: say exactly how far it got (saved / read back / restore tested).
    if not core.is_encrypted_db_file(db):
        raise ValueError("Backups are encrypted copies only: this case database is not encrypted yet.")
    passphrase = core._B25_VAULT_PASSPHRASES.get(core._b25_db_key(db))
    if passphrase is None:
        raise ValueError("Type the passphrase first: the vault is locked, so no backup was made.")
    import uclrcde_syncthing as syncthing

    workspace = Path(str(config["db_path"])).resolve().parent
    result = syncthing.publish_snapshot(db, passphrase, workspace, at=_now_stamp_full())
    if result.get("status") == "PUBLISHED":
        return {"status": "PUBLISHED", "saved": True, "read_back": True, "restore_tested": True,
                "shared": True, "snapshot": result.get("snapshot"),
                "line": "Saved, read back and restore tested: the snapshot passed its restore test "
                        "and is in the shared backup folder."}
    if result.get("status") == "RESTORE_FAILED":
        return {"status": "RESTORE_FAILED", "saved": False, "read_back": True, "restore_tested": True,
                "shared": False,
                "line": "The snapshot was made and read back, and its restore test FAILED, so it was "
                        "never sent anywhere. The last good snapshot is still your current backup."}
    return {"status": result.get("status", "SNAPSHOT_FAILED"), "saved": False, "read_back": False,
            "restore_tested": False, "shared": False,
            "line": "No backup was saved: " + str(result.get("reason") or "the snapshot could not be made.")}


def _now_stamp_full() -> str:
    """Outputs: the current UTC time as an ISO string for a snapshot stamp. Errors: none."""
    from datetime import datetime as _dt, timezone as _tz

    return _dt.now(_tz.utc).replace(microsecond=0).isoformat()


_B25_VAULT_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B25 job 6 layer: the vault ops; every other op goes to the previous layer unchanged."""
    result = _b25_vault_workspace(config, data)
    if result is not None:
        return result
    return _B25_VAULT_PREV_WORKSPACE(config, data)


def _b25_locked_reply(config: dict, request: dict, handlers: dict | None):
    """Answer one request while the vault is locked, or return None to pass it on.

    Only the passphrase page, its script, and the vault ops are answered;
    everything else gets a 423 saying the case database is locked."""
    if request.get("client_ip") != "127.0.0.1":
        return None  # the previous layer refuses non-local requests itself
    headers = _plain(request.get("headers"))
    if headers.get("host") not in (f"127.0.0.1:{config['port']}", f"localhost:{config['port']}"):
        return None  # the previous layer refuses a foreign Host header itself
    path = str(request.get("path", "")).partition("?")[0]
    method = str(request.get("method", "")).upper()
    if method == "GET" and path in ("/", "/vault.html"):
        return _serve_file(config, "vault.html", handlers or {})
    if method == "GET" and path == "/vault.js":
        return _serve_file(config, "vault.js", handlers or {})
    if method == "POST" and path == "/api/legal/app/workspace":
        # The vault ops are answered here, not passed on: the previous
        # handler layer opens the database (its court-day load) before it
        # answers anything, which is exactly what a locked vault refuses.
        # The same local-server checks that layer applies are applied here.
        headers = _plain(request.get("headers"))
        origin = headers.get("origin")
        if origin is not None and origin not in (f"http://127.0.0.1:{config['port']}", f"http://localhost:{config['port']}"):
            return _refused(403, "the Origin header is not this server's own address")
        if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _refused(415, "a POST must be application/json")
        raw = _body_bytes(request.get("body"))
        if len(raw) > MAX_BODY_BYTES:
            return _refused(413, "the body is over 65,536 bytes")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if isinstance(body, dict) and body.get("op") in _VAULT_OPS:
            try:
                return _json_reply(200, {**_workspace(config, body), "notice": core.LEGAL_INFORMATION_NOTICE})
            except (ValueError, TypeError, KeyError, StopIteration, AttributeError) as error:
                return _json_reply(400, {"reason": str(error) or "Invalid workspace request.",
                                         "notice": core.LEGAL_INFORMATION_NOTICE})
    return _json_reply(423, {"status": "LOCKED",
                             "reason": "This case database is encrypted. Type its passphrase to open it.",
                             "notice": core.LEGAL_INFORMATION_NOTICE})


_B25V_PREV_SERVER = run_legal_server


def run_legal_server(config: dict, host: str = "127.0.0.1", port: int = 8530,
                     ready_event=None) -> None:
    """B25 job 6 layer: starting the app with a locked vault must still
    serve the passphrase screen. The previous layer's start-up court-day
    load cannot open a locked vault (and its already-loaded branch would
    raise), so for an encrypted database the loaded mark is cleared first:
    the loader's guarded first try then reports the refusal and the server
    starts; _b25_ensure_court_days loads for real after the unlock."""
    if isinstance(config, dict) and config.get("db_path") and core.is_encrypted_db_file(config["db_path"]):
        _B25B_LOADED_COURT_DAYS.discard(config["db_path"])
    return _B25V_PREV_SERVER(config, host, port, ready_event)


def _b25_ensure_court_days(db) -> None:
    """Make sure the job-5b court-day load really ran for an unlocked vault.

    While the vault was locked, that loader's first try failed quietly but
    still marked the database loaded, so its later branch would raise on the
    missing table instead of loading. When the table is absent, un-mark and
    load again. Inputs: the database path. Outputs: none. Errors: none."""
    try:
        with closing(_open(db)) as conn:
            found = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cd_court_days'").fetchone()
        if not found:
            _B25B_LOADED_COURT_DAYS.discard(db)
            _b25b_load_bc_court_days(db)
    except Exception:
        pass


def handle_legal_request(config: dict, request: dict, handlers: dict | None = None) -> dict:
    """B25 job 6 layer: an encrypted case database that this process has not
    unlocked serves only the passphrase screen; everything else is unchanged."""
    if isinstance(config, dict) and config.get("db_path"):
        db = config["db_path"]
        if core.is_encrypted_db_file(db) and not core.vault_passphrase_remembered(db):
            problem = _config_problem(config)
            if not problem and isinstance(request, dict) and isinstance(request.get("path"), str):
                reply = _b25_locked_reply(config, request, handlers)
                if reply is not None:
                    return reply
            return _json_reply(423, {"status": "LOCKED",
                                     "reason": "This case database is encrypted. Type its passphrase to open it.",
                                     "notice": core.LEGAL_INFORMATION_NOTICE})
        if core.is_encrypted_db_file(db):
            _b25_ensure_court_days(db)
    return _B25V_PREV_HANDLE(config, request, handlers)



# ---------------------------------------------------------------- B25 job 9: the teacher (apccs #605)
# Existing bytes above are unchanged. Two new ops on the same screen:
# teacher_open checks a sealed lesson (T1–T8) and returns its steps, or
# the failures with no steps at all; teacher_page returns the phone-size
# lesson page fragment. Every other op goes to the previous layer.

_B25J9_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B25 job 9 layer: teacher ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("teacher_open", "teacher_page"):
        return _B25J9_PREV_WORKSPACE(config, data)
    import datetime

    import uclrcde_teacher as teacher

    lesson = teacher.load_lesson(config["db_path"], data["lesson_doc_id"])
    opened = teacher.open_lesson(
        config["db_path"], data["case_id"], lesson,
        today=data.get("today") or datetime.date.today().isoformat(),
        level=data.get("level") or "beginner")
    if op == "teacher_open":
        return opened
    return {"html": teacher.lesson_page_html(opened),
            "status": opened["status"], "lawyer_status": opened["lawyer_status"]}


# ---------------------------------------------------------------- B26 job 1b: the map (apccs #606)
# Existing bytes above are unchanged. Three new ops: map_open returns the
# twelve-stop case map built from the library; map_page returns it as one
# phone-size page; map_check ticks one stop's "Check it yourself" with a
# date. Every other op goes to the previous layer.

_B26J1B_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 1b layer: map ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("map_open", "map_page", "map_check"):
        return _B26J1B_PREV_WORKSPACE(config, data)
    import datetime

    import uclrcde_map as cmap

    if op == "map_check":
        cmap.record_self_check(
            config["db_path"], data["case_id"], data["stop_id"],
            data.get("checked_on") or datetime.date.today().isoformat())
    model = cmap.build_case_map(config["db_path"], data["case_id"])
    if op == "map_page":
        return {"html": cmap.map_page_html(model),
                "stops_without_rule": model["stops_without_rule"]}
    return model


# ---------------------------------------------------------------- B26 job 1c: the first real route (apccs #606)
# Existing bytes above are unchanged. Two new ops: route_load loads the
# BC Provincial Court family route into the case (locked rule extracts,
# procedure map, route notes, the Form 6 template and the deadline
# rules, all NOT CHECKED); route_intake takes the five plain questions
# and returns the person's ordered place on the map. Every other op goes
# to the previous layer.

_B26J1C_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 1c layer: route ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("first_route_load", "route_intake"):
        return _B26J1C_PREV_WORKSPACE(config, data)
    import uclrcde_route as route

    if op == "route_intake":
        return route.route_intake(data.get("answers") or {})
    return route.load_route(config["db_path"], data["case_id"])


# ---------------------------------------------------------------- B26 job 2a: the home page ask box (apccs #607)
# Existing bytes above are unchanged. New ops: home_ask (a question in
# everyday words -> the top three rules, a plain refusal, or an honest
# no-match), home_load_list (load the plain-word list as uncertified),
# home_glossary (the court-word list), home_whos_who, home_unanswered
# (questions that found nothing, kept on the phone) and home_feedback
# (those questions with private details left out). Every other op goes
# to the previous layer unchanged.

_B26J2_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 2a layer: home page ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("home_ask", "home_load_list", "home_glossary", "home_whos_who",
                  "home_unanswered", "home_feedback"):
        return _B26J2_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    if op == "home_glossary":
        return home.glossary()
    if op == "home_whos_who":
        return home.whos_who()
    if op == "home_load_list":
        return home.load_plain_word_list(config["db_path"], data["case_id"])
    if op == "home_ask":
        return home.ask_in_your_own_words(config["db_path"], data["case_id"], data["question"])
    if op == "home_unanswered":
        return home.unanswered_questions(config["db_path"], data["case_id"])
    return home.feedback_payload(config["db_path"], data["case_id"])


# ---------------------------------------------------------------- B26 job 2b: the rest of the home page (apccs #607)
# Existing bytes above are unchanged. New ops: home_overview (you are
# here), home_cases, home_close, home_reopen, home_restart (the one
# file that restarts the case), home_chat_check (the chat-length
# warning and the fresh packet), home_branch_start, home_branch_finish
# and home_findings (research branches). Every other op goes to the
# previous layer unchanged.

_B26J2B_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 2b layer: the rest of the home page; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("home_overview", "home_cases", "home_close", "home_reopen",
                  "home_restart", "home_chat_check", "home_branch_start",
                  "home_branch_finish", "home_findings"):
        return _B26J2B_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "home_overview":
        return home.home_overview(db, data["case_id"])
    if op == "home_cases":
        return home.list_cases(db)
    if op == "home_close":
        return home.close_case(db, data["case_id"])
    if op == "home_reopen":
        return home.reopen_case(db, data["case_id"])
    if op == "home_restart":
        return home.build_restart_file(db, data["case_id"])
    if op == "home_chat_check":
        return home.check_chat_length(db, data["case_id"], data["copied_text"],
                                      question=data.get("question"))
    if op == "home_branch_start":
        return home.start_research_branch(db, data["case_id"], data["note_text"])
    if op == "home_branch_finish":
        return home.finish_research_branch(db, data["case_id"], data["branch_id"],
                                           data["finding"], data["source"])
    return home.research_findings(db, data["case_id"])


# ---------------------------------------------------------------- B26 job 3a: what do I have to prove? (apccs #608)
# Existing bytes above are unchanged. New ops: prove_order (the stored
# picklist entry, its date, what this court cannot order, and the
# NOT CHECKED wording gap), prove_start (one order + the locked
# section opened from the library + the split by code), prove_sheet,
# prove_fact, prove_entry, prove_suggest (refused unless the fact is
# the person's own, word for word), prove_bad_fact,
# prove_no_bad_facts, prove_sign (a lawyer signs the split for that
# section) and prove_print (the printable sheet, holes included).
# Every other op goes to the previous layer unchanged.

_B26J3A_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 3a layer: prove ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("prove_order", "prove_start", "prove_sheet", "prove_fact",
                  "prove_entry", "prove_suggest", "prove_bad_fact",
                  "prove_no_bad_facts", "prove_sign", "prove_print"):
        return _B26J3A_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "prove_order":
        return home.prove_order_info()
    if op == "prove_start":
        return home.start_prove_sheet(db, data["case_id"], data["order_wanted"],
                                      data["doc_id"], data["section_label"])
    sheet_id = data["sheet_id"]
    if op == "prove_sheet":
        return home.prove_sheet_view(db, data["case_id"], sheet_id)
    if op == "prove_fact":
        return home.record_prove_fact(db, data["case_id"], sheet_id, data["fact"])
    if op == "prove_entry":
        return home.record_prove_entry(
            db, data["case_id"], sheet_id, data["line_id"],
            position=data.get("position", ""), why=data.get("why", ""),
            fact=data.get("fact", ""), proof=data.get("proof", ""),
            witness=data.get("witness", ""),
            other_side_best=data.get("other_side_best", ""),
            proof_kind=data.get("proof_kind", ""))
    if op == "prove_suggest":
        return home.suggest_fact_for_line(db, data["case_id"], sheet_id,
                                          data["line_id"], data["suggested_fact"])
    if op == "prove_bad_fact":
        return home.record_bad_fact(db, data["case_id"], sheet_id, data["what"],
                                    data.get("is_true"), data.get("person_says", ""))
    if op == "prove_no_bad_facts":
        return home.declare_no_bad_facts(db, data["case_id"], sheet_id)
    if op == "prove_sign":
        return home.sign_prove_split(db, data["case_id"], sheet_id, data["lawyer_name"])
    return home.render_prove_sheet(db, data["case_id"], sheet_id)


# ---------------------------------------------------------------- B26 job 3b: answer their paper (apccs #608)
# Existing bytes above are unchanged. New ops: answer_start (their
# paper opened against a 3a prove sheet), answer_view, answer_point
# (the other side's best answer is asked for first; an answer of your
# own is refused until it is there), answer_conflict ("they say X,
# this paper says Y" as two facts with two sources, never "they
# lied"), answer_law_check (their claim about the law against the
# locked text: found and same, found and different, or not found)
# and answer_build (the short response: the order, the points in
# dispute with proof, one line for what is not relevant).
# Every other op goes to the previous layer unchanged.

_B26J3B_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 3b layer: answer ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("answer_start", "answer_view", "answer_point",
                  "answer_conflict", "answer_law_check", "answer_build"):
        return _B26J3B_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "answer_start":
        return home.start_answer_paper(db, data["case_id"], data["sheet_id"],
                                       data["title"], data["paragraphs"])
    if op == "answer_law_check":
        return home.check_law_claim(db, data["case_id"], data["doc_id"],
                                    data["section_label"], data["claim_text"])
    paper_id = data["paper_id"]
    if op == "answer_view":
        return home.answer_paper_view(db, data["case_id"], paper_id)
    if op == "answer_point":
        return home.record_answer_point(
            db, data["case_id"], paper_id, data["n"],
            other_side_best=data.get("other_side_best", ""),
            position=data.get("position", ""), line_id=data.get("line_id", ""),
            answer=data.get("answer", ""), proof=data.get("proof", ""),
            relevant=data.get("relevant", True))
    if op == "answer_conflict":
        return home.record_said_vs_paper(
            db, data["case_id"], paper_id, data["they_say"], data["they_source"],
            data["paper_says"], data["paper_source"])
    return home.build_short_response(db, data["case_id"], paper_id)


# ---------------------------------------------------------------- B26 job 4a: does this count? (apccs #609)
# Existing bytes above are unchanged. New ops: proof_info (the five
# questions and the stored sources the flags come from), proof_record
# (one piece of proof, the person's five answers kept beside it, and
# its flags) and proof_view (every kept piece, with answers and
# flags). Every other op goes to the previous layer unchanged.

_B26J4A_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 4a layer: proof-check ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("proof_info", "proof_record", "proof_view"):
        return _B26J4A_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "proof_info":
        return home.proof_check_info()
    if op == "proof_view":
        return home.proof_items_view(db, data["case_id"])
    return home.record_proof_item(db, data["case_id"], data["title"],
                                  data["kind"], data.get("answers") or {})


# ---------------------------------------------------------------- B26 job 4b: the package (apccs #609)
# Existing bytes above are unchanged. New ops: package_info (the
# locked rules the package is built under), package_start (the
# affidavit opening, Rule 171), package_fact (one confirmed fact,
# first-hand or information-and-belief), package_exhibit (one kept
# piece of proof as an exhibit, with its pages), package_build
# (build with the document tool and read back), package_view and
# package_checklist (the "Ready to hand in?" list). Every other op
# goes to the previous layer unchanged.

_B26J4B_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 4b layer: package ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("package_info", "package_start", "package_fact",
                  "package_exhibit", "package_build", "package_view",
                  "package_checklist"):
        return _B26J4B_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "package_info":
        return home.package_info()
    if op == "package_start":
        return home.start_package(db, data["case_id"], data["sheet_id"],
                                  data["deponent"])
    package_id = data["package_id"]
    if op == "package_fact":
        return home.record_package_fact(
            db, data["case_id"], package_id, data["fact"], data["source"],
            source_name=data.get("source_name", ""),
            belief=data.get("belief", ""),
            exhibit_item_id=data.get("exhibit_item_id"),
            first_hand=data.get("first_hand"))
    if op == "package_exhibit":
        return home.record_package_exhibit(
            db, data["case_id"], package_id, data["item_id"],
            data["pages"])
    if op == "package_build":
        return home.build_package(db, data["case_id"], package_id,
                                  data["affidavit_pages"])
    if op == "package_view":
        return home.package_view(db, data["case_id"], package_id)
    return home.package_checklist(db, data["case_id"], package_id,
                                  ticks=data.get("ticks"),
                                  recipients=data.get("recipients"))


# ---------------------------------------------------------------- B26 job 5: be ready for anything (apccs #610)
# Existing bytes above are unchanged. New ops: prep_info (the card
# catalogue, sources, practice questions and words to know),
# prep_cards (the cards for a case, or only the ones that fit),
# prep_own_words, prep_tick and prep_pick (the person's own work on
# a card -- hiding a card never deletes it), prep_practice (an
# answer checked against the confirmed facts; the answer is never
# stored and no mark is given), prep_print (the two pages for the
# room), prep_note and prep_order (the after page), prep_after,
# prep_guides, prep_import_guide and prep_sign_guide (the practice
# guide signing machinery from uclrcde_law_math). Every other op
# goes to the previous layer unchanged.

_B26J5_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 5 layer: preparation ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("prep_info", "prep_cards", "prep_own_words",
                  "prep_tick", "prep_pick", "prep_practice",
                  "prep_print", "prep_note", "prep_order",
                  "prep_after", "prep_guides", "prep_import_guide",
                  "prep_sign_guide"):
        return _B26J5_PREV_WORKSPACE(config, data)
    import uclrcde_home as home

    db = config["db_path"]
    if op == "prep_info":
        return home.prep_info()
    if op == "prep_cards":
        return home.prep_cards(db, data.get("case_id"),
                               only_fits=bool(data.get("only_fits")))
    if op == "prep_own_words":
        return home.prep_set_own_words(db, data["case_id"],
                                       data["card_id"], data["text"])
    if op == "prep_tick":
        return home.prep_set_tick(db, data["case_id"], data["card_id"],
                                  data["tick"], data["done"])
    if op == "prep_pick":
        return home.prep_set_picked(db, data["case_id"],
                                    data["card_id"], data["picked"])
    if op == "prep_practice":
        return home.prep_practice(db, data["case_id"], data["question"],
                                  data["answer"])
    if op == "prep_print":
        return home.prep_print(db, data["case_id"], data["order_wanted"],
                               data["points"], data["paper_locations"],
                               data["other_side_best"],
                               card_ids=data.get("card_ids"))
    if op == "prep_note":
        return home.prep_record_note(db, data["case_id"], data["words"],
                                     data["said_by"], data["decided"],
                                     data["from_memory"],
                                     today=data.get("today"))
    if op == "prep_order":
        return home.prep_record_order(db, data["case_id"],
                                      data["what_it_says"],
                                      data["from_when"], data["dates"],
                                      today=data.get("today"))
    if op == "prep_after":
        return home.prep_after_view(db, data["case_id"])
    if op == "prep_guides":
        return home.prep_guides(db)
    if op == "prep_import_guide":
        return home.prep_import_guide(db, data["guide"])
    return home.prep_sign_guide(db, data["guide_id"], data["signed_by"],
                                data["signed_on"])


# ---------------------------------------------------------------- B26 job 6: one drive that brings everything back (apccs #611)
# Existing bytes above are unchanged. New ops: drive_status (the "Is my
# drive ready?" screen, from real checks on the drive folder),
# drive_make (make the drive: app at an exact version, library, locked
# law, every case, settings, plain START_HERE page; every payload sealed
# with the same tool as the cases), drive_check (which cases are whole
# and which are damaged) and drive_restore (bring everything back into
# an empty workspace; wrong words show nothing and change nothing).
# Every other op goes to the previous layer unchanged.

_B26J6_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 6 layer: one-drive ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op not in ("drive_status", "drive_make", "drive_check", "drive_restore"):
        return _B26J6_PREV_WORKSPACE(config, data)
    import uclrcde_drive as drive

    if op == "drive_status":
        return drive.drive_status(data["drive_dir"])
    if op == "drive_check":
        return drive.check_drive(data["drive_dir"])
    if op == "drive_make":
        return drive.make_drive(config["db_path"], data["drive_dir"],
                                data["passphrase"],
                                settings_json=data.get("settings_json"),
                                at=data.get("today"))
    return drive.restore_drive(data["drive_dir"], data["passphrase"],
                               data["target_db"], at=data.get("today"))
# ---------------------------------------------------------------- B26 job 7: say what it is (apccs #612)
# Existing bytes above are unchanged. New ops: say_lawyer (the "When do
# I need a lawyer?" list), say_ai_court (using AI in court, shown before
# anything is printed), say_trust (the four trust checks on a stored
# library entry), say_feedback (the feedback preview: names and numbers
# taken out first, exactly what will be sent, nothing sent),
# say_translation (a translation marked DRAFT with the English beside
# it) and say_screens (the screen-reader walk and the AI-label check
# over the real page). Two wraps: gate_check results carry the honest
# checker line when a checker program objects, and the generated lesson
# page gets the AI label appended, since it is built by a function and
# cannot carry it in the static page. Every other op goes to the
# previous layer unchanged.

_B26J7_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B26 job 7 layer: say-what-it-is ops and wraps; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op == "gate_check":
        import uclrcde_say as say

        return say.annotate_gate(_B26J7_PREV_WORKSPACE(config, data))
    if op == "teacher_page":
        import uclrcde_say as say

        result = _B26J7_PREV_WORKSPACE(config, data)
        if isinstance(result, dict) and isinstance(result.get("html"), str):
            result = {**result, "html": result["html"]
                      + f'<p class="ai-label">{say.AI_LABEL}</p>'}
        return result
    if op not in ("say_lawyer", "say_ai_court", "say_trust", "say_feedback",
                  "say_translation", "say_screens"):
        return _B26J7_PREV_WORKSPACE(config, data)
    import uclrcde_say as say

    if op == "say_lawyer":
        return say.lawyer_list()
    if op == "say_ai_court":
        return say.ai_in_court()
    if op == "say_trust":
        import uclrcde_library_data as library_data

        entries = {entry["id"]: entry for entry in library_data.LIBRARY_SEED}
        entry = entries.get(data["entry_id"])
        if entry is None:
            raise ValueError(f"SY_NO_ENTRY: no library entry is stored with id {data['entry_id']!r}")
        return say.trust_checks(entry)
    if op == "say_feedback":
        names = [line.strip() for line in str(data.get("names", "")).splitlines() if line.strip()]
        terms = [line.strip() for line in str(data.get("terms", "")).splitlines() if line.strip()]
        return say.feedback_preview(data["text"], names, terms)
    if op == "say_translation":
        return say.translation_view(data["english"], data["translated"],
                                    data["language"])
    from pathlib import Path

    page = Path(config["ui_dir"]) / "app2.html"
    html = page.read_text(encoding="utf-8")
    return {"labels": say.check_labels(html),
            "walk": say.screen_reader_walk(html)}


# ---------------------------------------------------------------- B29 job 2: packet order for search results (apccs #621)
# Existing bytes above are unchanged. The passage_search op's results are
# what get copied into the packet for the chatbot, in this order. From this
# layer on they are bookended by uclrcde_packet_order: strongest passage
# first, second strongest last, the rest in between -- the order was kept
# only because it won the compare_arms test in test_uclrcde_packet_order.py
# (late_wins IMPROVEMENT, accuracy IMPROVEMENT, on made-up questions).
# Every other op goes to the previous layer unchanged, and the claim gate
# still checks every answer against its sources: only the order changed.

_B29_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    result = _B29_PREV_WORKSPACE(config, data)
    if data.get("op") != "passage_search":
        return result
    if not isinstance(result, dict) or result.get("status") != "OK":
        return result
    import uclrcde_packet_order as packet_order

    return {**result, "results": packet_order.resort_results(
        data["query"], result["results"], data.get("on_date") or None)}


# ---------------------------------------------------------------- B32 job 3: the law is inside (apccs #626)
# Existing bytes above are unchanged. New ops: law_start (a BC
# Provincial Court family case starts and the law, the word list,
# the first route and the map load by themselves) and law_status
# (when the shipped law was last compared with BC Laws). The
# home_ask op now goes to uclrcde_home.ask_question: the shipped
# law, a handful of database opens per question, the weak-match
# refusal and the last-compared date on every answer. Every other
# op goes to the previous layer unchanged.

_B32J3_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B32 job 3 layer: law ops and the shipped-law ask box; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op == "law_start":
        import uclrcde_law as law

        return law.start_family_case(
            config["db_path"], data["case_id"], data["title"],
            filing_role=data.get("filing_role") or "RESPONDENT")
    if op == "law_status":
        import uclrcde_law as law

        return law.law_status(data.get("today") or None)
    if op == "home_ask":
        import uclrcde_home as home

        return home.ask_question(config["db_path"], data["case_id"], data["question"])
    return _B32J3_PREV_WORKSPACE(config, data)


# ---------------------------------------------------------------- B32 job 4: one thing at a time (apccs #627)
# Existing bytes above are unchanged. Three new ops for the new
# first screen: ops_list (every operation the engine answers,
# each with its way in or the reason it has none), library_list
# (the library of places for help, for the library screen) and
# home_state (the cases, and for one case its next stop and its
# lessons, for the home screen). Every other op goes to the
# previous layer unchanged.

_OPS_TABLE = {'add_paper_text': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'add_paper_typed': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_build': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_conflict': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_law_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_point': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_start': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'answer_view': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'backup_record': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'backup_test': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'case_grant': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'case_owner': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'case_view': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'choices': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'cite': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'collect': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'conflict_add_fact': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'conflict_list': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'conflict_mark': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'conflict_start': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'court_cards': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'days': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'deadline': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'deadline_rule_record': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'deadline_rule_sign': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'deadline_rules': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'drive_check': {'reason': 'For the drive maker on a computer. The phone page has no drive folder to check.', 'way_in': None}, 'drive_make': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'drive_restore': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'drive_status': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'first_route_load': {'way_in': 'home', 'where': 'The "Load the route" button on the map screen, when a case has no route yet.'}, 'gate_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_ask': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_branch_finish': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_branch_start': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_cases': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_chat_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_close': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_feedback': {'reason': 'The feedback box in "Say what it is" sends through say_feedback. This home copy has no caller.', 'way_in': None}, 'home_findings': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_glossary': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_load_list': {'reason': 'The Collect lists load through the home overview. This list loader has no caller yet.', 'way_in': None}, 'home_overview': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_reopen': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_restart': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'home_unanswered': {'reason': 'Open questions live in Prepare. This count of unanswered questions has no button yet.', 'way_in': None}, 'home_whos_who': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'keep_answer': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'law': {'reason': 'The old front page asked the law this way. The shipped page asks through "Ask in your own words".', 'way_in': None}, 'law_currency': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'law_lesson': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'law_lesson_plan': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'law_lookup': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'law_start': {'way_in': 'home', 'where': 'The home screen: "I want to start something", and the end of the court-papers questions.'}, 'law_status': {'way_in': 'home', 'where': 'The home screen shows when the law was last compared.'}, 'map_check': {'way_in': 'home', 'where': 'The "Check it yourself" button on the map screen.'}, 'map_open': {'way_in': 'home', 'where': 'The map screen, from the home screen and from a case stop.'}, 'map_page': {'reason': 'The same map as one ready-made page, for the server. The phone page builds its map from map_open.', 'way_in': None}, 'package_build': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_checklist': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_exhibit': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_fact': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_info': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_start': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'package_view': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'paper_amend': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'paper_card': {'reason': 'One paper’s card. The papers screen lists papers but does not open one paper’s card yet.', 'way_in': None}, 'paper_custody': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'paper_link': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'paper_links': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'paper_scan_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'papers': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'passage_search': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_after': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_cards': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_guides': {'reason': 'The guides behind the preparation cards. The cards show; the guide list has no button yet.', 'way_in': None}, 'prep_import_guide': {'reason': 'Bringing a guide in from a file is a step done on a computer, not from the phone page.', 'way_in': None}, 'prep_info': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_note': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_order': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_own_words': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_pick': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_practice': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_print': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prep_sign_guide': {'reason': 'A lawyer signs a guide in person. The app records the signing; there is no button yet.', 'way_in': None}, 'prep_tick': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prepare': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'preview': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'privacy_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'privacy_redact': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'privacy_release': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'proof_info': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'proof_record': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'proof_view': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_bad_fact': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_entry': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_fact': {'reason': 'Facts go onto the prove sheet through "What do I have to prove?". This direct door has no button.', 'way_in': None}, 'prove_no_bad_facts': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_order': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_print': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_sheet': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_sign': {'reason': 'A lawyer signs the prove sheet in person. The app records the signing; there is no button yet.', 'way_in': None}, 'prove_start': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'prove_suggest': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'read_locked': {'reason': 'Reading one locked document whole. Screens open the parts they need; no screen opens a whole document yet.', 'way_in': None}, 'route_intake': {'way_in': 'home', 'where': 'The court-papers questions on the home screen.'}, 'route_load': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'route_service_proof': {'reason': 'Proof that a paper was served. The route notes hold it on paper; no screen asks for it yet.', 'way_in': None}, 'say_ai_court': {'reason': 'The court’s AI rules are shown in Steps through court_cards. This plainer copy has no button.', 'way_in': None}, 'say_feedback': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'say_lawyer': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'say_screens': {'reason': 'A checker for the screens themselves. It runs in the tests, not from a button.', 'way_in': None}, 'say_translation': {'reason': '"Say what it is" explains translation but has no button for it yet.', 'way_in': None}, 'say_trust': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'sort': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'spine_add_row': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'spine_add_thread': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'spine_summary_check': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'spine_thread': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'split_status': {'reason': 'The state of the split recovery words. It is shown when a drive is made, not on its own screen.', 'way_in': None}, 'startup_check': {'reason': 'Runs when the server starts on a computer. The phone page checks itself as it loads.', 'way_in': None}, 'support': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'teacher_open': {'way_in': 'home', 'where': 'The lesson buttons on a case stop screen, when the case has a lesson.'}, 'teacher_page': {'reason': 'The same lesson as one ready-made page, for the server. The phone page builds from teacher_open.', 'way_in': None}, 'vault_backup': {'reason': 'The vault page unlocks the case database. A backup button for the vault has not been added.', 'way_in': None}, 'vault_lock': {'reason': 'The vault locks when you leave the vault page. There is no lock button.', 'way_in': None}, 'vault_status': {'reason': 'The vault page unlocks the case database. Its state is not shown on a screen yet.', 'way_in': None}, 'vault_unlock': {'way_in': 'app', 'where': 'In the app’s screens.'}, 'write_work': {'reason': 'Writing the work file is part of making a drive and a package. It has no button of its own.', 'way_in': None}, 'ops_list': {'way_in': 'home', 'where': 'The "Everything else" screen on the home screen.'}, 'library_list': {'way_in': 'home', 'where': 'The library screen, from the home screen.'}, 'home_state': {'way_in': 'home', 'where': 'The home screen itself reads it to show your next step.'}}

_B32J4_PREV_WORKSPACE = _workspace


def _workspace(config: dict, data: dict) -> dict:
    """B32 job 4 layer: the first screen's ops; every other op goes to the previous layer unchanged."""
    op = data.get("op")
    if op == "ops_list":
        return {"ops": [dict(name=name, **entry) for name, entry in sorted(_OPS_TABLE.items())],
                "total": len(_OPS_TABLE)}
    if op == "library_list":
        import uclrcde_library_data as library_data

        return {"entries": [
            {key: entry.get(key, "") for key in
             ("id", "name", "kind", "note", "owner", "phone", "url", "cost")}
            for entry in library_data.LIBRARY_SEED],
                "total": len(library_data.LIBRARY_SEED)}
    if op == "home_state":
        grouped = list_cases_by_type(config["db_path"])
        cases = [case for group in grouped["types"] for case in group["cases"]]
        cases += list(grouped["untyped"])
        cases = [case for case in cases if case["case_id"] != "UCLRCDE-LAW-LIBRARY"]
        out = {"cases": cases, "next_stop": None, "stops": [], "lessons": []}
        case_id = data.get("case_id")
        if case_id:
            import uclrcde_map as cmap

            model = cmap.build_case_map(config["db_path"], case_id)
            out["stops"] = model["stops"]
            for stop in model["stops"]:
                if stop["rule"] is not None and not stop["check_it_yourself"]["ticked_on"]:
                    out["next_stop"] = stop
                    break
            with closing(_open(config["db_path"])) as conn:
                rows = conn.execute(
                    "SELECT doc_id FROM source_documents WHERE case_id = ? AND source_type = 'LESSON' ORDER BY doc_id",
                    (case_id,)).fetchall()
            out["lessons"] = [row[0] for row in rows]
        return out
    return _B32J4_PREV_WORKSPACE(config, data)


# B32 job 4 (apccs #627): plain.js is a page file — the plain-words
# and one-press script both pages load before the app's screens.
PAGE_FILES = (*PAGE_FILES, "plain.js")
