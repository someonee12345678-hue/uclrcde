"""The guide screen: question and research generators, the help guide and the "did we check everything" list (Batch UI-3).

Plain code turns a pasted paragraph into questions the person probably needs to answer, and into research
questions that go straight to the main brain's search (BR-1). The help guide explains, in plain words, how a
court document is built and where things are in this app. The "did we check everything" list shows the
person's own ticks next to what code can see for itself. No AI is used anywhere, nothing is written to a
file, and every result is information only; this is not legal advice.

Inputs: a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with a GD_ code; BR_, RT_ and PE_ errors from the code reused here pass through unchanged.
"""

from __future__ import annotations

import json
import re
from contextlib import closing
from datetime import date

import uclrcde_answer_gate as answer_gate
import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_ui as ui
import uclrcde_ui_creator as creator
import uclrcde_ui_route as route

SCREEN_ID = "guide"
SCOPES = ("WHOLE_PROCEEDING", "CURRENT_NOTICE", "OTHER")
SCOPE_ENDINGS = {"WHOLE_PROCEEDING": " (whole proceeding)", "CURRENT_NOTICE": " (current notice)"}
DOCUMENT_WORDS = ("notice of application", "notice of claim", "notice of hearing", "affidavit", "application", "order",
                  "reply", "response", "subpoena", "judgment", "appeal", "summons")
PARTY_WORDS = ("claimant", "respondent", "applicant", "defendant", "plaintiff", "appellant", "petitioner")
MAX_QUESTIONS = 10
MAX_PARAGRAPH = 6000
FALLBACK_QUESTIONS = ("What is this paragraph asking you to do?", "Which document is this paragraph from?")
CHECKLIST_ID = "check-everything"
CHECK_ITEMS = (
    ("E1", "We reviewed every document from beginning to end."),
    ("E2", "Every step of the court route is done and proven."),
    ("E3", "Every deadline came from the court-day table."),
    ("E4", "Everything was filed, with a filing receipt or registry stamp."),
    ("E5", "Every service is recorded."),
    ("E6", "Every quote in our newest document was found word for word."),
    ("E7", "Duty counsel, legal aid or a lawyer was offered a look."),
)
PERSON_ONLY_LINE = "Only you can tick this one; code cannot see it."
NO_MAP_LINE = "No court route was chosen, so this was not checked."
GUIDE_NOTICE_LINE = "This guide explains how things work in this app. It does not state a rule of law."

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_DATE_ISO = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])")
_DATE_WORDS = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),\s+(\d{4})\b", re.IGNORECASE)
_DAYS = re.compile(r"\b(?:within\s+(\d+)\s+days|(\d+)\s+days\s+(?:after|before))\b", re.IGNORECASE)
_DOCUMENT = re.compile(r"\b(" + "|".join(sorted(DOCUMENT_WORDS, key=len, reverse=True)) + r")\b", re.IGNORECASE)
_MONEY = re.compile(r"\$\d[\d,]*(?:\.\d{2})?")
_PARAGRAPH_NUMBER = re.compile(r"\b(?:paragraph|para)\s+(\d+)\b", re.IGNORECASE)
_PARTY = re.compile(r"\b(" + "|".join(PARTY_WORDS) + r")\b", re.IGNORECASE)
_QUOTED = re.compile(r'"([^"\n]{2,80})"')
_LAW_NAME = re.compile(r"\b(?:[A-Z][A-Za-z'’-]*\s+){1,5}(?:Act|Rules|Regulation)\b")
_RESEARCH_CATEGORIES = (
    ("LEGISLATION", "Which rule or section sets out the {term}?"),
    ("PROCEDURE", "What are the steps for a {term}, and in what order?"),
    ("CASE_LAW", "Which decisions in your locked library discuss the {term}?"),
    ("DEEPER", "What does a {term} have to show?"),
)


def _bad(code: str, detail: str) -> ValueError:
    """Make a GD_ error. Inputs: a GD_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _check_paragraph(paragraph: object) -> str:
    """Check a pasted paragraph. Inputs: a value. Outputs: the paragraph. Errors: GD_BAD_PARAGRAPH."""
    if not isinstance(paragraph, str) or not paragraph.strip() or len(paragraph) > MAX_PARAGRAPH:
        raise _bad("GD_BAD_PARAGRAPH", f"the paragraph is 1 to {MAX_PARAGRAPH} characters of text")
    return paragraph


def _scope_ending(scope: object, scope_note: object) -> str:
    """Check the scope choice and give the ending every question carries.

    Inputs: a scope and a scope note. Outputs: the ending, such as " (current notice)". Errors: GD_BAD_SCOPE.
    """
    if not isinstance(scope, str) or scope not in SCOPES:
        raise _bad("GD_BAD_SCOPE", "the scope is WHOLE_PROCEEDING, CURRENT_NOTICE or OTHER")
    if scope != "OTHER":
        return SCOPE_ENDINGS[scope]
    note = scope_note.strip() if isinstance(scope_note, str) else ""
    if not 1 <= len(note) <= 60 or any(ord(ch) < 32 for ch in note):
        raise _bad("GD_BAD_SCOPE", "the scope OTHER needs a note of 1 to 60 characters on one line")
    return f" ({note})"


def _real_iso_date(year: str, month: str, day: str) -> bool:
    """Inputs: three digit strings. Outputs: True for a real calendar date. Errors: none."""
    try:
        date(int(year), int(month), int(day))
    except ValueError:
        return False
    return True


def _found_in(paragraph: str) -> list:
    """Find every thing in a paragraph that gives a question, by plain pattern matching.

    Inputs: a paragraph. Outputs: (position, question, matched words) tuples in order of position. Errors: none.
    """
    found: list = []
    for match in _DATE_ISO.finditer(paragraph):
        if _real_iso_date(*match.groups()):
            found.append((match.start(), f"What happened on {match.group(0)}, and which document shows it?", match.group(0)))
    for match in _DATE_WORDS.finditer(paragraph):
        found.append((match.start(), f"What happened on {match.group(0)}, and which document shows it?", match.group(0)))
    for match in _DAYS.finditer(paragraph):
        count = match.group(1) or match.group(2)
        found.append((match.start(), f"From which day do the {count} days count, and what is the last day? "
                                     "Count it with the court-day table, never by guess.", match.group(0)))
    for match in _DOCUMENT.finditer(paragraph):
        word = match.group(1).lower()
        found.append((match.start(), f"Do you have a copy of the {word}, and is it locked in the engine?", match.group(0)))
    for match in _MONEY.finditer(paragraph):
        amount = match.group(0).rstrip(",")
        found.append((match.start(), f"What is the {amount} for, and which document proves it?", match.group(0)))
    for match in _PARAGRAPH_NUMBER.finditer(paragraph):
        found.append((match.start(), f"What does paragraph {match.group(1)} say, and do you agree, disagree or not know?", match.group(0)))
    for match in _PARTY.finditer(paragraph):
        party = match.group(1).lower()
        found.append((match.start(), f"What does the {party} say happened, and what do you say?", match.group(0)))
    found.sort(key=lambda item: item[0])
    return found


def generate_questions(paragraph: str, scope: str, scope_note: str | None = None) -> dict:
    """Turn a pasted paragraph into up to 10 questions the person probably needs, by plain code.

    Inputs: a paragraph of 1 to 6,000 characters; a scope of WHOLE_PROCEEDING, CURRENT_NOTICE or OTHER; and, for OTHER
    only, a note of 1 to 60 characters. Dates, day counts, document words, money amounts, paragraph numbers and party
    words each give one question, in order of first appearance and without repeats. Each question ends with the scope.
    Outputs: {"questions": [{"id", "text", "why"}], "found_nothing", "ai_used": False}. When nothing is found, two
    general questions are given. The person ticks some or all of them and adds their own on the screen.
    Errors: GD_BAD_PARAGRAPH; GD_BAD_SCOPE.
    """
    text = _check_paragraph(paragraph)
    ending = _scope_ending(scope, scope_note)
    questions: list = []
    seen: set = set()
    for _, question, why in _found_in(text):
        if question in seen or len(questions) == MAX_QUESTIONS:
            continue
        seen.add(question)
        questions.append({"id": f"Q{len(questions) + 1}", "text": question + ending, "why": why})
    found_nothing = not questions
    if found_nothing:
        questions = [{"id": f"Q{number}", "text": question + ending, "why": "nothing in the paragraph matched a pattern"}
                     for number, question in enumerate(FALLBACK_QUESTIONS, start=1)]
    return {"questions": questions, "found_nothing": found_nothing, "ai_used": False}


def _terms_of(paragraph: str) -> list:
    """Find the terms a paragraph gives for research.

    Inputs: a paragraph. Outputs: the terms in order of first appearance without repeats: the document words, every
    phrase in double quotes (2 to 80 characters) and every run of two to six capitalised words ending in Act, Rules or
    Regulation. Party words are left out. Errors: none.
    """
    found: list = []
    for match in _DOCUMENT.finditer(paragraph):
        found.append((match.start(), match.group(1).lower()))
    for match in _QUOTED.finditer(paragraph):
        found.append((match.start(), match.group(1).strip()))
    for match in _LAW_NAME.finditer(paragraph):
        found.append((match.start(), match.group(0)))
    found.sort(key=lambda item: item[0])
    terms: list = []
    seen: set = set()
    for _, term in found:
        if 2 <= len(term) <= 80 and term.casefold() not in seen:
            seen.add(term.casefold())
            terms.append(term)
    return terms


def generate_research_questions(paragraph: str, scope: str, scope_note: str | None = None) -> dict:
    """Turn a pasted paragraph into research questions, each one ready to send to the main brain's search (BR-1).

    Inputs: a paragraph of 1 to 6,000 characters; a scope; and a scope note for OTHER (see generate_questions).
    For each term, in order, one question from each of LEGISLATION, PROCEDURE, CASE_LAW and DEEPER, until there are 10.
    Outputs: {"questions": [{"id", "category", "term", "text", "why", "request"}], "found_nothing", "ai_used": False}
    where request is {"question", "phrases"}. Every text passes the clerk check; one that does not is left out.
    Errors: GD_BAD_PARAGRAPH; GD_BAD_SCOPE.
    """
    text = _check_paragraph(paragraph)
    ending = _scope_ending(scope, scope_note)
    if clerk.check_clerk_text(ending.strip(" ()"))["status"] != "CLERK_SAFE":
        raise _bad("GD_BAD_SCOPE", "the scope note predicts an outcome, profiles a judge or gives advice")
    questions: list = []
    for term in _terms_of(text):
        for category, template in _RESEARCH_CATEGORIES:
            if len(questions) == MAX_QUESTIONS:
                break
            question = template.format(term=term) + ending
            if clerk.check_clerk_text(question)["status"] != "CLERK_SAFE":
                continue
            questions.append({"id": f"R{len(questions) + 1}", "category": category, "term": term, "text": question,
                              "why": f"the paragraph holds {term!r}", "request": {"question": question, "phrases": [term]}})
    return {"questions": questions, "found_nothing": not questions, "ai_used": False}


def run_research_question(db_path: str, case_id: str, request: dict, settings: dict) -> dict:
    """Send one research question to the main brain's search and give its answer exactly one label.

    Inputs: a database path, a matter id, a request {"question", "phrases"} and BR-1 settings. The web step stays
    off unless the settings turn it on; no web adapter is given here, so no web search runs.
    Outputs: {"label", "reasons", "hits", "web_step", "notice", "ai_used": False}; web_step is the search's web step or None.
    Errors: BR_ errors from the search unchanged.
    """
    search = answer_gate.run_search_request(db_path, case_id, request, settings, None)
    labelled = answer_gate.label_answer(db_path, case_id, search, None)
    web_step = next((step for step in search["steps"] if step.get("step") == "web"), None)
    return {"label": labelled["label"], "reasons": labelled["reasons"], "hits": search["hits"], "web_step": web_step,
            "notice": labelled["notice"], "ai_used": False}


def build_help_guide(db_path: str, case_id: str | None = None, map_id: str | None = None) -> dict:
    """Explain, in plain words, how a court document is built and where things are in this app.

    Inputs: a database path and, to show the steps of a court route, both a matter id and a map id.
    Outputs: {"sections": [{"heading", "lines"}], "notice"}: five sections. Nothing here states a rule of law.
    Errors: PE_ and RT_ errors from the route view pass through unchanged when both ids are given.
    """
    if case_id is not None and map_id is not None:
        view = route.build_route_view(db_path, case_id, map_id)
        steps = [step["name"] for step in view["steps"]] + [view["map_review_line"]]
    else:
        steps = ["Open the court route to see the steps for your case."]
    sections = [
        {"heading": "How a court document is built", "lines": [
            "History: what happened, in date order.",
            "Context: why this document is being made now, and what it answers.",
            "Remedy: what you are asking the court to order.",
            "Supporting documents: the documents that show each point."]},
        {"heading": "Where your documents are in this app", "lines": [
            "Cases by type → your matter → its locked documents.",
            "Lock a document before you quote it, so its words can be checked."]},
        {"heading": "How to copy a paragraph into a box", "lines": [
            "Press and hold on the text.", "Drag the handles to choose the paragraph.", "Tap Copy.",
            "Press and hold in the box, then tap Paste."]},
        {"heading": "The usual order of steps for your case", "lines": steps},
        {"heading": "Before you file", "lines": ['Run the "did we check everything" list below and print it.']},
    ]
    return {"sections": sections, "notice": core.LEGAL_INFORMATION_NOTICE}


def _table_exists(conn, name: str) -> bool:
    """Inputs: a connection and a table name. Outputs: True when the table exists. Errors: none."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _matter_registered(db_path: str, case_id: object) -> bool:
    """Inputs: a database path and a matter id. Outputs: True when the matter is registered. Errors: none."""
    if not isinstance(case_id, str):
        return False
    with closing(core.open_uclrcde_db(db_path)) as conn:
        return conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone() is not None


def _service_methods_by_step(db_path: str, map_id: str) -> dict:
    """Read the newest route notes of a map, read only. Inputs: a database path and a map id. Outputs: {step id: service methods}. Errors: none."""
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if not _table_exists(conn, "rt_route_notes"):
            return {}
        row = conn.execute("SELECT notes_json FROM rt_route_notes WHERE map_id = ? ORDER BY row_id DESC LIMIT 1", (map_id,)).fetchone()
    if row is None:
        return {}
    return {item["step_id"]: list(item["serve_methods"]) for item in json.loads(row[0])["steps"]}


def _check_route(view: dict) -> tuple:
    """E2. Inputs: a route view. Outputs: (code check, evidence line). Errors: none."""
    if view["verify"]["all_steps_checked"]:
        return "YES", "The court route shows every step done and proven."
    return "NO", "The court route has a step that is not done, or not proven."


def _check_deadlines(db_path: str, case_id: str, map_id: str, view: dict) -> tuple:
    """E3. Inputs: a database path, a matter, a map and its route view. Outputs: (code check, evidence line). Errors: PE_ and RT_ unchanged."""
    open_steps = [step["step_id"] for step in view["steps"] if step["state"] != "DONE"]
    for step_id in open_steps:
        try:
            guide = route.build_filing_guide(db_path, case_id, map_id, step_id)
        except ValueError as error:
            if str(error).startswith("CD_"):
                return "NOT CHECKED", f"A deadline could not be counted: {error}"
            raise
        if guide["status"] == "OK" and guide["when"]["status"] == "NOT_CHECKED":
            return "NO", f"{step_id}: {guide['when']['line']}"
    return "YES", "No deadline left is missing the court-day table." if open_steps else "No step is left to count a deadline for."


def _check_service(db_path: str, case_id: str, map_id: str, view: dict) -> tuple:
    """E5. Inputs: a database path, a matter, a map and its route view. Outputs: (code check, evidence line). Errors: RT_ unchanged."""
    methods = _service_methods_by_step(db_path, map_id)
    proofs = route.list_service_proofs(db_path, case_id)["proofs"]
    proven = {item["proof"]["step_id"] for item in proofs if item["map_id"] == map_id}
    needed = [step["step_id"] for step in view["steps"] if step["state"] == "DONE" and methods.get(step["step_id"])]
    missing = [step_id for step_id in needed if step_id not in proven]
    if missing:
        return "NO", "No service proof is recorded for: " + ", ".join(missing) + "."
    return "YES", "Every done step that needs service has a service proof." if needed else "No done step needs a service proof."


def _check_quotes(db_path: str, case_id: str) -> tuple:
    """E6. Inputs: a database path and a matter. Outputs: (code check, evidence line). Errors: DC_ errors unchanged."""
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if not _table_exists(conn, "dc_drafts"):
            return "NOT CHECKED", "There is no document draft yet."
        row = conn.execute("SELECT draft_id FROM dc_drafts WHERE case_id = ? ORDER BY version DESC LIMIT 1", (case_id,)).fetchone()
    if row is None:
        return "NOT CHECKED", "There is no document draft yet."
    checks = creator.build_document_preview(db_path, row[0])["checks"]["quote_checks"]
    if not checks:
        return "NOT CHECKED", "The newest draft has no quotes to check."
    lost = [item["line"] for item in checks if item["status"] != "FOUND"]
    if lost:
        return "NO", f"{len(lost)} of {len(checks)} quotes were not found word for word."
    return "YES", f"All {len(checks)} quotes were found word for word."


def _print_text(case_id: str, items: list) -> str:
    """Lay the list out for printing. Inputs: a matter and the items. Outputs: the text. Errors: none."""
    lines = [f"Did we check everything? ({case_id})"]
    for item in items:
        lines.append(("[x] " if item["done"] else "[ ] ") + item["text"])
        if item["code_check"] is not None:
            lines.append(f"    Code check: {item['code_check']}. {item['evidence']}")
    lines += ["", core.LEGAL_INFORMATION_NOTICE]
    return "\n".join(lines)


def build_check_everything(db_path: str, case_id: str, map_id: str | None = None) -> dict:
    """Show the "did we check everything" list: the person's ticks beside what code can prove.

    Inputs: a database path, a registered matter id and, for the court-route checks, a map id. Seven base items
    E1 to E7 are kept as the matter's checklist "check-everything". E2, E3, E5 and E6 also carry a code check of YES,
    NO or NOT CHECKED with an evidence line; E1, E4 and E7 are for the person only. A code NO never ticks or unticks
    the person's box: both are shown.
    Outputs: {"items": [{"item_id", "text", "done", "code_check", "evidence"}], "done_count", "total",
    "code_checks_yes", "print_text", "notice"}.
    Errors: GD_UNKNOWN_MATTER; PE_ and RT_ errors from the route code unchanged.
    """
    if not _matter_registered(db_path, case_id):
        raise _bad("GD_UNKNOWN_MATTER", "that matter is not registered")
    state = ui.build_checklist_state(db_path, case_id, CHECKLIST_ID, CHECK_ITEMS)
    checks = {"E1": None, "E4": None, "E7": None}
    if map_id is None:
        for item_id in ("E2", "E3", "E5"):
            checks[item_id] = ("NOT CHECKED", NO_MAP_LINE)
    else:
        view = route.build_route_view(db_path, case_id, map_id)
        checks["E2"] = _check_route(view)
        checks["E3"] = _check_deadlines(db_path, case_id, map_id, view)
        checks["E5"] = _check_service(db_path, case_id, map_id, view)
    checks["E6"] = _check_quotes(db_path, case_id)
    items = []
    for item in state["items"]:
        found = checks.get(item["item_id"])
        code_check, evidence = found if found else (None, PERSON_ONLY_LINE if item["item_id"] in checks else "")
        items.append({"item_id": item["item_id"], "text": item["text"], "done": item["done"],
                      "code_check": code_check, "evidence": evidence})
    return {"items": items, "done_count": state["done_count"], "total": state["total"],
            "code_checks_yes": sum(1 for item in items if item["code_check"] == "YES"),
            "print_text": _print_text(case_id, items), "notice": core.LEGAL_INFORMATION_NOTICE}


def _reply(status: int, body: object) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, "body": data}


def _query_of(request: dict, keys: tuple) -> dict:
    """Inputs: a request and the exact query keys. Outputs: the query. Errors: ValueError for a missing or extra key."""
    query = request.get("query") or {}
    if not isinstance(query, dict) or set(query) != set(keys):
        raise ValueError("the request needs exactly these query keys: " + ", ".join(keys))
    return query


def _body_of(request: dict, keys: tuple) -> dict:
    """Inputs: a request and the exact body keys. Outputs: the body. Errors: ValueError for a missing or extra key."""
    body = request.get("body")
    if not isinstance(body, dict) or set(body) != set(keys):
        raise ValueError("the request needs exactly these keys: " + ", ".join(keys))
    return body


def _empty_as_none(value: object) -> object:
    """Inputs: a query value. Outputs: None for empty text, otherwise the value. Errors: none."""
    return None if value == "" else value


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/guide/.

    Inputs: the config (db_path) and a request {"method", "path" (after /api/legal/guide), "query", "body"}:
    POST questions, POST research, POST run_research, GET guide?case_id=&map_id=, GET check?case_id=&map_id= and
    POST checklist (a tick, an added line and so on, for the "did we check everything" list). An empty id in a GET
    query means no id.
    Outputs: {"http_status", "headers", "body"}; 400 for a ValueError, 404 for an unknown path, 405 for a wrong method.
    Errors: none raised for bad input.
    """
    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    gets, posts = ("/guide", "/check"), ("/questions", "/research", "/run_research", "/checklist")
    if path not in gets and path not in posts:
        return _reply(404, {"status": "NOT_FOUND", "reason": "no such guide address"})
    if not (method == "GET" and path in gets or method == "POST" and path in posts):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + str(method)})
    try:
        if path in gets:
            query = _query_of(request, ("case_id", "map_id"))
            case_id, map_id = _empty_as_none(query["case_id"]), _empty_as_none(query["map_id"])
            result = build_help_guide(db, case_id, map_id) if path == "/guide" else build_check_everything(db, case_id, map_id)
        elif path in ("/questions", "/research"):
            body = _body_of(request, ("paragraph", "scope", "scope_note"))
            make = generate_questions if path == "/questions" else generate_research_questions
            result = make(body["paragraph"], body["scope"], body["scope_note"])
        elif path == "/run_research":
            body = _body_of(request, ("case_id", "request", "settings"))
            result = run_research_question(db, body["case_id"], body["request"], body["settings"])
        else:
            body = _body_of(request, ("case_id", "map_id", "event", "at"))
            if not _matter_registered(db, body["case_id"]):
                raise _bad("GD_UNKNOWN_MATTER", "that matter is not registered")
            ui.record_checklist_event(db, body["case_id"], CHECKLIST_ID, body["event"], body["at"], CHECK_ITEMS)
            result = build_check_everything(db, body["case_id"], body["map_id"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)
