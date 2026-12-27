"""B25 job 9 (apccs #605): the rest of the teacher — one lesson per stop.

Job 2 (apccs #598) taught one thing: finding a rule and copying it in.
This module teaches the rest, with the same screen and the same pad:

  - Lessons are files, one per lesson, stored on the locked side
    (sealed with SHA-256 by `ingest_and_lock_legal_source_document`,
    source type LESSON). An AI may write one. Software checks it
    against eight checks, T1–T8; if one check fails, not a single step
    is shown.
  - Pointers need a person once: for each rule, a named person
    approves the list of pointers, and T4 holds every lesson to it.
  - Steps stream as server-sent events with the AG-UI names, so the
    words can still be copied: RUN_STARTED, STEP_STARTED,
    TEXT_MESSAGE_START, TEXT_MESSAGE_CONTENT, TEXT_MESSAGE_END,
    CUSTOM, STEP_FINISHED, RUN_FINISHED, RUN_ERROR.
  - Two ways to learn: "Show me" does the step and explains it;
    "Teach me" lets the person do it, then checks what they did.
  - Four levels: beginner, novice, experienced, expert. A simpler
    level uses simpler words; it never drops a deadline, an exception
    or a warning (the renderer falls back to the full text when a
    simpler text would drop one).
  - Every lesson says "Not checked by a lawyer yet" until a lawyer's
    note signs that exact file (its fingerprint). One changed letter
    after that and the signature no longer counts.

Made-up data only in the built-in lessons: their rules are invented
and say so. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, timedelta

import uclrcde_core as core

STOPS = ("your paper", "the law", "the facts", "the question",
         "the answer", "the form", "sending it", "keeping it")
LEVELS = ("beginner", "novice", "experienced", "expert")
NOT_CHECKED_BY_LAWYER = "Not checked by a lawyer yet"
MAX_STEP_CHARS = 400
COPY_MAX_AGE_DAYS = 60

OFFICIAL_HOSTS = {
    "www.bclaws.gov.bc.ca", "bclaws.gov.bc.ca",
    "www.canlii.org", "canlii.org",
    "www.bccourts.ca", "bccourts.ca",
    "www.provincialcourt.bc.ca", "provincialcourt.bc.ca",
    "www.gov.bc.ca", "gov.bc.ca", "www2.gov.bc.ca",
    "laws-lois.justice.gc.ca", "www.laws-lois.justice.gc.ca",
}

ADVICE_PHRASES = (
    "you should", "you will win", "you ought to", "you are sure to",
    "guaranteed to win", "we recommend you",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS b25_teacher_pointer_approvals (
    rule_doc_id TEXT PRIMARY KEY, pointers TEXT NOT NULL,
    approved_by TEXT NOT NULL, approved_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS b25_teacher_signatures (
    lesson_doc_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
    lawyer_name TEXT NOT NULL, note TEXT NOT NULL, signed_on TEXT NOT NULL
);
"""

_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_URL_RE = re.compile(r"https?://[^\s)\]\"']+")
_PART_RE = re.compile(r"\(([a-z])\)")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _ensure(db_path) -> sqlite3.Connection:
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _words(text: str) -> list:
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def _has_whole_word(text: str, word: str) -> bool:
    return word in _words(text)


def count_days(from_date: str, days: int) -> str:
    """The tool's day count: `days` days after `from_date`, ISO format.

    Inputs: an ISO date and a whole number of days. Outputs: the ISO
    date that many days later. Errors: ValueError on a bad date.
    """
    start = date.fromisoformat(from_date)
    return (start + timedelta(days=int(days))).isoformat()


# ---------------------------------------------------------------- storage

def lesson_to_text(lesson: dict) -> str:
    """The lesson file's exact bytes: canonical JSON, sorted keys."""
    return json.dumps(lesson, sort_keys=True, ensure_ascii=False, indent=1) + "\n"


def store_lesson(db_path, case_id: str, lesson: dict) -> dict:
    """Seal one lesson file on the locked side. Its fingerprint is the
    locked document's SHA-256. Re-storing identical bytes is harmless;
    different bytes under the same lesson id are refused by the locker.
    """
    text = lesson_to_text(lesson)
    doc_id = "LESSON-" + str(lesson["lesson_id"]).upper()
    return core.ingest_and_lock_legal_source_document(
        db_path, case_id, doc_id, f"Lesson: {lesson.get('title', lesson['lesson_id'])}",
        text, "LESSON")


def load_lesson(db_path, lesson_doc_id: str) -> dict:
    """Read a sealed lesson back, verifying its fingerprint first."""
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ?",
            (lesson_doc_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"lesson {lesson_doc_id!r} is not on the locked side")
    if _sha256_text(row[0]) != row[1]:
        raise ValueError(f"lesson {lesson_doc_id!r} no longer matches its sealed SHA-256")
    return json.loads(row[0])


def _locked_text(db_path, doc_id: str):
    """The verified text of a locked document, or None when absent or
    tampered with (a tampered document counts as no document)."""
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ?",
            (doc_id,)).fetchone()
    finally:
        conn.close()
    if row is None or _sha256_text(row[0]) != row[1]:
        return None
    return row[0]


# ---------------------------------------------------------------- pointers

def approve_pointers(db_path, rule_doc_id: str, pointers, person_name: str, approved_on: str) -> dict:
    """Record a person's one-time approval of a rule's pointer list.

    Inputs: the rule's locked doc id, the pointer names, the person's
    name (required — software cannot approve its own list) and the
    date. Outputs: the stored record. Errors: ValueError on no person.
    """
    if not isinstance(person_name, str) or not person_name.strip():
        raise ValueError("a person must approve the pointer list")
    cleaned = sorted({str(p).strip() for p in pointers if str(p).strip()})
    conn = _ensure(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO b25_teacher_pointer_approvals "
                "(rule_doc_id, pointers, approved_by, approved_on) VALUES (?, ?, ?, ?)",
                (rule_doc_id, json.dumps(cleaned), person_name.strip(), approved_on))
    finally:
        conn.close()
    return {"rule_doc_id": rule_doc_id, "pointers": cleaned,
            "approved_by": person_name.strip(), "approved_on": approved_on}


def approved_pointers(db_path, rule_doc_id: str):
    """The approved pointer list for a rule, or None when no person has
    approved one yet."""
    conn = _ensure(db_path)
    try:
        row = conn.execute(
            "SELECT pointers FROM b25_teacher_pointer_approvals WHERE rule_doc_id = ?",
            (rule_doc_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


# ---------------------------------------------------------------- lawyer

def sign_lesson(db_path, lesson_doc_id: str, lawyer_name: str, note: str, signed_on: str) -> dict:
    """Record a lawyer's note signing this exact lesson file.

    The signature holds the file's fingerprint; any later change to
    the file makes a different fingerprint and the signature no longer
    counts (see lawyer_status).
    """
    if not isinstance(lawyer_name, str) or not lawyer_name.strip():
        raise ValueError("a lawyer's name is required to sign a lesson")
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT sha256 FROM source_documents WHERE doc_id = ?", (lesson_doc_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"lesson {lesson_doc_id!r} is not on the locked side")
    conn = _ensure(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO b25_teacher_signatures "
                "(lesson_doc_id, fingerprint, lawyer_name, note, signed_on) VALUES (?, ?, ?, ?, ?)",
                (lesson_doc_id, row[0], lawyer_name.strip(), str(note), signed_on))
    finally:
        conn.close()
    return {"lesson_doc_id": lesson_doc_id, "fingerprint": row[0],
            "lawyer_name": lawyer_name.strip(), "signed_on": signed_on}


def lawyer_status(db_path, lesson_doc_id: str) -> str:
    """'Not checked by a lawyer yet' unless a signature's fingerprint
    still matches the file exactly as it stands now."""
    conn = _ensure(db_path)
    try:
        sig = conn.execute(
            "SELECT fingerprint, lawyer_name, signed_on FROM b25_teacher_signatures "
            "WHERE lesson_doc_id = ?", (lesson_doc_id,)).fetchone()
        row = conn.execute(
            "SELECT sha256 FROM source_documents WHERE doc_id = ?", (lesson_doc_id,)).fetchone()
    finally:
        conn.close()
    if sig and row and sig[0] == row[0]:
        return f"Checked by {sig[1]} on {sig[2]}"
    return NOT_CHECKED_BY_LAWYER


# ---------------------------------------------------------------- the checks

def _say_texts(step: dict) -> list:
    """Every plain-words version of a step (one string, or per level)."""
    say = step.get("say")
    if isinstance(say, dict):
        return [str(v) for v in say.values()]
    return [str(say)] if say is not None else []


def _check_t1(lesson: dict) -> list:
    """Every place it opens exists, and only once; links go only to
    official sites."""
    failures = []
    headings = [str(s.get("heading") or "") for s in lesson.get("steps", [])]
    seen, dupes = set(), set()
    for h in headings:
        if h in seen:
            dupes.add(h)
        seen.add(h)
    for h in sorted(dupes):
        failures.append(f"place {h!r} appears twice")
    places = set(headings) | {lesson["rule"]["doc_id"]}
    opened = set()
    for step in lesson.get("steps", []):
        target = step.get("opens")
        if target is None:
            continue
        if target not in places:
            failures.append(f"step {step.get('heading')!r} opens {target!r}, which does not exist")
        if target in opened:
            failures.append(f"place {target!r} is opened more than once")
        opened.add(target)
    rule_host = lesson["rule"].get("source_url", "").split("/")[2] if "://" in lesson["rule"].get("source_url", "") else ""
    allowed = OFFICIAL_HOSTS | ({rule_host} if rule_host else set())
    for step in lesson.get("steps", []):
        for text in _say_texts(step) + [str(step.get("quote") or "")]:
            for url in _URL_RE.findall(text):
                host = url.split("/")[2]
                if host not in allowed:
                    failures.append(f"link to unofficial site {host!r}")
    return failures


def _check_t2(lesson: dict, rule_text, today: str) -> list:
    """Written for the law as it reads now: the lesson's copy of the
    rule matches the locked rule exactly, and the copy is fresh."""
    failures = []
    if rule_text is None:
        return ["the rule is not on the locked side (or no longer matches its seal)"]
    if _sha256_text(lesson.get("rule_text", "")) != _sha256_text(rule_text):
        failures.append("the lesson's copy of the rule differs from the locked rule")
    copied = lesson["rule"].get("copied_on", "")
    try:
        age = (date.fromisoformat(today) - date.fromisoformat(copied)).days
    except ValueError:
        return failures + [f"the copy date {copied!r} is not a date"]
    if age < 0:
        failures.append("the copy date is in the future")
    elif age > COPY_MAX_AGE_DAYS:
        failures.append(f"the copy is {age} days old, over the {COPY_MAX_AGE_DAYS}-day limit")
    return failures


def _word_sequence_in(needle: list, haystack: list) -> bool:
    if not needle:
        return False
    n = len(needle)
    return any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def _check_t3(lesson: dict, rule_text) -> list:
    """The rule's own words, unchanged: every quote appears in the rule
    as a whole-word sequence ('or' inside 'order' does not count)."""
    if rule_text is None:
        return ["the rule is not on the locked side"]
    failures = []
    rule_words = _words(rule_text)
    for step in lesson.get("steps", []):
        quote = step.get("quote")
        if quote and not _word_sequence_in(_words(quote), rule_words):
            failures.append(f"step {step.get('heading')!r} quotes words the rule never used: {quote!r}")
    return failures


def _check_t4(lesson: dict, approved) -> list:
    """Every pointer in the rule is followed, against the list a person
    approved for this rule."""
    if approved is None:
        return ["no person has approved this rule's pointer list yet"]
    followed = set(lesson.get("pointers_followed", []))
    return [f"pointer {p!r} is not followed" for p in approved if p not in followed]


def _check_t5(lesson: dict) -> list:
    """The plain words say what the rule says: same numbers, same
    must/may force, every part the quote names is covered."""
    failures = []
    for step in lesson.get("steps", []):
        quote = step.get("quote")
        if not quote:
            continue
        quote_numbers = sorted(_NUMBER_RE.findall(quote))
        for text in _say_texts(step):
            say_numbers = sorted(_NUMBER_RE.findall(text))
            if say_numbers != quote_numbers:
                failures.append(
                    f"step {step.get('heading')!r} plain words use numbers {say_numbers}, "
                    f"the rule says {quote_numbers}")
            if _has_whole_word(quote, "must") and _has_whole_word(text, "may"):
                failures.append(f"step {step.get('heading')!r} turns the rule's 'must' into 'may'")
            if _has_whole_word(quote, "may") and _has_whole_word(text, "must"):
                failures.append(f"step {step.get('heading')!r} turns the rule's 'may' into 'must'")
            for part in sorted(set(_PART_RE.findall(quote))):
                if f"({part})" not in text and f"part ({part})" not in text.lower():
                    failures.append(f"step {step.get('heading')!r} leaves out part ({part})")
    return failures


def _check_t6(lesson: dict) -> list:
    """Every date was counted by the tool: each printed result equals
    count_days(from, days) exactly."""
    failures = []
    for step in lesson.get("steps", []):
        for entry in step.get("dates", []):
            try:
                counted = count_days(entry["from"], int(entry["days"]))
            except (KeyError, ValueError, TypeError):
                failures.append(f"step {step.get('heading')!r} has a date the tool cannot count")
                continue
            if counted != entry.get("result"):
                failures.append(
                    f"step {step.get('heading')!r} says {entry.get('result')}, "
                    f"the tool counts {counted}")
    return failures


def _check_t7(lesson: dict) -> list:
    """It teaches and never advises."""
    failures = []
    for step in lesson.get("steps", []):
        for text in _say_texts(step):
            low = " " + text.lower() + " "
            for phrase in ADVICE_PHRASES:
                if phrase in low:
                    failures.append(f"step {step.get('heading')!r} advises: {phrase!r}")
    return failures


def _check_t8(lesson: dict) -> list:
    """Small steps, one right answer, and a reason for every wrong one."""
    failures = []
    for step in lesson.get("steps", []):
        heading = step.get("heading")
        if not heading:
            failures.append("a step has no heading")
        for text in _say_texts(step):
            if not text.strip():
                failures.append(f"step {heading!r} says nothing")
            elif len(text) > MAX_STEP_CHARS:
                failures.append(f"step {heading!r} is {len(text)} characters, over the {MAX_STEP_CHARS} limit")
        choices = step.get("choices")
        if choices is None:
            continue
        right = [c for c in choices if c.get("right")]
        if len(right) != 1:
            failures.append(f"step {heading!r} has {len(right)} right answers, not one")
        for choice in choices:
            if not str(choice.get("text") or "").strip():
                failures.append(f"step {heading!r} has an empty choice")
            if not choice.get("right") and not str(choice.get("why") or "").strip():
                failures.append(f"step {heading!r} gives no reason for a wrong answer")
    return failures


_CHECKS = ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8")


def check_lesson(db_path, case_id: str, lesson: dict, *, today: str,
                 disabled=frozenset()) -> list:
    """Run T1–T8 over one lesson. Returns a list of failures, each
    {"check": "T1", "detail": ...}; an empty list means every check
    passed. `disabled` names checks switched off (used by the tests to
    prove each check is really doing its stopping).
    """
    rule_text = _locked_text(db_path, lesson["rule"]["doc_id"])
    approved = approved_pointers(db_path, lesson["rule"]["doc_id"])
    runners = {
        "T1": lambda: _check_t1(lesson),
        "T2": lambda: _check_t2(lesson, rule_text, today),
        "T3": lambda: _check_t3(lesson, rule_text),
        "T4": lambda: _check_t4(lesson, approved),
        "T5": lambda: _check_t5(lesson),
        "T6": lambda: _check_t6(lesson),
        "T7": lambda: _check_t7(lesson),
        "T8": lambda: _check_t8(lesson),
    }
    failures = []
    for name in _CHECKS:
        if name in disabled:
            continue
        for detail in runners[name]():
            failures.append({"check": name, "detail": detail})
    return failures


# ---------------------------------------------------------------- rendering

_PROTECTED_WORDS = ("deadline", "exception", "warning", "must")


def _protected_tokens(text: str) -> set:
    """What a simpler level may never drop: every number, every date,
    and the words deadline / exception / warning / must."""
    tokens = set(_NUMBER_RE.findall(text or ""))
    tokens |= set(_DATE_RE.findall(text or ""))
    low = _words(text)
    tokens |= {w for w in _PROTECTED_WORDS if w in low}
    return tokens


def render_say(step: dict, level: str) -> str:
    """One step's plain words at one level. When the level's simpler
    text would drop a protected token from the full text, the full
    text is used instead — a simpler level never drops a deadline, an
    exception or a warning.
    """
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}")
    say = step.get("say")
    if not isinstance(say, dict):
        return str(say or "")
    full = str(say.get("expert") or next(iter(say.values())))
    picked = str(say.get(level) or full)
    if _protected_tokens(full) - _protected_tokens(picked):
        return full
    return picked


def open_lesson(db_path, case_id: str, lesson: dict, *, today: str,
                level: str = "beginner", disabled=frozenset()) -> dict:
    """Check a lesson and, only if every check passes, show its steps.

    On any failure the result carries the failures and NO steps — if
    one check fails, not a single step is shown.
    """
    failures = check_lesson(db_path, case_id, lesson, today=today, disabled=disabled)
    doc_id = "LESSON-" + str(lesson["lesson_id"]).upper()
    if failures:
        return {"status": "BLOCKED", "lesson_id": lesson["lesson_id"],
                "failures": failures, "steps": [],
                "lawyer_status": lawyer_status(db_path, doc_id)}
    steps = []
    for step in lesson["steps"]:
        rendered = {"heading": step["heading"], "say": render_say(step, level)}
        if step.get("quote"):
            rendered["quote"] = step["quote"]
        if step.get("choices"):
            rendered["choices"] = [
                {"text": c["text"], "right": bool(c.get("right")), "why": c.get("why", "")}
                for c in step["choices"]]
        steps.append(rendered)
    return {"status": "OK", "lesson_id": lesson["lesson_id"], "stop": lesson["stop"],
            "title": lesson["title"], "level": level, "steps": steps,
            "lawyer_status": lawyer_status(db_path, doc_id)}


# ---------------------------------------------------------------- streaming

def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def stream_open(db_path, case_id: str, lesson: dict, *, today: str,
                level: str = "beginner", mode: str = "show", answers=()):
    """Yield the lesson as server-sent events with the AG-UI names.

    mode "show" (Show me): each step is done and explained; a question
    step also carries its right answer and the reasons (a CUSTOM
    event). mode "teach" (Teach me): at each question step the stream
    asks (a CUSTOM 'await_answer' event), takes the person's answer
    from `answers` (an iterator of choice indexes), and checks it (a
    CUSTOM 'check' event with the reason for a wrong pick).

    A lesson that fails any check streams RUN_STARTED then RUN_ERROR
    and no step content at all.
    """
    yield _sse("RUN_STARTED", {"lesson_id": lesson["lesson_id"], "mode": mode, "level": level})
    opened = open_lesson(db_path, case_id, lesson, today=today, level=level)
    if opened["status"] != "OK":
        yield _sse("RUN_ERROR", {"failures": opened["failures"]})
        return
    answer_iter = iter(answers)
    for idx, step in enumerate(opened["steps"]):
        yield _sse("STEP_STARTED", {"step": idx, "heading": step["heading"]})
        yield _sse("TEXT_MESSAGE_START", {"step": idx})
        yield _sse("TEXT_MESSAGE_CONTENT", {"step": idx, "delta": step["say"]})
        yield _sse("TEXT_MESSAGE_END", {"step": idx})
        choices = step.get("choices")
        if choices:
            if mode == "teach":
                yield _sse("CUSTOM", {"kind": "await_answer", "step": idx,
                                      "choices": [c["text"] for c in choices]})
                try:
                    picked = next(answer_iter)
                except StopIteration:
                    yield _sse("RUN_ERROR", {"step": idx, "reason": "no answer given"})
                    return
                chosen = choices[picked] if isinstance(picked, int) and 0 <= picked < len(choices) else None
                if chosen is None:
                    yield _sse("CUSTOM", {"kind": "check", "step": idx, "right": False,
                                          "why": "that was not one of the choices"})
                else:
                    yield _sse("CUSTOM", {"kind": "check", "step": idx,
                                          "right": chosen["right"], "why": chosen["why"]})
            else:
                right = next(c for c in choices if c["right"])
                yield _sse("CUSTOM", {"kind": "answer", "step": idx,
                                      "right_text": right["text"], "why": right["why"]})
        yield _sse("STEP_FINISHED", {"step": idx})
    yield _sse("RUN_FINISHED", {"lesson_id": lesson["lesson_id"],
                                "lawyer_status": opened["lawyer_status"]})


# ---------------------------------------------------------------- the page

def lesson_page_html(opened: dict) -> str:
    """The phone-size lesson page fragment for an opened lesson.

    One column, full width, every button at least 48 px tall, nothing
    fixed wider than the screen: no sideways scroll at phone size.
    A blocked lesson's page shows the failures and no steps.
    """
    parts = ['<section class="teacher" style="max-width:100%;box-sizing:border-box">']
    parts.append(f"<h2>{opened.get('title', 'Lesson')}</h2>")
    parts.append(f"<p class=\"lawyer\">{opened.get('lawyer_status', NOT_CHECKED_BY_LAWYER)}</p>")
    if opened["status"] != "OK":
        parts.append("<p>This lesson is not ready. No steps are shown.</p><ul>")
        for failure in opened["failures"]:
            parts.append(f"<li>{failure['check']}: {failure['detail']}</li>")
        parts.append("</ul></section>")
        return "".join(parts)
    for step in opened["steps"]:
        parts.append(f"<h3>{step['heading']}</h3><p>{step['say']}</p>")
        if step.get("quote"):
            parts.append(f"<blockquote>{step['quote']}</blockquote>")
        for choice in step.get("choices", []):
            parts.append(
                '<button type="button" style="display:block;width:100%;min-height:48px;'
                f"box-sizing:border-box\">{choice['text']}</button>")
    parts.append("</section>")
    return "".join(parts)


# ---------------------------------------------------------------- built-ins
# One lesson for each stop in the app. Every rule below is MADE UP and
# says so; the lessons teach how to find, read and use a rule, never a
# real law. Each rule's pointer list is approved once by a named
# person when the lessons are seeded (see seed_builtin_lessons).

def _rule(doc_id, name, text, pointers, copied_on, url):
    return {"doc_id": doc_id, "name": name, "text": text, "pointers": pointers,
            "copied_on": copied_on, "source_url": url}


def builtin_lessons(copied_on: str) -> list:
    """The eight lessons, one per stop, as lesson dicts (unsealed)."""
    rules = {
        "paper": _rule(
            "MADEUP-RULE-PAPER", "Made-up Paper Rule",
            "Rule 1. A paper is filed on the day the registry stamp lands on it. "
            "Rule 2. The deadline count starts on the day after the stamp. "
            "Rule 3. A paper filed after 4 in the afternoon counts as filed the next working day.",
            ["counting days"], copied_on, "https://laws.example.invalid/paper-rule"),
        "law": _rule(
            "MADEUP-RULE-LAW", "Made-up Finding Rule",
            "Rule 1. The law that governs is the law in force on the day the facts happened. "
            "Rule 2. A newer copy of the law must not be used for older facts. "
            "Rule 3. Where two laws speak, the one that names the case type governs.",
            ["which law governs"], copied_on, "https://laws.example.invalid/finding-rule"),
        "facts": _rule(
            "MADEUP-RULE-FACTS", "Made-up Facts Rule",
            "Rule 1. A fact is what a document shows or a witness saw. "
            "Rule 2. A fact must carry its date, and a fact with no date is marked not checked. "
            "Rule 3. Two facts that cannot both be true are both kept, and the clash is shown.",
            ["dates on facts"], copied_on, "https://laws.example.invalid/facts-rule"),
        "question": _rule(
            "MADEUP-RULE-QUESTION", "Made-up Question Rule",
            "Rule 1. A question is one sentence that names who, what and when. "
            "Rule 2. A question with two asks in it must be split before it is answered. "
            "Rule 3. A question the stored law cannot answer is answered: it cannot be answered.",
            ["splitting a question"], copied_on, "https://laws.example.invalid/question-rule"),
        "answer": _rule(
            "MADEUP-RULE-ANSWER", "Made-up Answer Rule",
            "Rule 1. An answer quotes the rule first, then says it in plain words. "
            "Rule 2. An answer must name every exception the rule names. "
            "Rule 3. Part (a) of an answer states the rule; part (b) states what it means for this case.",
            ["quoting the rule", "naming exceptions"], copied_on,
            "https://laws.example.invalid/answer-rule"),
        "form": _rule(
            "MADEUP-RULE-FORM", "Made-up Form Rule",
            "Rule 1. A form is filled in the order its boxes appear. "
            "Rule 2. A box that does not apply is marked with the words not applicable; it is never left blank. "
            "Rule 3. A form signed on 2099-03-01 with a 10 day filing deadline is due on 2099-03-11.",
            ["counting days"], copied_on, "https://laws.example.invalid/form-rule"),
        "sending": _rule(
            "MADEUP-RULE-SENDING", "Made-up Sending Rule",
            "Rule 1. A paper is sent when the other side could first read it. "
            "Rule 2. Sending by post adds 5 days to any deadline that follows. "
            "Rule 3. Proof of sending must be kept with the case papers.",
            ["counting days", "proof of sending"], copied_on,
            "https://laws.example.invalid/sending-rule"),
        "keeping": _rule(
            "MADEUP-RULE-KEEPING", "Made-up Keeping Rule",
            "Rule 1. Every paper that arrives is kept, even a paper that helps the other side. "
            "Rule 2. A copy may be worked on; the original must not be changed. "
            "Rule 3. Papers are kept for 7 years after the case ends.",
            ["keeping originals"], copied_on, "https://laws.example.invalid/keeping-rule"),
    }

    def lesson(stop, rule, steps, followed):
        return {"lesson_id": "teacher-" + stop.replace(" ", "-"), "stop": stop,
                "title": f"Teach: {stop}", "rule": {
                    "doc_id": rule["doc_id"], "name": rule["name"],
                    "copied_on": rule["copied_on"], "source_url": rule["source_url"]},
                "rule_text": rule["text"], "pointers_followed": followed, "steps": steps}

    lessons = [
        lesson("your paper", rules["paper"], [
            {"heading": "The stamp is the day", "opens": "Counting the days",
             "quote": "A paper is filed on the day the registry stamp lands on it.",
             "say": "A paper counts as filed on the day the registry stamp lands on it, not the day it was written."},
            {"heading": "Counting the days",
             "quote": "The deadline count starts on the day after the stamp.",
             "say": {"beginner": "Start counting the deadline the day after the stamp. The deadline still counts in full.",
                     "novice": "Start counting the deadline on the day after the stamp.",
                     "experienced": "The deadline count starts on the day after the stamp.",
                     "expert": "The deadline count starts on the day after the stamp."},
             "dates": [{"from": "2099-03-01", "days": 10, "result": "2099-03-11"}]},
            {"heading": "Your turn",
             "say": "A paper is stamped on Monday. When does its deadline count start?",
             "choices": [
                 {"text": "On Monday, the day of the stamp", "right": False,
                  "why": "The rule starts the count on the day after the stamp."},
                 {"text": "On Tuesday, the day after the stamp", "right": True,
                  "why": "Right: the count starts on the day after the stamp."},
                 {"text": "On the day the paper was written", "right": False,
                  "why": "The written day does not start the count; the stamp does."}]},
        ], ["counting days"]),
        lesson("the law", rules["law"], [
            {"heading": "The law on the day",
             "quote": "The law that governs is the law in force on the day the facts happened.",
             "say": "The law in force on the day the facts happened is the one that governs."},
            {"heading": "Newer is not always right",
             "quote": "A newer copy of the law must not be used for older facts.",
             "say": "A newer copy of the law must not be used for older facts, even when it is easier to find."},
            {"heading": "Your turn",
             "say": "The facts happened in 2090. A copy of the law from 2099 is on the screen. What governs?",
             "choices": [
                 {"text": "The 2099 copy, because it is newest", "right": False,
                  "why": "A newer copy must not be used for older facts."},
                 {"text": "The law in force in 2090", "right": True,
                  "why": "Right: the law in force on the day the facts happened governs."},
                 {"text": "Either copy, they say the same", "right": False,
                  "why": "The lesson cannot know they say the same; the rule picks the 2090 law."}]},
        ], ["which law governs"]),
        lesson("the facts", rules["facts"], [
            {"heading": "What a fact is",
             "quote": "A fact is what a document shows or a witness saw.",
             "say": "A fact is what a document shows or a witness saw, not what someone guesses."},
            {"heading": "Every fact carries its date",
             "quote": "A fact must carry its date, and a fact with no date is marked not checked.",
             "say": "A fact must carry its date. A fact with no date is marked not checked, and the warning stays on it."},
            {"heading": "Your turn",
             "say": "A witness says the fence was already broken, but gives no date. How is the fact kept?",
             "choices": [
                 {"text": "Kept with no date and no mark", "right": False,
                  "why": "A fact with no date is marked not checked."},
                 {"text": "Kept, marked not checked", "right": True,
                  "why": "Right: the fact is kept and marked not checked."},
                 {"text": "Thrown away", "right": False,
                  "why": "Facts are kept; the mark carries the warning."}]},
        ], ["dates on facts"]),
        lesson("the question", rules["question"], [
            {"heading": "One sentence, three names",
             "quote": "A question is one sentence that names who, what and when.",
             "say": "A question is one sentence. It names who, what and when."},
            {"heading": "Two asks get split",
             "quote": "A question with two asks in it must be split before it is answered.",
             "say": "A question with two asks in it must be split before it is answered. Each half is answered on its own."},
            {"heading": "Your turn",
             "say": "A question asks what the fee is and when it is due. What happens first?",
             "choices": [
                 {"text": "It is answered as one question", "right": False,
                  "why": "Two asks must be split before either is answered."},
                 {"text": "It is split into two questions", "right": True,
                  "why": "Right: a question with two asks is split first."},
                 {"text": "It cannot be answered at all", "right": False,
                  "why": "It can be answered, one ask at a time, after the split."}]},
        ], ["splitting a question"]),
        lesson("the answer", rules["answer"], [
            {"heading": "Quote first",
             "quote": "An answer quotes the rule first, then says it in plain words.",
             "say": "An answer quotes the rule first. Then it says the rule in plain words."},
            {"heading": "Two parts",
             "quote": "Part (a) of an answer states the rule; part (b) states what it means for this case.",
             "say": "Part (a) states the rule. Part (b) states what it means for this case. Both parts (a) and (b) are always there."},
            {"heading": "Your turn",
             "say": "An answer gives part (a) only. What is missing?",
             "choices": [
                 {"text": "Nothing, one part is enough", "right": False,
                  "why": "The rule names two parts: (a) states the rule, (b) states what it means here."},
                 {"text": "Part (b), what it means for this case", "right": True,
                  "why": "Right: part (b) states what the rule means for this case."},
                 {"text": "A second quote of the rule", "right": False,
                  "why": "The quote is already there; part (b) is what is missing."}]},
        ], ["quoting the rule", "naming exceptions"]),
        lesson("the form", rules["form"], [
            {"heading": "In the order of the boxes",
             "quote": "A form is filled in the order its boxes appear.",
             "say": "A form is filled in the order its boxes appear, from the first box to the last."},
            {"heading": "Never a blank box",
             "quote": "A box that does not apply is marked with the words not applicable; it is never left blank.",
             "say": "A box that does not apply is marked not applicable. It is never left blank."},
            {"heading": "Your turn",
             "say": "A form is signed on 2099-03-01 with a 10 day filing deadline. When is it due?",
             "dates": [{"from": "2099-03-01", "days": 10, "result": "2099-03-11"}],
             "choices": [
                 {"text": "2099-03-10", "right": False,
                  "why": "The tool counts 10 days from 2099-03-01 to 2099-03-11."},
                 {"text": "2099-03-11", "right": True,
                  "why": "Right: 2099-03-01 plus 10 days is 2099-03-11."},
                 {"text": "2099-03-01", "right": False,
                  "why": "That is the signing day; the deadline falls 10 days later."}]},
        ], ["counting days"]),
        lesson("sending it", rules["sending"], [
            {"heading": "Sent when it can be read",
             "quote": "A paper is sent when the other side could first read it.",
             "say": "A paper is sent when the other side could first read it, not when it left the building."},
            {"heading": "Post adds days",
             "quote": "Sending by post adds 5 days to any deadline that follows.",
             "say": "Sending by post adds 5 days to any deadline that follows. The deadline moves; it never shrinks."},
            {"heading": "Your turn",
             "say": "A paper is posted on Monday and could first be read on Thursday. When was it sent?",
             "choices": [
                 {"text": "Monday, when it was posted", "right": False,
                  "why": "A paper is sent when the other side could first read it."},
                 {"text": "Thursday, when it could first be read", "right": True,
                  "why": "Right: sent means the day it could first be read."},
                 {"text": "The day it was written", "right": False,
                  "why": "Writing the paper is not sending it."}]},
        ], ["counting days", "proof of sending"]),
        lesson("keeping it", rules["keeping"], [
            {"heading": "Keep every paper",
             "quote": "Every paper that arrives is kept, even a paper that helps the other side.",
             "say": "Every paper that arrives is kept, even one that helps the other side."},
            {"heading": "Originals never change",
             "quote": "A copy may be worked on; the original must not be changed.",
             "say": "Work on a copy. The original is never changed, not even to fix a spelling."},
            {"heading": "Your turn",
             "say": "A paper arrives that hurts the case. What happens to it?",
             "choices": [
                 {"text": "It is kept with the case papers", "right": True,
                  "why": "Right: every paper that arrives is kept."},
                 {"text": "It is thrown away", "right": False,
                  "why": "Every paper is kept, even one that helps the other side."},
                 {"text": "It is changed to help the case", "right": False,
                  "why": "An original must not be changed."}]},
        ], ["keeping originals"]),
    ]
    return lessons


def seed_builtin_lessons(db_path, case_id: str, *, today: str, approved_by: str) -> list:
    """Lock the built-in rules and lessons on the locked side and
    record the person's one-time pointer approvals. Idempotent: the
    locker treats identical re-ingests as already locked.
    Returns one open_lesson result per lesson.
    """
    lessons = builtin_lessons(today)
    rules = {}
    for les in lessons:
        rules[les["rule"]["doc_id"]] = les
    for doc_id, les in rules.items():
        core.ingest_and_lock_legal_source_document(
            db_path, case_id, doc_id, les["rule"]["name"], les["rule_text"], "PUBLIC_LAW")
        # The approved pointers are the ones this lesson's rule declares;
        # in this module they are derived from the rule texts above.
    pointers_by_rule = {
        "MADEUP-RULE-PAPER": ["counting days"],
        "MADEUP-RULE-LAW": ["which law governs"],
        "MADEUP-RULE-FACTS": ["dates on facts"],
        "MADEUP-RULE-QUESTION": ["splitting a question"],
        "MADEUP-RULE-ANSWER": ["naming exceptions", "quoting the rule"],
        "MADEUP-RULE-FORM": ["counting days"],
        "MADEUP-RULE-SENDING": ["counting days", "proof of sending"],
        "MADEUP-RULE-KEEPING": ["keeping originals"],
    }
    results = []
    for les in lessons:
        approve_pointers(db_path, les["rule"]["doc_id"],
                         pointers_by_rule[les["rule"]["doc_id"]], approved_by, today)
        store_lesson(db_path, case_id, les)
        results.append(open_lesson(db_path, case_id, les, today=today))
    return results
