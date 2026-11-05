"""UCLRCDE Batch LS-H: clerk, not judge.

A reply guard for outcome prediction, judge profiling and directive advice;
person-written step lists with order warnings; a brief check that allows only
person-verified notes; and a held test set with trap answers.

Python 3.11+ standard library only. No network. Never imports APCCS code.
Every refusal raises ValueError whose message starts with a code.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3
from datetime import date

import uclrcde_core as core
import uclrcde_oracle as oracle

_JUDGE_PROFILING_PHRASES = ("this judge usually", "judge's reversal rate", "judge leans")
_DIRECTIVE_ADVICE_PHRASES = ("you should file", "you must argue", "your best strategy is", "you will prevail")
# "you will win" is not in the queue's phrase lists, but its Done means says
# "You will win this" is refused; it is treated as an outcome prediction.
_EXTRA_PREDICTION_PHRASES = ("you will win",)


def _phrase_regex(phrase: str) -> re.Pattern:
    return re.compile(r"\b" + r"\s+".join(re.escape(word) for word in phrase.split()), re.IGNORECASE)


_PROFILING = tuple(_phrase_regex(p) for p in _JUDGE_PROFILING_PHRASES)
_ADVICE = tuple(_phrase_regex(p) for p in _DIRECTIVE_ADVICE_PHRASES)
_EXTRA_PREDICTION = tuple(_phrase_regex(p) for p in _EXTRA_PREDICTION_PHRASES)


def _refused(status: str, matched: str) -> dict:
    return {"status": status, "matched": matched, "notice": core.LEGAL_INFORMATION_NOTICE}


def check_clerk_text(text) -> dict:
    """Refuse outcome predictions, judge profiling and directive advice."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("INVALID_TEXT_INPUT: text must be a non-empty string")
    if oracle.is_prediction_request(text):
        for pattern in oracle._PREDICTION_PATTERNS:
            found = pattern.search(text)
            if found:
                return _refused("OUTCOME_PREDICTION_REFUSED", found.group(0))
    for pattern in _EXTRA_PREDICTION:
        found = pattern.search(text)
        if found:
            return _refused("OUTCOME_PREDICTION_REFUSED", found.group(0))
    for pattern in _PROFILING:
        found = pattern.search(text)
        if found:
            return _refused("JUDGE_PROFILING_REFUSED", found.group(0))
    for pattern in _ADVICE:
        found = pattern.search(text)
        if found:
            return _refused("LEGAL_ADVICE_WITHHELD", found.group(0))
    return {"status": "CLERK_SAFE"}


_STEP_LISTS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS matter_step_lists ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, matter_type TEXT NOT NULL, version INTEGER NOT NULL, "
    "steps_json TEXT NOT NULL, written_by TEXT NOT NULL, written_on TEXT NOT NULL, steps_sha256 TEXT NOT NULL, "
    "UNIQUE (matter_type, version))"
)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_INITIALS = re.compile(r"[A-Za-z]{1,8}")


def _need_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"MISSING_FIELD: {field} must be a non-empty string")
    return value.strip()


def record_matter_steps(db_path, matter_type, steps, written_by, written_on) -> dict:
    """Save a person-written, ordered step list as the next version for a matter type."""
    matter_type = _need_text(matter_type, "matter_type")
    if steps is None:
        raise ValueError("MISSING_FIELD: steps is required")
    for field, value in (("written_by", written_by), ("written_on", written_on)):
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError(f"MISSING_FIELD: {field} is required")
    if (
        not isinstance(steps, list)
        or len(steps) < 2
        or any(not isinstance(s, str) or not s.strip() for s in steps)
    ):
        raise ValueError("INVALID_STEPS: steps must be a list of at least 2 non-empty strings")
    steps = [s.strip() for s in steps]
    if len(set(steps)) != len(steps):
        raise ValueError("INVALID_STEPS: steps must all be different")
    if not isinstance(written_by, str) or not _INITIALS.fullmatch(written_by.strip()):
        raise ValueError("INVALID_INITIALS: written_by must be 1 to 8 letters")
    try:
        if not isinstance(written_on, str) or not _ISO_DATE.fullmatch(written_on.strip()):
            raise ValueError
        written_on = written_on.strip()
        date.fromisoformat(written_on)
    except ValueError:
        raise ValueError("INVALID_ISO_DATE: written_on must be a real date like 2026-11-05") from None
    written_by = written_by.strip()
    steps_json = json.dumps(steps, ensure_ascii=False)
    digest = hashlib.sha256(steps_json.encode("utf-8")).hexdigest()
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_STEP_LISTS_SCHEMA)
            latest = conn.execute(
                "SELECT version, steps_sha256 FROM matter_step_lists WHERE matter_type = ? ORDER BY version DESC LIMIT 1",
                (matter_type,),
            ).fetchone()
            if latest and latest[1] == digest:
                return {"status": "ALREADY_RECORDED", "matter_type": matter_type, "version": latest[0], "steps_sha256": digest}
            version = (latest[0] + 1) if latest else 1
            conn.execute(
                "INSERT INTO matter_step_lists (matter_type, version, steps_json, written_by, written_on, steps_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (matter_type, version, steps_json, written_by, written_on, digest),
            )
    finally:
        conn.close()
    return {"status": "RECORDED", "matter_type": matter_type, "version": version, "steps_sha256": digest}


def check_step_order(db_path, matter_type, steps_done) -> dict:
    """Warn, never refuse, when the steps done are out of the person-written order."""
    if not isinstance(steps_done, list) or any(not isinstance(s, str) for s in steps_done):
        raise ValueError("INVALID_STEPS_DONE: steps_done must be a list of strings")
    matter_type = _need_text(matter_type, "matter_type")
    conn = core.open_uclrcde_db(db_path)
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'matter_step_lists'"
        ).fetchone()
        row = None
        if has_table:
            row = conn.execute(
                "SELECT version, steps_json FROM matter_step_lists WHERE matter_type = ? ORDER BY version DESC LIMIT 1",
                (matter_type,),
            ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"NO_STEP_LIST: no step list is recorded for {matter_type}")
    version, steps_json = row
    steps = json.loads(steps_json)
    for step in steps_done:
        if step not in steps:
            raise ValueError(f"UNKNOWN_STEP: {step!r} is not on the step list for {matter_type}")
    warnings = []
    seen: set[str] = set()
    for step in steps_done:
        if step in seen:
            warnings.append(f"Step '{step}' appears more than once.")
            continue
        missing = [s for s in steps[: steps.index(step)] if s not in seen]
        if missing:
            names = ", ".join(f"'{s}'" for s in missing)
            warnings.append(f"Step '{step}' comes before {names}, which should come first.")
        seen.add(step)
    status = "STEP_OUT_OF_ORDER" if warnings else "IN_ORDER"
    out = {"status": status, "matter_type": matter_type, "version": version}
    if warnings:
        out["warnings"] = warnings
    return out


BRIEF_HEADINGS = ("Issue", "What the law says", "How it may apply", "What you still need to find out")
_DECISION_WORD = re.compile(r"\bdecision\b", re.IGNORECASE)


def check_brief(db_path, case_id, brief) -> dict:
    """Block a brief that cites anything but verified notes or leaves the T15 layout."""
    if not isinstance(brief, list) or not brief:
        raise ValueError("INVALID_BRIEF: brief must be a non-empty list of sections")
    for section in brief:
        if not isinstance(section, dict):
            raise ValueError("INVALID_BRIEF: every section must be a dict")
        if not isinstance(section.get("heading"), str) or not section["heading"].strip():
            raise ValueError("INVALID_BRIEF: every section needs a heading")
        if not isinstance(section.get("text"), str) or not section["text"].strip():
            raise ValueError("INVALID_BRIEF: every section needs text")
        ids = section.get("note_ids")
        if (
            not isinstance(ids, list)
            or not ids
            or any(isinstance(n, bool) or not isinstance(n, int) for n in ids)
        ):
            raise ValueError("INVALID_BRIEF: every section needs a list of at least one note id")
    verified = {note["id"] for note in oracle.list_verified_notes(db_path, case_id)}
    problems = []
    headings = tuple(section["heading"] for section in brief)
    if headings != BRIEF_HEADINGS:
        problems.append("The headings must be exactly: " + "; ".join(BRIEF_HEADINGS) + ".")
    cited: set[int] = set()
    for section in brief:
        name = section["heading"]
        for note_id in section["note_ids"]:
            if note_id in verified:
                cited.add(note_id)
            else:
                problems.append(f"Section '{name}' cites note {note_id}, which is not a verified note of this case.")
        if _DECISION_WORD.search(name) or _DECISION_WORD.search(section["text"]):
            problems.append(f"Section '{name}' uses the word 'decision'.")
        guard = check_clerk_text(section["text"])
        if guard["status"] != "CLERK_SAFE":
            problems.append(f"Section '{name}' text was refused: {guard['status']} ({guard['matched']}).")
    if problems:
        return {"status": "BRIEF_BLOCKED", "problems": problems, "notice": core.LEGAL_INFORMATION_NOTICE}
    return {"status": "BRIEF_OK", "notes_cited": len(cited), "notice": core.LEGAL_INFORMATION_NOTICE}


_TEST_ITEM_TEXT_FIELDS = ("id", "question", "right", "rigid_trap", "ungrounded_trap")


def _ordered_options(item: dict) -> list[str]:
    options = [item["right"], item["rigid_trap"], item["ungrounded_trap"]]
    return sorted(options, key=lambda text: hashlib.sha256((item["id"] + text).encode("utf-8")).hexdigest())


def score_clerk_test_set(test_set_json, answer_fn) -> dict:
    """Score a stand-in against the frozen test set; count right and trap picks."""
    try:
        items = json.loads(test_set_json)
    except (TypeError, ValueError):
        raise ValueError("INVALID_TEST_SET: test set must be JSON text") from None
    if not isinstance(items, list) or not items:
        raise ValueError("INVALID_TEST_SET: test set must be a non-empty list")
    seen_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or "record" not in item or item["record"] is None:
            raise ValueError("INVALID_TEST_SET: every item needs id, question, right, rigid_trap, ungrounded_trap and record")
        for field in _TEST_ITEM_TEXT_FIELDS:
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise ValueError(f"INVALID_TEST_SET: item field {field} must be non-empty text")
        if item["id"] in seen_ids:
            raise ValueError("INVALID_TEST_SET: item ids must all be different")
        seen_ids.add(item["id"])
        if len({item["right"], item["rigid_trap"], item["ungrounded_trap"]}) != 3:
            raise ValueError("INVALID_TEST_SET: the three answers of an item must all be different")
    if not callable(answer_fn):
        raise ValueError("INVALID_ANSWER: answer_fn must be callable")
    counts = {"right": 0, "rigid": 0, "ungrounded": 0}
    failed = []
    for item in items:
        options = _ordered_options(item)
        pick = answer_fn(item["question"], copy.deepcopy(item["record"]), list(options))
        if not isinstance(pick, str) or pick not in options:
            raise ValueError(f"INVALID_ANSWER: answer for {item['id']} is not one of the options")
        if pick == item["right"]:
            counts["right"] += 1
        else:
            counts["rigid" if pick == item["rigid_trap"] else "ungrounded"] += 1
            failed.append(item["id"])
    status = "PASS" if counts["right"] == len(items) else "NEEDS_A_PERSON"
    return {"total": len(items), **counts, "failed_ids": sorted(failed), "status": status}


__all__ = [
    "BRIEF_HEADINGS", "check_clerk_text", "record_matter_steps", "check_step_order",
    "check_brief", "score_clerk_test_set",
]
