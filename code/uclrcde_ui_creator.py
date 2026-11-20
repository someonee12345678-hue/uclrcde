"""The document creator screen: preset questions, finish before AI, preview in legal form, print, local save, calendar reminder (Batch UI-2).

A person picks preset questions (and adds their own), answers them all, and sees the document laid
out like a court document. Quotes are checked by code against locked documents. An AI rewording
packet is prepared only when the person switches it on and every required question is answered;
the code never sends it and never calls an AI model. Nothing is written to a file: the browser
saves the text the server returns. Information only; this is not legal advice.

Inputs: a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with a DC_ code.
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
import uclrcde_filing as filing
import uclrcde_sources as sources

SCREEN_ID = "creator"
ANSWER_KINDS = ("TEXT", "DATE", "YES_NO", "LIST")
PRINT_VALUES = {"paper": "8.5 x 11 in", "margins_in": 1, "font_pt": 12, "line_spacing": 1.5}
NOT_CHECKED_SET_LINE = "NOT CHECKED: no person has reviewed this question set."
WARNING_TEMPLATE = "Question {id}: this reads like a prediction or advice. Courts expect facts. Change it if you can."
OWN_SECTION_ID = "own"
OWN_SECTION_HEADING = "Your own questions"
OWN_SECTION_MEANING = "Questions you added yourself."
SIGNATURE_LINE = "Signed: ____________   Date: ____________"
PACKET_LINES = (
    "Reword each numbered paragraph below in plain, respectful court language.",
    "Keep every fact, date, name, number and quoted word exactly as it is. Add nothing new.",
    'Keep the same numbers. After each paragraph write a line starting "Reason:" that says why you changed it, or "Reason: no change".',
    "Do not give legal advice or predict an outcome.",
)

DEFAULT_QUESTION_SET = {
    "set_id": "general-response", "title": "Response to a document", "document_kind": "Response to a document",
    "written_by": "CLAUDE", "written_on": "2026-11-20", "reviewed_by": None,
    "sections": [
        {"section_id": "history", "heading": "History", "meaning": "What happened, in date order.", "questions": [
            {"question_id": "H1", "text": "What happened, in date order? Put one event on each line.", "required": True, "answer": "LIST"},
            {"question_id": "H2", "text": "On what date did the most recent event happen?", "required": True, "answer": "DATE"}]},
        {"section_id": "context", "heading": "Context", "meaning": "Why this document is being made now.", "questions": [
            {"question_id": "C1", "text": "Which document are you answering or starting, and when did you receive it?", "required": True, "answer": "TEXT"},
            {"question_id": "C2", "text": "Which of its paragraphs do you agree with, disagree with, or not know about?", "required": True, "answer": "TEXT"}]},
        {"section_id": "remedy", "heading": "Remedy", "meaning": "What you are asking the court to order.", "questions": [
            {"question_id": "R1", "text": "What are you asking the court to order?", "required": True, "answer": "TEXT"},
            {"question_id": "R2", "text": "Is any part of what you ask for time-sensitive?", "required": False, "answer": "YES_NO"}]},
        {"section_id": "supporting", "heading": "Supporting documents", "meaning": "Which documents show each point.", "questions": [
            {"question_id": "S1", "text": "Which of your locked documents show each event? Write one per line as document id, a colon, then the exact words.", "required": True, "answer": "LIST"},
            {"question_id": "S2", "text": "Do you have any document that is not locked yet?", "required": False, "answer": "YES_NO"}]},
    ],
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dc_drafts (
    draft_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, version INTEGER NOT NULL, picked_json TEXT NOT NULL,
    answers_json TEXT NOT NULL, overrides_json TEXT NOT NULL, draft_sha256 TEXT NOT NULL, complete INTEGER NOT NULL,
    at TEXT NOT NULL, UNIQUE(case_id, version));
CREATE TABLE IF NOT EXISTS dc_rewording_checks (
    check_id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL, returned_sha256 TEXT NOT NULL,
    result_json TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dc_saved_copies (
    copy_id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL, text_sha256 TEXT NOT NULL, at TEXT NOT NULL);
"""
_ID = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_LETTERS = re.compile(r"^[A-Za-z]{1,8}$")
_SET_KEYS = {"set_id", "title", "document_kind", "written_by", "written_on", "reviewed_by", "sections"}
_SECTION_KEYS = {"section_id", "heading", "meaning", "questions"}
_QUESTION_KEYS = {"question_id", "text", "required", "answer"}
_PICK_KEYS = {"set_id", "document_kind", "sections", "question_count", "review_line"}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_QUOTED = re.compile(r'"([^"]+)"|\u201c([^\u201d]+)\u201d')
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: a DC_ code and a detail. Outputs: a ValueError. Errors: none."""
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
    return isinstance(value, str) and low <= len(value) <= high and bool(value.strip())


def _check_time(at: object) -> str:
    """Inputs: a time. Outputs: the same text. Errors: DC_BAD_TIME without an offset."""
    if not isinstance(at, str):
        raise _bad("DC_BAD_TIME", "the time must be text with an offset")
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        raise _bad("DC_BAD_TIME", "the time must be ISO 8601 with an offset") from None
    if moment.tzinfo is None:
        raise _bad("DC_BAD_TIME", "the time needs an offset such as -08:00")
    return at


def _open(db_path: str):
    """Inputs: a database path. Outputs: an open connection with this batch's tables. Errors: ValueError."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _clerk_ok(text: str) -> bool:
    """Inputs: non-blank text. Outputs: True when the clerk check accepts it. Errors: none."""
    return clerk.check_clerk_text(text).get("status") == "CLERK_SAFE"


def _review_line(reviewed_by: object) -> str:
    """Inputs: the reviewer letters or None. Outputs: the review line. Errors: none."""
    return NOT_CHECKED_SET_LINE if reviewed_by is None else f"Reviewed by {reviewed_by}."


# ---------------------------------------------------------------- UI-2-01

def _check_question(item: object, seen: set) -> dict:
    """Inputs: a question and the ids seen. Outputs: a clean copy. Errors: DC_BAD_SET or DC_NOT_CLERK."""
    if not isinstance(item, dict) or set(item) != _QUESTION_KEYS:
        raise _bad("DC_BAD_SET", "each question needs exactly question_id, text, required and answer")
    if not isinstance(item["question_id"], str) or not _ID.match(item["question_id"]):
        raise _bad("DC_BAD_SET", "a question id is 1-40 letters, digits, dots, dashes or underscores")
    if item["question_id"] in seen:
        raise _bad("DC_BAD_SET", f"the question id {item['question_id']} is repeated")
    if not _text(item["text"], 1, 300):
        raise _bad("DC_BAD_SET", "a question text is 1-300 characters")
    if not isinstance(item["required"], bool) or item["answer"] not in ANSWER_KINDS:
        raise _bad("DC_BAD_SET", "required is true or false and answer is TEXT, DATE, YES_NO or LIST")
    if not _clerk_ok(item["text"]):
        raise _bad("DC_NOT_CLERK", f"question {item['question_id']} reads like advice or a prediction")
    seen.add(item["question_id"])
    return {key: item[key] for key in ("question_id", "text", "required", "answer")}


def _check_set(value: object) -> dict:
    """Inputs: a question set dict. Outputs: a clean deep copy. Errors: DC_BAD_SET or DC_NOT_CLERK."""
    if not isinstance(value, dict) or set(value) != _SET_KEYS:
        raise _bad("DC_BAD_SET", "a question set needs exactly " + ", ".join(sorted(_SET_KEYS)))
    if not isinstance(value["set_id"], str) or not _ID.match(value["set_id"]):
        raise _bad("DC_BAD_SET", "the set id is 1-40 letters, digits, dots, dashes or underscores")
    if not _text(value["title"], 1, 80) or not _text(value["document_kind"], 1, 60):
        raise _bad("DC_BAD_SET", "the title is 1-80 characters and the document kind is 1-60")
    if not isinstance(value["written_by"], str) or not _LETTERS.match(value["written_by"]):
        raise _bad("DC_BAD_SET", "written_by is 1-8 letters")
    if _real_date(value["written_on"]) is None:
        raise _bad("DC_BAD_SET", "written_on is a real date written YYYY-MM-DD")
    reviewer = value["reviewed_by"]
    if reviewer is not None and (not isinstance(reviewer, str) or not _LETTERS.match(reviewer)):
        raise _bad("DC_BAD_SET", "reviewed_by is null or 1-8 letters")
    sections = value["sections"]
    if not isinstance(sections, list) or not 1 <= len(sections) <= 6:
        raise _bad("DC_BAD_SET", "a set has 1 to 6 sections")
    seen_questions: set = set()
    seen_sections: set = set()
    clean_sections = []
    total = 0
    for section in sections:
        if not isinstance(section, dict) or set(section) != _SECTION_KEYS:
            raise _bad("DC_BAD_SET", "each section needs exactly section_id, heading, meaning and questions")
        if not isinstance(section["section_id"], str) or not _ID.match(section["section_id"]) or section["section_id"] in seen_sections:
            raise _bad("DC_BAD_SET", "a section id is missing, badly formed or repeated")
        seen_sections.add(section["section_id"])
        if not _text(section["heading"], 1, 80) or not _text(section["meaning"], 1, 300):
            raise _bad("DC_BAD_SET", "a heading is 1-80 characters and a meaning is 1-300")
        if not isinstance(section["questions"], list):
            raise _bad("DC_BAD_SET", "a section's questions are a list")
        questions = [_check_question(item, seen_questions) for item in section["questions"]]
        total += len(questions)
        clean_sections.append({"section_id": section["section_id"], "heading": section["heading"],
                               "meaning": section["meaning"], "questions": questions})
    if not 1 <= total <= 10:
        raise _bad("DC_BAD_SET", "a set has 1 to 10 questions in all")
    for text in (value["title"], value["document_kind"]) + tuple(s["heading"] for s in clean_sections) + tuple(s["meaning"] for s in clean_sections):
        if not _clerk_ok(text):
            raise _bad("DC_NOT_CLERK", "a title, heading or meaning reads like advice or a prediction")
    return {"set_id": value["set_id"], "title": value["title"], "document_kind": value["document_kind"],
            "written_by": value["written_by"], "written_on": value["written_on"], "reviewed_by": reviewer,
            "sections": clean_sections}


def load_question_set(set_json: str) -> dict:
    """Read and check one question set.

    Inputs: JSON text of a set: set_id, title, document_kind, written_by, written_on, reviewed_by and 1-6 sections holding 1-10 questions in all.
    Outputs: the set as a dict, each text having passed the clerk check.
    Errors: DC_BAD_SET for bad JSON or shape, more than 10 questions or a repeated id; DC_NOT_CLERK for advice-like text.
    """
    if not isinstance(set_json, str):
        raise _bad("DC_BAD_SET", "the set must be JSON text")
    try:
        value = json.loads(set_json)
    except ValueError:
        raise _bad("DC_BAD_SET", "the set is not valid JSON") from None
    return _check_set(value)


def pick_questions(question_set: dict, picked_ids: list, own_questions: list) -> dict:
    """Keep the picked preset questions in set order and add the person's own.

    Inputs: a loaded question set, the picked question ids (1 or more) and 0-10 own questions (1-300 characters each).
    Outputs: {"set_id", "document_kind", "sections", "question_count", "review_line"}; own questions are OWN1, OWN2... in a last section.
    Errors: DC_BAD_SET for a bad set; DC_BAD_PICK for none picked, an unknown or repeated id, too many or empty own questions; DC_NOT_CLERK for an advice-like own question.
    """
    clean = _check_set(question_set)
    if not isinstance(picked_ids, list) or not picked_ids or not all(isinstance(i, str) for i in picked_ids):
        raise _bad("DC_BAD_PICK", "pick at least one question id")
    known = {q["question_id"] for s in clean["sections"] for q in s["questions"]}
    if len(set(picked_ids)) != len(picked_ids) or not set(picked_ids) <= known:
        raise _bad("DC_BAD_PICK", "a picked id is unknown or repeated")
    if not isinstance(own_questions, list) or len(own_questions) > 10:
        raise _bad("DC_BAD_PICK", "add at most 10 questions of your own")
    for text in own_questions:
        if not _text(text, 1, 300):
            raise _bad("DC_BAD_PICK", "an own question is 1-300 characters and not empty")
    for text in own_questions:
        if not _clerk_ok(text):
            raise _bad("DC_NOT_CLERK", "an own question reads like advice or a prediction")
    sections = []
    for section in clean["sections"]:
        kept = [q for q in section["questions"] if q["question_id"] in picked_ids]
        if kept:
            sections.append({**section, "questions": kept})
    if own_questions:
        sections.append({"section_id": OWN_SECTION_ID, "heading": OWN_SECTION_HEADING, "meaning": OWN_SECTION_MEANING,
                         "questions": [{"question_id": f"OWN{n}", "text": text, "required": True, "answer": "TEXT"}
                                       for n, text in enumerate(own_questions, 1)]})
    return {"set_id": clean["set_id"], "document_kind": clean["document_kind"], "sections": sections,
            "question_count": sum(len(s["questions"]) for s in sections), "review_line": _review_line(clean["reviewed_by"])}


# ---------------------------------------------------------------- UI-2-02

def _check_picked(picked: object) -> dict:
    """Inputs: a pick result. Outputs: the same dict once its shape is checked. Errors: DC_BAD_ANSWERS."""
    if not isinstance(picked, dict) or set(picked) != _PICK_KEYS or not isinstance(picked["sections"], list):
        raise _bad("DC_BAD_ANSWERS", "picked must be the result of picking questions")
    seen: set = set()
    for section in picked["sections"]:
        if not isinstance(section, dict) or not isinstance(section.get("questions"), list) or not _text(section.get("heading"), 1, 80):
            raise _bad("DC_BAD_ANSWERS", "picked has a section that is not shaped like a creator section")
        for item in section["questions"]:
            if not isinstance(item, dict) or set(item) != _QUESTION_KEYS or item["answer"] not in ANSWER_KINDS \
                    or not isinstance(item["question_id"], str) or item["question_id"] in seen:
                raise _bad("DC_BAD_ANSWERS", "picked has a question that is not shaped like a creator question")
            seen.add(item["question_id"])
    if not seen or picked["question_count"] != len(seen):
        raise _bad("DC_BAD_ANSWERS", "picked has no questions or a wrong question count")
    return picked


def _questions_of(picked: dict) -> list:
    """Inputs: a pick result. Outputs: its questions in order. Errors: none."""
    return [q for s in picked["sections"] for q in s["questions"]]


def _clean_answer(question_id: str, kind: str, value: object) -> object:
    """Inputs: a question id, its kind and a value. Outputs: the cleaned value. Errors: DC_BAD_ANSWERS."""
    if kind == "TEXT":
        if _text(value, 1, 4000):
            return value
    elif kind == "DATE":
        if _real_date(value) is not None:
            return value
    elif kind == "YES_NO":
        if value in ("YES", "NO"):
            return value
    else:
        lines = value.split("\n") if isinstance(value, str) else value
        if isinstance(lines, list):
            lines = [line for line in lines if not isinstance(line, str) or line.strip()]
            if 1 <= len(lines) <= 30 and all(_text(line, 1, 300) and "\n" not in line for line in lines):
                return list(lines)
    raise _bad("DC_BAD_ANSWERS", f"the answer to {question_id} is not a valid {kind} answer")


def _missing_ids(picked: dict, answers: dict) -> list:
    """Inputs: a pick result and answers. Outputs: the required question ids with no answer, in order. Errors: none."""
    return [q["question_id"] for q in _questions_of(picked) if q["required"] and q["question_id"] not in answers]


def record_creator_draft(db_path: str, case_id: str, picked: dict, answers: dict, at: str) -> dict:
    """Keep a new version of a draft and say what is still missing.

    Inputs: a database path, a registered matter id, the pick result, answers {question id: value} and a time with an offset.
    Outputs: {"draft_id", "version", "complete", "missing", "warnings"}; a new version is added each time, never overwritten.
    Errors: DC_BAD_TIME; DC_UNKNOWN_MATTER; DC_BAD_ANSWERS for an unknown question id, a wrong kind of value or a bad pick.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        if not isinstance(case_id, str) or conn.execute("SELECT 1 FROM matters WHERE matter_id = ?", (case_id,)).fetchone() is None:
            raise _bad("DC_UNKNOWN_MATTER", "that matter is not registered")
        checked = _check_picked(picked)
        if not isinstance(answers, dict):
            raise _bad("DC_BAD_ANSWERS", "answers must be an object of question id to value")
        kinds = {q["question_id"]: q["answer"] for q in _questions_of(checked)}
        if not set(answers) <= set(kinds):
            raise _bad("DC_BAD_ANSWERS", "an answer names a question that was not picked")
        clean = {qid: _clean_answer(qid, kinds[qid], answers[qid]) for qid in kinds if qid in answers}
        missing = _missing_ids(checked, clean)
        warnings = []
        for qid in kinds:
            if qid not in clean:
                continue
            parts = clean[qid] if kinds[qid] == "LIST" else [clean[qid]] if kinds[qid] == "TEXT" else []
            if any(not _clerk_ok(part) for part in parts):
                warnings.append(WARNING_TEMPLATE.format(id=qid))
        row = conn.execute("SELECT MAX(version) FROM dc_drafts WHERE case_id = ?", (case_id,)).fetchone()
        version = (row[0] or 0) + 1
        digest = _sha(_canonical({"picked": checked, "answers": clean, "overrides": {}}))
        cursor = conn.execute(
            "INSERT INTO dc_drafts (case_id, version, picked_json, answers_json, overrides_json, draft_sha256, complete, at) "
            "VALUES (?, ?, ?, ?, '{}', ?, ?, ?)",
            (case_id, version, _canonical(checked), _canonical(clean), digest, 0 if missing else 1, at))
        conn.commit()
        draft_id = cursor.lastrowid
    return {"draft_id": draft_id, "version": version, "complete": not missing, "missing": missing, "warnings": warnings}


# ---------------------------------------------------------------- UI-2-03

def _draft_row(conn, draft_id: object) -> dict:
    """Inputs: a connection and a draft id. Outputs: the draft as a dict. Errors: DC_UNKNOWN_DRAFT."""
    row = None
    if _whole(draft_id):
        row = conn.execute("SELECT draft_id, case_id, version, picked_json, answers_json, overrides_json, complete "
                           "FROM dc_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
    if row is None:
        raise _bad("DC_UNKNOWN_DRAFT", "no draft has that id")
    return {"draft_id": row[0], "case_id": row[1], "version": row[2], "picked": json.loads(row[3]),
            "answers": json.loads(row[4]), "overrides": json.loads(row[5]), "complete": bool(row[6])}


def _blocks_of(conn, draft: dict) -> list:
    """Inputs: a connection and a draft dict. Outputs: the preview blocks in order. Errors: DC_UNKNOWN_MATTER."""
    matter = conn.execute("SELECT title, jurisdiction, court_level FROM matters WHERE matter_id = ?", (draft["case_id"],)).fetchone()
    if matter is None:
        raise _bad("DC_UNKNOWN_MATTER", "the draft's matter is not registered")
    blocks = [{"type": "heading", "text": f"{matter[1]} \u00b7 {matter[2]} \u00b7 {draft['case_id']}"},
              {"type": "title", "text": matter[0]},
              {"type": "kind", "text": draft["picked"]["document_kind"]}]
    number = 0
    for section in draft["picked"]["sections"]:
        added = False
        for question in section["questions"]:
            answer = draft["answers"].get(question["question_id"])
            if answer is None:
                continue
            if not added:
                blocks.append({"type": "section", "text": section["heading"]})
                added = True
            for item in (answer if isinstance(answer, list) else [answer]):
                number += 1
                blocks.append({"type": "paragraph", "number": number, "question_id": question["question_id"],
                               "text": draft["overrides"].get(str(number), item)})
    blocks.append({"type": "signature", "text": SIGNATURE_LINE})
    blocks.append({"type": "notice", "text": core.LEGAL_INFORMATION_NOTICE})
    return blocks


def _text_of(blocks: list) -> str:
    """Inputs: preview blocks. Outputs: their plain text, one block per line. Errors: none."""
    return "\n".join(f"{b['number']}. {b['text']}" if b["type"] == "paragraph" else b["text"] for b in blocks)


def build_document_preview(db_path: str, draft_id: int) -> dict:
    """Lay a draft out like a court document and check it by code.

    Inputs: a database path and a draft id (any version, complete or not).
    Outputs: {"blocks", "text", "text_sha256", "checks": {"filing", "quote_checks", "incomplete"}, "print", "preview_closed_by_default", ...}; nothing is sent or written.
    Errors: DC_UNKNOWN_DRAFT; DC_UNKNOWN_MATTER.
    """
    with closing(_open(db_path)) as conn:
        draft = _draft_row(conn, draft_id)
        blocks = _blocks_of(conn, draft)
    text = _text_of(blocks)
    points = [{"point": b["text"], "authorities": []} for b in blocks if b["type"] == "paragraph"]
    filing_result = filing.pre_filing_check(db_path, {"text": text, "doc_type": draft["picked"]["document_kind"], "points": points}, None)
    quote_checks = []
    source_lines = draft["answers"].get("S1") or []
    for line in source_lines:
        doc_id, _, words = line.partition(":")
        status = "NOT FOUND"
        if words.strip() and doc_id.strip():
            try:
                status = "FOUND" if sources.verify_quote_in_locked_document(db_path, doc_id.strip(), words.strip()).get("verified") else "NOT FOUND"
            except ValueError:
                status = "NOT FOUND"
        quote_checks.append({"line": line, "doc_id": doc_id.strip(), "quote": words.strip(), "status": status})
    return {"draft_id": draft["draft_id"], "version": draft["version"], "blocks": blocks, "text": text, "text_sha256": _sha(text),
            "checks": {"filing": filing_result, "quote_checks": quote_checks,
                       "incomplete": _missing_ids(draft["picked"], draft["answers"])},
            "print": dict(PRINT_VALUES), "preview_closed_by_default": True,
            "review_line": draft["picked"]["review_line"], "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- UI-2-04

def _check_settings(settings: object) -> bool:
    """Inputs: settings. Outputs: the AI switch. Errors: DC_BAD_SETTINGS."""
    if not isinstance(settings, dict) or set(settings) - {"ai_rewording"}:
        raise _bad("DC_BAD_SETTINGS", "settings is {} or {\"ai_rewording\": true or false}")
    switch = settings.get("ai_rewording", False)
    if not isinstance(switch, bool):
        raise _bad("DC_BAD_SETTINGS", "ai_rewording must be true or false")
    return switch


def build_rewording_packet(db_path: str, draft_id: int, settings: dict) -> dict:
    """Prepare the text a person may copy to an AI chat. Code never sends it.

    Inputs: a database path, a draft id and settings {} or {"ai_rewording": bool} (default false).
    Outputs: {"status": "OFF"} with a reason; {"status": "BLOCKED"} with a reason for an incomplete draft; or {"status": "READY", "packet_text", "packet_sha256", "tokens_estimate", "ai_used": False}.
    Errors: DC_BAD_SETTINGS; DC_UNKNOWN_DRAFT.
    """
    switch = _check_settings(settings)
    with closing(_open(db_path)) as conn:
        draft = _draft_row(conn, draft_id)
        blocks = _blocks_of(conn, draft)
    if not switch:
        return {"status": "OFF", "reason": "The AI switch is off. Nothing is prepared for an AI."}
    if not draft["complete"]:
        missing = ", ".join(_missing_ids(draft["picked"], draft["answers"]))
        return {"status": "BLOCKED", "reason": f"Finish every required question first: {missing}."}
    numbered = [f"{b['number']}. {b['text']}" for b in blocks if b["type"] == "paragraph"]
    packet = "\n".join(PACKET_LINES) + "\n\n" + "\n".join(numbered)
    return {"status": "READY", "packet_text": packet, "packet_sha256": _sha(packet),
            "tokens_estimate": -(-len(packet) // 4), "ai_used": False}


def _parse_return(returned_text: str) -> dict:
    """Inputs: a reply text. Outputs: {number: {"text", "reason"}} (first of each number). Errors: DC_BAD_RETURN."""
    items: dict = {}
    current = None
    in_reason = False
    for raw in returned_text.splitlines():
        line = raw.strip()
        numbered = re.match(r"^(\d+)[.)]\s*(.*)$", line)
        reason = re.match(r"^Reason:\s*(.*)$", line, re.IGNORECASE)
        if numbered:
            number = int(numbered.group(1))
            if number in items:
                current = None
                continue
            current = {"text": [numbered.group(2)], "reason": None}
            items[number] = current
            in_reason = False
        elif reason and current is not None:
            current["reason"] = [reason.group(1)]
            in_reason = True
        elif line and current is not None:
            current["reason" if in_reason else "text"].append(line)
    if not items:
        raise _bad("DC_BAD_RETURN", "no numbered paragraph was found in the reply")
    return {n: {"text": " ".join(p for p in item["text"] if p).strip(),
                "reason": None if item["reason"] is None else " ".join(p for p in item["reason"] if p).strip()}
            for n, item in items.items()}


def _new_fact(original: str, suggested: str) -> bool:
    """Inputs: an original paragraph and a suggestion. Outputs: True when the suggestion adds a number, quoted phrase or capitalised word. Errors: none."""
    if set(_NUMBER.findall(suggested)) - set(_NUMBER.findall(original)):
        return True
    for match in _QUOTED.finditer(suggested):
        if (match.group(1) or match.group(2)) not in original:
            return True
    known = {word.lower() for word in _WORD.findall(original)}
    return any(len(word) > 1 and word[0].isupper() and word.lower() not in known for word in _WORD.findall(suggested))


def check_returned_rewording(db_path: str, draft_id: int, returned_text: str) -> dict:
    """Check a pasted AI reply paragraph by paragraph and keep the check.

    Inputs: a database path, a draft id and the reply text: numbered paragraphs each followed by a Reason: line.
    Outputs: {"check_id", "draft_id", "paragraphs": [{"number", "original", "suggested", "reason", "changed", "flags"}], "ready_to_accept", "ai_used": False}.
    Errors: DC_UNKNOWN_DRAFT; DC_BAD_RETURN when the reply holds no numbered paragraph.
    """
    if not isinstance(returned_text, str) or not returned_text.strip():
        raise _bad("DC_BAD_RETURN", "the reply is empty")
    with closing(_open(db_path)) as conn:
        draft = _draft_row(conn, draft_id)
        originals = {b["number"]: b["text"] for b in _blocks_of(conn, draft) if b["type"] == "paragraph"}
        parsed = _parse_return(returned_text)
        paragraphs = []
        for number in sorted(set(originals) | set(parsed)):
            original = originals.get(number)
            item = parsed.get(number)
            suggested = item["text"] if item and item["text"] else None
            flags = []
            if original is None:
                flags.append("EXTRA")
            elif suggested is None:
                flags.append("MISSING")
            if suggested is not None:
                if not item["reason"]:
                    flags.append("NO_REASON")
                if original is not None and _new_fact(original, suggested):
                    flags.append("NEW_FACT")
                if not _clerk_ok(suggested):
                    flags.append("NOT_CLERK")
            paragraphs.append({"number": number, "original": original, "suggested": suggested,
                               "reason": item["reason"] if item else None,
                               "changed": suggested is not None and original is not None and suggested.split() != original.split(),
                               "flags": flags})
        ready = [p["number"] for p in paragraphs if p["changed"] and not p["flags"]]
        result = {"draft_id": draft["draft_id"], "paragraphs": paragraphs, "ready_to_accept": ready, "ai_used": False}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = conn.execute("INSERT INTO dc_rewording_checks (draft_id, returned_sha256, result_json, recorded_at) VALUES (?, ?, ?, ?)",
                              (draft["draft_id"], _sha(returned_text), _canonical(result), now))
        conn.commit()
    return {"check_id": cursor.lastrowid, **result}


def accept_rewording(db_path: str, draft_id: int, accepted: list, at: str) -> dict:
    """Record a new draft version with the accepted paragraphs in place of the originals.

    Inputs: a database path, a draft id, the accepted paragraph numbers (each ready to accept in the newest check) and a time with an offset.
    Outputs: {"draft_id", "version", "complete", "accepted"} of the new version; the answers are never changed.
    Errors: DC_BAD_TIME; DC_UNKNOWN_DRAFT; DC_NOT_READY for no check, no numbers or a number that is not ready to accept.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        draft = _draft_row(conn, draft_id)
        row = conn.execute("SELECT result_json FROM dc_rewording_checks WHERE draft_id = ? ORDER BY check_id DESC LIMIT 1",
                           (draft["draft_id"],)).fetchone()
        if row is None:
            raise _bad("DC_NOT_READY", "check a returned reply first")
        result = json.loads(row[0])
        if not isinstance(accepted, list) or not accepted or not all(_whole(n) for n in accepted) \
                or not set(accepted) <= set(result["ready_to_accept"]):
            raise _bad("DC_NOT_READY", "only paragraphs that are ready to accept can be accepted")
        suggestions = {p["number"]: p["suggested"] for p in result["paragraphs"]}
        overrides = copy.deepcopy(draft["overrides"])
        for number in sorted(set(accepted)):
            overrides[str(number)] = suggestions[number]
        version = conn.execute("SELECT MAX(version) FROM dc_drafts WHERE case_id = ?", (draft["case_id"],)).fetchone()[0] + 1
        digest = _sha(_canonical({"picked": draft["picked"], "answers": draft["answers"], "overrides": overrides}))
        cursor = conn.execute(
            "INSERT INTO dc_drafts (case_id, version, picked_json, answers_json, overrides_json, draft_sha256, complete, at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (draft["case_id"], version, _canonical(draft["picked"]), _canonical(draft["answers"]), _canonical(overrides),
             digest, 1 if draft["complete"] else 0, at))
        conn.commit()
    return {"draft_id": cursor.lastrowid, "version": version, "complete": draft["complete"], "accepted": sorted(set(accepted))}


# ---------------------------------------------------------------- UI-2-05

def build_saved_copy(db_path: str, draft_id: int, at: str) -> dict:
    """Return a draft's text with a file name, and record a receipt. The browser saves the file.

    Inputs: a database path, a draft id and a time with an offset.
    Outputs: {"file_name": "<case_id>-v<version>.txt", "text", "text_sha256"}.
    Errors: DC_BAD_TIME; DC_UNKNOWN_DRAFT.
    """
    _check_time(at)
    with closing(_open(db_path)) as conn:
        draft = _draft_row(conn, draft_id)
        text = _text_of(_blocks_of(conn, draft))
        digest = _sha(text)
        conn.execute("INSERT INTO dc_saved_copies (draft_id, text_sha256, at) VALUES (?, ?, ?)", (draft["draft_id"], digest, at))
        conn.commit()
    return {"file_name": re.sub(r"[^A-Za-z0-9._-]", "-", f"{draft['case_id']}-v{draft['version']}.txt"), "text": text, "text_sha256": digest}


def _escape(text: str) -> str:
    """Inputs: text. Outputs: the text escaped for iCalendar (RFC 5545). Errors: none."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list:
    """Inputs: one content line. Outputs: its parts folded at 75 octets (RFC 5545). Errors: none."""
    parts = []
    current = ""
    limit = 75
    for char in line:
        if len((current + char).encode("utf-8")) > limit:
            parts.append(current)
            current, limit = " " + char, 75
        else:
            current += char
    parts.append(current)
    return parts


def build_reminder_ics(title: str, on_date: str, note: str, made_at: str) -> dict:
    """Build an all-day calendar reminder the person opens in their own calendar app.

    Inputs: a title (1-200 characters), a real date, a note (text) and the time it was made, with an offset.
    Outputs: {"file_name": "reminder.ics", "text"} with CRLF line ends, lines folded at 75 octets and a one-day-before alarm.
    Errors: DC_BAD_REMINDER for a bad title, date, note or time.
    """
    day = _real_date(on_date)
    if not _text(title, 1, 200) or day is None or not isinstance(note, str) or len(note) > 2000:
        raise _bad("DC_BAD_REMINDER", "the title is 1-200 characters, the date is real and the note is text of at most 2000 characters")
    try:
        stamp = datetime.fromisoformat(made_at) if isinstance(made_at, str) else None
    except ValueError:
        stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise _bad("DC_BAD_REMINDER", "made_at needs an offset such as -08:00")
    uid = _sha(f"{title}|{on_date}|{note}")[:16] + "@uclrcde.local"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//UCLRCDE//Legal workspace//EN", "BEGIN:VEVENT", f"UID:{uid}",
        "DTSTAMP:" + stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "DTSTART;VALUE=DATE:" + day.strftime("%Y%m%d"), "DTEND;VALUE=DATE:" + (day + timedelta(days=1)).strftime("%Y%m%d"),
        "SUMMARY:" + _escape(title), "DESCRIPTION:" + _escape(note),
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + _escape(title), "TRIGGER:-P1D", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR"]
    return {"file_name": "reminder.ics", "text": "".join(part + "\r\n" for line in lines for part in _fold(line))}


def _reply(status: int, body: object) -> dict:
    """Inputs: a status and a JSON-ready body. Outputs: a reply dict. Errors: none."""
    data = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"http_status": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, "body": data}


def _query_of(request: dict, required: tuple) -> dict:
    """Inputs: a request and the exact query keys. Outputs: the query. Errors: ValueError for a missing or extra key."""
    query = request.get("query") or {}
    if not isinstance(query, dict) or set(query) != set(required):
        raise ValueError("the request needs exactly these query keys: " + (", ".join(required) or "none"))
    return query


def _body_of(request: dict, keys: tuple) -> dict:
    """Inputs: a request and the exact body keys. Outputs: the body. Errors: ValueError for a missing or extra key."""
    body = request.get("body")
    if not isinstance(body, dict) or set(body) != set(keys):
        raise ValueError("the request needs exactly these keys: " + ", ".join(keys))
    return body


def handle_screen_request(config: dict, request: dict) -> dict:
    """Answer one request under /api/legal/creator/.

    Inputs: the config (db_path) and a request {"method", "path" (after /api/legal/creator), "query", "body"}:
    GET sets, POST pick, POST draft, GET preview, POST packet, POST return, POST accept, POST save and POST reminder.
    Outputs: {"http_status", "headers", "body"}; 400 for a ValueError, 404 for an unknown path, 405 for a wrong method.
    Errors: none raised for bad input.
    """
    db = config["db_path"]
    method, path = request.get("method"), request.get("path")
    gets, posts = ("/sets", "/preview"), ("/pick", "/draft", "/packet", "/return", "/accept", "/save", "/reminder")
    if path not in gets and path not in posts:
        return _reply(404, {"status": "NOT_FOUND", "reason": "no such creator address"})
    if not (method == "GET" and path in gets or method == "POST" and path in posts):
        return _reply(405, {"status": "REFUSED", "reason": "that address does not take " + str(method)})
    try:
        if path == "/sets":
            _query_of(request, ())
            result = {"sets": [load_question_set(_canonical(DEFAULT_QUESTION_SET))]}
        elif path == "/preview":
            draft_id = _query_of(request, ("draft_id",))["draft_id"]
            if not isinstance(draft_id, str) or not draft_id.isascii() or not draft_id.isdigit():
                raise _bad("DC_UNKNOWN_DRAFT", "the draft id is digits only")
            result = build_document_preview(db, int(draft_id))
        elif path == "/pick":
            body = _body_of(request, ("question_set", "picked_ids", "own_questions"))
            result = pick_questions(body["question_set"], body["picked_ids"], body["own_questions"])
        elif path == "/draft":
            body = _body_of(request, ("case_id", "picked", "answers", "at"))
            result = record_creator_draft(db, body["case_id"], body["picked"], body["answers"], body["at"])
        elif path == "/packet":
            body = _body_of(request, ("draft_id", "settings"))
            result = build_rewording_packet(db, body["draft_id"], body["settings"])
        elif path == "/return":
            body = _body_of(request, ("draft_id", "returned_text"))
            result = check_returned_rewording(db, body["draft_id"], body["returned_text"])
        elif path == "/accept":
            body = _body_of(request, ("draft_id", "accepted", "at"))
            result = accept_rewording(db, body["draft_id"], body["accepted"], body["at"])
        elif path == "/save":
            body = _body_of(request, ("draft_id", "at"))
            result = build_saved_copy(db, body["draft_id"], body["at"])
        else:
            body = _body_of(request, ("title", "on_date", "note", "made_at"))
            result = build_reminder_ics(body["title"], body["on_date"], body["note"], body["made_at"])
    except ValueError as error:
        return _reply(400, {"status": "ERROR", "reason": str(error)})
    return _reply(200, result)
